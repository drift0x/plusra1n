"""Research (read-only): per-class `this`-relative field accesses and virtual calls in one kext.

Analyzer #3 for NT7 (CS35L19). Seeds are each driver class's own vtable methods (methods that live in the
kext), with `this` in x0 and the class known. A worklist walks branches, follows BL into the kext when
`this` is passed in x0, and tracks per path: registers holding `this`, and registers holding `this`'s
vtable pointer. Every instruction that writes a register clears it (Capstone regs_access), so no stale
state survives. Validation target: reproduce the reviewed CS42L71 patch sites (cs42l71-abi.json) before
using it on CS35L19.

Output, per instruction address: {'kind': 'field'|'virtual'|'field-pair', 'class': name, 'offset': bytes,
'asm': text}. An address reached under several classes keeps every class it was seen with.
"""
import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM            # noqa: E402
from capstone.arm64 import ARM64_OP_REG, ARM64_OP_IMM, ARM64_OP_MEM  # noqa: E402
from plusra1n.kc import KC                                   # noqa: E402

CALLER_SAVED = {f'x{i}' for i in range(19)} | {f'w{i}' for i in range(19)} | {'x30', 'lr'}
LOADS = {'ldr', 'ldrb', 'ldrh', 'ldrsb', 'ldrsh', 'ldrsw'}
STORES = {'str', 'strb', 'strh'}
COND = {'cbz', 'cbnz', 'tbz', 'tbnz'}


MASK64 = (1 << 64) - 1


def imm(op):
    """Capstone reports branch targets as signed 64-bit values; kernel addresses need the unsigned form."""
    return op.imm & MASK64


def x(name):
    """Canonical 64-bit register name (w5 -> x5)."""
    return 'x' + name[1:] if name.startswith('w') and name[1:].isdigit() else name


