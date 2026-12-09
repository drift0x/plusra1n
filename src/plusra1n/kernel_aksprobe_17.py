"""Read-only probe for the iOS 17 AppleSEPKeyStore (AKS) gate.

Context (2026-12-08 storage boot, docs/ios17-progress-log.md section 7 + the 085306 capture): SEP is not booted, so every
AKS request fails. The kernel log is saturated with "SEP is not booted. AKS request is not processed",
"sep_endpoint() failed to initialize", "no sks endpoint to send to", "operation failed (sel: N ret: e00002d8)". Downstream,
containermanagerd creates the system containers but their data-protection class/owner cannot be assigned (they come out
nobody:nobody mode 000), so pkd (-[PKDAnnotationStore containerURL]) and lsd (_LSServerMain) abort on their containers and
SpringBoard never comes up.

Option 1 (owner-chosen): make the keystore answer in software instead of forwarding to the dead SEP. This probe does NOT
change the kernel or touch the phone. It decodes the iOS 17 kernelcache already on the Mac and locates:
  1. the keystore/SEP bundles present,
  2. every __cstring AKS anchor and where it is referenced (instruction window per site),
  3. the distinct functions that print the "SEP is not booted" / "no sks endpoint" / "operation failed (sel:" errors,
     bounded and fully disassembled (this is the dispatch + the "is SEP booted" gate),
  4. every site that builds the error code 0xe00002d8 (MOVZ #0x2d8 / MOVK #0xe000), i.e. the error-return points.
The dump is small, carries no device data, and is what pins the minimal checked kernel patch next.
"""
from __future__ import annotations

from pathlib import Path

from .console import say
from .core import Project
from .kc import KC
from .kernel_lockprobe_17 import (_decode, _exec_segment_for, _exec_segments, _find_strings, _func_range, _xrefs)

# Exact runtime wording seen on-device + the dispatch/endpoint vocabulary. Case-insensitive substring match.
ANCHORS = (b'SEP is not booted', b'AKS request is not processed', b'AKS request', b'sep_endpoint',
           b'no sks endpoint', b'sks endpoint', b'operation failed (sel', b'sel: ', b'aks-endpoint',
           b'AppleSEPKeyStore', b'AppleKeyStore', b'keystore', b'is_sep_booted', b'sep booted', b'sepBooted',
           b'externalMethod', b'_operate', b'ks_operate', b'sks_', b'gid', b'keybag')
# The error-return sites print/return these; disassemble the functions that reference them in full.
ERROR_ANCHORS = (b'SEP is not booted', b'no sks endpoint', b'operation failed (sel', b'sep_endpoint')
BUNDLE_HINTS = ('keystore', 'keybag', 'credential', 'sep', 'mobilekeybag', 'aks', 'dataprotection', 'effaceable',
                'sks')
# 0xe00002d8 built as MOVZ w?, #0x02d8 ; MOVK w?, #0xe000, lsl #16 (the SEP "not ready" return code).
# MOVZ imm16 field = bits [20:5]; opcode 0x52800000 | (imm<<5) | Rd for 32-bit MOVZ.
E_CODE = 0xe00002d8


def _movz_imm(word: int):
    """If word is a 32-bit MOVZ (no shift), return (imm16, Rd), else None."""
    if (word & 0x7F800000) == 0x52800000 and (word & 0x00600000) == 0:
        return (word >> 5) & 0xFFFF, word & 0x1F
    return None


def _movk_imm(word: int):
    """If word is a 32-bit MOVK with lsl #16, return (imm16, Rd), else None."""
    if (word & 0x7F800000) == 0x72800000 and (word & 0x00600000) == 0x00200000:
        return (word >> 5) & 0xFFFF, word & 0x1F
    return None


