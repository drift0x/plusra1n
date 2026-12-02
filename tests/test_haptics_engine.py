import plistlib
import struct
import unittest
from pathlib import Path

from plusra1n.core import PortError
from plusra1n.haptics_engine import FILES, scale_volume

REAL = Path.home() / 'Developer/plusra1n-research/haptics/d20_actuator_general.austrip'


def strip(volt=3.0, volv=3.0, names=('Apple: AUHapticsProtection', 'Apple: AUVolume')):
    volume = b'\0' * 12 + b'_swv' + b'\0' * 4 + b'volt' + struct.pack('>f', volt) + b'volv' + struct.pack('>f', volv)
    effects = [{'displayname': names[0], 'aupreset': {'data': b'protection'}},
               {'displayname': names[1], 'aupreset': {'data': volume}}]
    return plistlib.dumps({'name': 'd20_actuator_general', 'displayname': 'd20_actuator_general',
                           'strips': [{'effects': effects}]}, fmt=plistlib.FMT_BINARY)


def levels(data):
    volume = plistlib.loads(data)['strips'][0]['effects'][1]['aupreset']['data']
    return [struct.unpack('>f', volume[volume.find(t) + 4:volume.find(t) + 8])[0] for t in (b'volt', b'volv')]


class ScaleVolumeTests(unittest.TestCase):
    def test_only_the_volume_levels_change_and_the_strip_is_renamed(self):
        before, after = plistlib.loads(strip()), plistlib.loads(scale_volume(strip(), 0.5))
        self.assertEqual(levels(scale_volume(strip(), 0.5)), [1.5, 1.5])
        self.assertEqual(after['name'], 'n66_actuator_general')
        self.assertEqual(after['strips'][0]['effects'][0], before['strips'][0]['effects'][0])   # protection untouched

    def test_unexpected_strips_are_refused(self):
        for bad in (strip(names=('Apple: AUVolume', 'Apple: AUHapticsProtection')), strip(volt=0.0), strip(volv=99.0)):
            with self.assertRaises(PortError):
                scale_volume(bad)
        with self.assertRaises(PortError):
            scale_volume(strip(), 1.5)                      # never louder than the iPhone 8

    def test_targets_are_n66_paths_without_button_haptics(self):
        self.assertEqual([f['target'] for f in FILES], ['Library/Audio/Tunings/N66/VAD/n66_actuator_general.austrip',
                                                         'Library/Audio/Tunings/N66/Haptics/hapticengineconfig.plist'])

    @unittest.skipUnless(REAL.is_file(), 'iPhone 8 actuator strip not extracted on this Mac')
    def test_real_iphone8_strip_halves_to_1_5(self):
        self.assertEqual(levels(scale_volume(REAL.read_bytes())), [1.5, 1.5])


if __name__ == '__main__':
    unittest.main()
