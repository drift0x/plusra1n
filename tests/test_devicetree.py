"""Add-only devicetree patches (n66 DT1: tristar function-power_supply_change)."""

import json
import struct
import unittest
from pathlib import Path

from plusra1n.core import PortError
from plusra1n.devicetree import add_property, apply_patches, find, parse, rename_node

ROOT = Path(__file__).resolve().parents[1]


def prop(name, value):
    return name.encode().ljust(32, b'\0') + struct.pack('<I', len(value)) + value + b'\0' * (-len(value) % 4)


def node(props, children=()):
    return struct.pack('<II', len(props), len(children)) + b''.join(prop(k, v) for k, v in props) + b''.join(children)


PHONE_DT = Path.home() / 'plusra1n/work/targets/n66ap-20H392/extracted/iphone7_bootstrap/Firmware/all_flash/DeviceTree.n66ap.im4p'


def sample_tree():
    tristar = node([('name', b'tristar\0'), ('compatible', b'tristar,cbtl1610\0')])
    i2c1 = node([('name', b'i2c1\0')], [tristar])
    armio = node([('name', b'arm-io\0')], [i2c1])
    charger = node([('name', b'charger\0'), ('AAPL,phandle', struct.pack('<I', 0x96))])
    return node([('name', b'device-tree\0')], [armio, charger])


class DevicetreeTests(unittest.TestCase):
    def test_parse_paths(self):
        paths = [n['path'] for n in parse(sample_tree())]
        self.assertEqual(paths, ['/device-tree', '/device-tree/arm-io', '/device-tree/arm-io/i2c1',
                                 '/device-tree/arm-io/i2c1/tristar', '/device-tree/charger'])

    def test_profile_patch_adds_exactly_one_function_property(self):
        spec = json.loads((ROOT / 'profiles/targets/n66ap-20B82/devicetree-patches.json').read_text())
        before = sample_tree()
        after = apply_patches(before, spec['patches'])
        self.assertEqual(len(after), len(before) + 48)
        value = find(parse(after), '/device-tree/arm-io/i2c1/tristar')['props']['function-power_supply_change']
        self.assertEqual(value.hex(), '9600000049756d7000000000')     # phone charger phandle, 'Iump', 0
        for old, new in zip(parse(before), parse(after)):
            if old['path'] != '/device-tree/arm-io/i2c1/tristar':
                self.assertEqual(old['props'], new['props'])

    def test_rename_node_changes_only_that_name_and_the_paths_below(self):
        xart = node([('name', b'xART\0')])
        nub = node([('name', b'iop-sep-nub\0'), ('compatible', b'iop-nub,sep\0')], [xart])
        sep = node([('name', b'sep\0'), ('compatible', b'iop,s8000\0')], [nub])
        before = node([('name', b'device-tree\0')], [node([('name', b'arm-io\0')], [sep])])
        after = rename_node(before, '/device-tree/arm-io/sep', 'sep', 'nsp')
        self.assertEqual(len(after), len(before))
        self.assertEqual(sum(a != b for a, b in zip(before, after)), 2)
        self.assertEqual([n['path'] for n in parse(after)],
                         ['/device-tree', '/device-tree/arm-io', '/device-tree/arm-io/nsp',
                          '/device-tree/arm-io/nsp/iop-sep-nub', '/device-tree/arm-io/nsp/iop-sep-nub/xART'])
        self.assertEqual(find(parse(after), '/device-tree/arm-io/nsp')['props']['compatible'], b'iop,s8000\0')
        with self.assertRaisesRegex(PortError, 'keep the length'):
            rename_node(before, '/device-tree/arm-io/sep', 'sep', 'nosep')
        with self.assertRaisesRegex(PortError, 'not named'):
            rename_node(before, '/device-tree/arm-io/sep', 'sxp', 'nsp')

    def test_existing_property_or_missing_node_is_refused(self):
        tree = add_property(sample_tree(), '/device-tree/charger', 'x-test', b'\1')
        with self.assertRaisesRegex(PortError, 'already has'):
            add_property(tree, '/device-tree/charger', 'x-test', b'\2')
        with self.assertRaisesRegex(PortError, 'not found'):
            add_property(tree, '/device-tree/nope', 'x-test', b'\2')


