"""Exact retained local trees remain separate from current upstream packages."""
import copy
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
import check_parity as parity


class LocalCustodyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(); self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.git('init', '-q')
        self.records = []
        for name, kind, identity in (('support', 'support', None),
                                     ('adapter', 'adapter', 'local-adapter'),
                                     ('candidate', 'candidate', 'sample')):
            path = self.root / 'Drivers' / name; path.mkdir(parents=True)
            (path / 'driver.c').write_text(name + ' source\n')
            entry = {'path': 'Drivers/' + name, 'kind': kind}
            if identity:
                (path / 'manifest.json').write_text(json.dumps({'id': identity, 'version': '0.1.0'}))
                entry.update(id=identity, version='0.1.0')
                if kind == 'candidate': entry['candidate_for'] = identity
            entry['tree_sha'] = parity.local_tree(path)
            self.records.append(entry)
        self.git('add', '.')
        self.git('-c', 'user.name=Parity test', '-c', 'user.email=parity@example.invalid',
                 'commit', '-qm', 'original local source')
        self.pin = self.git('rev-parse', 'HEAD')
        for entry in self.records:
            entry['provenance'] = {'repository': 'michaelrolphone-cmyk/RiscRTE-Drivers',
                                   'commit': self.pin, 'path': entry['path']}
        shutil.move(self.root / 'Drivers/adapter', self.root / 'Drivers/relocated_adapter')
        self.records[1]['path'] = 'Drivers/relocated_adapter'
        self.custody = {'schema': 1, 'sources': self.records}

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.root), *args],
                                       text=True, stderr=subprocess.PIPE).strip()

    def audit(self):
        return parity.validate_custody(self.root, self.custody, set(), {'sample'})

    def test_relocated_bytes_keep_exact_original_commit_and_path_witness(self):
        rows, errors = self.audit()
        self.assertEqual(errors, [])
        self.assertEqual(rows[1]['path'], 'Drivers/relocated_adapter')
        self.assertEqual(rows[1]['provenance']['path'], 'Drivers/adapter')
        self.assertTrue(all(not row['upstream_parity'] and not row['release_qualified'] for row in rows))

    def test_current_bytes_and_modes_are_checked_for_every_retained_directory(self):
        for entry in self.records:
            path = self.root / entry['path'] / 'driver.c'; original = path.read_bytes()
            for mutation in ('content', 'delete', 'add', 'mode'):
                with self.subTest(path=entry['path'], mutation=mutation):
                    if mutation == 'content': path.write_text('changed\n')
                    elif mutation == 'delete': path.unlink()
                    elif mutation == 'add': (path.parent / 'unexpected').write_text('extra')
                    else: path.chmod(0o755)
                    self.assertIn('local source custody tree mismatch: ' + entry['path'], self.audit()[1])
                    path.write_bytes(original); path.chmod(0o644)
                    (path.parent / 'unexpected').unlink(missing_ok=True)

    def test_refreshed_hash_cannot_rewrite_actual_commit_provenance(self):
        entry = self.records[1]
        (self.root / entry['path'] / 'driver.c').write_text('tampered\n')
        entry['tree_sha'] = parity.local_tree(self.root / entry['path'])
        with self.assertRaisesRegex(ValueError, 'provenance tree mismatch'): self.audit()

    def test_duplicate_occupied_or_unsafe_paths_fail(self):
        original = copy.deepcopy(self.custody)
        for field, value in (('path', 'Drivers/../escape'), ('path', '/tmp/outside')):
            self.custody = copy.deepcopy(original); self.custody['sources'][0][field] = value
            with self.assertRaises(ValueError): self.audit()
        self.custody = copy.deepcopy(original)
        self.custody['sources'][0]['provenance']['path'] = 'Drivers/../outside'
        with self.assertRaisesRegex(ValueError, 'provenance'): self.audit()
        self.custody = original; self.custody['sources'].append(copy.deepcopy(self.records[0]))
        with self.assertRaisesRegex(ValueError, 'duplicate'): self.audit()
        self.custody['sources'].pop()
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            parity.validate_custody(self.root, self.custody, {'Drivers/support'}, {'sample'})

    def test_foreign_missing_and_wrong_original_paths_are_rejected(self):
        provenance = self.records[1]['provenance']; original = copy.deepcopy(provenance)
        provenance['repository'] = 'foreign/repo'
        with self.assertRaisesRegex(ValueError, 'foreign'): self.audit()
        provenance.update(original); provenance['path'] = 'Drivers/candidate'
        with self.assertRaisesRegex(ValueError, 'provenance tree mismatch'): self.audit()
        provenance.update(original); provenance['commit'] = 'a' * 40
        with self.assertRaises(subprocess.CalledProcessError): self.audit()

    def test_support_cannot_become_package_and_adapter_cannot_shadow_upstream(self):
        (self.root / 'Drivers/support/manifest.json').write_text('{}')
        self.assertIn('local support became a package: Drivers/support', self.audit()[1])
        (self.root / 'Drivers/support/manifest.json').unlink()
        self.records[1]['id'] = 'sample'
        with self.assertRaisesRegex(ValueError, 'duplicate local adapter'): self.audit()

    def test_candidate_requires_explicit_lineage_and_unknown_sibling_stays_untracked(self):
        self.records[2]['candidate_for'] = 'wrong'
        with self.assertRaisesRegex(ValueError, 'lineage'): self.audit()
        self.records[2]['candidate_for'] = 'sample'
        (self.root / 'Drivers/support_extra').mkdir()
        # Give this local-only fixture a candidate identity without another package.
        self.records[2]['kind'] = 'adapter'; self.records[2].pop('candidate_for')
        inventory = {'drivers': [], 'parity_source': {'repository': 'owner/reader', 'source_master_sha': self.pin}}
        trees = {'drivers': {}, 'source_repository': 'owner/reader', 'source_master_sha': self.pin}
        report = parity.validate(self.root, inventory, trees, {}, {}, self.pin, 'b' * 40, self.custody)
        self.assertEqual(report['errors'], ['untracked local source directory: support_extra'])

    def test_symlink_custody_source_is_rejected(self):
        path = self.root / self.records[0]['path']
        shutil.rmtree(path)
        path.symlink_to(self.root / 'Drivers/candidate', target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'not a regular source directory'): self.audit()


if __name__ == '__main__':
    unittest.main()
