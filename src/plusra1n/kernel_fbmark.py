"""Paint marker bands on the boot framebuffer as the kernel starts, before it has a console.

Why (docs/research/ios17/IBEC_NO_KPP.md): a fault early in `start` happens before the kernel brings up its console, so
`-v` and `panic-wait-forever` show nothing. These stubs paint horizontal bands with the physical framebuffer address
iBoot leaves in boot_args (the MMU is still off), so a boot shows how far execution got:
- band 0 (top) at the kernel entry: the entry `B _start_first_cpu` is redirected through the entry stub, which also
  saves the framebuffer base and band size in a small data area in the cave;
- band k at checkpoint k: the instruction at the checkpoint is replaced by a branch to a stub that saves every register
  it uses (x9 via TPIDR_EL1 as scratch, the rest in the data area), paints band k, restores them,
  runs the displaced instruction and branches back. Flags are untouched (no flag-setting instructions).

Scratch register: TPIDR_EL1, which start_first_cpu does not touch before the MMU switch (it sets it after). A first
version used the DBGBVR0_EL1 debug register; with the 16.7.16 KPP monitor underneath, debug-register access may trap to
EL3, and that boot painted band 0 only (2026-12-02), so the ladder avoids debug registers.

Only valid while the MMU is off: a physical framebuffer write after the MMU switch would itself fault. Checkpoints are
therefore chosen before it (profiles/targets/<target>/fb-ladder.json).

Bands are 1/16 of the screen height each. boot_args (arm64 XNU, stable through iOS 17): Video.v_baseAddr @ 0x28,
v_rowBytes @ 0x38, v_height @ 0x48. The stubs were assembled with clang (-arch arm64) and are pinned here as words;
only the ADR to the data area, the band number, the colour, the displaced word and the branches are filled in.
Pure function, unit-tested against the real kernel bytes.
"""
import struct

from .core import require

NOP = 0xd503201f

# Entry stub, 18 words: zeroes the status slot (words 0/1: adrp+str, physical with the MMU off; NOPs without a slot),
# paints band 0, saves (fb base, band bytes) at data+0, then word 17 branches to the original entry target.
# Fields: 8 = adr x11, data; 11/12 = colour (movz/movk w14).
ENTRY_STUB = [None, None, 0xf9401409, 0xb40001c9, 0xf9401c0a, 0xf940240b, 0xd344fd6b, 0x9b0b7d4a,
              None, 0xa9002969, 0xaa0a03ed, None, None, 0xb400008d, 0xb800452e, 0xd10011ad,
              0x17fffffd, None]
E_SLOT_ADRP, E_SLOT_STR, E_ADR, E_COLOUR, E_BACK = 0, 1, 8, (11, 12), 17

# Checkpoint stub, 20 template words + 2. Fields: 1 = adr x9, data; 7 = movz x12, #band; 10/11 = colour; then
# 20 = the displaced instruction and 21 = the branch back to the checkpoint + 4.
CP_STUB = [0xd518d089, None, 0xa9012d2a, 0xa902352c, 0xf900192e, 0xa9402d2a, 0xb400014a, None,
           0x9b0c296a, 0xaa0b03ed, None, None, 0xb400008d, 0xb800454e, 0xd10011ad, 0x17fffffd,
           0xa9412d2a, 0xa942352c, 0xf940192e, 0xd538d089]
CP_ADR, CP_BAND, CP_COLOUR, CP_DISPLACED, CP_BACK = 1, 7, (10, 11), 20, 21
CP_WORDS = len(CP_STUB) + 2  # + displaced + branch back
DATA_BYTES = 64              # fb base, band bytes, saved x10..x14, bootstrap TTBR0 table (+56)

# 'map_fb' checkpoint (MMU off, TPIDR_EL1 scratch): paints its band, records x25 (the bootstrap page tables, = the
# identity TTBR0 table) at data+56, then adds an identity (V=P) block entry for the framebuffer's 32 MB block --
# normal non-cacheable (MAIR index 1), PXN|UXN -- through the L1 entry, so screen writes keep working after the MMU
# switch for as long as the bootstrap TTBR0 is live. Skips the mapping if the L1 entry is not a table, or the
# L2 slot is already valid (inside the kernel's own identity range: never overwrite a live entry).
MAP_STUB = [0xd518d089, None, 0xa9012d2a, 0xa902352c, 0xf900192e, 0xa9402d2a, 0xb400032a, None,
            0x9b0c296a, 0xaa0b03ed, None, None, 0xb400008d, 0xb800454e, 0xd10011ad, 0x17fffffd,
            0xf9001d39, 0xf940012a, 0xd364994b, 0xf86b7b2c, 0x3600016c, 0x3608014c, 0x92748d8c, 0xd3598d4d,
            0xf86d798e, 0x370000ce, 0x9267594b, 0xd281c0ae, 0xaa0e016b, 0xb24b056b, 0xf82d798b, 0xa9412d2a,
            0xa942352c, 0xf940192e, 0xd538d089]
