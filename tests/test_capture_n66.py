"""n66 capture (SEP/IM4M) runs from the stock-15.8.8 SSHRD, not the D10 15.6 bootstrap path."""

import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from plusra1n.core import PortError, Project
from plusra1n.device import collect

ROOT = Path(__file__).resolve().parents[1]
IDENTITY = {'ECID': '0xabc', 'CPID': '0x8000', 'MODEL': 'n66ap', 'PRODUCT': 'iPhone8,2', 'MODE': 'DFU'}


class CaptureN66Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name)
        p = Project(ROOT, 'n66ap-20B82')
        p.work, p.output = base / 'work', base / 'output'
        p.work.mkdir(); p.output.mkdir()
        p.record('device', {'identity': IDENTITY})
        p.record('boot-stock-sshrd', {'ecid': IDENTITY['ECID'], 'ssh_verified': True})
        self.p = p
        self._out = redirect_stdout(io.StringIO()); self._out.__enter__()

    def tearDown(self):
        self._out.__exit__(None, None, None)
        self.temp.cleanup()

    def run_collect(self, sw_vers, *, extra_runs=()):
        """Drive collect() far enough to exercise the stage/version/confirm gates, then stop at select_sep."""
        with patch('plusra1n.device.require_confirmed') as req_conf, \
             patch('plusra1n.device.confirm_action') as conf, \
             patch('plusra1n.device.read_stock_version',
                   return_value={'ProductBuildVersion': '19H422', 'ProductVersion': '15.8.8'}), \
             patch('plusra1n.device.select_sep', side_effect=PortError('stop before SEP transfer')) as sel, \
             patch('plusra1n.device.SSH') as constructor:
            ssh = constructor.return_value
            # sw_vers, mount check (nothing mounted yet), mount_filesystems, mount, ...
            # After mount: apfs.util -p disk0s1s1 / disk0s1s8 (detect_existing_plusra1n), then active + find SEP.
            ssh.run.side_effect = [sw_vers, '', '', '/dev/disk0s1s6 on /mnt6 (apfs, local)\n',
                                   'System\n', '',
                                   'A' * 96 + '\n',
                                   '/mnt6/' + 'A' * 96 + '/usr/standalone/firmware/sep-firmware.img4\n', *extra_runs]
            with self.assertRaises(PortError):
                collect(self.p)
            return req_conf, conf, sel, ssh

    def test_stock_sshrd_path_uses_typed_token_not_the_install_attestation(self):
        req_conf, conf, sel, ssh = self.run_collect('15.8.8\n')
        req_conf.assert_not_called()                      # no 24 h install attestation on the research path
        conf.assert_called_once()
        self.assertEqual(conf.call_args[0][1], 'CAPTURE STOCK SEP')
        sel.assert_called_once()                          # got past stage + version + mount gates
        # mount_filesystems ran once; the separate MOUNT FILESYSTEMS prompt is not used on this path.
        self.assertTrue(any('mount_filesystems' in str(c.args[0]) for c in ssh.run.call_args_list))

    def test_any_15x_restore_ramdisk_string_is_accepted(self):
        # The exact ramdisk sw_vers is not pinned; a 15.x base string must still pass the relaxed guard.
        _, _, sel, _ = self.run_collect('15.7\n')
        sel.assert_called_once()

    def test_full_ios_target_version_is_refused(self):
        with patch('plusra1n.device.require_confirmed'), patch('plusra1n.device.confirm_action'), \
             patch('plusra1n.device.SSH') as constructor:
            ssh = constructor.return_value
            ssh.run.side_effect = ['16.1\n']              # the port target version == full iOS
            with self.assertRaisesRegex(PortError, 'full-iOS'):
                collect(self.p)
            # refused at the version gate, before any mount
            self.assertFalse(any('mount_filesystems' in str(c.args[0]) for c in ssh.run.call_args_list))




    def test_existing_plusra1n_layout_skips_stock_systemversion(self):
        """Plusra1nSystem on disk0s1s1: capture SEP/ticket from Preboot without /mnt1 SystemVersion."""
        with patch('plusra1n.device.require_confirmed') as req_conf, \
             patch('plusra1n.device.confirm_action') as conf, \
             patch('plusra1n.device.read_stock_version') as read_ver, \
             patch('plusra1n.device.select_sep', side_effect=PortError('stop before SEP transfer')) as sel, \
             patch('plusra1n.device.SSH') as constructor:
            ssh = constructor.return_value
            ssh.run.side_effect = [
                '15.8.8\n', '', '',
                '/dev/disk0s1s1 on /mnt1 (apfs, local)\n/dev/disk0s1s6 on /mnt6 (apfs, local)\n',
                'Plusra1nSystem\n', 'Xystem\n',
                'A' * 40 + '\n',
                '/mnt6/' + 'A' * 40 + '/usr/standalone/firmware/sep-firmware.img4\n',
            ]
            with self.assertRaises(PortError):
                collect(self.p)
            req_conf.assert_not_called()
            conf.assert_called_once()
            read_ver.assert_not_called()
            sel.assert_called_once()
            util_calls = [c.args[0] for c in ssh.run.call_args_list
                          if isinstance(c.args[0], str) and 'apfs.util -p' in c.args[0]]
            self.assertEqual(len(util_calls), 2)
            self.assertIn('/dev/disk0s1s1', util_calls[0])
            self.assertIn('/dev/disk0s1s8', util_calls[1])


