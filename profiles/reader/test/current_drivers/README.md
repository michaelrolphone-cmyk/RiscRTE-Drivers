# Current source regression fixtures

These unmodified fixtures come from T5S3-Reader commit
`9c8783d6f20659a514bfaeb3847a77c7213dc4f6`. `upstream.json` records the original
paths and SHA-256 hashes. The runner checks those hashes before executing them
against this checkout's reconciled sources and ABI headers.

Run `python test/run_current_driver_tests.py` and repeat with `--sanitize` for
ASan/UBSan. The tests exercise the current clock contract and frozen time32 ABI,
BQ charger/snapshot/shutdown failure handling, serial protocol and claim lifecycle,
USB host release/control boundaries, and actual host plus four serial class
provider composition. The EPD fixture tests the portable provider's frame and
teardown contract with simulated physical engines. The separate
`scripts/build_current_epd.py` command builds and audits the complete physical
target closure with the pinned Reader producer. These are software checks and
do not establish hardware qualification.

Historical fixtures and accepted release hashes remain unchanged. CI replays
their original source/SDK cohort from RiscRTE-Drivers producer
`a7ae39994603c4545a3c014f09051ecfc12084d2` independently of these current checks.
