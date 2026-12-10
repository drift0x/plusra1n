"""Touch Stage 0a (docs/ios17-logs/56-touch-plan.md, EXPERIMENTAL): one AppleMultitouchSPI personality in the prelink
XML of the booted d5d storage kernel (kernel_touch_17.py, touch-17.json). Synthetic tests need no kernelcache; the real
ones run when the booted d5d kernel and the n66ap 15.8.8 donor are on this Mac."""
import copy
import glob
import hashlib
import json
import plistlib
import tempfile
import unittest
from pathlib import Path

from plusra1n.core import PortError
from plusra1n import kernel_touch_17 as T
from plusra1n.kc import plist

ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / 'profiles/targets/n66ap-21H461' / T.PROFILE
# The storage kernel that booted cleanly with display d5d (boots 57-60), kept privately (not in git).
BASE = Path.home() / 'Developer/plusra1n-research/ios17/2026-12-10-touch-stage0/kernel-d5d-booted.raw'
BOARD = Path.home() / 'plusra1n/work/targets/n66ap-20H392'
DONOR = BOARD / 'kernel-inputs/iphone7_bootstrap/kernel.research.raw'
FIRMWARE = BOARD / T.FIRMWARE
# Every decoded phone devicetree on this Mac: 20H392 (stock 15.8.8 board) and 20B82 (the 16.1 SSHRD devicetree the
# storage boot ships, devicetree-patches.json).
PHONE_DT = sorted(glob.glob(str(Path.home() / 'Developer/plusra1n-research/ios17/phone-devicetree/devicetree.n66ap-*.dtb')))

HEAD = b'<dict><key>_PrelinkInfoDictionary</key><array>'
SPU = (b'<dict><key>CFBundleIdentifier</key><string ID="5">com.apple.driver.AppleSPU</string><key>IOKitPersonalities</key>'
       b'<dict><key>AppleSPUControl</key><dict><key>IONameMatch</key><array><string>mtouch-hold</string><string>opal'
       b'</string></array><key>CFBundleIdentifier</key><string IDREF="5"/></dict></dict></dict>')


def amspi_entry(personalities=b'<dict></dict>'):
    return (b'<dict><key>CFBundleIdentifier</key><string>com.apple.driver.AppleMultitouchSPI</string>'
            b'<key>IOKitPersonalities</key>' + personalities + b'<key>CFBundleVersion</key><string>7150.1</string></dict>')


def donor_like():
    """The shape of the donor personality (values as decoded from the n66ap 15.8.8 kernel)."""
    return {'IOClass': T.IOCLASS, 'fll-mval-addr': 0x10003060, 'parser-type': 1, 'IOProviderClass': T.PROVIDER,
            'mt-merge-personality': 'C1F5C,1', 'HIDServiceSupport': True, 'IONameMatch': ['multi-touch,n66'],
            'IOCFPlugInTypes': {'0516B563-B15B-11DA-96EB-0014519758EF': 'AppleMultitouchSPI.kext/PlugIns/MultitouchHID.plugin'},
            'CFBundleIdentifier': T.AMSPI, 'fw-execute-addr': 0x10003400, 'Z2Compliant': True}


class FakeKC:
    """A kernel whose __PRELINK_INFO holds `xml` at file offset 0x100, zero padded to `size`."""
    ADDR = 0xfffffff007c34000

    def __init__(self, xml: bytes, size: int = 0x4000):
        self.segments = [{'name': '__PRELINK_INFO', 'addr': self.ADDR, 'size': size, 'offset': 0x100,
                          'sections': [{'name': '__info', 'addr': self.ADDR, 'size': size, 'offset': 0x100}]}]
        self.data = b'\xaa' * 0x100 + xml + b'\0' * (size - len(xml)) + b'\xbb' * 0x40
        self.kexts = {e['CFBundleIdentifier']: e for e in plist(xml)['_PrelinkInfoDictionary']}

    def offset(self, va):
        return 0x100 + va - self.ADDR


def fake(*entries, size=0x4000):
    xml = HEAD + b''.join(entries) + b'</array><key>_PrelinkKCID</key><integer size="64">0x7</integer></dict>'
    return FakeKC(xml, size)


def decoded(data, kc):
    seg = kc.segments[0]
    return plist(data[0x100:0x100 + seg['size']].rstrip(b'\0'))


