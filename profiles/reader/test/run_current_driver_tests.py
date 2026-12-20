#!/usr/bin/env python3
"""Run the pinned Reader fixtures against this checkout's reconciled sources."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "test/current_drivers"


def run(sanitize=False, receipt=None):
    provenance = json.loads((FIXTURES / "upstream.json").read_text())
    for entry in provenance["files"]:
        if hashlib.sha256((FIXTURES / entry["path"]).read_bytes()).hexdigest() != entry["sha256"]:
            raise ValueError("imported current fixture changed: " + entry["path"])
    flags = ["-std=c11", "-D_DEFAULT_SOURCE", "-Wall", "-Wextra", "-Werror", "-g",
             "-I" + str(ROOT / "sdk/driver")]
    if sanitize:
        flags += ["-fsanitize=address,undefined", "-fno-sanitize-recover=all", "-fno-omit-frame-pointer"]
    cc = os.environ.get("CC", "cc")
    executed = []
    with tempfile.TemporaryDirectory(prefix="riscrte-current-") as directory:
        out = Path(directory)

        def invoke(command):
            subprocess.run([str(item) for item in command], cwd=ROOT, check=True)

        def check(name, sources, arguments=(), extra=()):
            executable = out / name
            invoke([cc, *extra, *flags, "-no-pie", *sources, "-ldl", "-o", executable])
            invoke([executable, *arguments])
            executed.append(name)
            print("PASS " + name, flush=True)
            return executable

        check("current-clock", [ROOT / "Drivers/platform_clock_v1/driver.c", FIXTURES / "platform_clock_v1_test.c"])
        check("current-clock-time32", [ROOT / "Drivers/platform_clock_v1/driver.c", ROOT / "test/native_time32_test.c"], extra=[
              "-I" + str(ROOT / "sdk/compat/elf-time32"), "-Dclock_gettime=risc_test_clock_gettime", "-Dusleep=risc_test_usleep"])
        profile = out / "power-profile.o"
        invoke([cc, *flags, "-Dt5_driver_get=t5_profile_get", "-c", ROOT / "Drivers/t5s3_usb_power_profile/driver.c", "-o", profile])
        for name in ("board_power_t5s3_v2", "board_power_snapshot", "board_power_charge_profile", "board_power_shutdown"):
            executable = check(name, [ROOT / "Drivers/bq25896/driver.c", FIXTURES / (name + "_test.c"), profile])
            if name == "board_power_shutdown":
                invoke([executable, "batfet-nack"])
                executed.append(name + "-batfet-nack")
        libraries = {}
        for name, directory_name in (("host", "usb_host_v2"), ("cdc", "usb_cdc_v2"),
                                     ("ch34x", "usb_ch34x_v2"), ("cp210x", "usb_cp210x_v2"),
                                     ("witness", "usb_serial_witness_v2")):
            library = out / (name + ".so")
            invoke([cc, *flags, "-fPIC", "-fvisibility=hidden", "-shared",
                    ROOT / "Drivers" / directory_name / "driver.c", "-o", library])
            libraries[name] = library
        for name, library in (("usb_cdc_v2", "cdc"), ("usb_cdc_v2_descriptors", "cdc"),
                              ("usb_stlink_vcp", "cdc"), ("usb_ch34x_v2", "ch34x"),
                              ("usb_cp210x_v2", "cp210x"), ("usb_host_v2", "host"),
                              ("usb_host_checked_release", "host"), ("usb_host_control_claim", "host"),
                              ("usb_host_control_scope", "host"), ("usb_host_snapshot", "host")):
            check(name, [FIXTURES / (name + "_test.c")], [libraries[library]])
        for name in ("usb_host_class_integration", "usb_class_inventory_integration"):
            check(name, [FIXTURES / (name + "_test.c")],
                  [libraries[key] for key in ("host", "cdc", "cp210x", "ch34x", "witness")])
        # This is the real portable-provider boundary, with its physical backend
        # simulated by the upstream fixture. The full target closure is built
        # separately; no driver.c-only ELF is presented as the physical provider.
        check("display_epd_video", [ROOT / "Drivers/display_epd_video/driver.c", FIXTURES / "display_epd_video_test.c"],
              extra=["-I" + str(ROOT / "sdk/reader-compat")])
    result = {"schema": 1, "sanitize": sanitize, "tests": executed,
              "fixture_repository": provenance["repository"], "fixture_commit": provenance["commit"],
              "asan_options": os.environ.get("ASAN_OPTIONS", ""),
              "hardware_tested": False, "passed": True}
    if receipt:
        receipt.parent.mkdir(parents=True, exist_ok=True)
        receipt.write_text(json.dumps(result, indent=2) + "\n")
    print(f"Current driver fixture suite: {len(executed)} checks passed (sanitize={sanitize})", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sanitize", action="store_true")
    parser.add_argument("--receipt", type=Path)
    args = parser.parse_args()
    run(args.sanitize, args.receipt)
