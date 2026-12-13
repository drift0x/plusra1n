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
    def test_sep_stages_get_the_larger_ram_var_once(self):
        for stage in ('sep', 'keybag'):
            words = boot17.storage_boot_args(project(), stage).split()
            self.assertEqual(words.count(boot17.VAR_SIZE_ARG), 1, stage)
            boot17.require_sep_stage_args(' '.join(words), stage)
        self.assertNotIn(boot17.VAR_SIZE_ARG, boot17.storage_boot_args(project(), None))
        with self.assertRaises(Exception):
            boot17.require_sep_stage_args(boot17.storage_boot_args(project(), 'sep') + ' plusra1n-varsize=512', 'sep')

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
                                   '/usr/libexec/init_data_protection', '/usr/libexec/seputil', '/usr/sbin/spindump'})
        # spindump only as hang evidence, once, after a step hit its time limit (never from itself)
        code = self.code()
        evidence = code[code.index('static void hang_evidence('):code.index('static int run(const char *path, char '
                                                                              '*const argv[], int seconds)\n{')]
        self.assertIn('run("/usr/sbin/spindump"', evidence)
        self.assertEqual(code.count('run("/usr/sbin/spindump"'), 1)
        self.assertIn('if (taken++) return;', evidence)
        self.assertIn('if (strcmp(path, "/usr/sbin/spindump")) hang_evidence(path);', code)

    def test_sep_manager_must_be_matched_before_the_booted_gate(self):
        code = self.code()
        main = code[code.index('int main(void)'):]
        self.assertLess(main.index('if (!sep_manager_matched()) return stop('),
                        main.index('if (sep_booted()) return stop("AppleSEPManager already'))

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
        self.assertIn("found = sep_boot_findings(early + '\\n' + kernel_log, mounts, hdix, roles, noeff=noeff_live)",
                      text)
        self.assertIn("found['alarms'] += nvram_findings(saved['nvram'])", text)
        self.assertIn("found['alarms'] += sep_stage_findings(bootargs,", text)
        self.assertNotRegex(text, r'nvram (?!-p)')                         # NVRAM is only ever read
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
    """plusra1n-keybag.c: a no-op without its boot-arg; every S2 gate before any AKS call; exactly one keybag-changing
    call (MKBKeyBagCreateSystem(NULL, "/private/var")) in a watched child; no unlock, passcode, NVRAM or Effaceable."""
    source = (ROOT / 'tools/ios17-boot/plusra1n-keybag.c').read_text()

    def code(self):
        return re.sub(r'/\*.*?\*/', '', self.source, flags=re.S)

    def calls(self):
        return re.sub(r'"(?:[^"\\\n]|\\.)*"', '""', self.code())          # calls only: messages may name things

    def body(self, name):
        code = self.code()
        start = code.index(name)
        nxt = re.search(r'\n(?:static |int main)', code[start + 1:])
        return code[start:start + 1 + nxt.start()] if nxt else code[start:]

    def test_without_the_boot_arg_it_writes_nothing(self):
        main = self.body('int main(int argc')
        self.assertIn('if (!boot_arg_present(GATE_ARG)) return 0;', main)
        self.assertLess(main.index('boot_arg_present(GATE_ARG)'), main.index('open(LOG'))

    def test_gates_in_order(self):
        gates = self.body('static const char *gates(void)')
        conditions = ('if (getuid() != 0) return', 'strcmp(fs.f_fstypename, "tmpfs")) return',
                      'if (fs.f_flags & MNT_CPROTECT) return', 'if (boot_arg_present(AKS_FAST_FAIL)) return',
                      'if (boot_arg_present(SHARED_DATAVOLUME)) return',
                      'int noeff = dt_property("IODeviceTree:/defaults", NOEFF_PROPERTY);', 'if (noeff == 0) return',
                      'int eapfs = dt_property("IODeviceTree:/filesystems", "e-apfs");', 'if (eapfs > 0) return',
                      'if (service_of_class("AppleEffaceableStorage")) return',
                      'const char *aks = aks_ready_refusal(', 'if (aks) return aks;', 'if (exists(SYSTEMBAG)) return',
                      'if (exists(SYSTEMBAG_WRITING)) return', 'if (exists(USERBAG)) return', 'return NULL;')
        for c in conditions:
            self.assertEqual(gates.count(c), 1, c)
        order = [gates.index(c) for c in conditions]
        self.assertEqual(order, sorted(order))
        self.assertIn('if (noeff < 0) return', gates)                    # strict: the node must open
        self.assertIn('if (eapfs < 0) return', gates)

    def test_every_aks_call_is_in_the_child_after_its_own_gates(self):
        calls = self.calls()
        child = self.body('static int create_child(void)')
        for name in ('dlopen(', 'create_system(', 'get_system(', 'lock_state(', 'since_boot(', 'get_lock('):
            self.assertNotIn(name, calls.replace(re.sub(r'"(?:[^"\\\n]|\\.)*"', '""', child), ''), name)
        order = [child.index(k) for k in ('gates()', 'dlopen(MKB', 'get_system(0, &handle)', 'AKS_NOT_FOUND',
                                          'create_system(NULL, VAR)')]
        self.assertEqual(order, sorted(order))
        self.assertEqual(child.count('create_system('), 1)
        self.assertIn('#define VAR "/private/var"', self.source)

    def test_no_unlock_passcode_nvram_or_effaceable_call(self):
        calls = self.calls()
        for forbidden in ('Unlock', 'unlock_', 'Passcode', 'passcode', 'CreateSystemUnwrapped', 'bootstrap',
                          'setupallowlist', 'obliterat', 'nvram', 'IORegistryEntrySetCFProperty', 'Blastable',
                          'Effaceable', 'keybagd', 'escrow', 'stash', 'rename(', 'fork('):
            self.assertNotIn(forbidden, calls, forbidden)
        self.assertEqual(sorted(set(re.findall(r'dlsym\(\w+, "(\w+)"\)', self.code()))),
                         sorted(['MKBKeyBagCreateSystem', 'MKBGetDeviceLockState', 'MKBDeviceUnlockedSinceBoot',
                                 'aks_get_system', 'aks_get_lock_state']))
        self.assertEqual(re.findall(r'unlink\((\w+)\)', calls), ['FSYNC_PROBE'])

    def test_watchdog_respawns_itself_and_never_waits_forever(self):
        main = self.body('int main(int argc')
        self.assertIn('posix_spawn(&pid, SELF,', main)
        self.assertIn(f'#define SELF "{boot17.KEYBAG_PROGRAM}"', self.source)
        self.assertIn('WNOHANG', main)
        self.assertIn('#define WATCHDOG_SECONDS 30', self.source)
        self.assertIn('outcome UNKNOWN', self.source)
        self.assertLess(main.index('gates()'), main.index('posix_spawn'))

    def test_lock_state_reading(self):
        child = self.body('static int create_child(void)')
        self.assertIn('lock < 0 ? "FAILURE', child)                       # a negative MKB value is an error
        self.assertIn('return rc == 0 && after == 0 && lock == 3 ? 0 : 1;', child)

    def test_records_outside_var_run(self):
        for name in ('LOG', 'RESULT'):
            path = re.search(rf'#define {name} VAR "([^"]+)"', self.source).group(1)
            self.assertTrue(path.startswith('/log/'), name)

    def test_entitlements_add_only_keystore_device(self):
        import plistlib
        self.assertEqual(boot17.PROGRAMS['plusra1n-keybag'], 'keybag-entitlements.plist')
        base = plistlib.loads((ROOT / 'tools/ios17-boot/entitlements.plist').read_bytes())
        keybag = plistlib.loads((ROOT / 'tools/ios17-boot/keybag-entitlements.plist').read_bytes())
        self.assertEqual(keybag, {**base, 'com.apple.keystore.device': True})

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

    # Route 1 'realkeybag' (78 sections 50-52): the same one create call, behind the inverse environment gates.
    def test_realkeybag_switch_matches_the_stage(self):
        self.assertIn(f'#define REALKEYBAG_ARG "{boot17.SEP_STAGE_ARGS["realkeybag"][-1]}"', self.source)
        self.assertEqual(boot17.SEP_STAGE_ARGS['realkeybag'][-2], 'plusra1n-keybag=1')   # GATE_ARG is set too

    def test_real_gates_only_behind_the_realkeybag_switch(self):
        chooser = self.body('static const char *keybag_gates(void)')
        self.assertIn('return boot_arg_present(REALKEYBAG_ARG) ? real_gates() : gates();', chooser)
        calls = self.calls()
        self.assertEqual(calls.count('real_gates()'), 1)              # only the chooser calls it
        self.assertEqual(calls.count('keybag_gates()'), 2)            # main and the child
        self.assertIn('keybag_gates()', self.body('static int create_child(void)'))

    def test_real_gates_require_the_real_environment_in_order(self):
        real = self.body('static const char *real_gates(void)')
        conditions = ('if (getuid() != 0) return', 'if (strcmp(rfs.f_fstypename, "apfs")) return',
                      'if (!(rfs.f_flags & MNT_CPROTECT)) return', 'if (boot_arg_present(AKS_FAST_FAIL)) return',
                      'if (boot_arg_present(SHARED_DATAVOLUME)) return', 'if (rnoeff < 0) return',
                      'if (rnoeff > 0) return', 'if (!service_of_class("AppleEffaceableStorage")) return',
                      'if (raks) return raks;', 'if (exists(SYSTEMBAG)) return REALKEYBAG_EXISTING;',
                      'if (exists(SYSTEMBAG_WRITING)) return', 'return NULL;')
        for c in conditions:
            self.assertEqual(real.count(c), 1, c)
        order = [real.index(c) for c in conditions]
        self.assertEqual(order, sorted(order))
        self.assertNotIn('tmpfs', self.calls_of(real))                  # never accepts the RAM tmpfs

    def calls_of(self, text):
        return re.sub(r'"(?:[^"\\\n]|\\.)*"', '""', text)

    def test_a_present_bag_is_a_later_boot_and_never_re_created(self):
        main = self.body('int main(int argc')
        skip = main.index('!strcmp(refused, REALKEYBAG_EXISTING)')
        self.assertLess(skip, main.index('return stop(refused)'))
        self.assertLess(skip, main.index('posix_spawn'))
        self.assertIn('return 0;', main[skip:main.index('return stop(refused)')])
        child = self.body('static int create_child(void)')
        self.assertEqual(child.count('create_system('), 1)              # the one create, shared by both stages
        self.assertLess(child.index('keybag_gates()'), child.index('create_system(NULL, VAR)'))

    def test_ram_gates_untouched_by_route1(self):
        gates = self.body('static const char *gates(void)')
        for absent in ('REALKEYBAG', 'rfs', 'rnoeff', '"apfs"'):
            self.assertNotIn(absent, gates, absent)


