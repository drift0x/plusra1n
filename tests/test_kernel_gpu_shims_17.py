import hashlib
import inspect
import re
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

from plusra1n.core import PortError
from plusra1n import kernel_gpu_shims_17 as S

ROOT = Path(__file__).resolve().parents[1]
RESEARCH = Path.home() / 'Developer/plusra1n-research/ios17'
KC_IN = RESEARCH / '2026-12-05-gpu/kgpu-in.raw'      # the GPU stage input (PCIe e2 output), still IOGPUFamily 93.40.4
DONOR = RESEARCH / 'k16-ipad6f.raw'
HAVE_XCRUN = shutil.which('xcrun') is not None


def wrap(code: bytes, va: int) -> bytes:
    """A minimal arm64 Mach-O holding `code` at `va`, for llvm-objdump."""
    off, seg_size = 0x4000, 72 + 80
    seg = struct.pack('<II16sQQQQiiII', 25, seg_size, b'__TEXT', va, len(code), off, len(code), 5, 5, 1, 0)
    sec = struct.pack('<16s16sQQIIIIIIII', b'__text', b'__TEXT', va, len(code), off, 2, 0, 0, 0x80000400, 0, 0, 0)
    mh = struct.pack('<IiiIIIII', 0xfeedfacf, 0x0100000c, 0, 2, 1, seg_size, 0, 0)
    head = mh + seg + sec
    return head + bytes(off - len(head)) + code


def disassemble(code: bytes, va: int) -> list[tuple[int, str]]:
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / 'shim.o'
        path.write_bytes(wrap(code, va))
        out = subprocess.run(['xcrun', 'llvm-objdump', '-d', '--no-show-raw-insn', str(path)],
                             capture_output=True, text=True, check=True).stdout
    rows = []
    for line in out.splitlines():
        m = re.match(r'([0-9a-f]{16}):\s+(.*)', line)
        if m:
            rows.append((int(m[1], 16), re.sub(r'\s+', ' ', re.sub(r' ?<[^>]*>| ?;.*', '', m[2])).strip()))
    return rows


