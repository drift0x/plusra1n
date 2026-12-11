"""Second SSH server as an ordinary launchd daemon (boot17.EXTRA_DAEMONS, 2026-12-10): the job, the cache edit, the
install step's writes on disk1s8 and the storage-boot trust-cache guard."""
import plistlib
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from plusra1n import boot17, install17
from plusra1n.core import PortError

ROOT = Path(__file__).resolve().parents[1]
JOB_PATH = f'/System/Library/LaunchDaemons/{boot17.DROPBEAR_SVC_LABEL}.plist'


def stock_cache():
    """A small cache shaped like the phone's (LaunchDaemons keyed by plist path, plus the other top-level keys)."""
    return {
        'LaunchDaemons': {
            '/System/Library/LaunchDaemons/com.apple.fseventsd.plist': {
                'Label': 'com.apple.fseventsd', 'ProgramArguments': ['/usr/libexec/fseventsd'], 'RunAtLoad': True,
                'KeepAlive': True, 'POSIXSpawnType': 'Interactive', 'EnableTransactions': False},
            '/System/Library/LaunchDaemons/com.apple.misagent.plist': {
                'Label': 'com.apple.misagent', 'ProgramArguments': ['/usr/libexec/misagent'], 'UserName': 'mobile',
                'MachServices': {'com.apple.misagent': True}, 'POSIXSpawnType': 'Adaptive'},
            '/System/Library/LaunchDaemons/com.apple.bluetoothd.plist': {
                'Label': 'com.apple.bluetoothd', 'ProgramArguments': ['/usr/sbin/bluetoothd'], 'UserName': 'mobile',
                'RunAtLoad': True, 'KeepAlive': {'SuccessfulExit': False},
                'MachServices': {'com.apple.server.bluetooth': True}},
            '/System/Library/LaunchDaemons/com.apple.security.cryptexd.plist': {
                'Label': 'com.apple.security.cryptexd', 'ProgramArguments': ['/usr/libexec/cryptexd'],
                'MachServices': {'com.apple.security.cryptexd': True}},
            '/System/Library/LaunchDaemons/com.apple.DumpPanic.plist': {
                'Label': 'com.apple.DumpPanic', 'ProgramArguments': ['/usr/libexec/DumpPanic'], 'RunAtLoad': True,
                'KeepAlive': {'Crashed': True}},
            '/System/Library/LaunchDaemons/com.apple.mobile.obliteration.plist': {
                'Label': 'com.apple.mobile.obliteration', 'ProgramArguments': ['/usr/libexec/mobile_obliterator'],
                'MachServices': {'com.apple.mobile.obliteration': True}},
            '/System/Library/LaunchDaemons/com.apple.SepUpdateTimer.plist': {
                'Label': 'com.apple.SepUpdateTimer', 'ProgramArguments': ['/usr/libexec/seputil', '--daemonize-update-timer'],
                'LaunchEvents': {'com.apple.xpc.activity': {'com.apple.SepUpdateTimer': {'Interval': 3600}}}},
        },
        'AppExtensions': {}, 'AppRemovalServices': {}, 'SystemLibraryTreeState': {}, 'Symlinks': {}, 'VersionNumber': 7,
    }


