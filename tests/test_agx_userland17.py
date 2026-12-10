"""iOS 17 storage boot: A9 Metal user driver (AGXMetalA9 16.7.16 + libagxshim) as a new folder on disk1s8."""
import hashlib
import json
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

from plusra1n.agx_userland17 import (BUNDLE, add_load_dylib, installed_cdhashes, patch_driver, sign_driver,
                                     _apply_load_offset_patch, _ldr_fields, _undefined_symbol)
from plusra1n.core import PortError

ROOT = Path(__file__).resolve().parents[1]
PROFILE = json.loads((ROOT / 'profiles/targets/n66ap-21H461/agx-userland-17.json').read_text())
SPEC = PROFILE['driver']
STAGE_DIR = Path.home() / 'Developer/plusra1n-research/ios17' / PROFILE['source']['research_stage']
REAL_DRIVER = STAGE_DIR / 'System_Library_Extensions' / BUNDLE / 'AGXMetalA9'


def synthetic(dylibs=2, padding=0x400, symbol=b'_sym', library=2):
    """A tiny MH_DYLIB: one __TEXT segment with a section at `first`, `dylibs` LC_LOAD_DYLIBs, a symtab with one
    undefined external symbol bound two-level to `library`."""
    cmds = []
    for i in range(dylibs):
        name = f'/usr/lib/libdep{i}.dylib'.encode() + b'\0'
        size = (24 + len(name) + 7) & ~7
        cmds.append(struct.pack('<IIIIII', 0xc, size, 24, 2, 0x10000, 0x10000) + name.ljust(size - 24, b'\0'))
    seg_size = 72 + 80
    sym_size = 24
    header_cmds = sum(len(c) for c in cmds) + seg_size + sym_size
    first = 32 + header_cmds + padding
    symoff = first + 0x40
    stroff = symoff + 16
    strtab = b'\0' + symbol + b'\0'
    seg = struct.pack('<II16sQQQQIIII', 0x19, seg_size, b'__TEXT', 0, 0x10000, 0, 0x10000, 5, 5, 1, 0)
    sect = struct.pack('<16s16sQQIIIIIIII', b'__text', b'__TEXT', first, 0x40, first, 2, 0, 0, 0, 0, 0, 0)
    symtab = struct.pack('<IIIIII', 0x2, sym_size, symoff, 1, stroff, len(strtab))
    body = seg + sect + b''.join(cmds) + symtab
    header = struct.pack('<IIIIIIII', 0xfeedfacf, 0x0100000c, 0, 6, len(cmds) + 2, len(body), 0, 0)
    data = bytearray(header + body)
    data += b'\0' * (first - len(data))
    data += b'\x1f\x20\x03\xd5' * 16
    data += struct.pack('<IBBHQ', 1, 0x01, 0, library << 8, 0)
    data += strtab
    return bytes(data)


