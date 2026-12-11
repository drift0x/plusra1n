"""77-sep-storage-plan.md: the SEP stages of the iOS 17 storage boot (S1 'sep', S2 'keybag'), Mac only."""
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from plusra1n import boot17, ios17_tests
from plusra1n.core import PortError
from plusra1n.devicetree import swap_patches

ROOT = Path(__file__).resolve().parents[1]
PROFILE = {'system_boot_args': 'rd=disk1s8 debug=0x2014e -v keepsyms=1',
           'ios17_storage_extra_boot_args': 'aks-endpoint=0 ApplePMGRCPUFixedFreq=912',
           'device': {'cpid': '0x8000'}}


def project(profile=PROFILE):
    return SimpleNamespace(profile=profile)


class StageArgsTests(unittest.TestCase):
    def test_sep_less_boot_is_unchanged(self):
        args = boot17.storage_boot_args(project(), None)
        self.assertIn('aks-endpoint=0', args.split())
        self.assertFalse([w for w in args.split() if w.startswith('plusra1n-')])
        boot17.require_sep_stage_args(args, None)

    def test_sep_stage_keeps_aks_fast_fail(self):
        args = boot17.storage_boot_args(project(), 'sep')
        self.assertEqual(args.split()[-1], 'plusra1n-sep=1')
        self.assertIn('aks-endpoint=0', args.split())
        boot17.require_sep_stage_args(args, 'sep')

    def test_keybag_stage_drops_aks_fast_fail(self):
        args = boot17.storage_boot_args(project(), 'keybag')
        self.assertNotIn('aks-endpoint=0', args.split())
        self.assertEqual(args.split()[-2:], ['plusra1n-sep=1', 'plusra1n-keybag=1'])
        boot17.require_sep_stage_args(args, 'keybag')

    def test_stage_args_mismatch_is_refused(self):
        with self.assertRaises(PortError):
            boot17.require_sep_stage_args(boot17.storage_boot_args(project(), 'sep'), None)
        with self.assertRaises(PortError):
            boot17.require_sep_stage_args(boot17.storage_boot_args(project(), 'keybag'), 'sep')
        with self.assertRaises(PortError):
            boot17.require_sep_stage_args(boot17.storage_boot_args(project(), None), 'keybag')

    def test_profile_may_not_carry_the_switches(self):
        bad = dict(PROFILE, ios17_storage_extra_boot_args='aks-endpoint=0 plusra1n-sep=1')
        with self.assertRaises(PortError):
            boot17.storage_boot_args(project(bad), None)

    def test_unknown_stage_is_refused(self):
        with self.assertRaises(PortError):
            boot17.storage_boot_args(project(), 'sep2')


class StageGuardTests(unittest.TestCase):
    def test_kernel_h6r_follows_the_stage(self):
        with_h6r, without = {'h6r': {'sites': [{'id': 'H6R'}]}}, {}
        boot17.require_sep_stage_kernel(without, None)
        boot17.require_sep_stage_kernel(with_h6r, 'sep')
        boot17.require_sep_stage_kernel(with_h6r, 'keybag')
        for kstage, stage in ((with_h6r, None), (without, 'sep'), (without, 'keybag')):
            with self.assertRaises(PortError):
                boot17.require_sep_stage_kernel(kstage, stage)

    def test_devicetree_follows_the_stage(self):
        nosep, noeff = boot17.NOSEP_PATCH, boot17.NOEFF_PATCH
        boot17.require_sep_stage_devicetree([nosep, 'X'], None)
        boot17.require_sep_stage_devicetree(['X'], 'sep')
        boot17.require_sep_stage_devicetree([noeff], 'keybag')
        for ids, stage in (([], None), ([nosep], 'sep'), ([noeff], 'sep'), ([nosep, noeff], 'keybag'), ([], 'keybag')):
            with self.assertRaises(PortError):
                boot17.require_sep_stage_devicetree(ids, stage)

    def test_swap_patch_filter(self):
        patches = [{'id': 'A'}, {'id': 'NOSEP', 'sep_stages': [None]}, {'id': 'NOEFF', 'sep_stages': ['keybag']},
                   {'id': 'OFF', 'enabled': False, 'sep_stages': [None, 'sep', 'keybag']}]
        ids = lambda stage: [p['id'] for p in swap_patches(patches, pmu=True, touch_power=False, sep_stage=stage)]
        self.assertEqual(ids(None), ['A', 'NOSEP'])
        self.assertEqual(ids('sep'), ['A'])
        self.assertEqual(ids('keybag'), ['A', 'NOEFF'])
        with self.assertRaises(PortError):
            ids('S3')

    def test_profile_nosep_is_sep_less_only(self):
        import json
        for board in ('n66ap-21H461', 'n66map-21H461'):
            spec = json.loads((ROOT / f'profiles/targets/{board}/devicetree-patches.json').read_text())
            nosep = next(p for p in spec['patches'] if p['id'] == boot17.NOSEP_PATCH)
            self.assertEqual(nosep['sep_stages'], [None])

    def test_engine_default_is_sep_less(self):
        self.assertIn(boot17.STORAGE_SEP, (None, 'sep', 'keybag'))


