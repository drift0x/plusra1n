"""kernel_display_graft_17 (REHOST.md "Display D2/D3 (not booted)"): the H8 display-leaf carrier and the H9P words."""
import copy
import hashlib
import json
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from plusra1n.core import PortError

ROOT = Path(__file__).resolve().parents[1]
RESEARCH = Path.home() / 'Developer/plusra1n-research/ios17'
KC_GPU = RESEARCH / '2026-12-05-display/route2/k32ff35b2.raw'
IPAD = RESEARCH / 'k16-ipad6f.raw'                      # the pinned iPad6,11 16.7.16 donor, decoded (read only)
IP8 = Path.home() / 'plusra1n/work/targets/n66ap-20H392/kernel-inputs/iphone8_donor/kernel.research.raw'
PIPE = RESEARCH / '2026-12-05-display/pipe'
PROFILE = ROOT / 'profiles/targets/n66ap-21H461/display-graft.json'
CARRIER, H9P = 'com.plusra1n.driver.H8DisplayLeaves', 'com.apple.driver.AppleMobileDispH9P'
SLOT = 'com.apple.driver.AppleANXDPTX'
D1_SHA = 'a986d9c415b3d7840fa40569f1cb68c65025086ed7456c9259c26ff9067762a0'
# B4 fix (route2/b4-panic/diagnosis.md): DPBDriverV1's secondary-vptr store NOPed. Before it: d2 6a8a6755ad90 (B3),
# d3 622e067624f0 (B4, panicked). The B4-fix outputs (d2 be7543394e92, d3 2c560b480f20 = booted, B5b) differed from those
# only in the 4 carrier words and the carrier LC_UUID. CM78 (REHOST.md "Display CM slot-78 fix (not booted)"): the new
# outputs differ from be7543394e92 / 2c560b480f20 only in the 5 CM78 words at 0x5ceb84c..0x5ceb85c.
# CM13 (B5c greys too bright): the outputs differ from bf855a1c / ae802562 (B5c) only in the 2 words 0x5ceb6dc, 0x5ceb7c0.
# FLAG (B5e: interrupts arrive, completion never matches): the 5 per-swap FIFO-write call sites go through a 2-word carrier
# cave that ORs in 0x80008000 like H8; outputs differ from the CM13 ones only there and in the carrier LC_UUID.
D2_SHA = '17cb63bef30946452ef977858cb892a40e5afad77ab2948cf7e1f9b288c728ff'
D3_SHA = '11150e2609c371eb2bb2c52d9a06d17cc43dbdc36cd0d1daa21289ced592ac75'
FLAG_SITES = {0xfffffff005cff5bc: 0x97fff9ed, 0xfffffff005cff5e4: 0x97fff9e3, 0xfffffff005cff888: 0x97fff93a,
              0xfffffff005cff8b0: 0x97fff930, 0xfffffff005cffc20: 0x17fff854}   # bl/b 0x5cfdd70 (ADP FIFO write)
CM13_WORDS = {0xfffffff005ceb6dc: (0x528001c3, 0x528001a3), 0xfffffff005ceb7c0: (0x528001c3, 0x528001a3)}   # mov w3,#14 -> #13
CM78_VA = 0xfffffff005ceb848                             # IOMFBColorManagerDriverH7 slot 78 (vt 0x6d5c480 + 0x270)
CM78_WORDS = {0xfffffff005ceb84c: (0x54000040, 0x540000c8), 0xfffffff005ceb850: (0x350000a1, 0x531f7828),
              0xfffffff005ceb854: (0x71000c5f, 0x11000d08), 0xfffffff005ceb858: (0x54000062, 0x6b08005f),
              0xfffffff005ceb85c: (0x52800020, 0x1a9f27e0)}
CM78_KEEP = {0xfffffff005ceb848: 0x7100043f, 0xfffffff005ceb860: 0xd65f03c0, 0xfffffff005ceb864: 0x52800000,
             0xfffffff005ceb868: 0xd65f03c0}


def run_slot78(word, va, w1, w2):
    """Decode and run the slot-78 leaf at va (w1 = LUT type, w2 = location) on exactly the instruction forms it uses
    (cmp #imm / cmp reg, b.cond, cbnz, lsl, add #imm, cset, movz, ret); any other word is a test failure."""
    m = 0xffffffff
    r = {1: w1 & m, 2: w2 & m, 31: 0}
    nzcv = None
    cond = {0: lambda c: c[1], 1: lambda c: not c[1], 2: lambda c: c[2], 3: lambda c: not c[2],
            8: lambda c: c[2] and not c[1], 9: lambda c: not (c[2] and not c[1])}
    def sub(a, b):
        res = (a - b) & m
        return (res >> 31, res == 0, a >= b)                     # N, Z, C (unsigned no-borrow)
    pc = va
    for _ in range(32):
        w = word(pc)
        if w == 0xd65f03c0:
            return r[0]
        if w & 0xffc0001f == 0x7100001f:                         # cmp wn,#imm
            nzcv = sub(r[(w >> 5) & 31], (w >> 10) & 0xfff)
        elif w & 0xffe0fc1f == 0x6b00001f:                       # cmp wn,wm
            nzcv = sub(r[(w >> 5) & 31], r[(w >> 16) & 31])
        elif w & 0xff000010 == 0x54000000:                       # b.cond
            if cond[w & 15](nzcv):
                pc += ((w >> 5) & 0x7ffff) * 4
                continue
        elif w & 0xff000000 == 0x35000000:                       # cbnz w
            if r[w & 31]:
                pc += ((w >> 5) & 0x7ffff) * 4
                continue
        elif w & 0xffc00000 == 0x53000000 and (w >> 16) & 63 == ((w >> 10) & 63) + 1:   # lsl wd,wn,#(31-imms)
            r[w & 31] = (r[(w >> 5) & 31] << (31 - ((w >> 10) & 63))) & m
        elif w & 0xffc00000 == 0x11000000:                       # add wd,wn,#imm
            r[w & 31] = (r[(w >> 5) & 31] + ((w >> 10) & 0xfff)) & m
        elif w & 0xffff0fe0 == 0x1a9f07e0:                       # cset wd,cond (csinc wd,wzr,wzr,!cond)
            r[w & 31] = 0 if cond[(w >> 12) & 15](nzcv) else 1
        elif w & 0xffe00000 == 0x52800000:                       # movz wd,#imm
            r[w & 31] = (w >> 5) & 0xffff
        else:
            raise AssertionError(f'{pc:#x}: undecoded {w:#010x}')
        pc += 4
    raise AssertionError('no ret')
B4_WORDS = {0xfffffff005d4bf64: 0x9109e108, 0xfffffff005d4bf68: 0xf9002008,      # donor -> old word (add #0x278 ;
            0xfffffff005d4bfc0: 0x9109e108, 0xfffffff005d4bfc4: 0xf9002008}      # str x8,[x0,#0x40]), both ctors
