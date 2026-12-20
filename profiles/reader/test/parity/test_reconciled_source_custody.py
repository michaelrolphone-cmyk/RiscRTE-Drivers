"""Reviewed merges must preserve both source histories and remain fail-closed."""
import base64
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
import check_parity as parity


class GitFixture(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.git('init', '-q')
        self.git('config', 'user.name', 'Parity test')
        self.git('config', 'user.email', 'parity@example.invalid')

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.root), *args],
                                       text=True, stderr=subprocess.PIPE).strip()

    def commit(self):
        self.git('add', '.')
        self.git('commit', '-qm', 'fixture')
        return self.git('rev-parse', 'HEAD')


class ReconciliationTests(GitFixture):
    def setUp(self):
        super().setUp()
        self.path = 'Drivers/sample'
        self.driver = self.root / self.path
        self.driver.mkdir(parents=True)
        self.lines = [f'int value_{number} = 0;\n' for number in range(12)]
        (self.driver / 'driver.c').write_text(''.join(self.lines))
        (self.driver / 'manifest.json').write_text(json.dumps({'id': 'sample', 'version': '1.0.0'}))
        self.base_commit = self.commit()
        self.base_tree = self.git('rev-parse', self.base_commit + ':' + self.path)
        local = self.lines.copy(); local[1] = 'int value_1 = 42;\n'
        (self.driver / 'driver.c').write_text(''.join(local))
        (self.driver / 'native.h').write_text('preserved native lifecycle\n')
        self.local_commit = self.commit()
        self.local_tree = self.git('rev-parse', self.local_commit + ':' + self.path)
        upstream = self.lines.copy(); upstream[10] = 'int value_10 = 81;\n'
        (self.driver / 'driver.c').write_text(''.join(upstream))
        (self.driver / 'native.h').unlink()
        (self.driver / 'upstream.h').write_text('checked release policy\n')
        self.upstream_commit = self.commit()
        self.upstream_tree = self.git('rev-parse', self.upstream_commit + ':' + self.path)
        upstream[1] = local[1]
        (self.driver / 'driver.c').write_text(''.join(upstream))
        (self.driver / 'native.h').write_text('preserved native lifecycle\n')
        self.inventory = {'parity_source': {'repository': 'owner/reader',
                          'source_master_sha': self.upstream_commit},
                          'drivers': [{'id': 'sample', 'version': '1.0.0', 'source_path': self.path}]}
        self.trees = {'schema': 1, 'source_repository': 'owner/reader',
                      'source_master_sha': self.upstream_commit,
                      'drivers': {'sample': self.upstream_tree}}
        self.source = {'sample': {'id': 'sample', 'version': '1.0.0',
                                 'source_path': self.path, 'tree_sha': self.upstream_tree}}
        self.released = {'sample': {'id': 'sample', 'version': '1.0.0'}}
        self.records = [{'id': 'sample', 'source_path': self.path,
                         'upstream_commit': self.upstream_commit, 'upstream_tree': self.upstream_tree,
                         'local_commit': self.local_commit, 'local_tree': self.local_tree,
                         'merge_base_commit': self.base_commit, 'merge_base_tree': self.base_tree,
                         'reconciled_tree': parity.local_tree(self.driver),
                         'reason': 'Retain native lifecycle alongside upstream cleanup.'}]
        self.provider = parity.Source('owner/reader', self.root)

    def audit(self, head=None):
        return parity.validate(self.root, self.inventory, self.trees, self.source,
                               self.released, head or self.upstream_commit, 'b' * 40,
                               reconciliations=self.records, source_provider=self.provider)

    def test_clean_three_way_merge_preserves_both_sides_without_claiming_release_parity(self):
        report = self.audit()
        self.assertEqual(report['errors'], [])
        self.assertEqual(report['reconciled_count'], 1)
        self.assertEqual(report['drivers'][0]['state'], 'reconciled-local')
        self.assertFalse(report['drivers'][0]['upstream_parity'])
        self.assertFalse(report['drivers'][0]['release_qualified'])

    def test_actual_content_addition_deletion_and_mode_changes_fail(self):
        path = self.driver / 'native.h'; original = path.read_bytes()
        for mutation in ('content', 'add', 'delete', 'mode'):
            with self.subTest(mutation=mutation):
                if mutation == 'content': path.write_text('dropped local behavior\n')
                elif mutation == 'add': (self.driver / 'unexpected.h').write_text('new\n')
                elif mutation == 'delete': path.unlink()
                else: path.chmod(0o755)
                self.assertTrue(self.audit()['errors'])
                path.write_bytes(original); path.chmod(0o644)
                (self.driver / 'unexpected.h').unlink(missing_ok=True)

    def test_refreshing_only_merged_hash_cannot_bless_lost_local_behavior(self):
        (self.driver / 'native.h').unlink()
        self.records[0]['reconciled_tree'] = parity.local_tree(self.driver)
        with self.assertRaisesRegex(ValueError, 'merged tree mismatch'):
            self.audit()

    def test_unrelated_upstream_commit_keeps_review_valid_for_identical_driver_tree(self):
        tree = self.git('rev-parse', self.upstream_commit + '^{tree}')
        future = self.git('commit-tree', tree, '-p', self.upstream_commit, '-m', 'future upstream')
        report = self.audit(future)
        self.assertEqual(report['errors'], [])
        self.assertEqual(report['reconciled_count'], 1)
        self.assertEqual(report['source_commit'], future)

    def test_upstream_drift_and_version_inventory_checks_still_fail(self):
        self.source['sample']['tree_sha'] = 'c' * 40
        self.source['sample']['version'] = '1.1.0'
        self.released['sample']['version'] = '1.1.0'
        errors = self.audit()['errors']
        self.assertIn('sample: recorded source tree needs refresh', errors)
        self.assertIn('source version mismatch: sample', errors)
        self.assertIn('released version mismatch: sample', errors)

    def test_unknown_duplicate_malformed_and_unsafe_review_records_fail(self):
        original = copy.deepcopy(self.records)
        mutations = [('id', 'unknown'), ('source_path', 'Drivers/../outside'),
                     ('reason', ''), ('local_commit', 'main'), ('upstream_tree', None)]
        for key, value in mutations:
            self.records = copy.deepcopy(original); self.records[0][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.audit()
        self.records = original + copy.deepcopy(original)
        with self.assertRaisesRegex(ValueError, 'duplicate or unknown'):
            self.audit()

    def test_local_base_and_upstream_hashes_require_actual_commit_witnesses(self):
        for field in ('local_tree', 'merge_base_tree', 'upstream_tree'):
            old = self.records[0][field]; self.records[0][field] = 'd' * 40
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'provenance tree mismatch'):
                self.audit()
            self.records[0][field] = old
        self.records[0]['local_commit'] = 'e' * 40
        with self.assertRaises(subprocess.CalledProcessError):
            self.audit()

    def test_read_only_audit_does_not_touch_index_files_or_inventory(self):
        index = (self.root / '.git/index').read_bytes()
        status = self.git('status', '--porcelain', '--untracked-files=all')
        before = copy.deepcopy((self.inventory, self.trees, self.records))
        self.audit()
        self.assertEqual((self.root / '.git/index').read_bytes(), index)
        self.assertEqual(self.git('status', '--porcelain', '--untracked-files=all'), status)
        self.assertEqual((self.inventory, self.trees, self.records), before)

    def test_content_conflicts_require_real_resolution(self):
        (self.driver / 'driver.c').write_text('both sides replaced the same content\n')
        conflict = self.commit()
        conflicting_tree = self.git('rev-parse', conflict + ':' + self.path)
        with self.assertRaisesRegex(ValueError, 'content conflict'):
            parity.merge_source_trees(self.provider, self.provider, self.base_tree,
                                      self.local_tree, conflicting_tree)


