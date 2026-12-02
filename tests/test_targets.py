import os
import tempfile
import unittest
from pathlib import Path

from plusra1n.core import PortError, Project, load_json
from plusra1n.kernel import pinned
from plusra1n.survey import classify, driver_diff

ROOT = Path(__file__).resolve().parents[1]


class TargetSelectionTests(unittest.TestCase):
    def setUp(self):
        self.saved = os.environ.pop('PLUSRA1N_TARGET', None)

    def tearDown(self):
        os.environ.pop('PLUSRA1N_TARGET', None)
        if self.saved is not None:
            os.environ['PLUSRA1N_TARGET'] = self.saved

    def test_default_target_keeps_the_original_16_1_layout(self):
        project = Project(ROOT)
        self.assertEqual(project.target, '20B82')
        self.assertFalse(project.research)
        self.assertEqual(project.work, ROOT / 'work')
        self.assertEqual(project.profile_path('maggie-abi.json'), ROOT / 'profiles/maggie-abi.json')
        self.assertEqual(project.profile['target']['build'], '20B82')

    def test_ios17_target_is_isolated_and_research_only(self):
        project = Project(ROOT, '21A329')
        self.assertTrue(project.research)
        self.assertEqual(project.profile['target']['build'], '21A329')
        self.assertEqual(project.work, ROOT / 'work/targets/21A329')
        ipad = next(s for s in project.sources if s['role'] == 'ipad_target')
        self.assertEqual((ipad['product'], ipad['build']), ('iPad7,5', '21A329'))

    def test_environment_selects_target(self):
        os.environ['PLUSRA1N_TARGET'] = '21A329'
        self.assertEqual(Project(ROOT).target, '21A329')

    def test_build_specific_profiles_never_fall_back_to_16_1(self):
        project = Project(ROOT, '21A329')
        with self.assertRaisesRegex(PortError, 'has not been ported'):
            project.profile_path('maggie-abi.json')
        self.assertEqual(project.profile_path('stock-resources.json'), ROOT / 'profiles/stock-resources.json')

    def test_unknown_and_unsafe_targets_are_rejected(self):
        for name in ('missing', '../profiles'):
            with self.assertRaises(PortError):
                Project(ROOT, name)

    def test_unported_stages_are_marked(self):
        from plusra1n.core import load_json
        stages = load_json(Project(ROOT, '21A329').profile_path('kernel-stages.json'))['stages']
        self.assertTrue(stages and all(s['ported'] is False and s['output_raw_sha256'] is None for s in stages))


class IPhone6sPlusTargetTests(unittest.TestCase):
    def test_both_a9_variants_pair_with_the_matching_ipad5_board(self):
        for target, board, cpid, ipad in [('n66ap-20B82', 'n66ap', '0x8000', 'j71sap'),
                                          ('n66map-20B82', 'n66map', '0x8003', 'j71tap')]:
            project = Project(ROOT, target)
            self.assertTrue(project.research)
            self.assertEqual(project.profile['device'], {**project.profile['device'], 'product': 'iPhone8,2', 'model': board, 'cpid': cpid})
            self.assertEqual(project.profile['target']['resource_model'], ipad)
            roles = {s['role']: s for s in project.sources}
            self.assertEqual(roles['ipad_target']['sha1'], '29fdeb88ac7affd5b0d7883c7810f422938a4e21')
            self.assertEqual((roles['iphone7_bootstrap']['product'], roles['iphone7_bootstrap']['build']), ('iPhone8,2', '19H422'))

    def test_iphone7_hardware_lists_do_not_leak_into_the_6s_plus(self):
        # Each 6s Plus board has its own N66 list; nothing from the iPhone 7 D10 list.
        for target, camera in [('n66ap-20B82', 'CMCapture.framework/N66/'), ('n66map-20B82', 'CMCapture.framework/N66m/')]:
            path = Project(ROOT, target).profile_path('stock-resources.json')
            self.assertEqual(path, ROOT / 'profiles/targets' / target / 'stock-resources.json')
            paths = [row['path'] for row in load_json(path)['files']]
            self.assertFalse([p for p in paths if 'D10' in p or 'kristoff' in p or '4355' in p])
            self.assertIn('usr/share/firmware/multitouch/N66.mtprops', paths)
            self.assertTrue(any(camera in p for p in paths))
        self.assertEqual(Project(ROOT, '21A329').profile_path('stock-resources.json'), ROOT / 'profiles/stock-resources.json')

    def test_bootstrap_ticket_is_per_chip(self):
        # Both A9 boards use SSHRD_Script's generic per-CPID blob, pinned like 0x8010.
        import json
        from plusra1n.assets import ASSETS, bootstrap_ticket
        lock = json.loads((ROOT / 'profiles/dependencies.lock.json').read_text())['files']
        for target, cpid in (('n66ap-20B82', '0x8000'), ('n66map-20B82', '0x8003')):
            self.assertEqual(Project(ROOT, target).profile['device']['cpid'], cpid)
            self.assertEqual(ASSETS[cpid + '.shsh'], lock['resources/sshrd/' + cpid + '.shsh']['sha256'])
        # An unknown chip still fails before any download.
        project = Project(ROOT, 'n66ap-20B82')
        project.profile = {**project.profile, 'device': {**project.profile['device'], 'cpid': '0x9999'}}
        with self.assertRaisesRegex(PortError, 'CPID 0x9999'):
            bootstrap_ticket(project)

    def test_device_label_and_confirmations_follow_the_target(self):
        from plusra1n.confirm import checks
        project = Project(ROOT, 'n66map-20B82')
        self.assertIn('iPhone8,2 / N66MAP', project.device_label)
        self.assertEqual(checks(project)[0][2], 'iPhone8,2')
        self.assertEqual(checks(Project(ROOT))[0][2], 'iPhone9,1')


