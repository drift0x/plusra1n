"""Research: derive and prove the NT5 (SN2400 charger -> Orion slot) bindings for N66.

Read-only. The N66 15.8.8 and D10 15.6 SN2400 drivers are the same build (1.0.1,
identical segment sizes, identical relocation layout, 20 private targets). Chain:

  N66 target --pair by slot--> D10 target          (code bodies / data offsets proven)
  D10 target --upstream kernel_battery.prepare--> A10 16.1 target  (run on BT1's real input)
  A10 target --masked match / rigid kext shift / data offset--> A9 16.1 target

Then every BT1 check is re-proven on the N66/A9 side:
* both charger-event dispatchers: 28 bytes identical donor vs target
* the charger base vtable: complete table (46 slots), each slot by export name,
  mapped binding or identical first 16 bytes
* charger base allocation size: `mov w3, #0x40` in both
* the shared AppleARMPMU cell: zero in both, identical __DATA section layout, and
  AppleSMC's native relocation still points at the A9 cell

usage: PYTHONPATH=src:tools python3 tools/derive_sn2400_bindings.py D10_SSHRD.raw A10_BT1_INPUT.raw N66.raw A9_INPUT.raw OUT.json
"""
import collections
import json
import struct
import sys
from pathlib import Path

from plusra1n import kernel_battery
from plusra1n.kc import KC
from plusra1n.kernel_chestnut import relocations, symbols
from port_sites import find_site, mask
from transplant_imports import owners

NAME = 'com.apple.driver.AppleSN2400Charger'
PARTS = ['__TEXT', '__TEXT_EXEC', '__DATA', '__DATA_CONST']
BT1 = {'dispatchers': [(0xfffffff005d4852c, 0xfffffff005c9b5bc), (0xfffffff005d48548, 0xfffffff005c9b5d8)],
       'vtable': (0xfffffff006dd5978, 0xfffffff006db6738), 'alloc': (0xfffffff005d48398, 0xfffffff005c9b428),
       'cell': (0xfffffff007a35d20, 0xfffffff007aecee0), 'smc_slot': 0xfffffff006dc0780}


def fail(message):
    sys.exit('FAILED: ' + message)


def private_slots(k, kn_target):
    segs = {s['name']: s for s in k.ksegments(NAME)}
    inside = lambda va: any(segs[n]['addr'] <= va < segs[n]['addr'] + segs[n]['size'] for n in PARTS)
    base, offs = relocations(k)
    _, byaddr = symbols(k)
    rows = []
    for off in sorted(offs):
        slot = base + off
        if not inside(slot):
            continue
        t = struct.unpack('<Q', k.read(slot, 8))[0]
        kind = 'internal' if inside(t) else 'export' if any(n in kn_target for n in byaddr.get(t, [])) else 'private'
        seg = next(n for n in PARTS if segs[n]['addr'] <= slot < segs[n]['addr'] + segs[n]['size'])
        rows.append((seg, slot - segs[seg]['addr'], kind, t))
    return rows


