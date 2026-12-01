"""Research: translate MC1's microphone-abi.json (D10 15.6 -> A10 16.1) to N66 (15.8.8 -> A9 16.1).

Read-only on kernels. Every address goes through tools/chain_map.py, which records a
proof per address (name / identical kext / unique / anchored / data). Two extra rules
for IOHIDFamily, the one 15.x family whose size changed between 15.6 and 15.8.8:
* IOHIDDevice's vtable: the single __DATA_CONST position whose 205 slots carry the
  same exported method names as D10's and end with a terminator
* metaclass objects: the object whose className pointer points at the same class-name
  string, at the same offset within the object as in D10

Instruction fields: the N66 word must be masked-equal to the D10 word and carry the
same old value in the patched field; expected_sha256 is recomputed from the N66 word.

usage: PYTHONPATH=src:tools python3 tools/derive_cs42l71_profile.py D10.raw A10_MC1_INPUT.raw N66.raw A9_INPUT.raw OUT.json
"""
import collections
import hashlib
import json
import struct
import sys

from plusra1n.kc import KC
from plusra1n.kernel_chestnut import symbols
from chain_map import Chain, ChainError
from port_sites import mask

HID = 'com.apple.iokit.IOHIDFamily'


def fail(message):
    sys.exit('FAILED: ' + message)


