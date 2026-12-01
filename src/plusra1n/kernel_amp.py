"""NT7: transplant the N66 15.8.8 AppleCS35L19Amp (speaker amp + Taptic) into the 16.1 AppleCS42L81Audio slot.

Driven entirely by cs35l19-abi.json (derived and proven by tools/derive_cs35l19_profile.py). On top of the generic
slot transplant (kernel_transplant.apply) this:
* binds all 188 private targets (186 proven bindings; 2 targets are clones placed in the slot);
* rewrites every `this`-relative field/virtual immediate and the class size (donor_word_patches);
* rebuilds the class vtable in the 16.1 layout from the native 16.1 parent table, in place (+1 slot);
* rebuilds the __kalloc_type signature on the native 16.1 parent prefix;
* clones the legacy CS codec config decoder (as NT6/MC1 does) and a pure math helper with no 16.1 copy.
Every step re-checks its inputs against the profile; nothing is guessed at build time.
"""
import struct

from .core import load_json, require
from .kc import KC
from .kernel_chestnut import adrp_page, signed, relocations
from .kernel_maggie import adr, bl
from .kernel_transplant import apply as transplant, fast_symbols

SLOT, DONOR = 'com.apple.driver.AppleCS42L81Audio', 'com.apple.driver.AppleCS35L19Amp'
EA = 'com.apple.driver.AppleEmbeddedAudio'


def slot_map(s):
    if s < 180:
        return s
    require(not 331 <= s <= 332, f'Donor overrides removed vtable slot {s}.')
    return s + 3 if s <= 330 else s + 1


def table(kc, base, slots):
    return [struct.unpack('<Q', kc.read(base + 16 + 8 * i, 8))[0] for i in range(slots)]


def kalloc_signature(kc, bundle, site):
    for seg in kc.ksegments(bundle):
        for sect in seg['sections']:
            if sect['name'] != '__kalloc_type':
                continue
            for a in range(sect['addr'], sect['addr'] + sect['size'], 64):
                name = kc.read(struct.unpack('<Q', kc.read(a + 16, 8))[0], 128).split(b'\0')[0].decode()
                if name == site:
                    return a, kc.read(struct.unpack('<Q', kc.read(a + 32, 8))[0], 2048).split(b'\0')[0]
    raise ValueError(f'No __kalloc_type site {site} in {bundle}')


def clone_decoder(d, start, size, dest, names16, by_addr15, private):
    """kernel_microphone's legacy-decoder clone, verbatim in behaviour: strings into a pool after the code via ADR,
    B/BL to import stubs rebound by export name (or the reviewed decoder-private mapping)."""
    raw = bytearray(d.read(start, size)); words = list(struct.unpack(f'<{size // 4}I', raw))
    targets = set()
    for i, w in enumerate(words):
        pc = start + 4 * i
        if w & 0x7c000000 == 0x14000000:
            targets.add(pc + 4 * signed(w & 0x3ffffff, 26))
        elif w & 0xff000010 == 0x54000000 or w & 0x7e000000 == 0x34000000:
            targets.add(pc + 4 * signed((w >> 5) & 0x7ffff, 19))
    strings, pool = {}, bytearray()
    for i, w in enumerate(words):
        pc, npc = start + 4 * i, dest + 4 * i
        if w & 0x9f000000 == 0x90000000:
            v = words[i + 1]; reg = w & 31
            require(v & 0xffc003ff == 0x91000000 | (reg << 5) | reg and pc + 4 not in targets, 'Unexpected decoder ADRP form.')
            target = adrp_page(w, pc) + ((v >> 10) & 4095)
            if target not in strings:
                s = d.read(target, 256).split(b'\0')[0] + b'\0'
                require(len(s) < 256, 'Decoder string too long.')
                strings[target] = dest + size + len(pool); pool.extend(s)
            struct.pack_into('<II', raw, 4 * i, adr(npc, strings[target], reg), 0xd503201f)
        elif w & 0x7c000000 == 0x14000000:
            target = pc + 4 * signed(w & 0x3ffffff, 26)
            if start <= target < start + size:
                continue
            a, b, _ = struct.unpack('<III', d.read(target, 12))
            require(a & 0x9f000000 == 0x90000000 and b & 0xffc00000 == 0xf9400000, 'Decoder call is not an import stub.')
            real = struct.unpack('<Q', d.read(adrp_page(a, target) + ((b >> 10) & 4095) * 8, 8))[0]
            vals = {names16[n] for n in by_addr15.get(real, []) if n in names16}
            if vals:
                require(len(vals) == 1, 'Ambiguous decoder export.'); value = vals.pop()
            else:
                require(real == private[0], f'Unreviewed decoder import {real:#x}.'); value = private[1]
            struct.pack_into('<I', raw, 4 * i, struct.unpack('<I', bl(npc, value))[0])
    return bytes(raw) + bytes(pool)


