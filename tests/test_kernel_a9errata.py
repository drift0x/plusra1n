import json
import struct
import unittest
from pathlib import Path

from plusra1n.core import PortError
from plusra1n import kernel_fbmark as fb
from plusra1n.kernel_a9errata import NOP, apply_a9_errata

ROOT = Path(__file__).resolve().parents[1]
REAL_RAW = Path.home() / 'Developer/plusra1n-research/ios17/k17.raw'
PROFILE = json.loads((ROOT / 'profiles/targets/n66ap-21H461/a9-errata.json').read_text())


class ProfileTests(unittest.TestCase):
    def test_shape(self):
        self.assertEqual(PROFILE['schema'], 1)
        self.assertTrue(PROFILE['applies_to_both_boards'])
        self.assertEqual(len(PROFILE['remove']['words']), 22)
        self.assertEqual([s['expected'] for s in PROFILE['nop']], ['0xd5181040'])   # msr CPACR_EL1, x0 only
        self.assertEqual([(p['va'], p['expected'], p['replacement']) for p in PROFILE['patch']],
                         [('0xfffffff007337fb8', '0xf9423c29', '0xf9416c29'),       # memSizeActual +0x478 -> +0x2d8
                          ('0xfffffff0075eac7c', '0xb9447108', '0xb942d108')])     # bootFlags +0x470 -> +0x2d0
        block = [int(w, 16) for w in PROFILE['block']['words']]
        self.assertEqual(len(block), 28)
        self.assertEqual(block[0], 0xd538000c)          # mrs x12, MIDR_EL1
        self.assertEqual(block[-1], 0xd5033fdf)         # isb
        # Only x12/x13 (and xzr) are written by the A9 block: the hook site depends on that.
        for w in block:
            if (w & 0xfff00000) == 0xd5300000 or (w & 0x7f800000) in (0x12000000, 0x32000000):  # mrs, and/orr imm
                self.assertIn(w & 0x1f, (12, 13))
        bothboards = json.loads((ROOT / 'profiles/targets/n66map-21H461/a9-errata.json').read_text())
        self.assertEqual(bothboards, PROFILE)


@unittest.skipUnless(REAL_RAW.is_file(), 'iOS 17 decoded kernel (k17.raw) not present on this Mac')
class RealKernelTests(unittest.TestCase):
    def setUp(self):
        from plusra1n.kc import KC
        self.kc = KC(REAL_RAW)
        self.kernel = self.kc.data

    def word(self, data, va):
        return struct.unpack_from('<I', data, self.kc.offset(va))[0]

    def test_replaces_the_a10_block_and_runs_the_a9_block_from_the_hook(self):
        rec = apply_a9_errata(self.kernel, self.kc, PROFILE)
        out = rec.pop('patched')
        remove = int(PROFILE['remove']['va'], 16)
        for n in range(22):
            self.assertEqual(self.word(out, remove + 4 * n), NOP)
        self.assertEqual(self.word(out, remove + 4 * 22) & 0xff00001f, 0xb5000015)    # cbnz x21 follows, untouched
        hook, cave = int(PROFILE['hook']['va'], 16), int(rec['cave_va'], 16)
        self.assertEqual(fb._b_target(self.word(out, hook), hook), cave)
        block = [int(w, 16) for w in PROFILE['block']['words']]
        self.assertEqual([self.word(out, cave + 4 * n) for n in range(28)], block)
        self.assertEqual(self.word(out, cave + 4 * 28), int(PROFILE['hook']['expected'], 16))  # displaced
        self.assertEqual(fb._b_target(self.word(out, cave + 4 * 29), cave + 4 * 29), hook + 4)
        changed = sum(1 for i in range(0, len(self.kernel), 4) if self.kernel[i:i + 4] != out[i:i + 4])
        self.assertEqual(changed, 22 + 1 + 30 + len(PROFILE['nop']) + len(PROFILE['patch']))
        for site in PROFILE['nop']:
            self.assertEqual(self.word(out, int(site['va'], 16)), NOP)

    def test_after_the_a10_cpu_pass(self):
        from plusra1n.kernel_a10cpu import apply_a10_cpu
        cpu = json.loads((ROOT / 'profiles/targets/n66ap-21H461/a10-cpu.json').read_text())
        after = apply_a10_cpu(self.kernel, self.kc, cpu)
        rec = apply_a9_errata(after, self.kc, PROFILE, original=self.kernel)
        out = rec.pop('patched')
        remove = int(PROFILE['remove']['va'], 16)
        self.assertEqual({self.word(out, remove + 4 * n) for n in range(22)}, {NOP})

    def test_markers_take_a_separate_cave(self):
        rec = apply_a9_errata(self.kernel, self.kc, PROFILE)
        out = rec.pop('patched')
        profile = json.loads((ROOT / 'profiles/targets/n66ap-21H461/fb-ladder.json').read_text())
        marks = fb.apply_fb_ladder(out, self.kc, checkpoints=profile['checkpoints'], io_map=profile['ml_io_map'],
                                   status_slot=profile.get('status_slot'))
        errata_end = int(rec['cave_va'], 16) + 30 * 4
        self.assertGreaterEqual(int(marks['cave_va'], 16), errata_end)

    def test_refuses_a_changed_kernel(self):
        bad = bytearray(self.kernel)
        struct.pack_into('<I', bad, self.kc.offset(int(PROFILE['remove']['va'], 16)), 0xdeadbeef)
        with self.assertRaisesRegex(PortError, 'A10 errata block'):
            apply_a9_errata(bytes(bad), self.kc, PROFILE)
        tampered = json.loads(json.dumps(PROFILE))
        tampered['block']['words'][3] = '0xd503201f'
        with self.assertRaisesRegex(PortError, 'pinned hash'):
            apply_a9_errata(self.kernel, self.kc, tampered)


if __name__ == '__main__':
    unittest.main()
