"""Research: derive base-stage sites for a newer A9 iPad kernel by chaining through a verified A9 site map.
The A10 reference kernel is not needed: each reference VA in PREV.json (reference -> A9 old) is re-found from the
A9 old kernel in the A9 new kernel with exactly derive_base_sites' rules (unique masked match, same bytes; exports
by symbol; the OTG interrupt stub by GOT; strings by content; the resolver by BL -> stub -> GOT plus its code).
Keys stay the A10 reference VAs, so kernel_base applies the result unchanged.
Where Apple changed code, a site may instead be:
* "same shape, moved immediates": every differing word is the same branch kind whose targets are proven to
  correspond (BL: stubs resolving to the same symbol, or the same function by masked match; conditional/B: the
  targets start with the same masked instructions), or the same load/store with one consistent stack-offset shift;
* rootful (stage H) sites anchored on their unique error strings, with the exact rules in ROOTFUL below.
Such sites get their new original bytes recorded under "original_bytes" (kernel_base.ORIG); nothing else changes.
usage: PYTHONPATH=src:tools python3 tools/derive_base_sites_chained.py OLD.raw NEW.raw PREV.json OUT.json"""
import json
import struct
import sys

import derive_base_sites as D
from plusra1n.kc import KC
from plusra1n.kernel_base import symbols
from port_sites import find_site
from plusra1n.kernel_base import signed

M64 = (1 << 64) - 1
# (reference site, delta, length): every ORIG() use in kernel_base
ORIG_KEYS = [(0xfffffff00627c2d4, 0, 16), (0xfffffff0075f196c, 0, 4), (0xfffffff0075f1970, 0, 4),
             (0xfffffff006402120, 0, 4), (0xfffffff006402124, 0, 4), (0xfffffff0064023a4, 0, 4),
             (0xfffffff0064023a8, 0, 12), (0xfffffff006b9c454, 0, 4), (0xfffffff006b9c48c, 0, 4),
             (0xfffffff006b9c48c, -8, 12), (0xfffffff006b9c48c, 4, 4)]
APFS = 'com.apple.filesystems.apfs'


def text_exec(k, bundle):
    return [s for s in (k.segments if bundle == 'XNU' else k.ksegments(bundle)) if s['name'] == '__TEXT_EXEC']


def words(k, segs):
    for s in segs:
        data = k.read(s['addr'], s['size'])
        yield from ((s['addr'] + 4 * j, w) for j, w in enumerate(struct.unpack_from(f'<{len(data) // 4}I', data)))


def branch_target(pc, w):
    if w & 0x7c000000 == 0x14000000:
        return 'bl' if w >> 31 else 'b', pc + 4 * signed(w & 0x3ffffff, 26)
    if w & 0x7e000000 == 0x34000000:
        return ('cbnz' if w & (1 << 24) else 'cbz', w & 0x8000001f), pc + 4 * signed((w >> 5) & 0x7ffff, 19)
    if w & 0x7e000000 == 0x36000000:
        return ('tb', w & 0xfff8001f | 0), pc + 4 * signed((w >> 5) & 0x3fff, 14)
    if w & 0xff000010 == 0x54000000:
        return ('b.cond', w & 15), pc + 4 * signed((w >> 5) & 0x7ffff, 19)
    return None, None


def string_ref_pcs(k, segs, text):
    vas = set()
    i = k.data.find(text)
    while i >= 0:
        seg = next(s for s in k.segments if k.base + s['offset'] <= i < k.base + s['offset'] + s['size'])
        vas.add(seg['addr'] + i - k.base - seg['offset']); i = k.data.find(text, i + 1)
    out, prev = [], None
    for pc, w in words(k, segs):
        if prev and w & 0xffc00000 == 0x91000000 and (w >> 5) & 31 == prev[1] & 31:
            imm = ((prev[1] >> 29) & 3) | (((prev[1] >> 5) & 0x7ffff) << 2)
            if (prev[0] & ~4095) + (signed(imm, 21) << 12) + ((w >> 10) & 4095) in vas:
                out.append(prev[0])
        prev = (pc, w) if w & 0x9f000000 == 0x90000000 else None
    return out


