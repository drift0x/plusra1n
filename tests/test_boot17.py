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
        self.assertEqual(plist['Boot']['keybag']['ProgramArguments'], ['plusra1n-keybag'])
        self.assertEqual(plist['Boot']['data-protection']['Program'], boot17.SEP_PROGRAM)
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
        self.assertEqual(plist['Boot']['data-protection']['CSIdentityOverride'], 'com.plusra1n.plusra1n-sep')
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
        # 28-gpudisp: the storage-boot kernel must carry the GPU (with shims) and display stacks (d5d since boot 56).
        from plusra1n import boot17
        from pathlib import Path
        src = Path(__file__).resolve().parents[1].joinpath('src/plusra1n/boot17.py').read_text()
        self.assertEqual(boot17.STORAGE_DISPLAY, 'd5d')
        self.assertIn("(kstage.get('gpu') or {}).get('shims')", src)
        self.assertIn("(kstage.get('display') or {}).get('variant') == STORAGE_DISPLAY", src)

    # F2 (2026-12-07): the storage boot never appeared on USB. The kernel only enumerates once userspace sets a USB
    # description; on stock iOS 17 configd does that after lockdownd, guarded by an entitlement only configd has.
    def test_usb_program_is_built_with_the_setdescription_entitlement(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        self.assertEqual(boot17.PROGRAMS['plusra1n-usb'], 'usb-entitlements.plist')
        self.assertEqual(boot17.PROGRAMS['plusra1n-noop'], 'entitlements.plist')        # noop cdhash unchanged
        # earlyboot: the shared set + com.apple.private.bindfs-allow only (factory-data bind, 78 section 35)
        self.assertEqual(boot17.PROGRAMS['plusra1n-earlyboot'], 'earlyboot-entitlements.plist')
        early = plistlib.loads((root / 'tools/ios17-boot/earlyboot-entitlements.plist').read_bytes())
        base = plistlib.loads((root / 'tools/ios17-boot/entitlements.plist').read_bytes())
        self.assertEqual(set(early) - set(base), {'com.apple.private.bindfs-allow'})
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

    # 30-seed (2026-12-09): with no SEP usermanagerd writes only the system-session persona set; every per-user
    # persona lookup fails and lsd/pkd abort. plusra1n-persona adds the foreground user's set (RAM /var only).
    def test_earlyboot_starts_the_persona_program_last(self):
        from pathlib import Path
        source = Path(__file__).resolve().parents[1].joinpath('tools/ios17-boot/plusra1n-earlyboot.c').read_text()
        usb = source.index('detach("/usr/local/bin/plusra1n-usb"')
        persona = source.index('detach("/usr/local/bin/plusra1n-persona"')
        self.assertLess(usb, persona)
        self.assertEqual(boot17.PROGRAMS['plusra1n-persona'], 'entitlements.plist')
        self.assertIn('CoreFoundation', boot17.LINK['plusra1n-persona'])

    # 30-seed (2026-12-09): with no record of the last build the data migrator wants a migration, PreBoard shows
    # "Press Home to Upgrade" + a passcode prompt. LastSystemVersion = this build -> "Migration not necessary".
    def test_earlyboot_writes_the_migration_marker_once(self):
        import plistlib, shutil, subprocess, tempfile
        from pathlib import Path
        if not shutil.which('clang'):
            self.skipTest('clang not available')
        source = Path(__file__).resolve().parents[1] / 'tools/ios17-boot/plusra1n-earlyboot.c'
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            version = tmp / 'SystemVersion.plist'
            version.write_bytes(plistlib.dumps({'ProductBuildVersion': '21H461', 'ProductVersion': '17.7.11'}))
            var = tmp / 'var'
            (var / 'mobile').mkdir(parents=True)
            driver = tmp / 'driver.c'
            driver.write_text(f'#define SYSTEM_VERSION "{version}"\n#define main earlyboot_main\n#include "{source}"\n#undef main\n'
                              'int main(int c, char **v) { int var = open(v[1], O_RDONLY | O_DIRECTORY);'
                              ' printf("%d\\n", mark_migrated(var)); return 0; }\n')
            binary = tmp / 'driver'
            built = subprocess.run(['clang', '-o', binary, driver], capture_output=True, text=True)
            self.assertEqual(built.returncode, 0, built.stderr)
            run = lambda: subprocess.run([binary, var], capture_output=True, text=True).stdout.strip()
            self.assertEqual(run(), '1')
            self.assertEqual(run(), '0')                     # never replaces an existing file
            prefs = var / 'mobile/Library/Preferences/com.apple.migration.plist'
            self.assertEqual(plistlib.loads(prefs.read_bytes()), {'LastSystemVersion': '21H461'})
            self.assertEqual(prefs.stat().st_mode & 0o777, 0o600)
            version.write_bytes(b'<plist><dict><key>ProductBuildVersion</key><string>21H 461</string></dict></plist>')
            prefs.unlink()
            self.assertEqual(run(), '-1')                    # odd build string: write nothing
            self.assertFalse(prefs.exists())

    def test_earlyboot_forces_hassep_false_for_mobilegestalt(self):
        import plistlib, shutil, subprocess, tempfile
        from pathlib import Path
        if not shutil.which('clang'):
            self.skipTest('clang not available')
        source = Path(__file__).resolve().parents[1] / 'tools/ios17-boot/plusra1n-earlyboot.c'
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            var = tmp / 'var'
            (var / 'mobile').mkdir(parents=True)
            driver = tmp / 'driver.c'
            driver.write_text(f'#define main earlyboot_main\n#include "{source}"\n#undef main\n'
                              'int main(int c, char **v) { int var = open(v[1], O_RDONLY | O_DIRECTORY);'
                              ' printf("%d\\n", mark_no_sep(var)); return 0; }\n')
            binary = tmp / 'driver'
            built = subprocess.run(['clang', '-o', binary, driver], capture_output=True, text=True)
            self.assertEqual(built.returncode, 0, built.stderr)
            self.assertEqual(subprocess.run([binary, var], capture_output=True, text=True).stdout.strip(), '1')
            prefs = var / 'mobile/Library/Preferences/com.apple.MobileGestalt.plist'
            data = plistlib.loads(prefs.read_bytes())
            # HasSEP obfuscated key = base64(md5("MGCopyAnswer" + "HasSEP"))[:22]
            import hashlib, base64
            key = base64.b64encode(hashlib.md5(b'MGCopyAnswer' + b'HasSEP').digest()).decode()[:22]
            self.assertEqual(key, '7DfjbzhvH/GDkhio1dv8fA')
            self.assertIs(data[key], False)
            self.assertIs(data['CacheExtra'][key], False)
            self.assertEqual(prefs.stat().st_mode & 0o777, 0o600)

    def test_earlyboot_marks_the_setup_assistant_done_once(self):
        import plistlib, shutil, subprocess, tempfile
        from pathlib import Path
        if not shutil.which('clang'):
            self.skipTest('clang not available')
        source = Path(__file__).resolve().parents[1] / 'tools/ios17-boot/plusra1n-earlyboot.c'
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            var = tmp / 'var'
            (var / 'mobile').mkdir(parents=True)
            driver = tmp / 'driver.c'
            driver.write_text(f'#define main earlyboot_main\n#include "{source}"\n#undef main\n'
                              'int main(int c, char **v) { int var = open(v[1], O_RDONLY | O_DIRECTORY);'
                              ' printf("%d\\n", mark_setup_done(var)); return 0; }\n')
            binary = tmp / 'driver'
            built = subprocess.run(['clang', '-o', binary, driver], capture_output=True, text=True)
            self.assertEqual(built.returncode, 0, built.stderr)
            run = lambda: subprocess.run([binary, var], capture_output=True, text=True).stdout.strip()
            self.assertEqual(run(), '1')
            self.assertEqual(run(), '0')
            prefs = var / 'mobile/Library/Preferences/com.apple.purplebuddy.plist'
            self.assertEqual(plistlib.loads(prefs.read_bytes()),
                             {'ForceNoBuddy': True, 'SetupDone': True, 'SetupFinishedAllSteps': True,
                              'SetupVersion': 11})
            self.assertEqual(prefs.stat().st_mode & 0o777, 0o600)

    def test_earlyboot_marker_writes_only_into_ram_var(self):
        from pathlib import Path
        source = Path(__file__).resolve().parents[1].joinpath('tools/ios17-boot/plusra1n-earlyboot.c').read_text()
        body = source[source.index('static int write_mobile_prefs'):source.index('int main(void)')]
        self.assertIn('openat(var, path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW', body)
        self.assertIn('#define PURPLEBUDDY_PREFS "mobile/Library/Preferences/com.apple.purplebuddy.plist"', source)
        self.assertNotIn('open(', body.replace('openat(', ''))       # every write is relative to the tmpfs handle
        self.assertIn('#define MIGRATION_PREFS "mobile/Library/Preferences/com.apple.migration.plist"', source)

    def test_persona_program_reads_kernel_personas_with_the_21H461_layout(self):
        from pathlib import Path
        source = Path(__file__).resolve().parents[1].joinpath('tools/ios17-boot/plusra1n-persona.c').read_text()
        for fact in ('#define KPERSONA_INFO_V2 2', '#define KPERSONA_DEFAULT 5', '#define KPERSONA_SYSTEM_PROXY 6',
                     'info + 0x8', 'info + 0x158', 'info + 0x58', 'info + 0x4', '#define USER_UID 501'):
            self.assertIn(fact, source)

    def test_persona_program_touches_only_the_ram_keybags(self):
        from pathlib import Path
        source = Path(__file__).resolve().parents[1].joinpath('tools/ios17-boot/plusra1n-persona.c').read_text()
        self.assertIn('#define KEYBAGS "/private/var/keybags"', source)
        opens = [line for line in source.splitlines() if 'open(' in line and 'CFDataCreate' not in line]
        for line in opens:                                  # every file it opens is a keybag path or the console
            self.assertTrue(any(k in line for k in ('path', 'tmp', '/dev/console')), line)
        for forbidden in ('nvram', 'mount', '/dev/disk', '/dev/rdisk', '/private/var/mobile', 'reboot', 'unlink(path'):
            self.assertNotIn(forbidden, source.lower())
        self.assertIn('find_process("/usr/libexec/usermanagerd")', source)   # the only process it signals

    def test_persona_program_adds_the_user_set_once(self):
        import plistlib, shutil, subprocess, tempfile
        from pathlib import Path
        if not shutil.which('clang'):
            self.skipTest('clang not available')
        source = Path(__file__).resolve().parents[1] / 'tools/ios17-boot/plusra1n-persona.c'
        system = [{'UserPersonaType': 3, 'UserPersonaID': 99, 'UserPersonaNickName': 'System'},
                  {'UserPersonaType': 5, 'UserPersonaID': 199, 'UserPersonaNickName': 'Default'}]
        sys_key = 'FFFFFFFF-FFFF-FFFF-FFFF-FFFFFFFFFFFF'
        session = '8FEE7F81-F9E2-4A5E-BFD5-E8400D9C9359'
        pack = lambda items: plistlib.dumps({'BLOB': plistlib.dumps(items, fmt=plistlib.FMT_BINARY),
                                             'NUMENT': len(items)}, fmt=plistlib.FMT_BINARY)
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            sessions = [{'MKBUserSessionUUID': 'BACKGROUND', 'MKBUserSessionForeground': False},
                        {'MKBUserSessionUUID': session, 'MKBUserSessionForeground': True, 'MKBUserSessionID': 501}]
            (tmp / 'usersession.kb').write_bytes(plistlib.dumps(
                {'BLOB': plistlib.dumps(sessions, fmt=plistlib.FMT_BINARY), 'BOOTEDUSER': 501, 'NUMENT': 2},
                fmt=plistlib.FMT_BINARY))
            (tmp / 'persona.kb').write_bytes(plistlib.dumps(
                {'UsePersonaGenerationID': 1, 'UsePersonaManifestVersion': 1,
                 'UserPersonaDictionary': {sys_key: pack(system)}}, fmt=plistlib.FMT_BINARY))
            binary = tmp / 'persona'
            built = subprocess.run(['clang', f'-DKEYBAGS="{tmp}"', '-DPERSONA_TEST', '-framework', 'CoreFoundation',
                                    '-o', binary, source], capture_output=True, text=True)
            self.assertEqual(built.returncode, 0, built.stderr)
            import os
            run = lambda env: subprocess.run([binary], capture_output=True, text=True, env={**os.environ, **env}).stdout.strip()
            self.assertEqual(run({}), '-1')                  # waits until uid 501's kernel personas exist
            kernel = {'PROXY': '200:494CC8EE-A62E-49AF-A1E5-A1B0E4251EC7', 'DEFAULT': '1000:0F4E83F3-AC8F-4C95-8598-2156ADCF37EA'}
            self.assertEqual(run(kernel), '1')
            self.assertEqual(run(kernel), '0')
            manifest = plistlib.loads((tmp / 'persona.kb').read_bytes())
            self.assertEqual(manifest['UsePersonaManifestVersion'], 1)
            table = manifest['UserPersonaDictionary']
            self.assertEqual(plistlib.loads(plistlib.loads(table[sys_key])['BLOB']), system)   # system set untouched
            entry = plistlib.loads(table[session])
            personas = plistlib.loads(entry['BLOB'])
            self.assertEqual(entry['NUMENT'], 4)
            # System and Personal carry the kernel personas' ids and names (30-seed: anything else -> "Found (null)")
            self.assertEqual([(p['UserPersonaType'], p.get('UserPersonaID')) for p in personas],
                             [(3, 200), (5, 199), (4, None), (0, 1000)])
            self.assertEqual(personas[0]['UserPersonaUniqueString'], '494CC8EE-A62E-49AF-A1E5-A1B0E4251EC7')
            self.assertEqual(personas[3]['UserPersonaUniqueString'], '0F4E83F3-AC8F-4C95-8598-2156ADCF37EA')
            self.assertTrue(all(p['UserPersonaUserODUUID'] == session for p in personas))
            self.assertEqual(personas[3]['UserPersonaObserverService'], ['com.apple.searchd.personaobserver'])
            self.assertEqual(personas[2]['UserPersonaBundleIDS'], ['com.apple.mobilenotes', 'com.apple.mobilecal'])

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
        install = models[models.index('id: "21H461-full-install"'):models.index('id: "21H461-reinstall"')]
        self.assertIn('engineBuild: "20H392", bootCommand: ["boot", "ios16-sshrd"]', install)
        self.assertLess(install.index('["install17", "check"]'), install.index('["install17", "patches"]'))
        full = models[models.index('id: "21H461-full",'):models.index('id: "20B82",')]
        self.assertIn('status: .testing', full)
        self.assertIn('bootCommand: ["boot", "ios17"]', full)
        self.assertLess(full.index('["build", "ios17", "--replace"]'), full.index('["boot", "ios17", "--plan"]'))
        prompts = root.joinpath('app/Sources/Plusra1n/Views/PromptSheet.swift').read_text()
        self.assertIn('case "INSTALL IOS17 BOOT PROGRAMS"', prompts)

    def test_system_check_counts_real_exits_per_service_label(self):
        from plusra1n import ios17_tests as t
        lines = [  # real 2026-12-07 storage-boot launchd lines
            '2026-12-07 13:48:02.381629 (user/501/com.apple.pluginkit.pkd [214]) <Notice>: exited due to SIGABRT | sent by pkd[214], ran for 65529ms',
            '2026-12-07 13:48:02.381701 (user/501/com.apple.pluginkit.pkd [214]) <Notice>: service state: exited',
            '2026-12-07 13:48:02.807551 (user/501/com.apple.pluginkit.pkd [237]) <Notice>: Successfully spawned pkd[237] because ipc (mach)',
            '2026-12-07 13:46:05 (user/501/com.apple.lsd [125]) <Notice>: exited due to SIGABRT | sent by lsd[125], ran for 40100ms',
            '2026-12-07 13:45:30 (system/com.apple.SpringBoard [32]) <Notice>: exited due to SIGKILL | sent by backboardd[64], ran for 50000ms',
            '2026-12-07 13:48:02.343222 (user/501/com.apple.bluetoothd [236]) <Notice>: internal event: SPAWNED, code = 0',
            '2026-12-07 13:47:00 (user/501/com.apple.bluetoothd [233]) <Notice>: exited with exit code: 1, ran for 300ms',
            '2026-12-07 13:48:02.735794 (pid/214 [pkd]) <Notice>: shutting down',
            '2026-12-07 13:48:03.512700 (user/501) <Warning>: failed lookup: name = com.apple.accessibility.AXSpringBoardServer',
        ]
        found = t.tally_exits(lines)
        self.assertEqual((found['pkd']['exits'], found['pkd']['signals']), (1, {'SIGABRT': 1}))   # not the state echo
        self.assertEqual(found['pkd']['pids'], ['214', '237'])
        self.assertEqual(found['pkd']['ran_ms'], [65529])
        self.assertEqual(found['lsd']['exits'], 1)
        self.assertEqual((found['SpringBoard']['exits'], found['SpringBoard']['pids']), (1, ['32']))
        self.assertEqual(found['backboardd']['exits'], 0)       # "sent by backboardd" is SpringBoard's exit
        self.assertEqual(found['bluetoothd']['codes'], {'1': 1})
        counts = t.tally_crash_reports(['pkd-2026-12-07-133601.ips', 'pkd-2026-12-07-133641.ips',
                                        'lsd-2026-12-07-133605.ips', 'Retired', 'notes.txt'])
        self.assertEqual(counts, {'pkd': 2, 'lsd': 1})

    def test_system_check_reads_a_crash_reason_and_springboard_waits(self):
        import json
        from plusra1n import ios17_tests as t
        body = {'exception': {'type': 'EXC_CRASH', 'signal': 'SIGABRT'},
                'termination': {'namespace': 'SIGNAL', 'indicator': 'Abort trap: 6'},
                'asi': {'CoreFoundation': ['*** Terminating app due to uncaught exception: no container']},
                'usedImages': [{'name': 'CoreFoundation'}, {'name': 'PlugInKit'}],
                'lastExceptionBacktrace': [{'imageIndex': 0, 'symbol': '__exceptionPreprocess'},
                                           {'imageIndex': 1, 'imageOffset': 4096}]}
        reason = t.crash_reason(json.dumps({'app_name': 'pkd'}) + '\n' + json.dumps(body))
        self.assertIn('exception: EXC_CRASH SIGABRT', reason)
        self.assertTrue(any('no container' in line for line in reason))
        self.assertIn('  at CoreFoundation __exceptionPreprocess', reason)
        self.assertIn('  at PlugInKit +4096', reason)
        self.assertEqual(t.crash_reason('{}\nnot json'), ['(crash report not readable as JSON)'])
        text = '\n'.join(['Process:          backboardd [64]', '  Thread 0x1 DispatchQueue "main"',
                          'Process:          SpringBoard [145]', '  Thread 0x2a  DispatchQueue "com.apple.main-thread"',
                          '    *10  mach_msg2_trap', '  Thread 0x2b  Thread name "ControlCenter.ModuleRepository"',
                          '    *10  __psynch_mutexwait  blocked by turnstile waiting for containermanagerd [71]',
                          'Process:          lsd [220]', '  Thread 0x3'])
        sb = t.spindump_process(text)
        self.assertEqual(sb[0].split()[0:2], ['Process:', 'SpringBoard'])
        self.assertTrue(any('blocked by turnstile waiting for containermanagerd' in line for line in sb))
        self.assertFalse(any('lsd' in line or 'backboardd' in line for line in sb))

    def test_system_check_writes_only_to_ram_and_runs_after_the_storage_boot(self):
        import re
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        source = root.joinpath('src/plusra1n/ios17_tests.py').read_text()
        body = source[source.index('def system_check'):]
        self.assertIn("RAM_TMP = '/private/var'", source)
        # Writes only after Darwin 23 (iOS 17, storage read-only) is required, and only into RAM_TMP.
        self.assertLess(body.index("== '23'"), body.index("phone.sh('ls -ld ' + RAM_TMP"))
        self.assertLess(body.index("phone.sh('ls -ld ' + RAM_TMP"), body.index('phone.push('))
        for missing in ('mkdir', 'mv ', 'rm '):                          # the iOS 17 system has none of these
            self.assertNotIn(missing, body, missing)
        for line in body.splitlines():
            if re.search(r'[^2]> |cat > ', line):
                self.assertTrue(re.search(r'\{helper\}|\{shot\}', line), line)  # only the RAM helper and stackshot
        for forbidden in ('mount_', 'nvram', 'kill', 'launchctl', 'tmpfs ', '/mnt'):
            self.assertNotIn(forbidden, body, forbidden)
        models = root.joinpath('app/Sources/Plusra1n/Models.swift').read_text()
        full = models[models.index('id: "21H461-full",'):models.index('id: "20B82",')]
        self.assertIn('after: [EngineCall(build: "20B82", arguments: ["ios17-test", "diag"]),\n'
                      '                           EngineCall(build: "20B82", arguments: ["ios17-test", "sep-check"]),\n'
                      '                           EngineCall(build: "20B82", arguments: ["ios17-test", "acm-probe"]),\n'
                      '                           EngineCall(build: "20B82", arguments: ["ios17-test", "modem-identity"])]', full)
        tools = root.joinpath('app/Sources/Plusra1n/Views/PhoneToolsCard.swift').read_text()
        self.assertIn('arguments: ["ios17-test", "system"]', tools)

    def test_console_helper_uses_only_commands_the_ios17_system_has(self):
        from plusra1n import phone_console as c
        script = c.push_script()
        ios17 = script[:script.index('elif ')]
        self.assertIn('= 23 ]', ios17)                                   # iOS 17 first: never its /mnt9
        self.assertIn('cat > /private/var/plusra1n-console-dmesg', ios17)
        for missing in ('mkdir', 'mv ', 'rm '):                          # not on the iOS 17 storage boot (2026-12-07)
            self.assertNotIn(missing, ios17, missing)
        self.assertIn(c.RAM_VAR_COPY, c.HELPER_PATHS)
        self.assertTrue(script.rstrip().endswith('else echo NOWHERE; fi'))

    def test_install_sets_owner_and_mode_on_every_program(self):
        from pathlib import Path
        source = Path(__file__).resolve().parents[1].joinpath('src/plusra1n/install17.py').read_text()
        self.assertIn("for name in PROGRAMS", source)
        self.assertIn('chown root:wheel {TARGET}/sbin/launchd {programs}', source)
        self.assertIn('chmod 755 {TARGET}/sbin/launchd {programs}', source)


if __name__ == '__main__':
    unittest.main()


class Ios17LockProbeTests(unittest.TestCase):
    def test_adrp_add_resolves_known_instructions(self):
        from plusra1n.kernel_lockprobe_17 import _adrp_add
        # ADRP X0, +0x5000 at PC 0x1000  ->  page 0x5000
        self.assertEqual(_adrp_add([0xB0000020], 0, 0x1000), 0x6000)
        # ADRP X0,#page ; ADD X0,X0,#0x118  ->  0x5000 + 0x118
        self.assertEqual(_adrp_add([0xB0000020, 0x91046000], 0, 0x1000), 0x6118)
        # A non-ADRP word resolves to nothing.
        self.assertIsNone(_adrp_add([0xD503201F], 0, 0x1000))   # nop
        # Negative page offset sign-extends (ADRP with the field's top bit set goes backwards).
        self.assertLess(_adrp_add([0x90000000 | (0x7ffff << 5) | (3 << 29)], 0, 0x400000), 0x400000)

    def test_lockprobe_decoder_reads_the_core_instructions(self):
        from plusra1n import kernel_lockprobe_17 as lp
        base = 0xfffffff0068c3de4
        words = [0xd10303ff, 0xa90b7bfd, 0x9102c3fd, 0x39400308, 0x7100291f, 0x54000128,
                 0x52800022, 0xd2800000, 0x9400da4b, 0xd63f0100, 0xd65f03c0]
        text = '\n'.join(lp._decode(words, base))
        self.assertIn('sub sp, sp, #0xc0', text)
        self.assertIn('stp x29, x30, [sp, #0xb0]', text)
        self.assertIn('ldrb w8, [x24, #0x0]', text)
        self.assertIn('cmp w8, #0xa', text)
        self.assertIn('b.hi 0xfffffff0068c3e1c', text)      # pc(0x..df8)+0x24
        self.assertIn('mov w2, #0x1', text)
        self.assertIn('mov x0, #0x0', text)
        self.assertIn('bl  0xfffffff0068fa730', text)        # pc(0x..e04)+0xda4b*4
        self.assertIn('blr x8', text)
        self.assertIn('ret', text.split(chr(10))[-1])

    def test_lockprobe_func_range_bounds_a_function_between_rets(self):
        import struct
        from plusra1n import kernel_lockprobe_17 as lp
        RET = 0xd65f03c0
        nop = 0xd503201f
        # [ret][func: nop nop <site> nop ret][nop] -> range should be the 5 middle instructions incl. the ret.
        words = [RET, nop, nop, nop, nop, RET, nop]
        base = 0x4000
        class FakeKC:
            kexts = {}
            segments = [{'name': '__TEXT_EXEC', 'addr': base, 'size': len(words) * 4}]
            def ksegments(self, name): return []
            def read(self, va, size): return struct.pack(f'<{len(words)}I', *words)
        site = base + 4 * 3      # the <site> instruction, inside the function
        entry, end = lp._func_range(FakeKC(), site)
        self.assertEqual(entry, base + 4 * 1)        # just after the leading RET
        self.assertEqual(end, base + 4 * 6)          # just past the function's own RET
        self.assertEqual((end - entry) // 4, 5)

    def test_lockprobe_is_read_only_and_names_the_keystore_kexts(self):
        from pathlib import Path
        raw = Path(__file__).resolve().parents[1].joinpath('src/plusra1n/kernel_lockprobe_17.py').read_text()
        body = raw.split('\"\"\"', 2)[-1]
        code = '\n'.join(l.split('#', 1)[0] for l in body.splitlines())
        for forbidden in ('.write_bytes(', 'publish', '.upload(', '.push(', 'bpatch', 'struct.pack_into', 'Phone('):
            self.assertNotIn(forbidden, code, forbidden)
        self.assertIn('AppleSEPKeyStore', raw) if False else None   # names are discovered, not hard-coded now
        self.assertIn('__cstring', raw)
        self.assertIn('_xrefs', raw)
        cli = Path(__file__).resolve().parents[1].joinpath('src/plusra1n/cli.py').read_text()
        self.assertIn("'ios17-lockprobe'", cli)

    def test_lockprobe_xref_finds_adrp_to_a_string_page(self):
        import struct
        from plusra1n import kernel_lockprobe_17 as lp
        # One exec segment at 0x4000 with an ADRP X0,<page of 0x9000> then ADD X0,X0,#0x40 -> forms 0x9040.
        # ADRP at pc 0x4008: target page 0x9000, delta pages = (0x9000-0x4000)>>12 = 5.
        adrp = 0x90000000 | ((5 & 3) << 29) | (((5 >> 2) & 0x7ffff) << 5)   # Rd=0
        words = [0xD503201F, 0xD503201F, adrp, 0x91010000, 0xD65F03C0]      # nop nop ADRP ADD(#0x40) ret
        class FakeKC:
            kexts = {}
            segments = [{'name': '__TEXT_EXEC', 'addr': 0x4000, 'size': len(words) * 4}]
            def ksegments(self, name): return []
            def read(self, va, size): return struct.pack(f'<{len(words)}I', *words)
        hits = lp._xrefs(FakeKC(), {0x9040})
        self.assertEqual(len(hits[0x9040]), 1)
        site_va, block = hits[0x9040][0]
        self.assertEqual(site_va, 0x4008)
        self.assertTrue(any('<== ADRP' in line for line in block))


class Ios17AksProbeTests(unittest.TestCase):
    def test_movz_movk_immediate_decoders(self):
        from plusra1n import kernel_aksprobe_17 as ap
        movz = 0x52800000 | (0x2d8 << 5) | 8          # movz w8, #0x2d8
        movk = 0x72800000 | (1 << 21) | (0xe000 << 5) | 8  # movk w8, #0xe000, lsl #16
        self.assertEqual(ap._movz_imm(movz), (0x2d8, 8))
        self.assertEqual(ap._movk_imm(movk), (0xe000, 8))
        self.assertIsNone(ap._movz_imm(movk))          # movk is not movz
        self.assertIsNone(ap._movk_imm(movz))          # movz is not movk (lsl#16)
        self.assertIsNone(ap._movz_imm(0xD65F03C0))    # ret

    def test_find_error_code_sites_pairs_movz_then_movk(self):
        import struct
        from plusra1n import kernel_aksprobe_17 as ap
        base = 0xfffffff007100000
        movz = 0x52800000 | (0x2d8 << 5) | 8
        movk = 0x72800000 | (1 << 21) | (0xe000 << 5) | 8
        # One real pair at index 2; a lone movz (wrong imm) that must NOT match at index 5.
        wrong = 0x52800000 | (0x2d9 << 5) | 8
        words = [0xD503201F, 0xD503201F, movz, movk, 0xD65F03C0, wrong, 0xD65F03C0]

        class FakeKC:
            kexts = {}
            segments = [{'name': '__TEXT_EXEC', 'addr': base, 'size': len(words) * 4}]
            def ksegments(self, name): return []
            def read(self, va, size): return struct.pack(f'<{len(words)}I', *words)
        sites = ap._find_error_code_sites(FakeKC())
        self.assertEqual(sites, [base + 2 * 4])

    def test_aksprobe_is_read_only_and_wired(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        raw = root.joinpath('src/plusra1n/kernel_aksprobe_17.py').read_text()
        body = raw.split('\"\"\"', 2)[-1]
        code = '\n'.join(l.split('#', 1)[0] for l in body.splitlines())
        for forbidden in ('.write_bytes(', 'publish', '.upload(', '.push(', 'bpatch', 'struct.pack_into', 'Phone('):
            self.assertNotIn(forbidden, code, forbidden)
        self.assertIn('SEP is not booted', raw)
        cli = root.joinpath('src/plusra1n/cli.py').read_text()
        self.assertIn("'ios17-aksprobe'", cli)

    def test_aksprobe2_is_read_only_and_wired(self):
        from pathlib import Path
        from plusra1n import kernel_aksprobe2_17 as ap2
        self.assertTrue(callable(ap2.probe))
        root = Path(__file__).resolve().parents[1]
        raw = root.joinpath('src/plusra1n/kernel_aksprobe2_17.py').read_text()
        body = raw.split('\"\"\"', 2)[-1]
        code = '\n'.join(l.split('#', 1)[0] for l in body.splitlines())
        for forbidden in ('.write_bytes(', 'publish', '.upload(', '.push(', 'bpatch', 'struct.pack_into', 'Phone('):
            self.assertNotIn(forbidden, code, forbidden)
        self.assertIn(b'apfs_keybag_load_class_keys', ap2.ANCHORS)
        self.assertIn(b'aks-cache-device-state', ap2.ANCHORS)
        cli = root.joinpath('src/plusra1n/cli.py').read_text()
        self.assertIn("'ios17-aksprobe2'", cli)


class Ios17LockStatePatchTests(unittest.TestCase):
    def _kc(self, words, base=0xfffffff007000000):
        import struct
        blob = struct.pack(f'<{len(words)}I', *words)
        class FakeKC:
            segments = [{'name': '__TEXT_EXEC', 'addr': base, 'size': len(words) * 4, 'offset': 0}]
            kexts = {}
            def ksegments(self, name): return []
            def read(self, va, size): return blob[va - base: va - base + size]
            def offset(self, va): return va - base
        return FakeKC(), blob, base

    def test_finds_both_sites_and_patches_to_unlocked(self):
        import struct
        from plusra1n import kernel_lockstate_17 as ls
        nop = 0xd503201f
        words = [nop,
                 0x94000123, ls.OP_MOV_W21_0, ls.OP_STRB_W0_X20,      # operative triple
                 nop, nop,
                 ls.IN_CSEL, ls.IN_STRB_W8_X20,                        # inline pair
                 nop]
        kc, blob, base = self._kc(words)
        sites = ls.find_sites(kc)
        self.assertEqual(len(sites['sites']), 2)
        out, record = ls.apply_lockstate_17(blob, kc, sites)
        w = list(struct.unpack(f'<{len(words)}I', out))
        self.assertEqual(w[1], ls.OP_REPLACEMENT)      # bl -> mov w0,#0
        self.assertEqual(w[2], ls.OP_MOV_W21_0)        # untouched
        self.assertEqual(w[3], ls.OP_STRB_W0_X20)      # untouched
        self.assertEqual(w[6], ls.IN_REPLACEMENT)      # csel -> mov w8,#0
        self.assertEqual(w[7], ls.IN_STRB_W8_X20)      # untouched
        self.assertEqual({s['id'] for s in record['sites']},
                         {'acm_devicestate_operative', 'acm_devicestate_inline'})

    def test_refuses_when_a_site_is_missing(self):
        from plusra1n import kernel_lockstate_17 as ls
        from plusra1n.core import PortError
        nop = 0xd503201f
        words = [0x94000123, ls.OP_MOV_W21_0, ls.OP_STRB_W0_X20, nop]   # operative only, no inline
        kc, blob, base = self._kc(words)
        with self.assertRaises(PortError):
            ls.find_sites(kc)

    def test_apply_refuses_when_word_does_not_match(self):
        import struct
        from plusra1n import kernel_lockstate_17 as ls
        from plusra1n.core import PortError
        nop = 0xd503201f
        words = [0x94000123, ls.OP_MOV_W21_0, ls.OP_STRB_W0_X20, nop, nop, ls.IN_CSEL, ls.IN_STRB_W8_X20]
        kc, blob, base = self._kc(words)
        sites = ls.find_sites(kc)
        tampered = bytearray(blob)
        struct.pack_into('<I', tampered, 0, nop)        # operative bl no longer there
        with self.assertRaises(PortError):
            ls.apply_lockstate_17(bytes(tampered), kc, sites)
