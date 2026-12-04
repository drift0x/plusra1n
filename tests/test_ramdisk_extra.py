import struct
import unittest

from plusra1n.core import PortError
from plusra1n.sshrd import parse_cdhash, rebind_import


class ParseCdhashTest(unittest.TestCase):
    def test_reads_the_cdhash_line(self):
        out = ('Identifier=dropbear\nCandidateCDHash sha256=907b09f06af4ad5e40cc70b24587f346da5ebb10\n'
               'CDHash=907b09f06af4ad5e40cc70b24587f346da5ebb10\n')
        self.assertEqual(parse_cdhash(out), '907b09f06af4ad5e40cc70b24587f346da5ebb10')

    def test_refuses_missing_cdhash(self):
        with self.assertRaises(PortError):
            parse_cdhash('Identifier=dropbear\n')


if __name__ == '__main__':
    unittest.main()


class RebindTests(unittest.TestCase):
    @staticmethod
    def macho(lazy: bytes, bind: bytes = b'') -> bytes:
        header = struct.pack('<IiiIIIII', 0xfeedfacf, 0x0100000c, 0, 2, 1, 48, 0, 0)
        base = len(header) + 48
        dyld = struct.pack('<II10I', 0x80000022, 48, 0, 0, base, len(bind), 0, 0, base + len(bind), len(lazy), 0, 0)
        return header + dyld + bind + lazy

    def test_swaps_only_the_lazy_bind_name(self):
        lazy = b'\x72\x00\x11\x40_getpid\x00\x90\x72\x08\x11\x40_syslog\x00\x90'
        data = self.macho(lazy) + b'_syslog\x00'          # a symbol-table copy stays as it is
        out = rebind_import(data, '_syslog', '_getpid')
        self.assertEqual(len(out), len(data))
        self.assertEqual(out.count(b'_getpid\x00'), 2)
        self.assertTrue(out.endswith(b'_syslog\x00'))

    def test_refuses_unsafe_swaps(self):
        lazy = b'\x40_getpid\x00\x40_syslog\x00'
        with self.assertRaisesRegex(PortError, 'same length'):
            rebind_import(self.macho(lazy), '_syslog', '_exit')
        with self.assertRaisesRegex(PortError, 'not already an import'):
            rebind_import(self.macho(b'\x40_syslog\x00'), '_syslog', '_getpid')
        with self.assertRaisesRegex(PortError, 'exactly once'):
            rebind_import(self.macho(b'\x40_getpid\x00'), '_syslog', '_getpid')


class PatchWordsTests(unittest.TestCase):
    def test_replaces_checked_words_only(self):
        from plusra1n.sshrd import patch_words
        data = bytes(8) + struct.pack('<I', 0x340004ed) + bytes(4)
        out = patch_words(data, [{'offset': '0x8', 'expected': '0x340004ed', 'replacement': '0x14000027'}])
        self.assertEqual(out[:8] + out[12:], data[:8] + data[12:])
        self.assertEqual(struct.unpack_from('<I', out, 8)[0], 0x14000027)

    def test_refuses_another_binary_or_a_bad_offset(self):
        from plusra1n.sshrd import patch_words
        data = bytes(16)
        with self.assertRaisesRegex(PortError, 'expected'):
            patch_words(data, [{'offset': '0x8', 'expected': '0x340004ed', 'replacement': '0x14000027'}])
        for offset in ('0x6', '0x10'):
            with self.assertRaisesRegex(PortError, 'outside'):
                patch_words(data, [{'offset': offset, 'expected': '0x0', 'replacement': '0x1'}])
