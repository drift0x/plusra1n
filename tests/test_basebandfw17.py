"""basebandfw17: the phone's own Mav13 modem firmware on disk1s8 (install17 baseband-fw), Mac only."""
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from plusra1n import basebandfw17 as bf
from plusra1n.core import PortError

ROOT = Path(__file__).resolve().parents[1]
D21E = 'D21E5FAD36B11763981856231181B83AA78D863E'      # SHA-1 of the iOS 16.1 target's captured ticket (2026-12-12)
FOLDER = bf.folder_for(D21E)


def spec(board='n66ap'):
    return json.loads((ROOT / f'profiles/targets/{board}-21H461/{bf.PIN}').read_text())


class PinTests(unittest.TestCase):
    def test_both_boards_pin_the_same_eleven_files(self):
        self.assertEqual(spec('n66ap'), spec('n66map'))
        self.assertEqual(spec()['folder'], '/private/preboot/D21E5FAD36B11763981856231181B83AA78D863E/usr/local/'
                                           'standalone/firmware/Baseband/Mav13')
        self.assertEqual(spec()['folder'], FOLDER)
        self.assertEqual(bf.boot_hash_of(spec()['folder']), D21E)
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
        built = {'tar': tar, 'tar_sha256': 'c' * 64, 'files': dict(self.FILES), 'folder': FOLDER}
        seq = iter([before, after or dict.fromkeys(self.FILES, 'ours')])
        with mock.patch.object(bf, 'build_basebandfw17', return_value=built), \
                mock.patch.object(bf, 'ios17_boot_hash', return_value=D21E), \
                mock.patch.object(bf, 'remote_states', side_effect=lambda *a: next(seq)), \
                mock.patch.object(bf, 'require_preboot_folder') as guard, \
                mock.patch.object(bf, 'remove_legacy') as legacy, \
                mock.patch.object(bf, 'confirm_action') as confirm:
            bf.install_basebandfw17(project, ssh, mock.MagicMock(), verify=lambda: {'installation_id': 'x'})
        guard.assert_called_once()
        legacy.assert_called_once()
        return ssh, confirm, project

    def test_adds_only_absent_files_inside_the_folder(self):
        ssh, confirm, project = self.run_install({'sbl1.mbn': 'absent', 'bbticket.der': 'ours'})
        self.assertEqual(confirm.call_args[0][1], bf.TOKEN)
        script = ssh.scripts[0]
        tar_line = next(l for l in script.splitlines() if l.startswith('/usr/bin/tar'))
        self.assertEqual(tar_line, '/usr/bin/tar -xpf /mnt8/plusra1n-basebandfw.tar -C '
                                   '/mnt8/private/preboot/D21E5FAD36B11763981856231181B83AA78D863E '
                                   'usr/local/standalone/firmware/Baseband/Mav13/sbl1.mbn')
        lines = script.splitlines()
        top = '/mnt8/private/preboot/D21E5FAD36B11763981856231181B83AA78D863E'
        self.assertLess(lines.index(f'[ ! -L {top} ]'), lines.index(f'[ -d {top} ] || mkdir -m 755 {top}'))
        self.assertLess(lines.index(f'[ -d {top} ] || mkdir -m 755 {top}'), lines.index(tar_line))
        self.assertIn('[ ! -L /mnt8/private/preboot ] && [ -d /mnt8/private/preboot ]', lines)
        self.assertNotIn('mkdir -p', script)
        self.assertIn('chown -R 0:0 /mnt8/private/preboot/D21E5FAD36B11763981856231181B83AA78D863E', script)
        self.assertEqual([l for l in script.splitlines() if l.startswith('rm ')], ['rm /mnt8/plusra1n-basebandfw.tar'])
        self.assertNotRegex(script, r'/mnt6|disk1s6|rm -r|usr/standalone')
        self.assertEqual(project.record.call_args[0][0], bf.STAGE)

    def test_refuses_a_pin_for_another_ticket(self):
        built = {'tar': mock.MagicMock(), 'tar_sha256': 'c' * 64, 'files': dict(self.FILES), 'folder': FOLDER}
        with mock.patch.object(bf, 'build_basebandfw17', return_value=built), \
                mock.patch.object(bf, 'ios17_boot_hash', return_value='DC69CDE1' + '0' * 32), \
                mock.patch.object(bf, 'confirm_action') as confirm:
            with self.assertRaisesRegex(PortError, 'baseband-fw-capture --pin'):
                bf.install_basebandfw17(mock.MagicMock(), FakeSSH(), mock.MagicMock(), verify=lambda: {'installation_id': 'x'})
        confirm.assert_not_called()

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


