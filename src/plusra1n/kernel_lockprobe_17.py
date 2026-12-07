"""Read-only probe for the iOS 17 lock-state gate (option 1: make the SEP-less storage boot report the device as
unlocked-since-boot, so containermanagerd hands out data containers and lsd/SpringBoard stop waiting).

On the 2026-12-07 storage boot the stackshot showed: SpringBoard waits on lsd; lsd waits on containermanagerd
(libsystem_containermanager over XPC) and aborts after 20-60 s; containermanagerd's main thread sits in CFRunLoop,
not blocked, i.e. waiting for an event that never comes. The screen shows AppleSEPKeyStore "SEP is not booted, AKS
request is not processed" and the boot starting with deviceLockState=LOCKED. Data Protection stays unavailable without
a keystore, so the first-unlock event is never posted and container creation never proceeds.

This probe does NOT change the kernel or touch the phone. It decodes the iOS 17 kernelcache already on the Mac
(the pinned iPad kernel, via the normal fetch + img4 decode), finds AppleSEPKeyStore / AppleKeyStore /
AppleCredentialManager, and writes a text dump: each kext's __cstring strings, and, for the lock-state anchor strings,
a window of instruction words around every place the kext refers to them (ADRP/ADD pairs resolved). That dump is small
and carries no device data; it is what pins the checked word-patch next.
"""
from __future__ import annotations

import struct
from pathlib import Path

from .console import say
from .core import Project, require
from .kc import KC

# Kexts that carry the keystore / lock-state logic on iOS 17.
KEXTS = ('com.apple.driver.AppleSEPKeyStore', 'com.apple.driver.AppleKeyStore',
         'com.apple.driver.AppleCredentialManager', 'com.apple.security.sandbox')
# Strings whose code neighbourhood decides lock state / first unlock / "SEP not booted". Matched case-insensitively as
# substrings, so small wording differences across builds still hit.
ANCHORS = (b'lock state', b'lockState', b'device state', b'deviceLockState', b'first unlock', b'firstUnlock',
           b'unlocked since boot', b'SEP is not booted', b'no sks endpoint', b'sep_endpoint', b'AKS request',
           b'data protection', b'dataProtection', b'keybag', b'class key', b'is_unlocked', b'MKBGetDeviceLockState')


def _adrp_add(words, i, base_pc):
    """Resolve an ADRP (+ optional ADD #imm) at word index i into the address it forms, or None."""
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


def _kext_segments(kc: KC, name: str):
    try:
        segs = kc.ksegments(name)
    except (KeyError, StopIteration):
        return None
    return segs or None


def _cstrings(kc: KC, segs) -> list:
    out = []
    for s in segs:
        for sec in s.get('sections', []):
            if sec['name'] in ('__cstring', '__const', '__os_log') and sec['size']:
                data = kc.data[kc.base + sec['offset']: kc.base + sec['offset'] + sec['size']] \
                    if sec['offset'] else kc.read(sec['addr'], sec['size'])
                start = 0
                for j, byte in enumerate(data):
                    if byte == 0:
                        if j > start + 2:
                            text = data[start:j]
                            if all(32 <= b < 127 for b in text):
                                out.append((sec['addr'] + start, text))
                        start = j + 1
    return out


def _text_words(kc: KC, segs):
    """(base_pc, [words]) for each __TEXT_EXEC segment of the kext."""
    for s in segs:
        if s['name'] == '__TEXT_EXEC' and s['size']:
            data = kc.read(s['addr'], s['size'])
            yield s['addr'], list(struct.unpack_from(f'<{len(data) // 4}I', data))


def _windows_for_anchor(kc: KC, segs, anchor_va: int, radius=10) -> list:
    """Every ADRP that forms anchor_va, with a window of words around it (as hex), for later disassembly."""
    hits = []
    for base_pc, words in _text_words(kc, segs):
        for i in range(len(words)):
            formed = _adrp_add(words, i, base_pc)
            if formed == anchor_va or formed == (anchor_va & ~0xfff):
                lo, hi = max(0, i - radius), min(len(words), i + radius + 1)
                block = [f'{base_pc + 4 * j:#011x}: {words[j]:08x}' for j in range(lo, hi)]
                hits.append((base_pc + 4 * i, block))
    return hits


def probe(project: Project, out: Path | None = None) -> Path:
    from .kernel_ios17 import fetch_kernel
    import tempfile
    source_im4p = fetch_kernel(project)
    work = Path(tempfile.mkdtemp(prefix='.lockprobe-', dir=project.work))
    raw = work / 'kernel.raw'
    project.run([project.tool('img4'), '-i', source_im4p, '-o', raw], timeout=300)
    kc = KC(raw)
    lines = [f'iOS 17 lock-state probe for {project.target}', f'kernel: {source_im4p.name}',
             f'kexts present: {sum(1 for k in KEXTS if k in kc.kexts)}/{len(KEXTS)}', '']
    for name in KEXTS:
        segs = _kext_segments(kc, name)
        lines.append(f'================ {name}: ' + ('not in this kernel' if not segs else 'found'))
        if not segs:
            continue
        strings = _cstrings(kc, segs)
        matched = [(va, text) for va, text in strings
                   if any(a.lower() in text.lower() for a in ANCHORS)]
        lines.append(f'  anchor strings ({len(matched)} of {len(strings)} total):')
        for va, text in matched:
            lines.append(f'    {va:#011x}  {text.decode("ascii", "replace")}')
            for site_va, block in _windows_for_anchor(kc, segs, va):
                lines.append(f'      referenced at {site_va:#011x}:')
                lines += [f'        {b}' for b in block]
    out = out or (project.work / 'ios17-lockprobe.txt')
    out.write_text('\n'.join(lines) + '\n')
    say(f'iOS 17 lock-state probe written (read-only, no phone, no kernel change): {out}', 'success')
    say(f'  {sum(1 for k in KEXTS if k in kc.kexts)} of {len(KEXTS)} keystore kexts found; '
        'upload that file so the patch can be pinned.', 'info')
    return out
