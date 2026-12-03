"""Readable panic screen for the iOS 17 kernel: a self-contained text renderer the 'io_panic' hold calls first.

The io_panic stub (kernel_fbmark) hooks panic_trap_to_debugger's first instruction. With a renderer configured it
masks interrupts, saves the panic's arguments and calls this blob (resources/kernel/panic_text17.c/.s). When the
video console is up -- the kernel's `vinfo` (osfmk/console/video_console.c, struct vc_info) has a mapped
v_baseaddr and sane geometry -- the blob clears the screen, prints a header (format string and panic caller,
unslid; pc/lr for CPU-exception panics) and the fully formatted panic message in its own 5x8 font, scaled to the
panel width (1080 px -> 24 x 40 px cells), and holds in `b .`. Otherwise (early boot, before initialize_screen has
mapped the screen) it returns and the stripe codes are painted as before.

The blob is built from source with kernel_compile.c_helper and committed as panic_text17.flat with a pinned sha256,
so building a kernel needs no Xcode; tests rebuild it from source and compare. It is linked page-aligned (its C code
uses ADRP for the font and strings) and placed at a page-aligned VA in a __TEXT_EXEC zero run. Its configuration
record (link VAs of itself, vinfo, the exception-panic format and the blob extent) is filled at placement; at run
time it derives the KASLR slide from its own address, like the stripe stub.

vinfo in 21H461 (docs/research/ios17/IBEC_NO_KPP.md, "Panic text screen"): 0xfffffff0079203b8, written only by
initialize_screen (0xfffffff007318e18) under its lock: height @0, width @4, depth @8, rowbytes @0xc, baseaddr @0x10
(= ml_io_map(phys page, size, 7, 3, 1) + PE_state.video.v_offset), physaddr @0x40, rows/columns/rowscanbytes
@0x48/0x4c/0x50.
"""
import hashlib
import struct
from pathlib import Path

from .core import require

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / 'resources/kernel/panic_text17.c'
ASSEMBLY = ROOT / 'resources/kernel/panic_text17.s'
BLOB = ROOT / 'resources/kernel/panic_text17.flat'
# tools/build_panic_text.py prints it; tests/test_kernel_panic_text.py rebuilds from source and compares.
BLOB_SHA256 = '17c930f52281cb1f37469b9e553412c3f504c42885c68f4bbe96aac33186f014'
BLOB_SIZE = 4759
ENTRY = '_pt_entry'
PAGE = 0x1000
# Anchors in panic_text17.s, in record order: self, vinfo, exception_format, start, size.
ANCHORS = tuple(0x5054434f4e464731 + i for i in range(5))
CONFIG_FIELDS = ('self', 'vinfo', 'exception_format', 'start', 'size')


def compile_renderer(project, work: Path) -> tuple[bytes, dict, int]:
    """Build the flat blob from source with the project's c_helper toolchain (needs Xcode for clang).
    Object and link caches go to `work`, not to resources/prebuilt."""
    from . import kernel_compile
    saved = kernel_compile.PREBUILT_OBJECTS, kernel_compile.PREBUILT_LINKED
    kernel_compile.PREBUILT_OBJECTS, kernel_compile.PREBUILT_LINKED = work / 'objects', work / 'linked'
    try:
        flat, symbols, base = kernel_compile.c_helper(project, SOURCE, ASSEMBLY, work, ENTRY, assembly_first=True,
                                                      alignment=PAGE, hidden=True, allow_adrp=True)
    finally:
        kernel_compile.PREBUILT_OBJECTS, kernel_compile.PREBUILT_LINKED = saved
    require(base % PAGE == 0 and symbols[ENTRY] == base, 'The panic text blob is not page-aligned at its entry.')
    return bytes(flat), symbols, base


def template() -> bytes:
    """The committed blob, checked against its pinned sha256."""
    data = BLOB.read_bytes()
    require(hashlib.sha256(data).hexdigest() == BLOB_SHA256,
            'resources/kernel/panic_text17.flat does not match its pinned sha256 (rebuild it with '
            'tools/build_panic_text.py and update BLOB_SHA256).')
    return data


def config_offset(blob: bytes) -> int:
    """Offset of the configuration record (five anchors in a row, each present exactly once)."""
    needle = b''.join(struct.pack('<Q', a) for a in ANCHORS)
    require(blob.count(needle) == 1 and all(blob.count(struct.pack('<Q', a)) == 1 for a in ANCHORS),
            'Panic text configuration anchors are missing or not unique.')
    offset = blob.index(needle)
    require(offset % 8 == 0, 'Panic text configuration record is misaligned.')
    return offset


def link(blob: bytes, va: int, *, vinfo: int, exception_format: int) -> bytes:
    """The blob with its configuration record filled for placement at `va` (page-aligned)."""
    require(va % PAGE == 0, 'The panic text blob must be placed page-aligned (its code uses ADRP).')
    offset = config_offset(blob)
    values = (va + offset, vinfo, exception_format, va, len(blob))
    out = bytearray(blob)
    struct.pack_into('<5Q', out, offset, *values)
    return bytes(out)


def zero_runs(data: bytes, kc, segment: str = '__TEXT_EXEC'):
    """(va, size) of every zero run of at least one page in the segment, in address order."""
    import re
    seg = next((s for s in kc.segments if s['name'] == segment), None)
    require(seg is not None, f'No {segment} segment.')
    off = kc.offset(seg['addr'])
    blob = data[off:off + seg['size']]
    return [(seg['addr'] + m.start(), m.end() - m.start()) for m in re.finditer(rb'\x00{%d,}' % PAGE, blob)]


def find_page_cave(data: bytes, kc, size: int, avoid: tuple[int, int] | None = None, gap: int = 64) -> int:
    """Page-aligned VA of `size` zero bytes in __TEXT_EXEC, at least `gap` zero bytes after the start of the run
    (never directly behind live code) and outside `avoid` = [lo, hi). Takes the last run that fits."""
    best = None
    for start, length in zero_runs(data, kc):
        va = (start + gap + PAGE - 1) & ~(PAGE - 1)
        while va + size <= start + length:
            if avoid is None or va + size <= avoid[0] or va >= avoid[1] + gap:
                best = va
                break
            va += PAGE
    require(best is not None, f'No page-aligned code cave of {size:#x} bytes in __TEXT_EXEC.')
    return best


def place(kernel: bytes, kc, *, vinfo: int, exception_format: int, avoid: tuple[int, int] | None = None,
          blob: bytes | None = None) -> tuple[bytes, dict]:
    """Write the linked blob into a page-aligned cave. Returns (kernel, record)."""
    blob = template() if blob is None else blob
    va = find_page_cave(kernel, kc, len(blob), avoid)
    linked = link(blob, va, vinfo=vinfo, exception_format=exception_format)
    out = bytearray(kernel)
    off = kc.offset(va)
    require(not any(out[off:off + len(linked)]), f'Panic text cave at {va:#x} is not zero-filled.')
    out[off:off + len(linked)] = linked
    return bytes(out), {'va': f'{va:#x}', 'size': len(linked), 'entry': f'{va:#x}',
                        'template_sha256': hashlib.sha256(blob).hexdigest(),
                        'linked_sha256': hashlib.sha256(linked).hexdigest(),
                        'vinfo': f'{vinfo:#x}', 'exception_format': f'{exception_format:#x}'}