def _find_error_code_sites(kc: KC) -> list:
    """Every VA where 0xe00002d8 is built: a MOVZ #0x2d8 followed (within a few words) by MOVK #0xe000 into the same
    register. These are the AKS error-return points — the smallest, surest patch targets. Scans every __TEXT_EXEC in the
    base kernel and all bundles, via the same helper the rest of the probe uses."""
    sites = []
    lo16, hi16 = E_CODE & 0xFFFF, (E_CODE >> 16) & 0xFFFF
    for base_pc, words in _exec_segments(kc):
        n = len(words)
        for i, w in enumerate(words):
            mv = _movz_imm(w)
            if not mv or mv[0] != lo16:
                continue
            rd = mv[1]
            for j in range(i + 1, min(i + 5, n)):
                mk = _movk_imm(words[j])
                if mk and mk[1] == rd and mk[0] == hi16:
                    sites.append(base_pc + i * 4)
                    break
    return sites


def probe(project: Project, out: Path | None = None) -> Path:
    from .kernel_ios17 import fetch_kernel
    import tempfile
    source_im4p = fetch_kernel(project)
    work = Path(tempfile.mkdtemp(prefix='.aksprobe-', dir=project.work))
    raw = work / 'kernel.raw'
    project.run([project.tool('img4'), '-i', source_im4p, '-o', raw], timeout=300)
    kc = KC(raw)

    bundles = sorted(b for b in kc.kexts if any(h in b.lower() for h in BUNDLE_HINTS))
    strings = _find_strings(kc)
    matched = [(va, text) for va, text in strings if any(a.lower() in text.lower() for a in ANCHORS)]
    xrefs = _xrefs(kc, {va for va, _ in matched}) if matched else {}

    fragments = (b'SEP is not booted', b'sks', b'endpoint', b'AKS', b'sel:', b'keybag', b'keystore', b'class key',
                 b'protection', b'unwrap', b'wrap', b'unlock')
    sample = {frag: [text for _, text in strings if frag.lower() in text.lower()][:12] for frag in fragments}

    lines = [f'iOS 17 AKS / AppleSEPKeyStore probe for {project.target}', f'kernel: {source_im4p.name}',
             f'image __cstring entries: {len(strings)}; keystore/SEP bundles: {len(bundles)}', '',
             '== keystore / SEP bundles present ==']
    lines += [f'  {b}' for b in bundles] or ['  (none matched)']

    lines += ['', f'== AKS anchor strings ({len(matched)}) and where they are referenced ==']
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
        lines.append(f'  "{frag.decode("ascii", "replace")}" ({len(texts)} shown):')
        lines += [f'      {t.decode("ascii", "replace")}' for t in texts]

    # Disassemble each distinct function that prints an error-return string: the dispatch + the "is SEP booted" gate.
    error_vas = {va for va, text in matched if any(a.lower() in text.lower() for a in ERROR_ANCHORS)}
    lines += ['', '== AKS error/dispatch functions (disassembled) ==']
    done = set()
    for va in sorted(error_vas):
        for site, _ in sorted(xrefs.get(va, []), key=lambda r: r[0]):
            rng = _func_range(kc, site)
            if not rng or rng in done:
                continue
            done.add(rng)
            entry, end = rng
            lines.append(f'---- function @ {entry:#011x} .. {end:#011x} ({(end - entry) // 4} instructions) '
                         f'[prints {va:#x}, from site {site:#x}]')
            base_pc, words = _exec_segment_for(kc, entry)
            lines += _decode(words[(entry - base_pc) // 4:(end - base_pc) // 4], entry)
    if not done:
        lines.append('  (no error-return string was referenced — wording may differ; see the anchor section above)')

    # Every site that builds 0xe00002d8 — the surest minimal patch targets.
    code_sites = _find_error_code_sites(kc)
    lines += ['', f'== sites building the SEP "not ready" code {E_CODE:#x} ({len(code_sites)} found) ==']
    for site in code_sites:
        rng = _func_range(kc, site)
        where = f'in function {rng[0]:#011x}..{rng[1]:#011x}' if rng else '(function bounds not found)'
        lines.append(f'  {site:#011x}  {where}')

    out = out or (project.work / 'ios17-aksprobe.txt')
    out.write_text('\n'.join(lines) + '\n')
    say(f'iOS 17 AKS probe written (read-only, no phone, no kernel change): {out}', 'success')
    say(f'  {len(matched)} anchor strings, {len(bundles)} keystore/SEP bundles, {len(code_sites)} error-code sites. '
        'Upload that file.', 'info')
    return out
