"""Touch Chestnut mitigation (a) (docs/ios17-logs/61-touch-stage0.md 0d, plan change 2, EXPERIMENTAL): the replace-bytes
devicetree patch kind, its pin against touch-17.json, and the gate that applies it ONLY with a touch kernel that powers
the chip (t3, t3f, t4, t4f). Mac only: synthetic devicetrees, plus the phone's decoded devicetrees when present."""
import copy
import glob
import json
import struct
import unittest
from pathlib import Path

from plusra1n import boot17
from plusra1n import kernel_touch_17 as T
from plusra1n.core import PortError
from plusra1n.devicetree import apply_patches, find, parse, replace_property_bytes, swap_patches

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / 'profiles/targets/n66ap-21H461'
SPEC = json.loads((TARGET / 'devicetree-patches.json').read_text())
TOUCH = json.loads((TARGET / T.PROFILE).read_text())
PATCH = next(p for p in SPEC['patches'] if p['id'] == T.CHESTNUT_PATCH_ID)
NODE = '/device-tree/arm-io/spi2/multi-touch'
OLD, NEW = bytes.fromhex('4e000000454c706402030000'), bytes.fromhex('4e000000454c706402000000')
PHONE_DT = sorted(glob.glob(str(Path.home() / 'Developer/plusra1n-research/ios17/phone-devicetree/devicetree.n66ap-*.dtb')))
# The swap-bundle devicetree list of a normal (or t1/t2) storage boot with the --pmu storage kernel, as it was before
# the Chestnut entry existed: unchanged ids = byte-identical devicetree.
NORMAL_IDS = ['P1-hold-baseband', 'P1-hold-mesa', 'P1-hold-isp', 'P1-hold-stockholm',
              'NOSEP-1_hide_sep_from_mobilegestalt', 'NOSLEEP-1_defaults_sleep_disabled']


def prop(name: str, value: bytes) -> bytes:
    return name.encode().ljust(32, b'\0') + struct.pack('<I', len(value)) + value + b'\0' * (-len(value) % 4)


def node(props: list, children: list = ()) -> bytes:
    return struct.pack('<II', len(props), len(children)) + b''.join(props) + b''.join(children)


def tree(power_ana=OLD, extra=()) -> bytes:
    touch = node([prop('name', b'multi-touch\0'), prop('compatible', b'multi-touch,n66,2\0'),
                  prop('function-power_ldo', bytes.fromhex('4d0000004c756d7019020000')),
                  *([prop('function-power_ana', power_ana)] if power_ana is not None else []),
                  prop('function-reset', bytes.fromhex('1e0000004f4950474b00000001000100')), *extra])
    other = node([prop('name', b'mesa\0'), prop('function-power_ana', OLD)])     # same bytes elsewhere: untouched
    spi2 = node([prop('name', b'spi2\0')], [touch])
    spi3 = node([prop('name', b'spi3\0')], [other])
    arm = node([prop('name', b'arm-io\0')], [spi2, spi3])
    return node([prop('name', b'device-tree\0')], [arm])


class Target:
    target_dir = TARGET


