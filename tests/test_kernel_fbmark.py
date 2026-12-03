import hashlib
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
            if point.get('kind') in ('io', 'io_once', 'io_paint', 'io_index', 'io_mark', 'io_panic'):
                self.assertFalse(va < arm_init + 0x5a0 and arm_init <= va, point['label'])  # ml_io_map needs the VM
            else:
                self.assertFalse(post, point['label'])            # table-borrowing kinds only before the zeroing

    def test_ladder_profile_is_well_formed(self):
        self.assertEqual(LADDER['schema'], 1)
        self.assertTrue(LADDER['applies_to_both_boards'])
        points = LADDER['checkpoints']
        self.assertEqual(len({p['va'] for p in points}), len(points))
        self.assertLess(sum(1 for p in points if p.get('kind', 'paint') not in fb.BANDLESS), fb.MAX_BANDS)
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
        from plusra1n.kernel_a10cpu import apply_a10_cpu
        from plusra1n.kernel_ctrr import apply_ctrr_disable
        self.pristine = REAL_RAW.read_bytes()
        # The build applies the markers after the A10 CPU, CTRR and A9 errata passes (checkpoint words are as then).
        target = ROOT / 'profiles/targets/n66ap-21H461'
        cpu = apply_a10_cpu(self.pristine, self.kc, json.loads((target / 'a10-cpu.json').read_text()))
        ctrr = apply_ctrr_disable(cpu, self.kc, json.loads((target / 'ctrr-disable.json').read_text()))
        errata = json.loads((target / 'a9-errata.json').read_text())
        self.kernel = apply_a9_errata(ctrr, self.kc, errata, original=self.pristine)['patched']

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
        rec = fb.apply_fb_ladder(self.kernel, self.kc, checkpoints=points, io_map=LADDER['ml_io_map'],
                                 status_slot=LADDER.get('status_slot'))
        out = rec.pop('patched')
        cave, data = int(rec['cave_va'], 16), int(rec['data_va'], 16)
        self.assertEqual(data % 16, 0)
        self.assertEqual([b['band'] for b in rec['bands']], list(range(len(points) + 1)))
        stub = cave + len(fb.ENTRY_STUB) * 4
        total = 0
        for band, point in enumerate(points, start=1):
            va = int(point['va'], 16)
            template, (adr_at, adr_reg), (band_at, band_reg), colour_at, _ = fb.stub_layout(point)
            size = len(template) + 2
            self.assertEqual(fb._b_target(self.word(out, va), va), stub)                    # hook -> stub
            words = [self.word(out, stub + i * 4) for i in range(size)]
            fixed = [i for i, w in enumerate(template) if w is not None]
            self.assertEqual([words[i] for i in fixed], [template[i] for i in fixed])     # template intact
            self.assertEqual(words[adr_at] & 0x1f, adr_reg)
            self.assertEqual(adr_target(words[adr_at], stub + adr_at * 4), data)
            once_band = 1 + next((i for i, p in enumerate(points) if p.get('kind') == 'io_once'), 0)
            want = band - once_band if point.get('kind') == 'io_paint' else band             # io_paint: strip line
            if band_at is not None:                                                         # io_index: no band field
                self.assertEqual(words[band_at], 0xd2800000 | want << 5 | band_reg)
            self.assertEqual(words[-2], int(point['expected'], 16))                       # original instruction
            self.assertEqual(fb._b_target(words[-1], stub + (size - 1) * 4), va + 4)      # and back
            stub += size * 4
            total += size
        code = len(fb.ENTRY_STUB) + total
        changed = sum(1 for i in range(0, len(self.kernel), 4) if self.kernel[i:i + 4] != out[i:i + 4])
        text = rec['panic_text']
        renderer = 0
        if text:                                                                            # its own cave, all new
            off = self.kc.offset(int(text['va'], 16))
            renderer = sum(1 for i in range(off & ~3, off + text['size'], 4) if out[i:i + 4] != b'\0' * 4)
        self.assertEqual(changed, 1 + len(points) + code + renderer)
        off = self.kc.offset(data)
        self.assertEqual(out[off:off + fb.DATA_BYTES], b'\0' * fb.DATA_BYTES)

    def test_screen_is_mapped_before_any_post_mmu_band(self):
        kinds = [p.get('kind', 'paint') for p in LADDER['checkpoints']]
        self.assertEqual(kinds.count('map_fb'), 1)
        first_sp = kinds.index('sp')
        self.assertLess(kinds.index('map_fb'), first_sp)
        self.assertNotIn('paint', kinds[kinds.index('map_fb') + 2:])   # TPIDR-only stubs: before the MMU switch only
        io_kinds = {'io', 'io_once', 'io_paint', 'io_index', 'io_mark', 'io_panic'}
        self.assertLessEqual(set(kinds[first_sp:]), {'sp'} | io_kinds)  # once in arm_init, stack or io stubs only
        first_io = min((i for i, k in enumerate(kinds) if k in io_kinds), default=len(kinds))
        self.assertNotIn('sp', kinds[first_io:])                        # io (needs the VM) strictly after every sp

    def test_cumulative_mode_paints_from_the_top(self):
        points = LADDER['checkpoints']
        rec = fb.apply_fb_ladder(self.kernel, self.kc, checkpoints=points, cumulative=True,
                                 io_map=LADDER['ml_io_map'],
                                 status_slot=LADDER.get('status_slot'))
        out = rec.pop('patched')
        stub = int(rec['cave_va'], 16) + len(fb.ENTRY_STUB) * 4
        for band, point in enumerate(points, start=1):
            kind = point.get('kind', 'paint')
            template, _, (band_at, band_reg), _, _ = fb.stub_layout(point)
            words = [self.word(out, stub + i * 4) for i in range(len(template) + 2)]
            if kind in ('io', 'io_once', 'io_paint', 'io_index', 'io_mark', 'io_panic'):  # own layout, tested below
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

    def test_status_strip_maps_once_and_paints_without_calls(self):
        points = LADDER['checkpoints']
        rec = fb.apply_fb_ladder(self.kernel, self.kc, checkpoints=points, io_map=LADDER['ml_io_map'],
                                 status_slot=LADDER['status_slot'])
        out = rec.pop('patched')
        io_map, slot = int(LADDER['ml_io_map']['va'], 16), int(LADDER['status_slot']['va'], 16)
        adrp_page = lambda w, pc: (pc & ~0xfff) + ((((w >> 5) & 0x7ffff) << 2 | (w >> 29) & 3) - (1 << 21) * bool(w >> 23 & 1) << 12)
        stub = int(rec['cave_va'], 16) + len(fb.ENTRY_STUB) * 4
        kinds = [p.get('kind', 'paint') for p in points]
        self.assertEqual(kinds.count('io_once'), 1)
        once_band = kinds.index('io_once') + 1
        for band, point in enumerate(points, start=1):
            template, _, _, _, pre = fb.stub_layout(point)
            words = [self.word(out, stub + i * 4) for i in range(len(template) + 2)]
            if point.get('kind') == 'io_once':
                self.assertEqual(fb._b_target(0x14000000 | (words[fb.ONCE_BL] & 0x3ffffff), stub + fb.ONCE_BL * 4), io_map)
                self.assertEqual(adrp_page(words[fb.ONCE_ADRP], stub + fb.ONCE_ADRP * 4), slot & ~0xfff)
                self.assertEqual(words[fb.ONCE_STR], 0xf9000120 | ((slot & 0xfff) >> 3) << 10)   # str x0, [x9, #off]
                self.assertEqual([words[i] for i in (1, 10)], [template[1], template[10]])      # x0-x18/x30 saved
            elif point.get('kind') == 'io_paint':
                self.assertEqual(adrp_page(words[fb.PAINT_ADRP], stub + fb.PAINT_ADRP * 4), slot & ~0xfff)
                self.assertEqual(words[fb.PAINT_LDR], 0xf940012a | ((slot & 0xfff) >> 3) << 10)  # ldr x10, [x9, #off]
                self.assertEqual(words[12], 0xd280000c | (band - once_band) << 5)               # strip line
                self.assertFalse(any(w >> 26 == 0x25 for w in words[:-1]))                      # no bl at all
                self.assertTrue(band - once_band < fb.STRIP_LINES)
            elif point.get('kind') == 'io_panic':
                panic = stub + pre * 4                                                          # PANIC_STUB start
                self.assertEqual(words[:pre], [w if w is not None else words[fb.DISPATCH_BL]
                                               for w in fb.PANIC_DISPATCH[:pre]])
                words = words[pre:]
                self.assertEqual(adrp_page(words[fb.PANIC_ADRP], panic + fb.PANIC_ADRP * 4), slot & ~0xfff)
                self.assertEqual(words[fb.PANIC_LDR], 0xf940012a | ((slot & 0xfff) >> 3) << 10)
                self.assertEqual(words[fb.PANIC_LINK[0]] | words[fb.PANIC_LINK[1]] << 32, panic)  # own link address
                self.assertEqual(words[85], 0x14000000)                                         # ends in b .
                self.assertFalse(any(w >> 26 == 0x25 for w in words[:86]))                      # no bl: no reboot path
                self.assertEqual(words[60], 0xd2800051)                                         # two codes
                self.assertEqual(words[fb.PANIC_DETFMT[0]] | words[fb.PANIC_DETFMT[1]] << 32,
                                 int(point['detail_format'], 16))                               # exit-reason format
                self.assertEqual(words[fb.PANIC_EXCFMT[0]] | words[fb.PANIC_EXCFMT[1]] << 32,
                                 int(point['exception_format'], 16))                            # exception format literal
                self.assertIn(0xf94004ee, words)                                                # ldr x14, [x7, #8]: pc
                self.assertIn(0xf94008ef, words)                                                # ldr x15, [x7, #16]: lr
                self.assertIn(0xb800455f, words)                                                # black gap stores
            elif point.get('kind') == 'io_mark':
                code = int(point['code'], 16)
                self.assertEqual(adrp_page(words[fb.MARK_ADRP], stub + fb.MARK_ADRP * 4), slot & ~0xfff)
                self.assertEqual(words[fb.MARK_LDR], 0xf940012a | ((slot & 0xfff) >> 3) << 10)
                self.assertEqual(words[fb.MARK_CODE[0]], 0xd280000c | (code & 0xffff) << 5)
                self.assertEqual(words[fb.MARK_CODE[1]], 0xf2a0000c | (code >> 16) << 5)
                self.assertFalse(any(w >> 26 == 0x25 for w in words[:-1]))                      # no bl at all
            elif point.get('kind') == 'io_index':
                self.assertEqual(adrp_page(words[fb.IDX_ADRP], stub + fb.IDX_ADRP * 4), slot & ~0xfff)
                self.assertEqual(words[fb.IDX_LDR], 0xf940012a | ((slot & 0xfff) >> 3) << 10)
                self.assertIn(0xf94006cc, words)                                                # ldr x12, [x22, #8]: func
                self.assertIn(0xf9400ace, words)                                                # ldr x14, [x22, #16]: arg
                self.assertFalse(any(w >> 26 == 0x25 for w in words[:-1]))                      # no bl at all
                self.assertEqual(words[-2], 0xa94082c8)                                        # ldp x8, x0, [x22, #8]
            stub += (len(template) + 2) * 4
        with self.assertRaisesRegex(PortError, 'status_slot'):
            fb.apply_fb_ladder(self.kernel, self.kc, checkpoints=points, io_map=LADDER['ml_io_map'])

    # -- panic text screen (kernel_panic_text) -------------------------------------------------------------------
    def panic_point(self):
        return next(p for p in LADDER['checkpoints'] if p.get('kind') == 'io_panic')

    def test_vinfo_is_the_record_initialize_screen_fills(self):
        # initialize_screen (0xfffffff007318e18; reached from PE_initialize_console and PE_init_iokit) builds
        # x24 = &vinfo, maps the screen with ml_io_map and stores, under its lock, the new console record.
        vinfo = int(self.panic_point()['vinfo'], 16)
        self.assertEqual(vinfo, 0xfffffff0079203b8)
        adrp, add = self.word(self.pristine, 0xfffffff007318e58), self.word(self.pristine, 0xfffffff007318e5c)
        self.assertEqual((adrp & 0x9f00001f, add & 0xffc003ff), (0x90000018, 0x91000318))   # adrp/add x24
        page = (0xfffffff007318e58 & ~0xfff) + ((((adrp >> 5) & 0x7ffff) << 2 | (adrp >> 29) & 3) << 12)
        self.assertEqual(page + ((add >> 10) & 0xfff), vinfo)
        self.assertEqual(fb._b_target(0x14000000 | self.word(self.pristine, 0xfffffff007318ff0) & 0x3ffffff,
                                      0xfffffff007318ff0), int(LADDER['ml_io_map']['va'], 16))  # bl ml_io_map
        for va in (0xfffffff00731905c, 0xfffffff0073190bc):
            self.assertEqual(self.word(self.pristine, va), 0xf9000b1b)    # str x27, [x24, #0x10]: v_baseaddr
        self.assertEqual(self.word(self.pristine, 0xfffffff0073190b4), 0x29002b0b)  # stp w11, w10, [x24]: h, w
        data = next(s for s in self.kc.segments if s['name'] == '__DATA')
        self.assertTrue(data['addr'] <= vinfo < data['addr'] + data['vmsize'])

    def test_panic_hold_calls_the_text_renderer_first(self):
        from plusra1n import kernel_panic_text as pt
        point = self.panic_point()
        rec = fb.apply_fb_ladder(self.kernel, self.kc, checkpoints=LADDER['checkpoints'],
                                 io_map=LADDER['ml_io_map'], status_slot=LADDER['status_slot'])
        out = rec.pop('patched')
        text = rec['panic_text']
        entry = int(text['entry'], 16)
        self.assertEqual(entry % 0x1000, 0)                                           # ADRP in the blob
        stub = int(rec['cave_va'], 16) + len(fb.ENTRY_STUB) * 4
        for p in LADDER['checkpoints']:
            if p is point:
                break
            stub += (len(fb.stub_layout(p)[0]) + 2) * 4
        va = int(point['va'], 16)
        self.assertEqual(fb._b_target(self.word(out, va), va), stub)                 # hook -> dispatcher
        template, _, _, _, pre = fb.stub_layout(point)
        self.assertEqual(pre, len(fb.PANIC_DISPATCH))
        words = [self.word(out, stub + i * 4) for i in range(len(template) + 2)]
        bl = words[fb.DISPATCH_BL]
        self.assertEqual(bl >> 26, 0x25)
        self.assertEqual(fb._b_target(0x14000000 | bl & 0x3ffffff, stub + fb.DISPATCH_BL * 4), entry)
        self.assertEqual(words[0], 0xd5034fdf)                                        # msr daifset, #0xf first
        self.assertEqual(sum(1 for w in words if w >> 26 == 0x25), 1)                 # the only call
        fixed = [i for i, w in enumerate(fb.PANIC_STUB) if w is not None]
        self.assertEqual([words[pre + i] for i in fixed], [fb.PANIC_STUB[i] for i in fixed])  # stripes intact
        self.assertEqual(words[pre + fb.PANIC_LINK[0]] | words[pre + fb.PANIC_LINK[1]] << 32, stub + pre * 4)
        # The renderer: the pinned blob, linked for this address, in __TEXT_EXEC, clear of the ladder's cave.
        blob = pt.link(pt.template(), entry, vinfo=0xfffffff0079203b8,
                       exception_format=int(point['exception_format'], 16))
        self.assertEqual(out[self.kc.offset(entry):self.kc.offset(entry) + len(blob)], blob)
        self.assertEqual(text['linked_sha256'], hashlib.sha256(blob).hexdigest())
        self.assertEqual(text['template_sha256'], pt.BLOB_SHA256)
        off = self.kc.offset(entry)
        self.assertEqual(self.kernel[off:off + len(blob)], bytes(len(blob)))         # was a zero cave
        texec = next(s for s in self.kc.segments if s['name'] == '__TEXT_EXEC')
        self.assertTrue(texec['addr'] <= entry and entry + len(blob) <= texec['addr'] + texec['size'])
        self.assertTrue(entry >= int(rec['data_va'], 16) + fb.DATA_BYTES or entry + len(blob) <= int(rec['cave_va'], 16))
        cfg = pt.config_offset(pt.template())
        self.assertEqual(struct.unpack_from('<5Q', blob, cfg),
                         (entry + cfg, 0xfffffff0079203b8, 0xfffffff00704f3e1, entry, len(blob)))
        # The exception format the renderer compares against is the kernel's exception panic string.
        self.assertTrue(self.kc.read(0xfffffff00704f3e1, 32).startswith(b'%s at pc 0x%016llx, lr 0x%016llx'))

    def test_without_vinfo_the_panic_hold_is_the_stripe_stub_alone(self):
        points = [dict(p) for p in LADDER['checkpoints']]
        for p in points:
            p.pop('vinfo', None)
        rec = fb.apply_fb_ladder(self.kernel, self.kc, checkpoints=points, io_map=LADDER['ml_io_map'],
                                 status_slot=LADDER['status_slot'])
        self.assertIsNone(rec['panic_text'])
        self.assertEqual(fb.stub_layout(points[-1])[4], 0)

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
