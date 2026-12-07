"""iOS 17 rootful / sealed-root neutralisation for the e3 storage-boot kernel.

F0 on hardware (2026-12-06) mounted disk1s8 as rootvp and then paniced in XNU bsd_init:
"rootvp not authenticated after mounting @bsd_init.c:974" (blocker B2). The iOS 16 port already
neutralises the same check in kernel_base.rootful() (stage H); the iOS 17 e3 path did not.

Three sites, same semantics as iOS 16, located by the same string anchors
(tools/derive_base_sites_chained.rootful_sites):

1. XNU bsd_init: the APFSIOC-root-auth VNOP_IOCTL dispatch (`blr x8` with command 0x80046833) whose
   non-zero return takes `cbnz w0` into the rootvp panic. Becomes `mov x0, #0` so auth "succeeds".
2. APFS: `cmp x0, x8` before "not allowed to mount as root" becomes `cmp x0, x0` so the following
   `b.eq` always takes the success path.
3. APFS: `tbnz w0, #14` into "Updating mount to read/write mode is not allowed" becomes `mov w0, #0`
   so the success fallthrough runs.

Sites are pinned in profiles/targets/<target>/rootful-17.json. find_sites() re-derives them from the
kernel with the anchors above so a rebuilt profile can be checked against the pin. Applied only for
the e3 PCIe variant (storage boot); H6 (every APFS container read-only) stays on.
"""
from __future__ import annotations

import struct

from .core import require
from .kc import KC

PROFILE = 'rootful-17.json'
APFS = 'com.apple.filesystems.apfs'


def _signed(value: int, bits: int) -> int:
    return value - (1 << bits) if value & (1 << (bits - 1)) else value


def _branch_target(pc: int, w: int):
    if w & 0x7c000000 == 0x14000000:
        return 'bl' if w >> 31 else 'b', pc + 4 * _signed(w & 0x3ffffff, 26)
    if w & 0x7e000000 == 0x34000000:
        return ('cbnz' if w & (1 << 24) else 'cbz', w & 0x8000001f), pc + 4 * _signed((w >> 5) & 0x7ffff, 19)
    if w & 0x7e000000 == 0x36000000:
        return ('tb', w & 0xfff8001f), pc + 4 * _signed((w >> 5) & 0x3fff, 14)
    if w & 0xff000010 == 0x54000000:
        return ('b.cond', w & 15), pc + 4 * _signed((w >> 5) & 0x7ffff, 19)
    return None, None


def _text_exec(kc: KC, bundle: str):
    return [s for s in (kc.segments if bundle == 'XNU' else kc.ksegments(bundle)) if s['name'] == '__TEXT_EXEC']


def _words(kc: KC, segs):
    for s in segs:
        data = kc.read(s['addr'], s['size'])
        yield from ((s['addr'] + 4 * j, w) for j, w in enumerate(struct.unpack_from(f'<{len(data) // 4}I', data)))


def _string_vas(kc: KC, text: bytes) -> set[int]:
    vas, i = set(), kc.data.find(text)
    while i >= 0:
        seg = next(s for s in kc.segments if kc.base + s['offset'] <= i < kc.base + s['offset'] + s['size'])
        vas.add(seg['addr'] + i - kc.base - seg['offset'])
        i = kc.data.find(text, i + 1)
    return vas


def _string_ref_pcs(kc: KC, segs, text: bytes) -> list[int]:
    """ADRP sites that, with the following ADD, form a reference to `text`."""
    vas, out, prev = _string_vas(kc, text), [], None
    for pc, w in _words(kc, segs):
        if prev and w & 0xffc00000 == 0x91000000 and (w >> 5) & 31 == prev[1] & 31:
            imm = ((prev[1] >> 29) & 3) | (((prev[1] >> 5) & 0x7ffff) << 2)
            if (prev[0] & ~4095) + (_signed(imm, 21) << 12) + ((w >> 10) & 4095) in vas:
                out.append(prev[0])
        prev = (pc, w) if w & 0x9f000000 == 0x90000000 else None
    return out


def _branches_to(kc: KC, segs, target: int, span: int = 0) -> list[int]:
    return [pc for pc, w in _words(kc, segs)
            if (t := _branch_target(pc, w)[1]) is not None and target - span <= t <= target]


