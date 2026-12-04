"""iOS 17 research: the phone's D2255 PMU driver in the re-hosted 21H461 kernel's AppleD2365PMU slot (NT1 for iOS 17).

The generic Dialog PMU transplant (kernel_pmu, the NT1/DS2 engine) with the 21H461 bindings profile
(profiles/targets/<board>-21H461/d2255-bindings.json, rechained 100/100 from 20H392; docs/research/ios17/REHOST.md,
"PMU (D2255) under iOS 17"). The donor is the pipeline's pinned pristine N66 15.8.8 kernel (iphone7_bootstrap input of the
20H392 target, raw sha256 7648bfbf...), whose D2255 bytes equal the 16.x ports' (hardware-proven on 16.1).

SAFETY: this is the PMU. Before the transplant, identity gates refuse the build unless the register primitives are exactly
where the bindings say, proven two independent ways (the function's own log-name string and the AppleDialogPMU vtable slot),
so a mis-bound read/write helper cannot reach the hardware. A built kernel is not a tested one: follow the P1 checklist.
"""
import hashlib
import struct
from pathlib import Path

from .core import Project, load_json, require

OLD = 'com.apple.driver.AppleD2365PMU'
NAME = 'com.apple.driver.AppleD2255PMU'
DONOR_RAW_SHA256 = '7648bfbff4ab7782a9ffd8c55effcf9d4dbe6b76b8dfce965c8807a09b73efbc'

DIALOG_VTABLE = 0xfffffff006fc0650          # AppleDialogPMU vtable (k17; raw offsets include the 16-byte header)
PRIMITIVES = {                             # name string logged by the function -> (k17 VA, vtable offset or None)
    '_readRegs': (0xfffffff006b7bb18, 0x5d8),
    '_writeRegs': (0xfffffff006b7b890, 0x5e0),
    'modReg': (0xfffffff006b7bcf8, None),
}
SET_DEBUG_PROPERTIES = (0x5f0, 0xfffffff006b7c030)     # base AppleDialogPMU::setDebugProperties (D2255's super call)
TEMP_FACTORY = (0xfffffff005f1d1e0, bytes.fromhex('fc6fbaa9fa6701a9f85f02a9f65703a9'))   # native 17 entry, prologue


