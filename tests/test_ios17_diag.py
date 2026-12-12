"""iOS 17 phone diagnostics and same-boot modem actions (ios17_diag; 78-baseband-plan.md sections 27-34)."""
import inspect
import plistlib
import struct
import tempfile
import unittest
import uuid
from contextlib import contextmanager
from pathlib import Path

from plusra1n import ios17_diag as d
from plusra1n.core import PortError


class ParseTests(unittest.TestCase):
    IOREG = '''+-o AppleARMPMUCharger  <class AppleARMPMUCharger>
    {
      "CurrentCapacity" = 93
      "MaxCapacity" = 100
      "BatteryData" = {"StateOfCharge"=89,"Voltage"=4094}
      "Voltage" = 4269
      "Temperature" = 2790
      "IsCharging" = Yes
      "ExternalConnected" = Yes
      "BootVoltage" = 65535
    }'''

    def test_battery_real_values(self):
        fields = d.parse_battery(self.IOREG)
        self.assertEqual(fields['CurrentCapacity'], '93')
        self.assertEqual(fields['StateOfCharge'], '89')
        self.assertEqual(d.battery_summary(fields), 'battery: 93 % (gauge 89 %), 4.269 V, 27.9 °C, charging, external power')

    def test_battery_placeholders_on_ramdisks(self):
        fields = d.parse_battery('"CurrentCapacity" = 100\n"CapacityEstimated" = Yes\n"BootVoltage" = 65535\n')
        self.assertIn('not measurable', d.battery_summary(fields))

    def test_boot_voltage_alone_is_not_a_placeholder(self):
        self.assertNotIn('not measurable', d.battery_summary({'CurrentCapacity': '50', 'BootVoltage': '65535'}))

    def test_identity_never_returns_values(self):
        prefs = {'imeis': {'1': '35' + '0' * 13}, 'meid': '', 'imei_svns': [{'first': 'x', 'second': '01'}]}
        out = d.identity_summary(prefs)
        self.assertEqual(out, {'imei_present': True, 'meid_present': False, 'imei_svn_present': True})
        self.assertNotIn('35000', repr(out))

    def test_identity_missing(self):
        self.assertFalse(d.identity_summary({'meid': '', 'imei_svns': []})['imei_present'])

    def test_redact_long_digit_runs(self):
        self.assertEqual(d.redact('IMEI 353300074768307 ok 12345'), 'IMEI <digits> ok 12345')

    def test_df_summary(self):
        text = 'Filesystem 1024-blocks Used Available Capacity Mounted on\ntmpfs 524288 409600 114688 78% /private/var\n'
        self.assertEqual(d.df_summary(text), '/private/var: 400 of 512 MB used, 112 MB free')


class LogArchiveTests(unittest.TestCase):
    def test_boot_uuid_from_timesync(self):
        boot = uuid.uuid4()
        record = b'\xb0\xbb' + b'\x00' * 6 + boot.bytes + b'\x00' * 24
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / '0000000000000002.timesync').write_bytes(b'\x00' * 7 + record)
            self.assertEqual(d.boot_uuid(Path(folder)), str(boot).upper())

    def test_archive_info_shape(self):
        info = plistlib.loads(d.archive_info('16B06808-949B-4945-B5BD-5D207D042E01', 123))
        self.assertEqual(info['OSArchiveVersion'], 4)
        self.assertEqual(info['EndTimeRef']['WallTime'], 123)
        for key in ('HighVolumeMetadata', 'LiveMetadata', 'PersistMetadata', 'SignpostMetadata', 'SpecialMetadata'):
            self.assertEqual(info[key]['OldestTimeRef']['UUID'], '16B06808-949B-4945-B5BD-5D207D042E01')

    def test_extract_refuses_unsafe_paths(self):
        import io
        import tarfile
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode='w') as tar:
            info = tarfile.TarInfo('../escape')
            info.size = 1
            tar.addfile(info, io.BytesIO(b'x'))
        with tempfile.TemporaryDirectory() as folder, self.assertRaisesRegex(PortError, 'Unsafe path'):
            d._extract(buf.getvalue(), Path(folder))


