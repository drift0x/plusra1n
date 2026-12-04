"""iOS 17 research: the phone's SN2400 (tigris) charger-chip driver in the re-hosted 21H461 kernel's AppleOrion slot
(NT5 for iOS 17, docs/research/ios17/REHOST.md "SN2400 charger driver under iOS 17").

The slot engine (kernel_transplant, as 16.x NT5) with the 21H461 bindings (profiles/targets/<board>-21H461/sn2400-bindings.json,
rechained 20/20 from 20H392). Donor: the pinned pristine N66 15.8.8 kernel (same file as the PMU stage). Runs after the
D2255 PMU stage (the SN2400 is an I2C child of i2c1 whose interrupt parent is the PMU).

SAFETY: charger chip. Identity gates refuse the build unless every private target the driver reaches is the proven
function or datum. The driver itself writes only interrupt masks, ADC triggers, HDQ control and input-side limits (the
latter only when AppleARMPMUCharger calls it; that personality stays held by the PMU stage). A built kernel is not a
tested one: follow the B1 checklist in REHOST.md.
"""
import hashlib
import struct
from pathlib import Path

from .core import Project, load_json, require
from .kernel_d2255_17 import donor_path, prelink_walk, string_refs

OLD = 'com.apple.driver.AppleOrion'
NAME = 'com.apple.driver.AppleSN2400Charger'

CHARGER_VTABLE = 0xfffffff006debeb8      # AppleARMFunctionCharger vtable address point (k17), 46 slots then 0
VT_BOUND = {14: 0xfffffff005a485e8, 15: 0xfffffff005a4855c, 16: 0xfffffff005f143b8, 22: 0xfffffff005f143cc,
            26: 0xfffffff005f143e4, 31: 0xfffffff005f143e8}
VT_PURE = [17, 18, 19, 20, 21, 23, 24, 25, 27, 28, 29, 30] + list(range(32, 43))
# donor helper -> k17 helper whose whole bodies are byte-identical (AppleARMPMU charger helpers and dispatchers)
IDENTICAL = {0xfffffff005d62430: 0xfffffff005f143b8, 0xfffffff005d62444: 0xfffffff005f143cc,
             0xfffffff005d6245c: 0xfffffff005f143e4, 0xfffffff005d62460: 0xfffffff005f143e8,
             0xfffffff005d624a4: 0xfffffff005f1442c, 0xfffffff005d624c8: 0xfffffff005f14450,
             0xfffffff005d6252c: 0xfffffff005f144b4, 0xfffffff005d62548: 0xfffffff005f144d0}
# donor -> k17 AppleARMPlatform helpers equal up to GOT/ADRP offsets (instruction counts)
MASKED = {0xfffffff005b2e4d0: (0xfffffff005a48104, 46), 0xfffffff005b2e608: (0xfffffff005a4823c, 21)}
IIC_META_WORD, IIC_META = 0xfffffff006ccc708, 0xfffffff007addd30     # AppleARMIICDevice gMetaClass, size 0xa0
IIC_VTABLE = 0xfffffff006ccc728
IIC_TRANSFER = (0x560, 0xfffffff005a4a06c, 0xfffffff005b303c8)        # slot offset, k17 thunk, donor thunk (identical)
SYMBOLS = {0xfffffff007addc58: (0xfffffff005a48be0, 'newAppleARMFunction'),
           0xfffffff007addc60: (0xfffffff005a48bf4, 'callAppleARMFunction')}
USB_CELL, USB_STORE, SMC_SLOT = 0xfffffff007b325a0, 0xfffffff005f185a0, 0xfffffff006df5f38
TEMP_FACTORY = 0xfffffff005f1d1e0
# G7 (REHOST.md SN2400 plan, verified 2026-12-04): the native iOS 17 AppleEmbeddedTempSensor factory has the 15.8.8 argument
# contract (x0 owner, x1 provider, w2 key, x3 group, x4 name, x5 callback, x6 refcon); its init moved to the last vtable
# slot +0x738 (IOHIDFamily grew by two) and copyEvent (+0x648) calls cb(owner, sensor, refcon, u64 *out) as in 15.8.8.
TEMP_FACTORY_SHA256 = '7030c078b4092864878e64868f729d380052b0ca47703d9baaabdc8cfb07915e'     # first 0x140 bytes
TEMP_VTABLES = {0xfffffff006df0668: (0xfffffff005f1d3c8, 0xfffffff005f1d76c),    # AppleARMPMUTempSensor: init, copyEvent
                0xfffffff006df0e58: (0xfffffff005f1d998, 0xfffffff005f1da64)}    # AppleARMPMUPowerSensor


