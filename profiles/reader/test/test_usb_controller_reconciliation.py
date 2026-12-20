"""Run reconciled controller cleanup against a deterministic USB host boundary.

The production functions are compiled directly from the current source so this
checks the merged driver, including retry custody and transfer admission. This
is software qualification; it does not exercise a physical USB controller.
"""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / "Drivers/usb_controller_esp32s3"


def definition(source, signature):
    start = source.index(signature)
    pos = source.index("{", start)
    depth = 1
    pos += 1
    while depth:
        depth += (source[pos] == "{") - (source[pos] == "}")
        pos += 1
    return source[start:pos]


PREAMBLE = r'''
#include "ClaimReleasePolicy.h"
#include "RiscUsbControllerV1.h"
#include "RiscUsbHidV1.h"
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
using usb_device_handle_t = void *;
constexpr int ESP_OK = 0;
struct Transfer {
    void *device_handle;
    uint8_t bEndpointAddress;
    uint8_t data_buffer[8192];
    int num_bytes, actual_num_bytes;
    void (*callback)(Transfer *);
    void *context;
};
int clientStorage, handleStorage, otherHandle;
void *client = &clientStorage;
bool running = true, fault, inFlight, completed;
bool releaseFails, closeFails, endpointValid = true, drainFails;
unsigned releaseCalls, closeCalls, drainCalls, submits, reads;
Transfer transferStorage = {};
Transfer *transfer = &transferStorage;
int usb_host_interface_release(void *, void *handle, unsigned number) {
    assert(handle == &handleStorage && number < 2);
    ++releaseCalls; return releaseFails ? 1 : ESP_OK;
}
int usb_host_device_close(void *, void *handle) {
    assert(handle == &handleStorage);
    ++closeCalls; return closeFails ? 1 : ESP_OK;
}
bool endpoint_mps(const Device *, uint8_t, uint8_t, uint8_t, uint16_t *out) {
    *out = 8; return endpointValid;
}
bool drain_bulk(bool resume) {
    assert(!resume); ++drainCalls;
    if (drainFails) return false;
    inFlight = false; return true;
}
bool idle_transfer() { return !inFlight; }
bool wait_completion(uint32_t) {
    transfer->actual_num_bytes = transfer->num_bytes;
    inFlight = false; return true;
}
void complete_transfer(Transfer *) { inFlight = false; completed = true; }
int usb_host_transfer_submit(Transfer *) { ++submits; return ESP_OK; }
bool interrupt_mps(Device *, const Claim *, uint8_t, uint16_t *out) {
    *out = 8; return true;
}
int read_interrupt(uint64_t, void *, uint8_t, uint16_t, uint8_t *, uint32_t) {
    ++reads; return 8;
}
'''