# E1 (plan 76 step 3c, no aks-endpoint=0), verbatim.
AKS_E1 = """[  890.188323]: AppleSEPKeyStore:3059:0: SEP timeout multiplier = 1
[  890.297102]: SEP EP 18 enabled
[  890.383060]: void CoreAnalyticsHub::handleNagTimerExpiry(IOTimerEventSource *)::751:messageClients of 2 available events
[  890.470733]: AppleSEPKeyStore:6175:0: negotiated to ipc header theirs:v2, ours:v2 -> negotiated:v2
[  890.596662]: AppleSEPKeyStore:6157:0: re-seeded prng with 97 bytes
"""
# S1 boot 3 (aks-endpoint=0 kept), verbatim.
AKS_S1 = """[   91.234789]: AppleSEPKeyStore:3023:121: SEP is not booted. AKS request is not processed
[   91.240753]: AppleSEPKeyStore:3129:121: sep_endpoint() failed to initialize
[   91.246554]: AppleSEPKeyStore:3239:121: no sks endpoint to send to
[   91.252242]: AppleSEPKeyStore:12195:121: operation failed (sel: 17 ret: e00002d8)
"""


class AksReadyRuleTests(unittest.TestCase):
    """tools/ios17-boot/aks-ready.h, compiled for the Mac: when plusra1n-sep writes "SEP UP" on S2 and when
    plusra1n-keybag may make its first AKS call."""

    def verdict(self, booted, service, nub, log):
        import shutil
        import subprocess
        if not shutil.which('clang'):
            self.skipTest('no clang')
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / 'rule.c'
            src.write_text('#include <stdio.h>\n#include <stdlib.h>\n#include "aks-ready.h"\n'
                           'int main(int c, char **v) { static char b[65536]; size_t n = fread(b, 1, sizeof b - 1, stdin);'
                           ' b[n] = 0; const char *r = aks_ready_refusal(atoi(v[1]), atoi(v[2]), atoi(v[3]), b);'
                           ' puts(r ? r : "READY"); return 0; }\n')
            subprocess.run(['clang', '-Wall', '-Werror', '-I', str(ROOT / 'tools/ios17-boot'), '-o',
                            str(Path(tmp) / 'rule'), str(src)], check=True, capture_output=True)
            return subprocess.run([str(Path(tmp) / 'rule'), str(booted), str(service), str(nub)], input=log,
                                  capture_output=True, text=True, check=True).stdout.strip()

    def test_e1_is_ready(self):
        self.assertEqual(self.verdict(1, 1, 1, AKS_E1), 'READY')
        self.assertEqual(self.verdict(1, 1, 1, KLOG_GOOD), 'READY')

    def test_s1_boot_3_is_not(self):
        self.assertIn('negotiation', self.verdict(1, 1, 1, AKS_S1))

    def test_each_missing_part_refuses(self):
        self.assertIn('sep-booted', self.verdict(0, 1, 1, AKS_E1))
        self.assertIn('AppleKeyStore service', self.verdict(1, 0, 1, AKS_E1))
        self.assertIn('sep-endpoint,sks', self.verdict(1, 1, 0, AKS_E1))
        line = AKS_E1.splitlines()[3]
        cases = {
            'version 0': line.replace('negotiated:v2', 'negotiated:v0'),
            'no result': line.replace(' -> negotiated:v2', ''),
            'other sender': line.replace('AppleSEPKeyStore:', 'AppleKeyStoreTest:'),
            'split over two lines': line.replace(' -> ', '\n -> '),
            'result before the header': '[1]: AppleSEPKeyStore:1:0: -> negotiated:v2 negotiated to ipc header',
            'empty': '',
        }
        for name, log in cases.items():
            self.assertNotEqual(self.verdict(1, 1, 1, log + '\n'), 'READY', name)

    def test_both_programs_use_the_rule_and_the_real_class(self):
        for name in ('plusra1n-sep.c', 'plusra1n-keybag.c'):
            src = (ROOT / 'tools/ios17-boot' / name).read_text()
            self.assertIn('#include "aks-ready.h"', src, name)
            self.assertIn('aks_ready_refusal(sep_booted(),', src, name)
            code = re.sub(r'/\*.*?\*/', '', src, flags=re.S)
            self.assertNotIn('IOServiceMatching("AppleSEPKeyStore")', code, name)
        rule = (ROOT / 'tools/ios17-boot/aks-ready.h').read_text()
        self.assertIn('#define AKS_SERVICE_CLASS "AppleKeyStore"', rule)

    def test_sep_step7_follows_the_stage(self):
        src = re.sub(r'/\*.*?\*/', '', (ROOT / 'tools/ios17-boot/plusra1n-sep.c').read_text(), flags=re.S)
        step = src[src.index('if (boot_arg_present(AKS_FAST_FAIL)) {'):]
        s1, s2 = step.split('const char *aks_why', 1)
        self.assertIn('sep_booted()', s1)
        self.assertIn('mark_up("sep\\n")', s1)
        self.assertNotIn('aks_ready_refusal', s1)
        self.assertIn('mark_up("sks\\n")', s2)
        self.assertIn(f'#define AKS_FAST_FAIL "{boot17.AKS_FAST_FAIL_ARG}"', src)


