import struct, sys, json
def parse(b, o=0, path=''):
    np, nc = struct.unpack_from('<II', b, o); o += 8; props = {}
    for _ in range(np):
        name = b[o:o+32].split(b'\0')[0].decode(errors='replace'); ln = struct.unpack_from('<I', b, o+32)[0] & 0x7fffffff
        props[name] = b[o+36:o+36+ln]; o += 36 + ((ln + 3) & ~3)
    me = path + '/' + props.get('name', b'?').split(b'\0')[0].decode(errors='replace')
    nodes = [(me, props)]
    for _ in range(nc):
        o, sub = parse(b, o, me); nodes += sub
    return o, nodes
def show(v):
    t = v.rstrip(b'\0')
    if t and all(32 <= c < 127 or c == 0 for c in t): return t.replace(b'\0', b'|').decode()
    return v.hex() if len(v) <= 32 else f'<{len(v)} bytes {v[:16].hex()}…>'
if __name__ == '__main__':
    _, nodes = parse(open(sys.argv[1], 'rb').read())
    json.dump({p: {k: show(v) for k, v in pr.items()} for p, pr in nodes}, open(sys.argv[2], 'w'), indent=1)
    print(len(nodes), 'nodes')
