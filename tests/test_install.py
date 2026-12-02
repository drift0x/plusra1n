"""Destructive deployment is tested against a simulated phone, never hardware."""

import hashlib
import io
import json
import os
import plistlib
import struct
import subprocess
import tarfile
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from plusra1n.core import PortError, Project
from plusra1n.install import (TARGET, container_mounts, delete_tool, deletion_plan, install_rootfs,
                                 install_preboot, inventory, ramdisk_root, unmount_container, verify_ramdisk)
from plusra1n.install_media import apfs_size, archive_entries
from plusra1n.rootfs_patches import patch_script
from plusra1n.signing import verify_detached

ROOT = Path(__file__).resolve().parents[1]
ROLES = [1, 64, 256, 128, 320, 16, 192]
SW_VERS = 'ProductName:\tiPhone OS\nProductVersion:\t16.1\nBuildVersion:\t20B82\n'


def registry(volumes):
    return [{'BSD Name': 'disk0s1', 'IORegistryEntryChildren': [
        {'BSD Name': 'disk1', 'IORegistryEntryChildren': [
            {'IOClass': 'AppleAPFSContainer', 'UUID': 'container-A', 'IORegistryEntryChildren': [
                {'BSD Name': 'disk1s' + str(index), 'UUID': row['uuid'], 'FullName': row['name'], 'RoleValue': row['role']}
                for index, row in sorted(volumes.items())]}]}]}]


class Phone:
    def __init__(self, extra=()):
        self.volumes = {index: {'device': f'/dev/disk1s{index}', 'uuid': 'stock-' + str(index),
                               'name': ['System', 'Data', 'xART', 'Baseband Data', 'Hardware', 'Preboot', 'Update'][index-1],
                               'role': role} for index, role in enumerate(ROLES, 1)}
        for index in extra:
            self.volumes[index] = {'device': f'/dev/disk1s{index}', 'uuid': 'old-' + str(index), 'name': 'old', 'role': 4}
        self.mounted = {'/mnt1': '/dev/disk1s1', '/mnt2': '/dev/disk1s2', '/mnt6': '/dev/disk1s6'}
        self.commands = []
        self.fail_unmount = False
        self.fail_upload = False
        self.free_kib = 12 * 1024 * 1024          # 12 GiB free in the container by default
        self.has_df = True
        self.has_helper = False

    def info(self):
        return inventory(plistlib.dumps(registry(self.volumes)))

    def run(self, command, **kwargs):
        self.commands.append(command)
        if command == '/usr/sbin/ioreg -l -w 0':
            return plistlib.dumps(registry(self.volumes)).decode()
        if command == '/sbin/mount':
            return '/dev/md0 on / (hfs, local)\n' + ''.join(device + ' on ' + path + ' (apfs, local)\n' for path, device in self.mounted.items())
        if command.startswith('/sbin/umount '):
            if self.fail_unmount:
                raise PortError('Device busy')
            self.mounted.pop(command.split(' ', 1)[1])
        elif command.startswith('/sbin/apfs_deletefs '):
            assert not self.mounted
            self.volumes.pop(int(command.split('disk1s')[1]))
        elif command.startswith('/sbin/newfs_apfs '):
            assert not self.mounted
            assert set(self.volumes) in (set(range(1, 8)), set(range(2, 8)))
            self.volumes[8] = {'device': '/dev/disk1s8', 'uuid': 'new-8', 'name': 'Xystem', 'role': 4}
        elif command.startswith('/System/Library/Filesystems/apfs.fs/apfs_invert '):
            assert not self.mounted
        elif command.startswith('if [ -d /mnt6/'):
            return 'FOUND'
        elif command.startswith('/usr/local/bin/plusra1n-statfs '):
            path = command.split(' ', 1)[1]
            assert path in self.mounted, path
            return f'{self.free_kib * 1024} 4096 3898559 {path}\n'
        elif command.startswith('/bin/df -k '):
            path = command.split(' ', 2)[2]
            assert path in self.mounted, path
            return f'Filesystem 1024-blocks Used Available Capacity Mounted on\n{self.mounted[path]} 15624960 1 {self.free_kib} 1% {path}\n'
        return ''

    def script(self, script, **kwargs):
        self.commands.append(script)
        if 'for p in /sbin/apfs_deletefs' in script:
            return '/sbin/apfs_deletefs\n'
        if 'for p in /usr/local/bin/plusra1n-statfs' in script:
            return ('/usr/local/bin/plusra1n-statfs\n' if self.has_helper else '/bin/df\n' if self.has_df else '')
        if '/sbin/mount_apfs -o ro /dev/disk1s6 /mnt6' in script:
            self.mounted['/mnt6'] = '/dev/disk1s6'
        if '/sbin/mount_apfs /dev/disk1s8 /mnt8' in script:
            self.mounted['/mnt8'] = '/dev/disk1s8'
        if '/sbin/mount_apfs /dev/disk1s6 /mnt6' in script:
            self.mounted['/mnt6'] = '/dev/disk1s6'
        return ''

    def upload(self, source, destination, **kwargs):
        self.commands.append('UPLOAD ' + destination)
        if self.fail_upload:
            raise PortError('SCP failed')

    def target_version(self):
        return {'ProductVersion': '16.1', 'ProductBuildVersion': '20B82'}


