"""Research: `this`-relative accesses with a CFG worklist and per-class attribution.

Read-only. Seeds: each class's own overriding vtable methods (`this` in x0, class
known). Walks conditional and unconditional branches; at a BL into the driver with
`this` in x0 it walks the callee with the same class. State per path: registers
holding `this`, registers holding its vtable pointer. Reports per instruction:
('field', class, offset) for LDR/STR/ADD-immediate on `this`, and
('virtual', class, offset) for a load through `this`'s vtable pointer.
"""
import struct

RET = 0xd65f03c0


def signed(v, bits):
    return v - (1 << bits) if v & (1 << (bits - 1)) else v


def walk(kc, code, seeds, limit=400000, known_vtables=None):
    known_vtables = known_vtables or {}   # address of a class's vtable (as stored in the GOT) -> class
    lo, hi = code['addr'], code['addr'] + code['size']
    out = {}
    seen = set()
    work = [(pc, cls, frozenset({0}), frozenset()) for pc, cls in seeds]
    pages = {}
    steps = 0
    while work and steps < limit:
        pc, cls, this, vtab = work.pop()
        while lo <= pc < hi:
            key = (pc, cls, this, vtab)
            if key in seen:
                break
            seen.add(key)
            steps += 1
            w = struct.unpack('<I', kc.read(pc, 4))[0]
            rd, rn = w & 31, (w >> 5) & 31
            this, vtab = set(this), set(vtab)
            nxt = pc + 4
            if w == RET or w & 0xfffffc1f == 0xd61f0000:            # RET / BR
                break
            if w & 0x9f000000 == 0x90000000:                          # ADRP: remember the page
                imm = signed(((w >> 5) & 0x7ffff) << 2 | ((w >> 29) & 3), 21)
                pages[(pc, rd)] = None
                this.discard(rd); vtab.discard(rd)
                page_reg = getattr(walk, '_p', {})
                page_reg[rd] = (pc & ~4095) + (imm << 12)
                walk._p = page_reg
                this, vtab = frozenset(this), frozenset(vtab)
                pc = nxt
                continue
            page_reg = getattr(walk, '_p', {})
            if w & 0x3b000000 == 0x39000000 and w & (1 << 22) and (w >> 30) & 3 == 3 and rn in page_reg and rn not in this:
                slot = page_reg[rn] + ((w >> 10) & 4095) * 8
                try:
                    value = struct.unpack('<Q', kc.read(slot, 8))[0]
                except ValueError:
                    value = None
                page_reg.pop(rd, None)
                if value in known_vtables:                               # a parent's vtable via the GOT
                    vtab.add(rd); this.discard(rd)
                    this, vtab = frozenset(this), frozenset(vtab)
                    pc = nxt
                    continue
            if w & 0xff200000 == 0x8b000000 and (rn in this or (w >> 16) & 31 in this):   # ADD xd, this, xm (indexed)
                this.add(rd); vtab.discard(rd)
                this, vtab = frozenset(this), frozenset(vtab)
                pc = nxt
                continue
            if w & 0xffe0ffe0 == 0xaa0003e0:                          # mov xd, xm
                rm = (w >> 16) & 31
                (this.add if rm in this else this.discard)(rd)
                (vtab.add if rm in vtab else vtab.discard)(rd)
            elif w & 0x3b000000 == 0x39000000:                        # LDR/STR unsigned imm
                size = 1 << ((w >> 30) & 3)
                off = ((w >> 10) & 4095) * size
                load = bool(w & (1 << 22))
                if rn in vtab and load and size == 8:
                    out[pc] = ('virtual', cls, off)
                elif rn in this:
                    if load and off == 0 and size == 8:
                        vtab.add(rd)
                        this.discard(rd)
                        nxt_state_vt = True
                    else:
                        out[pc] = ('field', cls, off)
                if load and not (rn in this and off == 0 and size == 8):
                    this.discard(rd)
                    vtab.discard(rd)
            elif w & 0xff800000 == 0x91000000:                        # ADD xd, xn, #imm (no shift)
                if rn in this and rd != rn or (rn in this and (w >> 10) & 4095):
                    out[pc] = ('field', cls, (w >> 10) & 4095)
                this.discard(rd)
                vtab.discard(rd)
            elif w & 0xfc000000 == 0x94000000:                        # BL
                target = pc + 4 * signed(w & 0x3ffffff, 26)
                if lo <= target < hi and 0 in this:
                    work.append((target, cls, frozenset({0}), frozenset()))
                this = {r for r in this if 19 <= r <= 28 or r == 29}
                vtab = {r for r in vtab if 19 <= r <= 28}
            elif w & 0xfffffc1f == 0xd63f0000:                        # BLR
                this = {r for r in this if 19 <= r <= 28}
                vtab = {r for r in vtab if 19 <= r <= 28}
            elif w & 0x7c000000 == 0x14000000:                        # B
                nxt = pc + 4 * signed(w & 0x3ffffff, 26)
            elif w & 0xff000010 == 0x54000000 or w & 0x7e000000 in (0x34000000, 0x36000000):
                if w & 0x7e000000 == 0x36000000:
                    target = pc + 4 * signed((w >> 5) & 0x3fff, 14)
                else:
                    target = pc + 4 * signed((w >> 5) & 0x7ffff, 19)
                work.append((target, cls, frozenset(this), frozenset(vtab)))
            elif w & 0x9f000000 in (0x90000000, 0x10000000) or w & 0x1f000000 in (
                    0x0b000000, 0x0a000000, 0x13000000, 0x12000000, 0x11000000) or w & 0x1f800000 == 0x12800000:
                this.discard(rd)
                vtab.discard(rd)
            this, vtab = frozenset(this), frozenset(vtab)
            pc = nxt
    return out