HAVE_XCRUN = shutil.which('xcrun') is not None


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.spec = json.loads(PROFILE.read_text())

    def test_donor_is_the_ipad_pin_and_the_input_is_the_d1_stage_output(self):
        from plusra1n.kernel_rehost import DONOR_SHA256
        self.assertEqual(self.spec['donor']['raw_sha256'], DONOR_SHA256)
        # the real chain runs the display stages before the fb-ladder/trailer patches; tests run them on the finished kernel
        self.assertEqual(self.spec['input_raw_sha256'], '77e76058f485a910ae5422f5c1b2719f6b453897187162e2b38fa0b626258cb4')
        self.assertEqual(list(self.spec['also_derived_on']), ['1d8b27cdf0aab30bd0e0f69bcb2a7c5ab1313abfed23ac71a753240c87e4f031',
                                                            # e3 chain d1 output (H4a-d released, H6), re-derived identical
                                                            '7fbaf4beb156f870924ba857b2a140761363839808fed551b3f4da6f3c79dbca',
                                                            # e3 chain + rootful (28-gpudisp), re-derived identical
                                                            'c65c04d5a0b077ebb7704e6cf488f874b67e4fea944d2aa7449ed07dcfd50929'])
        self.assertEqual(self.spec['checks']['input_kext_sha256'][H9P][:12], '434301d14a8b')     # = stock k17
        self.assertEqual(self.spec['checks']['input_kext_sha256'][SLOT][:12], '46103a4c1e51')

    def test_r_ctor_binds_by_vtable_identity_not_masked_equality(self):
        # d2-design.md §3.3: the masked-equality candidates (AppleCLCD 0x5d04f60, IOMFBParamFIFODriver 0x5d13108) are wrong
        bind = self.spec['graft']['bind_code']
        ctors = {a: r['target'] for a, r in bind.items() if r['rule'].startswith('R-ctor')}
        self.assertEqual(ctors, {
            '0xfffffff005d3d2b4': '0xfffffff005d13a84', '0xfffffff005d42624': '0xfffffff005d19014',
            '0xfffffff005d4080c': '0xfffffff005d15f04', '0xfffffff005d404b8': '0xfffffff005d15bb0',
            '0xfffffff005d44298': '0xfffffff005d1a634', '0xfffffff005d402f4': '0xfffffff005d159ec',
            '0xfffffff005d4b6a0': '0xfffffff005d22890', '0xfffffff005d4486c': '0xfffffff005d1ac08',
            '0xfffffff005d4cdf8': '0xfffffff005d23040', '0xfffffff005d3c378': '0xfffffff005d120dc'})
        for wrong in ('0xfffffff005d04f60', '0xfffffff005d13108'):
            self.assertNotIn(wrong, json.dumps(bind))
        self.assertEqual(sum(r['rule'].startswith('R-dtor') for r in bind.values()), 10)

    def test_leaves_sizes_parents_and_thunks(self):
        g = self.spec['graft']['leaves']
        self.assertEqual({c: (r['size'], r['parent'], r['slots'], r['parent_slots']) for c, r in g.items()}, {
            'AAPDriverH8': (0x48, 'AAPDriver_Impl', 36, 36), 'ADBE0H8Driver': (0xb8, 'ADBE0Driver_Impl', 67, 67),
            'DitherDriverH6': (0x58, 'DitherDriver_Impl', 32, 32), 'DPBDriverV1': (0x98, 'DPBDriver_Impl', 77, 72)})
        # the leaf's fields follow the parent's: H9P parent sizes (gated equal to the donor parents' in the derivation)
        self.assertEqual({c: r['h9p_parent_size'] for c, r in g.items()}, {
            'AAPDriverH8': 0x48, 'ADBE0H8Driver': 0x60, 'DitherDriverH6': 0x48, 'DPBDriverV1': 0x98})
        self.assertTrue(all(r['size'] >= r['h9p_parent_size'] for r in g.values()))
        self.assertEqual({c: r['h9p_parent_meta'] for c, r in g.items()}, {
            'AAPDriverH8': '0xfffffff007b20a48', 'ADBE0H8Driver': '0xfffffff007b208e0',
            'DitherDriverH6': '0xfffffff007b20c28', 'DPBDriverV1': '0xfffffff007b207c8'})
        thunks = {t['class']: (t['slot'], t['va']) for t in self.spec['h9p']['thunks']}
        self.assertEqual(thunks, {'AAPDriverH8': (7, '0xfffffff005cec4f4'), 'ADBE0H8Driver': (8, '0xfffffff005cec50c'),
                                  'DitherDriverH6': (11, '0xfffffff005cec758'), 'DPBDriverV1': (12, '0xfffffff005cec568')})
        w = self.spec['h9p']['computed_words']
        self.assertEqual((w['0xfffffff005cec514'], w['0xfffffff005cec760'], w['0xfffffff005cec570'], w['0xfffffff005cec4fc']),
                         ('0x52801700', '0x52800b00', '0x52801300', '0x52800900'))

    def test_dpb_secondary_group_is_inherited_and_its_store_nopped(self):
        # B4 (route2/b4-panic/diagnosis.md): the donor DPBDriverV1 has a secondary group at vt+0x268 (-0x40, 0, 5 slots);
        # the carrier keeps H9P DPBDriver_Impl's group 0x6d62508 and NOPs the leaf's own +0x40 store in both constructors
        leaves = self.spec['graft']['leaves']
        self.assertEqual(leaves['DPBDriverV1']['secondary'], {
            'offset': '0x40', 'vt_add': '0x278', 'offset_to_top': '-0x40', 'slots': 5, 'policy': 'inherit_h9p',
            'h9p_group': '0xfffffff006d62508'})
        self.assertEqual([c for c, r in leaves.items() if 'secondary' in r], ['DPBDriverV1'])
        cw = self.spec['graft']['carrier_words']
        self.assertEqual({int(r['donor'], 16): int(r['old'], 16) for r in cw}, B4_WORDS)
        self.assertTrue(all(r['new'] == '0xd503201f' for r in cw))

    def test_vptr_stores_tracks_the_derived_secondary_vptr(self):
        from plusra1n.kernel_display_graft_17 import vptr_stores
        # adrp x8,#0 ; add x8,x8,#0x100 ; str x8,[x0] ; add x8,x8,#0x278 ; str x8,[x0,#0x40] ; bl ; str x8,[x0,#8]
        words = [0x90000008, 0x91040108, 0xf9000008, 0x9109e108, 0xf9002008, 0x94000000, 0xf9000408]
        blob = struct.pack(f'<{len(words)}I', *words)
        st, adds = vptr_stores(lambda pc: struct.unpack_from('<I', blob, pc)[0], 0, len(blob), lambda v: v == 0x100)
        self.assertEqual([(s['pc'], s['value'], s['off'], s['origin']) for s in st], [(8, 0x100, 0, 0x100), (16, 0x378, 0x40, 0x100)])
        self.assertEqual([(a['pc'], a['value']) for a in adds], [(12, 0x378)])

    def test_vptr_stores_follows_mov_sub_and_every_store_form(self):
        from plusra1n.kernel_display_graft_17 import vptr_stores
        # adrp x8,#0 ; add x8,x8,#0x100 ; mov x9,x8 ; sub x10,x9,#0x10 ; stur x10,[x0,#-8] ; str x9,[x1,#16]!
        # ; stp x8,x9,[x2],#16 ; stnp x10,x8,[x3,#32] ; mov x9,x4 ; str x9,[x5]
        words = [0x90000008, 0x91040108, 0xaa0803e9, 0xd100412a, 0xf81f800a, 0xf8010c29, 0xa8812448, 0xa802206a,
                 0xaa0403e9, 0xf90000a9]
        blob = struct.pack(f'<{len(words)}I', *words)
        st, adds = vptr_stores(lambda pc: struct.unpack_from('<I', blob, pc)[0], 0, len(blob), lambda v: v == 0x100)
        self.assertEqual([(s['pc'], s['value'], s['base'], s['off']) for s in st],
                         [(16, 0xf0, 0, -8), (20, 0x100, 1, 16), (24, 0x100, 2, 0), (24, 0x100, 2, 8),
                          (28, 0xf0, 3, 32), (28, 0x100, 3, 40)])
        self.assertEqual([(a['pc'], a['value']) for a in adds], [(12, 0xf0)])

    def test_d5_and_d5b_release_the_backlight(self):
        from plusra1n.kernel_display_17 import VARIANTS, VARIANT_STAGES, GRAFTED, VARIANT_WORDS, WORDS, variant_spec
        self.assertEqual(VARIANTS['d5'], ('TOUCH',))
        self.assertEqual(VARIANTS['d5b'], ('TOUCH',))
        self.assertEqual(VARIANT_WORDS['d5b'], ('NVWAIT',))
        self.assertEqual(set(VARIANT_WORDS), {'d5b', 'd5c', 'd5d'})
        self.assertTrue({'d5', 'd5b', 'd5c', 'd5d'} <= GRAFTED)
        self.assertEqual(VARIANT_STAGES['d5b'], VARIANT_STAGES['d4'])
        bundle, va, old, new, gate, strings = WORDS['NVWAIT']
        self.assertEqual((bundle, va, old, new), ('com.apple.driver.AppleARMPlatform', 0xfffffff005a6f020, 0x94003cb8, 0xd503201f))
        self.assertEqual(gate[va], old)
        self.assertEqual(gate[0xfffffff005a6f03c], 0x94003cb1)                    # the IODTNVRAM wait stays
        rehost = json.loads((ROOT / 'profiles/targets/n66ap-21H461/display-rehost.json').read_text())
        nm = variant_spec(rehost, 'd5')['checks']['name_match']
        self.assertEqual(nm['backlight'], [['com.apple.driver.AppleARMPlatform', 'AppleARMBacklight']])
        self.assertEqual(nm['bklt-hold'], [])
        self.assertEqual(nm['lcd,pinot'], [['com.apple.driver.ApplePinotLCD', 'ApplePinotLCD']])

    def test_d4_releases_only_the_pinot_hold(self):
        from plusra1n.kernel_display_17 import VARIANTS, VARIANT_STAGES, GRAFTED, variant_spec
        self.assertEqual(VARIANTS['d4'], ('D0', 'TOUCH'))
        self.assertEqual(VARIANT_STAGES['d4'], VARIANT_STAGES['d3'])
        self.assertIn('d4', GRAFTED)
        rehost = json.loads((ROOT / 'profiles/targets/n66ap-21H461/display-rehost.json').read_text())
        nm3, nm4 = variant_spec(rehost, 'd3')['checks']['name_match'], variant_spec(rehost, 'd4')['checks']['name_match']
        self.assertEqual(nm4['lcd,pinot'], [['com.apple.driver.ApplePinotLCD', 'ApplePinotLCD']])
        self.assertEqual(nm4['lcdp-hold'], [])
        self.assertEqual({k: v for k, v in nm4.items() if k not in ('lcd,pinot', 'lcdp-hold')},
                         {k: v for k, v in nm3.items() if k not in ('lcd,pinot', 'lcdp-hold')})

    def test_cm13_words_are_pinned(self):
        cm = {int(f['va'], 16): (int(f['old'], 16), int(f['new'], 16)) for f in self.spec['h9p']['cm13']}
        self.assertEqual(cm, CM13_WORDS)
        self.assertTrue(all('H8 0x5d18964/0x5d18a38' in f['why'] for f in self.spec['h9p']['cm13']))

    def test_cm78_words_are_pinned(self):
        cm = {int(f['va'], 16): (int(f['old'], 16), int(f['new'], 16)) for f in self.spec['h9p']['cm78']}
        self.assertEqual(cm, CM78_WORDS)
        self.assertTrue(all('H8 0x5d18ab8' in f['why'] and '0x1410a2c' in f['why'] for f in self.spec['h9p']['cm78']))
        keep = {int(k['va'], 16): int(k['old'], 16) for k in self.spec['h9p']['keep']}
        self.assertEqual({a: keep[a] for a in CM78_KEEP}, CM78_KEEP)
        self.assertFalse(set(cm) & set(int(k, 16) for k in self.spec['h9p']['computed_words']))
        # the new leaf on its own: type 0 loc < 3, type 1 loc < 5 (H8), type >= 2 never; the old one capped type 1 at 3
        new = {**CM78_KEEP, **{a: b for a, (_, b) in CM78_WORDS.items()}}
        old = {**CM78_KEEP, **{a: o for a, (o, _) in CM78_WORDS.items()}}
        for t in range(4):
            for loc in range(8):
                self.assertEqual(run_slot78(new.get, CM78_VA, t, loc), int(loc < (3, 5)[t] if t < 2 else 0), (t, loc))
                self.assertEqual(run_slot78(old.get, CM78_VA, t, loc), int(t < 2 and loc < 3), (t, loc))
        self.assertEqual(run_slot78(new.get, CM78_VA, 1, 0xffffffff), 0)                 # unsigned compare
        self.assertEqual(run_slot78(new.get, CM78_VA, 0xffffffff, 0), 0)

    def test_dither_slot_23_list_is_nulled(self):
        # DitherDriverH6 inherits slot 31 (0x5d229a4, the slot-23 list writer): safe only with profile slot 23 null
        plan = {p['va']: p for p in self.spec['h9p']['plan']}
        self.assertEqual(plan['0xfffffff006d5ca00']['new'], '0xfffffff005cec92c')
        self.assertIn('0xfffffff006d5ca00', self.spec['h9p']['null_vtable_words'])
        self.assertEqual(self.spec['h9p']['null_slot'], '0xfffffff005cec92c')

    def test_register_fixes_s1_to_s5_with_the_review_corrections(self):
        fixes = {f['va']: f['old'] for f in self.spec['h9p']['fixes']}
        self.assertEqual(fixes, {
            '0xfffffff005cfdce8': '0xb9109509', '0xfffffff005cfdcf4': '0xb910a509', '0xfffffff005cfdcf8': '0xb910a909',
            '0xfffffff005cfdcfc': '0xb910ad09', '0xfffffff005cfdd04': '0xb910bd09',            # S1
            '0xfffffff005cfbb80': '0xb9108d09',                                                  # S2 (the store)
            '0xfffffff005cfdb6c': '0x33080149', '0xfffffff005cfdb74': '0x330c0149',            # S3a, S3b
            '0xfffffff005cfdbd4': '0x3314018b',                                                  # S3c
            '0xfffffff005cfd958': '0xb9105528'})                                                 # S4a only
        self.assertTrue(all(f['new'] == '0xd503201f' for f in self.spec['h9p']['fixes']))
        keep = {k['va']: k['old'] for k in self.spec['h9p']['keep']}
        self.assertEqual(keep['0xfffffff005cfdbf0'], '0xb910550a')       # S4b: H8's formula stays
        self.assertEqual(keep['0xfffffff005cfdd0c'], '0xb920ad09')       # S1: +0x20ac stays
        self.assertEqual(keep['0xfffffff005cfd924'], '0x34000589')
        self.assertEqual(self.spec['h9p']['s4_keep'], '0xfffffff005cfdbf0')
        self.assertEqual(self.spec['h9p']['s5'], {'va': '0xfffffff005ceb958', 'old': '0x52850008', 'back': '0xfffffff005ceb9a8'})
        # S3c proof inputs: the vector tables are H8's bits 8,4,3,2
        self.assertEqual([keep[f'{0xfffffff0054579c0 + 4 * i:#x}'] for i in range(8)],
                         ['0x00000008', '0x00000004', '0x00000003', '0x00000002',
                          '0x00000100', '0x00000010', '0x00000008', '0x00000004'])
        self.assertEqual(self.spec['h9p']['generic_writer'], '0xfffffff005cfbb90')

    def test_lut_code_is_private_to_dpb_slot_53(self):
        lut = self.spec['graft']['lut_private']
        self.assertEqual(lut['callers']['0xfffffff005d4b0d4'], ['0xfffffff005d4c3d8', '0xfffffff005d4c408'])
        fns = {f[0] for f in self.spec['derived']['functions']}
        self.assertTrue(set(lut['callers']) <= fns)
        self.assertNotIn('0xfffffff005d4b0d4', self.spec['graft']['bind_code'])
        self.assertNotIn('0xfffffff005d222b0', json.dumps(self.spec['graft']))

    def test_iomgf_map(self):
        m = {a: r['k17'] for a, r in self.spec['graft']['iomgf'].items()}
        self.assertEqual(m, {'0xfffffff005d0ec20': '0xfffffff005cdcd28', '0xfffffff005d0fd30': '0xfffffff005cde268',
                             '0xfffffff006db4d40': '0xfffffff006d58090'})

    def test_s5_cave_words_and_thunk_encoding(self):
        from plusra1n.kernel_display_graft_17 import encode_branch, s5_cave
        import struct
        cave = struct.unpack('<13I', s5_cave(0xfffffff0067cf2d0, 0xfffffff005ceb9a8))
        self.assertEqual(cave[:3], (0x71000e9f, 0x52860008, 0x52841489))
        self.assertEqual((cave[3], cave[7]), (0x540000e0, 0x54000060))           # b.eq +7, b.eq +3 words
        self.assertEqual(cave[12] >> 26, 5)
        self.assertEqual(encode_branch(0x94000000, 0x1000, 0x2000), 0x94000400)
        with self.assertRaises(PortError):
            encode_branch(0x14000000, 0, 1 << 28)

    @unittest.skipUnless(HAVE_XCRUN, 'Xcode clang not available')
    def test_s5_cave_assembles_from_source(self):
        from plusra1n.kernel_display_graft_17 import s5_cave
        src = '\n'.join(['cmp w20, #3', 'mov w8, #0x3000', 'mov w9, #0x20a4', 'b.eq 1f', 'cmp w20, #4', 'mov w8, #0x3800',
                         'mov w9, #0x20a8', 'b.eq 1f', 'mov w8, #0x2800', 'mov w9, #0x20a0', '1: str w8, [x19, #0x18]',
                         'str w9, [x19, #0x50]', ''])
        with tempfile.TemporaryDirectory() as t:
            s, o = Path(t) / 'c.s', Path(t) / 'c.o'
            s.write_text(src)
            subprocess.run(['xcrun', 'clang', '-target', 'arm64-apple-ios16.1', '-c', str(s), '-o', str(o)], check=True)
            text = subprocess.run(['xcrun', 'llvm-objdump', '--section=__text', '--full-contents', str(o)],
                                  capture_output=True, text=True, check=True).stdout
        words = ''.join(''.join(line.split()[1:5]) for line in text.splitlines() if line.startswith(' 0'))
        self.assertEqual(bytes.fromhex(words), s5_cave(0x1000, 0x2000)[:48])


