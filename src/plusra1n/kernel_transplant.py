"""Source donor transplant engine with bounded allocation and ABI hooks.

Driver content is always read from the verified IPSW-derived donor kernel.
The full historical hash is also checked by the outer stage runner.
"""

import base64
import bisect
import collections
import copy
import re
import struct
import xml.etree.ElementTree as ET

from .core import require
from .kc import KC, plist
from .kernel_chestnut import commands, relocations, image_uuid, adrp_page, encode_adrp, signed, xml_value
from .kernel_d2333 import entry_range
from .kernel_base import branch

PARTS = ['__TEXT', '__TEXT_EXEC', '__DATA', '__DATA_CONST']

def fast_symbols(k):
    names, addresses = {}, collections.defaultdict(list)
    for cmd, q, _ in commands(k):
        if cmd != 2:
            continue
        off, count, strings, length = struct.unpack_from('<IIII', k.data, q + 8)
        st = k.data[k.base + strings:k.base + strings + length]
        for i in range(count):
            idx, typ, sect, desc, va = struct.unpack_from('<IBBHQ', k.data, k.base + off + i * 16)
            if not va or typ & 0xe0:
                continue
            name = st[idx:st.find(b'\0', idx)].decode()
            names[name] = va
            addresses[va].append(name)
    return names, addresses

def owner_ranges(k):
    return sorted((s['addr'], s['addr'] + s['size'], n, s['name'])
                  for n, e in k.kexts.items() if e.get('_PrelinkExecutableLoadAddr')
                  for s in k.ksegments(n) if s['size'])

def owner(ranges, va):
    i = bisect.bisect_right(ranges, (va, 1 << 65, '', '')) - 1
    if i >= 0 and ranges[i][0] <= va < ranges[i][1]:
        return ranges[i][2:]
    return ('XNU', None)

def branch_targets(raw, start):
    """Targets of every direct branch (B, BL, B.cond, CBZ/CBNZ, TBZ/TBNZ) in the code `raw` loaded at `start`."""
    out=set()
    for i in range(0,len(raw)-3,4):
        w=struct.unpack_from('<I',raw,i)[0];pc=start+i
        if w&0x7c000000==0x14000000:out.add(pc+signed(w&0x3ffffff,26)*4)
        elif w&0xff000010==0x54000000 or w&0x7e000000==0x34000000:out.add(pc+signed((w>>5)&0x7ffff,19)*4)
        elif w&0x7e000000==0x36000000:out.add(pc+signed((w>>5)&0x3fff,14)*4)
    return out

def ldst_unsigned(w):
    """Decode a load/store with an unsigned 12-bit scaled immediate offset (`ldr/str/ldrs*/prfm ... [xN, #imm]`,
    general or SIMD&FP register). Returns (rt, rn, scale, kind) with kind 'load' (writes general register rt),
    'store' (reads general register rt), 'fp' (rt is a SIMD&FP register) or 'prfm' (rt is a prefetch operation);
    None for any other or unallocated encoding. The byte offset is imm12 << scale."""
    if w & 0x3b000000 != 0x39000000:
        return None
    size, vector, opc = w >> 30, (w >> 26) & 1, (w >> 22) & 3
    rt, rn = w & 31, (w >> 5) & 31
    if vector:
        if opc & 2:
            return (rt, rn, 4, 'fp') if size == 0 else None          # 128-bit q register
        return rt, rn, size, 'fp'
    if opc == 0:
        return rt, rn, size, 'store'
    if opc == 1:
        return rt, rn, size, 'load'
    if opc == 2:
        return (rt, rn, 3, 'prfm') if size == 3 else (rt, rn, size, 'load')
    return (rt, rn, size, 'load') if size < 2 else None

def _overwrites(w, reg):
    """True only for a small set of encodings that write general register `reg` (any width; a W write zero-extends)
    without reading it. Anything unlisted is treated as unknown."""
    if w & 31 != reg:
        return False
    rn, rm = (w >> 5) & 31, (w >> 16) & 31
    if w & 0x1f000000 == 0x10000000:                       # adr / adrp
        return True
    if w & 0x7f800000 in (0x12800000, 0x52800000):         # movn / movz (not movk, which reads)
        return True
    if w & 0x1f000000 == 0x11000000 or w & 0x1f800000 == 0x12000000:   # add/sub imm, logical imm
        return rn != reg
    if w & 0x1f000000 in (0x0a000000, 0x0b000000):         # logical / add-sub shifted or extended register
        return rn != reg and rm != reg
    if w & 0x3b000000 == 0x18000000:                       # ldr literal (general register; not prfm)
        return not (w >> 26) & 1 and w >> 30 != 3
    d = ldst_unsigned(w)
    return d is not None and d[3] == 'load' and d[1] != reg