class WriterTests(unittest.TestCase):
    def test_round_trip_every_kind_through_kc_plist_and_plistlib(self):
        value = {'int': 0x10003400, 'zero': 0, 'big': (1 << 64) - 1, 'yes': True, 'no': False, 'text': 'a<b>&c',
                 'nested': {'list': [1, 'two', {'three': b'\x00\x01\xfe'}], 'empty': {}}, 'array': [], 'data': bytes(range(256))}
        xml = T.to_xml(value)
        self.assertNotIn('ID=', xml)
        self.assertIn('<integer size="64">0x10003400</integer>', xml)
        self.assertEqual(T.parse_fragment(xml), value)
        self.assertEqual(plist(xml.encode()), value)
        self.assertEqual(plistlib.loads(f'<plist version="1.0">{xml}</plist>'.encode()), value)

    def test_writer_refuses_what_the_prelink_cannot_hold(self):
        for bad in (-1, 1 << 64, 1.5, None):
            with self.assertRaises((PortError, TypeError)):
                T.to_xml({'k': bad})

    def test_canonical_sha_is_the_plan_form(self):
        value = {'b': b'\x01', 'a': 1}
        self.assertEqual(T.canonical_sha256(value),
                         hashlib.sha256(b'{"a": 1, "b": "01"}').hexdigest())


class AddPersonalityTests(unittest.TestCase):
    def test_adds_one_personality_and_nothing_else(self):
        kc = fake(amspi_entry(), SPU)
        value = donor_like()
        out = T.add_personality(kc.data, kc, T.AMSPI, T.PERSONALITY, T.to_xml(value), value)
        self.assertEqual(len(out), len(kc.data))
        self.assertEqual(out[:0x100], kc.data[:0x100])
        self.assertEqual(out[-0x40:], kc.data[-0x40:])
        after = decoded(out, kc)
        before = decoded(kc.data, kc)
        self.assertEqual(after['_PrelinkKCID'], 7)
        self.assertEqual(after['_PrelinkInfoDictionary'][1], before['_PrelinkInfoDictionary'][1])
        self.assertEqual(after['_PrelinkInfoDictionary'][0]['IOKitPersonalities'], {T.PERSONALITY: value})
        self.assertEqual(after['_PrelinkInfoDictionary'][0]['CFBundleVersion'], '7150.1')

    def test_self_closing_empty_dict_is_accepted(self):
        kc = fake(amspi_entry(b'<dict/>'), SPU)
        value = donor_like()
        out = T.add_personality(kc.data, kc, T.AMSPI, T.PERSONALITY, T.to_xml(value), value)
        self.assertEqual(decoded(out, kc)['_PrelinkInfoDictionary'][0]['IOKitPersonalities'], {T.PERSONALITY: value})

    def test_refuses_non_empty_personalities_and_its_own_output(self):
        kc = fake(amspi_entry(b'<dict><key>Other</key><dict><key>IOClass</key><string>X</string></dict></dict>'), SPU)
        value = donor_like()
        with self.assertRaisesRegex(PortError, 'not empty'):
            T.add_personality(kc.data, kc, T.AMSPI, T.PERSONALITY, T.to_xml(value), value)
        clean = fake(amspi_entry(), SPU)
        once = T.add_personality(clean.data, clean, T.AMSPI, T.PERSONALITY, T.to_xml(value), value)
        again = FakeKC(once[0x100:0x100 + 0x4000].rstrip(b'\0'))
        with self.assertRaises(PortError):
            T.add_personality(again.data, again, T.AMSPI, T.PERSONALITY, T.to_xml(value), value)

    def test_refuses_a_duplicate_personality_name(self):
        other = (b'<dict><key>CFBundleIdentifier</key><string>com.example.other</string><key>IOKitPersonalities</key><dict>'
                 b'<key>' + T.PERSONALITY.encode() + b'</key><dict><key>IOClass</key><string>X</string></dict></dict></dict>')
        kc = fake(amspi_entry(), other)
        value = donor_like()
        with self.assertRaisesRegex(PortError, 'already exists'):
            T.add_personality(kc.data, kc, T.AMSPI, T.PERSONALITY, T.to_xml(value), value)

    def test_refuses_wrong_identity_and_placement(self):
        kc = fake(amspi_entry(), SPU)
        for key, bad in (('CFBundleIdentifier', 'com.apple.driver.AppleMultitouchSPIN66'), ('IOClass', 'AppleMultitouchSPI'),
                         ('IOProviderClass', 'AppleARMIODevice'), ('Placement', 'Top')):
            value = donor_like()
            value[key] = bad
            with self.assertRaises(PortError, msg=key):
                T.add_personality(kc.data, kc, T.AMSPI, T.PERSONALITY, T.to_xml(value), value)

    def test_refuses_xml_that_is_not_the_value_or_uses_idref(self):
        kc = fake(amspi_entry(), SPU)
        value = donor_like()
        other = dict(value, **{'parser-type': 2})
        with self.assertRaises(PortError):
            T.add_personality(kc.data, kc, T.AMSPI, T.PERSONALITY, T.to_xml(other), value)
        with self.assertRaises(PortError):
            T.add_personality(kc.data, kc, T.AMSPI, T.PERSONALITY,
                              T.to_xml(value).replace('<true/>', '<integer IDREF="9"/>', 1), value)

    def test_refuses_when_the_padding_is_too_small(self):
        xml = HEAD + amspi_entry() + SPU + b'</array></dict>'
        kc = FakeKC(xml, size=len(xml) + 64)
        value = donor_like()
        with self.assertRaisesRegex(PortError, 'no room'):
            T.add_personality(kc.data, kc, T.AMSPI, T.PERSONALITY, T.to_xml(value), value)


    def test_room_is_the_parsed_info_section(self):
        xml = HEAD + amspi_entry() + SPU + b'</array></dict>'
        value = donor_like()
        kc = FakeKC(xml)
        kc.segments[0]['sections'][0]['size'] = len(xml) + 64       # segment has room, the parsed section does not
        with self.assertRaisesRegex(PortError, 'no room'):
            T.add_personality(kc.data, kc, T.AMSPI, T.PERSONALITY, T.to_xml(value), value)
        kc = FakeKC(xml)
        kc.segments[0]['sections'] = []
        with self.assertRaisesRegex(PortError, '__info'):
            T.add_personality(kc.data, kc, T.AMSPI, T.PERSONALITY, T.to_xml(value), value)


