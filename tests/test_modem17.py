"""78-baseband-plan.md: the modem stage of the iOS 17 storage boot (Mac only)."""
import json
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from plusra1n import boot17, ios17_tests, modem17
from plusra1n.core import PortError
from plusra1n.devicetree import swap_patches
from plusra1n.kernel_pcie_17 import HOLDS, VARIANTS

ROOT = Path(__file__).resolve().parents[1]
PROFILE = {'system_boot_args': 'rd=disk1s8 debug=0x2014e -v keepsyms=1',
           'ios17_storage_extra_boot_args': 'aks-endpoint=0 ApplePMGRCPUFixedFreq=912',
           'device': {'cpid': '0x8000'}}


class KernelHoldTests(unittest.TestCase):
    def test_e3_still_holds_h2_and_the_release_reverses_exactly_it(self):
        self.assertIn('H2', VARIANTS['e3'])
        self.assertEqual(HOLDS['H2'][3:], ('baseband-pcie', 'baseband-hold'))
        src = (ROOT / 'src/plusra1n/kernel_pcie_17.py').read_text()
        body = src[src.index('def release_modem_hold_17'):src.index('def apply_pcie_17')]
        self.assertIn("bundle, personality, key, original, held = HOLDS['H2']", body)
        self.assertIn('hold_personality(data, kc, bundle, personality, key, held, original)', body)

    def test_kernel_release_runs_last_and_only_with_e3_h6r(self):
        src = (ROOT / 'src/plusra1n/kernel_ios17.py').read_text()
        self.assertIn("require(not modem or (pcie == 'e3' and h6r)", src)
        self.assertIn('apply_pcie_17(project, patched, work, pcie)', src)
        body = src[src.index('def build_ios17_kernel'):]
        self.assertLess(body.index('apply_h6r_17(patched'), body.index('release_modem_hold_17(patched'))
        self.assertLess(body.index('apply_touch_17(project'), body.index('release_modem_hold_17(patched'))
        self.assertLess(body.index('apply_display_17(project'), body.index('release_modem_hold_17(patched'))
        self.assertLess(body.index('release_modem_hold_17(patched'), body.index("if fmt == 'lzss':\n            # img4lib"))
        self.assertIn("'modem': modem_record", src)


class DevicetreeTests(unittest.TestCase):
    def test_only_the_baseband_hold_follows_the_modem(self):
        for board in ('n66ap-21H461', 'n66map-21H461'):
            spec = json.loads((ROOT / f'profiles/targets/{board}/devicetree-patches.json').read_text())
            flagged = [p['id'] for p in spec['patches'] if p.get('modem_off_only')]
            self.assertEqual(flagged, [boot17.MODEM_PATCH], board)
            off = [p['id'] for p in swap_patches(spec['patches'], pmu=True, touch_power=True, sep_stage='keybag')]
            on = [p['id'] for p in swap_patches(spec['patches'], pmu=True, touch_power=True, sep_stage='keybag', modem=True)]
            self.assertIn(boot17.MODEM_PATCH, off)
            self.assertEqual([i for i in off if i != boot17.MODEM_PATCH], on)

    def test_call_sites_read_the_kernel_receipt(self):
        for name in ('src/plusra1n/boot17.py', 'src/plusra1n/sshrd.py'):
            self.assertIn("modem=bool(kstage.get('modem'))", (ROOT / name).read_text(), name)


