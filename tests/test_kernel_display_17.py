import copy
import glob
import hashlib
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from plusra1n.core import PortError

ROOT = Path(__file__).resolve().parents[1]
RESEARCH = Path.home() / 'Developer/plusra1n-research/ios17'
KC_GPU = RESEARCH / '2026-12-05-display/route2/k32ff35b2.raw'     # the booted GPU kernel (with shims), decoded
# The iPhone 8 16.7.x donor, decoded (read only): the 20H392 board's iphone8_donor kernel input.
IP8 = Path.home() / 'plusra1n/work/targets/n66ap-20H392/kernel-inputs/iphone8_donor/kernel.research.raw'
# The phone's devicetree as the kernel-swap bundles decode it (sha256 a14200d7c3f4...), if one is on this Mac.
PHONE_DT = sorted(glob.glob(str(Path.home() / 'plusra1n/work/targets/n66ap-20H392/build/kernel-swap-*/devicetree.base.dtb')))
# The kernel-swap build deletes its work folder on success; the same unpatched ios16-sshrd devicetree, decoded once
# (sha256 a14200d7...), is kept in the research folder.
PHONE_DT = PHONE_DT or sorted(glob.glob(str(Path.home() / 'Developer/plusra1n-research/ios17/phone-devicetree/devicetree.n66ap-20H392.dtb')))
PROFILE = ROOT / 'profiles/targets/n66ap-21H461/display-rehost.json'
DRAFT = RESEARCH / '2026-12-05-display/route2/e-panel/panel-rehost.draft.json'
CH, PI = 'com.apple.driver.AppleChestnutDisplayPMU', 'com.apple.driver.ApplePinotLCD'
D0_SHA = 'b2b1b2741519'
D1_SHA = 'a986d9c415b3d7840fa40569f1cb68c65025086ed7456c9259c26ff9067762a0'
D1A_SHA = '554270e9c1a6b21f1dd756bba6e99cdc97f7b2ca7d844a10ffde25c6ead38b72'
AOP, CS46 = 'com.apple.driver.AppleAOPVoiceTrigger', 'com.apple.driver.AppleCS46L10Audio'


