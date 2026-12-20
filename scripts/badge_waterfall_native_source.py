"""Stage and audit an explicit Badge Waterfall native qualification checkout.

This produces offline link evidence, not a package, deployment or device update.
"""
import hashlib
import re
import struct
import subprocess
from pathlib import Path

from badge_shared_waterfall import RUNTIME_CONTRACT, sha
from badge_waterfall_runtime_contract import BASELINE, TREE, SDK, CPP, HEADER, derive, git

DERIVED = {
    SDK: 'f06d928369523aa72a4f60fc5b527f5f3c3f3d5c138bc9c8b7576ba8f53835c0',
    CPP: '814f71750a95293003e4b48174bb8b9d19d17b99c5ad5e8fe3fb3ef10c2709be',
    HEADER: '84b184abcdfbbbd5b3e61f7c0490ad0d50246b8868a4a1b6071f05981de988dc',
}


def audit(runtime):
    if (git(runtime, 'rev-parse', 'HEAD') != BASELINE or
            git(runtime, 'rev-parse', 'HEAD^{tree}') != TREE):
        raise ValueError('Unexpected native-composite base')
    status = subprocess.check_output([
        'git', '-C', str(runtime), 'status', '--porcelain=v1', '-z',
        '--untracked-files=all', '--ignored=matching'], text=True)
    if {entry for entry in status.split('\0') if entry} != {' M ' + name for name in DERIVED}:
        raise ValueError('Unexpected staged native source delta: ' + repr(status))
    for name, expected in DERIVED.items():
        if sha(runtime / name) != expected:
            raise ValueError('Native-composite content drift: ' + name)


def stage(runtime, contract, destination):
    sources = derive(runtime, contract, {})
    if {name: hashlib.sha256(raw).hexdigest() for name, raw in sources.items()} != DERIVED:
        raise ValueError('Derived bytes differ from qualified hosted source')
    subprocess.run(['git', 'clone', '--quiet', '--shared', '--no-checkout',
                    str(runtime), str(destination)], check=True)
    subprocess.run(['git', '-C', str(destination), 'checkout', '--quiet', '--detach', BASELINE],
                   check=True)
    if git(destination, 'status', '--porcelain') or git(destination, 'rev-parse', 'HEAD^{tree}') != TREE:
        raise ValueError('Expected a clean exact native staging tree')
    for name, raw in sources.items():
        (destination / name).write_bytes(raw)
    audit(destination)
    return {'baseline_commit': BASELINE, 'baseline_tree': TREE, 'core_contract': RUNTIME_CONTRACT,
            'staged_sha256': DERIVED, 'field_image': False, 'hardware_qualified': False}


def api_table(path):
    from elftools.elf.elffile import ELFFile

    with Path(path).open('rb') as stream:
        elf = ELFFile(stream)
        if elf.elfclass != 32 or not elf.little_endian or elf.header.e_machine != 'EM_XTENSA':
            raise ValueError('Expected a linked native little-endian Xtensa image')
        symbols = elf.get_section_by_name('.symtab')
        if symbols is None:
            raise ValueError('Missing native symbol table')
        matches = [s for s in symbols.iter_symbols()
                   if re.fullmatch(r'_ZZ20risc_runtime_get_apiE3api(?:\..*)?', s.name)
                   and s['st_info']['type'] == 'STT_OBJECT' and isinstance(s['st_shndx'], int)]
        if len(matches) != 1:
            raise ValueError('Expected one linked Runtime API object')
        table = matches[0]
        section = elf.get_section(table['st_shndx'])
        offset = table['st_value'] - section['sh_addr']
        size = table['st_size']
        raw = section.data()[offset:offset + size]
        if offset < 0 or len(raw) != size or size < 12 or size % 4:
            raise ValueError('Malformed native Runtime API object')
        version, advertised = struct.unpack_from('<II', raw)
        if version != 1 or advertised != size:
            raise ValueError('Native Runtime API size is not advertised')
        pointer = struct.unpack_from('<I', raw, size - 4)[0]
        executable = any(s['p_type'] == 'PT_LOAD' and bool(s['p_flags'] & 1)
                         and s['p_vaddr'] <= pointer < s['p_vaddr'] + s['p_filesz']
                         for s in elf.iter_segments())
        if not pointer or not executable:
            raise ValueError('Native Runtime suffix is not executable')
        return {'size': size, 'last_slot_address': pointer, 'elf_sha256': sha(Path(path))}


def compare_api(base, candidate):
    stock, staged = api_table(base), api_table(candidate)
    if staged['size'] != stock['size'] + 4:
        raise ValueError('Expected exactly one appended native Runtime API slot')
    return {'stock_api': stock, 'staged_api': staged, 'appended_slots': 1,
            'linked_suffix_executable': True, 'target_instruction_execution': False}
