"""78 section 20: the RAM-only SEP baseline on the stock 15.8.8 SSHRD with the phone's storage hidden."""
import unittest
from pathlib import Path

from plusra1n.core import PortError
from plusra1n import ios17_tests as t
from plusra1n.sshrd import STOCK_NOSTORAGE, STORAGE_HOLDS

ROOT = Path(__file__).resolve().parents[1]
RESEARCH = Path.home() / 'Developer/plusra1n-research/ios17'
PHONE_DTB = RESEARCH / 'phone-devicetree/devicetree.n66ap-20B82.dtb'
K15 = RESEARCH / 'k15-iphone.raw'
BOOT_ARGS = 'rd=md0 debug=0x2014e cs_enforcement_disable=1 panic-wait-forever=1 -v keepsyms=1 panic=0 wdt=-1'


class HoldShapeTests(unittest.TestCase):
    def test_two_same_length_compatible_holds(self):
        self.assertEqual(STORAGE_HOLDS, (('/device-tree/arm-io/apcie', 'compatible', 'apcie,s8000', 'apcie,h8000'),
                                         ('/device-tree/arm-io/nvme-mmu0', 'compatible', 'nvme-mmu,s8000', 'nvme-mmu,h8000')))
        self.assertEqual(STOCK_NOSTORAGE, 'stock-sshrd-nostorage')

    def test_bundle_name_guard(self):
        from plusra1n.sshrd import check_stock_sshrd

        class P:
            research = True
        with self.assertRaisesRegex(PortError, 'Unknown stock SSHRD bundle'):
            check_stock_sshrd(P(), 'stock-sshrd-other')

    @unittest.skipUnless(PHONE_DTB.is_file(), 'phone devicetree capture not present')
    def test_holds_change_exactly_two_bytes_of_the_phone_devicetree(self):
        from plusra1n.devicetree import parse, replace_string_entry
        blob = PHONE_DTB.read_bytes()
        patched = blob
        for path, prop, old, new in STORAGE_HOLDS:
            patched = replace_string_entry(patched, path, prop, old, new)
        self.assertEqual(sum(1 for a, b in zip(blob, patched) if a != b), 2)
        comps = {n['path']: n['props'].get('compatible') for n in parse(patched)}
        self.assertEqual(comps['/device-tree/arm-io/apcie'].split(b'\0')[0], b'apcie,h8000')
        self.assertEqual(comps['/device-tree/arm-io/nvme-mmu0'].split(b'\0')[0], b'nvme-mmu,h8000')

    @unittest.skipUnless(K15.is_file(), '15.8.8 kernelcache not present')
    def test_only_the_pcie_and_nvme_mmu_drivers_match_the_held_strings(self):
        from plusra1n.kc import KC
        kc = KC(K15)
        matches = set()
        for bid, k in kc.kexts.items():
            for name, p in (k.get('IOKitPersonalities') or {}).items():
                m = p.get('IONameMatch')
                for x in (m if isinstance(m, list) else [m]):
                    if x in ('apcie,s8000', 'nvme-mmu,s8000', 'apcie,h8000', 'nvme-mmu,h8000'):
                        matches.add((x, p.get('IOClass')))
        self.assertEqual(matches, {('apcie,s8000', 'AppleS8000PCIe'), ('nvme-mmu,s8000', 'AppleNVMeMMU')})


class FakePhone:
    """Answers b0_stock_checks' read-only commands from a table; anything else is a test failure."""
    def __init__(self, **over):
        self.answers = {
            'uname -r': '21.6.0',
            'sysctl -n kern.bootargs': BOOT_ARGS,
            'storage': 'NVME_END\nls: /dev/disk*: No such file or directory\n/dev/md0 on / (hfs, local)\n',
            'pcie': 'PCIE_END\n    "compatible" = <"apcie,h8000">\n',
            'held': 'EFF_END\n+-o IOResources  <class IOResources>\n',
            'sep': '+-o AppleSEPManager  <class AppleSEPManager>\n    "sep-booted" = No\n',
            'xart': '1',
        }
        self.answers.update(over)

    def darwin_major(self):
        return int(self.answers['uname -r'].split('.')[0])

    def out(self, command, timeout=120):
        if command == 'sysctl -n kern.bootargs':
            return self.answers[command]
        if command == t.STORAGE_PROBE:
            return self.answers['storage']
        if command.startswith('ioreg -r -c AppleS8000PCIe'):
            return self.answers['pcie']
        if command.startswith('for c in AppleEffaceableStorage'):
            return self.answers['held']
        if command.startswith('ioreg -r -d1 -w0 -c AppleSEPManager'):
            return self.answers['sep']
        if command.startswith('ioreg -p IODeviceTree -n xART'):
            return self.answers['xart']
        raise AssertionError(f'unexpected command {command}')


