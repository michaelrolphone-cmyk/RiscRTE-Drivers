"""Use the exact Core Runtime contract in the recovered Badge launcher host test.
The host staging layout is not a native source tree. Only the pure three-file
source derivation is shared with the separately audited native qualifier.
"""
import json
import re
import shutil
import subprocess

from badge_shared_waterfall import RUNTIME_CONTRACT, sha

BASELINE = '046f4c22b263739f3bf3f96f888617d72eb3d498'
TREE = '876d77de61b53c05343a1de754c32eb476c3ed3b'
SDK, CPP, HEADER = 'sdk/app/RiscRuntimeV1.h', 'src/bootstrap/Runtime.cpp', 'src/bootstrap/Runtime.h'
OLD_SDK = 'f1b59491473b268722306ce63a97228f90487493e13aa4f470b1ce0c864d4565'
CORE = {
    SDK: 'f06d928369523aa72a4f60fc5b527f5f3c3f3d5c138bc9c8b7576ba8f53835c0',
    CPP: '52f053e22f657c475bcb3277013476c8ab9d1ef13127cc6b4e599370dd87a69e',
    HEADER: '3b7a64e575c91e3f2815c1fcfdda9c0d9de64564e38044ef78b5247370ef6b1b',
}


def git(root, *args):
    return subprocess.check_output(['git', '-C', str(root), *args], text=True).strip()


def once(text, before, after):
    if text.count(before) != 1:
        raise ValueError('Ambiguous Badge Runtime contract anchor: ' + before[:120])
    return text.replace(before, after, 1)


def derive(runtime, contract, inputs):
    if (git(runtime, 'rev-parse', 'HEAD') != BASELINE or
            git(runtime, 'rev-parse', 'HEAD^{tree}') != TREE or git(runtime, 'status', '--porcelain')):
        raise ValueError('Expected the exact recovered Badge Runtime tree')
    if git(contract, 'rev-parse', 'HEAD') != RUNTIME_CONTRACT or git(contract, 'status', '--porcelain'):
        raise ValueError('Expected the exact Core Runtime contract')
    for name, expected in CORE.items():
        if sha(contract / name) != expected:
            raise ValueError('Core Runtime contract drift: ' + name)
        inputs[str(contract / name)] = expected
    if sha(runtime / SDK) != OLD_SDK:
        raise ValueError('Recovered Badge SDK does not match the exact canonical prefix')
    base_cpp, base_header, core_cpp = [(root / p).read_text() for root, p in (
        (runtime, CPP), (runtime, HEADER), (contract, CPP))]
    method = re.search(r'(?m)^bool Runtime::bootProviderAbsent\(const char\* capability\) const \{[\s\S]+?^\}\n', core_cpp)
    callback = re.search(r'(?m)^    \[\]\(const char\* cap\)\{[^\n]+->bootProviderAbsent\(cap\);\}', core_cpp)
    anchor = re.search(r'(?m)^    \[\]\(uint64_t token\)->int32_t\{[^\n]+sleepResume\(token\)[^\n]*\}\};$', base_cpp)
    declaration = '  bool bootProviderAbsent(const char*) const;'
    if not method or not callback or not anchor or (contract / HEADER).read_text().count(declaration) != 1:
        raise ValueError('Core/Badge Runtime sources are not append-compatible')
    if 'bootProviderAbsent' in base_cpp or 'bootProviderAbsent' in base_header:
        raise ValueError('Recovered Runtime already has a boot-provider query')
    hook = callback.group(0)
    if '!currentRuntime->observationCall()' in anchor.group(0):
        hook = hook.replace('currentRuntime && ', 'currentRuntime && !currentRuntime->observationCall() && ', 1)
    base_cpp = once(base_cpp, anchor.group(0), anchor.group(0)[:-2] + ',\n' + hook + '};')
    acquire = 'bool Runtime::acquire(const char* capability'
    base_cpp = once(base_cpp, acquire, method.group(0) + acquire)
    grant = '  bool acquire(const char*,uint32_t,uint64_t,risc_runtime_capability_v1*);'
    base_header = once(base_header, grant, grant + '\n' + declaration)

    return {SDK: (contract / SDK).read_bytes(), CPP: base_cpp.encode(), HEADER: base_header.encode()}


def stage(runtime, contract, destination, inputs):
    sources = derive(runtime, contract, inputs)
    destination.mkdir()
    for name in ('src', 'sdk'):
        shutil.copytree(runtime / name, destination / name, symlinks=True)
    for name in ('lib', 'test'):
        (destination / name).symlink_to(runtime / name, target_is_directory=True)
    for name, contents in sources.items():
        (destination / name).write_bytes(contents)
    receipt = {
        'host_only': True, 'field_image': False,
        'recovered_baseline': BASELINE, 'recovered_tree': TREE, 'core_contract': RUNTIME_CONTRACT,
        'files': {name: {'baseline_sha256': sha(runtime / name), 'core_sha256': expected,
                         'host_sha256': sha(destination / name)} for name, expected in CORE.items()},
    }
    for name in CORE:
        inputs[str(destination / name)] = receipt['files'][name]['host_sha256']
    print('BADGE WATERFALL RUNTIME CONTRACT ' + json.dumps(receipt, sort_keys=True), flush=True)
    return receipt
