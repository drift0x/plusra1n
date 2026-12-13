"""Route 1 step 3 (78 section 53): the persistent iOS 17 Data volume — installer refusals, boot-args, earlyboot shape."""
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from plusra1n import boot17, data17
from plusra1n.core import PortError

ROOT = Path(__file__).resolve().parents[1]
PROFILE = {'system_boot_args': 'rd=disk1s8 -v serial=3',
           'ios17_storage_extra_boot_args': 'aks-endpoint=0 ApplePMGRCPUFixedFreq=912',
           'device': {'cpid': '0x8000'}}
EARLYBOOT = (ROOT / 'tools/ios17-boot/plusra1n-earlyboot.c').read_text()


def project(stages=None):
    return SimpleNamespace(profile=PROFILE, read_state=lambda: {'stages': dict(stages or {})},
                           record=mock.Mock(), work=Path('/nonexistent'))


class BootArgsTests(unittest.TestCase):
    def test_realkeybag_carries_the_slot_once(self):
        args = boot17.storage_boot_args(project(), 'realkeybag', None, 9)
        self.assertEqual(args.split().count('plusra1n-datavol=9'), 1)
        self.assertEqual(args.split()[-3:], ['plusra1n-sep=1', 'plusra1n-keybag=1', 'plusra1n-realkeybag=1'])
        self.assertNotIn('aks-endpoint=0', args.split())
        boot17.require_sep_stage_args(args, 'realkeybag')

    def test_slot_only_with_realkeybag(self):
        with self.assertRaises(PortError):
            boot17.storage_boot_args(project(), 'realkeybag')
        for stage in (None, 'sep', 'keybag'):
            with self.assertRaises(PortError):
                boot17.storage_boot_args(project(), stage, None, 9)
        with self.assertRaises(PortError):
            boot17.require_sep_stage_args(boot17.storage_boot_args(project(), 'keybag') + ' plusra1n-datavol=9', 'keybag')
        bare = ' '.join(w for w in boot17.storage_boot_args(project(), 'realkeybag', None, 9).split()
                        if not w.startswith('plusra1n-datavol='))
        with self.assertRaises(PortError):
            boot17.require_sep_stage_args(bare, 'realkeybag')

    def test_stock_slots_are_never_a_data_slot(self):
        for slot in (1, 2, 5, 7, 8, 33):
            with self.assertRaises(PortError):
                boot17.storage_boot_args(project(), 'realkeybag', None, slot)
        args = boot17.storage_boot_args(project(), 'realkeybag', None, 9).replace('plusra1n-datavol=9', 'plusra1n-datavol=2')
        with self.assertRaises(PortError):
            boot17.require_sep_stage_args(args, 'realkeybag')

    def test_slot_comes_from_the_record_of_this_install(self):
        good = {'install17-rootfs': {'installation_id': 'a'}, 'install17-data': {'installation_id': 'a', 'slot': 9}}
        self.assertEqual(boot17.data_volume_slot(project(good)), 9)
        with self.assertRaises(PortError):
            boot17.data_volume_slot(project({'install17-rootfs': {'installation_id': 'a'}}))
        with self.assertRaises(PortError):
            boot17.data_volume_slot(project(dict(good, **{'install17-rootfs': {'installation_id': 'b'}})))
        with self.assertRaises(PortError):
            boot17.data_volume_slot(project(dict(good, **{'install17-data': {'installation_id': 'a', 'slot': 2}})))

    def test_builder_asks_for_the_slot_only_on_realkeybag(self):
        source = (ROOT / 'src/plusra1n/boot17.py').read_text()
        self.assertIn("data_volume_slot(project) if STORAGE_SEP == 'realkeybag' else None", source)
        self.assertEqual(boot17.STORAGE_SEP, 'keybag')                   # Route 1 stays unwired


class FakeSSH:
    def __init__(self, usage='usage: newfs_apfs [-A] [-v name] [-o role=x] device'):
        self.usage, self.sent = usage, []

    def script(self, text):
        self.sent.append(text)
        return self.usage if 'newfs_apfs' in text else 'usage: mount_apfs [-o options] device dir'

    def run(self, text, timeout=None):
        raise AssertionError(f'no run() expected here: {text}')