class FakePhone:
    def __init__(self, answers):
        self.answers, self.sent = answers, []

    def sh(self, command, timeout=120):
        self.sent.append(command)
        for key, value in self.answers.items():
            if key in command:
                return value if isinstance(value, tuple) else (0, value)
        return 0, ''

    def out(self, command, timeout=120):
        return self.sh(command, timeout)[1]


@contextmanager
def nothing(*a, **k):
    yield


class GuardTests(unittest.TestCase):
    def run_with(self, fn, answers, **kw):
        phone = FakePhone({'uname -r': '23.6.0\n', **answers})
        old = (d._phone, d.Phone)
        d._phone = nothing
        d.Phone = lambda project, port: phone
        try:
            return fn(None, **kw), phone
        finally:
            d._phone, d.Phone = old

    def test_hardware_refuses_wrong_volume(self):
        with self.assertRaisesRegex(PortError, 'not the Hardware volume'):
            self.run_with(d.hardware_ro, {'/sbin/mount': 'tmpfs on /private/var (tmpfs, local)\n', 'apfs.util': 'xART\n'})

    def test_hardware_refuses_without_ram_var(self):
        with self.assertRaisesRegex(PortError, 'not the RAM tmpfs'):
            self.run_with(d.hardware_ro, {'/sbin/mount': '/dev/disk1s2 on /private/var (apfs)\n'})

    def test_hardware_mount_is_read_only_only(self):
        source = inspect.getsource(d.hardware_ro)
        self.assertIn("mount_apfs -o ro,nodev,nosuid", source)
        self.assertIn("'read-only' in line", source)
        self.assertNotIn('disk1s4', source)

    def test_var_trim_asks_first_and_needs_ram_var(self):
        with self.assertRaisesRegex(PortError, 'cancelled'):
            self.run_with(d.var_trim, {}, ask=lambda prompt: 'no')
        with self.assertRaisesRegex(PortError, 'not the RAM tmpfs'):
            self.run_with(d.var_trim, {'/sbin/mount': '/dev/disk1s2 on /private/var (apfs)\n'},
                          ask=lambda prompt: 'TRIM RAM VAR')

    def test_commcenter_restart_asks_first(self):
        with self.assertRaisesRegex(PortError, 'cancelled'):
            self.run_with(d.commcenter_restart, {}, ask=lambda prompt: '')

    def test_no_full_ioreg_dump_anywhere(self):
        import re
        source = inspect.getsource(d)
        calls = re.findall(r"'(?:/usr/sbin/)?ioreg [^']*'", source)
        self.assertTrue(calls)
        for call in calls:
            if ' -l' in call:
                self.assertIn('-r -c', call, call)



class BbfsCaptureTests(unittest.TestCase):
    def run_capture(self, answers):
        phone = FakePhone({'uname -r': '22.1.0\n', **answers})
        import plusra1n.ios17_tests as t
        old = (d.connect, d.Phone, t.require_ios16_ramdisk, t.container_xids)
        d.connect = nothing
        d.Phone = lambda project, port: phone
        t.require_ios16_ramdisk = lambda ph: None
        t.container_xids = lambda ph: {'xid': 1}
        try:
            d.bbfs_capture(type('P', (), {'target': 'n66ap-20B82', 'root': Path('.')})(), port=2222)
        finally:
            d.connect, d.Phone, t.require_ios16_ramdisk, t.container_xids = old
        return phone

    def test_refuses_the_wrong_volume(self):
        with self.assertRaisesRegex(PortError, 'not the Baseband Data volume'):
            self.run_capture({'mount': '/dev/md0 on / (hfs)\n', 'apfs.util': 'xART\n'})

    def test_refuses_when_storage_is_already_mounted(self):
        with self.assertRaisesRegex(PortError, 'already mounted'):
            self.run_capture({'mount': '/dev/disk1s1 on /mnt1 (apfs)\n'})

    def test_only_read_only_mount_and_reads(self):
        source = inspect.getsource(d.bbfs_capture)
        self.assertIn("mount_apfs -o ro {BASEBAND_VOLUME}", source)
        self.assertIn("'read-only' in line", source)
        self.assertIn("umount {BBFS_MOUNT}", source)
        for word in ('newfs', ' rm ', 'cat >', 'dd of=', '-o rw', 'mount -u'):
            self.assertNotIn(word, source)


