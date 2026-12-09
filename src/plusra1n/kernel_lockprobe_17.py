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


def _all_segments(kc: KC):
    """Base kernel segments plus every bundle's own segments (a prelinked kernelcache keeps each kext's __cstring and
    __TEXT_EXEC inside the kext Mach-O, not in the base kernel). Deduplicated by (addr, size)."""
    seen = set()
    groups = [kc.segments]
    for name in kc.kexts:
        try:
            groups.append(kc.ksegments(name))
        except (KeyError, StopIteration, ValueError, AssertionError):
            continue
    for segs in groups:
        for s in segs or []:
            key = (s['name'], s['addr'], s['size'])
            if s['size'] and key not in seen:
                seen.add(key)
                yield s


def _string_sections(kc: KC):
    """(addr, bytes) for every __cstring / __os_log section across the base kernel and all bundles."""
    for s in _all_segments(kc):
        for sec in s.get('sections', []):
            if sec['name'] in ('__cstring', '__os_log', '__oslogstring') and sec['size']:
                try:
                    yield sec['addr'], kc.read(sec['addr'], sec['size'])
                except ValueError:
                    continue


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
    """(base_pc, [words]) for every __TEXT_EXEC segment in the base kernel and all bundles."""
    for s in _all_segments(kc):
        if s['name'] == '__TEXT_EXEC' and s['size']:
            try:
                data = kc.read(s['addr'], s['size'])
            except ValueError:
                continue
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


RET = 0xd65f03c0

# The lock-state functions to disassemble in full: their names appear verbatim as strings, and the references to those
# strings sit inside the functions. _currentDeviceStateFromKeybag maps the keybag to the device state the data-protection
# / container path reads; the others are the surrounding state machine.
FUNCS = ('_currentDeviceStateFromKeybag', '_determineDeviceLockState', 'checkInitialLockStateOnce',
         '_onKeybagStateChanged', '_onDeviceLockStateChanged')


def _exec_segment_for(kc: KC, va: int):
    for base_pc, words in _exec_segments(kc):
        if base_pc <= va < base_pc + 4 * len(words):
            return base_pc, words
    return None, None


def _func_range(kc: KC, site: int, cap=0x1200):
    """[entry, end) of the ONE function containing `site`: back from the site to just after the previous RET (the
    prologue), forward from there to the function's first RET. Capped so a missed boundary can't dump the world. Takes a
    single site, because a function's name string is often logged from other functions too."""
    base_pc, words = _exec_segment_for(kc, site)
    if words is None:
        return None
    i = (site - base_pc) // 4
    start = i
    while start > 0 and words[start - 1] != RET and i - start < cap // 4:
        start -= 1
    stop = start
    while stop < len(words) - 1 and words[stop] != RET and stop - start < cap // 4:
        stop += 1
    return base_pc + 4 * start, base_pc + 4 * (stop + 1)


