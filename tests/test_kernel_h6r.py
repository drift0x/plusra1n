"""H6R (77-sep-storage-plan.md): the e3r APFS stage that lets one small external (RAM) container mount read-write while
every NVMe container stays read-only under H6 (exactly-32 MiB cave). The decision table runs the real 18 cave words through a tiny AArch64
interpreter (only the instructions the cave uses), so it tests the encoding, not a model of it. The kernel tests need
the private research kernel (k17.raw) and are skipped without it."""
import struct
import unittest
from pathlib import Path

from plusra1n import kernel_pcie_17 as kp
from plusra1n.core import PortError

K17 = Path.home() / 'Developer/plusra1n-research/ios17/k17.raw'
CAVE_VA = kp.CODE_HOLDS['H6Ra'][0]
RO_VA = CAVE_VA + 0x40                       # mov w0,#1; ret


def sx(value, bits):
    return value - (1 << bits) if value & (1 << (bits - 1)) else value


def run_cave(words, dev):
    """Execute the cave. `dev` is None (nx->dev NULL) or {offset: value}. Returns (w0, ret address offset)."""
    nx, dev_base = 0x1000, 0x8000
    mem = {nx + 0xc8: 0 if dev is None else dev_base}
    for off, value in (dev or {}).items():
        mem[dev_base + off] = value
    x = [0] * 32
    x[28] = nx
    pc, last_cmp = 0, None
    for _ in range(64):
        w = words[pc // 4]
        if w == 0xd65f03c0:                                         # ret
            return x[0] & 0xffffffff, pc
        if w & 0xffc00000 == 0xf9400000:                            # ldr x, [xn, #imm*8]
            rt, rn, imm = w & 31, (w >> 5) & 31, ((w >> 10) & 0xfff) * 8
            x[rt] = mem.get(x[rn] + imm, 0)
        elif w & 0xffc00000 == 0xb9400000:                          # ldr w, [xn, #imm*4]
            rt, rn, imm = w & 31, (w >> 5) & 31, ((w >> 10) & 0xfff) * 4
            x[rt] = mem.get(x[rn] + imm, 0) & 0xffffffff
        elif w & 0x7f000000 == 0x34000000:                          # cbz w/x
            rt, off = w & 31, sx((w >> 5) & 0x7ffff, 19) * 4
            value = x[rt] if w >> 31 else x[rt] & 0xffffffff
            if value == 0:
                pc += off
                continue
        elif w & 0xff80001f == 0xf100001f:                          # cmp x, #imm{, lsl #12}
            rn, imm = (w >> 5) & 31, (w >> 10) & 0xfff
            last_cmp = (x[rn], imm << 12 if (w >> 22) & 1 else imm)
        elif w & 0xffe0fc1f == 0xeb00001f:                          # cmp x, x
            last_cmp = (x[(w >> 5) & 31], x[(w >> 16) & 31])
        elif w & 0xff000010 == 0x54000000 and w & 15 in (1, 8):     # b.ne / b.hi (unsigned)
            a, b = last_cmp
            if (a != b) if w & 15 == 1 else (a > b):
                pc += sx((w >> 5) & 0x7ffff, 19) * 4
                continue
        elif w & 0xffe0fc00 == 0x9b007c00:                          # mul x, x, x
            x[w & 31] = (x[(w >> 5) & 31] * x[(w >> 16) & 31]) & (2 ** 64 - 1)
        elif w & 0xff800000 == 0xd2800000:                          # movz x
            x[w & 31] = ((w >> 5) & 0xffff) << (16 * ((w >> 21) & 3))
        elif w & 0xff800000 == 0x52800000:                          # movz w
            x[w & 31] = (w >> 5) & 0xffff
        else:
            raise AssertionError(f'unexpected instruction {w:08x} at +{pc:#x}')
        pc += 4
    raise AssertionError('the cave did not return')


def dev(external, count, size):
    return {0x500: external, 0x510: count, 0x4f4: size}


class CaveDecisionTests(unittest.TestCase):
    """Expected w0: 0 = no read-only mark (read-write allowed), 1 = read-only exactly as H6."""
    TABLE = [
        ('nx->dev NULL', None, 1),
        ('NVMe internal, 3906239 x 4096', dev(0, 3906239, 4096), 1),
        ('NVMe misread as external, 3906239 x 4096', dev(1, 3906239, 4096), 1),
        ('RAM container 8192 x 4096 (exactly 32 MiB)', dev(1, 8192, 4096), 0),
        ('32 MiB in 512-byte units (nx_mount rescales to 4096, kept for the arithmetic)', dev(1, 65536, 512), 0),
        ('NS_02 misread as external, 2048 x 4096 (8 MiB)', dev(1, 2048, 4096), 1),
        ('NS_02 internal, 2048 x 4096', dev(0, 2048, 4096), 1),
        ('16 MiB external image', dev(1, 4096, 4096), 1),
        ('8191 x 4096 (one block short)', dev(1, 8191, 4096), 1),
        ('8193 x 4096 (one block over)', dev(1, 8193, 4096), 1),
        ('64 MiB external image', dev(1, 16384, 4096), 1),
        ('65537 x 512 (over the count ceiling)', dev(1, 65537, 512), 1),
        ('count ceiling stops a product that would wrap to 32 MiB', dev(1, (1 << 52) + 8192, 4096), 1),
        ('external, count 0', dev(1, 0, 4096), 1),
        ('external, block size 0', dev(1, 8192, 0), 1),
        ('internal small (an internal 32 MiB disk)', dev(0, 8192, 4096), 1),
    ]

    def test_decision_table_on_the_real_words(self):
        for name, d, want in self.TABLE:
            w0, at = run_cave(kp.H6R_CAVE_NEW, d)
            self.assertEqual(w0, want, name)
            self.assertEqual(at, 0x3c if want == 0 else 0x44, name)   # the two rets

    def test_every_branch_goes_to_the_read_only_exit(self):
        for i, w in enumerate(kp.H6R_CAVE_NEW):
            if w & 0x7f000000 == 0x34000000 or w & 0xff000010 == 0x54000000:
                self.assertEqual(i * 4 + sx((w >> 5) & 0x7ffff, 19) * 4, 0x40, f'word {i}')

    # Route 1 (78 section 50): the fail-OPEN cave — read-write for ANY real block device (internal included), not only
    # the exactly-32 MiB RAM disk. Same 18 words, so every H6R pin and the layout are unchanged.
    R1_TABLE = [
        ('nx->dev NULL', None, 1),
        ('NVMe internal, 3906239 x 4096 (the whole 16 GB container)', dev(0, 3906239, 4096), 0),
        ('NVMe external misread, 3906239 x 4096', dev(1, 3906239, 4096), 0),
        ('RAM container 8192 x 4096 (still read-write, the SEP xART)', dev(1, 8192, 4096), 0),
        ('NS_02 internal, 2048 x 4096 (any real internal device is read-write now)', dev(0, 2048, 4096), 0),
        ('external, count 0', dev(1, 0, 4096), 1),
        ('internal, count 0', dev(0, 0, 4096), 1),
        ('external, block size 0', dev(1, 8192, 0), 1),
        ('internal, block size 0', dev(0, 3906239, 0), 1),
    ]

    def test_r1_decision_table_on_the_real_words(self):
        for name, d, want in self.R1_TABLE:
            w0, at = run_cave(kp.H6R_R1_CAVE_NEW, d)
            self.assertEqual(w0, want, name)
            self.assertEqual(at, 0x1c if want == 0 else 0x44, name)   # rw ret at +0x1c, ro ret at +0x44

    def test_r1_cave_is_the_same_length_and_branches_to_the_same_ro_exit(self):
        self.assertEqual(len(kp.H6R_R1_CAVE_NEW), len(kp.H6R_CAVE_NEW))
        for i, w in enumerate(kp.H6R_R1_CAVE_NEW):
            if w & 0x7f000000 == 0x34000000 or w & 0xff000010 == 0x54000000:
                self.assertEqual(i * 4 + sx((w >> 5) & 0x7ffff, 19) * 4, 0x40, f'word {i}')

    def test_call_site_targets_the_cave_and_old_call_targets_h6(self):
        site = kp.CODE_HOLDS['H6Rb'][0]
        bl = lambda w: site + sx(w & 0x3ffffff, 26) * 4
        self.assertEqual(bl(kp.CODE_HOLDS['H6Rb'][1][0]), kp.CODE_HOLDS['H6'][0])
        self.assertEqual(bl(kp.CODE_HOLDS['H6Rb'][2][0]), CAVE_VA)

    def test_h6r_is_no_pcie_variant_and_runs_last(self):
        self.assertFalse([v for v, holds in kp.VARIANTS.items() if 'H6Ra' in holds or 'H6Rb' in holds])
        self.assertEqual(kp.H6R_HOLDS, ('H6Ra', 'H6Rb'))
        src = (Path(__file__).resolve().parents[1] / 'src/plusra1n/kernel_ios17.py').read_text()
        body = src[src.index('def build_ios17_kernel'):]
        self.assertLess(body.index('apply_touch_17(project'), body.index('apply_h6r_17(patched'))
        self.assertLess(body.index('apply_display_17(project'), body.index('apply_h6r_17(patched'))
        self.assertLess(body.index('apply_h6r_17(patched'), body.index("if fmt == 'lzss':\n            # img4lib"))
        self.assertIn("apply_pcie_17(project, patched, work, pcie)", body)


@unittest.skipUnless(K17.is_file(), 'research kernel k17.raw not present')
class KernelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from plusra1n.kc import KC
        cls.kc = KC(K17)
        cls.stock = K17.read_bytes()

    def words(self, data, va, n):
        return struct.unpack_from(f'<{n}I', data, self.kc.offset(va))

    def h6(self):
        return kp.apply_code_hold(self.stock, self.kc, 'H6')

    def test_stock_words_and_pins(self):
        self.assertEqual(self.words(self.stock, CAVE_VA, 18), kp.H6R_CAVE_OLD)
        self.assertEqual(self.words(self.stock, kp.CODE_HOLDS['H6Rb'][0], 1), kp.CODE_HOLDS['H6Rb'][1])
        for va, want in kp.H6R_PINS.items():
            self.assertEqual(self.words(self.stock, va, 1)[0], want, hex(va))

    def test_full_stage_changes_exactly_19_words(self):
        base = self.h6()
        b, record = kp.apply_h6r_17(base, self.kc)
        self.assertEqual([s['id'] for s in record['sites']], ['H6Ra', 'H6Rb'])
        changed = [i for i in range(0, len(base), 4) if base[i:i + 4] != b[i:i + 4]]
        self.assertEqual(len(changed), 19)
        self.assertEqual(self.words(b, CAVE_VA, 18), kp.H6R_CAVE_NEW)
        self.assertEqual(self.words(b, kp.CODE_HOLDS['H6Rb'][0], 1), kp.CODE_HOLDS['H6Rb'][2])
        self.assertEqual(self.words(b, kp.CODE_HOLDS['H6'][0], 2), kp.H6_NEW)        # H6 entry untouched
        self.assertEqual(self.words(b, 0xfffffff0066d3538, 1), (0x94003fe2,))       # nx_rw_update still calls H6
        self.assertIs(record['data_rw'], False)                                     # the RAM-only (default) cave

    def test_route1_data_rw_writes_the_fail_open_cave_at_the_same_site(self):
        base = self.h6()
        b, record = kp.apply_h6r_17(base, self.kc, data_rw=True)
        self.assertIs(record['data_rw'], True)
        changed = [i for i in range(0, len(base), 4) if base[i:i + 4] != b[i:i + 4]]
        self.assertEqual(len(changed), 19)                                          # same 18 cave words + 1 redirect
        self.assertEqual(self.words(b, CAVE_VA, 18), kp.H6R_R1_CAVE_NEW)            # the fail-open body
        self.assertEqual(self.words(b, kp.CODE_HOLDS['H6Rb'][0], 1), kp.CODE_HOLDS['H6Rb'][2])  # same nx_mount redirect
        self.assertEqual(self.words(b, kp.CODE_HOLDS['H6'][0], 2), kp.H6_NEW)        # H6 entry untouched
        self.assertEqual(self.words(b, 0xfffffff0066d3538, 1), (0x94003fe2,))        # nx_rw_update NOT redirected (x21, not x28)

    def test_effaceable_unhold_is_the_exact_reverse_of_the_h3_hold(self):
        import tempfile
        from plusra1n.kernel_d2255_17 import hold_personality
        from plusra1n.kc import KC
        bundle, personality, key, original, held = kp.HOLDS['H3']
        held_bytes = hold_personality(self.stock, self.kc, bundle, personality, key, original, held)
        self.assertNotEqual(held_bytes, self.stock)
        with tempfile.NamedTemporaryFile(suffix='.raw') as f:
            f.write(held_bytes); f.flush()
            released, record = kp.release_effaceable_hold_17(held_bytes, KC(f.name))
        self.assertEqual(released, self.stock)                                       # round-trips to the stock kernel
        self.assertEqual((record['released'], record['value']), ('H3', original))

    def test_refuses_without_h6(self):
        with self.assertRaises(PortError):
            kp.h6r_gate(self.stock, self.kc, 'H6Ra')
        with self.assertRaises(PortError):
            kp.apply_h6r_17(self.stock, self.kc)

    def test_refuses_call_redirect_without_the_cave(self):
        with self.assertRaises(PortError):
            kp.h6r_gate(self.h6(), self.kc, 'H6Rb')

    def test_refuses_any_moved_pin(self):
        base = bytearray(self.h6())
        for va in (0xfffffff00679c854, 0xfffffff0066b2c8c, 0xfffffff0066d3538, 0xfffffff0066ccdb4,
                   0xfffffff00679ca6c, 0xfffffff0066b2b2c):
            bad = bytearray(base)
            struct.pack_into('<I', bad, self.kc.offset(va), 0xd503201f)
            with self.assertRaises(PortError, msg=hex(va)):
                kp.h6r_gate(bytes(bad), self.kc, 'H6Ra')
        bad = bytearray(base)
        struct.pack_into('<Q', bad, self.kc.offset(0xfffffff006f22fb0), 0)
        with self.assertRaises(PortError):
            kp.h6r_gate(bytes(bad), self.kc, 'H6Ra')

    def test_refuses_a_second_application(self):
        base = self.h6()
        done, _ = kp.apply_h6r_17(base, self.kc)
        with self.assertRaises(PortError):
            kp.apply_h6r_17(done, self.kc)


class Route1WiringTests(unittest.TestCase):
    """78 section 50: the Route-1 data_rw path is wired like the modem release — effaceable un-hold after the modem
    stage, the fail-open cave only on the realkeybag stage, and nothing changed for every other build."""

    def setUp(self):
        root = Path(__file__).resolve().parents[1]
        self.ios17 = (root / 'src/plusra1n/kernel_ios17.py').read_text()
        self.boot17 = (root / 'src/plusra1n/boot17.py').read_text()
        self.pcie = (root / 'src/plusra1n/kernel_pcie_17.py').read_text()

    def test_effaceable_release_reverses_h3(self):
        start = self.pcie.index('def release_effaceable_hold_17')
        nxt = self.pcie.find('\ndef ', start + 1)
        body = self.pcie[start:nxt if nxt != -1 else len(self.pcie)]
        self.assertIn("bundle, personality, key, original, held = HOLDS['H3']", body)
        self.assertIn('hold_personality(data, kc, bundle, personality, key, held, original)', body)

    def test_data_rw_runs_h6r_route1_then_effaceable_after_modem(self):
        body = self.ios17[self.ios17.index('def build_ios17_kernel'):]
        self.assertIn('apply_h6r_17(patched, KC(h6r_path), data_rw=data_rw)', body)
        self.assertLess(body.index('release_modem_hold_17(patched'), body.index('release_effaceable_hold_17(patched'))
        self.assertLess(body.index('apply_h6r_17(patched'), body.index('release_effaceable_hold_17(patched'))
        self.assertIn('if data_rw:\n            from .kernel_pcie_17 import release_effaceable_hold_17', body)

    def test_data_rw_needs_e3_and_h6r(self):
        body = self.ios17[self.ios17.index('def build_ios17_kernel'):]
        self.assertIn("require(not data_rw or (pcie == 'e3' and h6r)", body)

    def test_storage_build_passes_data_rw_only_on_the_realkeybag_stage(self):
        self.assertIn("data_rw=STORAGE_SEP == 'realkeybag'", self.boot17)


if __name__ == '__main__':
    unittest.main()
