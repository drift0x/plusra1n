"""The iOS 17 Secure Enclave test system: the handshake-only run (sep-handshake), the RAM-device gate of the full run
(sep-run), SSH-loss and live stop-at-once handling, the read-only capture mounts and the kernel-log classifier. Everything runs against a fake phone:
no SSH, no device."""

import contextlib
import hashlib
import json
import re
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from plusra1n import cli
from plusra1n import ios17_tests as t
from plusra1n.core import PortError

E1_RAW = t.E1_LINK_RAW + '0' * 52
SEP_BYTES = b'fake sepOS img4 for tests'
BOOTARGS = 'rd=md0 debug=0x2014e cs_enforcement_disable=1 panic-wait-forever=1 -v cpus=1 wfi=0       wdt=-1\n'
NO_STORAGE = ('NVME_END\nls: /dev/disk*: No such file or directory\nroot_device on / (hfs, local, read-only)\n'
              'devfs on /dev (devfs, local, nosuid, nobrowse)\n')
IORESOURCES = ('EFF_END\n+-o IOResources  <class IOResources>\n    "IOKit" = "IOService"\n'
               '    "IOResourceMatched" = ("IOKit","SEP","IONVRAM")\n')
GO_LOG = ('[1.0] AppleSEPManager: SEP accepted Tz0\n[1.1] AppleSEPManager: SEP booting\n-----\n'
          '[1.1] AppleSEPManager: SEP booting\n[1.4] SEP accepted IMG4\n[1.5] AppleSEPManager starting trace boot timer\n'
          '[1.6] _notifyOSActiveGated(): SEP/OS is alive\n'
          '[1.7] AppleSEPARTStorage::handle_first_connected(): Sending MANIFEST with timeout\n-----\n')


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class FakeProcess:
    def __init__(self):
        self.stopped = False

    def poll(self):
        return 0 if self.stopped else None

    def terminate(self):
        self.stopped = True

    kill = terminate

    def wait(self, timeout=None):
        return 0


class FakePhone:
    """Records every command (out/sh/push/stream/remote_sha256 in order); answers by the first matching substring."""

    def __init__(self, answers, stream_text=GO_LOG, sha_override=None):
        self.answers, self.stream_text, self.sha_override = answers, stream_text, sha_override
        self.commands, self.pushed, self.pulled = [], {}, []

    def _answer(self, command):
        for key, value in self.answers:
            if key in command:
                return value(command) if callable(value) else value
        return (0, '')

    def sh(self, command, timeout=120):
        self.commands.append(command)
        answer = self._answer(command)
        return answer if isinstance(answer, tuple) else (0, answer)

    def out(self, command, timeout=120):
        return self.sh(command, timeout)[1]

    def push(self, local, remote_command, timeout=900):
        self.commands.append(remote_command)
        self.pushed[remote_command.split('>')[-1].strip()] = Path(local).read_bytes()

    def pull(self, remote_path, local, timeout=300):
        self.commands.append('cat ' + remote_path)
        self.pulled.append(remote_path)
        Path(local).write_bytes(b'gl after')

    def remote_sha256(self, remote_path):
        self.commands.append('cat ' + remote_path)
        if self.sha_override is not None:
            return self.sha_override
        return sha(self.pushed.get(remote_path, b''))

    def stream(self, command, local):
        self.commands.append(command)
        self.stream_path = Path(local)
        Path(local).write_text(self.stream_text)
        return FakeProcess()

    darwin_major = t.Phone.darwin_major
    tmpfs = t.Phone.tmpfs


def handshake_answers(**changes):
    answers = {
        'uname -r': '23.6.0\n',
        'kern.bootargs': BOOTARGS,
        'AppleEmbeddedNVMeController -w0 | head -3; echo NVME_END': NO_STORAGE,
        'AppleEffaceableStorage': IORESOURCES,
        'grep -E "sep-booted|class"': '+-o AppleSEPManager  <class AppleSEPManager>\n    "sep-booted" = No\n',
        'grep sep-booted': '"sep-booted" = No\n',
        'grep -c "o xART"': '1\n',
        'iop-sep-nub': 'NSP=1\n',
        'mount_tmpfs': 'TMPFS\n',
        'cp /usr/local': '',
        '/mnt1/plusra1n-dmesg | tail -3': '[0.9] kernel line\n',
        'seputil --load': (0, 'LOAD_RC=0\nLOAD_RETURNED\n'),
        '/mnt1/plusra1n-dmesg': '[0.9] snapshot\n',
    }
    answers.update(changes)
    return list(answers.items())


class FakeProject:
    def __init__(self, root: Path, target='n66ap-20B82'):
        self.root, self.target = root, target
        self.work = root / 'work/targets' / target
        self.output = root / 'output/targets' / target
        self.work.mkdir(parents=True, exist_ok=True)

    def read_state(self):
        path = self.work / 'state.json'
        return json.loads(path.read_text()) if path.is_file() else {'schema': 1, 'stages': {}}

    def run(self, *args, **kwargs):
        raise AssertionError('no Mac commands in these tests')


