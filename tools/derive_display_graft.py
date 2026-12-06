#!/usr/bin/env python3
"""Derive profiles/targets/n66ap-21H461/display-graft.json's `graft` section (REHOST.md "Display D2/D3 (not booted)").

Inputs (read only): the pinned iPad6,11 16.7.16 donor kernel (decoded), the d1 stage output of the booted GPU kernel
(route2/k32ff35b2.raw through display-rehost.json DP1+DP2), and the class tables route2's pipe/ study decoded from both
kernels (c16.json, c17.json: vtable address points, slot counts, gMetaClass addresses by class name).

What it derives, and the rule it uses for each part:
- leaves: the four H8 leaf classes' vtables, MetaClass vtables, gMetaClass, kalloc_type view, static init/term (the
  donor init/term functions that name the leaf's gMetaClass), operator new (`mov x1,x0 ; adrp/add x0,view ;
  b OSObject_typed_operator_new`) and constructor (the function right after operator new, which stores the leaf
  vtable), and the H9P parent class (vtable, slot count, gMetaClass, size; slot count and size gated equal to the
  donor parent's) by class name;
- bind_code: R-ctor (the H9P function that stores the same class's vtable into [x0] and calls the mapped parent
  constructor; route2/d2-check ctors.out) and R-dtor (the 4-byte `b ~parent` that follows each such constructor, checked
  recursively down to OSObject::~OSObject);
- bind_data: parent and ancestor gMetaClass objects by class name;
- parent_vtables: whole donor vtable objects (address point - 0x10, 2 + slots words) of every non-leaf class the leaves
  name, bound to the H9P vtable object of the same class (slot counts and class sizes equal, gated);
- iomgf: the two IOMobileGraphicsFamily functions and one data word (route2/d2-design.md §3.5);
- extents: data objects whose size the code fixes (the indexed tables), pinned with the instruction that bounds them;
- secondary (per leaf, B4 diagnosis route2/b4-panic/diagnosis.md): a donor leaf whose primary vtable is followed by a
  secondary-base vtable group (offset-to-top < 0, RTTI 0, then code slots) must be listed in SECONDARY with a policy;
  `inherit_h9p` keeps the H9P parent constructor's group (gated: same header and slot count, stored by the bound H9P
  parent constructor at +offset);
- carrier_words: pinned old -> new donor words rewritten in the carrier copy (CARRIER_WORDS; old read from the donor).
  G-D1: every vtable-derived ADD (an `add xR,xR,#imm` on the register of a folded leaf vtable ADRP+ADD) and every store
  of a leaf-vtable-derived value at +off != 0 in the closure must be a carrier word of a leaf with a secondary record.
Then the module's analysis (kernel_display_graft_17.Graft) runs on it and the closure it finds (functions with their
donor sha256, data objects) is written as `derived`, so the builder can refuse any drift.

Usage: tools/derive_display_graft.py DONOR.raw D1_OUTPUT.raw C16.json C17.json PROFILE.json  (rewrites PROFILE.json)
"""
import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from plusra1n.core import require  # noqa: E402
from plusra1n.kernel_display_graft_17 import H8, H9P, Donor, Graft  # noqa: E402

LEAF_NAMES = ('AAPDriverH8', 'ADBE0H8Driver', 'DitherDriverH6', 'DPBDriverV1')
# R-ctor: route2/d2-check/ctors.out (the vtable each constructor stores; masked equality alone picks the wrong ones)
CTORS = {'Block': (0xfffffff005d3d2b4, 0xfffffff005d13a84), 'ADBE0Driver': (0xfffffff005d42624, 0xfffffff005d19014),
         'ADBE0Driver_Impl': (0xfffffff005d4080c, 0xfffffff005d15f04), 'AAPDriver': (0xfffffff005d404b8, 0xfffffff005d15bb0),
         'AAPDriver_Impl': (0xfffffff005d44298, 0xfffffff005d1a634), 'DitherDriver': (0xfffffff005d402f4, 0xfffffff005d159ec),
         'DitherDriver_Impl': (0xfffffff005d4b6a0, 0xfffffff005d22890),
         'PixelBacklightModulator': (0xfffffff005d4486c, 0xfffffff005d1ac08),
         'DPBDriver': (0xfffffff005d4cdf8, 0xfffffff005d23040), 'DPBDriver_Impl': (0xfffffff005d3c378, 0xfffffff005d120dc)}