class SharedCustodyTests(GitFixture):
    def setUp(self):
        super().setUp()
        for path in parity.SHARED_SOURCE_DIRS:
            folder = self.root / path; folder.mkdir(parents=True)
            (folder / 'shared.h').write_text('shared source\n')
        self.head = self.commit()
        self.records = [{'path': path, 'tree_sha': parity.local_tree(self.root / path),
                         'source_commit': self.head, 'reason': 'Exact shared support library.'}
                        for path in sorted(parity.SHARED_SOURCE_DIRS)]
        self.provider = parity.Source('owner/reader', self.root)

    def audit(self, head=None):
        origin = {'repository': 'owner/reader', 'source_master_sha': self.head}
        trees = {'source_repository': 'owner/reader', 'source_master_sha': self.head, 'drivers': {}}
        return parity.validate(self.root, {'parity_source': origin, 'drivers': []}, trees,
                               {}, {}, head or self.head, 'b' * 40,
                               shared_sources=self.records, source_provider=self.provider)

    def test_exact_shared_trees_are_accounted_without_package_or_release_claims(self):
        report = self.audit()
        self.assertEqual(report['errors'], [])
        self.assertEqual(len(report['shared_sources']), 3)
        self.assertTrue(all(row['upstream_parity'] for row in report['shared_sources']))
        self.assertTrue(all(not row['release_qualified'] for row in report['shared_sources']))

    def test_local_drift_and_refreshed_hash_cannot_replace_upstream_provenance(self):
        record = self.records[0]; path = self.root / record['path'] / 'shared.h'
        path.write_text('changed\n')
        self.assertIn('shared source local tree mismatch: ' + record['path'], self.audit()['errors'])
        record['tree_sha'] = parity.local_tree(path.parent)
        self.assertIn('shared source provenance tree mismatch: ' + record['path'], self.audit()['errors'])

    def test_live_upstream_shared_drift_is_not_hidden_by_old_record(self):
        record = self.records[0]; path = self.root / record['path'] / 'shared.h'
        path.write_text('upstream changed\n'); future = self.commit()
        path.write_text('shared source\n')
        self.assertIn('shared source upstream drift: ' + record['path'], self.audit(future)['errors'])

    def test_manifest_insertion_missing_shared_and_near_name_sibling_fail(self):
        record = self.records[0]
        manifest = self.root / record['path'] / 'manifest.json'; manifest.write_text('{}')
        self.assertIn('shared source directory became a package: ' + record['path'], self.audit()['errors'])
        manifest.unlink()
        (self.root / 'Drivers/common_extra').mkdir()
        self.assertIn('untracked local source directory: common_extra', self.audit()['errors'])
        self.records.pop()
        self.assertTrue(any('shared source inventory mismatch' in error for error in self.audit()['errors']))

    def test_unknown_duplicate_or_occupied_library_is_never_an_exemption(self):
        original = copy.deepcopy(self.records)
        self.records.append(copy.deepcopy(self.records[0]))
        with self.assertRaisesRegex(ValueError, 'duplicate shared'): self.audit()
        self.records = original; self.records[0]['path'] = 'Drivers/unknown'
        with self.assertRaisesRegex(ValueError, 'shared source path'): self.audit()


