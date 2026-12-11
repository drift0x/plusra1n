"""The RAM-only xART SEP run (ios17-test sep-ram, docs/ios17-logs/76-sep-xart-plan.md step 3c, R1-E1) against a fake
E1 boot: no SSH, no device. Every write may only reach the RAM disk, one exact command at a time after its check; nothing
is ever unmounted; the SEP steps come only after the owner's LOAD SEP."""

import json
import re
import tempfile
import unittest
from pathlib import Path

from plusra1n import cli
from plusra1n import ios17_tests as t
from plusra1n.core import PortError

from test_sep_backup17 import GL, NAME, UUID
from test_sep_handshake17 import GO_LOG, FakePhone, Harness, handshake_answers, make_project, sha

E1_DT = ('P1-hold-baseband', 'P1-hold-mesa', 'NOSLEEP-1_defaults_sleep_disabled')
INIT_OK = (0, f'seputil: Gigalocker file (/mnt7/{NAME}) exists\nseputil: Gigalocker initialization completed\n')
MEDIA = ('    "BSD Name" = "disk0"\n    "Size" = 33554432\n    "Writable" = Yes\n')
BYPASS = '[2.0] apfs_rawdev_create:637: disk1s1 Enable bypass mode on inode 16 on xART@disk1 as 2.0\n'
SERVED_LOG = GO_LOG + BYPASS + ('[2.1] void AppleSEPXART::_handle_sep_driven_msg(AppleSEPXART::XARTMessage *): Fetched '
                                'SEP-xART with CRC: 0x4704\n-----\n')
FORMAT_LINE = '[0.5] apfs_newfs:812: disk1 formatted container (newfs) on disk image\n'


class RamDiskState:
    """Which /dev/disk* nodes exist: none, then the attached RAM disk, then its APFS container and volume."""

    def __init__(self, mount_flags='apfs, local, journaled'):
        self.nodes, self.flags = [], mount_flags

    def attach(self, command):
        self.nodes = ['disk0']
        return '/dev/disk0\nHDIK_END\n/dev/disk0\n'

    def newfs(self, command):
        self.nodes = ['disk0', 'disk1', 'disk1s1']
        return (0, 'newfs_apfs: created\n')

    def check(self, command):
        listing = '\n'.join('/dev/' + n for n in self.nodes) or 'ls: /dev/disk*: No such file or directory'
        image = ''.join(f'    "BSD Name" = "{n}"\n' for n in self.nodes)
        return f'{listing}\nHDIX_BEGIN\n{image}HDIX_END\n'

    def listing(self, command):
        return '\n'.join('/dev/' + n for n in self.nodes) or 'ls: /dev/disk*: No such file or directory\n'

    def mounted(self, command):
        return f'/dev/disk1s1 on /mnt7 ({self.flags})\ntmpfs on /mnt9 (tmpfs, local, nosuid)\n'


def ram_answers(state, **changes):
    answers = {
        'IOPlatformExpertDevice': f'    "IOPlatformUUID" = "{UUID}"\n',
        'mount; echo MNT7=': 'root_device on / (hfs, local, read-only)\ntmpfs on /mnt1 (tmpfs)\nMNT7=dir\n',
        'hdik -nomount ram://65536': state.attach,
        'HDIX_BEGIN': state.check,
        '"(BSD Name|Size|Writable)"': MEDIA,
        'newfs_apfs': state.newfs,
        'apfs.util -p': '/dev/disk1s1 xART\n',
        'mount_apfs': state.mounted,
        ' on /mnt[79] ': state.mounted,
        'stat -f': f'{t.GL_SIZE} {t.GL_SIZE // 512} 0 0 100600\n-rw-------  1 root  wheel  - 6291456 {NAME}\n',
        'gigalocker-init': INIT_OK,
        'ls /dev/disk* 2>&1': state.listing,
        'grep sep-booted': '"sep-booted" = Yes\n',
        '/mnt1/plusra1n-dmesg': '[0.4] boot line\n' + FORMAT_LINE,
    }
    answers.update(changes)
    return list(answers.items()) + handshake_answers()


def ram_project(root: Path, dt=E1_DT, baseline=True, backup=GL):
    project = make_project(root, dt=dt)
    sep = project.work / 'ios17-tests/sep'
    sep.mkdir(parents=True, exist_ok=True)
    if baseline:
        (sep / t.XART_BASELINE).write_text(json.dumps({'gl': NAME, 'sha256': sha(GL)}))
    if backup is not None:
        (sep / 'backup-20261210-230710-x').mkdir()
        (sep / 'backup-20261210-230710-x' / NAME).write_bytes(backup)
    return project


