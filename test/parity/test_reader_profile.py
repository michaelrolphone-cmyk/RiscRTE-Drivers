"""The Reader build must use the checkout, never silently fall back to Git."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
import reader_profile as profile
from check_parity import local_tree


class ReaderProfile(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def test_composed_source_sdk_inventories_and_tests_match_reviewed_trees(self):
        out = self.root / 'reader'
        receipt = profile.prepare(out)
        self.assertFalse(receipt['upstream_parity'])
        self.assertFalse(receipt['release_qualified'])
        self.assertEqual(receipt['commit'], profile.NATIVE)
        for path in ('Drivers', 'sdk', 'manifest', 'scripts', 'test', 'release', 'dist'):
            with self.subTest(path=path):
                expected = subprocess.check_output(['git', '-C', ROOT, 'rev-parse',
                                                    profile.READER + ':' + path], text=True)
                self.assertEqual(local_tree(out / path), expected.strip())
        with self.assertRaisesRegex(ValueError, 'destination must be new'):
            profile.prepare(out)

    def test_xinput_uses_the_same_discovery_only_fixture_with_both_sdks(self):
        out = self.root / 'reader'
        profile.prepare(out)
        fixture = Path('test/drivers/usb_xinput_gamepad_test.c')
        self.assertEqual((ROOT / fixture).read_bytes(), (out / fixture).read_bytes())
        for source in (ROOT, out):
            with self.subTest(source=source):
                executable = self.root / 'xinput-test'
                subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror',
                                '-I', 'sdk/driver', fixture, '-o', executable],
                               check=True, cwd=source)
                subprocess.run([executable], check=True)

    def test_share_only_identical_paths_and_consume_actual_overlay(self):
        (self.root / 'common').write_text('working copy')
        overlay = self.root / 'profiles/reader'
        overlay.mkdir(parents=True)
        changed = overlay / 'usb'
        changed.write_text('edited Reader bytes')
        (self.root / 'usb').write_text('native')
        native = {'common': ('100644', 'a'), 'usb': ('100644', 'b')}
        reader = {**native, 'usb': ('100644', 'c')}
        def select():
            return dict(profile.sources(self.root, native, reader))
        self.assertEqual(select()['common'], self.root / 'common')
        self.assertEqual(select()['usb'].read_text(), 'edited Reader bytes')
        changed.chmod(0o755)
        with self.assertRaisesRegex(ValueError, 'Invalid Reader'):
            select()
        changed.unlink()
        with self.assertRaisesRegex(ValueError, 'input mismatch'):
            select()
        changed.symlink_to(self.root / 'usb')
        with self.assertRaisesRegex(ValueError, 'Symlink'):
            select()
        changed.unlink()
        changed.write_text('restored')
        (overlay / 'common').write_text('undeclared override')
        with self.assertRaisesRegex(ValueError, 'input mismatch'):
            select()

    def test_native_drift_cannot_hide_behind_reader_profile(self):
        subprocess.run(['git', 'clone', '--quiet', '--shared', '--no-checkout',
                        str(ROOT), str(self.root / 'clone')], check=True)
        test_root = self.root / 'clone'
        (test_root / 'Drivers').mkdir()
        (test_root / 'Drivers/extra.c').write_text('unreviewed')
        with self.assertRaisesRegex(ValueError, 'Native profile source drift: Drivers'):
            profile.verify_native(test_root)
