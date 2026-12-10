"""iOS 17 (21H461) backboardd proximity patch and its storage-boot trust-cache wiring (67-touch-t4f-plan.md).
No phone; the real-binary test runs only where install17 prox-build has extracted the original."""

import hashlib
import struct
import unittest
from pathlib import Path

from plusra1n.core import PortError
from plusra1n.system_patches import NOP, PATCHES_BY_BUILD, installed_cdhashes, patch_bytes, patch_spec

ROOT = Path(__file__).resolve().parents[1]
SPEC = PATCHES_BY_BUILD['21H461']['backboardd-proximity']
REAL = Path.home() / 'Plusra1n/work/targets/n66ap-21H461/system-patches/backboardd-proximity.original'
CD = '10e67a8b3e5026c9fb338bb87fc5d3ab83757c93'


class FakeProject:
    def __init__(self, stages, build='21H461'):
        self.stages = stages
        self.profile = {'target': {'build': build, 'version': '17.7.11'}}

    def read_state(self):
        return {'stages': self.stages}


class Spec21H461Tests(unittest.TestCase):
    def test_pinned_original_and_edits(self):
        self.assertEqual(SPEC['path'], 'usr/libexec/backboardd')
        self.assertEqual(SPEC['identifier'], 'com.apple.backboardd')
        self.assertEqual(SPEC['original_sha256'], '6e362a46a2b46eb2741ecc6fcb50ffecb2fbc299641159045475361e62b34634')
        self.assertEqual(SPEC['edits'], [(0x59770, 0xb40007a0, NOP), (0x59780, 0x54000721, NOP)])

    def test_same_instruction_words_as_the_ios16_patch(self):
        words = lambda b: [(o, r) for _, o, r in PATCHES_BY_BUILD[b]['backboardd-proximity']['edits']]
        self.assertEqual(words('21H461'), words('20H392'))

    def test_spec_selected_by_build(self):
        self.assertEqual(patch_spec(FakeProject({}), 'backboardd-proximity')['original_sha256'][:8], '6e362a46')

    def test_no_haptics_patch_defined_for_17(self):
        with self.assertRaises(PortError):
            patch_spec(FakeProject({}), 'virtualaudio-haptics')

    def test_nops_exactly_the_two_branches(self):
        data = bytearray(0x60000)
        for offset, original, _ in SPEC['edits']:
            struct.pack_into('<I', data, offset, original)
        data = bytes(data)
        out = patch_bytes(data, {**SPEC, 'original_sha256': hashlib.sha256(data).hexdigest()})
        self.assertEqual([struct.unpack_from('<I', out, o)[0] for o, _, _ in SPEC['edits']], [NOP, NOP])
        self.assertEqual(sum(1 for a, b in zip(data, out) if a != b), 8)

    def test_real_original_if_present(self):
        if not REAL.is_file():
            self.skipTest('21H461 backboardd not extracted on this Mac (install17 prox-build)')
        data = REAL.read_bytes()
        out = patch_bytes(data, {**SPEC, 'build_label': '21H461'})
        self.assertEqual(sum(1 for a, b in zip(data, out) if a != b), 8)


class TrustCacheTests(unittest.TestCase):
    def test_trusted_only_while_installed_with_a_cdhash(self):
        key = f'system-patch:backboardd-proximity={CD}'
        self.assertEqual(installed_cdhashes(FakeProject({})), {})
        self.assertEqual(installed_cdhashes(FakeProject({'system-patch-backboardd-proximity':
                                                         {'state': 'installed', 'cdhash': CD}})), {key: CD})
        self.assertEqual(installed_cdhashes(FakeProject({'system-patch-backboardd-proximity':
                                                         {'state': 'restored', 'build': '21H461'}})), {})
        # an iOS 16 record (no cdhash, re-signed only) adds nothing
        self.assertEqual(installed_cdhashes(FakeProject({'system-patch-backboardd-proximity':
                                                         {'state': 'installed', 'patched_sha256': 'a' * 64}})), {})

    def test_bad_recorded_cdhash_is_refused(self):
        with self.assertRaises(PortError):
            installed_cdhashes(FakeProject({'system-patch-backboardd-proximity': {'state': 'installed', 'cdhash': 'XYZ'}}))

    def test_unfinished_install_or_restore_blocks_build_and_boot(self):
        for state in ('installing', 'restoring'):
            with self.assertRaises(PortError):
                installed_cdhashes(FakeProject({'system-patch-backboardd-proximity': {'state': state, 'cdhash': CD}}))

    def test_new_cdhash_changes_the_boot_check_names(self):
        names = [sorted(installed_cdhashes(FakeProject({'system-patch-backboardd-proximity':
                                                        {'state': 'installed', 'cdhash': c}}))) for c in (CD, 'b' * 40)]
        self.assertNotEqual(names[0], names[1])


