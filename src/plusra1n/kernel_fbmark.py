"""Paint a marker bar on the boot framebuffer the instant the kernel starts, before it has a console.

Why (docs/research/ios17/IBEC_NO_KPP.md, DEVICE RESULT): the monitor-less iOS 17 kernel booted to a blank screen and
no verbose text, because a fault in the first instructions of `start` happens before the kernel brings up its own
console -- so `-v` and `panic-wait-forever` show nothing. This injects a tiny position-independent stub at the kernel's
entry that fills the top of the framebuffer with a colour, using only the boot_args pointer iBoot leaves in x0 and
physical addressing (the MMU is still off at entry). If the next boot shows the bar, the kernel reached entry and the
fault is after it; the marker is then moved deeper, boot by boot, to bracket the fault.

How it hooks in: the A9 iOS 17 kernelcache entry is a single `B _start_first_cpu` followed by NOP padding. We redirect
that branch to a zero-filled code cave in __TEXT_EXEC holding the stub, and the stub ends by branching to the original
target. Nothing is relocated; the only two words changed are the entry branch and (in the cave) the stub.

boot_args (arm64 XNU, stable through iOS 17): Video.v_baseAddr @ 0x28, v_rowBytes @ 0x38, v_height @ 0x48 (all u64).

Pure function, unit-tested against the real kernel bytes. The stub was assembled with clang (-arch arm64) and pinned
here as words; `_encode_colour` only re-encodes the MOVZ/MOVK pair for the chosen fill colour.
"""
import struct

from .core import require

NOP = 0xd503201f
# clang-assembled stub, 14 words. Word 6/7 are the colour (MOVZ/MOVK w14); word 13 is the branch-back placeholder.
# 0 ldr x9,[x0,#0x28]   fb base (phys)        7 movk w14,#hi,lsl16
# 1 cbz x9, Lskip                             8 Lloop: cbz x13, Lskip
# 2 ldr x10,[x0,#0x38]  rowBytes              9 str  w14,[x9]
# 3 ldr x11,[x0,#0x48]  height               10 add  x9,x9,#4
# 4 lsr x11,x11,#2      top quarter          11 sub  x13,x13,#4
# 5 mul x13,x10,x11     bytes to fill        12 b    Lloop
# 6 movz w14,#lo                             13 b    <original entry target>   (patched in)
STUB = [0xf9401409, 0xb4000189, 0xf9401c0a, 0xf940240b, 0xd342fd6b, 0x9b0b7d4d,
        0x529fffee, 0x72bfffee, 0xb40000ad, 0xb900012e, 0x91001129, 0xd10011ad, 0x17fffffc, NOP]
STUB_WORDS = len(STUB)
COLOUR_LO, COLOUR_HI, BRANCH_BACK = 6, 7, 13


def _b(delta_bytes: int) -> int:
    """Encode an unconditional B covering a signed byte delta (must be 4-aligned and in +/-128 MiB)."""
    require(delta_bytes % 4 == 0, 'Branch delta is not instruction-aligned.')
    imm = delta_bytes // 4
    require(-(1 << 25) <= imm < (1 << 25), f'Branch out of range ({delta_bytes} bytes).')
    return 0x14000000 | (imm & 0x3ffffff)


def _b_target(word: int, at_va: int) -> int:
    """Target VA of a B at at_va (raises if word is not a plain B)."""
    require(word & 0xfc000000 == 0x14000000, f'Entry word {word:#010x} is not an unconditional branch.')
    imm = word & 0x3ffffff
    if imm & (1 << 25):
        imm -= 1 << 26
    return at_va + imm * 4


def _encode_colour(colour: int) -> tuple[int, int]:
    require(0 <= colour <= 0xffffffff, 'Colour must be a 32-bit value.')
    movz = 0x52800000 | ((colour & 0xffff) << 5) | 14          # movz w14, #lo
    movk = 0x72a00000 | (((colour >> 16) & 0xffff) << 5) | 14  # movk w14, #hi, lsl 16
    return movz, movk


def entry_va(kernel: bytes, slice_offset: int = 0) -> int:
    """The LC_UNIXTHREAD entry PC of the (thin, or fat with its slice offset) kernel."""
    base = slice_offset
    require(kernel[base:base + 4] == bytes.fromhex('cffaedfe'), 'Not an arm64 Mach-O at the slice offset.')
    ncmds = struct.unpack_from('<I', kernel, base + 16)[0]
    i = base + 32
    for _ in range(ncmds):
        cmd, size = struct.unpack_from('<II', kernel, i)
        if cmd == 0x5:  # LC_UNIXTHREAD; arm_thread_state64: pc is reg index 32 after flavor(4)+count(4)
            return struct.unpack_from('<Q', kernel, i + 16 + 32 * 8)[0]
        i += size
    raise AssertionError('No LC_UNIXTHREAD entry in the kernel.')


def find_cave(kernel: bytes, kc, need_words: int) -> int:
    """VA of a 16-aligned run of >= need_words zero words inside __TEXT_EXEC (prefers the last, past live code)."""
    segs = [s for s in kc.segments if s['name'] == '__TEXT_EXEC']
    require(segs, 'No __TEXT_EXEC segment.')
    s = segs[0]
    va0, size = s['addr'], s['size']
    fo = kc.offset(va0)
    blob = kernel[fo:fo + size]
    need = need_words * 4 + 16  # a little slack so the 16-aligned start still fits
    best = None
    run = 0
    start = 0
    for off in range(len(blob)):
        if blob[off] == 0:
            if run == 0:
                start = off
            run += 1
        else:
            if run >= need:
                best = start
            run = 0
    if run >= need:
        best = start
    require(best is not None, 'No code cave large enough in __TEXT_EXEC.')
    return (va0 + best + 15) & ~15  # 16-align


def apply_fb_marker(kernel: bytes, kc, *, slice_offset: int = 0, cave_va: int | None = None,
                    colour: int = 0xffffffff) -> dict:
    """Return (patched kernel, record). Redirects the entry branch through a framebuffer-paint stub in a cave."""
    out = bytearray(kernel)
    evA = entry_va(kernel, slice_offset)
    entry_off = kc.offset(evA)
    entry_word = struct.unpack_from('<I', out, entry_off)[0]
    original_target = _b_target(entry_word, evA)
    if cave_va is None:
        cave_va = find_cave(kernel, kc, STUB_WORDS)
    cave_off = kc.offset(cave_va)
    # The cave must be clear for the whole stub.
    require(all(b == 0 for b in out[cave_off:cave_off + STUB_WORDS * 4]),
            f'Cave at {cave_va:#x} is not zero-filled for {STUB_WORDS} words.')
    stub = list(STUB)
    stub[COLOUR_LO], stub[COLOUR_HI] = _encode_colour(colour)
    back_va = cave_va + BRANCH_BACK * 4
    stub[BRANCH_BACK] = _b(original_target - back_va)
    for n, word in enumerate(stub):
        struct.pack_into('<I', out, cave_off + n * 4, word)
    struct.pack_into('<I', out, entry_off, _b(cave_va - evA))
    return {'patched': bytes(out),
            'entry_va': f'{evA:#x}', 'cave_va': f'{cave_va:#x}',
            'original_target': f'{original_target:#x}', 'colour': f'{colour:#010x}'}