IOMGF_MAP = {  # route2/d2-design.md §3.5 (unique masked match; bodies equal but for ADRP/BL offsets)
    '0xfffffff005d0ec20': {'k17': '0xfffffff005cdcd28', 'why': 'ADBE0H8Driver: 1 call via the H8 stub'},
    '0xfffffff005d0fd30': {'k17': '0xfffffff005cde268', 'why': 'DPBDriverV1 7 calls, DitherDriverH6 4 calls: the '
                                                            '4-byte-aligned copy helper'},
    '0xfffffff006db4d40': {'k17': '0xfffffff006d58090', 'why': 'ADBE0H8Driver GOT 0x6db70a8: the 2-pointer IOMGF const '
                                                            'object {IOMGF __DATA ptr, XNU ptr}'},
}
LUT = {  # d2-design.md §8 item 1: the LUT code is copied privately; each function's only callers in the closure
    'callers': {'0xfffffff005d4b0d4': ['0xfffffff005d4c3d8', '0xfffffff005d4c408'],
                '0xfffffff005d4af04': ['0xfffffff005d4b0fc'], '0xfffffff005d4acdc': ['0xfffffff005d4af58']},
    'objects': ['0xfffffff006dc0718', '0xfffffff006dc0758', '0xfffffff006dc07b8'],
}
EXTENTS = {  # sizes fixed by the code that indexes them
    '0xfffffff007a59ed8': {'size': 0x18c, 'why': 'AAPDriverH8 slot 33 0x5d3c188..0x5d3c1e8: x20 = 0,3..0x60 (cmp x20,#0x60 '
                                                '; b.lo), reads [x21 + 4*x20 + 0/4/8]: 99 u32 coefficients'},
    '0xfffffff006dbf5b0': {'size': 0x30, 'why': 'DitherDriverH6 0x5d432ec: cmp w0,#5 ; b.hi ; ldr x0,[x9,x8,lsl #3] '
                                               '(6 BitDepth name pointers)'},
    '0xfffffff006dc07b8': {'size': 0x50, 'why': 'LUT 0x5d4af24: cmp w1,#9 ; b.hi ; ldr x8,[x8,w1,sxtw #3] (10 transfer '
                                               'functions)'},
}
SECONDARY = {  # route2/b4-panic/diagnosis.md: the leaf adds no fields (size 152 = H9P DPBDriver_Impl 152), so its +0x40
    # subobject is exactly H9P DPBDriver_Impl's, whose constructor 0x5d120dc already installs this group
    'DPBDriverV1': {'policy': 'inherit_h9p', 'h9p_group': '0xfffffff006d62508'},
}
CARRIER_WORDS = [  # (donor, old, new, why): NOP the leaf's secondary-vptr store (the group is not grafted)
    ('0xfffffff005d4bf64', '0x9109e108', '0xd503201f', 'DPBDriverV1 alloc-ctor: add x8,x8,#0x278 (2nd vptr; group not grafted)'),
    ('0xfffffff005d4bf68', '0xf9002008', '0xd503201f', 'DPBDriverV1 alloc-ctor: str x8,[x0,#0x40] -> keep H9P DPBDriver_Impl 0x6d62508'),
    ('0xfffffff005d4bfc0', '0x9109e108', '0xd503201f', 'DPBDriverV1 ctor: add x8,x8,#0x278'),
    ('0xfffffff005d4bfc4', '0xf9002008', '0xd503201f', 'DPBDriverV1 ctor: str x8,[x0,#0x40] -> keep H9P 0x6d62508'),
]


def h(v):
    return f'{v:#x}'