class WiringTests(unittest.TestCase):
    """Source checks, the same style as test_agx_userland17: the order of the safety steps matters."""

    def setUp(self):
        self.boot = (ROOT / 'src/plusra1n/boot17.py').read_text()
        self.install17 = (ROOT / 'src/plusra1n/install17.py').read_text()
        self.patches = (ROOT / 'src/plusra1n/system_patches.py').read_text()

    def test_storage_bundle_adds_and_records_the_patched_cdhashes(self):
        self.assertIn('**gpu_userland, **system_patches, **storage_tests', self.boot)
        self.assertIn("'system_patches': sorted(system_patches)", self.boot)

    def test_boot_refuses_a_bundle_that_does_not_match_before_any_phone_action(self):
        check = "sorted(record.get('system_patches') or []) == sorted(patched_cdhashes(other))"
        self.assertIn(check, self.boot)
        boot = self.boot[self.boot.index('def boot_storage17'):]
        self.assertLess(boot.index(check), boot.index('confirm_action('))
        self.assertLess(boot.index(check), boot.index("'gaster'"))

    def test_ios17_install_uses_the_ios17_target_check_and_records_a_cdhash(self):
        prox = self.install17[self.install17.index('def install_prox17'):self.install17.index('def run(')]
        self.assertIn('verify=lambda: verify_target17(project, writer, ssh)', prox)
        self.assertIn("restore_command='install17 prox-restore'", prox)
        self.assertIn("'cdhash': file_cdhash(out)", self.patches)
        self.assertIn('verify()', self.patches)

    def test_live_file_is_replaced_only_after_the_upload_is_checked_and_the_change_is_marked(self):
        body = self.patches[self.patches.index('def install('):]
        upload = body.index('ssh.upload(')
        staged = body.index("remote_sha256(ssh, staging) == receipt['patched_sha256']")
        marked = body.index("{'state': 'installing', **receipt}")
        move = body.index("f'mv {shlex.quote(staging)} {shlex.quote(live)}")
        self.assertLess(body.index('verify()'), upload)
        self.assertLess(upload, staged)
        self.assertLess(staged, marked)
        self.assertLess(marked, move)
        self.assertLess(body.index("{'state': 'restoring'"), body.index("cp -p {shlex.quote(backup)} {shlex.quote(live)}"))

    def test_rootfs_reinstall_drops_system_patch_records(self):
        rootfs = self.install17[self.install17.index('def install_rootfs17'):self.install17.index('def verify_target17')]
        self.assertIn("name.startswith('system-patch-')", rootfs)

    def test_prox_is_never_part_of_install17_all(self):
        all_branch = self.install17.split("        else:\n            install_rootfs17(project, ssh, writer, media)")[1]
        self.assertNotIn('install_prox17', all_branch)

    def test_check_compares_the_file_on_disk1s8_read_only(self):
        check = self.install17[self.install17.index('def check17'):self.install17.index('def build_gpu17')]
        self.assertIn('remote_sha256(ssh,', check)
        self.assertNotIn('ssh.script(', check)
        self.assertNotIn('upload(', check)

    def test_cli_offers_the_three_steps(self):
        cli = (ROOT / 'src/plusra1n/cli.py').read_text()
        for step in ("'prox-build'", "'prox'", "'prox-restore'"):
            self.assertIn(step, cli)


class HidwatchTests(unittest.TestCase):
    def test_pinned_and_enabled_in_the_storage_test_list(self):
        import json
        spec = json.loads((ROOT / 'profiles/targets/n66ap-21H461/storage-test-cdhashes.json').read_text())
        entry = [p for p in spec['programs'] if 'hidwatch' in p['id']]
        self.assertEqual(len(entry), 1)
        self.assertTrue(entry[0]['enabled'])
        self.assertRegex(entry[0]['cdhash'], r'^[0-9a-f]{40}$')

    def test_receive_only(self):
        src = (ROOT / 'tools/ios17-tests/hidwatch/hidwatch.c').read_text()
        self.assertIn('CreateWithType(kCFAllocatorDefault, 1 /* monitor */', src)
        for forbidden in ('CopyEvent', 'SetProperty', 'DispatchEvent', 'IOHIDServiceClientSetProperty'):
            self.assertNotIn(forbidden, src.replace('copyEvent (doc 56', ''))


if __name__ == '__main__':
    unittest.main()
