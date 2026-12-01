"""Research: derive and prove the NT1 (D2255 -> D2365 slot) ABI bindings for N66.

Read-only on all kernels. D2255 (N66 15.8.8) and D2333 (D10 15.6) are sibling
Dialog PMU drivers: all 906 relocated pointers sit at identical segment offsets,
and both have 68 private (unexported) targets. The bindings are chained, and every
hop is checked independently:

  N66 15.8.8 target --pair by slot--> D10 15.6 target
      proved: code = identical masked first 16 instructions; data = same owner
      segment and same offset
  D10 15.6 target --DS2's reviewed d2333-bindings.json--> A10 iPad 16.1 target
  A10 16.1 target --unique masked match in the same kext--> A9 iPad 16.1 target
      ambiguous short functions: the per-kext shift of the unique matches must
      predict one of the candidates; data: same offset, equal segment sizes

The 47 private virtual targets are chained the same way through the three private
base vtables (slot by slot), and the PowerSource callback must be byte-identical
between donor and target. Writes profiles/targets/n66ap-20B82/d2255-bindings.json
and prints the remaining NT1 config values.

usage: PYTHONPATH=src:tools python3 tools/derive_d2255_bindings.py D10_SSHRD.raw A10_INPUT.raw N66.raw A9_INPUT.raw OUT.json
"""
import collections
import json
import struct
import sys

from plusra1n.kc import KC
from plusra1n.kernel_chestnut import relocations, symbols
from port_sites import find_site, mask, text_exec, words
from transplant_imports import owners

PARTS = ['__TEXT', '__TEXT_EXEC', '__DATA', '__DATA_CONST']
DS2 = json.load(open('profiles/d2333-bindings.json'))
D10_VTABLES = [0xfffffff006ce83a0, 0xfffffff006ffba10, 0xfffffff006ce17a8]
D10_CALLBACK, A10_CALLBACK = 0xfffffff005d48510, 0xfffffff005c9b5a0
D10_START_CALL = 0xfffffff006cc30c4


def fail(message):
    sys.exit('FAILED: ' + message)


def slot_rows(k, name, target_names):
    segs = {s['name']: s for s in k.ksegments(name)}
    inside = lambda va: any(segs[n]['addr'] <= va < segs[n]['addr'] + segs[n]['size'] for n in PARTS)
    base, offsets = relocations(k)
    _, byaddr = symbols(k)
    rows = []
    for off in sorted(offsets):
        slot = base + off
        if not inside(slot):
            continue
        target = struct.unpack('<Q', k.read(slot, 8))[0]
        kind = 'internal' if inside(target) else 'export' if any(n in target_names for n in byaddr.get(target, [])) else 'private'
        seg = next(n for n in PARTS if segs[n]['addr'] <= slot < segs[n]['addr'] + segs[n]['size'])
        rows.append((seg, slot - segs[seg]['addr'], kind, target))
    return rows


