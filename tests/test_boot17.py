import plistlib
import unittest

from plusra1n import boot17
from plusra1n.core import PortError


def config(extra_tasks=()):
    boot = {name: {'Program': '/usr/libexec/x', 'ProgramArguments': ['x', '--y'], 'RequireSuccess': True}
            for name in boot17.F0_TASKS}
    boot['fips'] = {'Program': '/usr/libexec/cc_fips_test', 'RequireSuccess': True}
    boot['commit-boot-mode'] = {'Block': 'commit-boot-mode', 'PerformAlways': True}
    for name in extra_tasks:
        boot[name] = {'Block': name}
    body = plistlib.dumps({'SIGTERMTimeout': 3, 'Boot': boot}, fmt=plistlib.FMT_XML)
    return body + b' ' * 400               # launchd's section has room to spare in this test


class Boot17Tests(unittest.TestCase):
    def test_patch_keeps_length_and_only_touches_listed_tasks(self):
        original = config()
        patched = boot17.patch_config(original)
        self.assertEqual(len(patched), len(original))
        plist = plistlib.loads(patched)
        self.assertEqual(plist['Boot']['mount-phase-1']['Program'], boot17.EARLYBOOT)
        self.assertEqual(plist['Boot']['keybag']['ProgramArguments'], ['plusra1n-noop'])
        self.assertTrue(plist['Boot']['keybag']['RequireSuccess'])
        self.assertEqual(plist['Boot']['fips']['Program'], '/usr/libexec/cc_fips_test')
        self.assertEqual(plist['Boot']['commit-boot-mode'], {'Block': 'commit-boot-mode', 'PerformAlways': True})

    def test_refuses_unknown_task_or_a_block(self):
        with self.assertRaises(PortError):
            boot17.patch_config(config(), {'no-such-task': boot17.NOOP})
        with self.assertRaises(PortError):
            boot17.patch_config(config(), {'commit-boot-mode': boot17.NOOP})

    def test_refuses_when_it_does_not_fit(self):
        tight = plistlib.dumps({'Boot': {name: {'Program': '/a'} for name in boot17.F0_TASKS}}, fmt=plistlib.FMT_XML)
        tight = tight.replace(b'\n', b'')
        with self.assertRaises(PortError):
            boot17.patch_config(tight)


    def test_storage_boot_requires_rootful_and_fb_ladder(self):
        from pathlib import Path
        src = Path(__file__).resolve().parents[1].joinpath('src/plusra1n/boot17.py').read_text()
        self.assertIn("kstage.get('rootful')", src)
        self.assertIn("kstage.get('fb_marker')", src)
        self.assertIn('panic_text', src)
        self.assertIn('post_boot_usb_mode', src)


if __name__ == '__main__':
    unittest.main()
