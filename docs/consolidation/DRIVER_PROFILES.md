# Driver build profiles

The default tree remains the native USB, Badge Home and Waterfall build.
The [Reader comparison](../../profiles/reader/docs/CURRENT_SOURCE_PARITY.md)
continues to use its own SDK and release inventory. Two additional builds
isolate incompatible SDK revisions and board definitions. This keeps the
native source locks and Reader parity checks intact.

Use a full checkout and choose fresh output directories. The commands below
run from the repository root in Bash.

```sh
drivers="$PWD"
python3 test/test_driver_profiles.py
bash test/run_ble_selection_test.sh
SANITIZE=1 bash test/run_ble_selection_test.sh

python3 scripts/compose_driver_profile.py peripherals ../peripherals
(cd ../peripherals && bash "$drivers/test/run_peripherals_profile.sh")

python3 scripts/compose_driver_profile.py badge-points ../badge-points
(cd ../badge-points && bash "$drivers/test/run_badge_points_profile.sh" "$RUNTIME" "$READER")
```

The [workflow](../../.github/workflows/integrated-drivers.yml) installs Python
3.11 and the ESP32-S3 toolchains in separate jobs. The peripheral job uses
GCC 8.4.0, PlatformIO 6.1.19 and cryptography 50.0.0. The Badge job uses the
pinned GCC 15.2.0 installer. For that job, set `RUNTIME` and `READER` to
absolute paths for RiscRTE at `13eca114cb58469cf6004fafc3da84fbd9d29beb`
and T5S3-Reader at `9c8783d6f20659a514bfaeb3847a77c7213dc4f6`.
The Reader fixture list lives in the assembled
`test/drivers/cdc_ordinary_consumer_inputs.json`.

The assembler compares reviewed Git object IDs and modes to locate each file
in the repository root, Reader overlay or product overlay. It reads actual
checkout bytes and rejects mismatches, additions to an overlay, missing
members and links. Keep the source repository available while using these
local builds because they share its Git object store. The Badge profile
recreates its complete producer tree, including the workflow fixtures
consumed by the dispatch tests. Only repository-root workflows run on GitHub.
The peripheral build is a selected subset plus X4, so its Git status against
the original producer intentionally reports a modified tree. Its historical
manifest is an input to IQ validation. Neither profile changes the published
inventory or qualifies a physical device.

## Review decisions

[All 23 original heads](driver-heads.json) remain reachable through Git.
The profile tests check this ancestry. When changing a provider, reconcile
its source tree, tests, SDK and pins together. Content changes in shared
inputs must be reviewed across every consuming profile.

| Reviews | Resolution and verification |
| --- | --- |
| #12 | Use the X4 SD framing and ACMD41 fix, GT911 mapping, battery conversion and protocol tests in the peripheral build. Rebuild all eight board ELFs. The checked native board tree stays pinned. |
| #14 | Keep exact shared-directory classification and the Reader shared-source inventory. They cover common, StorageFatFs and X4 headers and reject package manifests, missing or changed trees and unknown package directories. |
| #20, #25, #26 | Use the combined HID scroll and recovery implementation with the serial-specific fixture binding, BLE serial central and peer session setup. Run protocol tests normally and with sanitizers, then compile the ESP32-S3 providers. The [peer example](../../examples/ble_session_setup_central.py) uses this profile. |
| #21, #22, #24 | Combine timestamped IQ and its source inventory and lifecycle tests with the [shared FatFs filesystem extensions](../../lib/StorageFatFs/README.md). The temporal headers live under `profiles/peripherals/sdk/driver`. |
| #29, #30, #31, #32, #33, #34, #39, #40, #41, #42 | Retain the [cumulative USB resolution](USB_2026-10-22.md) and subsequent native fixes. The checked MSP 0.1.2 candidate retains failed-open and detach ownership. The host keeps failed nonzero claims. Historical replay, legacy mass-storage prefix, native CDC, bounded endpoint and raw HID checks stay active. |
| #35, #36, #37, #38 | Keep the [four qualification records](../evidence/publication-20261021) and the current whole-sample BTHome ambiguity rejection and round-trip tests. Run the selection and capability fixtures against the current provider. The registration test validates the extended Sensor Link table and its original prefix. |
| #46 | Compose Badge Points and Timecard separately from Home and Waterfall. Exercise profile selection, CI dispatch, packaging helpers, panel leases, PCA9535, BQ power, clock, CH34x, CP210x and ordinary CDC against their reviewed inputs. The active Reader workflow retains live parity checking. |

Candidate builds and host tests provide software evidence only. Hardware
acceptance, radio operation, firmware flashing and publication remain separate.
