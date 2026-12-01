"""Research: find where a known patch site lives in another build of the same kext.

Read-only. Takes a window of instructions around a site in the reference kernel,
masks the parts that move between builds (PC-relative offsets, page offsets,
literal loads), and searches the same kext's __TEXT_EXEC in the other kernel.
Only a unique match is reported as found; anything else is reported as such.

Used to port base patches from the A10 iPad 16.1 kernel to the A9 one, and later
to other builds. Pattern porting, never address porting.

usage (as a module): find_site(ref_kc, new_kc, kext, address, before=12, after=12)
"""
import struct

from plusra1n.kc import KC


def mask(op):
    if op & 0x7c000000 == 0x14000000:          # B, BL
        return op & 0xfc000000
    if op & 0xff000010 == 0x54000000:          # B.cond
        return op & 0xff00001f
    if op & 0x7e000000 == 0x34000000:          # CBZ, CBNZ
        return op & 0xff00001f
    if op & 0x7e000000 == 0x36000000:          # TBZ, TBNZ
        return op & 0xfff8001f
    if op & 0x1f000000 == 0x10000000:          # ADR, ADRP
        return op & 0x9f00001f
    if op & 0x3b000000 == 0x18000000:          # LDR literal
        return op & 0xff00001f
    if op & 0x7f800000 == 0x11000000:          # ADD/SUB immediate (page offsets)
        return op & 0xffc003ff
    if op & 0x3b200c00 == 0x39000000 or op & 0x3b000000 == 0x39000000:  # LDR/STR unsigned imm
        rn = (op >> 5) & 31
        return op if rn == 31 else op & 0xffc003ff  # keep stack offsets, mask global/page ones
    return op


def text_exec(k, kext):
    if kext == 'XNU':  # the kernel's own code: the top-level __TEXT_EXEC segment
        segs = [s for s in k.segments if s['name'] == '__TEXT_EXEC']
    else:
        segs = [s for s in k.ksegments(kext) if s['name'] == '__TEXT_EXEC']
    assert len(segs) == 1, f'{kext}: expected one __TEXT_EXEC'
    s = segs[0]
    return s['addr'], k.read(s['addr'], s['size'])


def words(blob):
    return list(struct.unpack(f'<{len(blob) // 4}I', blob[:len(blob) // 4 * 4]))


def find_site(ref, new, kext, address, before=12, after=12):
    """Return (status, new_address or candidates, detail)."""
    ra, rblob = text_exec(ref, kext)
    na, nblob = text_exec(new, kext)
    rw, nw = words(rblob), words(nblob)
    i = (address - ra) // 4
    assert 0 <= i < len(rw), 'site is outside the reference kext'
    lo, hi = max(0, i - before), min(len(rw), i + after + 1)
    pattern = [mask(x) for x in rw[lo:hi]]
    masked = [mask(x) for x in nw]
    hits = [j for j in range(len(masked) - len(pattern) + 1) if masked[j:j + len(pattern)] == pattern]
    sites = [na + 4 * (j + i - lo) for j in hits]
    if len(sites) == 1:
        exact = nw[hits[0] + i - lo] == rw[i]
        return 'FOUND', sites[0], 'same instruction bytes' if exact else 'same shape, different immediates'
    return ('AMBIGUOUS' if sites else 'NOT FOUND'), sites, f'window {hi - lo} instructions'


if __name__ == '__main__':
    import sys
    ref, new = KC(sys.argv[1]), KC(sys.argv[2])
    for spec in sys.argv[3:]:
        kext, address = spec.split('@')
        st, where, detail = find_site(ref, new, kext, int(address, 16))
        print(f'{spec:62} {st:9} {hex(where) if st == "FOUND" else len(where)} {detail}')