class AfterRestoreTests(unittest.TestCase):
    def test_sep_backup_rebaseline_asks_and_keeps_the_old_baseline(self):
        from plusra1n import ios17_tests as t
        source = inspect.getsource(t.sep_backup)
        self.assertIn("rebaseline=False", source)
        self.assertIn("'NEW XART BASELINE'", source)
        self.assertIn("xart-baseline.before-", source)
        self.assertIn("run sep-backup --rebaseline", source)

    def test_bbfs_pin_asks_keeps_history_and_only_with_research(self):
        source = inspect.getsource(d.bbfs_capture)
        self.assertIn("'NEW MODEM BASELINE'", source)
        self.assertIn("setdefault('previous', [])", source)
        self.assertIn("folder.parent == RESEARCH", source)
        self.assertIn("indent=2", source)

    def test_cli_flags(self):
        from plusra1n import cli
        source = inspect.getsource(cli)
        self.assertIn("rebaseline=args.rebaseline", source)
        self.assertIn("pin=args.pin", source)


class FactoryDataTests(unittest.TestCase):
    ROOT = Path(__file__).resolve().parents[1]

    def test_fdrbind_does_only_the_read_only_bind(self):
        source = (self.ROOT / 'tools/ios17-tests/fdrbind/fdrbind.c').read_text()
        self.assertIn('mount("bindfs", DEST, MNT_RDONLY | MNT_NOSUID | MNT_NODEV | MNT_DONTBROWSE, (void *)SOURCE)', source)
        self.assertIn('"/private/var/hardware/FactoryData/System/Library/Caches/com.apple.factorydata"', source)
        self.assertIn('!(fs.f_flags & MNT_RDONLY)', source)
        for word in ('open(', 'write(', 'unlink', 'rename'):
            self.assertNotIn(word, source)

    def test_fdr_bind_mounts_hardware_read_only_first(self):
        source = inspect.getsource(d.fdr_bind)
        self.assertLess(source.index('hardware_ro(project'), source.index('phone.push(binary'))
        self.assertIn('_require_ram_var(phone)', source)

    def test_earlyboot_binds_factory_data_only_on_the_modem_stage(self):
        source = (self.ROOT / 'tools/ios17-boot/plusra1n-earlyboot.c').read_text()
        self.assertIn('if (boot_arg_present("plusra1n-modem=1")) mount_factory_data();', source)
        self.assertIn('"ro,nodev,nosuid", "/dev/disk1s5"', source)
        self.assertIn('unmount(HW_MOUNT, 0);', source)
        self.assertIn('mount("bindfs", FDR_DEST, MNT_RDONLY | MNT_NOSUID | MNT_NODEV | MNT_DONTBROWSE', source)


class EfsPersistenceTests(unittest.TestCase):
    def test_serve_refuses_defaulted_and_no_imei_images(self):
        import json
        with tempfile.TemporaryDirectory() as folder:
            data = bytearray(d.EFS_SIZE)
            data[0x28:0x2f] = b'IMGEFS1'
            path = Path(folder) / 'efs1-x-noimei.bin'
            path.write_bytes(bytes(data))
            from plusra1n.ios17_tests import sha256
            path.with_suffix('.json').write_text(json.dumps({'sha256': sha256(path), 'imei_present': False}))
            with self.assertRaisesRegex(PortError, 'no IMEI'):
                d.bbfs_serve(None, path, ask=lambda prompt: 'SERVE MODEM FILE SYSTEM')
        self.assertIn('0649980e5592f9fb39736d60c7109700bedec02c1a39c3af34512875eeb88e21', d.DEFAULTED_EFS)

    def test_serve_asks_and_restarts_commcenter(self):
        source = inspect.getsource(d.bbfs_serve)
        self.assertIn("'SERVE MODEM FILE SYSTEM'", source)
        self.assertLess(source.index("confirm_action("), source.index("phone.push(efs"))
        self.assertIn('commcenter_restart(project', source)

    def test_save_is_read_only(self):
        source = inspect.getsource(d.bbfs_save)
        self.assertNotIn('phone.push', source)
        self.assertIn("first == second", source)