class HoldTests(unittest.TestCase):
    def test_d0_holds_only_the_backlight_driver(self):
        from plusra1n.kernel_display_17 import HOLDS, VARIANTS
        self.assertEqual(VARIANTS['d0'], ('D0',))
        bundle, personality, key, old, new = HOLDS['D0']
        self.assertEqual((bundle, personality, key, old), ('com.apple.driver.AppleARMPlatform', 'AppleARMBacklight',
                                                          'IONameMatch', 'backlight'))
        self.assertEqual(len(old), len(new))

    def test_d1_is_d0_plus_the_pinot_and_touch_holds(self):
        from plusra1n.kernel_display_17 import HOLDS, LIST_HOLDS, STAGED, VARIANTS
        self.assertEqual(VARIANTS['d1'], ('D0', 'PINOT', 'TOUCH'))
        self.assertEqual(STAGED, {'d1a', 'd1', 'd2', 'd3', 'd4', 'd5', 'd5b', 'd5c', 'd5d'})
        self.assertEqual(HOLDS['PINOT'], (PI, 'ApplePinotLCD', 'IONameMatch', 'lcd,pinot', 'lcdp-hold'))
        self.assertEqual(LIST_HOLDS['TOUCH'], ('com.apple.driver.AppleSPU', 'AppleSPUControl', 'IONameMatch',
                                               'multi-touch', 'mtouch-hold'))
        for row in [*HOLDS.values(), *LIST_HOLDS.values()]:
            self.assertEqual(len(row[3]), len(row[4]))
        # no code holds, and H9P (ADBE) is not touched by D1 at all
        src = (ROOT / 'src/plusra1n/kernel_display_17.py').read_text()
        self.assertNotIn('CODE_HOLDS', src)
        self.assertNotIn('AppleMobileDispH9P', json.dumps([HOLDS, LIST_HOLDS]))

    def test_d1a_is_chestnut_alone_one_variable_on_b0(self):
        # decision.md B1: Chestnut only (its LDO2 consumer, touch, held); Pinot (B2) comes in d1, on top of it
        from plusra1n.kernel_display_17 import VARIANT_STAGES, VARIANTS
        self.assertEqual(VARIANTS['d1a'], ('D0', 'TOUCH'))
        self.assertEqual(VARIANT_STAGES, {'d1a': ('DP1',), 'd1': ('DP1', 'DP2'), 'd2': ('DP1', 'DP2'), 'd3': ('DP1', 'DP2'),
                                          'd4': ('DP1', 'DP2'), 'd5': ('DP1', 'DP2'), 'd5b': ('DP1', 'DP2'),
                                          'd5c': ('DP1', 'DP2'), 'd5d': ('DP1', 'DP2')})

    def test_the_code_names_are_mapped_to_decision_md(self):
        doc = (ROOT / 'src/plusra1n/kernel_display_17.py').read_text()
        self.assertIn('d1a = decision.md B1 (Chestnut only); d1 = decision.md B2', doc)

    def test_display_needs_the_gpu_kernel_with_shims(self):
        src = (ROOT / 'src/plusra1n/kernel_ios17.py').read_text()
        self.assertIn("require(display is None or (gpu and gpu_shims)", src)

    def test_cli_offers_d0_to_d5d(self):
        src = (ROOT / 'src/plusra1n/cli.py').read_text()
        self.assertIn("'--display', choices=['d0', 'd1a', 'd1', 'd2', 'd3', 'd4', 'd5', 'd5b', 'd5c', 'd5d']", src)

    def test_d2_and_d3_keep_d1s_holds_and_stages(self):
        # d2 (B3) = d1 + graft + the ADBE hold; d3 (B4) = d2 with the ADBE hold released; D0, PINOT, TOUCH stay
        from plusra1n.kernel_display_17 import CARRIER, GRAFTED, HOLDS, VARIANT_STAGES, VARIANTS
        self.assertEqual(VARIANTS['d2'], ('D0', 'PINOT', 'TOUCH', 'ADBE'))
        self.assertEqual(VARIANTS['d3'], ('D0', 'PINOT', 'TOUCH'))
        self.assertEqual(VARIANT_STAGES['d2'], VARIANT_STAGES['d1'])
        self.assertEqual(VARIANT_STAGES['d3'], VARIANT_STAGES['d1'])
        self.assertEqual(GRAFTED, {'d2', 'd3', 'd4', 'd5', 'd5b', 'd5c', 'd5d'})
        self.assertEqual(HOLDS['ADBE'], (CARRIER, 'AppleADBE0-S8000', 'IONameMatch', 'adbe0,s8000', 'adbe0-hold0'))
        self.assertEqual(len(HOLDS['ADBE'][3]), len(HOLDS['ADBE'][4]))

    def test_unknown_variant_is_refused(self):
        from plusra1n.core import Project
        from plusra1n.kernel_display_17 import apply_display_17
        with tempfile.TemporaryDirectory() as t, self.assertRaisesRegex(PortError, 'Unknown display variant'):
            apply_display_17(Project(ROOT, 'n66ap-21H461'), b'', Path(t), 'd9')


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.spec = json.loads(PROFILE.read_text())

    def test_the_d2_d3_specs_extend_d1(self):
        from plusra1n.kernel_display_17 import CARRIER, H9P, variant_spec
        d1, d2, d3 = (variant_spec(self.spec, v) for v in ('d1', 'd2', 'd3'))
        self.assertEqual(d2['stages'], d1['stages'])
        for spec in (d2, d3):
            c = spec['checks']
            self.assertNotIn(H9P, c['unchanged_kexts'])
            self.assertNotIn(H9P, c['unchanged_entries'])
            self.assertEqual(sorted(c['unique_class_names'][CARRIER]),
                             ['AAPDriverH8', 'ADBE0H8Driver', 'DPBDriverV1', 'DitherDriverH6'])
            self.assertIn('AppleANXDPTXController', c['absent_class_names'])
            self.assertEqual(c['name_match']['lcd,pinot'], [])
            self.assertEqual(c['name_match']['backlight'], [])
            self.assertEqual(c['name_match']['multi-touch'], [])
            self.assertEqual(c['name_match']['disp0,t8010'], [[H9P, 'AppleADBE0-8970X']])
        self.assertEqual(d2['checks']['name_match']['adbe0,s8000'], [])
        self.assertEqual(d2['checks']['name_match']['adbe0-hold0'], [[CARRIER, 'AppleADBE0-S8000']])
        self.assertEqual(d3['checks']['name_match']['adbe0,s8000'], [[CARRIER, 'AppleADBE0-S8000']])
        self.assertEqual(d3['checks']['name_match']['adbe0-hold0'], [])
        self.assertIn(H9P, self.spec['checks']['unchanged_kexts'])          # the profile itself unchanged

    def test_the_profile_needs_the_iphone8_donor_allowed(self):
        from plusra1n.kernel_rehost import IPHONE8_DONOR_SHA256, validate_profile
        with self.assertRaisesRegex(PortError, 'iPad6,11 16.7.16'):
            validate_profile(self.spec)
        stages = validate_profile(self.spec, (IPHONE8_DONOR_SHA256,))
        self.assertEqual([(s['id'], s['donor'], s['slot']) for s in stages], [
            ('DP1', CH, 'com.apple.driver.AppleAOPVoiceTrigger'), ('DP2', PI, 'com.apple.driver.AppleCS46L10Audio')])
        self.assertEqual([len(s['bindings']) for s in stages], [8, 5])
        self.assertTrue(all(s['keep_personalities'] and s['donor_raw_sha256'] == IPHONE8_DONOR_SHA256 for s in stages))

    def test_chestnut_is_not_in_cs42l83(self):
        # decision.md: AppleCS42L83Audio's __DATA (0x150) leaves Chestnut (0x150) 0 bytes spare
        dp1 = self.spec['stages'][0]
        self.assertNotIn('CS42L83', dp1['slot'])
        lo, hi = (int(v, 16) for v in dp1['slot_segments']['__DATA'])
        self.assertEqual(hi - lo, 0x231)

    @unittest.skipUnless(DRAFT.is_file(), 'route2/e-panel draft not present')
    def test_bindings_equal_the_e_panel_draft(self):
        draft = json.loads(DRAFT.read_text())
        for mine, theirs in zip(self.spec['stages'], draft['stages']):
            self.assertEqual({k: v['target'] for k, v in mine['bindings'].items()},
                             {k: v['target'] for k, v in theirs['bindings'].items()})
        self.assertEqual(self.spec['checks']['donor_text_exec_sha256'], draft['checks']['donor_text_exec_sha256'])

    def test_every_binding_lands_in_apple_arm_platform_which_is_pinned(self):
        gpu = json.loads((ROOT / 'profiles/targets/n66ap-21H461/gpu-rehost.json').read_text())
        p = 'com.apple.driver.AppleARMPlatform'
        self.assertEqual(self.spec['checks']['kext_sha256'][p], gpu['checks']['kext_sha256'][p])
        self.assertEqual(sorted(self.spec['checks']['kext_sha256']), [
            'com.apple.driver.AppleAOPVoiceTrigger', p, 'com.apple.driver.AppleCS46L10Audio',
            'com.apple.driver.AppleMobileDispH9P', 'com.apple.driver.AppleSPU', 'com.apple.driver.AppleSynopsysMIPIDSI'])
        for stage in self.spec['stages']:
            for row in stage['bindings'].values():
                self.assertIn('AppleARMPlatform', row['why'])

    def test_chestnut_sites_are_the_reviewed_ones(self):
        c = self.spec['checks']
        self.assertEqual({row['call']: row['w1'] for row in c['chestnut_iic_sites'].values()},
                         {'0xfffffff0061218cc': 1, '0xfffffff006121a00': 1, '0xfffffff006121b3c': 2})
        self.assertEqual((c['chestnut_setldo']['entry'], c['chestnut_setldo']['call']),
                         ('0xfffffff006121990', '0xfffffff0061214dc'))
        self.assertEqual(c['chestnut_ldo_bound']['va'], '0xfffffff0061219ac')
        self.assertEqual(c['chestnut_ldo_bound']['words'][0], '71000c3f')          # cmp w1, #3
        self.assertEqual(c['devicetree']['reg'], '0x27')
        self.assertEqual(c['name_match']['adbe0,s8000'], [])
        self.assertEqual(c['name_match']['lcd,pinot'], [])
        self.assertEqual(c['name_match']['multi-touch'], [])
        self.assertEqual(c['unchanged_entries'], ['com.apple.driver.AppleMobileDispH9P',
                                                  'com.apple.driver.AppleSynopsysMIPIDSI'])

    def test_the_d1a_spec_runs_dp1_only_and_leaves_cs46l10_alone(self):
        from plusra1n.kernel_display_17 import renamed, variant_spec
        full = variant_spec(self.spec, 'd1')
        self.assertEqual(full, self.spec)
        a = variant_spec(self.spec, 'd1a')
        self.assertEqual([(s['id'], s['enabled']) for s in a['stages']], [('DP1', True), ('DP2', False)])
        self.assertEqual(renamed(a), {AOP: CH})
        self.assertEqual(renamed(full), {AOP: CH, CS46: PI})
        c = a['checks']
        self.assertNotIn(PI, c['unique_class_names'])
        self.assertNotIn('lcdp-hold', c['name_match'])
        self.assertEqual(c['name_match']['lcd,pinot'], [])
        self.assertEqual(c['name_match']['audio-control,cs46l10'], [[CS46, 'AppleCS46L10Audio']])
        self.assertEqual(c['absent_class_names'], ['AppleAOPVoiceTriggerController'])
        self.assertNotIn(PI, c['power_consumers']['function-lcd_ldo'])
        self.assertIn(PI, self.spec['checks']['power_consumers']['function-lcd_ldo'])   # the profile itself unchanged
        bad = copy.deepcopy(self.spec)
        bad['stages'][1]['enabled'] = False
        with self.assertRaisesRegex(PortError, 'both enabled'):
            variant_spec(bad, 'd1')

    def test_chestnut_vtable_loads_above_0x400_are_pinned(self):
        self.assertEqual(self.spec['checks']['chestnut_high_vtable_loads'], {'0x540': 1, '0x548': 1, '0x560': 3})
        self.assertEqual(self.spec['checks']['donor_chestnut_data_const'], '0xfffffff006ea1000')

    def test_the_tsmc_target_does_not_carry_the_display_profile(self):
        self.assertFalse((ROOT / 'profiles/targets/n66map-21H461/display-rehost.json').exists())
        self.assertIn("'display-rehost.json'", (ROOT / 'tools/derive_tsmc_target.py').read_text())
        self.assertFalse((ROOT / 'profiles/targets/n66map-21H461/display-graft.json').exists())
        self.assertIn("'display-graft.json'", (ROOT / 'tools/derive_tsmc_target.py').read_text())


