"""iOS 17 storage boot: NOSLEEP-1, /defaults sleep-disabled (boots 51-53 idle-slept ~7-8 min in and never woke)."""
import json
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

from plusra1n.core import PortError
from plusra1n.devicetree import apply_patches, find, parse
from plusra1n.kernel_rehost import check_devicetree

ROOT = Path(__file__).resolve().parents[1]
SPEC = json.loads((ROOT / 'profiles/targets/n66ap-21H461/devicetree-patches.json').read_text())
PATCH = next(p for p in SPEC['patches'] if p['id'] == 'NOSLEEP-1_defaults_sleep_disabled')
IMG4 = Path.home() / 'Plusra1n/Darwin/img4'
STORAGE_DT = Path.home() / 'Plusra1n/output/targets/n66ap-20B82/ios17-storage/devicetree.img4'


def prop(name: str, value: bytes) -> bytes:
    return name.encode().ljust(32, b'\0') + struct.pack('<I', len(value)) + value + b'\0' * (-len(value) % 4)


def node(props: list, children: list = ()) -> bytes:
    return struct.pack('<II', len(props), len(children)) + b''.join(props) + b''.join(children)


def tree(defaults_props=()) -> bytes:
    defaults = node([prop('name', b'defaults\0'), *defaults_props])
    chosen = node([prop('name', b'chosen\0')])
    return node([prop('name', b'device-tree\0'), prop('compatible', b'N66AP\0')], [chosen, defaults])


class ProfileTests(unittest.TestCase):
    def test_entry(self):
        self.assertEqual(PATCH['kind'], 'add-property')
        self.assertEqual(PATCH['node'], '/device-tree/defaults')
        self.assertEqual(PATCH['property'], 'sleep-disabled')
        self.assertEqual(bytes.fromhex(PATCH['value']), struct.pack('<I', 1))   # PE_get_default copies at most 4 bytes
        self.assertTrue(PATCH['enabled'])
        self.assertFalse(PATCH.get('requires_pmu', False))                    # always applied, PMU kernel or not
        self.assertIn('0xfffffff0078654e4', PATCH['why'])

    def test_both_boards_and_rehost_guard(self):
        other = json.loads((ROOT / 'profiles/targets/n66map-21H461/devicetree-patches.json').read_text())
        self.assertEqual(SPEC, other)
        check_devicetree(SPEC)       # must not trip the re-host twin/bring-up guard

    def test_storage_boot_requires_it_and_rebuilds_a_stale_swap(self):
        boot = (ROOT / 'src/plusra1n/boot17.py').read_text()
        self.assertIn("NOSLEEP_PATCH = 'NOSLEEP-1_defaults_sleep_disabled'", boot)
        self.assertIn("require(NOSLEEP_PATCH in source.get('devicetree_patches', [])", boot)
        self.assertIn("get('devicetree_patches', []) == wanted_dt", boot)
        boot_fn = boot[boot.index('def boot_storage17'):]
        self.assertIn("require(NOSLEEP_PATCH in record.get('devicetree_patches', [])", boot_fn)   # old bundles refused


class ApplyTests(unittest.TestCase):
    def test_adds_exactly_one_property(self):
        before = tree()
        after = apply_patches(before, [PATCH])
        self.assertEqual(len(after), len(before) + 32 + 4 + 4)
        nodes = parse(after)
        self.assertEqual(find(nodes, '/device-tree/defaults')['props']['sleep-disabled'], b'\x01\0\0\0')
        self.assertEqual([n['path'] for n in nodes], [n['path'] for n in parse(before)])

    def test_refuses_existing_property(self):
        with self.assertRaises(PortError):
            apply_patches(tree([prop('sleep-disabled', b'\0\0\0\0')]), [PATCH])

    def test_refuses_missing_node(self):
        bare = node([prop('name', b'device-tree\0')], [node([prop('name', b'chosen\0')])])
        with self.assertRaises(PortError):
            apply_patches(bare, [PATCH])

    def test_unknown_kind_still_refused(self):
        with self.assertRaises(ValueError):
            apply_patches(tree(), [dict(PATCH, kind='set-property')])


@unittest.skipUnless(IMG4.is_file() and STORAGE_DT.is_file(), 'storage bundle devicetree or img4 tool not present')
class RealDevicetreeTests(unittest.TestCase):
    def test_phone_defaults_node_takes_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'dt.raw'
            subprocess.run([str(IMG4), '-i', str(STORAGE_DT), '-o', str(raw)], check=True, capture_output=True)
            blob = raw.read_bytes()
            defaults = find(parse(blob), '/device-tree/defaults')
            if 'sleep-disabled' in defaults['props']:
                self.assertEqual(defaults['props']['sleep-disabled'], b'\x01\0\0\0')   # bundle already built with it
                return
            patched = apply_patches(blob, [PATCH])
            self.assertEqual(find(parse(patched), '/device-tree/defaults')['props']['sleep-disabled'], b'\x01\0\0\0')


if __name__ == '__main__':
    unittest.main()
