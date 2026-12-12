#!/usr/bin/env python3
"""Build the reconciled portable current sources, separately from release replay.

Historical builders retain their exact manifests, compiler recipes and accepted
hashes. They run from the immutable producer checkout in CI. These builds are
current-source artifacts, never replacements for those accepted release bytes.
The physical EPD closure has its own pinned-producer build entry point.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

from native_driver_toolchain import compiler, is_unified, native_support_sources
from normalize_xtensa_relocations import normalize

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = "9c8783d6f20659a514bfaeb3847a77c7213dc4f6"
PACKAGES = {
    "board-power-t5s3-v2": ("bq25896", "0.1.9", ["i2c.bus", "platform.clock", "board.power.bq25896.profile"], "board.power.vbus", "experimental-unpublished"),
    "platform-clock-v1": ("platform_clock_v1", "0.1.1", [], "platform.clock", "experimental-unpublished"),
    "usb-cdc-acm": ("usb_cdc_v2", "0.1.8", ["usb.host"], "serial.port", "u1-class-functional"),
    "usb-ch34x-v2": ("usb_ch34x_v2", "0.1.7", ["usb.host"], "serial.port", "experimental-unpublished"),
    "usb-cp210x-v2": ("usb_cp210x_v2", "0.1.8", ["usb.host"], "serial.port", "u1-class-functional"),
    "usb-host-v2": ("usb_host_v2", "0.1.5", ["usb.controller"], "usb.host", "u1-host-functional"),
    "usb-serial-witness": ("usb_serial_witness_v2", "0.1.3", ["usb.host"], "serial.port", "u1-test-witness-unpublished"),
}
LIBC_IMPORTS = {"memcpy", "memset", "memcmp", "strcmp", "strlen", "snprintf", "printf", "puts"}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build(identity, cc, output_root):
    directory, version, dependencies, capability, status = PACKAGES[identity]
    source = ROOT / "Drivers" / directory
    manifest = json.loads((source / "manifest.json").read_text())
    required = {
        "type": "driver", "id": identity, "version": version, "driver_abi": 2,
        "architecture": "xtensa-esp32s3", "file_name": "driver.elf",
        "requires": [{"capability": dep, "api": 1} for dep in dependencies],
        "provides": [{"capability": capability, "api": 1}], "status": status,
    }
    if manifest != required:
        raise ValueError("current package manifest mismatch: " + identity)
    output = output_root / identity
    output.mkdir(parents=True, exist_ok=True)
    elf = output / "driver.elf"
    exports_map = output / "exports.map"
    exports_map.write_text("{ global: t5_driver_get; local: *; };\n")
    clock = identity == "platform-clock-v1"
    include = ["-I" + str(ROOT / "sdk/driver")]
    support = []
    if clock:
        if is_unified(cc):
            include.insert(0, "-I" + str(ROOT / "sdk/compat/elf-time32"))
        support = list(native_support_sources(cc))
    command = [cc, "-std=c11", "-D_DEFAULT_SOURCE", "-Os", "-fPIC",
               "-mtext-section-literals", "-mlongcalls", "-fvisibility=hidden",
               "-nostdlib", "-nostartfiles", "-shared", *include,
               "-Wl,--hash-style=sysv", "-Wl,--exclude-libs,ALL", "-Wl,--version-script=" + str(exports_map),
               str(source / "driver.c"), *support, "-lgcc", "-o", str(elf)]
    subprocess.run(command, check=True)
    removed = normalize(elf)
    readelf = str(Path(cc).with_name(Path(cc).name.replace("gcc", "readelf")))
    symbols = subprocess.check_output([readelf, "--dyn-syms", "--wide", str(elf)], text=True)
    entries = [line.split() for line in symbols.splitlines() if len(line.split()) >= 8]
    exports = {row[7] for row in entries if row[4] == "GLOBAL" and row[6] != "UND"}
    imports = {row[7] for row in entries if row[4] == "GLOBAL" and row[6] == "UND"}
    if exports != {"t5_driver_get"}:
        raise ValueError(f"unexpected current {identity} exports: {sorted(exports)}")
    allowed = {"clock_gettime", "usleep"} if clock else LIBC_IMPORTS
    if not imports <= allowed or (clock and imports != allowed):
        raise ValueError(f"unexpected current {identity} imports: {sorted(imports)}")
    data = elf.read_bytes()
    if (not 52 <= len(data) <= 256 * 1024 or data[:7] != b"\x7fELF\x01\x01\x01"
            or int.from_bytes(data[16:18], "little") != 3
            or int.from_bytes(data[18:20], "little") != 94):
        raise ValueError("invalid current Xtensa shared driver: " + identity)
    (output / "manifest.json").write_text(json.dumps(dict(manifest,
        size_bytes=len(data), sha256=digest(elf)), indent=2) + "\n")
    inputs = list(source.rglob("*")) + list((ROOT / "sdk/driver").rglob("*"))
    if (ROOT / "Drivers/common").exists():
        inputs += list((ROOT / "Drivers/common").rglob("*"))
    if clock:
        inputs += list((ROOT / "sdk/compat/elf-time32").rglob("*"))
        inputs += [Path(path) for path in support]
    receipt = {
        "schema": 1, "mode": "current-source", "id": identity, "version": version,
        "upstream_repository": "michaelrolphone-cmyk/T5S3-Reader", "upstream_commit": UPSTREAM,
        "historical_release_replaced": False, "hardware_qualified": False,
        "compiler": cc, "compiler_version": subprocess.check_output([cc, "--version"], text=True).splitlines()[0],
        "command": command, "imports": sorted(imports), "exports": sorted(exports),
        "source_inputs": {str(path.relative_to(ROOT)): digest(path) for path in sorted(set(inputs)) if path.is_file()},
        "removed_zero_relocations": removed, "size_bytes": len(data), "sha256": digest(elf),
    }
    (output / "build.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(f"current {identity} {version}: {len(data)} bytes, {receipt['sha256']}", flush=True)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ids", nargs="+", choices=sorted(PACKAGES), default=list(PACKAGES))
    parser.add_argument("--cc")
    parser.add_argument("--output", type=Path, default=ROOT / "dist/current")
    args = parser.parse_args()
    cc = compiler(args.cc)
    for identity in args.ids:
        build(identity, cc, args.output.resolve())


if __name__ == "__main__":
    main()