class TarNameTests(unittest.TestCase):
    """2026-12-11 4:21 PM: the ramdisk's GNU tar 1.17 answered 'Not found in archive' for 110-character member names
    (pax 'path' records). Every member name must fit a plain ustar name."""

    def test_member_names_fit_the_ramdisk_tar(self):
        self.assertIsNotNone(bf.FOLDER_RE.fullmatch(FOLDER))
        self.assertEqual(FOLDER, f'/private/preboot/{D21E}/{bf.INNER}')
        self.assertFalse(bf.INNER.startswith('/'))
        for name in bf.NAMES:
            self.assertLessEqual(len(f'{bf.INNER}/{name}'), 100, name)

    def test_build_packs_short_names_relative_to_the_hash_folder(self):
        import hashlib
        import tempfile
        from plusra1n import ios17_tests
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            research, src = tmp / 'research', tmp / 'research' / 'fw'
            src.mkdir(parents=True)
            files = []
            for name in sorted(bf.NAMES):
                (src / name).write_bytes(name.encode())
                files.append({'name': name, 'sha256': hashlib.sha256(name.encode()).hexdigest(), 'size': len(name)})
            project = mock.MagicMock()
            project.work = tmp / 'work'
            tar = project.work / 'basebandfw17' / 'plusra1n-basebandfw.tar'
            project.run.side_effect = lambda *a, **k: tar.write_bytes(b'tar')
            with mock.patch.object(bf, 'load_pins', return_value={'source': 'fw', 'files': files, 'folder': FOLDER}), \
                    mock.patch.object(ios17_tests, 'RESEARCH', research), mock.patch.object(bf, 'say'):
                bf.build_basebandfw17(project)
            argv = [str(a) for a in project.run.call_args[0][0]]
            members = argv[argv.index(str(project.work / 'basebandfw17' / 'tree')) + 1:]
            self.assertEqual(members, sorted(f'{bf.INNER}/{n}' for n in bf.NAMES))
            self.assertTrue(all(len(m) <= 100 for m in members))
            self.assertTrue((project.work / 'basebandfw17' / 'tree' / bf.INNER / 'sbl1.mbn').is_file())


class FakeRun:
    def __init__(self, answers):
        self.answers, self.scripts = answers, []

    def run(self, command, timeout=60):
        for key, answer in self.answers.items():
            if key in command:
                return answer
        return ''

    def script(self, script, timeout=180, label=None, live=False):
        self.scripts.append(script)


class PrebootGuardTests(unittest.TestCase):
    def test_plain_empty_or_our_folder_passes(self):
        for listing in ('', D21E + '\n'):
            bf.require_preboot_folder(FakeRun({'/sbin/mount': '/dev/disk1s8 on /mnt8 (apfs)\n', 'ls -A': listing}), '/mnt8',
                                      D21E)

    def test_refuses_a_mounted_preboot_foreign_entries_or_no_folder(self):
        cases = [{'/sbin/mount': '/dev/disk1s6 on /mnt8/private/preboot (apfs)\n', 'ls -A': ''},
                 {'/sbin/mount': '', 'ls -A': 'Cryptexes\n'},
                 {'/sbin/mount': '', 'ls -A': '__NOTDIR__\n'}]
        for answers in cases:
            with self.assertRaises(PortError, msg=str(answers)):
                bf.require_preboot_folder(FakeRun(answers), '/mnt8', D21E)