class DropbearServiceJobTests(unittest.TestCase):
    def test_job_is_an_ordinary_root_daemon_on_2223(self):
        job = boot17.dropbear_service_job()
        self.assertEqual(job['Label'], 'com.plusra1n.dropbear-svc')
        self.assertEqual(job['Program'], '/usr/local/bin/dropbear')
        self.assertEqual(job['ProgramArguments'][0], 'dropbear')
        args = job['ProgramArguments']
        self.assertEqual(args[args.index('-p') + 1], '2223')
        self.assertIn('-F', args)            # launchd supervises it: it must not fork into the background
        self.assertIn('-E', args)            # same logging convention as earlyboot's dropbear
        self.assertEqual(args[args.index('-P') + 1], '/var/run/com.plusra1n.dropbear-svc.pid')
        self.assertNotIn('-R', args)         # host keys are on disk1s8 (/private/etc/dropbear), the volume is read-only
        self.assertNotIn('-r', args)         # same default host keys as earlyboot's dropbear
        self.assertIs(job['RunAtLoad'], True)
        self.assertIs(job['KeepAlive'], True)
        self.assertEqual(job['UserName'], 'root')
        self.assertEqual(job['POSIXSpawnType'], 'Interactive')
        for key in ('LaunchOnlyOnce', 'MachServices', 'Disabled', 'CSIdentityOverride'):
            self.assertNotIn(key, job)

    def test_port_22_stays_the_boot_task_dropbear(self):
        with self.assertRaises(PortError):
            boot17.dropbear_service_job(port=22)
        source = ROOT.joinpath('tools/ios17-boot/plusra1n-earlyboot.c').read_text()
        self.assertIn('{"dropbear", "-E", "-p", "22", NULL}', source)
        self.assertIn(f'detach("{boot17.DROPBEAR}", dropbear_argv)', source)

    def test_extra_daemons_is_the_dropbear_job_only(self):
        self.assertEqual(boot17.EXTRA_DAEMONS, {JOB_PATH: boot17.dropbear_service_job()})

    def test_holdback_is_the_owner_approved_four_never_bluetoothd(self):
        # 74-holdback-boot.md: without bluetoothd, audiomxd's BTAudioHALPlugin spins and launchd serves its lookups.
        # 77-HANDOFF.md step A (2026-12-11): mobile_obliterator and SepUpdateTimer join cryptexd and DumpPanic.
        self.assertNotIn('/System/Library/LaunchDaemons/com.apple.bluetoothd.plist', boot17.HOLDBACK_SERVICES)
        self.assertEqual(boot17.HOLDBACK_SERVICES, (
            '/System/Library/LaunchDaemons/com.apple.security.cryptexd.plist',
            '/System/Library/LaunchDaemons/com.apple.DumpPanic.plist',
            '/System/Library/LaunchDaemons/com.apple.mobile.obliteration.plist',
            '/System/Library/LaunchDaemons/com.apple.SepUpdateTimer.plist'))
        for critical in ('backboardd', 'SpringBoard', 'cfprefsd', 'launchd', 'logd', 'osanalyticshelper', 'ReportCrash',
                         'containermanagerd', 'lsd', 'dropbear'):
            self.assertFalse(any(critical.lower() in path.rsplit('/', 1)[1].lower() for path in boot17.HOLDBACK_SERVICES),
                             critical)

    def test_holdback_sets_only_disabled_and_keeps_every_other_key(self):
        before = stock_cache()
        after = boot17.edit_launchd_cache(stock_cache(), boot17.HOLDBACK_SERVICES, {})
        for path, job in before['LaunchDaemons'].items():
            edited = dict(after['LaunchDaemons'][path])
            if path in boot17.HOLDBACK_SERVICES:
                self.assertIs(edited.pop('Disabled'), True)
            self.assertEqual(edited, job)
        self.assertEqual({k: v for k, v in after.items() if k != 'LaunchDaemons'},
                         {k: v for k, v in before.items() if k != 'LaunchDaemons'})

    def test_holdback_refuses_a_missing_job(self):
        cache = stock_cache()
        del cache['LaunchDaemons']['/System/Library/LaunchDaemons/com.apple.DumpPanic.plist']
        with self.assertRaises(PortError):
            boot17.edit_launchd_cache(cache, boot17.HOLDBACK_SERVICES, {})

    def test_job_runs_the_restamped_dropbear_the_trust_cache_already_holds(self):
        from plusra1n.core import load_json
        extra = load_json(ROOT / 'profiles/targets/n66ap-21H461/ramdisk-extra.json')
        spec = next(item for item in extra['restamp'] if item['id'] == 'dropbear')
        self.assertEqual('/' + spec['path'], boot17.DROPBEAR)
        source = ROOT.joinpath('src/plusra1n/install17.py').read_text()
        self.assertIn("cdhashes = {'dropbear': restamp_binary(project, dropbear, dropbear_spec)}", source)