def derive(donor, kernel, c16: dict, c17: dict, spec: dict) -> dict:
    v16 = {v['cls']: v for v in c16[H8]['vtables'] if v['cls']}
    v17 = {v['cls']: v for v in c17[H9P]['vtables'] if v['cls']}
    m16 = {m['name']: m for m in c16[H8]['metaclasses']}
    m17 = {m['name']: m for m in c17[H9P]['metaclasses']}
    q = lambda kc, a: struct.unpack('<Q', kc.read(a, 8))[0]
    u = lambda kc, a: struct.unpack('<I', kc.read(a, 4))[0]
    dn = Donor(donor)
    leaves = {}
    for c in LEAF_NAMES:
        v, parent = v16[c], v16[c]['super']
        meta = int(m16[c]['meta'], 16)
        inits = [x for x in dn.init + dn.term if _names(dn, x, meta)]
        require(len(inits) == 2, f'{c}: init/term {inits}')
        init = next(x for x in inits if x in dn.init)
        term = next(x for x in inits if x in dn.term)
        view = _view(dn, init, term, c, donor)
        op_new = _op_new(dn, view)
        ctor = op_new + 0x10
        require(_stores(dn, ctor, int(v['vtable'], 16)), f'{c}: {ctor:#x} does not store the leaf vtable.')
        mvt = None
        for pc in range(init, dn.extent(init) - 4, 4):
            w = dn.w(pc)
            if w & 0x9f00001f == 0x90000008:
                from plusra1n.kernel_chestnut import adrp_page
                mvt = adrp_page(w, pc) + ((dn.w(pc + 4) >> 10) & 0xfff)
        leaves[c] = {'size': int(m16[c]['size'], 16), 'vtable': v['vtable'], 'slots': v['slots'],
                     'meta': m16[c]['meta'], 'meta_vtable': h(mvt), 'view': h(view), 'init': h(init), 'term': h(term),
                     'op_new': h(op_new), 'ctor': h(ctor), 'parent': parent,
                     'donor_parent_vtable': v16[parent]['vtable'], 'parent_slots': v16[parent]['slots'],
                     'h9p_parent_vtable': v17[parent]['vtable'], 'h9p_parent_meta': m17[parent]['meta'],
                     'h9p_parent_size': int(m17[parent]['size'], 16), 'name': h(_ctor_name(dn, init))}
        require(v17[parent]['slots'] == v16[parent]['slots'], f'{parent}: slot counts differ.')
        # The leaf lays its own fields after the parent's: the H9P parent must have the donor parent's size.
        require(int(m17[parent]['size'], 16) == int(m16[parent]['size'], 16), f'{parent}: class sizes differ.')
        sec = _secondary(dn, kernel, c, int(v['vtable'], 16), v['slots'], CTORS[parent][1])
        if sec:
            leaves[c]['secondary'] = sec
    bind_code, bind_data, parents = {}, {}, {}
    for cls, (a, b) in CTORS.items():
        require(_stores(dn, a, int(v16[cls]['vtable'], 16)), f'R-ctor: donor {a:#x} does not store {cls} vtable.')
        require(_stores_k(kernel, b, int(v17[cls]['vtable'], 16)), f'R-ctor: H9P {b:#x} does not store {cls} vtable.')
        bind_code[h(a)] = {'target': h(b), 'rule': f'R-ctor {cls}'}
        da, ka = _dtor(dn.d, a), _dtor(kernel, b)
        bind_code[h(da)] = {'target': h(ka), 'rule': f'R-dtor {cls}'}
    for cls in CTORS:
        bind_data[m16[cls]['meta']] = {'target': m17[cls]['meta'], 'rule': f'gMetaClass {cls} by class name'}
        require(v16[cls]['slots'] == v17[cls]['slots'], f'{cls}: slot counts differ.')
        require(int(m16[cls]['size'], 16) == int(m17[cls]['size'], 16), f'{cls}: class sizes differ.')
        parents[cls] = {'donor': h(int(v16[cls]['vtable'], 16) - 0x10), 'h9p': h(int(v17[cls]['vtable'], 16) - 0x10),
                        'bytes': 0x10 + 8 * v16[cls]['slots']}
    g = spec.setdefault('graft', {})
    carrier_words = []
    for a, old, new, why in CARRIER_WORDS:
        require(u(donor, int(a, 16)) == int(old, 16), f'carrier word {a}: donor is {u(donor, int(a, 16)):#010x}, not {old}.')
        carrier_words.append({'donor': a, 'old': old, 'new': new, 'why': why})
    g.update(leaves=leaves, bind_code=bind_code, bind_data=bind_data, parent_vtables=parents, iomgf=IOMGF_MAP,
             extents=EXTENTS, donor_vtables=sorted(v['vtable'] for v in c16[H8]['vtables']), lut_private=LUT,
             carrier_words=carrier_words)
    for a, r in bind_code.items():
        if r['rule'].startswith('R-ctor'):
            r['donor_head'] = donor.read(int(a, 16), 16).hex()
            r['h9p_head'] = kernel.read(int(r['target'], 16), 16).hex()
    for a, r in g['iomgf'].items():
        r['k17_head'] = kernel.read(int(r['k17'], 16), 16).hex()
    graft = Graft(dn, kernel, spec)
    _gate_d1(dn, graft, leaves, carrier_words)
    spec['derived'] = {'functions': graft.function_list(), 'objects': graft.object_list(),
                       'code_bytes': graft.code_bytes()}
    _h9p(spec, kernel, donor)
    from plusra1n.kernel_display_graft_17 import Layout, h9p_patches
    from plusra1n.kernel_pcie_17 import kext_digest
    L = Layout(kernel, graft)
    spec['h9p']['computed_words'] = {f"{r['va']:#x}": f"{r['new']:#x}" for r in h9p_patches(spec, L, graft)
                                     if r['why'].startswith(('allocation thunk', 'S5'))}
    seg = next(s for s in donor.ksegments(H8) if s['name'] == '__TEXT_EXEC')
    import hashlib
    c = spec.setdefault('checks', {})
    c['donor_h8_text_exec_sha256'] = hashlib.sha256(donor.read(seg['addr'], seg['size'])).hexdigest()
    c['input_kext_sha256'] = {b: kext_digest(kernel, b) for b in INPUT_KEXTS}
    c['carrier_call_deny'] = DENY
    c.setdefault('devicetree', DEVICETREE)
    return spec