class InstallTests(unittest.TestCase):
    def project(self, temp):
        root = Path(temp)
        (root / 'profiles').mkdir()
        for name in ('d10-20b82.json', 'sources.lock.json'):
            (root / 'profiles' / name).write_bytes((ROOT / 'profiles' / name).read_bytes())
        project = Project(root)
        project.record('device', {'identity': {'ECID': '0x1234'}})
        media = root / 'work/install-media'
        media.mkdir()
        (media / 'root.dmg').write_bytes(b'raw APFS fixture')
        return project

    MEDIA = {'artifacts': {'root': {'sha256': 'root-hash', 'size': int(4.48 * 1024**3)},
                           'system': {'entries': [{'kind': 'file', 'size': int(2.94 * 1024**3)}]},
                           'app': {'entries': [{'kind': 'file', 'size': 10 * 1024**2}]}}}

    def deploy(self, project, phone):
        media = self.MEDIA
        with patch('plusra1n.install.verify_ramdisk', return_value=phone.info()), patch('plusra1n.install.confirm_action') as confirm:
            result = install_rootfs(project, phone, media)
            return result, confirm

    def test_inventory_binds_physical_store_and_preserves_seven_stock_roles(self):
        phone = Phone((8, 9, 10))
        data = registry(phone.volumes)
        info = inventory(plistlib.dumps(data))
        self.assertEqual([row['device'] for row in deletion_plan(info)], ['/dev/disk1s10', '/dev/disk1s9', '/dev/disk1s8'])
        data[0]['BSD Name'] = 'disk0s2'
        with self.assertRaisesRegex(PortError, 'physical store'):
            inventory(plistlib.dumps(data))
        phone.volumes[2]['role'] = 4
        with self.assertRaisesRegex(PortError, 'Stock APFS roles'):
            phone.info()

    def test_rootfs_flow_unmounts_every_volume_and_never_calls_mount_filesystems(self):
        with tempfile.TemporaryDirectory() as temp, redirect_stdout(io.StringIO()):
            project, phone = self.project(temp), Phone((8, 9))
            result, confirm = self.deploy(project, phone)
            self.assertEqual(confirm.call_args.args[1], 'DELETE disk1s9 disk1s8')
            deleted = [command for command in phone.commands if command.startswith('/sbin/apfs_deletefs ')]
            self.assertEqual(deleted, ['/sbin/apfs_deletefs /dev/disk1s9', '/sbin/apfs_deletefs /dev/disk1s8'])
            self.assertEqual(set(phone.volumes), set(range(1, 9)))
            self.assertEqual(result['volume_uuid'], 'new-8')
            self.assertEqual(phone.mounted, {'/mnt8': '/dev/disk1s8'})
            self.assertFalse(any('mount_filesystems' in command for command in phone.commands))
            self.assertEqual([command for command in phone.commands if command.startswith('UPLOAD ')], ['UPLOAD /mnt8/root.dmg'])
            self.assertFalse(any('helper' in command or '/tmp/' in command for command in phone.commands))
            self.assertLess(phone.commands.index('UPLOAD /mnt8/root.dmg'), phone.commands.index('/System/Library/Filesystems/apfs.fs/apfs_invert -d /dev/disk0s1 -s 8 -n root.dmg'))
            self.assertEqual(project.stage('install-rootfs')['installation_id'], result['installation_id'])

    def test_clean_stock_layout_still_requires_explicit_install_confirmation(self):
        with tempfile.TemporaryDirectory() as temp, redirect_stdout(io.StringIO()):
            project, phone = self.project(temp), Phone()
            _, confirm = self.deploy(project, phone)
            self.assertEqual(confirm.call_args.args[1], 'INSTALL DISK1S8')
            self.assertFalse(any('apfs_deletefs /dev/' in command for command in phone.commands))

    def test_not_enough_free_space_refuses_before_confirmation_or_any_change(self):
        with tempfile.TemporaryDirectory() as temp, redirect_stdout(io.StringIO()):
            project, phone = self.project(temp), Phone()
            phone.free_kib = 6 * 1024 * 1024        # 6 GiB free: image + Cryptex + margin is ~9.4 GiB
            with patch('plusra1n.install.verify_ramdisk', return_value=phone.info()), \
                 patch('plusra1n.install.confirm_action') as confirm:
                with self.assertRaisesRegex(PortError, 'Not enough free space'):
                    install_rootfs(project, phone, self.MEDIA)
            confirm.assert_not_called()
            changing = ('/sbin/newfs_apfs ', '/sbin/apfs_deletefs ', 'UPLOAD ', '/sbin/umount ',
                        '/System/Library/Filesystems/apfs.fs/apfs_invert -d')
            self.assertFalse([c for c in phone.commands if c.startswith(changing)])
            self.assertEqual([c for c in phone.commands if not c.startswith('[ -x ')],
                             [c for c in phone.commands if c.startswith(('for p in /usr/local/bin/plusra1n-statfs', '/sbin/mount', '/bin/df -k '))])

    def test_missing_df_refuses_and_space_probe_is_read_only(self):
        from plusra1n.install import install_space_needed, parse_df_available
        self.assertAlmostEqual(install_space_needed(self.MEDIA) / 1024**3, 4.48 + 2.94 + 0.01 + 2, places=1)
        self.assertEqual(parse_df_available('Filesystem 1024-blocks Used Available Capacity Mounted on\n'
                                            '/dev/disk1s6 15624960 1 2048 1% /mnt6\n'), 2048 * 1024)
        with tempfile.TemporaryDirectory() as temp, redirect_stdout(io.StringIO()):
            project, phone = self.project(temp), Phone()
            phone.has_df = False
            with patch('plusra1n.install.verify_ramdisk', return_value=phone.info()), \
                 patch('plusra1n.install.confirm_action') as confirm:
                with self.assertRaisesRegex(PortError, 'Neither plusra1n-statfs nor df'):
                    install_rootfs(project, phone, self.MEDIA)
            confirm.assert_not_called()
            # nothing mounted: the probe mounts Preboot read-only, measures, and unmounts it again
            phone2 = Phone(); phone2.mounted = {}
            from plusra1n.install import container_free_bytes
            self.assertEqual(container_free_bytes(phone2), 12 * 1024**3)
            self.assertTrue(any('/sbin/mount_apfs -o ro /dev/disk1s6 /mnt6' in c for c in phone2.commands))
            self.assertNotIn('/mnt6', phone2.mounted)
            self.assertFalse(any('mount_apfs -o rw' in c for c in phone2.commands))
            # the bundled helper is preferred and parsed (real output measured on the phone, session 4)
            phone3 = Phone(); phone3.has_helper = True; phone3.free_kib = 5729736   # 5,867,249,664 bytes
            self.assertEqual(container_free_bytes(phone3), 5867249664)
            self.assertTrue(any(c.startswith('/usr/local/bin/plusra1n-statfs ') for c in phone3.commands))

    def test_cancel_or_busy_unmount_stops_before_delete_create_or_invert(self):
        with tempfile.TemporaryDirectory() as temp, redirect_stdout(io.StringIO()):
            project, phone = self.project(temp), Phone((8,))
            media = self.MEDIA
            with patch('plusra1n.install.verify_ramdisk', return_value=phone.info()), patch('plusra1n.install.confirm_action', side_effect=PortError('cancelled')):
                with self.assertRaisesRegex(PortError, 'cancelled'):
                    install_rootfs(project, phone, media)
            self.assertFalse(any(command.startswith('/sbin/apfs_deletefs ') or command.startswith('/sbin/newfs_apfs ') for command in phone.commands))
            phone.fail_unmount = True
            with self.assertRaisesRegex(PortError, 'Device busy'):
                self.deploy(project, phone)
            self.assertFalse(any(command.startswith('/sbin/apfs_deletefs ') or 'apfs_invert -d' in command for command in phone.commands))

    def test_scp_failure_never_runs_invert_or_records_completed_root(self):
        with tempfile.TemporaryDirectory() as temp, redirect_stdout(io.StringIO()):
            project, phone = self.project(temp), Phone()
            phone.fail_upload = True
            with self.assertRaisesRegex(PortError, 'SCP failed'):
                self.deploy(project, phone)
            self.assertFalse(any('apfs_invert -d' in command for command in phone.commands))
            self.assertNotIn('install-rootfs', project.read_state()['stages'])

    def test_mount_filter_catches_physical_and_synthesized_nodes(self):
        text = '/dev/md0 on / (hfs, local)\n/dev/disk0s1s2 on /mnt2 (apfs, local)\n/dev/disk1s6 on /mnt6 (apfs, local)\n'
        self.assertEqual(container_mounts(text), [('/dev/disk0s1s2', '/mnt2'), ('/dev/disk1s6', '/mnt6')])
        with self.assertRaises(PortError):
            container_mounts('/dev/disk1s8 unparseable mount')

    def test_actual_sshrd_root_device_hfs_alias_is_accepted(self):
        actual = 'root_device on / (hfs, local, read-only)\ndevfs on /dev (devfs, local, nosuid, nobrowse)\n'
        self.assertTrue(ramdisk_root(actual))
        self.assertTrue(ramdisk_root('/dev/md0 on / (hfs, local)\n'))
        self.assertTrue(ramdisk_root('/dev/md0s1 on / (hfs, local, read-only)\n'))
        for invalid in ('root_device on / (apfs, local, read-only)\n',
                        '/dev/disk1s8 on / (apfs, local)\n',
                        '/dev/disk1s1 on / (hfs, local)\n',
                        'root_device on /mnt8 (hfs, local)\n',
                        'root_device on / (hfs, local)\n/dev/md0 on / (hfs, local)\n'):
            self.assertFalse(ramdisk_root(invalid), invalid)

    def test_root_device_hfs_alias_passes_the_entire_readonly_preflight(self):
        with tempfile.TemporaryDirectory() as temp, redirect_stdout(io.StringIO()):
            project = self.project(temp)
            project.record('boot-ios16-sshrd', {})
            chosen = plistlib.dumps([{'unique-chip-id': (0x1234).to_bytes(8, 'little')}]).decode()
            ssh = Mock()
            ssh.run.side_effect = [SW_VERS, 'root_device on / (hfs, local, read-only)\n', chosen,
                                   'iPhone9,1\n', plistlib.dumps(registry(Phone().volumes)).decode()]
            with patch('plusra1n.install.require_confirmed'):
                result = verify_ramdisk(project, ssh)
            self.assertEqual(set(result['volumes']), set(range(1, 8)))
            ssh.script.assert_not_called()
            ssh.upload.assert_not_called()

    def test_full_ios_or_wrong_ecid_is_rejected_without_modification(self):
        with tempfile.TemporaryDirectory() as temp, redirect_stdout(io.StringIO()):
            project = self.project(temp)
            project.record('boot-ios16-sshrd', {})
            ssh = Mock()
            ssh.run.side_effect = [SW_VERS, '/dev/disk1s8 on / (apfs, local)\n']
            with patch('plusra1n.install.require_confirmed'), self.assertRaisesRegex(PortError, 'not a ramdisk'):
                verify_ramdisk(project, ssh)
            chosen = plistlib.dumps([{'unique-chip-id': (0x999).to_bytes(8, 'little')}]).decode()
            ssh.run.side_effect = [SW_VERS, '/dev/md0 on / (hfs, local)\n', chosen]
            with patch('plusra1n.install.require_confirmed'), self.assertRaisesRegex(PortError, 'ECID'):
                verify_ramdisk(project, ssh)
            ssh.script.assert_not_called()

    def test_sw_vers_mismatch_stops_before_any_other_device_command(self):
        with tempfile.TemporaryDirectory() as temp:
            project = self.project(temp)
            project.record('boot-ios16-sshrd', {})
            for output in (SW_VERS.replace('16.1', '15.6'), SW_VERS.replace('20B82', 'wrong-build'), ''):
                ssh = Mock()
                ssh.run.return_value = output
                with patch('plusra1n.install.require_confirmed'), self.assertRaisesRegex(PortError, 'sw_vers must report'):
                    verify_ramdisk(project, ssh)
                ssh.run.assert_called_once_with('/usr/bin/sw_vers')
                ssh.script.assert_not_called()
                ssh.upload.assert_not_called()

    def test_missing_delete_utility_is_detected_before_deletion(self):
        ssh = Mock()
        ssh.script.return_value = ''
        with self.assertRaisesRegex(PortError, 'No supported'):
            delete_tool(ssh)
        ssh.run.assert_not_called()

    def test_raw_container_check_rejects_gpt_and_truncated_data(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'root.dmg'
            block = bytearray(4096)
            block[32:36] = b'NXSB'
            struct.pack_into('<IQ', block, 36, 4096, 1)
            path.write_bytes(block)
            self.assertEqual(apfs_size(path), 4096)
            path.write_bytes(b'GPT' + block)
            with self.assertRaisesRegex(PortError, 'raw APFS'):
                apfs_size(path)
            path.write_bytes(block + b'trailing')
            with self.assertRaisesRegex(PortError, 'length'):
                apfs_size(path)

    def test_unsafe_archive_paths_and_symlink_traversal_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'payload.tar.gz'
            for name in ('../escaped', '/usr/file', 'Volumes/cryptex/usr/file'):
                with tarfile.open(path, 'w:gz') as archive:
                    entry = tarfile.TarInfo(name)
                    entry.size = 1
                    archive.addfile(entry, io.BytesIO(b'x'))
                with self.assertRaises(PortError):
                    archive_entries(path)
            with tarfile.open(path, 'w:gz') as archive:
                entry = tarfile.TarInfo('usr/lib')
                entry.type, entry.linkname = tarfile.SYMTYPE, '../System'
                archive.addfile(entry)
                entry = tarfile.TarInfo('usr/lib/escaped')
                archive.addfile(entry, io.BytesIO(b''))
            with self.assertRaisesRegex(PortError, 'traverses a symlink'):
                archive_entries(path)

    def test_preboot_uses_ticket_hash_and_runtime_absolute_links(self):
        with tempfile.TemporaryDirectory() as temp, redirect_stdout(io.StringIO()):
            project, phone = self.project(temp), Phone((8,))
            stage = {'installation_id': 'abc'}
            project.record('capture', {'preboot_hash': 'A' * 96})
            project.record('install-cryptex', stage)
            with patch('plusra1n.install.verify_target', return_value=stage):
                install_preboot(project, phone)
            script = '\n'.join(phone.commands)
            self.assertIn('/mnt6/' + 'A' * 96 + '/usr/standalone/firmware', script)
            self.assertIn('ln -sfn /usr/libexec /mnt6/Cryptexes/App/usr/libexec', script)
            self.assertNotIn('ln -s /System /mnt6/', script)
            self.assertNotIn('ln -s /mnt8', script)
            self.assertFalse(any('apfs_deletefs ' in command for command in phone.commands))

    def test_patch_install_script_preserves_backups_and_checks_all_before_writes(self):
        record = {'variants': {'without-ssh': {'files': [
            {'path': 'usr/libexec/watchdogd', 'mode': 0o755, 'sha256': 'a'*64},
            {'path': 'System/Library/DriverExtensions/test.dext/program', 'mode': 0o755, 'sha256': 'b'*64}]}}}
        script = patch_script(record, 'without-ssh', '/mnt8/.stage')
        # Resumable: an existing .bak (from a crashed attempt) is kept, never overwritten by the move.
        self.assertIn('if [ ! -e /mnt8/usr/libexec/watchdogd.bak ]', script)
        self.assertNotIn('helper', script)
        self.assertNotIn('sha256', script)
        self.assertIn('/mnt8/usr/libexec/watchdogd.bak', script)
        self.assertIn('/mnt8/usr/local/share/plusra1n-backups/System/Library/DriverExtensions/test.dext/program.bak', script)
        self.assertNotIn('test.dext/program /mnt8/System/Library/DriverExtensions/test.dext/program.bak', script)
        result = subprocess.run(['/bin/sh', '-n'], input=script, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_actual_patch_script_installs_files_and_retains_originals_in_a_fixture(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'root'
            stage = Path(temp) / 'payload'
            rows = []
            for relative in ('usr/libexec/watchdogd', 'System/Library/DriverExtensions/test.dext/program'):
                for base, content in [(root, b'original'), (stage, b'candidate')]:
                    path = base / relative
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(content)
                rows.append({'path': relative, 'mode': 0o755, 'sha256': hashlib.sha256(b'candidate').hexdigest()})
            (root / 'usr/sbin').mkdir()
            (root / 'usr/sbin/fairplayd.A2').write_bytes(b'original A2')
            (root / 'usr/sbin/fairplayd.H2').write_bytes(b'original H2')
            # Owner changes are stubbed: this test must not require root on the Mac.
            commands = Path(temp) / 'commands'
            commands.mkdir()
            (commands / 'chown').write_text('#!/bin/sh\nexit 0\n')
            (commands / 'chown').chmod(0o755)
            env = {**os.environ, 'PATH': str(commands) + ':' + os.environ.get('PATH', '')}
            record = {'variants': {'without-ssh': {'files': rows}}}
            script = patch_script(record, 'without-ssh', str(stage)).replace('/mnt8', str(root))
            result = subprocess.run(['/bin/sh', '-eu'], input=script, text=True, capture_output=True, env=env)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((root / rows[0]['path']).read_bytes(), b'candidate')
            self.assertEqual((root / (rows[0]['path'] + '.bak')).read_bytes(), b'original')
            # Running it again (as after a crash) keeps the original backup and the patched file.
            again = subprocess.run(['/bin/sh', '-eu'], input=script, text=True, capture_output=True, env=env)
            self.assertEqual(again.returncode, 0, again.stderr)
            self.assertEqual((root / rows[0]['path']).read_bytes(), b'candidate')
            self.assertEqual((root / (rows[0]['path'] + '.bak')).read_bytes(), b'original')
            backup = root / ('usr/local/share/plusra1n-backups/' + rows[1]['path'] + '.bak')
            self.assertEqual(backup.read_bytes(), b'original')
            self.assertFalse((root / (rows[1]['path'] + '.bak')).exists())
            self.assertEqual(os.readlink(root / 'usr/sbin/fairplayd.A2'), 'fairplayd.H2')
            self.assertEqual((root / 'usr/sbin/fairplayd.A2.bak').read_bytes(), b'original A2')

    def test_detached_cache_signature_detects_changed_content(self):
        data = b'cache content'
        cd = bytearray(44)
        struct.pack_into('>IIIIIIIII', cd, 0, 0xfade0c02, 76, 0x20001, 2, 44, 0, 0, 1, len(data))
        cd[36:40] = bytes([32, 2, 0, 12])
        cd.extend(hashlib.sha256(data).digest())
        blob = struct.pack('>IIIII', 0xfade0cc0, 20 + len(cd), 1, 0, 20) + cd
        self.assertEqual(verify_detached(blob, data)[0]['pages'], 1)
        with self.assertRaisesRegex(PortError, 'page hash mismatch'):
            verify_detached(blob, b'CACHE content')


if __name__ == '__main__':
    unittest.main()


class ReclaimLayoutTests(unittest.TestCase):
    def info(self, slots):
        return {'uuid': 'C', 'volumes': {n: {'device': f'/dev/disk1s{n}', 'role': r} for n, r in slots.items()}}

    def test_stock_slots_follow_slot_1(self):
        from plusra1n.install import stock_slots
        full = dict(zip(range(1, 8), [1, 64, 256, 128, 320, 16, 192]))
        self.assertEqual(stock_slots(self.info(full)), set(range(1, 8)))
        del full[1]
        self.assertEqual(stock_slots(self.info(full)), set(range(2, 8)))

    def test_missing_system_requires_a_recorded_reclaim_for_this_container(self):
        from plusra1n.install import require_known_layout
        from plusra1n.core import PortError
        slots = dict(zip(range(2, 8), [64, 256, 128, 320, 16, 192]))
        class P:
            def __init__(self, stages): self.stages = stages
            def read_state(self): return {'stages': self.stages}
        with self.assertRaises(PortError):
            require_known_layout(P({}), self.info(slots))
        with self.assertRaises(PortError):
            require_known_layout(P({'reclaim-stock-system': {'container_uuid': 'OTHER'}}), self.info(slots))
        require_known_layout(P({'reclaim-stock-system': {'container_uuid': 'C'}}), self.info(slots))
        require_known_layout(P({}), self.info({1: 1, **slots}))

    def test_cli_offers_the_reclaim_step(self):
        from pathlib import Path
        source = (Path(__file__).resolve().parents[1] / 'src/plusra1n/cli.py').read_text()
        self.assertIn("'reclaim-stock-system'", source)
        self.assertIn('reclaim_stock_system(project, ssh, media)', source)
        self.assertIn("_ensure_install_media(project, full=True)", source)


class SystemPlaceholderTests(unittest.TestCase):
    STOCK = dict(zip(range(2, 8), [64, 256, 128, 320, 16, 192]))

    def project(self, reclaim='C', volume_uuid='X8'):
        class P:
            def read_state(self):
                return {'stages': {'reclaim-stock-system': {'container_uuid': reclaim}}}
            def stage(self, name):
                assert name == 'install-rootfs'
                return {'container_uuid': 'C', 'volume_uuid': volume_uuid}
        return P()

    def info(self, extra=None, with_system=False):
        volumes = {n: {'device': f'/dev/disk1s{n}', 'role': r, 'uuid': f'U{n}', 'name': f'v{n}'} for n, r in self.STOCK.items()}
        volumes[8] = {'device': '/dev/disk1s8', 'role': 4, 'uuid': 'X8', 'name': 'Xystem'}
        if with_system:
            volumes[1] = {'device': '/dev/disk1s1', 'role': 1, 'uuid': 'U1', 'name': 'System'}
        volumes.update(extra or {})
        return {'uuid': 'C', 'volumes': volumes}

    def test_creates_on_the_reclaimed_layout(self):
        from plusra1n.install import placeholder_plan
        self.assertEqual(placeholder_plan(self.project(), self.info()), 'create')

    def test_already_present_is_a_no_op(self):
        from plusra1n.install import placeholder_plan
        extra = {9: {'device': '/dev/disk1s9', 'role': 1, 'uuid': 'P', 'name': 'Plusra1nSystem'}}
        self.assertEqual(placeholder_plan(self.project(), self.info(extra)), 'present')

    def test_refuses_unknown_extra_volume(self):
        from plusra1n.install import placeholder_plan
        extra = {9: {'device': '/dev/disk1s9', 'role': 0, 'uuid': 'P', 'name': 'Other'}}
        with self.assertRaises(PortError):
            placeholder_plan(self.project(), self.info(extra))

    def test_placeholder_in_slot_1_counts_as_present(self):
        from plusra1n.install import placeholder_plan
        extra = {1: {'device': '/dev/disk1s1', 'role': 1, 'uuid': 'P', 'name': 'Plusra1nSystem'}}
        self.assertEqual(placeholder_plan(self.project(), self.info(extra)), 'present')

    def test_not_needed_when_stock_system_exists(self):
        from plusra1n.install import placeholder_plan
        self.assertEqual(placeholder_plan(self.project(), self.info(with_system=True)), 'not-needed')

    def test_refuses_without_recorded_reclaim_or_wrong_install(self):
        from plusra1n.install import placeholder_plan
        with self.assertRaises(PortError):
            placeholder_plan(self.project(reclaim='OTHER'), self.info())
        with self.assertRaises(PortError):
            placeholder_plan(self.project(volume_uuid='SOMETHING-ELSE'), self.info())

    def test_uses_the_lowercase_system_role_letter(self):
        from plusra1n import install
        self.assertEqual(install.SYSTEM_ROLE_LETTER, 's')
        source = (Path(__file__).resolve().parents[1] / 'src/plusra1n/install.py').read_text()
        self.assertIn("-o role={SYSTEM_ROLE_LETTER}", source)
        self.assertNotIn("role=S ", source)

    def test_cli_offers_the_step(self):
        source = (Path(__file__).resolve().parents[1] / 'src/plusra1n/cli.py').read_text()
        self.assertIn("'system-role-placeholder'", source)
        self.assertIn('system_role_placeholder(project, ssh)', source)


class FullIOSGuardTests(unittest.TestCase):
    def test_full_ios_gets_a_plain_message(self):
        from plusra1n.install import verify_ramdisk
        ssh = Mock()
        ssh.run.side_effect = PortError('Command returned 127: ssh: /usr/bin/sw_vers')
        project = Mock()
        project.stage.return_value = {'identity': {'ECID': '0x1'}}
        project.profile = {'target': {'version': '16.7.16'}}
        with patch('plusra1n.install.require_confirmed'), self.assertRaises(PortError) as caught:
            verify_ramdisk(project, ssh)
        self.assertIn('not the iOS 16.7.16 SSH ramdisk', str(caught.exception))   # names the selected version
        self.assertIn('Nothing was changed', str(caught.exception))
        ssh.script.assert_not_called()


class StagedAppsScriptTests(unittest.TestCase):
    def run_script(self, script):
        import subprocess
        script = script.replace('/usr/sbin/chown', ': chown').replace('/bin/', '').replace('sync\n', '')
        return subprocess.run(['/bin/sh', '-eu'], input=script, text=True, capture_output=True)

    def test_stage_copies_missing_apps_only(self):
        from plusra1n.install import stage_apps_script
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            src, dst = root / 'src', root / 'dst'
            for app in ('Tips.app', 'Stocks.app'):
                (src / app).mkdir(parents=True)
                (src / app / 'bin').write_text(app)
            dst.mkdir()
            (dst / 'Stocks.app').mkdir()
            result = self.run_script(stage_apps_script(['Stocks.app', 'Tips.app'], str(src), str(dst), str(root / 'scratch')))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((dst / 'Tips.app/bin').read_text(), 'Tips.app')
            self.assertEqual((dst / 'Stocks.app/bin').read_text(), 'Stocks.app')   # half-copied entry replaced

    def test_replace_keeps_backup_and_swaps_bundle(self):
        from plusra1n.install import replace_apps_script
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            src, container, backups = root / 'src', root / 'ABCD', root / 'backups'
            (src / 'Tips.app').mkdir(parents=True)
            (src / 'Tips.app/Tips').write_text('new')
            (container / 'Tips.app').mkdir(parents=True)
            (container / 'Tips.app/Tips').write_text('old')
            result = self.run_script(replace_apps_script([(str(container), 'Tips.app')], str(src), str(backups), str(root / 'staging')))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('replaced Tips.app', result.stdout)
            self.assertEqual((container / 'Tips.app/Tips').read_text(), 'new')
            self.assertEqual((backups / 'ABCD-Tips.app/Tips').read_text(), 'old')
            again = self.run_script(replace_apps_script([(str(container), 'Tips.app')], str(src), str(backups), str(root / 'staging')))
            self.assertNotEqual(again.returncode, 0)                  # refuses to overwrite a backup
            self.assertEqual((container / 'Tips.app/Tips').read_text(), 'new')


class CliNameTests(unittest.TestCase):
    def test_install_staged_apps_reaches_the_installer(self):
        # A same-named local import inside main() once made this name unbound (UnboundLocalError).
        from plusra1n.cli import main
        with tempfile.TemporaryDirectory() as temp, patch('plusra1n.cli.Project') as project_cls, \
             patch('plusra1n.cli.require_confirmed'), patch('plusra1n.cli.InstallSSH'), \
             patch('plusra1n.cli.installation_lock'), patch('plusra1n.cli.forward'), \
             patch('plusra1n.cli.stage_system_apps') as staged:
            main(['--project', temp, 'install', 'staged-apps'])
            staged.assert_called_once()


class AlreadyPlusra1nReclaimTests(unittest.TestCase):
    """In-place upgrade: Plusra1nSystem (+ optional Xystem) must make reclaim a no-op."""

    STOCK = dict(zip(range(2, 8), [64, 256, 128, 320, 16, 192]))

    def info(self, *, placeholder_slot=1, with_xystem=True):
        volumes = {n: {'device': f'/dev/disk1s{n}', 'role': r, 'uuid': f'U{n}', 'name': f'v{n}'}
                   for n, r in self.STOCK.items()}
        volumes[placeholder_slot] = {'device': f'/dev/disk1s{placeholder_slot}', 'role': 1,
                                     'uuid': 'P', 'name': 'Plusra1nSystem'}
        if with_xystem:
            volumes[8] = {'device': '/dev/disk1s8', 'role': 4, 'uuid': 'X8', 'name': 'Xystem'}
        return {'uuid': 'C', 'volumes': volumes}

    def test_reclaim_is_idempotent_when_plusra1nsystem_and_xystem_exist(self):
        from plusra1n.install import reclaim_stock_system, deletion_plan
        info = self.info(placeholder_slot=1, with_xystem=True)
        self.assertEqual([v['name'] for v in deletion_plan(info)], ['Xystem'])
        project = Mock()
        project.stage.return_value = {'identity': {'ECID': '0x1'}}
        project.read_state.return_value = {'stages': {}}
        ssh = Mock()
        with patch('plusra1n.install.verify_ramdisk', return_value=info), \
             patch('plusra1n.install.delete_tool', return_value='/sbin/apfs_deletefs'), \
             patch('plusra1n.install.container_free_bytes', return_value=5 * 1024**3), \
             redirect_stdout(io.StringIO()):
            freed = reclaim_stock_system(project, ssh, {'artifacts': {'root': {'size': 1}}})
        self.assertEqual(freed, 5 * 1024**3)
        project.record.assert_called_once()
        args = project.record.call_args[0]
        self.assertEqual(args[0], 'reclaim-stock-system')
        self.assertEqual(args[1]['state'], 'already-plusra1n')
        self.assertEqual(args[1]['placeholder_slots'], [1])
        ssh.run.assert_not_called()  # no apfs_deletefs / newfs

    def test_reclaim_accepts_placeholder_on_slot_9_with_xystem(self):
        from plusra1n.install import reclaim_stock_system
        info = self.info(placeholder_slot=9, with_xystem=True)
        project = Mock()
        project.stage.return_value = {'identity': {'ECID': '0x1'}}
        ssh = Mock()
        with patch('plusra1n.install.verify_ramdisk', return_value=info), \
             patch('plusra1n.install.delete_tool', return_value='/sbin/apfs_deletefs'), \
             patch('plusra1n.install.container_free_bytes', return_value=4 * 1024**3), \
             redirect_stdout(io.StringIO()):
            reclaim_stock_system(project, ssh, {'artifacts': {'root': {'size': 1}}})
        self.assertEqual(project.record.call_args[0][1]['placeholder_slots'], [9])
        ssh.run.assert_not_called()

    def test_install_rootfs_replaces_existing_xystem_beside_plusra1nsystem(self):
        with tempfile.TemporaryDirectory() as temp, redirect_stdout(io.StringIO()):
            root = Path(temp)
            (root / 'profiles').mkdir()
            for name in ('d10-20b82.json', 'sources.lock.json'):
                (root / 'profiles' / name).write_bytes((ROOT / 'profiles' / name).read_bytes())
            project = Project(root)
            project.record('device', {'identity': {'ECID': '0x1234'}})
            media_dir = root / 'work/install-media'
            media_dir.mkdir()
            (media_dir / 'root.dmg').write_bytes(b'raw APFS fixture')
            phone = Phone((8,))
            phone.volumes[1] = {'device': '/dev/disk1s1', 'uuid': 'P', 'name': 'Plusra1nSystem', 'role': 1}
            phone.volumes[8] = {'device': '/dev/disk1s8', 'uuid': 'old-8', 'name': 'Xystem', 'role': 4}
            media = InstallTests.MEDIA
            with patch('plusra1n.install.verify_ramdisk', return_value=phone.info()), \
                 patch('plusra1n.install.confirm_action') as confirm:
                record = install_rootfs(project, phone, media)
            self.assertEqual(confirm.call_args.args[1], 'DELETE disk1s8')
            self.assertEqual(record['volume_uuid'], 'new-8')
            self.assertEqual(phone.volumes[1]['name'], 'Plusra1nSystem')
            self.assertEqual(phone.volumes[8]['name'], 'Xystem')
            self.assertEqual([c for c in phone.commands if c.startswith('/sbin/apfs_deletefs ')],
                             ['/sbin/apfs_deletefs /dev/disk1s8'])
            self.assertTrue(any(c.startswith('/sbin/newfs_apfs ') for c in phone.commands))
            self.assertEqual(project.stage('install-rootfs')['volume_uuid'], 'new-8')


class DetectExistingPlusra1nTests(unittest.TestCase):
    def test_detects_stock_vs_plusra1n_layouts(self):
        from plusra1n.device import detect_existing_plusra1n
        ssh = Mock()
        ssh.run.side_effect = ['System', '']
        mount = '/dev/disk0s1s1 on /mnt1 (apfs, local)\n/dev/disk0s1s6 on /mnt6 (apfs, local)\n'
        stock = detect_existing_plusra1n(ssh, mount)
        self.assertFalse(stock['existing_plusra1n'])
        self.assertEqual(stock['system_volume'], 'System')
        self.assertEqual(stock['mnt1_device'], '/dev/disk0s1s1')
        ssh.run.side_effect = ['Plusra1nSystem', 'Xystem']
        prior = detect_existing_plusra1n(ssh, mount)
        self.assertTrue(prior['existing_plusra1n'])
        self.assertEqual(prior['xystem_volume'], 'Xystem')


class OverallProgressTests(unittest.TestCase):
    """install all reports one bar: each part owns a share, and work inside a part lands inside that share."""

    def test_parts_and_sub_spans_only_move_forward(self):
        import io
        from contextlib import redirect_stdout
        from plusra1n import console
        out = io.StringIO()
        with redirect_stdout(out):
            console.set_span(0.0, 0.55)
            console.progress(0, 'Installing the system image')
            with console.sub_span(0.0, 0.85):
                console.progress(0.5, 'Uploading root.dmg (1.7 / 3.4 GB)')
                console.progress(1.0, 'Uploaded root.dmg')
            console.progress(0.88, 'Converting the system image')
            console.set_span(0.55, 0.77)
            console.progress(0, 'Installing the Cryptex files')
            console.set_span(0.0, 1.0)
        values = [int(line.split('%')[0].split()[-1]) for line in out.getvalue().splitlines()]
        self.assertEqual(values, [0, 23, 47, 48, 55])
        self.assertTrue(all(line.startswith('Progress: ') and ' · ' in line for line in out.getvalue().splitlines()))