class ProfileShapeTests(unittest.TestCase):
    def test_reviewed_pins(self):
        self.assertEqual(PROFILE['schema'], 1)
        self.assertEqual(PROFILE['install_folder'], '/System/Library/Extensions/AGXMetalA9.bundle')
        self.assertEqual(SPEC['input_sha256'], 'ee722624dacd7208a382ecdcabf72731e13dd31a705fb2622f2ea5ec02975117')
        self.assertEqual(SPEC['input_cdhash'], 'c5e18b61c7dce38cbc546137d9db1dcd6dd5fc2e')   # 2026-12-05 metaltest 30/0
        self.assertEqual(SPEC['patched_sha256_unsigned'], '3c1f8fa4f73649a06ad433f088baf7ef95ae6884156fac92024dbc476699cf02')
        self.assertEqual(SPEC['output_cdhash'], '56fb8dc788097ca872859f3790dced42cd3bc1a0')    # + storage-mode loads
        self.assertEqual(SPEC['add_dylib'], '@loader_path/libagxshim.dylib')
        self.assertEqual(SPEC['symbol'], '_copyAndNullifyRefsInDescriptor')
        self.assertEqual((SPEC['old_library_ordinal'], SPEC['new_library_ordinal']), (9, 14))
        self.assertEqual(int(SPEC['bind_opcode']['old'], 16), 0x30 | 0xe)        # SET_DYLIB_SPECIAL_IMM(-2), flat
        self.assertEqual(int(SPEC['bind_opcode']['new'], 16), 0x10 | 14)         # SET_DYLIB_ORDINAL_IMM(14)
        self.assertEqual(int(SPEC['nlist']['old_desc'], 16) >> 8, 9)
        self.assertEqual(int(SPEC['nlist']['new_desc'], 16) >> 8, 14)
        self.assertEqual(PROFILE['shim']['cdhash'], '684450829fdce573e9066f896933aa54b49eef85')
        self.assertIn(SPEC['symbol'], PROFILE['shim']['exports'])
        self.assertEqual(len(PROFILE['bundle_files']), 46)
        self.assertIn('Info.plist', PROFILE['bundle_files'])
        self.assertNotIn('AGXMetalA9', PROFILE['bundle_files'])
        self.assertNotIn('libagxshim.dylib', PROFILE['bundle_files'])

    def test_storage_mode_load_pins(self):
        # Metal 16 MTLTextureDescriptorPrivate.storageMode +0xb8, Metal 17 +0xc0 (colorSpaceConversionMatrix inserted).
        pins = [(p['offset'], p['vaddr'], p['old'], p['new']) for p in SPEC['code_patches']]
        self.assertEqual(pins, [('0xf17dc', '0x207d897dc', '0xf9405f2a', '0xf940632a'),       # ldr x10,[x25,#0xb8|0xc0]
                                ('0x13159c', '0x207dc959c', '0xf9405ec5', '0xf94062c5')])     # ldr x5,[x22,#0xb8|0xc0]
        for p in SPEC['code_patches']:
            old, new = _ldr_fields(int(p['old'], 16)), _ldr_fields(int(p['new'], 16))
            self.assertEqual(old[:2], new[:2])
            self.assertEqual((old[2], new[2]), (0xb8, 0xc0))
            self.assertEqual((int(p['from_field'], 16), int(p['to_field'], 16)), (0xb8, 0xc0))
            self.assertEqual(int(p['vaddr'], 16) - int(p['offset'], 16), 0x207c98000)       # __text: 0x207c9db70 @ 0x5b70

    def test_both_boards_share_the_same_pin(self):
        other = json.loads((ROOT / 'profiles/targets/n66map-21H461/agx-userland-17.json').read_text())
        self.assertEqual(PROFILE, other)

    def test_wiring(self):
        cli = (ROOT / 'src/plusra1n/cli.py').read_text()
        self.assertIn("'gpu-build', 'gpu', 'gpu-remove'", cli)
        install = (ROOT / 'src/plusra1n/install17.py').read_text()
        self.assertIn("'INSTALL A9 METAL DRIVER'", install)
        self.assertIn("'REMOVE A9 METAL DRIVER'", install)
        gpu = install.split('def install_gpu17')[1].split('def remove_gpu17')[0]
        self.assertIn('container_free_bytes(ssh)', gpu)      # no df/awk on the iOS 16 SSH ramdisk (2026-12-09)
        self.assertNotIn("awk '", gpu)
        all_branch = install.split("        else:\n            install_rootfs17(project, ssh, writer, media)")[1]
        self.assertNotIn('install_gpu17', all_branch)     # never part of `install17 all`: separate approval
        boot = (ROOT / 'src/plusra1n/boot17.py').read_text()
        self.assertIn("**installed['cdhashes'], **gpu_userland", boot)
        self.assertIn("'agx_userland': sorted(gpu_userland)", boot)
        self.assertIn("sorted(record.get('agx_userland') or []) == sorted(installed_cdhashes(other))", boot)


class LoadDylibTests(unittest.TestCase):
    def test_appends_and_returns_next_ordinal(self):
        data = synthetic(dylibs=3)
        out, ordinal = add_load_dylib(data, '@loader_path/libx.dylib')
        self.assertEqual(ordinal, 4)
        self.assertEqual(struct.unpack_from('<I', out, 16)[0], struct.unpack_from('<I', data, 16)[0] + 1)
        self.assertIn(b'@loader_path/libx.dylib\0', out)
        self.assertEqual(len(out), len(data))

    def test_refuses_without_padding(self):
        with self.assertRaises(PortError):
            add_load_dylib(synthetic(padding=8), '@loader_path/libagxshim.dylib')

    def test_refuses_dirty_padding(self):
        data = bytearray(synthetic())
        end = 32 + struct.unpack_from('<I', data, 20)[0]
        data[end + 4] = 1
        with self.assertRaises(PortError):
            add_load_dylib(bytes(data), '@loader_path/libx.dylib')

    def test_refuses_second_link(self):
        out, _ = add_load_dylib(synthetic(), '@loader_path/libx.dylib')
        with self.assertRaises(PortError):
            add_load_dylib(out, '@loader_path/libx.dylib')

    def test_symbol_lookup(self):
        hits = _undefined_symbol(synthetic(library=2), '_sym')
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0][1:], (0x01, 0x0200))

    def test_patch_refuses_other_driver(self):
        with self.assertRaises(PortError):
            patch_driver(synthetic(), SPEC)


