"""Research: carry a transplant bindings profile from one A9 iPad target build to the next (16.1 -> 16.7.16).
Read-only on both kernels. First, an address whose symbol (LC_SYMTAB or prelink symbols) exists exactly once in
the new build maps to it. Every other target-side address in the profile (bindings values, private virtual targets,
--extra VAs) is re-found in the new kernel, never by address arithmetic alone:
* code: unique masked match of the function's first 17 instructions in the same kext (port_sites.find_site);
  if ambiguous or not found, 33 then 9 instructions; a remaining ambiguity is settled only when the shift of the
  nearest unique matches on BOTH sides in the same kext predicts exactly one candidate;
* data: same owner segment and offset, only if that segment has the same size in both builds.
* otherwise (private data, short look-alike functions): by reference. Every instruction in the same kext that
  references the old address (ADRP+ADD/LDR, or B/BL) is re-found by a unique 17-instruction masked match; the
  address its counterpart references in the new build is read back. All re-found references must agree.
* otherwise, inside a structure (vtable slot, data member): from the nearest lower address A in the same segment
  that maps by reference, T' = A' + (T - A), accepted only if every 8-byte word in [A, T + 8) has the same kind in
  both builds (zero / pointer into the kext's own code / other pointer / small value) and, for code targets, the
  word at a pointer slot is read from the new structure.
* code with no code references: through a pointer slot that maps by the structure rule.
* code: a masked candidate (9 or 5 instructions) whose references in its first 16 instructions (data via
  ADRP pairs, B/BL targets) equal the mapped counterparts of the old function's references, if exactly one does;
* code: old targets that share the same candidate set of the same size map by order (a run of identical helpers);
* code: the first function of the kext's __TEXT_EXEC maps to the new first function if 7 instructions match;
* code: a run of adjacent unmapped targets (each at most 16 bytes after the previous) matched as ONE masked block
  from the first target up to the last one (whose own body may have changed), unique between the mapped
  neighbours;
* last, for code: function order within a kext is kept by the linker, so exactly one masked candidate may lie
  strictly between the new addresses of the nearest mapped functions below and above it.
Anything else fails and is listed. Donor-side addresses are untouched.
usage: PYTHONPATH=src:tools python3 tools/rechain_bindings.py OLD.raw NEW.raw IN.json OUT.json [--extra VA ...]"""
import bisect
import json
import sys

from plusra1n.kc import KC
from plusra1n.kernel_transplant import owner_ranges, owner
from port_sites import find_site


def segment(k, bundle, name):
    segs = k.segments if bundle == 'XNU' else k.ksegments(bundle)
    found = [s for s in segs if s['name'] == name]
    return found[0] if len(found) == 1 else None


def segment_of(k, bundle, va):
    for s in (k.segments if bundle == 'XNU' else k.ksegments(bundle)):
        if s['addr'] <= va < s['addr'] + s['size']:
            return s
    return None


def decode_refs(k, start, blob):
    """{referenced VA: [pc, ...]} for ADRP+ADD/LDR pairs and B/BL in one code blob."""
    import struct
    from plusra1n.kernel_base import signed
    n = len(blob) // 4; ws = struct.unpack_from(f'<{n}I', blob); refs = {}
    for j, w in enumerate(ws):
        pc = start + 4 * j
        if w & 0x7c000000 == 0x14000000:
            refs.setdefault(pc + 4 * signed(w & 0x3ffffff, 26), []).append(pc); continue
        if w & 0x9f000000 != 0x90000000:
            continue
        page = (pc & ~4095) + (signed(((w >> 29) & 3) | (((w >> 5) & 0x7ffff) << 2), 21) << 12); rd = w & 31
        for d in range(1, 5):
            if j + d >= n:
                break
            v = ws[j + d]
            if (v >> 5) & 31 != rd:
                continue
            if v & 0xffc00000 == 0x91000000:
                refs.setdefault(page + ((v >> 10) & 4095), []).append(pc); break
            if v & 0x3b000000 == 0x39000000 and (v >> 22) & 3 == 1:          # LDR (unsigned imm), any size
                refs.setdefault(page + ((v >> 10) & 4095) * (1 << (v >> 30)), []).append(pc); break
    return refs