PHONE_DT = sorted(Path.home().glob('plusra1n/work/targets/n66ap-20H392/build/kernel-swap-*/devicetree.base.dtb'))
# The kernel-swap build deletes its work folder on success; the same unpatched ios16-sshrd devicetree, decoded once
# (sha256 a14200d7...), is kept in the research folder.
PHONE_DT = PHONE_DT or sorted(Path.home().glob('Developer/plusra1n-research/ios17/phone-devicetree/devicetree.n66ap-20H392.dtb'))


@unittest.skipUnless(PHONE_DT, "the phone's decoded devicetree is not on this Mac")
class DevicetreeTests(unittest.TestCase):
    def test_disp0_is_the_only_adbe0_s8000_node_with_6_windows(self):
        from plusra1n.kernel_display_graft_17 import check_graft_devicetree
        spec = json.loads(PROFILE.read_text())
        blob = PHONE_DT[0].read_bytes()
        self.assertEqual(check_graft_devicetree(blob, spec), {'node': '/device-tree/arm-io/disp0', 'windows': 6, 'table_max': 5})
        bad = copy.deepcopy(spec)
        bad['checks']['devicetree']['absent'].append('display-subsystem')
        with self.assertRaisesRegex(PortError, 'carry'):
            check_graft_devicetree(blob, bad)