class A9PrebootHashTests(unittest.TestCase):
    """A9 Preboot directories are SHA-1 (40 hex) of apticket.der; A10 ones SHA-384 (96 hex) of the SEP ticket."""

    def test_ticket_hash_length_selects_the_algorithm(self):
        import hashlib
        from plusra1n.img4 import ticket_hash
        self.assertEqual(ticket_hash(b'x', 40), hashlib.sha1(b'x').hexdigest().upper())
        self.assertEqual(ticket_hash(b'x', 96), hashlib.sha384(b'x').hexdigest().upper())
        self.assertEqual(ticket_hash(b'x'), hashlib.sha384(b'x').hexdigest().upper())   # legacy default
        with self.assertRaises(ValueError):
            ticket_hash(b'x', 64)

    def test_select_sep_accepts_a9_sha1_directories_and_still_refuses_ambiguity(self):
        from plusra1n.device import select_sep
        one, two = '1234567890ABCDEF1234567890ABCDEF12345678', 'A' * 40
        paths = [f'/mnt6/{h}/usr/standalone/firmware/sep-firmware.img4' for h in (one, two)]
        self.assertEqual(select_sep(paths, one, None), paths[0])
        with self.assertRaises(PortError):
            select_sep(paths, '', None)
        with self.assertRaises(PortError):
            select_sep(paths, '', 'B' * 41)

    def test_personalization_ignores_only_the_server_nonce(self):
        from plusra1n.device import ticket_personalization as tp
        base = 'ECID: ECID: 20015998341291\nCHIP: CHIP: 32768\nBNCH: BNCH: ed70\nDGST: DGST: ae42\n'
        self.assertEqual(tp(base + 'srvn: srvn: 9ab9\n'), tp(base + 'srvn: srvn: d26a\n'))
        self.assertNotEqual(tp(base), tp(base.replace('ed70', 'ffff')))   # a different boot nonce hash is refused
        self.assertNotEqual(tp(base), tp(base.replace('ae42', '0000')))   # a different image digest is refused


    def test_download_allows_only_the_a9_apticket_beyond_existing_paths(self):
        from plusra1n.device import SSH
        ssh = SSH.__new__(SSH)
        for bad in ('/mnt6/' + 'A' * 96 + '/System/Library/Caches/apticket.der',   # only 40-hex dirs
                    '/mnt6/' + 'A' * 40 + '/System/Library/Caches/../../../etc/passwd',
                    '/mnt1/private/var/mobile/Library/SMS/sms.db'):
            with self.assertRaisesRegex(PortError, 'Unexpected SSHRD collection source path'):
                ssh.download(bad, Path('/nonexistent'))

class A9RebootTests(unittest.TestCase):
    def test_a9_never_sends_a_software_reboot(self):
        from plusra1n.device import offer_reboot
        with tempfile.TemporaryDirectory() as temp, redirect_stdout(io.StringIO()):
            p = Project(ROOT, 'n66ap-20B82')
            p.work, p.output = Path(temp) / 'work', Path(temp) / 'output'
            p.work.mkdir(); p.output.mkdir()
            p.record('capture', {'ecid': '0xabc'})
            ssh, ask = Mock(), Mock(return_value='y')
            self.assertFalse(offer_reboot(p, ssh, ask))
            ask.assert_not_called(); ssh.run.assert_not_called()
            self.assertEqual(p.stage('post-capture-reboot')['status'], 'a9-force-restart-advised')

if __name__ == '__main__':
    unittest.main()