def by_reference(old, new, bundle, va, cache):
    from port_sites import text_exec
    if bundle not in cache:
        oa, ob = text_exec(old, bundle); na, nb = text_exec(new, bundle)
        cache[bundle] = (decode_refs(old, oa, ob), decode_refs(new, na, nb))
    orefs, nrefs = cache[bundle]
    nback = {pc: t for t, pcs in nrefs.items() for pc in pcs}
    seen = set()
    for pc in orefs.get(va, []):
        st, where, _ = find_site(old, new, bundle, pc, before=8, after=8)
        if st == 'FOUND' and where in nback:
            seen.add(nback[where])
    return seen, len(orefs.get(va, []))


def pointer_refs(k):
    from plusra1n.kernel_chestnut import relocations
    import struct
    base, fix = relocations(k); out = {}
    for f in fix:
        loc = base + f
        out.setdefault(struct.unpack('<Q', k.read(loc, 8))[0], []).append(loc)
    return out


def kind(k, bundle, value):
    if value == 0:
        return 0
    if value < 1 << 32:
        return 'small'
    code = [s for s in (k.segments if bundle == 'XNU' else k.ksegments(bundle)) if s['name'] == '__TEXT_EXEC'][0]
    return 'own-code' if code['addr'] <= value < code['addr'] + code['size'] else 'pointer'


def by_structure(old, new, bundle, va, cache, R):
    import struct
    seg = segment_of(old, bundle, va)
    if seg is None or seg['name'] == '__TEXT_EXEC':
        return None
    orefs = cache[bundle][0]
    anchors = sorted((a for a in orefs if seg['addr'] <= a <= va and va - a <= 0x2000), reverse=True)
    for a in anchors:
        seen, _ = by_reference(old, new, bundle, a, cache)
        if len(seen) != 1:
            continue
        a2 = seen.pop(); t2 = a2 + va - a
        ok = all(kind(old, bundle, struct.unpack('<Q', old.read(a + o, 8))[0]) ==
                 kind(new, bundle, struct.unpack('<Q', new.read(a2 + o, 8))[0]) for o in range(0, va - a + 8, 8))
        if ok:
            return t2, a, a2
    return None


