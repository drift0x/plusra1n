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
    """The stamp bridges two projects: the booting target (20B82) reads the kernel record from the kernel target
    (21H461) and compares to the storage-boot receipt that the 20B82 side published. These tests stub the two
    projects and their state/receipt files, without touching core.Project."""

    def _env(self, kernel_rec, receipt_raw_sha=None):
        root = Path(tempfile.mkdtemp())
        # The target that runs ios17-test system (the 20B82 side).
        boot_project = FakeProject(root / 'boot', state={'schema': 1, 'stages': {}})
        # The target the kernel is recorded under (the 21H461 side).
        kernel_project = FakeProject(root / 'kernel',
                                     state={'schema': 1, 'stages': ({'kernel': kernel_rec} if kernel_rec else {})})
        kernel_project.target = 'n66ap-21H461'
        boot_project.target = 'n66ap-20B82'
        # The storage-boot receipt lives on the boot side (STORAGE_OUTPUT = 'ios17-storage').
        if receipt_raw_sha is not None:
            folder = boot_project.output / 'ios17-storage'
            folder.mkdir(parents=True, exist_ok=True)
            (folder / 'receipt.json').write_text(json.dumps({'kernel_raw_sha256': receipt_raw_sha}))
        # Patch kernel_project() for this call.
        import plusra1n.boot17 as boot17
        self._orig_kernel_project = boot17.kernel_project
        boot17.kernel_project = lambda p, _kp=kernel_project: _kp
        self.addCleanup(lambda: setattr(boot17, 'kernel_project', self._orig_kernel_project))
        return boot_project

    def test_no_record_is_called_out(self):
        lines = t.kernel_patch_stamp(self._env(None))
        self.assertTrue(any('NO record' in ln for ln in lines), lines)

    def test_match_confirms_patches_are_live(self):
        raw = hashlib.sha256(b'the-booted-kernel').hexdigest()
        rec = {'format': 'lzss', 'trailer': 'monitor16', 'raw_sha256': raw,
               'rootful': {'sites': [1, 2, 3]}, 'lockstate': {'sites': [1, 2]}, 'pcie': {'variant': 'e3'}}
        lines = t.kernel_patch_stamp(self._env(rec, receipt_raw_sha=raw))
        joined = '\n'.join(lines)
        self.assertIn('rootful 3 sites', joined)
        self.assertIn('sep-unlock 2 sites', joined)
        self.assertIn('pcie', joined)
        self.assertTrue(any('Booted kernel matches this build' in ln for ln in lines), lines)

    def test_stale_bundle_warns_old_kernel_booted(self):
        rec = {'format': 'lzss', 'trailer': 'monitor16',
               'raw_sha256': hashlib.sha256(b'new').hexdigest(),
               'lockstate': {'sites': [1, 2]}}
        lines = t.kernel_patch_stamp(self._env(rec, receipt_raw_sha=hashlib.sha256(b'old').hexdigest()))
        joined = '\n'.join(lines)
        self.assertIn('WARNING', joined)
        self.assertIn('OLD kernel', joined)

    def test_sep_unlock_off_is_reported(self):
        rec = {'format': 'lzss', 'trailer': 'monitor16', 'raw_sha256': hashlib.sha256(b'x').hexdigest()}
        lines = t.kernel_patch_stamp(self._env(rec, receipt_raw_sha=hashlib.sha256(b'x').hexdigest()))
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


class PersonaForensicsTests(unittest.TestCase):
    def test_missing_personal_persona_is_flagged(self):
        # Kernel allocated System (99) and a couple of service personas, but no personal persona (100).
        logs = ('usermanagerd: Allocated kernel persona with ID: 99\n'
                'usermanagerd: Allocated kernel persona with ID: 199\n'
                'usermanagerd: Loaded persona manifest version: 1, generation: 3, 3 user(s)\n'
                'installd <Error>: no personal persona, resolvePersona failed\n')
        phone = FakePhone({'ls -l /private/var/keybags/persona.kb': '-rw------- 1 root wheel 727 persona.kb',
                           'grep': logs})
        report, saved = t.persona_forensics(phone)
        joined = '\n'.join(report)
        self.assertIn('99', joined)
        self.assertTrue(any('id 100 is ABSENT' in ln for ln in report), report)
        self.assertIn('persona-logs', saved)
        self.assertTrue(any('errors downstream: 1' in ln for ln in report), report)

    def test_present_personal_persona_is_recognised(self):
        logs = ('usermanagerd: Allocated kernel persona with ID: 99\n'
                'usermanagerd: Allocated kernel persona with ID: 100\n')
        phone = FakePhone({'ls -l /private/var/keybags/persona.kb': '-rw------- 1 root wheel 1200 persona.kb',
                           'grep': logs})
        report, _ = t.persona_forensics(phone)
        self.assertTrue(any('id 100 IS present' in ln for ln in report), report)


class CprotectFailureProbeTests(unittest.TestCase):
    def test_sep_ioreturn_is_pinned_as_the_blocker(self):
        grep = ('containermanagerd: creating System container\n'
                'AppleKeyStore: SEP is not booted, returning 0xe00002d8\n'
                'containermanagerd <Error>: MKBGetDeviceLockState = 0xe00002d8, leaving skeleton\n')
        phone = FakePhone({'grep': grep,
                           'find': '/private/var/mobile/Containers/Data/System/UUID-1\n',
                           'ls -ldO': 'd--------- 1 nobody nobody 0 Dec 8 09:00 UUID-1\n',
                           'metadata.plist': 'ProtectionClass\nNSFileProtectionComplete\nPersonaIdentifier 100\n',
                           'command -v log': 'no'})
        report, saved = t.cprotect_failure_probe(phone)
        joined = '\n'.join(report)
        self.assertTrue(any('0xe00002d8 seen in a log: YES' in ln for ln in report), joined)
        self.assertTrue(any('Half-made containers' in ln and 'found' in ln for ln in report), joined)
        self.assertTrue(any('nobody' in ln for ln in report), joined)
        self.assertIn('cprotect-error-log', saved)

    def test_posix_errno_path_does_not_claim_sep(self):
        grep = ('containermanagerd: set protection class\n'
                'cp_vnode_setclass: returning errno 45 (ENOTSUP) on tmpfs path\n')
        phone = FakePhone({'grep': grep, 'find': '', 'command -v log': 'no'})
        report, _ = t.cprotect_failure_probe(phone)
        self.assertTrue(any('0xe00002d8 seen in a log: no' in ln for ln in report), report)
        self.assertTrue(any('Half-made containers' in ln and 'none' in ln for ln in report), report)

    def test_no_personas_logged(self):
        phone = FakePhone({'ls -l': '(no answer)', 'grep': ''})
        report, _ = t.persona_forensics(phone)
        self.assertTrue(any('NONE found' in ln for ln in report), report)


if __name__ == '__main__':
    unittest.main()