class StageTests(unittest.TestCase):
    def project(self):
        return SimpleNamespace(profile=PROFILE)

    def test_engine_default_keeps_the_modem_held(self):
        self.assertIn(boot17.STORAGE_MODEM, (None, 'modem'))

    def test_modem_args_only_on_the_keybag_stage(self):
        args = boot17.storage_boot_args(self.project(), 'keybag', 'modem')
        self.assertEqual(args.split()[-1], boot17.MODEM_ARG)
        boot17.require_sep_stage_args(args, 'keybag', 'modem')
        with self.assertRaises(PortError):
            boot17.require_sep_stage_args(args, 'keybag')
        plain = boot17.storage_boot_args(self.project(), 'keybag')
        self.assertNotIn(boot17.MODEM_ARG, plain.split())
        with self.assertRaises(PortError):
            boot17.require_sep_stage_args(plain, 'keybag', 'modem')
        for stage in (None, 'sep'):
            with self.assertRaises(PortError):
                boot17.storage_boot_args(self.project(), stage, 'modem')
        with self.assertRaises(PortError):
            boot17.storage_boot_args(self.project(), 'keybag', 'radio')

    def test_kernel_and_devicetree_must_agree(self):
        boot17.require_modem_stage({'modem': True}, ['X'], 'modem')
        boot17.require_modem_stage({}, [boot17.MODEM_PATCH, 'X'], None)
        for kstage, ids, modem in (({}, ['X'], 'modem'), ({'modem': True}, [boot17.MODEM_PATCH], 'modem'),
                                   ({'modem': True}, [boot17.MODEM_PATCH], None), ({}, ['X'], None)):
            with self.assertRaises(PortError):
                boot17.require_modem_stage(kstage, ids, modem)

    def test_bbfs_program_is_registered(self):
        self.assertEqual(boot17.F0_TASKS['finish-obliteration'], boot17.BBFS_PROGRAM)
        self.assertEqual(boot17.PROGRAMS['plusra1n-bbfs'], 'entitlements.plist')
        build = (ROOT / 'src/plusra1n/boot17.py').read_text()
        self.assertIn("h6r=STORAGE_SEP is not None, modem=STORAGE_MODEM is not None", build)
        self.assertIn("'START MODEM'", build)
        self.assertIn("'modem': STORAGE_MODEM", build)

    def test_pins_are_the_verified_backup_and_firmware(self):
        for board in ('n66ap-21H461', 'n66map-21H461'):
            pin = json.loads((ROOT / f'profiles/targets/{board}/{boot17.BBFS_PIN}').read_text())
            self.assertEqual(pin['sha256'], 'f91c49595e45ed4b4c36c147453eb9ccf5b720ad9787f9b884ea37c3f4502b0e')
            self.assertEqual(pin['size'], 1048576)
            self.assertEqual(pin['firmware_sha256'], '3c07e6f89fcb172e8e8ca5b644aa2c4dae49a4e1dfb34498afd147ade2a15394')
            self.assertFalse(pin['file'].startswith('/'))

    def test_install_payload_carries_the_bbfs_copy(self):
        src = (ROOT / 'src/plusra1n/install17.py').read_text()
        self.assertIn("bbfs_files = {f'{BBFS_SHARE}/efs1.bin': bbfs['sha256']}", src)
        self.assertIn("'bbfs_files': built.get('bbfs_files', {})", src)
        self.assertIn('check_modem_block17(project, ssh)', src)


