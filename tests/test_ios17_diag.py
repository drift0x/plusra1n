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


if __name__ == '__main__':
    unittest.main()