WRITES = r'hdik|newfs|mount_apfs|cat > /mnt7|chmod 600 /mnt7|gigalocker-init'


class RamRunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def run_ram(self, phone, project=None):
        project = project or ram_project(self.root)
        harness = Harness(phone)
        with harness.active():
            summary = t.sep_ram(project, watch_seconds=15)
        return project, harness, summary

    def stopped(self, phone, message, project=None):
        project = project or ram_project(Path(tempfile.mkdtemp(dir=self.root)))
        harness = Harness(phone)
        with harness.active(), self.assertRaisesRegex(PortError, message):
            t.sep_ram(project, watch_seconds=15)
        self.assertFalse(any('seputil' in c for c in phone.commands), phone.commands)
        harness.confirm.assert_not_called()
        return project, harness

    def test_happy_path_writes_only_the_ram_disk_in_order(self):
        state = RamDiskState()
        phone = FakePhone(ram_answers(state), stream_text=FORMAT_LINE + SERVED_LOG)
        project, harness, summary = self.run_ram(phone)
        sent = phone.commands

        def first(pattern):
            return next(i for i, c in enumerate(sent) if re.search(pattern, c))

        order = [first(p) for p in (r'ls /dev/disk\* 2>&1$', r'hdik -nomount ram://65536', 'HDIX_BEGIN', r'"\(BSD Name',
                                    r'^newfs_apfs -v xART /dev/disk0 2>&1$', r'^mount_apfs /dev/disk1s1 /mnt7',
                                    rf'^cat > /mnt7/{NAME}$', 'stat -f', r'plusra1n-dmesg \| tail -300', 'gigalocker-init',
                                    'seputil --load /mnt9/sep.img4')]
        self.assertEqual(order, sorted(order), sent)
        self.assertEqual(len([c for c in sent if 'mount_apfs' in c]), 1, 'one mount only')
        for command in sent:
            self.assertNotRegex(command, r'\bumount\b|\bnvram\b|disk1s3|/dev/r?disk\d+s\d+\b.*\bdd\b|ioreg -l\b')
            if not re.search(WRITES, command):
                self.assertIsNone(t.handshake_refusal(command), command)
        self.assertEqual(phone.pushed, {'/mnt9/sep.img4': t_sep_bytes(), f'/mnt7/{NAME}': GL})
        harness.confirm.assert_called_once()
        self.assertEqual(harness.confirm.call_args[0][1], 'LOAD SEP')
        self.assertLess(first(r'plusra1n-dmesg \| tail -300'), first('gigalocker-init'))
        self.assertEqual(summary['verdict'], 'xart-served')
        self.assertEqual(summary['alarms'], [], 'its own RAM-disk format is not a storage alarm')
        self.assertEqual(summary['own_format_lines'], 1)
        self.assertTrue(summary['xart_bypass_on_ram'])
        self.assertTrue(summary['xart_served'])
        self.assertTrue(summary['sep_booted_at_end'])
        self.assertTrue(summary['ram_gl_changed'])     # the fake pull returns other bytes
        self.assertEqual(summary['mode'], 'ram-xart')
        folder = sorted((project.work / 'ios17-tests/sep').glob('ram-*'))[-1]
        self.assertEqual(json.loads((folder / 'summary.json').read_text())['verdict'], 'xart-served')
        for name in ('ram-disk-check-whole', 'ram-disk-check-volume', 'ram-disk-check-before-init', 'dmesg-before-sep'):
            self.assertTrue((folder / f'{name}.txt').is_file(), name)

    def test_alive_without_bypass_line_is_not_served(self):
        phone = FakePhone(ram_answers(RamDiskState()), stream_text=GO_LOG)
        _, _, summary = self.run_ram(phone)
        self.assertEqual(summary['verdict'], 'go')
        self.assertFalse(summary['xart_bypass_on_ram'])

    def test_bypass_on_another_device_is_a_stop(self):
        other = GO_LOG + BYPASS.replace('disk1s1 Enable', 'disk0s3 Enable') + '-----\n'
        phone = FakePhone(ram_answers(RamDiskState()), stream_text=other)
        _, _, summary = self.run_ram(phone)
        self.assertEqual(summary['verdict'], 'stop-bypass-not-ram')

    def test_ssh_lost_after_load_without_bypass_is_not_go(self):
        phone = FakePhone(ram_answers(RamDiskState(), **{'seputil --load': (255, '')}), stream_text=GO_LOG)
        _, _, summary = self.run_ram(phone)
        self.assertTrue(summary['ssh_lost'])
        self.assertEqual(summary['verdict'], 'lost-after-load')

    def test_section6_line_after_the_baseline_stops_before_the_sep(self):
        stream = FORMAT_LINE + '[1.0] [effaceable:0] something\n-----\n'
        phone = FakePhone(ram_answers(RamDiskState()), stream_text=stream)
        harness = Harness(phone)
        with harness.active(), self.assertRaisesRegex(PortError, 'effaceable'):
            t.sep_ram(ram_project(self.root), watch_seconds=15)
        self.assertFalse(any('seputil' in c for c in phone.commands))

    def test_refuses_bundle_that_renames_the_sep_node(self):
        project = ram_project(self.root, dt=E1_DT + (t.NOSEP_DT,))
        phone = FakePhone(ram_answers(RamDiskState()))
        harness = Harness(phone)
        with harness.active(), self.assertRaisesRegex(PortError, 'NOSEP-1'):
            t.sep_ram(project)
        self.assertEqual(harness.built, 0)
        self.assertEqual(phone.commands, [])

    def test_needs_a_baseline_and_a_matching_backup(self):
        for kwargs, message in (({'baseline': False}, 'xart-baseline'), ({'backup': GL[:-1] + b'x'}, 'matches the baseline'),
                                ({'backup': None}, 'matches the baseline')):
            with self.subTest(kwargs=kwargs), tempfile.TemporaryDirectory() as root:
                phone = FakePhone(ram_answers(RamDiskState()))
                harness = Harness(phone)
                with harness.active(), self.assertRaisesRegex(PortError, message):
                    t.sep_ram(ram_project(Path(root), **kwargs))
                self.assertEqual(phone.commands, [])

    def test_uuid_mismatch_stops_before_anything_is_pushed(self):
        phone = FakePhone(ram_answers(RamDiskState(), IOPlatformExpertDevice='    "IOPlatformUUID" = "00000000-0000-0000-0000-000000000000"\n'))
        self.stopped(phone, 'UUID')
        self.assertEqual(phone.pushed, {})

    def test_disks_before_attach_stop_before_hdik(self):
        state = RamDiskState()
        state.nodes = ['disk0', 'disk0s1']
        b0_clean = handshake_answers()[2]           # the B0 storage probe saw nothing; the disk appeared after it
        phone = FakePhone([b0_clean] + ram_answers(state))
        self.stopped(phone, 'Disk nodes exist before')
        self.assertFalse(any(re.search(WRITES, c) for c in phone.commands if 'cat > /mnt9' not in c), phone.commands)

    def test_wrong_ram_disk_stops_before_newfs(self):
        for media in (MEDIA.replace('Yes', 'No'), MEDIA.replace('33554432', '1000204886016'), ''):
            with self.subTest(media=media):
                phone = FakePhone(ram_answers(RamDiskState(), **{'"(BSD Name|Size|Writable)"': media}))
                self.stopped(phone, '32 MiB writable')
                self.assertFalse(any('newfs' in c for c in phone.commands))

    def test_disk_outside_the_image_stops_before_newfs(self):
        state = RamDiskState()
        phone = FakePhone(ram_answers(state, HDIX_BEGIN='/dev/disk0\n/dev/disk3\nHDIX_BEGIN\n    "BSD Name" = "disk0"\nHDIX_END\n'))
        self.stopped(phone, 'not the RAM image')
        self.assertFalse(any('newfs' in c for c in phone.commands))

    def test_read_only_mount_stops_and_never_unmounts(self):
        phone = FakePhone(ram_answers(RamDiskState('apfs, local, read-only, journaled')))
        self.stopped(phone, 'mounted read-write')
        self.assertFalse(any('cat > /mnt7' in c or 'umount' in c for c in phone.commands), phone.commands)

    def test_compressed_or_short_copy_stops_before_load_sep(self):
        for stat in (f'{t.GL_SIZE} {t.GL_SIZE // 512} 32 0 100600\n', f'{t.GL_SIZE} 16 0 0 100600\n', ''):
            with self.subTest(stat=stat):
                phone = FakePhone(ram_answers(RamDiskState(), **{'stat -f': stat}))
                self.stopped(phone, 'plain byte copy')

    def test_gigalocker_init_without_the_file_stops_before_load(self):
        missing = (0, f'seputil: Gigalocker file (/mnt7/{NAME}) doesn\'t exist: No such file\n'
                      'seputil: Gigalocker initialization completed\n')
        phone = FakePhone(ram_answers(RamDiskState(), **{'gigalocker-init': missing}))
        harness = Harness(phone)
        with harness.active(), self.assertRaisesRegex(PortError, 'gigalocker-init did not find'):
            t.sep_ram(ram_project(self.root), watch_seconds=15)
        self.assertFalse(any('seputil --load' in c for c in phone.commands))
        harness.confirm.assert_called_once()

    def test_allowed_commands_are_one_time(self):
        phone = t.RamXartPhone(FakePhone([]))
        phone.allow('newfs_apfs -v xART /dev/disk0 2>&1')
        phone.out('newfs_apfs -v xART /dev/disk0 2>&1')
        with self.assertRaisesRegex(PortError, 'Refused'):
            phone.out('newfs_apfs -v xART /dev/disk0 2>&1')
        for command in ('umount /mnt7', 'newfs_apfs /dev/disk1', 'mount_apfs /dev/disk1s3 /mnt7', 'cat > /mnt7/x.gl',
                        '/usr/libexec/seputil --gigalocker-init 2>&1', 'echo x >|/dev/disk0', 'echo x >&/dev/disk0',
                        'xxd -r -p /mnt9/x /dev/disk0', 'sed -i "" s/a/b/ /mnt7/X.gl', 'tar -xf /mnt9/x -C /',
                        'gunzip /mnt9/x.gz', '/System/Library/Filesystems/apfs.fs/apfs.util -s /dev/disk1s1',
                        '/usr/bin/img4 -i /mnt9/x -o /dev/disk0'):
            with self.assertRaisesRegex(PortError, 'Refused'):
                phone.out(command)

    def test_over_allocated_copy_is_accepted_and_recorded(self):
        # 2026-12-11 on E1: APFS on the RAM disk gave the 6 MiB copy 13248 blocks (12288 of data) after sync.
        stat = f'{t.GL_SIZE} 13248 0 0 100600\n-rw-------  1 root  wheel  - 6291456 {NAME}\n'
        phone = FakePhone(ram_answers(RamDiskState(), **{'stat -f': stat}), stream_text=FORMAT_LINE + SERVED_LOG)
        _, _, summary = self.run_ram(phone)
        self.assertEqual(summary['verdict'], 'xart-served')
        self.assertEqual((summary['gl_blocks'], summary['gl_data_blocks']), (13248, 12288))

    def test_gigalocker_held_by_the_kernel_is_not_a_failed_run(self):
        class HeldPhone(FakePhone):
            def pull(self, remote_path, local, timeout=300):
                self.commands.append('cat ' + remote_path)
                raise PortError(f'Copy from the phone failed ({remote_path}).')
        phone = HeldPhone(ram_answers(RamDiskState()), stream_text=FORMAT_LINE + SERVED_LOG)
        _, _, summary = self.run_ram(phone)
        self.assertEqual(summary['verdict'], 'xart-served')
        self.assertIsNone(summary['ram_gl_changed'])
        self.assertEqual(summary['gl_after'], 'unreadable while served (bypass mode)')
        self.assertNotIn('stopped', summary)

    def test_sparse_short_or_foreign_copy_still_stops(self):
        for stat in (f'{t.GL_SIZE} 12287 0 0 100600\n', f'{t.GL_SIZE} x 0 0 100600\n', f'{t.GL_SIZE} 13248 0 501 100600\n',
                     f'{t.GL_SIZE - 1} 13248 0 0 100600\n'):
            with self.subTest(stat=stat):
                self.stopped(FakePhone(ram_answers(RamDiskState(), **{'stat -f': stat})), 'plain byte copy')

    def test_cli_action(self):
        self.assertEqual(cli.parser().parse_args(['ios17-test', 'sep-ram']).action, 'sep-ram')
        self.assertTrue(cli.parser().parse_args(['ios17-test', 'sep-ram', '--reuse-ram-xart']).reuse_ram_xart)
        self.assertFalse(cli.parser().parse_args(['ios17-test', 'sep-ram']).reuse_ram_xart)


