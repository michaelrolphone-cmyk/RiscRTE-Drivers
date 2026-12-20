# Current source reconciliation

## Scope and immutable inputs

The correction for [run 48948208277](https://github.com/michaelrolphone-cmyk/RiscRTE-Drivers/actions/runs/48948208277)
starts from Drivers `a7ae39994603c4545a3c014f09051ecfc12084d2` and reconciles:

- Reader source `9c8783d6f20659a514bfaeb3847a77c7213dc4f6`;
- Reader release index `19bb3dcb5cb763c4eacd884ad5fc0bcab57ff2ed`;
- the original Reader merge baseline `fa517fea3a882505f10bb432c0c08864b73516c8`.

The failed report contained 62 diagnostics. Seven packages had upstream-only
changes, and the native USB controller had changes on both sides. The remaining
diagnostics included package additions, version and identity changes, support
sources, and retained local source directories. The old path-registration order
also incorrectly described an already declared CDC path as untracked when its
upstream identity changed.

Existing repair work was inspected first. The narrow declared-path correction
from `c75245896e0f24023abeb97d1fbaa607fa4b2964` and the strict path-custody
approach in the existing consolidation branch are reused here. The unrelated
Badge, telemetry and later USB candidate changes on PR 49 remain on that branch.

## Current inventory and source versions

`manifest/current-source.json` describes 40 upstream packages and 25 current
release identities. Thirty-nine package trees match the pinned Reader bytes and
modes exactly. The controller has one explicitly reconciled local tree. Three
shared source directories are separately hashed: `common`, `storage_fatfs`, and
`x4pro_board`.

| Package | Previous local source | Reconciled current source | Change |
| --- | --- | --- | --- |
| `board-power-t5s3-v2` | 0.1.6 | 0.1.9 | Charger profile, snapshots and shutdown handling |
| `display-epd-video` | 0.1.3 | 0.1.5 | Independent physical display engines and power dependency |
| `platform-clock-v1` | 0.1.0 | 0.1.1 | Explicit ordinary firmware time32 ABI assertions |
| `usb-cdc-acm` | ABI 1 source 0.1.0; separate `usb-cdc-acm-v2` 0.1.0 | 0.1.8 | Canonical package identity, checked cleanup and stream provider |
| `usb-ch34x-v2` | 0.1.0 | 0.1.7 | Checked claim cleanup and stream provider |
| `usb-cp210x-v2` | 0.1.0 | 0.1.8 | Checked claim cleanup and stream provider |
| `usb-host-v2` | 0.1.3 | 0.1.5 | Checked releases, claim-scoped controls and device snapshots |
| `usb-controller-esp32s3` | 0.1.19 plus local native SDK adapter | 0.1.20 plus preserved native SDK adapter | Staged interface release and retryable device close |

The inventory also imports the 17 newly observed upstream packages, including
camera/profile, GPIO/SPI, T5 power/frontlight/storage, device MSC, serial witness,
and the X4 board providers. An imported source tree does not by itself complete
its independent migration, prove hardware behavior or authorize a release.
The package migration flag is not a hardware qualification flag.

The five original local experimental packages remain unchanged. Nine additional
paths are retained with exact commit/path/tree witnesses in
`manifest/local-source-custody.json`: the legacy power and PCM sources, the old
ABI 1 CDC implementation at `Drivers/usb_cdc`, and the previous ABI 2
`usb-cdc-acm-v2` implementation at `Drivers/usb_cdc_acm_v2_legacy`. The current
canonical `usb-cdc-acm` implementation occupies upstream's `Drivers/usb_cdc_v2`.
The older implementations remain available for historical replay; they are not
silently substituted for the current claim-scoped host/class cohort.

## Preserving the native USB work

The controller merge uses these exact tree witnesses:

| Role | Tree |
| --- | --- |
| Original Reader baseline | `15c27125c163a50e1d41d7e9b15194ea03680488` |
| Local native source before reconciliation | `3d0b45084bdfe9f7b7b54b7dc8cb238d8ba17383` |
| Current Reader source | `e3570d12d7cd8b5a40bfc001b54682a9f4feb5db` |
| Reconciled local source | `4122df3a6430944b061aa100fa8fdd429bf47d41` |

The existing native PHY, DMA, interrupt, host/hub lifecycle and startup changes
remain intact. Upstream's `ClaimReleasePolicy.h`, checked-release implementation,
detached-handle cleanup, transfer guards and source manifest update are merged.

The checker does not equate that tree with pure upstream. It reports
`reconciled-local`, with upstream byte parity and release qualification false.
It resolves the immutable local and upstream witnesses and independently
reconstructs the clean three-way merge. Updating the expected local hash alone
cannot hide removal of a preserved fix. Unresolved content, add/delete, mode,
symlink or provenance problems fail validation. A later upstream tree change
requires another reconciliation; an unrelated upstream commit with identical
driver trees remains informational.

## Source ABI closure

The required current Reader headers are pinned by content in
`manifest/current-sdk.json`. Existing headers that were unchanged from the
common baseline receive the upstream changes. Local headers with incompatible
independent definitions remain unchanged.

The Reader versions of `RiscBatteryGaugeV1.h`, `RiscDisplayPowerV1.h`, and
`RiscFrontlightV1.h` live in `sdk/reader-compat`. Current Reader-derived packages
select those explicitly ahead of `sdk/driver`. The preserved local power and
board adapters use their existing contracts. Compile tests prove both intended
cohorts work and reject accidental cross-use. See the
[interface scope](../sdk/reader-compat/README.md) before composing providers.

## Historical release preservation

`manifest/released-drivers.json` and `manifest/source-trees.json` retain their
original bytes. The current source inventory is separate. Every previously
tracked file under `dist/` and `release/`, every accepted historical builder and
its canonical ELF hashes/sizes remains unchanged.

The existing generic build/fixture cohort and historical generic byte replay
execute from the complete original Drivers producer
`a7ae39994603c4545a3c014f09051ecfc12084d2`. Historical controller replay continues
to use its already verified producer
`179979b94cc5a1d4787c0ad99515c5c07edd92d8`. Changed-package current source builds
write separate artifacts under `dist/current`. The supplemental unchanged
provider compile checks use their existing ignored `dist/<id>` output paths in
the disposable CI checkout; the preservation suite runs again afterward.
Neither path replaces tracked historical release files, tags, assets or
accepted digests.

The CI jobs distinguish current source parity, current source compilation,
the complete physical EPD closure, retained source builds, and immutable
historical byte replay. No source check constitutes hardware qualification.

## Reproduction

Use a full-depth Drivers checkout so local historical witnesses are available.
An existing Reader checkout containing the source and merge-base commits makes
the source audit independent of network access:

```sh
python -m unittest discover -s test/parity -v
python scripts/check_parity.py --reader ../T5S3-Reader \
  --source-ref 9c8783d6f20659a514bfaeb3847a77c7213dc4f6 \
  --release-ref 19bb3dcb5cb763c4eacd884ad5fc0bcab57ff2ed \
  --output dist/source-parity.json
python test/run_current_driver_tests.py --receipt dist/current/host-tests.json
python test/run_current_driver_tests.py --sanitize \
  --receipt dist/current/host-tests-sanitized.json
python scripts/build_current_drivers.py
python -m unittest discover -s test -p test_usb_controller_reconciliation.py -v
```

The current portable builder validates exact package manifests, ELF32 Xtensa
architecture, sole entry-point export, allowed imports, and records input hashes
and compiler invocations. The physical EPD build uses its complete pinned Reader
producer and verifies the local source and ABI header bytes before invoking the
existing full engine/loader/import checks. Use the pinned Reader
`scripts/install_x4_provider_toolchain.sh` archive (ESP 14.2.0_20260121)
with PlatformIO 6.1.19 and pyelftools 0.32. Set `X4_ELF_TOOLCHAIN` to its
absolute bin directory, as the installer does for subsequent CI steps.
The generic native build continues to use GCC 15.

```sh
export NATIVE_DRIVER_CC="${X4_ELF_TOOLCHAIN:?}/xtensa-esp32s3-elf-gcc"
export RISCRTE_X4_LINK_PROFILE=esp14-no-relax
python scripts/build_current_epd.py --producer /path/to/pinned-full-reader
```

That producer requires its declared PlatformIO/SDK and display-library inputs;
a `driver.c`-only link is not accepted as the full physical display. The local
EPD host fixture tests its provider boundary independently.

The default network audit still resolves live `master` and `release-index` once
and compares every manifest, tree and support source against those snapshots.
It has no automatic synchronization, blanket directory exemption or release
publication side effect. `--historical-inventory` explicitly selects the old
inventory for diagnosis; it cannot make the current sources match that old
snapshot or qualify new bytes as a historical release.
