"""The read-only xART backup (ios17-test sep-backup, docs/ios17-logs/76-sep-xart-plan.md section 5): gigalocker slot
checks, the container xid reader, and the run against a fake iOS 16.1 SSH ramdisk (no SSH, no device). The run may only
mount xART read-only, read and unmount."""

import contextlib
import hashlib
import json
import re
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

from plusra1n import cli
from plusra1n import ios17_tests as t
from plusra1n.core import PortError

UUID = 'EAC0D29E-4680-53DA-B52F-8B4BC16B9FB4'
NAME = UUID + '.gl'


def slot(kind, payload, revision, uuid=b'\0' * 16):
    body = bytes([0, kind]) + uuid + len(payload).to_bytes(4, 'little') + zlib.crc32(payload).to_bytes(4, 'little')
    body += revision.to_bytes(8, 'little') + payload
    return body + b'\0' * (t.GL_SLOT - len(body))


def gigalocker(*slots):
    data = b''.join(slots)
    return data + b'\0' * (t.GL_SIZE - len(data))


GL = gigalocker(slot(4, b'L' * 0x6f, 57, b'\x11' * 16), slot(1, b'U' * 0x208, 43), slot(0, b'', 0)[:0] + b'\0' * t.GL_SLOT,
                slot(2, b'S' * 0x14f, 61))


def nxsb(xid, desc_base=1, desc_blocks=4):
    block = bytearray(4096)
    block[0x10:0x18] = xid.to_bytes(8, 'little')
    block[0x20:0x24] = b'NXSB'
    block[0x24:0x28] = (4096).to_bytes(4, 'little')
    block[0x68:0x6c] = desc_blocks.to_bytes(4, 'little')
    block[0x70:0x78] = desc_base.to_bytes(8, 'little')
    return bytes(block)


class FakeRamdisk:
    """A fake iOS 16.1 SSH ramdisk: records every command, keeps track of the /mnt7 mount."""

    def __init__(self, gl=GL, sep='No', mount_flags='read-only', device='/dev/disk1s3', premounted='', reads=None,
                 name=NAME, uuid=UUID):
        self.gl, self.sep, self.flags, self.device, self.premounted = gl, sep, mount_flags, device, premounted
        self.reads = list(reads or [])
        self.name, self.uuid = name, uuid
        self.commands, self.mounted = [], False

    def sh(self, command, timeout=120):
        self.commands.append(command)
        if 'mount_apfs' in command:
            self.mounted = True
        if command.startswith('umount /mnt7'):
            self.mounted = False
        if command == 'mount':
            text = '/dev/md0 on / (hfs, local, read-only)\n' + self.premounted
            if self.mounted:
                text += f'{self.device} on /mnt7 (apfs, local, nosuid, {self.flags}, journaled, noatime, nobrowse)\n'
            return 0, text
        answers = [('uname -r', '22.1.0\n'), ('grep sep-booted', f'    "sep-booted" = {self.sep}\n'),
                   ('apfs.util -p /dev/disk1s3', 'xART\n'), ('nvram -p', 'auto-boot\ttrue\n'),
                   ('IODTNVRAMDiags', '"Generation" = 7\n'),
                   ('IOPlatformUUID', f'    "IOPlatformUUID" = "{self.uuid}"\n'),
                   ('ls -ln /mnt7', f'total 12288\n-rw-------  1 0  0  {len(self.gl)} Dec  2 22:06 {self.name}\n'),
                   ('ls -laeO@iR', 'metadata\n')]
        for key, value in answers:
            if key in command:
                return 0, value
        return 0, ''

    def out(self, command, timeout=120):
        return self.sh(command, timeout)[1]

    def _gl(self):
        return self.reads.pop(0) if self.reads else self.gl

    def pull(self, remote_path, local, timeout=300):
        self.commands.append('cat ' + remote_path)
        Path(local).write_bytes(self._gl())

    def read_bytes(self, command, timeout=300):
        self.commands.append(command)
        if command.startswith('dd if=/dev/rdisk0s1') and 'skip=' in command:
            return nxsb(3263) + nxsb(3300) + b'\0' * 8192
        if command.startswith('dd if=/dev/rdisk0s1'):
            return nxsb(3263)
        if command.startswith('dd if=/mnt7/'):
            return self._gl()
        raise AssertionError(command)

    darwin_major = t.Phone.darwin_major


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.project = mock.Mock()
        self.project.target = 'n66ap-20B82'
        self.project.root = root
        self.project.work = root / 'work/targets/n66ap-20B82'
        self.project.work.mkdir(parents=True)

    def run_backup(self, phone):
        with mock.patch.object(t, 'connect', lambda *a, **k: contextlib.nullcontext()), \
                mock.patch.object(t, 'Phone', lambda *a, **k: phone), mock.patch.object(t, 'say'):
            return t.sep_backup(self.project)

    def assert_read_only(self, phone):
        for command in phone.commands:
            for mount in re.findall(r'mount_apfs[^;|]*', command):
                self.assertTrue(mount.startswith('mount_apfs -o ro /dev/disk1s3 /mnt7'), mount)
            self.assertNotIn('seputil', command)
            self.assertNotRegex(command, r'\bof=|\bnewfs|\bsnaputil -[cdrs]|\bnvram [^-]|touch |chflags|chmod|chown|\brm ')

    def baseline(self, digest):
        folder = t.sep_dir(self.project)
        (folder / t.XART_BASELINE).write_text(json.dumps({'gl': NAME, 'sha256': digest}))


