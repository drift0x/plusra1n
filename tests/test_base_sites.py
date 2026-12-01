import json
import re
import unittest
from pathlib import Path

from plusra1n import kernel_base
from plusra1n.core import Project

ROOT = Path(__file__).resolve().parents[1]


class BaseSiteMapTests(unittest.TestCase):
    def test_n66ap_map_covers_every_base_constant(self):
        source = (ROOT / 'src/plusra1n/kernel_base.py').read_text()
        used = {int(x, 16) for x in re.findall(r'A\((0xfffffff0[0-9a-f]{8})\)', source)}
        offsets = {int(x, 16) for x in re.findall(r'OFFSET\((0x[0-9a-f]+)\)', source)}
        unwrapped = re.findall(r'(?<!A\()(?<!ORIG\()0xfffffff0[0-9a-f]{8}', source.partition('def watchdog_usb')[2])
        keys = {int(x, 16) for x in re.findall(r'ORIG\((0xfffffff0[0-9a-f]{8})', source)}
        self.assertLessEqual(keys, used, 'ORIG keys must be derived base sites')
        self.assertEqual(unwrapped, [], 'every base-stage address must go through A()')
        sites, offs, original = kernel_base.load_sites(Project(ROOT, "n66ap-20B82"))
        self.assertEqual(original, {})
        self.assertEqual(set(sites), used)
        self.assertEqual(set(offs), offsets)

    def test_original_kernel_uses_constants_as_written(self):
        self.assertEqual(kernel_base.load_sites(Project(ROOT)), (None, None, None))
        self.assertEqual(kernel_base.A(0xfffffff006c378a8), 0xfffffff006c378a8)

    def test_n66ap_base_stages_route_only_to_base_patches(self):
        stages = json.loads((ROOT / 'profiles/targets/n66ap-20B82/kernel-stages.json').read_text())['stages']
        for stage in stages:
            if 'base' in stage:
                self.assertIn(stage['base'], {*kernel_base.FUNCTIONS, 'I'})
        held = {s['id']: s['ported'] for s in stages}
        self.assertFalse(held['NB7'], 'stage I equivalent stays held until the user decides')


if __name__ == '__main__':
    unittest.main()


class Chained20H392Tests(unittest.TestCase):
    def test_recorded_original_bytes_are_proven_and_used(self):
        import json
        source = (ROOT / 'src/plusra1n/kernel_base.py').read_text()
        keys = set()
        for address, delta in re.findall(r"ORIG\((0xfffffff0[0-9a-f]{8}), '[0-9a-f]+'(?:, (-?\d+))?\)", source):
            keys.add(f'{int(address, 16):#x}{int(delta):+d}' if delta else f'{int(address, 16):#x}')
        data = json.loads((ROOT / 'profiles/targets/n66ap-20H392/base-sites.json').read_text())
        self.assertLessEqual(set(data['original_bytes']), keys)
        self.assertEqual(set(data['original_bytes']), set(data['original_bytes_proofs']))
        self.assertTrue(all(data['original_bytes_proofs'].values()))

    def test_20b82_records_no_original_bytes(self):
        sites, offsets, original = kernel_base.load_sites(Project(ROOT, 'n66ap-20B82'))
        self.assertEqual(original, {})


class Rechained20H392ProfileTests(unittest.TestCase):
    def test_every_rechained_profile_is_complete(self):
        import json
        for name in ('d2255-bindings.json', 'sn2400-bindings.json', 'cs42l71-abi.json', 'cs35l19-abi.json'):
            new = json.loads((ROOT / 'profiles/targets/n66ap-20H392' / name).read_text())
            old = json.loads((ROOT / 'profiles/targets/n66ap-20B82' / name).read_text())
            self.assertEqual(new.get('rechain_unmapped', []), [], name)
            self.assertEqual(set(new['bindings']), set(old['bindings']), name)          # donor side unchanged
            self.assertNotIn(None, new['bindings'].values(), name)
            for a, b in old['bindings'].items():                                       # every target re-found
                self.assertEqual(new['bindings'][a], new['rechain'][b]['new'], name)

    def test_donor_side_config_unchanged(self):
        import json
        old = json.loads((ROOT / 'profiles/targets/n66ap-20B82/cs42l71-abi.json').read_text())['config']
        new = json.loads((ROOT / 'profiles/targets/n66ap-20H392/cs42l71-abi.json').read_text())['config']
        for key in ('audio_vtable', 'decoder', 'materializations', 'trace_start', 'trace_handle_start'):
            self.assertEqual(old[key], new[key], key)
        self.assertEqual(old['extra_private'][0], new['extra_private'][0])
        self.assertEqual(old['decoder_private'][0], new['decoder_private'][0])