# 'sp' checkpoint (arm_init onwards): saves x9..x14 and the kernel's TTBR0 on the stack (TPIDR_EL1 is live; the data
# area is in kernel text, read-only after arm_vm_init, so the stub never writes it), cleans the data area's cached copy
# with DC CIVAC (read-permission checked, unlike DC IVAC), then borrows TTBR0: the bootstrap identity table recorded by
# 'map_fb' (same ASID), which still maps the screen after arm_vm_init has switched the kernel to its own tables. It
# paints (each pixel cleaned to memory), restores the kernel's TTBR0 and flushes the TLB.
# NOT valid once arm_vm_init has zeroed the bootstrap root/L2 tables (arm_vm_init+0x214/+0x230 in 21H461): from then on
# the borrowed table no longer maps the screen and the first pixel store faults after the next TLB flush. Profiles set
# last_safe_va, and tests/test_kernel_fbmark.py refuses ladders with checkpoints in that stretch or after it.
SP_STUB = [0xd10103ff, 0xa9002be9, 0xa90133eb, 0xa9023bed, None, 0xd50b7e29, 0x9100e12d, 0xd50b7e2d,
           0xd5033f9f, 0xf9401d2d, 0xb400038d, 0xa9402d2a, 0xb400034a, 0xd538200c, 0xf9001bec, 0x92503d8e,
           0xaa0d01ce, 0xd5033f9f, 0xd518200e, 0xd5033fdf, None, 0x9b0c296a, 0xaa0b03ed, None,
           None, 0xb40000cd, 0xb900014e, 0xd50b7e2a, 0x9100114a, 0xd10011ad, 0x17fffffb, 0xd5033f9f,
           0xf9401bec, 0xd518200c, 0xd5033fdf, 0xd508871f, 0xd5033b9f, 0xd5033fdf, 0xa9423bed, 0xa94133eb,
           0xa9402be9, 0x910103ff]
# 'vp' checkpoint (after the MMU switch, still executing at the physical address through the identity map, before
# start_first_cpu returns into arm_init): turns the MMU off around the paint (x9 in TPIDR_EL1, x10 in TPIDRRO_EL0,
# both left as the kernel set them: zero), so the band does not depend on any mapping or cache state.
VP_STUB = [0xd518d089, 0xd51bd06a, 0xd5381009, 0x927ff92a, 0xd5033f9f, 0xd518100a, 0xd5033fdf, None,
           0xa901314b, 0xa902394d, 0xa940314b, 0xb400014b, None, 0x9b0d2d8b, 0xaa0c03ed, None,
           None, 0xb400008d, 0xb800456e, 0xd10011ad, 0x17fffffd, 0xa941314b, 0xa942394d, 0xd5033f9f,
           0xd5181009, 0xd5033fdf, 0xd53bd06a, 0xd51bd07f, 0xd538d089, 0xd518d09f]
# 'io' checkpoint (after arm_vm_init only, at top-level points with no kernel lock held): saves x0-x18, x30 and NZCV on
# the stack, calls the kernel's own ml_io_map(fb_phys + k*band, band, 7, 3, 0) -- the arguments the kernel uses for its
# per-CPU register blocks -- and paints that one band through the returned mapping. Needs no bootstrap table, so it
# survives arm_vm_init zeroing them. Each marker maps only its own band (~0.5 MB of early I/O VA, not the whole screen).
IO_STUB = [0xd102c3ff, 0xa90007e0, 0xa9010fe2, 0xa90217e4, 0xa9031fe6, 0xa90427e8, 0xa9052fea, 0xa90637ec,
           0xa9073fee, 0xa90847f0, 0xa9097bf2, 0xd53b4209, 0xf90053e9, None, 0xd50b7e29, 0xd5033f9f,
           0xa9402d2a, 0xb400024a, None, 0x9b0c2960, 0xf90057eb, 0xaa0b03e1, 0x528000e2, 0x52800063,
           0x52800004, None, 0xb4000120, 0xf94057ed, None, None, 0xb400008d, 0xb800440e,
           0xd10011ad, 0x17fffffd, 0xd5033f9f, 0xf94053e9, 0xd51b4209, 0xa9497bf2, 0xa94847f0, 0xa9473fee,
           0xa94637ec, 0xa9452fea, 0xa94427e8, 0xa9431fe6, 0xa94217e4, 0xa9410fe2, 0xa94007e0, 0x9102c3ff]