class EngineTests(unittest.TestCase):
    """The per-stage donor pin leaves the iPad-only profiles exactly as strict as before."""

    def test_existing_profiles_still_validate_with_the_default(self):
        from plusra1n.kernel_rehost import validate_profile
        for name in ('rehost.json', 'pcie-rehost.json', 'gpu-rehost.json'):
            validate_profile(json.loads((ROOT / 'profiles/targets/n66ap-21H461' / name).read_text()))

    def test_a_single_donor_file_is_still_checked_against_the_ipad_pin(self):
        from plusra1n.kernel_rehost import apply_stages
        spec = json.loads((ROOT / 'profiles/targets/n66ap-21H461/gpu-rehost.json').read_text())
        with tempfile.TemporaryDirectory() as t:
            fake = Path(t) / 'donor.raw'
            fake.write_bytes(b'not a kernel')
            with self.assertRaisesRegex(PortError, 'is not the pinned re-host donor'):
                apply_stages(b'', fake, spec, Path(t))

    def test_a_stage_cannot_pin_a_donor_the_caller_did_not_pass(self):
        from plusra1n.kernel_rehost import DONOR_SHA256, IPHONE8_DONOR_SHA256, validate_profile
        spec = json.loads(PROFILE.read_text())
        mixed = copy.deepcopy(spec)
        mixed['donor']['raw_sha256'] = DONOR_SHA256
        with self.assertRaisesRegex(PortError, 'DP1: the donor pin is not one of the allowed'):
            validate_profile(mixed, (DONOR_SHA256, 'f' * 64))
        validate_profile(mixed, (DONOR_SHA256, IPHONE8_DONOR_SHA256))

    def test_a_cross_stage_binding_must_name_a_stage_with_the_same_donor(self):
        from plusra1n.kernel_rehost import DONOR_SHA256, IPHONE8_DONOR_SHA256, validate_profile
        spec = json.loads(PROFILE.read_text())
        spec['stages'][1]['bindings']['0xfffffff006121000'] = {'stage': 'DP1', 'why': 'synthetic: into Chestnut'}
        validate_profile(spec, (IPHONE8_DONOR_SHA256,))
        spec['stages'][0]['donor_raw_sha256'] = DONOR_SHA256
        with self.assertRaisesRegex(PortError, "stage 'DP1' used another donor kernel"):
            validate_profile(spec, (DONOR_SHA256, IPHONE8_DONOR_SHA256))

    def test_known_ipad_corrections_do_not_apply_to_another_donor(self):
        from plusra1n.kernel_rehost import DONOR_SHA256, IPHONE8_DONOR_SHA256, KNOWN_CORRECTIONS, validate_profile
        spec = json.loads(PROFILE.read_text())
        va = min(KNOWN_CORRECTIONS)
        spec['stages'][0]['bindings'][f'{va:#x}'] = {'target': '0xfffffff005a40000', 'why': 'synthetic: not a correction'}
        validate_profile(spec, (IPHONE8_DONOR_SHA256,))
        spec['donor']['raw_sha256'] = spec['stages'][0]['donor_raw_sha256'] = DONOR_SHA256
        with self.assertRaisesRegex(PortError, 'known-wrong ApplePMGR binding'):
            validate_profile(spec, (DONOR_SHA256, IPHONE8_DONOR_SHA256))


