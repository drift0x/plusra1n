"""Add-only devicetree patches (n66 DT1: tristar function-power_supply_change)."""

import json
import struct
import unittest
from pathlib import Path

from plusra1n.core import PortError
from plusra1n.devicetree import add_property, apply_patches, find, parse

ROOT = Path(__file__).resolve().parents[1]


def prop(name, value):
    return name.encode().ljust(32, b'\0') + struct.pack('<I', len(value)) + value + b'\0' * (-len(value) % 4)


def node(props, children=()):
    return struct.pack('<II', len(props), len(children)) + b''.join(prop(k, v) for k, v in props) + b''.join(children)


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

    def test_existing_property_or_missing_node_is_refused(self):
        tree = add_property(sample_tree(), '/device-tree/charger', 'x-test', b'\1')
        with self.assertRaisesRegex(PortError, 'already has'):
            add_property(tree, '/device-tree/charger', 'x-test', b'\2')
        with self.assertRaisesRegex(PortError, 'not found'):
            add_property(tree, '/device-tree/nope', 'x-test', b'\2')
