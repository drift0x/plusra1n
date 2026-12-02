import json
import unittest
from pathlib import Path

from plusra1n.core import Project
from plusra1n.rootfs_patches import launchd_job
from plusra1n.rootfs_source import recipes

ROOT = Path(__file__).resolve().parents[1]
DEXT = 'System/Library/DriverExtensions/com.apple.DriverKit-AppleBCMWLAN.dext'


class N66RootfsTests(unittest.TestCase):
    def test_engine_accepts_both_board_recipes(self):
        for target, board, count, expect_dext_delta in [
            ('n66ap-20B82', 'N66', 633, True),
            ('n66map-20B82', 'N66m', 633, True),
            ('n66ap-20H392', 'N66', 627, False),
            ('n66map-20H392', 'N66m', 627, False),
        ]:
            rows = recipes(Project(ROOT, target))
            paths = {r['path'] for r in rows}
            self.assertEqual(len(rows), count)
            self.assertFalse([p for p in paths if '/D10' in p or 'D10.' in p or 'kristoff' in p])
            self.assertIn(f'{DEXT}/PlatformConfig/iOS/pinotnoir-PlatformConfig.plist', paths)
            self.assertIn(f'{DEXT}/Firmware/C-4350__s-C2/pinotnoir.trx', paths)
            self.assertIn(f'System/Library/LaunchDaemons/com.apple.jetsamproperties.{board}.plist', paths)
            self.assertIn(f'System/Library/PrivateFrameworks/CMCapture.framework/{board}/CameraSetup.plist', paths)
            self.assertIn(f'{DEXT}/Firmware/C-4350__s-C5/pinotnoir.trx', paths)
            camera = next(r for r in rows if r['path'].endswith(f'{board}/AVCaptureSession.plist'))
            self.assertEqual(camera['method'], 'delta')
            # 20B82 seals C2+C5 firmware into the dext binary; 20H392 ports firmware copies first.
            dext = {r['path']: r for r in rows if r['path'] in (f'{DEXT}/com.apple.DriverKit-AppleBCMWLAN',
                                                                f'{DEXT}/_CodeSignature/CodeResources')}
            if expect_dext_delta:
                self.assertEqual(len(dext), 2)
                self.assertTrue(all(r['method'] == 'delta' for r in dext.values()))
            else:
                self.assertEqual(len(dext), 0)
                for name in ('dyld_shared_cache_arm64.09', 'dyld_shared_cache_arm64.11',
                             'dyld_shared_cache_arm64.27.dylddata'):
                    self.assertTrue(any(r['path'].endswith(name) and r['method'] == 'delta' for r in rows))

    def test_20h392_cl1_locationd_delta(self):
        """CL1: locationd's platform-capability getter masks bit 3 (GPS hardware), so no QMI-PDS GPS client
        is created on a phone whose baseband is absent. Two code edits plus their two CodeDirectory page hashes;
        the original ad-hoc signature (identifier, entitlements, requirements) is otherwise untouched."""
        import base64, bz2, struct
        row = next(r for r in recipes(Project(ROOT, 'n66ap-20H392')) if r['path'] == 'usr/libexec/locationd')
        self.assertEqual((row['method'], row['origin'], row['size'], row['source_size']),
                         ('delta', 'ipad_target-root', 30931872, 30931872))
        data = json.loads(bz2.decompress((ROOT / row['delta']).read_bytes()))
        writes = {o: base64.b64decode(v) for o, v in data['writes']}
        self.assertEqual(sorted(writes), [0x3900, 0x3af6c0, 0x1d391e0, 0x1d40760])
        # stub in the __TEXT header pad: ldr w0,[x8,#0x218]; and w0,w0,#0xfffffff7; ret
        self.assertEqual(struct.unpack('<3I', writes[0x3900]), (0xb9421900, 0x121c7800, 0xd65f03c0))
        # getter's cached-value load becomes bl stub (0x1003af6c0 -> 0x100003900)
        self.assertEqual(struct.unpack('<I', writes[0x3af6c0])[0], 0x94000000 | (((0x3900 - 0x3af6c0) >> 2) & 0x3ffffff))
        self.assertTrue(all(len(writes[o]) == 32 for o in (0x1d391e0, 0x1d40760)))

    def test_iphone7_recipe_untouched(self):
        self.assertEqual(len(recipes(Project(ROOT))), 667)

    def test_jetsam_is_not_a_launchd_job(self):
        self.assertTrue(launchd_job('System/Library/LaunchDaemons/com.apple.locationd.plist'))
        self.assertFalse(launchd_job('System/Library/LaunchDaemons/com.apple.jetsamproperties.N66.plist'))

    def test_patches_stay_in_the_target_workspace(self):
        source = (ROOT / 'src/plusra1n/rootfs_patches.py').read_text()
        self.assertNotIn('project.root / PATCHES', source)
        self.assertIn("def patches_folder", source)
        self.assertIn("project.work / 'install-patches'", source)


if __name__ == '__main__':
    unittest.main()
