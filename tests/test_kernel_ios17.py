import hashlib
import shutil
import struct
import tempfile
import unittest
import zlib
from pathlib import Path

from plusra1n.core import PortError, Project
from plusra1n.kernel_ios17 import complzss_layout, fat_slice, kernel_source

ROOT = Path(__file__).resolve().parents[1]
REAL_IM4P = Path.home() / 'Developer/plusra1n-research/ios17/kernelcache.release.ipad7b'
REHOST_DONOR = Path.home() / 'Developer/plusra1n-research/ios17/k16-ipad6f.raw'
THIN = bytes.fromhex('cffaedfe0c000001') + b'\0' * 24


def fat(thin: bytes, offset=0x1c) -> bytes:
    header = struct.pack('>II5I', 0xcafebabe, 1, 0x0100000c, 0, offset, len(thin), 14)
    return header + b'\0' * (offset - len(header)) + thin


def complzss(stream: bytes, raw: bytes, trailer=b'') -> bytes:
    header = struct.pack('>8sIIII', b'complzss', zlib.adler32(raw), len(raw), len(stream), 1)
    return header + b'\0' * (0x180 - len(header)) + stream + trailer


class LayoutTests(unittest.TestCase):
    def test_fat_slice_finds_the_single_arm64_slice(self):
        self.assertEqual(fat_slice(fat(THIN)), (0x1c, len(THIN)))
        self.assertEqual(fat_slice(THIN), (0, len(THIN)))
        with self.assertRaises(PortError):
            fat_slice(b'\x7fELF' + b'\0' * 28)

    def test_monitorless_complzss_has_no_trailer(self):
        raw = b'kernel'
        self.assertEqual(complzss_layout(complzss(b'S' * 10, raw))['size'], len(raw))
        # An A9 IPSW kernel carries the 0xC000 KPP monitor after the stream: refused for iOS 17.
        with self.assertRaisesRegex(PortError, 'trailer'):
            complzss_layout(complzss(b'S' * 10, raw, trailer=b'M' * 0xC000))

    def test_both_boards_pin_the_same_apple_kernel(self):
        a, b = (kernel_source(Project(ROOT, t))['kernelcache'] for t in ('n66ap-21H461', 'n66map-21H461'))
        self.assertEqual(a, b)
        self.assertEqual(a['member'], 'kernelcache.release.ipad7b')


@unittest.skipUnless(REAL_IM4P.is_file(), 'iOS 17 kernelcache not downloaded on this Mac')
class RealKernelBuildTests(unittest.TestCase):
    """Full build against Apple's iOS 17.7.11 kernel (seeded locally, no network), both formats."""

    def build(self, fmt, **options):
        from plusra1n.kernel_ios17 import build_ios17_kernel, payload_field
        from plusra1n.img4 import im4p_type
        options.setdefault('rehost', False)               # the re-host has its own test below and in test_kernel_rehost
        with tempfile.TemporaryDirectory() as temp:
            project = Project(ROOT, 'n66ap-21H461')
            project.work, project.output = Path(temp) / 'work', Path(temp) / 'output'
            inputs = project.work / 'kernel-inputs'
            inputs.mkdir(parents=True)
            shutil.copyfile(REAL_IM4P, inputs / 'kernelcache.release.ipad7b')
            record = build_ios17_kernel(project, fmt=fmt, **options)
            payload = Path(record['im4p']).read_bytes()
            self.assertEqual(im4p_type(payload), 'rkrn')
            self.assertEqual(hashlib.sha256(payload).hexdigest(), record['im4p_sha256'])
            self.assertEqual(project.stage('kernel')['monitor'], None)
            self.assertEqual(record['ctrr_sites'], 22)
            self.assertEqual(record['a10_cpu_sites'], 1053)
            return record, payload_field(payload)

    def test_lzss_is_the_a9_format_without_a_monitor(self):
        record, field = self.build('lzss')
        header = complzss_layout(field)                  # raises if any trailer (monitor) is present
        self.assertEqual(header['packed'], record['lzss_packed_size'])

    def test_plain_is_uncompressed(self):
        _, field = self.build('plain')
        self.assertEqual(field[:4], bytes.fromhex('cafebabe'))

    @unittest.skipUnless(REHOST_DONOR.is_file(), 'A9 16.7.16 donor kernel (k16-ipad6f.raw) absent')
    def test_rehost_runs_between_the_errata_and_the_markers(self):
        record, field = self.build('lzss', rehost=True, rehost_donor=REHOST_DONOR, fb_marker=True)
        self.assertEqual([(s['id'], s['enabled']) for s in record['rehost']['stages']],
                         [('R1', True), ('R2', True), ('R3a', True), ('R3b', True)])
        self.assertEqual(complzss_layout(field)['packed'], record['lzss_packed_size'])
        plain, _ = self.build('lzss', fb_marker=True)
        self.assertEqual(plain['fb_marker']['cave_va'], record['fb_marker']['cave_va'])   # same XNU caves
        self.assertEqual(plain['a9_errata'], record['a9_errata'])
        self.assertIsNone(plain['rehost'])