IO_BL = 25

# Status strip (hardware/review 2026-12-02): io_map has an early bump path (startup phase <= 5) and a late kmem path;
# a marker calling it after vm_mem_bootstrap was the first to take the late path, so its failure could not be told from
# the kernel's. 'io_once' (at a point proven to work, early path) maps FOUR bands once and saves the VA in a writable,
# unreferenced __DATA slot (profile 'status_slot'); every later 'io_paint' only loads that VA and paints line j of the
# strip (a line = band/8; 16 lines) -- no call, no allocation, no lock, independent of the startup phase.
ONCE_STUB = [0xd102c3ff, 0xa90007e0, 0xa9010fe2, 0xa90217e4, 0xa9031fe6, 0xa90427e8, 0xa9052fea, 0xa90637ec,
             0xa9073fee, 0xa90847f0, 0xa9097bf2, 0xd53b4209, 0xf90053e9, None, 0xd50b7e29, 0xd5033f9f,
             0xa9402d2a, 0xb40002aa, None, 0x9b0c2960, 0xf90057eb, 0xd37ef561, 0x528000e2, 0x52800063,
             0x52800004, None, 0xb4000180, None, None, 0xf94057ed, 0xd343fdad, None,
             None, 0xb400008d, 0xb800440e, 0xd10011ad, 0x17fffffd, 0xd5033f9f, 0xf94053e9, 0xd51b4209,
             0xa9497bf2, 0xa94847f0, 0xa9473fee, 0xa94637ec, 0xa9452fea, 0xa94427e8, 0xa9431fe6, 0xa94217e4,
             0xa9410fe2, 0xa94007e0, 0x9102c3ff]
ONCE_BL, ONCE_ADRP, ONCE_STR = 25, 27, 28
PAINT_STUB = [0xd100c3ff, 0xa9002be9, 0xa90133eb, 0xa9023bed, None, None, 0xb400020a, None,
              0xd50b7e29, 0xd5033f9f, 0xf940052b, 0xd343fd6b, None, 0x9b0c296a, 0xaa0b03ed, None,
              None, 0xb400008d, 0xb800454e, 0xd10011ad, 0x17fffffd, 0xd5033f9f, 0xa9423bed, 0xa94133eb,
              0xa9402be9, 0x9100c3ff]
PAINT_ADRP, PAINT_LDR = 4, 5
STRIP_LINES = 16
# 'io_index' (hooked at the kernel_startup_initialize_upto loop's `ldp x8, x0, [x22, #8]`, x22 = the startup entry about
# to run): paints a 24-stripe code in the two bands below the status lines -- entry->func bits [13:2] then entry->arg
# bits [15:4], MSB first, white = 1, red = 0. The pattern left on screen names the entry that was running. Paint-only.
IDX_STUB = [0xd10103ff, 0xa9002be9, 0xa90133eb, 0xa9023bed, 0xa90343ef, None, None, 0xb400042a,
            None, 0xd50b7e29, 0xd5033f9f, 0xf940052b, 0x8b0b054a, 0xd37ff96d, 0xd280030e, 0x9ace09ad,
            0xd342fdad, 0xd37ef5ad, 0xf94006cc, 0xd342fd8c, 0x92402d8c, 0xf9400ace, 0xd344fdce, 0x92402dce,
            0xaa0c31cc, 0xd28002ef, 0x9acf258e, 0x3600006e, 0x12800010, 0x14000002, 0x52bffff0, 0xaa0d03ee,
            0xb400008e, 0xb8004550, 0xd10011ce, 0x17fffffd, 0xb400006f, 0xd10005ef, 0x17fffff4, 0xd5033f9f,
            0xa94343ef, 0xa9423bed, 0xa94133eb, 0xa9402be9, 0x910103ff]
IDX_ADRP, IDX_LDR = 5, 6
# 'io_mark': like io_index but paints this site's own constant 24-bit code (the profile's 'code'), for bisecting inside
# a function. Paint-only; saves x9-x16; x0-x8 untouched.
MARK_STUB = [0xd10103ff, 0xa9002be9, 0xa90133eb, 0xa9023bed, 0xa90343ef, None, None, 0xb400038a,
             None, 0xd50b7e29, 0xd5033f9f, 0xf940052b, 0x8b0b054a, 0xd37ff96d, 0xd280030e, 0x9ace09ad,
             0xd342fdad, 0xd37ef5ad, None, None, 0xd28002ef, 0x9acf258e, 0x3600006e, 0x12800010,
             0x14000002, 0x52bffff0, 0xaa0d03ee, 0xb400008e, 0xb8004550, 0xd10011ce, 0x17fffffd, 0xb400006f,
             0xd10005ef, 0x17fffff4, 0xd5033f9f, 0xa94343ef, 0xa9423bed, 0xa94133eb, 0xa9402be9, 0x910103ff]
