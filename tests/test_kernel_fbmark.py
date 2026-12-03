import json
import struct
import unittest
from pathlib import Path

from plusra1n.core import PortError
from plusra1n import kernel_fbmark as fb

ROOT = Path(__file__).resolve().parents[1]
REAL_RAW = Path.home() / 'Developer/plusra1n-research/ios17/k17.raw'
LADDER = json.loads((ROOT / 'profiles/targets/n66ap-21H461/fb-ladder.json').read_text())


def adr_target(word: int, at: int) -> int:
    assert word & 0x9f000000 == 0x10000000
    imm = ((word >> 5) & 0x7ffff) << 2 | (word >> 29) & 3
    if imm & (1 << 20):
        imm -= 1 << 21
    return at + imm


class EncodingTests(unittest.TestCase):
    def test_b_roundtrips_forward_and_back(self):
        for delta in (4, -4, 0x8040, -0x44e4, (1 << 25) * 4 - 4, -(1 << 25) * 4):
            self.assertEqual(fb._b_target(fb._b(delta), 0x1000), 0x1000 + delta)

    def test_b_rejects_unaligned_and_out_of_range(self):
        with self.assertRaises(PortError):
            fb._b(6)
        with self.assertRaises(PortError):
            fb._b((1 << 25) * 4)

    def test_adr_roundtrips(self):
        for delta in (0, 4, 0x5c, -0x100, (1 << 20) - 1, -(1 << 20)):
            self.assertEqual(adr_target(fb._adr(9, delta), 0x4000), 0x4000 + delta)
        self.assertEqual(fb._adr(11, 0x88), 0x1000044b)      # clang: adr x11, data (+0x88)

    def test_colour_encodes_movz_movk(self):
        for colour in (0xffffffff, 0x0000ff00, 0x12345678, 0):
            movz, movk = fb._encode_colour(colour)
            self.assertEqual(((movk >> 5) & 0xffff) << 16 | (movz >> 5) & 0xffff, colour)
        with self.assertRaises(PortError):
            fb._encode_colour(0x1_0000_0000)

    def test_pc_relative_classes(self):
        for word in (0x14000010, 0x94000010, 0x54000041, 0xb4000189, 0x36080040, 0x10000449, 0x90000009,
                     0x58000040, 0xd61f0200, 0xd63f0100, 0xd65f03c0):
            self.assertTrue(fb.pc_relative(word), hex(word))
        for word in (0xf9400696, 0xd2800000, 0xd5033b9f, 0xaa1303fe, 0xaa1e03e1, 0xd503201f):
            self.assertFalse(fb.pc_relative(word), hex(word))

    def test_no_marker_after_arm_vm_init_zeroes_the_bootstrap_tables(self):
        # arm_vm_init zeroes the bootstrap root/L2 tables at +0x214: a later screen write faults (hardware 2026-12-02).
        arm_vm_init, arm_init = 0xfffffff007337f48, 0xfffffff0078b1a3c
        last_safe = int(LADDER['last_safe_va'], 16)
        self.assertEqual(last_safe, arm_vm_init + 0x214)
        post_vm = (0xfffffff0078806f8, 0xfffffff007881f10, 0xfffffff007881834, 0xfffffff007333de4,
                   0xfffffff00733f44c, 0xfffffff007880d14, 0xfffffff007882dbc)   # functions arm_init calls after it
        for point in LADDER['checkpoints']:
            va = int(point['va'], 16)
            self.assertFalse(last_safe <= va < arm_vm_init + 0x2000, point['label'])   # inside arm_vm_init: never
            post = arm_init + 0x5a0 <= va < arm_init + 0xe00 or any(fn <= va < fn + 0x400 for fn in post_vm)
            if point.get('kind') == 'io':
                self.assertFalse(va < arm_init + 0x5a0 and arm_init <= va, point['label'])  # ml_io_map needs the VM
            else:
                self.assertFalse(post, point['label'])            # table-borrowing kinds only before the zeroing

    def test_ladder_profile_is_well_formed(self):
        self.assertEqual(LADDER['schema'], 1)
        self.assertTrue(LADDER['applies_to_both_boards'])
        points = LADDER['checkpoints']
        self.assertEqual(len({p['va'] for p in points}), len(points))
        self.assertLess(len(points), fb.MAX_BANDS)
        for point in points:
            self.assertFalse(fb.pc_relative(int(point['expected'], 16)))
            self.assertTrue(point['label'])
            self.assertIn(point.get('kind', 'paint'), fb.KINDS)


