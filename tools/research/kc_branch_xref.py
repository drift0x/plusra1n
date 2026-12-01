import sys, struct
sys.path.insert(0, 'src')
from plusra1n.kc import KC
k = KC(sys.argv[1]); targets = [int(a, 16) for a in sys.argv[2:]]
for name, e in k.kexts.items():
    if not e.get('_PrelinkExecutableLoadAddr'): continue
    for s in k.ksegments(name):
        if s['name'] != '__TEXT_EXEC' or not s['size']: continue
        buf = k.read(s['addr'], s['size'])
        for i in range(0, len(buf) - 3, 4):
            w = struct.unpack_from('<I', buf, i)[0]
            if w & 0xfc000000 in (0x94000000, 0x14000000):     # BL / B
                imm = w & 0x3ffffff
                if imm & (1 << 25): imm -= 1 << 26
                t = s['addr'] + i + imm * 4
                if t in targets: print(f'{"BL" if w & 0x80000000 else "B "} {hex(s["addr"]+i)} -> {hex(t)} in {name}')
