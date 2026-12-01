"""Derive and prove the NT7 (CS35L19 amp) 15.8.8 -> 16.1 profile: cs35l19-abi.json.

Read-only research tool. Inputs: the N66 15.8.8 donor kernel (kernel.research.raw of iphone7_bootstrap) and the
iPad 5 16.1 target kernel (kernel.research.raw of ipad_target). Everything it emits is re-checked by the engine.

usage: PYTHONPATH=src:tools:tools/research python3 tools/derive_cs35l19_profile.py DONOR.raw TARGET.raw OUT.json

What it derives (session 4, PORTING_NOTES "NT7"):
* accesses: tools/research/nt7_access.py on com.apple.driver.AppleCS35L19Amp, plus REVIEWED_THIS_SEEDS
  (constructors and two unreferenced methods; reviewed by hand).
* rules (AppleEmbeddedAudio family, proven on 72 shape-matched root methods and the reviewed CS42L71 plan):
  fields  <176 same | 176..183 removed | 184..351 -8 | >=352 +8
  slots   <180 same | 180..330 +3      | 331..332 removed | >=333 +1
* patches: every rewritten immediate as an exact (address, old word, new word), re-disassembled to prove the
  new offset; the class size in both metaclass constructors and in the __kalloc_type descriptor.
* bindings: every private pointer target, by the vtable-slot route and tools/chain_map.py (they must agree), plus
  REVIEWED_BINDINGS with their proofs; CLONES are provided by the engine.
"""
import json
import re
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tools'), str(ROOT / 'tools/research')]

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM  # noqa: E402
from plusra1n.kc import KC  # noqa: E402
from plusra1n.kernel_transplant import fast_symbols  # noqa: E402
from chain_map import Chain  # noqa: E402
from nt7_access import Analyzer  # noqa: E402
from transplant_imports import owners  # noqa: E402

DONOR, EA, SLOT = 'com.apple.driver.AppleCS35L19Amp', 'com.apple.driver.AppleEmbeddedAudio', 'com.apple.driver.AppleCS42L81Audio'
CLASS, SIZE15, SIZE16 = 'AppleCS35L19Amp', 632, 640
VTABLE15, PARENT15 = 0xfffffff006ed59a8, 0xfffffff006e5a568
REVIEWED_THIS_SEEDS = [0xfffffff0064e8038, 0xfffffff0064e8078, 0xfffffff0064e81c8, 0xfffffff0064e822c,
                       0xfffffff0064e90b0, 0xfffffff0064e9514]
METACLASS_CTORS = [0xfffffff0064e8000, 0xfffffff0064e8110]
KALLOC_DESCRIPTOR = 0xfffffff006ed6588            # site.AppleCS35L19Amp; +44 is the element size
REVIEWED_BINDINGS = {
    0xfffffff0060aded4: (0xfffffff00779b254, 'empty-dtor thunk chain b->b->b->stub ending in IOService::~IOService (D2)'),
    0xfffffff0060adeb4: (0xfffffff005e32440, 'AppleCSI2CMultipleAudio base ctor: installs the mapped parent vtable'),
    0xfffffff006e5a568: (0xfffffff006dd8870, 'AppleCSI2CMultipleAudio vtable (359 -> 360 slots), tables matched by order'),
    0xfffffff0060b7cbc: (0xfffffff005e3c27c, 'unique 16.1 match of the 4-instruction body'),
    0xfffffff005def5c8: (0xfffffff005ced5c8, 'same shape, same mapped metaclass, same in-kext offset 0x35c8'),
}
CLONES = {0xfffffff0060b6f10: {'kind': 'legacy-decoder', 'size': 1592,
                               'decoder_private': ['0xfffffff005e04468', '0xfffffff005d02468'],
                               'why': 'CS codec config decoder; 16.1 dropped cases (cloned exactly like NT6/MC1)'},
          0xfffffff0060a8424: {'kind': 'pure', 'size': 56,
                               'why': 'pure clamp-and-divide helper; no copy anywhere in the 16.1 kernel'}}
REVIEW = [{'address': '0xfffffff0064e964c', 'what': 'slot 189 (and slot 169 at 0x…e966c) on the object returned by the'
           ' AppleEmbeddedAudio secondary-function helper (0x…60a8e1c -> getter [[obj+0x48]+0x238]); left unchanged. Proof:'
           " Apple's native 16.1 AppleCS35L26Amp (iPhone 8 16.1) calls the same helper's result with slots 0x5e8 (189) and"
           ' 0x548 (169). (The cast class AppleSecondaryAudioFunction has 17 slots; the callee is the object it points to.)',
           'resolved': True}]
