#!/usr/bin/env bash
# Run from a composed Badge Points directory. See docs/consolidation/DRIVER_PROFILES.md.
set -euo pipefail
ulimit -c 0
runtime=$(realpath "${1:?pinned Runtime checkout}")
reader=$(realpath "${2:?pinned Reader checkout}")
python3 -m unittest discover -s test/parity
for suite in test/{points_product_selection,timecard_product_selection,battery_evidence_gate,badge_native_first,imported_support} \
             tests/{badge_ci_dispatch,badge_ci_delivery,compress_badge_rasters,timecard_evidence_gate,spiffs_lookup_stage,native_sdk_recipe}; do
  python3 "${suite%/*}/test_${suite#*/}.py"
done

for driver in panel_lease pca9535; do
  if [[ "$driver" == panel_lease ]]; then
    dir=dist/panel-lease
  else
    dir=dist/pca9535-gpio
  fi
  python3 "test/run_${driver}_composition.py" --runtime "$runtime" --output "$dir/consumer-normal.json"
  python3 "test/run_${driver}_composition.py" --runtime "$runtime" --output "$dir/consumer-ubsan.json" --sanitize
done
python3 scripts/build_panel_lease.py --runtime "$runtime"
python3 scripts/build_pca9535_gpio.py --runtime "$runtime"

python3 test/test_bq_source_inputs.py
python3 test/test_bq_source_modes.py
python3 test/run_bq_migration.py
python3 test/run_bq_migration.py --sanitize
python3 scripts/build_board_power_t5s3_v2.py --current-source
compiler=$(PYTHONPATH=scripts python3 -c 'from native_driver_toolchain import compiler; print(compiler())')
python3 test/run_bq_migration.py --target-cc "$compiler"
python3 test/test_clock_source_modes.py
python3 scripts/build_platform_clock_v1.py --current-source
for driver in ch34x cp210x; do
  python3 "test/test_${driver}_source_modes.py"
  bash "test/run_${driver}_migration.sh" normal
  bash "test/run_${driver}_migration.sh" sanitized
  python3 "scripts/build_usb_${driver}_v2.py" --current-source
done
mkdir -p dist/usb-cdc-acm-ordinary-candidate
for mode in normal sanitized; do
  python3 test/run_cdc_ordinary.py --reader-root "$reader" --mode "$mode" \
    --receipt "dist/usb-cdc-acm-ordinary-candidate/consumer-$mode.json"
done
python3 scripts/build_usb_cdc_stream.py
