"""70-cpu-pin-plan.md: the iOS 17 storage boot's CPU speed pin (ApplePMGRCPUFixedFreq). No phone."""

import json
import unittest
from pathlib import Path

from plusra1n.boot17 import (BOOT_ARGS_MAX, CPU_FIXED_FREQ_ARG, CPU_FIXED_MHZ, cpu_fixed_mhz, effective_ibec_args,
                             pin_in, storage_boot_args)
from plusra1n.core import PortError, Project

ROOT = Path(__file__).resolve().parents[1]
BASE = 'rd=disk1s8 debug=0x2014e -v keepsyms=1 panic=0 wdt=-1 aks-endpoint=0'
IB17 = json.loads((ROOT / 'profiles/targets/n66ap-21H461/ibec-patches.json').read_text())['patches']


class PinTests(unittest.TestCase):
    def test_only_traced_table_states(self):
        self.assertEqual(CPU_FIXED_MHZ, (396, 600, 912))
        self.assertIsNone(cpu_fixed_mhz(BASE))
        for mhz in CPU_FIXED_MHZ:
            self.assertEqual(cpu_fixed_mhz(f'{BASE} {CPU_FIXED_FREQ_ARG}={mhz}'), mhz)

    def test_refuses_other_speeds_and_typos(self):
        for bad in ('6000', '9120', '1848', '1200', '0', '', '600MHz', '-600', '0x258'):
            with self.assertRaises(PortError, msg=bad):
                cpu_fixed_mhz(f'{BASE} {CPU_FIXED_FREQ_ARG}={bad}')
        for name in ('ApplePMGRCPUFixedFreq ', 'applepmgrcpufixedfreq=600', 'ApplePMGRCpuFixedFreq=600',
                     'ApplePMGRGPUFixedFreq=600', 'ApplePMGRSOCFixedFreq=600'):
            with self.assertRaises(PortError, msg=name):
                cpu_fixed_mhz(f'{BASE} {name.strip()}' if '=' in name else f'{BASE} {name.strip()}=600x')

    def test_refuses_values_the_kernel_reads_differently(self):
        # PE_parse_boot_argn: leading 0 = octal ('0600' -> 384); unparsable text is copied into the 4-byte value
        # ('0912' -> '091' -> 3225904 -> 1848 MHz). Non-ASCII digits and separators other than space take the same path.
        for bad in ('0912', '0600', '00396', '\uff16\uff10\uff10', '\u0666\u0660\u0660', '600\u00a0', '600\n', '600\t',
                    '+600', '600 '.strip() + '\x0b'):
            with self.assertRaises(PortError, msg=repr(bad)):
                cpu_fixed_mhz(f'{BASE} {CPU_FIXED_FREQ_ARG}={bad}')
        with self.assertRaises(PortError):
            cpu_fixed_mhz(f'{BASE}\n{CPU_FIXED_FREQ_ARG}=600')

    def test_refuses_two_pins(self):
        with self.assertRaises(PortError):
            cpu_fixed_mhz(f'{BASE} {CPU_FIXED_FREQ_ARG}=600 {CPU_FIXED_FREQ_ARG}=600')

    def test_refuses_clpc_and_cpu_count_args(self):
        for extra in ('clpc-cpu-mhz=600', 'clpc=1', 'cpus=2', 'cpumask=3', 'wfi=1'):
            with self.assertRaises(PortError, msg=extra):
                cpu_fixed_mhz(f'{BASE} {extra}')

    def test_effective_string_matches_the_ibec_patch(self):
        args = f'{BASE} {CPU_FIXED_FREQ_ARG}=600'
        effective = effective_ibec_args(args, IB17)
        self.assertIn('cpus=1 wfi=0      ', effective)
        self.assertTrue(effective.endswith(f'aks-endpoint=0 {CPU_FIXED_FREQ_ARG}=600'))
        self.assertEqual(len(effective), len(args))

    def test_build_read_back_accepts_the_real_ibec_string(self):
        args = storage_boot_args(Project(ROOT, 'n66ap-20B82'))
        effective = effective_ibec_args(args, IB17)
        self.assertIn(' cpus=1 wfi=0       wdt=-1 ', effective)
        self.assertEqual(pin_in(effective), cpu_fixed_mhz(args))
        with self.assertRaises(PortError):           # the profile check itself still refuses cpus=/wfi=
            cpu_fixed_mhz(effective)

    def test_pin_only_on_the_samsung_board(self):
        project = Project(ROOT, 'n66ap-20B82')
        project.profile = {**project.profile, 'device': {**project.profile['device'], 'cpid': '0x8003'}}
        with self.assertRaises(PortError):
            storage_boot_args(project)

    def test_profile_pins_600_and_fits(self):
        args = storage_boot_args(Project(ROOT, 'n66ap-20B82'))
        self.assertEqual(cpu_fixed_mhz(args), 600)
        self.assertLessEqual(len(args), BOOT_ARGS_MAX)
        self.assertLess(BOOT_ARGS_MAX, 608)

    def test_tsmc_profile_never_carries_the_pin(self):
        text = (ROOT / 'profiles/targets/n66map-20B82/target.json').read_text()
        self.assertNotIn('FixedFreq', text)


class WiringTests(unittest.TestCase):
    def setUp(self):
        self.src = (ROOT / 'src/plusra1n/boot17.py').read_text()

    def test_build_reads_the_string_back_from_the_patched_ibec(self):
        build = self.src[self.src.index('def build_storage17'):self.src.index('def boot_storage17')]
        self.assertLess(build.index('apply_ibec_patches('), build.index("patched.count(effective + b'\\0') == 1"))
        self.assertLess(build.index("patched.count(effective + b'\\0') == 1"), build.index("make_image(project, ibec"))
        self.assertIn("'cpu_fixed_mhz': cpu_fixed_mhz(arguments)", build)

    def test_boot_rechecks_and_asks_before_any_phone_action(self):
        boot = self.src[self.src.index('def boot_storage17'):]
        check = "pin = cpu_fixed_mhz(record.get('boot_args') or '')"
        token = "f'CPU {pin}'"
        self.assertLess(boot.index(check), boot.index('confirm_action('))
        self.assertLess(boot.index(token), boot.index('query_device(project, require_dfu=True)'))
        self.assertLess(boot.index(token), boot.index("'gaster'"))


if __name__ == '__main__':
    unittest.main()