def register_dead_after(raw, i, reg, window=32):
    """Prove that general register `reg` is dead at byte offset `i` of the code `raw`: walking straight-line code
    forward, it is overwritten (see _overwrites) before any instruction that names `reg` in any register field, and
    before any branch, system instruction or the end of the window/code. False means "not proven"."""
    for j in range(i, min(len(raw) - 3, i + 4 * window), 4):
        w = struct.unpack_from('<I', raw, j)[0]
        if w & 0x1c000000 == 0x14000000:                   # branches, exception generation, system, hints
            return False
        if _overwrites(w, reg):
            return True
        if reg in (w & 31, (w >> 5) & 31, (w >> 10) & 31, (w >> 16) & 31):
            return False
    return False

def adrp_ldst_fold(raw, i, landing, start):
    """For the ADRP at byte offset `i` of `raw` (loaded at `start`): the access scale if it may be folded with the
    following load/store, else None. Foldable means: the next instruction is an unsigned-offset load/store based on
    the ADRP register xR, no direct or indirect branch lands on it, a store does not store xR itself, and xR's page
    value is never observed afterwards (the load overwrites xR, or register_dead_after proves it dead). The caller
    must still check that the final low 12 bits are a multiple of 1 << scale."""
    if i + 8 > len(raw):
        return None
    w, nxt = struct.unpack_from('<II', raw, i)
    reg = w & 31
    d = ldst_unsigned(nxt)
    if d is None or start + i + 4 in landing:
        return None
    rt, rn, scale, kind = d
    if rn != reg or (kind == 'store' and rt == reg):
        return None
    if (kind == 'load' and rt == reg) or register_dead_after(raw, i + 8, reg):
        return scale
    return None

def ldst_fold_final(value, ldst, scale):
    """The folded pair for an ADRP whose page moved to `value` (not page aligned) and the load/store word `ldst` of
    access scale `scale`: (final address, new ADRP page, new load/store word), or None when the final address's low
    12 bits are not a multiple of the access size (the scaled immediate cannot express it; keep the veneer)."""
    final = value + (((ldst >> 10) & 4095) << scale)
    if final % (1 << scale):
        return None
    return final, final & ~4095, (ldst & ~(4095 << 10)) | (((final & 4095) >> scale) << 10)

def indirect_landings(raw, start, read, code_pointers=()):
    """Addresses in the code `raw` (loaded at `start`) that execution can reach without a direct branch: ADR targets,
    `code_pointers` that fall inside the code, and every entry of the ADR-relative jump tables
    (`adr xB, L; ...; ldr{b,h,sw} wE, [xT, xI]; ...; add xB, xB, xE, lsl #2; br xB`). Each jump table is decoded from
    its bounds check (`cmp wI, #N` then `b.hi`) and its table address (ADRP/ADD of xT); a table that cannot be decoded
    stops the build, because an unknown landing could fall between an ADRP and the ADD it is folded into."""
    end = start + len(raw); out = {v for v in code_pointers if start <= v < end}
    word = lambda i: struct.unpack_from('<I', raw, i)[0] if 0 <= i <= len(raw) - 4 else None
    for i in range(0, len(raw) - 3, 4):
        w = word(i)
        if w & 0x9f000000 != 0x10000000:
            continue
        target = start + i + signed(((w >> 29) & 3) | (((w >> 5) & 0x7ffff) << 2), 21)
        out.add(target)
        reg = w & 31
        br = next((k for k in range(1, 9) if word(i + 4 * k) is not None
                   and word(i + 4 * k) & 0xfffffc1f == 0xd61f0000 and (word(i + 4 * k) >> 5) & 31 == reg), None)
        if br is None:
            continue
        window = [(j, word(j)) for j in range(i - 64, i + 4 * br, 4) if word(j) is not None]
        load = [(j, x) for j, x in window if x & 0xffe00c00 in (0x38600800, 0x78600800, 0xb8a00800)]   # ldrb/ldrh/ldrsw reg
        require(load, f'Jump table at {start + i:#x}: cannot find its table load.')
        j, x = load[-1]                                  # the table load nearest the br (earlier ones are other switches)
        size = {0x38600800: 1, 0x78600800: 2, 0xb8a00800: 4}[x & 0xffe00c00]
        tbl_reg = (x >> 5) & 31
        tbl = None
        for k, y in window:
            if k < j and y & 0x9f000000 == 0x90000000 and y & 31 == tbl_reg:
                z = word(k + 4)
                if z is not None and z & 0xffc00000 == 0x91000000 and (z >> 5) & 31 == tbl_reg and z & 31 == tbl_reg:
                    tbl = adrp_page(y, start + k) + ((z >> 10) & 0xfff)
        cmp = [y for k, y in window if k < j and y & 0x7f80001f == 0x7100001f]                 # cmp wI/xI, #imm
        require(tbl is not None, f'Jump table at {start + i:#x}: cannot find its table address.')
        # Bound from the switch's `cmp`; without one nearby, read a generous over-estimate. Extra landings only cost
        # folds (more veneers), never correctness, so only entries that land inside the code are kept.
        count = ((cmp[-1] >> 10) & 0xfff) + 1 if cmp else (256 if size == 1 else 1024)
        try:
            data = read(tbl, count * size)
        except Exception:
            data = read(tbl, 256 * size); count = 256
        for n in range(count):
            entry = int.from_bytes(data[n * size:(n + 1) * size], 'little', signed=(size == 4))
            if start <= target + entry * 4 < end:
                out.add(target + entry * 4)
    return out

