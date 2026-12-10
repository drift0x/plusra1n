"""ios17-test render: the GPU render matrix after the iOS 17 storage boot, run over the launchd SSH (phone port 2223).
Everything runs against a fake phone: no SSH, no device."""

import contextlib
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from plusra1n import cli
from plusra1n import ios17_tests as t
from plusra1n.core import PortError

CD = '313f605a543a559f357e307545e1c77a7db6ca2a'
GOOD = 'PASS R8b depth-memoryless\nSUMMARY pass=37 fail=0 skip=1\nEXIT=0\n'
BAD = 'FAIL R8b depth-memoryless: Code=9\nSUMMARY pass=33 fail=2 skip=1\nEXIT=1\n'
TMPFS = 'tmpfs on /private/var (tmpfs, local, nosuid)\n'


class FakePhone:
    def __init__(self, mounts=TMPFS, run=GOOD, sha=None):
        self.mounts, self.run, self.sha = mounts, run, sha
        self.commands, self.pushed = [], []

    def sh(self, command, timeout=120):
        self.commands.append(command)
        if command == 'uname -r':
            return 0, '23.6.0\n'
        if 'metaltest -R' in command:
            return 0, self.run
        return 0, ''

    def out(self, command, timeout=120):
        self.commands.append(command)
        return self.mounts if 'mount' in command else ''

    def push(self, local, remote_command, timeout=900):
        self.pushed.append(remote_command)

    def remote_sha256(self, remote_path):
        return self.sha


class RenderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.binary = self.tmp / 'metaltest'
        self.binary.write_bytes(b'fake metaltest')
        root = self.tmp / 'root'
        (root / 'profiles/targets/n66ap-21H461').mkdir(parents=True)
        (root / 'profiles/targets/n66ap-21H461/storage-test-cdhashes.json').write_text(json.dumps(
            {'schema': 1, 'programs': [{'id': 'gpu-test: metaltest -R', 'cdhash': CD, 'enabled': True}]}))
        (self.tmp / 'work').mkdir()
        self.project = mock.Mock(root=root, target='n66ap-20B82', work=self.tmp / 'work')
        self.forwards = []

    def run_with(self, phone, cdhash=CD):
        @contextlib.contextmanager
        def fake_connect(project, port, clear_leftover=True, remote_port=22):
            self.forwards.append((port, remote_port))
            yield
        sha = hashlib.sha256(b'fake metaltest').hexdigest()
        if phone.sha is None:
            phone.sha = sha
        with mock.patch.object(t, 'connect', fake_connect), mock.patch.object(t, 'Phone', lambda p, port: phone), \
                mock.patch.object(t, 'cdhash_of', lambda path: cdhash), mock.patch.object(t, 'say'), \
                mock.patch.object(t.time, 'sleep'):
            return t.render_test(self.project, self.binary, port=2222)

    def test_runs_over_the_launchd_ssh_and_cleans_up(self):
        phone = FakePhone()
        text = self.run_with(phone)
        self.assertEqual(self.forwards, [(2222, 2223)])
        self.assertEqual(phone.pushed, ['/bin/cat > /private/var/tmp/metaltest && /bin/chmod 755 /private/var/tmp/metaltest'])
        run = [c for c in phone.commands if 'metaltest -R' in c][0]
        self.assertIn('/bin/rm -f /private/var/tmp/metaltest', run)
        self.assertIn('SUMMARY pass=37 fail=0', text)
        self.assertEqual(len(list((self.tmp / 'work/ios17-tests/runs').glob('render-*.txt'))), 1)

    def test_failures_are_reported_not_hidden(self):
        self.assertIn('fail=2', self.run_with(FakePhone(run=BAD)))
        self.assertFalse(t.summary_ok(BAD))

    def test_refuses_a_program_the_boot_does_not_trust(self):
        phone = FakePhone()
        with self.assertRaises(PortError):
            self.run_with(phone, cdhash='0' * 40)
        self.assertEqual(phone.pushed, [])
        self.assertEqual(self.forwards, [])

    def test_refuses_when_var_is_not_ram(self):
        phone = FakePhone(mounts='/dev/disk1s8 on /private/var (apfs, local)\n')
        with self.assertRaises(PortError):
            self.run_with(phone)
        self.assertEqual(phone.pushed, [])

    def test_does_not_run_a_copy_that_differs(self):
        phone = FakePhone(sha='f' * 64)
        with self.assertRaises(PortError):
            self.run_with(phone)
        self.assertFalse(any('metaltest -R' in c for c in phone.commands))

    def test_disabled_program_is_not_trusted(self):
        spec = self.project.root / 'profiles/targets/n66ap-21H461/storage-test-cdhashes.json'
        spec.write_text(json.dumps({'schema': 1, 'programs': [{'id': 'x', 'cdhash': CD, 'enabled': False}]}))
        self.assertEqual(t.storage_test_programs(self.project), {})

    def test_cli_accepts_render(self):
        args = cli.parser().parse_args(['ios17-test', 'render'])
        self.assertEqual((args.action, args.port), ('render', 2222))


if __name__ == '__main__':
    unittest.main()
