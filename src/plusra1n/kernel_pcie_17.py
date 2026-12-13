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
# H6R (77-sep-storage-plan.md; plan 76 R1-e3): lets ONE small external (RAM) APFS container mount read-write while every
# NVMe container stays read-only under H6. Applied only on top of H6. The cave lives in H6's now-dead predicate body
# (0x66e34c8, reached by nothing once H6 makes 0x66e34c0 'mov w0,#1; ret'); only the nx_mount call (0x679c8a4) is
# redirected to it. nx_rw_update (0x66d3538) keeps calling H6's constant 1, so NVMe read-write upgrades still fail.
# The cave returns 0 (no r/o mark) only for: dev != NULL, external (dev+0x500), 0 < block count <= 65536 (dev+0x510),
# block size != 0 (dev+0x4f4), and count*size EXACTLY 32 MiB (0x2000000) -- the helper's exact RAM-disk size, not a
# ceiling: a writable internal-but-misread NVMe namespace (NS_02, 8 MiB) would pass a ceiling, so the size is pinned
# exactly (fail-closed verifier). Every other path returns 1 = read-only, exactly as H6. It is a leaf (no stack)
# touching only x0/x8/x9/x10, all caller-saved across the BL it replaces. nx_mount re-scales dev+0x4f4/0x510 to the
# container block size (4096) before the call, so 32 MiB reads as 8192 x 4096 = 0x2000000 at the decision site.
H6R_CAVE_OLD = (0xa9027bfd, 0x910083fd, 0xf00041e8, 0xf9430d08, 0xf9400101, 0xf0ff8020, 0x910ad000, 0xd2800002,
                0xd2800003, 0xd2800004, 0x94039a84, 0xb40002c0, 0xaa0003f4, 0xf9400008, 0xf940a508, 0xf0ff8021,
                0x910b6021, 0xd63f0100)
H6R_CAVE_NEW = (0xf9406788,  # ldr  x8,[x28,#0xc8]   nx->dev (x28 = nx at the nx_mount call)
                0xb40001e8,  # cbz  x8,ro
                0xb9450109,  # ldr  w9,[x8,#0x500]   external flag
                0x340001a9,  # cbz  w9,ro             internal -> read-only
                0xf9428909,  # ldr  x9,[x8,#0x510]   block count
                0xb4000169,  # cbz  x9,ro
                0xf140413f,  # cmp  x9,#0x10,lsl #12  65536
                0x54000128,  # b.hi ro
                0xb944f50a,  # ldr  w10,[x8,#0x4f4]  block size
                0x340000ea,  # cbz  w10,ro
                0x9b0a7d29,  # mul  x9,x9,x10        bytes
                0xd2a0400a,  # mov  x10,#0x2000000   exactly 32 MiB (the helper's RAM disk), not a ceiling
                0xeb0a013f,  # cmp  x9,x10
                0x54000061,  # b.ne ro
                0x52800000,  # mov  w0,#0             exactly 32 MiB external: no read-only mark
                0xd65f03c0,  # ret
                0x52800020,  # ro: mov w0,#1          everything else: read-only, exactly as H6
                0xd65f03c0)  # ret
# H6R Route-1 cave (78 section 50, Route 1, EXPERIMENTAL): the same cave body and site as H6Ra, but fail-OPEN — it
# returns 0 (no read-only mark) for ANY real block device (dev != NULL, nonzero block count and block size), the
# INTERNAL NVMe container included, not only the exactly-32 MiB external RAM disk. So on a Route-1 (realkeybag) boot the
# whole shared internal container mounts read-write (iOS 16 Data + xART exposed); every other boot keeps the plain H6R
# cave. Only the nx_mount site (H6Rb, 0x679c8a4, where x28 = nx) is redirected into the cave; nx_rw_update (0x66d3538,
# where nx is x21, not x28) is NOT redirected — the cave reads nx->dev via x28 and would misread there, and the RAM
# xART mounted read-write with the nx_mount redirect alone, so a fresh internal-container mount needs nothing more.
# Assembled with the toolchain; same 18-word length as H6R_CAVE_NEW, so every H6R pin and the layout are unchanged.
H6R_R1_CAVE_NEW = (0xf9406788,  # ldr  x8,[x28,#0xc8]   nx->dev
                   0xb40001e8,  # cbz  x8,ro
                   0xf9428909,  # ldr  x9,[x8,#0x510]   block count
                   0xb40001a9,  # cbz  x9,ro
                   0xb944f50a,  # ldr  w10,[x8,#0x4f4]  block size
                   0x3400016a,  # cbz  w10,ro
                   0x52800000,  # mov  w0,#0            any real device: read-write (internal included)
                   0xd65f03c0,  # ret
                   0xd503201f, 0xd503201f, 0xd503201f, 0xd503201f,   # nop padding (unreachable), to keep 18 words
                   0xd503201f, 0xd503201f, 0xd503201f, 0xd503201f,
                   0x52800020,  # ro: mov w0,#1         everything else: read-only, as H6
                   0xd65f03c0)  # ret
