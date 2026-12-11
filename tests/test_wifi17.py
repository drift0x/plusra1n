"""wifi17: the BCM4350 Wi-Fi files added to the iOS 17 AppleBCMWLAN dext on disk1s8 (install17 wifi), Mac only."""
import hashlib
import json
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from plusra1n import wifi17
from plusra1n.core import PortError

ROOT = Path(__file__).resolve().parents[1]
DEXT_PREFIX = 'System/Library/DriverExtensions/com.apple.DriverKit-AppleBCMWLAN.dext/'


def spec(board='n66ap'):
    return json.loads((ROOT / f'profiles/targets/{board}-21H461/{wifi17.PIN}').read_text())


class PinTests(unittest.TestCase):
    def test_both_boards_pin_the_same_34_files(self):
        a, b = spec('n66ap'), spec('n66map')
        self.assertEqual(a, b)
        self.assertEqual(len(a['files']), 34)
        self.assertEqual(a['dext'], wifi17.DEXT)
        paths = {f['path'] for f in a['files']}
        for needed in ('Firmware/C-4350__s-C5/pinotnoir.trx', 'Firmware/C-4350__s-C5/pinotnoir.clmb',
                       'Firmware/C-4350__s-C5/pinotnoir.txcb', 'PlatformConfig/iOS/pinotnoir-PlatformConfig.plist'):
            self.assertIn(needed, paths)
        self.assertEqual(sum(p.startswith('Firmware/C-4350__s-C2/') for p in paths), 15)
        self.assertEqual(sum(p.startswith('Firmware/C-4350__s-C5/') for p in paths), 18)

    def test_pins_are_the_ios16_ports_wl1_wl2_files(self):
        ref = json.loads((ROOT / 'profiles/targets/n66ap-20B82/rootfs-reference.json').read_text())
        wl = {x['path'].split(DEXT_PREFIX, 1)[1]: (x['sha256'], x['size']) for x in ref['files']
              if x.get('component') in ('WL1_FIRMWARE', 'WL2_PLATFORM_RESOURCES')}
        self.assertEqual({f['path']: (f['sha256'], f['size']) for f in spec()['files']}, wl)

    def test_board_config_pin_matches_the_project_file(self):
        entry = next(f for f in spec()['files'] if f['path'].startswith('PlatformConfig/'))
        kind, _, rel = entry['source'].partition(':')
        self.assertEqual(kind, 'project')
        data = (ROOT / rel).read_bytes()
        self.assertEqual((hashlib.sha256(data).hexdigest(), len(data)), (entry['sha256'], entry['size']))

    def test_firmware_comes_from_the_phones_stock_resources(self):
        for f in spec()['files']:
            if f['path'].startswith('Firmware/'):
                self.assertEqual(f['source'], 'stock:usr/share/firmware/wifi/' + f['path'].removeprefix('Firmware/'))

    def test_only_allowed_places(self):
        for bad in ('Info.plist', 'com.apple.DriverKit-AppleBCMWLAN', '_CodeSignature/CodeResources',
                    'Firmware/C-4355__s-C1/x.trx', 'PlatformConfig/iOS/figaroa-PlatformConfig.plist',
                    'Firmware/C-4350__s-C5/../../Info.plist', 'Firmware/C-4350__s-C5/a b', '/etc/x'):
            self.assertIsNone(wifi17.ALLOWED.match(bad), bad)
        for f in spec()['files']:
            self.assertIsNotNone(wifi17.ALLOWED.match(f['path']), f['path'])

    def test_load_pins_refuses_a_bad_entry(self):
        good = spec()
        for change in ({'path': 'Info.plist'}, {'sha256': 'x' * 64}, {'size': 0}, {'source': 'stock:../x'},
                       {'source': 'web:http://x'}):
            broken = json.loads(json.dumps(good))
            broken['files'][0].update(change)
            project = SimpleNamespace(profile_path=lambda name, b=broken: b)
            with mock.patch.object(wifi17, 'load_json', side_effect=lambda value: value):
                with self.assertRaises(PortError, msg=str(change)):
                    wifi17.load_pins(project)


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
    FILES = {'Firmware/C-4350__s-C5/pinotnoir.trx': 'a' * 64, 'Firmware/C-4350__s-C5/pinotnoir.clmb': 'b' * 64,
             'PlatformConfig/iOS/pinotnoir-PlatformConfig.plist': 'c' * 64}

    def run_install(self, before, after=None):
        project = mock.MagicMock()
        ssh = FakeSSH()
        tar = mock.MagicMock()
        tar.stat.return_value.st_size = 1234
        built = {'tar': tar, 'tar_sha256': 'd' * 64, 'files': dict(self.FILES)}
        states = iter([before, after or {k: 'ours' for k in self.FILES}])
        with mock.patch.object(wifi17, 'build_wifi17', return_value=built), \
                mock.patch.object(wifi17, 'remote_states', side_effect=lambda *a: next(states)), \
                mock.patch.object(wifi17, 'confirm_action') as confirm:
            wifi17.install_wifi17(project, ssh, mock.MagicMock(), verify=lambda: {'installation_id': 'x'})
        return ssh, confirm, project

    def test_adds_only_absent_files_after_the_typed_token(self):
        before = {'Firmware/C-4350__s-C5/pinotnoir.trx': 'absent', 'Firmware/C-4350__s-C5/pinotnoir.clmb': 'ours',
                  'PlatformConfig/iOS/pinotnoir-PlatformConfig.plist': 'absent'}
        ssh, confirm, project = self.run_install(before)
        self.assertEqual(confirm.call_args[0][1], wifi17.TOKEN)
        script = ssh.scripts[0]
        tar_line = next(l for l in script.splitlines() if l.startswith('/usr/bin/tar'))
        self.assertIn('Firmware/C-4350__s-C5/pinotnoir.trx', tar_line)
        self.assertIn('PlatformConfig/iOS/pinotnoir-PlatformConfig.plist', tar_line)
        self.assertNotIn('pinotnoir.clmb', tar_line)                 # already the pinned copy: never re-extracted
        self.assertTrue(tar_line.startswith('/usr/bin/tar -xpf /mnt8/plusra1n-wifi.tar -C /mnt8' + wifi17.DEXT + ' '))
        removals = [l for l in script.splitlines() if l.startswith('rm ')]
        self.assertEqual(removals, ['rm /mnt8/plusra1n-wifi.tar'])
        self.assertNotRegex(script, r'rm -r|chmod|chown|mv |ln ')
        project.record.assert_called_once()
        self.assertEqual(project.record.call_args[0][0], wifi17.STAGE)

    def test_refuses_a_foreign_file_before_any_write(self):
        before = dict.fromkeys(self.FILES, 'absent')
        before['PlatformConfig/iOS/pinotnoir-PlatformConfig.plist'] = 'foreign'
        with self.assertRaises(PortError):
            self.run_install(before)

    def test_nothing_to_write_when_all_present(self):
        ssh, confirm, _ = self.run_install(dict.fromkeys(self.FILES, 'ours'))
        confirm.assert_not_called()
        self.assertEqual(ssh.scripts, [])

    def test_a_file_missing_after_the_write_fails(self):
        after = dict.fromkeys(self.FILES, 'ours')
        after['Firmware/C-4350__s-C5/pinotnoir.trx'] = 'absent'
        with self.assertRaises(PortError):
            self.run_install(dict.fromkeys(self.FILES, 'absent'), after)