class BootGuardTests(unittest.TestCase):
    """The boot paths: a touch kernel only rides in the touch storage boot it was approved for."""

    class Target:
        def __init__(self, folder):
            self.target_dir = Path(folder)

    def test_recorded_touch_reads_the_record_then_the_pinned_outputs(self):
        spec = json.loads(PROFILE.read_text())
        with tempfile.TemporaryDirectory() as folder:
            target = self.Target(folder)
            self.assertEqual(T.recorded_touch(target, {'touch': {'variant': 't2'}}), 't2')    # kernel stage
            self.assertEqual(T.recorded_touch(target, {'touch': 't3'}), 't3')                 # bundle receipt
            old = {'kernel_raw_sha256': spec['outputs']['t2']}                               # receipt without 'touch'
            self.assertIsNone(T.recorded_touch(target, old, 'kernel_raw_sha256'))           # no touch profile
            (Path(folder) / T.PROFILE).write_text(PROFILE.read_text())
            self.assertEqual(T.recorded_touch(target, old, 'kernel_raw_sha256'), 't2')
            self.assertEqual(T.recorded_touch(target, {'raw_sha256': spec['outputs']['t4f'], 'touch': None}), 't4f')
            self.assertIsNone(T.recorded_touch(target, {'raw_sha256': spec['input_raw_sha256']}))

    def test_require_touch_allowed(self):
        T.require_touch_allowed(None, None, 'x')
        T.require_touch_allowed('t2', 't2', 'x')
        for touch, allowed in (('t2', None), (None, 't2'), ('t3', 't2')):
            with self.assertRaisesRegex(PortError, 'carries touch'):
                T.require_touch_allowed(touch, allowed, 'x')

    def test_each_variant_has_its_own_confirmation(self):
        self.assertEqual(sorted(T.STAGE_HARDWARE), sorted(T.VARIANTS))
        self.assertEqual(T.touch_confirmation('t2')[1], 'TOUCH T2')
        self.assertIn('0x319', T.touch_confirmation('t2')[0])
        self.assertIn('Chestnut LDO2', T.touch_confirmation('t3')[0])
        self.assertIn('firmware', T.touch_confirmation('t4f')[0])
        self.assertIn('PowerOnly', T.touch_confirmation('t3f')[0])
        self.assertEqual(T.touch_confirmation('t3f')[1], 'TOUCH T3F')
        with self.assertRaises(PortError):
            T.touch_confirmation('t9')

    def test_build_refuses_a_bad_combination_before_any_work(self):
        from unittest import mock
        from plusra1n import kernel_ios17

        class Stub:
            research = True
            profile = {'target': {'version': '17.7.11'}}

            @property
            def work(self):
                raise AssertionError('the build started work')

            def profile_path(self, name):
                raise AssertionError('the build read a profile')

        good = dict(userland='17', pcie='e3', gpu=True, gpu_shims=True, display='d5d', touch='t1')
        with mock.patch.object(kernel_ios17, 'fetch_kernel', side_effect=AssertionError('the build fetched')):
            for bad in ({'display': 'd5c'}, {'pcie': 'e2'}, {'userland': '16'}, {'fmt': 'raw'}, {'touch': 't9'}):
                with self.subTest(bad=bad), self.assertRaises(PortError):
                    kernel_ios17.build_ios17_kernel(Stub(), **{**good, **bad})