class NoEffaceableProfileTests(unittest.TestCase):
    def test_noeff_is_keybag_only_on_both_boards(self):
        import json
        specs = []
        for board in ('n66ap-21H461', 'n66map-21H461'):
            spec = json.loads((ROOT / f'profiles/targets/{board}/devicetree-patches.json').read_text())
            noeff = [p for p in spec['patches'] if p['id'] == boot17.NOEFF_PATCH]
            self.assertEqual(len(noeff), 1, board)
            p = noeff[0]
            self.assertEqual((p['kind'], p['node'], p['property'], p['sep_stages'], p['enabled']),
                             ('add-property', '/device-tree/defaults', 'no-effaceable-storage', ['keybag'], True))
            self.assertTrue(bytes.fromhex(p['value']))
            specs.append(noeff)
            for stage in (None, 'sep'):
                ids = [q['id'] for q in swap_patches(spec['patches'], pmu=True, touch_power=True, sep_stage=stage)]
                self.assertNotIn(boot17.NOEFF_PATCH, ids)
        self.assertEqual(specs[0], specs[1])

    def test_noeff_applies_to_a_defaults_node(self):
        import json
        import struct
        from plusra1n import devicetree
        spec = json.loads((ROOT / 'profiles/targets/n66ap-21H461/devicetree-patches.json').read_text())
        noeff = [p for p in spec['patches'] if p['id'] == boot17.NOEFF_PATCH]

        def node(props, children=()):
            out = struct.pack('<II', len(props), len(children))
            for k, v in props:
                out += k.encode().ljust(32, b'\0') + struct.pack('<I', len(v)) + v + b'\0' * (-len(v) % 4)
            return out + b''.join(children)
        blob = node([('name', b'device-tree\0')], [node([('name', b'defaults\0'), ('use-lwvm', b'\0\0\0\0')])])
        out = devicetree.apply_patches(blob, noeff)
        props = devicetree.find(devicetree.parse(out), '/device-tree/defaults')['props']
        self.assertEqual(props['no-effaceable-storage'], bytes.fromhex(noeff[0]['value']))
        with self.assertRaises(PortError):                         # never twice
            devicetree.apply_patches(out, noeff)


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