class EditLaunchdCacheTests(unittest.TestCase):
    def test_adds_the_job_and_leaves_every_stock_entry_alone(self):
        cache = stock_cache()
        before = plistlib.loads(plistlib.dumps(cache))
        edited = boot17.edit_launchd_cache(cache, (), boot17.EXTRA_DAEMONS)
        daemons = edited['LaunchDaemons']
        self.assertEqual(daemons[JOB_PATH], boot17.dropbear_service_job())
        self.assertEqual({k: v for k, v in daemons.items() if k != JOB_PATH}, before['LaunchDaemons'])
        self.assertEqual({k: v for k, v in edited.items() if k != 'LaunchDaemons'},
                         {k: v for k, v in before.items() if k != 'LaunchDaemons'})
        # Binary plist round trip, as build_launchd_cache writes it.
        self.assertEqual(plistlib.loads(plistlib.dumps(edited, fmt=plistlib.FMT_BINARY)), edited)

    def test_nothing_extra_means_an_unchanged_cache(self):
        cache = stock_cache()
        self.assertEqual(boot17.edit_launchd_cache(cache, (), {}), stock_cache())

    def test_holdback_and_extra_together(self):
        path = '/System/Library/LaunchDaemons/com.apple.misagent.plist'
        edited = boot17.edit_launchd_cache(stock_cache(), (path,), boot17.EXTRA_DAEMONS)
        self.assertIs(edited['LaunchDaemons'][path]['Disabled'], True)
        self.assertIn(JOB_PATH, edited['LaunchDaemons'])

    def test_refuses_an_already_edited_cache_or_a_label_clash(self):
        cache = boot17.edit_launchd_cache(stock_cache(), (), boot17.EXTRA_DAEMONS)
        with self.assertRaises(PortError):
            boot17.edit_launchd_cache(cache, (), boot17.EXTRA_DAEMONS)
        clash = stock_cache()
        clash['LaunchDaemons']['/System/Library/LaunchDaemons/other.plist'] = {'Label': boot17.DROPBEAR_SVC_LABEL}
        with self.assertRaises(PortError):
            boot17.edit_launchd_cache(clash, (), boot17.EXTRA_DAEMONS)

    def test_refuses_bad_jobs_and_unknown_holdbacks(self):
        with self.assertRaises(PortError):
            boot17.edit_launchd_cache(stock_cache(), ('/System/Library/LaunchDaemons/nope.plist',), {})
        once = dict(boot17.dropbear_service_job(), LaunchOnlyOnce=True)
        with self.assertRaises(PortError):
            boot17.edit_launchd_cache(stock_cache(), (), {JOB_PATH: once})
        with self.assertRaises(PortError):     # the path must name the job's label
            boot17.edit_launchd_cache(stock_cache(), (), {'/System/Library/LaunchDaemons/x.plist':
                                                          boot17.dropbear_service_job()})
        with self.assertRaises(PortError):
            boot17.edit_launchd_cache({'LaunchDaemons': {}}, (), boot17.EXTRA_DAEMONS)


class _Runner:
    def run(self, args, timeout=None, **_):
        return subprocess.run([str(a) for a in args], check=True, capture_output=True, text=True, timeout=timeout)


@unittest.skipUnless(shutil.which('codesign'), 'needs macOS codesign')
class BuildLaunchdCacheTests(unittest.TestCase):
    def test_signed_cache_holds_the_job_and_its_cdhash_is_the_signature_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            original = Path(tmp) / 'launchd.plist.orig'
            original.write_bytes(plistlib.dumps(stock_cache(), fmt=plistlib.FMT_BINARY))
            plist, sig, cdhash = boot17.build_launchd_cache(_Runner(), original, Path(tmp) / 'xpc')
            self.assertEqual(plistlib.loads(plist.read_bytes())['LaunchDaemons'][JOB_PATH],
                             boot17.dropbear_service_job())
            self.assertEqual(cdhash, boot17.detached_cdhash(sig.read_bytes()))
            self.assertRegex(cdhash, r'^[0-9a-f]{40}$')
            self.assertEqual(original.read_bytes(), plistlib.dumps(stock_cache(), fmt=plistlib.FMT_BINARY))