class StaticTests(unittest.TestCase):
    def test_blob_is_pinned_and_labels_fit(self):
        code = S.blob()
        self.assertEqual(len(code), S.BLOB_SIZE)
        self.assertEqual(S.shim_source()[1], {**S.LABELS, 'size': S.BLOB_SIZE})
        self.assertLessEqual(S.CAVE + S.BLOB_SIZE, S.SLOT_TEXT_END)
        self.assertTrue(S.DATA_65_END <= S.TABLE and S.TABLE + S.TABLE_SIZE <= S.SLOT_DATA_END)

    def test_targets_are_the_g1_addresses_of_the_65_bodies(self):
        t = S.targets()
        self.assertEqual({k: hex(v) for k, v in t.items()}, {
            'sel10': '0xfffffff005fdafb4', 'sel11': '0xfffffff005fdb83c', 'sel12': '0xfffffff005fdb980',
            'queue_lookup': '0xfffffff005fdb30c', 'submit': '0xfffffff005fe2d90', 'sel20': '0xfffffff005fdb158',
            'copyin': '0xfffffff007332edc', 'copyout': '0xfffffff00733334c',
            'kcmd_epilogue': '0xfffffff005fe43ac', 'kcmd_default': '0xfffffff005fe3df0'})
        self.assertEqual((hex(S.UC_VTABLE), hex(S.AGX_UC_VTABLE)), ('0xfffffff006e0f418', '0xfffffff006e188d8'))
        self.assertEqual({k: hex(v) for k, v in S.DISPATCH.items()},
                         {'full': '0xfffffff006e0fa90', 'restricted': '0xfffffff006e0ff40'})

    def test_kcmd_branch_is_a_bhi_to_kcmd(self):
        word = S.kcmd_branch()
        self.assertEqual(word & 0xff00001f, 0x54000008)                    # B.cond, HI
        imm = (word >> 5) & 0x7ffff
        imm -= (1 << 19) if imm & (1 << 18) else 0
        self.assertEqual(S.slot(S.KCMD_BHI) + 4 * imm, S.CAVE + S.LABELS['kcmd'])
        # the original: b.hi to the invalid-type default
        imm = (S.KCMD_BHI_OLD >> 5) & 0x7ffff
        self.assertEqual(S.KCMD_BHI + 4 * imm, S.KCMD_DEFAULT)

    @unittest.skipUnless(HAVE_XCRUN, 'Xcode clang not available')
    def test_source_assembles_to_the_blob(self):
        source, _ = S.shim_source()
        with tempfile.TemporaryDirectory() as temp:
            s, o = Path(temp) / 'shim.s', Path(temp) / 'shim.o'
            s.write_text(source)
            subprocess.run(['xcrun', 'clang', '-target', 'arm64-apple-ios16.1', '-c', str(s), '-o', str(o)],
                           check=True, capture_output=True)
            relocs = subprocess.run(['xcrun', 'llvm-objdump', '-r', str(o)], capture_output=True, text=True).stdout
            text = subprocess.run(['xcrun', 'llvm-objdump', '--section=__text', '--full-contents', str(o)],
                                  capture_output=True, text=True, check=True).stdout
        self.assertNotIn('ARM64_RELOC', relocs)
        words = ''.join(''.join(line.split()[1:5]) for line in text.splitlines() if re.match(r'\s*[0-9a-f]{4,} ', line))
        self.assertEqual(words[:2 * S.BLOB_SIZE], S.BLOB_HEX)

    @unittest.skipUnless(HAVE_XCRUN, 'Xcode llvm-objdump not available')
    def test_disassembly_reaches_exactly_the_pinned_targets(self):
        rows = disassemble(S.blob(), S.CAVE)
        self.assertEqual(len(rows), S.BLOB_SIZE // 4)
        calls = [(va - S.CAVE, text) for va, text in rows if text.split()[0] in ('bl', 'b', 'b.ls', 'adrp', 'adr')]
        c = S.CAVE
        self.assertEqual(calls, [
            (0xc, 'adrp x9, 0xfffffff007b34000'),
            (0x14, f'adr x10, {c + S.LABELS["trap0"]:#x}'), (0x20, f'adr x10, {c + S.LABELS["trap1"]:#x}'),
            (0x2c, f'adr x10, {c + S.LABELS["trap2"]:#x}'), (0x38, f'adr x10, {c + S.LABELS["trap3"]:#x}'),
            (0xa4, 'bl 0xfffffff007332edc'), (0xb4, 'bl 0xfffffff005fdb30c'), (0xdc, 'bl 0xfffffff005fe2d90'),
            (0x110, 'b 0xfffffff005fdafb4'), (0x118, 'b 0xfffffff005fdb83c'),
            (0x13c, 'bl 0xfffffff005fdb980'), (0x15c, 'bl 0xfffffff00733334c'),
            (0x194, 'bl 0xfffffff005fdb158'),
            (0x1b8, 'b.ls 0xfffffff005fe43ac'), (0x1bc, 'b 0xfffffff005fe3df0')])
        text = dict((va - S.CAVE, t) for va, t in rows)
        self.assertEqual(text[0x10], 'add x9, x9, #0xc40')                 # TABLE
        self.assertEqual([text[o] for o in (0x44, 0x48)], ['mov w10, #0x18', 'umaddl x0, w2, w10, x9'])
        self.assertEqual(text[0x84], 'cmp x2, #0x40')                      # trap 0: 93's size limit
        self.assertEqual([text[o] for o in (0xc0, 0xc4, 0xc8)],             # selector 26's entry-size check
                         ['ldr x8, [x0, #0x530]', 'ldr w8, [x8, #0x258]', 'cmp x20, x8'])
        self.assertEqual([text[o] for o in range(0x180, 0x1a4, 4)], [       # selector 20: 93's struct shape
            'ldr x19, [x2, #0x58]', 'ldr x8, [x2, #0x20]', 'ldr x20, [x8]', 'ldr x0, [x0, #0x120]', 'mov x1, x19',
            'bl 0xfffffff005fdb158', 'cmp w0, #0x0', 'csel x8, x20, xzr, eq', 'str x8, [x19, #0x10]'])
        self.assertEqual([text[o] for o in (0x1b0, 0x1b4)], ['sub w9, w24, #0xb', 'cmp w9, #0x3'])
        # every function ends in ret or a tail branch
        self.assertEqual([o for o, t in text.items() if t == 'ret'], [0x4c, 0x54, 0x108, 0x170, 0x1ac])

    def test_cli_and_builder_wiring(self):
        from plusra1n.kernel_ios17 import build_ios17_kernel
        self.assertIs(inspect.signature(build_ios17_kernel).parameters['gpu_shims'].default, False)
        src = (ROOT / 'src/plusra1n/kernel_ios17.py').read_text()
        self.assertIn("require(gpu or not gpu_shims, '--gpu-shims patches the re-hosted GPU stack: add --gpu.')", src)
        self.assertIn('apply_gpu_17(project, patched, work, shims=gpu_shims)', src)
        cli = (ROOT / 'src/plusra1n/cli.py').read_text()
        self.assertIn("'--gpu-shims'", cli)
        self.assertIn('gpu_shims=args.gpu_shims', cli)
        from plusra1n.kernel_gpu_17 import apply_gpu_17
        self.assertIs(inspect.signature(apply_gpu_17).parameters['shims'].default, False)


@unittest.skipUnless(KC_IN.is_file() and DONOR.is_file(), 'GPU stage input or the 16.7.16 iPad donor not present on this Mac')
class EvidenceTests(unittest.TestCase):
    """The shims are ports of the 93 code in the stage input; these pin what they were derived from."""
    @classmethod
    def setUpClass(cls):
        from plusra1n.kc import KC
        cls.k17, cls.donor = KC(KC_IN), KC(DONOR)

    def q(self, k, va):
        return struct.unpack('<Q', k.read(va, 8))[0]

    def test_93_traps_and_selector_20_shape(self):
        # 93's IOGPUDeviceUserClient sits at the same vtable address; its slot 185 is the trap override
        self.assertEqual(self.q(self.k17, S.UC_VTABLE + 8 * S.TRAP_SLOT), 0xfffffff005fc91b0)
        for table in (0xfffffff006e103f0, 0xfffffff006e10450):
            self.assertEqual([struct.unpack('<QQQ', self.k17.read(table + 24 * i, 24)) for i in range(4)],
                             [(0, f, 0) for f in (0xfffffff005fc8d28, 0xfffffff005fc8df4, 0xfffffff005fc8dfc,
                                                   0xfffffff005fc8e04)])
        for table in (0xfffffff006e0fa90, 0xfffffff006e0ff40):
            self.assertEqual(struct.unpack('<Q4I', self.k17.read(table + 24 * S.SEL20, 24)),
                             (0xfffffff005fc7cc8, *S.SEL20_NEW_COUNTS))

    def test_xnu_copyin_copyout_are_what_93_imports(self):
        # 93's stubs 0x5feb308 / 0x5feb314 (called by traps 0 and 3) load these GOT words
        for stub, got, name in ((0xfffffff005feb308, 0xfffffff006e0eb48, 'copyin'),
                                (0xfffffff005feb314, 0xfffffff006e0eb50, 'copyout')):
            adrp, ldr, br = struct.unpack('<3I', self.k17.read(stub, 12))
            self.assertEqual((adrp & 0x9f00001f, ldr & 0xffc003ff, br), (0x90000010, 0xf9400210, 0xd61f0200))
            self.assertEqual(((ldr >> 10) & 0xfff) * 8, got & 0xfff)
            self.assertEqual(self.q(self.k17, got), S.XNU[name][0])
            self.assertEqual(self.k17.read(S.XNU[name][0], 32).hex(), S.XNU[name][1])

    def test_xnu_trap_dispatch_calls_func_with_target_and_six_args(self):
        # iokit_user_client_trap: getTargetAndTrapForIndex(&target, index) via slot 185, then (target->*func)(p1..p6)
        raw = self.k17.read(0xfffffff007830f28, 0x58)
        self.assertEqual(raw.hex(), '620a40b9880240f908e542f9e1230091e00314aa00013fd6e90740f91f0000f1241940fae0010054'
                                    '08ac40a96a0140924c0108aa6c0100b420058b8b6a0000b4090040f9284968f8610a41a9631242a9'
                                    '651a43a900013fd6')
        words = struct.unpack('<22I', raw)
        self.assertEqual(words[2], 0xf942e508)                            # ldr x8, [x8, #0x5c8]  (slot 185)
        self.assertEqual(words[5], 0xd63f0100)                            # blr x8 -> IOExternalTrap *
        self.assertEqual(words[10], 0xa940ac08)                           # ldp x8, x11, [x0, #0x8]: func, adj
        self.assertEqual(words[18:22], (0xa9410a61, 0xa9421263, 0xa9431a65, 0xd63f0100))  # p1..p6, blr func

    def test_the_65_bodies_are_the_selector_handlers_targets(self):
        for name, (va, pin) in S.CALLEES.items():
            self.assertEqual(self.donor.read(va, 16).hex(), pin, name)
        # selectors 10 / 11 / 12 / 20 handlers (65) tail-call exactly these bodies, 26 calls lookup + submit
        def branch(k, at):
            w = struct.unpack('<I', k.read(at, 4))[0]
            imm = w & 0x3ffffff
            return at + 4 * (imm - (1 << 26) if imm & (1 << 25) else imm)
        self.assertEqual(branch(self.donor, 0xfffffff006c56ac4), S.CALLEES['sel10'][0])
        self.assertEqual(branch(self.donor, 0xfffffff006c56ad8), S.CALLEES['sel11'][0])
        self.assertEqual(branch(self.donor, 0xfffffff006c56af4), S.CALLEES['sel12'][0])
        self.assertEqual(branch(self.donor, 0xfffffff006c56b88), S.CALLEES['sel20'][0])
        self.assertEqual(branch(self.donor, 0xfffffff006c56d44), S.CALLEES['queue_lookup'][0])
        self.assertEqual(branch(self.donor, 0xfffffff006c56d70), S.CALLEES['submit'][0])
        # the same handlers in 93 call the bodies the 93 traps use
        self.assertEqual(branch(self.k17, 0xfffffff005fc7c0c), branch(self.k17, 0xfffffff005fc8df8))   # 10 / trap 1
        self.assertEqual(branch(self.k17, 0xfffffff005fc7c20), branch(self.k17, 0xfffffff005fc8e00))   # 11 / trap 2
        self.assertEqual(branch(self.k17, 0xfffffff005fc7c3c), branch(self.k17, 0xfffffff005fc8e24))   # 12 / trap 3
        self.assertEqual(branch(self.k17, 0xfffffff005fc7e94), branch(self.k17, 0xfffffff005fc8d90))   # 26 / trap 0
        self.assertEqual(branch(self.k17, 0xfffffff005fc7ec0), branch(self.k17, 0xfffffff005fc8da8))

    def test_check_sites_refuses_the_93_kernel(self):
        with self.assertRaises(PortError):
            S.check_sites(self.k17)


@unittest.skipUnless(KC_IN.is_file() and DONOR.is_file(), 'GPU stage input or the 16.7.16 iPad donor not present on this Mac')
class BuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from plusra1n import kernel_rehost
        from plusra1n.core import Project
        from plusra1n.kernel_gpu_17 import apply_gpu_17
        temp = Path(tempfile.mkdtemp())
        saved = kernel_rehost.donor_path
        kernel_rehost.donor_path = lambda project, explicit=None: DONOR
        try:
            cls.out, cls.record = apply_gpu_17(Project(ROOT, 'n66ap-21H461'), KC_IN.read_bytes(), temp, shims=True)
            cls.leftover = sorted(temp.iterdir())
        finally:
            kernel_rehost.donor_path = saved
            shutil.rmtree(temp, ignore_errors=True)
        cls.path = Path(tempfile.mkdtemp()) / 'shimmed.raw'
        cls.path.write_bytes(cls.out)
        from plusra1n.kc import KC
        cls.kc = KC(cls.path)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.path.parent, ignore_errors=True)

    def test_output_is_pinned_and_only_the_shim_bytes_changed(self):
        self.assertEqual(self.leftover, [])
        self.assertEqual(hashlib.sha256(self.out).hexdigest(), SHIMMED_SHA256)
        shims = self.record['shims']
        self.assertEqual(shims['cave'], hex(S.CAVE))
        self.assertEqual(shims['size'], S.BLOB_SIZE)
        self.assertEqual(shims['changed_bytes'], CHANGED_BYTES)
        self.assertEqual(self.record['receipt']['output_raw_sha256'],
                         'f05662020fd6785ac26b0c462e2f36e02a2e988928e737edcddb45fe1ed8aa81')   # the G1-G3 output

    def test_words_point_at_the_shims(self):
        q = lambda va: struct.unpack('<Q', self.kc.read(va, 8))[0]
        for vt in (S.UC_VTABLE, S.AGX_UC_VTABLE):
            self.assertEqual(q(vt + 8 * S.TRAP_SLOT), S.CAVE)
        for table in S.DISPATCH.values():
            self.assertEqual(struct.unpack('<Q4I', self.kc.read(table + 24 * S.SEL20, 24)),
                             (S.CAVE + S.LABELS['sel20'], 1, 0, 0, 0x18))
            self.assertEqual(struct.unpack('<Q4I', self.kc.read(table + 24 * 21, 24))[1:], (1, 0, 0, 0))  # neighbour kept
        self.assertEqual(self.kc.read(S.TABLE, S.TABLE_SIZE), bytes(S.TABLE_SIZE))

    def test_a_second_application_is_refused(self):
        with self.assertRaisesRegex(PortError, 'cave is not zero'):
            S.check_sites(self.kc)

    @unittest.skipUnless(HAVE_XCRUN, 'Xcode llvm-objdump not available')
    def test_patched_range_check_disassembles(self):
        rows = disassemble(self.kc.read(S.slot(S.KCMD_BHI) - 8, 12), S.slot(S.KCMD_BHI) - 8)
        self.assertEqual([t for _, t in rows], ['sub w8, w24, #0x2', 'cmp w8, #0x8', f'b.hi {S.CAVE + S.LABELS["kcmd"]:#x}'])
        self.assertEqual(disassemble(self.kc.read(S.CAVE, S.BLOB_SIZE), S.CAVE), disassemble(S.blob(), S.CAVE))

    def test_fb_ladder_cave_choice_is_unchanged(self):
        from plusra1n.kc import KC
        from plusra1n.kernel_fbmark import find_cave
        plain = Path(tempfile.mkdtemp()) / 'plain.raw'
        self.addCleanup(shutil.rmtree, plain.parent, True)
        data = bytearray(self.out)
        for va, raw in S.expected_writes().items():          # undo the shims: the G1-G3 output
            off = self.kc.offset(va)
            data[off:off + len(raw)] = bytes(len(raw)) if va == S.CAVE else raw
        plain.write_bytes(bytes(data))
        for need in (0x100, 0x400, 5071):
            self.assertEqual(find_cave(self.out, self.kc, need), find_cave(bytes(data), KC(plain), need))


SHIMMED_SHA256 = 'bcd760a35dd112a610b9159172e25beea66b8df3de0dbf8e887d3342ebff2497'
CHANGED_BYTES = 418


if __name__ == '__main__':
    unittest.main()
