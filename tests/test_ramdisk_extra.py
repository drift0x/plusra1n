import unittest

from plusra1n.core import PortError
from plusra1n.sshrd import parse_cdhash


class ParseCdhashTest(unittest.TestCase):
    def test_reads_the_cdhash_line(self):
        out = ('Identifier=dropbear\nCandidateCDHash sha256=907b09f06af4ad5e40cc70b24587f346da5ebb10\n'
               'CDHash=907b09f06af4ad5e40cc70b24587f346da5ebb10\n')
        self.assertEqual(parse_cdhash(out), '907b09f06af4ad5e40cc70b24587f346da5ebb10')

    def test_refuses_missing_cdhash(self):
        with self.assertRaises(PortError):
            parse_cdhash('Identifier=dropbear\n')


if __name__ == '__main__':
    unittest.main()