class ResearchHashTests(unittest.TestCase):
    def project(self, temp, target):
        project = Project(ROOT, target)
        project.work = Path(temp)
        return project

    def test_pinned_hash_is_still_enforced(self):
        with tempfile.TemporaryDirectory() as temp:
            project = self.project(temp, '21A329')
            with self.assertRaisesRegex(PortError, 'mismatch'):
                pinned(project, 'a' * 64, 'b' * 64, 'k', 'mismatch')

    def test_unpinned_hash_is_recorded_only_for_research(self):
        with tempfile.TemporaryDirectory() as temp:
            research = self.project(temp, '21A329')
            self.assertFalse(pinned(research, None, 'c' * 64, 'kernel/x', 'unused'))
            self.assertTrue((Path(temp) / 'research-observed.json').is_file())
            stock = self.project(temp, '20B82')
            with self.assertRaises(PortError):
                pinned(stock, None, 'c' * 64, 'kernel/x', 'unused')


class SurveyTests(unittest.TestCase):
    def kernels(self, target, donor):
        return {'ipad_target': {'kexts': dict.fromkeys(target, {})},
                'iphone8_donor': {'kexts': dict.fromkeys(donor, {})}}

    def test_verdicts(self):
        amp, slot = 'com.apple.driver.AppleCS35L26Amp', 'com.apple.driver.AppleOrion'
        cases = [(([slot], [amp]), 'PORTABLE'), (([slot, amp], [amp]), 'NATIVE'),
                 (([slot], []), 'BLOCKED'), (([], [amp]), 'NEW SLOT')]
        for (target, donor), verdict in cases:
            row = classify('AU3', 'iphone8_donor', amp, slot, self.kernels(target, donor))
            self.assertTrue(row['verdict'].startswith(verdict), row)


class DriverDiffTests(unittest.TestCase):
    def test_phone_only_drivers_are_candidates_and_ipad_only_are_slots(self):
        phone = {'kexts': {'com.apple.driver.AppleTouchIDSensor': {}, 'com.apple.iokit.IOSurface': {}}}
        ipad = {'kexts': {'com.apple.iokit.IOSurface': {}, 'com.apple.driver.AppleUSBCardReader': {}}}
        diff = driver_diff(phone, ipad)
        self.assertEqual([r['kext'] for r in diff['phone_only']], ['com.apple.driver.AppleTouchIDSensor'])
        self.assertEqual(diff['phone_only'][0]['kind'], 'driver')
        self.assertEqual([r['kext'] for r in diff['ipad_only']], ['com.apple.driver.AppleUSBCardReader'])
        self.assertEqual(diff['shared'], 1)


if __name__ == '__main__':
    unittest.main()


