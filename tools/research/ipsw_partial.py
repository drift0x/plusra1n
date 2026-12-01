"""Fetch single members of a remote IPSW (zip) with HTTP range requests: no full download.
usage: ipsw_partial.py URL list | ipsw_partial.py URL get MEMBER OUTFILE"""
import struct, sys, urllib.request, zlib


def fetch(url, start, end):
    req = urllib.request.Request(url, headers={'Range': f'bytes={start}-{end}', 'User-Agent': 'plusra1n-partialzip'})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def size(url):
    req = urllib.request.Request(url, method='HEAD', headers={'User-Agent': 'plusra1n-partialzip'})
    with urllib.request.urlopen(req, timeout=60) as r:
        return int(r.headers['Content-Length'])


def directory(url):
    total = size(url)
    tail = fetch(url, max(0, total - 65558), total - 1)
    i = tail.rfind(b'PK\x05\x06'); count, cd_size, cd_off = struct.unpack_from('<HII', tail, i + 10)
    j = tail.rfind(b'PK\x06\x06')                       # zip64 end record
    if j >= 0:
        count, cd_size, cd_off = struct.unpack_from('<QQQ', tail, j + 32)
    cd = fetch(url, cd_off, cd_off + cd_size - 1); out, p = {}, 0
    while p < len(cd) and cd[p:p + 4] == b'PK\x01\x02':
        method, = struct.unpack_from('<H', cd, p + 10); csize, usize = struct.unpack_from('<II', cd, p + 20)
        nlen, elen, clen = struct.unpack_from('<HHH', cd, p + 28); off, = struct.unpack_from('<I', cd, p + 42)
        name = cd[p + 46:p + 46 + nlen].decode(); extra = cd[p + 46 + nlen:p + 46 + nlen + elen]; q = 0
        while q + 4 <= len(extra):
            tag, ln = struct.unpack_from('<HH', extra, q)
            if tag == 1:
                vals, r = [], q + 4
                for present in (usize == 0xffffffff, csize == 0xffffffff, off == 0xffffffff):
                    if present: vals.append(struct.unpack_from('<Q', extra, r)[0]); r += 8
                    else: vals.append(None)
                usize, csize, off = [v if v is not None else d for v, d in zip(vals, (usize, csize, off))]
            q += 4 + ln
        out[name] = (method, csize, usize, off); p += 46 + nlen + elen + clen
    return out


def get(url, name, dest):
    method, csize, usize, off = directory(url)[name]
    head = fetch(url, off, off + 29)
    nlen, elen = struct.unpack_from('<HH', head, 26)
    data = fetch(url, off + 30 + nlen + elen, off + 30 + nlen + elen + csize - 1)
    data = zlib.decompress(data, -15) if method == 8 else data
    assert len(data) == usize, 'size mismatch'
    open(dest, 'wb').write(data); return len(data)


if __name__ == '__main__':
    if sys.argv[2] == 'list':
        for n, (m, c, u, o) in sorted(directory(sys.argv[1]).items()):
            print(u, n)
    else:
        print(get(sys.argv[1], sys.argv[3], sys.argv[4]))