def make_project(root: Path, raw=E1_RAW, boot_at='2026-12-10T12:00:00+00:00', built_at='2026-12-10T11:00:00+00:00',
                 kernel_from='n66ap-21H461', recorded_sep=None, stock=SEP_BYTES, dt=('NOSEP-1_hide_sep_from_mobilegestalt',)):
    project = FakeProject(root)
    other = root / 'work/targets/n66ap-20H392'
    (other / 'devices/0xTEST/stock').mkdir(parents=True)
    (other / 'devices/0xTEST/stock/sep-firmware.img4').write_bytes(stock)
    (other / 'state.json').write_text(json.dumps({'stages': {'capture': {'sep_hashes': {
        'sha256': recorded_sep or sha(SEP_BYTES)}}}}))
    bundle = project.output / 'ios16-sshrd-kernel-n66ap-21H461'
    bundle.mkdir(parents=True)
    (bundle / 'kernelcache.img4').write_bytes(b'kernelcache')
    (bundle / 'receipt.json').write_text(json.dumps({
        'kernel_raw_sha256': raw, 'userland': '17', 'devicetree_patches': list(dt),
        'boot_args': 'rd=md0 debug=0x2014e cs_enforcement_disable=1 panic-wait-forever=1 -v keepsyms=1 panic=0 wdt=-1',
        'images': {'kernelcache.img4': {'sha256': sha(b'kernelcache')}}}))
    (project.work / 'state.json').write_text(json.dumps({'stages': {
        'boot-ios16-sshrd': {'at': boot_at, 'kernel_from': kernel_from},
        'build-ios16-sshrd-kernel-n66ap-21H461': {'at': built_at}}}))
    return project


class Harness:
    """Patches connect/Phone/confirm_action/sleep around one engine call."""

    def __init__(self, phone):
        self.phone = phone
        self.confirm = mock.Mock()
        self.built = 0
        self.forwards = []

    def connect(self, project, port, **kwargs):
        self.forwards.append(kwargs)
        return contextlib.nullcontext()

    def make_phone(self, project, port):
        self.built += 1
        return self.phone

    @contextlib.contextmanager
    def active(self):
        with mock.patch.object(t, 'connect', self.connect), \
             mock.patch.object(t, 'Phone', side_effect=self.make_phone), \
             mock.patch.object(t, 'confirm_action', self.confirm), \
             mock.patch.object(t.time, 'sleep', lambda s: None), \
             mock.patch.object(t, 'say', lambda *a, **k: None):
            yield


class HandshakeRunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def run_handshake(self, phone, project=None, **kwargs):
        project = project or make_project(self.root)
        harness = Harness(phone)
        with harness.active():
            summary = t.sep_handshake(project, watch_seconds=kwargs.pop('watch_seconds', 15), **kwargs)
        return project, harness, summary

    def folder(self, project):
        return sorted((project.work / 'ios17-tests/sep').glob('handshake-*'))[-1]

    def test_sequence_loads_only_and_never_writes(self):
        phone = FakePhone(handshake_answers())
        project, harness, summary = self.run_handshake(phone)
        sent = phone.commands
        loads = [i for i, c in enumerate(sent) if 'seputil' in c]
        self.assertEqual(len(loads), 1)
        self.assertIn('/usr/libexec/seputil --load /mnt9/sep.img4', sent[loads[0]])
        stream = next(i for i, c in enumerate(sent) if 'plusra1n-dmesg | tail -300' in c)
        self.assertLess(stream, loads[0], 'the live kernel log must start before the load')
        stop_file = re.search(r'\[ ! -e (/mnt1/dmesg\.stop\.\S+) \]', sent[stream]).group(1)
        self.assertIn(f': > {stop_file}', sent, 'the phone-side log loop must be told to end')
        self.assertEqual(harness.forwards, [{'clear_leftover': False}])
        self.assertEqual(summary['load_rc'], 0)
        for command in sent:
            self.assertIsNone(t.handshake_refusal(command), command)
            self.assertNotIn('gigalocker', command.lower())
            self.assertNotRegex(command, r'\bnvram\b|mount_apfs|\bhdik\b|mount\s+-o|/dev/disk0s|\bdd\b|ioreg -l')
        self.assertEqual(phone.pushed, {'/mnt9/sep.img4': SEP_BYTES})
        harness.confirm.assert_called_once()
        self.assertEqual(harness.confirm.call_args[0][1], 'LOAD SEP')
        self.assertEqual(summary['verdict'], 'go')
        self.assertTrue(summary['alive'])
        self.assertTrue(summary['manifest'])
        self.assertEqual(summary['sepos_origin'], 'stock')
        self.assertTrue(summary['load_attempted'])
        folder = self.folder(project)
        saved = json.loads((folder / 'summary.json').read_text())
        self.assertEqual(saved['verdict'], 'go')
        stream_lines = (folder / 'dmesg-stream.txt').read_text().splitlines()
        self.assertNotIn('-----', stream_lines)
        self.assertEqual(len(stream_lines), len(set(stream_lines)))
        self.assertNotIn('IOPlatformUUID', ''.join(p.read_text() for p in folder.glob('*.txt')))

    def assert_stopped_before_load(self, phone, harness):
        self.assertFalse(any('seputil' in c for c in phone.commands), phone.commands)
        harness.confirm.assert_not_called()

    def test_aborts_when_disk0_present(self):
        storage = 'NVME_END\n/dev/disk0\n/dev/disk0s1\n/dev/disk0s1s1\nroot_device on / (hfs, local, read-only)\n'
        phone = FakePhone(handshake_answers(**{'AppleEmbeddedNVMeController -w0 | head -3; echo NVME_END': storage}))
        harness = Harness(phone)
        with harness.active(), self.assertRaisesRegex(PortError, 'Storage is visible'):
            t.sep_handshake(make_project(self.root))
        self.assert_stopped_before_load(phone, harness)
        summary = json.loads((self.folder(FakeProject(self.root)) / 'summary.json').read_text())
        self.assertIn('Storage is visible', summary['stopped'])
        self.assertFalse(summary['load_attempted'])

    def test_aborts_when_nvme_controller_attached(self):
        storage = '+-o AppleEmbeddedNVMeController  <class AppleEmbeddedNVMeController>\nNVME_END\nls: /dev/disk*: No such file\n'
        phone = FakePhone(handshake_answers(**{'AppleEmbeddedNVMeController -w0 | head -3; echo NVME_END': storage}))
        harness = Harness(phone)
        with harness.active(), self.assertRaisesRegex(PortError, 'NVMe'):
            t.sep_handshake(make_project(self.root))
        self.assert_stopped_before_load(phone, harness)

    def test_aborts_when_ionvram_published(self):
        published = IORESOURCES + '    "IONVRAM" = "IOService"\n'
        phone = FakePhone(handshake_answers(AppleEffaceableStorage=published))
        harness = Harness(phone)
        with harness.active(), self.assertRaisesRegex(PortError, 'IONVRAM'):
            t.sep_handshake(make_project(self.root))
        self.assert_stopped_before_load(phone, harness)

    def test_aborts_when_effaceable_published(self):
        phone = FakePhone(handshake_answers(AppleEffaceableStorage='+-o AppleEffaceableBlockDevice  <class X>\n' + IORESOURCES))
        harness = Harness(phone)
        with harness.active(), self.assertRaisesRegex(PortError, 'Effaceable'):
            t.sep_handshake(make_project(self.root))
        self.assert_stopped_before_load(phone, harness)

    def test_aborts_when_sep_already_booted(self):
        phone = FakePhone(handshake_answers(**{'grep -E "sep-booted|class"': '    "sep-booted" = Yes\n'}))
        harness = Harness(phone)
        with harness.active(), self.assertRaisesRegex(PortError, 'not-booted'):
            t.sep_handshake(make_project(self.root))
        self.assert_stopped_before_load(phone, harness)

    def test_aborts_when_bootargs_are_not_e1(self):
        phone = FakePhone(handshake_answers(**{'kern.bootargs': 'rd=disk1s8 debug=0x2014e -v\n'}))
        harness = Harness(phone)
        with harness.active(), self.assertRaisesRegex(PortError, 'kernel arguments'):
            t.sep_handshake(make_project(self.root))
        self.assert_stopped_before_load(phone, harness)

    def test_aborts_when_not_ios17(self):
        phone = FakePhone(handshake_answers(**{'uname -r': '22.1.0\n'}))
        harness = Harness(phone)
        with harness.active(), self.assertRaisesRegex(PortError, 'Darwin 23'):
            t.sep_handshake(make_project(self.root))
        self.assert_stopped_before_load(phone, harness)

    def test_aborts_on_sha_mismatch_on_phone(self):
        phone = FakePhone(handshake_answers(), sha_override='0' * 64)
        harness = Harness(phone)
        with harness.active(), self.assertRaisesRegex(PortError, 'differs'):
            t.sep_handshake(make_project(self.root))
        self.assert_stopped_before_load(phone, harness)

    def test_aborts_when_stock_sepos_does_not_match_recorded_hash(self):
        project = make_project(self.root, recorded_sep='1' * 64)
        phone = FakePhone(handshake_answers())
        harness = Harness(phone)
        with harness.active(), self.assertRaisesRegex(PortError, 'No sepOS copy matching'):
            t.sep_handshake(project)
        self.assertEqual(harness.built, 0)

    def test_aborts_on_kernel_hash_mismatch_before_touching_the_phone(self):
        project = make_project(self.root, raw='f87d94ec' + '0' * 56)
        phone = FakePhone(handshake_answers())
        harness = Harness(phone)
        with harness.active(), self.assertRaisesRegex(PortError, 'not the E1 storage-link'):
            t.sep_handshake(project)
        self.assertEqual(harness.built, 0)
        self.assertEqual(phone.commands, [])

    def test_aborts_when_bundle_rebuilt_after_the_boot(self):
        project = make_project(self.root, boot_at='2026-12-10T10:00:00+00:00', built_at='2026-12-10T11:00:00+00:00')
        harness = Harness(FakePhone(handshake_answers()))
        with harness.active(), self.assertRaisesRegex(PortError, 'rebuilt after the last boot'):
            t.sep_handshake(project)
        self.assertEqual(harness.built, 0)

    def test_aborts_when_last_boot_was_not_the_kernel_swap(self):
        project = make_project(self.root, kernel_from=None)
        harness = Harness(FakePhone(handshake_answers()))
        with harness.active(), self.assertRaisesRegex(PortError, 'not the iOS 17 kernel-swap'):
            t.sep_handshake(project)

    def test_aborts_when_bundle_kernelcache_changed(self):
        project = make_project(self.root)
        (project.output / 'ios16-sshrd-kernel-n66ap-21H461/kernelcache.img4').write_bytes(b'other')
        harness = Harness(FakePhone(handshake_answers()))
        with harness.active(), self.assertRaisesRegex(PortError, 'does not match its receipt'):
            t.sep_handshake(project)

    def test_uses_capture_copy_when_one_exists(self):
        project = make_project(self.root)
        capture = project.work / 'ios17-tests/sep/capture-20261210-010000'
        capture.mkdir(parents=True)
        (capture / 'sep.img4').write_bytes(SEP_BYTES)
        (capture / 'capture.json').write_text(json.dumps({'sep_sha256': sha(SEP_BYTES)}))
        _, _, summary = self.run_handshake(FakePhone(handshake_answers()), project)
        self.assertEqual(summary['sepos_origin'], 'capture')

    def test_silent_log_is_inconclusive(self):
        phone = FakePhone(handshake_answers(), stream_text='[0.9] unrelated\n-----\n')
        _, _, summary = self.run_handshake(phone)
        self.assertEqual(summary['verdict'], 'inconclusive')

    def test_ssh_lost_ends_the_watch(self):
        phone = FakePhone(handshake_answers(**{'grep sep-booted': (255, '')}))
        _, _, summary = self.run_handshake(phone, watch_seconds=60)
        self.assertTrue(summary['ssh_lost'])
        self.assertEqual(len([c for c in phone.commands if c.endswith('grep sep-booted')]), 2)

    def test_ssh_lost_during_the_load_ends_the_run_at_once(self):
        phone = FakePhone(handshake_answers(**{'seputil --load': (255, '')}))
        _, _, summary = self.run_handshake(phone, watch_seconds=60)
        self.assertTrue(summary['ssh_lost'])
        load = next(i for i, c in enumerate(phone.commands) if 'seputil --load' in c)
        after = phone.commands[load + 1:]
        self.assertFalse(any(c.endswith('grep sep-booted') or c == '/mnt1/plusra1n-dmesg' for c in after), after)
        self.assertFalse(any(c.startswith(': > /mnt1/dmesg.stop') for c in after), 'no remote stop after SSH loss')

    def test_phone_not_answering_after_the_load_is_ssh_lost(self):
        phone = FakePhone(handshake_answers(**{'echo ok': (255, '')}))
        _, _, summary = self.run_handshake(phone, watch_seconds=60)
        self.assertTrue(summary['ssh_lost'])
        self.assertFalse(any(c.endswith('grep sep-booted') for c in phone.commands))

    def test_alarm_line_during_the_watch_stops_at_once(self):
        def load(command):
            phone.stream_path.write_text(GO_LOG + '[2.0] Detected oblit-inprogress in NVRAM\n')
            return (0, 'LOAD_RC=0\nLOAD_RETURNED\n')
        phone = FakePhone(handshake_answers(**{'seputil --load': load}))
        _, _, summary = self.run_handshake(phone, watch_seconds=60)
        self.assertTrue(summary['live_stop'].startswith('alarm line'))
        self.assertEqual(len([c for c in phone.commands if c.endswith('grep sep-booted')]), 1)
        poll = next(i for i, c in enumerate(phone.commands) if c.endswith('grep sep-booted'))
        self.assertEqual(len(phone.commands[poll + 1:]), 1)
        self.assertTrue(phone.commands[-1].startswith(': > /mnt1/dmesg.stop.'), phone.commands[poll + 1:])

    def test_no_go_line_during_the_watch_stops_at_once(self):
        def load(command):
            phone.stream_path.write_text('SEP accepted Tz0\nAppleSEP:WARNING: SEP ROM timeout - no response\n')
            return (0, 'LOAD_RC=0\nLOAD_RETURNED\n')
        phone = FakePhone(handshake_answers(**{'seputil --load': load}))
        _, _, summary = self.run_handshake(phone, watch_seconds=60)
        self.assertTrue(summary['live_stop'].startswith('no-go line'))
        self.assertEqual(summary['verdict'], 'no-go')

    def test_alarm_line_before_the_load_refuses_the_load(self):
        phone = FakePhone(handshake_answers(), stream_text='[0.5] Detected oblit-inprogress in NVRAM\n-----\n')
        harness = Harness(phone)
        with harness.active(), self.assertRaisesRegex(PortError, 'stopped before the load'):
            t.sep_handshake(make_project(self.root))
        self.assertFalse(any('seputil' in c for c in phone.commands))

    def test_ionvram_appearing_after_confirmation_refuses_the_load(self):
        calls = []

        def resources(command):
            calls.append(command)
            return IORESOURCES if len(calls) == 1 else IORESOURCES + '    "IONVRAM" = "IOService"\n'
        phone = FakePhone(handshake_answers(AppleEffaceableStorage=resources))
        harness = Harness(phone)
        with harness.active(), self.assertRaisesRegex(PortError, 'IONVRAM'):
            t.sep_handshake(make_project(self.root))
        harness.confirm.assert_called_once()
        self.assertFalse(any('seputil' in c for c in phone.commands))

    def test_partial_log_is_partial_not_go(self):
        phone = FakePhone(handshake_answers(), stream_text='[1.0] SEP accepted Tz0\n[1.1] SEP booting\n-----\n')
        _, _, summary = self.run_handshake(phone)
        self.assertEqual(summary['verdict'], 'partial')
        self.assertEqual(summary['last_stage'], 'SEP booting')

    def test_stream_that_never_starts_stops_before_load(self):
        phone = FakePhone(handshake_answers(), stream_text='')
        harness = Harness(phone)
        with harness.active(), mock.patch.object(FakeProcess, 'poll', lambda self: 1), \
                self.assertRaisesRegex(PortError, 'live kernel log did not start'):
            t.sep_handshake(make_project(self.root))
        self.assert_stopped_before_load(phone, harness)