M64 = (1 << 64) - 1


def field_map(o):
    if o < 176:
        return o
    if o < 184:
        raise SystemExit(f'access to the removed 15.8.8 field at {o}')
    return o - 8 if o < 352 else o + 8


def slot_map(s):
    if s < 180:
        return s
    if s <= 330:
        return s + 3
    if s <= 332:
        raise SystemExit(f'call through removed vtable slot {s}')
    return s + 1


def rewrite(word, mnemonic, old, new):
    """New encoding of one instruction whose byte offset/immediate changes from old to new."""
    if mnemonic in ('ldp', 'stp'):
        scale = 8 if word >> 31 else 4
        assert old % scale == 0 and new % scale == 0 and -64 <= new // scale < 64
        return (word & ~(0x7f << 15)) | (((new // scale) & 0x7f) << 15), (0x7f << 15, 15)
    if mnemonic == 'add':
        assert word & 0xffc00000 in (0x91000000, 0x11000000) and 0 <= new < 4096
        return (word & ~(0xfff << 10)) | (new << 10), (0xfff << 10, 10)
    if mnemonic == 'mov':                                     # movz w, #imm16
        assert word & 0xffe00000 == 0x52800000 and 0 <= new < 65536
        return (word & ~(0xffff << 5)) | (new << 5), (0xffff << 5, 5)
    assert word & 0x3b000000 == 0x39000000, hex(word)         # load/store unsigned immediate
    scale = 1 << ((word >> 30) & 3)
    assert old % scale == 0 and new % scale == 0 and new // scale < 4096
    return (word & ~(0xfff << 10)) | ((new // scale) << 10), (0xfff << 10, 10)


def main():
    k15, k16 = KC(sys.argv[1]), KC(sys.argv[2])
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    a = Analyzer(k15, DONOR)
    tables = a.discover_vtables(DONOR, {})
    assert VTABLE15 in tables and tables[VTABLE15]['slots'] == 360
    a.own_vtables = {b + 16 for b in tables}
    prof = json.loads((ROOT / 'profiles/targets/n66ap-20B82/cs42l71-abi.json').read_text())['classes15']
    for name, info in prof.items():
        if info.get('vtable'):
            a.vtables[int(info['vtable'], 16)] = name; a.vtables[int(info['vtable'], 16) + 16] = name
    ea = Analyzer(k15, EA)
    for base in ea.discover_vtables(EA, {}):
        a.vtables.setdefault(base, f'EA:{base:x}'); a.vtables.setdefault(base + 16, f'EA:{base:x}')
    seeds = a.seeds({CLASS: {'vtable': hex(VTABLE15), 'virtual_slots': 360}}) + [(s, CLASS) for s in REVIEWED_THIS_SEEDS]
    accesses, _ = a.walk(seeds)
    patches = []
    for pc, v in sorted(accesses.items()):
        if v.get('via'):
            assert v['via'] == f'GOT vtable of EA:{PARENT15:x}', v           # super-calls only to the EA-family parent
        old = v['offset']
        new = field_map(old) if v['kind'] in ('field', 'field-pair') else slot_map(old // 8) * 8
        if v['kind'] == 'virtual':
            assert old % 8 == 0
        if new == old:
            continue
        word = struct.unpack('<I', k15.read(pc, 4))[0]
        mnemonic = v['asm'].split()[0]
        neww, (mask, shift) = rewrite(word, mnemonic, old, new)
        text = next(md.disasm(struct.pack('<I', neww), pc)).op_str
        assert re.search(rf'#{hex(new)}\b' if new else r'\[x\d+\]', text) or (mnemonic == 'add' and text.endswith(hex(new))), (hex(pc), text, new)
        patches.append({'address': hex(pc), 'old': hex(word), 'new': hex(neww), 'kind': v['kind'],
                        'old_offset': old, 'new_offset': new, 'asm': v['asm'], 'via': v.get('via')})
    for ctor in METACLASS_CTORS:                            # mov w3, #632 -> #640 before OSMetaClass::OSMetaClass
        hit = [i for i in md.disasm(k15.read(ctor, 48), ctor) if i.mnemonic == 'mov' and i.op_str == f'w3, #{hex(SIZE15)}']
        assert len(hit) == 1, hex(ctor)
        word = struct.unpack('<I', hit[0].bytes)[0]
        neww, _ = rewrite(word, 'mov', SIZE15, SIZE16)
        patches.append({'address': hex(hit[0].address), 'old': hex(word), 'new': hex(neww), 'kind': 'class-size',
                        'old_offset': SIZE15, 'new_offset': SIZE16, 'asm': f'mov {hit[0].op_str}'})
    size_word = struct.unpack('<I', k15.read(KALLOC_DESCRIPTOR + 44, 4))[0]
    assert size_word == SIZE15
    patches.append({'address': hex(KALLOC_DESCRIPTOR + 44), 'old': hex(SIZE15), 'new': hex(SIZE16), 'kind': 'kalloc-size',
                    'old_offset': SIZE15, 'new_offset': SIZE16, 'asm': 'u32 site.AppleCS35L19Amp element size'})
    # ---- bindings
    from plusra1n.kernel_chestnut import relocations
    base, offs = relocations(k15)
    seg = {s['name']: s for s in k15.ksegments(DONOR)}
    inside = lambda va: any(s['addr'] <= va < s['addr'] + s['size'] for s in seg.values())
    names15, _ = fast_symbols(k15); names16, _ = fast_symbols(k16)
    exports = {v for n, v in names15.items() if n in names16}
    private = set()
    for off in offs:
        p = base + off
        if not inside(p):
            continue
        t = struct.unpack('<Q', k15.read(p, 8))[0]
        if not inside(t) and t not in exports:
            private.add(t)
    t15 = sorted(Analyzer(k15, EA).discover_vtables(EA, {}).items()); t16 = sorted(Analyzer(k16, EA).discover_vtables(EA, {}).items())
    vmap = {}
    for (b15, x), (b16, y) in zip(t15, t16):
        fam = y['slots'] == x['slots'] + 1
        for s in range(x['slots']):
            t = (slot_map(s) if (fam and not 331 <= s <= 332) else (s if not fam else None))
            if t is None or t >= y['slots']:
                continue
            vmap.setdefault(struct.unpack('<Q', k15.read(b15 + 16 + 8 * s, 8))[0], set()).add(
                struct.unpack('<Q', k16.read(b16 + 16 + 8 * t, 8))[0])
    chain = Chain(k15, k16)
    bindings, rules = {}, {}
    for t in sorted(private):
        if t in CLONES:
            continue
        if t in REVIEWED_BINDINGS:
            bindings[hex(t)], rules[hex(t)] = hex(REVIEWED_BINDINGS[t][0]), 'reviewed: ' + REVIEWED_BINDINGS[t][1]
            continue
        v = vmap.get(t)
        v = next(iter(v)) if v and len(v) == 1 else None
        try:
            c, rule = chain.map(t)
        except Exception:
            c, rule = None, None
        assert not (v and c and v != c), (hex(t), hex(v), hex(c))
        assert v or c, f'unresolved private target {t:#x}'
        bindings[hex(t)] = hex(v or c)
        rules[hex(t)] = 'vtable-slot+chain:' + rule if v and c else ('vtable-slot' if v else 'chain:' + rule)
    assert len(bindings) + len(CLONES) == len(private), (len(bindings), len(private))
    out = {'schema': 1, 'scope': 'N66 15.8.8 AppleCS35L19Amp -> A9 iPad 5 16.1; derived by tools/derive_cs35l19_profile.py',
           'donor': DONOR, 'slot': SLOT, 'class': CLASS, 'instance_size': [SIZE15, SIZE16],
           'vtable': {'donor': hex(VTABLE15), 'donor_slots': 360, 'parent15': hex(PARENT15),
                      'parent16': hex(REVIEWED_BINDINGS[PARENT15][0]), 'parent16_slots': 360},
           'kalloc': {'descriptor': hex(KALLOC_DESCRIPTOR), 'site': 'site.' + CLASS, 'parent_site': 'site.AppleCSI2CMultipleAudio'},
           'patches': patches, 'bindings': bindings, 'binding_rules': rules,
           'clones': {hex(t): c for t, c in CLONES.items()}, 'review': REVIEW,
           'counts': {'accesses': len(accesses), 'patches': len(patches), 'private_targets': len(private),
                      'bindings': len(bindings), 'clones': len(CLONES)}}
    Path(sys.argv[3]).write_text(json.dumps(out, indent=1) + '\n')
    print(json.dumps(out['counts']))


if __name__ == '__main__':
    main()
