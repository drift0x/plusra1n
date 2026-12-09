"""iOS 17 ACM-NOWAIT: AppleSEPCredentialManager checks once for the SEP endpoint (e3 storage boot, SEP-less)."""
import json
import struct
import unittest
from pathlib import Path

from plusra1n.core import PortError
from plusra1n.kernel_acmnowait_17 import ACM, MOV_X1_FOREVER, MOV_X1_ZERO, apply_acmnowait_17, find_sites

ROOT = Path(__file__).resolve().parents[1]
PROFILE = json.loads((ROOT / 'profiles/targets/n66ap-21H461/acm-nowait-17.json').read_text())
REAL_KERNELS = [
    Path.home() / 'Developer/plusra1n-research/ios17/k17.raw',
    Path('/workspace/ios17-probe/kc17.raw'),
]
REAL_KERNEL = next((p for p in REAL_KERNELS if p.is_file()), REAL_KERNELS[0])
IDS = ['wait1_sepmanager', 'wait1_scrd', 'wait2_sepmanager', 'wait2_scrd']


class ProfileShapeTests(unittest.TestCase):
    def test_four_reviewed_sites(self):
        self.assertEqual(PROFILE['schema'], 1)
        self.assertEqual([s['id'] for s in PROFILE['sites']], IDS)
        for s in PROFILE['sites']:
            self.assertEqual(int(s['expected'], 16), 0x92800001, s['id'])      # mov x1, #-1
            self.assertEqual(int(s['replacement'], 16), 0xd2800001, s['id'])   # mov x1, #0
            self.assertEqual(list(s['guards']), ['4'], s['id'])
            self.assertEqual(int(s['guards']['4'], 16) & 0xfc000000, 0x94000000, s['id'])  # bl waitForMatchingService
        self.assertEqual(PROFILE['reference_kernel']['raw_sha256'],
                         '5c0822a78a10191b56edd468f100b331b0e86bcafa3fdcc5d974dadc427dbec9')

    def test_both_boards_share_the_same_pin(self):
        other = json.loads((ROOT / 'profiles/targets/n66map-21H461/acm-nowait-17.json').read_text())
        self.assertEqual(PROFILE, other)

    def test_e3_build_and_storage_boot_require_it(self):
        src = (ROOT / 'src/plusra1n/kernel_ios17.py').read_text()
        self.assertIn("if pcie == 'e3' and acm_nowait:", src)
        self.assertIn("'acm_nowait': acm_nowait_record", src)
        boot = (ROOT / 'src/plusra1n/boot17.py').read_text()
        self.assertIn("kstage.get('acm_nowait')", boot)
        self.assertIn("('plusra1n.kernel_acmnowait_17', 'acm_nowait',", boot)
        cli = (ROOT / 'src/plusra1n/cli.py').read_text()
        self.assertIn('--no-acm-nowait', cli)
        self.assertIn('acm_nowait=not args.no_acm_nowait', cli)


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


class ApplyTests(unittest.TestCase):
    def synthetic(self):
        buf, sites = bytearray(), []
        for i, s in enumerate(PROFILE['sites']):
            buf += struct.pack('<II', MOV_X1_FOREVER, int(s['guards']['4'], 16)) + b'\0' * 8
            sites.append({**s, 'va': hex(0x100000 + 16 * i)})
        return bytes(buf), {**PROFILE, 'sites': sites}

    def test_applies_all_four(self):
        buf, prof = self.synthetic()
        kc = FakeKC(buf)
        out, record = apply_acmnowait_17(buf, kc, prof)
        self.assertEqual([s['id'] for s in record['sites']], IDS)
        for i in range(4):
            self.assertEqual(struct.unpack_from('<II', out, 16 * i), (MOV_X1_ZERO, int(prof['sites'][i]['guards']['4'], 16)))
        self.assertEqual(sum(out[i:i + 4] != buf[i:i + 4] for i in range(0, len(buf), 4)), 4)

    def test_refuses_wrong_original_or_guard(self):
        buf, prof = self.synthetic()
        bad = bytearray(buf)
        struct.pack_into('<I', bad, 16, 0xd503201f)                 # NOP where wait1_scrd's mov x1,#-1 should be
        with self.assertRaisesRegex(PortError, 'wait1_scrd'):
            apply_acmnowait_17(bytes(bad), FakeKC(bytes(bad)), prof)
        bad = bytearray(buf)
        struct.pack_into('<I', bad, 32 + 4, 0x94000001)             # a different bl after wait2_sepmanager
        with self.assertRaisesRegex(PortError, 'wait2_sepmanager guard'):
            apply_acmnowait_17(bytes(bad), FakeKC(bytes(bad)), prof)

    def test_refuses_unreviewed_replacement_and_wrong_count(self):
        buf, prof = self.synthetic()
        bad = json.loads(json.dumps(prof))
        bad['sites'][0]['replacement'] = '0xd2a00001'                # a bounded timeout, not reviewed
        with self.assertRaisesRegex(PortError, 'only mov x1'):
            apply_acmnowait_17(buf, FakeKC(buf), bad)
        bad = json.loads(json.dumps(prof))
        bad['sites'] = bad['sites'][:3]
        with self.assertRaisesRegex(PortError, 'exactly four'):
            apply_acmnowait_17(buf, FakeKC(buf), bad)

    def test_refuses_a_site_outside_the_acm_kext(self):
        buf, prof = self.synthetic()
        bad = json.loads(json.dumps(prof))
        bad['sites'][3]['va'] = hex(0x100000 + len(buf))
        with self.assertRaisesRegex(PortError, 'outside'):
            apply_acmnowait_17(buf, FakeKC(buf), bad)


