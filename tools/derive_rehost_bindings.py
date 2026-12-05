"""Research: fill the private bindings of the iOS 17 re-host stages (rehost.json) with per-binding evidence.

Read-only on both kernels. For each enabled-or-not stage, lists the donor driver's private targets exactly as the
transplant engine sees them (kernel_rehost.private_targets), then:
* a target inside a driver an earlier stage transplanted -> {"stage": <that stage>} (resolved at build time);
* otherwise the seed from docs/research/ios17/rehost/core-private-17.json (the five ApplePMGR seeds the re-host
  audit found wrong are replaced by their corrections), accepted only with independent evidence, recomputed here:
  - code: the function's first 17 (else 9, else 5) instructions, masked as in tools/port_sites.py, match exactly one
    place in the same kext of the iOS 17 kernel, and that place is the seed;
  - OSMetaClass instance: both kernels construct it (x0) with the same class-name string (x1);
  - data referenced from code: every referencing instruction re-found by masked match (12 before/after) loads the seed;
  - vtable (or the 16 bytes before it, vptr = word + 0x20): its first method pointers map one-to-one by the code
    rule, none disagrees.
  A seed with no evidence, or no seed, is left out and listed as unresolved (the build then refuses the stage).
A stage with "order_evidence": true (opt-in; gpu-rehost.json) gets a third pass for what is still unproven: the donor's
own call sites of the seed (through its __stubs/__got), re-found by masked match in its iOS 17 twin (the slot of a
same_bundle stage, else "twin"), must all reach a GOT slot holding the seed: two agreeing sites, or one plus the
function-order rule (the only masked 9-instruction match between the nearest proven neighbours). Such a stage that
replaces another bundle also lists other kexts' data-in-code words that decode as B/BL into its slot
(non_instruction_words, as for a same_bundle stage).
usage: PYTHONPATH=src:tools python3 tools/derive_rehost_bindings.py DONOR.raw K17.raw SEEDS.json rehost.json
       [--check]   (--check: recompute and compare, write nothing; exit 1 on any difference)
       SEEDS.json: {"mapped": {donor VA: target}} (core-private-17.json), or the profile itself when it carries "seeds".
"""
import json
import struct
import sys
from pathlib import Path

from plusra1n.kc import KC
from plusra1n.kernel_base import signed
from plusra1n.kernel_chestnut import relocations
from plusra1n.kernel_rehost import KNOWN_CORRECTIONS, private_targets, slot_segments
from plusra1n.kernel_transplant import owner, owner_ranges
from port_sites import mask

# R3a: the five AppleARMPlatform targets of the iOS 16 ApplePMGR that core-private-17 left unmapped, seeded by hand
# from the two kernels' ApplePMGR import tables (the same named neighbours on both sides) and the masked code. A hand
# seed is still only accepted with the same independent evidence as any other seed (evidence()/neighbour_rule()).
HAND_SEEDS = {
    0xfffffff0059b7690: 0xfffffff005a48694,   # AppleARMFunctionAssertReset code (import slot next to its metaclass)
    0xfffffff0059b76b0: 0xfffffff005a486b4,   # the function after it (same import neighbourhood)
    0xfffffff0059b77cc: 0xfffffff005a487c8,   # a 5-instruction virtual forwarder; NOT +0x91004 (that lands mid-function)
    0xfffffff006ce7758: 0xfffffff006ccbce8,   # AppleARMFunctionAssertReset vtable (import slot after AppleARMFunction's)
    0xfffffff007a05c90: 0xfffffff007addc90,   # OSMetaClass of AppleARMFunctionAssertReset
}


