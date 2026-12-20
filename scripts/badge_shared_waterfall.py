"""Stage the exact shared Waterfall application in a round Badge test store."""
import hashlib
import json
import shutil
import subprocess
import os
import sys
import tempfile
from pathlib import Path

UTILITIES = 'cdd41254871efe21222c95fbdef70e8e609dea64'
RUNTIME_CONTRACT = 'e5ee871ea647a6718651a983d76985f67d10db75'
CANONICAL_CANVAS = '710b200021b983ea55eb86a6fbddbbf5ce10a984'
CANVAS_SYSTEM = '9bcf0ac8c674da147c369d6eecc9b8d7f383b5bd'
ELF_SHA = '0c25b83b29fa6b5eb5b05522b6e0f4103b882a3f385ba498556e39e3c2ef78b6'
MANIFEST_BLOB = '1504d51cd2aee2961da371b9b68ff459a9ade847'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_text())


def inputs(shared, canvas_system):
    def git(*args):
        return subprocess.check_output(['git', '-C', str(canvas_system), *args], text=True).strip()
    if git('rev-parse', 'HEAD') != CANVAS_SYSTEM or git('status', '--porcelain'):
        raise ValueError('Expected clean pinned canvas producer')
    elf, manifest = shared / 'waterfall.elf', shared / 'waterfall.json'
    meta = read(shared / 'build.json')
    if (meta.get('source'), meta.get('sha256'), meta.get('manifest_sha256')) != (UTILITIES, ELF_SHA, sha(manifest)):
        raise ValueError('Expected exact canonical Waterfall build receipt')
    pins = meta.get('source_pins', {})
    if pins.get('canvas_system') != CANONICAL_CANVAS:
        raise ValueError('Expected the canonical app-header source')
    if pins.get('runtime_contract') != RUNTIME_CONTRACT:
        raise ValueError('Expected the qualified Runtime contract SDK')
    raw = manifest.read_bytes()
    git_blob = hashlib.sha1(b'blob ' + str(len(raw)).encode() + b'\0' + raw).hexdigest()
    if git_blob != MANIFEST_BLOB or sha(elf) != ELF_SHA:
        raise ValueError('Canonical Waterfall bytes changed')
    return elf, manifest, read(manifest)


def add_catalog(catalog, manifest):
    filename = manifest['file_name']
    if filename != 'waterfall.elf' or any(r['file_name'] == filename for r in catalog['apps']):
        raise ValueError('Expected Badge catalog without Waterfall')
    catalog['apps'].append({k: manifest[k] for k in ('file_name', 'display_name', 'icon')})


def grant(capability, instance):
    return {'capability': capability, 'api': 1, 'instance_id': instance}