@unittest.skipUnless(REAL_RAW.is_file(), 'iOS 17 decoded kernel (k17.raw) not present on this Mac')
class RealKernelTests(unittest.TestCase):
    """Inject the markers into Apple's iOS 17.7.11 kernel and verify every invariant."""

    def setUp(self):
        from plusra1n.kc import KC
        from plusra1n.kernel_a9errata import apply_a9_errata
        self.kc = KC(REAL_RAW)
        self.pristine = REAL_RAW.read_bytes()
        # The build applies the markers after the A9 errata swap (checkpoint words are as they are then).
        errata = json.loads((ROOT / 'profiles/targets/n66ap-21H461/a9-errata.json').read_text())
        self.kernel = apply_a9_errata(self.pristine, self.kc, errata)['patched']

    def word(self, data, va):
        return struct.unpack_from('<I', data, self.kc.offset(va))[0]

    def test_entry_marker_alone(self):
        rec = fb.apply_fb_marker(self.kernel, self.kc, colour=0x00ff0000)
        out = rec.pop('patched')
        ev, cave, orig = (int(rec[k], 16) for k in ('entry_va', 'cave_va', 'original_target'))
        self.assertEqual(fb._b_target(self.word(out, ev), ev), cave)
        self.assertEqual(fb._b_target(self.word(out, cave + fb.E_BACK * 4), cave + fb.E_BACK * 4), orig)
        self.assertEqual(adr_target(self.word(out, cave + fb.E_ADR * 4), cave + fb.E_ADR * 4), int(rec['data_va'], 16))
        movz, movk = (self.word(out, cave + i * 4) for i in fb.E_COLOUR)
        self.assertEqual(((movk >> 5) & 0xffff) << 16 | (movz >> 5) & 0xffff, 0x00ff0000)
        changed = sum(1 for i in range(0, len(self.kernel), 4) if self.kernel[i:i + 4] != out[i:i + 4])
        self.assertEqual(changed, 1 + len(fb.ENTRY_STUB))

    def test_ladder_hooks_every_checkpoint_and_returns(self):
        points = LADDER['checkpoints']
        rec = fb.apply_fb_ladder(self.kernel, self.kc, checkpoints=points, io_map=LADDER['ml_io_map'])
        out = rec.pop('patched')
        cave, data = int(rec['cave_va'], 16), int(rec['data_va'], 16)
        self.assertEqual(data % 16, 0)
        self.assertEqual([b['band'] for b in rec['bands']], list(range(len(points) + 1)))
        stub = cave + len(fb.ENTRY_STUB) * 4
        total = 0
        for band, point in enumerate(points, start=1):
            va = int(point['va'], 16)
            template, (adr_at, adr_reg), (band_at, band_reg), colour_at = fb.KINDS[point.get('kind', 'paint')]
            size = len(template) + 2
            self.assertEqual(fb._b_target(self.word(out, va), va), stub)                    # hook -> stub
            words = [self.word(out, stub + i * 4) for i in range(size)]
            fixed = [i for i, w in enumerate(template) if w is not None]
            self.assertEqual([words[i] for i in fixed], [template[i] for i in fixed])     # template intact
            self.assertEqual(words[adr_at] & 0x1f, adr_reg)
            self.assertEqual(adr_target(words[adr_at], stub + adr_at * 4), data)
            want_band = band + 1 if point.get('kind') == 'io' else band                    # io: (k+1) from the top
            self.assertEqual(words[band_at], 0xd2800000 | want_band << 5 | band_reg)
            self.assertEqual(words[-2], int(point['expected'], 16))                       # original instruction
            self.assertEqual(fb._b_target(words[-1], stub + (size - 1) * 4), va + 4)      # and back
            stub += size * 4
            total += size
        code = len(fb.ENTRY_STUB) + total
        changed = sum(1 for i in range(0, len(self.kernel), 4) if self.kernel[i:i + 4] != out[i:i + 4])
        self.assertEqual(changed, 1 + len(points) + code)
        off = self.kc.offset(data)
        self.assertEqual(out[off:off + fb.DATA_BYTES], b'\0' * fb.DATA_BYTES)

    def test_screen_is_mapped_before_any_post_mmu_band(self):
        kinds = [p.get('kind', 'paint') for p in LADDER['checkpoints']]
        self.assertEqual(kinds.count('map_fb'), 1)
        first_sp = kinds.index('sp')
        self.assertLess(kinds.index('map_fb'), first_sp)
        self.assertNotIn('paint', kinds[kinds.index('map_fb') + 2:])   # TPIDR-only stubs: before the MMU switch only
        self.assertLessEqual(set(kinds[first_sp:]), {'sp', 'io'})       # once in arm_init, stack or io stubs only
        if 'io' in kinds:                                               # io (needs the VM) strictly after every sp
            self.assertNotIn('sp', kinds[kinds.index('io'):])

    def test_cumulative_mode_paints_from_the_top(self):
        points = LADDER['checkpoints']
        rec = fb.apply_fb_ladder(self.kernel, self.kc, checkpoints=points, cumulative=True,
                                 io_map=LADDER['ml_io_map'])
        out = rec.pop('patched')
        stub = int(rec['cave_va'], 16) + len(fb.ENTRY_STUB) * 4
        for band, point in enumerate(points, start=1):
            kind = point.get('kind', 'paint')
            template, _, (band_at, band_reg), _ = fb.KINDS[kind]
            words = [self.word(out, stub + i * 4) for i in range(len(template) + 2)]
            if kind == 'io':                                                           # own layout, tested below
                stub += (len(template) + 2) * 4
                continue
            if point.get('solo'):                                                      # probe: its own band only
                self.assertEqual(words[band_at], 0xd2800000 | band << 5 | band_reg)
                self.assertEqual(words[band_at + 1:band_at + 3], template[band_at + 1:band_at + 3])
                stub += (len(template) + 2) * 4
                continue
            self.assertEqual(words[band_at], 0xd2800000 | (band + 1) << 5 | band_reg)   # k+1 bands
            self.assertEqual(words[band_at + 1], fb.CUMULATIVE_MUL[kind])               # count = (k+1) * band
            self.assertEqual(words[band_at + 2], fb.NOP)                                # start stays at the top
            stub += (len(template) + 2) * 4

    def test_io_markers_call_ml_io_map_and_restore_everything(self):
        points = LADDER['checkpoints']
        rec = fb.apply_fb_ladder(self.kernel, self.kc, checkpoints=points, cumulative=True, io_map=LADDER['ml_io_map'])
        out = rec.pop('patched')
        io_map = int(LADDER['ml_io_map']['va'], 16)
        stub = int(rec['cave_va'], 16) + len(fb.ENTRY_STUB) * 4
        seen = 0
        for band, point in enumerate(points, start=1):
            template = fb.KINDS[point.get('kind', 'paint')][0]
            if point.get('kind') == 'io':
                words = [self.word(out, stub + i * 4) for i in range(len(template) + 2)]
                bl = words[fb.IO_BL]
                self.assertEqual(bl & 0xfc000000, 0x94000000)
                self.assertEqual(fb._b_target(0x14000000 | (bl & 0x3ffffff), stub + fb.IO_BL * 4), io_map)
                self.assertEqual(words[18], 0xd2800000 | (band + 1) << 5 | 12)            # (k+1) bands from the top
                # every register the call can clobber is saved and restored in matching slots
                saves, restores = template[1:11], template[38:48]
                self.assertTrue(all(w & 0xffc00000 == 0xa9000000 for w in saves))       # stp (signed offset)
                self.assertTrue(all(w & 0xffc00000 == 0xa9400000 for w in restores))    # ldp (signed offset)
                pair = lambda w: w & 0x3fffff                                           # Rt, Rn, Rt2, imm7
                self.assertEqual({pair(w) for w in saves}, {pair(w) for w in restores})
                regs = {w & 0x1f for w in saves} | {(w >> 10) & 0x1f for w in saves}
                self.assertEqual(regs, set(range(19)) | {30})                            # x0-x18 and x30
                seen += 1
            stub += (len(template) + 2) * 4
        self.assertGreater(seen, 0)
        with self.assertRaisesRegex(PortError, 'ml_io_map'):
            fb.apply_fb_ladder(self.kernel, self.kc, checkpoints=points, io_map={'va': LADDER['ml_io_map']['va'],
                                                                                  'expected_first_word': '0xdeadbeef'})

    def test_refuses_a_wrong_checkpoint_word(self):
        point = dict(LADDER['checkpoints'][0], expected='0xdeadbeef')
        with self.assertRaisesRegex(PortError, 'expected'):
            fb.apply_fb_ladder(self.kernel, self.kc, checkpoints=[point])

    def test_refuses_a_pc_relative_checkpoint(self):
        va = 0xfffffff0071d4078 + 0x10                       # adrp x0, ... in start_first_cpu
        word = self.word(self.kernel, va)
        with self.assertRaisesRegex(PortError, 'PC-relative'):
            fb.apply_fb_ladder(self.kernel, self.kc, checkpoints=[{'va': f'{va:#x}', 'expected': f'{word:#010x}'}])


if __name__ == '__main__':
    unittest.main()
