"""iOS 17 ACM-SCRD-RETRY: a failed SCRD init is sent again instead of latching (e3 storage boot, with ACM-NOWAIT)."""
import json
import os
import struct
import tempfile
import unittest
from pathlib import Path

from plusra1n.core import PortError
from plusra1n.kernel_acmnowait_17 import ACM
from plusra1n.kernel_acmscrd_17 import (MOV_W1_1, MOV_W4_8, SCRD_MAGIC_WORDS, SITE_ID, _b_encode, _b_target,
                                        apply_acmscrd_17, find_sites)

ROOT = Path(__file__).resolve().parents[1]
PROFILE = json.loads((ROOT / 'profiles/targets/n66ap-21H461/acm-scrd-retry-17.json').read_text())
REAL_KERNELS = [
    Path.home() / 'Developer/plusra1n-research/ios17/k17.raw',
    Path('/workspace/ios17-probe/kc17.raw'),
]
REAL_KERNEL = next((p for p in REAL_KERNELS if p.is_file()), REAL_KERNELS[0])
SITE_VA = 0xfffffff0068eddec
STORE_VA = 0xfffffff0068edcd8
NOP = 0xd503201f
LDRB_FLAG = 0x3945c668      # ldrb w8, [x19, #0x171]
STRB_FLAG = 0x3905c676      # strb w22, [x19, #0x171]


class ProfileShapeTests(unittest.TestCase):
    def test_one_reviewed_site(self):
        self.assertEqual(PROFILE['schema'], 1)
        self.assertEqual([s['id'] for s in PROFILE['sites']], [SITE_ID])
        s = PROFILE['sites'][0]
        va, old, new = (int(s[k], 16) for k in ('va', 'expected', 'replacement'))
        self.assertEqual((va, old, new), (SITE_VA, 0x17ffffbb, 0x17ffffbc))
        self.assertEqual(_b_target(va, old), STORE_VA)
        self.assertEqual(_b_target(va, new), STORE_VA + 4)
        self.assertEqual(s['guards'], {'-280': '0x35000700', '-276': hex(STRB_FLAG)})
        self.assertEqual(PROFILE['reference_kernel']['raw_sha256'],
                         '5c0822a78a10191b56edd468f100b331b0e86bcafa3fdcc5d974dadc427dbec9')

    def test_both_boards_share_the_same_pin(self):
        other = json.loads((ROOT / 'profiles/targets/n66map-21H461/acm-scrd-retry-17.json').read_text())
        self.assertEqual(PROFILE, other)

    def test_built_with_acm_nowait_after_every_gated_stage_and_required_by_the_storage_boot(self):
        src = (ROOT / 'src/plusra1n/kernel_ios17.py').read_text()
        self.assertIn("'acm_scrd': acm_scrd_record", src)
        stage = src.index('apply_acmscrd_17(patched')
        self.assertEqual(src.rfind("if pcie == 'e3' and acm_nowait:", 0, stage),
                         src.index("if pcie == 'e3' and acm_nowait:", src.index('acm_scrd_record = None')))
        # last code stage: after touch (input-sha gate), H6R (word gates) and the modem release
        for earlier in ('apply_acmnowait_17(patched', 'apply_touch_17(project', 'apply_h6r_17(patched',
                        'release_modem_hold_17(patched'):
            self.assertLess(src.index(earlier), stage, earlier)
        self.assertLess(stage, src.index("if fmt == 'lzss':"))
        boot = (ROOT / 'src/plusra1n/boot17.py').read_text()
        self.assertIn("kstage.get('acm_scrd')", boot)
        self.assertIn("('plusra1n.kernel_acmscrd_17', 'acm_scrd',", boot)


class FakeKC:
    """One __TEXT_EXEC segment for the ACM kext over a synthetic buffer."""
    def __init__(self, data, base_va=0x100000):
        self.data, self.base_va = data, base_va
        self.seg = {'name': '__TEXT_EXEC', 'addr': base_va, 'size': len(data), 'offset': 0}

    def ksegments(self, name):
        assert name == ACM
        return [self.seg]

    def offset(self, va):
        assert self.base_va <= va < self.base_va + len(self.data), hex(va)
        return va - self.base_va

    def read(self, va, size):
        o = self.offset(va)
        return self.data[o:o + size]


BASE = 0x100000


def _cbnz(pc, target, rt):
    return 0x35000000 | ((((target - pc) >> 2) & 0x7ffff) << 5) | rt