MARK_ADRP, MARK_LDR, MARK_CODE = 5, 6, (18, 19)
# 'io_panic' (hooked at panic_trap_to_debugger's first instruction; terminal, never returns): masks DAIF and paints two
# 24-stripe codes over the four mapped bands (status lines included), white = 1, each stripe's lower half black so
# neighbours cannot merge under camera glare. The zero colour tells the mode:
#   BLUE   = CPU-exception panic (format == the profile's exception_format): the second and third varargs (the
#            faulting pc and lr), unslid, bits 25:2.
#   YELLOW = exit-reason panic (format == the profile's detail_format, "%s %s -- exit reason namespace %d subcode
#            0x%llx ..."): the third and fourth varargs (namespace, subcode), raw, bits 23:0.
#   GREEN  = any other panic: the format string (unslid, bits 23:0) and the panic caller (unslid, bits 25:2).
# Varargs are read through x1 (va_list *) only if it is a kernel pointer. Then it spins in `b .` -- no reboot path.
# Words 86/87 hold the stub's own link address (KASLR slide), 88/89 and 90/91 the two format strings' unslid addresses.
PANIC_STUB = [0xd5034fdf, None, None, 0xb4000a4a, None, 0xd50b7e29, 0xd5033f9f, 0xf940052b,
              0x10ffff0c, 0x580009ad, 0xcb0d018c, 0xcb0c000e, 0x5800098d, 0x32083fe3, 0xeb0d01df, 0x540002e0,
              0x5800094d, 0xeb0d01df, 0x540000e0, 0x92405dce, 0xcb0c00cf, 0xd342fdef, 0x92405def, 0x32089fe3,
              0x1400001d, 0x12801fe3, 0xd280000e, 0xd280000f, 0xb4000321, 0xf9400027, 0x9370fce8, 0xb100051f,
              0x540002a1, 0xf94008ee, 0x92405dce, 0xf9400cef, 0x92405def, 0x14000010, 0xd280000e, 0xd280000f,
              0xb40001a1, 0xf9400027, 0x9370fce8, 0xb100051f, 0x54000121, 0xf94004ee, 0xcb0c01ce, 0xd342fdce,
              0x92405dce, 0xf94008ef, 0xcb0c01ef, 0xd342fdef, 0x92405def, 0xd280018d, 0x9acd096d, 0xd342fdad,
              0xd37ef5ad, 0xd343fda4, 0xd37ef484, 0xcb0401a5, 0xd2800051, 0xaa0e03f0, 0xaa0f03ee, 0xd28002e9,
              0x9ac9260c, 0x3600006c, 0x12800008, 0x14000002, 0x2a0303e8, 0xaa0503ec, 0xb400008c, 0xb8004548,
              0xd100118c, 0x17fffffd, 0xaa0403ec, 0xb400008c, 0xb800455f, 0xd100118c, 0x17fffffd, 0xb4000069,
              0xd1000529, 0x17ffffef, 0xd1000631, 0xb5fffd51, 0xd5033f9f, 0x14000000, None, None,
              None, None, None, None]
PANIC_ADRP, PANIC_LDR, PANIC_LINK, PANIC_EXCFMT, PANIC_DETFMT = 1, 2, (86, 87), (88, 89), (90, 91)
# Panic text screen (an io_panic checkpoint with a 'vinfo' field; kernel_panic_text): these words go in front of
# PANIC_STUB. They mask DAIF, save x0-x7/x30, `bl` the text renderer with the panic's own arguments, restore them and
# fall through into PANIC_STUB unchanged. The renderer never returns once it has drawn (it holds in `b .`); it returns
# only when the video console is not up (vinfo.v_baseaddr == 0: early boot) or the panic is a fault inside itself,
# and the stripe codes are painted as before. PANIC_STUB's indices (and its link address) shift by len(PANIC_DISPATCH).
PANIC_DISPATCH = [0xd5034fdf, 0xd10143ff, 0xa90007e0, 0xa9010fe2, 0xa90217e4, 0xa9031fe6, 0xf90023fe, None,
                  0xa94007e0, 0xa9410fe2, 0xa94217e4, 0xa9431fe6, 0xf94023fe, 0x910143ff]
