"""Read-only probe for the iOS 17 lock-state gate (option 1: make the SEP-less storage boot report the device as
unlocked-since-boot, so containermanagerd hands out data containers and lsd/SpringBoard stop waiting).

On the 2026-12-07 storage boot the stackshot showed: SpringBoard waits on lsd; lsd waits on containermanagerd
(libsystem_containermanager over XPC) and aborts after 20-60 s; containermanagerd's main thread sits in CFRunLoop,
not blocked. The screen shows AppleSEPKeyStore "SEP is not booted, AKS request is not processed" and the boot starting
with deviceLockState=LOCKED. Data Protection stays unavailable without a keystore, so the first-unlock event is never
posted and container creation never proceeds.

This probe does NOT change the kernel or touch the phone. It decodes the iOS 17 kernelcache already on the Mac and
searches the WHOLE image (a merged/prelinked kernelcache keeps most strings in the base kernel, not inside each kext):
every __cstring that matches a lock-state anchor, then one pass over all __TEXT_EXEC words resolving ADRP(/ADD) to find
where each anchor string is referenced, with an instruction window around each. It also lists the keystore / keybag /
credential bundle names actually present. The dump is small, carries no device data, and pins the checked word-patch next.
"""
from __future__ import annotations

import struct
from pathlib import Path

from .console import say
from .core import Project, require
from .kc import KC

# Substrings (case-insensitive) whose code neighbourhood decides lock state / first unlock / "SEP not booted". Includes
# the exact runtime text seen on the 2026-12-07 screen so at least those anchor even if wording differs elsewhere.
ANCHORS = (b'lock state', b'lockstate', b'device state', b'devicelockstate', b'currentDeviceStateFromKeybag',
           b'first unlock', b'firstunlock', b'unlocked since boot', b'since first unlock',
           b'SEP is not booted', b'AKS request', b'sep_endpoint', b'no sks endpoint', b'sks endpoint',
           b'data protection', b'dataprotection', b'keybag', b'class key', b'is_unlocked', b'MKBGetDeviceLockState',
           b'startup thread', b'acquire initial device state', b'aks-endpoint')
# Bundle-name fragments worth listing so the real keystore/keybag/credential kext names are visible.
BUNDLE_HINTS = ('keystore', 'keybag', 'credential', 'sep', 'mobilekeybag', 'aks', 'dataprotection', 'effaceable')


def _adrp_add(words, i, base_pc):
    """Resolve an ADRP (+ optional ADD #imm, LSL #0) at word index i into the address it forms, or None."""
    w = words[i]
    if w & 0x9f000000 != 0x90000000:                      # ADRP
        return None
    immlo, immhi = (w >> 29) & 3, (w >> 5) & 0x7ffff
    page = ((immhi << 2 | immlo) << 12)
    page = page - (1 << 33) if page & (1 << 32) else page
    addr = ((base_pc + 4 * i) & ~0xfff) + page
    if i + 1 < len(words):
        n = words[i + 1]
        if n & 0xffc00000 == 0x91000000:                  # ADD (immediate), 64-bit, LSL #0
            addr += (n >> 10) & 0xfff
    return addr


def _string_sections(kc: KC):
    """(addr, bytes) for every __cstring section across the whole image."""
    for s in kc.segments:
        for sec in s.get('sections', []):
            if sec['name'] == '__cstring' and sec['size']:
                yield sec['addr'], kc.read(sec['addr'], sec['size'])


def _find_strings(kc: KC) -> list:
    """Every NUL-terminated printable string in the image's __cstring sections: (va, bytes)."""
    out = []
    for addr, data in _string_sections(kc):
        start = 0
        for j, byte in enumerate(data):
            if byte == 0:
                if j > start:
                    text = data[start:j]
                    if len(text) >= 3 and all(32 <= b < 127 for b in text):
                        out.append((addr + start, text))
                start = j + 1
    return out


def _exec_segments(kc: KC):
    """(base_pc, [words]) for every __TEXT_EXEC segment in the image."""
    for s in kc.segments:
        if s['name'] == '__TEXT_EXEC' and s['size']:
            data = kc.read(s['addr'], s['size'])
            yield s['addr'], list(struct.unpack_from(f'<{len(data) // 4}I', data))


def _xrefs(kc: KC, target_vas: set, radius=12) -> dict:
    """{target_va: [(site_va, [window lines])]} for every ADRP(/ADD) across the image that forms a target va (or its
    page). One pass over all exec words."""
    pages = {va & ~0xfff for va in target_vas}
    hits = {va: [] for va in target_vas}
    for base_pc, words in _exec_segments(kc):
        for i in range(len(words)):
            if words[i] & 0x9f000000 != 0x90000000:
                continue
            formed = _adrp_add(words, i, base_pc)
            if formed is None or (formed & ~0xfff) not in pages:
                continue
            target = formed if formed in hits else (formed & ~0xfff if (formed & ~0xfff) in hits else None)
            if target is None:
                continue
            lo, hi = max(0, i - radius), min(len(words), i + radius + 1)
            block = [f'{base_pc + 4 * j:#011x}: {words[j]:08x}' + ('   <== ADRP' if j == i else '')
                     for j in range(lo, hi)]
            hits[target].append((base_pc + 4 * i, block))
    return hits


def probe(project: Project, out: Path | None = None) -> Path:
    from .kernel_ios17 import fetch_kernel
    import tempfile
    source_im4p = fetch_kernel(project)
    work = Path(tempfile.mkdtemp(prefix='.lockprobe-', dir=project.work))
    raw = work / 'kernel.raw'
    project.run([project.tool('img4'), '-i', source_im4p, '-o', raw], timeout=300)
    kc = KC(raw)

    bundles = sorted(b for b in kc.kexts if any(h in b.lower() for h in BUNDLE_HINTS))
    strings = _find_strings(kc)
    matched = [(va, text) for va, text in strings if any(a.lower() in text.lower() for a in ANCHORS)]
    xrefs = _xrefs(kc, {va for va, _ in matched}) if matched else {}

    lines = [f'iOS 17 lock-state probe for {project.target}', f'kernel: {source_im4p.name}',
             f'image __cstring entries: {len(strings)}; keystore/keybag/credential bundles: {len(bundles)}', '',
             '== bundles of interest ==']
    lines += [f'  {b}' for b in bundles] or ['  (none matched)']
    lines += ['', f'== lock-state anchor strings ({len(matched)}) and where they are referenced ==']
    for va, text in sorted(matched):
        refs = xrefs.get(va, [])
        lines.append(f'  {va:#011x}  "{text.decode("ascii", "replace")}"  ({len(refs)} ref{"s" if len(refs) != 1 else ""})')
        for site_va, block in refs[:6]:
            lines.append(f'    referenced near {site_va:#011x}:')
            lines += [f'      {b}' for b in block]
        if len(refs) > 6:
            lines.append(f'    … and {len(refs) - 6} more references')
    out = out or (project.work / 'ios17-lockprobe.txt')
    out.write_text('\n'.join(lines) + '\n')
    say(f'iOS 17 lock-state probe written (read-only, no phone, no kernel change): {out}', 'success')
    say(f'  {len(matched)} anchor strings, {len(bundles)} keystore/keybag/credential bundles. Upload that file.', 'info')
    return out