def main():
    d10, a10, n66, a9 = (KC(p) for p in sys.argv[1:5])
    out = sys.argv[5]
    plan = json.load(open('profiles/microphone-abi.json'))
    c15, c16 = Chain(d10, n66), Chain(a10, a9)
    _, da = symbols(d10)
    _, na = symbols(n66)
    rules = collections.Counter()

    def hid_vtable(va, slots):
        names = [(da.get(struct.unpack('<Q', d10.read(va + 16 + 8 * i, 8))[0]) or [None])[0] for i in range(slots)]
        seg = next(s for s in n66.ksegments(HID) if s['name'] == '__DATA_CONST')
        hits = []
        for off in range(0, seg['size'] - 8 * (slots + 3), 8):
            base = seg['addr'] + off
            if all(n is None or n in na.get(struct.unpack('<Q', n66.read(base + 16 + 8 * i, 8))[0], [])
                   for i, n in enumerate(names)) and struct.unpack('<Q', n66.read(base + 16 + 8 * slots, 8))[0] == 0:
                hits.append(base)
        if len(hits) != 1:
            fail(f'IOHIDDevice vtable: {len(hits)} candidates')
        rules['hid-vtable-by-names'] += 1
        return hits[0]

    def x0_before(kc, call):
        """The address an ADRP+ADD pair loads into x0 shortly before a constructor BL."""
        from plusra1n.kernel_chestnut import adrp_page
        for back in range(4, 40, 4):
            w, v = struct.unpack('<II', kc.read(call - back, 8))
            if w & 0x9f00001f == 0x90000000 and v & 0xffc003ff == 0x91000000:  # adrp x0 / add x0, x0, #imm
                return adrp_page(w, call - back) + ((v >> 10) & 4095)
        return None

    def metaclass(va, cls_name):
        # Metaclass objects are zero until their constructor runs; the constructor call
        # passes the object in x0. Prove the rule on D10, then apply it on N66.
        c = plan['classes15'][cls_name]
        call10 = int(c['ctor_call'], 16)
        if x0_before(d10, call10) != va:
            fail(f'{cls_name}: ctor x0 rule does not reproduce the D10 metaclass')
        got = x0_before(n66, tr15(call10))
        if got is None:
            fail(f'{cls_name}: no x0 load before the N66 constructor call')
        rules['hid-metaclass-by-ctor'] += 1
        return got

    def tr15(va, field=None, cls=None):
        if c15.owner(va)[0] == HID and field in ('vtable', 'metaclass', 'super_metaclass'):
            if field == 'vtable':
                return hid_vtable(va, plan['classes15'][cls]['virtual_slots'])
            owner_cls = cls if field == 'metaclass' else next(n for n, c in plan['classes15'].items()
                                                               if int(c['metaclass'], 16) == va)
            return metaclass(va, owner_cls)
        try:
            new, rule = c15.map(va)
        except ChainError as exc:
            fail(str(exc))
        rules[rule] += 1
        return new

    def tr16(va):
        try:
            new, rule = c16.map(va)
        except ChainError as exc:
            fail(str(exc))
        rules['16:' + rule] += 1
        return new

    # Prime anchors with every code address first (bindings), so anchored matches work.
    c15.map_all([int(k, 16) for k in plan['bindings']])
    classes15 = {}
    for name, c in plan['classes15'].items():
        classes15[name] = {**c, **{f: hex(tr15(int(c[f], 16), f, name))
                                    for f in ('metaclass', 'super_metaclass', 'ctor_call', 'vtable') if f in c}}
    classes16, dropped = {}, {}
    for name, c in plan['classes16'].items():
        if c['bundle'] not in a9.kexts:
            # iPad 6 natively compiles the MikeyBus classes into AppleCS46L10Audio; the iPad 5
            # kernel has no such kext. In 15.x these classes belong to the CS42L71 kext itself
            # and are transplanted with it; kernel_microphone only reads classes16 for the
            # root native parents, so a missing entry fails loudly if it is ever needed.
            dropped[name] = f"native16 copy lives in {c['bundle']}, absent from the A9 kernel"
            continue
        classes16[name] = {**c, **{f: hex(tr16(int(c[f], 16))) for f in ('metaclass', 'super_metaclass', 'ctor_call', 'vtable') if f in c}}
    bindings = {hex(tr15(int(k, 16))): hex(tr16(int(v, 16))) for k, v in plan['bindings'].items()}
    fields = []
    for row in plan['instruction_fields']:
        a = int(row['address'], 16)
        b = tr15(a)
        old = struct.unpack('<I', d10.read(a, 4))[0]
        new = struct.unpack('<I', n66.read(b, 4))[0]
        if hashlib.sha256(d10.read(a, 4)).hexdigest() != row['expected_sha256']:
            fail(f'D10 word changed at {a:#x}')
        if mask(old) != mask(new):
            fail(f'N66 instruction differs at {b:#x}')
        if row['kind'] == 'instruction-immediate':
            m = int(row['mask'], 16)
            if old & m != new & m:
                fail(f'N66 field old value differs at {b:#x}')
        elif old != new:
            fail(f'N66 scalar differs at {b:#x}')
        fields.append({**row, 'address': hex(b), 'expected_sha256': hashlib.sha256(n66.read(b, 4)).hexdigest()})
    # kernel_microphone's code constants (MC1_CONFIG), translated through the same chains.
    from plusra1n.kernel_microphone import MC1_CONFIG as m
    config = {'audio_vtable': hex(tr15(m['audio_vtable'])),
              'extra_private': [hex(tr15(m['extra_private'][0])), hex(tr16(m['extra_private'][1]))],
              'decoder': hex(tr15(m['decoder'])),
              'decoder_private': [hex(tr15(m['decoder_private'][0])), hex(tr16(m['decoder_private'][1]))],
              'materializations': [hex(tr15(x)) for x in m['materializations']],
              'trace_start': hex(tr15(m['trace_start'])), 'trace_handle_start': hex(tr15(m['trace_handle_start']))}
    if d10.read(m['extra_private'][0], 12) != n66.read(int(config['extra_private'][0], 16), 12):
        fail('extra private target bytes differ between D10 and N66')
    if d10.read(m['decoder'], 1592) and [mask(x) for x in struct.unpack('<398I', d10.read(m['decoder'], 1592))] != \
            [mask(x) for x in struct.unpack('<398I', n66.read(int(config['decoder'], 16), 1592))]:
        fail('legacy decoder differs')
    # MC1's reviewed non-instruction literal (Libm F64 in another driver's code).
    lit10 = 0xfffffff0059f4bf8
    lit9 = tr16(lit10)
    if a9.read(lit9, 8).hex() != '887d16946d80b93f':
        fail('Libm literal differs')
    config['non_instruction_words'] = {hex(lit9): {'bytes': '887d16946d80b93f', 'reason': 'Reviewed Libm F64 literal'}}
    result = {**plan, 'scope': 'N66 15.8.8 -> A9 16.1 translation of microphone-abi.json; addresses only. '
                               'Derived and proven by tools/derive_cs42l71_profile.py.',
              'classes15': classes15, 'classes16': classes16, 'classes16_not_in_target': dropped, 'config': config, 'bindings': bindings, 'instruction_fields': fields}
    json.dump(result, open(out, 'w'), indent=1)
    print(f'dropped classes16: {sorted(dropped)}')
    print(f'classes15 {len(classes15)}, classes16 {len(classes16)}, bindings {len(bindings)}, fields {len(fields)}')
    print('proof rules:', dict(rules))


if __name__ == '__main__':
    main()
