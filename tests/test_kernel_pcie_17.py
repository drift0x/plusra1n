import json
import unittest
from pathlib import Path

from plusra1n.core import PortError

ROOT = Path(__file__).resolve().parents[1]
RESEARCH = Path.home() / 'Developer/plusra1n-research/ios17'
KC_P5 = RESEARCH / '2026-12-05-pcie-study/k743602c2.raw'          # the booted P5 charging kernel, decoded
DONOR = RESEARCH / 'k16-ipad6f.raw'
PROFILE = ROOT / 'profiles/targets/n66ap-21H461/pcie-rehost.json'


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.spec = json.loads(PROFILE.read_text())

    def test_profile_validates_as_a_rehost_profile(self):
        from plusra1n.kernel_rehost import validate_profile
        stages = validate_profile(self.spec)
        self.assertEqual([(s['id'], s['donor'].rsplit('.', 1)[-1], s['slot'].rsplit('.', 1)[-1]) for s in stages],
                         [('PC1', 'AppleEmbeddedPCIE', 'AppleEmbeddedPCIE'), ('PC2', 'AppleS800xPCIe', 'AppleT8010PCIe'),
                          ('PC3', 'AppleS8000PCIe', 'AppleT8010PDMAudio')])
        self.assertEqual([len(s['bindings']) for s in stages], [122, 150, 196])

    def test_pc1_rebinds_only_the_port_control_lookup_and_evicts_the_a10_pcie(self):
        pc1 = self.spec['stages'][0]
        self.assertTrue(pc1['same_bundle'] and pc1['fold_adrp_add'])
        self.assertEqual({r['kext'].rsplit('.', 1)[-1] for r in pc1['rebind'].values()},
                         {'IONVMeFamily', 'AppleOLYHAL', 'AppleBasebandN71'})
        self.assertEqual({(r['old'], r['donor']) for r in pc1['rebind'].values()},
                         {('0xfffffff0066761f8', '0xfffffff005ecd1f8')})
        self.assertEqual(list(pc1['evict']), ['com.apple.driver.AppleT8010PCIe'])
        self.assertEqual(pc1['evict']['com.apple.driver.AppleT8010PCIe']['stale_pointers'], 170)
        self.assertEqual(pc1['slot_overrides'], {'0xfffffff006e1bb70': {
            'target': '0xfffffff00654d290', 'why': pc1['slot_overrides']['0xfffffff006e1bb70']['why']}})

    def test_gates_pin_every_kext_the_bindings_reach(self):
        self.assertEqual(sorted(self.spec['checks']['kext_sha256']), [
            'com.apple.driver.AppleARMPlatform', 'com.apple.driver.AppleBasebandN71', 'com.apple.driver.AppleBasebandPCI',
            'com.apple.driver.AppleOLYHAL', 'com.apple.driver.IODARTFamily', 'com.apple.iokit.IONVMeFamily',
            'com.apple.iokit.IOPCIFamily'])

    def test_e1_holds_nvme_and_baseband_pci(self):
        from plusra1n.kernel_pcie_17 import HOLDS, VARIANTS
        self.assertEqual(VARIANTS['e1'], ('H1', 'H2'))
        for bundle, personality, key, old, new in HOLDS.values():
            self.assertEqual(len(old), len(new))
        self.assertEqual(HOLDS['H1'][3:], ('0x2002106b', '0xdead106b'))

    def test_e2_releases_nvme_but_holds_every_nand_writer(self):
        from plusra1n.kernel_pcie_17 import CODE_HOLDS, HOLDS, VARIANTS
        e2 = VARIANTS['e2']
        self.assertNotIn('H1', e2)
        self.assertEqual(set(e2), {'H2', 'H3', 'H4a', 'H4b', 'H4c', 'H4d', 'H5a', 'H5b', 'H5c'})
        for hid in e2:
            if hid in CODE_HOLDS:
                va, old, new, why = CODE_HOLDS[hid]
                self.assertEqual(len(old), len(new))
                self.assertGreater(len(why), 20)
            else:
                self.assertEqual(len(HOLDS[hid][3]), len(HOLDS[hid][4]), hid)
        self.assertEqual(CODE_HOLDS['H5b'][2], (0x52800000, 0xd65f03c0))      # mov w0,#0; ret

    def test_build_requires_the_charging_kernel(self):
        src = (ROOT / 'src/plusra1n/kernel_ios17.py').read_text()
        self.assertIn("require(sn2400 and charging, '--pcie is profiled on the P5 charging kernel", src)


@unittest.skipUnless(KC_P5.is_file() and DONOR.is_file(), 'P5 kernel or the 16.7.16 iPad donor not present on this Mac')
class BuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from plusra1n.kc import KC
        cls.kc = KC(KC_P5)
        cls.spec = json.loads(PROFILE.read_text())

    def test_gates_pass_on_the_p5_kernel(self):
        from plusra1n.kernel_pcie_17 import gates
        self.assertEqual(gates(self.kc, self.spec), {'kexts': 7, 'parent_slots': 1})

    def test_a_changed_dependency_is_refused(self):
        from plusra1n.kernel_pcie_17 import gates
        bad = json.loads(json.dumps(self.spec))
        bad['checks']['kext_sha256']['com.apple.iokit.IOPCIFamily'] = '0' * 64
        with self.assertRaisesRegex(PortError, 'IOPCIFamily is not the code'):
            gates(self.kc, bad)
        bad = json.loads(json.dumps(self.spec))
        bad['checks']['parent_slots'][0]['target'] = '0xfffffff0077e21e4'
        with self.assertRaisesRegex(PortError, 'slot 160'):
            gates(self.kc, bad)

    def test_code_holds_match_the_p5_ionvme_bytes(self):
        import struct
        from plusra1n.kernel_pcie_17 import CODE_HOLDS, apply_code_hold
        data = KC_P5.read_bytes()
        for hid, (va, old, new, _) in CODE_HOLDS.items():
            self.assertEqual(struct.unpack_from(f'<{len(old)}I', data, self.kc.offset(va)), old, hid)
            out = apply_code_hold(data, self.kc, hid)
            self.assertEqual(struct.unpack_from(f'<{len(new)}I', out, self.kc.offset(va)), new, hid)
            with self.assertRaisesRegex(PortError, 'refusing'):
                apply_code_hold(out, self.kc, hid)

    def test_ios17_twins_still_name_the_classes_before_the_stages(self):
        from plusra1n.kernel_pcie_17 import check_unique_classes
        with self.assertRaisesRegex(PortError, 'AppleS800xPCIe'):
            check_unique_classes(self.kc, self.spec)


if __name__ == '__main__':
    unittest.main()