def _q(kc, va: int) -> int:
    return struct.unpack('<Q', kc.read(va, 8))[0]


def _words(kc, va: int, n: int) -> tuple:
    return struct.unpack('<%dI' % n, kc.read(va, 4 * n))


def data_refs(kc, va: int, n: int) -> set[int]:
    """Addresses formed by ADRP + ADD/LDR/STR (unsigned offset) pairs in n instructions from va."""
    words, out, pages = _words(kc, va, n), set(), {}
    for i, w in enumerate(words):
        pc = va + 4 * i
        if w & 0x9f000000 == 0x90000000:
            imm = ((w >> 29) & 3) | (((w >> 5) & 0x7ffff) << 2)
            pages[w & 31] = (pc & ~0xfff) + ((imm - (1 << 21) if imm & (1 << 20) else imm) << 12)
            continue
        rn = (w >> 5) & 31
        if rn not in pages:
            continue
        if w & 0xffc00000 == 0x91000000:                                    # ADD Xd, Xn, #imm
            out.add(pages[rn] + ((w >> 10) & 0xfff))
        elif w & 0x3b000000 == 0x39000000 and w & (1 << 24):                # LDR/STR unsigned offset
            out.add(pages[rn] + (((w >> 10) & 0xfff) << ((w >> 30) & 3)))
    return out


def call_target_names(kc, pc: int, w: int, names) -> set:
    """Names of the function a BL reaches, following a kext stub (ADRP/LDR/BR x16) through its GOT word."""
    t = pc + ((((w & 0x3ffffff) ^ 0x2000000) - 0x2000000) * 4)
    stub = _words(kc, t, 3)
    if stub[0] & 0x9f000000 == 0x90000000 and stub[2] & 0xfffffc1f == 0xd61f0000:
        got = data_refs(kc, t, 2)
        if len(got) == 1:
            t = _q(kc, next(iter(got)))
    return set(names.get(t, []))


def masked_equal(d, dva: int, k, kva: int, n: int, dnames=None, knames=None) -> bool:
    """Equal instruction for instruction except ADRP pages, the immediates of the ADD/LDR that consume them, and BLs
    whose targets (through their stubs) carry the same exported name on both sides."""
    a, b = _words(d, dva, n), _words(k, kva, n)
    live_a, live_b = set(), set()
    for i, (x, y) in enumerate(zip(a, b)):
        if x == y:
            continue
        if x & 0xfc000000 == 0x94000000 and y & 0xfc000000 == 0x94000000 and dnames is not None:
            da, ka = call_target_names(d, dva + 4 * i, x, dnames), call_target_names(k, kva + 4 * i, y, knames)
            if da and da == ka:
                continue
            return False
        if x & 0x9f000000 == 0x90000000 and y & 0x9f000000 == 0x90000000 and x & 31 == y & 31:
            live_a.add(x & 31); live_b.add(y & 31)
            continue
        if (x >> 5) & 31 in live_a and (y >> 5) & 31 in live_b and (x & 0xffc003ff) == (y & 0xffc003ff) and \
                (x & 0xffc00000 == 0x91000000 or (x & 0x3b000000 == 0x39000000 and x & (1 << 24))):
            continue
        if x != y:
            return False
    return True


def function_words(kc, va: int, limit: int = 64) -> tuple:
    """Words of a short function up to and including its first RET or unconditional B (the end of a thunk/leaf)."""
    words = _words(kc, va, limit)
    for i, w in enumerate(words):
        if w == 0xd65f03c0 or w & 0xfc000000 == 0x14000000 or w & 0xfffffc1f == 0xd61f0000:   # ret, b, br
            return words[:i + 1]
    raise AssertionError(f'No function end within {limit} instructions at {va:#x}')


