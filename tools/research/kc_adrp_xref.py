import sys, struct, re
sys.path.insert(0, 'src')
from plusra1n.kc import KC
from plusra1n.kernel_transplant import owner_ranges, owner
k = KC(sys.argv[1]); ranges = owner_ranges(k)
targets = {int(a, 16): a for a in sys.argv[2:]}
hits = {a: [] for a in targets}
for name, e in k.kexts.items():
    if not e.get('_PrelinkExecutableLoadAddr'): continue
    for s in k.ksegments(name):
        if s['name'] != '__TEXT_EXEC' or not s['size']: continue
        buf = k.read(s['addr'], s['size']); base = s['addr']
        regs = {}
        for i in range(0, len(buf) - 3, 4):
            w = struct.unpack_from('<I', buf, i)[0]; pc = base + i
            if w & 0x9f000000 == 0x90000000:            # ADRP
                imm = ((w >> 29) & 3) | (((w >> 5) & 0x7ffff) << 2)
                if imm & (1 << 20): imm -= 1 << 21
                regs[w & 31] = ((pc & ~0xfff) + (imm << 12), pc)
            elif w & 0xffc00000 == 0x91000000:           # ADD imm (64-bit)
                rn, rd = (w >> 5) & 31, w & 31; imm = (w >> 10) & 0xfff
                if rn in regs:
                    v = regs[rn][0] + imm
                    if v in targets: hits[v].append((pc, name))
                    if rd != rn: regs.pop(rd, None)
            elif i % 64 == 0: pass
for a, h in hits.items():
    print(f'{targets[a]}: {len(h)} refs ' + ', '.join(f'{hex(pc)}[{n.split(".")[-1]}]' for pc, n in h[:12]))
