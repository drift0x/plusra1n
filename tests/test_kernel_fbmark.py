import struct
import unittest
from pathlib import Path

from plusra1n.core import PortError
from plusra1n import kernel_fbmark as fb

REAL_RAW = Path.home() / 'Developer/plusra1n-research/ios17/k17.raw'


class EncodingTests(unittest.TestCase):
    def test_b_roundtrips_forward_and_back(self):
        for delta in (4, -4, 0x8040, -0x44e4, (1 << 25) * 4 - 4, -(1 << 25) * 4):
            word = fb._b(delta)
            self.assertEqual(word & 0xfc000000, 0x14000000)
            self.assertEqual(fb._b_target(word, 0x1000), 0x1000 + delta)

    def test_b_rejects_unaligned_and_out_of_range(self):
        with self.assertRaises(PortError):
            fb._b(6)
        with self.assertRaises(PortError):
            fb._b((1 << 25) * 4)  # one past the positive limit

    def test_b_target_rejects_non_branch(self):
        with self.assertRaises(PortError):
            fb._b_target(0xd503201f, 0x1000)  # a NOP is not a branch

    def test_colour_encodes_movz_movk(self):
        for colour in (0xffffffff, 0x0000ff00, 0x12345678, 0):
            movz, movk = fb._encode_colour(colour)
            self.assertEqual(movz & 0x7f80001f, 0x5280000e)      # movz w14
            self.assertEqual(movk & 0x7fa0001f, 0x72a0000e)      # movk w14, lsl 16
            lo, hi = (movz >> 5) & 0xffff, (movk >> 5) & 0xffff
            self.assertEqual((hi << 16) | lo, colour)

    def test_colour_rejects_over_32_bits(self):
        with self.assertRaises(PortError):
            fb._encode_colour(0x1_0000_0000)


@unittest.skipUnless(REAL_RAW.is_file(), 'iOS 17 decoded kernel (k17.raw) not present on this Mac')
class RealKernelTests(unittest.TestCase):
    """Inject the marker into Apple's iOS 17.7.11 kernel and verify every invariant."""

    def setUp(self):
        from plusra1n.kc import KC
        self.kernel = REAL_RAW.read_bytes()
        self.kc = KC(REAL_RAW)

    def apply(self, colour=0xffffffff):
        rec = fb.apply_fb_marker(self.kernel, self.kc, colour=colour)
        return rec.pop('patched'), rec

    def test_entry_redirects_to_cave_and_stub_returns_to_original(self):
        out, rec = self.apply()
        evA, cave, orig = (int(rec[k], 16) for k in ('entry_va', 'cave_va', 'original_target'))
        entry_word = struct.unpack_from('<I', out, self.kc.offset(evA))[0]
        self.assertEqual(fb._b_target(entry_word, evA), cave)
        words = struct.unpack_from('<14I', out, self.kc.offset(cave))
        self.assertEqual(list(words[:13]), fb.STUB[:13])          # body unchanged except colour words
        self.assertEqual(fb._b_target(words[fb.BRANCH_BACK], cave + fb.BRANCH_BACK * 4), orig)

    def test_exactly_fifteen_words_change_and_cave_was_blank(self):
        out, rec = self.apply()
        cave_off = self.kc.offset(int(rec['cave_va'], 16))
        self.assertTrue(all(b == 0 for b in self.kernel[cave_off:cave_off + fb.STUB_WORDS * 4]))
        changed = sum(1 for i in range(0, len(self.kernel), 4) if self.kernel[i:i + 4] != out[i:i + 4])
        self.assertEqual(changed, 1 + fb.STUB_WORDS)

    def test_colour_is_honoured(self):
        out, rec = self.apply(colour=0x00ff0000)
        words = struct.unpack_from('<14I', out, self.kc.offset(int(rec['cave_va'], 16)))
        lo, hi = (words[fb.COLOUR_LO] >> 5) & 0xffff, (words[fb.COLOUR_HI] >> 5) & 0xffff
        self.assertEqual((hi << 16) | lo, 0x00ff0000)
        self.assertEqual(rec['colour'], '0x00ff0000')


if __name__ == '__main__':
    unittest.main()