def synthetic_function(copies=1):
    """performSCRDInitialization's shape: flag check, init message, send, cbnz w0, flag store, ..., err: ..., b store."""
    words = [NOP] * 8
    sites = []
    for _ in range(copies):
        start = len(words)
        load, store = start, start + 18
        body = [LDRB_FLAG, 0, *SCRD_MAGIC_WORDS, NOP, NOP, NOP, NOP, NOP, MOV_W1_1, NOP, MOV_W4_8, NOP, NOP, NOP]
        words += body                       # indices start .. start+15
        words += [0x94000100, 0]            # bl <send> ; cbnz w0, <err>   (start+16, start+17)
        words += [STRB_FLAG, NOP, NOP, NOP]  # store at start+18
        err = len(words)
        words += [NOP] * 6 + [0]            # err: assert log ... ; b <store>
        back = len(words) - 1
        words[start + 1] = _cbnz(BASE + 4 * (load + 1), BASE + 4 * (store + 1), 8)
        words[store - 1] = _cbnz(BASE + 4 * (store - 1), BASE + 4 * err, 0)
        words[back] = _b_encode(BASE + 4 * back, BASE + 4 * store)
        sites.append((BASE + 4 * back, BASE + 4 * store))
        words += [NOP] * 4
    return struct.pack(f'<{len(words)}I', *words), sites


class FinderAndApplyTests(unittest.TestCase):
    def profile_for(self, buf, site_va, store_va):
        old = struct.unpack_from('<I', buf, site_va - BASE)[0]
        guards = {str(store_va - site_va - 4): hex(struct.unpack_from('<I', buf, store_va - 4 - BASE)[0]),
                  str(store_va - site_va): hex(STRB_FLAG)}
        return {**PROFILE, 'sites': [{**PROFILE['sites'][0], 'va': hex(site_va), 'expected': hex(old),
                                      'replacement': hex(_b_encode(site_va, store_va + 4)), 'guards': guards}]}

    def test_finder_finds_the_single_site(self):
        buf, [(site, store)] = synthetic_function()
        [hit] = find_sites(FakeKC(buf))
        self.assertEqual((hit['va'], hit['store'], hit['flag_offset']), (site, store, 0x171))
        self.assertEqual(_b_target(site, hit['replacement']), store + 4)

    def test_finder_refuses_zero_or_two(self):
        buf, _ = synthetic_function(copies=2)
        with self.assertRaisesRegex(PortError, 'want exactly one'):
            find_sites(FakeKC(buf))
        buf, _ = synthetic_function()
        bad = bytearray(buf)
        struct.pack_into('<I', bad, buf.index(struct.pack('<I', SCRD_MAGIC_WORDS[1])), NOP)   # no 'SCRD' message
        with self.assertRaisesRegex(PortError, 'want exactly one'):
            find_sites(FakeKC(bytes(bad)))

    def test_apply_changes_one_word(self):
        buf, [(site, store)] = synthetic_function()
        out, record = apply_acmscrd_17(buf, FakeKC(buf), self.profile_for(buf, site, store))
        self.assertEqual([s['id'] for s in record['sites']], [SITE_ID])
        changed = [i for i in range(0, len(buf), 4) if buf[i:i + 4] != out[i:i + 4]]
        self.assertEqual(changed, [site - BASE])
        self.assertEqual(_b_target(site, struct.unpack_from('<I', out, site - BASE)[0]), store + 4)

    def test_refuses_wrong_original_or_guard(self):
        buf, [(site, store)] = synthetic_function()
        prof = self.profile_for(buf, site, store)
        bad = bytearray(buf)
        struct.pack_into('<I', bad, site - BASE, NOP)
        with self.assertRaisesRegex(PortError, 'refusing'):
            apply_acmscrd_17(bytes(bad), FakeKC(bytes(bad)), prof)
        bad = bytearray(buf)
        struct.pack_into('<I', bad, store - BASE, 0x3905c677)          # a different flag store
        with self.assertRaisesRegex(PortError, 'guard'):
            apply_acmscrd_17(bytes(bad), FakeKC(bytes(bad)), prof)

    def test_refuses_unreviewed_replacements_and_shapes(self):
        buf, [(site, store)] = synthetic_function()
        prof = self.profile_for(buf, site, store)
        for replacement in (NOP, _b_encode(site, store + 8), _b_encode(site, site + 4)):
            bad = json.loads(json.dumps(prof))
            bad['sites'][0]['replacement'] = hex(replacement)
            with self.assertRaisesRegex(PortError, 'only `b <flag store>`'):
                apply_acmscrd_17(buf, FakeKC(buf), bad)
        bad = json.loads(json.dumps(prof))
        bad['sites'][0]['guards'] = {}
        with self.assertRaisesRegex(PortError, 'must be guarded'):
            apply_acmscrd_17(buf, FakeKC(buf), bad)
        bad = json.loads(json.dumps(prof))
        bad['sites'] = bad['sites'] * 2
        with self.assertRaisesRegex(PortError, 'exactly one'):
            apply_acmscrd_17(buf, FakeKC(buf), bad)
        bad = json.loads(json.dumps(prof))
        bad['sites'][0]['va'] = hex(BASE + len(buf))
        with self.assertRaisesRegex(PortError, 'outside'):
            apply_acmscrd_17(buf, FakeKC(buf), bad)


