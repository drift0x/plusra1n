import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class BootlogTests(unittest.TestCase):
    def test_script_only_execs_the_logger(self):
        lines = [l for l in (ROOT / 'resources/bootlog/capture.sh').read_text().splitlines() if l and not l.startswith('#')]
        self.assertEqual(lines, ['exec /usr/local/bin/plusra1n-bootlog'])

    def test_logger_writes_to_preboot_and_uses_only_rootfs_tools(self):
        source = (ROOT / 'tools/statfs/plusra1n-bootlog.c').read_text()
        self.assertIn('/private/preboot/plusra1n-bootlog', source)
        for tool in ('/bin/ps', '/sbin/mount', '/usr/sbin/ioreg'):      # present in the iPad 16.1 rootfs
            self.assertIn(tool, source)
        for missing in ('/bin/mkdir', '/bin/date', '/bin/sync'):         # absent there: done in C instead
            self.assertNotIn(missing, source)

    def test_cli(self):
        cli = (ROOT / 'src/plusra1n/cli.py').read_text()
        self.assertIn("choices=['install', 'remove', 'fetch']", cli)