class BbfsSourceTests(unittest.TestCase):
    source = (ROOT / 'tools/ios17-boot/plusra1n-bbfs.c').read_text()

    def code(self):
        return re.sub(r'/\*.*?\*/', '', self.source, flags=re.S)

    def body(self, name):
        code = self.code()
        start = code.index(name)
        nxt = re.search(r'\n(?:static |int main)', code[start + 1:])
        return code[start:start + 1 + nxt.start()] if nxt else code[start:]

    def test_constants_match_the_engine(self):
        self.assertIn(f'#define GATE_ARG "{boot17.MODEM_ARG}"', self.source)
        self.assertIn(f'#define SOURCE "{boot17.BBFS_SHARE}/efs1.bin"', self.source)
        self.assertIn(f'#define MODEM_FW "{boot17.MODEM_FIRMWARE}"', self.source)
        self.assertIn('#define MODEM_FW_HELD MODEM_FW ".plusra1n-held"', self.source)
        self.assertEqual(boot17.MODEM_FIRMWARE_HELD, boot17.MODEM_FIRMWARE + '.plusra1n-held')
        self.assertIn('#define WIRELESS_ID 25', self.source)

    def test_without_the_boot_arg_it_writes_nothing(self):
        main = self.body('int main(void)')
        self.assertIn('if (!boot_arg_present(GATE_ARG)) return 0;', main)
        self.assertLess(main.index('boot_arg_present(GATE_ARG)'), main.index('open(LOG'))

    def test_every_gate_before_any_write(self):
        main = self.body('int main(void)')
        self.assertLess(main.index('gates()'), main.index('make_dir(BBFS'))
        gates = self.body('static const char *gates(void)')
        order = [gates.index(k) for k in ('"tmpfs"', 'mounted_on(BASEBAND_DATA)', 'WIRELESS_ID', 'dir_empty(BASEBAND_DATA)',
                                          'lstat(MODEM_FW', 'MODEM_FW_HELD', 'PLUSRA1N_EFS_SHA256')]
        self.assertEqual(order, sorted(order))
        for forbidden in ('mkdir', 'open(', 'unlink', 'rename', 'chown', 'chmod'):
            self.assertNotIn(forbidden, gates, forbidden)

    def test_writes_only_the_ram_copy(self):
        calls = re.sub(r'"(?:[^"\\\n]|\\.)*"', '""', self.code())
        for forbidden in ('mount(', 'unmount(', 'nvram', 'IORegistry', 'rename(', 'system(', 'posix_spawn', 'execv'):
            self.assertNotIn(forbidden, calls, forbidden)
        self.assertEqual(re.findall(r'unlink\((\w+)\)', calls), ['EFS'])
        self.assertEqual(sorted(re.findall(r'make_dir\(([A-Z]\w*),', self.code())), ['BACKUP', 'BBFS'])
        self.assertIn('O_RDWR | O_CREAT | O_EXCL | O_NOFOLLOW, 0600', self.code())
        self.assertIn('#define BASEBAND_DATA VAR "/wireless/baseband_data"', self.source)


class FakeSSH:
    def __init__(self):
        self.scripts = []

    def script(self, script, timeout=180, label=None, live=False):
        self.scripts.append(script)


class ModemBlockTests(unittest.TestCase):
    def run_block(self, states, restore=False):
        project, ssh = mock.MagicMock(), FakeSSH()
        seq = iter(states)
        with mock.patch.object(modem17, 'firmware_pin', return_value='a' * 64), \
                mock.patch.object(modem17, 'firmware_states', side_effect=lambda *a: next(seq)), \
                mock.patch.object(modem17, 'confirm_action') as confirm:
            modem17.block_modem17(project, ssh, mock.MagicMock(), verify=lambda: {'installation_id': 'x'}, restore=restore)
        return ssh, confirm, project

    def test_hold_renames_aside_after_the_token(self):
        ssh, confirm, project = self.run_block([('ours', 'absent'), ('absent', 'ours')])
        self.assertEqual(confirm.call_args[0][1], modem17.TOKEN)
        script = ssh.scripts[0]
        self.assertIn(f'mv /mnt8{boot17.MODEM_FIRMWARE} /mnt8{boot17.MODEM_FIRMWARE_HELD}', script)
        self.assertIn(f'[ ! -e /mnt8{boot17.MODEM_FIRMWARE_HELD} ]', script)
        self.assertNotRegex(script, r'\brm\b|\bcp\b')
        self.assertEqual(project.record.call_args[0][1]['state'], 'held')

    def test_restore_renames_back(self):
        ssh, confirm, project = self.run_block([('absent', 'ours'), ('ours', 'absent')], restore=True)
        self.assertEqual(confirm.call_args[0][1], modem17.RESTORE_TOKEN)
        self.assertIn(f'mv /mnt8{boot17.MODEM_FIRMWARE_HELD} /mnt8{boot17.MODEM_FIRMWARE}', ssh.scripts[0])
        self.assertEqual(project.record.call_args[0][1]['state'], 'restored')

    def test_refuses_foreign_or_odd_states(self):
        for states in ([('foreign', 'absent')], [('ours', 'foreign')], [('absent', 'absent')], [('ours', 'ours')]):
            with self.assertRaises(PortError, msg=str(states)):
                self.run_block(states)

    def test_already_held_writes_nothing(self):
        ssh, confirm, _ = self.run_block([('absent', 'ours')])
        confirm.assert_not_called()
        self.assertEqual(ssh.scripts, [])