CODE_HOLDS['H6Ra'] = (0xfffffff0066e34c8, H6R_CAVE_OLD, H6R_CAVE_NEW,
                      'H6R cave in H6\'s dead predicate body: read-write only for an external device of exactly 32 MiB '
                      '(the helper\'s RAM disk); every other device read-only as under H6')
CODE_HOLDS['H6Rb'] = (0xfffffff00679c8a4, (0x97fd1b07,), (0x97fd1b09,),
                      'nx_mount: bl 0x66e34c0 (H6) -> bl 0x66e34c8 (the H6R cave); nx_rw_update keeps calling H6')
CODE_HOLD_KEXT = {'H6': 'com.apple.filesystems.apfs', 'H6Ra': 'com.apple.filesystems.apfs',
                  'H6Rb': 'com.apple.filesystems.apfs'}       # others: IONVMeFamily
# H6R guard pins: words the cave's assumptions rest on (x28 = nx at the call; the dev struct field offsets; the
# external-flag chain; nx_rw_update still calling H6). Identical in k17 and every e3 build (APFS differs only at H6 and
# the two rootful words). Any mismatch refuses the stage.
H6R_PINS = {
    0xfffffff00679c83c: 0xf94087e0, 0xfffffff00679c854: 0xaa0003fc, 0xfffffff00679c878: 0xb4000168,
    0xfffffff00679c8a0: 0x1400000c, 0xfffffff00679c8a8: 0x360001a0, 0xfffffff00679c8ac: 0xf9406788,
    0xfffffff00679c8b0: 0xf942b109, 0xfffffff00679c8d8: 0x3904af88, 0xfffffff00679c8dc: 0xaa1c03f4,
    0xfffffff00679c8e0: 0xf9406b80,
    0xfffffff0066b2c3c: 0xb904f660, 0xfffffff0066b2c54: 0xf9028a60, 0xfffffff0066b2c84: 0x294aa3ea,
    0xfffffff0066b2c8c: 0xb905026a, 0xfffffff0066b2f68: 0xf9428a6a, 0xfffffff0066b2f7c: 0xb945026d,
    0xfffffff0066b2fa4: 0xb944f66d,
    0xfffffff0066b0944: 0x528c8301, 0xfffffff0066b0948: 0x72a80081, 0xfffffff0066b09f8: 0x528c8321,
    0xfffffff0066b09fc: 0x72a80101,
    0xfffffff0066b0d80: 0x94007fee, 0xfffffff0066b0d9c: 0x52800018, 0xfffffff0066b0dc4: 0xb9000298,
    0xfffffff0066d0f1c: 0x97fffe4f, 0xfffffff0066d08d8: 0x913f0021, 0xfffffff0066d0e9c: 0x9119b2b5,
    0xfffffff00671ecd0: 0xa90c2408, 0xfffffff0066d3538: 0x94003fe2,
    # (fail-closed verifier) the scheme-probe dev path, which produced the only 'external' line seen so far: the caller
    # store of the probe ops, its external-flag call and store; dev_init's zero-init (a missing flag reads internal);
    # and the x28 reload plus the three back-edges into the decision block (x28 = nx on every path into 0x679c8a4).
    0xfffffff0066ccdb4: 0xa90627e8, 0xfffffff0066d0b98: 0x94000068, 0xfffffff0066d0b9c: 0xb9000280,
    0xfffffff0066b2b2c: 0xf9002bff, 0xfffffff00679c9e0: 0xaa0803fc,
    0xfffffff00679ca20: 0x54fff280, 0xfffffff00679ca58: 0x35fff0c8, 0xfffffff00679ca6c: 0x17ffff81,
}
H6R_QWORD_PINS = {0xfffffff006f22fa0: 0xfffffff0066b0918, 0xfffffff006f22fa8: 0xfffffff0066b09cc,
                  0xfffffff006f22fb0: 0xfffffff0066b0ac8,      # APFS default dev ops table
                  0xfffffff006f25530: 0xfffffff0066d0ad4, 0xfffffff006f25538: 0xfffffff0066d0af8,
                  0xfffffff006f25540: 0xfffffff0066d0b4c, 0xfffffff006f25548: 0xfffffff0066d0bbc}  # probe ops
H6_NEW = CODE_HOLDS['H6'][2]
VARIANTS = {'e1': ('H1', 'H2'), 'e2': ('H2', 'H3', 'H4a', 'H4b', 'H4c', 'H4d', 'H5a', 'H5b', 'H5c'),
            # e3 (plan E3/E4/F0): APFS container attach allowed (H4a-d released) only with H6 on; everything else as e2
            'e3': ('H2', 'H3', 'H5a', 'H5b', 'H5c', 'H6')}
# H6R is NOT a PCIe variant: it is applied by apply_h6r_17 as the LAST kernel code stage (kernel_ios17, after rootful,
# GPU, display, lockstate, ACM-NOWAIT, fb-ladder and touch), so the display-graft and touch input-sha gates still see
# exactly the bytes they pin (verifier: inside apply_pcie_17 it would change their input). None of those stages touches
# APFS except rootful's two words (0x6728800, 0x67338f8), which are no H6R site or pin.
H6R_HOLDS = ('H6Ra', 'H6Rb')