class A10CpuSiteTests(unittest.TestCase):
    def test_only_the_three_reviewed_rewrites_are_accepted(self):
        from plusra1n.kernel_a10cpu import check_site
        check_site({'kind': 'nop_pstate', 'va': '0x1'}, 0xd500419f, 0xd503201f)            # msr pan,#1 -> nop
        check_site({'kind': 'nop_write', 'va': '0x1'}, 0xd51ff00d, 0xd503201f)             # msr S3_7_C15_C0_0,x13
        check_site({'kind': 'read_zero', 'va': '0x1'}, 0xd538422d, 0xd280000d)             # mrs x13,PAN -> movz x13,#0
        for kind, expected, replacement in [('read_zero', 0xd538422d, 0xd2800008),       # wrong register
                                            ('nop_write', 0xd538422d, 0xd503201f),       # a read is not a write
                                            ('nop_pstate', 0xd503201f, 0xd503201f),      # not an msr pan
                                            ('rewrite', 0xd500419f, 0xd503201f)]:
            with self.assertRaises(PortError):
                check_site({'kind': kind, 'va': '0x1'}, expected, replacement)

    def test_profile_is_pinned_to_the_kernel_and_covers_pan(self):
        import json
        profile = json.loads((ROOT / 'profiles/targets/n66ap-21H461/a10-cpu.json').read_text())
        self.assertEqual(sum(1 for site in profile['sites'] if site['kind'] == 'nop_pstate'), 1010)
        self.assertEqual(len(profile['sites']), 1053)
        self.assertEqual([e['in'] for e in profile['excluded']], ['com.apple.driver.FairPlayIOKit'])
        self.assertFalse([s for s in profile['sites'] if s['reg'].startswith('S3_4_C15_C2_')])   # CTRR is separate


if __name__ == '__main__':
    unittest.main()


class TrailerTests(unittest.TestCase):
    def test_append_trailer_keeps_everything_but_the_payload_tail(self):
        from plusra1n.img4 import pack
        from plusra1n.kernel_ios17 import append_trailer, payload_field
        raw = b'kernel'
        field = complzss(b'S' * 10, raw)
        im4p = pack(0x30, pack(0x16, b'IM4P') + pack(0x16, b'rkrn') + pack(0x16, b'desc') + pack(4, field))
        out = append_trailer(im4p, b'\0' * 0xC000)
        self.assertEqual(payload_field(out), field + b'\0' * 0xC000)
        self.assertEqual(complzss_layout(payload_field(out), 0xC000)['trailer'], 0xC000)
        with self.assertRaisesRegex(PortError, 'trailer'):
            complzss_layout(payload_field(out))                 # default still demands no trailer
        with self.assertRaisesRegex(PortError, 'zero block'):
            complzss_layout(field + b'M' * 0xC000, 0xC000)      # a real monitor is not the zero block

    def test_monitor_trailer_must_be_the_pinned_bytes(self):
        field = complzss(b'S' * 10, b'kernel') + b'M' * 0xC000
        self.assertEqual(complzss_layout(field, 0xC000, b'M' * 0xC000)['trailer'], 0xC000)
        with self.assertRaisesRegex(PortError, 'pinned monitor'):
            complzss_layout(field, 0xC000, b'N' * 0xC000)