INPUT_KEXTS = ('com.apple.driver.AppleMobileDispH9P', 'com.apple.driver.AppleANXDPTX', 'com.apple.iokit.IOMobileGraphicsFamily',
               'com.apple.driver.AppleARMPlatform', 'com.apple.driver.AppleSynopsysMIPIDSI', 'com.apple.driver.AppleSPU',
               'com.apple.driver.AppleChestnutDisplayPMU', 'com.apple.driver.ApplePinotLCD')
# the carrier may only call XNU, IOMobileGraphicsFamily and the bound H9P functions (result_gates); these owners are
# named explicitly as well: backlight/IIC/PMU (AppleARMPlatform), the display PMU, the panel, storage, PMU/charger
DENY = ['com.apple.driver.AppleARMPlatform', 'com.apple.driver.AppleChestnutDisplayPMU', 'com.apple.driver.ApplePinotLCD',
        'com.apple.driver.AppleS3ENVMe', 'com.apple.driver.AppleANS2NVMeController', 'com.apple.iokit.IONVMeFamily',
        'com.apple.driver.AppleDialogPMU', 'com.apple.driver.AppleSMCWirelessCharger', 'com.apple.driver.AppleBattery']
DEVICETREE = {'name': 'adbe0,s8000', 'path': '/device-tree/arm-io/disp0',
              'reg': ['0x6200000', '0x100000', '0x6400000', '0x8000', '0x6440000', '0x8000', '0x6480000', '0x8000',
                      '0x64c0000', '0x8000', '0x6500000', '0x1c'],
              'absent': ['disp0,t8010', 'disp1,t8010'],
              'note': "the phone devicetree (kernel-swap bundles, sha256 a14200d7c3f4...); j71b (9 windows) only explains H9P's table"}