DISPATCH_BL = 7

# kind: (template, (adr field, register), (band field, register), colour fields)
KINDS = {'paint': (CP_STUB, (1, 9), (7, 12), (10, 11)),
         'map_fb': (MAP_STUB, (1, 9), (7, 12), (10, 11)),
         'vp': (VP_STUB, (7, 10), (12, 13), (15, 16)),
         'sp': (SP_STUB, (4, 9), (20, 12), (23, 24)),
         'io': (IO_STUB, (13, 9), (18, 12), (28, 29)),
         'io_once': (ONCE_STUB, (13, 9), (18, 12), (31, 32)),
         'io_paint': (PAINT_STUB, (7, 9), (12, 12), (15, 16)),
         'io_index': (IDX_STUB, (8, 9), (None, None), None),
         'io_mark': (MARK_STUB, (8, 9), (None, None), None),
         'io_panic': (PANIC_STUB, (4, 9), (None, None), None)}
BANDLESS = {'io_index', 'io_mark', 'io_panic'}


def panic_text(point: dict) -> bool:
    """An io_panic checkpoint that renders the panic text first (it names the kernel's vinfo)."""
    return point.get('kind') == 'io_panic' and bool(point.get('vinfo'))


def stub_layout(point: dict):
    """(template, (adr field, register), (band field, register), colour fields, prefix words) of a checkpoint's stub,
    without the displaced instruction and the branch back. Only a panic-text io_panic has a prefix."""
    template, adr, band, colour = KINDS[point.get('kind', 'paint')]
    if panic_text(point):
        pre = len(PANIC_DISPATCH)
        return list(PANIC_DISPATCH) + list(template), (adr[0] + pre, adr[1]), band, colour, pre
    return list(template), adr, band, colour, 0
# Cumulative mode: band k
# paints one block from the top down to the end of band k, in band k's colour. In each template the word after the band
# field (madd: start = fb + k*band) becomes `mul` (count = (k+1)*band, start stays fb) and the next (count = band)
# becomes NOP. Word positions are the band field + 1 and + 2 in every template. A checkpoint marked 'solo' still paints
# only its own band (a probe: put it last, at the bottom, where no cumulative block reaches).
CUMULATIVE_MUL = {'paint': 0x9b0c7d6d, 'map_fb': 0x9b0c7d6d, 'sp': 0x9b0c7d6d,   # mul x13, x11, x12
                  'vp': 0x9b0d7d8d}                                            # mul x13, x12, x13

PALETTE = [0xffffffff, 0xffff0000, 0xff00ff00, 0xff0000ff, 0xffffff00, 0xff00ffff, 0xffff00ff, 0xffff8000]
MAX_BANDS = 16


def _b(delta_bytes: int) -> int:
    """Encode an unconditional B covering a signed byte delta (must be 4-aligned and in +/-128 MiB)."""
    require(delta_bytes % 4 == 0, 'Branch delta is not instruction-aligned.')
    imm = delta_bytes // 4
    require(-(1 << 25) <= imm < (1 << 25), f'Branch out of range ({delta_bytes} bytes).')
    return 0x14000000 | (imm & 0x3ffffff)


def _b_target(word: int, at_va: int) -> int:
    """Target VA of a B at at_va (raises if word is not a plain B)."""
    require(word & 0xfc000000 == 0x14000000, f'Word {word:#010x} is not an unconditional branch.')
    imm = word & 0x3ffffff
    if imm & (1 << 25):
        imm -= 1 << 26
    return at_va + imm * 4


def _adr(rd: int, delta_bytes: int) -> int:
    require(-(1 << 20) <= delta_bytes < (1 << 20), 'ADR out of range.')
    imm = delta_bytes & 0x1fffff
    return 0x10000000 | ((imm & 3) << 29) | ((imm >> 2) << 5) | rd


def _adrp(rd: int, pc: int, target: int) -> int:
    imm = ((target & ~0xfff) - (pc & ~0xfff)) >> 12
    require(-(1 << 20) <= imm < (1 << 20), 'ADRP out of range.')
    imm &= 0x1fffff
    return 0x90000000 | ((imm & 3) << 29) | ((imm >> 2) << 5) | rd


def _with_imm12_x(word: int, offset: int) -> int:
    """A 64-bit LDR/STR (unsigned offset) with its byte offset replaced."""
    require(word & 0xffc00000 in (0xf9000000, 0xf9400000) and offset % 8 == 0 and offset < 0x8000,
            'Not a 64-bit LDR/STR, or an unencodable offset.')
    return (word & ~(0xfff << 10)) | ((offset >> 3) << 10)