class WatchdogTests(unittest.TestCase):
    def test_run_watched_says_lost_when_the_log_ssh_drops_mid_command(self):
        release = threading.Event()

        class Blocking(FakePhone):
            def sh(self, command, timeout=120):
                if 'seputil' in command:
                    self.commands.append(command)
                    release.wait(5)
                    return (124, '')
                return super().sh(command, timeout)

        phone = Blocking([('echo ok', (255, ''))])
        stream = mock.Mock()
        stream.dead.return_value = True
        try:
            with mock.patch.object(t, 'say') as said:
                rc, text, lost = t.run_watched(phone, t.SEP_LOAD, 90, stream)
        finally:
            release.set()
        self.assertEqual((rc, lost), (255, True))
        self.assertIn('echo ok', phone.commands)
        said.assert_called_once_with(t.SSH_LOST, 'error')

    def test_run_watched_keeps_going_when_the_phone_still_answers(self):
        phone = FakePhone([('seputil', (0, 'LOAD_RC=0\nLOAD_RETURNED\n'))])
        stream = mock.Mock()
        stream.dead.return_value = False
        self.assertEqual(t.run_watched(phone, t.SEP_LOAD, 90, stream), (0, 'LOAD_RC=0\nLOAD_RETURNED\n', False))

    def test_stream_stop_uses_own_process_group_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            phone = FakePhone([])
            stream = t.DmesgStream(phone, Path(tmp) / 'raw')
            process = mock.Mock(pid=4242)
            process.poll.return_value = None
            stream.process = process
            with mock.patch.object(t.os, 'getpgid', return_value=4242), mock.patch.object(t.os, 'killpg') as killpg:
                stream.stop()
            killpg.assert_called_once_with(4242, t.signal.SIGTERM)
            self.assertEqual(phone.commands, [f': > {stream.stop_file}'])
            other = mock.Mock(pid=4243)
            other.poll.return_value = None
            stream.process = other
            with mock.patch.object(t.os, 'getpgid', return_value=1), mock.patch.object(t.os, 'killpg') as killpg:
                stream.stop(remote=False)
            killpg.assert_not_called()
            other.terminate.assert_called_once()