GRAFT_PLAN = Path.home() / 'Developer/plusra1n-research/ios17/2026-12-05-display/route2/a-profile/graft-plan.json'
THUNK_CLASS = {7: 'AAPDriverH8', 8: 'ADBE0H8Driver', 11: 'DitherDriverH6', 12: 'DPBDriverV1'}
FIXES = [  # route2/b-regs wrong_paths.tsv S1-S4 with the reviewers' corrections (workflow-result.json)
    ('0xfffffff005cfdce8', '0xb9109509', 'S1: str ADP+0x1094 (t8010-only timing register)'),
    ('0xfffffff005cfdcf4', '0xb910a509', 'S1: str ADP+0x10a4'),
    ('0xfffffff005cfdcf8', '0xb910a909', 'S1: str ADP+0x10a8'),
    ('0xfffffff005cfdcfc', '0xb910ad09', 'S1: str ADP+0x10ac'),
    ('0xfffffff005cfdd04', '0xb910bd09', 'S1: str ADP+0x10bc (0x5cfdd0c +0x20ac stays: H8 writes it)'),
    ('0xfffffff005cfbb80', '0xb9108d09', 'S2: the store of ADP+0x108c itself (the pipe+0x9f61 check at 0x5cfbb70 stays)'),
    ('0xfffffff005cfdb6c', '0x33080149', 'S3a: bfi bit 24 of ADP+0x1038 (pipe+0x19ec; H8 sets bit16|lsl12 only)'),
    ('0xfffffff005cfdb74', '0x330c0149', 'S3b: bfi bit 20 of ADP+0x1038 (pipe+0x19f0)'),
    ('0xfffffff005cfdbd4', '0x3314018b', 'S3c: bfi bit 12 of ADP+0x1050 (pipe+0x198c); the rest of 0x5cfdb88..0x5cfdbe0 is '
                                         'H8 0x5d20498..0x5d204d0 under the +0x250 pipe shift (shift table 8,4,3,2 / mask '
                                         '0x100,0x10,0x8,0x4 = H8 bits 8,4,3,2; keep words pinned)'),
    ('0xfffffff005cfd958', '0xb9105528', 'S4a: the H9P-only ADP+0x1054 constant write (behind cbz 0x5cfd924; w8/x9 '
                                         'are overwritten at 0x5cfd95c/0x5cfd964); 0x5cfdbf0 = H8 0x5d204d4..e0 stays'),
]
CM78_WHY = ('CM78: IOMFBColorManagerDriverH7 slot 78 (vt+0x270) accepts type-1 LUT locations 3,4 like H8 0x5d18ab8 '
            '(and the phone\'s own 16.1 at file offset 0x1410a2c): loc < 3 + 2*type for type <= 1, else 0')
CM78 = [  # (va, old, new, instruction): H9P 0x5ceb848 `cmp w1,#1` and the 0x5ceb860.. ret / mov w0,#0 ; ret stay
    ('0xfffffff005ceb84c', '0x54000040', '0x540000c8', 'b.hi 0x5ceb864 (type > 1 -> 0; was b.eq)'),
    ('0xfffffff005ceb850', '0x350000a1', '0x531f7828', 'lsl w8,w1,#1 (was cbnz w1)'),
    ('0xfffffff005ceb854', '0x71000c5f', '0x11000d08', 'add w8,w8,#3 (was cmp w2,#3)'),
    ('0xfffffff005ceb858', '0x54000062', '0x6b08005f', 'cmp w2,w8 (was b.hs)'),
    ('0xfffffff005ceb85c', '0x52800020', '0x1a9f27e0', 'cset w0,lo (was mov w0,#1)'),
]
CM13_WHY = ('CM13: IOMFBColorManagerDriverH7 builds its type-0 colour LUTs with 13-bit values like H8 0x5d18964/0x5d18a38 '
            '(and the phone\'s own 16.1, 0x1410a2c - 0x154 / - 0x80); H9P\'s 14 doubled mid-tones on A9 (B5c: greys too bright)')
CM13 = [  # (va, old, new, instruction): the precision argument w3 of the table builder 0x5d222b0
    ('0xfffffff005ceb6dc', '0x528001c3', '0x528001a3', 'mov w3,#13 (table A, curve 1; was #14)'),
    ('0xfffffff005ceb7c0', '0x528001c3', '0x528001a3', 'mov w3,#13 (table B, identity; was #14)'),
]
FLAG_WHY = ('bits 31/15 (0x80008000) set on the per-swap ADP write like H8 / the phone\'s 16.1 (0x5d21e2c/0x5d22118/0x5d224f8 '
            'in the donor); the call to the FIFO write 0x5cfdd70 goes through a 2-word carrier cave (orr w3,w3,#0x80008000; b)')
