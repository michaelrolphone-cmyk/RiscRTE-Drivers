#!/usr/bin/env python3
"""Build and admit the Badge-only Waterfall delta offline, without making an update."""
import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from badge_shared_waterfall import sha

ROOT = Path(__file__).resolve().parents[1]


def run(script, *args):
    subprocess.run([sys.executable, str(ROOT / 'scripts' / script), *map(str, args)], check=True)


def read(path):
    return json.loads(path.read_text())


def qualification_source():
    """Bind offline qualification receipts to the source actually executed."""
    def git(*args):
        return subprocess.check_output(['git', '-C', str(ROOT), *args], text=True).strip()

    head = git('rev-parse', '--verify', 'HEAD^{commit}')
    if not re.fullmatch(r'[0-9a-f]{40}', head) or git('status', '--porcelain', '--untracked-files=no'):
        raise ValueError('Badge qualification requires an exact clean Drivers checkout')
    expected = None
    if os.environ.get('GITHUB_ACTIONS') == 'true':
        event = read(Path(os.environ['GITHUB_EVENT_PATH']))
        expected = (event.get('pull_request') or {}).get('head', {}).get('sha') or os.environ['GITHUB_SHA']
        if expected != head:
            raise ValueError(f'Badge qualification source mismatch: expected {expected}, found {head}')
    return {'drivers_sha': head, 'event_drivers_sha': expected}


def build_bootfs(idf, store, names):
    """Pack a bounded Badge BOOTFS with the pinned IDF generator."""
    tool = idf / 'components/spiffs/spiffsgen.py'
    spec = importlib.util.spec_from_file_location('badge_waterfall_spiffs', tool)
    sp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sp)
    config = sp.SpiffsBuildConfig(512, 2, 4096, 2, 4, 32, 2, 2, True, True,
                                  'little', True, True, False)
    capacity = 0x1bf0000
    names = sorted(names)
    if any(len(('/' + name).encode('utf-8')) >= 32 for name in names):
        raise ValueError('Staged path exceeds the target SPIFFS name limit')
    def generate():
        fs = sp.SpiffsFS(capacity, config)
        for name in names:
            fs.create_file('/' + name, str(store / name))
        return fs.to_binary()
    image = generate()
    if len(image) != capacity or image != generate():
        raise ValueError('Nonreproducible staged BOOTFS')
    return image, sha(tool)


def verify_bootfs(idf, target, native, out, staged):
    store, names = target / 'store', sorted(staged)
    image, tool_sha = build_bootfs(idf, store, names)
    evidence = out / 'spiffs-readback'
    with tempfile.TemporaryDirectory(prefix='badge-waterfall-readback-') as temporary:
        package = Path(temporary)
        shutil.copytree(store, package / 'store')
        shutil.copyfile(native / 'build/config/sdkconfig.json', package / 'sdkconfig.json')
        (package / 'package.json').write_text(json.dumps({'store_files': staged}))
        spiffs = package / 'bootfs.bin'
        spiffs.write_bytes(image)
        run('verify_badge_spiffs.py', '--idf', idf, '--package', package, '--output', evidence)
        extracted = out / 'spiffs-extraction'
        run('verify_badge_spiffs.py', '--idf', idf, '--extract-image', spiffs,
            '--sdkconfig', package / 'sdkconfig.json', '--output', extracted)
        independent = read(extracted / 'extraction.json')
        if independent['image_sha256'] != sha(spiffs) or independent['store_files'] != staged:
            raise ValueError('Blind BootFS extraction differs from the verified source inventory')
        result = read(evidence / 'readback.json')
        if result.get('write_calls') != 0 or result.get('files') != len(names):
            raise ValueError('Missing full read-only BOOTFS verification')
        return {'sha256': sha(spiffs), 'capacity_bytes': len(image),
                'spiffsgen_sha256': tool_sha, 'files': len(names),
                'readback_receipt_sha256': sha(evidence / 'readback.json'),
                'blind_extraction_receipt_sha256': sha(extracted / 'extraction.json'),
                'physical_device_operations': 0, 'image_exported': False}