def _encode_colour(colour: int) -> tuple[int, int]:
    require(0 <= colour <= 0xffffffff, 'Colour must be a 32-bit value.')
    movz = 0x52800000 | ((colour & 0xffff) << 5) | 14          # movz w14, #lo
    movk = 0x72a00000 | (((colour >> 16) & 0xffff) << 5) | 14  # movk w14, #hi, lsl 16
    return movz, movk


def pc_relative(word: int) -> bool:
    """True for instructions whose meaning depends on their address (cannot be displaced into a stub)."""
    return ((word & 0x7c000000) == 0x14000000          # B, BL
            or (word & 0xff000010) == 0x54000000       # B.cond
            or (word & 0x7e000000) in (0x34000000, 0x36000000)  # CBZ/CBNZ, TBZ/TBNZ
            or (word & 0x1f000000) == 0x10000000       # ADR, ADRP
            or (word & 0x3b000000) == 0x18000000       # LDR (literal), PRFM (literal)
            or (word & 0xfe1f0000) == 0xd61f0000)      # BR, BLR, RET, ERET...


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


def find_cave(kernel: bytes, kc, need_bytes: int) -> int:
    """VA of a 16-aligned zero run of >= need_bytes inside __TEXT_EXEC (the last one, past live code)."""
    segs = [s for s in kc.segments if s['name'] == '__TEXT_EXEC']
    require(segs, 'No __TEXT_EXEC segment.')
    va0, size = segs[0]['addr'], segs[0]['size']
    fo = kc.offset(va0)
    blob = kernel[fo:fo + size]
    need = need_bytes + 32  # slack for alignment and a zero gap before the stub
    best, run, start = None, 0, 0
    for off, byte in enumerate(blob):
        if byte == 0:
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
    return (va0 + best + 16 + 15) & ~15