class RefusalTests(unittest.TestCase):
    def test_refuses_writes_and_other_seputil_options(self):
        for command in ('/usr/libexec/seputil --gigalocker-init', '/usr/libexec/seputil --ping',
                        '/usr/libexec/seputil --securitymode', '/usr/libexec/seputil --load /mnt7/x.img4',
                        'seputil --art-set', 'nvram -p', 'nvram boot-args=x', 'nvram -d foo',
                        'mount_apfs /dev/disk0s1s3 /mnt7', 'mount -o rw /dev/disk0s1s1 /mnt1', 'mount -u -w /',
                        'hdik -nomount /mnt9/x.dmg', 'ioreg -l', 'ioreg -lw0', 'dd if=/dev/zero of=/dev/disk0',
                        'echo x > /dev/disk0', 'cat > /private/var/x', 'cp /mnt9/sep.img4 /mnt7/', 'rm -rf /mnt1',
                        'pkill -f seputil', 'kill 1', 'nvmefwupdater', 'newfs_apfs /dev/disk0', 'fsck_apfs -y /dev/disk1',
                        'sysctl -w kern.x=1', 'mount_tmpfs -s 64m /mnt7', 'mkdir -p /private/var/x', 'keybagd',
                        'chmod 777 /mnt9/sep.img4', 'tee /mnt1/x', 'umount /mnt1', 'asr restore',
                        'mount /dev/disk0s1s1 /mnt1', 'mount_hfs /dev/disk0 /mnt1', 'mount_devfs devfs /mnt1',
                        'mkdir -p /mnt1 /private/var/x', 'chmod 755 /mnt1/plusra1n-dmesg /private/var/x',
                        'cp /usr/local/bin/plusra1n-dmesg /mnt1/ /private/var/', 'echo x > /mnt1/../private/var/x',
                        'mount_tmpfs -s 64m /mnt1 /private/var', 'ioreg -w0 -l', 'ioreg -lw0', 'ioreg -c X -l',
                        'ioreg -p IODeviceTree -n chosen -l -w0'):
            self.assertIsNotNone(t.handshake_refusal(command), command)

    def test_allows_the_handshake_commands(self):
        for command in (t.SEP_LOAD, t.SEP_POLL, t.STORAGE_PROBE, t.DMESG_LOOP.format(stop='/mnt1/dmesg.stop.1.2'),
                        ': > /mnt1/dmesg.stop.1.2', 'echo ok', 'cat > /mnt9/sep.img4', 'cat /mnt9/sep.img4',
                        'cp /usr/local/bin/plusra1n-dmesg /mnt1/ && chmod 755 /mnt1/plusra1n-dmesg',
                        'sysctl -n kern.bootargs', 'ioreg -r -l -w0 -c AppleSEPManager | grep sep-booted',
                        'ioreg -r -d1 -w0 -c AppleSEPManager | grep -E "sep-booted|class"',
                        'ioreg -p IODeviceTree -r -d1 -n chosen -w0 | grep -E "protected-data-access|sepfw-load-at-boot"',
                        'if mount | grep -q " on /mnt9 ("; then mount | grep -q " on /mnt9 (tmpfs" && echo TMPFS || '
                        'echo OTHER; else mkdir -p /mnt9; mount_tmpfs -s 64m /mnt9 && echo TMPFS; fi'):
            self.assertIsNone(t.handshake_refusal(command), command)

    def test_guarded_phone_refuses_before_sending(self):
        phone = FakePhone([])
        guarded = t.HandshakePhone(phone)
        with self.assertRaisesRegex(PortError, 'Refused'):
            guarded.out('/usr/libexec/seputil --gigalocker-init')
        self.assertEqual(phone.commands, [])


