"""Stock-15.8.8 SSHRD validation boot (n66): bundle checks, A9 sequence, no device I/O in --plan."""

import io
import tempfile
import unittest
from contextlib import nullcontext, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from plusra1n.core import PortError, Project, digest_file, load_json, save_json
from plusra1n.img4 import pack, split_image, wrap
from plusra1n.sshrd import (STOCK_SSHRD_IMAGES, boot_stock_sshrd, check_ramdisk_boot_args,
                                stock_boot_sequence)

ROOT = Path(__file__).resolve().parents[1]
TICKET = pack(0x30, pack(0x16, b'IM4M') + pack(0x04, b'generic-0x8000'))
OTHER_TICKET = pack(0x30, pack(0x16, b'IM4M') + pack(0x04, b'someone-else'))


def im4p(kind: bytes, data: bytes, kbag=True) -> bytes:
    body = pack(0x16, b'IM4P') + pack(0x16, kind) + pack(0x16, b'stock') + pack(0x04, data)
    return pack(0x30, body + (pack(0x04, b'kbag') if kbag else b''))


class StockSSHRDBootTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name)
        p = Project(ROOT, 'n66ap-20B82')
        p.work, p.output = base / 'work', base / 'output'
        p.work.mkdir()
        p.output.mkdir()
        self.p = p
        self.identity = {'ECID': '0xabc', 'CPID': '0x8000', 'MODEL': 'n66ap', 'PRODUCT': 'iPhone8,2', 'MODE': 'DFU'}
        p.record('device', {'identity': self.identity})
        self.resources = {}
        for name in ('iBSS', 'iBEC'):
            path = base / f'{name}.n66.RELEASE.im4p'
            path.write_bytes(im4p(name.lower().encode(), b'encrypted ' + name.encode()))
            self.resources[name] = path
        bundle = p.output / 'stock-sshrd'
        bundle.mkdir()
        images = {}
        for name in STOCK_SSHRD_IMAGES:
            (bundle / name).write_bytes(wrap(im4p(b'rkrn', name.encode(), kbag=False), TICKET))
            images[name] = digest_file(bundle / name)
        import hashlib
        save_json(bundle / 'receipt.json', {
            'stage': 'stock-sshrd-prep', 'phone_free': True, 'cpid': '0x8000', 'sep_loaded': False,
            'ticket_sha256': hashlib.sha256(TICKET).hexdigest(), 'images_built_without_phone': images,
            'boot_args': p.profile['ramdisk_boot_args']})
        self.bundle = bundle
        p.tool = Mock(side_effect=lambda name: name)
        p.run = Mock(side_effect=self.fake_run)
        self.patches = [patch('plusra1n.sshrd.bootstrap_ticket', return_value=TICKET),
                        patch('plusra1n.sshrd.resource', side_effect=lambda project, role, name: self.resources[name]),
                        patch('plusra1n.sshrd.time.sleep'),
                        redirect_stdout(io.StringIO())]
        for item in self.patches:
            item.__enter__()

    def tearDown(self):
        for item in reversed(self.patches):
            item.__exit__(None, None, None)
        self.temp.cleanup()

    def fake_run(self, args, **kwargs):
        args = [str(a) for a in args]
        if args[0] == 'gaster' and args[1] == 'decrypt':
            Path(args[3]).write_bytes(b'plain:' + Path(args[2]).name.encode())
        elif args[0] == 'iBoot64Patcher':
            extra = (args[4].encode() + b'\0') if '-b' in args else b''
            Path(args[2]).write_bytes(b'patched:' + Path(args[1]).read_bytes() + extra)
        elif args[0] == 'img4' and '-A' in args:
            source, dest = Path(args[2]), Path(args[4])
            dest.write_bytes(wrap(im4p(args[args.index('-T') + 1].encode(), source.read_bytes(), kbag=False), TICKET))
        elif args[0] == 'irecovery' and args[-1] == '-q':
            return SimpleNamespace(stdout='CPID: 0x8000\nECID: 0xabc\nMODEL: n66ap\nPRODUCT: iPhone8,2\nMODE: Recovery\n')
        return SimpleNamespace(stdout='')

    def device_calls(self):
        return [[str(a) for a in call.args[0]] for call in self.p.run.call_args_list]

    def test_plan_verifies_everything_and_never_touches_usb(self):
        steps = boot_stock_sshrd(self.p, plan=True)
        self.p.run.assert_not_called()
        self.assertFalse((self.p.output / 'stock-sshrd-chain').exists())
        self.assertTrue(any('gaster pwn' in line for line in steps))
        self.assertFalse(any(line.endswith('-c go') for line in steps))

    def test_a9_sequence_matches_sshrd_script_and_sends_no_go(self):
        chain = Path('chain')
        sequence = stock_boot_sequence(self.bundle, chain, '0x8000')
        sent = [(kind, value) for kind, value in sequence if kind in ('send', 'command')]
        self.assertEqual(sent, [
            ('send', chain / 'iBSS.img4'), ('send', chain / 'iBEC.img4'),
            ('send', self.bundle / 'ramdisk.img4'), ('command', 'ramdisk'),
            ('send', self.bundle / 'devicetree.img4'), ('command', 'devicetree'),
            ('send', self.bundle / 'trustcache.img4'), ('command', 'firmware'),
            ('send', self.bundle / 'kernelcache.img4'), ('command', 'bootx')])
        self.assertIn(('command', 'go'), stock_boot_sequence(self.bundle, chain, '0x8010'))
        self.assertNotIn(('command', 'go'), stock_boot_sequence(self.bundle, chain, '0x8003'))
        # iBEC must be sent straight after iBSS (a short settle only): there is no Recovery mode
        # between them on checkm8, so no 'wait' step may sit before the iBEC send (session 4 fix).
        ibss_i = sequence.index(('send', chain / 'iBSS.img4'))
        ibec_i = sequence.index(('send', chain / 'iBEC.img4'))
        self.assertFalse(any(kind == 'wait' for kind, _ in sequence[ibss_i:ibec_i]),
                         'No Recovery wait may precede iBEC; iBSS hands off to iBEC from DFU.')
        # Recovery is still waited for once, after iBEC (it does appear there).
        self.assertEqual(sum(1 for kind, value in sequence if kind == 'wait' and value == 'Recovery'), 1)

    def test_changed_image_or_foreign_ticket_is_refused_before_any_device_step(self):
        (self.bundle / 'ramdisk.img4').write_bytes(wrap(im4p(b'rdsk', b'other', kbag=False), TICKET))
        with self.assertRaisesRegex(PortError, 'changed or missing'):
            boot_stock_sshrd(self.p, plan=True)
        receipt = load_json(self.bundle / 'receipt.json')
        receipt['images_built_without_phone']['ramdisk.img4'] = digest_file(self.bundle / 'ramdisk.img4')
        save_json(self.bundle / 'receipt.json', receipt)
        boot_stock_sshrd(self.p, plan=True)
        with patch('plusra1n.sshrd.bootstrap_ticket', return_value=OTHER_TICKET):
            with self.assertRaisesRegex(PortError, 'generic ticket'):
                boot_stock_sshrd(self.p, plan=True)
        self.p.run.assert_not_called()

    def test_boot_args_must_select_the_ramdisk_only(self):
        check_ramdisk_boot_args(self.p.profile['ramdisk_boot_args'])
        for bad in ('rd=disk1s8 -v', 'rd=md0 rd=disk1s1 -v', '-v'):
            with self.assertRaises(PortError):
                check_ramdisk_boot_args(bad)

    def test_wrong_board_is_refused_by_the_live_query(self):
        from plusra1n.device import validate_device
        with self.assertRaises(PortError):
            validate_device(self.p, {**self.identity, 'MODEL': 'n66map'}, require_dfu=True)
        with self.assertRaises(PortError):
            validate_device(self.p, {**self.identity, 'MODE': 'Recovery'}, require_dfu=True)

    def boot(self):
        with patch('plusra1n.sshrd.confirm_action'), \
             patch('plusra1n.sshrd.query_device', return_value=self.identity), \
             patch('plusra1n.sshrd.forward', return_value=nullcontext()), \
             patch('plusra1n.sshrd.wait_for_ssh', return_value='PLUSRA1N_SSH_OK\nDarwin iPhone 21.6.0'):
            boot_stock_sshrd(self.p)

    def test_full_boot_order_then_reuse_of_the_retained_chain(self):
        self.boot()
        calls = self.device_calls()
        gaster = [c[1] for c in calls if c[0] == 'gaster']
        self.assertEqual(gaster, ['pwn', 'decrypt', 'decrypt', 'reset'])
        self.assertLess(calls.index(['gaster', 'reset']), next(i for i, c in enumerate(calls) if c[0] == 'irecovery'))
        recovery = [c[3:] for c in calls if c[0] == 'irecovery' and c[-1] != '-q']
        chain = self.p.output / 'stock-sshrd-chain'
        self.assertEqual(recovery, [
            ['-f', str(chain / 'iBSS.img4')], ['-f', str(chain / 'iBEC.img4')],
            ['-f', str(self.bundle / 'ramdisk.img4')], ['-c', 'ramdisk'],
            ['-f', str(self.bundle / 'devicetree.img4')], ['-c', 'devicetree'],
            ['-f', str(self.bundle / 'trustcache.img4')], ['-c', 'firmware'],
            ['-f', str(self.bundle / 'kernelcache.img4')], ['-c', 'bootx']])
        patcher = [c for c in self.device_calls() if c[0] == 'iBoot64Patcher']
        self.assertEqual(len(patcher[0]), 3)
        self.assertEqual(patcher[1][3:], ['-b', self.p.profile['ramdisk_boot_args'], '-n'])
        for name in ('iBSS.img4', 'iBEC.img4'):
            self.assertEqual(split_image((chain / name).read_bytes())[1], TICKET)
        state = self.p.stage('boot-stock-sshrd')
        self.assertTrue(state['ssh_verified'])
        # Second boot: verified chain reused, no second decrypt.
        self.p.run.reset_mock()
        self.boot()
        self.assertEqual([c[1] for c in self.device_calls() if c[0] == 'gaster'], ['pwn', 'reset'])

    def test_ssh_wait_retries_until_the_ramdisk_answers(self):
        from plusra1n.sshrd import wait_for_ssh
        answers = [PortError('refused'), 'no marker', 'PLUSRA1N_SSH_OK\nDarwin']
        def run(command, timeout=60):
            value = answers.pop(0)
            if isinstance(value, Exception):
                raise value
            return value
        with patch('plusra1n.device.SSH.run', side_effect=run):
            self.assertIn('Darwin', wait_for_ssh(self.p, 2222, timeout=60))
        with patch('plusra1n.device.SSH.run', side_effect=PortError('down')), \
             patch('plusra1n.sshrd.time.monotonic', side_effect=[0, 0, 999]):
            with self.assertRaisesRegex(PortError, 'did not answer'):
                wait_for_ssh(self.p, 2222, timeout=10)

    def test_tampered_retained_chain_is_refused(self):
        self.boot()
        (self.p.output / 'stock-sshrd-chain/iBEC.img4').write_bytes(b'x')
        self.p.run.reset_mock()
        with self.assertRaisesRegex(PortError, 'changed or missing'):
            boot_stock_sshrd(self.p, plan=True)
        self.p.run.assert_not_called()


