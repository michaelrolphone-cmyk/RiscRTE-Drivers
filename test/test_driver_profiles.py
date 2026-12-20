"""Profile providers must preserve every reviewed head and verify actual working files."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import compose_driver_profile as profile


class DriverProfiles(unittest.TestCase):
    def test_original_heads_are_in_history(self):
        heads = json.loads((ROOT / "docs/consolidation/driver-heads.json").read_text())
        self.assertEqual(len(heads), 23)
        self.assertEqual((heads["12"], heads["26"], heads["46"]),
                         (profile.X4, profile.PERIPHERALS, profile.POINTS))
        for number, sha in heads.items():
            with self.subTest(pr=number):
                subprocess.run(["git", "merge-base", "--is-ancestor", sha, "HEAD"],
                               cwd=ROOT, check=True)

    def test_working_input_drift_mode_and_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp).resolve() / "source"
            path.write_bytes(b"input")
            digest = profile.git(ROOT, "hash-object", path).decode().strip()
            item = "100644", digest
            self.assertEqual(profile.verified(path, item), b"input")
            path.write_bytes(b"other")
            with self.assertRaisesRegex(ValueError, "changed"):
                profile.verified(path, item)
            path.chmod(0o755)
            with self.assertRaisesRegex(ValueError, "mode"):
                profile.verified(path, item)
            path.rename(path.with_suffix(".real"))
            path.symlink_to(path.with_suffix(".real"))
            with self.assertRaisesRegex(ValueError, "link"):
                profile.verified(path, item)

    def test_missing_or_surplus_overlay_is_rejected_before_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            overlay = root / "profiles/peripherals"
            overlay.mkdir(parents=True)
            expected = overlay / "expected"
            mapping = {"expected": (expected, ("100644", "missing"))}
            with patch.object(profile, "members", return_value=mapping):
                for present in (False, True):
                    if present:
                        expected.touch()
                        (overlay / "extra").touch()
                    with self.assertRaisesRegex(ValueError, "mismatch"):
                        profile.prepare("peripherals", root / "out", root)
                    self.assertFalse((root / "out").exists())
            with self.assertRaisesRegex(ValueError, "new destination"):
                profile.prepare("peripherals", root, root)


if __name__ == "__main__":
    unittest.main()
