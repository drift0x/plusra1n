"""n66 NB4 keeps the CHRG lookup; research kernel checkpoints are keyed on recipe as well as input."""

import json
import unittest
from pathlib import Path

from plusra1n.core import PortError
from plusra1n import kernel_base
from plusra1n.kernel_chain import recipe_of

ROOT = Path(__file__).resolve().parents[1]


class ChrgOptionTests(unittest.TestCase):
    def test_n66_nb4_keeps_the_chrg_lookup_and_iphone7_does_not(self):
        for target in ('n66ap-20B82', 'n66map-20B82'):
            stages = json.loads((ROOT / f'profiles/targets/{target}/kernel-stages.json').read_text())['stages']
            nb4 = next(s for s in stages if s['id'] == 'NB4')
            self.assertEqual(nb4['base'], 'G')
            self.assertEqual(nb4['options'], {'keep_chrg_lookup': True}, target)

    def test_options_are_validated(self):
        with self.assertRaisesRegex(PortError, 'Unknown stage G options'):
            kernel_base.dock_and_color(type('E', (), {'k': None})(), {'bogus': True})
        with self.assertRaisesRegex(PortError, 'Unknown stage D options'):
            kernel_base.watchdog_usb(type('E', (), {'k': None})(), {'keep_chrg_lookup': True})
        with self.assertRaisesRegex(PortError, 'takes no options'):
            kernel_base._apply('E', b'', None, None, {'keep_chrg_lookup': True})

    def test_watchdog_pmu_experiment_is_not_enabled_by_default(self):
        for target in ('n66ap-20B82', 'n66map-20B82'):
            stages = json.loads((ROOT / f'profiles/targets/{target}/kernel-stages.json').read_text())['stages']
            nb1 = next(s for s in stages if s['id'] == 'NB1')
            self.assertEqual(nb1['base'], 'D')
            self.assertNotIn('options', nb1, target)


class RecipeKeyTests(unittest.TestCase):
    def test_option_change_changes_the_recipe_but_documentation_does_not(self):
        stage = {'id': 'NB4', 'name': 'NB4_x', 'role': 'base', 'base': 'G', 'ported': True,
                 'purpose': 'old text', 'input_raw_sha256': None, 'output_raw_sha256': None}
        receipt = {**stage, 'edits': [], 'observed_output_raw_sha256': 'x'}
        self.assertEqual(recipe_of(receipt), recipe_of(stage))
        self.assertEqual(recipe_of({**stage, 'purpose': 'new text'}), recipe_of(stage))
        self.assertNotEqual(recipe_of({**stage, 'options': {'keep_chrg_lookup': True}}), recipe_of(receipt))


if __name__ == '__main__':
    unittest.main()
