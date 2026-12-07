import plistlib
import unittest

from plusra1n import boot17
from plusra1n.core import PortError


def config(extra_tasks=()):
    boot = {name: {'Program': '/usr/libexec/x', 'ProgramArguments': ['x', '--y'], 'RequireSuccess': True}
            for name in boot17.F0_TASKS}
    boot['data-protection']['CSIdentityOverride'] = 'com.apple.seputil'     # as in the stock 17.7.11 list
    boot['fips'] = {'Program': '/usr/libexec/cc_fips_test', 'RequireSuccess': True}
    boot['usermanagerd'] = {'ProgramArguments': ['/usr/libexec/usermanagerd', '--init'], 'AllowCrash': True}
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
        self.assertNotIn(b'<!--', patched)                 # padding is plain whitespace, as between stock tags
        self.assertTrue(patched.endswith(b' </plist>\n'))
        plist = plistlib.loads(patched)
        self.assertEqual(plist['Boot']['mount-phase-1']['Program'], boot17.EARLYBOOT)
        self.assertEqual(plist['Boot']['keybag']['ProgramArguments'], ['plusra1n-noop'])
        self.assertTrue(plist['Boot']['keybag']['RequireSuccess'])
        self.assertEqual(plist['Boot']['fips']['Program'], '/usr/libexec/cc_fips_test')
        self.assertEqual(plist['Boot']['commit-boot-mode'], {'Block': 'commit-boot-mode', 'PerformAlways': True})

    def test_launchd_expects_the_identity_each_replacement_is_signed_with(self):
        # launchd 17 panics ("code signing identity mismatch for a boot-task") unless the spawned program's identifier
        # equals CSIdentityOverride, else com.apple.<basename>. Our programs are signed com.plusra1n.<basename>.
        plist = plistlib.loads(boot17.patch_config(config()))
        for name, program in boot17.F0_TASKS.items():
            task = plist['Boot'][name]
            self.assertEqual(boot17.expected_identity(task), boot17.program_identifier(program), name)
            self.assertEqual(task['CSIdentityOverride'], 'com.plusra1n.' + program.rsplit('/', 1)[1])
        self.assertEqual(plist['Boot']['data-protection']['CSIdentityOverride'], 'com.plusra1n.plusra1n-noop')
        self.assertNotIn('CSIdentityOverride', plist['Boot']['fips'])     # untouched tasks keep Apple's rule

    def test_expected_identity_rule(self):
        self.assertEqual(boot17.expected_identity({'Program': '/sbin/fsck'}), 'com.apple.fsck')
        self.assertEqual(boot17.expected_identity({'ProgramArguments': ['/usr/libexec/usermanagerd', '--init']}),
                         'com.apple.usermanagerd')
        self.assertEqual(boot17.expected_identity({'Program': '/usr/libexec/init_data_protection',
                                                   'CSIdentityOverride': 'com.apple.seputil'}), 'com.apple.seputil')
        self.assertEqual(boot17.program_identifier(boot17.NOOP), 'com.plusra1n.plusra1n-noop')
        self.assertEqual(boot17.program_identifier('plusra1n-earlyboot'), 'com.plusra1n.plusra1n-earlyboot')

    def test_build_programs_signs_with_program_identifier(self):
        from pathlib import Path
        src = Path(__file__).resolve().parents[1].joinpath('src/plusra1n/boot17.py').read_text()
        self.assertIn("sign(project, binary, program_identifier(name)", src)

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

    def test_storage_boot_requires_gpu_and_display(self):
        # 28-gpudisp: the storage-boot kernel must carry the GPU (with shims) and display d5b stacks.
        from plusra1n import boot17
        from pathlib import Path
        src = Path(__file__).resolve().parents[1].joinpath('src/plusra1n/boot17.py').read_text()
        self.assertEqual(boot17.STORAGE_DISPLAY, 'd5b')
        self.assertIn("(kstage.get('gpu') or {}).get('shims')", src)
        self.assertIn("(kstage.get('display') or {}).get('variant') == STORAGE_DISPLAY", src)

    # F2 (2026-12-07): the storage boot never appeared on USB. The kernel only enumerates once userspace sets a USB
    # description; on stock iOS 17 configd does that after lockdownd, guarded by an entitlement only configd has.
    def test_usb_program_is_built_with_the_setdescription_entitlement(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        self.assertEqual(boot17.PROGRAMS['plusra1n-usb'], 'usb-entitlements.plist')
        self.assertEqual(boot17.PROGRAMS['plusra1n-noop'], 'entitlements.plist')        # noop cdhash unchanged
        self.assertEqual(boot17.PROGRAMS['plusra1n-earlyboot'], 'entitlements.plist')
        tools = root / 'tools/ios17-boot'
        usb = plistlib.loads((tools / 'usb-entitlements.plist').read_bytes())
        self.assertIs(usb.get('com.apple.private.usbdevice.setdescription'), True)
        self.assertIs(usb.get('platform-application'), True)
        shared = plistlib.loads((tools / 'entitlements.plist').read_bytes())
        self.assertNotIn('com.apple.private.usbdevice.setdescription', shared)
        for name in boot17.PROGRAMS:
            self.assertTrue((tools / f'{name}.c').is_file(), name)

    def test_usb_program_does_what_restored_external_did_and_writes_only_ram(self):
        from pathlib import Path
        source = Path(__file__).resolve().parents[1].joinpath('tools/ios17-boot/plusra1n-usb.c').read_text()
        for symbol in ('"IOUSBDeviceControllerCreate"', '"IOUSBDeviceDescriptionCreateWithType"',
                       '"IOUSBDeviceDescriptionSetSerialString"', '"IOUSBDeviceControllerSetDescription"'):
            self.assertIn(symbol, source)
        self.assertIn('#define DESCRIPTION_TYPE "standardMuxOnly"', source)
        self.assertIn('#define SERIAL "plusra1n-ios17"', source)
        self.assertIn('/System/Library/Frameworks/IOKit.framework/Versions/A/IOKit', source)
        self.assertNotIn('ForceOffBus', source)             # one variable: only what the working ramdisks did
        for forbidden in ('nvram', 'mount', 'unlink', '/private/var/mobile', '/dev/disk', '/dev/rdisk'):
            self.assertNotIn(forbidden, source.lower().replace('/private/var/run/plusra1n-usb.log', ''))

    def test_earlyboot_starts_dropbear_then_the_usb_program(self):
        from pathlib import Path
        source = Path(__file__).resolve().parents[1].joinpath('tools/ios17-boot/plusra1n-earlyboot.c').read_text()
        dropbear = source.index('detach("/usr/local/bin/dropbear"')
        usb = source.index('detach("/usr/local/bin/plusra1n-usb"')
        self.assertLess(dropbear, usb)                      # SSH listens before the phone shows up on USB
        self.assertIn('POSIX_SPAWN_SETSID', source)

    def test_earlyboot_creates_the_container_directories_pkd_and_lsd_need(self):
        from pathlib import Path
        source = Path(__file__).resolve().parents[1].joinpath('tools/ios17-boot/plusra1n-earlyboot.c').read_text()
        for path in ('"containers"', '"containers/Data"', '"containers/Data/InternalDaemon"',
                     '"containers/Data/PluginKitPlugin"', '"mobile"', '"mobile/Containers"', '"mobile/Containers/Data"',
                     '"mobile/Containers/Data/System"'):
            self.assertIn(path, source)                     # F4: pkd/lsd abort without these on a RAM /private/var
        # Parents before children: mkdirat only makes the last component.
        self.assertLess(source.index('"containers/Data"'), source.index('"containers/Data/InternalDaemon"'))
        self.assertLess(source.index('{"mobile",'), source.index('"mobile/Containers"'))
        self.assertLess(source.index('"mobile/Containers"'), source.index('"mobile/Containers/Data/System"'))
        # The mobile/ rows take the owner of the skeleton's own /private/var/mobile rather than a guessed uid.
        self.assertIn('fstatat(var, "mobile", &mobile, AT_SYMLINK_NOFOLLOW)', source)
        # The owner/mode is applied only to a directory this program created, so the skeleton's own /var/mobile stands.
        self.assertIn('if (mkdirat(var, containers[i].path, containers[i].mode) != 0) continue;', source)
        # Created after the tmpfs skeleton copy, while the /private/var handle is open.
        self.assertLess(source.index('made_containers = make_containers(var)'), source.index('close(var)'))

    def test_install_patches_asks_before_writing_and_the_app_has_both_ios17_steps(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        source = root.joinpath('src/plusra1n/install17.py').read_text()
        body = source[source.index('def install_patches17'):source.index('def check17')]
        # The question comes before anything is built or uploaded to the phone.
        self.assertLess(body.index("'INSTALL IOS17 BOOT PROGRAMS'"), body.index('build_storage_payload('))
        self.assertLess(body.index("'INSTALL IOS17 BOOT PROGRAMS'"), body.index('ssh.upload('))
        models = root.joinpath('app/Sources/Plusra1n/Models.swift').read_text()
        install = models[models.index('id: "21H461-full-install"'):models.index('id: "21H461-full",')]
        self.assertIn('engineBuild: "20H392", bootCommand: ["boot", "ios16-sshrd"]', install)
        self.assertLess(install.index('["install17", "check"]'), install.index('["install17", "patches"]'))
        full = models[models.index('id: "21H461-full",'):models.index('id: "21H461-sshrd"')]
        self.assertIn('status: .testing', full)
        self.assertIn('bootCommand: ["boot", "ios17"]', full)
        self.assertLess(full.index('["build", "ios17", "--replace"]'), full.index('["boot", "ios17", "--plan"]'))
        prompts = root.joinpath('app/Sources/Plusra1n/Views/PromptSheet.swift').read_text()
        self.assertIn('case "INSTALL IOS17 BOOT PROGRAMS"', prompts)

    def test_system_check_reads_crash_loops_from_launchd_lines_and_crash_reports(self):
        from plusra1n import ios17_tests as t
        lines = [
            '2026-12-07 13:36:01 (com.apple.pluginkit.pkd [91]): exited due to SIGABRT | sent by pkd[91], ran for 40ms',
            '2026-12-07 13:36:41 (com.apple.pluginkit.pkd [140]): exited due to SIGABRT | sent by pkd[140]',
            '2026-12-07 13:36:05 (com.apple.lsd [95]): exited due to SIGABRT',
            '2026-12-07 13:36:10 (com.apple.SpringBoard [176]): Successfully spawned SpringBoard[176] because ipc',
            '2026-12-07 13:36:12 (com.apple.backboardd [67]): service state: running',
            '2026-12-07 13:36:15 (com.apple.containermanagerd [50]): exited with exit code: 0',
        ]
        found = t.tally_exits(lines)
        self.assertEqual(found['pkd']['exits'], 2)
        self.assertEqual(found['pkd']['signals'], {'SIGABRT': 2})
        self.assertEqual(found['lsd']['exits'], 1)
        self.assertEqual(found['SpringBoard']['exits'], 0)
        self.assertEqual(found['SpringBoard']['pids'], ['176'])
        self.assertEqual(found['backboardd']['exits'], 0)
        self.assertEqual(found['containermanagerd']['exits'], 1)
        self.assertNotIn('91', found['lsd']['pids'])
        counts = t.tally_crash_reports(['pkd-2026-12-07-133601.ips', 'pkd-2026-12-07-133641.ips',
                                        'lsd-2026-12-07-133605.ips', 'Retired', 'notes.txt'])
        self.assertEqual(counts, {'pkd': 2, 'lsd': 1})

    def test_system_check_is_read_only_and_runs_after_the_storage_boot(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        source = root.joinpath('src/plusra1n/ios17_tests.py').read_text()
        body = source[source.index('def system_check'):]
        for forbidden in ('rm ', 'mv ', 'mount', 'nvram', '>', 'tmpfs', 'push(', 'kill'):
            self.assertNotIn(forbidden, body.replace('2>/dev/null', ''), forbidden)   # only errors are discarded
        models = root.joinpath('app/Sources/Plusra1n/Models.swift').read_text()
        full = models[models.index('id: "21H461-full",'):models.index('id: "21H461-sshrd"')]
        self.assertIn('after: [EngineCall(build: "20B82", arguments: ["ios17-test", "system"])]', full)

    def test_console_helper_falls_back_to_ram_var_only_when_it_is_tmpfs(self):
        from plusra1n import phone_console as c
        script = c.push_script()
        self.assertIn(c.RAM_VAR_COPY, c.HELPER_PATHS)
        self.assertTrue(c.RAM_VAR_COPY.startswith('/private/var/'))
        # /mnt9 first (ramdisks), then /private/var only if it is a tmpfs (iOS 17 storage boot), else nothing at all.
        self.assertLess(script.index(c.OWN_COPY), script.index(c.RAM_VAR_COPY))
        self.assertIn('elif mount | grep -q " /private/var (tmpfs"', script)
        self.assertIn('else echo NOWHERE; exit 0; fi', script)

    def test_install_sets_owner_and_mode_on_every_program(self):
        from pathlib import Path
        source = Path(__file__).resolve().parents[1].joinpath('src/plusra1n/install17.py').read_text()
        self.assertIn("for name in PROGRAMS", source)
        self.assertIn('chown root:wheel {TARGET}/sbin/launchd {programs}', source)
        self.assertIn('chmod 755 {TARGET}/sbin/launchd {programs}', source)


if __name__ == '__main__':
    unittest.main()