class LoadOffsetPatchTests(unittest.TestCase):
    PATCH = {'offset': '0x2000', 'vaddr': '0x12000', 'old': '0xf9405f2a', 'new': '0xf940632a',
             'from_field': '0xb8', 'to_field': '0xc0'}

    def image(self, word=0xf9405f2a):
        # __text at file 0x1000 / vm 0x11000, 0x2000 bytes of NOPs with `word` at file 0x2000.
        seg = struct.pack('<II16sQQQQIIII', 0x19, 72 + 80, b'__TEXT', 0x10000, 0x10000, 0, 0x4000, 5, 5, 1, 0)
        sect = struct.pack('<16s16sQQIIIIIIII', b'__text', b'__TEXT', 0x11000, 0x2000, 0x1000, 2, 0, 0, 0x80000400, 0, 0, 0)
        data = bytearray(struct.pack('<IIIIIIII', 0xfeedfacf, 0x0100000c, 0, 6, 1, len(seg + sect), 0, 0) + seg + sect)
        data += b'\0' * (0x1000 - len(data)) + b'\x1f\x20\x03\xd5' * 0x800 + b'\0' * 0x1000
        struct.pack_into('<I', data, 0x2000, word)
        return data

    def test_moves_only_the_immediate(self):
        data = self.image()
        _apply_load_offset_patch(data, self.PATCH)
        self.assertEqual(struct.unpack_from('<I', data, 0x2000)[0], 0xf940632a)
        self.assertEqual(_ldr_fields(0xf940632a), (10, 25, 0xc0))
        before = self.image()
        self.assertEqual([i for i in range(len(data)) if data[i] != before[i]], [0x2001])

    def test_refuses_other_word(self):
        for word in (0xf940632a, 0xf9405f2b, 0xd503201f):      # already patched, other register, NOP
            with self.assertRaises(PortError):
                _apply_load_offset_patch(self.image(word), self.PATCH)

    def test_refuses_wrong_address_or_changed_registers(self):
        with self.assertRaises(PortError):
            _apply_load_offset_patch(self.image(), {**self.PATCH, 'vaddr': '0x12004'})
        with self.assertRaises(PortError):
            _apply_load_offset_patch(self.image(), {**self.PATCH, 'offset': '0x3000', 'vaddr': '0x13000'})   # outside __text
        with self.assertRaises(PortError):
            _apply_load_offset_patch(self.image(), {**self.PATCH, 'new': '0xf940632b'})       # Rt 11, not 10
        with self.assertRaises(PortError):
            _apply_load_offset_patch(self.image(), {**self.PATCH, 'new': '0xf9406b2a'})       # +0xd0, not +0xc0
        with self.assertRaises(PortError):
            _apply_load_offset_patch(self.image(), {**self.PATCH, 'new': '0xb940632a'})       # 32-bit LDR


class StateTests(unittest.TestCase):
    class FakeProject:
        def __init__(self, stages):
            self.stages = stages

        def read_state(self):
            return {'stages': self.stages}

    def test_trusted_only_while_installed(self):
        cd = {'agx17:AGXMetalA9': SPEC['output_cdhash'], 'agx17:libagxshim.dylib': PROFILE['shim']['cdhash']}
        keyed = {f'{name}={digest}': digest for name, digest in cd.items()}
        self.assertEqual(installed_cdhashes(self.FakeProject({})), {})
        self.assertEqual(installed_cdhashes(self.FakeProject({'install17-gpu': {'cdhashes': cd}})), keyed)
        self.assertEqual(installed_cdhashes(self.FakeProject({'install17-gpu': {'removed': True}})), {})

    def test_new_cdhash_changes_the_boot_check_names(self):
        # boot17 stores sorted(installed_cdhashes) in the storage-boot record and compares only those keys at boot: a
        # re-install with a new driver cdhash must not match a bundle built for the old one.
        old = {'agx17:AGXMetalA9': 'f92f1bada4e7a71c64c7e03a29d366e179b71c8f', 'agx17:libagxshim.dylib': PROFILE['shim']['cdhash']}
        new = {**old, 'agx17:AGXMetalA9': SPEC['output_cdhash']}
        names = [sorted(installed_cdhashes(self.FakeProject({'install17-gpu': {'cdhashes': c}}))) for c in (old, new)]
        self.assertNotEqual(names[0], names[1])
        self.assertNotIn('agx17:AGXMetalA9', names[1])      # records written before this change are refused too