class RemoveTests(unittest.TestCase):
    def test_removes_only_pinned_copies_and_empty_folders_of_ours(self):
        files = {'Firmware/C-4350__s-C5/pinotnoir.trx': 'a' * 64, 'Firmware/C-4350__s-C2/pinotnoir.trx': 'b' * 64}
        states = iter([{'Firmware/C-4350__s-C5/pinotnoir.trx': 'ours', 'Firmware/C-4350__s-C2/pinotnoir.trx': 'foreign'},
                       {'Firmware/C-4350__s-C5/pinotnoir.trx': 'absent', 'Firmware/C-4350__s-C2/pinotnoir.trx': 'foreign'}])
        ssh = FakeSSH()
        pins = [{'path': k, 'sha256': v} for k, v in files.items()]
        with mock.patch.object(wifi17, 'load_pins', return_value=pins), \
                mock.patch.object(wifi17, 'remote_states', side_effect=lambda *a: next(states)), \
                mock.patch.object(wifi17, 'confirm_action') as confirm:
            wifi17.remove_wifi17(mock.MagicMock(), ssh, mock.MagicMock(), verify=lambda: {'installation_id': 'x'})
        self.assertEqual(confirm.call_args[0][1], wifi17.REMOVE_TOKEN)
        lines = ssh.scripts[0].splitlines()
        self.assertIn(f'rm /mnt8{wifi17.DEXT}/Firmware/C-4350__s-C5/pinotnoir.trx', lines)
        self.assertNotIn(f'rm /mnt8{wifi17.DEXT}/Firmware/C-4350__s-C2/pinotnoir.trx', lines)   # foreign: left alone
        for line in lines:
            self.assertFalse(line.startswith('rm -'), line)
            if line.startswith('rmdir'):
                self.assertTrue(any(f'{wifi17.DEXT}/{folder} ' in line for folder in wifi17.OUR_FOLDERS), line)


class SourceTests(unittest.TestCase):
    def test_write_paths_stay_inside_the_dext(self):
        code = (ROOT / 'src/plusra1n/wifi17.py').read_text()
        self.assertEqual(wifi17.DEXT, '/System/Library/DriverExtensions/com.apple.DriverKit-AppleBCMWLAN.dext')
        self.assertNotIn('rm -rf', code)
        self.assertNotIn('nvram', code.lower().replace('nvram, ', ''))
        self.assertEqual(re.findall(r"confirm_action\(", code).__len__(), 2)

    def test_wired_into_install17_and_cli(self):
        install17 = (ROOT / 'src/plusra1n/install17.py').read_text()
        cli = (ROOT / 'src/plusra1n/cli.py').read_text()
        for step in ("'wifi-build'", "'wifi'", "'wifi-remove'"):
            self.assertIn(step, install17)
            self.assertIn(step, cli)
        self.assertIn('check_wifi17(project, ssh)', install17)


if __name__ == '__main__':
    unittest.main()
