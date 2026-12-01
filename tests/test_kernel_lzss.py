"""A9 kernel container rules: complzss header + LZSS stream + 0xC000 KPP trailer."""

import struct
import unittest

from plusra1n.core import PortError
from plusra1n.kernel_image import KPP_SIZE, LZSS_HEADER, MACHO_ARM64, bpatch, lzss_layout


def field(stream=b'S' * 100, *, reserved=1, trailer=None, pad=b'', adler=0x1234, size=4096):
    trailer = MACHO_ARM64 + b'\0' * (KPP_SIZE - 8) if trailer is None else trailer
    head = struct.pack('>8sIIII', b'complzss', adler, size, len(stream), reserved)
    head += pad + b'\0' * (LZSS_HEADER - len(head) - len(pad))
    return head + stream + trailer


class LzssLayout(unittest.TestCase):
    def test_accepts_apple_layout(self):
        header, stream, trailer = lzss_layout(field())
        self.assertEqual(header, {'adler32': 0x1234, 'size': 4096, 'packed': 100})
        self.assertEqual(stream, b'S' * 100)
        self.assertEqual(len(trailer), KPP_SIZE)

    def test_rejects_missing_or_short_trailer(self):
        with self.assertRaises(PortError):
            lzss_layout(field(trailer=b''))
        with self.assertRaises(PortError):
            lzss_layout(field(trailer=MACHO_ARM64 + b'\0' * (KPP_SIZE - 9)))

    def test_rejects_non_macho_trailer(self):
        with self.assertRaises(PortError):
            lzss_layout(field(trailer=b'\0' * KPP_SIZE))

    def test_rejects_header_word_and_padding(self):
        with self.assertRaises(PortError):
            lzss_layout(field(reserved=0))
        with self.assertRaises(PortError):
            lzss_layout(field(pad=b'\1'))

    def test_bpatch_format_and_size_rule(self):
        self.assertEqual(bpatch(b'\0\1\2', b'\0\7\2'), '#AMFI\n\n0x1 0x1 0x7\n')
        with self.assertRaises(PortError):
            bpatch(b'\0\1', b'\0\1\2')


if __name__ == '__main__':
    unittest.main()
