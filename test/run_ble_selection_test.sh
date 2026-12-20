#!/usr/bin/env bash
# Additional selection and capability regressions against the current native drivers.
set -euo pipefail
cd "$(dirname "$0")/.."
build=$(mktemp -d)
trap 'rm -rf "$build"' EXIT
flags=(-std=c11 -O1 -g -Wall -Wextra -Werror -Wno-misleading-indentation)
if [[ "${SANITIZE:-0}" == 1 ]]; then
  flags+=(-fsanitize=address,undefined -fno-sanitize-recover=all)
fi
for scenario in ble_telemetry_selection ble_sensor_capability; do
  "${CC:-cc}" "${flags[@]}" -I sdk/driver -I Drivers/ble_sensors "test/${scenario}_test.c" -o "$build/$scenario"
  "$build/$scenario"
done