def h6r_gate(data: bytes, kc, hid: str, cave_new: tuple = H6R_CAVE_NEW):
    """Refuse H6Ra/H6Rb unless the bytes being patched are already in the state the stage needs. H6Ra overwrites the
    predicate body, which is live code without H6 (0x66d3538 still calls it), so H6's words must be present in `data`
    itself, not just in the variant list. H6Rb redirects the call into the cave, so the cave must be in place first.
    cave_new is the cave body to expect at the H6Rb gate (H6R_R1_CAVE_NEW on a Route-1/data_rw build)."""
    def words(va, n):
        return struct.unpack_from(f'<{n}I', data, kc.offset(va))
    require(words(CODE_HOLDS['H6'][0], 2) == H6_NEW,
            f'{hid}: H6 is not applied at {CODE_HOLDS["H6"][0]:#x} in these bytes; H6R needs H6 first (refusing).')
    for va, want in H6R_PINS.items():
        have = words(va, 1)[0]
        require(have == want, f'{hid}: H6R pin {va:#x} holds {have:08x}, expected {want:08x}; refusing.')
    for va, want in H6R_QWORD_PINS.items():
        have = struct.unpack_from('<Q', data, kc.offset(va))[0]
        require(have == want, f'{hid}: H6R ops pin {va:#x} holds {have:#x}, expected {want:#x}; refusing.')
    if hid == 'H6Rb':
        require(words(CODE_HOLDS['H6Ra'][0], len(cave_new)) == cave_new,
                'H6Rb: the H6R cave is not in place at 0x66e34c8; refusing to redirect nx_mount into it.')


def apply_code_hold(data: bytes, kc, hid: str, new_override: tuple | None = None) -> bytes:
    va, old, new, _ = CODE_HOLDS[hid]
    if new_override is not None:   # H6R Route-1: same site and old words, a different (fail-open) cave body.
        require(len(new_override) == len(old),
                f'{hid}: the override cave is {len(new_override)} words, the site holds {len(old)}.')
        new = new_override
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


def release_modem_hold_17(data: bytes, kc) -> tuple[bytes, dict]:
    """78-baseband-plan.md: the LAST kernel stage of a modem build (after H6R), so every input-sha gate before it (display
    graft, touch) still sees the bytes it pins: hold H2 reversed, AppleBasebandPCI IONameMatch 'baseband-hold' ->
    'baseband-pcie', so it matches the phone's modem port again. hold_personality checks that exactly that one value of
    that one personality changes and nothing else in the prelink XML."""
    from .kernel_d2255_17 import hold_personality
    bundle, personality, key, original, held = HOLDS['H2']
    data = hold_personality(data, kc, bundle, personality, key, held, original)
    return data, {'released': 'H2', 'bundle': bundle, 'personality': personality, 'key': key, 'value': original}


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


def apply_h6r_17(data: bytes, kc, data_rw: bool = False) -> tuple[bytes, dict]:
    """H6R on the finished e3 kernel bytes (`kc` built from the same bytes): gate, cave, then the nx_mount call. Every
    old word, H6's own words and every pin are checked in `data` itself; any mismatch refuses.

    data_rw (78 section 50, Route 1): write the fail-OPEN cave body (H6R_R1_CAVE_NEW) instead of the RAM-only one, so
    the internal NVMe container also mounts read-write. Only the H6Ra cave body changes; the H6Rb nx_mount redirect and
    every gate and pin are identical."""
    cave = H6R_R1_CAVE_NEW if data_rw else H6R_CAVE_NEW
    def new_words(hid):
        return cave if hid == 'H6Ra' else CODE_HOLDS[hid][2]
    for hid in H6R_HOLDS:
        h6r_gate(data, kc, hid, cave_new=cave)
        data = apply_code_hold(data, kc, hid, new_override=cave if hid == 'H6Ra' else None)
    return data, {'sites': [{'id': hid, 'va': f'{CODE_HOLDS[hid][0]:#x}',
                             'old': [f'{w:08x}' for w in CODE_HOLDS[hid][1]],
                             'new': [f'{w:08x}' for w in new_words(hid)]} for hid in H6R_HOLDS],
                  'pins': len(H6R_PINS) + len(H6R_QWORD_PINS), 'data_rw': bool(data_rw)}


def release_effaceable_hold_17(data: bytes, kc) -> tuple[bytes, dict]:
    """78 section 50 (Route 1, EXPERIMENTAL): reverse hold H3, so AppleEffaceableBlockDevice matches its NVMe provider
    again and AppleEffaceableStorage (the real per-device key) returns. Mirror of release_modem_hold_17: the one
    IOProviderClass value of that one personality goes from the held name back to the original; hold_personality checks
    nothing else in the prelink XML changes. Only on a realkeybag kernel; on every other boot H3 stays held."""
    from .kernel_d2255_17 import hold_personality
    bundle, personality, key, original, held = HOLDS['H3']
    data = hold_personality(data, kc, bundle, personality, key, held, original)
    return data, {'released': 'H3', 'bundle': bundle, 'personality': personality, 'key': key, 'value': original}