@unittest.skipUnless(REAL_DRIVER.is_file(), 'research GPU stage not present')
class RealDriverTests(unittest.TestCase):
    def setUp(self):
        self.data = REAL_DRIVER.read_bytes()
        self.out = patch_driver(self.data, SPEC)

    def test_patch_matches_pin_and_changes_only_reviewed_bytes(self):
        self.assertEqual(hashlib.sha256(self.out).hexdigest(), SPEC['patched_sha256_unsigned'])
        diff = [i for i in range(len(self.data)) if self.data[i] != self.out[i]]
        ncmds, sizeofcmds = struct.unpack_from('<II', self.data, 16)
        allowed = {16, 17, 18, 19, 20, 21, 22, 23} | set(range(32 + sizeofcmds, 32 + sizeofcmds + 56)) \
            | {int(SPEC['bind_opcode']['offset'], 16), int(SPEC['nlist']['offset'], 16) + 6, int(SPEC['nlist']['offset'], 16) + 7} \
            | {int(p['offset'], 16) + i for p in SPEC['code_patches'] for i in range(4)}
        self.assertTrue(set(diff) <= allowed, sorted(set(diff) - allowed)[:8])
        self.assertEqual(self.out[int(SPEC['bind_opcode']['offset'], 16)], 0x1e)
        for p in SPEC['code_patches']:
            at = int(p['offset'], 16)
            self.assertEqual(struct.unpack_from('<I', self.data, at)[0], int(p['old'], 16))
            self.assertEqual(struct.unpack_from('<I', self.out, at)[0], int(p['new'], 16))

    @unittest.skipUnless(shutil.which('xcrun'), 'xcrun not present')
    def test_disassembly_of_patched_loads(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'AGXMetalA9'
            path.write_bytes(self.out)
            for p, text in zip(SPEC['code_patches'], ('ldr\tx10, [x25, #0xc0]', 'ldr\tx5, [x22, #0xc0]')):
                va = int(p['vaddr'], 16)
                r = subprocess.run(['xcrun', 'llvm-objdump', '-d', f'--start-address={va:#x}', f'--stop-address={va + 4:#x}',
                                    str(path)], capture_output=True, text=True)
                if r.returncode != 0:
                    self.skipTest('llvm-objdump unavailable')
                self.assertIn(text, r.stdout)

    def test_already_patched_is_refused(self):
        with self.assertRaises(PortError):
            patch_driver(self.out, SPEC)

    @unittest.skipUnless(shutil.which('xcrun'), 'xcrun not present')
    def test_dyld_binds_symbol_to_shim(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'AGXMetalA9'
            path.write_bytes(self.out)
            imports = subprocess.run(['xcrun', 'dyld_info', '-imports', str(path)], capture_output=True, text=True).stdout
            lines = [l for l in imports.splitlines() if SPEC['symbol'] in l]
            self.assertEqual(len(lines), 1)
            self.assertIn('(from libagxshim)', lines[0])
            libs = subprocess.run(['otool', '-L', str(path)], capture_output=True, text=True).stdout.splitlines()
            self.assertIn('@loader_path/libagxshim.dylib', libs[-1])

    @unittest.skipUnless(shutil.which('ldid') and shutil.which('codesign'), 'ldid/codesign not present')
    def test_signed_cdhash_is_pinned(self):
        class Runner:
            def run(self, arguments, **_):
                subprocess.run([str(a) for a in arguments], check=True, capture_output=True)
        with tempfile.TemporaryDirectory() as tmp:
            signed = sign_driver(Runner(), self.out, SPEC, Path(tmp))
            self.assertEqual(signed.name, 'AGXMetalA9')


if __name__ == '__main__':
    unittest.main()
