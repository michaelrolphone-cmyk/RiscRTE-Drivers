#!/usr/bin/env bash
# Run from a workspace composed by scripts/compose_driver_profile.py.
set -euo pipefail
build=$(mktemp -d)
trap 'rm -rf "$build"' EXIT
cc -std=c11 -Wall -Wextra -Werror -Iboards/xteink-x4-pro/include \
  boards/xteink-x4-pro/test/proto_test.c -o "$build/x4-proto"
"$build/x4-proto"
for suite in s3_radio_iq ble_hid ble_session_setup; do
  bash "test/run_${suite}_test.sh"
  SANITIZE=1 bash "test/run_${suite}_test.sh"
done
python3 scripts/test_ble_serial.py
python3 scripts/test_ble_serial.py --sanitize
for target in x4pro_drivers s3_radio_iq_v1 ble_hid ble_session_setup ble_serial; do
  python3 "scripts/build_${target}.py"
done
