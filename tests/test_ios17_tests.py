import unittest
from pathlib import Path

from plusra1n import ios17_tests as t
from plusra1n.core import PortError, Project

ROOT = Path(__file__).resolve().parents[1]


class FakePhone:
    def __init__(self, outputs):
        self.outputs = outputs

    def out(self, command, timeout=120):
        for key, value in self.outputs.items():
            if key in command:
                return value
        return ''


class Ios17TestsTests(unittest.TestCase):
    def test_pinned_cdhashes_are_the_test_programs(self):
        pinned = t.pinned_cdhashes(Project(ROOT, 'n66ap-20B82'))
        self.assertEqual(len(pinned), 20)
        self.assertTrue(all(name.startswith(('gpu-test:', 'display-test:')) for name in pinned.values()))
        self.assertTrue(all(len(cd) == 40 for cd in pinned))

    def test_summary_ok(self):
        self.assertTrue(t.summary_ok('PASS a\nSUMMARY swap: PASS (0 fail)\nEXIT=0\n'))
        self.assertFalse(t.summary_ok('FAIL blit: mismatch\nEXIT=0\n'))
        self.assertFalse(t.summary_ok('PASS a\nEXIT=1\n'))
        self.assertFalse(t.summary_ok('PASS a\n'))

    def test_gl_files_parses_ls_ln(self):
        listing = ('total 12288\ndrwxr-xr-x   3 0  0       96 Dec  2 22:06 .\n'
                   '-rw-------   1 0  0  6291456 Dec  2 22:06 ABCD-1234.gl\n')
        self.assertEqual(t.gl_files(FakePhone({'ls -ln': listing})), [(6291456, 'ABCD-1234.gl')])

    def test_swap_preflight_fails_closed(self):
        held = '+-o AppleMobileADBE0  <class AppleMobileADBE0, id 1>\n'
        self.assertEqual(t.display_preflight(FakePhone({'ioreg': held})), [])
        for extra, reason in [('<class AppleARMBacklight, id 2>', 'backlight'), ('<class ApplePinotLCD, id 3>', 'Pinot'),
                              ('"DisplayWidth" = 1080', 'soft power')]:
            bad = t.display_preflight(FakePhone({'ioreg': held + extra}))
            self.assertTrue(any(reason in item for item in bad), (extra, bad))
        self.assertTrue(t.display_preflight(FakePhone({'ioreg': ''})))

    def test_display_rejects_bad_arguments(self):
        project = Project(ROOT, 'n66ap-20B82')
        with self.assertRaises(PortError):
            t.display_test(project, mode='blink')
        with self.assertRaises(PortError):
            t.display_test(project, pattern='rm -rf')
        with self.assertRaises(PortError):
            t.gpu_test(project, mode='other')


if __name__ == '__main__':
    unittest.main()