class SepProgramSourceTests(unittest.TestCase):
    """plusra1n-sep.c: the only programs it starts, the only seputil options, and the gate order."""
    source = (ROOT / 'tools/ios17-boot/plusra1n-sep.c').read_text()

    def code(self):
        return re.sub(r'/\*.*?\*/', '', self.source, flags=re.S)

    def test_spawns_only_the_expected_programs(self):
        spawned = set(re.findall(r'run(?:_capture)?\("(/[^"]+)"', self.code()))
        self.assertEqual(spawned, {'/usr/sbin/hdik', '/sbin/newfs_apfs', '/sbin/mount_apfs',
                                   '/usr/libexec/init_data_protection', '/usr/libexec/seputil'})

    def test_seputil_only_loads(self):
        code = self.code()
        self.assertIn('{"seputil", "--load", SEPOS, NULL}', code)
        for forbidden in ('--gigalocker-init', '--gigalocker-shutdown', '--erase', '--art', 'nonce', '--restore',
                          '--xart_os_uuid', 'umount', 'unmount(', 'nvram', 'disk1s3', '/dev/rdisk'):
            self.assertNotIn(forbidden, code, forbidden)

    def test_boot_arg_gate_comes_first(self):
        code = self.code()
        main = code[code.index('int main(void)'):]
        self.assertLess(main.index('boot_arg_present(GATE_ARG)'), main.index('run('))
        self.assertLess(main.index('hdix_media_count()'), main.index('"/usr/sbin/hdik"'))

    def test_load_only_after_the_gigalocker_was_accepted(self):
        code = self.code()
        main = code[code.index('int main(void)'):]
        self.assertLess(main.index('sep_init_refusal(rc, out'), main.index('"--load"'))
        self.assertLess(main.index('if (sep_booted()) return stop("AppleSEPManager reports sep-booted = Yes after'),
                        main.index('"--load"'))
        self.assertLess(code.index('MNT_RDONLY'), code.index('init_data_protection", init_argv'))
        rule = (ROOT / 'tools/ios17-boot/sep-init-rule.h').read_text()
        self.assertIn('"Gigalocker initialization completed"', rule)

    def test_kernel_log_kept_before_anything_runs(self):
        code = self.code()
        main = code[code.index('int main(void)'):]
        self.assertLess(main.index('boot_arg_present(GATE_ARG)'), main.index('keep_kernel_log();'))
        self.assertLess(main.index('keep_kernel_log();'), main.index('run('))
        self.assertIn('#define DMESG_COPY "/private/var/log/plusra1n-sep-dmesg.txt"', self.source)
        self.assertIn(ios17_tests.SEP_DMESG_COPY, ios17_tests.SEP_BOOT_LOGS)
        self.assertIn(f'#define DMESG_COPY "{ios17_tests.SEP_DMESG_COPY}"', self.source)

    def test_never_takes_a_disk_number(self):
        code = self.code()
        self.assertIn('find_ram_disk(RAM_BYTES', code)
        self.assertIn('find_ram_volume(RAM_BYTES', code)
        self.assertNotRegex(code, r'"/dev/disk\d')

    def test_share_path_matches_engine(self):
        self.assertIn(f'#define SHARE "{boot17.SEP_SHARE}"', self.source)


# What init_data_protection printed on the second S1 boot (2026-12-11 7:05 AM ET, plusra1n-sep-init.txt), verbatim.
INIT_S1 = ("init_data_protection: Gigalocker file (/private/xarts/EAC0D29E-4680-53DA-B52F-8B4BC16B9FB4.gl) exists\n"
           "init_data_protection: Gigalocker initialization completed\n"
           "init_data_protection: can't open '/private/preboot/D21E5FAD36B11763981856231181B83AA78D863E/usr/standalone/"
           "firmware/sep-firmware.img4', errno: No such file or directory(2)\n"
           "AssertMacros:(value = 0x0),  file: seputil.c, line: 3705\n")
