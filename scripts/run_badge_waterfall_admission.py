#!/usr/bin/env python3
"""Build and admit the Badge-only Waterfall delta offline, without making an update."""
import argparse
import json
import subprocess
import sys
from pathlib import Path
from badge_shared_waterfall import sha

ROOT = Path(__file__).resolve().parents[1]


def run(script, *args):
    subprocess.run([sys.executable, str(ROOT / 'scripts' / script), *map(str, args)], check=True)


def read(path):
    return json.loads(path.read_text())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('workspace', 'idf', 'cc', 'output', 'shared', 'canvas-system'):
        parser.add_argument('--' + name, type=Path, required=True)
    a = parser.parse_args()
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
    (out / 'waterfall-store-admission.json').write_text(json.dumps({
        'native_elf_sha256': sha(native_elf), 'stock_store_files': prior,
        'staged_store_files': after, 'delta': sorted(actual),
        'waterfall': receipts, 'admission_lanes': ['normal', 'sanitized'],
        'launcher_entry_present': True, 'launcher_execution_verified': False,
        'physical_verified': False, 'package_sealed': False,
    }, indent=2) + '\n')


if __name__ == '__main__':
    main()
