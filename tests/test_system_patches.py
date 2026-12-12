"""System binary patches: pure byte edits for 20B82 and 20H392 (no phone, no real binary)."""

import hashlib
import struct
import unittest

from plusra1n.core import PortError
from plusra1n.system_patches import NOP, PATCHES, PATCHES_BY_BUILD, patch_bytes, patch_spec


def fake_binary(edits, size=None):
    end = max(offset for offset, _, _ in edits) + 4
    data = bytearray(size or max(end, 0x50000))
    for offset, original, _ in edits:
        struct.pack_into('<I', data, offset, original)
    return bytes(data)


class PatchBytesTests(unittest.TestCase):
    def spec(self, data, name='backboardd-proximity', build='20B82'):
        base = PATCHES_BY_BUILD[build][name]
        return {**base, 'original_sha256': hashlib.sha256(data).hexdigest(),
                'build_label': build}

    def test_nops_exactly_the_two_branches_20b82(self):
        edits = PATCHES['backboardd-proximity']['edits']
        data = fake_binary(edits)
        out = patch_bytes(data, self.spec(data))
        self.assertEqual(struct.unpack_from('<I', out, 0x436c4)[0], NOP)
        self.assertEqual(struct.unpack_from('<I', out, 0x436d4)[0], NOP)
        self.assertEqual(sum(1 for a, b in zip(data, out) if a != b), 8)

    def test_nops_exactly_the_two_branches_20h392(self):
        edits = PATCHES_BY_BUILD['20H392']['backboardd-proximity']['edits']
        data = fake_binary(edits)
        out = patch_bytes(data, self.spec(data, build='20H392'))
        self.assertEqual(struct.unpack_from('<I', out, 0x47178)[0], NOP)
        self.assertEqual(struct.unpack_from('<I', out, 0x47188)[0], NOP)
        self.assertEqual(sum(1 for a, b in zip(data, out) if a != b), 8)

    def test_refuses_another_build(self):
        data = fake_binary(PATCHES['backboardd-proximity']['edits'])
        with self.assertRaises(PortError):
            patch_bytes(data, PATCHES['backboardd-proximity'])     # real hash, fake bytes

    def test_refuses_unexpected_instruction(self):
        data = bytearray(fake_binary(PATCHES['backboardd-proximity']['edits']))
        struct.pack_into('<I', data, 0x436d4, 0x12345678)
        with self.assertRaises(PortError):
            patch_bytes(bytes(data), self.spec(bytes(data)))

    def test_pinned_original_and_edits_20b82(self):
        spec = PATCHES['backboardd-proximity']
        self.assertEqual(spec['original_sha256'][:16], '636a605a903541a0')
        self.assertEqual([e[0] for e in spec['edits']], [0x436c4, 0x436d4])

    def test_pinned_original_and_edits_20h392(self):
        spec = PATCHES_BY_BUILD['20H392']['backboardd-proximity']
        self.assertEqual(spec['original_sha256'],
                         '7aa6f8bf5ea2c3634fb8c8916a4e9c3c84508de78eccf57ca65c1ae4f676267c')
        self.assertEqual([e[0] for e in spec['edits']], [0x47178, 0x47188])
        self.assertEqual([e[1] for e in spec['edits']], [0xb40007a0, 0x54000721])


class WiFiBootArgTests(unittest.TestCase):
    def test_full_system_skips_wifi_image_verification(self):
        import json
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        for target in ('n66ap-20B82', 'n66map-20B82', 'n66ap-20H392', 'n66map-20H392'):
            args = json.loads((root / f'profiles/targets/{target}/target.json').read_text())['system_boot_args'].split()
            self.assertIn('ioimageloader.debug.csr-access=1', args)
            self.assertNotIn('wlan.factory=1', args)


