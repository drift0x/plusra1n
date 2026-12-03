"""Neutralise the A10 CTRR/KTRR read-only-region lockdown in an iPadOS 17 kernel so it can run on the A9 6s Plus.

The A9 has no CTRR hardware (it protects the kernel text with KPP, the 0xC000 monitor trailer the packager keeps).
The A10 iOS 17 kernel programs CTRR (`S3_4_C15_C2_x`) and reads its region bounds inside pmap/PPL. On A9 those system
registers do not exist. We NOP the lockdown writes and make the bound reads return 0 (region treated as unlocked),
the same approach checkra1n/palera1n use for KTRR-disable. Two bound writes sit in the __LAST protected-instruction
stubs, whose callers verify the stub's exact words; those checks are updated to expect the NOP (`pinst_expect`). Sites are a reviewed, hash-checked list in
`profiles/targets/<target>/ctrr-disable.json`, derived statically (docs/research/ios17/FEASIBILITY.md).

UNVERIFIED on hardware: there is no A9 iOS 17 boot path yet. Pure function, unit-tested against the real kernel bytes.
"""
import struct
from .core import require


def apply_ctrr_disable(kernel: bytes, kc, profile: dict) -> bytes:
    """Return a copy of the decompressed kernel with every CTRR site replaced. `kc` maps VA->file offset."""
    require(profile.get('schema') == 1, 'Unexpected ctrr-disable schema.')
    out = bytearray(kernel)
    changed = 0
    for site in profile['sites']:
        va = int(site['va'], 16)
        expected = int(site['expected'], 16)
        replacement = int(site['replacement'], 16)
        offset = kc.offset(va)
        actual = struct.unpack_from('<I', out, offset)[0]
        require(actual == expected,
                f'CTRR site {va:#x}: kernel word {actual:#010x} != expected {expected:#010x}; refusing to patch.')
        # Writes must become NOP; reads must become MOV Xt,#0 keeping the original destination register.
        if site['kind'] == 'nop_write':
            require(replacement == 0xd503201f, f'CTRR write site {va:#x} replacement is not NOP.')
        elif site['kind'] == 'pinst_expect':
            # The __LAST trampolines check that a protected-instruction stub still holds the expected `msr; ret` before
            # calling it (and hang on a mismatch). When the stub's msr becomes NOP, the check's expected constant is
            # updated to match: only the 16-bit immediate of a MOVK into the same register and shift changes.
            require(expected & 0xff800000 == 0xf2800000 and replacement & 0xff800000 == 0xf2800000
                    and (expected ^ replacement) & ~(0xffff << 5) == 0,
                    f'CTRR pinst check site {va:#x} is not a MOVK immediate change.')
        else:
            require(site['kind'] == 'read_zero' and replacement & 0xffffffe0 == 0xd2800000
                    and (replacement & 0x1f) == (expected & 0x1f),
                    f'CTRR read site {va:#x} replacement is not MOV Xt,#0 for the original register.')
        struct.pack_into('<I', out, offset, replacement)
        changed += 1
    require(changed == len(profile['sites']), 'Not every CTRR site was applied.')
    return bytes(out)
