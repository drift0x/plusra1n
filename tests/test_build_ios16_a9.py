"""n66 (A9) iOS 16.1 SSHRD builder: phone 15.8.8 bootchain/DT + iPad 16.1 ramdisk + NT6 kernel + captured SEP."""

import hashlib
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from plusra1n.core import PortError, Project, digest_file, load_json, save_json
from plusra1n.img4 import split_image, wrap
from plusra1n.sshrd import STOCK_SSHRD_IMAGES, build_ios16, build_stock_chain
from test_stock_sshrd_boot import TICKET, im4p
from test_devicetree import sample_tree

ROOT = Path(__file__).resolve().parents[1]
RAW = b'NT6 raw kernel'


def device_ticket():
    from plusra1n.img4 import pack
    return pack(0x30, pack(0x16, b'IM4M') + pack(0x04, b'device-0x1234567890ab'))


class BuildIOS16A9Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name)
        p = Project(ROOT, 'n66ap-20B82')
        p.work, p.output = base / 'work', base / 'output'
        p.work.mkdir(); p.output.mkdir()
        self.p, self.base, self.ticket = p, base, device_ticket()
        identity = {'ECID': '0xabc', 'CPID': '0x8000', 'MODEL': 'n66ap', 'PRODUCT': 'iPhone8,2', 'MODE': 'DFU'}
        p.record('device', {'identity': identity})
        # Phone-free stock bundle (generic ticket), as prepare-stock-sshrd leaves it.
        bundle = p.output / 'stock-sshrd'; bundle.mkdir()
        images = {}
        for name in STOCK_SSHRD_IMAGES:
            (bundle / name).write_bytes(wrap(im4p(b'rdtr' if 'devicetree' in name else b'rkrn', name.encode(), kbag=False), TICKET))
            images[name] = digest_file(bundle / name)
        save_json(bundle / 'receipt.json', {'stage': 'stock-sshrd-prep', 'phone_free': True, 'cpid': '0x8000',
                                            'sep_loaded': False, 'ticket_sha256': hashlib.sha256(TICKET).hexdigest(),
                                            'images_built_without_phone': images, 'boot_args': p.profile['ramdisk_boot_args']})
        # Captured SEP (device-ticketed) + device IM4M.
        stock = p.work / 'devices/0xabc/stock'; stock.mkdir(parents=True)
        sep = stock / 'sep-firmware.img4'
        sep.write_bytes(wrap(im4p(b'sepi', b'sep payload', kbag=False), self.ticket))
        (stock / 'device.im4m').write_bytes(self.ticket)
        p.record('capture', {'ecid': '0xabc', 'sep': str(sep), 'sep_hashes': digest_file(sep),
                             'ticket': str(stock / 'device.im4m'), 'ticket_sha256': hashlib.sha256(self.ticket).hexdigest(),
                             'preboot_hash': 'C' * 40})
        # Packaged NT6 kernel, wrapped with the captured ticket.
        self.kpayload = im4p(b'rkrn', b'lzss NT6', kbag=False)
        kernel = base / 'kernelcache.img4'
        kernel.write_bytes(wrap(self.kpayload, self.ticket))
        self.kernel = kernel
        p.record('kernel', {'mode': 'source-rebuilt', 'ticket_kind': 'captured-device', 'image': str(kernel),
                            'im4p_sha256': hashlib.sha256(self.kpayload).hexdigest(), 'raw_sha256': hashlib.sha256(RAW).hexdigest()})
        self.resources = {'iBSS': base / 'iBSS.im4p', 'iBEC': base / 'iBEC.im4p',
                          'RestoreRamDisk': base / 'rd.dmg', 'RestoreTrustCache': base / 'rd.trustcache'}
        for name, path in self.resources.items():
            path.write_bytes(im4p(name.lower().encode()[:4], name.encode()) if name in ('iBSS', 'iBEC') else name.encode())
        p.tool = Mock(side_effect=lambda name: name)
        p.run = Mock(side_effect=self.fake_run)
        self.ctx = [patch('plusra1n.sshrd.bootstrap_ticket', return_value=TICKET),
                    patch('plusra1n.sshrd.resource', side_effect=lambda project, role, name: self.resources[name]),
                    patch('plusra1n.sshrd.reference', side_effect=lambda project: self.kernel),
                    patch('plusra1n.sshrd.build_ramdisk', side_effect=self.fake_ramdisk),
                    patch('plusra1n.sshrd.platform.system', return_value='Darwin'),
                    redirect_stdout(io.StringIO())]
        for item in self.ctx:
            item.__enter__()
        build_stock_chain(p, TICKET)          # the retained generic-ticket chain boot-stock-sshrd keeps

    def tearDown(self):
        for item in reversed(self.ctx):
            item.__exit__(None, None, None)
        self.temp.cleanup()

    def fake_run(self, args, **kwargs):
        args = [str(a) for a in args]
        if args[0] == 'gaster' and args[1] == 'decrypt':
            Path(args[3]).write_bytes(b'plain')
        elif args[0] == 'iBoot64Patcher':
            Path(args[2]).write_bytes(b'patched' + ((args[4].encode() + b'\0') if '-b' in args else b''))
        elif args[0] == 'img4' and '-M' in args:
            ticket = Path(args[args.index('-M') + 1]).read_bytes()
            Path(args[4]).write_bytes(wrap(im4p(args[args.index('-T') + 1].encode(), Path(args[2]).read_bytes(), kbag=False), ticket))
        elif args[0] == 'img4' and '-o' in args:
            source = Path(args[args.index('-i') + 1])
            if source.name == 'iBEC.img4':          # decoded iBEC payload: the raw data inside the fake IM4P
                from plusra1n.img4 import children
                Path(args[args.index('-o') + 1]).write_bytes(children(split_image(source.read_bytes())[0])[3][1])
            else:                                    # the phone devicetree for the DT patch, else the kernel
                Path(args[args.index('-o') + 1]).write_bytes(sample_tree() if source.name == 'devicetree.img4' else RAW)
        return SimpleNamespace(stdout='')

    def fake_ramdisk(self, project, role, work, output, ticket):
        self.assertEqual(role, 'ipad_target')
        output.write_bytes(wrap(im4p(b'rdsk', b'ipad 16.1 ramdisk + ssh', kbag=False), ticket))

    def test_builds_a_device_ticketed_bundle_with_the_untouched_sep(self):
        build_ios16(self.p)
        folder = self.p.output / 'ios16-sshrd'
        record = load_json(folder / 'receipt.json')
        self.assertEqual(record['stage'], 'ios16-sshrd')
        self.assertEqual(set(record['images']), {'iBSS.img4', 'iBEC.img4', 'devicetree.img4', 'sep.img4',
                                                  'kernelcache.img4', 'trustcache.img4', 'ramdisk.img4'})
        for name in record['images']:
            self.assertEqual(split_image((folder / name).read_bytes())[1], self.ticket, name)
        self.assertEqual((folder / 'sep.img4').read_bytes(), Path(self.p.stage('capture')['sep']).read_bytes())
        self.assertEqual(split_image((folder / 'kernelcache.img4').read_bytes())[0], self.kpayload)
        # bootchain payloads are exactly the retained, verified stock-SSHRD chain + phone devicetree
        chain = self.p.output / 'stock-sshrd-chain'
        for name in ('iBSS.img4', 'iBEC.img4'):
            self.assertEqual(split_image((folder / name).read_bytes())[0], split_image((chain / name).read_bytes())[0])
        enabled = [p['id'] for p in json.loads(self.p.profile_path('devicetree-patches.json').read_text())['patches']
                   if p.get('enabled', True)]
        self.assertEqual(record['devicetree_patches'], enabled)
        if not enabled:                            # unpatched: the stock phone devicetree payload, re-ticketed
            self.assertEqual(split_image((folder / 'devicetree.img4').read_bytes())[0],
                             split_image((self.p.output / 'stock-sshrd/devicetree.img4').read_bytes())[0])
        from plusra1n.sshrd import check_images
        check_images(folder)                       # the generic bundle verifier accepts it
        self.assertIn('build-ios16-sshrd', self.p.read_state()['stages'])

    def test_enabled_patch_is_applied_into_the_devicetree(self):
        from plusra1n.devicetree import apply_patches
        spec = json.loads(self.p.profile_path('devicetree-patches.json').read_text())
        forced = [{**p, 'enabled': True} for p in spec['patches']]
        with patch('plusra1n.sshrd.load_json', side_effect=lambda path: {'schema': 1, 'patches': forced}
                   if Path(path).name == 'devicetree-patches.json' else load_json(path)):
            build_ios16(self.p)
        record = load_json(self.p.output / 'ios16-sshrd' / 'receipt.json')
        self.assertEqual(record['devicetree_patches'], [p['id'] for p in forced])
        self.assertIn(apply_patches(sample_tree(), forced), split_image((self.p.output / 'ios16-sshrd/devicetree.img4').read_bytes())[0])

    def test_replace_keeps_the_old_bundle_and_reuses_its_verified_ramdisk(self):
        build_ios16(self.p)
        with self.assertRaisesRegex(PortError, 'already exists'):
            build_ios16(self.p)
        ramdisk_builds = []
        with patch('plusra1n.sshrd.build_ramdisk', side_effect=lambda *a: ramdisk_builds.append(a)):
            build_ios16(self.p, replace=True)
        self.assertEqual(ramdisk_builds, [])                       # reused, no second admin dialog
        old, new = self.p.output / 'ios16-sshrd.prev-1', self.p.output / 'ios16-sshrd'
        self.assertTrue(old.is_dir() and new.is_dir())
        self.assertEqual((old / 'ramdisk.img4').read_bytes(), (new / 'ramdisk.img4').read_bytes())
        self.assertEqual(load_json(new / 'receipt.json')['ramdisk_reused_from'], str(old / 'ramdisk.img4'))

    def test_a_failed_rebuild_leaves_the_working_bundle_in_place(self):
        build_ios16(self.p)
        bundle = self.p.output / 'ios16-sshrd'
        before = (bundle / 'receipt.json').read_bytes()
        with patch('plusra1n.sshrd.receipt', side_effect=PortError('simulated failure mid-build')):
            with self.assertRaisesRegex(PortError, 'simulated'):
                build_ios16(self.p, replace=True)
        self.assertEqual((bundle / 'receipt.json').read_bytes(), before)    # still bootable, untouched
        self.assertFalse((self.p.output / 'ios16-sshrd.prev-1').exists())

    def test_kernel_packaged_before_capture_is_refused(self):
        self.p.record('kernel', {**self.p.stage('kernel'), 'ticket_kind': None})
        with self.assertRaisesRegex(PortError, 'Re-package the kernel'):
            build_ios16(self.p)
        self.assertFalse((self.p.output / 'ios16-sshrd').exists())

    def test_changed_sep_or_wrong_kernel_payload_is_refused(self):
        Path(self.p.stage('capture')['sep']).write_bytes(b'tampered')
        with self.assertRaisesRegex(PortError, 'SEP image changed'):
            build_ios16(self.p)
        self.setUp_sep_restore()
        self.p.record('kernel', {**self.p.stage('kernel'), 'raw_sha256': '0' * 64})
        with self.assertRaisesRegex(PortError, 'not the NT6 build'):
            build_ios16(self.p)
        self.assertFalse((self.p.output / 'ios16-sshrd').exists())

    def setUp_sep_restore(self):
        sep = Path(self.p.stage('capture')['sep'])
        sep.write_bytes(wrap(im4p(b'sepi', b'sep payload', kbag=False), self.ticket))
        self.p.record('capture', {**self.p.stage('capture'), 'sep_hashes': digest_file(sep)})


    def test_a9_ios16_sequence_loads_sep_after_devicetree_and_sends_no_go(self):
        from plusra1n.sshrd import a9_boot_sequence
        f = Path('b')
        seq = a9_boot_sequence(f, f, '0x8000', sep=True)
        sent = [(k, v) for k, v in seq if k in ('send', 'command')]
        self.assertEqual(sent, [('send', f / 'iBSS.img4'), ('send', f / 'iBEC.img4'),
                                ('send', f / 'ramdisk.img4'), ('command', 'ramdisk'),
                                ('send', f / 'devicetree.img4'), ('command', 'devicetree'),
                                ('send', f / 'sep.img4'), ('command', 'rsepfirmware'),
                                ('send', f / 'trustcache.img4'), ('command', 'firmware'),
                                ('send', f / 'kernelcache.img4'), ('command', 'bootx')])
        self.assertEqual([v for k, v in seq if k == 'wait'], ['Recovery'])
        self.assertLess(seq.index(('send', f / 'iBEC.img4')), seq.index(('wait', 'Recovery')))

    def test_boot_plan_verifies_the_bundle_and_never_touches_usb(self):
        from plusra1n.sshrd import boot
        build_ios16(self.p)
        self.p.run.reset_mock()
        steps = boot(self.p, 'ios16-sshrd', plan=True)
        self.p.run.assert_not_called()
        self.assertTrue(any('rsepfirmware' in line for line in steps))
        self.assertFalse(any(line.endswith('-c go') for line in steps))
        self.assertNotIn('boot-ios16-sshrd', self.p.read_state()['stages'])

    def test_full_system_bundle_reuses_the_sshrd_images_and_repatches_only_ibec(self):
        from plusra1n.sshrd import build_system, check_images
        build_ios16(self.p)
        build_system(self.p)
        sshrd, system = self.p.output / 'ios16-sshrd', self.p.output / 'ios16'
        record = check_images(system)
        self.assertEqual(record['stage'], 'ios16')
        self.assertEqual(record['boot_args'], self.p.profile['system_boot_args'])
        self.assertNotIn('ramdisk.img4', record['images'])
        for name in ('iBSS.img4', 'devicetree.img4', 'trustcache.img4', 'sep.img4', 'kernelcache.img4'):
            self.assertEqual((system / name).read_bytes(), (sshrd / name).read_bytes(), name)
        ibec = (system / 'iBEC.img4').read_bytes()
        self.assertIn(self.p.profile['system_boot_args'].encode() + b'\0', ibec)
        self.assertEqual(split_image(ibec)[1], self.ticket)

    def test_full_system_refuses_a_plaintext_that_does_not_reproduce_the_sshrd_ibec(self):
        from plusra1n.sshrd import build_system, retained_stock_ibec
        build_ios16(self.p)
        decoded = retained_stock_ibec(self.p)
        decoded.write_bytes(b'different plaintext')
        with self.assertRaises(PortError):            # no longer matches the recorded plaintext hash
            build_system(self.p)
        self.assertFalse((self.p.output / 'ios16').exists())

    def test_full_system_sequence_has_no_ramdisk_and_uses_the_ios16_order(self):
        from plusra1n.sshrd import a9_boot_sequence
        f = Path('b')
        sent = [(k, v) for k, v in a9_boot_sequence(f, f, '0x8000', sep=True, ramdisk=False) if k in ('send', 'command')]
        self.assertEqual(sent, [('send', f / 'iBSS.img4'), ('send', f / 'iBEC.img4'),
                                ('send', f / 'devicetree.img4'), ('command', 'devicetree'),
                                ('send', f / 'trustcache.img4'), ('command', 'firmware'),
                                ('send', f / 'sep.img4'), ('command', 'rsepfirmware'),
                                ('send', f / 'kernelcache.img4'), ('command', 'bootx')])

if __name__ == '__main__':
    unittest.main()


class KernelSwapTests(unittest.TestCase):
    def test_folder_and_cli(self):
        from pathlib import Path
        from plusra1n.core import Project
        from plusra1n.sshrd import kernel_swap_folder
        root = Path(__file__).resolve().parents[1]
        p = Project(root, 'n66ap-20B82')
        self.assertEqual(kernel_swap_folder(p, 'n66ap-20H392').name, 'ios16-sshrd-kernel-n66ap-20H392')
        cli = (root / 'src/plusra1n/cli.py').read_text()
        self.assertEqual(cli.count("'--kernel-from'"), 2)
        self.assertIn('kernel_from=args.kernel_from', cli)

    def test_kernel_from_is_only_for_the_sshrd(self):
        from pathlib import Path
        from plusra1n.core import Project, PortError
        from plusra1n.sshrd import boot
        p = Project(Path(__file__).resolve().parents[1], 'n66ap-20B82')
        with self.assertRaises(PortError):
            boot(p, 'ios16', plan=True, kernel_from='n66ap-20H392')
