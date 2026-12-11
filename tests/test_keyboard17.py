"""keyboard17: TextInputUI KBLayouts_iPhone.dat added to disk1s8 (install17 keyboard), Mac only."""
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from plusra1n import keyboard17
from plusra1n.core import PortError

ROOT = Path(__file__).resolve().parents[1]
PATH = '/System/Library/PrivateFrameworks/TextInputUI.framework/KBLayouts_iPhone.dat'


def spec(board='n66ap'):
    return json.loads((ROOT / f'profiles/targets/{board}-21H461/{keyboard17.PIN}').read_text())


def project_for(value):
    return SimpleNamespace(profile_path=lambda name: value)


class PinTests(unittest.TestCase):
    def test_both_boards_pin_the_same_single_file(self):
        self.assertEqual(spec('n66ap'), spec('n66map'))
        files = spec()['files']
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0]['path'], PATH)
        self.assertEqual(files[0]['source'],
                         'root.dmg:/System/Library/PrivateFrameworks/TextInputUI.framework/KBLayouts_iPad.dat')
        self.assertEqual(files[0]['sha256'], '8e51afcd10c51aeba3e7980031e8b11ee73908b4711466509b320e9a07a9061f')

    def test_load_pin_refuses_anything_else(self):
        for change in ({'path': PATH.replace('iPhone', 'iPad')}, {'path': '/usr/libexec/backboardd'},
                       {'source': 'root.dmg:/etc/passwd'}, {'sha256': 'x' * 64}, {'size': 0}):
            broken = json.loads(json.dumps(spec()))
            broken['files'][0].update(change)
            with mock.patch.object(keyboard17, 'load_json', side_effect=lambda value: value):
                with self.assertRaises(PortError, msg=str(change)):
                    keyboard17.load_pin(project_for(broken))
        two = json.loads(json.dumps(spec()))
        two['files'].append(dict(two['files'][0]))
        with mock.patch.object(keyboard17, 'load_json', side_effect=lambda value: value):
            with self.assertRaises(PortError):
                keyboard17.load_pin(project_for(two))


class FakeSSH:
    def __init__(self):
        self.scripts, self.uploads = [], []

    def run(self, command, timeout=60):
        return 'ok\n'

    def upload(self, source, destination, timeout=3600):
        self.uploads.append(destination)

    def script(self, script, timeout=180, label=None, live=False):
        self.scripts.append(script)


class InstallTests(unittest.TestCase):
    def run_install(self, states):
        project, ssh = mock.MagicMock(), FakeSSH()
        built = {'file': Path('/x/KBLayouts_iPhone.dat'), 'path': PATH, 'sha256': 'a' * 64, 'size': 3953766}
        seq = iter(states)
        with mock.patch.object(keyboard17, 'build_keyboard17', return_value=built), \
                mock.patch.object(keyboard17, 'remote_state', side_effect=lambda *a: next(seq)), \
                mock.patch.object(keyboard17, 'confirm_action') as confirm:
            keyboard17.install_keyboard17(project, ssh, mock.MagicMock(), verify=lambda: {'installation_id': 'x'})
        return ssh, confirm, project

    def test_adds_the_one_file_after_the_token(self):
        ssh, confirm, project = self.run_install(['absent', 'ours'])
        self.assertEqual(confirm.call_args[0][1], keyboard17.TOKEN)
        self.assertEqual(ssh.uploads, ['/mnt8' + PATH + '.plusra1n-part'])
        script = ssh.scripts[0]
        self.assertIn(f'[ ! -e /mnt8{PATH} ]', script)                 # never over an existing file
        self.assertIn(f'mv /mnt8{PATH}.plusra1n-part /mnt8{PATH}', script)
        self.assertNotRegex(script, r'\brm\b')
        self.assertEqual(project.record.call_args[0][0], keyboard17.STAGE)

    def test_refuses_a_foreign_file(self):
        with self.assertRaises(PortError):
            self.run_install(['foreign'])

    def test_nothing_to_write_when_present(self):
        ssh, confirm, _ = self.run_install(['ours', 'ours'])
        confirm.assert_not_called()
        self.assertEqual(ssh.scripts, [])

    def test_wrong_file_after_the_write_fails(self):
        with self.assertRaises(PortError):
            self.run_install(['absent', 'foreign'])


class RemoveTests(unittest.TestCase):
    def test_removes_only_the_pinned_copy(self):
        ssh = FakeSSH()
        seq = iter(['ours', 'absent'])
        with mock.patch.object(keyboard17, 'load_pin', return_value={'path': PATH, 'sha256': 'a' * 64}), \
                mock.patch.object(keyboard17, 'remote_state', side_effect=lambda *a: next(seq)), \
                mock.patch.object(keyboard17, 'confirm_action') as confirm:
            keyboard17.remove_keyboard17(mock.MagicMock(), ssh, mock.MagicMock(), verify=lambda: {'installation_id': 'x'})
        self.assertEqual(confirm.call_args[0][1], keyboard17.REMOVE_TOKEN)
        self.assertEqual(ssh.scripts, [f'rm /mnt8{PATH}\nsync\n'])

    def test_refuses_to_remove_a_foreign_file(self):
        with mock.patch.object(keyboard17, 'load_pin', return_value={'path': PATH, 'sha256': 'a' * 64}), \
                mock.patch.object(keyboard17, 'remote_state', return_value='foreign'):
            with self.assertRaises(PortError):
                keyboard17.remove_keyboard17(mock.MagicMock(), FakeSSH(), mock.MagicMock(),
                                             verify=lambda: {'installation_id': 'x'})


class WiringTests(unittest.TestCase):
    def test_wired_into_install17_and_cli(self):
        install17 = (ROOT / 'src/plusra1n/install17.py').read_text()
        cli = (ROOT / 'src/plusra1n/cli.py').read_text()
        for step in ("'keyboard-build'", "'keyboard'", "'keyboard-remove'"):
            self.assertIn(step, install17)
            self.assertIn(step, cli)
        self.assertIn('check_keyboard17(project, ssh)', install17)


if __name__ == '__main__':
    unittest.main()