class Kext:
    """One kext's __TEXT_EXEC as raw and masked words, for fast unique pattern search."""

    def __init__(self, kc, bundle):
        seg = next(s for s in kc.ksegments(bundle) if s['name'] == '__TEXT_EXEC')
        blob = kc.read(seg['addr'], seg['size'])
        self.kc, self.bundle, self.start = kc, bundle, seg['addr']
        self.words = list(struct.unpack(f'<{len(blob) // 4}I', blob[:len(blob) // 4 * 4]))
        self.masked = struct.pack(f'<{len(self.words)}I', *map(mask, self.words))

    def index(self, va):
        i = (va - self.start) // 4
        return i if 0 <= i < len(self.words) and va % 4 == 0 else None

    def find(self, pattern: bytes) -> list[int]:
        hits, at = [], self.masked.find(pattern)
        while at >= 0:
            if at % 4 == 0:
                hits.append(self.start + at)
            at = self.masked.find(pattern, at + 1)
        return hits

    def window(self, i, before, after):
        lo, hi = max(0, i - before), min(len(self.words), i + after + 1)
        return self.masked[lo * 4:hi * 4], i - lo

    def reference(self, i):
        """Address an ADRP at word i forms with its ADD/LDR (unsigned offset) partner, or None."""
        w = self.words[i]
        if w & 0x9f000000 != 0x90000000:
            return None
        pc = self.start + 4 * i
        page = (pc & ~0xfff) + (signed(((w >> 29) & 3) | (((w >> 5) & 0x7ffff) << 2), 21) << 12)
        reg = w & 31
        for j in range(i + 1, min(i + 5, len(self.words))):
            a = self.words[j]
            if (a >> 5) & 31 != reg:
                continue
            if a & 0xffc00000 == 0x91000000:
                return page + ((a >> 10) & 0xfff), a & 31, j
            if a & 0x3b400000 == 0x39400000:               # LDR (unsigned offset), any size
                return page + ((a >> 10) & 0xfff) * (1 << (a >> 30)), None, j
        return None


def code_rule(old: Kext, new: Kext, v, t):
    i = old.index(v)
    if i is None or new.index(t) is None:
        return None
    for before, n in ((0, 17), (0, 9), (0, 5), (12, 17), (32, 17), (64, 17)):
        pattern, at = old.window(i, before, n - 1)
        hits = [h + 4 * at for h in new.find(pattern)]
        if hits == [t]:
            same = old.words[i:i + n] == new.words[new.index(t):new.index(t) + n]
            context = f' with the {at} before it' if at else ''
            return (f'first {n} instructions{context} match (masked{", same bytes" if same else ""}), '
                    'unique in the kext')
        if len(hits) == 1:
            return None                                   # unique elsewhere: the seed is wrong
    return None


def unique_code(old: Kext, new: Kext, w):
    """w' if the first 17 (else 9) masked instructions at w match exactly one place in the new kext."""
    i = old.index(w)
    if i is None:
        return None
    for n in (17, 9):
        hits = new.find(old.window(i, 0, n - 1)[0])
        if len(hits) == 1:
            return hits[0]
    return None


def caller_rule(old: Kext, new: Kext, v, t):
    """Direct B/BL callers in the same kext, each re-found by masked match (12+1+12), all branch to the seed."""
    agree = total = 0
    for i, w in enumerate(old.words):
        if w & 0x7c000000 != 0x14000000 or old.start + 4 * i + 4 * signed(w & 0x3ffffff, 26) != v:
            continue
        total += 1
        pattern, at = old.window(i, 12, 12)
        hits = new.find(pattern)
        if len(hits) != 1:
            continue
        j = new.index(hits[0]) + at
        x = new.words[j]
        if x & 0x7c000000 != 0x14000000 or new.start + 4 * j + 4 * signed(x & 0x3ffffff, 26) != t:
            return None
        agree += 1
    if agree:
        return f'{agree} of {total} direct callers re-found by masked match (12+1+12) all branch to it'
    return None


def slot_rule(old: Kext, new: Kext, v, t, old_kc, new_kc, bundle):
    """The seed sits in the same vtable slot: its donor slot's neighbouring methods (which map uniquely by masked
    code) pin the counterpart slot in the iOS 17 kext's __DATA_CONST, and that slot holds the seed."""
    def words(kc):
        seg = next(s for s in kc.ksegments(bundle) if s['name'] == '__DATA_CONST')
        blob = kc.read(seg['addr'], seg['size'])
        return seg['addr'], struct.unpack(f'<{len(blob) // 8}Q', blob[:len(blob) // 8 * 8])
    (oa, ow), (na, nw) = words(old_kc), words(new_kc)
    where = {}
    for n, w in enumerate(nw):
        where.setdefault(w, []).append(n)
    best = None
    for s, w in enumerate(ow):
        if w != v:
            continue
        candidates, anchors = None, 0
        for j in [*range(-6, 0), *range(1, 7)]:
            if not 0 <= s + j < len(ow) or old.index(ow[s + j]) is None:
                continue
            mapped = unique_code(old, new, ow[s + j])
            if mapped is None:
                continue
            here = {c - j for c in where.get(mapped, [])}
            candidates = here if candidates is None else candidates & here
            anchors += 1
        if anchors >= 2 and candidates and all(nw[c] == t for c in candidates if 0 <= c < len(nw)):
            best = max(best or 0, anchors)
    if best:
        return f'same vtable slot: {best} neighbouring methods map uniquely by masked code and pin a slot holding it'
    return None


def string_at(kc, va):
    try:
        raw = kc.read(va, 96).split(b'\0')[0]
    except ValueError:
        return None
    return raw.decode() if raw and all(32 <= c < 127 for c in raw) else None


def references(kext: Kext, target):
    out = []
    for i in range(len(kext.words)):
        r = kext.reference(i)
        if r and r[0] == target:
            out.append((i, r))
    return out


def metaclass_name(kext: Kext, target):
    names = set()
    for i, (_, reg, j) in references(kext, target)[:1]:  # the first load: the kmod's static constructor
        if reg != 0:
            continue
        # the constructor call loads the class name into x1 next to it (either order)
        near = [q for q in range(max(0, i - 8), min(j + 8, len(kext.words))) if q != i]
        for q in sorted(near, key=lambda q: abs(q - i)):
            r = kext.reference(q)
            if r and r[1] == 1:
                name = string_at(kext.kc, r[0])
                if name:
                    names.add(name)
                break
    return names


def metaclass_hint(old: Kext, new: Kext, v, t):
    """'; ...' naming the class when the first code to load the address (x0) passes the same class-name string (x1)
    in both kernels, as an OSMetaClass constructor does."""
    a, b = metaclass_name(old, v), metaclass_name(new, t)
    if len(a) == 1 and a == b:
        return f"; OSMetaClass of '{next(iter(a))}' (its constructor passes that name in both kernels)"
    return ''


def reference_rule(old: Kext, new: Kext, v, t):
    refs = references(old, v)
    if not refs:
        return None
    agree = 0
    for i, _ in refs:
        pattern, at = old.window(i, 12, 12)
        hits = new.find(pattern)
        if len(hits) != 1:
            continue
        r = new.reference(new.index(hits[0]) + at)
        if r is None or r[0] != t:
            return None                                   # a re-found reference disagrees
        agree += 1
    if agree:
        return f'{agree} of {len(refs)} code references re-found by masked match (12+1+12) all address it'
    return None


def vtable_rule(old: Kext, new: Kext, v, t, old_kc, new_kc):
    zeros = lambda kc, a: kc.read(a, 16) == bytes(16)
    for skip in (0, 16):                                  # a vtable (two zero words, then methods), or its header
        if not (zeros(old_kc, v + skip) and zeros(new_kc, t + skip)):
            continue
        good = 0
        for slot in range(2, 12):
            w = struct.unpack('<Q', old_kc.read(v + skip + 8 * slot, 8))[0]
            x = struct.unpack('<Q', new_kc.read(t + skip + 8 * slot, 8))[0]
            if old.index(w) is None:
                continue
            if new.index(x) is None or not code_rule(old, new, w, x):
                good = -1
                break
            good += 1
        if good >= 3:
            what = 'vtable' if skip == 0 else 'the 16 bytes before a vtable (vptr = this + 0x20)'
            return f'{what}: the first {good} own-kext method slots map one-to-one by masked code match'
    return None


def metaclass_pointer_rule(d, k, kexts, v, t):
    """A word that holds a class's OSMetaClass object (the ::metaClass variable a kext imports and passes to
    safeMetaCast): proven when the object each word points to is the one its constructor builds with the same class
    name in both kernels."""
    mo, mn = (struct.unpack('<Q', kc.read(a, 8))[0] for kc, a in ((d, v), (k, t)))
    try:
        bo, bn = owner(owner_ranges(d), mo)[0], owner(owner_ranges(k), mn)[0]
    except Exception:
        return None
    if bo != bn or bo == 'XNU':
        return None
    if bo not in kexts:
        try:
            kexts[bo] = (Kext(d, bo), Kext(k, bo))
        except StopIteration:                            # a kext with no code: no constructor to prove it by
            return None
    a, b = metaclass_name(kexts[bo][0], mo), metaclass_name(kexts[bo][1], mn)
    if len(a) == 1 and a == b:
        return (f"pointer to the OSMetaClass of '{next(iter(a))}': the object it holds is the one that class's "
                'constructor builds with that name in both kernels')
    return None


def evidence(d, k, kexts, v, t):
    ranges_d, ranges_k = owner_ranges(d), owner_ranges(k)
    bundle, seg = owner(ranges_d, v)
    if owner(ranges_k, t) != (bundle, seg):
        return None
    key = bundle
    if key not in kexts:
        kexts[key] = (Kext(d, bundle), Kext(k, bundle))
    old, new = kexts[key]
    short = bundle.rsplit('.', 1)[-1]
    if seg == '__TEXT_EXEC':
        why = (code_rule(old, new, v, t) or caller_rule(old, new, v, t) or reference_rule(old, new, v, t)
               or slot_rule(old, new, v, t, d, k, bundle))
        return why and f'{short} code: {why}'
    meta = metaclass_pointer_rule(d, k, kexts, v, t)
    if meta:
        return f'{short} {seg}: {meta}'
    why = reference_rule(old, new, v, t) or vtable_rule(old, new, v, t, d, k)
    hint = metaclass_hint(old, new, v, t)
    if why and why.startswith(('vtable', 'the 16 bytes before a vtable')):
        start = 0 if why.startswith('vtable') else 16  # the word 16 bytes before a vtable points to its metaclass
        mo, mn = (struct.unpack('<Q', kc.read(a + start - 16, 8))[0] for kc, a in ((d, v), (k, t)))
        hint = metaclass_hint(old, new, mo, mn).replace('OSMetaClass of', 'class')
    return why and f'{short} {seg}: {why}{hint}'


def word_slots(kc, bundle, value):
    """Pointer-sized slots of one kext's data segments that hold `value`."""
    out, pattern = [], struct.pack('<Q', value)
    for seg in kc.ksegments(bundle):
        if seg['name'] not in ('__DATA', '__DATA_CONST') or not seg['size']:
            continue
        blob = kc.read(seg['addr'], seg['size'])
        at = blob.find(pattern)
        while at >= 0:
            if at % 8 == 0:
                out.append(seg['addr'] + at)
            at = blob.find(pattern, at + 1)
    return out


def importers(kc, ranges, value):
    """Kexts whose data segments hold a pointer to `value`."""
    found, pattern = set(), struct.pack('<Q', value)
    for seg in kc.segments:
        if not seg['size'] or seg['name'] not in ('__PLK_DATA_CONST', '__PRELINK_DATA'):
            continue
        blob = kc.data[kc.base + seg['offset']:kc.base + seg['offset'] + seg['size']]
        at = blob.find(pattern)
        while at >= 0:
            if at % 8 == 0:
                found.add(owner(ranges, seg['addr'] + at)[0])
            at = blob.find(pattern, at + 1)
    return found


def neighbour_rule(d, k, v, t, known, twin):
    """Another kext imports the address in both kernels (the same kext, or the donor's iOS 17 twin), and the pointers
    next to that import slot map to each other: by exported symbol name or by an already proven binding. At least two
    neighbours agree and none disagrees."""
    mine, theirs = importers(d, owner_ranges(d), v), importers(k, owner_ranges(k), t)
    pairs = [(m, m) for m in sorted(mine & theirs) if m in d.kexts and m in k.kexts]
    if twin and twin[0] in mine and twin[1] in theirs:
        pairs.append(twin)
    best = None
    for dm, km in pairs:
        for s in word_slots(d, dm, v):
            for s2 in word_slots(k, km, t):
                agree = disagree = 0
                for j in (-4, -3, -2, -1, 1, 2, 3, 4):
                    try:
                        a = struct.unpack('<Q', d.read(s + 8 * j, 8))[0]
                        b = struct.unpack('<Q', k.read(s2 + 8 * j, 8))[0]
                    except ValueError:
                        continue
                    want = known(a)
                    if want is None:
                        continue
                    if want == b:
                        agree += 1
                    else:
                        disagree += 1
                if agree >= 2 and not disagree and (best is None or agree > best[0]):
                    best = (agree, dm, km)
    if best:
        agree, dm, km = best
        short = lambda b: b.rsplit('.', 1)[-1]
        where = short(dm) if dm == km else f'{short(dm)} (its iOS 17 twin {short(km)})'
        return f'imported by {where} in both kernels; {agree} neighbouring import slots map by name or proven binding'
    return None


def _stub_slots(kext: Kext) -> dict[int, int]:
    """{word index: GOT slot} for each BL to one of the kext's __stubs (adrp x16; ldr x16, [x16, #o]; br x16) and each
    ADRP + LDR (unsigned offset) of a slot of its own __got."""
    sections = {t['name']: t for s in kext.kc.ksegments(kext.bundle) for t in s['sections']}
    stubs, got = sections.get('__stubs'), sections.get('__got')
    if not stubs or not got:
        return {}
    by_stub = {}
    for a in range(stubs['addr'], stubs['addr'] + stubs['size'] - 11, 12):
        w0, w1, _ = struct.unpack('<3I', kext.kc.read(a, 12))
        if w0 & 0x9f00001f == 0x90000010 and w1 & 0xffc003ff == 0xf9400210:
            page = (a & ~0xfff) + (signed(((w0 >> 29) & 3) | (((w0 >> 5) & 0x7ffff) << 2), 21) << 12)
            by_stub[a] = page + ((w1 >> 10) & 0xfff) * 8
    out = {}
    for i, w in enumerate(kext.words):
        if w & 0xfc000000 == 0x94000000:
            target = kext.start + 4 * i + 4 * signed(w & 0x3ffffff, 26)
            if target in by_stub:
                out[i] = by_stub[target]
        elif w & 0x9f000000 == 0x90000000:
            r = kext.reference(i)
            if r and r[1] is None and got['addr'] <= r[0] < got['addr'] + got['size']:
                out[i] = r[0]
    return out


def importer_rule(d, k, kexts, v, t, importer, twin):
    """The stage donor (`importer`) calls or loads `v` through its own GOT; every such site, re-found by masked match
    (12+1+12, else 24+1+24) in the donor's iOS 17 twin, calls or loads a GOT slot holding `t`. Returns (agreeing sites,
    total sites), or None when a re-found site reaches a slot holding anything else."""
    key = ('importer', importer, twin)
    if key not in kexts:
        old, new = Kext(d, importer), Kext(k, twin)
        kexts[key] = (old, new, _stub_slots(old), _stub_slots(new))
    old, new, mine, theirs = kexts[key]
    agree = total = 0
    for i, slot in mine.items():
        if struct.unpack('<Q', d.read(slot, 8))[0] != v:
            continue
        total += 1
        for before, after in ((12, 12), (24, 24)):
            pattern, at = old.window(i, before, after)
            hits = new.find(pattern)
            if len(hits) == 1:
                break
        if len(hits) != 1:
            continue
        j = new.index(hits[0]) + at
        if j not in theirs or struct.unpack('<Q', k.read(theirs[j], 8))[0] != t:
            return None
        agree += 1
    return agree, total


def order_rule(d, k, kexts, v, t, proven):
    """Code only: t is the only place in the kext whose first 9 instructions match v's (masked) strictly between the
    iOS 17 addresses of the nearest proven bindings below and above v in the same kext (the linker keeps function
    order); both neighbours must exist."""
    bundle, seg = owner(owner_ranges(d), v)
    if seg != '__TEXT_EXEC' or owner(owner_ranges(k), t) != (bundle, seg):
        return None
    if bundle not in kexts:
        kexts[bundle] = (Kext(d, bundle), Kext(k, bundle))
    old, new = kexts[bundle]
    same = sorted((a, b) for a, b in proven.items() if a != v and old.index(a) is not None and new.index(b) is not None)
    below = [p for p in same if p[0] < v]
    above = [p for p in same if p[0] > v]
    if not below or not above or not below[-1][1] < t < above[0][1]:
        return None
    (lo, lo2), (hi, hi2) = below[-1], above[0]
    pattern, _ = old.window(old.index(v), 0, 8)
    hits = [h for h in new.find(pattern) if lo2 < h < hi2]
    if hits != [t]:
        return None
    return f'only masked 9-instruction match between the proven neighbours {lo:#x}->{lo2:#x} and {hi:#x}->{hi2:#x}'


def slot_pointers(k, stage):
    """{word VA: (owning kext, target)} for every pointer of the iOS 17 kernel outside the stage's slot into it."""
    segs = [s for s in k.ksegments(stage['slot']) if s['size']]
    inside = lambda a: any(s['addr'] <= a < s['addr'] + s['size'] for s in segs)
    ranges, (base, offsets) = owner_ranges(k), relocations(k)
    out = {}
    for off in offsets:
        a = base + off
        v = struct.unpack('<Q', k.read(a, 8))[0]
        if not inside(a) and inside(v):
            out[a] = (owner(ranges, a)[0], v)
    return out


def counterpart_word(d, k, bundle, word, donor_bundle, known):
    """The donor kernel's word in the same kext that imports from `donor_bundle` and whose neighbours (4 each side)
    map to the iOS 17 word's neighbours by exported name: (donor word, donor target, agreeing neighbours), or None
    unless exactly one candidate agrees on at least two neighbours and disagrees on none."""
    segs = [s for s in d.ksegments(donor_bundle) if s['size']]
    inside = lambda a: any(s['addr'] <= a < s['addr'] + s['size'] for s in segs)
    found = []
    for seg in d.ksegments(bundle):
        if seg['name'] not in ('__DATA', '__DATA_CONST') or not seg['size']:
            continue
        blob = d.read(seg['addr'], seg['size'])
        for at in range(0, len(blob) - 7, 8):
            if not inside(struct.unpack_from('<Q', blob, at)[0]):
                continue
            s = seg['addr'] + at
            agree = disagree = 0
            for j in (-4, -3, -2, -1, 1, 2, 3, 4):
                try:
                    a = struct.unpack('<Q', d.read(s + 8 * j, 8))[0]
                    b = struct.unpack('<Q', k.read(word + 8 * j, 8))[0]
                except ValueError:
                    continue
                want = known(a)
                if want is None:
                    continue
                agree, disagree = (agree + 1, disagree) if want == b else (agree, disagree + 1)
            if agree >= 2 and not disagree:
                found.append((s, struct.unpack_from('<Q', blob, at)[0], agree))
    return found[0] if len(found) == 1 else None


def branch_lookalikes(k, slot):
    """Words in other kexts' code that decode as B/BL into the slot. The engine refuses a direct branch into a
    replaced kext; such a word is accepted (listed with its bytes) only if it cannot be an instruction that runs: no
    direct branch lands on it, the instruction before it never falls through (BR/RET/B), and the address it would
    branch to is not a branch target inside the slot kext."""
    from plusra1n.kernel_transplant import branch_targets
    segs = [s for s in k.ksegments(slot) if s['size']]
    inside = lambda a: any(s['addr'] <= a < s['addr'] + s['size'] for s in segs)
    code = next(s for s in segs if s['name'] == '__TEXT_EXEC')
    slot_targets = branch_targets(k.read(code['addr'], code['size']), code['addr'])
    found, problems = {}, []
    for name, entry in k.kexts.items():
        if name == slot or not entry.get('_PrelinkExecutableLoadAddr'):
            continue
        for seg in k.ksegments(name):
            if seg['name'] != '__TEXT_EXEC' or not seg['size']:
                continue
            raw = k.read(seg['addr'], seg['size'])
            hits = []
            for i in range(4, len(raw) - 3, 4):
                w = struct.unpack_from('<I', raw, i)[0]
                if w & 0x7c000000 == 0x14000000 and inside(seg['addr'] + i + 4 * signed(w & 0x3ffffff, 26)):
                    hits.append(i)
            if not hits:
                continue
            landing = branch_targets(raw, seg['addr'])
            mapped = [(s['addr'], s['addr'] + s['vmsize']) for s in k.segments if s['vmsize']]
            wild = 0
            for i in range(0, len(raw) - 3, 4):
                w = struct.unpack_from('<I', raw, i)[0]
                t = seg['addr'] + i + 4 * signed(w & 0x3ffffff, 26)
                wild += w & 0x7c000000 == 0x14000000 and not any(a <= t < b for a, b in mapped)
            for i in hits:
                va, w = seg['addr'] + i, struct.unpack_from('<I', raw, i)[0]
                before = struct.unpack_from('<I', raw, i - 4)[0]
                target = va + 4 * signed(w & 0x3ffffff, 26)
                stops = before & 0xfffffc1f in (0xd61f0000, 0xd65f0000) or before & 0xfc000000 == 0x14000000
                if va in landing or not stops or target in slot_targets:
                    problems.append(f'{va:#x} ({name}): a direct branch into {slot} that may run')
                    continue
                found[f'{va:#x}'] = {'kext': name, 'bytes': k.read(va, 8).hex(),
                                     'why': f'{name.rsplit(".", 1)[-1]} code: decodes as B to {target:#x} inside '
                                            f'{slot.rsplit(".", 1)[-1]}, which no branch there lands on; the instruction '
                                            'before it never falls through and no direct branch lands on it: data in '
                                            f'code ({wild} other B/BL-looking words of this kext point outside the kernel)'}
    return found, problems


def derive_dependents(d, k, stage, kexts, known):
    """Fill a same_bundle stage's rebind words and its evicted kexts' segments/stale pointer counts; returns problems."""
    problems = []
    pointers = slot_pointers(k, stage)
    evict = stage.get('evict') or {}
    for name, row in evict.items():
        row['segments'] = slot_segments(k, name)
        row['stale_pointers'] = sum(1 for who, _ in pointers.values() if who == name)
    rebind = {}
    for word, (who, target) in sorted(pointers.items()):
        if who in evict:
            continue
        seed = (stage.get('rebind_seeds') or {}).get(f'{word:#x}')
        if seed is not None:
            # A dependent the donor kernel lacks (no counterpart word to compare): the hand seed is accepted only with
            # the same independent code/data evidence as a binding.
            why = evidence(d, k, kexts, int(seed, 16), target)
            if why is None:
                problems.append(f'{word:#x} ({who}): rebind seed {seed} -> {target:#x} has no evidence')
                continue
            short = who.rsplit('.', 1)[-1]
            rebind[f'{word:#x}'] = {'kext': who, 'old': f'{target:#x}', 'donor': seed,
                                    'why': f'{short} imports it (no counterpart kext in the donor kernel; hand seed); {why}'}
            continue
        hit = counterpart_word(d, k, who, word, stage['donor'], known) if who in d.kexts else None
        if hit is None:
            problems.append(f'{word:#x} ({who}): no unique counterpart word in the donor kernel')
            continue
        donor_word, donor_target, agree = hit
        why = evidence(d, k, kexts, donor_target, target)
        if why is None:
            problems.append(f'{word:#x} ({who}): {donor_target:#x} -> {target:#x} has no evidence')
            continue
        short = who.rsplit('.', 1)[-1]
        rebind[f'{word:#x}'] = {'kext': who, 'old': f'{target:#x}', 'donor': f'{donor_target:#x}',
                                'why': f'{short} imports it; its donor counterpart {donor_word:#x} (same kext, {agree} '
                                       f'neighbouring import slots map by name) holds {donor_target:#x}; {why}'}
    stage['non_instruction_words'], more = branch_lookalikes(k, stage['slot'])
    problems += more
    dependents = {n for n, e in k.kexts.items() if stage['slot'] in e.get('OSBundleLibraries', {})}
    owners = {row['kext'] for row in rebind.values()}
    if dependents - owners - set(evict):
        problems.append(f'dependents neither rebound nor evicted: {sorted(dependents - owners - set(evict))}')
    stage['rebind'] = rebind
    return problems


def derive(d, k, seeds, profile):
    """Fill each stage's slot_segments and bindings; returns {stage id: [unresolved donor VAs]}."""
    from plusra1n.kernel_transplant import fast_symbols
    kexts, earlier, unresolved, proven = {}, {}, {}, {}
    seeds = {**seeds, **KNOWN_CORRECTIONS, **HAND_SEEDS}
    _, donor_names = fast_symbols(d)
    names, _ = fast_symbols(k)
    for stage in profile['stages']:
        stage['slot_segments'] = slot_segments(k, stage['slot'])
        if stage.get('same_bundle'):
            def by_name(value):
                hits = {names[n] for n in donor_names.get(value, []) if n in names}
                return hits.pop() if len(hits) == 1 else None
            problems = derive_dependents(d, k, stage, kexts, by_name)
            if problems:
                unresolved.setdefault(stage['id'] + ' dependents', []).extend(problems)
        elif stage.get('order_evidence'):
            # a slot replaced by another bundle can still be the target of data words that decode as B/BL (G3)
            words, problems = branch_lookalikes(k, stage['slot'])
            if problems:
                unresolved.setdefault(stage['id'] + ' dependents', []).extend(problems)
            if words:
                stage['non_instruction_words'] = words
        bindings, missing = {}, []
        for v, slots in sorted(private_targets(d, k, stage['donor']).items()):
            bundle, seg = owner(owner_ranges(d), v)
            if bundle in earlier:
                base = next(s['addr'] for s in d.ksegments(bundle) if s['name'] == seg)
                bindings[f'{v:#x}'] = {'stage': earlier[bundle], 'why': f'inside {bundle.rsplit(".", 1)[-1]} {seg}+'
                                       f'{v - base:#x}, which stage {earlier[bundle]} transplants; resolved from its placement'}
                continue
            t = seeds.get(v)
            why = evidence(d, k, kexts, v, t) if t is not None else None
            if why is None:
                missing.append(v)
                continue
            bindings[f'{v:#x}'] = {'target': f'{t:#x}', 'why': why}
            proven[v] = t
        # Second pass: what only the import neighbourhood proves (exports by name, plus bindings proven above).
        twin = (stage['donor'], stage['twin']) if stage.get('twin') else None

        def known(value):
            if value in proven:
                return proven[value]
            hits = {names[n] for n in donor_names.get(value, []) if n in names}
            return hits.pop() if len(hits) == 1 else None
        for v in list(missing):
            t = seeds.get(v)
            where = owner(owner_ranges(d), v)
            if t is None or owner(owner_ranges(k), t) != where:
                continue
            why = neighbour_rule(d, k, v, t, known, twin)
            if why:
                bindings[f'{v:#x}'] = {'target': f'{t:#x}', 'why': f"{where[0].rsplit('.', 1)[-1]} {where[1]}: {why}"}
                proven[v] = t
                missing.remove(v)
        # Third pass, opt-in per stage ("order_evidence": true; the GPU stack): the donor's own call sites re-found in
        # its iOS 17 twin (>= 2 agreeing, none disagreeing), or one agreeing call site plus the function-order rule.
        twin_kext = stage['slot'] if stage.get('same_bundle') else stage.get('twin')
        progress = bool(stage.get('order_evidence')) and twin_kext in k.kexts
        while progress:
            progress = False
            for v in list(missing):
                t = seeds.get(v)
                where = owner(owner_ranges(d), v)
                if t is None or owner(owner_ranges(k), t) != where:
                    continue
                sites = importer_rule(d, k, kexts, v, t, stage['donor'], twin_kext)
                if not sites or not sites[0]:
                    continue
                agree, total = sites
                short = stage['donor'].rsplit('.', 1)[-1]
                calls = (f'{agree} of {total} {short} call sites re-found by masked match in its iOS 17 twin all reach a '
                         'GOT slot holding it')
                order = order_rule(d, k, kexts, v, t, proven)
                if agree < 2 and not order:
                    continue
                why = f"{where[0].rsplit('.', 1)[-1]} {where[1]}: {calls}" + (f'; {order}' if order else '')
                bindings[f'{v:#x}'] = {'target': f'{t:#x}', 'why': why}
                proven[v] = t
                missing.remove(v)
                progress = True
        stage['bindings'] = dict(sorted(bindings.items()))
        unresolved[stage['id']] = missing
        earlier[stage['donor']] = stage['id']
    return unresolved


def main(argv):
    check = '--check' in argv
    argv = [a for a in argv if a != '--check']
    d, k = KC(argv[0]), KC(argv[1])
    source = json.loads(Path(argv[2]).read_text())
    # a seeds file ({"mapped": ...}), or a profile that carries its own seeds ({"seeds": {"mapped": ...}}, gpu-rehost.json)
    seeds = {int(a, 16): int(b, 16) for a, b in (source.get('mapped') or source['seeds']['mapped']).items()}
    path = Path(argv[3])
    original = json.loads(path.read_text())
    profile = json.loads(path.read_text())
    unresolved = derive(d, k, seeds, profile)
    for sid, missing in unresolved.items():
        print(f'{sid}: unresolved {len(missing)}: {", ".join(v if isinstance(v, str) else f"{v:#x}" for v in missing)}')
    complete = not any(unresolved.values())
    if check:
        same = original == profile
        print('profile matches the derivation' if same else 'profile DIFFERS from the derivation')
        return 0 if same and complete else 1
    path.write_text(json.dumps(profile, indent=1) + '\n')
    return 0 if complete else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