FLAGS = [  # (va, old, kind, register)
    ('0xfffffff005cff5bc', '0x97fff9ed', 'bl', 'layer rect ADP 0x4040'),
    ('0xfffffff005cff5e4', '0x97fff9e3', 'bl', 'layer rect ADP 0x4048'),
    ('0xfffffff005cff888', '0x97fff93a', 'bl', 'layer rect ADP 0x4050'),
    ('0xfffffff005cff8b0', '0x97fff930', 'bl', 'layer rect ADP 0x4054'),
    ('0xfffffff005cffc20', '0x17fff854', 'b', 'active size ADP 0x1030'),
]
CM78_KEEP = [('0xfffffff005ceb848', 'CM78: cmp w1,#1 stays'), ('0xfffffff005ceb860', 'CM78: ret stays'),
             ('0xfffffff005ceb864', 'CM78: mov w0,#0 stays (type > 1)'), ('0xfffffff005ceb868', 'CM78: ret stays')]


def _h9p(spec, kernel, donor):
    plan = json.loads(GRAFT_PLAN.read_text())
    rows = [p for p in plan if p['kind'] in ('code32', 'ptr64', 'data')]
    thunks = [{'slot': p['slot'], 'va': p['va'], 'words': p['words'], 'class': THUNK_CLASS[p['slot']]}
              for p in plan if p['kind'] == 'thunk']
    keep = [('0xfffffff005cfdd0c', 'S1: +0x20ac stays (H8 writes it)'), ('0xfffffff005cfdbf0', 'S4b: H8 formula'),
            ('0xfffffff005cfd924', 'S4: the cbz guarding 0x5cfd958'), ('0xfffffff005cfdb38', 'pipe enable check'),
            ('0xfffffff005cfdb3c', 'pipe enable check'),
            *[(f'{0xfffffff005ceb95c + 4 * i:#x}', 'S5: dead after the branch, unchanged') for i in range(4)],
            *[(f'{0xfffffff005cfdb88 + 4 * i:#x}', 'S3c equivalence: ADP+0x1050 formula') for i in range(23)
              if 0xfffffff005cfdb88 + 4 * i != 0xfffffff005cfdbd4],
            *[(f'{0xfffffff0054579c0 + 4 * i:#x}', 'S3c equivalence: shift/mask tables (8,4,3,2 / 0x100,0x10,0x8,0x4)')
              for i in range(8)], *CM78_KEEP]
    u = lambda kc, a: struct.unpack('<I', kc.read(int(a, 16), 4))[0]
    spec['h9p'] = {
        'plan': rows, 'thunks': thunks,
        'fixes': [{'va': va, 'old': old, 'new': '0xd503201f', 'why': why} for va, old, why in FIXES],
        'cm78': [{'va': va, 'old': old, 'new': new, 'why': f'{CM78_WHY}; {ins}'} for va, old, new, ins in CM78],
        'cm13': [{'va': va, 'old': old, 'new': new, 'why': f'{CM13_WHY}; {ins}'} for va, old, new, ins in CM13],
        'flags': [{'va': va, 'old': old, 'kind': kind, 'why': f'{reg}: {FLAG_WHY}'} for va, old, kind, reg in FLAGS],
        's5': {'va': '0xfffffff005ceb958', 'old': '0x52850008', 'back': '0xfffffff005ceb9a8'},
        'keep': [{'va': va, 'old': f'{u(kernel, va):#010x}', 'why': why} for va, why in keep],
        'donor_keep': [{'va': f'{0xfffffff005d20498 + 4 * i:#x}', 'old': f'{u(donor, hex(0xfffffff005d20498 + 4 * i)):#010x}',
                        'why': 'S3c: H8 ADP+0x1050 formula'} for i in range(15)],
        'null_slot': '0xfffffff005cec92c',
        'null_vtable_words': ['0xfffffff006d5c9b8', '0xfffffff006d5c9c8', '0xfffffff006d5c9d0', '0xfffffff006d5ca00',
                              '0xfffffff006d5ca08'],
        's4_keep': '0xfffffff005cfdbf0', 'generic_writer': '0xfffffff005cfbb90',
    }
    for f in spec['h9p']['fixes'] + spec['h9p']['cm78'] + spec['h9p']['cm13'] + spec['h9p']['flags']:
        require(u(kernel, f['va']) == int(f['old'], 16), f"fix {f['va']}")