def apply(source, donor, work, profile_path, before_marker, after_marker):
    plan = load_json(profile_path)
    require(plan['donor'] == DONOR and plan['slot'] == SLOT, 'cs35l19-abi.json is for another transplant.')
    k, d = KC(source), KC(donor)
    names16, _ = fast_symbols(k); _, by_addr15 = fast_symbols(d)
    old = {s['name']: s for s in k.ksegments(SLOT)}
    ds = {s['name']: s for s in d.ksegments(DONOR)}
    # --- clones at the end of the slot's code allocation (fixed addresses, so bindings can point at them)
    exec_end = old['__TEXT_EXEC']['addr'] + old['__TEXT_EXEC']['size']
    clones = {int(a, 16): c for a, c in plan['clones'].items()}
    blobs, cursor = {}, exec_end
    for target, c in sorted(clones.items(), reverse=True):
        if c['kind'] == 'pure':
            body = d.read(target, c['size'])
            for i in range(0, len(body), 4):
                w = struct.unpack_from('<I', body, i)[0]
                require(not (w & 0x9f000000 in (0x90000000, 0x10000000) or w & 0x7c000000 == 0x14000000
                             or w & 0xff000010 == 0x54000000 or w & 0x7e000000 in (0x34000000, 0x36000000)
                             or w & 0x3b000000 == 0x18000000), f'Clone {target:#x} is not position independent.')
            size = len(body)
        else:
            # size probe at a realistic address (calls must stay encodable); the size does not depend on it
            probe = clone_decoder(d, target, c['size'], exec_end - 0x4000, names16, by_addr15,
                                  tuple(int(x, 16) for x in c['decoder_private']))
            size = len(probe)
        cursor = (cursor - size) & ~15
        blobs[target] = cursor
    clone_floor = min(blobs.values())
    clone_code = {}
    for target, c in clones.items():
        dest = blobs[target]
        clone_code[dest] = (d.read(target, c['size']) if c['kind'] == 'pure' else
                            clone_decoder(d, target, c['size'], dest, names16, by_addr15,
                                          tuple(int(x, 16) for x in c['decoder_private'])))
    private = {int(a, 16): int(b, 16) for a, b in plan['bindings'].items()}
    private.update({t: blobs[t] for t in clones})
    # --- vtable in the 16.1 layout, built from the native 16.1 parent table
    vt = plan['vtable']; vt15, p15, p16 = int(vt['donor'], 16), int(vt['parent15'], 16), int(vt['parent16'], 16)
    own, parent15, parent16 = table(d, vt15, vt['donor_slots']), table(d, p15, 359), table(k, p16, vt['parent16_slots'])
    new = [{'kind': 'native', 'target': x} for x in parent16]
    for i, x in enumerate(own):
        if i < len(parent15) and x == parent15[i]:
            continue                                            # inherited: the 16.1 parent's entry is already there
        j = slot_map(i)
        inside = ds['__TEXT_EXEC']['addr'] <= x < ds['__TEXT_EXEC']['addr'] + ds['__TEXT_EXEC']['size']
        value = {'kind': 'donor-local', 'target': x} if inside else {'kind': 'native', 'target': private[x]}
        if j < len(new):
            new[j] = value
        else:
            require(j == len(new), 'Vtable rebuild left a gap.'); new.append(value)
    require(len(new) == vt['donor_slots'] + 1, 'Rebuilt vtable has an unexpected length.')
    base, fixups = relocations(d); fixset = {base + f for f in fixups}
    overrides, extra = {}, []
    for j, v in enumerate(new):
        p = vt15 + 16 + 8 * j
        overrides[p] = v
        if p not in fixset:
            require(d.read(p, 8) == bytes(8), 'In-place vtable growth would overwrite data.'); extra.append(p - base)
    # --- typed allocation signature on the native 16.1 parent prefix
    ka = plan['kalloc']
    desc, sig15 = kalloc_signature(d, DONOR, ka['site'])
    require(desc == int(ka['descriptor'], 16), 'kalloc_type descriptor moved.')
    _, parent_sig15 = kalloc_signature(d, EA, ka['parent_site'])
    _, parent_sig16 = kalloc_signature(k, EA, ka['parent_site'])
    require(sig15.startswith(parent_sig15), 'Donor kalloc signature does not extend its parent.')
    sig16 = parent_sig16 + sig15[len(parent_sig15):]
    require(len(sig16) == (plan['instance_size'][1] + 7) // 8, 'Rebuilt kalloc signature has the wrong length.')
    sig_address = old['__TEXT']['addr'] + ds['__TEXT']['size'] + 16
    require(sig_address + len(sig16) + 1 <= old['__TEXT']['addr'] + old['__TEXT']['size'], 'No room for the signature.')
    overrides[desc + 32] = {'kind': 'native', 'target': sig_address}
    patches = [{'va': int(p['address'], 16), 'old': int(p['old'], 16), 'new': int(p['new'], 16),
                'reason': f"{p['kind']} {p['old_offset']} -> {p['new_offset']}"} for p in plan['patches']]

    def finalize(k, d, out, local, dst, tail, write):
        require(tail <= clone_floor, 'Veneers would overwrite the clones.')
        records = []
        for dest, blob in clone_code.items():
            write(dest, blob); records.append({'address': hex(dest), 'size': len(blob), 'reason': 'legacy 15.8.8 clone'})
        write(sig_address, sig16 + b'\0')
        records.append({'address': hex(sig_address), 'size': len(sig16) + 1, 'reason': 'kalloc_type signature, 16.1 parent prefix'})
        # the kext's __TEXT_EXEC must cover the clones at the end of the allocation
        return max(tail, exec_end), records

    data, edits = transplant(source, donor, work, SLOT, DONOR, before_marker, after_marker,
                             private_bindings=private, private_review=plan['binding_rules'], slot_overrides=overrides,
                             extra_donor_slots=extra, donor_word_patches=patches, finalize=finalize)
    edits.update({'nt7_vtable_slots': len(new), 'nt7_patches': len(patches), 'nt7_bindings': len(plan['bindings']),
                  'nt7_clones': {hex(t): hex(blobs[t]) for t in clones}, 'nt7_signature_words': len(sig16)})
    return data, edits
