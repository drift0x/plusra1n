"""NT7 (CS35L19 amp/Taptic): profile consistency and engine invariants (the full build runs on real kernels)."""

import json
import unittest
from pathlib import Path

from plusra1n.core import PortError
from plusra1n import kernel_amp

ROOT = Path(__file__).resolve().parents[1]


class NT7Tests(unittest.TestCase):
    def setUp(self):
        self.plan = json.loads((ROOT / 'profiles/targets/n66ap-20B82/cs35l19-abi.json').read_text())

    def test_profiles_are_shared_by_both_boards(self):
        for name in ('cs35l19-abi.json', 'kernel-stages.json'):
            self.assertEqual((ROOT / 'profiles/targets/n66ap-20B82' / name).read_bytes(),
                             (ROOT / 'profiles/targets/n66map-20B82' / name).read_bytes(), name)

    def test_every_private_target_is_bound_or_cloned_exactly_once(self):
        bound, cloned = set(self.plan['bindings']), set(self.plan['clones'])
        self.assertFalse(bound & cloned)
        self.assertEqual(len(bound) + len(cloned), self.plan['counts']['private_targets'])
        self.assertEqual(set(self.plan['binding_rules']), bound)

    def test_patches_follow_the_family_rules(self):
        for p in self.plan['patches']:
            old, new = p['old_offset'], p['new_offset']
            if p['kind'] in ('field', 'field-pair'):
                self.assertTrue(old >= 352 and new == old + 8 or 184 <= old < 352 and new == old - 8, p)
            elif p['kind'] == 'virtual':
                s = old // 8
                self.assertEqual(new // 8, s + 3 if 180 <= s <= 330 else s + 1, p)
                self.assertFalse(331 <= s <= 332)
            else:
                self.assertEqual((old, new), (632, 640), p)
        self.assertEqual(sum(1 for p in self.plan['patches'] if p['kind'] in ('class-size', 'kalloc-size')), 3)

    def test_removed_slots_are_refused(self):
        self.assertEqual(kernel_amp.slot_map(179), 179)
        self.assertEqual(kernel_amp.slot_map(180), 183)
        self.assertEqual(kernel_amp.slot_map(333), 334)
        for s in (331, 332):
            with self.assertRaises(PortError):
                kernel_amp.slot_map(s)

    def test_stage_uses_the_engine_constants(self):
        stages = json.loads((ROOT / 'profiles/targets/n66ap-20B82/kernel-stages.json').read_text())['stages']
        nt7 = next(s for s in stages if s['id'] == 'NT7')
        self.assertEqual((nt7['engine'], nt7['slot'], nt7['donor'], nt7['markers'], nt7['bindings']),
                         ('cs35l19-amp', kernel_amp.SLOT, kernel_amp.DONOR, ['N6', 'N7'], 'cs35l19-abi.json'))
        self.assertTrue(nt7['ported'])


if __name__ == '__main__':
    unittest.main()
