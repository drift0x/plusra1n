"""Read-only probe v3 for the iOS 17 content-protection "set protection class" path — the kernel side of
F_SETPROTECTIONCLASS.

Probe v1 proved AppleSEPKeyStore is stripped (0xe00002d8 is a generic IOReturn in 355 places, un-anchorable). Probe v2
disassembled the base-kernel keybag/class-key *load* functions and showed the load gate in apfs_keybag_load_class_keys is
NOT the lever: the system volume already mounts and runs read-only without a live SEP, so flipping that gate risks the one
volume that works and does not touch containers.

The container failure is downstream of that: containermanagerd creates each container dir on the RAM /var, then asks the
kernel to assign it a data-protection class (the F_SETPROTECTIONCLASS fcntl). The kernel handler tries to WRAP a fresh
per-container class key through the keystore, hits the dead SEP (0xe00002d8), fails the whole setattr, and containermanagerd
leaves the dir inert (nobody:nobody, mode 000) — which is exactly what the on-device forensics showed.

This probe (Mac only, read-only, no phone, no kernel change) anchors on the content-protection set-class / per-file-key-wrap
functions, which live in base-kernel APFS and DO carry name strings, and:
  - dumps each matched string, its reference windows, and the bounded, fully disassembled function;
  - cross-references which of those cp functions contain an 0xe00002d8 build site (MOVZ #0x2d8 + MOVK #0xe000) — i.e. the
    exact instruction where "no SEP -> can't wrap the new class key -> fail" is decided.
The goal: pin the single set-class/wrap site so a narrow, checked patch can make a new container's class assignment succeed
with a software/null key (class-D / no-op), so containermanagerd completes and pkd/lsd/SpringBoard proceed. Nothing boots.
"""
from __future__ import annotations

from pathlib import Path

from .console import say
from .core import Project
from .kc import KC
from .kernel_aksprobe_17 import E_CODE, _find_error_code_sites
from .kernel_lockprobe_17 import (_decode, _exec_segment_for, _find_strings, _func_range, _xrefs)

# Content-protection set-class / per-file-key-wrap names and strings present in base-kernel APFS. Cast a wide, specific
# net: a miss just prints "(none matched)", but each of these is a plausible symbol/assert string on the set-class path.
ANCHORS = (b'set_protection_class', b'cp_vnode_setclass', b'cp_handle_set_protection_class', b'cp_set_cryptoflag',
           b'cp_vnode_getclass', b'cp_new_key', b'cp_generate_keys', b'cp_wrap', b'cp_rewrap', b'cp_unwrap',
           b'cp_update_entry', b'cp_create_init', b'cp_setup_aes_ctx', b'cp_key_store_action', b'cp_lock_state',
           b'cp_mkb_render', b'cprotect', b'default_cp_class', b'ProtectionClass', b'protection class', b'class key',
           b'cpkp', b'cpx_', b'wrap_key', b'aks_wrap', b'aks_create_key', b'keystore_action')
# Of those, the functions worth a full disassembly: the set-class handler and the key-wrap/generate calls it drives.
DISASM_ANCHORS = (b'set_protection_class', b'cp_vnode_setclass', b'cp_handle_set_protection_class', b'cp_set_cryptoflag',
                  b'cp_new_key', b'cp_generate_keys', b'cp_wrap', b'cp_rewrap', b'cp_update_entry', b'cp_create_init',
                  b'cp_key_store_action', b'aks_wrap', b'aks_create_key')
BUNDLE_HINTS = ('keystore', 'keybag', 'credential', 'sep', 'mobilekeybag', 'aks', 'dataprotection', 'effaceable', 'apfs',
                'protect')


def _code_sites_in(entry: int, end: int, code_sites: list) -> list:
    """The 0xe00002d8 build sites that fall inside [entry, end)."""
    return [s for s in code_sites if entry <= s < end]


def probe(project: Project, out: Path | None = None) -> Path:
    from .kernel_ios17 import fetch_kernel
    import tempfile
    source_im4p = fetch_kernel(project)
    work = Path(tempfile.mkdtemp(prefix='.aksprobe3-', dir=project.work))
    raw = work / 'kernel.raw'
    project.run([project.tool('img4'), '-i', source_im4p, '-o', raw], timeout=300)
    kc = KC(raw)

    bundles = sorted(b for b in kc.kexts if any(h in b.lower() for h in BUNDLE_HINTS))
    strings = _find_strings(kc)
    matched = [(va, text) for va, text in strings if any(a.lower() in text.lower() for a in ANCHORS)]
    xrefs = _xrefs(kc, {va for va, _ in matched}) if matched else {}
    code_sites = _find_error_code_sites(kc)

    lines = [f'iOS 17 AKS probe v3 (content-protection set-class / key-wrap) for {project.target}',
             f'kernel: {source_im4p.name}',
             f'image __cstring entries: {len(strings)}; cp/apfs/keystore bundles: {len(bundles)}; '
             f'{E_CODE:#010x} build sites image-wide: {len(code_sites)}', '',
             '== bundles of interest ==']
    lines += [f'  {b}' for b in bundles] or ['  (none matched)']

    lines += ['', f'== content-protection anchor strings ({len(matched)}) and where they are referenced ==']
    for va, text in sorted(matched):
        refs = xrefs.get(va, [])
        lines.append(f'  {va:#011x}  "{text.decode("ascii", "replace")}"  ({len(refs)} ref{"s" if len(refs) != 1 else ""})')
        for site_va, block in refs[:8]:
            lines.append(f'    referenced near {site_va:#011x}:')
            lines += [f'      {b}' for b in block]
        if len(refs) > 8:
            lines.append(f'    … and {len(refs) - 8} more references')

    # Full disassembly of each distinct function referencing a DISASM anchor, flagging any e00002d8 build site inside it.
    lines += ['', '== content-protection set-class / key-wrap functions (disassembled) ==']
    done = set()
    for va, text in sorted(matched):
        if not any(a.lower() in text.lower() for a in DISASM_ANCHORS):
            continue
        label = text.decode('ascii', 'replace')
        for site, _ in sorted(xrefs.get(va, []), key=lambda r: r[0]):
            rng = _func_range(kc, site)
            if not rng or rng in done:
                continue
            done.add(rng)
            entry, end = rng
            fail_sites = _code_sites_in(entry, end, code_sites)
            flag = f'  <<< builds {E_CODE:#010x} at {", ".join(f"{s:#x}" for s in fail_sites)}' if fail_sites else ''
            lines.append(f'---- function @ {entry:#011x} .. {end:#011x} ({(end - entry) // 4} instructions) '
                         f'[refs "{label}", from site {site:#x}]{flag}')
            base_pc, words = _exec_segment_for(kc, entry)
            lines += _decode(words[(entry - base_pc) // 4:(end - base_pc) // 4], entry)
    if not done:
        lines.append('  (none of the disassembly anchors were referenced — see the anchor section above; if this is empty '
                     'the set-class path uses different symbol names and we widen ANCHORS)')

    out = out or (project.work / 'ios17-aksprobe3.txt')
    out.write_text('\n'.join(lines) + '\n')
    say(f'iOS 17 AKS probe v3 written (read-only, no phone, no kernel change): {out}', 'success')
    say(f'  {len(matched)} anchor strings, {len(done)} functions disassembled, '
        f'{len([s for s in code_sites])} error-code sites scanned. Upload that file.', 'info')
    return out
