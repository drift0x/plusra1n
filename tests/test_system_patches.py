"""backboardd proximity patch: the pure byte patch (no phone, no real binary)."""

import hashlib
import struct
import unittest

from plusra1n.core import PortError
from plusra1n.system_patches import NOP, PATCHES, patch_bytes


def fake_binary():
    data = bytearray(0x50000)
    struct.pack_into('<I', data, 0x436c4, 0xb40007a0)
    struct.pack_into('<I', data, 0x436d4, 0x54000721)
    return bytes(data)


class PatchBytesTests(unittest.TestCase):
    def spec(self, data):
        return {**PATCHES['backboardd-proximity'], 'original_sha256': hashlib.sha256(data).hexdigest()}

    def test_nops_exactly_the_two_branches(self):
        data = fake_binary()
        out = patch_bytes(data, self.spec(data))
        self.assertEqual(struct.unpack_from('<I', out, 0x436c4)[0], NOP)
        self.assertEqual(struct.unpack_from('<I', out, 0x436d4)[0], NOP)
        self.assertEqual(sum(1 for a, b in zip(data, out) if a != b), 8)

    def test_refuses_another_build(self):
        data = fake_binary()
        with self.assertRaises(PortError):
            patch_bytes(data, PATCHES['backboardd-proximity'])     # real hash, fake bytes

    def test_refuses_unexpected_instruction(self):
        data = bytearray(fake_binary())
        struct.pack_into('<I', data, 0x436d4, 0x12345678)
        with self.assertRaises(PortError):
            patch_bytes(bytes(data), self.spec(bytes(data)))

    def test_pinned_original_and_edits(self):
        spec = PATCHES['backboardd-proximity']
        self.assertEqual(spec['original_sha256'][:16], '636a605a903541a0')
        self.assertEqual([e[0] for e in spec['edits']], [0x436c4, 0x436d4])


class WiFiBootArgTests(unittest.TestCase):
    def test_full_system_skips_wifi_image_verification(self):
        import json
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        for target in ('n66ap-20B82', 'n66map-20B82'):
            args = json.loads((root / f'profiles/targets/{target}/target.json').read_text())['system_boot_args'].split()
            self.assertIn('ioimageloader.debug.csr-access=1', args)
            self.assertNotIn('wlan.factory=1', args)


class VirtualAudioHapticsTests(unittest.TestCase):
    """Jump-table entry 104 (6s Plus, MG product 0x0f16befd) moves from the throw block to the shared actuator case."""

    def fake(self):
        data = bytearray(0x4f4400)
        struct.pack_into('<I', data, 0x4f436c, 0x01960196)
        return bytes(data)

    def test_redirects_only_entry_104(self):
        data = self.fake()
        spec = {**PATCHES['virtualaudio-haptics'], 'original_sha256': hashlib.sha256(data).hexdigest()}
        out = patch_bytes(data, spec)
        entry104, entry105 = struct.unpack_from('<HH', out, 0x4f436c)
        self.assertEqual(0x33f948 + 4 * entry104, 0x33fec4)     # enum 106's actuator case
        self.assertEqual(0x33f948 + 4 * entry105, 0x33ffa0)     # neighbour still the throw block
        self.assertEqual(sum(1 for a, b in zip(data, out) if a != b), 1)

    def test_pinned(self):
        spec = PATCHES['virtualaudio-haptics']
        self.assertEqual(spec['path'], 'Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin/VirtualAudio')
        self.assertEqual(spec['original_sha256'], 'de3455faeecf315b5a9f28128e4e1324ea660d12f50969ca4b517c2bd70fb7a6')