def branches_to(k, segs, target, span=0):
    """Branches whose target is in [target - span, target]: the error block's setup before its string ref."""
    return [pc for pc, w in words(k, segs) if (t := branch_target(pc, w)[1]) is not None and target - span <= t <= target]


def stub_symbol(k, symbols_by_addr, pc):
    got = D.stub_got(k, pc)
    return symbols_by_addr.get(struct.unpack('<Q', k.read(got, 8))[0]) if got else None


def masked(k, va, n=4):
    out = []
    for i in range(n):
        w = struct.unpack('<I', k.read(va + 4 * i, 4))[0]
        kind, _ = branch_target(va + 4 * i, w)
        out.append(('br', kind) if kind else ('adrp',) if w & 0x9f000000 == 0x90000000 else w)
    return out


def equivalent_words(old, new, opc, npc, ow, nw, ctx):
    """Prove two differing words do the same thing in their own kernels."""
    ok, ot = branch_target(opc, ow); nk, nt = branch_target(npc, nw)
    if ok is not None and ok == nk:
        if ok == 'bl':
            so, sn = stub_symbol(old, ctx['old_by'], ot), stub_symbol(new, ctx['new_by'], nt)
            if so and so == sn:
                return f'BL to stubs for {so}'
            go, gn = D.stub_got(old, ot), D.stub_got(new, nt)
            if go and gn:
                fo, fn = struct.unpack('<Q', old.read(go, 8))[0], struct.unpack('<Q', new.read(gn, 8))[0]
                if ctx['site_map'].get(fo) == fn:
                    return f'BL to stubs for the same derived function ({fo:#x} -> {fn:#x})'
            if masked(old, ot, 8) == masked(new, nt, 8):
                return 'BL to the same function (8 masked instructions)'
            return None
        return f'{ok} to matching code' if masked(old, ot) == masked(new, nt) else None
    # load/store unsigned-offset from sp: same op/registers, offset shift must be consistent
    if ow & 0x3b000000 == 0x39000000 and nw & 0x3b000000 == 0x39000000 and (ow >> 5) & 31 == 31 and (nw >> 5) & 31 == 31 \
            and ow & 0xffc003ff == nw & 0xffc003ff:
        shift = ((nw >> 10) & 4095) - ((ow >> 10) & 4095)
        if ctx.setdefault('sp_shift', shift) == shift:
            return f'same sp load/store, offset shifted by {shift} units'
    return None


def record_original(old, new, oaddr, naddr, length, ctx, why):
    ob, nb = old.read(oaddr, length), new.read(naddr, length)
    proofs = []
    for i in range(0, length, 4):
        ow, nw = struct.unpack_from('<I', ob, i)[0], struct.unpack_from('<I', nb, i)[0]
        if ow != nw:
            p = (why or {}).get(i) or equivalent_words(old, new, oaddr + i, naddr + i, ow, nw, ctx)
            if not p:
                D.fail(f'word {oaddr + i:#x} -> {naddr + i:#x}: {ow:08x} vs {nw:08x} not proven equivalent')
            proofs.append(f'+{i}: {p}')
    return nb.hex(), proofs


