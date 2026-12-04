"""The io_panic text renderer (resources/kernel/panic_text17.c/.s, kernel_panic_text).

Font integrity is checked from the C source alone. The formatter and the screen layout are checked by building the
same C file for this Mac (PT_HOST_TEST) and calling it through ctypes; the layout test reads the rendered pixels back
into text with the font table. The committed kernel blob is pinned by sha256 and, with Xcode, rebuilt from source and
compared byte for byte.
"""
import ctypes
import hashlib
import re
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

from plusra1n import kernel_panic_text as pt
from plusra1n.core import PortError

ROOT = Path(__file__).resolve().parents[1]
HAVE_CLANG = shutil.which('xcrun') is not None and subprocess.run(
    ['xcrun', '--find', 'clang'], capture_output=True).returncode == 0
EXIT_FORMAT = b'%s %s -- exit reason namespace %d subcode 0x%llx description: %.800s'
EXCEPTION_FORMAT = b'%s at pc 0x%016llx, lr 0x%016llx (saved state: %p%s)'
DESCENDERS = set(',gpqy')


def font_from_source() -> list[list[int]]:
    text = pt.SOURCE.read_text()
    body = text[text.index('pt_font[95][5] = {'):]
    body = body[:body.index('};')]
    return [[int(v, 16) for v in row.split(',')] for row in re.findall(r'\{(0x[^}]*)\}', body)]


class FontTests(unittest.TestCase):
    def setUp(self):
        self.font = font_from_source()

    def test_covers_printable_ascii(self):
        self.assertEqual(len(self.font), 95)
        self.assertTrue(all(len(g) == 5 and all(0 <= c <= 0xff for c in g) for g in self.font))

    def test_space_is_blank_and_every_other_glyph_has_ink(self):
        self.assertEqual(self.font[0], [0] * 5)
        for code, glyph in enumerate(self.font[1:], start=0x21):
            self.assertTrue(any(glyph), chr(code))

    def test_glyphs_are_distinct(self):
        shapes = {tuple(g): chr(0x20 + i) for i, g in enumerate(self.font)}
        self.assertEqual(len(shapes), 95)

    def test_only_descenders_use_the_bottom_row(self):
        for i, glyph in enumerate(self.font):
            uses = any(c & 0x80 for c in glyph)
            self.assertEqual(uses, chr(0x20 + i) in DESCENDERS, chr(0x20 + i))

    def test_known_shapes(self):
        glyph = lambda ch: self.font[ord(ch) - 0x20]
        self.assertEqual(glyph('0'), [0x3e, 0x51, 0x49, 0x45, 0x3e])
        self.assertEqual(glyph('A'), [0x7c, 0x12, 0x11, 0x12, 0x7c])
        self.assertEqual(glyph('x'), [0x44, 0x28, 0x10, 0x28, 0x44])
        self.assertEqual(glyph('-'), [0x08] * 5)


class BlobTests(unittest.TestCase):
    def test_committed_blob_is_pinned(self):
        data = pt.template()
        self.assertEqual(len(data), pt.BLOB_SIZE)
        self.assertEqual(hashlib.sha256(data).hexdigest(), pt.BLOB_SHA256)

    def test_entry_branches_to_the_c_code_and_the_hold_spins(self):
        data = pt.template()
        first = struct.unpack_from('<I', data, 0)[0]
        self.assertEqual(first & 0xfc000000, 0x14000000)                   # b _pt_panic
        self.assertEqual(struct.unpack_from('<4I', data, 4),
                         (0xd5034fdf, 0xd5033f9f, 0xd5033fdf, 0x14000000))  # msr daifset,#0xf; dsb sy; isb; b .

    def test_no_bl_leaves_the_blob(self):
        data = pt.template()
        literals = re.findall(rb'"((?:[^"\\]|\\.)*)"', pt.SOURCE.read_bytes())
        found = [data.find(lit.replace(b'\\n', b'\n')) for lit in literals if len(lit) > 3]
        code = min(f for f in found if f >= 0)                             # __cstring follows __text
        self.assertGreater(code, 0x800)
        for off in range(0, code - code % 4, 4):
            word = struct.unpack_from('<I', data, off)[0]
            if word & 0x7c000000 == 0x14000000:                            # B / BL
                imm = word & 0x3ffffff
                imm -= (imm & 0x2000000) << 1
                self.assertTrue(0 <= off + imm * 4 < len(data), hex(off))

    def test_config_record_is_filled_at_link(self):
        data = pt.template()
        offset = pt.config_offset(data)
        va = 0xfffffff0078b6000
        linked = pt.link(data, va, vinfo=0xfffffff0079203b8, exception_format=0xfffffff00704f3e1)
        self.assertEqual(struct.unpack_from('<5Q', linked, offset),
                         (va + offset, 0xfffffff0079203b8, 0xfffffff00704f3e1, va, len(data)))
        before = data[:offset] + data[offset + 40:]
        self.assertEqual(linked[:offset] + linked[offset + 40:], before)   # nothing else changes
        with self.assertRaises(PortError):
            pt.link(data, va + 0x10, vinfo=0, exception_format=0)          # ADRP needs page alignment

    @unittest.skipUnless(HAVE_CLANG, 'Xcode clang not installed')
    def test_rebuild_from_source_matches_the_committed_blob(self):
        from plusra1n.core import Project
        with tempfile.TemporaryDirectory() as folder:
            flat, symbols, base = pt.compile_renderer(Project(ROOT, 'n66ap-21H461'), Path(folder))
        self.assertEqual(hashlib.sha256(flat).hexdigest(), pt.BLOB_SHA256)
        self.assertEqual(symbols['_pt_entry'], base)