class LivenessTests(unittest.TestCase):
    def test_reg_dead_cfg(self):
        from plusra1n.kernel_display_graft_17 import reg_dead_cfg
        import struct
        def run(words, reg=8):
            blob = struct.pack(f'<{len(words)}I', *words)
            return reg_dead_cfg(lambda pc: struct.unpack_from('<I', blob, pc)[0], 0, reg, (0, len(blob)))
        self.assertTrue(run([0x1e612802, 0xd65f03c0]))                       # fadd d2,d0,d1 ; ret
        self.assertTrue(run([0x6dbe23e9, 0xd2800008, 0xd65f03c0]))           # stp d9,d8 (FP, not x8) ; mov x8,#0 ; ret
        self.assertFalse(run([0x91000500, 0xd65f03c0]))                      # add x0,x8,#1 reads x8
        self.assertFalse(run([0x94000010]))                                  # bl (x8 = indirect result)
        self.assertTrue(run([0x94000010, 0xd65f03c0], reg=9))                # bl clobbers x9
        self.assertFalse(run([0xd2800008, 0xd65f03c0], reg=0))               # x0: never claimed


@unittest.skipUnless(KC_GPU.is_file() and IPAD.is_file() and IP8.is_file(),
                     'GPU chain kernel, iPad donor or iPhone 8 donor not present on this Mac')
class BuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from plusra1n import kernel_display_17
        from plusra1n.core import Project
        from plusra1n.kc import KC
        cls.data = KC_GPU.read_bytes()
        cls.temp = Path(tempfile.mkdtemp())
        saved = kernel_display_17.donor_path, kernel_display_17.graft_donor_path
        kernel_display_17.donor_path = lambda project, explicit=None: IP8
        kernel_display_17.graft_donor_path = lambda project: IPAD
        p = Project(ROOT, 'n66ap-21H461')
        try:
            cls.d1, _ = kernel_display_17.apply_display_17(p, cls.data, cls.temp, 'd1')
            cls.d2, cls.r2 = kernel_display_17.apply_display_17(p, cls.data, cls.temp, 'd2')
            cls.d3, cls.r3 = kernel_display_17.apply_display_17(p, cls.data, cls.temp, 'd3')
            spec = kernel_display_17.variant_spec(json.loads((ROOT / 'profiles/targets/n66ap-21H461/display-rehost.json')
                                                             .read_text()), 'd1')
            cls.staged, _ = kernel_display_17._stages(p, cls.data, cls.temp, spec)
        finally:
            kernel_display_17.donor_path, kernel_display_17.graft_donor_path = saved
        cls.left = sorted(x for x in cls.temp.iterdir() if x.name != 'display-source.raw')
        for name in ('d1', 'd2', 'd3', 'staged'):
            (cls.temp / f'{name}.raw').write_bytes(getattr(cls, name))
        cls.kc1, cls.kc2, cls.kc3 = (KC(cls.temp / f'{n}.raw') for n in ('d1', 'd2', 'd3'))
        cls.kstaged = KC(cls.temp / 'staged.raw')
        cls.donor = KC(IPAD)
        cls.spec = json.loads(PROFILE.read_text())

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.temp, ignore_errors=True)

    def test_d2_and_d3_build_and_are_pinned(self):
        self.assertEqual(hashlib.sha256(self.d1).hexdigest(), D1_SHA)                 # d1 unchanged by this work
        self.assertEqual(hashlib.sha256(self.d2).hexdigest(), D2_SHA)
        self.assertEqual(hashlib.sha256(self.d3).hexdigest(), D3_SHA)
        self.assertIn(hashlib.sha256(self.staged).hexdigest(), self.spec['also_derived_on'])
        self.assertEqual(self.left, [])

    def test_flag_sites_go_through_the_cave(self):
        import struct
        from plusra1n.kernel_display_graft_17 import FLAG_ORR, ADP_FIFO_WRITE
        u = lambda k, a: struct.unpack('<I', k.read(a, 4))[0]
        self.assertEqual({int(f['va'], 16): int(f['old'], 16) for f in self.spec['h9p']['flags']}, FLAG_SITES)
        def target(w, va):
            imm = w & 0x3ffffff
            return va + ((imm - (1 << 26) if imm & (1 << 25) else imm) << 2)
        for k in (self.kc2, self.kc3):
            caves = set()
            for a, old in FLAG_SITES.items():
                self.assertEqual(u(self.kstaged, a), old)
                self.assertEqual(target(old, a), ADP_FIFO_WRITE)
                w = u(k, a)
                self.assertEqual(w >> 26, old >> 26)                       # bl stays bl, b stays b
                caves.add(target(w, a))
            self.assertEqual(len(caves), 1)
            cave = caves.pop()
            self.assertEqual(u(k, cave), FLAG_ORR)
            self.assertEqual(target(u(k, cave + 4), cave + 4), ADP_FIFO_WRITE)
            self.assertEqual(u(k, cave + 4) >> 26, 0x14000000 >> 26)

    def test_cm13_lut_precision_is_13_bits(self):
        import struct
        u = lambda k, a: struct.unpack('<I', k.read(a, 4))[0]
        for a, (old, new) in CM13_WORDS.items():
            self.assertEqual(u(self.kstaged, a), old)
            for k in (self.kc2, self.kc3):
                self.assertEqual(u(k, a), new)

    def test_cm78_slot_78_accepts_type_1_locations_3_and_4(self):
        u = lambda k, a: struct.unpack('<I', k.read(a, 4))[0]
        for a, (old, new) in CM78_WORDS.items():
            self.assertEqual(u(self.kstaged, a), old)
            for k in (self.kc2, self.kc3):
                self.assertEqual(u(k, a), new)
        for k in (self.kstaged, self.kc2, self.kc3):
            self.assertEqual({a: u(k, a) for a in CM78_KEEP}, CM78_KEEP)
        vt = 0xfffffff006d5c480                                  # IOMFBColorManagerDriverH7 (pipe/c17.json)
        for k in (self.kc2, self.kc3):
            self.assertEqual(struct.unpack('<Q', k.read(vt + 0x270, 8))[0], CM78_VA)
            for t, loc, want in ((0, 2, 1), (0, 3, 0), (1, 2, 1), (1, 3, 1), (1, 4, 1), (1, 5, 0), (2, 0, 0)):
                self.assertEqual(run_slot78(lambda a: u(k, a), CM78_VA, t, loc), want, (t, loc))
        self.assertEqual(run_slot78(lambda a: u(self.kstaged, a), CM78_VA, 1, 3), 0)     # the input still refuses loc 3

    def test_d2_record(self):
        r = self.r2
        self.assertEqual([h.split()[0] for h in r['holds']], ['D0', 'PINOT', 'TOUCH', 'ADBE'])
        self.assertIn('adbe0,s8000 -> adbe0-hold0', r['holds'][3])
        g = r['graft']
        self.assertEqual(g['binding_gates'], {'r_ctor': 10, 'r_dtor': 10, 'iomgf': 3})
        self.assertEqual(g['lut_private'], {'functions': 3, 'objects': 3})
        self.assertEqual(g['derived']['functions'], len(self.spec['derived']['functions']))
        self.assertEqual(g['carrier']['folds'], {'add': 120, 'ldst3': 21})
        self.assertEqual(g['carrier']['calls'], {'xnu': 73, 'iomgf': 12, 'bound': 16, 'code': 35})
        self.assertLessEqual(g['carrier']['fit']['__DATA']['used'], 0x698)                  # d2-design.md §8 item 2
        self.assertEqual(g['h9p_words'], 107)                                              # 95 + CM78 5 + CM13 2 + FLAG 5
        self.assertEqual(g['carrier']['carrier_words'], 4)
        self.assertEqual(g['input_gates']['carrier_words'], 4)
        rg = g['result_gates']
        self.assertEqual(rg['offset_to_top'], {'vptr_stores': 12, 'inherited_groups': {'DPBDriverV1': '0xfffffff006d62508'}})
        self.assertEqual(rg['secondary_inherited'], ['DPBDriverV1'])
        self.assertEqual(rg['own_slots'], {'AAPDriverH8': 12, 'ADBE0H8Driver': 33, 'DitherDriverH6': 12, 'DPBDriverV1': 48})
        self.assertEqual(set(rg['external_branches']), {'XNU', H9P, 'com.apple.iokit.IOMobileGraphicsFamily'})
        self.assertEqual(rg['adp_1054_stores'], ['0xfffffff005cfdbf0'])
        self.assertEqual(rg['kalloc_walk_kexts'], 214)
        c = r['checks']
        self.assertEqual(c['unique_classes'], 8)
        self.assertEqual(c['name_match']['adbe0,s8000'], [])
        self.assertEqual(c['name_match']['adbe0-hold0'], [[CARRIER, 'AppleADBE0-S8000']])
        self.assertEqual(c['name_match']['lcdp-hold'], [['com.apple.driver.ApplePinotLCD', 'ApplePinotLCD']])
        self.assertEqual(c['name_match']['backlight'], [])

    def test_d2_is_d1_plus_only_the_slot_the_h9p_words_and_the_prelink_xml(self):
        k = self.kc1
        allowed = [(k.offset(s['addr']), k.offset(s['addr']) + s['size']) for s in k.ksegments(SLOT) if s['size'] and s['addr']]
        info = next(s for s in k.segments if s['name'] == '__PRELINK_INFO')
        allowed.append((k.offset(info['addr']), k.offset(info['addr']) + info['size']))
        from plusra1n.kernel_display_graft_17 import Graft, Donor, Layout, h9p_patches
        graft = Graft(Donor(self.donor), self.kstaged, self.spec)
        rows = h9p_patches(self.spec, Layout(self.kstaged, graft), graft)
        allowed += [(k.offset(r['va']), k.offset(r['va']) + r['size']) for r in rows]
        a, b = bytearray(self.d1), bytearray(self.d2)
        for lo, hi in allowed:
            a[lo:hi] = b[lo:hi] = bytes(hi - lo)
        self.assertEqual(a, b)
        changed = sorted(n for n in k.kexts if self.kc2.kexts.get(n) != k.kexts[n])
        self.assertEqual(changed, [SLOT, H9P])
        self.assertNotIn(SLOT, self.kc2.kexts)
        want = copy.deepcopy(k.kexts[H9P])
        want['OSBundleCompatibleVersion'] = '140.0'
        self.assertEqual(self.kc2.kexts[H9P], want)

    def test_d3_is_d2_with_only_the_adbe_hold_released(self):
        diff = [i for i in range(len(self.d2)) if self.d2[i] != self.d3[i]]
        self.assertEqual(len(diff), sum(x != y for x, y in zip('adbe0-hold0', 'adbe0,s8000')))
        self.assertEqual(self.d3[diff[0] - 5:diff[0] + 6], b'adbe0,s8000')
        self.assertIn(b'<key>IONameMatch</key><string>adbe0-hold0</string>', self.d2)
        self.assertIn(b'<key>IONameMatch</key><string>adbe0,s8000</string>', self.d3)
        self.assertEqual([h.split()[0] for h in self.r3['holds']], ['D0', 'PINOT', 'TOUCH', 'ADBE'])
        self.assertTrue(self.r3['holds'][3].startswith('ADBE released'))

    def test_the_carrier_entry(self):
        e = self.kc2.kexts[CARRIER]
        self.assertEqual(e['OSBundleLibraries'][H9P], '140.0')
        self.assertEqual(e['OSBundleLibraries']['com.apple.iokit.IOMobileGraphicsFamily'], '1.0')
        self.assertEqual(sorted(e['IOKitPersonalities']), ['AppleADBE0-S8000', 'CarrierLoad'])
        self.assertEqual(e['IOKitPersonalities']['CarrierLoad'], {
            'IOClass': 'IOService', 'IOProviderClass': 'IOResources', 'IOMatchCategory': 'plusra1n,h8-display-leaves'})
        adbe = e['IOKitPersonalities']['AppleADBE0-S8000']
        self.assertEqual((adbe['IOClass'], adbe['IOProviderClass'], adbe['IONameMatch']),
                         ('AppleMobileADBE0', 'AppleARMIODevice', 'adbe0-hold0'))
        self.assertNotIn(CARRIER, self.kc2.kexts[H9P]['OSBundleLibraries'])

    def test_the_held_and_untouched_drivers(self):
        from plusra1n.kernel_rehost import name_matchers
        for k in (self.kc2, self.kc3):
            self.assertEqual(name_matchers(k, 'backlight'), [])
            self.assertEqual(name_matchers(k, 'lcd,pinot'), [])
            self.assertEqual(name_matchers(k, 'multi-touch'), [])
            self.assertEqual(name_matchers(k, 'display-pmu,chestnut'),
                             [('com.apple.driver.AppleChestnutDisplayPMU', 'AppleChestnutDisplayPMU')])
            for b in ('com.apple.driver.AppleChestnutDisplayPMU', 'com.apple.driver.ApplePinotLCD',
                      'com.apple.driver.AppleARMPlatform', 'com.apple.driver.AppleSPU'):
                for s in self.kc1.ksegments(b):
                    if s['size'] and s['addr']:
                        self.assertEqual(k.read(s['addr'], s['size']), self.kc1.read(s['addr'], s['size']), b)

    def test_a_mutated_old_word_is_refused(self):
        from plusra1n.kernel_display_graft_17 import apply_graft
        for key, idx, field in (('fixes', 0, 'old'), ('keep', 1, 'old'), ('plan', 0, 'old'), ('cm78', 2, 'old'), ('cm13', 1, 'old'), ('flags', 3, 'old')):
            bad = copy.deepcopy(self.spec)
            bad['h9p'][key][idx][field] = '0x12345678'
            with self.assertRaises(PortError):
                apply_graft(self.staged, self.kstaged, self.donor, bad, self.temp)
        bad = copy.deepcopy(self.spec)
        bad['h9p']['thunks'][0]['words'][2] = '0x52800d00'
        with self.assertRaisesRegex(PortError, 'G-IN3'):
            apply_graft(self.staged, self.kstaged, self.donor, bad, self.temp)
        bad = copy.deepcopy(self.spec)
        bad['h9p']['computed_words']['0xfffffff005cec514'] = '0x52801500'
        with self.assertRaisesRegex(PortError, 'computed thunk/S5 words'):
            apply_graft(self.staged, self.kstaged, self.donor, bad, self.temp)

    def test_closure_or_binding_drift_is_refused(self):
        from plusra1n.kernel_display_graft_17 import apply_graft
        bad = copy.deepcopy(self.spec)
        bad['derived']['functions'][0][2] = '0' * 64
        with self.assertRaisesRegex(PortError, 'G-C1'):
            apply_graft(self.staged, self.kstaged, self.donor, bad, self.temp)
        bad = copy.deepcopy(self.spec)
        row = next(r for r in bad['graft']['bind_code'].values() if r['rule'] == 'R-ctor ADBE0Driver_Impl')
        row['target'] = '0xfffffff005d04f60'                                 # the masked-equality candidate
        with self.assertRaises(PortError):
            apply_graft(self.staged, self.kstaged, self.donor, bad, self.temp)
        bad = copy.deepcopy(self.spec)
        bad['graft']['lut_private']['callers']['0xfffffff005d4b0d4'] = ['0xfffffff005d4c3d8']
        with self.assertRaisesRegex(PortError, 'Graft LUT'):
            apply_graft(self.staged, self.kstaged, self.donor, bad, self.temp)

    def test_the_d1_output_and_a_d2_output_are_refused_as_graft_inputs(self):
        from plusra1n.kernel_display_graft_17 import apply_graft
        with self.assertRaisesRegex(PortError, 'G-IN2'):
            apply_graft(self.d2, self.kc2, self.donor, self.spec, self.temp)
        with self.assertRaisesRegex(PortError, 'Display graft: the stage output'):
            from plusra1n import kernel_display_17
            from plusra1n.core import Project
            kernel_display_17._graft(Project(ROOT, 'n66ap-21H461'), self.d1, self.temp)

    def test_gate_violations_are_refused(self):
        from plusra1n.kernel_display_graft_17 import adp_stores, check_unreachable
        from plusra1n.kc import KC
        self.assertEqual(self.r2['graft']['result_gates']['generic_adp_writer']['adrps_to_page'], 3)
        bad = bytearray(self.d2)
        slot = next(s for s in self.kc2.ksegments(CARRIER) if s['name'] == '__DATA')
        at = self.kc2.offset(slot['addr'] + slot['size'] - 8)                      # zero tail of the carrier __DATA
        bad[at:at + 8] = (0xfffffff005cfbb90).to_bytes(8, 'little')
        (self.temp / 'gw.raw').write_bytes(bad)
        with self.assertRaisesRegex(PortError, 'G-GW: a pointer'):
            check_unreachable(KC(self.temp / 'gw.raw'), 0xfffffff005cfbb90)
        # a split ADRP x8 ; nop ; add x8,x8,#0xb90 in the carrier's zero code tail is refused too
        code = next(s for s in self.kc2.ksegments(CARRIER) if s['name'] == '__TEXT_EXEC')
        pc = code['addr'] + code['size'] - 0x10
        imm = ((0xfffffff005cfbb90 & ~0xfff) - (pc & ~0xfff)) >> 12
        adrp = 0x90000000 | (imm & 3) << 29 | ((imm >> 2) & 0x7ffff) << 5 | 8
        bad = bytearray(self.d2)
        at = self.kc2.offset(pc)
        self.assertEqual(bytes(bad[at:at + 12]), bytes(12))
        bad[at:at + 12] = struct.pack('<3I', adrp, 0xd503201f, 0x91000000 | 0xb90 << 10 | 8 << 5 | 8)
        (self.temp / 'gw2.raw').write_bytes(bad)
        with self.assertRaisesRegex(PortError, 'G-GW: ADRP at'):
            check_unreachable(KC(self.temp / 'gw2.raw'), 0xfffffff005cfbb90)
        self.assertEqual(adp_stores(self.kstaged, H9P, (0x1094,))[0x1094], [0xfffffff005cfdce8])
        self.assertEqual(adp_stores(self.kc2, H9P, (0x1094,))[0x1094], [])

    def test_a_carrier_pointer_without_a_kaslr_entry_is_refused(self):
        from plusra1n.kernel_display_graft_17 import Donor, Graft, build_carrier, result_gates
        graft = Graft(Donor(self.donor), self.kstaged, self.spec)
        built = build_carrier(self.staged, self.kstaged, graft, self.spec)
        self.assertEqual(len(built['relocs']), self.r2['graft']['xml']['kaslr_added'])
        result_gates(self.kc2, self.kc1, built['layout'], graft, self.spec, built['relocs'])
        with self.assertRaisesRegex(PortError, 'G-REL'):
            result_gates(self.kc2, self.kc1, built['layout'], graft, self.spec, built['relocs'][:-1])

    def _built(self, spec=None):
        from plusra1n.kernel_display_graft_17 import Donor, Graft, Layout
        graft = Graft(Donor(self.donor), self.kstaged, spec or self.spec)
        return graft, Layout(self.kstaged, graft)

    def test_b4_dpb_secondary_store_is_nopped_and_h9p_group_kept(self):
        from plusra1n.kernel_display_graft_17 import NOP
        graft, L = self._built()
        sites = {a: L.new(a) for a in B4_WORDS}
        self.assertEqual(sorted(sites.values()), [0xfffffff0067ce4e8, 0xfffffff0067ce4ec, 0xfffffff0067ce544, 0xfffffff0067ce548])
        for a, c in sites.items():
            self.assertEqual(struct.unpack('<I', self.kc2.read(c, 4))[0], NOP)
            self.assertEqual(struct.unpack('<I', self.donor.read(a, 4))[0], B4_WORDS[a])
        # the primary vptr store before each (str x8,[x0]) is kept; the slot-12 thunk still lands on the carrier ctor
        for c in (0xfffffff0067ce4e4, 0xfffffff0067ce540):
            self.assertEqual(struct.unpack('<I', self.kc2.read(c, 4))[0], 0xf9000008)
        # H9P DPBDriver_Impl's group: offset-to-top -0x40, RTTI 0, 5 H9P stubs (mov w0,#0 / kIOReturnUnsupported ; ret)
        q = lambda a: struct.unpack('<Q', self.kc2.read(a, 8))[0]
        self.assertEqual((q(0xfffffff006d62508 - 0x10), q(0xfffffff006d62508 - 8)), ((-0x40) & (1 << 64) - 1, 0))
        self.assertEqual([q(0xfffffff006d62508 + 8 * i) for i in range(5)],
                         [0xfffffff005d12a60, 0xfffffff005d12a68, 0xfffffff005d12a70, 0xfffffff005d12a7c, 0xfffffff005d12a88])

    def test_g_c6_refuses_the_b4_layout(self):
        # the B4 kernel (622e067624f0) = this d3 with the 4 old words back (same layout): its +0x40 store points at
        # vt+0x278 = the MetaClass vtable header (0, 0), not an offset-to-top -0x40 group
        from plusra1n.kernel_display_graft_17 import check_offset_to_top
        from plusra1n.kc import KC
        graft, L = self._built()
        self.assertEqual(check_offset_to_top(self.kc3, L, graft),
                         {'vptr_stores': 12, 'inherited_groups': {'DPBDriverV1': '0xfffffff006d62508'}})
        bad = bytearray(self.d3)
        for a, old in B4_WORDS.items():
            o = self.kc3.offset(L.new(a))
            bad[o:o + 4] = struct.pack('<I', old)
        (self.temp / 'b4.raw').write_bytes(bad)
        with self.assertRaisesRegex(PortError, r'G-C6: carrier 0xfffffff0067ce4ec stores 0xfffffff006f30cb8 .* at \+0x40: '
                                               r'offset-to-top \[0xfffffff006f30ca8\] = 0x0'):
            check_offset_to_top(KC(self.temp / 'b4.raw'), L, graft)
        # with a proper -0x40, 0 header there the store is still refused: the profile does not emit the group
        hdr = self.kc3.offset(0xfffffff006f30ca8)
        bad[hdr:hdr + 8] = ((-0x40) & (1 << 64) - 1).to_bytes(8, 'little')
        (self.temp / 'b4h.raw').write_bytes(bad)
        with self.assertRaisesRegex(PortError, 'whose group is not emitted'):
            check_offset_to_top(KC(self.temp / 'b4h.raw'), L, graft)

    def test_secondary_and_carrier_word_drift_is_refused(self):
        from plusra1n.kernel_display_graft_17 import apply_graft, result_gates
        bad = copy.deepcopy(self.spec)
        bad['graft']['carrier_words'][1]['old'] = '0xf9000008'
        with self.assertRaisesRegex(PortError, 'G-IN3: donor carrier word'):
            apply_graft(self.staged, self.kstaged, self.donor, bad, self.temp)
        # G-C2 extension: without the secondary record the donor header -0x40,0 after DPBDriverV1's slots is refused
        bad = copy.deepcopy(self.spec)
        del bad['graft']['leaves']['DPBDriverV1']['secondary']
        graft, L = self._built(bad)
        from plusra1n.kernel_display_graft_17 import build_carrier
        built = build_carrier(self.staged, self.kstaged, graft, bad)
        with self.assertRaisesRegex(PortError, 'G-C2: DPBDriverV1 donor header'):
            result_gates(self.kc2, self.kc1, built['layout'], graft, bad, built['relocs'])
        # a wrong H9P group is refused by G-C6
        bad = copy.deepcopy(self.spec)
        bad['graft']['leaves']['DPBDriverV1']['secondary']['h9p_group'] = '0xfffffff006d622b8'
        graft, L = self._built(bad)
        from plusra1n.kernel_display_graft_17 import check_offset_to_top
        with self.assertRaisesRegex(PortError, 'G-C6: DPBDriverV1 H9P group'):
            check_offset_to_top(self.kc2, L, graft)

    def test_carrier_reparses_with_classes_views_and_kaslr(self):
        from plusra1n.kernel_chestnut import relocations
        from plusra1n.kernel_pcie_17 import class_name_owners
        k = self.kc2
        segs = {s['name']: s for s in k.ksegments(CARRIER)}
        old = {s['name']: s for s in self.kc1.ksegments(SLOT)}
        for n in ('__TEXT', '__TEXT_EXEC', '__DATA', '__DATA_CONST'):
            self.assertEqual((segs[n]['addr'], segs[n]['size']), (old[n]['addr'], old[n]['size']))
        for name in ('ADBE0H8Driver', 'AAPDriverH8', 'DitherDriverH6', 'DPBDriverV1'):
            self.assertEqual(class_name_owners(k, name), [CARRIER])
        views = next(t for t in segs['__DATA_CONST']['sections'] if t['name'] == '__kalloc_type')
        self.assertEqual(views['size'], 6 * 0x40)
        base, offs = relocations(k)
        inside = [o for o in offs if any(s['addr'] <= base + o < s['addr'] + s['size'] for s in segs.values() if s['size'])]
        self.assertEqual(len(inside), self.r2['graft']['xml']['kaslr_added'])

    @unittest.skipUnless(PIPE.is_dir(), 'route2 pipe/ class tables not present')
    def test_profile_matches_its_derivation(self):
        sys.path.insert(0, str(ROOT / 'tools'))
        import derive_display_graft
        fresh = copy.deepcopy(self.spec)
        derive_display_graft.derive(self.donor, self.kstaged, json.loads((PIPE / 'c16.json').read_text()),
                                    json.loads((PIPE / 'c17.json').read_text()), fresh)
        self.assertEqual(fresh, self.spec)

    @unittest.skipUnless(PIPE.is_dir(), 'route2 pipe/ class tables not present')
    def test_derive_refuses_an_unmodelled_secondary_group(self):
        # G-D1: without the SECONDARY policy, or without the pinned carrier words, the derivation stops
        sys.path.insert(0, str(ROOT / 'tools'))
        import derive_display_graft as dd
        c16, c17 = (json.loads((PIPE / n).read_text()) for n in ('c16.json', 'c17.json'))
        saved = dd.SECONDARY, dd.CARRIER_WORDS
        try:
            dd.SECONDARY = {}
            with self.assertRaisesRegex(PortError, 'G-D1: DPBDriverV1 has a secondary vtable group'):
                dd.derive(self.donor, self.kstaged, c16, c17, copy.deepcopy(self.spec))
            dd.SECONDARY, dd.CARRIER_WORDS = saved[0], saved[1][:2]
            with self.assertRaisesRegex(PortError, r'G-D1: 0xfffffff005d4bfc0 \(add\) derives an address from the DPBDriverV1'):
                dd.derive(self.donor, self.kstaged, c16, c17, copy.deepcopy(self.spec))
            # an extra row (here the kept primary vptr store 0x5d4bf60, old word read from the donor) is refused
            old = struct.unpack('<I', self.donor.read(0xfffffff005d4bf60, 4))[0]
            self.assertEqual(old, 0xf9000008)
            dd.CARRIER_WORDS = saved[1] + [('0xfffffff005d4bf60', f'{old:#010x}', '0xd503201f', 'stale row')]
            with self.assertRaisesRegex(PortError, r"G-D1: pinned carrier words \['0xfffffff005d4bf60'\] are not"):
                dd.derive(self.donor, self.kstaged, c16, c17, copy.deepcopy(self.spec))
        finally:
            dd.SECONDARY, dd.CARRIER_WORDS = saved


if __name__ == '__main__':
    unittest.main()