def identity_gates(target, donor, bindings: dict[int, int], cxa_pure_virtual: int, knames=None, dnames=None) -> dict:
    """G1-G6 of the SN2400 plan on the kernel the driver will be placed into (k17 VAs)."""
    # G1 + G2: the charger function base class and its vtable.
    require(string_refs(target, 0xfffffff005f1430c, 0x40)[:1] == ['AppleARMFunctionCharger'] and
            _words(target, 0xfffffff005f14324, 1)[0] == 0x52800803,
            'SN2400 gate G1: AppleARMFunctionCharger metaclass (name, size 0x40) moved.')
    require(0xfffffff007b32520 in data_refs(target, 0xfffffff005f14300, 4), 'SN2400 gate G1: getMetaClass target moved.')
    require({CHARGER_VTABLE, CHARGER_VTABLE + 0x10} & data_refs(target, 0xfffffff005f142d4, 8),
            'SN2400 gate G1: the charger constructor does not install vtable 0x…6debeb8.')
    slots = [_q(target, CHARGER_VTABLE + 8 * i) for i in range(47)]
    require(all(slots[:46]) and slots[46] == 0, 'SN2400 gate G2: AppleARMFunctionCharger vtable is not 46 slots.')
    for index, va in VT_BOUND.items():
        require(slots[index] == va and va in bindings.values(), f'SN2400 gate G2: charger vtable slot {index} is not {va:#x}.')
    require(all(slots[i] == cxa_pure_virtual for i in VT_PURE), 'SN2400 gate G2: a pure-virtual charger slot changed.')
    # G3: helpers byte-identical, and bound to each other.
    for dva, kva in IDENTICAL.items():
        require(bindings.get(dva) == kva, f'SN2400 gate G3: {dva:#x} is not bound to {kva:#x}.')
        require(function_words(donor, dva) == function_words(target, kva), f'SN2400 gate G3: {kva:#x} differs from the donor.')
    # G4: OSSymbol globals and the shared "USB" cell.
    for cell, (code, name) in SYMBOLS.items():
        require(cell in data_refs(target, code, 16) and name in string_refs(target, code - 0x10, 0x30),
                f'SN2400 gate G4: {name} symbol cell moved.')
    require(USB_CELL in data_refs(target, USB_STORE, 16) and _q(target, SMC_SLOT) == USB_CELL,
            'SN2400 gate G4: the shared "USB" symbol cell moved.')
    # G5: the I2C device class and its transfer path (the only route to the charger IC's registers).
    require(_q(target, IIC_META_WORD) == IIC_META and bindings.get(0xfffffff006d1bb00) == IIC_META_WORD,
            'SN2400 gate G5: AppleARMIICDevice metaclass word moved.')
    require(string_refs(target, 0xfffffff005a49d64, 0x40)[:1] == ['AppleARMIICDevice'],
            'SN2400 gate G5: AppleARMIICDevice metaclass name moved.')
    offset, thunk, donor_thunk = IIC_TRANSFER
    require(_q(target, IIC_VTABLE + offset) == thunk and function_words(target, thunk) == function_words(donor, donor_thunk),
            'SN2400 gate G5: AppleARMIICDevice transfer thunk (+0x560) moved or changed.')
    # G6: AppleARMPlatform function lookup helpers, masked whole bodies.
    for dva, (kva, n) in MASKED.items():
        require(bindings.get(dva) == kva and masked_equal(donor, dva, target, kva, n, dnames, knames),
                f'SN2400 gate G6: {kva:#x} is not the donor function {dva:#x}.')
    # G7: the TempSensor factory, its init slot and the callback path.
    require(bindings.get(0xfffffff005c801dc) == TEMP_FACTORY, 'SN2400 gate G7: TempSensor factory not bound to the native entry.')
    require(hashlib.sha256(target.read(TEMP_FACTORY, 0x140)).hexdigest() == TEMP_FACTORY_SHA256,
            'SN2400 gate G7: the TempSensor factory body changed.')
    for vtable, (init, copy_event) in TEMP_VTABLES.items():
        require(_q(target, vtable + 0x738) == init and _q(target, vtable + 0x740) == 0 and _q(target, vtable + 0x648) == copy_event,
                f'SN2400 gate G7: sensor vtable {vtable:#x} init/copyEvent slots moved.')
    return {'charger_vtable_slots': 46, 'identical_helpers': len(IDENTICAL), 'masked_helpers': len(MASKED),
            'iic_transfer': f'{thunk:#x}', 'temp_factory': f'{TEMP_FACTORY:#x}'}