def xml_replace_entry(k, name, entry, source=None):
    """Replace the prelink entry of `name` in k.xml (or in `source`, XML bytes derived from it) by `entry`."""
    source=k.xml if source is None else source
    a,z=entry_range(source,name)
    removed=source[a:z]
    xml=source[:a]+xml_value(entry).encode()+source[z:]
    ids=set(re.findall(rb'\bID="([^"]+)"',removed))
    root=ET.fromstring(source)
    defs={e.attrib['ID']:e for e in root.iter() if 'ID' in e.attrib}
    def val(e):
        if 'IDREF' in e.attrib:return val(defs[e.attrib['IDREF']])
        if e.tag=='dict':
            es=list(e);return {es[i].text:val(es[i+1]) for i in range(0,len(es),2)}
        if e.tag in ('array','set'):return [val(x) for x in e]
        if e.tag=='integer':return int(e.text or '0',0)
        if e.tag=='data':return base64.b64decode(e.text or '')
        if e.tag=='true':return True
        if e.tag=='false':return False
        return e.text or ''
    inlined=0
    for ident in ids:
        pattern=rb'<\w+\b[^>]*\bIDREF="'+re.escape(ident)+rb'"[^>]*/>'
        replacement=xml_value(val(defs[ident.decode()])).encode()
        xml,count=re.subn(pattern,lambda m:replacement,xml)
        inlined+=count
    require(not ids&set(re.findall(rb'\bIDREF="([^"]+)"',xml)), 'Dangling removed XML definition')
    return xml,inlined

