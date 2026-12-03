import unittest

from plusra1n.core import PortError
from plusra1n.kernel_pmu import entry_range

HEAD = b'<dict><key>_PrelinkInfoDictionary</key><array>'


def entry(ident, libs=b''):
    return (b'<dict><key>CFBundleIdentifier</key><string>' + ident + b'</string>'
            b'<key>OSBundleLibraries</key><dict>' + libs + b'</dict></dict>')


class EntryRangeTests(unittest.TestCase):
    def test_exact_id_not_a_longer_one_or_a_library_mention(self):
        smartio = entry(b'com.apple.driver.AppleT8010SmartIO', b'<key>com.apple.driver.AppleT8010</key><string>1</string>')
        t8010 = entry(b'com.apple.driver.AppleT8010')
        xml = HEAD + smartio + t8010 + b'</array></dict>'
        a, z = entry_range(xml, 'com.apple.driver.AppleT8010')
        self.assertEqual(xml[a:z], t8010)

    def test_id_attribute_form_and_missing_and_duplicate(self):
        tagged = b'<dict><key>CFBundleIdentifier</key><string ID="7">com.apple.x</string></dict>'
        xml = HEAD + tagged + b'</array></dict>'
        self.assertEqual(xml[slice(*entry_range(xml, 'com.apple.x'))], tagged)
        with self.assertRaises(RuntimeError):
            entry_range(xml, 'com.apple.y')
        with self.assertRaises(PortError):
            entry_range(HEAD + tagged + tagged + b'</array></dict>', 'com.apple.x')


if __name__ == '__main__':
    unittest.main()