NVRAM_PHONE = ('fm-activation-locked\tNO\nboot-args\t\nauto-boot\ttrue\nfm-spstatus\t\n'
               'obliteration\thandle_message: Obliteration Complete%0a\nbootdelay\t0\n'
               'oblit-begins\tOblitType: ObliterateDataPartition. Reason: EACS-Settings\nbacklight-level\t1000\n')


class NvramWatchTests(unittest.TestCase):
    def test_baseline_is_quiet(self):
        self.assertEqual(ios17_tests.nvram_findings(NVRAM_PHONE), [])

    def test_each_watched_change_alarms(self):
        cases = {
            'auto-boot false': NVRAM_PHONE.replace('auto-boot\ttrue', 'auto-boot\tfalse'),
            'auto-boot gone': NVRAM_PHONE.replace('auto-boot\ttrue\n', ''),
            'obliteration changed': NVRAM_PHONE.replace('Obliteration Complete', 'Obliteration Started'),
            'oblit-begins changed': NVRAM_PHONE.replace('EACS-Settings', 'EraseInstall'),
        }
        for key in ios17_tests.NVRAM_MUST_BE_ABSENT:
            cases[key] = NVRAM_PHONE + f'{key}\tsomething\n'
        for name, text in cases.items():
            self.assertTrue(ios17_tests.nvram_findings(text), name)

    def test_unreadable_nvram_is_an_alarm(self):
        self.assertTrue(ios17_tests.nvram_findings(''))
        self.assertTrue(ios17_tests.nvram_findings('nvram: command not found\n'))