def main():
    d10, a10, n66, a9 = (KC(p) for p in sys.argv[1:5])
    out = sys.argv[5]
    used10, _ = kernel_battery.prepare(d10, a10, Path('profiles/d2333-bindings.json'), Path('profiles/battery-bindings.json'))
    body = lambda k, va, n=16: [mask(x) for x in struct.unpack(f'<{n}I', k.read(va, 4 * n))]
    f10, f66, fa10, fa9 = owners(d10), owners(n66), owners(a10), owners(a9)
    # 1. pair private targets by slot
    s10, s66 = private_slots(d10, symbols(a10)[0]), private_slots(n66, symbols(a9)[0])
    if [r[:2] for r in s10] != [r[:2] for r in s66]:
        fail('relocation layout differs')
    pairs = {}
    for a, b in zip(s10, s66):
        if a[2] == b[2] == 'private' and pairs.setdefault(b[3], a[3]) != a[3]:
            fail('inconsistent pairing')
    if len(pairs) != 20 or set(pairs.values()) != set(used10):
        fail(f'expected the same 20 private targets as BT1, got {len(pairs)}')

    # Rigid per-kext shift D10 -> N66, from the proven code pairs (checked below).
    shift15 = collections.defaultdict(set)
    for n_t, d_t in pairs.items():
        if f10(d_t)[1] == '__TEXT_EXEC':
            shift15[f10(d_t)[0]].add(n_t - d_t)
    if any(len(v) != 1 for v in shift15.values()):
        fail(f'non-rigid 15.x kext move {dict(shift15)}')

    def d10_to_n66(t10):
        kext, seg = f10(t10)
        if seg == '__TEXT_EXEC':
            st, w, _ = find_site(d10, n66, kext, t10, before=0, after=24)
            if st == 'FOUND':
                if kext in shift15 and w - t10 not in shift15[kext]:
                    fail(f'unique match off the kext shift {t10:#x}')
                return w
            if st != 'AMBIGUOUS' or kext not in shift15:
                fail(f'cannot place D10 {t10:#x} in N66: {st}')
            (shift,) = shift15[kext]
            if t10 + shift not in w:
                fail(f'ambiguous D10 {t10:#x} not at the kext shift')
            return t10 + shift
        s1 = next(s for s in d10.ksegments(kext) if s['name'] == seg)
        s2 = next(s for s in n66.ksegments(kext) if s['name'] == seg)
        return s2['addr'] + t10 - s1['addr']

    for n_t, d_t in pairs.items():
        on, od = f66(n_t), f10(d_t)
        if on != od:
            fail(f'owner differs {n_t:#x}')
        if on[1] == '__TEXT_EXEC' and body(n66, n_t) != body(d10, d_t):
            fail(f'code body differs {n_t:#x}')
        if on[1] != '__TEXT_EXEC' and d10_to_n66(d_t) != n_t:
            fail(f'data offset differs {n_t:#x}')
    # 2+3. A10 -> A9 with rigid kext shifts
    shifts = collections.defaultdict(set)
    cache = {}

    def to_a9(t10, exact=False):
        kext, seg = fa10(t10)
        if seg != '__TEXT_EXEC':
            s1 = next(s for s in a10.ksegments(kext) if s['name'] == seg)
            s2 = next(s for s in a9.ksegments(kext) if s['name'] == seg)
            if s1['size'] != s2['size']:
                fail(f'{kext} {seg} size differs')
            return s2['addr'] + t10 - s1['addr']
        st, w, _ = find_site(a10, a9, kext, t10, before=0, after=24)
        if st == 'FOUND':
            shifts[kext].add(w - t10)
            return w
        if st == 'AMBIGUOUS' and len(shifts.get(kext, ())) == 1:
            (shift,) = shifts[kext]
            if t10 + shift not in w:
                fail(f'ambiguous A10 {t10:#x} not at the kext shift')
            return t10 + shift
        cache[t10] = (kext, w)
        return None

    mapped = {n_t: to_a9(used10[d_t]) for n_t, d_t in pairs.items()}
    if any(len(v) != 1 for v in shifts.values()):
        fail(f'non-rigid kext move {dict(shifts)}')
    for n_t, v in list(mapped.items()):
        if v is None:
            kext, cands = cache[used10[pairs[n_t]]]
            (shift,) = shifts[kext]
            if used10[pairs[n_t]] + shift not in cands:
                fail(f'ambiguous target not at predicted shift {n_t:#x}')
            mapped[n_t] = used10[pairs[n_t]] + shift
    # 4. re-prove every BT1 check on the N66/A9 side
    checks = {}
    for i, (d_disp, a_disp) in enumerate(BT1['dispatchers']):
        n_disp, t_disp = d10_to_n66(d_disp), to_a9(a_disp)
        if n66.read(n_disp, 28) != a9.read(t_disp, 28):
            fail('charger-event dispatcher differs')
        checks[f'dispatcher_{i}'] = [hex(n_disp), hex(t_disp)]
    n_alloc, t_alloc = d10_to_n66(BT1['alloc'][0]), to_a9(BT1['alloc'][1])
    if struct.unpack('<I', n66.read(n_alloc, 4))[0] != 0x52800803 or struct.unpack('<I', a9.read(t_alloc, 4))[0] != 0x52800803:
        fail('charger base allocation size differs')
    n_vt, t_vt = d10_to_n66(BT1['vtable'][0]), to_a9(BT1['vtable'][1])
    nn, na = symbols(n66)
    kn, _ = symbols(a9)
    rev = {}
    for n_t, t in mapped.items():
        rev[n_t] = t
    count = 0
    vt10, vtA10 = BT1['vtable']
    _, da10 = symbols(d10)
    ka10, _ = symbols(a10)
    for i in range(128):
        a = struct.unpack('<Q', n66.read(n_vt + 8 * i, 8))[0]
        b = struct.unpack('<Q', a9.read(t_vt + 8 * i, 8))[0]
        x = struct.unpack('<Q', d10.read(vt10 + 8 * i, 8))[0]
        y = struct.unpack('<Q', a10.read(vtA10 + 8 * i, 8))[0]
        if a == b == 0:
            if x or y:
                fail('charger vtable length differs')
            break
        if b in {kn[z] for z in na.get(a, []) if z in kn}:
            ok = True  # same exported symbol
        else:
            # Private slot: N66/A9 must be the chained images of the D10/A10 slot that
            # upstream BT1 accepted (by alignment or identical bytes).
            ok = (f66(a)[1] == '__TEXT_EXEC' and d10_to_n66(x) == a and to_a9(y) == b
                  and body(n66, a) == body(d10, x))
        if not ok:
            fail(f'charger vtable slot {i} differs')
        count += 1
    if count != 46:
        fail(f'charger vtable has {count} slots')
    n_cell, t_cell = d10_to_n66(BT1['cell'][0]), to_a9(BT1['cell'][1])
    if n66.read(n_cell, 8) != bytes(8) or a9.read(t_cell, 8) != bytes(8):
        fail('shared cell not zero')
    t_smc = to_a9(BT1['smc_slot'])
    if struct.unpack('<Q', a9.read(t_smc, 8))[0] != t_cell:
        fail('AppleSMC no longer consumes the shared cell')
    if mapped.get(n_cell) != t_cell:
        fail('shared cell binding differs')
    checks.update(alloc=[hex(n_alloc), hex(t_alloc)], vtable=[hex(n_vt), hex(t_vt), count],
                  cell=[hex(n_cell), hex(t_cell)], smc_slot=hex(t_smc))
    json.dump({'schema': 1, 'scope': 'N66 15.8.8 -> A9 iPad 16.1 SN2400 private bindings for NT5; addresses only. '
                                     'Derived and proven by tools/derive_sn2400_bindings.py.',
               'bindings': {hex(k): hex(v) for k, v in sorted(mapped.items())}, 'checks': checks},
              open(out, 'w'), indent=1)
    print(json.dumps({'bindings': len(mapped), **checks}, indent=1))


if __name__ == '__main__':
    main()
