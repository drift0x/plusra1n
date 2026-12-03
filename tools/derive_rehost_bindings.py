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
  - vtable (or its 16-byte header): its first method pointers map one-to-one by the code rule, none disagrees.
  A seed with no evidence, or no seed, is left out and listed as unresolved (the build then refuses the stage).
usage: PYTHONPATH=src:tools python3 tools/derive_rehost_bindings.py DONOR.raw K17.raw core-private-17.json rehost.json
       [--check]   (--check: recompute and compare, write nothing; exit 1 on any difference)"""
import json
import struct
import sys
from pathlib import Path

from plusra1n.kc import KC
from plusra1n.kernel_base import signed
from plusra1n.kernel_rehost import KNOWN_CORRECTIONS, private_targets, slot_segments
from plusra1n.kernel_transplant import owner, owner_ranges
from port_sites import mask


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
            what = 'vtable' if skip == 0 else 'the 16-byte header of a vtable'
            return f'{what}: the first {good} own-kext method slots map one-to-one by masked code match'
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
    why = reference_rule(old, new, v, t) or vtable_rule(old, new, v, t, d, k)
    hint = metaclass_hint(old, new, v, t)
    if why and why.startswith(('vtable', 'the 16-byte header')):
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


def derive(d, k, seeds, profile):
    """Fill each stage's slot_segments and bindings; returns {stage id: [unresolved donor VAs]}."""
    from plusra1n.kernel_transplant import fast_symbols
    kexts, earlier, unresolved, proven = {}, {}, {}, {}
    seeds = {**seeds, **KNOWN_CORRECTIONS}
    _, donor_names = fast_symbols(d)
    names, _ = fast_symbols(k)
    for stage in profile['stages']:
        stage['slot_segments'] = slot_segments(k, stage['slot'])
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
        stage['bindings'] = dict(sorted(bindings.items()))
        unresolved[stage['id']] = missing
        earlier[stage['donor']] = stage['id']
    return unresolved


def main(argv):
    check = '--check' in argv
    argv = [a for a in argv if a != '--check']
    d, k = KC(argv[0]), KC(argv[1])
    seeds = {int(a, 16): int(b, 16) for a, b in json.loads(Path(argv[2]).read_text())['mapped'].items()}
    path = Path(argv[3])
    original = json.loads(path.read_text())
    profile = json.loads(path.read_text())
    unresolved = derive(d, k, seeds, profile)
    for sid, missing in unresolved.items():
        print(f'{sid}: unresolved {len(missing)}: {", ".join(f"{v:#x}" for v in missing)}')
    if check:
        same = original == profile
        print('profile matches the derivation' if same else 'profile DIFFERS from the derivation')
        return 0 if same else 1
    path.write_text(json.dumps(profile, indent=1) + '\n')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
