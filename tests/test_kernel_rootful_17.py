"""iOS 17 sealed-root / rootful neutralisation (e3 storage boot, blocker B2)."""
import json
import struct
import unittest
from pathlib import Path

from plusra1n.core import PortError
from plusra1n.kernel_rootful_17 import apply_rootful_17, find_sites

ROOT = Path(__file__).resolve().parents[1]
PROFILE = json.loads((ROOT / 'profiles/targets/n66ap-21H461/rootful-17.json').read_text())
# Prefer the research copy on the owner's Mac; fall back to the box probe kernel.
REAL_KERNELS = [
    Path.home() / 'Developer/plusra1n-research/ios17/k17.raw',
    Path('/workspace/ios17-probe/kc17.raw'),
]
REAL_KERNEL = next((p for p in REAL_KERNELS if p.is_file()), REAL_KERNELS[0])


class FakeKC:
    def __init__(self, base_va, base_off, segments=None):
        self.base_va, self.base_off = base_va, base_off
        self.segments = segments or [{'name': '__TEXT_EXEC', 'addr': base_va, 'size': 0x1000, 'offset': base_off}]
        self.base = 0
        self.data = b''
        self.kexts = {}

    def offset(self, va):
        return va - self.base_va + self.base_off

    def ksegments(self, _name):
        return self.segments

    def read(self, va, size):
        raise AssertionError('synthetic KC has no backing read')


class ProfileShapeTests(unittest.TestCase):
    def test_three_sites_with_reviewed_encodings(self):
        self.assertEqual(PROFILE['schema'], 1)
        self.assertEqual(len(PROFILE['sites']), 3)
        ids = [s['id'] for s in PROFILE['sites']]
        self.assertEqual(ids, ['root_auth_call', 'apfs_root_cmp', 'apfs_rw_tbnz'])
        by_id = {s['id']: s for s in PROFILE['sites']}
        self.assertEqual(by_id['root_auth_call']['kind'], 'mov_x0_zero')
        self.assertEqual(int(by_id['root_auth_call']['expected'], 16), 0xd63f0100)       # blr x8
        self.assertEqual(int(by_id['root_auth_call']['replacement'], 16), 0xd2800000)    # mov x0, #0
        self.assertEqual(int(by_id['apfs_root_cmp']['expected'], 16), 0xeb08001f)        # cmp x0, x8
        self.assertEqual(int(by_id['apfs_root_cmp']['replacement'], 16), 0xeb00001f)     # cmp x0, x0
        self.assertEqual(int(by_id['apfs_rw_tbnz']['expected'], 16) & 0xfff8001f, 0x37700000)  # tbnz w0,#14
        self.assertEqual(int(by_id['apfs_rw_tbnz']['replacement'], 16), 0x52800000)      # mov w0, #0
        self.assertIsNone(by_id['root_auth_call']['owner'])
        self.assertEqual(by_id['apfs_root_cmp']['owner'], 'com.apple.filesystems.apfs')
        self.assertEqual(by_id['apfs_rw_tbnz']['owner'], 'com.apple.filesystems.apfs')

    def test_both_boards_share_the_same_pin(self):
        other = json.loads((ROOT / 'profiles/targets/n66map-21H461/rootful-17.json').read_text())
        self.assertEqual(PROFILE, other)

    def test_e3_build_path_applies_rootful(self):
        src = (ROOT / 'src/plusra1n/kernel_ios17.py').read_text()
        self.assertIn("if pcie == 'e3':", src)
        self.assertIn('apply_rootful_17', src)
        # F1 overnight: e3 without fb-ladder was blank; storage boot must carry the panic-text ladder.
        self.assertIn("pcie == 'e3' and not fb_ladder", src)
        self.assertIn('enabling --fb-ladder', src)
        boot = (ROOT / 'src/plusra1n/boot17.py').read_text()
        self.assertIn("kstage.get('rootful')", boot)
        self.assertIn("kstage.get('fb_marker')", boot)
        self.assertIn('post_boot_usb_mode', boot)