def apply(source, donor, work, OLD, NAME, SOURCE_MARKER, TARGET_MARKER=None,
          preserve_text_span=True, registration_only=False, full_donor_metadata=True,
          private_bindings=None, private_review=None, slot_overrides=None,
          extra_donor_slots=None, donor_word_patches=None, finalize=None, non_instruction_words=None,
          skip_donor_slots=None, expanded_segments=None, entry_transform=None, version_marker=True,
          same_bundle=False, rebind_words=None, evict=None, fold_adrp_add=False,
          fold_adrp_ldst=False):
    """Transplant donor bundle NAME into the allocation of bundle OLD of `source`; writes work/kernelcache.raw.

    version_marker (default True, used by every iOS 16 chain stage): the source must contain SOURCE_MARKER exactly
    once and it is rewritten to TARGET_MARKER. False is an explicit opt-out for kernels that never carried a chain
    marker (the stock iOS 17 kernel re-host, kernel_rehost): both markers must then be None and no byte outside the
    reclaimed allocation and the prelink XML changes.

    same_bundle, rebind_words, evict (defaults: off; only the iOS 17 re-host's R3a uses them) replace a kext that other
    kexts depend on by a donor with the same bundle id:
    - same_bundle=True: NAME may equal OLD (the donor replaces the kernel's own copy of that bundle);
    - rebind_words {va: (old target, donor VA)}: pointer words outside the allocation that point into it; each must
      still hold `old target` and is rewritten to the donor VA's new place. These words are the only bytes outside the
      allocation and the prelink XML that change;
    - evict [bundle ids]: kexts made unable to load (IOKitPersonalities and OSBundleRequired dropped from their
      prelink entries; nothing outside `evict` may list them as a library); their pointers into the allocation stay,
      stale, and are counted. Their code and data are not touched.
    Every kext that lists OLD as a library must own a rebind word or be evicted, and every pointer into the
    allocation must be a rebind word or belong to an evicted kext.

    fold_adrp_add (default off): an ADRP whose segment moves by a non-page amount normally gets a 12-byte veneer in
    the slot's spare __TEXT_EXEC. With this on, an ADRP immediately followed by ADD of the same register into itself
    (and no direct branch landing on that ADD) is rewritten in place to form the final address, so a donor with
    thousands of string references fits a slot with little spare code space (R3a). Other ADRPs still use veneers.

    fold_adrp_ldst (default off): likewise for an ADRP xR immediately followed by an unsigned-offset load or store
    (any size, general or SIMD&FP) based on xR, with no direct or indirect branch landing on the load/store, when xR's
    page value is provably never observed again (the load overwrites xR, or a straight-line scan shows xR overwritten
    before any use; see adrp_ldst_fold). A store of xR itself never folds. The final address's low 12 bits must be a
    multiple of the access size, or the ADRP keeps its veneer.
    """
    if not version_marker:
        require(SOURCE_MARKER is None and TARGET_MARKER is None, 'Markers given with version_marker=False')
    OUT = work
    k, d = KC(source), KC(donor)
    old={s['name']:s for s in k.ksegments(OLD)}
    ds={s['name']:s for s in d.ksegments(NAME)}
    rebind_words=dict(rebind_words or {});evict=list(evict or [])
    if rebind_words or evict:
        kowners=owner_ranges(k)
        require(len(set(evict))==len(evict) and all(n in k.kexts and n not in (OLD,NAME) for n in evict),'Bad eviction list')
        for n,e in k.kexts.items():
            require(n in evict or not set(evict)&set(e.get('OSBundleLibraries',{})),'Evicted bundle has dependent '+n)
        allowed_dependents=set(evict)|{owner(kowners,a)[0] for a in rebind_words}
    else:
        allowed_dependents=set()
    require(not {n for n,e in k.kexts.items() if OLD in e.get('OSBundleLibraries',{})}-allowed_dependents,
            'Orion has dependent bundle')
    require(NAME not in k.kexts or (same_bundle and NAME==OLD),'Amp already present')
    # Preserve page offsets where capacity permits; otherwise exact page values
    # are reconstructed by a small ADRP+ADD veneer, as in the working DS2 port.
    dst={}
    for n in PARTS:
        pad=(ds[n]['addr']-old[n]['addr'])%4096
        dst[n]=old[n]['addr']+(pad if ds[n]['size']+pad<=old[n]['size'] else 0)
        if preserve_text_span and n=='__TEXT':
            # The physical header itself must stay at the original scan
            # address. Page alignment is secondary; use ADRP veneers instead.
            dst[n]=old[n]['addr']
        require(dst[n]+ds[n]['size']<=old[n]['addr']+old[n]['size'],'Image does not fit '+n)
    def inside_old(a):return any(old[n]['addr']<=a<old[n]['addr']+old[n]['size'] for n in PARTS)
    def local(a):
        for n in PARTS:
            s=ds[n]
            if s['addr']<=a<s['addr']+s['size']:return dst[n]+a-s['addr']
        return None
    def page_owner(a):
        ns=[n for n in PARTS if ds[n]['addr']&~4095<=a<(ds[n]['addr']+ds[n]['size']+4095)&~4095]
        require(len(ns)==1,'Ambiguous ADRP page '+hex(a))
        return ns[0]
    out=bytearray(k.data)
    def write(a,blob):
        require(any(old[n]['addr']<=a and a+len(blob)<=old[n]['addr']+old[n]['size'] for n in PARTS),
                'Write outside reclaimed Orion allocation '+hex(a))
        off=k.offset(a);out[off:off+len(blob)]=blob
    for n in PARTS:
        write(old[n]['addr'],bytes(old[n]['size']))
        write(dst[n],d.read(ds[n]['addr'],ds[n]['size']))
    db,dr=relocations(d);kb,kr=relocations(k)
    dn,da=fast_symbols(d);kn,ka=fast_symbols(k)
    ranges=owner_ranges(d)
    uuids={};ptrs=[];newrel=[];rebound=[];stale={}
    for off in kr:
        a=kb+off
        if inside_old(a):continue
        v=struct.unpack('<Q',k.read(a,8))[0]
        if inside_old(v) and a in rebind_words:
            require(v==rebind_words[a][0],'Rebind word changed '+hex(a))
            rebound.append(a)
        elif inside_old(v) and evict and owner(kowners,a)[0] in evict:
            stale[owner(kowners,a)[0]]=stale.get(owner(kowners,a)[0],0)+1
        else:
            require(not inside_old(v),'External pointer into Orion '+hex(a))
        newrel.append(off)
    require(sorted(rebound)==sorted(rebind_words),'Rebind word is not a pointer into Orion')
    if extra_donor_slots:
        require(not set(extra_donor_slots)&set(dr),'Extra donor relocation already exists')
        dr=dr+list(extra_donor_slots)
    for off in dr:
        a=db+off;na=local(a)
        if na is None or (skip_donor_slots and a in skip_donor_slots):continue
        v=struct.unpack('<Q',d.read(a,8))[0];nv=local(v);kind='internal'
        if slot_overrides is not None and a in slot_overrides:
            override=slot_overrides[a]
            nv=local(override['target']) if override['kind']=='donor-local' else override['target']
            require(nv is not None,'Unmapped ABI override')
            write(na,struct.pack('<Q',nv));newrel.append(na-kb)
            ptrs.append(dict(old_slot=hex(a),new_slot=hex(na),old_target=hex(v),new_target=hex(nv),kind='ABI vtable override: '+override['kind']))
            continue
        if nv is None:
            vals={kn[n] for n in da.get(v,[]) if n in kn}
            if vals:
                require(len(vals)==1,'Conflicting XNU export aliases')
                nv=next(iter(vals));kind='XNU export'
            else:
                dep,segname=owner(ranges,v)
                require(dep in d.kexts and dep in k.kexts,'Unknown native dependency '+hex(v))
                if private_bindings is not None and v in private_bindings:
                    nv=private_bindings[v];kind='reviewed cross-version dependency'
                    write(na,struct.pack('<Q',nv));newrel.append(na-kb)
                    ptrs.append(dict(old_slot=hex(a),new_slot=hex(na),old_target=hex(v),new_target=hex(nv),kind=kind))
                    continue
                du=image_uuid(d,d.kexts[dep]['_PrelinkExecutableLoadAddr'])
                ku=image_uuid(k,k.kexts[dep]['_PrelinkExecutableLoadAddr'])
                require(du==ku,'Native dependency UUID differs '+dep)
                shape=lambda ss:[(s['name'],s['size'],s['vmsize'],
                    [(t['name'],t['addr']-s['addr'],t['size']) for t in s['sections']]) for s in ss]
                require(shape(d.ksegments(dep))==shape(k.ksegments(dep)),
                        'Native dependency section layout differs '+dep)
                a_seg=next(s for s in d.ksegments(dep) if s['name']==segname)
                b_seg=next(s for s in k.ksegments(dep) if s['name']==segname)
                require(v-a_seg['addr']<b_seg['size'],'Native dependency segment differs')
                nv=b_seg['addr']+v-a_seg['addr'];kind='identical-UUID dependency'
                uuids[dep]=du.hex()
        write(na,struct.pack('<Q',nv));newrel.append(na-kb)
        ptrs.append(dict(old_slot=hex(a),new_slot=hex(na),old_target=hex(v),new_target=hex(nv),kind=kind))
    rebinds=[]
    for a,(was,target) in sorted(rebind_words.items()):
        nv=local(target)
        require(nv is not None and not inside_old(a),'Rebind target outside the donor '+hex(target))
        off=k.offset(a);out[off:off+8]=struct.pack('<Q',nv)
        rebinds.append(dict(slot=hex(a),old_target=hex(was),donor_target=hex(target),new_target=hex(nv)))
    dk=d.kexts[NAME]['_PrelinkKmodInfo']
    require(dk+156-db not in dr,'kmod.address would receive a duplicate slide')
    write(local(dk)+156,struct.pack('<Q',dst['__TEXT']))
    code=ds['__TEXT_EXEC'];raw=d.read(code['addr'],code['size'])
    tail=dst['__TEXT_EXEC']+((code['size']+3)&~3)
    adrp=[]
    landing=set()
    if fold_adrp_add or fold_adrp_ldst:
        code_pointers=[struct.unpack('<Q',d.read(db+off,8))[0] for off in dr]
        landing=branch_targets(raw,code['addr'])|indirect_landings(raw,code['addr'],d.read,code_pointers)
    for i in range(0,len(raw),4):
        pc=code['addr']+i;npc=local(pc);w=struct.unpack_from('<I',raw,i)[0]
        if w&0x9f000000==0x90000000:
            page=adrp_page(w,pc);n=page_owner(page);reg=w&31
            require(reg not in (30,31),'Unexpected ADRP destination')
            value=page+dst[n]-ds[n]['addr']
            nxt=struct.unpack_from('<I',raw,i+4)[0] if fold_adrp_add and i+8<=len(raw) else None
            ldst_final=None
            scale=adrp_ldst_fold(raw,i,landing,code['addr']) if fold_adrp_ldst else None
            if scale is not None:
                ldst_final=ldst_fold_final(value,struct.unpack_from('<I',raw,i+4)[0],scale)
            if value%4096==0:
                write(npc,struct.pack('<I',encode_adrp(w,npc,value)))
                adrp.append(dict(pc=hex(npc),value=hex(value),kind='page'))
            elif (nxt is not None and nxt&0xffc00000==0x91000000 and (nxt>>5)&31==reg and nxt&31==reg
                  and pc+4 not in landing):
                # ADRP xR / ADD xR, xR, #lo12 (64-bit, unshifted), nothing branches to the ADD: xR's page value is
                # never observed, so the pair can form the final address itself without a veneer.
                final=value+((nxt>>10)&4095)
                write(npc,struct.pack('<II',encode_adrp(w,npc,final&~4095),(nxt&~(4095<<10))|((final&4095)<<10)))
                adrp.append(dict(pc=hex(npc),value=hex(final),kind='page-add-fold'))
            elif ldst_final is not None:
                # ADRP xR / LDR|STR [xR, #imm] with xR's page value never observed: the pair forms the final address.
                final,new_page,new_ldst=ldst_final
                write(npc,struct.pack('<II',encode_adrp(w,npc,new_page),new_ldst))
                adrp.append(dict(pc=hex(npc),value=hex(final),kind='page-ldst-fold'))
            else:
                require(tail+12<=old['__TEXT_EXEC']['addr']+old['__TEXT_EXEC']['size'],'Veneer overflow')
                add=0x91000000|((value&4095)<<10)|(reg<<5)|reg
                write(tail,struct.pack('<II',encode_adrp(w,tail,value&~4095),add)+branch(tail+8,npc+4))
                write(npc,branch(npc,tail))
                adrp.append(dict(pc=hex(npc),value=hex(value),veneer=hex(tail),kind='page-value-veneer'))
                tail+=12
        elif w&0x7c000000==0x14000000:
            target=pc+signed(w&0x3ffffff,26)*4
            require(code['addr']<=target<code['addr']+code['size'],'External direct donor branch')
        elif w&0x9f000000==0x10000000:
            delta=signed(((w>>29)&3)|(((w>>5)&0x7ffff)<<2),21)
            require(local(pc+delta)==npc+delta,'External donor ADR')
        elif w&0x3b000000==0x18000000:
            delta=signed((w>>5)&0x7ffff,19)*4
            require(local(pc+delta)==npc+delta,'External donor literal')
    adaptation=[]
    for p in donor_word_patches or []:
        a=p['va'];require(d.read(a,4)==struct.pack('<I',p['old']),'Donor ABI instruction differs')
        require(bytes(out[k.offset(local(a)):k.offset(local(a))+4])==d.read(a,4),'ABI patch overlaps relocated code/pointer')
        write(local(a),struct.pack('<I',p['new']))
        adaptation.append({**p,'va':hex(a),'destination':hex(local(a))})
    if finalize is not None:
        finished=finalize(k,d,out,local,dst,tail,write)
        require(len(finished) in (2,3),'Unexpected finalizer result')
        tail,extra=finished[:2]
        if len(finished)==3:
            for va in finished[2]:
                require(inside_old(va) and va%8==0,'Invalid additional relocation')
                newrel.append(va-kb)
        adaptation.extend(extra)
    # No other driver's executable may branch into the reclaimed code allocation.
    direct_audit=0
    for n,e in k.kexts.items():
        if n==OLD or not e.get('_PrelinkExecutableLoadAddr'):continue
        for s in k.ksegments(n):
            if s['name']!='__TEXT_EXEC':continue
            buf=k.read(s['addr'],s['size'])
            # Imported helpers can end with non-instruction string bytes.
            # A trailing 1..3 bytes cannot encode an ARM64 instruction.
            for i in range(0,len(buf)-3,4):
                w=struct.unpack_from('<I',buf,i)[0]
                if w&0x7c000000==0x14000000:
                    target=s['addr']+i+signed(w&0x3ffffff,26)*4
                    if inside_old(target) and non_instruction_words and s['addr']+i in non_instruction_words:
                        require(k.read(s['addr']+i,8).hex()==non_instruction_words[s['addr']+i]['bytes'], 'Reviewed literal changed')
                        continue
                    require(not inside_old(target),'External code branch into Orion')
                    direct_audit+=1
    head=dst['__TEXT'];header_len=32+struct.unpack('<I',d.read(ds['__TEXT']['addr']+20,4))[0]
    header=bytearray(out[k.offset(head):k.offset(head)+header_len])
    for cmd,q,size in commands(d,ds['__TEXT']['addr']):
        if cmd!=25:continue
        q-=d.offset(ds['__TEXT']['addr']);n=header[q+8:q+24].split(b'\0')[0].decode()
        if n=='__LINKEDIT':
            require(ds[n]['size']==0,'Nonempty donor LINKEDIT')
            va=dst['__DATA_CONST']+ds['__DATA_CONST']['size']
        else:va=dst[n]
        vmsize=tail-va if n=='__TEXT_EXEC' else ds[n]['vmsize']
        filesize=tail-va if n=='__TEXT_EXEC' else ds[n]['size']
        if expanded_segments and n in expanded_segments:
            require(n not in ('__TEXT','__TEXT_EXEC','__LINKEDIT'),'Unsupported segment expansion')
            require(ds[n]['size']<=expanded_segments[n]<=old[n]['addr']+old[n]['size']-va,'Expanded segment exceeds allocation')
            vmsize=filesize=expanded_segments[n]
        struct.pack_into('<QQ',header,q+24,va,vmsize)
        struct.pack_into('<QQ',header,q+40,va-head,filesize)
        if preserve_text_span and n=='__TEXT':
            # KCGEN kalloc_type_view_parse walks physical __PRELINK_TEXT using
            # round_up(__TEXT.filesize,64), not the XML kext addresses. Keeping
            # only the shorter donor size creates a false end-of-list marker.
            struct.pack_into('<Q',header,q+32,old[n]['vmsize'])
            struct.pack_into('<Q',header,q+48,old[n]['size'])
        if preserve_text_span and n=='__LINKEDIT':
            # This is a discarded zero-length segment. Retain the original
            # allocation's descriptor instead of inventing an interior endpoint.
            original_q=next(z for c,z,sz in commands(k,old['__TEXT']['addr'])
                if c==25 and k.data[z+8:z+24].split(b'\0')[0]==b'__LINKEDIT')
            header[q:q+size]=k.data[original_q:original_q+size]
        for j in range(struct.unpack_from('<I',header,q+64)[0]):
            z=q+72+j*80;oldva=struct.unpack_from('<Q',header,z+32)[0];va=local(oldva)
            require(va is not None,'Unmapped embedded section')
            struct.pack_into('<Q',header,z+32,va)
            if struct.unpack_from('<I',header,z+48)[0]:struct.pack_into('<I',header,z+48,va-head)
    write(head,header)
    entry={n:copy.deepcopy(d.kexts[NAME][n]) for n in ['CFBundleIdentifier','CFBundleName','CFBundleExecutable',
        'CFBundleVersion','CFBundlePackageType','OSBundleLibraries','IOKitPersonalities','_PrelinkBundlePath','_PrelinkExecutableSize']
        if n in d.kexts[NAME]}   # a library-only donor (16.x AppleEmbeddedPCIE) has no IOKitPersonalities
    if full_donor_metadata:
        entry=copy.deepcopy(d.kexts[NAME])
    entry.update(_PrelinkExecutableLoadAddr=head,_PrelinkExecutableSourceAddr=head,
                 _PrelinkKmodInfo=local(dk),OSBundleRequired='Root')
    if preserve_text_span:
        entry['_PrelinkExecutableSize']=old['__TEXT']['size']
    if full_donor_metadata:
        # Match the actual donor's loading policy; do not force an early Root
        # load merely because this is a transplanted driver.
        if 'OSBundleRequired' not in d.kexts[NAME]:entry.pop('OSBundleRequired',None)
    if registration_only:
        entry.pop('IOKitPersonalities',None)
        entry.pop('OSBundleRequired',None)
    if entry_transform is not None:
        entry_transform(entry)
    xml,inlined=xml_replace_entry(k,OLD,entry)
    evicted={}
    for n in evict:
        evicted[n]=copy.deepcopy(k.kexts[n])
        evicted[n].pop('IOKitPersonalities',None);evicted[n].pop('OSBundleRequired',None)
        xml,more=xml_replace_entry(k,n,evicted[n],xml)
        inlined+=more
    require(len(newrel)==len(set(newrel)),'Duplicate relocation slots')
    packed=struct.pack('<I',len(newrel))+struct.pack('<'+'I'*len(newrel),*newrel)
    xml,count=re.subn(rb'(<key>_PrelinkLinkKASLROffsets</key><data>)[A-Za-z0-9+/=\s]*(</data>)',
        lambda m:m[1]+base64.b64encode(packed)+m[2],xml)
    require(count==1,'Missing KASLR offset array')
    original=plist(k.xml);parsed=plist(xml)
    expected=copy.deepcopy(original)
    expected['_PrelinkInfoDictionary']=[entry if e['CFBundleIdentifier']==OLD else e for e in expected['_PrelinkInfoDictionary']]
    if evict:
        expected['_PrelinkInfoDictionary']=[evicted.get(e['CFBundleIdentifier'],e) for e in expected['_PrelinkInfoDictionary']]
    expected['_PrelinkLinkKASLROffsets']=packed
    require(parsed==expected,'Unrelated metadata changed')
    info=next(s for s in k.segments if s['name']=='__PRELINK_INFO')
    require(len(xml)<=info['size'],'Prelink XML exceeds existing allocation')
    at=k.offset(info['addr']);out[at:at+info['size']]=xml.ljust(info['size'],b'\0')
    allowed=[(k.offset(old[n]['addr']),k.offset(old[n]['addr'])+old[n]['size']) for n in PARTS]
    allowed += [(at,at+info['size'])]
    allowed += [(k.offset(a),k.offset(a)+8) for a in rebind_words]
    if version_marker:
        marker=SOURCE_MARKER
        newmarker=TARGET_MARKER or (b'\x1b[35mAU3:%.128s\x1b[0m\n\0' if preserve_text_span
                   else b'\x1b[35mAU2:%.128s\x1b[0m\n\0')
        require(k.data.count(marker)==1,'AG1 version marker differs')
        ma=k.data.index(marker);out[ma:ma+len(marker)]=newmarker
        allowed += [(ma,ma+len(marker))]
    restored=bytearray(out)
    for a,z in allowed:restored[a:z]=k.data[a:z]
    require(restored==k.data and len(out)==len(k.data),'Changed bytes outside explicit allocations')
    (OUT/'kernelcache.raw').write_bytes(out)
    v=KC(OUT/'kernelcache.raw')
    require(v.segments==k.segments and len(v.kexts)==len(k.kexts),'Outer Mach-O layout changed')
    for n in k.kexts:
        if n==OLD:continue
        require(v.kexts[n]==(evicted[n] if n in evicted else k.kexts[n]),'Unrelated metadata differs')
        for s in k.ksegments(n):
            # A few original codeless kpi aliases expose a zero-VA LINKEDIT;
            # these have no mapped driver bytes and are preserved via metadata.
            if s['size'] and s['addr']:
                mine=v.read(s['addr'],s['size'])
                if rebind_words:
                    mine=bytearray(mine)
                    for a in rebind_words:
                        if s['addr']<=a<s['addr']+s['size']:
                            mine[a-s['addr']:a-s['addr']+8]=k.read(a,8)
                    mine=bytes(mine)
                require(mine==k.read(s['addr'],s['size']),'Unrelated driver bytes differ '+n)
    return bytes(out), {
        'replaced_bundle': OLD, 'donor_bundle': NAME, 'identical_UUID_dependencies': uuids,
        'XML_bytes': len(xml), 'XML_capacity': info['size'], 'shared_XML_references_inlined': inlined,
        'rebound_pointer_count': len(ptrs), 'relocation_count': len(newrel),
        'destination': {n: {'addr': hex(dst[n]), 'size': ds[n]['size'], 'capacity': old[n]['addr']+old[n]['size']-dst[n]} for n in PARTS},
        'veneer_end': hex(tail), 'allowed_raw_ranges': allowed, 'private_dependency_review': private_review,
        'ABI_adaptation': adaptation, 'other_driver_direct_branches_checked': direct_audit,
        **({'rebound_dependent_words': rebinds, 'evicted': sorted(evicted), 'stale_evicted_pointers': stale}
           if rebind_words or evict else {}),
    }