class FakeSSH:
    def __init__(self):
        self.commands, self.uploads, self.transfers, self.order = [], [], [], []

    def run(self, command, **_):
        self.commands.append(command)
        if 'launchd.plist.orig ]; then echo' in command:
            return 'launchd.plist.orig\n'
        return '0\n'

    def script(self, text, **_):
        self.commands.append(text)

    def upload(self, local, remote):
        self.uploads.append(remote)
        self.order.append('write')

    def transfer(self, remote, local):
        self.transfers.append(remote)
        self.order.append('read-cache')
        Path(local).write_bytes(plistlib.dumps(stock_cache(), fmt=plistlib.FMT_BINARY))


class FakeProject:
    def __init__(self, work):
        self.work = work
        self.records = {}

    def record(self, name, data):
        self.records[name] = data


class InstallPatchesTests(unittest.TestCase):
    def run_install(self, extra, holdback=()):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            for name in ('payload.tar', 'launchd', 'cache', 'cache.sig'):
                (work / name).write_bytes(b'x' * 10)
            built = {'payload': work / 'payload.tar', 'launchd': work / 'launchd', 'skipped': [],
                     'cdhashes': {'dropbear': 'a' * 40, 'launchd': 'b' * 40}}
            project, ssh = FakeProject(work), FakeSSH()
            calls = []

            def fake_cache(project_, original, out, services, extra_):
                calls.append((services, extra_))
                self.assertEqual(plistlib.loads(original.read_bytes()), stock_cache())
                return work / 'cache', work / 'cache.sig', 'c' * 40
            with mock.patch.object(install17, 'verify_target17', return_value={'installation_id': 'id1'}), \
                    mock.patch.object(install17, 'confirm_action') as confirm, \
                    mock.patch.object(install17, 'build_storage_payload', return_value=built), \
                    mock.patch.object(boot17, 'build_launchd_cache', side_effect=fake_cache), \
                    mock.patch.object(boot17, 'EXTRA_DAEMONS', extra), \
                    mock.patch.object(boot17, 'HOLDBACK_SERVICES', holdback), \
                    mock.patch.object(install17, 'say'):
                install17.install_patches17(project, ssh, None, {})
            return project.records['install17-patches'], ssh, calls, confirm

    def test_cache_is_built_before_anything_is_written(self):
        # A failed cache download/build must leave disk1s8 untouched (review 2026-12-10).
        _, ssh, calls, _ = self.run_install(boot17.EXTRA_DAEMONS)
        self.assertEqual(ssh.order[0], 'read-cache')
        self.assertEqual(ssh.order.count('read-cache'), 1)

    def test_job_has_path_and_system_session(self):
        job = boot17.dropbear_service_job()
        self.assertIn('/usr/local/bin', job['EnvironmentVariables']['PATH'])
        self.assertEqual(job['LimitLoadToSessionType'], 'System')

    def test_writes_only_the_edited_cache_under_mnt8_and_records_the_job(self):
        record, ssh, calls, confirm = self.run_install(boot17.EXTRA_DAEMONS)
        self.assertEqual(calls, [((), boot17.EXTRA_DAEMONS)])
        self.assertEqual(ssh.transfers, ['root@127.0.0.1:/mnt8/System/Library/xpc/launchd.plist.orig'])
        self.assertEqual(ssh.uploads, ['/mnt8/plusra1n-payload.tar', '/mnt8/sbin/launchd.plusra1n',
                                       '/mnt8/System/Library/xpc/launchd.plist.plusra1n',
                                       '/mnt8/System/Library/xpc/launchd.plist.sig.plusra1n'])
        script = ssh.commands[-1]
        self.assertIn('[ -e /mnt8/System/Library/xpc/launchd.plist.orig ] || cp -p', script)
        self.assertIn('[ -e /mnt8/System/Library/xpc/launchd.plist.sig.orig ] || cp -p', script)
        self.assertIn('mv /mnt8/System/Library/xpc/launchd.plist.plusra1n /mnt8/System/Library/xpc/launchd.plist\n',
                      script)
        self.assertNotIn('LaunchDaemons', ''.join(ssh.commands))     # no plist file is written for the job
        for command in ssh.commands:
            for word in command.split():
                if word.startswith('/') and not word.startswith(('/mnt8', '/usr/bin/tar')):
                    self.fail(f'writes outside /mnt8: {word}')
        self.assertEqual(record['cdhashes']['launchd-cache'], 'c' * 40)
        self.assertEqual(record['launchd_cache_extra'], {boot17.DROPBEAR_SVC_LABEL: JOB_PATH})
        self.assertEqual(record['launchd_cache_holdback'], [])
        self.assertEqual(record['launchd_cache_sizes'], {'launchd.plist': 10, 'launchd.plist.sig': 10})
        message, token = confirm.call_args.args
        self.assertEqual(token, 'INSTALL IOS17 BOOT PROGRAMS')
        self.assertIn('com.plusra1n.dropbear-svc', message)
        self.assertIn('2223', message)

    def test_holdback_is_built_into_the_cache_and_recorded(self):
        record, _, calls, confirm = self.run_install(boot17.EXTRA_DAEMONS, boot17.HOLDBACK_SERVICES)
        self.assertEqual(calls, [(boot17.HOLDBACK_SERVICES, boot17.EXTRA_DAEMONS)])
        self.assertEqual(record['launchd_cache_holdback'], list(boot17.HOLDBACK_SERVICES))
        message, _ = confirm.call_args.args
        for label in ('com.apple.security.cryptexd', 'com.apple.DumpPanic'):
            self.assertIn(label, message)

    def test_no_extra_job_restores_the_stock_cache(self):
        record, ssh, calls, _ = self.run_install({})
        self.assertEqual(calls, [])
        self.assertNotIn('launchd-cache', record['cdhashes'])
        self.assertEqual(record['launchd_cache_extra'], {})
        self.assertTrue(any('cp -p /mnt8/System/Library/xpc/launchd.plist.orig /mnt8/System/Library/xpc/launchd.plist'
                            in command for command in ssh.commands))