class InstallerTests(unittest.TestCase):
    STAGE = {'installation_id': 'abc'}

    def test_probe_only_reads_usage(self):
        ssh, proj = FakeSSH(), project()
        record = data17.probe_data17(proj, ssh, verify=lambda: self.STAGE)
        self.assertEqual(record['installation_id'], 'abc')
        self.assertEqual(set(record['usage']), {'/sbin/newfs_apfs', '/sbin/mount_apfs'})
        for text in ssh.sent:                                             # no argument after the tool: usage only
            self.assertRegex(text, r'\n/sbin/(newfs|mount)_apfs 2>&1 \|\| true\n$')
        proj.record.assert_called_once()

    def test_install_refuses_without_a_probe_or_chosen_options(self):
        ssh = FakeSSH()
        with self.assertRaises(PortError):
            data17.install_data17(project(), ssh, verify=lambda: self.STAGE)
        probed = project({data17.PROBE_RECORD: {'installation_id': 'abc', 'usage': {'/sbin/newfs_apfs': ''}}})
        self.assertIsNone(data17.DATA_NEWFS_OPTIONS)
        with self.assertRaises(PortError) as error:
            data17.install_data17(probed, ssh, verify=lambda: self.STAGE)
        self.assertIn('DATA_NEWFS_OPTIONS', str(error.exception))
        self.assertEqual(ssh.sent, [])                                    # refused before touching the phone
        stale = project({data17.PROBE_RECORD: {'installation_id': 'old', 'usage': {'/sbin/newfs_apfs': ''}}})
        with self.assertRaises(PortError):
            data17.install_data17(stale, ssh, verify=lambda: self.STAGE)

    def test_options_must_be_listed_by_the_phones_newfs(self):
        probe = {'usage': {'/sbin/newfs_apfs': 'usage: newfs_apfs [-A] [-P] [-v name]'}}
        data17.require_options_in_probe(probe, '-P')
        with self.assertRaises(PortError):
            data17.require_options_in_probe(probe, '-E')

    def test_create_command_adds_one_data_role_volume(self):
        self.assertEqual(data17.create_command('-P'), '/sbin/newfs_apfs -A -P -o role=d -v Data17 /dev/disk0s1')
        self.assertEqual((data17.DATA_SLOT, data17.DATA_ROLE), (9, 64))

    def test_install_and_remove_are_typed_token_steps(self):
        source = (ROOT / 'src/plusra1n/data17.py').read_text()
        self.assertIn("'CREATE DATA17')", source)
        self.assertIn('f"DELETE disk1s{record[\'slot\']}"', source)
        install = source[source.index('def install_data17'):source.index('def remove_data17')]
        self.assertLess(install.index('confirm_action('), install.index('unmount_container(ssh)'))
        self.assertLess(install.index('unmount_container(ssh)'), install.index('create_command('))
        self.assertEqual(install.count('ssh.run(create_command('), 1)
        code = re.sub(r"'(?:[^'\\\n]|\\.)*'|\"(?:[^\"\\\n]|\\.)*\"", "''", install)   # calls only, not messages
        for forbidden in ('nvram', 'Effaceable', 'gpt', 'apfs_invert', 'disk1s2', 'disk1s7', 'delete_tool'):
            self.assertNotIn(forbidden, code, forbidden)

    def test_cli_and_run_know_the_steps(self):
        cli = (ROOT / 'src/plusra1n/cli.py').read_text()
        for step in ("'data-probe'", "'data'", "'data-remove'"):
            self.assertIn(step, cli)
        self.assertIn("step in ('data-probe', 'data', 'data-remove')", (ROOT / 'src/plusra1n/install17.py').read_text())


class EarlybootTests(unittest.TestCase):
    def body(self, name):
        start = EARLYBOOT.index(name)
        nxt = re.search(r'\n(?:static |int main)', EARLYBOOT[start + 1:])
        return EARLYBOOT[start:start + 1 + nxt.start()]

    def test_marker_matches_the_installer(self):
        self.assertIn(f'#define DATA_MARKER "/private/var/{data17.MARKER_NAME}"', EARLYBOOT)
        self.assertIn(f'#define DATA_MARKER_PREFIX "{data17.MARKER_PREFIX}"', EARLYBOOT)
        self.assertIn(f'#define DATAVOL_KEY "{boot17.DATA_VOLUME_ARG}="', EARLYBOOT)

    def test_slot_needs_realkeybag_and_never_a_stock_slot(self):
        slot = self.body('static int data_slot(void)')
        self.assertLess(slot.index('boot_arg_present("plusra1n-realkeybag=1")'), slot.index('sysctlbyname'))
        self.assertIn('slot >= 9 && slot <= 32', slot)
        self.assertEqual((boot17.DATA_SLOTS.start, boot17.DATA_SLOTS.stop), (9, 33))

    def test_every_refusal_unmounts_and_falls_back_to_ram(self):
        mount = self.body('static int mount_data_volume(int slot)')
        for check in ('strcmp(fs.f_fstypename, "apfs")', 'strcmp(fs.f_mntonname, "/private/var")',
                      'fs.f_flags & MNT_RDONLY', '!data_marker_ok()'):
            self.assertIn(check, mount)
        self.assertIn('unmount("/private/var", 0);', mount[mount.index('if (why)'):])
        main = EARLYBOOT[EARLYBOOT.index('int main(void)'):]
        self.assertIn('if (!slot || !mount_data_volume(slot)) {', main)
        self.assertLess(main.index('mount_data_volume(slot)'), main.index('"/sbin/mount_tmpfs"'))


if __name__ == '__main__':
    unittest.main()
