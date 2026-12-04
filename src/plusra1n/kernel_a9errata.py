"""Give the iOS 17 boot CPU the A9's errata (chicken-bit) setup instead of the A10's.

Why (docs/research/ios17/IBEC_NO_KPP.md, hardware 2026-12-02): with the framebuffer ladder, all ten checkpoints before
the MMU switch paint and then the kernel stops. Right after the switch, start_first_cpu sets CPU-model-specific bits in
Apple's HID registers. The iPadOS 17 kernel does the A10 set (HID0/HID1/HID3/S3_3_C15_C1_0); the A9 has registers of
the same names with different meanings. The phone's working 16.7.16 kernel does the A9 set at the same place
(HID13/HID8/HID7/S3_3_C15_C0_0, plus one revision-specific bit).

What changes (profiles/targets/<target>/a9-errata.json, reviewed and word-checked):
- the A10 block (22 words) becomes NOPs; execution falls through to the code after it, as when the block is done;
- the A9 block (28 words, copied verbatim from the 16.7.16 kernel; its only branches stay inside it) runs from a code
  cave, through a hook just before the MMU switch, where the cave is reachable by physical address. The block uses
  only x12/x13, which are dead there (redefined after the switch before any read);
- `patch`, each kind narrowly checked:
  - `load_offset`: only the offset of an LDR (same size and registers) changes. boot_args->memSizeActual (+0x2d8) and
    bootFlags (+0x2d0) are read where iBoot-7459 writes them (608-byte CommandLine), not at iOS 17's +0x478 / +0x470.
  - `aprr_result`: the ORR that combines the two APRR checks in the pmap becomes MOVZ #0 -- nothing is xPRR-protected,
    as on the A9, which has no APRR (its register reads are zeroed, so every read-only mapping looked tampered with and
    the first read-only zone page panicked).
  - `pan_read_one`: the only two PAN reads (kernel_a10cpu makes them 0) feed "PAN disabled" panics; they read 1.
  - `ret_function`: rorgn_stash_range and rorgn_lockdown (A10 AMCC/KTRR read-only region) return at once: their
    lock-regs parser panics on the A9 tree ("/chosen/lock-regs/amcc not found"); the A9 has no such lock.
  - `nop_selfloop`: the low reset vector's waits for the (now never set) region bounds / lockdown flag.
  - `nop_bcond`: a B.cond becomes a NOP. Used in zalloc_ro_mut's source check: its "const memory" bounds are set
    only by rorgn_stash_range (A10 AMCC read-only region, skipped above), so they stay 0 and every copy from constant
    data panicked; the two "outside const memory" branches fall through instead (that check only).
  - `rewrite` (separate list): a block of consecutive words replaced as a unit, each original word checked. The
    replacement may contain only these PC-relative instructions: B, BL, B.cond, CBZ/CBNZ, TBZ/TBNZ, each landing inside
    the block or on a target the profile lists; anything else PC-relative (ADR/ADRP/literal loads) is refused. Used to
    give iOS 17's task MIG id 3403 (mach_ports_register) handler the iOS 16 request format back. A replacement ADRP is
    allowed only when its resolved page is listed in the block's `data_targets` (the block is written in place, so the
    ADRP page is fixed).
  - `cbz_to_b`: a CBZ/CBNZ becomes an unconditional short forward B to a profiled `target`. Used in AppleImage4's AP
    chip getter: the phone's devicetree says crypto-hash-method = "sha1" (A9 boot chain), iOS 17 has no SHA1 AP chip
    and returns NULL for it (then faults on it), so "sha1" takes the SHA2-384 chip path instead.
- `nop`: system-register writes the A9 must not see during start. The only one is `msr CPACR_EL1` (FP enable): the A9's
  KPP monitor traps CPACR writes to EL3, and before the kernel has talked to it (smc #0x11) it never returns.

Pure function, unit-tested against the real kernel bytes.
"""
import hashlib
import struct

from .core import require
from .kernel_fbmark import _b, find_cave, pc_relative

NOP = 0xd503201f


