"""Real-checkout guards for release immutability and independent SDK contracts."""
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
PRODUCER = 'a7ae39994603c4545a3c014f09051ecfc12084d2'


def original(path):
    return subprocess.check_output(['git', '-C', str(ROOT), 'show', PRODUCER + ':' + path])


class CurrentSourcePreservation(unittest.TestCase):
    def test_historical_inventory_and_every_tracked_release_asset_are_unchanged(self):
        paths = subprocess.check_output([
            'git', '-C', str(ROOT), 'ls-tree', '-r', '--name-only', PRODUCER,
            'dist', 'release',
        ], text=True).splitlines()
        self.assertGreater(len(paths), 10)
        paths += ['manifest/released-drivers.json', 'manifest/source-trees.json']
        for path in paths:
            with self.subTest(path=path):
                self.assertEqual((ROOT / path).read_bytes(), original(path))

    def test_accepted_historical_builders_and_hashes_are_unchanged(self):
        builders = [
            'board_power_t5s3_v2', 't5s3_usb_power_profile', 'usb_mass_storage',
            'usb_msp', 'usb_hid_gamepad', 'usb_ui_navigation', 'program_msp',
            'display_epd_video', 'i2c_esp32s3_v2', 'usb_ch34x_v2', 'usb_cp210x_v2',
            'usb_host_v2', 'usb_controller_release_parity',
            'usb_controller_release_parity_v018_impl',
        ]
        for name in builders:
            path = 'scripts/build_' + name + '.py'
            with self.subTest(path=path):
                self.assertEqual((ROOT / path).read_bytes(), original(path))

    def test_current_sdk_copies_and_preserved_local_interfaces_are_exact(self):
        manifest = json.loads((ROOT / 'manifest/current-sdk.json').read_text())
        current = json.loads((ROOT / 'manifest/current-source.json').read_text())
        self.assertEqual(manifest['source_commit'],
                         current['inventory']['parity_source']['source_master_sha'])
        paths = set()
        for row in manifest['files']:
            self.assertNotIn(row['path'], paths)
            paths.add(row['path'])
            with self.subTest(path=row['path']):
                self.assertEqual(hashlib.sha256((ROOT / row['path']).read_bytes()).hexdigest(),
                                 row['sha256'])
        for name in manifest['scoped_conflicts']:
            local_path = 'sdk/driver/' + name
            with self.subTest(local_path=local_path):
                self.assertEqual((ROOT / local_path).read_bytes(), original(local_path))
                self.assertIn('sdk/reader-compat/' + name, paths)
                self.assertNotEqual((ROOT / local_path).read_bytes(),
                                    (ROOT / 'sdk/reader-compat' / name).read_bytes())

    def test_each_sdk_cohort_compiles_its_own_incompatible_contract(self):
        fixtures = ROOT / 'test/parity/fixtures/watch-sdk'
        provenance = json.loads((fixtures / 'SOURCE.json').read_text())
        for name, row in provenance['files'].items():
            data = (fixtures / name).read_bytes()
            self.assertEqual(hashlib.sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest(),
                             row['blob'])
        common = '#include "RiscBatteryGaugeV1.h"\n#include "RiscDisplayPowerV1.h"\n#include "RiscFrontlightV1.h"\n'
        bodies = {
            'local': '''
void exercise(risc_battery_sample_v1 *battery, risc_display_power_api_v1 *power,
              risc_frontlight_api_v1 *light) {
    battery->flags = RISC_BATTERY_CHARGING;
    (void)power->prepare_sleep(power->context);
    (void)power->resume(power->context);
    (void)light->set(light->context, 1, 2, 3);
    (void)light->off(light->context);
}
''',
            'reader': '''
void exercise(risc_battery_sample_v1 *battery, risc_display_power_api_v1 *power,
              risc_frontlight_api_v1 *light) {
    uint64_t grant = 0;
    uint16_t level = 0, maximum = 1;
    battery->charging = 1;
    (void)power->acquire(power->context, &grant);
    (void)power->release(power->context, grant);
    (void)light->set_level(light->context, level, maximum);
    (void)light->get_level(light->context, &level, &maximum);
}
''',
        }
        with tempfile.TemporaryDirectory() as tmp:
            for cohort, body in bodies.items():
                source = Path(tmp) / (cohort + '.c')
                source.write_text(common + body)
                for header_cohort in bodies:
                    command = ['cc', '-std=c11', '-Wall', '-Wextra', '-Werror', '-c']
                    if header_cohort == 'reader':
                        command += ['-I', str(ROOT / 'sdk/reader-compat')]
                    command += ['-I', str(ROOT / 'sdk/driver'),
                                '-I', str(ROOT / 'test/parity/fixtures/watch-sdk'), str(source),
                                '-o', str(Path(tmp) / 'test.o')]
                    result = subprocess.run(command, capture_output=True, text=True)
                    with self.subTest(source=cohort, headers=header_cohort):
                        if cohort == header_cohort:
                            self.assertEqual(result.returncode, 0, result.stderr)
                        else:
                            self.assertNotEqual(result.returncode, 0,
                                                'incompatible contracts silently interchanged')


if __name__ == '__main__':
    unittest.main()