class SlotTableTests(unittest.TestCase):
    def test_reads_used_slots(self):
        slots = t.gl_slot_table(GL)
        self.assertEqual([(s['slot'], s['type'], s['revision']) for s in slots], [(0, 4, 57), (1, 1, 43), (3, 2, 61)])

    def test_rejects_a_bad_crc(self):
        data = bytearray(GL)
        data[t.GL_SLOT + 0x30] ^= 1
        with self.assertRaisesRegex(PortError, 'slot 1 fails its CRC32'):
            t.gl_slot_table(bytes(data))

    def test_rejects_wrong_size_duplicates_and_empty(self):
        with self.assertRaisesRegex(PortError, 'not 6291456'):
            t.gl_slot_table(GL[:-4096])
        with self.assertRaisesRegex(PortError, 'repeats a record id'):
            t.gl_slot_table(gigalocker(slot(1, b'a', 1), slot(1, b'b', 2)))
        with self.assertRaisesRegex(PortError, 'no records'):
            t.gl_slot_table(b'\0' * t.GL_SIZE)

    def test_the_mac_baseline_copy_parses_when_present(self):
        path = t.RESEARCH / '2026-12-06-sep17/xart/EAC0D29E-4680-53DA-B52F-8B4BC16B9FB4.gl'
        if not path.is_file():
            self.skipTest('private research copy not on this Mac')
        self.assertEqual(len(t.gl_slot_table(path.read_bytes())), 5)


class XidTests(unittest.TestCase):
    def test_newest_checkpoint_xid(self):
        self.assertEqual(t.nx_xids(nxsb(10), nxsb(10) + nxsb(12) + b'\0' * 4096),
                         {'block0_xid': 10, 'newest_checkpoint_xid': 12})

    def test_refuses_a_non_apfs_block(self):
        with self.assertRaises(PortError):
            t.nx_xids(b'\0' * 4096, b'')


class BackupRunTests(Base):
    def test_happy_path_is_read_only_and_records_everything(self):
        phone = FakeRamdisk()
        record = self.run_backup(phone)
        self.assert_read_only(phone)
        self.assertEqual(record['sha256'], hashlib.sha256(GL).hexdigest())
        self.assertEqual(len(record['slots']), 3)
        self.assertEqual(record['container_before'], {'block0_xid': 3263, 'newest_checkpoint_xid': 3300})
        self.assertFalse(phone.mounted, 'xART left mounted')
        self.assertEqual(sum('mount_apfs' in c for c in phone.commands), 2, 'mounted once, remounted once')
        folder = next(t.sep_dir(self.project).glob('backup-*'))
        self.assertEqual((folder / NAME).read_bytes(), GL)
        self.assertFalse((folder / 'read2.gl').exists())
        baseline = json.loads((t.sep_dir(self.project) / t.XART_BASELINE).read_text())
        self.assertEqual(baseline['sha256'], record['sha256'])

    def test_matches_the_baseline(self):
        self.baseline(hashlib.sha256(GL).hexdigest())
        self.assertTrue(self.run_backup(FakeRamdisk())['matches_baseline'])

    def test_stops_when_xart_changed_since_the_baseline_and_keeps_the_copy(self):
        self.baseline('0' * 64)
        with self.assertRaisesRegex(PortError, 'xART changed since the last verified copy'):
            self.run_backup(FakeRamdisk())
        folder = next(t.sep_dir(self.project).glob('backup-*'))
        self.assertEqual((folder / NAME).read_bytes(), GL)
        self.assertEqual(json.loads((t.sep_dir(self.project) / t.XART_BASELINE).read_text())['sha256'], '0' * 64)

    def test_stops_before_mounting_when_the_sep_is_running(self):
        phone = FakeRamdisk(sep='Yes')
        with self.assertRaisesRegex(PortError, 'sep-booted = No'):
            self.run_backup(phone)
        self.assertFalse(any('mount_apfs' in c for c in phone.commands))

    def test_stops_before_mounting_when_a_storage_volume_is_mounted(self):
        phone = FakeRamdisk(premounted='/dev/disk1s2 on /mnt2 (apfs, local)\n')
        with self.assertRaisesRegex(PortError, 'already mounted'):
            self.run_backup(phone)
        self.assertFalse(any('mount_apfs' in c for c in phone.commands))

    def test_unmounts_and_stops_on_a_writable_or_wrong_mount(self):
        for phone in (FakeRamdisk(mount_flags='journaled'), FakeRamdisk(device='/dev/disk1s2')):
            with self.assertRaisesRegex(PortError, 'not mounted read-only from /dev/disk1s3'):
                self.run_backup(phone)
            self.assertFalse(phone.mounted)
            self.assertFalse(any(c.startswith('cat /mnt7') for c in phone.commands))

    def test_stops_when_the_reads_differ(self):
        other = bytearray(GL)
        other[-1] = 1
        phone = FakeRamdisk(reads=[GL, GL, bytes(other)])
        with self.assertRaisesRegex(PortError, 'three reads of the gigalocker differ'):
            self.run_backup(phone)
        self.assertFalse(phone.mounted)

    def test_stops_when_the_name_is_not_the_platform_uuid(self):
        phone = FakeRamdisk(uuid='00000000-0000-0000-0000-000000000000')
        with self.assertRaisesRegex(PortError, 'not named after'):
            self.run_backup(phone)
        self.assertFalse(phone.mounted)
        self.assertFalse(any(c.startswith('cat /mnt7') for c in phone.commands))

    def test_refuses_the_ios17_boot(self):
        phone = FakeRamdisk()
        phone.sh = lambda command, timeout=120: (0, '23.6.0\n')
        with self.assertRaisesRegex(PortError, 'Darwin 22'):
            self.run_backup(phone)


class CliTests(unittest.TestCase):
    def test_sep_backup_is_an_ios17_test_action(self):
        args = cli.parser().parse_args(['ios17-test', 'sep-backup'])
        self.assertEqual(args.action, 'sep-backup')


if __name__ == '__main__':
    unittest.main()
