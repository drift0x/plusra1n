"""basebandfw17: the phone's own Mav13 modem firmware on disk1s8 (install17 baseband-fw), Mac only."""
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from plusra1n import basebandfw17 as bf
from plusra1n.core import PortError

ROOT = Path(__file__).resolve().parents[1]


def spec(board='n66ap'):
    return json.loads((ROOT / f'profiles/targets/{board}-21H461/{bf.PIN}').read_text())


class PinTests(unittest.TestCase):
    def test_both_boards_pin_the_same_eleven_files(self):
        self.assertEqual(spec('n66ap'), spec('n66map'))
        self.assertEqual(spec()['folder'], '/usr/local/standalone/firmware/Baseband/Mav13')
        self.assertEqual({f['name'] for f in spec()['files']}, bf.NAMES)
        ticket = next(f for f in spec()['files'] if f['name'] == 'bbticket.der')
        self.assertEqual(ticket['sha256'], '3591c549c49458661c76111e828463f2c49fa5807e6fb14ed79815fdac81e801')
        qdsp = next(f for f in spec()['files'] if f['name'] == 'qdsp6sw.mbn')
        self.assertEqual(qdsp['size'], 55668232)                    # the 12.00.00 size, not 11.00.01's 55653132

    def test_load_pins_refuses_anything_else(self):
        for change in ({'folder': '/usr/local/standalone/firmware/Baseband/Mav16'}, {'source': '/etc'},
                       {'source': '../x'}):
            broken = dict(spec(), **change)
            with mock.patch.object(bf, 'load_json', side_effect=lambda value: value):
                with self.assertRaises(PortError, msg=str(change)):
                    bf.load_pins(SimpleNamespace(profile_path=lambda name, b=broken: b))
        extra = json.loads(json.dumps(spec()))
        extra['files'].append({'name': 'evil.mbn', 'sha256': 'a' * 64, 'size': 1})
        bad_hash = json.loads(json.dumps(spec()))
        bad_hash['files'][0]['sha256'] = 'x' * 64
        for broken in (extra, bad_hash):
            with mock.patch.object(bf, 'load_json', side_effect=lambda value: value):
                with self.assertRaises(PortError):
                    bf.load_pins(SimpleNamespace(profile_path=lambda name, b=broken: b))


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
    FILES = {'sbl1.mbn': 'a' * 64, 'bbticket.der': 'b' * 64}

    def run_install(self, before, after=None):
        project, ssh = mock.MagicMock(), FakeSSH()
        tar = mock.MagicMock()
        tar.stat.return_value.st_size = 99
        built = {'tar': tar, 'tar_sha256': 'c' * 64, 'files': dict(self.FILES)}
        seq = iter([before, after or dict.fromkeys(self.FILES, 'ours')])
        with mock.patch.object(bf, 'build_basebandfw17', return_value=built), \
                mock.patch.object(bf, 'remote_states', side_effect=lambda *a: next(seq)), \
                mock.patch.object(bf, 'confirm_action') as confirm:
            bf.install_basebandfw17(project, ssh, mock.MagicMock(), verify=lambda: {'installation_id': 'x'})
        return ssh, confirm, project

    def test_adds_only_absent_files_inside_the_folder(self):
        ssh, confirm, project = self.run_install({'sbl1.mbn': 'absent', 'bbticket.der': 'ours'})
        self.assertEqual(confirm.call_args[0][1], bf.TOKEN)
        script = ssh.scripts[0]
        tar_line = next(l for l in script.splitlines() if l.startswith('/usr/bin/tar'))
        self.assertEqual(tar_line, '/usr/bin/tar -xpf /mnt8/plusra1n-basebandfw.tar -C /mnt8/usr/local/standalone '
                                   'firmware/Baseband/Mav13/sbl1.mbn')
        self.assertEqual([l for l in script.splitlines() if l.startswith('rm ')], ['rm /mnt8/plusra1n-basebandfw.tar'])
        self.assertNotIn('preboot', script.lower())
        self.assertNotRegex(script, r'/mnt6|disk1s6|rm -r')
        self.assertEqual(project.record.call_args[0][0], bf.STAGE)

    def test_refuses_a_foreign_file(self):
        with self.assertRaises(PortError):
            self.run_install({'sbl1.mbn': 'foreign', 'bbticket.der': 'absent'})

    def test_nothing_to_write_when_present(self):
        ssh, confirm, _ = self.run_install(dict.fromkeys(self.FILES, 'ours'))
        confirm.assert_not_called()
        self.assertEqual(ssh.scripts, [])

    def test_missing_after_the_write_fails(self):
        with self.assertRaises(PortError):
            self.run_install(dict.fromkeys(self.FILES, 'absent'), {'sbl1.mbn': 'ours', 'bbticket.der': 'absent'})


class WiringTests(unittest.TestCase):
    def test_install17_cli_and_sep_check(self):
        install17 = (ROOT / 'src/plusra1n/install17.py').read_text()
        cli = (ROOT / 'src/plusra1n/cli.py').read_text()
        for step in ("'baseband-fw-build'", "'baseband-fw'", "'baseband-fw-remove'"):
            self.assertIn(step, install17)
            self.assertIn(step, cli)
        self.assertIn('check_basebandfw17(project, ssh)', install17)
        tests = (ROOT / 'src/plusra1n/ios17_tests.py').read_text()
        self.assertIn("'bbticket.der' not in saved['modem-boot-fw']", tests)


if __name__ == '__main__':
    unittest.main()
