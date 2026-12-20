"""Verify the current EPD producer stays isolated from the generic GCC 15 build."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import build_current_epd as epd


class EpdCompiler(unittest.TestCase):
    cc = "/reader/bin/xtensa-esp32s3-elf-gcc"

    def test_reject_ambient_or_wrong_target_compiler(self):
        for cc in ("", Path(self.cc).name, "/reader/bin/xtensa-esp32-elf-gcc"):
            with self.subTest(cc=cc), patch.dict(os.environ, NATIVE_DRIVER_CC=cc):
                with self.assertRaisesRegex(ValueError, "absolute Reader"):
                    epd.check_toolchain()

    @patch.dict(os.environ, NATIVE_DRIVER_CC=cc)
    def test_reject_generic_or_mixed_compiler(self):
        for versions in (["15.2.0"], ["14.2.0", "15.2.0"]):
            with patch.object(epd.subprocess, "check_output", side_effect=versions):
                with self.assertRaisesRegex(ValueError, "14.2.0"):
                    epd.check_toolchain()

    @patch.dict(os.environ, NATIVE_DRIVER_CC=cc)
    @patch.object(epd.subprocess, "check_output", return_value="14.2.0\n")
    def test_probe_both_reader_frontends(self, run):
        self.assertEqual(epd.check_toolchain(), "14.2.0")
        self.assertEqual(run.call_args_list, [
            call([self.cc, "-dumpfullversion"], text=True),
            call(["/reader/bin/xtensa-esp32s3-elf-g++", "-dumpfullversion"], text=True),
        ])
