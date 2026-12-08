import hashlib
import json
import tempfile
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

    def sh(self, command, timeout=120):
        for key, value in self.outputs.items():
            if key in command:
                return (0, value)
        return (0, '')


class FakeProject:
    """Just the two surfaces kernel_patch_stamp touches: read_state() and an output/ tree."""
    def __init__(self, work: Path, state: dict | None):
        self.work = work
        self.output = work / 'output'
        (self.output / 'kernel').mkdir(parents=True, exist_ok=True)
        self._state = state

    def read_state(self):
        return self._state if self._state is not None else {'schema': 1, 'stages': {}}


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


class KernelPatchStampTests(unittest.TestCase):
    def _project(self, state, im4p_bytes=None):
        tmp = Path(tempfile.mkdtemp())
        project = FakeProject(tmp, state)
        if im4p_bytes is not None:
            (project.output / 'kernel' / 'kernelcache.im4p').write_bytes(im4p_bytes)
        return project

    def test_no_record_is_called_out(self):
        lines = t.kernel_patch_stamp(self._project({'schema': 1, 'stages': {}}))
        self.assertTrue(any('NO record' in ln for ln in lines))

    def test_match_confirms_patch_is_live(self):
        payload = b'kernelcache-bytes'
        digest = hashlib.sha256(payload).hexdigest()
        state = {'stages': {'kernel': {'format': 'lzss', 'trailer': 'monitor16', 'im4p_sha256': digest,
                                       'rootful': {'sites': [1, 2, 3]}, 'lockstate': {'sites': [1, 2]},
                                       'pcie': {'mode': 'e3'}}}}
        lines = t.kernel_patch_stamp(self._project(state, payload))
        joined = '\n'.join(lines)
        self.assertIn('rootful 3 sites', joined)
        self.assertIn('sep-unlock 2 sites', joined)
        self.assertIn('pcie', joined)
        self.assertTrue(any('matches the recorded build' in ln and 'live' in ln for ln in lines))

    def test_mismatch_warns_of_stale_kernel(self):
        state = {'stages': {'kernel': {'format': 'lzss', 'trailer': 'monitor16',
                                       'im4p_sha256': hashlib.sha256(b'the-build').hexdigest(),
                                       'lockstate': {'sites': [1, 2]}}}}
        lines = t.kernel_patch_stamp(self._project(state, b'a-different-kernel'))
        self.assertTrue(any('WARNING' in ln and 'does NOT match' in ln for ln in lines))

    def test_sep_unlock_off_is_reported(self):
        state = {'stages': {'kernel': {'format': 'lzss', 'trailer': 'monitor16',
                                       'im4p_sha256': hashlib.sha256(b'x').hexdigest()}}}
        lines = t.kernel_patch_stamp(self._project(state, b'x'))
        self.assertTrue(any('sep-unlock OFF' in ln for ln in lines))


class SystemContainerForensicsTests(unittest.TestCase):
    def test_absent_system_container_is_flagged(self):
        phone = FakePhone({'ls -laR /private/var/mobile/Containers/Data': 'total 0\ndrwxr-xr-x Staging\n',
                           'ls -laR /private/var/containers/Data': 'total 0\n',
                           'grep': 'containermanagerd: refused System container (device locked)\n'})
        report, saved = t.system_container_forensics(phone)
        self.assertTrue(any('ABSENT' in ln for ln in report))
        self.assertIn('container-logs', saved)

    def test_present_system_container_is_recognised(self):
        tree = 'total 0\n\n/private/var/mobile/Containers/Data/System:\ntotal 0\ndrwxr-xr-x uuid-dir\n'
        phone = FakePhone({'ls -laR /private/var/mobile/Containers/Data': tree,
                           'ls -laR /private/var/containers/Data': 'total 0\n', 'grep': ''})
        report, _ = t.system_container_forensics(phone)
        self.assertTrue(any('present in the tree' in ln for ln in report))


if __name__ == '__main__':
    unittest.main()
