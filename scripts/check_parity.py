#!/usr/bin/env python3
"""Read-only parity gate for actual driver bytes and immutable upstream snapshots."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SHA = re.compile(r"[0-9a-f]{40}\Z")
# Exact upstream support libraries, never inferred from a missing manifest.
# storage_fatfs is compiled into T5/X4 SD providers; x4pro_board supplies their
# shared board/register headers. Each pinned tree must still lack a manifest.
SHARED_SOURCE_DIRS = frozenset({
    "Drivers/common", "Drivers/storage_fatfs", "Drivers/x4pro_board",
})
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+\Z")
DRIVER_PATH = re.compile(r'Drivers/[A-Za-z0-9_-]+\Z')
TREE_PATH = re.compile(r'[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*\Z')


def command(args):
    return subprocess.check_output(args, text=True, timeout=60)


def object_hash(kind, data):
    return hashlib.sha1(kind.encode() + b" " + str(len(data)).encode() + b"\0" + data).hexdigest()


def local_tree(path):
    """Hash actual files, including additions, deletions and executable modes.

    Never touch the Git index, ignore rules or object database. Symlinks and
    special files fail closed rather than traversing outside the source tree.
    """
    if path.is_symlink() or not path.is_dir():
        raise ValueError(f"not a regular source directory: {path}")
    entries = []
    for child in path.iterdir():
        mode = child.lstat().st_mode
        name = child.name.encode('utf-8')
        if stat.S_ISDIR(mode):
            digest = local_tree(child)
            entries.append((name + b'/', b'40000', name, digest))
        elif stat.S_ISREG(mode):
            digest = object_hash('blob', child.read_bytes())
            entries.append((name, b'100755' if mode & 0o111 else b'100644', name, digest))
        else:
            raise ValueError(f"unsupported source entry: {child}")
    data = b''.join(mode + b' ' + name + b'\0' + bytes.fromhex(digest)
                    for _, mode, name, digest in sorted(entries))
    return object_hash('tree', data)


class Source:
    def __init__(self, repository, reader=None):
        self.repository = repository
        self.reader = reader

    def api(self, path, ref=None):
        args = ['gh', 'api', '--method', 'GET', f'repos/{self.repository}/{path}']
        if ref:
            args += ['-f', f'ref={ref}']
        return json.loads(command(args))

    def git(self, *args):
        return command(['git', '-C', str(self.reader), *args])

    def resolve(self, ref):
        if self.reader:
            sha = self.git('rev-parse', '--verify', '--end-of-options', ref + '^{commit}').strip()
        else:
            sha = self.api('commits/' + ref)['sha']
        if not SHA.fullmatch(sha):
            raise ValueError('invalid resolved commit: ' + str(sha))
        return sha

    def read_json(self, path, sha):
        if self.reader:
            return json.loads(self.git('show', f'{sha}:{path}'))
        payload = self.api('contents/' + path, sha)
        if payload.get('type') != 'file' or payload.get('encoding') != 'base64':
            raise ValueError('expected JSON file: ' + path)
        return json.loads(base64.b64decode(payload['content']))

    def source_tree(self, path, sha):
        """Read one exact directory witness without resolving another branch."""
        if not isinstance(path, str) or not DRIVER_PATH.fullmatch(path) or not SHA.fullmatch(sha):
            raise ValueError('invalid source tree witness')
        if self.reader:
            return committed_tree(self.reader, sha, path)
        rows = [row for row in self.api('contents/Drivers', sha)
                if row.get('path') == path and row.get('type') == 'dir']
        if len(rows) != 1 or not SHA.fullmatch(rows[0].get('sha', '')):
            raise ValueError('missing source tree witness: ' + path)
        return rows[0]['sha']

    def tree_files(self, tree):
        """Return complete blob/mode maps; symlinks and truncated trees fail."""
        if not isinstance(tree, str) or not SHA.fullmatch(tree):
            raise ValueError('invalid source tree identity')
        if self.reader:
            rows = []
            for entry in self.git('ls-tree', '-r', '-z', tree).split('\0'):
                if not entry:
                    continue
                meta, path = entry.split('\t', 1)
                mode, kind, digest = meta.split()
                rows.append({'path': path, 'mode': mode, 'type': kind, 'sha': digest})
        else:
            payload = self.api('git/trees/' + tree + '?recursive=1')
            if payload.get('truncated'):
                raise ValueError('truncated reconciliation source tree')
            rows = payload['tree']
        files = {}
        for row in rows:
            path = row['path']
            if (not isinstance(path, str) or not TREE_PATH.fullmatch(path)
                    or any(part in ('.', '..') for part in path.split('/'))):
                raise ValueError('unsafe reconciliation source path: ' + str(path))
            if row['type'] == 'tree' and row['mode'] == '040000':
                continue
            if (row['type'] != 'blob' or row['mode'] not in ('100644', '100755')
                    or path in files or not SHA.fullmatch(row['sha'])):
                raise ValueError('unsupported reconciliation source entry: ' + path)
            files[path] = (row['mode'], row['sha'])
        if tree_from_entries(files) != tree:
            raise ValueError('incomplete reconciliation source tree: ' + tree)
        return files

    def blob(self, digest):
        if not isinstance(digest, str) or not SHA.fullmatch(digest):
            raise ValueError('invalid source blob identity')
        if self.reader:
            data = subprocess.check_output(['git', '-C', str(self.reader), 'cat-file', 'blob', digest],
                                           timeout=60)
        else:
            payload = self.api('git/blobs/' + digest)
            if payload.get('encoding') != 'base64':
                raise ValueError('unsupported reconciliation blob encoding')
            data = base64.b64decode(payload['content'])
        if object_hash('blob', data) != digest:
            raise ValueError('reconciliation blob hash mismatch')
        return data

    def driver_dirs(self, sha):
        if self.reader:
            rows = []
            for line in self.git('ls-tree', sha, 'Drivers/').splitlines():
                meta, path = line.split('\t', 1)
                _, kind, digest = meta.split()
                if kind == 'tree':
                    rows.append({'path': path, 'sha': digest})
        else:
            rows = [r for r in self.api('contents/Drivers', sha) if r['type'] == 'dir']
        result = []
        for row in rows:
            if row['path'] in SHARED_SOURCE_DIRS:
                # This exact documented support directory is not a package.
                # Inspect the resolved tree; never suppress a failed read/404.
                if self.reader:
                    names = [line.split('\t', 1)[1] for line in self.git('ls-tree', row['sha']).splitlines()]
                else:
                    tree = self.api('git/trees/' + row['sha'])
                    if tree.get('truncated'): raise ValueError('truncated shared source tree')
                    names = [entry['path'] for entry in tree['tree']]
                if 'manifest.json' in names:
                    raise ValueError('shared source directory became a package: ' + row['path'])
                continue
            result.append(row)
        return result


def unique(rows, context):
    result = {}
    for row in rows:
        identity, version = row.get('id'), row.get('version')
        if not isinstance(identity, str) or not identity or not isinstance(version, str) or not VERSION.fullmatch(version):
            raise ValueError(f'invalid identity/version in {context}')
        if identity in result:
            raise ValueError(f'duplicate {context} driver id {identity}')
        result[identity] = row
    return result


def snapshot(source, source_ref, release_ref, release_path):
    # Resolve both branches exactly once. Every subsequent read uses these SHAs.
    head, release = source.resolve(source_ref), source.resolve(release_ref)
    released = unique(source.read_json(release_path, release)['drivers'], 'upstream released')
    rows = []
    for entry in source.driver_dirs(head):
        manifest = source.read_json(entry['path'] + '/manifest.json', head)
        rows.append(dict(manifest, source_path=entry['path'], tree_sha=entry['sha']))
    return head, release, unique(rows, 'upstream source'), released


def classify(base, local, upstream):
    if local == upstream:
        return 'unchanged' if local == base else 'converged'
    if local == base:
        return 'upstream-only'
    if upstream == base:
        return 'external-only'
    return 'conflict'


def committed_tree(root, commit, path):
    """Resolve a full immutable commit and its directory; never write Git state."""
    if (not isinstance(commit, str) or not SHA.fullmatch(commit)
            or not isinstance(path, str) or not DRIVER_PATH.fullmatch(path)):
        raise ValueError('invalid committed tree witness')
    resolved = command(['git', '-C', str(root), 'rev-parse', '--verify',
                        '--end-of-options', commit + '^{commit}']).strip()
    tree = command(['git', '-C', str(root), 'rev-parse', '--verify',
                    '--end-of-options', commit + ':' + path]).strip()
    kind = command(['git', '-C', str(root), 'cat-file', '-t', tree]).strip()
    if resolved != commit or kind != 'tree' or not SHA.fullmatch(tree):
        raise ValueError('invalid committed source tree: ' + path)
    return tree


def tree_from_entries(files):
    """Hash a virtual Git tree using exact blob identities and executable modes."""
    tree = {}
    for path, entry in files.items():
        parent = tree
        parts = path.split('/')
        for part in parts[:-1]:
            child = parent.setdefault(part, {})
            if not isinstance(child, dict):
                raise ValueError('source file/directory collision: ' + path)
            parent = child
        if parts[-1] in parent:
            raise ValueError('source file/directory collision: ' + path)
        parent[parts[-1]] = entry

    def digest(node):
        rows = []
        for name, entry in node.items():
            encoded = name.encode('utf-8')
            if isinstance(entry, dict):
                rows.append((encoded + b'/', b'40000', encoded, digest(entry)))
            else:
                mode, sha = entry
                rows.append((encoded, mode.encode('ascii'), encoded, sha))
        data = b''.join(mode + b' ' + name + b'\0' + bytes.fromhex(sha)
                        for _, mode, name, sha in sorted(rows))
        return object_hash('tree', data)
    return digest(tree)


def merge_source_trees(upstream, local, base_tree, local_tree_sha, upstream_tree):
    """Reconstruct a clean three-way merge without touching either repository.

    Entire unchanged blobs are selected by identity. Only a blob changed on
    both sides needs bytes and a temporary merge-file invocation. Conflicts,
    delete/modify collisions and unsupported file modes require explicit repair.
    """
    base = upstream.tree_files(base_tree)
    ours = local.tree_files(local_tree_sha)
    theirs = upstream.tree_files(upstream_tree)
    merged = {}
    for path in sorted(set(base) | set(ours) | set(theirs)):
        before, left, right = base.get(path), ours.get(path), theirs.get(path)
        if left == right:
            entry = left
        elif left == before:
            entry = right
        elif right == before:
            entry = left
        elif before is None or left is None or right is None:
            raise ValueError('unresolved reconciliation add/delete conflict: ' + path)
        else:
            if left[0] == right[0] or right[0] == before[0]:
                mode = left[0]
            elif left[0] == before[0]:
                mode = right[0]
            else:
                raise ValueError('unresolved reconciliation mode conflict: ' + path)
            if left[1] == right[1] or right[1] == before[1]:
                blob = left[1]
            elif left[1] == before[1]:
                blob = right[1]
            else:
                with tempfile.TemporaryDirectory(prefix='driver-source-merge-') as temporary:
                    folder = Path(temporary)
                    for name, contents in (('local', local.blob(left[1])),
                                           ('base', upstream.blob(before[1])),
                                           ('upstream', upstream.blob(right[1]))):
                        (folder / name).write_bytes(contents)
                    result = subprocess.run(['git', 'merge-file', '-p', str(folder / 'local'),
                                             str(folder / 'base'), str(folder / 'upstream')],
                                            capture_output=True, timeout=60)
                    if result.returncode:
                        raise ValueError('unresolved reconciliation content conflict: ' + path)
                    blob = object_hash('blob', result.stdout)
            entry = (mode, blob)
        if entry is not None:
            merged[path] = entry
    return tree_from_entries(merged)


def load_inventory(root, historical=False):
    """Keep current source custody separate from immutable release inventories."""
    path = root / 'manifest/current-source.json'
    if path.is_symlink():
        raise ValueError('symlink current source inventory')
    if historical or not path.exists():
        inventory = json.loads((root / 'manifest/released-drivers.json').read_text())
        trees = json.loads((root / 'manifest/source-trees.json').read_text())
        return inventory, trees, None, None, 'historical'
    document = json.loads(path.read_text())
    if (not isinstance(document, dict) or document.get('schema') != 1
            or not isinstance(document.get('inventory'), dict)
            or not isinstance(document.get('source_trees'), dict)
            or not isinstance(document.get('reconciliations'), list)
            or not isinstance(document.get('shared_sources'), list)):
        raise ValueError('invalid current source inventory schema')
    origin = document['inventory'].get('parity_source', {})
    if any(not isinstance(origin.get(key), str) or not SHA.fullmatch(origin[key])
           for key in ('source_master_sha', 'release_index_sha')):
        raise ValueError('current source inventory requires immutable snapshot pins')
    return (document['inventory'], document['source_trees'],
            document['reconciliations'], document['shared_sources'], 'current')


def validate_reconciliations(root, records, entries, source, trees, provider):
    """Admit only exact reviewed overlays with real local and base witnesses.

    The reviewed tree must also equal a reproducible clean three-way merge;
    refreshing a hash alone cannot bless dropped local fixes. This is neither
    upstream byte parity nor binary qualification. New upstream source trees
    require renewed review; unrelated commits with identical trees do not.
    """
    if records is None:
        return {}
    if not isinstance(records, list):
        raise ValueError('invalid reconciliation records')
    result, paths = {}, set()
    sha_fields = ('upstream_commit', 'upstream_tree', 'local_commit', 'local_tree',
                  'merge_base_commit', 'merge_base_tree', 'reconciled_tree')
    for record in records:
        if not isinstance(record, dict):
            raise ValueError('invalid reconciliation record')
        identity, path = record.get('id'), record.get('source_path')
        if (not isinstance(identity, str) or identity in result
                or identity not in entries or identity not in source
                or identity not in trees['drivers']):
            raise ValueError('duplicate or unknown reconciliation identity: ' + str(identity))
        if (not isinstance(path, str) or not DRIVER_PATH.fullmatch(path)
                or path in paths or path != entries[identity].get('source_path')
                or path != source[identity].get('source_path')):
            raise ValueError('invalid reconciliation source path: ' + identity)
        if (any(not isinstance(record.get(key), str) or not SHA.fullmatch(record[key])
                for key in sha_fields)
                or not isinstance(record.get('reason'), str) or not record['reason'].strip()):
            raise ValueError('invalid reconciliation provenance: ' + identity)
        if committed_tree(root, record['local_commit'], path) != record['local_tree']:
            raise ValueError('reconciliation local provenance tree mismatch: ' + identity)
        if provider is None:
            raise ValueError('reconciliation requires source provenance verification')
        if provider.source_tree(path, record['merge_base_commit']) != record['merge_base_tree']:
            raise ValueError('reconciliation merge-base provenance tree mismatch: ' + identity)
        if provider.source_tree(path, record['upstream_commit']) != record['upstream_tree']:
            raise ValueError('reconciliation upstream provenance tree mismatch: ' + identity)
        reconstructed = merge_source_trees(provider, Source('local', root),
                                           record['merge_base_tree'], record['local_tree'],
                                           record['upstream_tree'])
        if reconstructed != record['reconciled_tree']:
            raise ValueError('reconciliation merged tree mismatch: ' + identity)
        result[identity] = record
        paths.add(path)
    return result


def validate_shared(root, records, occupied_paths, provider, head):
    """Account for each exact support library against pinned and live trees."""
    if records is None:
        return [], []
    if not isinstance(records, list):
        raise ValueError('invalid shared source records')
    paths, rows, errors = set(), [], []
    for record in records:
        if not isinstance(record, dict):
            raise ValueError('invalid shared source record')
        path = record.get('path')
        if not isinstance(path, str) or path not in SHARED_SOURCE_DIRS or path in paths or path in occupied_paths:
            raise ValueError('invalid or duplicate shared source path: ' + str(path))
        if (any(not isinstance(record.get(key), str) or not SHA.fullmatch(record[key])
                for key in ('tree_sha', 'source_commit'))
                or not isinstance(record.get('reason'), str) or not record['reason'].strip()):
            raise ValueError('invalid shared source provenance: ' + path)
        if provider is None:
            raise ValueError('shared source requires upstream verification')
        pinned = provider.source_tree(path, record['source_commit'])
        live = pinned if record['source_commit'] == head else provider.source_tree(path, head)
        actual = local_tree(root / path)
        if pinned != record['tree_sha']:
            errors.append('shared source provenance tree mismatch: ' + path)
        if actual != record['tree_sha']:
            errors.append('shared source local tree mismatch: ' + path)
        if live != record['tree_sha']:
            errors.append('shared source upstream drift: ' + path)
        if (root / path / 'manifest.json').exists():
            errors.append('shared source directory became a package: ' + path)
        rows.append({'path': path, 'local_tree': actual, 'recorded_tree': record['tree_sha'],
                     'upstream_tree': live, 'source_commit': record['source_commit'],
                     'state': 'shared-source', 'upstream_parity': actual == pinned == live,
                     'release_qualified': False})
        paths.add(path)
    if paths != SHARED_SOURCE_DIRS:
        errors.append('shared source inventory mismatch: ' + ', '.join(sorted(SHARED_SOURCE_DIRS - paths)))
    return rows, errors


def load_custody(root):
    """Compose historical and later path declarations; validate them as one set.

    Historical declaration bytes are never rewritten. This loader grants no
    exemptions: validate_custody still checks all provenance, paths and identities.
    """
    sources = []
    found = False
    for relative in ('manifest/local-source-custody.json',
                     'qualification/local-source-custody.json'):
        path = root / relative
        if path.is_symlink():
            raise ValueError('symlink local source custody file: ' + relative)
        if not path.exists():
            continue
        document = json.loads(path.read_text())
        if (not isinstance(document, dict) or document.get('schema') != 1
                or not isinstance(document.get('sources'), list)):
            raise ValueError('invalid local source custody schema: ' + relative)
        sources.extend(document['sources'])
        found = True
    return {'schema': 1, 'sources': sources} if found else None


def validate_custody(root, custody, occupied_paths, package_ids):
    """Validate local-only custody without claiming upstream or release parity.

    Path-scoped candidates may share an existing package ID, but must explicitly
    name it. Support directories must remain manifestless. Every record pins the
    entire actual tree, including modes; unknown siblings remain untracked.
    """
    if custody is None:
        return [], []
    if not isinstance(custody, dict) or custody.get('schema') != 1 or not isinstance(custody.get('sources'), list):
        raise ValueError('invalid local source custody schema')
    paths, identities, rows, errors = set(occupied_paths), set(package_ids), [], []
    for entry in custody['sources']:
        if not isinstance(entry, dict):
            raise ValueError('invalid local source custody record')
        path, kind = entry.get('path'), entry.get('kind')
        if not isinstance(path, str) or not re.fullmatch(r'Drivers/[A-Za-z0-9_-]+', path) or path in paths:
            raise ValueError('invalid or duplicate local custody path: ' + str(path))
        paths.add(path)
        if kind not in ('support', 'adapter', 'candidate'):
            raise ValueError('invalid local custody kind: ' + path)
        provenance = entry.get('provenance', {})
        if (not isinstance(provenance, dict)
                or not isinstance(provenance.get('repository'), str)
                or not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', provenance['repository'])
                or not isinstance(provenance.get('commit'), str)
                or not SHA.fullmatch(provenance['commit'])
                or not isinstance(provenance.get('path'), str)
                or not DRIVER_PATH.fullmatch(provenance['path'])
                or not isinstance(entry.get('tree_sha'), str)
                or not SHA.fullmatch(entry['tree_sha'])):
            raise ValueError('invalid local custody provenance: ' + path)
        if provenance['repository'] != 'michaelrolphone-cmyk/RiscRTE-Drivers':
            raise ValueError('foreign local custody provenance: ' + path)
        # A preserved directory may move when upstream adopts its old path.
        # Its original path still has to resolve to the exact original tree.
        recorded = committed_tree(root, provenance['commit'], provenance['path'])
        if recorded != entry['tree_sha']:
            raise ValueError('local custody provenance tree mismatch: ' + path)
        actual = local_tree(root / path)
        if actual != entry['tree_sha']:
            errors.append('local source custody tree mismatch: ' + path)
        manifest_path = root / path / 'manifest.json'
        if kind == 'support':
            if manifest_path.exists() or any(k in entry for k in ('id', 'version', 'candidate_for')):
                errors.append('local support became a package: ' + path)
        else:
            identity, version = entry.get('id'), entry.get('version')
            if not isinstance(identity, str) or not identity or not isinstance(version, str) or not VERSION.fullmatch(version):
                raise ValueError('invalid local custody identity/version: ' + path)
            if kind == 'candidate':
                if entry.get('candidate_for') != identity or identity not in package_ids:
                    raise ValueError('invalid local candidate lineage: ' + path)
            elif identity in identities or 'candidate_for' in entry:
                raise ValueError('duplicate local adapter identity: ' + identity)
            identities.add(identity)
            manifest = json.loads(manifest_path.read_text())
            if manifest.get('id') != identity or manifest.get('version') != version:
                errors.append('local source custody manifest mismatch: ' + path)
        rows.append({'path': path, 'kind': kind, 'local_tree': actual,
                     'recorded_tree': entry['tree_sha'], 'provenance': provenance,
                     'state': 'local-custody', 'upstream_parity': False,
                     'release_qualified': False})
    return rows, errors


def validate(root, inventory, trees, source, released, head, release, custody=None,
             reconciliations=None, shared_sources=None, source_provider=None):
    entries = unique(inventory['drivers'] + inventory.get('source_only_drivers', []), 'local')
    local_released = unique(inventory['drivers'], 'local released')
    errors, rows, paths = [], [], set()
    local_paths = {}
    # A missing upstream identity does not make a declared local package unknown.
    # Register only valid, unique local paths; reconciliation below still fails
    # for every missing upstream or recorded-tree entry.
    for identity, entry in entries.items():
        path = entry.get('source_path', '')
        if not isinstance(path, str) or not re.fullmatch(r'Drivers/[A-Za-z0-9_-]+', path) or path in paths:
            errors.append(f'invalid or duplicate source path: {identity}')
            continue
        paths.add(path)
        local_paths[identity] = path
    origin = inventory['parity_source']
    if trees['source_repository'] != origin['repository']:
        errors.append('source-tree repository mismatch')
    if origin['source_master_sha'] != trees['source_master_sha']:
        errors.append('source/release recorded baseline mismatch')
    reconciled = validate_reconciliations(root, reconciliations, entries, source, trees, source_provider)
    for identity in sorted(set(released) | set(local_released)):
        if identity not in released or identity not in local_released:
            errors.append(f'released inventory mismatch: {identity}')
        elif released[identity]['version'] != local_released[identity]['version']:
            errors.append(f'released version mismatch: {identity}')
    for identity in sorted(set(entries) | set(source) | set(trees['drivers'])):
        if identity not in entries or identity not in source or identity not in trees['drivers']:
            errors.append(f'source inventory mismatch: {identity}')
            continue
        entry, upstream = entries[identity], source[identity]
        if identity not in local_paths:
            continue
        path = local_paths[identity]
        if path != upstream['source_path']:
            errors.append(f'source path mismatch: {identity}')
        if entry.get('source_version', entry['version']) != upstream['version']:
            errors.append(f'source version mismatch: {identity}')
        baseline = trees['drivers'][identity]
        actual = local_tree(root / path)
        state = classify(baseline, actual, upstream['tree_sha'])
        review = reconciled.get(identity)
        accepted = bool(review and review['upstream_tree'] == upstream['tree_sha'] == baseline
                        and review['reconciled_tree'] == actual)
        if accepted:
            state = 'reconciled-local'
        elif review:
            errors.append(identity + ': reconciliation needs review for actual source/upstream snapshot')
        rows.append({'id': identity, 'path': path, 'baseline_tree': baseline,
                     'local_tree': actual, 'upstream_tree': upstream['tree_sha'], 'state': state,
                     'upstream_parity': not accepted and actual == upstream['tree_sha'],
                     'release_qualified': False})
        if actual != upstream['tree_sha'] and not accepted:
            errors.append(f'{identity}: {state} source drift (preserve/reconcile local edits)')
        if baseline != upstream['tree_sha']:
            errors.append(f'{identity}: recorded source tree needs refresh')
    original = unique(inventory.get('original_drivers', []), 'original')
    for identity, entry in original.items():
        path = entry.get('source_path', '')
        if identity in entries or identity in source or not re.fullmatch(r'Drivers/[A-Za-z0-9_-]+', path) or path in paths:
            errors.append('invalid original driver identity/path: ' + identity)
            continue
        paths.add(path)
        manifest = json.loads((root / path / 'manifest.json').read_text())
        actual = local_tree(root / path)
        if manifest.get('id') != identity or manifest.get('version') != entry['version'] or manifest.get('status') != 'experimental-unpublished' or actual != entry.get('source_tree_sha'):
            errors.append('original driver custody mismatch: ' + identity)
        rows.append({'id':identity,'path':path,'local_tree':actual,'state':'original-experimental','upstream_tree':None})
    custody_rows, custody_errors = validate_custody(root, custody, paths, set(entries) | set(source) | set(original))
    errors.extend(custody_errors)
    paths.update(row['path'] for row in custody_rows)
    shared_rows, shared_errors = validate_shared(root, shared_sources, paths, source_provider, head)
    errors.extend(shared_errors)
    paths.update(row['path'] for row in shared_rows)
    for path in (root / 'Drivers').iterdir():
        if (path.is_dir() or path.is_symlink()) and 'Drivers/' + path.name not in paths:
            errors.append('untracked local source directory: ' + path.name)
    return {'source_repository': origin['repository'], 'source_commit': head,
            'release_index_commit': release, 'recorded_source_commit': trees['source_master_sha'],
            'released_count': len(released), 'source_count': len(source), 'original_count': len(original),
            'files_scope': 'actual driver/support directory bytes and modes; SDK/build/runtime excluded',
            'reconciled_count': sum(row['state'] == 'reconciled-local' for row in rows),
            'drivers': rows, 'local_sources': custody_rows, 'shared_sources': shared_rows, 'errors': errors}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reader', type=Path, help='Optional read-only local Reader Git checkout')
    parser.add_argument('--source-ref', default='master')
    parser.add_argument('--release-ref', help='Defaults to recorded release-index branch')
    parser.add_argument('--historical-inventory', action='store_true',
                        help='Audit against frozen historical inventories instead of current-source.json')
    parser.add_argument('--output', type=Path, help='Optional provenance/drift JSON report')
    args = parser.parse_args()
    try:
        inventory, trees, reconciliations, shared, inventory_kind = load_inventory(ROOT, args.historical_inventory)
        origin = inventory['parity_source']
        provider = Source(origin['repository'], args.reader)
        head, release, source, released = snapshot(provider,
            args.source_ref, args.release_ref or origin['branch'], origin['path'])
        report = validate(ROOT, inventory, trees, source, released, head, release, load_custody(ROOT),
                          reconciliations, shared, provider)
        report['inventory_kind'] = inventory_kind
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        print(f'driver parity failed: {exc}', file=sys.stderr)
        return 1
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + '\n')
    if report['errors']:
        print('\n'.join(report['errors']), file=sys.stderr)
        return 1
    print(f"driver source custody OK: {report['released_count']} released identities, "
          f"{report['source_count']} source trees, {report['reconciled_count']} reviewed local reconciliations; "
          f"master {head}, release-index {release}; release bytes are qualified separately")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
