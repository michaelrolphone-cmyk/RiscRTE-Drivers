"""Compose the Reader build from shared files and the reviewed source differences."""
import argparse
import json
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile

from check_parity import local_tree, validate_custody, load_custody

ROOT = Path(__file__).resolve().parents[1]
NATIVE = 'dea94dd906853404b22251c24f321cbd6d58ddd9'
READER = '48e12e91cd79f409502a6bb22512b856343e07e4'


def entries(root, commit):
    listing = subprocess.check_output(['git', '-C', root, 'ls-tree', '-r', '-z', commit])
    result = {}
    for row in listing.split(b'\0'):
        if not row:
            continue
        meta, path = row.decode().split('\t', 1)
        mode, kind, sha = meta.split()
        if kind != 'blob' or mode not in ('100644', '100755'):
            raise ValueError('Unsupported profile input: ' + path)
        if not path.startswith('.github/'):
            result[path] = (mode, sha)
    return result


def verify_native(root):
    # Check all native-only paths as well as those superseded in the Reader view.
    # Exact tree witnesses include ignored additions, executable bits and deletions.
    witnesses = {}
    for path in ('Drivers', 'sdk', 'manifest', 'qualification'):
        pinned = subprocess.check_output(['git', '-C', root, 'rev-parse', NATIVE + ':' + path],
                                         text=True).strip()
        if local_tree(root / path) != pinned:
            raise ValueError('Native profile source drift: ' + path)
        witnesses[path] = pinned
    inventory = json.loads((root / 'manifest/released-drivers.json').read_text())
    rows = [entry for group in ('drivers', 'source_only_drivers', 'original_drivers')
            for entry in inventory[group]]
    custody, errors = validate_custody(root, load_custody(root),
                                       {r['source_path'] for r in rows}, {r['id'] for r in rows})
    if errors:
        raise ValueError(', '.join(errors))
    return {'commit': NATIVE, 'trees': witnesses, 'local_sources': custody,
            'upstream_parity': False, 'release_qualified': False}


def sources(root, native, reader):
    overlay = root / 'profiles/reader'
    if (root / 'profiles').is_symlink() or overlay.is_symlink():
        raise ValueError('Profile directory must not be a symlink')
    expected = {path for path, blob in reader.items() if native.get(path) != blob}
    actual = set()
    for member in overlay.rglob('*'):
        if member.is_symlink():
            raise ValueError('Symlink in Reader profile: ' + str(member))
        if not member.is_dir():
            actual.add(member.relative_to(overlay).as_posix())
    if expected != actual:
        raise ValueError('Reader profile input mismatch: ' + str(sorted(expected ^ actual)))
    for path, (mode, _) in reader.items():
        base = overlay if path in expected else root
        source = base / path
        bits = source.lstat().st_mode
        if (not stat.S_ISREG(bits) or source.resolve() != source
                or bool(bits & 0o111) != (mode == '100755')):
            raise ValueError('Invalid Reader profile member: ' + path)
        yield path, source


def prepare(output, root=ROOT):
    if output.exists() or output.is_symlink():
        raise ValueError('Profile destination must be new: ' + str(output))
    receipt = verify_native(root)
    members = list(sources(root, entries(root, NATIVE), entries(root, READER)))
    # The local clone supplies immutable historical Git witnesses only. Every
    # compiled or audited file comes from the actual working tree, never a reset.
    subprocess.run(['git', 'clone', '--quiet', '--shared', '--no-checkout', str(root),
                    str(output)], check=True)
    for path, source in members:
        dest = output / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)
        shutil.copymode(source, dest)
    return receipt


def run_tool(script, output=None):
    """Keep existing Reader build/test entry points and output locations."""
    with tempfile.TemporaryDirectory() as temp:
        checkout = Path(temp) / 'reader'
        prepare(checkout)
        args = [sys.executable, str(checkout / script)]
        if output:
            args.extend(['--output', str(ROOT / output)])
        return subprocess.call([*args, *sys.argv[1:]])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    prepare(parser.parse_args().output)
