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
        self.assertEqual([(p['va'], p['expected'], p['replacement']) for p in PROFILE['patch'] if not p.get('diagnostic')],
                         [('0xfffffff007337fb8', '0xf9423c29', '0xf9416c29'),       # memSizeActual +0x478 -> +0x2d8
                          ('0xfffffff0075eac7c', '0xb9447108', '0xb942d108'),       # bootFlags +0x470 -> +0x2d0
                          ('0xfffffff00732470c', '0xaa0d018c', '0xd280000c'),       # APRR check results -> 0
                          ('0xfffffff007324770', '0xaa0c016b', '0xd280000b'),
                          ('0xfffffff00732864c', '0xaa0c016b', '0xd280000b'),
                          ('0xfffffff0073286b0', '0xaa0c016b', '0xd280000b'),
                          ('0xfffffff00732a650', '0xaa090108', '0xd2800008'),
                          ('0xfffffff007342648', '0xd2800008', '0xd2800028'),       # PAN reads -> 1
                          ('0xfffffff007343590', '0xd2800008', '0xd2800028'),
                          ('0xfffffff007332ac4', '0xa9ba6ffc', '0xd65f03c0'),       # rorgn_stash_range -> ret
                          ('0xfffffff0073321e4', '0xa9bd57f6', '0xd65f03c0'),       # rorgn_lockdown -> ret
                          ('0xfffffff0071d0438', '0x34000011', '0xd503201f'),       # reset-vector waits -> NOP
                          ('0xfffffff0071d0448', '0xb4000011', '0xd503201f'),
                          ('0xfffffff0071d0458', '0xb4000013', '0xd503201f'),
                          ('0xfffffff005b55010', '0x34000160', '0x14000008'),       # AppleImage4 sha1 -> SHA2-384 chip
                          ('0xfffffff0072782bc', '0x54000303', '0xd503201f'),       # zalloc_ro_mut const check -> pass
                          ('0xfffffff0072782cc', '0x54000288', '0xd503201f'),
                          ('0xfffffff00733c55c', '0x54000120', '0xd503201f'),       # tripwire: EL0 SIMD trap -> panic
                          ('0xfffffff0061fa1b8', '0xb4000120', '0xd503201f')])      # AppleEmbeddedUSB no-pmu cbz -> NOP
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
        from plusra1n.kernel_a10cpu import apply_a10_cpu
        from plusra1n.kernel_ctrr import apply_ctrr_disable
        self.kc = KC(REAL_RAW)
        self.pristine = self.kc.data
        target = ROOT / 'profiles/targets/n66ap-21H461'
        # Build order (kernel_ios17): A10 CPU pass, CTRR pass, then the A9 errata.
        cpu = apply_a10_cpu(self.pristine, self.kc, json.loads((target / 'a10-cpu.json').read_text()))
        self.kernel = apply_ctrr_disable(cpu, self.kc, json.loads((target / 'ctrr-disable.json').read_text()))

    def word(self, data, va):
        return struct.unpack_from('<I', data, self.kc.offset(va))[0]

    def test_replaces_the_a10_block_and_runs_the_a9_block_from_the_hook(self):
        rec = apply_a9_errata(self.kernel, self.kc, PROFILE, original=self.pristine)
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
        remove = int(PROFILE['remove']['va'], 16)
        already_nop = sum(1 for n in range(22) if self.word(self.kernel, remove + 4 * n) == NOP)   # the A10 CPU pass
        rewritten = sum(a != b for r in PROFILE['rewrite'] for a, b in zip(r['expected'], r['replacement']))
        self.assertEqual(changed, (22 - already_nop) + 1 + 30 + len(PROFILE['nop']) + len(PROFILE['patch']) + rewritten)
        for r in PROFILE['rewrite']:
            va = int(r['va'], 16)
            self.assertEqual([self.word(out, va + 4 * n) for n in range(len(r['replacement']))],
                             [int(w, 16) for w in r['replacement']])
        for site in PROFILE['nop']:
            self.assertEqual(self.word(out, int(site['va'], 16)), NOP)

    def test_userland17_leaves_the_ios16_mig_shims_out(self):
        mig = [r for r in PROFILE['rewrite'] if r.get('userland') == 'ios16']
        self.assertEqual(sorted(r['va'] for r in mig), ['0xfffffff00710e1d0', '0xfffffff00728cd08',
                                                        '0xfffffff00728cdc0', '0xfffffff00728ce94'])
        rec16 = apply_a9_errata(self.kernel, self.kc, PROFILE, original=self.pristine)
        rec17 = apply_a9_errata(self.kernel, self.kc, PROFILE, original=self.pristine, userland='17')
        self.assertEqual((rec16['rewrites'], rec17['rewrites']), (len(PROFILE['rewrite']), len(PROFILE['rewrite']) - 4))
        out16, out17 = rec16.pop('patched'), rec17.pop('patched')
        for r in mig:            # iOS 17 userland: the original words stay; iOS 16 userland: the shim is applied
            va = int(r['va'], 16)
            self.assertEqual([self.word(out17, va + 4 * n) for n in range(len(r['expected']))], [int(w, 16) for w in r['expected']])
            self.assertEqual([self.word(out16, va + 4 * n) for n in range(len(r['replacement']))], [int(w, 16) for w in r['replacement']])
        diff = {i for i in range(0, len(out16), 4) if out16[i:i + 4] != out17[i:i + 4]}
        shim = {self.kc.offset(int(r['va'], 16)) + 4 * n for r in mig for n in range(len(r['expected']))
                if r['expected'][n] != r['replacement'][n]}
        self.assertEqual(diff, shim)

    def test_charging_drops_only_change_4(self):
        tagged = [r['va'] for r in PROFILE['rewrite'] if r.get('dropped_by') == 'charging']
        self.assertEqual(tagged, ['0xfffffff0065a22d4'])
        base = apply_a9_errata(self.kernel, self.kc, PROFILE, original=self.pristine, userland='17')
        charging = apply_a9_errata(self.kernel, self.kc, PROFILE, original=self.pristine, userland='17', drop=('charging',))
        a, b = base.pop('patched'), charging.pop('patched')
        diff = [i for i in range(0, len(a), 4) if a[i:i + 4] != b[i:i + 4]]
        self.assertEqual(diff, [self.kc.offset(0xfffffff0065a22d4)])
        self.assertEqual(self.word(b, 0xfffffff0065a22d4), 0x9400485c)       # Apple's bl to the usb_500_100 lookup
        self.assertEqual(self.word(a, 0xfffffff0065a22d4), 0xd2800000)       # change #4: mov x0, #0

    def test_after_the_a10_cpu_pass(self):
        rec = apply_a9_errata(self.kernel, self.kc, PROFILE, original=self.pristine)
        out = rec.pop('patched')
        remove = int(PROFILE['remove']['va'], 16)
        self.assertEqual({self.word(out, remove + 4 * n) for n in range(22)}, {NOP})

    def test_markers_take_a_separate_cave(self):
        rec = apply_a9_errata(self.kernel, self.kc, PROFILE, original=self.pristine)
        out = rec.pop('patched')
        profile = json.loads((ROOT / 'profiles/targets/n66ap-21H461/fb-ladder.json').read_text())
        marks = fb.apply_fb_ladder(out, self.kc, checkpoints=profile['checkpoints'], io_map=profile['ml_io_map'],
                                   status_slot=profile.get('status_slot'))
        errata_end = int(rec['cave_va'], 16) + 30 * 4
        self.assertGreaterEqual(int(marks['cave_va'], 16), errata_end)

    def test_patch_kinds_refuse_anything_else(self):
        for kind, bad in (('aprr_result', {'replacement': '0xd2800001'}),    # MOVZ to another register
                          ('pan_read_one', {'replacement': '0xd2800048'}),   # MOVZ #2
                          ('ret_function', {'expected': '0xd503201f'}),      # not a prologue
                          ('nop_selfloop', {'replacement': '0xd65f03c0'}),   # not a NOP
                          ('cbz_to_b', {'target': '0xfffffff005b55034'}),    # replacement does not reach the target
                          ('nop_bcond', {'replacement': '0x14000000'}),      # not a NOP
                          ('cbz_to_b', {'replacement': '0x17fffff8'}),       # backward branch
                          ('aprr_result', {'kind': 'mystery'})):             # unknown kind
            prof = json.loads(json.dumps(PROFILE))
            next(p for p in prof['patch'] if p['kind'] == kind).update(bad)
            with self.assertRaises(PortError):
                apply_a9_errata(self.kernel, self.kc, prof, original=self.pristine)

    def test_rewrite_is_checked(self):
        import copy
        def broken(change, message):
            prof = copy.deepcopy(PROFILE)
            change(prof['rewrite'][0])
            with self.assertRaisesRegex(PortError, message):
                apply_a9_errata(self.kernel, self.kc, prof, original=self.pristine)
        broken(lambda r: r['expected'].__setitem__(0, '0xd503201f'), 'not the profiled instruction')
        broken(lambda r: r['branch_targets'].remove('0xfffffff007211fe4'), 'outside the block')
        broken(lambda r: r['replacement'].__setitem__(0, '0x10000000'), 'PC-relative')        # adr x0, .
        broken(lambda r: r['replacement'].pop(), 'word counts differ')
        amfi = next(r for r in PROFILE['rewrite'] if r['va'] == '0xfffffff005b71f70')   # has a declared ADRP
        self.assertIn('0xfffffff006d0b000', amfi['data_targets'])
        def broken_amfi(change, message):
            prof = copy.deepcopy(PROFILE)
            change(next(r for r in prof['rewrite'] if r['va'] == '0xfffffff005b71f70'))
            with self.assertRaisesRegex(PortError, message):
                apply_a9_errata(self.kernel, self.kc, prof, original=self.pristine)
        broken_amfi(lambda r: r['data_targets'].clear(), 'not in data_targets')       # ADRP page must be declared

    def test_refuses_a_changed_kernel(self):
        bad = bytearray(self.pristine)
        struct.pack_into('<I', bad, self.kc.offset(int(PROFILE['remove']['va'], 16)), 0xdeadbeef)
        with self.assertRaisesRegex(PortError, 'A10 errata block'):
            apply_a9_errata(self.kernel, self.kc, PROFILE, original=bytes(bad))
        tampered = json.loads(json.dumps(PROFILE))
        tampered['block']['words'][3] = '0xd503201f'
        with self.assertRaisesRegex(PortError, 'pinned hash'):
            apply_a9_errata(self.kernel, self.kc, tampered, original=self.pristine)


if __name__ == '__main__':
    unittest.main()
