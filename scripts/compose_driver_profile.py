#!/usr/bin/env python3
"""Compose checked-out product drivers without altering the native or Reader inventories."""
import argparse
import hashlib
import stat
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NATIVE = "c192e806febda9bcba91f2ee83650c10715faece"
POINTS = "c1221ed4a609adc610f77166b0e3bb2d38232922"
PERIPHERALS = "26337edad2b3263ad7c406e8a38133b399b20423"
X4 = "33f3d32a5a8123c9d00f16eeb2004f358d371a1f"
PROFILES = {"badge-points": POINTS, "peripherals": PERIPHERALS}
SHARED = ("lib/StorageFatFs/", "examples/ble_session_setup", "docs/ble-session-setup/")
BOARD = ("boards/xteink-x4-pro/", "dist/xteink-x4-pro/")
RADIO = (
    "vendor/", "test/ble_hid_", "test/ble_serial_", "test/ble_session_",
    "test/run_ble_hid_", "test/run_ble_session_", "test/s3_radio_iq_", "test/run_s3_radio_iq",
    "sdk/driver/", "Drivers/ble_hid/", "Drivers/ble_serial/", "Drivers/ble_session_setup/",
    "Drivers/s3_radio_iq_v1/", "docs/drivers/ble-hid.md", "scripts/check_parity.py",
    "scripts/build_ble_hid.py", "scripts/build_ble_serial.py", "scripts/build_ble_session_setup.py",
    "scripts/build_s3_radio_iq_v1.py", "scripts/build_x4pro_drivers.py",
    "scripts/test_ble_serial.py", "scripts/normalize_xtensa_relocations.py",
    "README.md", ".gitignore", "manifest/released-drivers.json",
)


def git(root, *args):
    return subprocess.check_output(["git", "-C", root, *args])


def entries(root, commit):
    files = {}
    for row in git(root, "ls-tree", "-rz", commit).split(b"\0"):
        if not row:
            continue
        meta, path = row.decode().split("\t", 1)
        mode, kind, digest = meta.split()
        if kind != "blob" or mode not in ("100644", "100755"):
            raise ValueError("Unsupported input: " + path)
        files[path] = (mode, digest)
    return files


def members(root, profile):
    native = entries(root, NATIVE)
    desired = entries(root, PROFILES[profile])
    if profile == "peripherals":
        desired = {k: v for k, v in desired.items() if k.startswith(SHARED + RADIO)}
        desired.update({k: v for k, v in entries(root, X4).items() if k.startswith(BOARD)})
    result = {}
    for path, item in desired.items():
        # Select the provider by the reviewed identity, never by file existence.
        if native.get(path) == item or path.startswith(SHARED):
            source = root / path
        elif native.get("profiles/reader/" + path) == item:
            source = root / "profiles/reader" / path
        else:
            source = root / "profiles" / profile / path
        result[path] = (source, item)
    return result


def verified(path, item):
    mode, wanted = item
    bits = path.lstat().st_mode
    if path.resolve() != path or not stat.S_ISREG(bits) or bool(bits & 0o111) != (mode == "100755"):
        raise ValueError("Unexpected mode or link: " + str(path))
    data = path.read_bytes()
    digest = hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()
    if digest != wanted:
        raise ValueError("Profile source changed: " + str(path))
    return data


def prepare(profile, output, root=ROOT):
    if output.is_symlink() or output.exists():
        raise ValueError("Supply a new destination")
    output = output.resolve()
    if output.is_relative_to(root / "profiles"):
        raise ValueError("Output inside a source profile")
    inputs = members(root, profile)
    overlay = root / "profiles" / profile
    expected = {p for p, _ in inputs.values() if p.is_relative_to(overlay)}
    actual = {p for p in overlay.rglob("*") if p.is_symlink() or not p.is_dir()}
    if expected != actual:
        raise ValueError("Profile member mismatch: " + str(sorted(expected ^ actual)))
    # Build tools inspect Git provenance. Only metadata and the index come from
    # the local clone. Every input byte below is read from the working files.
    subprocess.run(["git", "clone", "--quiet", "--shared", "--no-checkout", root, output], check=True)
    git(output, "reset", "--mixed", "--quiet", PROFILES[profile])
    for path, (source, item) in inputs.items():
        dest = output / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(verified(source, item))
        dest.chmod(int(item[0][-3:], 8))
    if profile == "badge-points" and git(output, "status", "--porcelain"):
        raise ValueError("Badge source composition differs from its producer")
    return len(inputs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=PROFILES)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print("Verified", prepare(args.profile, args.output), "inputs for", args.profile)