@unittest.skipUnless(KC_GPU.is_file(), 'GPU chain kernel not present on this Mac')
class BuildTests(unittest.TestCase):
    def test_d0_changes_nine_bytes_of_the_prelink_xml(self):
        from plusra1n.core import Project
        from plusra1n.kernel_display_17 import apply_display_17
        data = KC_GPU.read_bytes()
        with tempfile.TemporaryDirectory() as t:
            out, rec = apply_display_17(Project(ROOT, 'n66ap-21H461'), data, Path(t), 'd0')
            self.assertEqual(sorted(Path(t).iterdir()), [])
        self.assertEqual(rec, {'variant': 'd0', 'holds': ['D0']})
        self.assertTrue(hashlib.sha256(out).hexdigest().startswith(D0_SHA))
        diff = [i for i in range(len(data)) if data[i] != out[i]] if len(out) == len(data) else None
        self.assertIsNotNone(diff)
        self.assertEqual(len(diff), sum(a != b for a, b in zip('backlight', 'bklt-hold')))
        self.assertEqual(out[diff[0] - 1:diff[0] + 8], b'bklt-hold')
        self.assertNotIn(b'<key>IONameMatch</key><string>backlight</string>', out)

    def test_d0_refuses_a_kernel_already_held(self):
        from plusra1n.core import Project
        from plusra1n.kernel_display_17 import apply_display_17
        with tempfile.TemporaryDirectory() as t:
            out, _ = apply_display_17(Project(ROOT, 'n66ap-21H461'), KC_GPU.read_bytes(), Path(t), 'd0')
            with self.assertRaises(PortError):
                apply_display_17(Project(ROOT, 'n66ap-21H461'), out, Path(t), 'd0')