class VariantTests(unittest.TestCase):
    def test_variant_maps(self):
        base = donor_like()
        self.assertEqual(T.variant_personality(base, 't4'), base)
        self.assertEqual(T.variant_personality(base, 't1'), dict(base, IONameMatch=['multi-touch,n66-dry']))
        self.assertEqual(T.variant_personality(base, 't2'), dict(base, SurrenderPowerControl=True))
        self.assertEqual(T.variant_personality(base, 't3'), dict(base, PowerOnly=True))
        fw = {'Constructed Firmware': [b'\x01' * 8, b'\x02' * 4], 'ResetInterval': 432000}
        self.assertEqual(T.variant_personality(base, 't4f', fw), {**base, **fw})
        self.assertEqual(base, donor_like())                           # the donor dict is not modified
        with self.assertRaises(PortError):
            T.variant_personality(base, 't4f')
        with self.assertRaises(PortError):
            T.variant_personality(base, 't4', fw)
        with self.assertRaises(PortError):
            T.variant_personality(dict(base, PowerOnly=False), 't3')   # add never overwrites
        with self.assertRaises(PortError):
            T.variant_personality(base, 't5')
        self.assertEqual(sorted(T.VARIANTS), ['t1', 't2', 't3', 't3f', 't4', 't4f'])
        t3f = T.variant_personality(base, 't3f', fw)                  # t4f + PowerOnly, firmware keys first
        self.assertEqual(t3f, {**base, **fw, 'PowerOnly': True})
        self.assertEqual(list(t3f)[-1], 'PowerOnly')
        self.assertEqual(list(T.variant_personality(base, 't4f', fw)), list({**base, **fw}))   # t4f order unchanged
        with self.assertRaises(PortError):
            T.variant_personality(base, 't3f')

    def test_dry_name_matches_nothing_the_node_offers(self):
        spec = json.loads(PROFILE.read_text())
        kc = fake(amspi_entry(), SPU)
        value = T.variant_personality(donor_like(), 't1')
        out = T.add_personality(kc.data, kc, T.AMSPI, T.PERSONALITY, T.to_xml(value), value)
        after = FakeKC(out[0x100:0x100 + 0x4000].rstrip(b'\0'))
        scan = T.name_scan(after, spec['checks']['node_names'])
        self.assertEqual(scan, {n: [] for n in spec['checks']['node_names']})
        self.assertEqual(T.name_scan(after, [T.DRY_NAME]), {T.DRY_NAME: [[T.AMSPI, T.PERSONALITY]]})
        full = T.variant_personality(donor_like(), 't4')
        out = T.add_personality(kc.data, kc, T.AMSPI, T.PERSONALITY, T.to_xml(full), full)
        after = FakeKC(out[0x100:0x100 + 0x4000].rstrip(b'\0'))
        self.assertEqual(T.name_scan(after, spec['checks']['node_names']),
                         {n: ([[T.AMSPI, T.PERSONALITY]] if n == 'multi-touch,n66' else []) for n in spec['checks']['node_names']})

    def test_touch_needs_the_pinned_display(self):
        T.require_touch_display('d5d', 't1')
        T.require_touch_display('d5c', None)
        T.require_touch_display(None, None)
        for display in ('d5c', 'd5b', None):
            with self.assertRaisesRegex(PortError, 'never change a display variant and a touch variant together'):
                T.require_touch_display(display, 't1')
        with self.assertRaises(PortError):
            T.require_touch_display('d5d', 't9')


class ProfileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = json.loads(PROFILE.read_text())

    def test_pins(self):
        from plusra1n.kernel_d2255_17 import DONOR_RAW_SHA256
        s = self.spec
        self.assertEqual(s['display_variant'], 'd5d')
        self.assertEqual(s['input_raw_sha256'], 'f87d94ecfb5ceab940343c8fb5bb7dd80959c6d1e597bed3603d14341bb5a30a')
        self.assertEqual(s['donor']['raw_sha256'], DONOR_RAW_SHA256)
        self.assertEqual(s['donor']['canonical_sha256'], 'f108be72915908600f6d80ffa99447b4edc920322554e6fe5ac2222df983ae00')
        self.assertEqual(s['firmware']['sha256'], '25ae6f50b174ecfe07eecc688c492859d68f80efc800f99ca92d191af7e9610f')
        self.assertEqual(sorted(s['outputs']), sorted(T.VARIANTS))
        self.assertNotIn(s['input_raw_sha256'], s['outputs'].values())

    def test_checks_follow_the_plan(self):
        c = self.spec['checks']
        self.assertEqual([x[0] for x in c['string_xrefs']['SurrenderPowerControl']],
                         ['0xfffffff00605c524', '0xfffffff0060646f0', '0xfffffff006064728'])
        self.assertEqual(c['string_xrefs']['PowerOnly'][0][1], '0xfffffff006058744')
        self.assertEqual(c['power_consumers'], {k: [T.AMSPI] for k in ('function-power_ldo', 'function-power_ana',
                                                                       'function-clock_enable')})
        self.assertEqual(c['personality_free'], [])
        self.assertEqual(c['name_match']['multi-touch'], [])
        self.assertEqual(c['name_match']['multi-touch,n66'], [[T.AMSPI, T.PERSONALITY]])
        self.assertEqual(c['name_match']['multi-touch,n66,2'], [])
        self.assertEqual(c['name_match_dry']['multi-touch,n66'], [])
        self.assertEqual(c['name_match_dry'][T.DRY_NAME], [[T.AMSPI, T.PERSONALITY]])
        for table in (c['name_match'], c['name_match_dry']):
            self.assertEqual(table['mtouch-hold'], [['com.apple.driver.AppleSPU', 'AppleSPUControl']])
            self.assertEqual(sorted(table), sorted([*c['node_names'], 'mtouch-hold', T.DRY_NAME]))
        self.assertEqual(c['devicetree']['functions']['function-power_ana'], '4e000000454c706402030000')
        self.assertEqual(c['d2255_rail']['row'], '000000000000000019030100')

    def test_display_profile_is_unchanged_for_display_boots(self):
        display = json.loads((ROOT / 'profiles/targets/n66ap-21H461/display-rehost.json').read_text())
        self.assertEqual(display['checks']['personality_free'], [T.AMSPI])
        self.assertEqual(display['checks']['name_match']['multi-touch'], [])

    def test_tsmc_target_does_not_carry_the_touch_profile(self):
        self.assertFalse((ROOT / 'profiles/targets/n66map-21H461' / T.PROFILE).exists())
        self.assertIn("'touch-17.json'", (ROOT / 'tools/derive_tsmc_target.py').read_text())