GL_EXISTS = 'Gigalocker file (/private/xarts/EAC0D29E-4680-53DA-B52F-8B4BC16B9FB4.gl) exists'


class SepCheckEarlyLogTests(unittest.TestCase):
    """sep-check reads plusra1n-sep's early kernel-log copy with the live log, so the H6 line survives a wrapped buffer."""

    def test_source_joins_the_copy_before_the_findings(self):
        import inspect
        text = inspect.getsource(ios17_tests.sep_check)
        self.assertIn("found = sep_boot_findings(early + '\\n' + kernel_log, mounts, hdix, roles)", text)
        self.assertIn("early = '' if early.startswith('cat: ') else early", text)

    def test_h6_line_only_in_the_copy_clears_the_alarm(self):
        h6 = [l for l in KLOG_GOOD.splitlines() if 'hibernate-lock' in l and 'disk1' in l]
        self.assertTrue(h6)
        live = '\n'.join(l for l in KLOG_GOOD.splitlines() if l not in h6)
        alarms = ios17_tests.sep_boot_findings(live, MOUNTS_GOOD, HDIX_GOOD, ROLES_GOOD)['alarms']
        self.assertTrue(any('hibernate-lock' in a for a in alarms))
        joined = '\n'.join(h6) + '\n' + live
        alarms = ios17_tests.sep_boot_findings(joined, MOUNTS_GOOD, HDIX_GOOD, ROLES_GOOD)['alarms']
        self.assertFalse(any('hibernate-lock' in a for a in alarms), alarms)


class SepInitRuleTests(unittest.TestCase):
    """tools/ios17-boot/sep-init-rule.h, compiled for the Mac and run on real and altered init_data_protection output."""

    def verdict(self, rc, out):
        import shutil
        import subprocess
        if not shutil.which('clang'):
            self.skipTest('no clang')
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / 'rule.c'
            src.write_text('#include <stdio.h>\n#include <stdlib.h>\n#include "sep-init-rule.h"\n'
                           'int main(int c, char **v) { static char b[65536]; size_t n = fread(b, 1, sizeof b - 1, stdin);'
                           ' b[n] = 0; const char *r = sep_init_refusal(atoi(v[1]), b, v[2]);'
                           ' puts(r ? r : "GO"); return 0; }\n')
            subprocess.run(['clang', '-I', str(ROOT / 'tools/ios17-boot'), '-o', str(Path(tmp) / 'rule'), str(src)],
                           check=True, capture_output=True)
            return subprocess.run([str(Path(tmp) / 'rule'), str(rc), GL_EXISTS], input=out, capture_output=True,
                                  text=True, check=True).stdout.strip()

    def test_the_phone_output_goes_on(self):
        self.assertEqual(self.verdict(5, INIT_S1), 'GO')

    def test_the_predicted_lookup_failure_goes_on(self):
        out = INIT_S1.split("init_data_protection: can't open")[0] + 'error while retrieving path for personalized data\n'
        self.assertEqual(self.verdict(5, out), 'GO')

    def test_everything_else_stops(self):
        enoent = INIT_S1.split('\n')[2]
        cases = {
            'exit 0': (0, INIT_S1),
            'exit 1': (1, INIT_S1),
            'no gigalocker line': (5, INIT_S1.replace(GL_EXISTS, 'Gigalocker file (/private/xarts/OTHER.gl) exists')),
            'not completed': (5, INIT_S1.replace('Gigalocker initialization completed', 'Gigalocker initialization')),
            'no preboot failure': (5, INIT_S1.replace(enoent + '\n', '')),
            'other errno': (5, INIT_S1.replace('No such file or directory(2)', 'Permission denied(13)')),
            'other file': (5, INIT_S1.replace('sep-firmware.img4', 'sep-firmware.im4p')),
            'other folder': (5, INIT_S1.replace('/private/preboot/D21E5FAD', '/private/preboot/../D21E5FAD')),
            'lower-case hex': (5, INIT_S1.replace('D21E5FAD36B11763981856231181B83AA78D863E',
                                                   'd21e5fad36b11763981856231181b83aa78d863e')),
            'not a line start': (5, INIT_S1.replace(enoent, 'x ' + enoent)),
            'trailing text': (5, INIT_S1.replace('directory(2)\n', 'directory(2) but loaded\n')),
            'preloaded': (5, INIT_S1 + 'init_data_protection: SEP firmware preloaded\n'),
            'gigalocker failed': (5, INIT_S1 + 'Failed to initialize gigalocker\n'),
            'xART unsupported': (5, INIT_S1 + 'xART is not supported\n'),
            'skipped load': (5, INIT_S1 + 'Skipping SEP firmware load\n'),
            'timeout': (5, INIT_S1 + 'Timeout trying to connect\n'),
        }
        for name, (rc, out) in cases.items():
            self.assertNotEqual(self.verdict(rc, out), 'GO', name)




