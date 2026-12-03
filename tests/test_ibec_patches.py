import struct
import unittest

from plusra1n.core import PortError
from plusra1n.sshrd import apply_ibec_patches


class IbecPatchTests(unittest.TestCase):
    def image(self):
        data = bytearray(0x1000)
        struct.pack_into('<II', data, 0xb90, 0xb5000040, 0x940010f1)     # cbnz x0,+8 ; bl <arm watchdog>
        return bytes(data)

    def test_patches_only_the_profiled_word(self):
        out = apply_ibec_patches(self.image(), [{'offset': '0xb90', 'expected': '0xb5000040', 'replacement': '0x14000002'}])
        self.assertEqual(struct.unpack_from('<I', out, 0xb90)[0], 0x14000002)
        changed = [i for i in range(0, 0x1000, 4) if out[i:i + 4] != self.image()[i:i + 4]]
        self.assertEqual(changed, [0xb90])

    def test_string_patch_is_same_length_and_unique(self):
        data = self.image()[:0x100] + b'rd=md0 -v keepsyms=1 panic=0 wdt=-1\0' + self.image()[0x124:]
        out = apply_ibec_patches(data, [{'find_ascii': 'keepsyms=1 panic=0', 'replace_ascii': 'cpus=1 wfi=0      '}])
        self.assertIn(b'rd=md0 -v cpus=1 wfi=0       wdt=-1\0', out)
        self.assertEqual(len(out), len(data))
        with self.assertRaisesRegex(PortError, 'length'):
            apply_ibec_patches(data, [{'find_ascii': 'panic=0', 'replace_ascii': 'cpus=1 wfi=0'}])
        with self.assertRaisesRegex(PortError, 'exactly once'):
            apply_ibec_patches(data, [{'find_ascii': 'absent', 'replace_ascii': 'ABSENT'}])

    def test_refuses_a_different_word_or_offset(self):
        with self.assertRaisesRegex(PortError, 'refusing'):
            apply_ibec_patches(self.image(), [{'offset': '0xb94', 'expected': '0xb5000040', 'replacement': '0x14000002'}])
        with self.assertRaisesRegex(PortError, 'outside'):
            apply_ibec_patches(self.image(), [{'offset': '0x2000', 'expected': '0x0', 'replacement': '0x0'}])


class MonitorPatchProfileTests(unittest.TestCase):
    def test_monitor_patches_only_change_the_two_exit_values_on_both_boards(self):
        import json
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        a, b = (json.loads((root / f'profiles/targets/{t}/monitor-patches.json').read_text())
                for t in ('n66ap-21H461', 'n66map-21H461'))
        self.assertEqual(a, b)
        self.assertEqual({(p['offset'], p['expected'], p['replacement']) for p in a['patches']},
                         {('0x5cb0', '0x52b00008', '0x52800008'), ('0x5cb8', '0x52a00208', '0x52a00608'),
                          ('0x5d00', '0x52b00008', '0x52800008'), ('0x5d08', '0x52a00208', '0x52a00608')})