class ModemFindingsTests(unittest.TestCase):
    MODEM = 'rd=disk1s8 plusra1n-sep=1 plusra1n-keybag=1 plusra1n-modem=1'
    SERVED = 'modem file system in RAM: /private/var/wireless/baseband_data/bbfs/efs1.bin (1048576 bytes…)\n'
    HELD = 'Mav13.Release.bbfw.plusra1n-held\nall_flash\nramdisk\n'

    def test_clean_modem_boot(self):
        self.assertEqual(ios17_tests.modem_findings(self.MODEM, self.SERVED, 'ABM: boot ok\n', self.HELD), [])

    def test_each_alarm(self):
        f = ios17_tests.modem_findings
        self.assertTrue(f(self.MODEM, 'REFUSED: something\n', '', self.HELD))
        self.assertTrue(f(self.MODEM, self.SERVED, '', 'Mav13.Release.bbfw\n'))
        self.assertTrue(f('rd=disk1s8 plusra1n-keybag=1', 'start (1)\n', '', ''))
        for word in ('EraseEFS', 'UpdateMain', 'UpdateGold', 'SyncCalibration', 'SyncStatic', 'ProvisionQuery'):
            self.assertTrue(f(self.MODEM, self.SERVED, f'BBUpdater:  0001:{word}\n', self.HELD), word)
        self.assertTrue(f(self.MODEM, self.SERVED, 'x: Baseband Update is complete!\n', self.HELD))

    def test_quiet_on_other_boots(self):
        self.assertEqual(ios17_tests.modem_findings('rd=disk1s8 plusra1n-keybag=1', 'cat: no such file\n', '',
                                                    'Mav13.Release.bbfw\n'), [])

    def test_sep_check_wiring(self):
        src = (ROOT / 'src/plusra1n/ios17_tests.py').read_text()
        self.assertIn("found['alarms'] += modem_findings(bootargs, saved['plusra1n-bbfs.log'], saved['abm-logs'], "
                      "saved['modem-firmware'])", src)
        self.assertIn('/private/var/log/plusra1n-bbfs.log', ios17_tests.SEP_BOOT_LOGS)


if __name__ == '__main__':
    unittest.main()


def fake_cache(pages=3, shift=14):
    """A minimal dyld cache file: header 'dyld_v1', code pages, then a SuperBlob with one SHA-256 CodeDirectory."""
    import hashlib
    import struct
    size = pages << shift
    code = bytearray(size)
    code[:16] = b'dyld_v1   arm64\0'
    for i in range(16, size, 4):
        struct.pack_into('<I', code, i, (i * 2654435761) & 0xffffffff)
    hash_off = 0x58
    cd_len = hash_off + 32 * pages
    struct.pack_into('<QQ', code, 0x28, size, 12 + 8 + cd_len)            # code signature offset, size
    def cd_bytes(data):
        cd = bytearray(cd_len)
        struct.pack_into('>IIIIIIIIIBBBB', cd, 0, 0xfade0c02, cd_len, 0x20400, 0, hash_off, 0x50, 0, pages, size,
                         32, 2, 0, shift)
        for p in range(pages):
            cd[hash_off + 32 * p:hash_off + 32 * (p + 1)] = hashlib.sha256(bytes(data[p << shift:(p + 1) << shift])).digest()
        return bytes(cd)
    sb = struct.pack('>III', 0xfade0cc0, 12 + 8 + cd_len, 1) + struct.pack('>II', 0, 20)
    return bytes(code) + sb + cd_bytes(code)