class AppendCompatibleTests(unittest.TestCase):
    """iOS 17 kernel test (DT17-*): extend a node's compatible list so an extra driver can match it."""

    def test_appends_after_the_original_entries_and_changes_nothing_else(self):
        from plusra1n.devicetree import append_compatible
        before = sample_tree()
        after = append_compatible(before, '/device-tree/arm-io/i2c1/tristar', 'tristar,test')
        node = find(parse(after), '/device-tree/arm-io/i2c1/tristar')
        self.assertEqual(node['props']['compatible'], b'tristar,cbtl1610\0tristar,test\0')   # original stays first
        for old, new in zip(parse(before), parse(after)):
            if old['path'] != '/device-tree/arm-io/i2c1/tristar':
                self.assertEqual(old['props'], new['props'])
        with self.assertRaisesRegex(PortError, 'already compatible'):
            append_compatible(after, '/device-tree/arm-io/i2c1/tristar', 'tristar,test')
        with self.assertRaisesRegex(PortError, 'no compatible'):
            append_compatible(before, '/device-tree/charger', 'x')

    def test_ios17_aliases_are_never_in_a_16x_profile(self):
        # Two PMGR drivers would match one node on 16.x; the aliases belong to the iOS 17 kernel test only.
        for target in ('n66ap-20B82', 'n66map-20B82', 'n66ap-20H392', 'n66map-20H392'):
            path = ROOT / 'profiles/targets' / target / 'devicetree-patches.json'
            if path.is_file():
                kinds = {p['kind'] for p in json.loads(path.read_text())['patches']}
                self.assertNotIn('append-compatible', kinds, target)
        spec = json.loads((ROOT / 'profiles/targets/n66ap-21H461/devicetree-patches.json').read_text())
        self.assertEqual([p['entry'] for p in spec['patches'] if p['kind'] == 'append-compatible'],
                         ['arm-io,t8010', 'pmgr1,bring-up'])
        # The SEP-less boot hides /arm-io/sep from MobileGestalt (HasSEP) with one same-length node rename.
        self.assertEqual([(p['id'], p['node'], p['old'], p['new']) for p in spec['patches'] if p['kind'] == 'rename-node'],
                         [('NOSEP-1_hide_sep_from_mobilegestalt', '/device-tree/arm-io/sep', 'sep', 'nsp')])
        # NOSLEEP-1 adds /defaults sleep-disabled (tests/test_nosleep_17.py) on every boot; NOEFF-1 adds /defaults
        # no-effaceable-storage on the S2 keybag stage only (tests/test_sep_storage17.py). No other add-property entry.
        self.assertEqual([(p['id'], p.get('sep_stages')) for p in spec['patches'] if p['kind'] == 'add-property'],
                         [('NOSLEEP-1_defaults_sleep_disabled', None),
                          ('NOEFF-1_defaults_no_effaceable_storage', ['keybag'])])
        # Every other iOS 17 entry is a PMU P1 hold: a same-length rename that only goes with an ios17-kernel --pmu kernel.
        # Touch Chestnut mitigation (a): the only replace-bytes entry, only with a powered touch kernel (requires_touch_power;
        # tests/test_touch_chestnut_17.py).
        self.assertEqual([(p['id'], p['node'], p['property'], p['old'], p['new'], p['requires_touch_power'])
                          for p in spec['patches'] if p['kind'] == 'replace-bytes'],
                         [('TOUCH-CHESTNUT-A_power_ana_options_off', '/device-tree/arm-io/spi2/multi-touch',
                           'function-power_ana', '4e000000454c706402030000', '4e000000454c706402000000', True)])
        self.assertEqual([p['id'] for p in spec['patches'] if p.get('requires_touch_power')],
                         ['TOUCH-CHESTNUT-A_power_ana_options_off'])
        holds = [p for p in spec['patches']
                 if p['kind'] not in ('append-compatible', 'rename-node', 'add-property', 'replace-bytes')]
        self.assertTrue(holds and all(p['kind'] == 'replace-string-entry' and p['requires_pmu'] for p in holds))
        for target in ('n66ap-20B82', 'n66map-20B82', 'n66ap-20H392', 'n66map-20H392'):
            path = ROOT / 'profiles/targets' / target / 'devicetree-patches.json'
            if path.is_file():         # iOS 17 only: no 16.x profile carries the patch
                self.assertFalse([p for p in json.loads(path.read_text())['patches']
                                  if p['kind'] == 'replace-bytes' or 'requires_touch_power' in p], target)

    @unittest.skipUnless(PHONE_DT.is_file(), "phone's 15.8.8 DeviceTree not extracted on this Mac")
    def test_ios17_aliases_apply_to_the_real_phone_devicetree(self):
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            raw = Path(temp) / 'dt'
            subprocess.run([str(ROOT / 'Darwin/img4tool'), '-e', '-o', raw, PHONE_DT], check=True, capture_output=True)
            spec = json.loads((ROOT / 'profiles/targets/n66ap-21H461/devicetree-patches.json').read_text())
            tree = parse(apply_patches(raw.read_bytes(), spec['patches']))
            self.assertEqual(find(tree, '/device-tree/arm-io')['props']['compatible'], b'arm-io,s8000\0arm-io,t8010\0')
            self.assertEqual(find(tree, '/device-tree/arm-io/pmgr')['props']['compatible'],
                             b'pmgr1,s8000\0pmgr1,bring-up\0')