def _decode(words, base: int) -> list:
    """A small built-in AArch64 disassembler, enough to read control flow, immediates and return values (so the probe
    never depends on the Mac's toolchain). Unknown encodings print as .word. Covers: RET/BR/BLR, B/BL, B.cond,
    CBZ/CBNZ, TBZ/TBNZ, ADRP, ADD/SUB(imm), MOVZ/MOVN/MOVK, ORR(mov reg), CMP/CMN(imm), CSEL/CSET, LDR/STR(uimm),
    LDRB/STRB(uimm), NOP."""
    conds = ['eq', 'ne', 'hs', 'lo', 'mi', 'pl', 'vs', 'vc', 'hi', 'ls', 'ge', 'lt', 'gt', 'le', 'al', 'nv']
    out = []
    for i, w in enumerate(words):
        pc = base + 4 * i
        d, n, m = w & 31, (w >> 5) & 31, (w >> 16) & 31
        sf = 'x' if w & 0x80000000 else 'w'
        s = f'.word {w:#010x}'
        def sx(v, bits):
            return v - (1 << bits) if v & (1 << (bits - 1)) else v
        def rn(r):            # x31 is the stack pointer in add/sub/ldr/str contexts
            return 'sp' if r == 31 else f'{sf}{r}'
        if w & 0x3a000000 == 0x28000000 and w & 0x3e000000 in (0x28000000, 0x2c000000):  # LDP/STP
            scale = 8 if w & 0x80000000 else 4
            imm = sx((w >> 15) & 0x7f, 7) * scale
            rt, rt2, rb = 'x' if w & 0x80000000 else 'w', (w >> 10) & 31, 'sp' if n == 31 else f'x{n}'
            s = f'{"ldp" if (w >> 22) & 1 else "stp"} {rt}{d}, {rt}{rt2}, [{rb}, #{imm:#x}]'
        elif w == 0xd503201f:
            s = 'nop'
        elif w == 0xd65f03c0:
            s = 'ret'
        elif w & 0xfffffc1f == 0xd61f0000:
            s = f'br  x{n}'
        elif w & 0xfffffc1f == 0xd63f0000:
            s = f'blr x{n}'
        elif w & 0x7c000000 == 0x14000000:                       # B / BL
            off = sx(w & 0x3ffffff, 26) * 4
            s = f'{"bl" if w & 0x80000000 else "b"}  {pc + off:#x}'
        elif w & 0xff000010 == 0x54000000:                       # B.cond
            off = sx((w >> 5) & 0x7ffff, 19) * 4
            s = f'b.{conds[w & 15]} {pc + off:#x}'
        elif w & 0x7e000000 == 0x34000000:                       # CBZ/CBNZ
            off = sx((w >> 5) & 0x7ffff, 19) * 4
            op = 'cbnz' if w & 0x01000000 else 'cbz'
            rs = 'x' if w & 0x80000000 else 'w'
            s = f'{op} {rs}{d}, {pc + off:#x}'
        elif w & 0x7e000000 == 0x36000000:                       # TBZ/TBNZ
            off = sx((w >> 5) & 0x3fff, 14) * 4
            bit = ((w >> 31) << 5) | ((w >> 19) & 31)
            op = 'tbnz' if w & 0x01000000 else 'tbz'
            s = f'{op} w{d}, #{bit}, {pc + off:#x}'
        elif w & 0x9f000000 == 0x90000000:                       # ADRP
            tgt = _adrp_add([w], 0, pc)
            s = f'adrp x{d}, {tgt:#x}'
        elif w & 0x7f800000 == 0x11000000 or w & 0x7f800000 == 0x51000000:   # ADD/SUB imm
            imm = (w >> 10) & 0xfff
            if (w >> 22) & 1:
                imm <<= 12
            op = 'sub' if w & 0x40000000 else 'add'
            s = f'{op} {rn(d)}, {rn(n)}, #{imm:#x}'
        elif w & 0x7f800000 == 0x71000000 or w & 0x7f800000 == 0x31000000:   # SUBS/ADDS imm (CMP/CMN when d==31)
            imm = (w >> 10) & 0xfff
            if (w >> 22) & 1:
                imm <<= 12
            op = ('cmp' if w & 0x40000000 else 'cmn') if d == 31 else ('subs' if w & 0x40000000 else 'adds')
            s = f'{op} {sf}{n}, #{imm:#x}' if d == 31 else f'{op} {sf}{d}, {sf}{n}, #{imm:#x}'
        elif w & 0x7f800000 == 0x52800000 or w & 0x7f800000 == 0x12800000:   # MOVZ / MOVN
            imm = (w >> 5) & 0xffff
            shift = ((w >> 21) & 3) * 16
            val = (imm << shift)
            if w & 0x40000000 == 0 and (w & 0x20000000):          # MOVZ has bit30..29 = 10; MOVN = 00
                pass
            movn = (w & 0x60000000) == 0x00000000
            val = (~(imm << shift)) & ((1 << (64 if sf == 'x' else 32)) - 1) if movn else val
            s = f'{"movn" if movn else "mov"} {sf}{d}, #{val:#x}'
        elif w & 0x7f800000 == 0x72800000:                        # MOVK
            imm = (w >> 5) & 0xffff
            shift = ((w >> 21) & 3) * 16
            s = f'movk {sf}{d}, #{imm:#x}, lsl #{shift}'
        elif w & 0x7fe00000 == 0x2a000000:                        # ORR (shifted reg) — mov reg when n==31
            s = f'mov {sf}{d}, {sf}{m}' if n == 31 else f'orr {sf}{d}, {sf}{n}, {sf}{m}'
        elif w & 0x1fe00000 == 0x1a800000:                        # CSEL/CSINC/CSET family
            cond = conds[(w >> 12) & 15]
            if (w >> 10) & 1 and m == 31 and n == 31:
                s = f'cset {sf}{d}, {conds[((w >> 12) & 15) ^ 1]}'
            else:
                op = 'csinc' if (w >> 10) & 1 else 'csel'
                s = f'{op} {sf}{d}, {sf}{n}, {sf}{m}, {cond}'
        elif w & 0xbfc00000 == 0xb9400000:                        # LDR (uimm, 32/64)
            imm = ((w >> 10) & 0xfff) << (3 if w & 0x40000000 else 2)
            s = f'ldr {sf}{d}, [x{n}, #{imm:#x}]'
        elif w & 0xbfc00000 == 0xb9000000:                        # STR (uimm)
            imm = ((w >> 10) & 0xfff) << (3 if w & 0x40000000 else 2)
            s = f'str {sf}{d}, [x{n}, #{imm:#x}]'
        elif w & 0xffc00000 == 0x39400000:                        # LDRB
            imm = (w >> 10) & 0xfff
            s = f'ldrb w{d}, [x{n}, #{imm:#x}]'
        elif w & 0xffc00000 == 0x39000000:                        # STRB
            imm = (w >> 10) & 0xfff
            s = f'strb w{d}, [x{n}, #{imm:#x}]'
        out.append(f'  {pc:#011x}: {w:08x}  {s}')
    return out


