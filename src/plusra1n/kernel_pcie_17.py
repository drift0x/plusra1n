"""iOS 17 research: the phone's PCIe stack (storage link) in the re-hosted 21H461 kernel (REHOST.md "Storage (PCIe +
NVMe) under iOS 17").

iOS 17 dropped AppleS8000PCIe and AppleS800xPCIe, and changed AppleEmbeddedPCIE's layout (0x208 -> 0x210 bytes, one more
vtable slot), so the A9 drivers cannot sit on iOS 17's base class. Three re-host stages (pcie-rehost.json, same engine
and schema as rehost.json, derived by tools/derive_rehost_bindings.py from the 16.7.16 iPad donor):
- PC1: 16.7.16 AppleEmbeddedPCIE replaces iOS 17's in its own allocation (same-bundle replace; IONVMeFamily, OLYHAL and
  BasebandN71 import only the port-control lookup at +0x1f8 and are rebound to it; A10 AppleT8010PCIe evicted;
  ApplePCIEHostBridge slot 160 follows iOS 17 IOPCI2PCIBridge's new powerStateDidChangeTo override);
- PC2: AppleS800xPCIe into AppleT8010PCIe's allocation; PC3: AppleS8000PCIe into AppleT8010PDMAudio's.
Runs after the SN2400 stage. Before it, gates refuse the build unless every kext the bindings point into (or that is
rebound) is byte-for-byte the code they were derived against; after it, the kalloc walk must reach the same kexts.

SAFETY (storage): PCIe bring-up touches only SoC PCIe/PHY registers, GPIOs, power gates and DARTs. Everything that can
write NAND is in IONVMeFamily and above. Holds (equal-length personality renames, kernel_d2255_17.hold_personality):
- E1: H1 AppleEmbeddedNVMeController IOPCIMatch 0x2002106b -> 0xdead106b (no NVMe driver, nothing above PCIe starts)
      H2 AppleBasebandPCI IONameMatch baseband-pcie -> baseband-hold (iOS 17 would match the phone's modem port).
- E2 (REHOST.md "O7"): H1 released so the NVMe controller attaches read-only; H2; H3 AppleEffaceableBlockDevice-NVMe
      provider renamed; H4a-d APFS container classes renamed (IOClass, the IOMedia provider is an IDREF); code holds in
      IONVMeFamily: H5a no NVRAM controller registration, H5b NVRAM sync returns success without writing, H5c raw namespace
      devices never registered (no user client). Boot-args unchanged (no polled kernel core to NAND).
A built kernel is not a tested one: follow the E1/E2 checklists in REHOST.md.
"""
import hashlib
import shutil
import struct
import tempfile
from pathlib import Path

from .core import Project, load_json, require

