import json
import unittest
from pathlib import Path

from plusra1n import kernel_d2255, kernel_d2333
from plusra1n.core import Project, load_json

ROOT = Path(__file__).resolve().parents[1]


class NT1Tests(unittest.TestCase):
    def test_bindings_profile_matches_config(self):
        profile = json.loads((ROOT / 'profiles/targets/n66ap-20B82/d2255-bindings.json').read_text())
        self.assertEqual(len(profile['bindings']), kernel_d2255.CONFIG['private_bindings'])
        self.assertEqual(len(profile['private_virtual_targets']), 47)
        for vtable in kernel_d2255.CONFIG['private_vtables']:
            self.assertIn(hex(vtable), profile['bindings'])
        self.assertEqual(sum(kernel_d2255.CONFIG['adrp_profile'].values()), 717)

    def test_ds2_keeps_its_original_constants(self):
        c = kernel_d2333.CONFIG
        self.assertEqual((c['removed_relocations'], c['added_relocations'], c['slide_offsets'], c['kext_count']),
                         (943, 906, 379970, 230))
        self.assertEqual(c['adrp_profile'], {'aligned-page': 9, 'destructive-ADD': 510, 'destructive-LDR': 193, 'page-value-veneer': 9})

    def test_n66_uses_its_own_pristine_donor(self):
        for target in ('n66ap-20B82', 'n66map-20B82'):
            ref = load_json(Project(ROOT, target).profile_path('kernel-reference.json'))
            self.assertEqual(ref['input_recipes']['iphone7_bootstrap']['mode'], 'pristine')
        self.assertNotEqual(load_json(Project(ROOT).profile_path('kernel-reference.json'))
                            .get('input_recipes', {}).get('iphone7_bootstrap', {}).get('mode'), 'pristine')

    def test_recipe_order_keeps_held_stage_last(self):
        stages = json.loads((ROOT / 'profiles/targets/n66ap-20B82/kernel-stages.json').read_text())['stages']
        ids = [s['id'] for s in stages]
        self.assertEqual(ids[:7], ['NB1', 'NB2', 'NB3', 'NB4', 'NB5', 'NB6', 'NT1'])
        slot = {s['id']: s for s in stages if s.get('engine') == 'slot-transplant'}
        from plusra1n.kernel_chain import SLOT_TRANSPLANTS
        self.assertTrue(set(slot) <= SLOT_TRANSPLANTS)
        self.assertEqual(slot['NT2']['markers'], ['N1', 'N2'])
        self.assertEqual(slot['NT3']['markers'], ['N2', 'N3'])
        self.assertEqual(slot['NT5']['bindings'], 'sn2400-bindings.json')
        charger = json.loads((ROOT / 'profiles/targets/n66ap-20B82/sn2400-bindings.json').read_text())
        self.assertEqual(len(charger['bindings']), 20)
        self.assertEqual(charger['checks']['vtable'][2], 46)
        from plusra1n.kernel_chain import PERSONALITY_SWAPS
        swap = {s['id']: s for s in stages if s.get('engine') == 'personality-swap'}
        self.assertEqual(set(swap), PERSONALITY_SWAPS)
        self.assertEqual(swap['NT4']['slot'], 'com.apple.driver.AppleMultitouchSPIC1F15')
        self.assertEqual(ids[-1], 'NB7')
        self.assertFalse(stages[-1]['ported'])


if __name__ == '__main__':
    unittest.main()


class NT6Tests(unittest.TestCase):
    def test_mc1_config_default_and_n66_profile(self):
        from plusra1n import kernel_microphone
        self.assertEqual(kernel_microphone.MC1_CONFIG['decoder'], 0xfffffff005f78f10)
        plan = json.loads((ROOT / 'profiles/targets/n66ap-20B82/cs42l71-abi.json').read_text())
        cfg = kernel_microphone.config_from_profile(plan)
        self.assertEqual(len(cfg['materializations']), 6)
        self.assertEqual((len(plan['bindings']), len(plan['instruction_fields'])), (735, 1009))
        self.assertEqual(sorted(plan['classes16_not_in_target']),
                         ['AppleCSCodecLineOutMikeyBus', 'AppleCSCodecMikeyBus', 'AppleCSCodecMikeyBusAudio', 'AppleCSCodecMikeyBusV11'])
        stages = {s['id']: s for s in json.loads((ROOT / 'profiles/targets/n66ap-20B82/kernel-stages.json').read_text())['stages']}
        self.assertEqual(stages['NT6']['slot'], kernel_microphone.OLD)


class TSMCTests(unittest.TestCase):
    def test_tsmc_board_shares_the_kernel_recipe(self):
        # Both iPad 5 boards use kernelcache.release.ipad6f and both 6s Plus boards use
        # kernelcache.release.n66, so every kernel profile must be identical.
        for name in ('kernel-stages.json', 'base-sites.json', 'd2255-bindings.json', 'sn2400-bindings.json', 'cs42l71-abi.json'):
            a = (ROOT / 'profiles/targets/n66ap-20B82' / name).read_bytes()
            b = (ROOT / 'profiles/targets/n66map-20B82' / name).read_bytes()
            self.assertEqual(a, b, name)