class ClassifierTests(unittest.TestCase):
    def test_go_with_manifest_failure(self):
        result = t.classify_sep_log(GO_LOG + 'Error return on MANIFEST (0x5)\nSEP Panic: :sks: assert\n')
        self.assertEqual(result['verdict'], 'go')
        self.assertTrue(result['alive'])
        self.assertEqual(len(result['manifest']), 3)
        self.assertFalse(result['gigalocker_panic'])

    def test_early_boot_lines_alone_are_partial(self):
        result = t.classify_sep_log('SEP accepted Tz0\nSEP booting\n')
        self.assertEqual(result['verdict'], 'partial')
        self.assertEqual(result['last_stage'], 'SEP booting')
        self.assertEqual(t.classify_sep_log('SEP accepted TMM manifest\nSEP accepted IMG4\n')['verdict'], 'partial')

    def test_no_go_strings(self):
        for line in ('AppleSEP:WARNING: SEP ROM timeout', 'panic: SEP Boot Failure: BootTmmManifest failed',
                     'SEP/OS failed to boot at stage 3', 'SEP/OS failed to load at stage 2', 'SEP bootstrap failed', 'assert EPOCH_COUNT == 2',
                     'bncn: error 5'):
            self.assertEqual(t.classify_sep_log(line)['verdict'], 'no-go', line)

    def test_no_go_wins_over_go(self):
        result = t.classify_sep_log('SEP accepted Tz0\nSEP booting\nAppleSEP:WARNING: SEP ROM timeout\n')
        self.assertEqual(result['verdict'], 'no-go')
        self.assertEqual(result['reached'], ['SEP accepted Tz0', 'SEP booting'])

    def test_silence_is_inconclusive(self):
        self.assertEqual(t.classify_sep_log('')['verdict'], 'inconclusive')
        self.assertEqual(t.classify_sep_log('AppleSEPManager: power state 0 -> 2\n')['verdict'], 'inconclusive')

    def test_unmatched_nvram_wait_and_alarms(self):
        result = t.classify_sep_log('getReadableNvram(): Waiting for IODTNVRAM\nGot IODTNVRAM OK\n'
                                    '_ensure_nvram_writable(): Waiting for IONVRAM\nDetected oblit-inprogress in NVRAM\n')
        self.assertEqual(result['nvram_waits_unmatched'], ['IONVRAM'])
        self.assertEqual(len(result['alarms']), 1)

    def test_stream_dedup(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'raw'
            raw.write_text('a\nb\n-----\nb\nc\n-----\n')
            self.assertEqual(t.DmesgStream(None, raw).lines(), ['a', 'b', 'c'])


# ----------------------------------------------------------------------------------------------- full run (sep-run)

IMAGE_TREE = ('/dev/disk0\n/dev/disk1\n/dev/disk1s1\nHDIX_BEGIN\n    "BSD Name" = "disk0"\n    "BSD Name" = "disk1"\n'
              '    "BSD Name" = "disk1s1"\nHDIX_END\n')


class RamDiskCheckTests(unittest.TestCase):
    def check(self, text, device='/dev/disk1s1'):
        notes = {}
        t.ram_disk_check(FakePhone([('HDIX_BEGIN', text)]), device, lambda n, v: notes.setdefault(n, v))
        return notes

    def test_passes_for_the_disk_image_volume(self):
        self.assertIn('ram-disk-check', self.check(IMAGE_TREE))

    def test_refuses_a_volume_outside_the_image(self):
        with self.assertRaisesRegex(PortError, 'not on the RAM disk image'):
            self.check(IMAGE_TREE, '/dev/disk2s1')

    def test_refuses_extra_disk_nodes(self):
        with self.assertRaisesRegex(PortError, 'not the RAM image'):
            self.check('/dev/disk2\n/dev/disk2s1\n' + IMAGE_TREE)

    def test_refuses_storage_style_nodes(self):
        with self.assertRaisesRegex(PortError, 'not a volume node'):
            self.check(IMAGE_TREE, '/dev/disk0s1s3')

    def test_refuses_when_no_disk_image_is_attached(self):
        with self.assertRaisesRegex(PortError, 'No disk-image device'):
            self.check('/dev/disk0\nHDIX_BEGIN\nHDIX_END\n', '/dev/disk0s1')

    def test_refuses_nvme(self):
        with self.assertRaisesRegex(PortError, 'NVMe'):
            self.check(IMAGE_TREE + '+-o AppleEmbeddedNVMeController\n')


def full_run_answers(tree=IMAGE_TREE, mounted='/dev/disk1s1 on /mnt7 (apfs, local, journaled)\n'):
    answers = dict(handshake_answers())
    answers.update({
        'IOPlatformExpertDevice': '    "IOPlatformUUID" = "ABCD-1234"\n',
        'hdik ': '/dev/disk0\n/dev/disk1\n/dev/disk1s1\nHDIK_END\n/dev/disk0\n/dev/disk1\n/dev/disk1s1\n',
        'ioreg -r -c IOMedia': '+-o Apple disk image Media\n  +-o AppleAPFSContainerScheme\n',
        'apfs.util -p $d': '/dev/disk1s1 xART\n',
        'HDIX_BEGIN': tree,
        'mount_apfs': (0, mounted),
        'grep -E " on /mnt[79] "': mounted + 'tmpfs on /mnt9 (tmpfs, local, nodev, nosuid)\n',
        'ls /dev/disk* 2>&1': 'ls: /dev/disk*: No such file or directory\n',
        'plusra1n_rwtest': (0, 'RW_OK\n'),
        'gigalocker-init': 'Gigalocker initialization completed\n',
        'seputil --ping': '"sep-booted" = Yes\n',
    })
    # the watch line of the full run also contains "grep sep-booted"; keep --ping first
    order = ['seputil --ping'] + [k for k in answers if k != 'seputil --ping']
    return [(k, answers[k]) for k in order]


class FullRunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.project = make_project(self.root)
        capture = self.project.work / 'ios17-tests/sep/capture-20261210-010000'
        capture.mkdir(parents=True)
        (capture / 'sep.img4').write_bytes(SEP_BYTES)
        (capture / 'xart-ram.dmg').write_bytes(b'ram image')
        (capture / 'capture.json').write_text(json.dumps({'gl': 'ABCD-1234.gl', 'gl_sha256': sha(b'gl before'),
                                                          'sep_sha256': sha(SEP_BYTES), 'image_sha256': sha(b'ram image')}))

    def tearDown(self):
        self.tmp.cleanup()

    def test_attach_and_ram_gate_before_gigalocker(self):
        phone = FakePhone(full_run_answers())
        harness = Harness(phone)
        with harness.active():
            t.sep_run(self.project, watch_seconds=15)
        sent = phone.commands
        hdik = next(c for c in sent if c.startswith('hdik'))
        self.assertTrue(hdik.startswith('hdik -nomount /mnt9/xart-ram.dmg'))
        self.assertNotIn('-shadow', hdik)
        self.assertTrue(any('mount_tmpfs -s 128m /mnt9' in c for c in sent))
        init = next(i for i, c in enumerate(sent) if 'gigalocker-init' in c)
        checks = [i for i, c in enumerate(sent) if 'HDIX_BEGIN' in c]
        probe = next(i for i, c in enumerate(sent) if 'plusra1n_rwtest' in c)
        stream = next(i for i, c in enumerate(sent) if 'plusra1n-dmesg | tail -300' in c)
        self.assertGreaterEqual(len(checks), 3)
        self.assertLess(max(checks), init)
        self.assertLess(probe, init)
        self.assertLess(stream, init)
        self.assertFalse(any('-o ro' in c or 'rdonly' in c for c in sent if 'mount_apfs' in c))
        mounts = next(i for i, c in enumerate(sent) if 'on /mnt[79]' in c)
        self.assertLess(mounts, init)
        self.assertLess(max(i for i, c in enumerate(sent) if 'AppleEffaceableStorage' in c), init)
        run = sorted((self.project.work / 'ios17-tests/sep').glob('capture-*/run-*'))[-1]
        saved = json.loads((run / 'summary.json').read_text())
        self.assertEqual(saved['verdict'], 'go')
        self.assertFalse(saved['ssh_lost'])
        self.assertTrue(saved['pushed_image_unchanged'])

    def test_stops_when_hdik_does_not_attach(self):
        answers = [(k, 'hdik: -shadow option not supported\nHDIK_END\nls: /dev/disk*: No such file or directory\n'
                    if k == 'hdik ' else v) for k, v in full_run_answers()]
        phone = FakePhone(answers)
        harness = Harness(phone)
        with harness.active(), self.assertRaisesRegex(PortError, 'did not attach'):
            t.sep_run(self.project, watch_seconds=15)
        self.assertFalse(any('mount_apfs' in c or 'seputil' in c for c in phone.commands))

    def test_ssh_lost_at_load_skips_everything_after(self):
        answers = [(k, (255, '') if k == 'seputil --load' else v) for k, v in full_run_answers()]
        phone = FakePhone(answers)
        harness = Harness(phone)
        with harness.active():
            summary = t.sep_run(self.project, watch_seconds=30)
        self.assertTrue(summary['ssh_lost'])
        load = next(i for i, c in enumerate(phone.commands) if 'seputil --load' in c)
        after = phone.commands[load + 1:]
        self.assertFalse(any('securitymode' in c or 'seputil --ping' in c or c.startswith('cat /mnt7') for c in after),
                         after)
        self.assertIsNone(summary['ram_gl_changed'])

    def test_stops_when_mnt7_changed_before_gigalocker(self):
        answers = [(k, '/dev/disk1s1 on /mnt7 (apfs, local, read-only)\n' if k == 'grep -E " on /mnt[79] "' else v)
                   for k, v in full_run_answers()]
        phone = FakePhone(answers)
        harness = Harness(phone)
        with harness.active(), self.assertRaisesRegex(PortError, 'no longer the checked'):
            t.sep_run(self.project, watch_seconds=15)
        self.assertFalse(any('seputil' in c for c in phone.commands))

    def test_refuses_a_capture_sepos_that_is_not_the_recorded_one(self):
        project = make_project(Path(self.tmp.name) / 'other', recorded_sep='1' * 64)
        capture = project.work / 'ios17-tests/sep/capture-20261210-010000'
        capture.mkdir(parents=True)
        (capture / 'sep.img4').write_bytes(SEP_BYTES)
        (capture / 'capture.json').write_text(json.dumps({'gl': 'x.gl', 'sep_sha256': sha(SEP_BYTES)}))
        harness = Harness(FakePhone(full_run_answers()))
        with harness.active(), self.assertRaisesRegex(PortError, 'does not match the sepOS hash'):
            t.sep_run(project, watch_seconds=15)
        self.assertEqual(harness.built, 0)

    def test_stops_before_gigalocker_when_xart_is_not_on_the_ram_image(self):
        tree = IMAGE_TREE.replace('"BSD Name" = "disk1s1"', '"BSD Name" = "disk1s9"')
        phone = FakePhone(full_run_answers(tree=tree))
        harness = Harness(phone)
        with harness.active(), self.assertRaisesRegex(PortError, 'not on the RAM disk image'):
            t.sep_run(self.project, watch_seconds=15)
        self.assertFalse(any('seputil' in c for c in phone.commands))
        self.assertFalse(any('mount_apfs' in c for c in phone.commands))
        harness.confirm.assert_not_called()

    def test_stops_when_disk_nodes_exist_before_attach(self):
        answers = full_run_answers()
        answers = [(k, '/dev/disk0\n/dev/disk0s1\n' if k == 'ls /dev/disk* 2>&1' else v) for k, v in answers]
        phone = FakePhone(answers)
        harness = Harness(phone)
        with harness.active(), self.assertRaisesRegex(PortError, 'before the RAM image is attached'):
            t.sep_run(self.project, watch_seconds=15)
        self.assertFalse(any(c.startswith('hdik') for c in phone.commands))

    def test_stops_when_mount_is_read_only(self):
        phone = FakePhone(full_run_answers(mounted='/dev/disk1s1 on /mnt7 (apfs, local, read-only, journaled)\n'))
        harness = Harness(phone)
        with harness.active(), self.assertRaisesRegex(PortError, 'read-write'):
            t.sep_run(self.project, watch_seconds=15)
        self.assertFalse(any('seputil' in c for c in phone.commands))

    def test_stops_when_the_write_probe_fails(self):
        answers = [(k, (1, 'touch: Permission denied') if k == 'plusra1n_rwtest' else v) for k, v in full_run_answers()]
        phone = FakePhone(answers)
        harness = Harness(phone)
        with harness.active(), self.assertRaisesRegex(PortError, 'not writable'):
            t.sep_run(self.project, watch_seconds=15)
        self.assertFalse(any('seputil' in c for c in phone.commands))


# --------------------------------------------------------------------------------------- capture is read-only (Boot A)

class CaptureReadOnlyTests(unittest.TestCase):
    def test_capture_mounts_are_read_only(self):
        phone = FakePhone([('apfs.util -p', 'xART\nPreboot\n'),
                           ('mount | grep -E', '/dev/disk1s3 on /mnt7 (apfs, local, read-only)\n'
                                               '/dev/disk1s6 on /mnt6 (apfs, local, read-only)\n')])
        t.mount_xart_preboot_readonly(phone)
        mounts = [m for c in phone.commands for m in re.findall(r'mount_apfs[^;|]*', c)]
        self.assertEqual(len(mounts), 2)
        self.assertTrue(all(m.startswith('mount_apfs -o ro ') for m in mounts), mounts)

    def test_capture_unmounts_and_stops_if_a_mount_is_writable(self):
        phone = FakePhone([('apfs.util -p', 'xART\nPreboot\n'),
                           ('mount | grep -E', '/dev/disk1s3 on /mnt7 (apfs, local, journaled)\n'
                                               '/dev/disk1s6 on /mnt6 (apfs, local, read-only)\n')])
        with self.assertRaisesRegex(PortError, 'not both mounted read-only'):
            t.mount_xart_preboot_readonly(phone)
        self.assertIn('umount /mnt7; umount /mnt6', phone.commands)

    def test_capture_refuses_unexpected_volume_names(self):
        phone = FakePhone([('apfs.util -p', 'Data\nPreboot\n')])
        with self.assertRaisesRegex(PortError, 'not xART/Preboot'):
            t.mount_xart_preboot_readonly(phone)
        self.assertFalse(any('mount_apfs' in c for c in phone.commands))


class CaptureNeedsRecordedHashTests(unittest.TestCase):
    def test_capture_refuses_without_a_recorded_sepos_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = FakeProject(Path(tmp))
            harness = Harness(FakePhone([]))
            with harness.active(), self.assertRaisesRegex(PortError, 'No recorded sepOS hash'):
                t.sep_capture(project)
            self.assertEqual(harness.built, 0)


class CliTests(unittest.TestCase):
    def test_sep_handshake_action_exists(self):
        args = cli.parser().parse_args(['ios17-test', 'sep-handshake'])
        self.assertEqual(args.action, 'sep-handshake')


if __name__ == '__main__':
    unittest.main()
