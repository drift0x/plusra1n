"""iOS 17 research: the H8 display-leaf graft (route (c) step d2/d3, REHOST.md "Display D2/D3 (not booted)").

Route (c) keeps iOS 17's AppleMobileDispH9P and grafts the four A9 (H8) block-driver leaf classes into it
(route2/d2-design.md). The leaves (ADBE0H8Driver, AAPDriverH8, DPBDriverV1, DitherDriverH6) are extracted class by class
from the iPad6,11 16.7.16 kernel's AppleH8ADBE0 (the pinned re-host donor, kernel_rehost.DONOR_SHA256) into a new
carrier kext, com.plusra1n.driver.H8DisplayLeaves, built inside AppleANXDPTX's allocation (no kext depends on it and no
stage uses it). This is a partial-class extraction, not the engine's whole-bundle transplant: kernel_transplant.apply is
not called and no engine code changes; only its low-level helpers are used.

What the builder does (every step refuses on any mismatch):
1. Collect, from the pinned donor, the closure of donor functions the leaves need: their own vtable slots, their
   MetaClass alloc/destructors, their static init/term, operator new and constructor, and every donor function those
   reach by a direct branch or an ADRP+ADD code address, except the parent-class constructors and destructors, which
   are BOUND to H9P's own (rule R-ctor: the H9P function stores the same class's vtable and calls the mapped parent
   constructor; R-dtor: the 4-byte `b ~parent` next to it, down to OSObject). The other helpers (non-virtual parent
   methods and the DPB LUT code) are COPIED: each reaches only XNU, its arguments and copied data (d2-design.md §3.3
   proposed binding them by an equivalence proof; copying them makes that proof unnecessary, see REHOST.md).
2. Classify every operand that leaves a copied function: direct branches (internal, bound, or a donor __stubs entry
   resolved to an XNU export by symbol name or to IOMobileGraphicsFamily by the profile's pinned map), ADRP+ADD /
   ADRP+LDR pairs (every ADRP of the closure is one of these two foldable forms, else refuse), ADR / literal loads
   (must stay inside their function). Data objects are bound (parent gMetaClass and vtables by class name to H9P, XNU
   data through new carrier GOT words) or copied with an extent (cstrings to their NUL, the leaves' vtables and
   MetaClass vtables rebuilt for k17, kalloc_type views verbatim, everything else to the next referenced donor
   address or a profile-pinned extent). Pointer words inside copied data are resolved by the same rules.
3. Lay the carrier out in the slot (header kept at the slot start; zero fill first, so a missed reference faults),
   fold every ADRP pair to its final address, turn every external call into a direct BL, give every pointer word a
   _PrelinkLinkKASLROffsets entry (the slot's old entries are removed), and replace AppleANXDPTX's prelink entry with
   the carrier's: libraries = H9P's kpi set + IOMobileGraphicsFamily + AppleMobileDispH9P 140.0 (H9P gains its missing
   OSBundleCompatibleVersion 140.0, which XNU requires of a library); personalities = CarrierLoad (IOResources,
   IOClass IOService, own match category: loads the carrier, H9P and IOMGF at B3 and starts nothing) and
   AppleADBE0-S8000 (H9P's AppleADBE0-8970X dict, IONameMatch adbe0,s8000; held in d2).
4. Patch H9P from pinned old->new word lists: route2/a-profile/graft-plan.json (vt23 nulled: DitherDriverH6 must not
   inherit H9P's t8010 dither register list), the four allocation thunks (size words and bl/b to the carrier), and the
   register fixes S1-S5 of route2/b-regs with the reviewers' corrections (S4: only 0x5cfd958 is NOPed; 0x5cfdbf0 is
   H8's formula and stays; S3c bit 12 is NOPed on the pinned equivalence of 0x5cfdb88..0x5cfdbe0 with H8 0x5d20498..
   0x5d204d0 and the two vector tables), CM13: the type-0 colour LUT precision 14 -> 13 bits like H8 (0x5ceb6dc,
   0x5ceb7c0), and CM78: IOMFBColorManagerDriverH7 slot 78 (vt+0x270, 0x5ceb848) rewritten
   to H8's rule (0x5d18ab8; the phone's 16.1 agrees) so type-1 LUT locations 3,4 are accepted: loc < 3 + 2*type for
   type <= 1, else 0 (5 pinned words, gate G-H4).
B4 fix (route2/b4-panic/diagnosis.md): DPBDriverV1's donor constructors also store vt+0x278, the donor's secondary-base
vtable group, at obj+0x40; the carrier emits only primary slots (the MetaClass vtable follows), so that store is NOPed
through the pinned `graft.carrier_words` and the subobject keeps H9P DPBDriver_Impl's group (the leaf's `secondary`
record, policy inherit_h9p). Gates: G-C6 (check_offset_to_top) on every carrier vtable-derived store, the G-C2 header
check after each primary vtable, and G-D1 in tools/derive_display_graft.py.
A built kernel is not a tested one: B3 (d2) then B4 (d3), RAM-only, one variable per boot.
"""
import base64
import bisect
import copy
import hashlib
import re
import struct

from .core import require

PROFILE = 'display-graft.json'
H8 = 'com.apple.driver.AppleH8ADBE0'
H9P = 'com.apple.driver.AppleMobileDispH9P'
IOMGF = 'com.apple.iokit.IOMobileGraphicsFamily'
SLOT = 'com.apple.driver.AppleANXDPTX'
CARRIER = 'com.plusra1n.driver.H8DisplayLeaves'
PARTS = ('__TEXT', '__TEXT_EXEC', '__DATA', '__DATA_CONST')
NOP, RET, MOV_W0_0 = 0xd503201f, 0xd65f03c0, 0x52800000
KMOD_SIZE = 0xc4


def _signed(v, bits):
    return v - (1 << bits) if v & (1 << (bits - 1)) else v


def btarget(w: int, pc: int):
    """(target, kind) of a direct branch: kind 'bl', 'b' or 'cond' (B.cond, CBZ/CBNZ, TBZ/TBNZ); (None, None) else."""
    if w & 0x7c000000 == 0x14000000:
        return pc + _signed(w & 0x3ffffff, 26) * 4, ('bl' if w >> 31 else 'b')
    if w & 0xff000010 == 0x54000000 or w & 0x7e000000 == 0x34000000:
        return pc + _signed((w >> 5) & 0x7ffff, 19) * 4, 'cond'
    if w & 0x7e000000 == 0x36000000:
        return pc + _signed((w >> 5) & 0x3fff, 14) * 4, 'cond'
    return None, None


def encode_branch(w: int, pc: int, target: int) -> int:
    """Re-encode the B/BL `w` at `pc` to reach `target`."""
    delta = target - pc
    require(delta % 4 == 0 and -(1 << 27) <= delta < (1 << 27), f'Branch {pc:#x} -> {target:#x} out of range.')
    return (w & 0xfc000000) | ((delta >> 2) & 0x3ffffff)


def adr_target(w: int, pc: int) -> int:
    return pc + _signed(((w >> 29) & 3) | (((w >> 5) & 0x7ffff) << 2), 21)


def is_adrp(w):
    return w & 0x9f000000 == 0x90000000


def is_add_imm64(w):
    return w & 0xff800000 == 0x91000000


def is_ret_or_br(w):
    return w == RET or w & 0xfffffc1f == 0xd61f0000