class WiringTests(unittest.TestCase):
    def test_build_applies_touch_after_display_and_is_opt_in(self):
        import inspect
        from plusra1n.kernel_ios17 import build_ios17_kernel
        self.assertIsNone(inspect.signature(build_ios17_kernel).parameters['touch'].default)
        src = (ROOT / 'src/plusra1n/kernel_ios17.py').read_text()
        self.assertLess(src.index('apply_display_17(project'), src.index('apply_touch_17(project'))
        self.assertLess(src.index('apply_acmnowait_17(patched'), src.index('apply_touch_17(project'))
        self.assertLess(src.index('apply_fb_ladder(patched'), src.index('apply_touch_17(project'))
        self.assertLess(src.index('apply_touch_17(project'), src.index("if fmt == 'lzss':\n            # img4lib"))
        self.assertIn('require_touch_display(display, touch)', src)
        self.assertIn("'touch': touch_record", src)

    def test_cli_offers_exactly_the_variants(self):
        src = (ROOT / 'src/plusra1n/cli.py').read_text()
        self.assertIn("ios17.add_argument('--touch', choices=['t1', 't2', 't3', 't3f', 't4', 't4f']", src)
        self.assertIn('touch=args.touch', src)

    def test_storage_boot_is_unchanged_unless_touch_is_set(self):
        from plusra1n import boot17
        self.assertIsNone(boot17.STORAGE_TOUCH)
        self.assertEqual(boot17.STORAGE_DISPLAY, T.TOUCH_DISPLAY)
        src = (ROOT / 'src/plusra1n/boot17.py').read_text()
        self.assertIn('require_touch_display(STORAGE_DISPLAY, STORAGE_TOUCH)', src)
        self.assertIn('display=STORAGE_DISPLAY, touch=STORAGE_TOUCH)', src)
        self.assertIn("(kstage.get('touch') or {}).get('variant') == STORAGE_TOUCH", src)
        self.assertLess(src.index('require_touch_display(STORAGE_DISPLAY, STORAGE_TOUCH)'), src.index('if replace:\n'))

    def test_boot_paths_check_touch(self):
        src = (ROOT / 'src/plusra1n/boot17.py').read_text()
        boot = src[src.index('def boot_storage17'):]
        self.assertIn("'touch': (kstage.get('touch') or {}).get('variant'),", src)          # the receipt carries it
        self.assertIn('allow_touch=STORAGE_TOUCH', src)
        self.assertIn("require_touch_allowed(touch, STORAGE_TOUCH, 'This storage bundle')", boot)
        self.assertIn("record.get('kernel_raw_sha256') == other.stage('kernel')['raw_sha256']", boot)
        self.assertLess(boot.index('require_touch_allowed('), boot.index('if plan:'))
        self.assertLess(boot.index('require_chestnut_in_bundle(touch, record.get('), boot.index('if plan:'))
        self.assertLess(boot.index("'BOOT IOS17')"), boot.index('confirm_action(*touch_confirmation(touch))'))
        self.assertLess(boot.index('confirm_action(*touch_confirmation(touch))'), boot.index('query_device(project'))
        sshrd = (ROOT / 'src/plusra1n/sshrd.py').read_text()
        swap = sshrd[sshrd.index('def build_kernel_swap_sshrd'):]
        self.assertIn('allow_touch=None', swap[:200])
        self.assertIn("require_touch_allowed(touch, allow_touch, f'The {kernel_target} kernel')", swap)
        self.assertIn("'userland': userland, 'touch': touch,", swap)
        a9 = sshrd[sshrd.index('def boot_ios16_sshrd_a9'):sshrd.index('def build_kernel_swap_sshrd')]
        self.assertIn("require_touch_allowed(recorded_touch(Project(project.root, kernel_from), record, 'kernel_raw_sha256'), None,", a9)
        self.assertLess(a9.index('require_touch_allowed('), a9.index('if plan:'))