def main():
    d10, a10, n66, a9 = (KC(p) for p in sys.argv[1:5])
    out_path = sys.argv[5]
    body = lambda k, va, n=16: [mask(x) for x in struct.unpack(f'<{n}I', k.read(va, 4 * n))]
    # 1. pair private targets by slot, prove each pair
    s10 = slot_rows(d10, 'com.apple.driver.AppleD2333PMU', symbols(a10)[0])
    s66 = slot_rows(n66, 'com.apple.driver.AppleD2255PMU', symbols(a9)[0])
    if len(s10) != len(s66) or any(a[:2] != b[:2] for a, b in zip(s10, s66)):
        fail('relocated pointer layout differs')
    pairs, back = {}, collections.defaultdict(set)
    for a, b in zip(s10, s66):
        if a[2] == b[2] == 'private':
            if pairs.setdefault(b[3], a[3]) != a[3]:
                fail('private target pairs inconsistently')
            back[a[3]].add(b[3])
    if len(pairs) != 68 or any(len(v) != 1 for v in back.values()):
        fail(f'expected 68 one-to-one private targets, got {len(pairs)}')
    f10, f66, fa10 = owners(d10), owners(n66), owners(a10)
    for n_t, d_t in pairs.items():
        on, od = f66(n_t), f10(d_t)
        if on != od:
            fail(f'owner differs for {n_t:#x}: {on} vs {od}')
        if on[1] == '__TEXT_EXEC':
            if body(n66, n_t) != body(d10, d_t):
                fail(f'code body differs {n_t:#x} vs {d_t:#x}')
        else:
            sn = next(s for s in n66.ksegments(on[0]) if s['name'] == on[1])
            sd = next(s for s in d10.ksegments(od[0]) if s['name'] == od[1])
            if n_t - sn['addr'] != d_t - sd['addr']:
                fail(f'data offset differs {n_t:#x} vs {d_t:#x}')
    # 2+3. through DS2's bindings, then A10 16.1 -> A9 16.1
    ds2 = {int(a, 16): int(b, 16) for a, b in DS2['bindings'].items()}
    unique, shifts = {}, collections.defaultdict(set)

    def code_match(t10):
        kext, _ = fa10(t10)
        status, where, _ = find_site(a10, a9, kext, t10, before=0, after=24)
        return kext, status, where

    for t10 in list(ds2.values()) + [int(v, 16) for v in DS2['private_virtual_targets'].values()] + [A10_CALLBACK]:
        kext, seg = fa10(t10)
        if seg == '__TEXT_EXEC':
            _, status, where = code_match(t10)
            if status == 'FOUND':
                unique[t10] = where
                shifts[kext].add(where - t10)
    if any(len(v) != 1 for v in shifts.values()):
        fail(f'kext moved non-rigidly: {dict(shifts)}')

    def to_a9(t10):
        kext, seg = fa10(t10)
        if seg != '__TEXT_EXEC':
            s10 = next(s for s in a10.ksegments(kext) if s['name'] == seg)
            s9 = next(s for s in a9.ksegments(kext) if s['name'] == seg)
            if s10['size'] != s9['size']:
                fail(f'{kext} {seg} size differs')
            return s9['addr'] + t10 - s10['addr']
        if t10 in unique:
            return unique[t10]
        _, status, candidates = code_match(t10)
        (shift,) = shifts[kext]
        if status != 'AMBIGUOUS' or t10 + shift not in candidates:
            fail(f'cannot place {t10:#x}')
        return t10 + shift

    bindings = {n_t: to_a9(ds2[d_t]) for n_t, d_t in pairs.items()}
    # 4. private virtual targets through the three base vtables
    amap10 = {int(a, 16): int(b, 16) for a, b in DS2['private_virtual_targets'].items()}
    inverse = {v: k for k, v in pairs.items()}
    _, da10 = symbols(d10)
    _, da66 = symbols(n66)
    virtual, vtables = {}, []
    for v10 in D10_VTABLES:
        v66 = inverse[v10]
        if d10.read(v10, 16) != n66.read(v66, 16) or n66.read(v66, 16) != bytes(16):
            fail('vtable header')
        count = 0
        for off in range(16, 0x1000, 8):
            x = struct.unpack('<Q', d10.read(v10 + off, 8))[0]
            y = struct.unpack('<Q', n66.read(v66 + off, 8))[0]
            if not x or not y:
                if x != y:
                    fail('vtable length differs')
                break
            count += 1
            if x in amap10:
                if body(d10, x) != body(n66, y):
                    fail(f'virtual body differs {x:#x} {y:#x}')
                virtual[y] = to_a9(amap10[x])
            elif not set(da10.get(x, [])) & set(da66.get(y, [])):
                fail(f'exported virtual differs {x:#x} {y:#x}')
        vtables.append(v66)
    if len(virtual) != len(amap10):
        fail('virtual target count differs')
    # 5. PowerSource callback: byte-identical donor/target
    kext, _ = owners(d10)(D10_CALLBACK)
    status, cb66, _ = find_site(d10, n66, kext, D10_CALLBACK, before=0, after=6)
    cb9 = to_a9(A10_CALLBACK)
    if status != 'FOUND' or n66.read(cb66, 28) != a9.read(cb9, 28):
        fail('PowerSource callback differs')
    # 6. start-log call site: same position in the sibling driver (masked window)
    a, r10 = text_exec(d10, 'com.apple.driver.AppleD2333PMU')
    b, r66 = text_exec(n66, 'com.apple.driver.AppleD2255PMU')
    w10, w66 = [mask(x) for x in words(r10)], [mask(x) for x in words(r66)]
    i = (D10_START_CALL - a) // 4
    pattern = w10[i - 12:i + 13]
    hits = [j for j in range(len(w66) - len(pattern)) if w66[j:j + len(pattern)] == pattern]
    if len(hits) != 1:
        fail(f'start-log call site: {len(hits)} matches')
    start_call = b + 4 * (hits[0] + 12)
    fmt = next((m for m in [n66.data[n66.data.find(b'AppleD2255PMU::start: %s _pmuIICNub: %p built'):]] if m), None)
    start_log = fmt[:fmt.index(b'\0') + 1]
    json.dump({'schema': 1,
               'scope': 'N66 15.8.8 -> A9 iPad 16.1 ABI mappings for NT1; addresses only, no driver bytes. '
                        'Derived and proven by tools/derive_d2255_bindings.py.',
               'bindings': {hex(k): hex(v) for k, v in sorted(bindings.items())},
               'private_virtual_targets': {hex(k): hex(v) for k, v in sorted(virtual.items())}},
              open(out_path, 'w'), indent=1)
    t_base, t_offsets = relocations(a9)
    slot = {s['name']: s for s in a9.ksegments('com.apple.driver.AppleD2365PMU')}
    removed = sum(any(slot[n]['addr'] <= t_base + o < slot[n]['addr'] + slot[n]['size'] for n in PARTS) for o in t_offsets)
    print(json.dumps({'private_bindings': len(bindings), 'private_virtual_targets': len(virtual),
                      'callback': [hex(cb66), hex(cb9)], 'private_vtables': [hex(v) for v in vtables],
                      'start_log_call': hex(start_call), 'start_log': start_log.decode(errors='replace'),
                      'removed_relocations': removed, 'slide_offsets': len(t_offsets) - removed + 906,
                      'kext_count': len(a9.kexts)}, indent=1))


if __name__ == '__main__':
    main()