class Donor:
    """The pinned donor kernel's AppleH8ADBE0: sections, KASLR pointer words, symbols, function starts and extents."""

    def __init__(self, d):
        from .kernel_chestnut import relocations
        from .kernel_transplant import fast_symbols, owner_ranges
        self.d = d
        self.sect = {(s['name'], t['name']): t for s in d.ksegments(H8) for t in s['sections']}
        self.segs = {s['name']: s for s in d.ksegments(H8)}
        text = self.sect[('__TEXT_EXEC', '__text')]
        self.stubs = self.sect[('__TEXT_EXEC', '__stubs')]
        self.T0, self.T1 = text['addr'], text['addr'] + text['size']
        self.raw = d.read(self.T0, text['size'])
        base, offs = relocations(d)
        self.relocs = {base + o for o in offs}
        self.names, self.addrs = fast_symbols(d)
        self.ranges = owner_ranges(d)
        starts = {self.T0}
        for pc in range(self.T0, self.T1, 4):
            t, k = btarget(self.w(pc), pc)
            if k == 'bl' and self.T0 <= t < self.T1:
                starts.add(t)
        for a in self.relocs:
            v = self.q(a)
            if self.T0 <= v < self.T1:
                starts.add(v)
        self.init = self._list('__mod_init_func')
        self.term = self._list('__mod_term_func')
        starts |= set(self.init) | set(self.term)
        self.S = sorted(starts)
        self.Sset = starts

    def w(self, pc):
        return struct.unpack_from('<I', self.raw, pc - self.T0)[0]

    def q(self, a):
        return struct.unpack('<Q', self.d.read(a, 8))[0]

    def _list(self, name):
        s = self.sect[('__DATA_CONST', name)]
        return [self.q(s['addr'] + 8 * i) for i in range(s['size'] // 8)]

    def section_of(self, a):
        for (sg, sn), t in self.sect.items():
            if t['addr'] <= a < t['addr'] + t['size']:
                return sg, sn
        return None

    def extent(self, f: int) -> int:
        """End of the function starting at f: straight-line flow until a return / indirect branch / tail branch with no
        pending forward internal branch target, capped at the next known function start."""
        i = bisect.bisect_right(self.S, f)
        nxt = self.S[i] if i < len(self.S) else self.T1
        pc, reach = f, f
        while pc < nxt:
            w = self.w(pc)
            t, k = btarget(w, pc)
            if k == 'cond' and f <= t < nxt:
                reach = max(reach, t)
            if w & 0x9f000000 == 0x10000000 and f <= adr_target(w, pc) < nxt:
                reach = max(reach, adr_target(w, pc))
            tail = k == 'b' and (t in self.Sset or not f <= t < nxt)
            if k == 'b' and not tail:
                reach = max(reach, t)
            if (is_ret_or_br(w) or tail) and pc >= reach:
                return pc + 4
            pc += 4
        return nxt

    def stub_target(self, t: int) -> tuple[int, int]:
        """(GOT word, its target) of the donor __stubs entry at t (adrp x16 ; ldr x16,[x16,#o] ; br x16)."""
        w0, w1, w2 = struct.unpack('<III', self.d.read(t, 12))
        from .kernel_chestnut import adrp_page
        require(w0 & 0x9f00001f == 0x90000010 and w1 & 0xffc003ff == 0xf9400210 and w2 == 0xd61f0200,
                f'Graft: {t:#x} is not a donor stub.')
        got = adrp_page(w0, t) + ((w1 >> 10) & 0xfff) * 8
        return got, self.q(got)

    def owner(self, v):
        from .kernel_transplant import owner
        return owner(self.ranges, v)


def reg_dead_cfg(word, pc: int, reg: int, bounds: tuple[int, int], callee=None, depth: int = 0) -> bool:
    """General register `reg` (x8..x17 only: never an argument register) is dead at pc: on every path inside the
    function `bounds` it is overwritten (kernel_transplant._overwrites) before any instruction that names it in any
    general register field (SIMD&FP data processing names none, except int<->fp conversions); a RET ends a path dead;
    a BL/BLR clobbers x9..x17 and counts as a use of x8 (the indirect-result register). Any other branch out of the
    function, or a BR, counts as a use, except a tail branch to a function `callee(t)` gives bounds for, where the
    same proof is repeated at the callee's entry (depth <= 3)."""
    from .kernel_transplant import _overwrites
    if not (8 <= reg <= 17):
        return False
    f, e = bounds
    seen, todo = set(), [pc]
    while todo:
        p = todo.pop()
        while True:
            if p in seen:
                break
            seen.add(p)
            if not f <= p < e:
                return False
            w = word(p)
            t, k = btarget(w, p)
            if w == RET:
                break
            if k == 'bl' or w & 0xfffffc1f == 0xd63f0000:   # a call clobbers x9..x17 (and x8 for the caller)
                if reg != 8 and not (w & 0xfffffc1f == 0xd63f0000 and (w >> 5) & 31 == reg):
                    break
                if k == 'bl' and _dead_at_entry(word, t, reg, callee, depth):
                    break
                return False                          # x8 may carry an indirect result address into a call
            if _overwrites(w, reg):
                break
            if (w >> 25) & 5 == 4 and (w >> 26) & 1:       # SIMD&FP load/store: only the base (and index) are general
                if (w >> 5) & 31 == reg or (w & 0x3b200c00 == 0x38200800 and (w >> 16) & 31 == reg):
                    return False
                p += 4
                continue
            if (w >> 25) & 7 == 7:                         # SIMD&FP data processing: only int<->fp conversions name
                if w & 0x5f20fc00 == 0x1e200000 and reg in (w & 31, (w >> 5) & 31):   # a general register
                    return False
                p += 4
                continue
            if reg in (w & 31, (w >> 5) & 31, (w >> 10) & 31, (w >> 16) & 31):
                return False
            if w & 0xfffffc1f == 0xd61f0000:
                return False
            if k == 'b':
                if not f <= t < e:                 # a tail call: dead only if dead at the callee's entry
                    if not _dead_at_entry(word, t, reg, callee, depth):
                        return False
                    break
                p = t
                continue
            if k == 'cond':
                todo.append(t)
            p += 4
    return True


_ASSUMED = set()


def _dead_at_entry(word, t, reg, callee, depth) -> bool:
    """reg is dead at the entry of the donor function at t (recursive calls are assumed dead: co-inductive)."""
    if callee is None or depth >= 4 or callee(t) is None:
        return False
    if (t, reg) in _ASSUMED:
        return True
    _ASSUMED.add((t, reg))
    try:
        return reg_dead_cfg(word, t, reg, callee(t), callee, depth + 1)
    finally:
        _ASSUMED.discard((t, reg))


def fold_target(raw_word_at, pc: int, landing=frozenset(), raw=None, start=0, bounds=None, callee=None) -> tuple[int, str, int]:
    """For the ADRP at pc: (address, kind, use word) where kind is 'add' (ADRP xR ; ADD xR, xR, #lo12) or 'ldst' (ADRP
    xR ; LDR/STR [xR, #imm], general or SIMD&FP, with xR's page value never observed again: the load overwrites xR or
    kernel_transplant.register_dead_after proves it dead, and nothing branches to the load/store). Else refuse."""
    from .kernel_chestnut import adrp_page
    from .kernel_transplant import adrp_ldst_fold, ldst_unsigned
    w, nxt = raw_word_at(pc), raw_word_at(pc + 4)
    reg = w & 31
    page = adrp_page(w, pc)
    if is_add_imm64(nxt) and (nxt >> 22) & 1 == 0 and (nxt >> 5) & 31 == reg and nxt & 31 == reg and pc + 4 not in landing:
        return page + ((nxt >> 10) & 0xfff), 'add', nxt
    if raw is not None:
        scale = adrp_ldst_fold(raw, pc - start, landing, start)
        d = ldst_unsigned(nxt)
        if scale is None and d is not None and d[1] == reg and pc + 4 not in landing and not (d[3] == 'store' and d[0] == reg):
            if reg_dead_cfg(raw_word_at, pc + 8, reg, bounds, callee):
                scale = d[2]
        if scale is not None:
            return page + (((nxt >> 10) & 0xfff) << scale), f'ldst{scale}', nxt
    require(False, f'Graft: the ADRP at {pc:#x} is not a foldable ADRP+ADD / ADRP+LDR|STR pair ({nxt:08x}).')


def encode_fold(w: int, nxt: int, kind: str, pc: int, target: int) -> tuple[int, int]:
    from .kernel_chestnut import encode_adrp
    lo = target & 0xfff
    if kind.startswith('ldst'):
        scale = int(kind[4:])
        require(lo % (1 << scale) == 0, f'Graft: {target:#x} is not aligned for its access.')
        use = (nxt & ~(0xfff << 10)) | ((lo >> scale) << 10)
    else:
        use = (nxt & ~(0xfff << 10)) | (lo << 10)
    return encode_adrp(w, pc, target & ~0xfff), use


def _q_signed(v: int) -> int:
    return v - (1 << 64) if v >> 63 else v


def vptr_stores(word, f: int, e: int, origin) -> tuple[list[dict], list[dict]]:
    """Vtable-pointer stores in the code [f, e) (G-D1 on the donor, G-C6 on the output; B4 diagnosis).

    Tracks every value formed by an ADRP xR ; ADD xR,xR,#lo12 pair whose target `origin(v)` accepts, moved on by
    ADD / SUB (immediate, unshifted or lsl 12) on a tracked register (the derived address of a secondary vtable group:
    `add x8,x8,#0x278` after the folded leaf vtable) and copied by MOV (ORR xD,xzr,xM). Returns (stores, adds):
    stores = every 64-bit store of a tracked value, as {'pc', 'value', 'origin' (the ADRP+ADD target), 'base', 'off',
    'adds' (the ADD/SUB pcs)}, for STR (unsigned offset, STUR, pre-index at +imm, post-index at +0) and STP (signed
    offset, pre-index, post-index at +0); a store with base writeback ends a tracked base. adds = every such ADD/SUB as
    {'pc', 'value', 'origin'}. Straight-line scan: B/RET/BR end every tracked value, BL/BLR end x0..x18, a conditional
    branch keeps them (fall-through); any other instruction whose destination field names a tracked register (except a
    store, whose low field is a source) ends that register."""
    from .kernel_chestnut import adrp_page
    tracked, stores, adds = {}, [], []
    pc = f
    while pc < e:
        w = word(pc)
        t, k = btarget(w, pc)
        if is_adrp(w) and pc + 4 < e:
            n = word(pc + 4)
            rd = w & 31
            if is_add_imm64(n) and (n >> 22) & 1 == 0 and (n >> 5) & 31 == rd and n & 31 == rd:
                v = adrp_page(w, pc) + ((n >> 10) & 0xfff)
                if origin(v):
                    tracked[rd] = (v, [], v)
                else:
                    tracked.pop(rd, None)
                pc += 8
                continue
            tracked.pop(rd, None)
        elif w & 0xbf800000 == 0x91000000 and (w >> 5) & 31 in tracked and (w >> 5) & 31 != 31 and w & 31 != 31:
            # add / sub xD, xN, #imm (64-bit, no flags)
            v, path, o = tracked[(w >> 5) & 31]
            imm = ((w >> 10) & 0xfff) << (12 if (w >> 22) & 1 else 0)
            v = v - imm if (w >> 30) & 1 else v + imm
            tracked[w & 31] = (v, path + [pc], o)
            adds.append({'pc': pc, 'value': v, 'origin': o})
        elif w & 0xffe0ffe0 == 0xaa0003e0:                                   # mov xD, xM (orr xD, xzr, xM)
            if (w >> 16) & 31 in tracked:
                tracked[w & 31] = tracked[(w >> 16) & 31]
            else:
                tracked.pop(w & 31, None)
        elif w & 0xffc00000 == 0xf9000000 or w & 0xffe00000 == 0xf8000000 and (w >> 10) & 3 != 2:
            if w & 0xffc00000 == 0xf9000000:                                 # str xT, [xN, #imm]
                off = ((w >> 10) & 0xfff) * 8
            else:                                                            # stur / str pre-index / str post-index
                off = 0 if (w >> 10) & 3 == 1 else _signed((w >> 12) & 0x1ff, 9)
            if w & 31 in tracked:
                v, path, o = tracked[w & 31]
                stores.append({'pc': pc, 'value': v, 'origin': o, 'base': (w >> 5) & 31, 'off': off, 'adds': path})
            if w & 0xffe00000 == 0xf8000000 and (w >> 10) & 1:              # writeback
                tracked.pop((w >> 5) & 31, None)
        elif w & 0xfe400000 == 0xa8000000:                                   # stp / stnp xT, xT2, [xN, #imm] (any mode)
            off = 0 if (w >> 23) & 3 == 1 else _signed((w >> 15) & 0x7f, 7) * 8
            for j, r in enumerate((w & 31, (w >> 10) & 31)):
                if r in tracked:
                    v, path, o = tracked[r]
                    stores.append({'pc': pc, 'value': v, 'origin': o, 'base': (w >> 5) & 31, 'off': off + 8 * j, 'adds': path})
            if (w >> 23) & 3 in (1, 3):                                      # writeback
                tracked.pop((w >> 5) & 31, None)
        elif k in ('b',) or is_ret_or_br(w):
            tracked.clear()
        elif k == 'bl' or w & 0xfffffc1f == 0xd63f0000:
            tracked = {r: x for r, x in tracked.items() if r >= 19}
        elif k == 'cond':
            pass
        elif w & 31 in tracked and not (w & 0x0a000000 == 0x08000000 and not (w >> 22) & 1):
            tracked.pop(w & 31)                       # written (any destination use; stores excepted)
        pc += 4
    return stores, adds


class Graft:
    """The analysis of the donor closure (step 1-2). `spec` is display-graft.json."""

    def __init__(self, dn: Donor, k17, spec: dict):
        from .kernel_transplant import fast_symbols
        self.dn, self.k, self.spec = dn, k17, spec
        self.kn, self.ka = fast_symbols(k17)
        g = spec['graft']
        h = lambda x: int(x, 16)
        self.leaves = g['leaves']
        self.bound_code = {h(a): (h(r['target']), r['rule']) for a, r in g['bind_code'].items()}
        self.bound_data = {h(a): (h(r['target']), r['rule']) for a, r in g['bind_data'].items()}
        self.parent_vtables = {h(r['donor']): (h(r['h9p']), r['bytes'], c) for c, r in g['parent_vtables'].items()}
        self.iomgf = {h(a): h(b['k17']) for a, b in g['iomgf'].items()}
        self.extents = {h(a): r['size'] for a, r in g['extents'].items()}
        # pinned old -> new donor words rewritten in the carrier copy (B4 fix: DPBDriverV1's secondary-vptr store)
        self.carrier_words = {h(r['donor']): (h(r['old']), h(r['new']), r['why']) for r in g.get('carrier_words', [])}
        self.boundaries = self._boundaries()
        self.fns = {}            # donor start -> end
        self.objects = {}        # donor addr -> (kind, size, info)
        self.calls = {}          # donor pc -> ('xnu'|'iomgf'|'bound'|'code', target info)
        self.unresolved = []
        self.run()

    # ----- donor-side naming
    def xnu(self, v: int) -> int:
        """The k17 address of the XNU export the donor address v names (unique by name)."""
        names = [n for n in self.dn.addrs.get(v, []) if n in self.kn]
        vals = {self.kn[n] for n in names}
        require(len(vals) == 1, f'Graft: donor {v:#x} ({self.dn.addrs.get(v)}) has no unique k17 export.')
        require(self.dn.owner(v)[0] == 'XNU', f'Graft: {v:#x} is not XNU.')
        return vals.pop()

    def _boundaries(self):
        """Every donor address the kext names: fold targets of all its ADRPs, every pointer-word target inside it, the
        start of every vtable object (address point - 0x10) and every section start."""
        from .kernel_transplant import ldst_unsigned
        dn = self.dn
        out = set()
        for pc in range(dn.T0, dn.T1 - 4, 4):
            w = dn.w(pc)
            if is_adrp(w):
                n = dn.w(pc + 4)
                from .kernel_chestnut import adrp_page
                page = adrp_page(w, pc)
                d = ldst_unsigned(n)
                if is_add_imm64(n) and (n >> 5) & 31 == w & 31:
                    out.add(page + ((n >> 10) & 0xfff))
                elif d is not None and d[1] == w & 31:
                    out.add(page + (((n >> 10) & 0xfff) << d[2]))
        for a in dn.relocs:
            if dn.section_of(a):
                out.add(dn.q(a))
        for c in self.spec['graft']['donor_vtables']:
            out.add(int(c, 16) - 0x10)
        for t in dn.sect.values():
            out.add(t['addr'])
            out.add(t['addr'] + t['size'])
        return sorted(out)

    def object_extent(self, a: int, sect) -> int:
        if a in self.extents:
            return self.extents[a]
        if sect == ('__TEXT', '__cstring'):
            blob = self.dn.d.read(a, 0x400)
            return blob.index(b'\0') + 1
        i = bisect.bisect_right(self.boundaries, a)
        return self.boundaries[i] - a

    # ----- closure
    def run(self):
        dn = self.dn
        work = []
        for c, L in self.leaves.items():
            vt, n, pvt = int(L['vtable'], 16), L['slots'], int(L['donor_parent_vtable'], 16)
            for i in range(n):
                v = dn.q(vt + 8 * i)
                if i >= L['parent_slots'] or v != dn.q(pvt + 8 * i):
                    require(dn.T0 <= v < dn.T1, f'Graft: {c} own slot {i} is not donor code.')
                    work.append(('code', v))
            mvt = int(L['meta_vtable'], 16)
            for i in range(14):
                v = dn.q(mvt + 8 * i)
                if dn.T0 <= v < dn.T1:
                    work.append(('code', v))
            for key in ('init', 'term', 'op_new', 'ctor'):
                work.append(('code', int(L[key], 16)))
        while work:
            kind, v = work.pop()
            if kind == 'code':
                self._code(v, work)
            else:
                self._data(v, work)
        self._merge()

    def _merge(self):
        """Copied objects of one section that overlap become one region (a reference into the middle of a copied
        table keeps its offset)."""
        rows = sorted((a, r) for a, r in self.objects.items() if r[0] == 'copy')
        merged = []
        for a, (kind, size, sect) in rows:
            if merged and merged[-1][2] == sect and a < merged[-1][0] + merged[-1][1]:
                b, bs, _ = merged[-1]
                merged[-1] = (b, max(bs, a + size - b), sect)
            else:
                merged.append((a, size, sect))
        for a, _ in rows:
            del self.objects[a]
        for a, size, sect in merged:
            self.objects[a] = ('copy', size, sect)

    def _fn_containing(self, t):
        for f, e in self.fns.items():
            if f <= t < e:
                return f
        return None

    def _code(self, t, work):
        dn = self.dn
        if t in self.bound_code:
            return
        if self._fn_containing(t) is not None:
            return
        f = t if t in dn.Sset else None
        if f is None:
            i = bisect.bisect_right(dn.S, t) - 1
            s = dn.S[i]
            f = s if dn.extent(s) > t else t
        if f in self.bound_code:
            require(False, f'Graft: {t:#x} lands inside the bound function {f:#x}.')
        e = dn.extent(f) if f in dn.Sset else self._extent_from(f)
        self.fns[f] = e
        for pc in range(f, e, 4):
            w = dn.w(pc)
            tg, k = btarget(w, pc)
            if tg is not None:
                if f <= tg < e:
                    continue
                require(k in ('bl', 'b'), f'Graft: conditional branch {pc:#x} leaves its function.')
                if dn.stubs['addr'] <= tg < dn.stubs['addr'] + dn.stubs['size']:
                    got, v = dn.stub_target(tg)
                    if v in self.iomgf:
                        self.calls[pc] = ('iomgf', v, self.iomgf[v])
                    else:
                        self.calls[pc] = ('xnu', v, self.xnu(v))
                elif tg in self.bound_code:
                    self.calls[pc] = ('bound', tg, self.bound_code[tg][0])
                elif dn.T0 <= tg < dn.T1:
                    self.calls[pc] = ('code', tg, None)
                    work.append(('code', tg))
                else:
                    require(False, f'Graft: {pc:#x} branches outside the donor kext ({tg:#x}).')
            elif is_adrp(w):
                a, kind, _ = fold_target(dn.w, pc, self._landing(f, e), dn.raw, dn.T0, (f, e), self._callee)
                require(pc + 4 < e, f'Graft: ADRP pair split at {pc:#x}.')
                if dn.T0 <= a < dn.T1:
                    work.append(('code', a))
                else:
                    work.append(('data', a))
            elif w & 0x9f000000 == 0x10000000:
                require(f <= adr_target(w, pc) < e, f'Graft: ADR {pc:#x} leaves its function.')
            elif w & 0x3b000000 == 0x18000000:
                require(False, f'Graft: literal load at {pc:#x}.')

    def _callee(self, t):
        dn = self.dn
        if not dn.T0 <= t < dn.T1 or t not in dn.Sset or t in self.bound_code:
            return None
        return t, dn.extent(t)

    def _landing(self, f, e):
        from .kernel_transplant import branch_targets
        return branch_targets(self.dn.d.read(f, e - f), f)

    def _extent_from(self, f):
        """Extent of a function that starts at a tail-branch target that is not a known start."""
        dn = self.dn
        saved = dn.Sset
        dn.Sset = saved | {f}
        dn.S = sorted(dn.Sset)
        try:
            return dn.extent(f)
        finally:
            dn.Sset = saved
            dn.S = sorted(saved)

    def leaf_of_vtable(self, a):
        for c, L in self.leaves.items():
            for key, n in (('vtable', L['slots']), ('meta_vtable', 14)):
                vt = int(L[key], 16)
                if vt - 0x10 <= a < vt + 8 * n:
                    return c, key
        return None

    def _data(self, a, work):
        dn = self.dn
        if a in self.objects:
            return
        for o, (kind, size, info) in list(self.objects.items()):
            if o <= a < o + size and kind in ('vtable', 'meta_vtable', 'view'):
                return
        if a in self.bound_data:
            self.objects[a] = ('bound', 0, self.bound_data[a])
            return
        for pv, (h9p, size, c) in self.parent_vtables.items():
            if pv <= a < pv + size:
                self.objects[a] = ('bound', 0, (h9p + a - pv, f'parent vtable {c} by class name'))
                return
        sect = dn.section_of(a)
        require(sect is not None, f'Graft: data {a:#x} is outside the donor kext.')
        leaf = self.leaf_of_vtable(a)
        if sect == ('__DATA_CONST', '__got'):
            v = dn.q(a)
            target = self.iomgf.get(v) or self.xnu(v)
            self.objects[a] = ('got', 8, target)
            return
        for c, L in self.leaves.items():
            if a == int(L['meta'], 16):
                self.objects[a] = ('meta', 0x28, c)
                return
        require(sect != ('__DATA', '__common'), f'Graft: {a:#x} in __common is neither a leaf gMetaClass nor bound.')
        if leaf:
            c, key = leaf
            L = self.leaves[c]
            vt = int(L[key], 16)
            require(a in (vt, vt - 0x10), f'Graft: {a:#x} points inside the {c} {key}.')
            n = L['slots'] if key == 'vtable' else 14
            self.objects[vt - 0x10] = (key, 0x10 + 8 * n, c)
            return
        size = self.object_extent(a, sect)
        require(0 < size <= 0x1000, f'Graft: data {a:#x} has extent {size:#x}.')
        kind = 'view' if sect == ('__DATA_CONST', '__kalloc_type') else 'copy'
        if kind == 'view':
            require(size >= 0x40 and (a - dn.sect[sect]['addr']) % 0x40 == 0, f'Graft: view {a:#x} is not a 0x40 view.')
            size = 0x40
        self.objects[a] = (kind, size, sect)
        for p in range(a, a + size, 8):
            if p in dn.relocs:
                v = dn.q(p)
                if dn.T0 <= v < dn.T1:
                    work.append(('code', v))
                elif dn.section_of(v):
                    work.append(('data', v))
                else:
                    self.xnu(v)

    # ----- results
    def code_bytes(self):
        return sum(e - f for f, e in self.fns.items())

    def function_list(self):
        return [[f'{f:#x}', e - f, hashlib.sha256(self.dn.d.read(f, e - f)).hexdigest()] for f, e in sorted(self.fns.items())]

    def object_list(self):
        out = []
        for a, (kind, size, info) in sorted(self.objects.items()):
            row = {'addr': f'{a:#x}', 'kind': kind, 'size': size}
            if kind == 'bound':
                row['target'], row['rule'] = f'{info[0]:#x}', info[1]
            elif kind == 'got':
                row['target'] = f'{info:#x}'
            elif kind in ('meta', 'vtable', 'meta_vtable'):
                row['class'] = info
            else:
                row['section'] = '.'.join(info)
                row['sha256'] = hashlib.sha256(self.dn.d.read(a, size)).hexdigest()
            out.append(row)
        return out


# ---------------------------------------------------------------------------------------------------------------------
# Step 3: lay the carrier out in the slot and relink it.

S5_CAVE_WORDS = (  # route2/d2-design.md §4.2 S5 (H8 0x53ab820..848 descriptors for gamma type 1, idx 2..4)
    0x71000e9f,    # cmp  w20, #3
    0x52860008,    # mov  w8, #0x3000
    0x52841489,    # mov  w9, #0x20a4
    0x54000000,    # b.eq 1f            (offset filled in: +7 words)
    0x7100129f,    # cmp  w20, #4
    0x52870008,    # mov  w8, #0x3800
    0x52841509,    # mov  w9, #0x20a8
    0x54000000,    # b.eq 1f            (+3 words)
    0x52850008,    # mov  w8, #0x2800
    0x52841409,    # mov  w9, #0x20a0
    0xb9001a68,    # 1: str w8, [x19, #0x18]
    0xb9005269,    # str  w9, [x19, #0x50]
    0x14000000,    # b    0x5ceb9a8     (filled in)
)


def s5_cave(at: int, back: int) -> bytes:
    words = list(S5_CAVE_WORDS)
    words[3] = 0x54000000 | (7 << 5)         # b.eq +7 words (cond EQ = 0)
    words[7] = 0x54000000 | (3 << 5)
    words[12] = encode_branch(0x14000000, at + 48, back)
    return struct.pack('<13I', *words)


FLAG_ORR = 0x32018063            # orr w3, w3, #0x80008000
ADP_FIFO_WRITE = 0xfffffff005cfdd70


def flag_cave(at: int) -> bytes:
    """FLAG: H8 sets bits 31/15 on every per-swap ADP 0x1030 and layer-rect write; H9P's call sites jump here first."""
    return struct.pack('<2I', FLAG_ORR, encode_branch(0x14000000, at + 4, ADP_FIFO_WRITE))


class Layout:
    """Carrier placement: donor address -> carrier address for every copied function and object, plus the carrier's
    own GOT words, init/term lists, kmod_info and stubs."""

    def __init__(self, k, graft: Graft):
        self.k, self.g = k, graft
        self.slot = {s['name']: s for s in k.ksegments(SLOT)}
        self.cur = {}
        self.fn = {}
        self.obj = {}
        self.got = {}
        self.sections = {}
        dn, objs = graft.dn, graft.objects
        head = self.slot['__TEXT']['addr']
        self.head = head
        self.header_len = 32 + struct.unpack('<I', k.read(head + 20, 4))[0]
        # __TEXT: header, cstrings, then __TEXT.__const
        p = head + self.header_len
        p = self._place(p, [a for a in sorted(objs) if objs[a][0] == 'copy' and objs[a][2] == ('__TEXT', '__cstring')],
                        1, '__TEXT', '__cstring')
        self.sections[('__TEXT', '__os_log')] = (p, 0)
        p = self._place((p + 15) & ~15, [a for a in sorted(objs) if objs[a][0] == 'copy' and objs[a][2] == ('__TEXT', '__const')],
                        16, '__TEXT', '__const')
        self.end_text = p
        # __TEXT_EXEC: functions in donor order, then the kmod start/stop and the S5 cave
        p = self.slot['__TEXT_EXEC']['addr']
        start = p
        for f in sorted(graft.fns):
            self.fn[f] = p
            p += graft.fns[f] - f
        self.kmod_start = p
        self.kmod_stop = p + 8
        self.s5 = p + 16
        p += 16 + 4 * len(S5_CAVE_WORDS)
        self.flag = p
        p += 8
        self.sections[('__TEXT_EXEC', '__text')] = (start, p - start)
        self.sections[('__TEXT_EXEC', '__stubs')] = (p, 0)
        self.end_exec = p
        # __DATA: kmod_info, copied __data objects; __common: the leaf gMetaClass objects
        p = self.slot['__DATA']['addr']
        start = p
        self.kmod = p
        p = (p + KMOD_SIZE + 7) & ~7
        for a in sorted(objs):
            if objs[a][0] == 'copy' and objs[a][2] == ('__DATA', '__data'):
                self.obj[a] = p
                p = (p + objs[a][1] + 7) & ~7
        self.sections[('__DATA', '__data')] = (start, p - start)
        start = p
        for a in sorted(objs):
            if objs[a][0] == 'meta':
                self.obj[a] = p
                p += 0x28
        self.sections[('__DATA', '__common')] = (start, p - start)
        self.end_data = p
        # __DATA_CONST: GOT, init, term, const (vtables, MetaClass vtables, other copies), kalloc_type views
        p = self.slot['__DATA_CONST']['addr']
        start = p
        for a in sorted(objs):
            if objs[a][0] == 'got':
                self.got[a] = p
                p += 8
        self.sections[('__DATA_CONST', '__got')] = (start, p - start)
        self.init_at = p
        p += 8 * len(graft.leaves)
        self.sections[('__DATA_CONST', '__mod_init_func')] = (self.init_at, p - self.init_at)
        self.term_at = p
        p += 8 * len(graft.leaves)
        self.sections[('__DATA_CONST', '__mod_term_func')] = (self.term_at, p - self.term_at)
        start = p
        for a in sorted(objs):
            kind, size, info = objs[a]
            if kind in ('vtable', 'meta_vtable') or (kind == 'copy' and info == ('__DATA_CONST', '__const')):
                p = (p + 15) & ~15
                self.obj[a] = p
                p += size
        self.sections[('__DATA_CONST', '__const')] = (start, p - start)
        p = (p + 15) & ~15
        start = p
        for a in sorted(objs):
            if objs[a][0] == 'view':
                self.obj[a] = p
                p += 0x40
        self.sections[('__DATA_CONST', '__kalloc_type')] = (start, p - start)
        self.sections[('__DATA_CONST', '__kalloc_var')] = (p, 0)
        self.end_const = p
        self.fit = {}
        for name, end in (('__TEXT', self.end_text), ('__TEXT_EXEC', self.end_exec), ('__DATA', self.end_data),
                          ('__DATA_CONST', self.end_const)):
            s = self.slot[name]
            self.fit[name] = {'used': end - s['addr'], 'capacity': s['size']}
            require(end <= s['addr'] + s['size'], f'Graft G-FIT: the carrier {name} needs {end - s["addr"]:#x} bytes, '
                                                  f'the slot has {s["size"]:#x}.')
        unplaced = [hex(a) for a, r in objs.items() if r[0] not in ('bound', 'got') and a not in self.obj]
        require(not unplaced, f'Graft: objects not placed: {unplaced}')

    def _place(self, p, addrs, align, seg, sect):
        start = p
        for a in addrs:
            p = (p + align - 1) & ~(align - 1)
            self.obj[a] = p
            p += self.g.objects[a][1]
        self.sections[(seg, sect)] = (start, p - start)
        return p

    def new(self, va: int) -> int:
        """Carrier (or bound H9P/XNU) address of donor address va; refuses for anything unmapped."""
        g = self.g
        for f, e in g.fns.items():
            if f <= va < e:
                return self.fn[f] + va - f
        if va in g.bound_code:
            return g.bound_code[va][0]
        if va in self.got:
            return self.got[va]
        for o, (kind, size, info) in g.objects.items():
            if kind == 'bound' and o == va:
                return info[0]
            if kind not in ('bound', 'got') and o <= va < o + size:
                return self.obj[o] + va - o
        for pv, (h9p, size, c) in g.parent_vtables.items():
            if pv <= va < pv + size:
                return h9p + va - pv
        require(False, f'Graft: donor address {va:#x} has no carrier mapping.')


def build_carrier(kernel: bytes, k, graft: Graft, spec: dict) -> dict:
    """Write the carrier into a copy of `kernel` (slot zeroed first). Returns {'data', 'relocs' (new pointer-word VAs),
    'layout', 'record'}."""
    dn, d = graft.dn, graft.dn.d
    L = Layout(k, graft)
    out = bytearray(kernel)
    slot = L.slot

    def inside(a, n=1):
        return any(s['addr'] <= a and a + n <= s['addr'] + s['size'] for s in slot.values() if s['name'] in PARTS)

    def write(a, blob):
        require(inside(a, len(blob)), f'Graft: write outside the slot at {a:#x}.')
        o = k.offset(a)
        out[o:o + len(blob)] = blob

    relocs = []

    def ptr(a, v):
        write(a, struct.pack('<Q', v))
        if v:
            relocs.append(a)

    for name in PARTS:                                             # zero fill: a missed reference faults
        write(slot[name]['addr'], bytes(slot[name]['size']))
    write(L.head, k.read(L.head, L.header_len))                    # the slot's own header, rewritten below
    # code
    record = {'calls': {'xnu': 0, 'iomgf': 0, 'bound': 0, 'code': 0}, 'folds': {}, 'carrier_words': 0}
    for pc in graft.carrier_words:
        require(any(f <= pc < e for f, e in graft.fns.items()), f'Graft: carrier word {pc:#x} is not in a copied function.')
    for f, e in sorted(graft.fns.items()):
        np0 = L.fn[f]
        body = bytearray(d.read(f, e - f))
        for pc in range(f, e, 4):
            i = pc - f
            w = struct.unpack_from('<I', body, i)[0]
            npc = np0 + i
            t, kind = btarget(w, pc)
            if t is not None and not f <= t < e:
                how = graft.calls[pc]
                target = how[2] if how[0] in ('xnu', 'iomgf', 'bound') else L.new(t)
                struct.pack_into('<I', body, i, encode_branch(w, npc, target))
                record['calls'][how[0]] += 1
            elif is_adrp(w):
                a, fk, nxt = fold_target(dn.w, pc, graft._landing(f, e), dn.raw, dn.T0, (f, e), graft._callee)
                new = L.new(a)
                struct.pack_into('<II', body, i, *encode_fold(w, nxt, fk, npc, new))
                record['folds'][fk] = record['folds'].get(fk, 0) + 1
        for pc in range(f, e, 4):                                  # pinned carrier words, after the branch/fold rewrite
            if pc in graft.carrier_words:
                old, new, _ = graft.carrier_words[pc]
                i = pc - f
                w = struct.unpack_from('<I', body, i)[0]
                require(w == old and dn.w(pc) == old, f'Graft: carrier word {pc:#x} is {w:#010x}, not {old:#010x}.')
                struct.pack_into('<I', body, i, new)
                record['carrier_words'] += 1
        write(np0, bytes(body))
    write(L.kmod_start, struct.pack('<4I', MOV_W0_0, RET, MOV_W0_0, RET))
    back = int(spec['h9p']['s5']['back'], 16)
    write(L.s5, s5_cave(L.s5, back))
    if spec['h9p'].get('flags'):
        write(L.flag, flag_cave(L.flag))
    # data objects
    for a, (kind, size, info) in sorted(graft.objects.items()):
        if kind in ('copy', 'view'):
            write(L.obj[a], d.read(a, size))
            for p in range(a, a + size, 8):
                if p in dn.relocs:
                    v = dn.q(p)
                    nv = graft.xnu(v) if dn.owner(v)[0] == 'XNU' and not dn.section_of(v) else L.new(v)
                    ptr(L.obj[a] + p - a, nv)
        elif kind == 'got':
            ptr(L.got[a], info)
        elif kind in ('vtable', 'meta_vtable'):
            c = info
            lf = graft.leaves[c]
            vt = int(lf[kind if kind == 'vtable' else 'meta_vtable'], 16)
            n = lf['slots'] if kind == 'vtable' else 14
            base = L.obj[a] + 0x10
            write(L.obj[a], bytes(0x10))
            for i in range(n):
                v = dn.q(vt + 8 * i)
                if kind == 'vtable':
                    own = i >= lf['parent_slots'] or v != dn.q(int(lf['donor_parent_vtable'], 16) + 8 * i)
                    nv = L.new(v) if own else struct.unpack('<Q', k.read(int(lf['h9p_parent_vtable'], 16) + 8 * i, 8))[0]
                else:
                    nv = L.new(v) if dn.T0 <= v < dn.T1 else graft.xnu(v)
                ptr(base + 8 * i, nv)
    for i, c in enumerate(sorted(graft.leaves, key=lambda c: dn.init.index(int(graft.leaves[c]['init'], 16)))):
        ptr(L.init_at + 8 * i, L.new(int(graft.leaves[c]['init'], 16)))
        ptr(L.term_at + 8 * i, L.new(int(graft.leaves[c]['term'], 16)))
    # kmod_info: AppleANXDPTX's own, renamed, start/stop -> the carrier's mov w0,#0 ; ret
    kmod = bytearray(k.read(k.kexts[SLOT]['_PrelinkKmodInfo'], KMOD_SIZE))
    kmod[0x10:0x50] = CARRIER.encode().ljust(64, b'\0')
    kmod[0x50:0x90] = b'1.0.0'.ljust(64, b'\0')
    write(L.kmod, bytes(kmod))
    ptr(L.kmod + 0xb4, L.kmod_start)
    ptr(L.kmod + 0xbc, L.kmod_stop)
    _rewrite_header(k, out, L)
    return {'data': out, 'relocs': relocs, 'layout': L, 'record': record}


def _rewrite_header(k, out: bytearray, L: Layout):
    from .kernel_chestnut import commands
    head = L.head
    for cmd, q, size in commands(k, head):
        if cmd == 25:
            seg = k.data[q + 8:q + 24].split(b'\0')[0].decode()
            for j in range(struct.unpack_from('<I', k.data, q + 64)[0]):
                z = q + 72 + j * 80
                sect = k.data[z:z + 16].split(b'\0')[0].decode()
                if (seg, sect) not in L.sections:
                    continue
                addr, size_ = L.sections[(seg, sect)]
                struct.pack_into('<QQ', out, z + 32, addr, size_)
                if struct.unpack_from('<I', k.data, z + 48)[0]:
                    struct.pack_into('<I', out, z + 48, (addr - head) & 0xffffffff)
    # LC_UUID: sha256 of the carrier's four segments with the UUID field zeroed
    uq = next(q for cmd, q, size in commands(k, head) if cmd == 27)
    out[uq + 8:uq + 24] = bytes(16)
    h = hashlib.sha256()
    for name in PARTS:
        s = L.slot[name]
        o = k.offset(s['addr'])
        h.update(bytes(out[o:o + s['size']]))
    out[uq + 8:uq + 24] = h.digest()[:16]


# ---------------------------------------------------------------------------------------------------------------------
# Step 4: H9P words, prelink XML, KASLR offsets; then the gates on the result.

def _word(k, va, size=4):
    return struct.unpack('<I' if size == 4 else '<Q', k.read(va, size))[0]


def thunk_words(spec: dict, L: Layout, graft: Graft) -> dict[int, tuple[int, int]]:
    """{va: (old, new)} for the four H9P allocation thunks: word 2 = mov w0,#size, word 3 = bl carrier operator new,
    word 5 = b carrier constructor (route2/a-profile/graft-plan.json 'thunk' rows)."""
    out = {}
    for row in spec['h9p']['thunks']:
        va, words = int(row['va'], 16), [int(w, 16) for w in row['words']]
        c = row['class']
        lf = graft.leaves[c]
        size = lf['size']
        new = list(words)
        new[2] = 0x52800000 | (size << 5)
        new[3] = encode_branch(0x94000000, va + 12, L.new(int(lf['op_new'], 16)))
        new[5] = encode_branch(0x14000000, va + 20, L.new(int(lf['ctor'], 16)))
        for i, (a, b) in enumerate(zip(words, new)):
            out[va + 4 * i] = (a, b)
    return out


def h9p_patches(spec: dict, L: Layout, graft: Graft) -> list[dict]:
    """Every H9P change as {va, size, old, new, why}: graft-plan words, thunks, S1-S5, CM78. All old values are pinned."""
    rows = []
    for p in spec['h9p']['plan']:
        va = int(p['va'], 16)
        if p['kind'] == 'code32':
            rows.append({'va': va, 'size': 4, 'old': int(p['old'], 16), 'new': int(p['new'], 16), 'why': p['why']})
        elif p['kind'] == 'ptr64':
            rows.append({'va': va, 'size': 8, 'old': int(p['old'], 16), 'new': int(p['new'], 16), 'why': p['why']})
        elif p['kind'] == 'data':
            for i, (a, b) in enumerate(zip(p['old'], p['new'])):
                rows.append({'va': va + 4 * i, 'size': 4, 'old': a & 0xffffffff, 'new': b & 0xffffffff, 'why': p['why']})
    for va, (a, b) in thunk_words(spec, L, graft).items():
        rows.append({'va': va, 'size': 4, 'old': a, 'new': b, 'why': 'allocation thunk -> carrier'})
    for p in spec['h9p']['fixes'] + spec['h9p']['cm78'] + spec['h9p'].get('cm13', []):
        rows.append({'va': int(p['va'], 16), 'size': 4, 'old': int(p['old'], 16), 'new': int(p['new'], 16), 'why': p['why']})
    for f in spec['h9p'].get('flags', []):
        va = int(f['va'], 16)
        op = 0x94000000 if f['kind'] == 'bl' else 0x14000000
        rows.append({'va': va, 'size': 4, 'old': int(f['old'], 16), 'new': encode_branch(op, va, L.flag),
                     'why': f"FLAG: {f['why']}"})
    s5 = spec['h9p']['s5']
    va = int(s5['va'], 16)
    rows.append({'va': va, 'size': 4, 'old': int(s5['old'], 16), 'new': encode_branch(0x14000000, va, L.s5),
                 'why': 'S5: type-1 idx 2..4 LUT descriptors from the carrier cave (H8 0x3000/0x20a4, 0x3800/0x20a8)'})
    vas = [r['va'] for r in rows]
    require(len(vas) == len(set(vas)), 'Graft: two H9P patches name the same word.')
    return rows


def carrier_entry(k, L: Layout) -> dict:
    h9p = k.kexts[H9P]
    libs = {n: v for n, v in h9p['OSBundleLibraries'].items() if n.startswith('com.apple.kpi.')}
    libs[IOMGF] = h9p['OSBundleLibraries'][IOMGF]
    libs[H9P] = h9p['CFBundleVersion']
    adbe = copy.deepcopy(h9p['IOKitPersonalities']['AppleADBE0-8970X'])
    adbe['IONameMatch'] = 'adbe0,s8000'
    old = k.kexts[SLOT]
    return {
        'CFBundleIdentifier': CARRIER, 'CFBundleName': 'H8DisplayLeaves', 'CFBundleExecutable': 'H8DisplayLeaves',
        'CFBundleVersion': '1.0.0', 'OSBundleCompatibleVersion': '1.0.0', 'CFBundlePackageType': 'KEXT',
        'CFBundleInfoDictionaryVersion': '6.0', 'CFBundleShortVersionString': '1.0.0',
        'OSBundleLibraries': libs,
        'IOKitPersonalities': {
            'CarrierLoad': {'IOClass': 'IOService', 'IOProviderClass': 'IOResources',
                            'IOMatchCategory': 'plusra1n,h8-display-leaves'},
            'AppleADBE0-S8000': adbe},
        '_PrelinkBundlePath': '/System/Library/Extensions/H8DisplayLeaves.kext',
        '_PrelinkExecutableRelativePath': 'H8DisplayLeaves',
        '_PrelinkExecutableLoadAddr': L.head, '_PrelinkExecutableSourceAddr': L.head,
        '_PrelinkExecutableSize': old['_PrelinkExecutableSize'], '_PrelinkKmodInfo': L.kmod,
        'UIDeviceFamily': old.get('UIDeviceFamily', [1]),
    }


def _xml(k, out, carrier: dict, relocs: list[int]) -> tuple[bytes, dict]:
    """Prelink XML: AppleANXDPTX's entry -> the carrier, H9P + OSBundleCompatibleVersion, KASLR offsets: the slot's old
    entries removed and the carrier's pointer words added. `parsed == expected` must hold with only those changes."""
    from .kc import plist
    from .kernel_chestnut import relocations
    from .kernel_transplant import xml_replace_entry
    base, offs = relocations(k)
    slot = [s for s in k.ksegments(SLOT) if s['name'] in PARTS]
    inside = lambda a: any(s['addr'] <= a < s['addr'] + s['size'] for s in slot)
    kept = [o for o in offs if not inside(base + o)]
    removed = len(offs) - len(kept)
    new = sorted(a - base for a in relocs)
    require(all(inside(base + o) for o in new), 'Graft G-REL: a carrier pointer word is outside the slot.')
    packed_list = kept + new
    require(len(packed_list) == len(set(packed_list)), 'Graft G-REL: duplicate KASLR entries.')
    packed = struct.pack('<I', len(packed_list)) + struct.pack(f'<{len(packed_list)}I', *packed_list)
    xml, inlined = xml_replace_entry(k, SLOT, carrier)
    h9p = copy.deepcopy(k.kexts[H9P])
    require('OSBundleCompatibleVersion' not in h9p, 'Graft: H9P already has OSBundleCompatibleVersion.')
    h9p['OSBundleCompatibleVersion'] = h9p['CFBundleVersion']
    xml, more = xml_replace_entry(k, H9P, h9p, xml)
    xml, count = re.subn(rb'(<key>_PrelinkLinkKASLROffsets</key><data>)[A-Za-z0-9+/=\s]*(</data>)',
                         lambda m: m[1] + base64.b64encode(packed) + m[2], xml)
    require(count == 1, 'Graft: no KASLR offset array.')
    original, parsed = plist(k.xml), plist(xml)
    expected = copy.deepcopy(original)
    expected['_PrelinkInfoDictionary'] = [carrier if e['CFBundleIdentifier'] == SLOT else h9p if e['CFBundleIdentifier'] == H9P
                                          else e for e in expected['_PrelinkInfoDictionary']]
    expected['_PrelinkLinkKASLROffsets'] = packed
    require(parsed == expected, 'Graft G-X1: unrelated prelink metadata changed.')
    info = next(s for s in k.segments if s['name'] == '__PRELINK_INFO')
    require(len(xml) <= info['size'], 'Graft G-X1: prelink XML exceeds its allocation.')
    at = k.offset(info['addr'])
    out[at:at + info['size']] = xml.ljust(info['size'], b'\0')
    return xml, {'kaslr_removed': removed, 'kaslr_added': len(new), 'kaslr_total': len(packed_list),
                 'xml_bytes': len(xml), 'xml_capacity': info['size'], 'inlined': inlined + more}


def input_gates(k, d, spec: dict) -> dict:
    """G-IN1..4 on the graft input (the d1 stage output) and the donor."""
    from .kernel_pcie_17 import kext_digest
    g = spec['checks']
    for bundle, digest in g['input_kext_sha256'].items():
        require(bundle in k.kexts, f'Graft G-IN2: {bundle} is not in the kernel.')
        require(kext_digest(k, bundle) == digest, f'Graft G-IN2: {bundle} is not the code {PROFILE} was derived against.')
    require(CARRIER not in k.kexts, 'Graft G-IN2: the carrier is already in the kernel.')
    seg = next(s for s in d.ksegments(H8) if s['name'] == '__TEXT_EXEC')
    require(hashlib.sha256(d.read(seg['addr'], seg['size'])).hexdigest() == g['donor_h8_text_exec_sha256'],
            'Graft G-IN1: the donor AppleH8ADBE0 code is not the pinned one.')
    users = sorted(n for n, e in k.kexts.items() if SLOT in (e.get('OSBundleLibraries') or {}))
    require(not users, f'Graft G-IN4: {users} list {SLOT} as a library.')
    from .kernel_chestnut import relocations
    base, offs = relocations(k)
    slot = [s for s in k.ksegments(SLOT) if s['name'] in PARTS]
    inside = lambda a: any(s['addr'] <= a < s['addr'] + s['size'] for s in slot)
    into = [hex(base + o) for o in offs if not inside(base + o) and inside(struct.unpack('<Q', k.read(base + o, 8))[0])]
    require(not into, f'Graft G-IN4: pointers outside the slot point into it: {into[:4]}')
    words = 0
    for row in spec['h9p']['keep']:
        va = int(row['va'], 16)
        require(_word(k, va) == int(row['old'], 16), f'Graft G-IN3: keep word {va:#x} is not {row["old"]}.')
        words += 1
    for row in spec['h9p']['donor_keep']:
        va = int(row['va'], 16)
        require(_word(d, va) == int(row['old'], 16), f'Graft G-IN3: donor word {va:#x} is not {row["old"]}.')
        words += 1
    cw = 0
    for row in spec['graft'].get('carrier_words', []):
        va = int(row['donor'], 16)
        require(_word(d, va) == int(row['old'], 16), f'Graft G-IN3: donor carrier word {va:#x} is not {row["old"]}.')
        cw += 1
    return {'kexts': len(g['input_kext_sha256']), 'keep_words': words, 'carrier_words': cw}


def binding_gates(k, d, graft: Graft, spec: dict) -> dict:
    """R-ctor / R-dtor / IOMGF pins, on both kernels: each bound constructor stores its class's vtable (donor and H9P
    side, by the class tables), each bound destructor is a 4-byte `b` to the bound destructor of the mapped parent (or,
    for Block, to OSObject::~OSObject through each kext's stub), and each IOMGF target is the pinned code."""
    out = {'r_ctor': 0, 'r_dtor': 0, 'iomgf': 0}
    rules = {int(a, 16): r for a, r in spec['graft']['bind_code'].items()}
    dt = {a: int(r['target'], 16) for a, r in rules.items() if r['rule'].startswith('R-dtor')}
    for a, r in rules.items():
        t = int(r['target'], 16)
        if r['rule'].startswith('R-ctor'):
            require(k.read(t, 16).hex() == r['h9p_head'] and d.read(a, 16).hex() == r['donor_head'],
                    f'Graft R-ctor: {a:#x} -> {t:#x} heads changed.')
            out['r_ctor'] += 1
        else:
            wd, wk = _word(d, a), _word(k, t)
            require(wd >> 26 == 5 and wk >> 26 == 5, f'Graft R-dtor: {a:#x} / {t:#x} are not 4-byte B thunks.')
            td, tk = btarget(wd, a)[0], btarget(wk, t)[0]
            if td in dt:
                require(dt[td] == tk, f'Graft R-dtor: {a:#x} -> {td:#x} is not mapped like {t:#x} -> {tk:#x}.')
            else:
                gd, vd = graft.dn.stub_target(td)
                require(graft.dn.addrs.get(vd) and '__ZN8OSObjectD2Ev' in graft.dn.addrs[vd],
                        f'Graft R-dtor: {a:#x} ends at {td:#x}, not OSObject::~OSObject.')
                w0, w1 = struct.unpack('<II', k.read(tk, 8))
                from .kernel_chestnut import adrp_page
                vk = _word(k, adrp_page(w0, tk) + ((w1 >> 10) & 0xfff) * 8, 8)
                require(vk == graft.kn['__ZN8OSObjectD2Ev'], f'Graft R-dtor: H9P {t:#x} does not end at OSObject::~OSObject.')
            out['r_dtor'] += 1
    for a, r in spec['graft']['iomgf'].items():
        t = int(r['k17'], 16)
        require(graft.dn.owner(int(a, 16))[0] == IOMGF, f'Graft IOMGF: donor {a} is not IOMobileGraphicsFamily.')
        from .kernel_transplant import owner_ranges, owner
        require(owner(owner_ranges(k), t)[0] == IOMGF, f'Graft IOMGF: {t:#x} is not IOMobileGraphicsFamily.')
        require(k.read(t, 16).hex() == r['k17_head'], f'Graft IOMGF: {t:#x} is not the pinned code/data.')
        out['iomgf'] += 1
    return out


def check_lut_private(graft: Graft, spec: dict) -> dict:
    """Item 1 of d2-design.md §8 (DPB LUT ABI), closed by copying: the donor LUT code (init 0x5d4b0d4 -> 0x5d4af04 ->
    0x5d4acdc, its vtables 0x6dc0718 / 0x6dc0758 and transfer table 0x6dc07b8) is copied privately, never bound to
    H9P's 0x5d222b0 (whose 17 ABI takes a 9th stacked argument). Within the copied closure each LUT function is called
    only from the pinned sites: DPBDriverV1 slot 53 (0x5d4c390) allocates two IOFBSAGammaLUT objects
    (IOMallocTypeImpl), initialises them, reads +0x8/+0x10 and releases them through vt+0x8 before returning, so no LUT
    object leaves slot 53 (the slot's bytes are pinned by the derived function sha256)."""
    lut = spec['graft']['lut_private']
    callers = {}
    for pc, (kind, t, _) in graft.calls.items():
        if kind == 'code':
            callers.setdefault(f'{t:#x}', []).append(f'{pc:#x}')
    for fn, want in lut['callers'].items():
        require(sorted(callers.get(fn, [])) == sorted(want), f'Graft LUT: {fn} is called from {callers.get(fn)}, not {want}.')
        require(int(fn, 16) in graft.fns, f'Graft LUT: {fn} is not copied.')
        require(int(fn, 16) not in graft.bound_code, f'Graft LUT: {fn} is bound.')
    for a in lut['objects']:
        require(graft.objects.get(int(a, 16), ('',))[0] == 'copy', f'Graft LUT: {a} is not a private copy.')
    return {'functions': len(lut['callers']), 'objects': len(lut['objects'])}


def check_derived(graft: Graft, spec: dict) -> dict:
    """G-C1: the closure the analysis finds is exactly the profile's (functions with donor sha256, objects)."""
    fns, objs = graft.function_list(), graft.object_list()
    want = spec['derived']
    require(fns == want['functions'], 'Graft G-C1: the donor function closure differs from the profile; re-derive.')
    require(objs == want['objects'], 'Graft G-C1: the donor data objects differ from the profile; re-derive.')
    return {'functions': len(fns), 'code_bytes': graft.code_bytes(), 'objects': len(objs)}


def _all_code(k):
    """(start, bytes) of every executable range: each kext's __TEXT_EXEC and the kernel's own __TEXT_EXEC."""
    for bundle, e in k.kexts.items():
        if not e.get('_PrelinkExecutableLoadAddr'):
            continue
        for s in k.ksegments(bundle):
            if s['name'] == '__TEXT_EXEC' and s['size']:
                yield bundle, s['addr'], k.read(s['addr'], s['size'])
    for s in k.segments:
        if s['name'] == '__TEXT_EXEC' and s['size']:
            yield 'XNU', s['addr'], k.read(s['addr'], s['size'])


GW_WINDOW = 16  # instructions after an ADRP that G-GW searches for the matching ADD


def check_unreachable(k, target: int, allowed_from=()) -> dict:
    """G-GW: no 8-byte word in the image holds `target`, no direct B/BL and no ADR/ADRP+ADD anywhere reaches it.

    An ADRP to target's page is followed for the next GW_WINDOW instructions: any ADD (immediate, 64-bit) whose base
    is the ADRP's register and whose immediate is target's page offset refuses, also when other instructions sit in
    between (a split ADRP ... ADD). The register is not tracked through moves or rewrites, so the window over-approximates
    (a false refusal is possible, a miss within the window is not). A load of target from a GOT word is caught by the
    raw 8-byte pointer search. Out of reach: an address computed arithmetically (e.g. a base plus a run-time offset)."""
    from .kernel_chestnut import adrp_page
    blob = target.to_bytes(8, 'little')
    require(k.data.count(blob) == 0, f'Graft G-GW: a pointer to {target:#x} exists.')
    page, lo = target & ~0xfff, target & 0xfff
    branches = adrps = 0
    for bundle, start, raw in _all_code(k):
        words = struct.unpack(f'<{len(raw) // 4}I', raw[:len(raw) // 4 * 4])
        for i, w in enumerate(words):
            if w & 0x7c000000 == 0x14000000:
                branches += 1
                require(start + 4 * i + _signed(w & 0x3ffffff, 26) * 4 != target,
                        f'Graft G-GW: {start + 4 * i:#x} ({bundle}) branches to {target:#x}.')
            elif w & 0x9f000000 == 0x10000000:
                require(adr_target(w, start + 4 * i) != target, f'Graft G-GW: ADR at {start + 4 * i:#x}.')
            elif w & 0x9f000000 == 0x90000000 and adrp_page(w, start + 4 * i) == page:
                adrps += 1
                rd = w & 0x1f
                for j in range(i + 1, min(i + 1 + GW_WINDOW, len(words))):
                    n = words[j]
                    require(not (is_add_imm64(n) and (n >> 5) & 0x1f == rd and (n >> 10) & 0xfff == lo),
                            f'Graft G-GW: ADRP at {start + 4 * i:#x} + ADD at {start + 4 * j:#x} reach {target:#x}.')
    return {'branches_checked': branches, 'adrps_to_page': adrps}


def adp_stores(k, bundle: str, offsets) -> dict[int, list[int]]:
    """{offset: [store VAs]} of every STR (w/x, unsigned offset) with an immediate in `offsets` in the kext's code (the
    b-regs scan idiom: ADP registers are written through [xN, #imm])."""
    seg = next(s for s in k.ksegments(bundle) if s['name'] == '__TEXT_EXEC')
    raw = k.read(seg['addr'], seg['size'])
    out = {o: [] for o in offsets}
    for i, w in enumerate(struct.unpack(f'<{len(raw) // 4}I', raw)):
        if w & 0xffc00000 in (0xb9000000, 0xf9000000):
            scale = 2 if w & 0xffc00000 == 0xb9000000 else 3
            off = ((w >> 10) & 0xfff) << scale
            if off in out:
                out[off].append(seg['addr'] + 4 * i)
    return out


def result_gates(v, k, L: Layout, graft: Graft, spec: dict, relocs: list[int]) -> dict:
    """On the output: header and kalloc walk (G-HDR), KASLR coverage (G-REL), vtables and sizes (G-C2/C3), init/term
    and kmod (G-C4), external calls (G-C5), H9P (G-H1..H3, G-S5), the generic ADP writer (G-GW)."""
    from .kernel_chestnut import relocations
    from .kernel_d2255_17 import prelink_walk
    from .kernel_transplant import owner_ranges, owner
    rec = {}
    segs = {s['name']: s for s in v.ksegments(CARRIER)}
    for name in PARTS:
        require((segs[name]['addr'], segs[name]['size']) == (L.slot[name]['addr'], L.slot[name]['size']),
                f'Graft G-HDR: carrier {name} is not the slot segment.')
        for t in segs[name]['sections']:
            require(segs[name]['addr'] <= t['addr'] and t['addr'] + t['size'] <= segs[name]['addr'] + segs[name]['size'],
                    f'Graft G-HDR: section {name}.{t["name"]} lies outside its segment.')
    walk_after, walk_before = prelink_walk(v), prelink_walk(k)
    require(walk_after == [CARRIER if b == SLOT else b for b in walk_before],
            f'Graft G-HDR: kalloc walk reaches {len(walk_after)} kexts, {len(walk_before)} before.')
    rec['kalloc_walk_kexts'] = len(walk_after)
    base, offs = relocations(v)
    have = {base + o for o in offs}
    inside = lambda a: any(L.slot[n]['addr'] <= a < L.slot[n]['addr'] + L.slot[n]['size'] for n in PARTS)
    mine = sorted(a for a in have if inside(a))
    require(mine == sorted(relocs), 'Graft G-REL: the slot KASLR entries are not exactly the carrier pointer words.')
    stray = []
    for name in ('__DATA', '__DATA_CONST'):
        s = L.slot[name]
        blob = v.read(s['addr'], s['size'])
        for o in range(0, len(blob) - 7, 8):
            x = struct.unpack_from('<Q', blob, o)[0]
            if x >> 36 == 0xfffffff and s['addr'] + o not in have and not (name == '__DATA' and L.kmod <= s['addr'] + o < L.kmod + KMOD_SIZE):
                stray.append(hex(s['addr'] + o))
    require(not stray, f'Graft G-REL: kernel addresses without a KASLR entry: {stray[:6]}')
    rec['kaslr_words'] = len(mine)
    # G-C2 / G-C3
    for c, lf in graft.leaves.items():
        vt = L.obj[int(lf['vtable'], 16) - 0x10] + 0x10
        pv = int(lf['h9p_parent_vtable'], 16)
        own = 0
        for i in range(lf['slots']):
            word = _word(v, vt + 8 * i, 8)
            if i < lf['parent_slots'] and word == _word(v, pv + 8 * i, 8):
                continue
            require(L.slot['__TEXT_EXEC']['addr'] <= word < L.end_exec, f'Graft G-C2: {c} slot {i} is neither inherited nor carrier.')
            own += 1
        # G-C2 (B4 extension): the 16 bytes after the primary slots. In the donor a non-zero pair there is a secondary
        # vtable group's header (offset-to-top, RTTI); the carrier packs the next object there, so a differing header is
        # refused unless the leaf's secondary record says the group is inherited from H9P (no carrier store uses it).
        dvt, n = int(lf['vtable'], 16), lf['slots']
        dh = (_word(graft.dn.d, dvt + 8 * n, 8), _word(graft.dn.d, dvt + 8 * n + 8, 8))
        ch = (_word(v, vt + 8 * n, 8), _word(v, vt + 8 * n + 8, 8))
        if dh != ch:
            sec = lf.get('secondary')
            require(sec is not None and sec['policy'] == 'inherit_h9p' and dh == (int(sec['offset_to_top'], 16) & (1 << 64) - 1, 0),
                    f'Graft G-C2: {c} donor header after the primary vtable is {dh[0]:#x},{dh[1]:#x} (a secondary group), '
                    f'the carrier has {ch[0]:#x},{ch[1]:#x}, and no inherit_h9p secondary record covers it.')
            rec.setdefault('secondary_inherited', []).append(c)
        view = L.obj[int(lf['view'], 16)]
        require(_word(v, view + 0x28) == _word(graft.dn.d, int(lf['view'], 16) + 0x28),
                f'Graft G-C3: {c} view flags changed.')
        sig = v.read(_word(v, view + 0x20, 8), 0x100).split(b'\0')[0]
        require(_word(v, view + 0x2c) == lf['size'] == 8 * len(sig), f'Graft G-C3: {c} view size / signature length.')
        rec.setdefault('own_slots', {})[c] = own
    # G-C4 / G-C5: every carrier branch out of the carrier lands in XNU, IOMGF or a bound H9P function
    ranges = owner_ranges(v)
    ext = {}
    bound = {t for t, _ in graft.bound_code.values()}
    s = L.slot['__TEXT_EXEC']
    code = v.read(s['addr'], L.end_exec - s['addr'])
    for i in range(0, len(code), 4):
        w = struct.unpack_from('<I', code, i)[0]
        t, kind = btarget(w, s['addr'] + i)
        if t is None or s['addr'] <= t < L.end_exec:
            continue
        who = owner(ranges, t)[0]
        require(who in ('XNU', IOMGF, H9P), f'Graft G-C5: carrier {s["addr"] + i:#x} branches into {who}.')
        if who == H9P:
            require(t in bound or s['addr'] + i == L.s5 + 48 or (spec['h9p'].get('flags') and s['addr'] + i == L.flag + 4
                                                                  and t == ADP_FIFO_WRITE),
                    f'Graft G-C5: carrier branch to unbound H9P {t:#x}.')
        if who == IOMGF:
            require(t in set(graft.iomgf.values()), f'Graft G-C5: carrier branch to unpinned IOMGF {t:#x}.')
        ext[who] = ext.get(who, 0) + 1
    deny = spec['checks']['carrier_call_deny']
    for who in ext:
        require(who not in deny, f'Graft G-C5: the carrier calls {who}.')
    rec['external_branches'] = ext
    require(v.read(L.kmod_start, 16) == struct.pack('<4I', MOV_W0_0, RET, MOV_W0_0, RET), 'Graft G-C4: kmod start/stop.')
    octor = graft.kn['__ZN11OSMetaClassC2EPKcPKS_j']
    for c, lf in graft.leaves.items():
        f = int(lf['init'], 16)
        nf, size = L.fn[f], graft.fns[f] - f
        calls = [btarget(_word(v, nf + o), nf + o)[0] for o in range(0, size, 4) if btarget(_word(v, nf + o), nf + o)[1] in ('bl', 'b')]
        require(calls == [octor], f'Graft G-C4: {c} init calls {[hex(x) for x in calls]}, not only OSMetaClass::OSMetaClass.')
        x2 = _reg_value(v, nf, size, 2)
        require(x2 == int(lf['h9p_parent_meta'], 16), f'Graft G-C4: {c} init passes super {x2}, not the H9P parent.')
        w3 = [(_word(v, nf + o) >> 5) & 0xffff for o in range(0, size, 4) if _word(v, nf + o) & 0xffe0001f == 0x52800003]
        require(w3 == [lf['size']], f'Graft G-C4: {c} init passes size {w3}, not {lf["size"]:#x}.')
        x1 = _reg_value(v, nf, size, 1)
        require(v.read(x1, len(c) + 1) == c.encode() + b'\0', f'Graft G-C4: {c} init passes another class name.')
    rec['init_term'] = len(graft.leaves)
    rec['offset_to_top'] = check_offset_to_top(v, L, graft)
    # G-H1..H3, G-S5
    null = int(spec['h9p']['null_slot'], 16)
    for va in spec['h9p']['null_vtable_words']:
        require(_word(v, int(va, 16), 8) == null, f'Graft G-H1: H9P vtable word {va} is not the null slot.')
    for c, lf in graft.leaves.items():
        row = next(r for r in spec['h9p']['thunks'] if r['class'] == c)
        va = int(row['va'], 16)
        require(_word(v, va + 8) == 0x52800000 | lf['size'] << 5, f'Graft G-H2: {c} thunk size.')
        require(btarget(_word(v, va + 12), va + 12)[0] == L.new(int(lf['op_new'], 16)), f'Graft G-H2: {c} thunk new.')
        require(btarget(_word(v, va + 20), va + 20)[0] == L.new(int(lf['ctor'], 16)), f'Graft G-H2: {c} thunk ctor.')
    st = adp_stores(v, H9P, (0x108c, 0x1094, 0x10a4, 0x10a8, 0x10ac, 0x10bc, 0x1054))
    for off in (0x108c, 0x1094, 0x10a4, 0x10a8, 0x10ac, 0x10bc):
        require(not st[off], f'Graft G-H3: H9P still stores ADP+{off:#x} at {[hex(x) for x in st[off]]}.')
    require(st[0x1054] == [int(spec['h9p']['s4_keep'], 16)], f'Graft G-H3: ADP+0x1054 stores {[hex(x) for x in st[0x1054]]}.')
    for p in spec['h9p']['fixes']:
        require(_word(v, int(p['va'], 16)) == NOP, f'Graft G-H3: {p["va"]} is not NOPed.')
    for p in spec['h9p']['cm78']:
        require(_word(v, int(p['va'], 16)) == int(p['new'], 16), f'Graft G-H4: CM78 word {p["va"]} is not {p["new"]}.')
    for p in spec['h9p'].get('cm13', []):
        require(_word(v, int(p['va'], 16)) == int(p['new'], 16), f'Graft G-H4: CM13 word {p["va"]} is not {p["new"]}.')
    s5 = int(spec['h9p']['s5']['va'], 16)
    require(btarget(_word(v, s5), s5)[0] == L.s5 and v.read(L.s5, 52) == s5_cave(L.s5, int(spec['h9p']['s5']['back'], 16)),
            'Graft G-S5: the S5 branch or cave is not the pinned one.')
    for f in spec['h9p'].get('flags', []):     # G-FLAG: each per-swap write site goes through the flag cave
        fva = int(f['va'], 16)
        require(btarget(_word(v, fva), fva)[0] == L.flag, f'Graft G-FLAG: {f["va"]} does not branch to the flag cave.')
    if spec['h9p'].get('flags'):
        require(v.read(L.flag, 8) == flag_cave(L.flag), 'Graft G-FLAG: the flag cave is not the pinned one.')
    rec['adp_1054_stores'] = [hex(x) for x in st[0x1054]]
    rec['generic_adp_writer'] = check_unreachable(v, int(spec['h9p']['generic_writer'], 16))
    return rec


def check_offset_to_top(v, L: Layout, graft: Graft) -> dict:
    """G-C6 (B4 diagnosis, on the output `v`): every carrier store of a value formed from a leaf vtable or MetaClass
    vtable object (folded ADRP+ADD, optionally moved on by ADD immediates; vptr_stores) is checked. At +0 the value is
    a leaf primary or MetaClass vptr. At +off != 0 (a secondary-base vptr) [value-0x10] must be -off (offset-to-top),
    [value-8] 0 (RTTI) and the leaf must carry a secondary record for off whose group the carrier emits, so any such
    store is refused today (the only record, DPBDriverV1 +0x40, is inherit_h9p). For an inherit_h9p record the H9P
    group must have that header, its slots must be H9P code, and the bound H9P parent constructor must store it at
    +off (so the subobject keeps H9P's group)."""
    from .kernel_transplant import owner_ranges, owner
    objs = {}
    primary, metas = {}, {}
    for a, (kind, size, c) in graft.objects.items():
        if kind in ('vtable', 'meta_vtable'):
            objs[L.obj[a]] = (size, c)
            (primary if kind == 'vtable' else metas)[L.obj[a] + 0x10] = c
    origin = lambda x: any(o <= x < o + s for o, (s, _) in objs.items())
    owner_of = lambda x: next(c for o, (s, c) in objs.items() if o <= x < o + s)
    q = lambda a: _word(v, a, 8)
    ranges = owner_ranges(v)
    code = lambda x: owner(ranges, x)[0] in ('XNU', H9P) or L.slot['__TEXT_EXEC']['addr'] <= x < L.end_exec
    n0 = 0
    for f, e in sorted(graft.fns.items()):
        nf = L.fn[f]
        stores, _ = vptr_stores(lambda p: _word(v, p), nf, nf + e - f, origin)
        for s in stores:
            pc, val, off = s['pc'], s['value'], s['off']
            src = owner_of(s['origin'])
            if off == 0:
                require(val in primary or val in metas, f'Graft G-C6: carrier {pc:#x} stores {val:#x} at +0, not a leaf vptr.')
                n0 += 1
                continue
            ott, rtti = _q_signed(q(val - 0x10)), q(val - 8)
            require(ott == -off and rtti == 0,
                    f'Graft G-C6: carrier {pc:#x} stores {val:#x} ({src} vtable derived) at +{off:#x}: offset-to-top '
                    f'[{val - 0x10:#x}] = {ott:#x}, RTTI {rtti:#x}; a secondary group needs {-off:#x}, 0.')
            sec = graft.leaves[src].get('secondary')
            require(sec is not None and int(sec['offset'], 16) == off and sec['policy'] != 'inherit_h9p',
                    f'Graft G-C6: carrier {pc:#x} stores a secondary vptr at +{off:#x} for {src}, whose group is not emitted.')
            for i in range(sec['slots']):
                require(code(q(val + 8 * i)), f'Graft G-C6: {src} secondary slot {i} is not code.')
    inherited = {}
    for c, lf in graft.leaves.items():
        sec = lf.get('secondary')
        if not sec:
            continue
        require(sec['policy'] == 'inherit_h9p', f'Graft G-C6: {c} secondary policy {sec["policy"]} is not implemented.')
        g, off = int(sec['h9p_group'], 16), int(sec['offset'], 16)
        require(owner(ranges, g)[0] == H9P and _q_signed(q(g - 0x10)) == -off and q(g - 8) == 0,
                f'Graft G-C6: {c} H9P group {g:#x} has no offset-to-top {-off:#x} header.')
        for i in range(sec['slots']):
            require(owner(ranges, q(g + 8 * i))[0] == H9P, f'Graft G-C6: {c} H9P group slot {i} is not H9P code.')
        ctor = next(int(r['target'], 16) for r in graft.spec['graft']['bind_code'].values() if r['rule'] == f'R-ctor {lf["parent"]}')
        st, _ = vptr_stores(lambda p: _word(v, p), ctor, ctor + 0x40, lambda x: True)
        require(any(s['value'] == g and s['off'] == off for s in st),
                f'Graft G-C6: the bound {lf["parent"]} constructor {ctor:#x} does not store {g:#x} at +{off:#x}.')
        inherited[c] = f'{g:#x}'
    return {'vptr_stores': n0, 'inherited_groups': inherited}


def _reg_value(k, f, size, reg):
    """The address an ADRP xreg / ADD xreg,xreg pair in [f, f+size) forms (the last one)."""
    from .kernel_chestnut import adrp_page
    found = None
    for o in range(0, size - 4, 4):
        w, n = _word(k, f + o), _word(k, f + o + 4)
        if is_adrp(w) and w & 31 == reg and is_add_imm64(n) and n & 31 == reg and (n >> 5) & 31 == reg:
            found = adrp_page(w, f + o) + ((n >> 10) & 0xfff)
    return found


def apply_graft(kernel: bytes, k, donor, spec: dict, work) -> tuple[bytes, dict]:
    """Steps 1-4 on `kernel` (the d1 stage output; KC `k`) with the pinned donor (KC `donor`). Returns (bytes, record)."""
    from .kc import KC
    record = {'input_gates': input_gates(k, donor, spec)}
    dn = Donor(donor)
    graft = Graft(dn, k, spec)
    record['derived'] = check_derived(graft, spec)
    record['binding_gates'] = binding_gates(k, donor, graft, spec)
    record['lut_private'] = check_lut_private(graft, spec)
    built = build_carrier(kernel, k, graft, spec)
    out, L = built['data'], built['layout']
    record['carrier'] = {'fit': L.fit, **built['record'], 'head': hex(L.head), 'text_exec': hex(L.slot['__TEXT_EXEC']['addr']),
                         's5_cave': hex(L.s5)}
    patched = []
    for row in h9p_patches(spec, L, graft):
        va, size = row['va'], row['size']
        require(_word(k, va, size) == row['old'], f'Graft G-IN3: H9P {va:#x} is {_word(k, va, size):#x}, not {row["old"]:#x}.')
        o = k.offset(va)
        out[o:o + size] = row['new'].to_bytes(size, 'little')
        patched.append((va, size))
    pinned = {int(a, 16): int(b, 16) for a, b in spec['h9p']['computed_words'].items()}
    got = {r['va']: r['new'] for r in h9p_patches(spec, L, graft) if r['why'].startswith(('allocation thunk', 'S5'))}
    require(got == pinned, 'Graft: the computed thunk/S5 words differ from the profile; re-derive.')
    record['h9p_words'] = len(patched)
    xml, record['xml'] = _xml(k, out, carrier_entry(k, L), built['relocs'])
    # G-X2: the output differs from the input only in the slot, the listed H9P words and __PRELINK_INFO
    allowed = [(k.offset(L.slot[n]['addr']), k.offset(L.slot[n]['addr']) + L.slot[n]['size']) for n in PARTS]
    info = next(s for s in k.segments if s['name'] == '__PRELINK_INFO')
    allowed.append((k.offset(info['addr']), k.offset(info['addr']) + info['size']))
    allowed += [(k.offset(va), k.offset(va) + size) for va, size in patched]
    restored = bytearray(out)
    for a, z in allowed:
        restored[a:z] = kernel[a:z]
    require(restored == kernel and len(out) == len(kernel), 'Graft G-X2: bytes changed outside the slot, H9P words and XML.')
    path = work / 'graft-out.raw'
    path.write_bytes(out)
    try:
        v = KC(path)
        require(v.segments == k.segments and len(v.kexts) == len(k.kexts), 'Graft: outer Mach-O layout changed.')
        record['result_gates'] = result_gates(v, k, L, graft, spec, built['relocs'])
    finally:
        path.unlink(missing_ok=True)
    return bytes(out), record


def check_graft_devicetree(blob: bytes, spec: dict) -> dict:
    """G-DT (test only; the builder sees no devicetree): the phone's disp0 has exactly the pinned 6 reg windows, the
    patched slot-21 BlockType->reg table indexes below 6, exactly one node carries the name adbe0,s8000 (disp0), and no
    node carries disp0,t8010 / disp1,t8010 (H9P's own personality stays inert)."""
    from .devicetree import parse
    want = spec['checks']['devicetree']
    nodes = parse(blob)

    def names(n):
        return [x.decode(errors='replace') for key in ('name', 'compatible', 'device_type')
                for x in n['props'].get(key, b'').split(b'\0') if x]
    hits = [n['path'] for n in nodes if want['name'] in names(n)]
    require(hits == [want['path']], f'Devicetree: {want["name"]} is carried by {hits}.')
    node = next(n for n in nodes if n['path'] == want['path'])
    reg = node['props']['reg']
    windows = [f'{x:#x}' for x in struct.unpack(f'<{len(reg) // 8}Q', reg)]
    require(windows == want['reg'], f'Devicetree: disp0 reg {windows}, not {want["reg"]}.')
    table = next(p for p in spec['h9p']['plan'] if p['kind'] == 'data')['new']
    require(max(table) < len(windows) // 2, f'Devicetree: the block table indexes {max(table)} of {len(windows) // 2} windows.')
    inert = sorted({n['path'] for n in nodes for x in names(n) if x in want['absent']})
    require(not inert, f'Devicetree: {inert} carry {want["absent"]}.')
    return {'node': want['path'], 'windows': len(windows) // 2, 'table_max': max(table)}