@unittest.skipUnless(KC_GPU.is_file() and IP8.is_file(), 'GPU chain kernel or the iPhone 8 donor not present on this Mac')
class D1Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from plusra1n import kernel_display_17
        from plusra1n.core import Project
        from plusra1n.kc import KC
        cls.kc, cls.donor = KC(KC_GPU), KC(IP8)
        cls.spec = json.loads(PROFILE.read_text())
        cls.data = KC_GPU.read_bytes()
        cls.temp = Path(tempfile.mkdtemp())
        saved = kernel_display_17.donor_path
        kernel_display_17.donor_path = lambda project, explicit=None: IP8
        try:
            cls.out, cls.record = kernel_display_17.apply_display_17(Project(ROOT, 'n66ap-21H461'), cls.data, cls.temp, 'd1')
            cls.out_a, cls.record_a = kernel_display_17.apply_display_17(Project(ROOT, 'n66ap-21H461'), cls.data,
                                                                         cls.temp, 'd1a')
        finally:
            kernel_display_17.donor_path = saved
        cls.left = sorted(cls.temp.iterdir())
        (cls.temp / 'd1.raw').write_bytes(cls.out)
        cls.out_kc = KC(cls.temp / 'd1.raw')
        (cls.temp / 'd1a.raw').write_bytes(cls.out_a)
        cls.out_a_kc = KC(cls.temp / 'd1a.raw')

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.temp, ignore_errors=True)

    def test_the_input_is_the_pinned_gpu_kernel(self):
        self.assertEqual(hashlib.sha256(self.data).hexdigest(), self.spec['input_raw_sha256'])

    def test_gates_pass_on_the_input_and_the_donor(self):
        from plusra1n.kernel_display_17 import donor_gates, gates
        self.assertEqual(gates(self.kc, self.spec), {'kexts': 6, 'vtable_slots': 2})
        self.assertEqual(donor_gates(self.donor, self.spec), {'iic_sites': 3, 'setldo_loads': 1,
                                                              'ldo_bound': '0xfffffff0061219ac', 'setldo_pointers': 1})

    def test_a_changed_dependency_or_site_is_refused(self):
        from plusra1n.kernel_display_17 import donor_gates, gates
        bad = copy.deepcopy(self.spec)
        bad['checks']['kext_sha256']['com.apple.driver.AppleMobileDispH9P'] = '0' * 64
        with self.assertRaisesRegex(PortError, 'AppleMobileDispH9P is not the code'):
            gates(self.kc, bad)
        bad = copy.deepcopy(self.spec)
        bad['checks']['vtable_slots'][0]['target'] = '0xfffffff005a4a070'
        with self.assertRaisesRegex(PortError, 'AppleARMIICDevice \\+0x560'):
            gates(self.kc, bad)
        bad = copy.deepcopy(self.spec)
        del bad['checks']['chestnut_iic_sites']['0xfffffff006121b24']     # a write site the profile forgot
        with self.assertRaisesRegex(PortError, 'IIC vt\\+0x560'):
            donor_gates(self.donor, bad)
        bad = copy.deepcopy(self.spec)
        bad['checks']['chestnut_iic_sites']['0xfffffff006121b24']['w1'] = 1
        with self.assertRaisesRegex(PortError, 'passes w1=2'):
            donor_gates(self.donor, bad)
        bad = copy.deepcopy(self.spec)
        bad['checks']['chestnut_high_vtable_loads'] = {'0x540': 1, '0x548': 1, '0x560': 2}
        with self.assertRaisesRegex(PortError, 'vtable loads at \\+0x400'):
            donor_gates(self.donor, bad)
        bad = copy.deepcopy(self.spec)
        bad['checks']['chestnut_setldo']['vtable_word'] = '0xfffffff006ea1d88'
        with self.assertRaisesRegex(PortError, 'expected only the vtable word'):
            donor_gates(self.donor, bad)

    def test_the_transplanted_setldo_is_named_only_by_its_moved_vtable_word(self):
        from plusra1n.kernel_display_17 import check_setldo_reach
        t = self.record['checks']['chestnut_transplanted']
        self.assertEqual(t['setldo_vtable_word'], '0xfffffff006db5e40')       # slot __DATA_CONST 0x6db50c0 + 0xd80
        slide, dslide = 0x5e39000 - 0x6121000, 0x6db50c0 - 0x6ea1000
        self.assertEqual(check_setldo_reach(self.out_kc, CH, self.spec, slide, dslide), 1)
        with self.assertRaisesRegex(PortError, 'expected only the vtable word'):
            check_setldo_reach(self.out_kc, CH, self.spec, slide, dslide + 8)

    def test_the_d1_output_is_refused_as_an_input(self):
        from plusra1n.kernel_display_17 import gates
        with self.assertRaisesRegex(PortError, 'AppleAOPVoiceTrigger is not in the kernel'):
            gates(self.out_kc, self.spec)

    def test_profile_matches_its_derivation(self):
        sys.path.insert(0, str(ROOT / 'tools'))
        import derive_rehost_bindings
        fresh = copy.deepcopy(self.spec)
        seeds = {int(a, 16): int(b, 16) for a, b in self.spec['seeds']['mapped'].items()}
        self.assertEqual(derive_rehost_bindings.derive(self.donor, self.kc, seeds, fresh), {'DP1': [], 'DP2': []})
        self.assertEqual(fresh, self.spec)

    def test_d1_builds_and_passes_every_check(self):
        self.assertEqual(hashlib.sha256(self.out).hexdigest(), D1_SHA)
        self.assertEqual(len(self.out), len(self.data))
        self.assertEqual(self.left, [])
        r = self.record
        self.assertEqual(r['variant'], 'd1')
        self.assertEqual([h.split()[0] for h in r['holds']], ['D0', 'PINOT', 'TOUCH', 'ADBE'])
        stages = r['receipt']['stages']
        self.assertEqual([(s['id'], s['private_bindings']) for s in stages], [('DP1', 8), ('DP2', 5)])
        c = r['checks']
        self.assertEqual(c['kalloc_walk_kexts'], 214)
        self.assertEqual(c['unique_classes'], 4)
        self.assertEqual(c['chestnut_transplanted']['iic_sites'], 3)
        self.assertEqual(c['chestnut_transplanted']['text_exec'], '0xfffffff005e39000')
        self.assertEqual(c['name_match']['display-pmu,chestnut'], [[CH, 'AppleChestnutDisplayPMU']])
        self.assertEqual(c['name_match']['lcdp-hold'], [[PI, 'ApplePinotLCD']])

    def test_d1_is_the_d0_baseline_plus_only_the_slots_and_the_prelink_xml(self):
        from plusra1n.core import Project
        from plusra1n.kernel_display_17 import apply_display_17
        with tempfile.TemporaryDirectory() as t:
            d0, _ = apply_display_17(Project(ROOT, 'n66ap-21H461'), self.data, Path(t), 'd0')
        allowed = [(self.kc.offset(s['addr']), self.kc.offset(s['addr']) + s['size'])
                   for b in ('com.apple.driver.AppleAOPVoiceTrigger', 'com.apple.driver.AppleCS46L10Audio')
                   for s in self.kc.ksegments(b) if s['size'] and s['addr']]
        info = next(s for s in self.kc.segments if s['name'] == '__PRELINK_INFO')
        allowed.append((self.kc.offset(info['addr']), self.kc.offset(info['addr']) + info['size']))
        a, b = bytearray(d0), bytearray(self.out)
        for lo, hi in allowed:
            a[lo:hi] = b[lo:hi] = b''.ljust(hi - lo, b'\0')
        self.assertEqual(a, b)

    def test_the_held_personalities_are_in_the_output(self):
        x = self.out
        self.assertIn(b'<key>IONameMatch</key><string>lcdp-hold</string>', x)
        self.assertIn(b'<string>mtouch-hold</string><string>opal</string>', x)
        self.assertNotIn(b'<string>lcd,pinot</string>', x)
        self.assertEqual(self.out_kc.kexts['com.apple.driver.AppleMobileDispH9P'],
                         self.kc.kexts['com.apple.driver.AppleMobileDispH9P'])

    def test_a_list_hold_on_a_plain_string_is_refused(self):
        from plusra1n.kernel_display_17 import hold_list_item
        with self.assertRaisesRegex(PortError, 'is not an array that lists backlight exactly once'):
            hold_list_item(self.data, self.kc, 'com.apple.driver.AppleARMPlatform', 'AppleARMBacklight', 'IONameMatch',
                           'backlight', 'bklt-hold')

    def test_d1a_builds_chestnut_alone(self):
        self.assertEqual(hashlib.sha256(self.out_a).hexdigest(), D1A_SHA)
        r = self.record_a
        self.assertEqual(r['variant'], 'd1a')
        self.assertEqual([h.split()[0] for h in r['holds']], ['D0', 'TOUCH', 'ADBE'])
        self.assertEqual([(s['id'], s['enabled']) for s in r['receipt']['stages']], [('DP1', True), ('DP2', False)])
        c = r['checks']
        self.assertEqual(c['kalloc_walk_kexts'], 214)
        self.assertEqual(c['unique_classes'], 3)
        self.assertEqual(c['chestnut_transplanted']['setldo_vtable_word'], '0xfffffff006db5e40')
        self.assertEqual(c['name_match']['display-pmu,chestnut'], [[CH, 'AppleChestnutDisplayPMU']])
        self.assertNotIn(PI, self.out_a_kc.kexts)
        self.assertNotIn(b'lcdp-hold', self.out_a)
        self.assertEqual(self.out_a_kc.kexts[CS46], self.kc.kexts[CS46])

    def test_d1a_is_the_d0_baseline_plus_only_the_chestnut_slot_and_the_prelink_xml(self):
        from plusra1n.core import Project
        from plusra1n.kernel_display_17 import apply_display_17
        with tempfile.TemporaryDirectory() as t:
            d0, _ = apply_display_17(Project(ROOT, 'n66ap-21H461'), self.data, Path(t), 'd0')
        allowed = [(self.kc.offset(s['addr']), self.kc.offset(s['addr']) + s['size'])
                   for s in self.kc.ksegments(AOP) if s['size'] and s['addr']]
        info = next(s for s in self.kc.segments if s['name'] == '__PRELINK_INFO')
        allowed.append((self.kc.offset(info['addr']), self.kc.offset(info['addr']) + info['size']))
        a, b = bytearray(d0), bytearray(self.out_a)
        for lo, hi in allowed:
            a[lo:hi] = b[lo:hi] = b''.ljust(hi - lo, b'\0')
        self.assertEqual(a, b)
        # prelink: the AOPVoiceTrigger entry became Chestnut, AppleSPU carries the touch hold, nothing else changed
        changed = sorted(n for n in self.kc.kexts if n not in self.out_a_kc.kexts or self.out_a_kc.kexts[n] != self.kc.kexts[n])
        self.assertEqual(changed, sorted([AOP, 'com.apple.driver.AppleARMPlatform', 'com.apple.driver.AppleSPU']))

    def test_the_result_checks_refuse_the_input(self):
        from plusra1n.kernel_display_17 import check_result
        with self.assertRaisesRegex(PortError, 'AppleAOPVoiceTriggerController is still named'):
            check_result(self.kc, self.kc, self.spec)