class SourceReadContracts(unittest.TestCase):
    def test_remote_tree_mapping_is_complete_and_rejects_symlinks_and_truncation(self):
        source = parity.Source('owner/reader')
        blob = parity.object_hash('blob', b'exact bytes\n')
        tree = parity.tree_from_entries({'nested/header.h': ('100644', blob)})
        payload = {'tree': [{'path': 'nested/header.h', 'mode': '100644',
                             'type': 'blob', 'sha': blob}]}
        with patch.object(source, 'api', return_value=payload):
            self.assertEqual(source.tree_files(tree), {'nested/header.h': ('100644', blob)})
        with patch.object(source, 'api', return_value=dict(payload, truncated=True)):
            with self.assertRaisesRegex(ValueError, 'truncated'): source.tree_files(tree)
        payload['tree'][0]['mode'] = '120000'
        with patch.object(source, 'api', return_value=payload):
            with self.assertRaisesRegex(ValueError, 'unsupported'): source.tree_files(tree)
        with patch.object(source, 'api', return_value={'tree': []}):
            with self.assertRaisesRegex(ValueError, 'incomplete'): source.tree_files(tree)

    def test_remote_blob_bytes_must_match_requested_object(self):
        source = parity.Source('owner/reader'); data = b'exact\x00bytes\xff'
        sha = parity.object_hash('blob', data)
        payload = {'encoding': 'base64', 'content': base64.b64encode(data).decode()}
        with patch.object(source, 'api', return_value=payload):
            self.assertEqual(source.blob(sha), data)
            with self.assertRaisesRegex(ValueError, 'blob hash mismatch'): source.blob('a' * 40)

    def test_current_inventory_loading_preserves_frozen_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); (root / 'manifest').mkdir()
            historical = {'drivers': [], 'parity_source': {'repository': 'old/repo'}}
            historical_trees = {'drivers': {}, 'source_repository': 'old/repo'}
            (root / 'manifest/released-drivers.json').write_text(json.dumps(historical))
            (root / 'manifest/source-trees.json').write_text(json.dumps(historical_trees))
            current = {'schema': 1, 'inventory': {'parity_source': {
                'source_master_sha': 'a' * 40, 'release_index_sha': 'b' * 40}},
                'source_trees': {}, 'reconciliations': [], 'shared_sources': []}
            path = root / 'manifest/current-source.json'; path.write_text(json.dumps(current))
            before = {p.name: p.read_bytes() for p in path.parent.iterdir()}
            loaded = parity.load_inventory(root)
            self.assertEqual(loaded[0], current['inventory']); self.assertEqual(loaded[-1], 'current')
            self.assertEqual(parity.load_inventory(root, historical=True)[:2], (historical, historical_trees))
            self.assertEqual({p.name: p.read_bytes() for p in path.parent.iterdir()}, before)
            current.pop('reconciliations'); path.write_text(json.dumps(current))
            with self.assertRaisesRegex(ValueError, 'schema'): parity.load_inventory(root)


if __name__ == '__main__':
    unittest.main()
