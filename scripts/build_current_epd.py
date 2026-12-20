#!/usr/bin/env python3
"""Run the Reader implementation against its own ABI and source profile."""
from reader_profile import run_tool

if __name__ == '__main__':
    raise SystemExit(run_tool('scripts/build_current_epd.py', 'dist/current/display-epd-video'))