def apply_a9_errata(kernel: bytes, kc, profile: dict, *, original: bytes | None = None, userland: str = '16',
                    drop: tuple = ()) -> dict:
    """Return the patched kernel and a record of what moved where. The A10 block is verified against `original`
    (the pristine kernel) when given: other passes (kernel_a10cpu) may already have neutralised words inside it.
    `userland` picks the ramdisk userland the kernel will run: a rewrite tagged `"userland": "ios16"` (the iOS 16 MIG
    ABI shims) is applied only for '16'; untagged sites always apply."""
    require(profile.get('schema') == 1, 'Unexpected a9-errata schema.')
    out = bytearray(kernel)
    word = lambda va: struct.unpack_from('<I', out, kc.offset(va))[0]

    remove_va = int(profile['remove']['va'], 16)
    old = [int(w, 16) for w in profile['remove']['words']]
    reference = original if original is not None else kernel
    for n, expected in enumerate(old):
        require(struct.unpack_from('<I', reference, kc.offset(remove_va + 4 * n))[0] == expected,
                f'A10 errata block word {n} at {remove_va + 4 * n:#x} is not the profiled instruction.')

    block = [int(w, 16) for w in profile['block']['words']]
    require(hashlib.sha256(struct.pack(f'<{len(block)}I', *block)).hexdigest() == profile['block']['sha256'],
            'The A9 errata block does not match its pinned hash.')
    for n, w in enumerate(block):
        if pc_relative(w):  # only conditional branches inside the block are allowed
            require(w & 0xff000010 == 0x54000000, f'A9 errata block word {n} is a PC-relative non-branch.')
            imm = (w >> 5) & 0x7ffff
            target = n + (imm - (1 << 19) if imm & (1 << 18) else imm)
            require(0 <= target < len(block), f'A9 errata block word {n} branches outside the block.')

    hook_va, hook_expected = int(profile['hook']['va'], 16), int(profile['hook']['expected'], 16)
    require(word(hook_va) == hook_expected, f'Errata hook {hook_va:#x} is not the profiled instruction.')
    require(not pc_relative(hook_expected), 'The errata hook instruction is PC-relative.')

    nops = profile.get('nop', [])
    for site in nops:
        va, expected = int(site['va'], 16), int(site['expected'], 16)
        require(word(va) == expected, f'A9 NOP site {va:#x} is not the profiled instruction.')
        if site.get('kind') == 'store':   # STRB WZR, [Xn, #imm]: a flag clear
            require(expected & 0xffc0001f == 0x3900001f, f'A9 NOP site {va:#x} is not a STRB WZR.')
        else:
            require(expected & 0xffd00000 == 0xd5100000, f'A9 NOP site {va:#x} is not a system-register write.')
        struct.pack_into('<I', out, kc.offset(va), NOP)

    patches = profile.get('patch', [])
    for site in patches:
        va, expected, replacement = int(site['va'], 16), int(site['expected'], 16), int(site['replacement'], 16)
        require(word(va) == expected, f'A9 patch site {va:#x} is not the profiled instruction.')
        kind = site.get('kind')
        if kind == 'load_offset':        # only the offset of an LDR (same size and registers)
            ok = (expected & 0xffc00000 in (0xf9400000, 0xb9400000) and replacement & 0xffc00000 == expected & 0xffc00000
                  and (expected ^ replacement) & ~(0xfff << 10) == 0)
        elif kind == 'aprr_result':      # 64-bit ORR (shifted register) of the APRR checks -> MOVZ Xd, #0
            ok = expected & 0xff200000 == 0xaa000000 and replacement == 0xd2800000 | (expected & 0x1f)
        elif kind == 'pan_read_one':     # kernel_a10cpu's MOVZ Xt, #0 for a PAN read -> MOVZ Xt, #1
            ok = expected & 0xffffffe0 == 0xd2800000 and replacement == expected | 0x20
        elif kind == 'ret_function':     # a function's first instruction (STP pre-index on SP) -> RET
            ok = expected & 0xffc003e0 == 0xa98003e0 and replacement == 0xd65f03c0
        elif kind == 'nop_selfloop':     # CBZ/CBNZ to itself (a wait loop) -> NOP
            ok = expected & 0x7e000000 == 0x34000000 and (expected >> 5) & 0x7ffff == 0 and replacement == NOP
        elif kind == 'nop_bcond':        # a conditional branch (B.cond) -> NOP: the check it ends always falls through
            ok = expected & 0xff000010 == 0x54000000 and replacement == NOP
        elif kind == 'nop_cbz':          # CBZ/CBNZ (forward, not a self-loop) -> NOP: the guarded block always runs
            ok = (expected & 0x7e000000 == 0x34000000 and (expected >> 5) & 0x7ffff not in (0,) and
                  not (expected >> 23) & 1 and replacement == NOP)
        elif kind == 'diag_brk':         # research diagnostic only: any instruction -> BRK #imm (a panic proves the site ran)
            ok = site.get('diagnostic') is True and replacement & 0xffe0001f == 0xd4200000
        elif kind == 'cbz_to_b':         # CBZ/CBNZ -> unconditional B to a short forward target named in the profile
            target = int(site.get('target', '0'), 16)
            ok = (expected & 0x7e000000 == 0x34000000 and replacement & 0xfc000000 == 0x14000000
                  and 0 < target - va <= 0x40 and replacement == 0x14000000 | ((target - va) >> 2))
        else:
            ok = False
        require(ok, f'A9 patch site {va:#x}: {kind!r} does not allow {expected:#010x} -> {replacement:#010x}.')
        struct.pack_into('<I', out, kc.offset(va), replacement)

    require(userland in ('16', '17'), f'Unknown userland {userland!r}.')
    rewrites = [r for r in profile.get('rewrite', []) if r.get('userland', f'ios{userland}') == f'ios{userland}'
                and r.get('dropped_by') not in drop]          # e.g. 'charging' restores Apple's usb_500_100 lookup (P5)
    for site in rewrites:
        va = int(site['va'], 16)
        old_words = [int(w, 16) for w in site['expected']]
        new_words = [int(w, 16) for w in site['replacement']]
        allowed = {int(t, 16) for t in site['branch_targets']}
        data_pages = set(site.get('data_targets', []))
        require(len(old_words) == len(new_words) > 0, f'A9 rewrite {va:#x}: word counts differ.')
        for n, w in enumerate(old_words):
            require(word(va + 4 * n) == w, f'A9 rewrite {va:#x}: word {n} is not the profiled instruction.')
        end = va + 4 * len(new_words)
        for n, w in enumerate(new_words):
            pc = va + 4 * n
            if w & 0x7c000000 == 0x14000000:                               # B / BL
                t = pc + (((w & 0x3ffffff) ^ 0x2000000) - 0x2000000) * 4
            elif w & 0xff000010 == 0x54000000 or w & 0x7e000000 == 0x34000000:   # B.cond, CBZ/CBNZ
                t = pc + ((((w >> 5) & 0x7ffff) ^ 0x40000) - 0x40000) * 4
            elif w & 0x7e000000 == 0x36000000:                             # TBZ/TBNZ
                t = pc + ((((w >> 5) & 0x3fff) ^ 0x2000) - 0x2000) * 4
            elif w & 0x9f000000 == 0x90000000:                             # ADRP: in-place, so its page is fixed
                imm = ((w >> 29) & 3) | (((w >> 5) & 0x7ffff) << 2)
                page = (pc & ~0xfff) + ((imm - (1 << 21) if imm & (1 << 20) else imm) << 12)
                require(f'{page:#x}' in data_pages,
                        f'A9 rewrite {va:#x}: word {n} ADRP page {page:#x} is not in data_targets.')
                continue
            else:
                require(not pc_relative(w), f'A9 rewrite {va:#x}: word {n} ({w:#010x}) is PC-relative.')
                continue
            require(va <= t < end or t in allowed,
                    f'A9 rewrite {va:#x}: word {n} branches to {t:#x}, outside the block and the listed targets.')
        for n, w in enumerate(new_words):
            struct.pack_into('<I', out, kc.offset(va + 4 * n), w)

    stub = block + [hook_expected, None]
    cave_va = find_cave(bytes(out), kc, len(stub) * 4)
    cave_off = kc.offset(cave_va)
    require(all(b == 0 for b in out[cave_off:cave_off + len(stub) * 4]), 'Errata cave is not zero-filled.')
    stub[-1] = _b((hook_va + 4) - (cave_va + (len(stub) - 1) * 4))
    for n, w in enumerate(stub):
        struct.pack_into('<I', out, cave_off + 4 * n, w)
    for n in range(len(old)):
        struct.pack_into('<I', out, kc.offset(remove_va + 4 * n), NOP)
    struct.pack_into('<I', out, kc.offset(hook_va), _b(cave_va - hook_va))
    return {'patched': bytes(out), 'removed_a10_words': len(old), 'a9_block_words': len(block), 'nops': len(nops),
            'patches': len(patches), 'rewrites': len(rewrites), 'userland': userland, 'dropped': list(drop),
            'cave_va': f'{cave_va:#x}', 'hook_va': f'{hook_va:#x}'}
