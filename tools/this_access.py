"""Research: find `this`-relative field accesses and virtual calls in a driver.

Read-only. Methods are the driver's own vtable entries (`this` arrives in x0). A
linear scan tracks which registers hold `this` (mov/orr copies; callee-saved x19-x28
survive calls; any other write clears a register) and which hold its vtable pointer
(ldr xN, [this]). It reports:
* field   - LDR/STR (unsigned immediate) with a `this` base: (pc, byte offset)
* virtual - LDR from a vtable register: (pc, byte offset into the vtable)
Validated against MC1's reviewed patch set before it is trusted elsewhere.
"""
import struct

RET = 0xd65f03c0


def methods(kc, kext, vtables):
    code = next(s for s in kc.ksegments(kext) if s['name'] == '__TEXT_EXEC')
    found = set()
    for va, slots in vtables:
        for i in range(slots):
            f = struct.unpack('<Q', kc.read(va + 8 * i, 8))[0]
            if code['addr'] <= f < code['addr'] + code['size']:
                found.add(f)
    return sorted(found), code


def scan(kc, start, end, limit=4000):
    this, vtab = {0}, set()
    fields, virtuals = [], []
    pc = start
    for _ in range(limit):
        if pc >= end:
            break
        w = struct.unpack('<I', kc.read(pc, 4))[0]
        rd, rn = w & 31, (w >> 5) & 31
        if w == RET:
            break
        if w & 0xffe0ffe0 == 0xaa0003e0:            # mov xd, xm  (orr xd, xzr, xm)
            rm = (w >> 16) & 31
            (this.add if rm in this else this.discard)(rd)
            (vtab.add if rm in vtab else vtab.discard)(rd)
        elif w & 0x3b000000 == 0x39000000:          # LDR/STR unsigned immediate
            size = 1 << ((w >> 30) & 3)
            off = ((w >> 10) & 4095) * size
            load = bool(w & (1 << 22))
            if rn in vtab and load and size == 8:
                virtuals.append((pc, off))
            elif rn in this:
                if load and off == 0 and size == 8:
                    vtab.add(rd)
                else:
                    fields.append((pc, off, size))
            if load:
                if not (rn in this and off == 0 and size == 8):
                    vtab.discard(rd)
                this.discard(rd)
        elif w & 0xfc000000 == 0x94000000 or w & 0xfffffc1f == 0xd63f0000:   # BL / BLR
            this = {r for r in this if 19 <= r <= 28}
            vtab = {r for r in vtab if 19 <= r <= 28}
        elif w & 0x7c000000 == 0x14000000 and not w & 0x80000000:            # B (tail/jump): stop
            break
        else:
            # Any other instruction writing rd ends what we knew about it (conservative).
            if w & 0x1f000000 in (0x11000000, 0x12000000, 0x0b000000, 0x0a000000, 0x13000000) or \
               w & 0x9f000000 in (0x90000000, 0x10000000) or w & 0x1f800000 == 0x12800000:
                this.discard(rd)
                vtab.discard(rd)
        pc += 4
    return fields, virtuals