def apply_fb_ladder(kernel: bytes, kc, *, slice_offset: int = 0, checkpoints: list | None = None,
                    cave_va: int | None = None, colours: list | None = None, cumulative: bool = False,
                    io_map: dict | None = None, status_slot: dict | None = None) -> dict:
    """Entry band plus one band per checkpoint ({'va', 'expected', 'label'}). Returns the patched kernel and a record."""
    checkpoints = checkpoints or []
    require(sum(1 for p in checkpoints if p.get('kind', 'paint') not in BANDLESS) < MAX_BANDS,
            f'At most {MAX_BANDS - 1} band-painting checkpoints.')
    colours = colours or [PALETTE[i % len(PALETTE)] for i in range(len(checkpoints) + 1)]
    require(len(colours) == len(checkpoints) + 1, 'One colour per band.')
    out = bytearray(kernel)
    slot_va = int(status_slot['va'], 16) if status_slot else None
    kinds_used = {p.get('kind', 'paint') for p in checkpoints}
    if kinds_used & {'io_once', 'io_paint', 'io_index', 'io_mark', 'io_panic'}:
        require(status_slot is not None, "'io_once'/'io_paint' checkpoints need the profile's status_slot.")
        require(slot_va % 8 == 0, 'The status slot must be 8-byte aligned.')
        once_at = [i for i, p in enumerate(checkpoints) if p.get('kind') == 'io_once']
        require(len(once_at) == 1, 'Exactly one io_once checkpoint is needed for io_paint.')
        require(all(i > once_at[0] for i, p in enumerate(checkpoints)
                    if p.get('kind') in ('io_paint', 'io_index', 'io_mark', 'io_panic')),
                'io_paint/io_index/io_mark checkpoints must come after the io_once one.')
        once_band = once_at[0] + 1
        require(all(i + 1 - once_band < STRIP_LINES for i, p in enumerate(checkpoints) if p.get('kind') == 'io_paint'),
                'More status lines than the strip holds.')
    if kinds_used & {'io', 'io_once'}:
        require(io_map is not None, "'io' checkpoints need the profile's ml_io_map entry.")
        io_map_va = int(io_map['va'], 16)
        require(struct.unpack_from('<I', out, kc.offset(io_map_va))[0] == int(io_map['expected_first_word'], 16),
                f'ml_io_map at {io_map_va:#x} is not the profiled function.')
    ev = entry_va(kernel, slice_offset)
    entry_off = kc.offset(ev)
    original_target = _b_target(struct.unpack_from('<I', out, entry_off)[0], ev)

    for point in checkpoints:
        require(point.get('kind', 'paint') in KINDS, f"Unknown checkpoint kind {point.get('kind')!r}.")
    words_of = lambda point: len(stub_layout(point)[0]) + 2
    code_bytes = len(ENTRY_STUB) * 4 + sum(words_of(p) for p in checkpoints) * 4
    need = code_bytes + 15 + DATA_BYTES
    if cave_va is None:
        cave_va = find_cave(kernel, kc, need)
    require(cave_va % 16 == 0, 'The cave must be 16-aligned.')
    cave_off = kc.offset(cave_va)
    require(all(b == 0 for b in out[cave_off:cave_off + need]), f'Cave at {cave_va:#x} is not zero-filled.')
    data_va = (cave_va + code_bytes + 15) & ~15

    text_points = [p for p in checkpoints if panic_text(p)]
    require(len(text_points) <= 1, 'At most one panic-text io_panic checkpoint.')
    text_record = None
    if text_points:                                      # the renderer, in its own page-aligned cave
        from .kernel_panic_text import place
        point = text_points[0]
        require('exception_format' in point, 'io_panic needs the exception_format.')
        placed, text_record = place(bytes(out), kc, vinfo=int(point['vinfo'], 16),
                                    exception_format=int(point['exception_format'], 16),
                                    avoid=(cave_va, data_va + DATA_BYTES))
        out[:] = placed
        text_va = int(text_record['entry'], 16)

    def put(va, words):
        for n, word in enumerate(words):
            require(word is not None, 'Unfilled stub field.')
            struct.pack_into('<I', out, kc.offset(va) + n * 4, word)

    entry = list(ENTRY_STUB)
    if slot_va is not None:                              # zero the status slot first (physical, MMU off)
        entry[E_SLOT_ADRP] = _adrp(11, cave_va + E_SLOT_ADRP * 4, slot_va)
        entry[E_SLOT_STR] = _with_imm12_x(0xf907f97f, slot_va & 0xfff)        # str xzr, [x11, #slot]
    else:
        entry[E_SLOT_ADRP] = entry[E_SLOT_STR] = NOP
    entry[E_ADR] = _adr(11, data_va - (cave_va + E_ADR * 4))
    entry[E_COLOUR[0]], entry[E_COLOUR[1]] = _encode_colour(colours[0])
    entry[E_BACK] = _b(original_target - (cave_va + E_BACK * 4))
    put(cave_va, entry)
    struct.pack_into('<I', out, entry_off, _b(cave_va - ev))

    bands = [{'band': 0, 'label': 'kernel entry', 'va': f'{ev:#x}', 'colour': f'{colours[0]:#010x}'}]
    stub_va = cave_va + len(ENTRY_STUB) * 4
    seen = {ev}
    for band, point in enumerate(checkpoints, start=1):
        va, expected = int(point['va'], 16), int(point['expected'], 16)
        require(va not in seen, f'Checkpoint {va:#x} is used twice.')
        seen.add(va)
        offset = kc.offset(va)
        word = struct.unpack_from('<I', out, offset)[0]
        require(word == expected, f'Checkpoint {va:#x}: kernel word {word:#010x} != expected {expected:#010x}.')
        require(not pc_relative(word), f'Checkpoint {va:#x}: {word:#010x} is PC-relative and cannot be displaced.')
        kind = point.get('kind', 'paint')
        template, (adr_at, adr_reg), (band_at, band_reg), colour_at, pre = stub_layout(point)
        stub = list(template) + [None, None]
        stub[adr_at] = _adr(adr_reg, data_va - (stub_va + adr_at * 4))
        if kind == 'io_panic':                           # terminal: paints fmt/caller codes, then holds
            if pre:                                      # panic text first: bl the renderer
                stub[DISPATCH_BL] = 0x94000000 | (_b(text_va - (stub_va + DISPATCH_BL * 4)) & 0x3ffffff)
            panic_va = stub_va + pre * 4                 # PANIC_STUB's own start (its slide reference)
            stub[pre + PANIC_ADRP] = _adrp(9, panic_va + PANIC_ADRP * 4, slot_va)
            stub[pre + PANIC_LDR] = _with_imm12_x(0xf947f92a, slot_va & 0xfff)
            stub[pre + PANIC_LINK[0]], stub[pre + PANIC_LINK[1]] = panic_va & 0xffffffff, panic_va >> 32
            require('exception_format' in point, 'io_panic needs the exception_format (unslid VA of the exception panic format).')
            exc = int(point['exception_format'], 16)
            stub[pre + PANIC_EXCFMT[0]], stub[pre + PANIC_EXCFMT[1]] = exc & 0xffffffff, exc >> 32
            require('detail_format' in point, 'io_panic needs the detail_format (unslid VA of the exit-reason panic format).')
            det = int(point['detail_format'], 16)
            stub[pre + PANIC_DETFMT[0]], stub[pre + PANIC_DETFMT[1]] = det & 0xffffffff, det >> 32
        elif kind == 'io_mark':                          # paints this site's constant code; no band/colour
            code = int(point['code'], 16)
            require(0 <= code < (1 << 24), 'io_mark codes are 24-bit.')
            stub[MARK_ADRP] = _adrp(9, stub_va + MARK_ADRP * 4, slot_va)
            stub[MARK_LDR] = _with_imm12_x(0xf947f92a, slot_va & 0xfff)
            stub[MARK_CODE[0]] = 0xd2800000 | ((code & 0xffff) << 5) | 12          # movz x12, #lo
            stub[MARK_CODE[1]] = 0xf2a00000 | ((code >> 16) << 5) | 12             # movk x12, #hi, lsl 16
        elif kind == 'io_index':                         # paints the running startup entry's code; no band/colour
            stub[IDX_ADRP] = _adrp(9, stub_va + IDX_ADRP * 4, slot_va)
            stub[IDX_LDR] = _with_imm12_x(0xf947f92a, slot_va & 0xfff)
        elif kind == 'io_once':                          # maps bands k..k+3 once; paints line 0 of the strip
            stub[band_at] = 0xd2800000 | (band << 5) | band_reg
            stub[ONCE_BL] = 0x94000000 | (_b(io_map_va - (stub_va + ONCE_BL * 4)) & 0x3ffffff)
            stub[ONCE_ADRP] = _adrp(9, stub_va + ONCE_ADRP * 4, slot_va)
            stub[ONCE_STR] = _with_imm12_x(0xf907f920, slot_va & 0xfff)   # str x0, [x9, #slot]
        elif kind == 'io_paint':                         # paints line (k - io_once's k) of the strip, no call
            stub[band_at] = 0xd2800000 | ((band - once_band) << 5) | band_reg
            stub[PAINT_ADRP] = _adrp(9, stub_va + PAINT_ADRP * 4, slot_va)
            stub[PAINT_LDR] = _with_imm12_x(0xf947f92a, slot_va & 0xfff)
        elif kind == 'io':                               # maps and paints only band k (fb + k*band, one band)
            stub[band_at] = 0xd2800000 | (band << 5) | band_reg
            stub[IO_BL] = 0x94000000 | (_b(io_map_va - (stub_va + IO_BL * 4)) & 0x3ffffff)   # bl ml_io_map
        elif cumulative and not point.get('solo'):
            require(template[band_at + 1] & 0xffe08000 == 0x9b000000 and template[band_at + 2] & 0xffe0ffe0 == 0xaa0003e0,
                    f'{kind} template: no madd/mov after the band field.')
            stub[band_at] = 0xd2800000 | ((band + 1) << 5) | band_reg   # movz xN, #band+1
            stub[band_at + 1] = CUMULATIVE_MUL[kind]
            stub[band_at + 2] = NOP
        else:
            stub[band_at] = 0xd2800000 | (band << 5) | band_reg   # movz xN, #band
        if colour_at:
            stub[colour_at[0]], stub[colour_at[1]] = _encode_colour(colours[band])
        stub[-2] = word                                 # the displaced instruction
        stub[-1] = _b((va + 4) - (stub_va + (len(stub) - 1) * 4))
        put(stub_va, stub)
        struct.pack_into('<I', out, offset, _b(stub_va - va))
        bands.append({'band': band, 'kind': kind, 'solo': bool(point.get('solo')), 'label': point.get('label', ''),
                      'va': f'{va:#x}',
                      'colour': f'{colours[band]:#010x}'})
        stub_va += len(stub) * 4
    return {'patched': bytes(out), 'cumulative': cumulative, 'entry_va': f'{ev:#x}', 'cave_va': f'{cave_va:#x}',
            'data_va': f'{data_va:#x}', 'panic_text': text_record,
            'original_target': f'{original_target:#x}', 'bands': bands}


def apply_fb_marker(kernel: bytes, kc, *, slice_offset: int = 0, cave_va: int | None = None,
                    colour: int = 0xffffffff) -> dict:
    """The entry band alone (band 0)."""
    result = apply_fb_ladder(kernel, kc, slice_offset=slice_offset, cave_va=cave_va, colours=[colour])
    result['colour'] = f'{colour:#010x}'
    return result