class LegacyAndRemoveTests(unittest.TestCase):
    def test_legacy_removes_only_pinned_copies_and_empty_parents(self):
        ssh = FakeRun({})
        with mock.patch.object(bf, 'remote_states', return_value={'sbl1.mbn': 'ours', 'tz.mbn': 'foreign'}):
            bf.remove_legacy(ssh, '/mnt8', {'sbl1.mbn': 'a', 'tz.mbn': 'b'})
        lines = ssh.scripts[0].splitlines()
        self.assertIn('rm /mnt8/usr/local/standalone/firmware/Baseband/Mav13/sbl1.mbn', lines)
        self.assertFalse(any('tz.mbn' in l for l in lines))
        for line in lines:
            if line.startswith('rmdir'):
                self.assertTrue(line.split()[1].startswith('/mnt8/usr/local/standalone'), line)
                self.assertNotEqual(line.split()[1], '/mnt8/usr/local')

    def test_remove_never_touches_preboot_itself(self):
        ssh = FakeRun({})
        seq = iter([{'sbl1.mbn': 'ours'}, {'sbl1.mbn': 'absent'}])
        pins = {'files': [{'name': 'sbl1.mbn', 'sha256': 'a' * 64}], 'folder': FOLDER}
        with mock.patch.object(bf, 'load_pins', return_value=pins), \
                mock.patch.object(bf, 'remote_states', side_effect=lambda *a: next(seq)), \
                mock.patch.object(bf, 'confirm_action'):
            bf.remove_basebandfw17(mock.MagicMock(), ssh, mock.MagicMock(), verify=lambda: {'installation_id': 'x'})
        rmdirs = [l.split()[1] for l in ssh.scripts[0].splitlines() if l.startswith('rmdir')]
        self.assertEqual(rmdirs[-1], '/mnt8/private/preboot/' + D21E)
        self.assertNotIn('/mnt8/private/preboot', rmdirs)


class CheckTests(unittest.TestCase):
    def test_check_uses_the_recorded_folder(self):
        for record, expected in (({'files': {'a': 'x'}}, bf.LEGACY_FOLDER), ({'files': {'a': 'x'}, 'folder': FOLDER}, FOLDER)):
            project = mock.MagicMock()
            project.read_state.return_value = {'stages': {bf.STAGE: record}}
            with mock.patch.object(bf, 'remote_states', return_value={'a': 'ours'}) as states:
                bf.check_basebandfw17(project, mock.MagicMock())
            self.assertEqual(states.call_args[0][1], '/mnt8' + expected)


class BootHashTests(unittest.TestCase):
    def test_the_folder_follows_the_ios17_boot_ticket(self):
        import hashlib
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            ticket = Path(tmp) / 'build.im4m'
            ticket.write_bytes(b'ticket bytes')
            builder = mock.MagicMock()
            builder.stage.return_value = {'ticket': str(ticket)}
            with mock.patch.object(bf, 'Project', return_value=builder) as made:
                value = bf.ios17_boot_hash(SimpleNamespace(root=Path(tmp), target='n66ap-21H461'))
            self.assertEqual(made.call_args[0][1], 'n66ap-20B82')
            self.assertEqual(value, hashlib.sha1(b'ticket bytes').hexdigest().upper())

    def test_check_refuses_an_unexpected_recorded_folder(self):
        project = mock.MagicMock()
        project.read_state.return_value = {'stages': {bf.STAGE: {'files': {'a': 'x'}, 'folder': '/private/var/Mav13'}}}
        with self.assertRaises(PortError):
            bf.check_basebandfw17(project, mock.MagicMock())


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
        self.assertIn("ls -la /private/preboot/*/usr/local/standalone/firmware/Baseband/Mav13/", tests)


if __name__ == '__main__':
    unittest.main()
