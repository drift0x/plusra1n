"""boot ios17: the early kernel-log capture right after SSH answers (touch bring-up lines are otherwise lost). Fake
phone only: no SSH, no device."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from plusra1n import boot17

LOG = ('[  3.1] AppleMultitouchN1SPI: **LYING** about setting power state\n'
       '[  3.2] AppleMultitouchN1SPI: Could not detect HBPP. Returning false from finishStarting()\n'
       '[  4.0] AppleDisplayPMUFunctionLDOEnable: dpmuLDOSelect 2 options 0x0 enable=1 result=0\n'
       '[  5.0] unrelated line\n')


class FakePhone:
    def __init__(self, pushed='PUSHED /private/var/plusra1n-console-dmesg\n', fail_sysctl=False):
        self.pushed, self.fail_sysctl, self.commands = pushed, fail_sysctl, []

    def base(self):
        return ['fake-ssh']

    def env(self):
        return {}

    def sh(self, command, timeout=120):
        self.commands.append(command)
        if command.startswith('/private/var/plusra1n-console-dmesg'):
            return 0, LOG
        if 'kern.msgbuf' in command:
            if self.fail_sysctl:
                raise OSError('ssh dropped')
            return 0, 'kern.msgbuf: 16384 -> 1048576\n1048576\n'
        return 0, ''


class EarlyLogTests(unittest.TestCase):
    def run_with(self, phone):
        tmp = Path(tempfile.mkdtemp())
        helper = tmp / 'helper'
        helper.write_bytes(b'helper')
        ran = mock.Mock(return_value=mock.Mock(stdout=phone.pushed))
        with mock.patch('plusra1n.ios17_tests.Phone', lambda project, port: phone), \
                mock.patch('plusra1n.ios17_tests.runs_dir', lambda project: tmp), \
                mock.patch('plusra1n.phone_console.helper_binary', lambda project: helper), \
                mock.patch.object(boot17.subprocess, 'run', ran), mock.patch('plusra1n.console.say'):
            return boot17.capture_boot_kernel_log(mock.Mock(), 2222), tmp, ran

    def test_saves_the_log_counts_touch_lines_and_raises_msgbuf(self):
        phone = FakePhone()
        result, tmp, ran = self.run_with(phone)
        self.assertEqual((result['lines'], result['touch_lines'], result['msgbuf']), (4, 3, '1048576'))
        self.assertEqual((tmp / result['saved']).read_text(), LOG)
        self.assertIn(f'sysctl -w kern.msgbuf={1 << 20}', phone.commands[-1])
        script = ran.call_args[0][0][-1]
        self.assertIn('/private/var/plusra1n-console-dmesg', script)   # only the RAM /private/var copy on iOS 17

    def test_no_helper_means_skip_not_fail(self):
        result, _, _ = self.run_with(FakePhone(pushed='NOWHERE\n'))
        self.assertIsNone(result['saved'])

    def test_errors_never_fail_the_boot(self):
        result, _, _ = self.run_with(FakePhone(fail_sysctl=True))
        self.assertIsNotNone(result['saved'])
        self.assertIsNone(result['msgbuf'])


if __name__ == '__main__':
    unittest.main()