def _disassemble(kc: KC, entry: int, end: int):
    """Disassemble [entry, end) with the Mac's llvm-objdump. Extracts the raw bytes and disassembles them as a flat
    aarch64 blob (-b binary -m aarch64 --adjust-vma), which sidesteps every Mach-O section/address-filter quirk, so
    branch targets still read as real kernel addresses. Returns text lines, or None if no disassembler is available."""
    import subprocess, tempfile, os
    base_pc, words = _exec_segment_for(kc, entry)
    if words is None:
        return ['(range not in an exec segment)']
    blob = struct.pack(f'<{(end - entry) // 4}I', *words[(entry - base_pc) // 4:(end - base_pc) // 4])
    fd, path = tempfile.mkstemp(suffix='.bin')
    try:
        os.write(fd, blob)
        os.close(fd)
        for tool in (['xcrun', 'llvm-objdump'], ['llvm-objdump']):
            try:
                out = subprocess.run(tool + ['-D', '-b', 'binary', '-m', 'aarch64', f'--adjust-vma={entry:#x}',
                                             '--no-show-raw-insn', path],
                                     capture_output=True, text=True, timeout=180, stdin=subprocess.DEVNULL)
            except (OSError, subprocess.TimeoutExpired):
                continue
            if out.returncode == 0 and 'ret' in out.stdout:
                return [l.rstrip() for l in out.stdout.splitlines()
                        if ':\t' in l or l.strip().endswith('>:')]
        return None
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def _raw_hex(kc: KC, entry: int, end: int) -> list:
    base_pc, words = _exec_segment_for(kc, entry)
    if words is None:
        return ['  (range not in an exec segment)']
    out = []
    for va in range(entry, end, 4):
        out.append(f'  {va:#011x}: {words[(va - base_pc) // 4]:08x}')
    return out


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

    # Wording sample: core fragments, so the real on-device wording is visible even when an exact anchor misses.
    fragments = (b'eybag', b'ndpoint', b'nlock', b'ock state', b'evice state', b'irst unlock', b'sks', b'AKS request',
                 b'DeviceState', b'LockState')
    sample = {frag: [text for _, text in strings if frag.lower() in text.lower()][:12] for frag in fragments}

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
    lines += ['', '== wording sample (strings containing each fragment) ==']
    for frag, texts in sample.items():
        lines.append(f'  "{frag.decode()}" ({len(texts)} shown):')
        lines += [f'      {t.decode("ascii", "replace")}' for t in texts]

    # Full disassembly of the lock-state functions (name string -> its xref sites -> function range -> disassembly).
    name_va = {text.decode('ascii', 'replace'): va for va, text in matched}
    lines += ['', '== lock-state functions (disassembled) ==']
    disasm_ok = None
    for func in FUNCS:
        va = next((v for name, v in name_va.items() if name == func), None)
        sites = sorted(site for site, _ in xrefs.get(va, [])) if va is not None else []
        if not sites:
            lines.append(f'---- {func}: name string not referenced (cannot locate)')
            continue
        # The name string is logged from several functions; bound each distinct function (sites in different
        # functions give different ranges) and disassemble each, so the real body is covered wherever it sits.
        done = set()
        for site in sites:
            rng = _func_range(kc, site)
            if not rng or rng in done:
                continue
            done.add(rng)
            entry, end = rng
            lines.append(f'---- {func} @ {entry:#011x} .. {end:#011x} ({(end - entry) // 4} instructions) '
                         f'[from site {site:#x}]')
            base_pc, words = _exec_segment_for(kc, entry)
            disasm_ok = True
            lines += _decode(words[(entry - base_pc) // 4:(end - base_pc) // 4], entry)
    if disasm_ok is False:
        lines.insert(len(lines) - 0, '  NOTE: install Xcode command line tools for real disassembly (xcode-select --install).')

    out = out or (project.work / 'ios17-lockprobe.txt')
    out.write_text('\n'.join(lines) + '\n')
    say(f'iOS 17 lock-state probe written (read-only, no phone, no kernel change): {out}', 'success')
    say(f'  {len(matched)} anchor strings, {len(bundles)} keystore/keybag/credential bundles. Upload that file.', 'info')
    return out