def find_sites(kc: KC) -> dict:
    """Locate the three rootful sites by their unique error-string anchors. Raises PortError on ambiguity."""
    xnu, apfs = _text_exec(kc, 'XNU'), _text_exec(kc, APFS)
    require(xnu and apfs, 'XNU or APFS __TEXT_EXEC missing from the kernel.')

    refs = _string_ref_pcs(kc, xnu, b'rootvp not authenticated after mounting')
    require(len(refs) == 1, f'root-auth string refs: {[hex(r) for r in refs]}')
    cb = [pc for pc in _branches_to(kc, xnu, refs[0], 0x30)
          if struct.unpack('<I', kc.read(pc, 4))[0] & 0xff00001f == 0x35000000]  # cbnz w0
    require(len(cb) == 1, f'cbnz w0 into the root-auth panic: {[hex(c) for c in cb]}')
    call = cb[0] - 4
    # 16.1 / 17.7.11: inline VNOP_IOCTL dispatch (blr x8) with a_command 0x80046833 in w10.
    call_word = struct.unpack('<I', kc.read(call, 4))[0]
    before = kc.read(call - 32, 32)
    require(call_word == 0xd63f0100 and bytes.fromhex('6a068d52') in before and bytes.fromhex('8a00b072') in before,
            'root-auth call is not blr x8 with command 0x80046833 in w10')

    refs = _string_ref_pcs(kc, apfs, b'%s:%d: not allowed to mount as root\n\0')
    require(len(refs) == 1, f'root-mount string refs: {[hex(r) for r in refs]}')
    cmp = [pc for pc in range(refs[0] - 32, refs[0], 4)
           if kc.read(pc, 4).hex() == '1f0008eb'
           and _branch_target(pc + 4, struct.unpack('<I', kc.read(pc + 4, 4))[0])[0] == ('b.cond', 0)]
    require(len(cmp) == 1, f'root-mount cmp x0, x8; b.eq: {[hex(c) for c in cmp]}')

    refs = _string_ref_pcs(kc, apfs, b'%s:%d: %s Updating mount to read/write mode is not allowed\n\0')
    require(len(refs) == 1, f'read/write string refs: {[hex(r) for r in refs]}')
    tb = [pc for pc in _branches_to(kc, apfs, refs[0], 0x30)
          if struct.unpack('<I', kc.read(pc, 4))[0] & 0xfff8001f == 0x37700000]  # tbnz w0, #14
    require(len(tb) == 1, f'tbnz w0, #14 into the read/write error: {[hex(t) for t in tb]}')

    return {
        'root_auth_call': {'va': call, 'expected': call_word, 'replacement': 0xd2800000,  # mov x0, #0
                           'kind': 'mov_x0_zero', 'owner': None,
                           'why': 'blr x8 (inline APFSIOC root-auth VNOP_IOCTL 0x80046833) -> mov x0, #0'},
        'apfs_root_cmp': {'va': cmp[0], 'expected': 0xeb08001f, 'replacement': 0xeb00001f,  # cmp x0, x0
                          'kind': 'cmp_x0_x0', 'owner': APFS,
                          'why': 'cmp x0, x8 before "not allowed to mount as root" -> cmp x0, x0'},
        'apfs_rw_tbnz': {'va': tb[0],
                         'expected': struct.unpack('<I', kc.read(tb[0], 4))[0],
                         'replacement': 0x52800000,  # mov w0, #0
                         'kind': 'mov_w0_zero', 'owner': APFS,
                         'why': 'tbnz w0, #14 into "Updating mount to read/write mode is not allowed" -> mov w0, #0'},
    }


def _check_kind(site: dict, expected: int, replacement: int) -> None:
    kind = site['kind']
    if kind == 'mov_x0_zero':
        require(expected == 0xd63f0100 and replacement == 0xd2800000,
                f'{site["id"]}: not blr x8 -> mov x0, #0')
    elif kind == 'cmp_x0_x0':
        require(expected == 0xeb08001f and replacement == 0xeb00001f,
                f'{site["id"]}: not cmp x0, x8 -> cmp x0, x0')
    elif kind == 'mov_w0_zero':
        require(expected & 0xfff8001f == 0x37700000 and replacement == 0x52800000,
                f'{site["id"]}: not tbnz w0, #14 -> mov w0, #0')
    else:
        require(False, f'{site["id"]}: unknown kind {kind!r}')


def apply_rootful_17(kernel: bytes, kc: KC, profile: dict) -> tuple[bytes, dict]:
    """Apply the pinned rootful sites. `kc` must map VA->offset in the same bytes as `kernel`."""
    require(profile.get('schema') == 1, 'Unexpected rootful-17 schema.')
    out = bytearray(kernel)
    applied = []
    for site in profile['sites']:
        va = int(site['va'], 16)
        expected = int(site['expected'], 16)
        replacement = int(site['replacement'], 16)
        _check_kind(site, expected, replacement)
        owner = site.get('owner')
        segs = _text_exec(kc, 'XNU' if not owner else owner)
        require(any(s['addr'] <= va < s['addr'] + s['size'] for s in segs),
                f'{site["id"]}: {va:#x} is not in {(owner or "XNU")} __TEXT_EXEC.')
        off = kc.offset(va)
        actual = struct.unpack_from('<I', out, off)[0]
        require(actual == expected,
                f'{site["id"]} at {va:#x}: kernel word {actual:#010x} != expected {expected:#010x}; refusing.')
        for delta, word in (site.get('guards') or {}).items():
            gva = va + int(delta)
            got = struct.unpack_from('<I', out, kc.offset(gva))[0]
            require(got == int(word, 16),
                    f'{site["id"]} guard {gva:#x}: {got:#010x} != {word}.')
        struct.pack_into('<I', out, off, replacement)
        applied.append({'id': site['id'], 'va': va, 'old': expected, 'new': replacement, 'why': site['why']})

    require(len(applied) == len(profile['sites']) == 3, 'rootful-17 must apply exactly the three pinned sites.')
    return bytes(out), {'sites': applied, 'schema': 1}