class KindTests(unittest.TestCase):
    def test_replaces_the_whole_value_and_nothing_else(self):
        before = tree()
        after = apply_patches(before, [PATCH])
        self.assertEqual(len(after), len(before))
        a, b = parse(before), parse(after)
        self.assertEqual([n['path'] for n in a], [n['path'] for n in b])
        for x, y in zip(a, b):
            want = dict(x['props'], **({'function-power_ana': NEW} if x['path'] == NODE else {}))
            self.assertEqual(y['props'], want, x['path'])
        self.assertEqual(find(b, '/device-tree/arm-io/spi3/mesa')['props']['function-power_ana'], OLD)
        self.assertEqual(sum(1 for i in range(len(before)) if before[i] != after[i]), 1)    # one byte: options

    def test_refuses_anything_but_the_exact_old_value(self):
        for value in (NEW, OLD[:-1] + b'\x01', b'\0' * 12):
            with self.subTest(value=value.hex()), self.assertRaisesRegex(PortError, 'refusing'):
                apply_patches(tree(value), [PATCH])
        with self.assertRaisesRegex(PortError, 'has no function-power_ana'):
            apply_patches(tree(None), [PATCH])
        with self.assertRaisesRegex(PortError, 'not found exactly once'):
            apply_patches(tree(), [dict(PATCH, node='/device-tree/arm-io/spi2/nothing')])

    def test_refuses_its_own_output(self):
        with self.assertRaisesRegex(PortError, 'refusing'):
            apply_patches(apply_patches(tree(), [PATCH]), [PATCH])

    def test_length_and_size_rules(self):
        blob = tree()
        for old, new in ((OLD, NEW + b'\0'), (OLD, OLD), (b'', b''), (b'\0' * 65, b'\1' * 65)):
            with self.subTest(old=old.hex(), new=new.hex()), self.assertRaises(PortError):
                replace_property_bytes(blob, NODE, 'function-power_ana', old, new)

    def test_the_kind_needs_the_touch_power_gate(self):
        with self.assertRaisesRegex(PortError, 'requires_touch_power'):
            apply_patches(tree(), [{k: v for k, v in PATCH.items() if k != 'requires_touch_power'}])

    def test_other_kinds_are_unchanged(self):
        with self.assertRaises(ValueError):
            apply_patches(tree(), [dict(PATCH, kind='replace-bytez')])


class PinTests(unittest.TestCase):
    def test_the_entry_is_the_pinned_mitigation(self):
        expect = T.require_chestnut_patch(PATCH, TOUCH)
        self.assertEqual((expect['old'], expect['new']), (OLD.hex(), NEW.hex()))
        self.assertEqual(PATCH['old'], TOUCH['checks']['devicetree']['functions']['function-power_ana'])
        diff = [i for i in range(12) if OLD[i] != NEW[i]]
        self.assertEqual(diff, [T.CHESTNUT_OPTIONS_BYTE])
        self.assertEqual((OLD[8], OLD[9], NEW[9]), (0x02, 0x03, 0x00))      # LDO2, options 03 -> 00
        self.assertTrue(PATCH['enabled'] and PATCH['requires_touch_power'])
        self.assertNotIn('requires_pmu', PATCH)
        self.assertIn('0xfffffff005e39990', PATCH['why'])
        self.assertEqual(T.check_touch_power_patches(SPEC['patches'], TOUCH), [T.CHESTNUT_PATCH_ID])

    def test_profile_block_matches_the_code(self):
        cm = TOUCH['chestnut_mitigation']
        self.assertEqual(cm['patch_id'], T.CHESTNUT_PATCH_ID)
        self.assertEqual(sorted(cm['applies_to']), sorted(T.POWERED_TOUCH_VARIANTS))
        self.assertEqual(sorted(T.POWERED_TOUCH_VARIANTS), ['t3', 't3f', 't4', 't4f'])
        self.assertTrue(set(T.POWERED_TOUCH_VARIANTS) < set(T.VARIANTS))

    def test_any_drift_is_refused(self):
        for change in ({'old': NEW.hex()}, {'new': '4e000000454c706402010000'}, {'new': '4e000000454c706403000000'},
                       {'node': '/device-tree/arm-io/spi3/mesa'}, {'property': 'function-power_ldo'},
                       {'kind': 'add-property'}, {'requires_touch_power': False}, {'id': 'TOUCH-OTHER'},
                       {'requires_pmu': True}):
            with self.subTest(change=change), self.assertRaises(PortError):
                T.require_chestnut_patch(dict(PATCH, **change), TOUCH)
        moved = copy.deepcopy(TOUCH)
        moved['checks']['devicetree']['functions']['function-power_ana'] = NEW.hex()
        with self.assertRaises(PortError):
            T.require_chestnut_patch(PATCH, moved)
        for key, value in (('applies_to', ['t4', 't4f']), ('new', OLD.hex())):
            bad = copy.deepcopy(TOUCH)
            bad['chestnut_mitigation'][key] = value
            with self.subTest(key=key), self.assertRaises(PortError):
                T.require_chestnut_patch(PATCH, bad)

    def test_a_second_or_foreign_replace_bytes_entry_is_refused(self):
        with self.assertRaisesRegex(PortError, 'More than one'):
            T.check_touch_power_patches([PATCH, dict(PATCH)], TOUCH)
        with self.assertRaises(PortError):
            T.check_touch_power_patches([dict(PATCH, id='X', property='function-power_ldo')], TOUCH)
        # A board without touch-17.json (n66map shares this file) still pins the entry from the code constants.
        self.assertEqual(T.check_touch_power_patches(SPEC['patches'], None), [T.CHESTNUT_PATCH_ID])
        with self.assertRaises(PortError):
            T.check_touch_power_patches([dict(PATCH, new='4e000000454c706402010000')], None)
        self.assertEqual(T.check_touch_power_patches([p for p in SPEC['patches'] if p is not PATCH], None), [])

    def test_the_tsmc_board_shares_the_entry_but_cannot_power_touch(self):
        other = ROOT / 'profiles/targets/n66map-21H461'
        self.assertEqual(json.loads((other / 'devicetree-patches.json').read_text()), SPEC)
        self.assertFalse((other / T.PROFILE).exists())
        self.assertEqual(T.recorded_touch(type('O', (), {'target_dir': other}), {'raw_sha256': TOUCH['outputs']['t4f']}),
                         None)                                         # no touch profile: no touch kernel there