class KeybagProgramSourceTests(unittest.TestCase):
    """plusra1n-keybag.c: a no-op without its boot-arg, every S2 gate before anything else, and (in this build) no
    keybag-changing call at all."""
    source = (ROOT / 'tools/ios17-boot/plusra1n-keybag.c').read_text()

    def code(self):
        return re.sub(r'/\*.*?\*/', '', self.source, flags=re.S)

    def test_without_the_boot_arg_it_writes_nothing(self):
        main = self.code()[self.code().index('int main(void)'):]
        gate = main.index('boot_arg_present(GATE_ARG)')
        self.assertLess(gate, main.index('open(LOG'))
        self.assertIn('if (!boot_arg_present(GATE_ARG)) return 0;', main)

    def test_gates_in_order_and_refuses_after_them(self):
        main = self.code()[self.code().index('int main(void)'):]
        order = [main.index(k) for k in ('var_is_tmpfs()', 'AKS_FAST_FAIL', 'NOEFF_PROPERTY', '"sep-endpoint,sks"',
                                         'keystore_attached()', 'SYSTEMBAG')]
        self.assertEqual(order, sorted(order))
        self.assertTrue(main.rstrip().rstrip('}').rstrip().endswith('return stop("the keybag creation step is not '
                                                                     'built into this version yet");'))

    def test_no_keybag_changing_call_yet(self):
        code = re.sub(r'"(?:[^"\\\n]|\\.)*"', '""', self.code())          # calls only: messages may name things
        for forbidden in ('MKB', 'aks_', 'dlopen', 'posix_spawn', 'nvram', 'Effaceable', 'unlink(', 'rename('):
            self.assertNotIn(forbidden, code, forbidden)

    def test_registered_as_a_boot_program_with_its_switch(self):
        self.assertEqual(boot17.F0_TASKS['keybag'], boot17.KEYBAG_PROGRAM)
        self.assertIn('plusra1n-keybag', boot17.PROGRAMS)
        self.assertIn(f'#define GATE_ARG "{boot17.SEP_STAGE_ARGS["keybag"][-1]}"', self.source)
        self.assertIn(f'#define AKS_FAST_FAIL "{boot17.AKS_FAST_FAIL_ARG}"', self.source)
        sep = (ROOT / 'tools/ios17-boot/plusra1n-sep.c').read_text()
        marker = re.search(r'#define SEP_UP "([^"]+)"', self.source).group(1)
        marks = re.search(r'#define MARKS "([^"]+)"', sep).group(1)
        written = marks + re.search(r'#define SEP_UP MARKS "([^"]+)"', sep).group(1)
        self.assertEqual(written, marker)                        # the marker plusra1n-sep writes is the one read here
        self.assertNotIn('/var/run/', marker)                    # the stock dirs_cleaner boot task wipes /var/run

KLOG_GOOD = """
[ 70.1]: nx_mount:1617: disk1 checkpoint search: largest xid 3468, best xid 3468 @ 57
[ 70.2]: nx_mount:1632: disk1 hibernate-lock mount, mount r/o
[ 80.1]: nx_mount:1617: disk3 checkpoint search: largest xid 2, best xid 2 @ 1
[ 81.0]: void AppleSEPManager::_notifyOSActiveGated(): SEP/OS is alive
[ 81.1]: apfs_rawdev_create:704: disk3s1 Enable bypass mode on inode 16 on xART@disk3 as 2.0, tidemark 1820
[ 81.2]: void AppleSEPXART::_handle_sep_driven_msg(XARTMessage *): Fetched SEP-xART with CRC: 0xc991
[ 82.0]: AppleSEPKeyStore:6175:0: negotiated to ipc header theirs:v2, ours:v2 -> negotiated:v2
"""
MOUNTS_GOOD = """/dev/disk1s8 on / (apfs, sealed, local, read-only, journaled)
tmpfs on /private/var (tmpfs, local, nodev, nosuid)
/dev/disk3s1 on /private/xarts (apfs, local, nodev, nosuid, journaled)
"""
HDIX_GOOD = """  |   "BSD Name" = "disk2"
      |   "BSD Name" = "disk3"
          |   "BSD Name" = "disk3s1"
"""
ROLES_GOOD = "/dev/disk1s3 xART\n/dev/disk1s8 System\n/dev/disk3s1 xART\n"