def note(name, text):
    pass


class StockB0Tests(unittest.TestCase):
    def test_passes_on_the_expected_no_storage_ramdisk(self):
        result = t.b0_stock_checks(FakePhone(), note, BOOT_ARGS)
        self.assertEqual(result['storage'], 'none (apcie held)')

    def test_stops_on_each_wrong_answer(self):
        cases = {
            'Darwin 22': {'uname -r': '22.1.0'},
            'booted arguments': {'sysctl -n kern.bootargs': BOOT_ARGS + ' rd=disk1s8'},
            'Storage is visible': {'storage': 'NVME_END\n/dev/disk0\n/dev/disk1s1\n'},
            'PCIe or NVMe-MMU driver': {'pcie': '+-o AppleS8000PCIe  <class AppleS8000PCIe>\nPCIE_END\n "compatible" = <"apcie,h8000">'},
            'apcie hold': {'pcie': 'PCIE_END\n    "compatible" = <"apcie,s8000">\n'},
            'Effaceable': {'held': '+-o AppleEffaceableStorage\nEFF_END\n+-o IOResources\n'},
            'not-booted state': {'sep': '"sep-booted" = Yes\n'},
            'xART devicetree node': {'xart': '0'},
        }
        for why, over in cases.items():
            with self.subTest(why), self.assertRaisesRegex(PortError, why):
                t.b0_stock_checks(FakePhone(**over), note, BOOT_ARGS)


class WiringTests(unittest.TestCase):
    def test_sep_ram_stock_variant_and_cli(self):
        src = (ROOT / 'src/plusra1n/ios17_tests.py').read_text()
        body = src[src.index('def sep_ram('):src.index('\ndef ', src.index('def sep_ram(') + 10)]
        self.assertIn("require(variant in ('e1', 'stock15')", body)
        self.assertIn('bundle = stock_nostorage_check(project)', body)
        self.assertIn('b0_stock_checks(phone, note, bundle[\'boot_args\']) if variant == \'stock15\'', body)
        self.assertIn("probe = acmprobe_binary(project)", body)
        self.assertIn("phone.remote_sha256(ACMPROBE_COPY_STOCK) == sha256(probe)", body)
        self.assertIn("phone.allow(f'chmod 755 {ACMPROBE_COPY_STOCK}')", body)
        self.assertIn("raw = phone.out(f'{ACMPROBE_COPY_STOCK} raw 2>&1', 300)", body)
        self.assertEqual(t.ACMPROBE_COPY_STOCK, '/mnt1/plusra1n-acmprobe')
        # the probe run itself passes the handshake guard; its chmod does not without allow()
        self.assertIsNone(t.handshake_refusal('/mnt1/plusra1n-acmprobe raw 2>&1'))
        self.assertIsNotNone(t.handshake_refusal('chmod 755 /mnt1/plusra1n-acmprobe'))
        cli = (ROOT / 'src/plusra1n/cli.py').read_text()
        self.assertIn("t.sep_ram(project, port=args.port, variant='stock15')", cli)
        self.assertIn("no_storage=args.no_storage)", cli)

    def test_acm_tally(self):
        log = ('SEP cmd(29)~5 on CS[0] (perm=0x0000000000000000 SUID=-1) took 1(1) ms -> ioErr=0x0 acmErr=-3.\n'
               'SEP cmd(29)~6 on CS[0] (perm=0x0000000000000000 SUID=-1) took 1(1) ms -> ioErr=0x0 acmErr=-3.\n'
               'SEP cmd(10)~0 on CS[0] (perm=0x0000000000000000 SUID=0) took 23(67) ms -> ioErr=0x0 acmErr=0.\n')
        self.assertEqual(t.acm_tally(log), {'cmd 29: acmErr -3': 2, 'cmd 10: acmErr 0': 1})


if __name__ == '__main__':
    unittest.main()
