import json
import unittest
from pathlib import Path

from plusra1n.core import PortError

ROOT = Path(__file__).resolve().parents[1]
K17 = Path.home() / 'Developer/plusra1n-research/ios17/k17.raw'
DONOR = Path.home() / 'plusra1n/work/targets/n66ap-20H392/kernel-inputs/iphone7_bootstrap/kernel.research.raw'
PROFILE = ROOT / 'profiles/targets/n66ap-21H461/d2255-bindings.json'


class ProfileTests(unittest.TestCase):
    def test_config_and_both_boards(self):
        spec = json.loads(PROFILE.read_text())
        self.assertEqual(spec['config'], {'callback_target': '0xfffffff005f14498', 'removed_relocations': 943,
                                          'slide_offsets': 357855, 'kext_count': 226, 'marker': None,
                                          'preserve_text_span': True})
        self.assertEqual((len(spec['bindings']), len(spec['private_virtual_targets'])), (68, 47))
        self.assertEqual(spec['bindings']['0xfffffff005d62510'], '0xfffffff005f14498')       # PowerSource callback
        self.assertEqual(spec['bindings']['0xfffffff005c801dc'], '0xfffffff005f1d1e0')       # native TempSensor factory
        other = json.loads((ROOT / 'profiles/targets/n66map-21H461/d2255-bindings.json').read_text())
        self.assertEqual(other, spec)

    def test_config_keys_are_accepted(self):
        from plusra1n import kernel_d2255
        cfg = kernel_d2255.config_for(PROFILE)
        self.assertIsNone(cfg['marker'])
        self.assertEqual(cfg['callback'][1], 0xfffffff005f14498)


@unittest.skipUnless(K17.is_file() and DONOR.is_file(), 'iOS 17 kernel or the N66 15.8.8 donor not present on this Mac')
class GateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from plusra1n.kc import KC
        cls.target, cls.donor = KC(K17), KC(DONOR)
        cls.bindings = {int(a, 16): int(b, 16) for a, b in json.loads(PROFILE.read_text())['bindings'].items()}

    def test_gates_pass_on_the_real_kernels(self):
        from plusra1n.kernel_d2255_17 import identity_gates
        record = identity_gates(self.target, self.donor, self.bindings)
        self.assertEqual(record['primitives']['_writeRegs']['target'], '0xfffffff006b7b890')
        self.assertEqual(record['primitives']['_readRegs']['vtable_offset'], '0x5d8')

    def test_swapped_read_write_is_refused(self):
        from plusra1n.kernel_d2255_17 import identity_gates
        bad = dict(self.bindings)
        w = next(a for a, b in bad.items() if b == 0xfffffff006b7b890)
        r = next(a for a, b in bad.items() if b == 0xfffffff006b7bb18)
        bad[w], bad[r] = bad[r], bad[w]
        with self.assertRaisesRegex(PortError, 'donor side'):
            identity_gates(self.target, self.donor, bad)

    def test_unbound_or_moved_primitive_is_refused(self):
        from plusra1n import kernel_d2255_17 as m
        bad = {a: b for a, b in self.bindings.items() if b != 0xfffffff006b7bcf8}      # modReg not bound
        with self.assertRaisesRegex(PortError, 'exactly one donor'):
            m.identity_gates(self.target, self.donor, bad)
        saved = dict(m.PRIMITIVES)
        try:
            m.PRIMITIVES['_writeRegs'] = (0xfffffff006b7bb18, 0x5e0)                  # wrong function for the name
            with self.assertRaisesRegex(PortError, 'is not AppleDialogPMU _writeRegs'):
                m.identity_gates(self.target, self.donor, self.bindings)
        finally:
            m.PRIMITIVES.clear(); m.PRIMITIVES.update(saved)


if __name__ == '__main__':
    unittest.main()


class DevicetreeHoldTests(unittest.TestCase):
    @staticmethod
    def tree(compatible: bytes) -> bytes:
        import struct
        def prop(name, value):
            return name.encode().ljust(32, b'\0') + struct.pack('<I', len(value)) + value + b'\0' * (-len(value) % 4)
        child = struct.pack('<II', 2, 0) + prop('name', b'tristar\0') + prop('compatible', compatible)
        return struct.pack('<II', 1, 1) + prop('name', b'device-tree\0') + child

    def test_replaces_one_entry_in_place(self):
        from plusra1n.devicetree import apply_patches, parse, find
        blob = self.tree(b'gas-gauge,bq27540\0gas-gauge,hdq\0')
        out = apply_patches(blob, [{'kind': 'replace-string-entry', 'node': '/device-tree/tristar', 'property': 'compatible',
                                    'old': 'gas-gauge,hdq', 'new': 'gas-gauge,hld'}])
        self.assertEqual(len(out), len(blob))
        self.assertEqual(find(parse(out), '/device-tree/tristar')['props']['compatible'], b'gas-gauge,bq27540\0gas-gauge,hld\0')

    def test_refuses_unsafe_replacements(self):
        from plusra1n.devicetree import replace_string_entry
        blob = self.tree(b'tristar,cbtl1610\0')
        for old, new, message in (('tristar,cbtl1610', 'tristar,x', 'keep the length'),
                                  ('tristar,cbtl1612', 'tristar,hold1612', 'not exactly one entry'),
                                  ('tristar', 'trisfar', 'not exactly one entry')):            # a prefix is not an entry
            with self.assertRaisesRegex(PortError, message):
                replace_string_entry(blob, '/device-tree/tristar', 'compatible', old, new)


@unittest.skipUnless(K17.is_file(), 'iOS 17 kernel not present on this Mac')
class WalkAndHoldTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from plusra1n.kc import KC
        cls.kc = KC(K17)

    def test_kalloc_walk_reaches_every_kext_with_code(self):
        from plusra1n.kernel_d2255_17 import prelink_walk
        seen = prelink_walk(self.kc)
        self.assertEqual(len(seen), 214)
        self.assertIn('com.apple.driver.AppleD2365PMU', seen)

    def test_charger_personality_hold(self):
        from plusra1n.kc import KC
        from plusra1n.kernel_d2255_17 import hold_personality
        import tempfile
        out = hold_personality(self.kc.data, self.kc, 'com.apple.driver.AppleARMPMU', 'AppleARMCharger', 'IONameMatch',
                               'charger', 'chrghld')
        self.assertEqual(len(out), len(self.kc.data))
        with tempfile.NamedTemporaryFile() as f:
            f.write(out); f.flush()
            k = KC(f.name)
            self.assertEqual(k.kexts['com.apple.driver.AppleARMPMU']['IOKitPersonalities']['AppleARMCharger']['IONameMatch'], 'chrghld')
            self.assertEqual(k.kexts['com.apple.driver.AppleARMPMU']['IOKitPersonalities']['AppleARMPassthroughPowerSource']['IONameMatch'],
                             'charger,passthrough')
        with self.assertRaisesRegex(PortError, 'keep the string length'):
            hold_personality(self.kc.data, self.kc, 'com.apple.driver.AppleARMPMU', 'AppleARMCharger', 'IONameMatch', 'charger', 'x')
