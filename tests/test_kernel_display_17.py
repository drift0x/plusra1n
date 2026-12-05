import tempfile
import unittest
from pathlib import Path

from plusra1n.core import PortError

ROOT = Path(__file__).resolve().parents[1]
RESEARCH = Path.home() / 'Developer/plusra1n-research/ios17'
KC_GPU = RESEARCH / '2026-12-05-display/route2/k32ff35b2.raw'     # the booted GPU kernel (with shims), decoded


class HoldTests(unittest.TestCase):
    def test_d0_holds_only_the_backlight_driver(self):
        from plusra1n.kernel_display_17 import HOLDS, VARIANTS
        self.assertEqual(VARIANTS['d0'], ('D0',))
        bundle, personality, key, old, new = HOLDS['D0']
        self.assertEqual((bundle, personality, key, old), ('com.apple.driver.AppleARMPlatform', 'AppleARMBacklight',
                                                          'IONameMatch', 'backlight'))
        self.assertEqual(len(old), len(new))

    def test_display_needs_the_gpu_kernel_with_shims(self):
        src = (ROOT / 'src/plusra1n/kernel_ios17.py').read_text()
        self.assertIn("require(display is None or (gpu and gpu_shims)", src)


@unittest.skipUnless(KC_GPU.is_file(), 'GPU chain kernel not present on this Mac')
class BuildTests(unittest.TestCase):
    def test_d0_changes_nine_bytes_of_the_prelink_xml(self):
        from plusra1n.core import Project
        from plusra1n.kernel_display_17 import apply_display_17
        data = KC_GPU.read_bytes()
        with tempfile.TemporaryDirectory() as t:
            out, rec = apply_display_17(Project(ROOT, 'n66ap-21H461'), data, Path(t), 'd0')
        self.assertEqual(rec, {'variant': 'd0', 'holds': ['D0']})
        diff = [i for i in range(len(data)) if data[i] != out[i]] if len(out) == len(data) else None
        self.assertIsNotNone(diff)
        self.assertEqual(len(diff), sum(a != b for a, b in zip('backlight', 'bklt-hold')))
        self.assertEqual(out[diff[0] - 1:diff[0] + 8], b'bklt-hold')
        self.assertNotIn(b'<key>IONameMatch</key><string>backlight</string>', out)

    def test_d0_refuses_a_kernel_already_held(self):
        from plusra1n.core import Project
        from plusra1n.kernel_display_17 import apply_display_17
        with tempfile.TemporaryDirectory() as t:
            out, _ = apply_display_17(Project(ROOT, 'n66ap-21H461'), KC_GPU.read_bytes(), Path(t), 'd0')
            with self.assertRaises(PortError):
                apply_display_17(Project(ROOT, 'n66ap-21H461'), out, Path(t), 'd0')


if __name__ == '__main__':
    unittest.main()
