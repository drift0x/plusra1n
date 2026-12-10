"""Display d5c (2026-12-09, docs/ios17-logs/55-verify-swap-analysis.md): d5b + VLOG-* (H9P verify_swap sub-checks log
through IOLog instead of an empty logger) + NOCOMP (IOMFBCompressionSupport=false on the carrier's ADBE personality)."""
import struct
import unittest
from pathlib import Path

from plusra1n.core import PortError
from plusra1n import kernel_display_17 as D

BUILT = Path.home() / 'Developer/plusra1n-research/ios17/2026-12-09-boot55/kernel-d5b-booted.raw'   # boots 52-55 (d5b)
EMPTY, IOLOG = 0xfffffff005d24a60, 0xfffffff005d249c4


def bl_target(va, word):
    imm = word & 0x3ffffff
    if imm & (1 << 25):
        imm -= 1 << 26
    return va + imm * 4


class TableTests(unittest.TestCase):
    def test_d5c_is_d5b_plus_vlog_and_nocomp(self):
        self.assertEqual(D.VARIANTS['d5c'], D.VARIANTS['d5b'])
        self.assertEqual(D.VARIANT_STAGES['d5c'], D.VARIANT_STAGES['d5b'])
        self.assertIn('d5c', D.GRAFTED)
        self.assertEqual(D.VARIANT_WORDS['d5c'], ('NVWAIT', *D.VLOG))
        self.assertEqual(len(D.VLOG), 8)
        self.assertEqual(D.VARIANT_KEYS['d5c'], ('NOCOMP',))
        self.assertEqual(D.KEYS['NOCOMP'], ('com.plusra1n.driver.H8DisplayLeaves', 'AppleADBE0-S8000',
                                            'IOMFBCompressionSupport', '<false/>', False))

    def test_every_vlog_word_moves_one_bl_from_the_empty_logger_to_iolog(self):
        for wid, (va, old, new) in D.VLOG.items():
            self.assertEqual(old >> 26, 0x25, wid)            # bl
            self.assertEqual(new >> 26, 0x25, wid)
            self.assertEqual(bl_target(va, old), EMPTY, wid)
            self.assertEqual(bl_target(va, new), IOLOG, wid)
            bundle, wva, wold, wnew, gate, strings = D.WORDS[wid]
            self.assertEqual((bundle, wva, wold, wnew), (D.H9P, va, old, new))
            self.assertEqual(set(gate), {EMPTY, EMPTY + 4, EMPTY + 8, IOLOG, IOLOG + 4, IOLOG + 8})

    def test_d5d_is_d5c_plus_nosetmax_and_maxsrc(self):
        self.assertEqual(D.VARIANTS['d5d'], D.VARIANTS['d5c'])
        self.assertEqual(D.VARIANT_STAGES['d5d'], D.VARIANT_STAGES['d5c'])
        self.assertIn('d5d', D.GRAFTED)
        self.assertEqual(D.VARIANT_WORDS['d5d'], (*D.VARIANT_WORDS['d5c'], 'NOSETMAX'))
        self.assertEqual(D.VARIANT_KEYS['d5d'], ('NOCOMP', 'MAXSRC'))
        bundle, va, old, new, gate, strings = D.WORDS['NOSETMAX']
        self.assertEqual((bundle, va, old, new), (D.H9P, 0xfffffff005cf64d4, 0xd63f0100, 0xd503201f))   # blr x8 -> nop
        self.assertEqual(strings, {0xfffffff00544c1d1: b'IOMFBMaxSrcPixels\0'})
        _, personality, key, xml, value = D.KEYS['MAXSRC']
        self.assertEqual((personality, key), ('AppleADBE0-S8000', 'IOMFBMaxSrcPixels'))
        self.assertIs(value['IOMFBCompressionSupport'], False)
        self.assertEqual(len(value), 8)
        import plistlib
        self.assertEqual(plistlib.loads(f'<plist version="1.0">{xml}</plist>'.encode()), value)

    def test_storage_boot_uses_d5d(self):
        from plusra1n import boot17
        self.assertEqual(boot17.STORAGE_DISPLAY, 'd5d')


@unittest.skipUnless(BUILT.is_file(), 'booted kernel not on this Mac')
class RealKernelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from plusra1n.kc import KC
        cls.kc = KC(BUILT)

    def test_words_apply_and_change_only_their_words(self):
        data = self.kc.data
        out = data
        for wid in D.VLOG:
            out = D.apply_word(out, self.kc, wid)
        diff = [i for i, (a, b) in enumerate(zip(out, data)) if a != b]
        sites = {self.kc.offset(va) for va, _, _ in D.VLOG.values()}
        self.assertTrue(diff and all(any(s <= i < s + 4 for s in sites) for i in diff))
        for va, _, new in D.VLOG.values():
            self.assertEqual(struct.unpack_from('<I', out, self.kc.offset(va))[0], new)

    def test_nocomp_adds_only_that_key(self):
        from plusra1n.kc import plist
        out = D.add_personality_key(self.kc.data, self.kc, *D.KEYS['NOCOMP'])
        self.assertEqual(len(out), len(self.kc.data))
        seg = next(s for s in self.kc.segments if s['name'] == '__PRELINK_INFO')
        o = self.kc.offset(seg['addr'])
        self.assertEqual(out[:o], self.kc.data[:o])
        self.assertEqual(out[o + seg['size']:], self.kc.data[o + seg['size']:])
        info = plist(out[o:o + seg['size']].rstrip(b'\0'))['_PrelinkInfoDictionary']
        adbe = next(e for e in info if e['CFBundleIdentifier'] == D.CARRIER)['IOKitPersonalities']['AppleADBE0-S8000']
        self.assertIs(adbe['IOMFBCompressionSupport'], False)
        self.assertEqual(adbe['IONameMatch'], 'adbe0,s8000')

    def test_nosetmax_and_maxsrc_apply(self):
        from plusra1n.kc import plist
        out = D.apply_word(self.kc.data, self.kc, 'NOSETMAX')
        diff = [i for i, (a, b) in enumerate(zip(out, self.kc.data)) if a != b]
        o = self.kc.offset(0xfffffff005cf64d4)
        self.assertTrue(diff and all(o <= i < o + 4 for i in diff))
        out = D.add_personality_key(out, self.kc, *D.KEYS['MAXSRC'])
        seg = next(s for s in self.kc.segments if s['name'] == '__PRELINK_INFO')
        p = self.kc.offset(seg['addr'])
        info = plist(out[p:p + seg['size']].rstrip(b'\0'))['_PrelinkInfoDictionary']
        adbe = next(e for e in info if e['CFBundleIdentifier'] == D.CARRIER)['IOKitPersonalities']['AppleADBE0-S8000']
        self.assertIs(adbe['IOMFBMaxSrcPixels']['IOMFBCompressionSupport'], False)
        self.assertEqual(adbe['IOMFBMaxSrcPixels']['MaxSrcRectWidth'], 4096)

    def test_nocomp_twice_is_refused(self):
        from plusra1n.kc import KC
        import tempfile, os
        once = D.add_personality_key(self.kc.data, self.kc, *D.KEYS['NOCOMP'])
        with tempfile.NamedTemporaryFile(delete=False) as f:
            f.write(once)
        try:
            with self.assertRaises(PortError):
                D.add_personality_key(once, KC(Path(f.name)), *D.KEYS['NOCOMP'])
        finally:
            os.unlink(f.name)


if __name__ == '__main__':
    unittest.main()