class CacheTrustGuardTests(unittest.TestCase):
    def test_bundle_must_trust_the_cache_on_disk(self):
        boot17.require_cache_trusted({}, {'cdhashes': {'dropbear': 'a' * 40}})                  # stock, old bundle
        boot17.require_cache_trusted({'launchd_cache_cdhash': 'c' * 40}, {'cdhashes': {'launchd-cache': 'c' * 40}})
        with self.assertRaises(PortError):      # installed the edited cache, booted a bundle built before it
            boot17.require_cache_trusted({}, {'cdhashes': {'launchd-cache': 'c' * 40}})
        with self.assertRaises(PortError):      # went back to stock, bundle still trusts the edited one
            boot17.require_cache_trusted({'launchd_cache_cdhash': 'c' * 40}, {'cdhashes': {}})

    def test_build_records_and_boot_checks_the_cache_cdhash(self):
        source = ROOT.joinpath('src/plusra1n/boot17.py').read_text()
        build = source[source.index('def build_storage17'):source.index('STORAGE_KERNEL_PATCH_CHECKS')]
        self.assertIn("'launchd_cache_cdhash': installed['cdhashes'].get('launchd-cache')", build)
        self.assertIn("**installed['cdhashes']", build)
        boot = source[source.index('def boot_storage17'):]
        self.assertLess(boot.index('require_cache_trusted('), boot.index('confirm_action('))


if __name__ == '__main__':
    unittest.main()