class VcInfo(ctypes.Structure):
    _fields_ = [('v_height', ctypes.c_uint32), ('v_width', ctypes.c_uint32), ('v_depth', ctypes.c_uint32),
                ('v_rowbytes', ctypes.c_uint32), ('v_baseaddr', ctypes.c_uint64), ('v_type', ctypes.c_uint32),
                ('v_name', ctypes.c_char * 32), ('v_physaddr', ctypes.c_uint64), ('v_rows', ctypes.c_uint32),
                ('v_columns', ctypes.c_uint32), ('v_rowscanbytes', ctypes.c_uint32), ('v_scale', ctypes.c_uint32),
                ('v_rotate', ctypes.c_uint32), ('v_reserved', ctypes.c_uint32 * 3)]


class Config(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint64) for name in pt.CONFIG_FIELDS]


@unittest.skipUnless(HAVE_CLANG, 'Xcode clang not installed')
class HostTests(unittest.TestCase):
    """The renderer's C code built for this Mac (same source, PT_HOST_TEST)."""

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        library = Path(cls.folder.name) / 'panic_text_host.dylib'
        subprocess.run(['xcrun', 'clang', '-DPT_HOST_TEST', '-O1', '-Wall', '-Werror', '-shared',
                        '-fvisibility=hidden', '-o', str(library), str(pt.SOURCE)], check=True)
        cls.lib = ctypes.CDLL(str(library))
        cls.lib.pt_host_format.restype = ctypes.c_uint32
        cls.lib.pt_host_format.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p,
                                           ctypes.c_uint32]
        cls.lib.pt_host_view.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        cls.lib.pt_host_panic.argtypes = [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_void_p,
                                          ctypes.c_uint64, ctypes.c_uint64]
        cls.lib.pt_host_font.restype = ctypes.POINTER(ctypes.c_uint8 * 475)
        cls.keep = []

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def cstr(self, data: bytes) -> int:
        buffer = ctypes.create_string_buffer(data)
        self.keep.append(buffer)
        return ctypes.addressof(buffer)

    def slots(self, *values) -> ctypes.Array:
        array = (ctypes.c_uint64 * max(1, len(values)))(*[v & (2 ** 64 - 1) for v in values])
        self.keep.append(array)
        return array

    def fmt(self, fmt, *args, nslots=None) -> str:
        values = [self.cstr(a) if isinstance(a, bytes) else a for a in args]
        out = ctypes.create_string_buffer(16384)
        array = self.slots(*values) if values else None
        n = self.lib.pt_host_format(self.cstr(fmt) if isinstance(fmt, bytes) else fmt, array,
                                    len(values) if nslots is None else nslots, out, len(out))
        self.assertEqual(n, len(out.value))
        return out.value.decode('latin-1')

    # -- formatter -------------------------------------------------------------------------------------------
    def test_font_in_the_library_matches_the_source(self):
        flat = list(self.lib.pt_host_font().contents)
        self.assertEqual([flat[i:i + 5] for i in range(0, 475, 5)], font_from_source())

    def test_the_exit_reason_panic(self):
        description = b'Namespace 18 Code 1 ' + b'x' * 900
        got = self.fmt(EXIT_FORMAT, b'initproc exited', b'-- exit reason:', 18, 0x8badf00d, description)
        want = (b'initproc exited -- exit reason: -- exit reason namespace 18 subcode 0x8badf00d description: '
                + description[:800]).decode()
        self.assertEqual(got, want)

    def test_the_41_argument_exception_panic_keeps_esr_and_far(self):
        # The kernel's CPU-exception panic format (k17 0xfffffff00704f3e1) consumes 41 varargs; the last are esr, far.
        fmt = (b'%s at pc 0x%016llx, lr 0x%016llx (saved state: %p%s)\n'
               + b''.join(b'\t  x%d:  0x%%016llx' % n + (b'\n' if n % 4 == 3 else b'') for n in range(29))
               + b' fp:  0x%016llx  lr:  0x%016llx  sp:  0x%016llx\n\t  pc:  0x%016llx cpsr: 0x%08x'
               + b'         esr: 0x%08x          far: 0x%016llx\n')
        self.assertEqual(fmt.count(b'%') - fmt.count(b'%%') * 2, 41)
        args = [b'Kernel data abort.', 0x1111, 0x2222, 0x3333, b''] + list(range(0x100, 0x100 + 29)) + \
               [0xf0, 0xf1, 0xf2, 0xf3, 0x60000004, 0x96000045, 0xdeadbeefcafe]
        self.assertEqual(len(args), 41)
        got = self.fmt(fmt, *args)
        self.assertIn('esr: 0x96000045', got)
        self.assertIn('far: 0x0000deadbeefcafe', got)
        self.assertNotIn('?', got)

    def test_integers(self):
        cases = [(b'%d|%i|%u', (-5, -1, 4294967295), '-5|-1|4294967295'),
                 (b'%d', (2 ** 32 + 7,), '7'),                                   # int: low 32 bits
                 (b'%ld|%lld|%zu', (-2, -3, 2 ** 64 - 1), '-2|-3|18446744073709551615'),
                 (b'%x|%X|%lx|%llx', (0xdeadbeef, 0xabc, 2 ** 40, 0xfffffff007079d2f),
                  'deadbeef|ABC|10000000000|fffffff007079d2f'),
                 (b'%x', (0x1_2345_6789,), '23456789'),                          # %x: low 32 bits
                 (b'0x%016llx', (0x7079d2f,), '0x0000000007079d2f'),
                 (b'%5d|%-5d|%05d|%+d|% d', (42, 42, -42, 7, 7), '   42|42   |-0042|+7| 7'),
                 (b'%.3d|%#x|%#o|%o', (5, 255, 8, 8), '005|0xff|010|10'),
                 (b'%hd|%hhd|%hu', (0x18000, 0x1ff, 0x12345), '-32768|-1|9029'),
                 (b'%*d|%-*d|', (4, 1, 3, 2), '   1|2  |'),
                 (b'%p', (0xfffffff007079d2f,), '0xfffffff007079d2f'),
                 (b'%c%c%%', (ord('o'), ord('k')), 'ok%')]
        for fmt, args, want in cases:
            with self.subTest(fmt=fmt):
                self.assertEqual(self.fmt(fmt, *args), want)

    def test_strings(self):
        self.assertEqual(self.fmt(b'[%s]', b'abc'), '[abc]')
        self.assertEqual(self.fmt(b'[%.2s]', b'abc'), '[ab]')
        self.assertEqual(self.fmt(b'[%5s|%-5s]', b'ab', b'cd'), '[   ab|cd   ]')
        self.assertEqual(self.fmt(b'[%.*s]', 3, b'abcdef'), '[abc]')
        self.assertEqual(self.fmt(b'[%s]', 0), '[(null)]')
        self.assertEqual(self.fmt(b'[%s]', 0x10), '[(bad pointer)]')                # never dereferenced
        self.assertEqual(self.fmt(b'[%s]', 0xffff_0000_0000_1000), '[(bad pointer)]')  # host: not readable
        self.assertEqual(len(self.fmt(b'%s', b'y' * 5000)), 1024)                   # bounded without precision

    def test_missing_unknown_and_truncated(self):
        self.assertEqual(self.fmt(b'a=%d b=%s', 1, nslots=1), 'a=1 b=?')
        self.assertEqual(self.fmt(b'%d %d', 1, 2, nslots=0), '? ?')
        self.assertEqual(self.fmt(b'%y %d', 3), '%y 3')                             # unknown: literal, no arg
        self.assertEqual(self.fmt(b'end %l'), 'end %l')
        self.assertEqual(self.fmt(b'%'), '%')
        self.assertEqual(self.fmt(0), '(no format)')
        self.assertEqual(self.fmt(0x20), '(bad format pointer)')

    def test_arguments_are_bounded(self):
        many = self.fmt(b'%d ' * 72, *range(72))
        self.assertEqual(many.split(), [str(i) for i in range(64)] + ['?'] * 8)     # PT_ARGS_MAX
        self.assertEqual(len(self.fmt(b'%9999999999d', 1)), 256)                   # width clamped
        self.assertLessEqual(len(self.fmt(b'z' * 3000)), 2048)                      # format read is bounded

    # -- screen ----------------------------------------------------------------------------------------------
    def screen(self, width=1080, height=1920, pad=64, depth=32):
        rowbytes = width * 4 + pad
        fb = (ctypes.c_uint32 * (rowbytes // 4 * height))()
        ctypes.memset(fb, 0x5a, ctypes.sizeof(fb))
        v = VcInfo(v_height=height, v_width=width, v_depth=depth, v_rowbytes=rowbytes,
                   v_baseaddr=ctypes.addressof(fb))
        self.keep += [fb, v]
        return fb, v

    def panic(self, v, fmt: bytes, args, *, caller=0x7000, reason=0, exception_format=0, slide=0x4000000,
              start=0, size=0):
        fmt_ptr = self.cstr(fmt)
        array = self.slots(*[self.cstr(a) if isinstance(a, bytes) else a for a in args])
        valist = ctypes.c_uint64(ctypes.addressof(array))
        self.keep.append(valist)
        exc = (fmt_ptr if exception_format == 'self' else exception_format) - slide
        cfg = Config(self=0, vinfo=ctypes.addressof(v) - slide, exception_format=exc & (2 ** 64 - 1),
                     start=start, size=size)
        return self.lib.pt_host_panic(ctypes.byref(cfg), slide, fmt_ptr, ctypes.addressof(valist), reason,
                                      caller + slide)

    def geometry(self, v):
        g = (ctypes.c_uint32 * 5)()
        return list(g) if self.lib.pt_host_view(ctypes.byref(v), g) else None

    def read_text(self, fb, v, raw=False) -> list[str]:
        scale, x0, y0, cols, rows = self.geometry(v)
        pitch = v.v_rowbytes // 4
        pixels = memoryview(fb).cast('B').cast('I')
        shapes = {tuple(g): chr(0x20 + i) for i, g in enumerate(font_from_source())}
        lines = []
        for r in range(rows):
            line = ''
            for c in range(cols):
                px, py = x0 + c * 6 * scale, y0 + r * 10 * scale
                glyph = tuple(sum(1 << y for y in range(8)
                                  if pixels[(py + y * scale + scale // 2) * pitch + px + x * scale + scale // 2])
                              for x in range(5))
                line += shapes.get(glyph, '\x7f')
            lines.append(line if raw else line.rstrip())
        while lines and not lines[-1].strip():
            lines.pop()
        return lines

    def test_geometry_scales_with_the_panel(self):
        _, v = self.screen()
        scale, x0, y0, cols, rows = self.geometry(v)
        self.assertEqual(scale, 4)                                  # 1080 px wide: 24 x 40 px cells
        self.assertGreaterEqual(10 * scale, 16)
        self.assertEqual((cols, rows), ((1080 - 2 * x0) // 24, (1920 - 2 * y0) // 40))
        self.assertGreaterEqual(cols, 40)                           # a 16-digit hex line plus its label fits
        self.assertGreaterEqual(cols * rows, 2000)                  # header + an 800-character description fit
        _, small = self.screen(width=360, height=640)
        self.assertEqual(self.geometry(small)[0], 1)

    def test_rejects_an_unusable_console(self):
        for change in ({'v_baseaddr': 0}, {'v_depth': 16}, {'v_width': 9000}, {'v_rowbytes': 100},
                       {'v_baseaddr': 0x10}):
            fb, v = self.screen()
            for key, value in change.items():
                setattr(v, key, value)
            with self.subTest(change=change):
                self.assertIsNone(self.geometry(v))
                self.assertEqual(self.panic(v, b'x', []), 0)        # falls back to the stripes
                self.assertEqual(fb[0], 0x5a5a5a5a)                 # screen untouched

    def test_exit_reason_panic_renders_readably(self):
        fb, v = self.screen()
        description = b'Namespace SIGNAL, Code 6, Abort trap: 6 ' + bytes(range(0x41, 0x5b)) * 5
        slide = 0x4000000
        result = self.panic(v, EXIT_FORMAT, [b'initproc exited', b'-- exit reason:', 2, 6, description],
                            caller=0xfffffff0078a89c0 - slide - slide, slide=slide)
        self.assertEqual(result, 1)
        lines = self.read_text(fb, v)
        raw = self.read_text(fb, v, raw=True)
        self.assertEqual(lines[0], 'PANIC  (plusra1n io_panic text)')
        self.assertRegex(lines[1], r'^fmt    0x[0-9a-f]{16}$')
        self.assertTrue(lines[2].startswith('caller 0x'))
        self.assertEqual(lines[3], f'slide  0x{slide:x}  reason 0')
        self.assertEqual(lines[4], '')
        message = ''.join(raw[5:]).split('[held')[0].rstrip()
        want = ('initproc exited -- exit reason: -- exit reason namespace 2 subcode 0x6 description: '
                + description.decode())
        self.assertEqual(message, want)                             # wrapped at the screen width, nothing lost
        self.assertTrue(all(len(line) <= self.geometry(v)[3] for line in lines))
        pitch = v.v_rowbytes // 4
        self.assertTrue(all(fb[y * pitch + 1080] == 0x5a5a5a5a for y in range(0, 1920, 97)))  # padding untouched
        self.assertEqual({fb[i] for i in range(0, 1080)}, {0})       # top margin cleared to black

    def test_exception_panic_prints_unslid_pc_and_lr(self):
        fb, v = self.screen()
        slide = 0x8000000
        pc, lr = 0xfffffff005b5f930 + slide, 0xfffffff005b5b9e0 + slide
        self.assertEqual(self.panic(v, EXCEPTION_FORMAT, [b'Kernel data abort.', pc, lr, 0x1234, b''],
                                    slide=slide, exception_format='self'), 1)
        lines = self.read_text(fb, v)
        self.assertIn('pc     0xfffffff005b5f930', lines)
        self.assertIn('lr     0xfffffff005b5b9e0  (unslid)', lines)
        self.assertIn(f'Kernel data abort. at pc 0x{pc:016x}, lr 0x{lr:016x} (saved state: 0x1234)',
                      ''.join(self.read_text(fb, v, raw=True)))

    def test_exception_panic_prints_the_frame_pointer_backtrace(self):
        fb, v = self.screen()
        slide = 0x8000000
        rets = [0xfffffff0077ad5ec, 0xfffffff0071234a0, 0xfffffff005f10010]
        frames = (ctypes.c_uint64 * 8)()                     # three frames up the stack: [next fp, return address]
        base = ctypes.addressof(frames)
        for i, ret in enumerate(rets):
            frames[2 * i] = base + 16 * (i + 1) if i + 1 < len(rets) else 0
            frames[2 * i + 1] = ret + slide
        self.keep.append(frames)
        args = [b'Kernel data abort.', 0xfffffff0077ad608 + slide, rets[0] + slide, 0x1234, b''] + [0] * 29
        args += [base, rets[0] + slide, 0, 0, 0, 0x96000006, 0]          # fp (argument 34), lr, sp, pc, cpsr, esr, far
        self.assertEqual(self.panic(v, EXCEPTION_FORMAT, args, slide=slide, exception_format='self'), 1)
        lines = self.read_text(fb, v)
        self.assertIn('bt  0xfffffff0077ad5ec 0xfffffff0071234a0', lines)
        self.assertIn('bt  0xfffffff005f10010', lines)

    def test_a_fault_inside_the_renderer_falls_back_to_the_stripes(self):
        fb, v = self.screen()
        slide = 0x8000000
        start = 0xfffffff0078b6000
        pc = start + 0x123 + slide
        result = self.panic(v, EXCEPTION_FORMAT, [b'Kernel data abort.', pc, 0, 0, b''], slide=slide,
                            start=start, size=0x1000, exception_format='self')
        self.assertEqual(result, 0)
        self.assertEqual(fb[0], 0x5a5a5a5a)
        self.assertEqual(self.panic(v, EXCEPTION_FORMAT, [b'Kernel data abort.', start + 0x1000 + slide, 0, 0, b''],
                                    slide=slide, start=start, size=0x1000, exception_format='self'), 1)  # outside

    def test_bad_va_list_still_renders_the_format(self):
        fb, v = self.screen()
        fmt_ptr = self.cstr(b'plain %d message')
        cfg = Config(self=0, vinfo=ctypes.addressof(v), exception_format=0, start=0, size=0)
        self.assertEqual(self.lib.pt_host_panic(ctypes.byref(cfg), 0, fmt_ptr, 0x10, 0, 0), 1)
        self.assertIn('plain ? message', self.read_text(fb, v))


if __name__ == '__main__':
    unittest.main()
