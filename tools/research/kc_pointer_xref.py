import sys, struct
sys.path.insert(0, 'src')
from plusra1n.kc import KC
from plusra1n.kernel_transplant import owner_ranges, owner
k = KC(sys.argv[1]); R = owner_ranges(k); T = {int(a, 16) for a in sys.argv[2:]}
d = k.data
segs = [(k.offset(s['addr']), s['size'], s['addr']) for s in k.segments]
for off in range(0, len(d) - 8, 8):
    v = struct.unpack_from('<Q', d, off)[0]
    if v in T:
        va = next((a + off - fo for fo, sz, a in segs if fo <= off < fo + sz), None)
        print(f'ptr to {hex(v)} at {hex(va) if va else hex(off)} owner={owner(R, va) if va else "?"}')
