#!/usr/bin/env python3
"""Build current EPD with its complete immutable upstream producer closure.

The 0.1.5 provider owns physical scan engines, DMA and M5GFX. Its historical
0.1.3 single-C-file recipe is not a valid build of this package. Verify that
the local package and ABI headers equal the pinned producer, then invoke that
producer's complete target build and preserve its loader/import audit receipts.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from check_parity import local_tree

ROOT = Path(__file__).resolve().parents[1]
PRODUCER = "9c8783d6f20659a514bfaeb3847a77c7213dc4f6"
PACKAGE = "Drivers/display_epd_video"
HEADERS = ("RiscDisplayOutputV1.h", "RiscProviderV2.h", "RiscStreamProviderV1.h", "RiscDisplayPowerV1.h",
           "RiscPlatformClockV1.h", "RiscCpuWorkerV2.h", "RiscCpuCacheV2.h",
           "RiscCpuDmaV3.h", "T5DisplayProviderV1.h", "T5VideoApi.h")


def check_toolchain():
    """Do not accidentally link the physical engines with the generic compiler."""
    cc = Path(os.environ.get("NATIVE_DRIVER_CC", ""))
    if not cc.is_absolute() or cc.name != "xtensa-esp32s3-elf-gcc":
        raise ValueError("Set NATIVE_DRIVER_CC to the absolute Reader ESP32-S3 GCC path")
    for frontend in (cc, cc.with_name("xtensa-esp32s3-elf-g++")):
        version = subprocess.check_output([str(frontend), "-dumpfullversion"], text=True).strip()
        if version != "14.2.0":
            raise ValueError(f"EPD requires the Reader 14.2.0 toolchain, got {frontend.name} {version}")
    return version


def build(producer, output):
    producer = producer.resolve()

    def git(*args):
        return subprocess.check_output(["git", "-C", str(producer), *args])

    if git("rev-parse", "HEAD").decode().strip() != PRODUCER:
        raise ValueError("EPD producer must be the exact reviewed Reader commit")
    tree = git("rev-parse", PRODUCER + ":" + PACKAGE).decode().strip()
    if local_tree(ROOT / PACKAGE) != tree or local_tree(producer / PACKAGE) != tree:
        raise ValueError("EPD local/current producer source trees differ")
    if git("diff", "--name-only", PRODUCER, "--", "scripts", "sdk", "lib", "src", "platformio.ini").strip():
        raise ValueError("EPD producer inputs have tracked local changes")
    sdk = {}
    for name in HEADERS:
        upstream_path = ("lib/NativeApps/include/" if name == "T5VideoApi.h" else "sdk/driver/") + name
        local = ROOT / "sdk/reader-compat" / name
        if not local.exists():
            local = ROOT / "sdk/driver" / name
        upstream = git("show", PRODUCER + ":" + upstream_path)
        if local.read_bytes() != upstream:
            raise ValueError("EPD source-bound ABI header differs: " + name)
        sdk[str(local.relative_to(ROOT))] = hashlib.sha256(upstream).hexdigest()
    version = check_toolchain()
    subprocess.run([sys.executable, str(producer / "scripts/build_display_epd_video.py")],
                   cwd=producer, check=True)
    built = producer / "dist/experimental/display-epd-video"
    manifest = json.loads((built / "manifest.json").read_text())
    elf = built / "driver.elf"
    if (manifest.get("id") != "display-epd-video" or manifest.get("version") != "0.1.5"
            or manifest.get("size_bytes") != elf.stat().st_size
            or manifest.get("sha256") != hashlib.sha256(elf.read_bytes()).hexdigest()):
        raise ValueError("EPD producer artifact identity mismatch")
    output.mkdir(parents=True, exist_ok=True)
    for name in ("driver.elf", "manifest.json", "loader-map.json", "source-provenance.json"):
        shutil.copyfile(built / name, output / name)
    (output / "current-source.json").write_text(json.dumps({
        "schema": 1, "mode": "current-source", "source_tree": tree,
        "producer_repository": "michaelrolphone-cmyk/T5S3-Reader", "producer_commit": PRODUCER,
        "sdk_inputs": sdk, "complete_physical_closure": True, "gcc_version": version,
        "historical_release_replaced": False, "hardware_qualified": False,
        "sha256": manifest["sha256"], "size_bytes": manifest["size_bytes"],
    }, indent=2) + "\n")
    print("Current EPD complete target closure and loader/import audits passed", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--producer", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=ROOT / "dist/current/display-epd-video")
    args = parser.parse_args()
    build(args.producer, args.output)
