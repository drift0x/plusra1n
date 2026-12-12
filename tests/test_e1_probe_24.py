"""78 section 24: the raw credential-manager probe on the E1 boot (iOS 17 kernel, bare ramdisk userland)."""
import inspect
import json
import struct
import tempfile
import unittest
from pathlib import Path

from plusra1n import ios17_tests as t

ROOT = Path(__file__).resolve().parents[1]
PROBE_CDHASH = '0bf2f5a221176ab47b4b4e49a388855e2b576ad6'


def der_len(n):
    if n < 0x80:
        return bytes([n])
    body = n.to_bytes((n.bit_length() + 7) // 8, 'big')
    return bytes([0x80 | len(body)]) + body


def der(tag, body):
    return bytes([tag]) + der_len(len(body)) + body


def fake_img4(cdhashes):
    entries = b''.join(bytes.fromhex(c) + bytes([2, 0]) for c in sorted(cdhashes))
    payload = struct.pack('<I', 1) + bytes(16) + struct.pack('<I', len(cdhashes)) + entries
    from plusra1n.img4 import wrap
    im4p = der(0x30, der(0x16, b'IM4P') + der(0x16, b'rtsc') + der(0x16, b'1') + der(0x04, payload))
    return wrap(im4p, der(0x30, der(0x16, b'IM4M') + der(0x02, b'\x00')))


class BundleTrustsTests(unittest.TestCase):
    def test_reads_the_bundle_trust_cache(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'trustcache.img4').write_bytes(fake_img4(['11' * 20, PROBE_CDHASH]))
            self.assertTrue(t.bundle_trusts(folder, PROBE_CDHASH))
            self.assertFalse(t.bundle_trusts(folder, '22' * 20))


class ProfileTests(unittest.TestCase):
    def test_probe_is_in_both_kernel_swap_trust_cache_profiles(self):
        for target in ('n66ap-21H461', 'n66map-21H461'):
            spec = json.loads((ROOT / 'profiles/targets' / target / 'trustcache-extra.json').read_text())
            rows = [c for c in spec['cdhashes'] if c['cdhash'] == PROBE_CDHASH]
            self.assertEqual(len(rows), 1, target)
            self.assertTrue(rows[0]['id'].startswith('acm-probe:'))
            self.assertTrue(rows[0].get('enabled', True))

    def test_probe_entry_is_not_picked_up_as_a_gpu_or_display_test(self):
        class P:
            target = 'n66ap-20B82'
            root = ROOT
        self.assertNotIn(PROBE_CDHASH, t.pinned_cdhashes(P()))


class WiringTests(unittest.TestCase):
    def test_e1_runs_the_probe_only_when_its_bundle_trusts_it(self):
        source = inspect.getsource(t.sep_ram)
        e1 = source[source.index('bundle = e1_bundle_check(project)'):source.index('if reuse:')]
        self.assertIn('probe = acmprobe_binary(project)', e1)
        self.assertIn('except PortError:', e1)
        self.assertIn("bundle_trusts(bundle['folder'], cdhash_of(probe))", e1)
        self.assertIn('probe = None', e1)
        self.assertIn("if probe is not None and any('= Yes' in line for line in watch[-3:]):", source)
        self.assertNotIn("if variant == 'stock15' and any('= Yes'", source)

    def test_e1_bundle_check_reports_its_folder(self):
        self.assertIn("'folder': str(folder)", inspect.getsource(t.e1_bundle_check))



class KeepSepNodeTests(unittest.TestCase):
    def test_option_drops_only_nosep_and_only_without_a_sep_stage(self):
        from plusra1n import sshrd
        source = inspect.getsource(sshrd.build_kernel_swap_sshrd)
        self.assertIn("if keep_sep_node:", source)
        self.assertIn("require(sep_stage is None", source)
        self.assertIn("not p['id'].startswith('NOSEP-')", source)

    def test_cli_passes_the_flag(self):
        from plusra1n import cli
        source = inspect.getsource(cli)
        self.assertIn("'--keep-sep-node'", source)
        self.assertIn("keep_sep_node=args.keep_sep_node", source)

    def test_var_size_bounds_in_earlyboot(self):
        source = (ROOT / 'tools/ios17-boot/plusra1n-earlyboot.c').read_text()
        self.assertIn('"plusra1n-varsize="', source)
        self.assertIn('mb >= 256 && mb <= 1024', source)
        self.assertIn('return 512;', source)
        from plusra1n import boot17
        self.assertTrue(256 <= boot17.VAR_SIZE_MB <= 1024)

if __name__ == '__main__':
    unittest.main()