@unittest.skipUnless(REAL_KERNEL.is_file(), 'iOS 17.7.11 kernelcache (k17.raw / kc17.raw) not present')
class RealKernelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from plusra1n.kc import KC
        cls.kc = KC(REAL_KERNEL)
        cls.data = REAL_KERNEL.read_bytes()

    def word(self, va):
        return struct.unpack('<I', self.kc.read(va, 4))[0]

    def test_finder_matches_the_pin(self):
        [hit] = find_sites(self.kc)
        s = PROFILE['sites'][0]
        self.assertEqual((hit['va'], hit['expected'], hit['replacement'], hit['store'], hit['flag_offset']),
                         (int(s['va'], 16), int(s['expected'], 16), int(s['replacement'], 16), STORE_VA, 0x171))
        self.assertEqual(hit['send'], 0xfffffff0068eddf0)             # sendSEPCommand

    def test_site_is_performSCRDInitialization_failure_path(self):
        # The function logs its own name (adrp/add at 0x...edc40/44) and the error path logs line 1344 (0x540), the
        # AssertMacros line the S2 boots print right after `req=1 ... inLen=8` fails with 0xe00002db.
        name = b'performSCRDInitialization\0'
        pc, adrp, add = 0xfffffff0068edc40, self.word(0xfffffff0068edc40), self.word(0xfffffff0068edc44)
        self.assertEqual((adrp & 0x9f00001f, add & 0xffc003ff), (0x90000014, 0x91000294))   # adrp x20 ; add x20, x20
        imm = ((adrp >> 29) & 3) | (((adrp >> 5) & 0x7ffff) << 2)
        imm -= (1 << 21) if imm & (1 << 20) else 0
        va = (pc & ~4095) + (imm << 12) + ((add >> 10) & 4095)
        self.assertEqual(self.kc.read(va, len(name)), name)
        self.assertEqual(self.word(0xfffffff0068eddb8), 0x5280a809)      # mov w9, #0x540 (line 1344)
        self.assertEqual(self.word(STORE_VA), STRB_FLAG)
        self.assertEqual(self.word(STORE_VA - 0x50), LDRB_FLAG)          # the flag check at the top
        self.assertEqual(self.word(STORE_VA + 4), 0xf9405260)            # ldr x0, [x19, #0xa0]: the EDU step after

    def test_apply_rewrites_only_one_word_and_refuses_twice(self):
        from plusra1n.kc import KC
        out, record = apply_acmscrd_17(self.data, self.kc, PROFILE)
        self.assertEqual([s['id'] for s in record['sites']], [SITE_ID])
        changed = [i for i in range(0, len(self.data), 4) if self.data[i:i + 4] != out[i:i + 4]]
        self.assertEqual(changed, [self.kc.offset(SITE_VA)])
        self.assertEqual(struct.unpack_from('<I', out, self.kc.offset(SITE_VA))[0], 0x17ffffbc)
        with tempfile.NamedTemporaryFile(delete=False) as f:
            f.write(out)
        try:
            with self.assertRaisesRegex(PortError, 'expected'):
                apply_acmscrd_17(out, KC(f.name), PROFILE)
        finally:
            os.unlink(f.name)

    def test_composes_with_acm_nowait(self):
        from plusra1n.kernel_acmnowait_17 import apply_acmnowait_17
        nowait = json.loads((ROOT / 'profiles/targets/n66ap-21H461/acm-nowait-17.json').read_text())
        first, _ = apply_acmnowait_17(self.data, self.kc, nowait)
        out, _ = apply_acmscrd_17(first, self.kc, PROFILE)
        changed = [i for i in range(0, len(self.data), 4) if self.data[i:i + 4] != out[i:i + 4]]
        self.assertEqual(len(changed), 5)


if __name__ == '__main__':
    unittest.main()
