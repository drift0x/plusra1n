"""Research: which donor drivers would match nodes in a device tree.

Read-only. Parses an Apple flattened DeviceTree (raw, after img4 -i) and checks
each kext's IONameMatch strings against node names and 'compatible' entries.

usage: PYTHONPATH=src python3 tools/dt_match.py DeviceTree.raw KERNEL.raw kext [kext...]
"""
import struct
import sys

from plusra1n.kc import KC


def parse(data):
    nodes = []

    def node(off, path):
        nprops, nchild = struct.unpack_from('<II', data, off)
        off += 8
        props = {}
        for _ in range(nprops):
            name = data[off:off + 32].split(b'\0')[0].decode(errors='replace')
            size = struct.unpack_from('<I', data, off + 32)[0] & 0x7fffffff
            props[name] = data[off + 36:off + 36 + size]
            off += 36 + ((size + 3) & ~3)
        nm = props.get('name', b'').split(b'\0')[0].decode(errors='replace')
        full = f'{path}/{nm}'
        nodes.append((full, props))
        for _ in range(nchild):
            off = node(off, full)
        return off

    node(0, '')
    return nodes


def strings(blob):
    return [s.decode(errors='replace') for s in blob.split(b'\0') if s]


def main():
    dt, k = parse(open(sys.argv[1], 'rb').read()), KC(sys.argv[2])
    names = {}
    for path, props in dt:
        for s in strings(props.get('name', b'')) + strings(props.get('compatible', b'')):
            names.setdefault(s, []).append(path)
    for kext in sys.argv[3:]:
        pers = k.kexts[kext].get('IOKitPersonalities') or {}
        print(kext.split('.')[-1])
        for pname, p in pers.items():
            m = p.get('IONameMatch')
            ms = m if isinstance(m, list) else [m] if m else []
            hits = {x: names.get(x, []) for x in ms}
            print(f'  {pname}: class={p.get("IOClass")} provider={p.get("IOProviderClass")}')
            for x, paths in hits.items():
                print(f'    {x!r:40} -> {", ".join(paths) or "NOT IN DT"}')


if __name__ == '__main__':
    main()