class SepStageFindingsTests(unittest.TestCase):
    S1 = 'rd=disk1s8 -v aks-endpoint=0 plusra1n-sep=1'
    S2 = 'rd=disk1s8 -v plusra1n-sep=1 plusra1n-keybag=1'

    def test_noeff_follows_the_stage(self):
        f = ios17_tests.sep_stage_findings
        self.assertEqual(f(self.S1, '0\n', '', ''), [])
        self.assertEqual(f(self.S2, '1\n', '', ''), [])
        self.assertTrue(f(self.S1, '1\n', '', ''))
        self.assertTrue(f(self.S2, '0\n', '', ''))
        self.assertTrue(f(self.S2, '', '', ''))

    def test_hang_and_unknown_outcome_alarm(self):
        f = ios17_tests.sep_stage_findings
        self.assertTrue(f(self.S2, '1', 'HANG: /sbin/mount_apfs hit its time limit; stackshot to x\n', ''))
        self.assertTrue(f(self.S2, '1', '/sbin/mount_apfs still running after 60 s; left running, not killed\n', ''))
        self.assertTrue(f(self.S2, '1', '', 'create step still running after 30 s (pid 9): outcome UNKNOWN. It may\n'))
        self.assertEqual(f(self.S2, '1', 'SEP UP: sep-booted, AppleKeyStore, sep-endpoint,sks and AKS negotiated\n',
                           'create step finished: exit 0\n'), [])

    def test_messages_match_the_programs(self):
        sep = (ROOT / 'tools/ios17-boot/plusra1n-sep.c').read_text()
        keybag = (ROOT / 'tools/ios17-boot/plusra1n-keybag.c').read_text()
        self.assertIn('say("HANG: %s hit its time limit', sep)
        self.assertIn('still running after %d s; left running, not killed', sep)
        self.assertIn('outcome UNKNOWN. It may still finish', keybag)
        self.assertIn('/private/var/log/plusra1n-keybag.result', ios17_tests.SEP_BOOT_LOGS)
        self.assertIn('#define RESULT VAR "/log/plusra1n-keybag.result"', keybag)