CASES = r'''
void reset(bool attached = false) {
    std::memset(devices, 0, sizeof(devices));
    std::memset(claims, 0, sizeof(claims));
    transferStorage = {};
    transferStorage.device_handle = &handleStorage;
    transferStorage.bEndpointAddress = 0x81;
    transfer = &transferStorage; client = &clientStorage;
    devices[0] = {&handleStorage, 10, 1, 2, attached};
    claims[0] = {20, 10, 0, 0, false};
    running = endpointValid = true;
    fault = inFlight = completed = releaseFails = closeFails = drainFails = false;
    releaseCalls = closeCalls = drainCalls = submits = reads = 0;
}
int main() {
    reset(); releaseFails = closeFails = true;
    assert(!release_interface(nullptr, 20));
    assert(claims[0].token == 20 && !claims[0].interfaceReleased);
    assert(releaseCalls == 1 && closeCalls == 0);
    releaseFails = false;
    assert(!release_interface(nullptr, 20));
    assert(claims[0].token == 20 && claims[0].interfaceReleased);
    assert(devices[0].handle && releaseCalls == 2 && closeCalls == 1);
    reapDetachedUnclaimed(); // The pending claim still owns its handle.
    assert(closeCalls == 1);
    closeFails = false;
    assert(release_interface(nullptr, 20));
    assert(!claims[0].token && !devices[0].handle);
    assert(releaseCalls == 2 && closeCalls == 2);

    reset(); claims[1] = {21, 10, 1, 0, false}; closeFails = true;
    assert(release_interface(nullptr, 20));
    assert(!claims[0].token && claims[1].token == 21 && closeCalls == 0);
    assert(!release_interface(nullptr, 21));
    assert(claims[1].interfaceReleased && devices[0].handle);
    closeFails = false;
    assert(release_interface(nullptr, 21));
    assert(releaseCalls == 2 && closeCalls == 2 && !devices[0].handle);

    reset(true);
    assert(release_interface(nullptr, 20));
    assert(devices[0].handle && !claims[0].token && closeCalls == 0);
    devices[0].attached = false; closeFails = true;
    reapDetachedUnclaimed();
    assert(devices[0].handle && closeCalls == 1);
    inFlight = true; reapDetachedUnclaimed(); assert(closeCalls == 1);
    inFlight = false; client = nullptr; reapDetachedUnclaimed(); assert(closeCalls == 1);
    client = &clientStorage; closeFails = false; reapDetachedUnclaimed();
    assert(!devices[0].handle && closeCalls == 2);

    reset(); inFlight = true; transfer->device_handle = &otherHandle;
    assert(!release_interface(nullptr, 20) && !drainCalls && !releaseCalls);
    transfer->device_handle = &handleStorage; transfer->bEndpointAddress = 0;
    assert(!release_interface(nullptr, 20) && !drainCalls && !releaseCalls);
    transfer->bEndpointAddress = 0x81; endpointValid = false;
    assert(!release_interface(nullptr, 20) && !drainCalls && !releaseCalls);
    endpointValid = true; drainFails = true;
    assert(!release_interface(nullptr, 20) && drainCalls == 1 && !releaseCalls);
    drainFails = false; fault = true; // Discovery faults cannot prevent cleanup.
    assert(release_interface(nullptr, 20));
    assert(drainCalls == 2 && releaseCalls == 1 && closeCalls == 1);
    assert(!release_interface(nullptr, 20));

    reset(true); uint8_t bytes[8] = {};
    assert(bulk(nullptr, 20, 0x81, bytes, nullptr, 8, 10, true) == 8);
    assert(interrupt_read(nullptr, 20, 0x81, bytes, 8, 10) == 8);
    assert(submits == 1 && reads == 1);
    claims[0].interfaceReleased = true;
    assert(bulk(nullptr, 20, 0x81, bytes, nullptr, 8, 10, true) == -1);
    assert(interrupt_read(nullptr, 20, 0x81, bytes, 8, 10) == -1);
    assert(submits == 1 && reads == 1);
    std::puts("Reconciled controller: staged release, retained handles, DMA custody and I/O guards PASS");
}
'''


class ControllerReconciliation(unittest.TestCase):
    def compile_and_run(self, source):
        flags = ["-std=c++17", "-Wall", "-Wextra", "-Werror", "-pedantic", "-g"]
        if os.environ.get("SANITIZE") == "1":
            flags += ["-fsanitize=address,undefined", "-fno-sanitize-recover=all",
                      "-fno-omit-frame-pointer"]
        with tempfile.TemporaryDirectory(prefix="usb-reconciliation-") as temporary:
            root = Path(temporary)
            path = root / "test.cpp"
            path.write_text(source)
            subprocess.run([os.environ.get("CXX", "c++"), *flags,
                            "-I" + str(DRIVER), "-I" + str(ROOT / "sdk/driver"),
                            str(path), "-o", str(root / "test")], check=True)
            subprocess.run([str(root / "test")], check=True)

    def test_upstream_release_policy(self):
        self.compile_and_run((ROOT / "test/drivers/usb_controller_claim_release_test.cpp").read_text())

    def test_current_driver_cleanup_and_transfer_admission(self):
        source = (DRIVER / "driver_base.cpp").read_text()
        hid = (DRIVER / "driver.cpp").read_text()
        structs = "\n".join(definition(source, "struct " + name + " {") + ";"
                            for name in ("Device", "Claim"))
        preamble = PREAMBLE.replace("int clientStorage", structs +
                                   "\nDevice devices[4]; Claim claims[4];\nint clientStorage")
        functions = "\n".join(definition(source, signature) for signature in (
            "Device *device(", "Claim *claim(", "bool claimed(", "bool otherClaims(",
            "void reapDetachedUnclaimed(", "bool release_interface(", "int32_t bulk("))
        self.compile_and_run(preamble + functions + definition(hid, "int32_t interrupt_read(") + CASES)


if __name__ == "__main__":
    unittest.main()