def rootful_sites(old, new, m, ns_by):
    """The stage H sites, anchored on their unique error strings (same rules in both kernels)."""
    site, special = {}, {}
    for k, label in ((old, 'old'), (new, 'new')):
        apfs, xnu = text_exec(k, APFS), text_exec(k, 'XNU')
        refs = string_ref_pcs(k, apfs, b'%s:%d: not allowed to mount as root\n\0')
        if len(refs) != 1:
            D.fail(f'{label}: root-mount string refs {refs}')
        cmp = [pc for pc in range(refs[0] - 32, refs[0], 4) if k.read(pc, 4).hex() == '1f0008eb'
               and branch_target(pc + 4, struct.unpack('<I', k.read(pc + 4, 4))[0])[0] == ('b.cond', 0)]
        if len(cmp) != 1:
            D.fail(f'{label}: root-mount cmp x0, x8; b.eq: {cmp}')
        refs = string_ref_pcs(k, apfs, b'%s:%d: %s Updating mount to read/write mode is not allowed\n\0')
        if len(refs) != 1:
            D.fail(f'{label}: read/write string refs {refs}')
        tb = branches_to(k, apfs, refs[0], 0x30)
        tb = [pc for pc in tb if struct.unpack('<I', k.read(pc, 4))[0] & 0xfff8001f == 0x37700000]   # tbnz w0, #14
        if len(tb) != 1:
            D.fail(f'{label}: tbnz w0, #14 into the read/write error: {tb}')
        refs = string_ref_pcs(k, xnu, b'rootvp not authenticated after mounting')
        if len(refs) != 1:
            D.fail(f'{label}: root-auth string refs {refs}')
        cb = [pc for pc in branches_to(k, xnu, refs[0], 0x30)
              if struct.unpack('<I', k.read(pc, 4))[0] & 0xff00001f == 0x35000000]                    # cbnz w0
        if len(cb) != 1:
            D.fail(f'{label}: cbnz w0 into the root-auth panic: {cb}')
        found = {0xfffffff006402120: cmp[0], 0xfffffff006402124: cmp[0] + 4, 0xfffffff0064023a4: tb[0],
                 0xfffffff0064023a8: tb[0] + 4, 0xfffffff0075f196c: cb[0] - 4, 0xfffffff0075f1970: cb[0]}
        if label == 'old':
            if any(m[r] != v for r, v in found.items()):
                D.fail('rootful anchors do not reproduce the verified 16.1 sites')
        else:
            site = found
    # The call before the root-auth cbnz: 16.1 dispatches the vnop inline (blr x8 on a stack vnop_ioctl_args with
    # a_command 0x80046833); a newer kernel may call _VNOP_IOCTL directly with w1 = 0x80046833. Both return the
    # ioctl's error in w0, which the patch replaces with 0.
    # The anchored branches are proven by the anchor rules themselves (unique branch into, or skipping, the error).
    special[(0xfffffff0075f1970, 0)] = {0: 'cbnz w0 into the anchored root-auth panic block'}
    special[(0xfffffff006402124, 0)] = {0: 'b.eq skipping the anchored "not allowed to mount as root" error'}
    special[(0xfffffff0064023a4, 0)] = {0: 'tbnz w0, #14 into the anchored read/write error block'}
    call = site[0xfffffff0075f196c]
    w = struct.unpack('<I', new.read(call, 4))[0]
    if new.read(call, 4).hex() != old.read(m[0xfffffff0075f196c], 4).hex():
        kind, target = branch_target(call, w)
        before = new.read(call - 32, 32)
        if kind != 'bl' or ns_by.get(target) != '_VNOP_IOCTL' or \
                not (bytes.fromhex('61068d52') in before and bytes.fromhex('8100b072') in before):
            D.fail('root-auth call is neither the 16.1 inline dispatch nor _VNOP_IOCTL(rootvp, 0x80046833, ...)')
        oldctx = old.read(m[0xfffffff0075f196c] - 48, 48)
        if not (bytes.fromhex('6a068d52') in oldctx and bytes.fromhex('8a00b072') in oldctx):
            D.fail('16.1 root-auth dispatch lost its 0x80046833 command')
        special[(0xfffffff0075f196c, 0)] = {0: 'blr x8 (inline VNOP_IOCTL 0x80046833) -> bl _VNOP_IOCTL(w1 = 0x80046833)'}
    return site, special


