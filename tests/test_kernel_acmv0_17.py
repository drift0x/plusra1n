"""iOS 17 ACM-V0: SEP credential-manager commands in the phone's 15.8.8 format (78-baseband-plan.md section 26)."""
import inspect
import json
import struct
import unittest
from pathlib import Path

from plusra1n.core import PortError
from plusra1n import kernel_acmv0_17 as v0

ROOT = Path(__file__).resolve().parents[1]
PROFILES = {t: json.loads((ROOT / f'profiles/targets/{t}/acm-v0-17.json').read_text())
            for t in ('n66ap-21H461', 'n66map-21H461')}
PROFILE = PROFILES['n66ap-21H461']
REAL_KERNEL = Path.home() / 'Developer/plusra1n-research/ios17/k17.raw'
REQ_VA, REP_VA = 0xfffffff0068edeb8, 0xfffffff0068ee190


class ProfileTests(unittest.TestCase):
    def test_two_reviewed_sites_same_on_both_boards(self):
        self.assertEqual(PROFILES['n66ap-21H461'], PROFILES['n66map-21H461'])
        sites = {s['id']: s for s in PROFILE['sites']}
        self.assertEqual(set(sites), {v0.REQUEST_ID, v0.REPLY_ID})
        req, rep = sites[v0.REQUEST_ID], sites[v0.REPLY_ID]
        self.assertEqual((int(req['va'], 16), req['expected'], req['replacement']), (REQ_VA, '0x540001a1', '0x1400000d'))
        self.assertEqual((int(rep['va'], 16), rep['expected'], rep['replacement']), (REP_VA, '0xf1002d3f', '0xf1001d3f'))
        self.assertEqual(PROFILE['reference_kernel']['raw_sha256'],
                         '5c0822a78a10191b56edd468f100b331b0e86bcafa3fdcc5d974dadc427dbec9')

    def test_request_rewrite_keeps_the_branch_target(self):
        cond, target = v0._bcond(REQ_VA, 0x540001a1)
        self.assertEqual((cond, target), (1, 0xfffffff0068edeec))
        self.assertEqual(v0._b_target(REQ_VA, 0x1400000d), target)

    def test_reply_rewrite_only_changes_the_immediate(self):
        self.assertEqual(v0._cmp_x_imm(0xf1002d3f), (9, 0xb))
        self.assertEqual(v0._cmp_x_imm(0xf1001d3f), (9, 0x7))


class FakeKC:
    """Maps the ACM __TEXT_EXEC segment onto a bytearray."""

    def __init__(self, base, data):
        self.base, self.data = base, data

    def offset(self, va):
        return va - self.base


class ApplyRefusalTests(unittest.TestCase):
    def _kernel(self):
        base = 0xfffffff0068ed000
        data = bytearray(0x2000)
        for va, word in ((REQ_VA, 0x540001a1), (REP_VA, 0xf1002d3f)):
            struct.pack_into('<I', data, va - base, word)
        for s in PROFILE['sites']:
            for delta, want in s['guards'].items():
                struct.pack_into('<I', data, int(s['va'], 16) - base + int(delta), int(want, 16))
        return base, data

    def _apply(self, data, base, profile=PROFILE):
        kc = FakeKC(base, data)
        original = v0._acm_text
        v0._acm_text = lambda _kc: {'addr': base, 'size': len(data)}
        try:
            return v0.apply_acmv0_17(bytes(data), kc, profile)
        finally:
            v0._acm_text = original

    def test_applies_exactly_two_words(self):
        base, data = self._kernel()
        out, rec = self._apply(data, base)
        self.assertEqual(sum(a != b for a, b in zip(data, out)), 4)
        self.assertEqual(struct.unpack_from('<I', out, REQ_VA - base)[0], 0x1400000d)
        self.assertEqual(struct.unpack_from('<I', out, REP_VA - base)[0], 0xf1001d3f)
        self.assertEqual(len(rec['sites']), 2)

    def test_refuses_a_changed_word(self):
        base, data = self._kernel()
        struct.pack_into('<I', data, REQ_VA - base, 0x540001c1)
        with self.assertRaisesRegex(PortError, 'expected'):
            self._apply(data, base)

    def test_refuses_a_changed_guard(self):
        base, data = self._kernel()
        struct.pack_into('<I', data, REP_VA - base - 4, 0xf940aa6a)
        with self.assertRaisesRegex(PortError, 'guard'):
            self._apply(data, base)

    def test_refuses_an_unreviewed_rewrite(self):
        base, data = self._kernel()
        bad = json.loads(json.dumps(PROFILE))
        for s in bad['sites']:
            if s['id'] == v0.REPLY_ID:
                s['replacement'] = '0xf100013f'      # cmp x9, #0
        with self.assertRaisesRegex(PortError, 'reviewed'):
            self._apply(data, base, bad)

    def test_refuses_a_missing_site(self):
        base, data = self._kernel()
        bad = dict(PROFILE, sites=PROFILE['sites'][:1])
        with self.assertRaisesRegex(PortError, 'exactly'):
            self._apply(data, base, bad)


@unittest.skipUnless(REAL_KERNEL.is_file(), 'reference 21H461 kernel not present')
class RealKernelTests(unittest.TestCase):
    def test_finder_matches_the_pins(self):
        from plusra1n.kc import KC
        found = {s['id']: s for s in v0.find_sites(KC(REAL_KERNEL))}
        for s in PROFILE['sites']:
            f = found[s['id']]
            self.assertEqual((hex(f['va']), hex(f['expected']), hex(f['replacement'])),
                             (s['va'], s['expected'], s['replacement']))

    def test_real_apply_changes_four_bytes(self):
        from plusra1n.kc import KC
        data = REAL_KERNEL.read_bytes()
        out, _ = v0.apply_acmv0_17(data, KC(REAL_KERNEL), PROFILE)
        self.assertEqual(sum(a != b for a, b in zip(data, out)), 4)


class WiringTests(unittest.TestCase):
    def test_built_with_scrd_retry_and_required_by_the_storage_boot(self):
        from plusra1n import boot17, kernel_ios17
        src = inspect.getsource(kernel_ios17)
        self.assertIn('apply_acmv0_17', src)
        self.assertLess(src.index('apply_acmscrd_17(patched'), src.index('apply_acmv0_17(patched'))
        self.assertIn("'acm_v0': acm_v0_record", src)
        self.assertIn("kstage.get('acm_v0')", inspect.getsource(boot17))
        self.assertIn(('plusra1n.kernel_acmv0_17', 'acm_v0', 'ACM commands in the 15.8.8 SEP format (ACM-V0)'),
                      boot17.STORAGE_KERNEL_PATCH_CHECKS)


if __name__ == '__main__':
    unittest.main()