class GateTests(unittest.TestCase):
    def test_powered_variants(self):
        self.assertEqual({v: T.touch_powers_chip(v) for v in (None, *T.VARIANTS)},
                         {None: False, 't1': False, 't2': False, 't3': True, 't3f': True, 't4': True, 't4f': True})
        with self.assertRaises(PortError):
            T.touch_powers_chip('t9')

    def test_both_filters_agree_and_carry_it_only_for_powered_touch(self):
        for touch in (None, *T.VARIANTS):
            for pmu in (True, False):
                with self.subTest(touch=touch, pmu=pmu):
                    kstage = {'pmu': pmu, **({'touch': {'variant': touch}} if touch else {})}
                    ids = boot17.enabled_swap_devicetree_patches(Target, kstage)
                    shared = [p['id'] for p in swap_patches(SPEC['patches'], pmu=pmu,
                                                            touch_power=T.touch_powers_chip(touch))]
                    self.assertEqual(ids, shared)
                    self.assertEqual(T.CHESTNUT_PATCH_ID in ids, touch in ('t3', 't3f', 't4', 't4f'))
                    if pmu:
                        self.assertEqual([i for i in ids if i != T.CHESTNUT_PATCH_ID], NORMAL_IDS)
                        if touch in (None, 't1', 't2'):
                            self.assertEqual(ids, NORMAL_IDS)       # normal, t1 and t2 bundles: unchanged
                    else:
                        self.assertFalse([i for i in ids if i.startswith('P1-hold')])

    def test_old_receipts_without_touch_still_resolve_by_kernel_sha(self):
        kstage = {'pmu': True, 'raw_sha256': TOUCH['outputs']['t3f']}
        self.assertIn(T.CHESTNUT_PATCH_ID, boot17.enabled_swap_devicetree_patches(Target, kstage))
        kstage = {'pmu': True, 'raw_sha256': TOUCH['outputs']['t2']}
        self.assertEqual(boot17.enabled_swap_devicetree_patches(Target, kstage), NORMAL_IDS)

    def test_bundle_gate(self):
        T.require_chestnut_in_bundle(None, NORMAL_IDS, 'x')
        T.require_chestnut_in_bundle('t2', NORMAL_IDS, 'x')
        T.require_chestnut_in_bundle('t3f', NORMAL_IDS + [T.CHESTNUT_PATCH_ID], 'x')
        for touch in ('t3', 't3f', 't4', 't4f'):
            with self.subTest(touch=touch), self.assertRaisesRegex(PortError, 'lacks'):
                T.require_chestnut_in_bundle(touch, NORMAL_IDS, 'x')
        for touch in (None, 't1', 't2'):
            with self.subTest(touch=touch), self.assertRaisesRegex(PortError, 'without a powered'):
                T.require_chestnut_in_bundle(touch, NORMAL_IDS + [T.CHESTNUT_PATCH_ID], 'x')

    def test_builders_use_the_one_filter_and_the_gates(self):
        sshrd = (ROOT / 'src/plusra1n/sshrd.py').read_text()
        swap = sshrd[sshrd.index('def build_kernel_swap_sshrd'):sshrd.index('def restore_sep_image')]
        # The one filter, with the pmu and touch gates and the SEP stage (77-sep-storage-plan.md) passed through.
        self.assertIn("swap_patches(spec['patches'], pmu=bool(kstage.get('pmu')), touch_power=touch_powers_chip(touch),", swap)
        self.assertIn("sep_stage=sep_stage, modem=bool(kstage.get('modem')))", swap)   # 78: modem from the kernel receipt
        self.assertIn('check_touch_power_patches(spec', swap)
        self.assertLess(swap.index('require_chestnut_in_bundle(touch'), swap.index('apply_patches(base_dt.read_bytes()'))
        boot = (ROOT / 'src/plusra1n/boot17.py').read_text()
        enabled = boot[boot.index('def enabled_swap_devicetree_patches'):boot.index('def kernel_project')]
        self.assertIn("swap_patches(spec['patches'], pmu=bool(kstage.get('pmu')), touch_power=touch_powers_chip(touch),",
                      enabled)
        self.assertIn("sep_stage=sep_stage, modem=bool(kstage.get('modem')))", enabled)
        build = boot[boot.index('def build_storage17'):boot.index('STORAGE_KERNEL_PATCH_CHECKS')]
        self.assertIn("require_chestnut_in_bundle(STORAGE_TOUCH, source.get('devicetree_patches', [])", build)
        start = boot[boot.index('def boot_storage17'):]
        self.assertLess(start.index("require_chestnut_in_bundle(touch, record.get('devicetree_patches', [])"),
                        start.index('if plan:'))