@unittest.skipUnless(BASE.is_file() and DONOR.is_file(), 'the booted d5d kernel or the n66ap 15.8.8 donor is not on this Mac')
class RealKernelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from plusra1n.kc import KC
        cls.spec = json.loads(PROFILE.read_text())
        cls.kernel = BASE.read_bytes()
        cls.donor = KC(DONOR)
        cls.work = Path(tempfile.mkdtemp(prefix='touch-test-'))

    @classmethod
    def tearDownClass(cls):
        import shutil
        shutil.rmtree(cls.work, ignore_errors=True)

    def build(self, variant, spec=None, kernel=None):
        fw = FIRMWARE if T.VARIANTS[variant].get('firmware') else None
        return T.apply_touch(kernel or self.kernel, self.donor, spec or self.spec, variant, self.work, fw)

    def test_the_base_is_the_pinned_d5d_kernel(self):
        self.assertEqual(hashlib.sha256(self.kernel).hexdigest(), self.spec['input_raw_sha256'])

    def test_donor_personality_is_the_pinned_one(self):
        value = T.donor_personality(self.donor, self.spec)
        self.assertEqual(T.canonical_sha256(value), self.spec['donor']['canonical_sha256'])
        self.assertEqual(value['IONameMatch'], ['multi-touch,n66'])
        self.assertEqual(value['fw-execute-addr'], 0x10003400)
        for key in ('Placement', 'PowerOnly', 'SurrenderPowerControl'):
            self.assertNotIn(key, value)

    def test_each_variant_builds_and_passes_every_gate(self):
        for variant in ('t1', 't2', 't3', 't4', 't4f', 't3f'):
            with self.subTest(variant=variant):
                if T.VARIANTS[variant].get('firmware') and not FIRMWARE.is_file():
                    self.skipTest(f'N66.mtprops is not prepared ({FIRMWARE}): {variant} not built')
                data, record = self.build(variant)
                self.assertEqual(len(data), len(self.kernel))
                self.assertEqual(record['output_raw_sha256'], self.spec['outputs'][variant])
                self.assertTrue(record['output_pinned'])
                self.assertEqual(record['input_gates']['string_xrefs']['SurrenderPowerControl'], 3)
                want = self.spec['checks']['name_match_dry' if variant == 't1' else 'name_match']
                self.assertEqual(record['output_gates']['name_match'], want)
                self.assertGreater(record['output_gates']['prelink_free'], 0)

    def test_the_build_refuses_its_own_output_and_any_other_base(self):
        data, _ = self.build('t1')
        with self.assertRaisesRegex(PortError, 'already a touch kernel'):
            self.build('t4', kernel=data)
        spec = copy.deepcopy(self.spec)
        spec['outputs'] = {}
        with self.assertRaisesRegex(PortError, 'not the pinned display'):
            self.build('t4', spec=spec, kernel=self.kernel[:-1] + b'\x01')

    def test_a_wrong_output_pin_is_refused(self):
        spec = copy.deepcopy(self.spec)
        spec['outputs']['t3'] = '0' * 64
        with self.assertRaisesRegex(PortError, 'not the pinned'):
            self.build('t3', spec=spec)

    def test_a_moved_gate_is_refused(self):
        spec = copy.deepcopy(self.spec)
        spec['checks']['string_xrefs']['SurrenderPowerControl'].pop()
        with self.assertRaisesRegex(PortError, 'SurrenderPowerControl'):
            self.build('t2', spec=spec)
        spec = copy.deepcopy(self.spec)
        spec['donor']['canonical_sha256'] = '0' * 64
        with self.assertRaisesRegex(PortError, 'donor personality'):
            self.build('t4', spec=spec)


@unittest.skipUnless(PHONE_DT, "the phone's decoded devicetree is not on this Mac")
class DevicetreeTests(unittest.TestCase):
    def test_the_multi_touch_node_is_the_pinned_one(self):
        spec = json.loads(PROFILE.read_text())
        for path in PHONE_DT:
            with self.subTest(devicetree=Path(path).name):
                blob = Path(path).read_bytes()
                record = T.check_devicetree(blob, spec)
                self.assertEqual(record['node'], '/device-tree/arm-io/spi2/multi-touch')
                self.assertEqual(record['compatible'], ['multi-touch,n66,2'])
                self.assertEqual(record['touch_name_nodes'], ['/device-tree/arm-io/spi2/multi-touch'])
                bad = copy.deepcopy(spec)
                bad['checks']['devicetree']['functions']['function-power_ana'] = '4e000000454c706402000000'
                with self.assertRaisesRegex(PortError, 'function-power_ana'):
                    T.check_devicetree(blob, bad)

    def test_a_second_node_offering_a_touch_name_is_refused(self):
        spec = json.loads(PROFILE.read_text())
        blob = Path(PHONE_DT[0]).read_bytes()
        from plusra1n.devicetree import parse
        other = next(n for n in parse(blob) if len(n['props'].get('compatible', b'')) > len(T.DRY_NAME)
                     and 'multi-touch' not in n['path'])
        old = other['props']['compatible']
        for name in ('multi-touch,n66', T.DRY_NAME):
            new = name.encode() + b'\0' * (len(old) - len(name))
            with self.subTest(name=name):
                patched = blob.replace(old, new, 1)
                self.assertNotEqual(patched, blob)
                with self.assertRaisesRegex(PortError, 'touch name|appears in the devicetree'):
                    T.check_devicetree(patched, spec)


if __name__ == '__main__':
    unittest.main()
