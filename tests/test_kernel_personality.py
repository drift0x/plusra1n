"""NT4 personality overrides (no kernelcache needed)."""

import unittest

from plusra1n.core import PortError
from plusra1n.kernel_personality import with_overrides


ENTRY = {'CFBundleIdentifier': 'com.apple.driver.AppleMultitouchSPIN66',
         'IOKitPersonalities': {'C1,N66': {'IOClass': 'AppleMultitouchN1SPI'},
                                'C1,N66,2': {'IOClass': 'AppleMultitouchN1SPI'}}}


class PersonalityOverrideTests(unittest.TestCase):
    def test_adds_key_to_every_personality(self):
        out = with_overrides(ENTRY, {'Placement': 1})
        self.assertEqual({p['Placement'] for p in out['IOKitPersonalities'].values()}, {1})
        self.assertNotIn('Placement', ENTRY['IOKitPersonalities']['C1,N66'])   # input untouched

    def test_no_overrides_is_identity(self):
        self.assertEqual(with_overrides(ENTRY, None), ENTRY)

    def test_refuses_to_change_an_existing_key(self):
        with self.assertRaises(PortError):
            with_overrides(ENTRY, {'IOClass': 'Other'})

    def test_refuses_unsupported_values(self):
        with self.assertRaises(PortError):
            with_overrides(ENTRY, {'Placement': [1]})

    def test_nt4_profile_requests_placement(self):
        import json
        from pathlib import Path
        stages = json.loads((Path(__file__).resolve().parents[1] / 'profiles/targets/n66ap-20B82/kernel-stages.json').read_text())
        nt4 = next(s for s in stages['stages'] if s['id'] == 'NT4')
        self.assertEqual(nt4['personality_overrides'], {'Placement': 1})


class RecipeCacheTests(unittest.TestCase):
    def test_overrides_invalidate_the_cached_checkpoint(self):
        from plusra1n.kernel_chain import RECIPE_FIELDS, recipe_of
        self.assertIn('personality_overrides', RECIPE_FIELDS)
        base = {'id': 'NT4', 'engine': 'personality-swap'}
        self.assertNotEqual(recipe_of(base), recipe_of({**base, 'personality_overrides': {'Placement': 1}}))