def string_refs(kc, fn: int, span: int = 0x300) -> list[str]:
    """C strings referenced by ADRP+ADD pairs in [fn, fn+span), in order."""
    words = struct.unpack('<%dI' % (span // 4), kc.read(fn, span))
    out = []
    for i, w in enumerate(words[:-1]):
        if w & 0x9f000000 != 0x90000000:
            continue
        rd = w & 31
        imm = ((w >> 29) & 3) | (((w >> 5) & 0x7ffff) << 2)
        page = ((fn + 4 * i) & ~0xfff) + ((imm - (1 << 21) if imm & (1 << 20) else imm) << 12)
        v = words[i + 1]
        if v & 0xffc00000 == 0x91000000 and (v >> 5) & 31 == rd:
            try:
                text = kc.read(page + ((v >> 10) & 0xfff), 96).split(b'\0')[0]
            except ValueError:
                continue
            if text and all(32 <= c < 127 for c in text):
                out.append(text.decode())
    return out


def identity_gates(target, donor, bindings: dict[int, int]) -> dict:
    """Refuse unless every register primitive the D2255 code reaches is the right function on both sides."""
    q = lambda kc, va: struct.unpack('<Q', kc.read(va, 8))[0]
    proven = {}
    for name, (va, slot) in PRIMITIVES.items():
        require(string_refs(target, va)[:1] == [name], f'PMU gate: {va:#x} is not AppleDialogPMU {name} in this kernel.')
        if slot is not None:
            require(q(target, DIALOG_VTABLE + slot) == va, f'PMU gate: AppleDialogPMU vtable +{slot:#x} is not {name}.')
        donors = [a for a, b in bindings.items() if b == va]
        require(len(donors) == 1, f'PMU gate: {name} must be bound from exactly one donor function, found {len(donors)}.')
        require(string_refs(donor, donors[0])[:1] == [name], f'PMU gate: the donor side of the {name} binding is not {name}.')
        proven[name] = {'donor': f'{donors[0]:#x}', 'target': f'{va:#x}', 'vtable_offset': None if slot is None else f'{slot:#x}'}
    slot, va = SET_DEBUG_PROPERTIES
    require(q(target, DIALOG_VTABLE + slot) == va, 'PMU gate: AppleDialogPMU setDebugProperties slot moved.')
    fn, prologue = TEMP_FACTORY
    require(target.read(fn, len(prologue)) == prologue and fn in bindings.values(),
            'PMU gate: the TempSensor factory binding is not the native iOS 17 entry.')
    return {'primitives': proven, 'set_debug_properties': f'{va:#x}', 'temp_factory': f'{fn:#x}'}


def prelink_walk(kc) -> list[str]:
    """Replay iOS 17's kalloc_type parser walk (0xfffffff0078aa930): through __PRELINK_TEXT __text from kext header to
    kext header by round_up(__TEXT.filesize, 64) (sizeofcmds for a codeless kext); a zero magic ends it. Returns the
    bundle ids reached, in order."""
    seg = next(s for s in kc.segments if s['name'] == '__PRELINK_TEXT')
    sec = next((x for x in seg['sections'] if x['name'] == '__text'), {'addr': seg['addr'], 'size': seg['size']})
    heads = {e.get('_PrelinkExecutableLoadAddr'): name for name, e in kc.kexts.items()}
    cur, end, seen = sec['addr'], sec['addr'] + sec['size'], []
    while cur < end:
        magic = struct.unpack('<I', kc.read(cur, 4))[0]
        if magic == 0:
            break
        require(magic == 0xfeedfacf, f'kalloc walk: no kext header at {cur:#x} (the kernel would panic).')
        ncmds, sizeofcmds = struct.unpack('<II', kc.read(cur + 0x10, 8))
        p, text = cur + 0x20, 0
        for _ in range(ncmds):
            cmd, size = struct.unpack('<II', kc.read(p, 8))
            if cmd == 0x19 and kc.read(p + 8, 16).split(b'\0')[0] == b'__TEXT':
                text = struct.unpack('<Q', kc.read(p + 0x30, 8))[0]
            p += size
        seen.append(heads.get(cur, f'?{cur:#x}'))
        cur += ((text or sizeofcmds) + 63) & ~63
    return seen


def hold_personality(kernel: bytes, kc, bundle: str, personality: str, key: str, old: str, new: str) -> bytes:
    """Research hold: rename one string value in one IOKit personality of the prelink XML, same length, so that
    personality cannot match (e.g. AppleARMPMUCharger IONameMatch 'charger' -> 'chrghld'). The XML keeps its size and
    every other prelink entry and personality decodes unchanged."""
    import re
    from .kc import plist
    from .kernel_pmu import entry_range
    require(len(old) == len(new) and old != new, 'A personality hold must keep the string length.')
    seg = next(s for s in kc.segments if s['name'] == '__PRELINK_INFO')
    at = kc.offset(seg['addr'])
    xml = kernel[at:at + seg['size']].rstrip(b'\0')
    a, z = entry_range(xml, bundle)
    entry = xml[a:z]
    pa = entry.index(b'<key>' + personality.encode() + b'</key>')
    block = entry[pa:]
    hits = [m.start() for m in re.finditer(b'<key>' + key.encode() + b'</key><string>' + re.escape(old.encode()) + b'</string>', block)]
    require(hits, f'{bundle} {personality}: no {key} = {old}.')
    first = pa + hits[0] + len(b'<key>' + key.encode() + b'</key><string>')
    patched_entry = entry[:first] + new.encode() + entry[first + len(old):]
    patched = xml[:a] + patched_entry + xml[z:]
    before, after = plist(xml)['_PrelinkInfoDictionary'], plist(patched)['_PrelinkInfoDictionary']
    require(len(before) == len(after), 'Prelink entry count changed.')
    for x, y in zip(before, after):
        if x['CFBundleIdentifier'] != bundle:
            require(x == y, 'An unrelated prelink entry changed.')
            continue
        expect = json_copy(x)
        expect['IOKitPersonalities'][personality][key] = new
        require(y == expect, f'{bundle}: more than {personality}.{key} changed.')
    out = bytearray(kernel)
    out[at:at + len(patched)] = patched
    return bytes(out)


def json_copy(value):
    import copy
    return copy.deepcopy(value)


def donor_path(project: Project) -> Path:
    board = Project(project.root, project.target.replace('21H461', '20H392'))
    path = board.work / 'kernel-inputs/iphone7_bootstrap/kernel.research.raw'
    require(path.is_file(), f'The N66 15.8.8 donor is not prepared: build the {board.target} kernel chain once (NT1).')
    require(hashlib.sha256(path.read_bytes()).hexdigest() == DONOR_RAW_SHA256, 'The N66 15.8.8 donor kernel changed.')
    return path


def apply_d2255_17(project: Project, kernel: bytes, work: Path) -> tuple[bytes, dict]:
    """Transplant D2255 into the D2365 slot of `kernel` (the re-hosted 21H461 kernel, whole file)."""
    from .kc import KC
    from . import kernel_d2255
    profile = project.profile_path('d2255-bindings.json')
    spec = load_json(profile)
    bindings = {int(a, 16): int(b, 16) for a, b in spec['bindings'].items()}
    source = work / 'pmu-source.raw'
    source.write_bytes(kernel)
    donor = donor_path(project)
    gates = identity_gates(KC(source), KC(donor), bindings)
    staging = work / 'pmu-out'
    staging.mkdir(exist_ok=True)
    data, record = kernel_d2255.apply(source, donor, profile, staging)
    before = prelink_walk(KC(source))
    after = prelink_walk(KC(staging / 'kernelcache.raw'))
    expected = [NAME if b == OLD else b for b in before]          # the slot keeps its place, under the donor's name
    require(after == expected, f'kalloc walk reaches {len(after)} kexts after the transplant, {len(before)} before.')
    record['identity_gates'] = gates
    record['kalloc_walk_kexts'] = len(after)
    # P1 hold (REHOST.md PMU plan): the iOS 17 charger state machine (AppleARMPMUCharger, IONameMatch 'charger') must
    # not start with the PMU; done in the XML because the /charger node matches by name and device_type.
    if spec.get('hold_charger', True):
        kc = KC(staging / 'kernelcache.raw')
        data = hold_personality(data, kc, 'com.apple.driver.AppleARMPMU', 'AppleARMCharger', 'IONameMatch', 'charger', 'chrghld')
        record['held_personalities'] = ['com.apple.driver.AppleARMPMU AppleARMCharger (AppleARMPMUCharger) IONameMatch charger -> chrghld']
    source.unlink()
    (staging / 'kernelcache.raw').unlink()
    return data, record