def _secondary(dn, kernel, c, vt, slots, h9p_ctor):
    """The leaf's `secondary` record, or None. A donor secondary group follows the primary slots: offset-to-top (a small
    negative), RTTI 0, then donor code pointers. Refused unless SECONDARY lists the leaf (and refused if it lists a leaf
    without one); inherit_h9p is gated on the H9P group: same header, same slot count, stored at +offset by the bound
    H9P parent constructor."""
    from plusra1n.kernel_display_graft_17 import _q_signed, vptr_stores
    from plusra1n.kernel_transplant import owner, owner_ranges
    ott, rtti = _q_signed(dn.q(vt + 8 * slots)), dn.q(vt + 8 * slots + 8)
    if not -0x10000 < ott < 0:
        require(ott == 0 and c not in SECONDARY, f'{c}: header after the primary vtable is {ott:#x} (SECONDARY lists it: '
                                                 f'{c in SECONDARY}).')
        return None
    require(rtti == 0, f'{c}: secondary group RTTI word {rtti:#x}.')
    require(c in SECONDARY, f'G-D1: {c} has a secondary vtable group (offset-to-top {ott:#x}) that the graft does not '
                            f'model; add a SECONDARY policy.')
    n, at = 0, vt + 8 * slots + 0x10
    while at + 8 * n in dn.relocs and dn.T0 <= dn.q(at + 8 * n) < dn.T1:
        n += 1
    pol = SECONDARY[c]
    require(pol['policy'] == 'inherit_h9p', f'{c}: secondary policy {pol["policy"]} is not implemented.')
    g = int(pol['h9p_group'], 16)
    q = lambda a: struct.unpack('<Q', kernel.read(a, 8))[0]
    ranges = owner_ranges(kernel)
    require(_q_signed(q(g - 0x10)) == ott and q(g - 8) == 0, f'{c}: H9P group {g:#x} header differs from the donor.')
    m = 0
    while owner(ranges, q(g + 8 * m))[0] == H9P:
        m += 1
    require(m == n, f'{c}: H9P group {g:#x} has {m} slots, the donor group {n}.')
    st, _ = vptr_stores(lambda p: struct.unpack('<I', kernel.read(p, 4))[0], h9p_ctor, h9p_ctor + 0x40, lambda x: True)
    require(any(s['value'] == g and s['off'] == -ott for s in st), f'{c}: H9P {h9p_ctor:#x} does not store {g:#x} at +{-ott:#x}.')
    return {'offset': h(-ott), 'vt_add': h(8 * slots + 0x10), 'offset_to_top': h(ott), 'slots': n,
            'policy': pol['policy'], 'h9p_group': pol['h9p_group']}


def _gate_d1(dn, graft, leaves, carrier_words):
    """G-D1: in the copied closure, every ADD/SUB on a register holding a folded leaf (MetaClass) vtable address, and
    every store of such a value at +off != 0, is a pinned carrier word of a leaf with a secondary record; and every
    pinned carrier word is such a site (no stale or extra CARRIER_WORDS row may rewrite an unrelated instruction)."""
    from plusra1n.kernel_display_graft_17 import vptr_stores
    rng = []
    for c, lf in leaves.items():
        for key, n in (('vtable', lf['slots']), ('meta_vtable', 14)):
            vt = int(lf[key], 16)
            rng.append((vt - 0x10, vt + 8 * n, c))
    cls = lambda x: next((c for a, b, c in rng if a <= x < b), None)
    pinned = {int(r['donor'], 16) for r in carrier_words}
    seen = set()
    for f, e in sorted(graft.fns.items()):
        stores, adds = vptr_stores(dn.w, f, e, lambda x: cls(x) is not None)
        sites = [(a['pc'], a['origin'], 'add') for a in adds] + [(s['pc'], s['origin'], f"store +{s['off']:#x}")
                                                                 for s in stores if s['off']]
        for pc, o, what in sites:
            c = cls(o)
            require('secondary' in leaves[c] and pc in pinned,
                    f'G-D1: {pc:#x} ({what}) derives an address from the {c} vtable {o:#x}: unmodelled secondary group.')
            seen.add(pc)
    require(seen == pinned, f'G-D1: pinned carrier words {sorted(hex(x) for x in pinned - seen)} are not secondary-vptr '
                            f'sites (stale CARRIER_WORDS rows).')


