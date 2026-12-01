"""Capture fixed stock hardware inputs without any phone-side writes."""

import hashlib
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from plusra1n.core import PortError, Project
from plusra1n.stock_resources import (
    capture_stock, find_verified_stock_cache, populate_stock_without_mnt1, spec, stock_folder,
)

ROOT = Path(__file__).resolve().parents[1]


class StockTests(unittest.TestCase):
    def project(self, temp):
        root = Path(temp)
        (root / 'profiles').mkdir()
        for name in ('d10-20b82.json', 'sources.lock.json'):
            (root / 'profiles' / name).write_bytes((ROOT / 'profiles' / name).read_bytes())
        # Default-target capture reads profiles/stock-resources.json via profile_path.
        (root / 'profiles' / 'stock-resources.json').write_bytes((ROOT / 'profiles' / 'stock-resources.json').read_bytes())
        project = Project(root)
        project.record('device', {'identity': {'ECID': '0x1234'}})
        return project

    def fixture(self):
        names = ['Library/Audio/Tunings/D10/input', 'usr/share/firmware/multitouch/D10.mtprops']
        return {'schema': 1, 'build': '19H422', 'capture_directories': ['Library/Audio/Tunings/D10'],
                'capture_files': [names[1]], 'files': [{'path': name, 'size': 5,
                 'sha256': hashlib.sha256(b'stock').hexdigest()} for name in names]}

    def seed_cache(self, folder, fixture=None):
        fixture = fixture or self.fixture()
        for row in fixture['files']:
            target = folder / row['path']
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b'stock')
        return folder

    def test_profile_is_complete_and_missing_capture_is_actionable(self):
        self.assertEqual(len(spec(Project(ROOT))['files']), 248)
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(PortError, 'capture in the 15.6 SSHRD'):
                stock_folder(self.project(temp))

    def test_recursive_capture_publishes_only_after_all_host_hashes_pass(self):
        with tempfile.TemporaryDirectory() as temp, redirect_stdout(io.StringIO()):
            project, ssh = self.project(temp), Mock()
            def transfer(source, destination, **kwargs):
                if kwargs.get('recursive'):
                    target = destination / 'D10/input'
                else:
                    target = destination
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b'stock')
            ssh.transfer.side_effect = transfer
            with patch('plusra1n.stock_resources.spec', return_value=self.fixture()):
                folder = capture_stock(project, ssh)
                self.assertEqual(stock_folder(project), folder)
                self.assertEqual(ssh.transfer.call_count, 2)
                self.assertTrue(ssh.transfer.call_args_list[0].kwargs['recursive'])
                capture_stock(project, ssh)
                self.assertEqual(ssh.transfer.call_count, 2)
                project.record('device', {'identity': {'ECID': '0x9999'}})
                with self.assertRaisesRegex(PortError, 'different device'):
                    stock_folder(project)
            ssh.run.assert_not_called()
            ssh.script.assert_not_called()

    def test_failed_capture_never_records_completion_and_can_retry(self):
        with tempfile.TemporaryDirectory() as temp, redirect_stdout(io.StringIO()):
            project, ssh = self.project(temp), Mock()
            ssh.transfer.side_effect = PortError('disconnected')
            with patch('plusra1n.stock_resources.spec', return_value=self.fixture()):
                with self.assertRaises(PortError):
                    capture_stock(project, ssh)
            self.assertNotIn('stock-rootfs-resources', project.read_state()['stages'])
            self.assertFalse((project.work / 'devices/0x1234/stock-resources').exists())

    def test_require_mnt1_false_reuses_existing_folder(self):
        with tempfile.TemporaryDirectory() as temp, redirect_stdout(io.StringIO()):
            project, ssh = self.project(temp), Mock()
            with patch('plusra1n.stock_resources.spec', return_value=self.fixture()):
                folder = self.seed_cache(project.work / 'devices/0x1234/stock-resources')
                reused = capture_stock(project, ssh, require_mnt1=False)
                self.assertEqual(reused, folder)
                ssh.transfer.assert_not_called()
                self.assertEqual(project.stage('stock-rootfs-resources')['source'], 'existing-folder')

    def test_require_mnt1_false_copies_sibling_target_cache(self):
        with tempfile.TemporaryDirectory() as temp, redirect_stdout(io.StringIO()):
            project, ssh = self.project(temp), Mock()
            fixture = self.fixture()
            sibling = project.root / 'work/targets/n66ap-20B82/devices/0xabcd/stock-resources'
            self.seed_cache(sibling, fixture)
            with patch('plusra1n.stock_resources.spec', return_value=fixture):
                folder = capture_stock(project, ssh, require_mnt1=False)
            self.assertTrue(folder.is_dir())
            self.assertTrue((folder / fixture['files'][0]['path']).is_file())
            ssh.transfer.assert_not_called()
            self.assertTrue(project.stage('stock-rootfs-resources')['source'].startswith('local cache:'))

    def test_require_mnt1_false_copies_from_phone_xystem(self):
        with tempfile.TemporaryDirectory() as temp, redirect_stdout(io.StringIO()):
            project, ssh = self.project(temp), Mock()
            fixture = self.fixture()

            def run(command, **kwargs):
                if 'apfs.util -p /dev/disk0s1s8' in command:
                    return 'Xystem\n'
                if 'apfs.util -p' in command:
                    return '\n'
                if command == '/sbin/mount':
                    return '/dev/md0 on / (hfs, local)\n'
                if command == '/sbin/umount /mnt8':
                    return ''
                raise AssertionError(command)

            def transfer(source, destination, **kwargs):
                # source is 'root@127.0.0.1:/mnt8/...'
                relative = source.split(':/mnt8/', 1)[1].strip("'")
                if kwargs.get('recursive'):
                    target = destination / Path(relative).name / 'input'
                    # capture_directories transfer copies into parent; mimic /mnt1 behavior
                    if relative.endswith('D10'):
                        target = destination / 'D10' / 'input'
                else:
                    target = destination
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b'stock')

            ssh.run.side_effect = run
            ssh.script.return_value = ''
            ssh.transfer.side_effect = transfer
            with patch('plusra1n.stock_resources.spec', return_value=fixture), \
                 patch('plusra1n.stock_resources.find_verified_stock_cache', return_value=None), \
                 patch('plusra1n.stock_resources.copy_stock_from_ipsw', side_effect=PortError('no ipsw')):
                folder = capture_stock(project, ssh, require_mnt1=False)
            self.assertTrue((folder / fixture['files'][0]['path']).is_file())
            self.assertTrue(any('mount_apfs -o ro /dev/disk0s1s8 /mnt8' in str(c.args[0]) for c in ssh.script.call_args_list))
            self.assertEqual(project.stage('stock-rootfs-resources')['source'], 'xystem:/dev/disk0s1s8')

    def test_require_mnt1_false_reports_all_failed_fallbacks(self):
        with tempfile.TemporaryDirectory() as temp, redirect_stdout(io.StringIO()):
            project, ssh = self.project(temp), Mock()
            with patch('plusra1n.stock_resources.spec', return_value=self.fixture()), \
                 patch('plusra1n.stock_resources.find_verified_stock_cache', return_value=None), \
                 patch('plusra1n.stock_resources.copy_stock_from_xystem', side_effect=PortError('no xystem')), \
                 patch('plusra1n.stock_resources.copy_stock_from_ipsw', side_effect=PortError('no space')):
                with self.assertRaisesRegex(PortError, 'none of the fallbacks'):
                    capture_stock(project, ssh, require_mnt1=False)
            self.assertFalse((project.work / 'devices/0x1234/stock-resources').exists())

    def test_find_verified_stock_cache_skips_incomplete_trees(self):
        with tempfile.TemporaryDirectory() as temp:
            project = self.project(temp)
            fixture = self.fixture()
            bad = project.work / 'devices/0xdead/stock-resources'
            bad.mkdir(parents=True)
            (bad / 'Library/Audio/Tunings/D10').mkdir(parents=True)
            (bad / 'Library/Audio/Tunings/D10/input').write_bytes(b'nope')
            good = project.root / 'work/targets/other/devices/0x1/stock-resources'
            self.seed_cache(good, fixture)
            with patch('plusra1n.stock_resources.spec', return_value=fixture):
                self.assertEqual(find_verified_stock_cache(project), good)


if __name__ == '__main__':
    unittest.main()