@unittest.skipUnless(PHONE_DT, "the phone's decoded devicetree is not on this Mac")
class DevicetreeTests(unittest.TestCase):
    def setUp(self):
        self.spec = json.loads(PROFILE.read_text())
        self.blob = Path(PHONE_DT[0]).read_bytes()

    def test_one_chestnut_at_0x27_reached_only_by_lcd_and_touch(self):
        from plusra1n.kernel_display_17 import check_devicetree
        self.assertEqual(check_devicetree(self.blob, self.spec), {
            'node': '/device-tree/arm-io/i2c0/display-pmu', 'reg': '0x27',
            'consumers': ['/device-tree/arm-io/mipi-dsim/lcd:function-lcd_ldo',
                          '/device-tree/arm-io/spi2/multi-touch:function-power_ana']})

    def test_a_displayport_node_is_refused(self):
        # AppleM68Buttons would match it (with function-lcd_ldo) and switch that LDO off
        from plusra1n.kernel_display_17 import check_devicetree
        bad = copy.deepcopy(self.spec)
        bad['checks']['devicetree']['m68buttons_watch']['name_prefix'] = 'lcd'
        with self.assertRaisesRegex(PortError, 'AppleM68Buttons watches'):
            check_devicetree(self.blob, bad)

    def test_an_unexpected_consumer_is_refused(self):
        from plusra1n.kernel_display_17 import check_devicetree
        bad = copy.deepcopy(self.spec)
        bad['checks']['devicetree']['consumers'].popitem()
        with self.assertRaisesRegex(PortError, 'display PMU functions'):
            check_devicetree(self.blob, bad)


if __name__ == '__main__':
    unittest.main()