class SepBootFindingsTests(unittest.TestCase):
    def test_good_boot_has_no_alarm(self):
        found = ios17_tests.sep_boot_findings(KLOG_GOOD, MOUNTS_GOOD, HDIX_GOOD, ROLES_GOOD)
        self.assertEqual(found['alarms'], [])
        self.assertTrue(found['sep_alive'] and found['aks_negotiated'])
        self.assertEqual(found['hibernate_locked'], ['disk1'])
        self.assertEqual(found['ram_volumes'], ['disk3s1'])

    def test_real_xart_mounted_is_an_alarm(self):
        mounts = MOUNTS_GOOD + '/dev/disk1s3 on /mnt7 (apfs, local, read-only)\n'
        found = ios17_tests.sep_boot_findings(KLOG_GOOD, mounts, HDIX_GOOD, ROLES_GOOD)
        self.assertTrue(any('disk1s3' in a for a in found['alarms']))

    def test_bypass_on_nvme_is_an_alarm(self):
        log = KLOG_GOOD.replace('disk3s1 Enable bypass', 'disk1s3 Enable bypass')
        found = ios17_tests.sep_boot_findings(log, MOUNTS_GOOD, HDIX_GOOD, ROLES_GOOD)
        self.assertTrue(any('bypass on disk1s3' in a for a in found['alarms']))

    def test_missing_h6_or_ram_forced_read_only_or_xid_moved(self):
        found = ios17_tests.sep_boot_findings(KLOG_GOOD.replace('hibernate-lock', 'x'), MOUNTS_GOOD, HDIX_GOOD, ROLES_GOOD)
        self.assertTrue(any('H6' in a for a in found['alarms']))
        log = KLOG_GOOD + '[ 80.2]: nx_mount:1632: disk3 hibernate-lock mount, mount r/o\n'
        self.assertTrue(any('H6R' in a for a in ios17_tests.sep_boot_findings(log, MOUNTS_GOOD, HDIX_GOOD, ROLES_GOOD)['alarms']))
        log = KLOG_GOOD.replace('largest xid 3468', f'largest xid {ios17_tests.NVME_XID_BASELINE + 1}')
        self.assertTrue(any('baseline' in a for a in ios17_tests.sep_boot_findings(log, MOUNTS_GOOD, HDIX_GOOD, ROLES_GOOD)['alarms']))

    def test_rw_update_refusal_on_ram_and_foreign_external_device_are_alarms(self):
        log = KLOG_GOOD + '[ 80.3]: nx_rw_update:2129: disk3 hibernate unlock mode: r/w update not allowed\n'
        self.assertTrue(any('2129' in a for a in ios17_tests.sep_boot_findings(log, MOUNTS_GOOD, HDIX_GOOD, ROLES_GOOD)['alarms']))
        log = KLOG_GOOD + '[ 76.8]: nx_rw_update:2129: disk1 hibernate unlock mode: r/w update not allowed\n'
        self.assertEqual(ios17_tests.sep_boot_findings(log, MOUNTS_GOOD, HDIX_GOOD, ROLES_GOOD)['alarms'], [])
        ok = KLOG_GOOD + '[ 80.0]: dev_init:306: disk3 device_handle block size 4096 block count 8192 features 0 external\n'
        self.assertEqual(ios17_tests.sep_boot_findings(ok, MOUNTS_GOOD, HDIX_GOOD, ROLES_GOOD)['alarms'], [])
        bad = KLOG_GOOD + '[ 80.0]: dev_init:306: disk4 device_handle block size 4096 block count 8192 features 0 external\n'
        self.assertTrue(any('disk4' in a for a in ios17_tests.sep_boot_findings(bad, MOUNTS_GOOD, HDIX_GOOD, ROLES_GOOD)['alarms']))

    def test_read_only_xarts_and_effaceable_lines_are_alarms(self):
        mounts = MOUNTS_GOOD.replace('(apfs, local, nodev, nosuid, journaled)', '(apfs, local, read-only, journaled)')
        self.assertTrue(ios17_tests.sep_boot_findings(KLOG_GOOD, mounts, HDIX_GOOD, ROLES_GOOD)['alarms'])
        log = KLOG_GOOD + '[ 90.0]: AppleKeyStore: D-key effaceable locker does not exist\n'
        self.assertTrue(ios17_tests.sep_boot_findings(log, MOUNTS_GOOD, HDIX_GOOD, ROLES_GOOD)['alarms'])


if __name__ == '__main__':
    unittest.main()