def _names(dn, f, target):
    from plusra1n.kernel_chestnut import adrp_page
    for pc in range(f, dn.extent(f) - 4, 4):
        w, n = dn.w(pc), dn.w(pc + 4)
        if w & 0x9f000000 == 0x90000000 and n & 0xff800000 == 0x91000000 and adrp_page(w, pc) + ((n >> 10) & 0xfff) == target:
            return True
    return False


def _ctor_name(dn, init):
    from plusra1n.kernel_chestnut import adrp_page
    for pc in range(init, dn.extent(init) - 4, 4):
        w, n = dn.w(pc), dn.w(pc + 4)
        if w & 0x9f00001f == 0x90000001:
            return adrp_page(w, pc) + ((n >> 10) & 0xfff)
    require(False, f'no class name in {init:#x}')


def _view(dn, init, term, c, donor):
    sect = dn.sect[('__DATA_CONST', '__kalloc_type')]
    for a in range(sect['addr'], sect['addr'] + sect['size'], 0x40):
        name = donor.read(dn.q(a + 0x10), 64).split(b'\0')[0]
        if name == f'site.{c}'.encode():
            return a
    require(False, f'{c}: no kalloc_type view')


def _op_new(dn, view):
    from plusra1n.kernel_chestnut import adrp_page
    hits = []
    for pc in range(dn.T0, dn.T1 - 12, 4):
        if pc in dn.Sset and dn.w(pc) == 0xaa0003e1 and dn.w(pc + 4) & 0x9f00001f == 0x90000000:
            if adrp_page(dn.w(pc + 4), pc + 4) + ((dn.w(pc + 8) >> 10) & 0xfff) == view and dn.w(pc + 12) >> 26 == 5:
                hits.append(pc)
    require(len(hits) == 1, f'operator new for view {view:#x}: {hits}')
    return hits[0]


def _stores(dn, f, vt):
    return _stores_k(dn.d, f, vt)


def _stores_k(kc, f, vt):
    from plusra1n.kernel_chestnut import adrp_page
    words = struct.unpack('<16I', kc.read(f, 64))
    for i in range(14):
        a, b, c = words[i:i + 3]
        if a & 0x9f00001f == 0x90000008 and b & 0xffc003ff == 0x91000108 and c == 0xf9000008:
            if adrp_page(a, f + 4 * i) + ((b >> 10) & 0xfff) == vt:
                return True
    return False


def _dtor(kc, ctor):
    """The 4-byte `b ~parent` that follows the constructor(s) at ctor (the first B right after a RET)."""
    for o in range(4, 0x80, 4):
        w, prev = struct.unpack('<II', kc.read(ctor + o, 4) + kc.read(ctor + o - 4, 4))
        if w & 0xfc000000 == 0x14000000 and prev == 0xd65f03c0:
            return ctor + o
    require(False, f'no destructor after {ctor:#x}')


def main(argv):
    from plusra1n.kc import KC
    donor, kernel, c16, c17, path = argv[1:6]
    spec = json.loads(Path(path).read_text())
    derive(KC(donor), KC(kernel), json.loads(Path(c16).read_text()), json.loads(Path(c17).read_text()), spec)
    Path(path).write_text(json.dumps(spec, indent=1) + '\n')


if __name__ == '__main__':
    main(sys.argv)