class Analyzer:
    def __init__(self, kc, kext):
        self.k = kc
        seg = next(s for s in kc.ksegments(kext) if s['name'] == '__TEXT_EXEC')
        self.lo, self.hi = seg['addr'], seg['addr'] + seg['size']
        self.md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
        self.md.detail = True
        self.code = {}
        for ins in self.md.disasm(kc.read(self.lo, self.hi - self.lo), self.lo):
            self.code[ins.address] = ins

    vtables = {}
    own_vtables = set()

    def is_code(self, va):
        """True for an address inside any executable segment of the kernelcache (methods may be inherited from
        another kext or XNU, so a vtable's entries are not all inside this kext)."""
        if not hasattr(self, '_exec'):
            self._exec = [(seg['addr'], seg['addr'] + seg['size']) for name, e in self.k.kexts.items()
                          if e.get('_PrelinkExecutableLoadAddr') for seg in self.k.ksegments(name)
                          if seg['name'] == '__TEXT_EXEC' and seg['size']]
            self._exec += [(seg['addr'], seg['addr'] + seg['size']) for seg in self.k.segments
                           if seg['name'] in ('__TEXT_EXEC', '__KLD') and seg['size']]
        return va & 3 == 0 and any(a <= va < b for a, b in self._exec)

    def discover_vtables(self, kext, known):
        """Tables in the kext's __DATA_CONST shaped like vtables: two zero words, then >= 3 code pointers.
        Named from `known` (vtable address -> class) when they match, else 'vtable@<addr>'."""
        found = {}
        for seg in self.k.ksegments(kext):
            if seg['name'] != '__DATA_CONST' or not seg['size']:
                continue
            words = [struct.unpack_from('<Q', self.k.read(seg['addr'], seg['size']), i)[0]
                     for i in range(0, seg['size'] - 7, 8)]
            i = 0
            while i < len(words) - 4:
                if words[i] == 0 and words[i + 1] == 0 and self.is_code(words[i + 2]):
                    j = i + 2
                    while j < len(words) and self.is_code(words[j]):
                        j += 1
                    if j - (i + 2) >= 3:
                        base = seg['addr'] + 8 * i
                        found[base] = {'name': known.get(base, f'vtable@{base:x}'), 'slots': j - (i + 2)}
                        i = j
                        continue
                i += 1
        return found

    def seeds(self, classes):
        """(pc, class) for every vtable entry of each class that points into this kext."""
        out = []
        for name, info in classes.items():
            if not info.get('vtable') or not info.get('virtual_slots'):
                continue
            base = int(info['vtable'], 16)
            for slot in range(info['virtual_slots']):
                target = struct.unpack('<Q', self.k.read(base + 16 + 8 * slot, 8))[0]   # skip offset-to-top/RTTI
                if self.lo <= target < self.hi:
                    out.append((target, name))
        return out

    def walk(self, seeds, limit=2_000_000):
        out, seen, steps = {}, set(), 0
        work = [(pc, cls, frozenset({'x0'}), frozenset()) for pc, cls in seeds]
        while work and steps < limit:
            pc, cls, this, vtab = work.pop()
            this, vtab = set(this), set(vtab)
            pages, got_vtab, addrs = {}, {}, {}
            while pc in self.code:
                key = (pc, cls, frozenset(this), frozenset(vtab))
                if key in seen:
                    break
                seen.add(key)
                steps += 1
                ins = self.code[pc]
                m, ops = ins.mnemonic, ins.operands
                nxt = pc + 4
                set_this, set_vtab = set(), set()
                # --- classify
                if m == 'adrp' and ops and ops[0].type == ARM64_OP_REG:
                    pages[x(ins.reg_name(ops[0].reg))] = imm(ops[1])
                new_got = {}
                new_addr = {}
                if m == 'add' and len(ops) == 3 and ops[2].type == ARM64_OP_IMM and ops[1].type == ARM64_OP_REG \
                        and x(ins.reg_name(ops[1].reg)) in pages:
                    new_addr[x(ins.reg_name(ops[0].reg))] = pages[x(ins.reg_name(ops[1].reg))] + ops[2].imm
                # constructor signature: storing this kext's own class vtable (+16) into [xN] makes xN `this`
                if m == 'str' and len(ops) == 2 and ops[1].type == ARM64_OP_MEM and ops[1].mem.disp == 0 \
                        and x(ins.reg_name(ops[0].reg)) in addrs and addrs[x(ins.reg_name(ops[0].reg))] in self.own_vtables:
                    set_this.add(x(ins.reg_name(ops[1].mem.base)))
                if m == 'ldr' and len(ops) == 2 and ops[1].type == ARM64_OP_MEM and x(ins.reg_name(ops[1].mem.base)) in got_vtab \
                        and not ops[1].mem.index:
                    owner = got_vtab[x(ins.reg_name(ops[1].mem.base))]
                    out.setdefault(pc, {'kind': 'virtual', 'classes': set(), 'offset': ops[1].mem.disp, 'asm': f'{m} {ins.op_str}',
                                        'via': 'GOT vtable of ' + owner})['classes'].add(owner)
                elif m == 'ldr' and len(ops) == 2 and ops[1].type == ARM64_OP_MEM and x(ins.reg_name(ops[1].mem.base)) in pages:
                    slot = pages[x(ins.reg_name(ops[1].mem.base))] + ops[1].mem.disp
                    try:
                        value = struct.unpack('<Q', self.k.read(slot, 8))[0]
                    except Exception:
                        value = None
                    if value in self.vtables:          # &Parent::vtable via the GOT (a qualified super-call)
                        new_got[x(ins.reg_name(ops[0].reg))] = self.vtables[value]
                if m in LOADS | STORES and len(ops) == 2 and ops[1].type == ARM64_OP_MEM and not ops[1].mem.index \
                        and ins.op_str.count('[') == 1 and '!' not in ins.op_str and ins.op_str.endswith(']'):
                    base, disp = x(ins.reg_name(ops[1].mem.base)), ops[1].mem.disp
                    dest = x(ins.reg_name(ops[0].reg))
                    if base in vtab and m == 'ldr' and dest.startswith('x'):
                        out.setdefault(pc, {'kind': 'virtual', 'classes': set(), 'offset': disp, 'asm': f'{m} {ins.op_str}'})['classes'].add(cls)
                    elif base in this:
                        if m == 'ldr' and disp == 0 and ins.reg_name(ops[0].reg).startswith('x'):
                            set_vtab.add(dest)
                        else:
                            out.setdefault(pc, {'kind': 'field', 'classes': set(), 'offset': disp, 'asm': f'{m} {ins.op_str}'})['classes'].add(cls)
                elif m in ('ldp', 'stp') and len(ops) == 3 and ops[2].type == ARM64_OP_MEM:
                    base = x(ins.reg_name(ops[2].mem.base))
                    if base in this:
                        out.setdefault(pc, {'kind': 'field-pair', 'classes': set(), 'offset': ops[2].mem.disp, 'asm': f'{m} {ins.op_str}'})['classes'].add(cls)
                elif m in ('madd', 'msub') and len(ops) == 4 and all(op.type == ARM64_OP_REG for op in ops) \
                        and x(ins.reg_name(ops[3].reg)) in this:
                    set_this.add(x(ins.reg_name(ops[0].reg)))      # this + i * stride (array of structs inside `this`)
                elif m == 'add' and len(ops) == 3 and all(op.type == ARM64_OP_REG for op in ops) and \
                        (x(ins.reg_name(ops[1].reg)) in this) != (x(ins.reg_name(ops[2].reg)) in this):
                    # this + index register: still addresses `this`'s storage (array member); field offsets ride on disp
                    set_this.add(x(ins.reg_name(ops[0].reg)))
                elif m == 'add' and len(ops) == 3 and ops[2].type == ARM64_OP_IMM and ops[1].type == ARM64_OP_REG \
                        and x(ins.reg_name(ops[1].reg)) in pages and self.lo <= pages[x(ins.reg_name(ops[1].reg))] + ops[2].imm < self.hi:
                    # address of a kext function taken here (IOCommandGate/timer action): walked with this class, owner in x0
                    work.append((pages[x(ins.reg_name(ops[1].reg))] + ops[2].imm, cls, frozenset({'x0'}), frozenset()))
                elif m == 'add' and len(ops) == 3 and ops[2].type == ARM64_OP_IMM and ops[1].type == ARM64_OP_REG:
                    src = x(ins.reg_name(ops[1].reg))
                    if src in this:
                        if ops[2].imm == 0:
                            set_this.add(x(ins.reg_name(ops[0].reg)))
                        else:
                            out.setdefault(pc, {'kind': 'field', 'classes': set(), 'offset': ops[2].imm, 'asm': f'{m} {ins.op_str}'})['classes'].add(cls)
                elif m == 'mov' and len(ops) == 2 and ops[1].type == ARM64_OP_REG:
                    src = x(ins.reg_name(ops[1].reg))
                    if src in this:
                        set_this.add(x(ins.reg_name(ops[0].reg)))
                    if src in vtab:
                        set_vtab.add(x(ins.reg_name(ops[0].reg)))
                # --- control flow
                if m == 'bl' and ops and ops[0].type == ARM64_OP_IMM:
                    target = imm(ops[0])
                    if self.lo <= target < self.hi and 'x0' in this:
                        work.append((target, cls, frozenset({'x0'}), frozenset()))
                    this -= CALLER_SAVED; vtab -= CALLER_SAVED
                    pc = nxt
                    continue
                if m == 'blr':
                    this -= CALLER_SAVED; vtab -= CALLER_SAVED
                    pc = nxt
                    continue
                if m in ('ret', 'br', 'retab', 'braa', 'brab'):
                    break
                if m == 'b' and ops and ops[0].type == ARM64_OP_IMM:
                    pc = imm(ops[0])
                    continue
                if (m.startswith('b.') or m in COND) and ops and ops[-1].type == ARM64_OP_IMM:
                    work.append((imm(ops[-1]), cls, frozenset(this), frozenset(vtab)))
                # --- dataflow: every written register loses its taint, then apply new facts
                try:
                    _, written = ins.regs_access()
                    for r in written:
                        name = x(ins.reg_name(r))
                        this.discard(name); vtab.discard(name)
                        if not (m == 'adrp'):
                            pages.pop(name, None)
                        got_vtab.pop(name, None)
                        addrs.pop(name, None)
                except Exception:
                    pass
                this |= set_this; vtab |= set_vtab
                got_vtab.update(new_got)
                addrs.update(new_addr)
                pc = nxt
        for row in out.values():
            row['classes'] = sorted(row['classes'])
        self.visited = {key[0] for key in seen}
        return out, steps


