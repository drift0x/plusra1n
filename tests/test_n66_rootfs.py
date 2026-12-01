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
        for target, board in [('n66ap-20B82', 'N66'), ('n66map-20B82', 'N66m')]:
            rows = recipes(Project(ROOT, target))
            paths = {r['path'] for r in rows}
            self.assertEqual(len(rows), 633)
            self.assertFalse([p for p in paths if '/D10' in p or 'D10.' in p or 'kristoff' in p])
            self.assertIn(f'{DEXT}/PlatformConfig/iOS/pinotnoir-PlatformConfig.plist', paths)
            self.assertIn(f'{DEXT}/Firmware/C-4350__s-C2/pinotnoir.trx', paths)
            self.assertIn(f'System/Library/LaunchDaemons/com.apple.jetsamproperties.{board}.plist', paths)
            self.assertIn(f'System/Library/PrivateFrameworks/CMCapture.framework/{board}/CameraSetup.plist', paths)
            # The dext is rebuilt for N66 (C2+C5 firmware sealed, C5 allowlisted), not the kristoff one.
            dext = {r['path']: r for r in rows if r['path'] in (f'{DEXT}/com.apple.DriverKit-AppleBCMWLAN',
                                                                f'{DEXT}/_CodeSignature/CodeResources')}
            self.assertEqual(len(dext), 2)
            self.assertTrue(all(r['method'] == 'delta' for r in dext.values()))
            self.assertIn(f'{DEXT}/Firmware/C-4350__s-C5/pinotnoir.trx', paths)
            camera = next(r for r in rows if r['path'].endswith(f'{board}/AVCaptureSession.plist'))
            self.assertEqual(camera['method'], 'delta')

    def test_iphone7_recipe_untouched(self):
        self.assertEqual(len(recipes(Project(ROOT))), 667)

    def test_jetsam_is_not_a_launchd_job(self):
        self.assertTrue(launchd_job('System/Library/LaunchDaemons/com.apple.locationd.plist'))
        self.assertFalse(launchd_job('System/Library/LaunchDaemons/com.apple.jetsamproperties.N66.plist'))

    def test_patches_stay_in_the_target_workspace(self):
        source = (ROOT / 'src/plusra1n/rootfs_patches.py').read_text()
        self.assertNotIn('project.root / PATCHES', source)
        self.assertEqual(source.count("project.work / 'install-patches'"), 3)


if __name__ == '__main__':
    unittest.main()
