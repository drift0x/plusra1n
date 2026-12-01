"""Research: what a donor kext points at outside itself, and what still needs binding.

Read-only. Walks every KASLR-relocated pointer inside the donor kext's segments
(the same set kernel_d2333.apply rewrites) and classifies its target:

* internal      - inside the donor itself (moves with it)
* export        - an exported symbol that also exists by name in the target kernel
* private       - anything else (unexported function, vtable, metaclass, data);
                  these are what d2333-bindings.json maps by hand for DS2

For private targets it reports the owning kext and the nearest symbol, so each one
can be matched to the target kernel and reviewed. Also counts ADRP forms and any
direct branch or literal that leaves the donor's code (DS2 refuses those).

usage: PYTHONPATH=src:tools python3 tools/transplant_imports.py DONOR.raw TARGET.raw KEXT [--json out]
"""
import bisect
import collections
import json
import struct
import sys

from plusra1n.kc import KC
from plusra1n.kernel_chestnut import relocations, symbols, signed

PARTS = ['__TEXT', '__TEXT_EXEC', '__DATA', '__DATA_CONST']


def owners(k):
    ranges = sorted((s['addr'], s['addr'] + s['size'], n, s['name'])
                    for n, e in k.kexts.items() if e.get('_PrelinkExecutableLoadAddr')
                    for s in k.ksegments(n) if s['size'])
    starts = [r[0] for r in ranges]

    def find(va):
        i = bisect.bisect_right(starts, va) - 1
        if i >= 0 and ranges[i][0] <= va < ranges[i][1]:
            return ranges[i][2], ranges[i][3]
        return 'XNU', next((s['name'] for s in k.segments if s['addr'] <= va < s['addr'] + s['size']), '?')
    return find


def nearest(byaddr, sorted_addrs, va):
    i = bisect.bisect_right(sorted_addrs, va) - 1
    if i < 0:
        return None
    a = sorted_addrs[i]
    return f'{byaddr[a][0]}+{va - a:#x}'


def main():
    d, t, name = KC(sys.argv[1]), KC(sys.argv[2]), sys.argv[3]
    segs = {s['name']: s for s in d.ksegments(name)}
    inside = lambda va: any(segs[n]['addr'] <= va < segs[n]['addr'] + segs[n]['size'] for n in PARTS if n in segs)
    db, dr = relocations(d)
    dn, da = symbols(d)
    tn, _ = symbols(t)
    addrs = sorted(da)
    find = owners(d)
    kinds = collections.Counter()
    private = {}
    for off in dr:
        slot = db + off
        if not inside(slot):
            continue
        target = struct.unpack('<Q', d.read(slot, 8))[0]
        if inside(target):
            kinds['internal'] += 1
            continue
        names = [n for n in da.get(target, []) if n in tn]
        if names:
            kinds['export'] += 1
            continue
        kinds['private'] += 1
        row = private.setdefault(hex(target), {'owner': '/'.join(find(target)), 'symbol': nearest(da, addrs, target),
                                               'exact_names': da.get(target, []), 'slots': 0})
        row['slots'] += 1
    code = segs['__TEXT_EXEC']
    raw = d.read(code['addr'], code['size'])
    forms = collections.Counter()
    for i in range(0, len(raw), 4):
        pc, w = code['addr'] + i, struct.unpack_from('<I', raw, i)[0]
        if w & 0x9f000000 == 0x90000000:
            forms['adrp'] += 1
        elif w & 0x7c000000 == 0x14000000:
            target = pc + signed(w & 0x3ffffff, 26) * 4
            if not code['addr'] <= target < code['addr'] + code['size']:
                forms['EXTERNAL direct branch'] += 1
        elif w & 0x3b000000 == 0x18000000:
            target = pc + signed((w >> 5) & 0x7ffff, 19) * 4
            if not inside(target):
                forms['EXTERNAL literal'] += 1
    by_owner = collections.Counter(r['owner'] for r in private.values())
    print(f'{name}: sizes', {n: segs[n]['size'] for n in PARTS if n in segs})
    print('relocated pointers:', dict(kinds), '| distinct private targets:', len(private))
    print('code forms:', dict(forms))
    print('private targets by owner:')
    for owner, count in by_owner.most_common():
        print(f'  {count:4}  {owner}')
    if len(sys.argv) > 5 and sys.argv[4] == '--json':
        open(sys.argv[5], 'w').write(json.dumps({'kinds': kinds, 'private': private}, indent=1, default=dict) + '\n')


if __name__ == '__main__':
    main()