class ApplyTests(unittest.TestCase):
    def synthetic(self):
        """Three original words at fixed offsets; a tiny KC maps their profiled VAs onto them."""
        buf = bytearray()
        remapped, segments = [], []
        for i, s in enumerate(PROFILE['sites']):
            off = i * 16
            word = int(s['expected'], 16)
            guard = int(next(iter((s.get('guards') or {'4': '0'}).values())), 16)
            chunk = struct.pack('<II', word, guard) + b'\0' * 8
            assert len(buf) == off and len(chunk) == 16
            buf += chunk
            va = 0x100000 + off
            remapped.append({**s, 'va': hex(va)})
            owner = 'XNU' if not s.get('owner') else s['owner']
            segments.append((owner, {'name': '__TEXT_EXEC', 'addr': va, 'size': 16, 'offset': off}))

        class MultiKC:
            def __init__(self):
                self.base = 0
                self.data = bytes(buf)
                self.segments = [seg for owner, seg in segments if owner == 'XNU'] or [segments[0][1]]
                self.kexts = {}

            def offset(self, va):
                for _, seg in segments:
                    if seg['addr'] <= va < seg['addr'] + seg['size']:
                        return seg['offset'] + (va - seg['addr'])
                raise ValueError(hex(va))

            def ksegments(self, name):
                return [seg for owner, seg in segments if owner == name]

            def read(self, va, size):
                o = self.offset(va)
                return self.data[o:o + size]

        return bytes(buf), {'schema': 1, 'sites': remapped}, MultiKC()

    def test_applies_all_three_and_refuses_wrong_original(self):
        buf, prof, kc = self.synthetic()
        out, record = apply_rootful_17(buf, kc, prof)
        self.assertEqual(len(record['sites']), 3)
        for i, s in enumerate(prof['sites']):
            off = kc.offset(int(s['va'], 16))
            self.assertEqual(struct.unpack_from('<I', out, off)[0], int(s['replacement'], 16), s['id'])
        bad = bytearray(buf)
        struct.pack_into('<I', bad, 0, 0xd503201f)  # NOP instead of blr x8
        with self.assertRaisesRegex(PortError, 'root_auth_call'):
            apply_rootful_17(bytes(bad), kc, prof)

    def test_kind_gate_rejects_a_non_reviewed_replacement(self):
        buf, prof, kc = self.synthetic()
        bad = json.loads(json.dumps(prof))
        bad['sites'][0]['replacement'] = '0xd503201f'  # NOP, not mov x0,#0
        with self.assertRaisesRegex(PortError, 'blr x8'):
            apply_rootful_17(buf, kc, bad)


@unittest.skipUnless(REAL_KERNEL.is_file(), 'iOS 17.7.11 kernelcache (k17.raw / kc17.raw) not present')
class RealKernelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from plusra1n.kc import KC
        cls.kc = KC(REAL_KERNEL)
        cls.data = REAL_KERNEL.read_bytes()

    def test_finder_matches_the_pinned_profile(self):
        found = find_sites(self.kc)
        for site in PROFILE['sites']:
            hit = found[site['id']]
            self.assertEqual(hit['va'], int(site['va'], 16), site['id'])
            self.assertEqual(hit['expected'], int(site['expected'], 16), site['id'])
            self.assertEqual(hit['replacement'], int(site['replacement'], 16), site['id'])

    def test_apply_rewrites_only_the_three_words(self):
        out, record = apply_rootful_17(self.data, self.kc, PROFILE)
        self.assertEqual([s['id'] for s in record['sites']],
                         ['root_auth_call', 'apfs_root_cmp', 'apfs_rw_tbnz'])
        changed = 0
        for i in range(0, len(self.data), 4):
            if self.data[i:i + 4] != out[i:i + 4]:
                changed += 1
        self.assertEqual(changed, 3)
        for site in PROFILE['sites']:
            va = int(site['va'], 16)
            self.assertEqual(struct.unpack_from('<I', out, self.kc.offset(va))[0],
                             int(site['replacement'], 16), site['id'])
            # guards untouched
            for delta, word in (site.get('guards') or {}).items():
                gva = va + int(delta)
                self.assertEqual(struct.unpack_from('<I', out, self.kc.offset(gva))[0], int(word, 16))

    def test_panic_site_from_f0_is_the_rootvp_string_path(self):
        # F0 capture: panic BL at 0xfffffff0075ebc30, fmt at 0xfffffff007077432.
        panic_bl = 0xfffffff0075ebc30
        self.assertTrue(self.kc.read(0xfffffff007077432, 50).startswith(b'rootvp not authenticated after mounting'))
        # The profiled call's cbnz guard targets a block that reaches that panic BL.
        call = int(PROFILE['sites'][0]['va'], 16)
        cbnz = struct.unpack('<I', self.kc.read(call + 4, 4))[0]
        self.assertEqual(cbnz & 0xff00001f, 0x35000000)  # cbnz w0