@unittest.skipUnless(REAL_KERNEL.is_file(), 'iOS 17.7.11 kernelcache (k17.raw / kc17.raw) not present')
class RealKernelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from plusra1n.kc import KC
        cls.kc = KC(REAL_KERNEL)
        cls.data = REAL_KERNEL.read_bytes()

    def test_finder_matches_the_pin(self):
        found = find_sites(self.kc)
        self.assertEqual([(s['id'], s['va'], s['guard']) for s in found],
                         [(s['id'], int(s['va'], 16), int(s['guards']['4'], 16)) for s in PROFILE['sites']])

    def test_lookups_name_the_sep_services(self):
        # Each site is preceded (24 bytes earlier) by the adrp/add of the service name it waits for.
        from plusra1n.kernel_acmnowait_17 import _adrp_add
        for s in PROFILE['sites']:
            va = int(s['va'], 16)
            adrp, add = struct.unpack('<II', self.kc.read(va - 24, 8))
            name = b'sep-endpoint,scrd\0' if s['id'].endswith('scrd') else b'AppleSEPManager\0'
            self.assertEqual(self.kc.read(_adrp_add(va - 24, adrp, add), len(name)), name, s['id'])

    def test_all_four_call_one_wait_stub_that_is_waitForMatchingService(self):
        # Stub -> GOT -> wrapper `mov x2,#0; b <body>`; body compares the timeout with -1 (`cmn x23, #1`) before the
        # forever sleep, so 0 is a bounded (immediate) wait. Read by hand 2026-12-09.
        targets = set()
        for s in PROFILE['sites']:
            va = int(s['va'], 16) + 4
            w = struct.unpack('<I', self.kc.read(va, 4))[0]
            off = w & 0x3ffffff
            targets.add(va + 4 * (off - (1 << 26) if off & (1 << 25) else off))
        self.assertEqual(targets, {0xfffffff0068fa978})
        got = struct.unpack('<Q', self.kc.read(0xfffffff006f6c138, 8))[0]
        self.assertEqual(got, 0xfffffff0077cc5b0)
        self.assertEqual(struct.unpack('<I', self.kc.read(0xfffffff0077c0b64, 4))[0], 0xb10006ff)  # cmn x23, #1

    def test_apply_rewrites_only_the_four_words(self):
        out, record = apply_acmnowait_17(self.data, self.kc, PROFILE)
        self.assertEqual([s['id'] for s in record['sites']], IDS)
        changed = [i for i in range(0, len(self.data), 4) if self.data[i:i + 4] != out[i:i + 4]]
        self.assertEqual(len(changed), 4)
        for s in PROFILE['sites']:
            self.assertEqual(struct.unpack_from('<I', out, self.kc.offset(int(s['va'], 16)))[0], MOV_X1_ZERO)
        with self.assertRaisesRegex(PortError, 'expected'):     # a patched kernel is refused, never patched twice
            from plusra1n.kc import KC
            import tempfile, os
            with tempfile.NamedTemporaryFile(delete=False) as f:
                f.write(out)
            try:
                apply_acmnowait_17(out, KC(f.name), PROFILE)
            finally:
                os.unlink(f.name)


if __name__ == '__main__':
    unittest.main()