if __name__ == '__main__':
    unittest.main()


class WatchdogArgsTests(unittest.TestCase):
    def test_removes_only_wdt(self):
        from plusra1n.sshrd import watchdog_boot_args
        self.assertEqual(watchdog_boot_args('rd=md0 -v wdt=-1 keepsyms=1'), 'rd=md0 -v keepsyms=1')

    def test_refuses_when_watchdog_already_on(self):
        from plusra1n.core import PortError
        from plusra1n.sshrd import watchdog_boot_args
        with self.assertRaises(PortError):
            watchdog_boot_args('rd=md0 -v')


class StockWithSepTests(unittest.TestCase):
    def test_sep_goes_where_the_16_1_sshrd_sends_it(self):
        from pathlib import Path
        from plusra1n.sshrd import stock_boot_sequence, a9_boot_sequence
        stock = stock_boot_sequence(Path('B'), Path('C'), '0x8000', sep=Path('B/sep.img4'))
        ported = a9_boot_sequence(Path('C'), Path('B'), '0x8000', sep=True)
        self.assertEqual([x for x in stock if x[0] == 'command'], [x for x in ported if x[0] == 'command'])
        self.assertEqual(stock_boot_sequence(Path('B'), Path('C'), '0x8000'), a9_boot_sequence(Path('C'), Path('B'), '0x8000', sep=False))