class VirtualAudioHapticsTests(unittest.TestCase):
    """Jump-table entry 104 (6s Plus) moves from the throw block onto a shared actuator case."""

    def test_redirects_only_entry_104_20b82(self):
        edits = PATCHES['virtualaudio-haptics']['edits']
        data = fake_binary(edits, size=0x4f4400)
        spec = {**PATCHES['virtualaudio-haptics'], 'original_sha256': hashlib.sha256(data).hexdigest()}
        out = patch_bytes(data, spec)
        entry104, entry105 = struct.unpack_from('<HH', out, 0x4f436c)
        self.assertEqual(0x33f948 + 4 * entry104, 0x33fec4)     # enum 106's actuator case
        self.assertEqual(0x33f948 + 4 * entry105, 0x33ffa0)     # neighbour still the throw block
        self.assertEqual(sum(1 for a, b in zip(data, out) if a != b), 1)

    def test_redirects_entry_108_to_its_sibling_case_20h392(self):
        edits = PATCHES_BY_BUILD['20H392']['virtualaudio-haptics']['edits']
        data = fake_binary(edits, size=0x4992c0)
        spec = {**PATCHES_BY_BUILD['20H392']['virtualaudio-haptics'],
                'original_sha256': hashlib.sha256(data).hexdigest(), 'build_label': '20H392'}
        out = patch_bytes(data, spec)
        # byte table @ 0x499250, base 0x2fdbe0: 6s Plus = enum 108, sibling pair = enum 110 (0x69 -> 0x2fdd84)
        self.assertEqual(out[0x499250 + 108], 0x69)
        self.assertEqual(out[0x499250 + 108], out[0x499250 + 110])
        self.assertEqual(0x2fdbe0 + 4 * out[0x499250 + 108], 0x2fdd84)
        self.assertEqual(out[0x499250 + 109], 0x7f)                # neighbours untouched
        self.assertEqual(out[0x499250 + 111], 0x7f)
        self.assertEqual(sum(1 for a, b in zip(data, out) if a != b), 1)

    def test_real_20h392_plugin_if_present(self):
        from pathlib import Path
        real = Path.home() / 'Plusra1n/work/targets/n66ap-20H392/system-patches/virtualaudio-haptics.original'
        if not real.is_file():
            self.skipTest('20H392 VirtualAudio not extracted on this Mac')
        data = real.read_bytes()
        out = patch_bytes(data, {**PATCHES_BY_BUILD['20H392']['virtualaudio-haptics'], 'build_label': '20H392'})
        self.assertEqual(out[0x499250 + 108], data[0x499250 + 110])    # same case as the sibling pair
        self.assertEqual(sum(1 for a, b in zip(data, out) if a != b), 1)

    def test_pinned_20b82(self):
        spec = PATCHES['virtualaudio-haptics']
        self.assertEqual(spec['path'], 'Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin/VirtualAudio')
        self.assertEqual(spec['original_sha256'], 'de3455faeecf315b5a9f28128e4e1324ea660d12f50969ca4b517c2bd70fb7a6')

    def test_pinned_20h392(self):
        spec = PATCHES_BY_BUILD['20H392']['virtualaudio-haptics']
        self.assertEqual(spec['original_sha256'],
                         '9a0ad6191f3d61ab148810895520b41f23dcaf5ecac0541e2406d8e82f3eb8ff')
        self.assertEqual(spec['edits'], [(0x4992bc, 0x7f697f7f, 0x7f697f69)])


class PatchSpecTests(unittest.TestCase):
    def test_patch_spec_selects_by_target_build(self):
        class P:
            profile = {'target': {'build': '20H392', 'version': '16.7.16'}}
        spec = patch_spec(P(), 'backboardd-proximity')
        self.assertEqual(spec['original_sha256'][:8], '7aa6f8bf')
        class Q:
            profile = {'target': {'build': '20B82', 'version': '16.1'}}
        self.assertEqual(patch_spec(Q(), 'backboardd-proximity')['original_sha256'][:8], '636a605a')


class ActivationInternalPatchTests(unittest.TestCase):
    def test_spec_forces_is_internal_build_false(self):
        spec = PATCHES_BY_BUILD['21H461']['mobileactivationd-internal']
        self.assertEqual(spec['path'], 'usr/libexec/mobileactivationd')
        self.assertEqual(spec['identifier'], 'com.apple.mobileactivationd')
        self.assertEqual(spec['edits'], [(0x160fc, 0x39405000, 0x52800000)])   # ldrb w0,[x0,#0x14] -> movz w0,#0
        self.assertEqual(spec['restart'], 'mobileactivationd')

    def test_patch_changes_only_the_one_instruction(self):
        edits = PATCHES_BY_BUILD['21H461']['mobileactivationd-internal']['edits']
        data = fake_binary(edits)
        spec = {**PATCHES_BY_BUILD['21H461']['mobileactivationd-internal'],
                'original_sha256': hashlib.sha256(data).hexdigest(), 'build_label': '21H461'}
        out = patch_bytes(data, spec)
        self.assertEqual(struct.unpack_from('<I', out, 0x160fc)[0], 0x52800000)
        self.assertEqual(sum(1 for a, b in zip(data, out) if a != b), 3)   # 0x39405000 and 0x52800000 share byte 0

    def test_commands_wiring(self):
        from plusra1n.system_patches import COMMANDS
        self.assertEqual(COMMANDS['mobileactivationd-internal'],
                         ('install17 activation-internal-patch', 'install17 activation-internal-patch-restore'))


class HactivatePatchTests(unittest.TestCase):
    def test_spec_forces_should_hactivate_true_and_leaves_internal_stock(self):
        spec = PATCHES_BY_BUILD['21H461']['mobileactivationd-hactivate']
        self.assertEqual(spec['path'], 'usr/libexec/mobileactivationd')
        self.assertEqual(spec['edits'], [(0x160f4, 0x39404c00, 0x52800020)])   # ldrb w0,[x0,#0x13] -> movz w0,#1
        # the is_internal_build offset (0x160fc) is NOT touched by this patch
        self.assertNotIn(0x160fc, [o for o, _, _ in spec['edits']])

    def test_patch_changes_only_the_one_instruction(self):
        edits = PATCHES_BY_BUILD['21H461']['mobileactivationd-hactivate']['edits']
        data = fake_binary(edits)
        spec = {**PATCHES_BY_BUILD['21H461']['mobileactivationd-hactivate'],
                'original_sha256': hashlib.sha256(data).hexdigest(), 'build_label': '21H461'}
        out = patch_bytes(data, spec)
        self.assertEqual(struct.unpack_from('<I', out, 0x160f4)[0], 0x52800020)

    def test_commands_wiring(self):
        from plusra1n.system_patches import COMMANDS
        self.assertEqual(COMMANDS['mobileactivationd-hactivate'],
                         ('install17 activation-hactivate', 'install17 activation-hactivate-restore'))
