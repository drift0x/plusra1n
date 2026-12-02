import struct
import unittest
import zlib
from pathlib import Path

from plusra1n.core import PortError, Project
from plusra1n.img4 import children, pack
from plusra1n.kernel_image import KPP_SIZE, LZSS_HEADER, MACHO_ARM64
from plusra1n.kernel_nokpp import strip_monitor

ROOT = Path(__file__).resolve().parents[1]


def a9_kernel(trailer=True):
    raw, stream = b'kernel bytes', b'LZSS-STREAM'
    header = struct.pack('>8sIIII', b'complzss', zlib.adler32(raw), len(raw), len(stream), 1)
    field = header + b'\0' * (LZSS_HEADER - len(header)) + stream
    if trailer:
        field += MACHO_ARM64 + b'M' * (KPP_SIZE - len(MACHO_ARM64))
    return pack(0x30, pack(0x16, b'IM4P') + pack(0x16, b'rkrn') + pack(0x16, b'KernelManagement') + pack(4, field))


class StripMonitorTests(unittest.TestCase):
    def test_only_the_monitor_trailer_is_removed(self):
        original = a9_kernel()
        out, info = strip_monitor(original)
        before, after = children(original), children(out)
        self.assertEqual([r[1] for r in after[:3]], [r[1] for r in before[:3]])       # IM4P, type, description
        self.assertEqual(after[3][1], before[3][1][:-KPP_SIZE])                      # header + stream, no monitor
        self.assertEqual(len(original) - len(out), KPP_SIZE)
        self.assertEqual(len(info['monitor_removed_sha256']), 64)

    def test_a_kernel_without_a_monitor_is_refused(self):
        with self.assertRaises(PortError):
            strip_monitor(a9_kernel(trailer=False))

    def test_targets_point_at_their_own_board(self):
        for target, source in (('n66ap-20H392nk', 'n66ap-20H392'), ('n66map-20H392nk', 'n66map-20H392')):
            project = Project(ROOT, target)
            self.assertEqual(project.profile['kernel_from_target'], source)
            self.assertEqual(project.profile['device'], Project(ROOT, source).profile['device'])


if __name__ == '__main__':
    unittest.main()