PROFILE = 'pcie-rehost.json'
HOLDS = {
    'H1': ('com.apple.iokit.IONVMeFamily', 'AppleEmbeddedNVMeController', 'IOPCIMatch', '0x2002106b', '0xdead106b'),
    'H2': ('com.apple.driver.AppleBasebandPCI', 'AppleBasebandPCI', 'IONameMatch', 'baseband-pcie', 'baseband-hold'),
    'H3': ('com.apple.driver.AppleEffaceableBlockDevice', 'AppleEffaceableBlockDevice-NVMe', 'IOProviderClass',
           'IONVMeEffaceableDevice', 'IONVMeEffaceableDevicX'),
    # IOProviderClass IOMedia is an IDREF in the prelink XML (hold_personality refuses it); the IOClass values are literal.
    'H4a': ('com.apple.filesystems.apfs', 'AppleAPFSContainerSchemeWholeDisk', 'IOClass', 'AppleAPFSContainerScheme',
            'AppleAPFSContainerSchemX'),
    'H4b': ('com.apple.filesystems.apfs', 'AppleAPFSContainerScheme', 'IOClass', 'AppleAPFSContainerScheme',
            'AppleAPFSContainerSchemX'),
    'H4c': ('com.apple.filesystems.apfs', 'AppleAPFSRecovery', 'IOClass', 'AppleAPFSContainerScheme',
            'AppleAPFSContainerSchemX'),
    'H4d': ('com.apple.filesystems.apfs', 'AppleAPFSContainer', 'IOClass', 'AppleAPFSContainer', 'AppleAPFSContaineX'),
}
# IONVMeFamily 17 code holds (REHOST.md "O7"; plusra1n-research/ios17/2026-12-05-o7/e2-plan.md): {VA: (old words, new words, why)}.
CODE_HOLDS = {
    'H5a': (0xfffffff006a9b920, (0xd63f0100,), (0xd503201f,),
            'NOP the BLR to registerService of the NVMe NVRAM controller (preceded by mov w1,#2): IODTNVRAM never gets a '
            'NAND backend and stays RAM-only, as in E1'),
    'H5b': (0xfffffff006a9bdf8, (0xd10103ff, 0xa90157f6), (0x52800000, 0xd65f03c0),
            'AppleEmbeddedNVMeNVRAM::sync entry (after the previous function\'s RET) -> mov w0,#0; ret: the only NVRAM caller '
            'of the NVMe WRITE builder 0x6ab9c58 returns success without writing'),
    'H5c': (0xfffffff006aa361c, (0xd63f0100,), (0xd503201f,),
            'NOP the BLR to registerService in AppleNVMeNamespaceDevice::start (mov w1,#2 before it): no user client can '
            'open a raw namespace (NS_07) and write it'),
}
# APFS 17 code hold (docs/research/ios17/STORAGE_HOLD.md section 3; old words verified in k17 and the re-hosted builds).
CODE_HOLDS['H6'] = (0xfffffff0066e34c0, (0xa9bd57f6, 0xa9014ff4), (0x52800020, 0xd65f03c0),
                    'APFS hibernate-unlock predicate (reads /chosen "hibernate-unlock") -> mov w0,#1; ret: nx_mount marks '
                    'every container read-only (nx+0x12b, set at 0x679c8d8) and nx_rw_update refuses read-write (EROFS)')
CODE_HOLD_KEXT = {'H6': 'com.apple.filesystems.apfs'}       # others: IONVMeFamily
VARIANTS = {'e1': ('H1', 'H2'), 'e2': ('H2', 'H3', 'H4a', 'H4b', 'H4c', 'H4d', 'H5a', 'H5b', 'H5c'),
            # e3 (plan E3/E4/F0): APFS container attach allowed (H4a-d released) only with H6 on; everything else as e2
            'e3': ('H2', 'H3', 'H5a', 'H5b', 'H5c', 'H6')}


def apply_code_hold(data: bytes, kc, hid: str) -> bytes:
    va, old, new, _ = CODE_HOLDS[hid]
    bundle = CODE_HOLD_KEXT.get(hid, 'com.apple.iokit.IONVMeFamily')
    seg = next(s for s in kc.ksegments(bundle) if s['name'] == '__TEXT_EXEC')
    require(seg['addr'] <= va and va + 4 * len(old) <= seg['addr'] + seg['size'], f'{hid}: not in {bundle} code.')
    off = kc.offset(va)
    have = struct.unpack_from(f'<{len(old)}I', data, off)
    require(have == old, f'{hid}: {va:#x} holds {[hex(w) for w in have]}, expected {[hex(w) for w in old]}; refusing.')
    out = bytearray(data)
    struct.pack_into(f'<{len(new)}I', out, off, *new)
    return bytes(out)
RENAMED = {'com.apple.driver.AppleT8010PCIe': 'com.apple.driver.AppleS800xPCIe',
           'com.apple.driver.AppleT8010PDMAudio': 'com.apple.driver.AppleS8000PCIe'}


def kext_digest(kc, bundle: str) -> str:
    """sha256 over the kext's __TEXT_EXEC and __DATA_CONST bytes (code and the pointers/vtables it reads)."""
    h = hashlib.sha256()
    for seg in kc.ksegments(bundle):
        if seg['name'] in ('__TEXT_EXEC', '__DATA_CONST') and seg['size']:
            h.update(seg['name'].encode() + kc.read(seg['addr'], seg['size']))
    return h.hexdigest()


