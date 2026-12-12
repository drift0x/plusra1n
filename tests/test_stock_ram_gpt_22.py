"""78 section 22: on the stock 15.8.8 kernel the RAM xART gets a GPT so APFS probes it (RAM disk only)."""
import inspect
import struct
import unittest
import uuid
import zlib

from plusra1n.core import PortError
from plusra1n import ios17_tests as t


def parse_header(block):
    sig, rev, size, crc, _, cur, alt, first, last = struct.unpack_from('<8sIIIIQQQQ', block, 0)
    lba, count, esize, ecrc = struct.unpack_from('<QIII', block, 72)
    zeroed = bytearray(block[:92])
    zeroed[16:20] = bytes(4)
    return dict(sig=sig, rev=rev, size=size, crc_ok=crc == zlib.crc32(bytes(zeroed)) & 0xFFFFFFFF, cur=cur, alt=alt,
                first=first, last=last, lba=lba, count=count, esize=esize, ecrc=ecrc)


class RamGptLayoutTests(unittest.TestCase):
    def setUp(self):
        self.head, self.tail = t.ram_gpt_layout()

    def test_sizes_match_the_dd_counts(self):
        self.assertEqual(len(self.head), 40 * 512)
        self.assertEqual(len(self.tail), 33 * 512)

    def test_protective_mbr(self):
        self.assertEqual(self.head[450], 0xEE)
        self.assertEqual(struct.unpack_from('<II', self.head, 454), (1, t.RAM_XART_SECTORS - 1))
        self.assertEqual(self.head[510:512], b'\x55\xaa')

    def test_primary_and_backup_headers_are_valid_and_point_at_each_other(self):
        n = t.RAM_XART_SECTORS
        primary, backup = parse_header(self.head[512:1024]), parse_header(self.tail[-512:])
        for h in (primary, backup):
            self.assertEqual((h['sig'], h['rev'], h['size'], h['count'], h['esize']), (b'EFI PART', 0x10000, 92, 128, 128))
            self.assertTrue(h['crc_ok'])
            self.assertEqual((h['first'], h['last']), (34, n - 34))
        self.assertEqual((primary['cur'], primary['alt'], primary['lba']), (1, n - 1, 2))
        self.assertEqual((backup['cur'], backup['alt'], backup['lba']), (n - 1, 1, n - 33))
        entries = self.head[1024:1024 + 128 * 128]
        self.assertEqual(entries, self.tail[:128 * 128])
        self.assertEqual(primary['ecrc'], zlib.crc32(entries) & 0xFFFFFFFF)

    def test_one_aligned_apfs_partition(self):
        entry = self.head[1024:1152]
        self.assertEqual(uuid.UUID(bytes_le=entry[:16]), uuid.UUID(t.APFS_PART_TYPE))
        first, last = struct.unpack_from('<QQ', entry, 32)
        self.assertEqual((first, last), (40, 65495))  # as hdiutil GPTSPUD lays out 32 MiB
        self.assertEqual((last - first + 1) % 8, 0)
        self.assertFalse(any(self.head[1152:1024 + 128 * 128]))

    def test_deterministic(self):
        self.assertEqual(t.ram_gpt_layout(), (self.head, self.tail))


class NodeCheckTests(unittest.TestCase):
    def test_ram_disk_check_accepts_a_partition_volume_node(self):
        class P:
            def out(self, command, timeout=60):
                return ('/dev/disk0\n/dev/disk0s1\n/dev/disk0s1s1\nHDIX_BEGIN\n"BSD Name" = "disk0"\n'
                        '"BSD Name" = "disk0s1"\n"BSD Name" = "disk0s1s1"\nHDIX_END\n')
        t.ram_disk_check(P(), '/dev/disk0s1s1', lambda *a: None)
        with self.assertRaises(PortError):
            t.ram_disk_check(P(), '/dev/disk0', lambda *a: None)
        with self.assertRaisesRegex(PortError, 'not a volume node'):
            t.ram_disk_check(P(), '/dev/disk0s1s2', lambda *a: None)


class WiringTests(unittest.TestCase):
    def test_gpt_step_only_for_stock15_and_only_on_the_checked_ram_disk(self):
        source = inspect.getsource(t.sep_ram)
        step = source[source.index("if variant == 'stock15':\n                        # 78 section 22"):
                      source.index('# Format the RAM disk')]
        self.assertIn("ram_disk_check(phone, disk, note, whole=True, name='ram-disk-check-before-gpt')", step)
        self.assertIn("raw = '/dev/r' + nodes[0]", step)
        self.assertIn('phone.allow(dd)', step)
        self.assertIn("ram_disk_check(phone, part, note, name='ram-disk-check-partition')", step)
        self.assertLess(step.index('ram-disk-check-before-gpt'), step.index('phone.allow(dd)'))
        self.assertIn("newfs_apfs -v xART {format_target}", source)

    def test_dd_is_still_refused_unless_allowed(self):
        self.assertIsNotNone(t.handshake_refusal('dd if=/mnt9/gpt-head.bin of=/dev/rdisk0 bs=512 seek=0 conv=notrunc 2>&1'))


if __name__ == '__main__':
    unittest.main()