class ActivationAndIdentityTests(unittest.TestCase):
    LOG = """Sat Dec 12 11:32:17 2026 [167] <notice> (0x1) MA: -[MobileActivationDaemon createTunnel1ActivationInfo:options:withCompletionBlock:]: Tunnel1 Activation info creation requested by Setup
Sat Dec 12 11:32:17 2026 [167] <debug> (0x1) MA: -[MobileActivationDaemon handleSessionResponse:withError:]: Session message:
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0">
<dict>
	<key>HandshakeResponseMessage</key>
	<data>
	QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVo=
	</data>
</dict>
</plist>
Sat Dec 12 11:32:24 2026 [167] <debug> (0x1) MA: -[MobileActivationDaemon createTunnel1ActivationInfo:options:withCompletionBlock:]_block_invoke: Failed to create activation info. // Error Domain=com.apple.MobileActivation.ErrorDomain Code=-1 "Failed to compute activation signature: -42052"
"""

    def test_activation_lines_skip_plist_bodies_and_find_the_error(self):
        lines, error = d.activation_lines(self.LOG)
        self.assertEqual(len(lines), 3)
        for line in lines:
            self.assertFalse(line.lstrip().startswith('<'))
            self.assertNotIn('QUJDREVG', line)
        self.assertIn('-42052', error)

    def test_activation_lines_without_error(self):
        lines, error = d.activation_lines('Sat Dec 12 11:29:00 2026 [167] <debug> (0x1) MA: dealwith_activation: Activation State: Unactivated\n')
        self.assertEqual(len(lines), 1)
        self.assertIsNone(error)

    def test_modem_identity_follows_the_recipe_in_order(self):
        source = inspect.getsource(d.modem_identity)
        restart = source.index('fdr_bind(project')
        steps = [source.index(step, restart) for step in ('fdr_bind(project', 'commcenter_restart(project',
                                                          '_identity_now(phone)', 'bbfs_save(project')]
        self.assertEqual(steps, sorted(steps))
        self.assertLess(source.index("identity['imei_present']):", restart), source.rindex('bbfs_save(project'))
        self.assertNotIn('phone.push', source)

    def test_modem_identity_skips_the_restart_when_the_imei_is_already_there(self):
        source = inspect.getsource(d.modem_identity)
        early = source.index("if early and early['imei_present']:")
        self.assertLess(early, source.index('fdr_bind(project'))
        self.assertLess(early, source.index('commcenter_restart(project'))
        self.assertIn("'restarted': False", source)


class BasebandFwCaptureTests(unittest.TestCase):
    def test_capture_only_reads(self):
        source = inspect.getsource(d.baseband_fw_capture)
        self.assertIn("mount_apfs -o ro {volume} {PREBOOT_MOUNT}", source)
        self.assertIn("'read-only' in line", source)
        self.assertIn('before == after', source)
        self.assertIn("phone.out(f'umount {PREBOOT_MOUNT}', 30)", source)
        for word in ('phone.push', ' rm ', 'mount_apfs -o rw', '-o update', 'dd of='):
            self.assertNotIn(word, source)
        self.assertLess(source.index('try:'), source.index("umount {PREBOOT_MOUNT}"))

    def test_capture_finds_preboot_by_name_and_one_hash_folder(self):
        source = inspect.getsource(d.baseband_fw_capture)
        self.assertIn("n == 'Preboot'", source)
        self.assertIn('len(preboot) == 1', source)
        self.assertIn('len(hashes) == 1 and hashes == found', source)
        self.assertIn('present == NAMES', source)

    def test_pin_names_the_folder_after_the_ios17_boot_ticket_and_asks_first(self):
        source = inspect.getsource(d.baseband_fw_capture)
        self.assertIn('boot_hash = ios17_boot_hash(project)', source)
        self.assertIn("'folder': folder_for(boot_hash)", source)
        self.assertNotIn('folder_for(preboot_hash)', source)
        self.assertLess(source.index("'NEW MODEM FIRMWARE BASELINE'"), source.index('pin_file.write_text'))
        self.assertIn("spec.setdefault('previous', [])", source)

if __name__ == '__main__':
    unittest.main()