def stage_trial_inputs(out, native, composite, baseline, target, prior, after, changed, proof, source):
    """Export only qualified inputs. This is not an install or an upgrade package."""
    trial = out / 'trial-inputs'
    trial.mkdir()
    factory = composite / 'build/riscrte_native.bin'
    candidate_table = composite / 'build/partition_table/partition-table.bin'
    stock_table = native / 'build/partition_table/partition-table.bin'
    artifacts = proof['artifacts']
    if sha(factory) != artifacts['riscrte_native.bin']['sha256'] or not 0 < factory.stat().st_size <= 0x300000:
        raise ValueError('Native candidate bytes differ from the qualified build')
    if sha(candidate_table) != sha(stock_table):
        raise ValueError('Candidate attempts to change the prototype partition layout')
    shutil.copyfile(factory, trial / 'factory-candidate.bin')
    if sha(trial / 'factory-candidate.bin') != sha(factory):
        raise ValueError('Copied factory candidate drift')
    for key in sorted(changed):
        original, destination = target / 'store' / key, trial / 'store-delta' / key
        if prior.get(key) is not None and sha(baseline / 'store' / key) != prior[key]['sha256']:
            raise ValueError('Expected exact replaced baseline bytes: ' + key)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(original, destination)
        if sha(destination) != after[key]['sha256'] or destination.stat().st_size != after[key]['bytes']:
            raise ValueError('Offline BootFS delta copy drift: ' + key)
    (trial / 'inputs.json').write_text(json.dumps({
        **source, 'schema': 1, 'purpose': 'Offline trial preparation inputs only; do not flash',
        'installable': False, 'physical_verified': False, 'upgrade_verified': False,
        'candidate_factory': artifacts['riscrte_native.bin'],
        'reference_partition_table_sha256': sha(stock_table),
        'valid_layout_requires_observed_installed_table': True,
        'stock_factory_binary_sha256': sha(native / 'build/riscrte_native.bin'),
        'stock_store': prior, 'qualified_store': after,
        'bootfs_delta': {key: {'before': prior.get(key), 'after': after[key]} for key in sorted(changed)},
        'required_before_trial': [
            'Identify the exact installed partition table, factory and BootFS',
            'Preserve and verify installed factory and BootFS backups',
            'Prove scoped delta compatibility, protected-region preservation, and recovery on copies',
        ],
    }, indent=2) + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('workspace', 'idf', 'cc', 'output', 'shared', 'canvas-system', 'runtime-contract'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--qualify-native-contract', action='store_true')
    a = parser.parse_args()
    source = qualification_source()
    print('BADGE WATERFALL QUALIFICATION SOURCE ' + json.dumps(source, sort_keys=True), flush=True)
    w, out = a.workspace.resolve(), a.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    native, baseline, target = (out / n for n in ('native', 'stock', 'target'))
    runtime, controllers = w / 'runtime-prototype', w / 'controllers'
    run('build_badge_native.py', '--prototype', '--runtime', runtime, '--idf', a.idf,
        '--cc', a.cc, '--python', sys.executable, '--output', native)
    args = ('--runtime', runtime, '--runtime-baseline', w / 'runtime', '--watch', w / 'watch',
            '--watch-bringup', w / 'watch-prototype', '--controllers', controllers,
            '--system', w / 'system-prototype', '--system-baseline', w / 'system',
            '--utilities', w / 'utilities-prototype', '--utilities-baseline', w / 'utilities',
            '--cc', a.cc)
    run('build_badge_prototype.py', *args, '--output', baseline)
    run('build_badge_prototype.py', *args, '--output', target, '--waterfall-shared', a.shared,
        '--waterfall-canvas-system', a.canvas_system)
    stock, staged = [read(path / 'build.json') for path in (baseline, target)]
    prior, after = stock['store_files'], staged['store_files']
    receipts = staged['waterfall_first_install']
    providers = set(receipts['providers'])
    expected = {'boot.json', 'springboard.elf', 'waterfall.elf', 'waterfall.json'} | {
        f'{name}/{file}' for name in providers for file in ('driver.elf', 'manifest.json')}
    actual = {key for key in set(prior) | set(after) if prior.get(key) != after.get(key)}
    if actual != expected or not set(prior) <= set(after):
        raise ValueError('Unexpected store delta: ' + repr(sorted(actual ^ expected)))
    b0, b1 = [read(path / 'store/boot.json') for path in (baseline, target)]
    for key, count in [('drivers', 3), ('app_capabilities', 1)]:
        if b1[key][:-count] != b0[key]:
            raise ValueError('Existing boot permissions changed: ' + key)
        b1[key] = b1[key][:-count]
    if b1 != b0:
        raise ValueError('Unrelated boot profile changed')
    before_catalog, after_catalog = [read(path / 'catalog.json')['apps'] for path in (baseline, target)]
    if after_catalog[:-1] != before_catalog or after_catalog[-1]['file_name'] != 'waterfall.elf':
        raise ValueError('Existing launch entries changed or Waterfall absent')
    native_elf = native / 'build/riscrte_native.elf'
    for lane in ('normal', 'sanitized'):
        run('validate_badge_home.py', '--prototype', '--runtime', runtime, '--controllers', controllers,
            '--store', target / 'store', '--native-elf', native_elf, '--output', out / ('admission-' + lane),
            *(['--sanitize'] if lane == 'sanitized' else []))
    bootfs = verify_bootfs(a.idf, target, native, out, after)
    (out / 'waterfall-store-admission.json').write_text(json.dumps({
        **source, 'native_elf_sha256': sha(native_elf), 'stock_store_files': prior,
        'staged_store_files': after, 'delta': sorted(actual),
        'waterfall': receipts, 'admission_lanes': ['normal', 'sanitized'],
        'launcher_entry_present': True, 'launcher_execution_verified': False,
        'physical_verified': False, 'package_sealed': False, 'bootfs_readback': bootfs,
    }, indent=2)  + '\n')

    for lane in ('normal', 'sanitized'):
        run('test_badge_prototype_execution.py',
            '--runtime', runtime, '--controllers', controllers,
            '--watch', w / 'watch', '--watch-bringup', w / 'watch-prototype',
            '--system', w / 'system-prototype', '--system-baseline', w / 'system',
            '--utilities', w / 'utilities-prototype', '--utilities-baseline', w / 'utilities',
            '--store', target / 'store', '--case', '47', '--waterfall-shared', a.shared,
            '--waterfall-canvas-system', a.canvas_system, '--waterfall-runtime-contract', a.runtime_contract,
            '--output', out / ('launcher-' + lane + '.json'),
            *(['--sanitize'] if lane == 'sanitized' else []))
    (out / 'waterfall-launcher-summary.json').write_text(json.dumps({
        **source, 'host_launcher_execution_verified': True, 'host_runtime_contract_only': True, 'native_runtime_contract_linked': False, 'canonical_elf_sha256': receipts['app_elf_sha256'],
        'host_receipts': {lane: sha(out / ('launcher-' + lane + '.json'))
                          for lane in ('normal', 'sanitized')},
        'target_instruction_execution': False, 'physical_verified': False,
    }, indent=2) + '\n')

    if a.qualify_native_contract:
        from badge_waterfall_native_source import compare_api
        composite = out / 'native-waterfall'
        run('build_badge_native.py', '--prototype', '--runtime', runtime, '--idf', a.idf,
            '--cc', a.cc, '--python', sys.executable, '--waterfall-contract', a.runtime_contract,
            '--output', composite)
        proof = read(composite / 'build-proof.json')
        linked = compare_api(native_elf, composite / 'build/riscrte_native.elf')
        (out / 'waterfall-native-contract.json').write_text(json.dumps({
            **source, 'native_runtime_contract_linked': True, 'canonical_elf_sha256': receipts['app_elf_sha256'],
            'native_source': proof['waterfall_native_composite'], 'linked': linked,
            'native_build_proof_sha256': sha(composite / 'build-proof.json'),
            'physical_verified': False, 'upgrade_verified': False, 'package_sealed': False,
        }, indent=2) + '\n')
        stage_trial_inputs(out, native, composite, baseline, target, prior, after, actual, proof, source)
        # Exercise the overlay against a synthetic stock snapshot and retain a
        # file unrelated to the candidate. Real-device compatibility is separate.
        with tempfile.TemporaryDirectory(prefix='badge-stock-overlay-') as temporary:
            snapshot = Path(temporary)
            shutil.copytree(baseline / 'store', snapshot / 'store')
            extra = snapshot / 'store/local-probe.txt'
            extra.write_bytes(b'preserve this unrelated content')
            from package_badge_flash import inventory
            (snapshot / 'extraction.json').write_text(json.dumps({
                'image_sha256': '0' * 64, 'image_write_calls': 0, 'device_operations': 0,
                'store_files': inventory(snapshot / 'store'),
            }))
            run('rehearse_badge_waterfall_overlay.py', '--extracted', snapshot,
                '--trial', out / 'trial-inputs', '--output', out / 'overlay-fixture')
            (out / 'overlay-fixture/fixture-only').write_text('Synthetic stock snapshot; no device backup.\n')
            from rehearse_badge_waterfall_sectors import rehearse
            old_store, new_store = snapshot / 'store', out / 'overlay-fixture/store'
            old_image, _ = build_bootfs(a.idf, old_store, inventory(old_store))
            new_image, _ = build_bootfs(a.idf, new_store, inventory(new_store))
            table_path, factory_path = 'build/partition_table/partition-table.bin', 'build/riscrte_native.bin'
            sector_receipt = rehearse((native / table_path).read_bytes(), (composite / table_path).read_bytes(),
                                      (native / factory_path).read_bytes(), (composite / factory_path).read_bytes(),
                                      old_image, new_image)
            (out / 'waterfall-sector-fixture.json').write_text(json.dumps(sector_receipt, indent=2) + '\n')
            print('BADGE WATERFALL SECTOR REHEARSAL ' + json.dumps(sector_receipt, sort_keys=True), flush=True)


if __name__ == '__main__':
    main()