class CachePatchTests(unittest.TestCase):
    def test_rehash_updates_only_the_edited_page(self):
        import hashlib
        import struct
        from plusra1n.system_patches import cache_codedirectory, rehash_cache
        data = fake_cache()
        offset = (1 << 14) + 0x40                                # in page 1
        old = struct.unpack_from('<I', data, offset)[0]
        patched = bytearray(data)
        struct.pack_into('<I', patched, offset, 0x5280072a)
        out, cdhash = rehash_cache(data, bytes(patched), [(offset, old, 0x5280072a)])
        cd, length, hashes, shift, pages, limit = cache_codedirectory(out)
        for page in range(pages):
            self.assertEqual(hashlib.sha256(out[page << shift:(page + 1) << shift]).digest(),
                             out[hashes + 32 * page:hashes + 32 * (page + 1)])
        self.assertEqual(sum(1 for a, b in zip(data, out) if a != b),
                         sum(1 for a, b in zip(data[offset:offset + 4], out[offset:offset + 4]) if a != b) + 32)
        self.assertEqual(cdhash, hashlib.sha256(out[cd:cd + length]).hexdigest()[:40])

    def test_rehash_refuses_a_change_outside_the_edits(self):
        import struct
        from plusra1n.system_patches import rehash_cache
        data = fake_cache()
        patched = bytearray(data)
        struct.pack_into('<I', patched, (1 << 14) + 0x40, 0x5280072a)
        patched[(2 << 14) + 8] ^= 0xff                           # page 2 changed, no edit there
        with self.assertRaises(PortError):
            rehash_cache(data, bytes(patched), [((1 << 14) + 0x40, 0, 0x5280072a)])

    def test_spec_words_are_the_planned_instructions(self):
        from plusra1n.system_patches import COMMANDS, PATCHES_BY_BUILD
        spec = PATCHES_BY_BUILD['21H461']['telephony-modem-vendor']
        self.assertEqual(spec['kind'], 'dyld-cache')
        self.assertEqual(spec['path'], 'System/Library/Caches/com.apple.dyld/dyld_shared_cache_arm64.07')
        base = 0x1948b4000
        self.assertEqual([o + base for o, _, _ in spec['edits']], list(range(0x1961187b0, 0x1961187c4, 4)))
        # mov w10,#57; str w10,[x9,#0x628]; mov w10,#1; str w10,[x9,#0x62c]; str w10,[x9,#0x630] (clang-assembled)
        self.assertEqual([n for _, _, n in spec['edits']],
                         [0x5280072a, 0xb906292a, 0x5280002a, 0xb9062d2a, 0xb906312a])
        # replaced: the three zero stores and the two duplicate adrp x9 (the first adrp at 0x1961187ac is kept)
        self.assertEqual([o for _, o, _ in spec['edits']],
                         [0xb906293f, 0xf02f4ea9, 0xb9062d3f, 0xf02f4ea9, 0xb906313f])
        self.assertEqual(COMMANDS['telephony-modem-vendor'], ('install17 modem-vendor', 'install17 modem-vendor-restore'))

    def test_install17_and_cli_wiring(self):
        install17 = (ROOT / 'src/plusra1n/install17.py').read_text()
        cli = (ROOT / 'src/plusra1n/cli.py').read_text()
        for step in ("'modem-vendor-build'", "'modem-vendor'", "'modem-vendor-restore'"):
            self.assertIn(step, install17)
            self.assertIn(step, cli)
        self.assertIn("MODEM_VENDOR = 'telephony-modem-vendor'", install17)