class RetagTests(unittest.TestCase):
    def test_retag_changes_only_the_type(self):
        from plusra1n.img4 import im4p_type, retag
        sepi = im4p(b'sepi', b'firmware', kbag=False)
        rsep = retag(sepi, 'rsep')
        self.assertEqual(im4p_type(rsep), 'rsep')
        self.assertEqual(len(rsep), len(sepi))
        self.assertEqual(rsep.replace(b'rsep', b'sepi', 1), sepi)
        self.assertEqual(retag(rsep, 'sepi'), sepi)

    def test_retag_rejects_bad_type(self):
        from plusra1n.img4 import retag
        with self.assertRaises(PortError):
            retag(im4p(b'sepi', b'x'), 'toolong')


class PanicRebootArgsTests(unittest.TestCase):
    def test_removes_exactly_the_three_args(self):
        from plusra1n.sshrd import panic_reboot_boot_args
        args = 'rd=md0 debug=0x2014e cs_enforcement_disable=1 panic-wait-forever=1 -v keepsyms=1 panic=0 wdt=-1'
        self.assertEqual(panic_reboot_boot_args(args), 'rd=md0 cs_enforcement_disable=1 -v keepsyms=1 panic=0')

    def test_refuses_when_an_arg_is_missing(self):
        from plusra1n.sshrd import panic_reboot_boot_args
        with self.assertRaises(PortError):
            panic_reboot_boot_args('rd=md0 debug=0x2014e -v wdt=-1')


class PanicHoldArgsTests(unittest.TestCase):
    def test_removes_only_debug(self):
        from plusra1n.sshrd import panic_hold_boot_args
        args = 'rd=md0 debug=0x2014e cs_enforcement_disable=1 panic-wait-forever=1 -v keepsyms=1 panic=0 wdt=-1'
        self.assertEqual(panic_hold_boot_args(args), 'rd=md0 cs_enforcement_disable=1 panic-wait-forever=1 -v keepsyms=1 panic=0 wdt=-1')


class SystemPanicRebootArgsTests(unittest.TestCase):
    def test_full_system_args_keep_disk1s8(self):
        from plusra1n.sshrd import panic_reboot_boot_args
        args = 'rd=disk1s8 debug=0x2014e cs_enforcement_disable=1 panic-wait-forever=1 -v keepsyms=1 panic=0 wdt=-1'
        self.assertEqual(panic_reboot_boot_args(args), 'rd=disk1s8 cs_enforcement_disable=1 -v keepsyms=1 panic=0')

    def test_panic_reboot_only_for_full_system(self):
        from plusra1n.sshrd import boot
        with self.assertRaises(PortError):
            boot(SimpleNamespace(), 'ios16-sshrd', panic_reboot=True)