@unittest.skipUnless(PHONE_DT, "the phone's decoded devicetree is not on this Mac")
class PhoneDevicetreeTests(unittest.TestCase):
    def test_on_the_phone_devicetrees(self):
        for path in PHONE_DT:
            with self.subTest(devicetree=Path(path).name):
                blob = Path(path).read_bytes()
                T.check_devicetree(blob, TOUCH)                           # the stock image is the pinned one
                powered = swap_patches(SPEC['patches'], pmu=True, touch_power=True)
                normal = swap_patches(SPEC['patches'], pmu=True, touch_power=False)
                a, b = apply_patches(blob, normal), apply_patches(blob, powered)
                self.assertEqual(len(a), len(b))
                diff = [i for i in range(len(a)) if a[i] != b[i]]
                self.assertEqual(len(diff), 1)
                self.assertEqual((a[diff[0]], b[diff[0]]), (0x03, 0x00))
                before, after = parse(a), parse(b)
                for x, y in zip(before, after):
                    want = dict(x['props'], **({'function-power_ana': NEW} if x['path'] == NODE else {}))
                    self.assertEqual(y['props'], want, x['path'])
                with self.assertRaisesRegex(PortError, 'function-power_ana'):
                    T.check_devicetree(b, TOUCH)                          # the patched image is no longer stock


if __name__ == '__main__':
    unittest.main()