class KeybagStopLineTests(unittest.TestCase):
    def test_umd_recovery_and_effaceable_lines_alarm(self):
        for line in ('UMD:FATAL OTI LOAD ERROR', 'UMD:REBOOTING INTO RECOVERY MODE', 'FATAL:Entering RECOVERYMODE',
                     'APFSVolumeMigrateMediaKey Faled 5 PANIC!!', 'CALLING PANIC!!', 'storeWipeIDInfo',
                     'loadBlastableBytes', "Can't find EffaceableStorage kext!", 'FATAL KEYBAG ERROR',
                     'changeSystemSecret'):
            found = ios17_tests.sep_boot_findings(KLOG_GOOD + f'[ 95.0]: {line}\n', MOUNTS_GOOD, HDIX_GOOD, ROLES_GOOD)
            self.assertTrue(found['alarms'], line)

    def test_effaceable_roll_line_only_with_live_noeff(self):
        log = KLOG_GOOD + '[ 95.0]: Saving SystemBag with EFFACEABLE ROLL\n'
        self.assertTrue(ios17_tests.sep_boot_findings(log, MOUNTS_GOOD, HDIX_GOOD, ROLES_GOOD)['alarms'])
        self.assertEqual(ios17_tests.sep_boot_findings(log, MOUNTS_GOOD, HDIX_GOOD, ROLES_GOOD, noeff=True)['alarms'], [])
        worse = KLOG_GOOD + '[ 95.0]: Saving SystemBag with EFFACEABLE ROLL storeBlastableBytes\n'
        self.assertTrue(ios17_tests.sep_boot_findings(worse, MOUNTS_GOOD, HDIX_GOOD, ROLES_GOOD, noeff=True)['alarms'])


if __name__ == '__main__':
    unittest.main()