def main():
    old, new = KC(sys.argv[1]), KC(sys.argv[2]); prev = json.load(open(sys.argv[3]))
    m = {int(a, 16): int(b, 16) for a, b in prev['sites'].items()}
    site, notes = {}, {}
    os_by = {v: n for n, v in symbols(old).items()}; ns_by = {v: n for n, v in symbols(new).items()}
    ctx = {'old_by': os_by, 'new_by': ns_by}
    rootful, special = rootful_sites(old, new, m, ns_by)
    for kext, ref in D.CODE:
        if ref in rootful:
            site[ref] = rootful[ref]; notes[hex(ref)] = 'rootful: anchored on its error string'
            continue
        status, where, detail = find_site(old, new, kext, m[ref])
        if status != 'FOUND' or detail not in ('same instruction bytes', 'same shape, different immediates'):
            D.fail(f'{kext} {ref:#x} (old {m[ref]:#x}): {status} {detail}')
        site[ref] = where
        if detail != 'same instruction bytes':
            notes[hex(ref)] = detail
    os_, ns = symbols(old), symbols(new)
    for ref, name in D.EXPORTS.items():
        if os_.get(name) != m[ref]:
            D.fail(f'old {name} is not the mapped {m[ref]:#x}')
        site[ref] = ns[name]
    interrupts = ns['_ml_get_interrupts_enabled']
    otg = [s for s in new.ksegments('com.apple.driver.AppleSynopsysOTGDevice') if s['name'] == '__TEXT_EXEC'][0]
    stubs = [pc for pc in range(otg['addr'], otg['addr'] + otg['size'] - 8, 4)
             if (g := D.stub_got(new, pc)) and struct.unpack('<Q', new.read(g, 8))[0] == interrupts]
    if len(stubs) != 1:
        D.fail(f'{len(stubs)} interrupt-state stubs')
    site[D.INTERRUPT_STUB] = stubs[0]
    for ref, needle in D.STRINGS.items():
        if old.read(m[ref], len(needle)) != needle:
            D.fail(f'old string at {m[ref]:#x}')
        site[ref] = D.string_va(new, needle)
    got = D.stub_got(new, D.bl_target(new, site[D.BUTTON_PC]))
    if got is None or D.stub_got(old, D.bl_target(old, m[D.BUTTON_PC])) != m[D.RESOLVER_GOT]:
        D.fail('button resolver stub')
    resolver = struct.unpack('<Q', new.read(got, 8))[0]
    owner = prev['resolver'].split()[0]
    status, where, detail = find_site(old, new, owner, m[D.RESOLVER], before=0, after=24)
    if status != 'FOUND' or where != resolver:
        D.fail(f'resolver body: {status} {where} vs GOT {resolver:#x}')
    site[D.RESOLVER_GOT], site[D.RESOLVER] = got, resolver
    require_same = set(m) == set(site)
    if not require_same:
        D.fail(f'constant sets differ: {sorted(set(m) ^ set(site))}')
    ctx['site_map'] = {m[r]: site[r] for r in site}
    original, proofs = {}, {}
    for ref, delta, length in ORIG_KEYS:
        key = f'{ref:#x}{delta:+d}' if delta else f'{ref:#x}'
        value, why = record_original(old, new, m[ref] + delta, site[ref] + delta, length, ctx, special.get((ref, delta)))
        if why:
            original[key], proofs[key] = value, why
    report = {'schema': 1, 'reference_kernel': prev['reference_kernel'],
              'kernel': 'derived by tools/derive_base_sites_chained.py from the A9 16.1 map; see PORTING_NOTES.md',
              'sites': {hex(a): hex(b) for a, b in sorted(site.items())},
              'offsets': {hex(D.BUTTON_FILE_OFFSET): hex(new.offset(site[D.BUTTON_PC]))},
              'resolver': f'{owner} function at reference {D.RESOLVER:#x} ({detail}, chained)'}
    if original:
        report['original_bytes'] = original
        report['original_bytes_proofs'] = proofs
        report['site_notes'] = notes
    open(sys.argv[4], 'w').write(json.dumps(report, indent=2) + '\n')
    for key, why in proofs.items():
        print(f'  original bytes {key}: {"; ".join(why)}')
    print(f'{len(site)} constants derived (chained); AppleFirmwareUpdate file offset {new.offset(site[0xfffffff005b0f9b4]):#x}')


if __name__ == '__main__':
    main()