def apply_sn2400_17(project: Project, kernel: bytes, work: Path) -> tuple[bytes, dict]:
    """Transplant SN2400 into the AppleOrion slot of `kernel` (re-hosted, PMU-staged 21H461 kernel, whole file)."""
    from .kc import KC
    from .kernel_chestnut import symbols
    from . import kernel_transplant
    spec = load_json(project.profile_path('sn2400-bindings.json'))
    bindings = {int(a, 16): int(b, 16) for a, b in spec['bindings'].items()}
    require(len(bindings) == 20, 'SN2400 bindings count changed.')
    source = work / 'sn2400-source.raw'
    source.write_bytes(kernel)
    donor = donor_path(project)
    k, d = KC(source), KC(donor)
    kn, ka = symbols(k)
    _, da = symbols(d)
    gates = identity_gates(k, d, bindings, kn['___cxa_pure_virtual'], ka, da)
    before = prelink_walk(k)
    staging = work / 'sn2400-out'
    staging.mkdir(exist_ok=True)
    data, record = kernel_transplant.apply(source, donor, staging, OLD, NAME, None, None, version_marker=False,
                                           private_bindings=bindings, private_review=spec.get('checks'))
    out = KC(staging / 'kernelcache.raw')
    after = prelink_walk(out)
    require(after == [NAME if b == OLD else b for b in before], f'kalloc walk: {len(after)} kexts after, {len(before)} before.')
    require(NAME in out.kexts and OLD not in out.kexts, 'SN2400 entry missing or Orion still present.')
    tigris = out.kexts[NAME]['IOKitPersonalities']
    require(list(tigris) == ['Tigris'] and tigris['Tigris']['IONameMatch'] == 'charger,sn2400',
            'SN2400 personality is not the single Tigris charger,sn2400 match.')
    # Nothing outside the Orion allocation and the prelink info may change.
    spans = [(k.offset(s['addr']), k.offset(s['addr']) + s['size']) for s in k.ksegments(OLD) if s['size']]
    info = next(s for s in k.segments if s['name'] == '__PRELINK_INFO')
    spans.append((k.offset(info['addr']), k.offset(info['addr']) + info['size']))
    restored = bytearray(data)
    for a, z in spans:
        restored[a:z] = kernel[a:z]
    require(bytes(restored) == kernel, 'SN2400 transplant changed bytes outside the Orion slot and the prelink info.')
    # G8: the donor's IOService vtable import now points at iOS 17's.
    require(record['identical_UUID_dependencies'] in ({}, []) and record['rebound_pointer_count'] == 300,
            'SN2400: every private target must go through a proven binding (300 rebound pointers).')
    dconst = next(s for s in d.ksegments(NAME) if s['name'] == '__DATA_CONST')
    got = int(record['destination']['__DATA_CONST']['addr'], 16) + (0xfffffff006dc1448 - dconst['addr'])
    require(_q(out, got) == kn['__ZTV9IOService'], 'SN2400 gate G8: the IOService vtable import is not iOS 17\'s.')
    source.unlink()
    (staging / 'kernelcache.raw').unlink()
    return data, {'identity_gates': gates, 'kalloc_walk_kexts': len(after), 'slot': OLD,
                  'transplant': {key: record[key] for key in ('rebound_pointer_count', 'relocation_count', 'destination',
                                                               'veneer_end', 'XML_bytes', 'XML_capacity')}}
