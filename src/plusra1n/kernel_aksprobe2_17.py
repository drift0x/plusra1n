"""Read-only probe v2 for the iOS 17 data-protection (keybag/class-key) path — the base-kernel consumer side.

Probe v1 showed AppleSEPKeyStore is a stripped kext (no method-name/error strings, and 0xe00002d8 is a generic IOReturn
used in 355 places), so the SEP keystore cannot be string-anchored. But the code that actually FAILS when a container's
keys cannot be unwrapped without SEP lives in the base kernel (APFS content protection) and DOES carry name strings.

This probe (Mac only, read-only, no phone, no kernel change) decodes the pinned iOS 17 kernelcache and, for each
base-kernel keybag/class-key function and the AKS device-state-cache property, dumps the matched string, every reference
with an instruction window, and the bounded, fully disassembled function. Target anchors:
  - apfs_keybag_load_class_keys / apfs_keybag_unload_class_keys  (loads a volume's class keys at mount/first-use)
  - aks_unwrap_ekwk / _aks_unwrap_media_class / apfs_unwrap_key / apfs_meta_crypto_state_unwrap  (the unwrap calls)
  - keybag_operation / nx_keybag_lookup_vek / nx_keybag_create_vek / container_keybag_lookup_record
  - VolumeCreateAttachKeybag
  - aks-cache-device-state / aks-endpoint / sep-endpoint,sks  (the AKS config/device-state path)
  - platform_kernel.c / platform.c  (AppleKeyStore platform layer assert strings — anchor its glue)
The point: find the single place where "no SEP -> unwrap fails -> container unusable" is decided, so a narrow checked
patch can make the class-key path succeed with a software/null key (option 1, tractable slice). Nothing here boots.
"""
from __future__ import annotations

from pathlib import Path

from .console import say
from .core import Project
from .kc import KC
from .kernel_lockprobe_17 import (_decode, _exec_segment_for, _find_strings, _func_range, _xrefs)

# Exact function-name / property substrings that are present in the base kernel (confirmed by probe v1's wording sample).
ANCHORS = (b'apfs_keybag_load_class_keys', b'apfs_keybag_unload_class_keys', b'aks_unwrap_ekwk',
           b'_aks_unwrap_media_class', b'apfs_unwrap_key', b'apfs_meta_crypto_state_unwrap', b'keybag_operation',
           b'nx_keybag_lookup_vek', b'nx_keybag_create_vek', b'nx_keybag_default_rollingkey',
           b'container_keybag_lookup_record', b'VolumeCreateAttachKeybag', b'aks-cache-device-state', b'aks-endpoint',
           b'sep-endpoint,sks', b'sks request timeout', b'platform_kernel.c', b'AppleKeyStore/platform')
# Of those, the functions worth a full disassembly (the class-key load + the unwrap calls are where SEP failure bites).
DISASM_ANCHORS = (b'apfs_keybag_load_class_keys', b'aks_unwrap_ekwk', b'_aks_unwrap_media_class',
                  b'apfs_meta_crypto_state_unwrap', b'keybag_operation', b'nx_keybag_lookup_vek',
                  b'container_keybag_lookup_record', b'aks-cache-device-state')
BUNDLE_HINTS = ('keystore', 'keybag', 'credential', 'sep', 'mobilekeybag', 'aks', 'dataprotection', 'effaceable', 'apfs')


def probe(project: Project, out: Path | None = None) -> Path:
    from .kernel_ios17 import fetch_kernel
    import tempfile
    source_im4p = fetch_kernel(project)
    work = Path(tempfile.mkdtemp(prefix='.aksprobe2-', dir=project.work))
    raw = work / 'kernel.raw'
    project.run([project.tool('img4'), '-i', source_im4p, '-o', raw], timeout=300)
    kc = KC(raw)

    bundles = sorted(b for b in kc.kexts if any(h in b.lower() for h in BUNDLE_HINTS))
    strings = _find_strings(kc)
    matched = [(va, text) for va, text in strings if any(a.lower() in text.lower() for a in ANCHORS)]
    xrefs = _xrefs(kc, {va for va, _ in matched}) if matched else {}

    lines = [f'iOS 17 AKS probe v2 (data-protection / keybag consumer) for {project.target}',
             f'kernel: {source_im4p.name}',
             f'image __cstring entries: {len(strings)}; keybag/apfs/keystore bundles: {len(bundles)}', '',
             '== bundles of interest ==']
    lines += [f'  {b}' for b in bundles] or ['  (none matched)']

    lines += ['', f'== keybag / class-key anchor strings ({len(matched)}) and where they are referenced ==']
    for va, text in sorted(matched):
        refs = xrefs.get(va, [])
        lines.append(f'  {va:#011x}  "{text.decode("ascii", "replace")}"  ({len(refs)} ref{"s" if len(refs) != 1 else ""})')
        for site_va, block in refs[:8]:
            lines.append(f'    referenced near {site_va:#011x}:')
            lines += [f'      {b}' for b in block]
        if len(refs) > 8:
            lines.append(f'    … and {len(refs) - 8} more references')

    # Full disassembly of each distinct function referencing a DISASM anchor.
    lines += ['', '== keybag / class-key functions (disassembled) ==']
    done = set()
    any_disasm = False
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
            lines.append(f'---- function @ {entry:#011x} .. {end:#011x} ({(end - entry) // 4} instructions) '
                         f'[refs "{label}", from site {site:#x}]')
            base_pc, words = _exec_segment_for(kc, entry)
            lines += _decode(words[(entry - base_pc) // 4:(end - base_pc) // 4], entry)
    if not done:
        lines.append('  (none of the disassembly anchors were referenced — see the anchor section above)')

    out = out or (project.work / 'ios17-aksprobe2.txt')
    out.write_text('\n'.join(lines) + '\n')
    say(f'iOS 17 AKS probe v2 written (read-only, no phone, no kernel change): {out}', 'success')
    say(f'  {len(matched)} anchor strings, {len(done)} functions disassembled. Upload that file.', 'info')
    return out