def main():
    kernel, kext, profile = sys.argv[1], sys.argv[2], sys.argv[3]
    every = json.load(open(profile))['classes15']
    classes = {n: v for n, v in every.items() if v.get('bundle') == kext}
    a = Analyzer(KC(kernel), kext)
    for name, info in every.items():                 # GOT values are vtable addresses (+16 is the first method)
        if info.get('vtable'):
            a.vtables[int(info['vtable'], 16)] = name
            a.vtables[int(info['vtable'], 16) + 16] = name
    # parent kexts named on the command line: their vtable-shaped tables are super-call targets too
    for parent in sys.argv[4:]:
        pa = Analyzer(a.k, parent)
        named = {int(v['vtable'], 16): n for n, v in every.items() if v.get('vtable')}
        for base, t in pa.discover_vtables(parent, named).items():
            label = t['name'] if not t['name'].startswith('vtable@') else parent.split('.')[-1] + ':' + t['name']
            a.vtables.setdefault(base, label); a.vtables.setdefault(base + 16, label)
    known = {int(v['vtable'], 16): n for n, v in classes.items() if v.get('vtable')}
    tables = a.discover_vtables(kext, known)
    # every discovered table seeds the walk; profile classes keep their names
    seed_classes = dict(classes)
    for base, t in tables.items():
        if t['name'] not in seed_classes:
            seed_classes[t['name']] = {'vtable': hex(base), 'virtual_slots': t['slots']}
    a.own_vtables = {base + 16 for base in tables}
    seeds = a.seeds(seed_classes)
    # reviewed extra entry points with `this` in x0 (constructors and unreferenced methods), via env var
    import os
    main_class = next((n for n, v in classes.items()), None) or next(iter(t['name'] for t in tables.values() if t['slots'] > 14), 'main')
    for value in filter(None, os.environ.get('NT7_EXTRA_THIS_SEEDS', '').split(',')):
        seeds.append((int(value, 16), main_class))
    out, steps = a.walk(seeds)
    json.dump({'seeds': len(seeds), 'steps': steps, 'classes': sorted(classes),
               'tables': {hex(b): t for b, t in sorted(tables.items())}, 'visited': sorted(hex(v) for v in a.visited),
               'accesses': {hex(k): v for k, v in sorted(out.items())}}, sys.stdout, indent=0)


if __name__ == '__main__':
    main()