def main():
    old, new = KC(sys.argv[1]), KC(sys.argv[2]); profile = json.load(open(sys.argv[3])); out = sys.argv[4]
    extra = [int(x, 16) for x in sys.argv[sys.argv.index('--extra') + 1:]] if '--extra' in sys.argv else []
    vas = sorted({int(v, 16) for key in ('bindings', 'private_virtual_targets') for v in profile.get(key, {}).values()} | set(extra))
    R = owner_ranges(old)
    mapped, how, pending, failed = {}, {}, [], []
    from plusra1n.kernel_transplant import fast_symbols as _fs
    _on, _ob = _fs(old); _nn, _nb = _fs(new)
    for va in list(vas):
        names = _ob.get(va, [])
        hits = {_nn[n] for n in names if n in _nn}
        if names and len(hits) == 1:
            mapped[va] = hits.pop(); how[va] = f'symbol: {names[0][:80]}'
    for va in vas:
        if va in mapped:
            continue
        bundle = owner(R, va)[0]
        seg = segment_of(old, bundle, va)
        if seg is None:
            failed.append((va, bundle, 'no owner segment')); continue
        if seg['name'] != '__TEXT_EXEC':
            ns = segment(new, bundle, seg['name'])
            if ns and ns['size'] == seg['size']:
                mapped[va] = ns['addr'] + va - seg['addr']; how[va] = f'data: same offset in {bundle} {seg["name"]} (equal size)'
            else:
                failed.append((va, bundle, f'{seg["name"]} size {seg["size"]:#x} -> {ns["size"] if ns else None}'))
            continue
        for after in (16, 32, 8):
            st, where, detail = find_site(old, new, bundle, va, before=0, after=after)
            if st == 'FOUND':
                mapped[va] = where; how[va] = f'code: unique masked match, {after + 1} instructions ({detail})'; break
        else:
            st, where, _ = find_site(old, new, bundle, va, before=0, after=16)
            if st != 'AMBIGUOUS':
                st, where, _ = find_site(old, new, bundle, va, before=0, after=8)
            pending.append((va, bundle, where if st == 'AMBIGUOUS' else []))
    for va, bundle, candidates in pending:
        same = sorted((a, mapped[a] - a) for a in mapped if owner(R, a)[0] == bundle and how[a].startswith('code'))
        keys = [a for a, _ in same]; i = bisect.bisect(keys, va)
        lo, hi = (same[i - 1][1] if i else None), (same[i][1] if i < len(same) else None)
        pick = [c for c in candidates if c - va == lo == hi]
        if candidates and len(pick) == 1:
            mapped[va] = pick[0]; how[va] = f'code: {len(candidates)} masked candidates; neighbour shift {lo:+#x} on both sides picks one'
        else:
            failed.append((va, bundle, f'{len(candidates)} candidates; neighbour shifts {lo} / {hi}'))
    cache, still = {}, []
    for va, bundle, why in failed:
        if bundle == 'XNU' or why == 'no owner segment':
            still.append((va, bundle, why)); continue
        seen, total = by_reference(old, new, bundle, va, cache)
        if len(seen) == 1:
            mapped[va] = seen.pop(); how[va] = f'by reference: re-found references in {bundle} agree ({total} in the old build)'
        else:
            still.append((va, bundle, f'{why}; references: {total} old, new targets {sorted(hex(x) for x in seen)}'))
    failed, still = still, []
    optrs = None
    for va, bundle, why in failed:
        if bundle == 'XNU' or why == 'no owner segment':
            still.append((va, bundle, why)); continue
        got = by_structure(old, new, bundle, va, cache, R)
        if got:
            mapped[va] = got[0]; how[va] = f'structure: anchor {got[1]:#x} -> {got[2]:#x} (by reference), same word kinds'
            continue
        if segment_of(old, bundle, va)['name'] == '__TEXT_EXEC':
            optrs = optrs or pointer_refs(old)
            import struct
            news = set()
            for loc in optrs.get(va, []):
                lb = owner(R, loc)[0]
                if lb != bundle:
                    continue
                g = by_structure(old, new, bundle, loc, cache, R)
                if g:
                    news.add(struct.unpack('<Q', new.read(g[0], 8))[0])
            st, cands, _ = find_site(old, new, bundle, va, before=0, after=8)
            cands = [cands] if st == 'FOUND' else cands
            if len(news) == 1 and news <= set(cands):
                mapped[va] = news.pop(); how[va] = 'code via pointer slots mapped by structure, agreeing with a masked candidate'
                continue
            if len(news) == 1 and not cands:
                # Recompiled in the new build: bound to whatever now fills the same structure-verified slot, which is
                # exactly what a native caller gets through virtual dispatch. Listed separately for review.
                mapped[va] = news.pop(); how[va] = 'recompiled: the method in the same structure-verified pointer slot'
                continue
            why += f'; pointer slots -> {sorted(hex(x) for x in news)}'
        if segment_of(old, bundle, va)['name'] == '__TEXT_EXEC':
            st, cands, _ = find_site(old, new, bundle, va, before=0, after=8)
            cands = [cands] if st == 'FOUND' else cands
            code = sorted((a, mapped[a]) for a in mapped if owner(R, a)[0] == bundle and segment_of(old, bundle, a)['name'] == '__TEXT_EXEC')
            below = [n for a, n in code if a < va]; above = [n for a, n in code if a > va]
            lo, hi = (below[-1] if below else 0), (above[0] if above else 1 << 64)
            between = [c for c in cands if lo < c < hi]
            if below and above and len(between) == 1:
                mapped[va] = between[0]; how[va] = f'code: only masked candidate between mapped neighbours {lo:#x} and {hi:#x}'
                continue
            why += f'; order rule: {len(between)} of {len(cands)} candidates between neighbours'
        still.append((va, bundle, why))
    failed, still = still, []
    import struct
    from port_sites import text_exec
    def refs_of(k, va):
        return decode_refs(k, va, k.read(va, 64))
    from plusra1n.kernel_transplant import fast_symbols
    import derive_base_sites as D
    onames, oby = fast_symbols(old); nnames, nby = fast_symbols(new)
    def stub_value(k, x):
        g = D.stub_got(k, x)
        return struct.unpack('<Q', k.read(g, 8))[0] if g else None
    def counterpart(bundle, x):
        if x in mapped:
            return mapped[x]
        b = owner(R, x)[0]
        seg = segment_of(old, b, x) if b != 'XNU' else None
        if seg is not None and seg['name'] != '__TEXT_EXEC':
            if b not in cache:
                by_reference(old, new, b, x, cache)
            g = by_structure(old, new, b, x, cache, R)
            return g[0] if g else None
        fv = stub_value(old, x)
        if fv is not None and b != 'XNU':
            names = [n for n in oby.get(fv, []) if n in nnames]
            want = {nnames[n] for n in names} if names else ({mapped[fv]} if fv in mapped else set())
            if len(want) == 1:
                code = [sg for sg in new.ksegments(b) if sg['name'] == '__TEXT_EXEC'][0]
                stubs = [pc for pc in range(code['addr'], code['addr'] + code['size'] - 8, 4)
                         if new.read(pc + 8, 4) == bytes.fromhex('00021fd6') and stub_value(new, pc) in want]
                return stubs[0] if len(stubs) == 1 else None
            return None
        try:
            st, w, _ = find_site(old, new, b, x, before=0, after=16)
        except AssertionError:
            return None
        return w if st == 'FOUND' else None
    groups = {}
    for va, bundle, why in failed:
        seg = segment_of(old, bundle, va)
        if bundle == 'XNU' or seg is None or seg['name'] != '__TEXT_EXEC':
            still.append((va, bundle, why)); continue
        cands = set()
        for after in (8, 4):
            st, c, _ = find_site(old, new, bundle, va, before=0, after=after)
            cands |= {c} if st == 'FOUND' else set(c)
        want = {}
        for target, pcs in refs_of(old, va).items():
            for pc in pcs:
                cp = counterpart(bundle, target)
                if cp is not None:
                    want[pc - va] = cp
        good = [c for c in sorted(cands) if want and all(any(pc - c == off for pc in refs_of(new, c).get(t, [])) for off, t in want.items())]
        if len(good) == 1:
            mapped[va] = good[0]; how[va] = f'code: only candidate whose {len(want)} mapped references agree'; continue
        oa, _ = text_exec(old, bundle); na, _ = text_exec(new, bundle)
        if va == oa and old.read(va, 28) == new.read(na, 28):
            mapped[va] = na; how[va] = 'code: first function of the kext, 7 identical instructions'; continue
        groups.setdefault(tuple(sorted(cands)), []).append((va, bundle, why))
    for cands, members in groups.items():
        if len(cands) == len(members) > 1:
            for (va, bundle, why), c in zip(sorted(members), cands):
                mapped[va] = c; how[va] = f'code: run of {len(cands)} identical helpers mapped by order'
        else:
            still += members
    failed, still = sorted(still), []
    i = 0
    while i < len(failed):
        run = [failed[i]]
        while i + len(run) < len(failed) and failed[i + len(run)][1] == run[0][1] and \
                0 < failed[i + len(run)][0] - run[-1][0] <= 16:
            run.append(failed[i + len(run)])
        va0, bundle = run[0][0], run[0][1]
        seg = segment_of(old, bundle, va0) if bundle != 'XNU' else None
        if len(run) > 1 and seg is not None and seg['name'] == '__TEXT_EXEC':
            span = (run[-1][0] - va0) // 4 - 1                      # through the word before the last target
            st, c, _ = find_site(old, new, bundle, va0, before=0, after=span)
            cands = [c] if st == 'FOUND' else c
            code = sorted((a, mapped[a]) for a in mapped if owner(R, a)[0] == bundle)
            below = [n for a, n in code if a < va0]; above = [n for a, n in code if a > run[-1][0]]
            between = [x for x in cands if below and above and below[-1] < x < above[0]]
            if len(between) == 1:
                for va, _, _ in run:
                    mapped[va] = between[0] + va - va0
                    how[va] = f'code: run of {len(run)} adjacent targets matched as one {span + 1}-instruction block between mapped neighbours'
                i += len(run); continue
        still.append(run[0]); i += 1
    failed = still
    for va, bundle, why in failed:
        print(f'UNMAPPED {va:#x} {bundle}: {why}')
    result = json.loads(json.dumps(profile))
    for key in ('bindings', 'private_virtual_targets'):
        if key in result:
            result[key] = {a: (hex(mapped[int(b, 16)]) if int(b, 16) in mapped else None) for a, b in result[key].items()}
    result['scope'] = profile.get('scope', '') + ' Target side carried to the new build by tools/rechain_bindings.py.'
    result['rechain'] = {hex(a): {'new': hex(mapped[a]), 'how': how[a]} for a in sorted(mapped)}
    result['rechain_unmapped'] = [{'old': hex(a), 'owner': b, 'why': w} for a, b, w in failed]
    open(out, 'w').write(json.dumps(result, indent=2) + '\n')
    kinds = {}
    for h in how.values():
        k = h.split(';')[0].split(',')[0]; kinds[k] = kinds.get(k, 0) + 1
    print(f'{len(mapped)}/{len(vas)} mapped {kinds}; {len(failed)} unmapped -> {out}')


if __name__ == '__main__':
    main()