def stage(store, boot, packages, waterfall):
    elf, manifest_path, manifest = waterfall
    app_grants = [grant('ui.canvas.raster', 0), grant('ui.canvas-input', 0),
                  grant('storage.key-value', 1)]
    required = manifest['requires']
    if required != [{'api': 1, 'capability': 'ui.canvas.raster'}]:
        raise ValueError('Unexpected Waterfall mandatory capability contract')
    selected_optional = [{k: v for k, v in row.items() if k != 'instance_id'}
                         for row in app_grants[1:]]
    if any(row not in manifest.get('optional', []) for row in selected_optional):
        raise ValueError('Badge grants exceed the canonical Waterfall contract')
    # Declarations consume finite Runtime rows independently of granted rows.
    # Keep only capabilities actually offered to this installation; app bytes
    # and all identity/presentation/lifecycle fields remain byte-source stable.
    installed_manifest = {**manifest, 'optional': selected_optional}
    recipes = [
        (packages / 'compact-color', 'canvas-profile', 'scene-profile-compact-color', 'ui.presentation-profile', []),
        (packages / 'canvas-raster', 'canvas-raster', 'canvas-raster', 'ui.canvas.raster',
         [grant('display.output', 5), grant('ui.presentation-profile', 0)]),
        (packages / 'canvas-input', 'canvas-input', 'canvas-input', 'ui.canvas-input',
         [grant('ui.canvas.raster', 0), grant('input.touch.raw', 6), grant('input.navigation', 0)]),
    ]
    identity = 'waterfall.json'
    if (store / identity).exists() or (store / elf.name).exists() or any(
            r['manifest'] == identity for r in boot['app_capabilities']):
        raise ValueError('Waterfall already present')
    existing = [offered['capability'] for r in boot['drivers']
                for offered in read(store / r['manifest']).get('provides', [])]
    prepared = []
    for source, name, provider_id, cap, bindings in recipes:
        meta = read(source / 'manifest.json')
        want = [{'api': 1, 'capability': g['capability']} for g in bindings]
        if (meta.get('id') != provider_id or meta.get('file_name') != 'driver.elf' or
                meta.get('provides') != [{'api': 1, 'capability': cap}] or
                sorted(meta.get('requires', []), key=lambda x: x['capability']) !=
                sorted(want, key=lambda x: x['capability'])):
            raise ValueError('Unexpected provider contract: ' + name)
        if cap in existing or (store / name).exists():
            raise ValueError('Duplicate provider: ' + name)
        source_elf = source / 'driver.elf'
        if read(source / 'build.json')['sha256'] != sha(source_elf):
            raise ValueError('Provider differs from exact builder output: ' + name)
        prepared.append((source, name, bindings))
    providers = {}
    for source, name, bindings in prepared:
        destination = store / name
        destination.mkdir()
        for filename in ('driver.elf', 'manifest.json'):
            shutil.copyfile(source / filename, destination / filename)
        row = {'manifest': name + '/manifest.json'}
        if bindings:
            row['bindings'] = bindings
        boot['drivers'].append(row)
        providers[name] = {'elf_sha256': sha(destination / 'driver.elf'),
                           'manifest_sha256': sha(destination / 'manifest.json'),
                           'provider_id': read(destination / 'manifest.json')['id']}
    shutil.copyfile(elf, store / elf.name)
    (store / identity).write_text(json.dumps(installed_manifest, indent=2, sort_keys=True) + '\n')
    boot['app_capabilities'].append({'manifest': identity, 'grants': app_grants})
    return {'utilities_source': UTILITIES, 'canvas_source': CANVAS_SYSTEM,
            'canonical_canvas_source': CANONICAL_CANVAS,
            'app_elf_sha256': sha(store / elf.name),
            'canonical_manifest_sha256': sha(manifest_path),
            'installed_manifest_sha256': sha(store / identity),
            'providers': providers, 'grants': app_grants, 'device_operations': False}


def build_providers(producer, runtime, compiler, output):
    """Use the pinned common SDK, link and validate only the three selected providers."""
    if output.exists():
        raise FileExistsError(output)
    sys.path.insert(0, str(producer / 'scripts'))
    try:
        from scene_build import build
        from scene_sdk import stage_sdk
        services = producer / 'Services'
        division = [producer / 'lib/NativeApps/src' / name for name in
                    ('UnsignedDivisionCompat.c', 'SignedDivisionCompat.c')]
        canvas = services / 'canvas_host'
        inputs = services / 'canvas_input'
        profile = services / 'scene_profile'
        recipes = [
            ('canvas-raster', canvas / 'manifest-raster.json', [canvas / 'host.c', *division],
             ['-DRISC_CANVAS_RASTER_PROVIDER'], True),
            ('canvas-input', inputs / 'manifest.json', [inputs / 'input.c', *division], [], False),
            ('compact-color', profile / 'compact-color.json', [profile / 'profile.c'],
             ['-DSCENE_PROFILE_ID="scene-profile-compact-color"'], False),
        ]
        with tempfile.TemporaryDirectory(prefix='badge-waterfall-sdk-') as temporary:
            tmp = Path(temporary)
            include = stage_sdk(runtime, producer, tmp)
            validator = tmp / 'validate-elf'
            loader = producer / 'lib/elf_loader'
            tests = producer / 'test/native_apps'
            subprocess.run([os.environ.get('CC', 'cc'), '-std=c11', '-Wall', '-Wextra', '-Werror',
                            '-I' + str(tests / 'stubs'), '-I' + str(loader / 'include'),
                            str(loader / 'src/esp_elf_validate.c'), str(tests / 'validate_test.c'),
                            '-o', str(validator)], check=True)
            for name, manifest, sources, flags, normalize in recipes:
                def make(destination):
                    return build(compiler, include, destination, read(manifest), sources, flags,
                                 normalize_relocations=normalize)
                receipt = make(output / name)
                if receipt['sha256'] != make(tmp / 'repeat' / name)['sha256']:
                    raise ValueError('Repeated package differs: ' + name)
                subprocess.run([str(validator), str(output / name / 'driver.elf')], check=True)
    finally:
        sys.path.pop(0)