REUSE_MEDIA = ''.join(f'    "BSD Name" = "{n}"\n    "Size" = 33554432\n    "Writable" = Yes\n' for n in ('disk0', 'disk1', 'disk1s1'))
STOPPED = {'mode': 'ram-xart', 'load_attempted': False, 'ssh_lost': False,
           'stopped': 'The RAM gigalocker is not a plain byte copy (de81b1a5a21e…, 6291456 13248 0 0 100600); stopped.'}


def reuse_answers(state=None, **changes):
    state = state or RamDiskState()
    state.nodes = ['disk0', 'disk1', 'disk1s1']
    base = {'mount; echo MNT7=': f'root_device on / (hfs, local, read-only)\ntmpfs on /mnt1 (tmpfs)\n'
                                 f'/dev/disk1s1 on /mnt7 ({state.flags})\nMNT7=dir\n',
            '"(BSD Name|Size|Writable)"': REUSE_MEDIA,
            'ls -a /mnt7': f'.\n..\n{NAME}\n',
            'kern.bootsessionuuid': 'CDBA07B4-D893-4676-BA91-3639C52113E9\n',
            'stat -f': f'{t.GL_SIZE} 13248 0 0 100600\n'}
    base.update(changes)
    return ram_answers(state, **base)


class ReuseTests(unittest.TestCase):
    """--reuse-ram-xart: the same E1 boot after a sep-ram that stopped before the SEP. Nothing is written; the RAM xART
    is re-proven and the run continues from the kernel-log baseline to LOAD SEP."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def project(self, previous=STOPPED):
        project = ram_project(Path(tempfile.mkdtemp(dir=self.root)))
        if previous is not None:
            folder = project.work / 'ios17-tests/sep/ram-20261211-044050'
            folder.mkdir(parents=True)
            (folder / 'summary.json').write_text(json.dumps(previous))
        return project

    def phone(self, answers, stream_text=FORMAT_LINE + SERVED_LOG):
        phone = FakePhone(answers, stream_text=stream_text)
        phone.pushed[f'/mnt7/{NAME}'] = GL           # the copy the stopped run made
        return phone

    def test_reuse_writes_nothing_and_reaches_the_sep(self):
        phone = self.phone(reuse_answers())
        project = self.project()
        harness = Harness(phone)
        with harness.active():
            summary = t.sep_ram(project, watch_seconds=15, reuse=True)
        sent = phone.commands
        for command in sent:
            self.assertNotRegex(command, r'hdik|newfs|mount_apfs|cat > /mnt7|chmod \d+ /mnt7|\bumount\b|\bnvram\b')
        self.assertEqual(set(phone.pushed), {'/mnt9/sep.img4', f'/mnt7/{NAME}'})
        self.assertEqual(phone.pushed[f'/mnt7/{NAME}'], GL)
        harness.confirm.assert_called_once()
        self.assertEqual(harness.confirm.call_args[0][1], 'LOAD SEP')
        first = lambda pattern: next(i for i, c in enumerate(sent) if re.search(pattern, c))
        self.assertLess(first('ls -a /mnt7'), first('gigalocker-init'))
        self.assertLess(first('stat -f'), first('gigalocker-init'))
        self.assertEqual(summary['verdict'], 'xart-served')
        self.assertTrue(summary['reused_ram_xart'])
        self.assertTrue(summary['xart_bypass_on_ram'])
        self.assertEqual(summary['b0']['storage'], 'ram image only')
        self.assertEqual(summary['gl_blocks'], 13248)
        folder = sorted((project.work / 'ios17-tests/sep').glob('ram-*'))[-1]
        for name in ('ram-disk-check-volume', 'ram-disk-check-disk0', 'ram-disk-check-disk1', 'mnt7-listing', 'gl-on-ram'):
            self.assertTrue((folder / f'{name}.txt').is_file(), name)

    def stopped(self, answers, message, project=None):
        phone = self.phone(answers)
        harness = Harness(phone)
        with harness.active(), self.assertRaisesRegex(PortError, message):
            t.sep_ram(project or self.project(), watch_seconds=15, reuse=True)
        self.assertFalse(any('seputil' in c for c in phone.commands), phone.commands)
        self.assertFalse(any(re.search(r'hdik|newfs|mount_apfs|cat > /mnt7|chmod \d+ /mnt7', c) for c in phone.commands))
        harness.confirm.assert_not_called()
        return phone

    def test_needs_a_previous_run_that_stopped_before_the_sep(self):
        for previous in (None, dict(STOPPED, load_attempted=True), dict(STOPPED, ssh_lost=True),
                         {k: v for k, v in STOPPED.items() if k != 'stopped'}, dict(STOPPED, mode='handshake')):
            with self.subTest(previous=previous):
                phone = self.stopped(reuse_answers(), 'stopped before the Secure Enclave', self.project(previous))
                self.assertEqual(phone.commands, [])

    def test_read_only_or_missing_mount_stops(self):
        self.stopped(reuse_answers(RamDiskState('apfs, local, read-only, journaled')), 'not one read-write RAM volume')
        self.stopped(reuse_answers(**{'mount; echo MNT7=': 'root_device on / (hfs, local, read-only)\nMNT7=dir\n'}),
                     'not one read-write RAM volume')

    def test_another_xart_volume_stops(self):
        self.stopped(reuse_answers(**{'apfs.util -p': '/dev/disk1s1 xART\n/dev/disk2s1 xART\n'}), 'not exactly /dev/disk1s1')

    def test_disk_outside_the_image_stops(self):
        listing = '/dev/disk0\n/dev/disk1\n/dev/disk1s1\n/dev/disk3\n'
        image = ''.join(f'    "BSD Name" = "{n}"\n' for n in ('disk0', 'disk1', 'disk1s1'))
        self.stopped(reuse_answers(HDIX_BEGIN=f'{listing}HDIX_BEGIN\n{image}HDIX_END\n'), 'not the RAM image')

    def test_nvme_stops_even_when_reusing(self):
        self.stopped(reuse_answers(**{'ls /dev/disk* 2>&1': 'AppleEmbeddedNVMeController\nNVME_END\n/dev/disk0\n'}),
                     'NVMe')

    def test_wrong_media_stops(self):
        for media in (REUSE_MEDIA.replace('Yes', 'No', 1), REUSE_MEDIA.replace('33554432', '1000204886016', 1), ''):
            with self.subTest(media=media):
                self.stopped(reuse_answers(**{'"(BSD Name|Size|Writable)"': media}), '32 MiB writable')

    def test_extra_file_on_mnt7_stops(self):
        self.stopped(reuse_answers(**{'ls -a /mnt7': f'.\n..\n{NAME}\nother\n'}), 'more than the gigalocker')

    def test_changed_copy_stops(self):
        phone = FakePhone(reuse_answers(), stream_text=FORMAT_LINE + SERVED_LOG)
        phone.pushed[f'/mnt7/{NAME}'] = GL[:-1] + b'x'
        harness = Harness(phone)
        with harness.active(), self.assertRaisesRegex(PortError, 'plain byte copy'):
            t.sep_ram(self.project(), watch_seconds=15, reuse=True)
        self.assertFalse(any('seputil' in c for c in phone.commands))


class RamdiskHelperTests(unittest.TestCase):
    """tools/xart/plusra1n-ramdisk.c: the decision rule (Mac unit test build) and the Mac resolve run refusing every
    real Mac disk (no RAM disk image of that size behind an IOHDIXController)."""

    SOURCE = Path(__file__).resolve().parents[1] / t.RAMDISK_HELPER

    def build(self, *flags):
        import shutil
        import subprocess
        if not shutil.which('clang'):
            self.skipTest('no clang')
        out = Path(self.tmp.name) / 'helper'
        subprocess.run(['clang', *flags, '-o', str(out), str(self.SOURCE)], check=True, capture_output=True)
        return out

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_decision_rule(self):
        import subprocess
        result = subprocess.run([str(self.build('-DPLUSRA1N_RAMDISK_TEST'))], capture_output=True, text=True)
        self.assertEqual((result.returncode, result.stdout.strip()), (0, 'OK'))

    def test_never_takes_a_disk_number_and_refuses_bad_input(self):
        import subprocess
        helper = str(self.build('-framework', 'IOKit', '-framework', 'CoreFoundation'))
        for args in (['resolve', '4097'], ['resolve', 'disk0'], ['write', '/dev/disk0', 'x'], ['resolve', str(512 << 20)],
                     ['write', '33554432'], ['format', '33554432'], ['resolve', str(1 << 25)]):
            result = subprocess.run([helper, *args], capture_output=True, text=True)
            self.assertEqual(result.returncode, 2, (args, result.stdout))
            self.assertTrue(result.stdout.startswith('REFUSED'), (args, result.stdout))

    def test_source_has_no_typed_device_path(self):
        text = self.SOURCE.read_text()
        self.assertNotRegex(text, r'"/dev/r?disk\d')
        self.assertIn('IOHDIXController', text)
        self.assertIn('st_rdev', text)


def t_sep_bytes():
    from test_sep_handshake17 import SEP_BYTES
    return SEP_BYTES


if __name__ == '__main__':
    unittest.main()
