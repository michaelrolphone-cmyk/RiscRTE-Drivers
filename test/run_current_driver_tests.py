#!/usr/bin/env python3
"""Run the Reader implementation against its own ABI and source profile."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from reader_profile import run_tool

if __name__ == '__main__':
    raise SystemExit(run_tool('test/run_current_driver_tests.py', None))