class BootstrapDonorPathTests(unittest.TestCase):
    """The SSHRD-patched donor must never share a folder with a pristine NT1-style input."""

    def test_iphone7_keeps_its_historical_path(self):
        from plusra1n.kernel import bootstrap_donor_folder
        project = Project(ROOT)
        self.assertEqual(bootstrap_donor_folder(project), project.work / 'kernel-inputs/iphone7_bootstrap')

    def test_pristine_targets_get_a_separate_donor_folder(self):
        from plusra1n.kernel import bootstrap_donor_folder
        for target in ('n66ap-20B82', 'n66map-20B82'):
            project = Project(ROOT, target)
            self.assertEqual(bootstrap_donor_folder(project), project.work / 'kernel-inputs/iphone7_bootstrap-sshrd')

    def test_a_pristine_receipt_in_the_donor_folder_is_refused_clearly(self):
        from unittest.mock import patch
        from plusra1n.core import save_json
        from plusra1n.kernel import bootstrap_donor_folder, prepare_bootstrap_donor
        with tempfile.TemporaryDirectory() as temp:
            project = Project(ROOT, 'n66ap-20B82')
            project.work = Path(temp)
            folder = bootstrap_donor_folder(project)
            folder.mkdir(parents=True)
            save_json(folder / 'receipt.json', {'role': 'iphone7_bootstrap', 'mode': 'pristine'})
            source = Path(temp) / 'kc.im4p'
            source.write_bytes(b'kc')
            with patch('plusra1n.kernel.resource', return_value=source):
                with self.assertRaisesRegex(PortError, 'does not hold an SSHRD-patched donor'):
                    prepare_bootstrap_donor(project)


class TsmcDerivationTests(unittest.TestCase):
    """TSMC (N66mAP) profiles are generated from their Samsung twins by tools/derive_tsmc_target.py."""

    def load(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('derive_tsmc_target', ROOT / 'tools/derive_tsmc_target.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_mapping_reproduces_the_reviewed_16_1_tsmc_profile(self):
        derived = self.load().derive('n66ap-20B82', 'n66map-20B82')
        for name, text in derived.items():
            self.assertEqual(text, (ROOT / 'profiles/targets/n66map-20B82' / name).read_text(), name)

    def test_16_7_16_tsmc_profile_is_in_sync_with_the_samsung_one(self):
        # Fails when n66ap-20H392 changes without regenerating n66map-20H392.
        folder = ROOT / 'profiles/targets/n66map-20H392'
        derived = self.load().derive('n66ap-20H392', 'n66map-20H392')
        self.assertEqual(sorted(derived), sorted(p.name for p in folder.glob('*.json')))
        for name, text in derived.items():
            self.assertEqual(text, (folder / name).read_text(),
                             f'{name}: rerun tools/derive_tsmc_target.py n66ap-20H392 n66map-20H392')

    def test_nokpp_tsmc_kernel_target_is_in_sync_with_the_samsung_one(self):
        folder = ROOT / 'profiles/targets/n66map-20H392nk'
        derived = self.load().derive('n66ap-20H392nk', 'n66map-20H392nk')
        for name, text in derived.items():
            self.assertEqual(text, (folder / name).read_text(), name)

    def test_ios17_tsmc_kernel_target_is_in_sync_with_the_samsung_one(self):
        folder = ROOT / 'profiles/targets/n66map-21H461'
        derived = self.load().derive('n66ap-21H461', 'n66map-21H461')
        self.assertEqual(sorted(derived), sorted(p.name for p in folder.glob('*.json')))
        for name, text in derived.items():
            self.assertEqual(text, (folder / name).read_text(),
                             f'{name}: rerun tools/derive_tsmc_target.py n66ap-21H461 n66map-21H461')
        # The iPad 6 (A10) has no Samsung/TSMC split: the kernel source stays J71b on both boards.
        self.assertEqual(Project(ROOT, 'n66map-21H461').profile['target']['resource_model'], 'j71bap')

    def test_16_7_16_tsmc_target_pairs_with_the_j71t_board(self):
        project = Project(ROOT, 'n66map-20H392')
        self.assertEqual((project.profile['device']['model'], project.profile['device']['cpid']), ('n66map', '0x8003'))
        self.assertEqual(project.profile['target']['resource_model'], 'j71tap')
        self.assertEqual(project.profile['target']['build'], '20H392')
        paths = [row['path'] for row in load_json(project.profile_path('stock-resources.json'))['files']]
        self.assertIn('System/Library/ThermalMonitor/N66mAP-Info.plist', paths)
        self.assertFalse([p for p in paths if 'N66AP-Info' in p or 'jetsamproperties.N66.plist' in p])