def gates(kc, spec: dict) -> dict:
    """Refuse unless the dependency kexts are the code the bindings were derived against, and every slot override
    still names the parent's method in this kernel."""
    for bundle, digest in spec['checks']['kext_sha256'].items():
        require(bundle in kc.kexts, f'PCIe gate: {bundle} is not in the kernel.')
        require(kext_digest(kc, bundle) == digest,
                f'PCIe gate: {bundle} is not the code {PROFILE} was derived against; re-derive the bindings.')
    for row in spec['checks']['parent_slots']:
        word = int(row['vtable'], 16) + 8 * row['slot']
        require(struct.unpack('<Q', kc.read(word, 8))[0] == int(row['target'], 16),
                f"PCIe gate: {row['class']} slot {row['slot']} is not {row['target']} in this kernel.")
    return {'kexts': len(spec['checks']['kext_sha256']), 'parent_slots': len(spec['checks']['parent_slots'])}


def class_name_owners(kc, name: str) -> list[str]:
    """Kexts whose __TEXT holds `name` as a whole C string (a class an OSMetaClass constructor could register)."""
    needle, out = b'\0' + name.encode() + b'\0', []
    for bundle, entry in kc.kexts.items():
        if not entry.get('_PrelinkExecutableLoadAddr'):
            continue
        text = next((s for s in kc.ksegments(bundle) if s['name'] == '__TEXT' and s['size']), None)
        if text and needle in kc.read(text['addr'], text['size']):
            out.append(bundle)
    return sorted(out)


def check_unique_classes(kc, spec: dict) -> int:
    """Each PCIe class name exists in exactly the kext that now defines it (no iOS 17 twin left to register it too)."""
    count = 0
    for bundle, names in spec['checks']['unique_class_names'].items():
        for name, lookups in names.items():
            owners = class_name_owners(kc, name)
            require(owners == sorted([bundle, *lookups]),
                    f'PCIe check: class {name} is named by {owners or "no kext"}, expected {bundle} (+ lookups {lookups}).')
            count += 1
    return count


def apply_pcie_17(project: Project, kernel: bytes, work: Path, variant: str = 'e1') -> tuple[bytes, dict]:
    from .kc import KC
    from .kernel_d2255_17 import hold_personality, prelink_walk
    from .kernel_rehost import apply_stages, donor_path
    require(variant in VARIANTS, f'Unknown PCIe hold variant {variant!r}; use one of {", ".join(VARIANTS)}.')
    spec = load_json(project.profile_path(PROFILE))
    source = work / 'pcie-source.raw'
    source.write_bytes(kernel)
    kc = KC(source)
    record = {'gates': gates(kc, spec), 'variant': variant}
    before = prelink_walk(kc)
    stage_work = Path(tempfile.mkdtemp(prefix='pcie-', dir=work))
    try:
        data, receipt = apply_stages(kernel, donor_path(project), spec, stage_work)
    finally:
        shutil.rmtree(stage_work, ignore_errors=True)
    staged = work / 'pcie-out.raw'
    staged.write_bytes(data)
    after_kc = KC(staged)
    after = prelink_walk(after_kc)
    expected = [RENAMED.get(b, b) for b in before]
    require(after == expected, f'kalloc walk reaches {len(after)} kexts after the PCIe stages, {len(before)} before.')
    record.update(receipt=receipt, kalloc_walk_kexts=len(after), unique_classes=check_unique_classes(after_kc, spec), holds=[])
    for hid in VARIANTS[variant]:
        if hid in CODE_HOLDS:
            data = apply_code_hold(data, after_kc, hid)
            va, old, new, _ = CODE_HOLDS[hid]
            record['holds'].append(f'{hid} {CODE_HOLD_KEXT.get(hid, "IONVMeFamily").rsplit(".", 1)[-1]} code {va:#x}: {" ".join(f"{w:08x}" for w in old)} -> '
                                   f'{" ".join(f"{w:08x}" for w in new)}')
            continue
        bundle, personality, key, old, new = HOLDS[hid]
        data = hold_personality(data, after_kc, bundle, personality, key, old, new)
        record['holds'].append(f'{hid} {bundle} {personality} {key} {old} -> {new}')
    source.unlink()
    staged.unlink()
    return data, record
