"""CTRR-disable patch for the iOS 17 (A9) research track. Pure; runs against the real kernel only when present."""
import json
import struct
import unittest
from pathlib import Path

from plusra1n.core import PortError
from plusra1n.kernel_ctrr import apply_ctrr_disable

PROFILE = json.loads((Path(__file__).resolve().parents[1]
                      / 'profiles/targets/n66ap-21H461/ctrr-disable.json').read_text())
REAL_KERNEL = Path.home() / 'Developer/plusra1n-research/ios17/k17.raw'


class FakeKC:
    """Maps VA->offset for a flat buffer whose VA base is the lowest site VA minus its offset guess."""
    def __init__(self, base_va, base_off):
        self.base_va, self.base_off = base_va, base_off

    def offset(self, va):
        return va - self.base_va + self.base_off


class ProfileShapeTests(unittest.TestCase):
    def test_counts_and_encodings(self):
        sites = PROFILE['sites']
        self.assertEqual(len(sites), 18)
        # 6 lockdown writes + the 2 region-bound writes in the __LAST pinst stubs the start path calls.
        self.assertEqual(sum(s['kind'] == 'nop_write' for s in sites), 8)
        self.assertEqual({s['va'] for s in sites if int(s['va'], 16) >= 0xfffffff0078c0000},
                         {'0xfffffff0078c0028', '0xfffffff0078c0030'})
        self.assertEqual(sum(s['kind'] == 'read_zero' for s in sites), 10)
        for s in sites:
            exp, repl = int(s['expected'], 16), int(s['replacement'], 16)
            # every expected word is an MSR/MRS of S3_4_C15_C2_x (0xd51cf2xx / 0xd53cf2xx)
            self.assertIn(exp & 0xfffffe00, (0xd51cf200, 0xd53cf200), f"{s['va']} not a CTRR access")
            if s['kind'] == 'nop_write':
                self.assertEqual(repl, 0xd503201f)
            else:
                self.assertEqual(repl & 0xffffffe0, 0xd2800000)
                self.assertEqual(repl & 0x1f, exp & 0x1f)        # same destination register


class ApplyTests(unittest.TestCase):
    def synthetic(self):
        # Pack the 16 original words at fixed offsets; VA = 0x100000 + index*4, offset = index*4.
        sites = sorted(PROFILE['sites'], key=lambda s: int(s['va'], 16))
        buf = bytearray(len(sites) * 4)
        remapped = []
        for i, s in enumerate(sites):
            struct.pack_into('<I', buf, i * 4, int(s['expected'], 16))
            remapped.append({**s, 'va': hex(0x100000 + i * 4)})
        return bytes(buf), {'schema': 1, 'sites': remapped}, FakeKC(0x100000, 0)

    def test_applies_all_sites_and_leaves_nothing_else(self):
        buf, prof, kc = self.synthetic()
        out = apply_ctrr_disable(buf, kc, prof)
        # exactly the 16 words changed, each to NOP or MOVZ
        for i, s in enumerate(prof['sites']):
            w = struct.unpack_from('<I', out, i * 4)[0]
            self.assertIn(w, (0xd503201f, 0xd2800000 | (int(s['expected'], 16) & 0x1f)))

    def test_refuses_wrong_original(self):
        buf, prof, kc = self.synthetic()
        bad = bytearray(buf)
        struct.pack_into('<I', bad, 0, 0xdeadbeef)
        with self.assertRaises(PortError):
            apply_ctrr_disable(bytes(bad), kc, prof)

    @unittest.skipUnless(REAL_KERNEL.is_file(), 'iOS 17 kernel not extracted on this Mac')
    def test_real_kernel_exact_sites(self):
        from plusra1n.kc import KC
        kc = KC(REAL_KERNEL)
        data = KC(REAL_KERNEL).data
        out = apply_ctrr_disable(data, kc, PROFILE)
        site_offsets = {kc.offset(int(s['va'], 16)) for s in PROFILE['sites']}
        # Exactly the profiled CTRR words change (16 in __TEXT_EXEC + 2 in the __LAST pinst stubs); every differing byte lies inside one of those words.
        changed_words = {i & ~3 for i in range(len(data)) if data[i] != out[i]}
        self.assertEqual(changed_words, site_offsets)
        for s in PROFILE['sites']:
            off = kc.offset(int(s['va'], 16))
            self.assertEqual(struct.unpack_from('<I', out, off)[0], int(s['replacement'], 16))


if __name__ == '__main__':
    unittest.main()
