"""iOS 17 research: the phone's touch screen, kernel side (docs/ios17-logs/56-touch-plan.md, Stage 0a). EXPERIMENTAL.

Only the __PRELINK_INFO XML changes: one IOKit personality, `AppleMultitouchSPI - C1,N66`, is written into
com.apple.driver.AppleMultitouchSPI's empty IOKitPersonalities (AMSPI 7150.1 already carries the AppleMultitouchN1SPI
code; the iOS 17 kernel has no N66 personality, so `multi-touch@0` (AppleARMSPIDevice) never gets a driver). No code
byte changes and the kernel size stays the same; the XML grows into the segment's zero padding. RAM only.

Base: the stage runs LAST in build_ios17_kernel (after display, lockstate, ACM-NOWAIT and the fb ladder, which patch
code only and never the prelink XML), so its input is byte for byte the kernel that booted cleanly with display d5d
(boots 57-60, raw sha256 f87d94ec...; touch-17.json input_raw_sha256). Any other input is refused, so a display change
and a touch change can never ride in the same build (the plan's one-variable rule). Re-pin and re-run every gate when
the display variant moves.

Donor: the codeless com.apple.driver.AppleMultitouchSPIN66 5100.27 of the n66ap 15.8.8 kernel the D2255 stage already
pins (kernel_d2255_17.DONOR_RAW_SHA256, 20H392 work kernel-inputs/iphone7_bootstrap). Its XML uses ID/IDREF into the
donor's own ID space, so the dict is decoded and written out again as plain values (integers as size="64" hex).

Variants (explicit replace/add maps on the donor dict; kernel_personality.with_overrides only adds bool/int/str):
  t1  dry: IONameMatch -> ['multi-touch,n66-dry'] (matches no node; expect no hardware activity)
  t2  surrender: + SurrenderPowerControl = true
  t3  power only: + PowerOnly = true
  t4  full: the donor verbatim
  t4f fallback: t4 + the C1F5C,1 keys of the phone's own stock N66.mtprops (firmware in the personality, unproven route)
  t3f power hold: t4f + PowerOnly = true (61-touch-stage0.md plan change 1b: firmware present so the probe can succeed
      and registerService runs, then the bootload TIMER (0x6059b50, PowerOnly's only traced reader) skips the bootload,
      leaving the chip powered; inferred, not run). Traced offline (64-touch-powered-prep.md "Request 1 traced"): the
      boot-time mtmergeprops driver request 1 (user client selector 4 -> 0x6060608 -> slot 0x758 0x605cc30 -> gated
      Z2 resetDevice 0x6065288) is one reset-line pulse of the powered chip, then a 1 ms bootload schedule that the same
      timer skips under PowerOnly. Every path to the firmware download (bootloader slot 0xd0, 0x6068724) runs through
      that timer, so t3f loads no firmware even though it carries the full Constructed Firmware.
A built kernel is not a tested one, and t2..t3f touch hardware (D2255 rail 0x19, Chestnut LDO2, GPIO/TCLK, the touch
controller): each stage needs the owner's approvals listed in the plan before it boots.

Chestnut (61-touch-stage0.md 0d, plan change 2): every variant that calls the real Chestnut power_ana function
(POWERED_TOUCH_VARIANTS: t3, t3f, t4, t4f; t1 matches nothing and t2's callPowerFunction lies) only boots with the
devicetree patch CHESTNUT_PATCH_ID (multi-touch function-power_ana options 03 -> 00, so touch only ever toggles LDO2's
own bit 0x10 of display-PMU register 0x05, never the panel's shared bits 0x03/0x04). The kernel bytes do not change;
the patch rides in the kernel-swap bundle's devicetree (RAM only).
"""
import base64
import copy
import hashlib
import json
import plistlib
import re
import shutil
import struct
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from .core import Project, load_json, require

PROFILE = 'touch-17.json'
AMSPI = 'com.apple.driver.AppleMultitouchSPI'
DONOR_BUNDLE = 'com.apple.driver.AppleMultitouchSPIN66'
PERSONALITY = 'AppleMultitouchSPI - C1,N66'
IOCLASS, PROVIDER = 'AppleMultitouchN1SPI', 'AppleARMSPIDevice'
TOUCH_DISPLAY = 'd5d'               # the display variant the pinned base was built with (and booted cleanly)
DRY_NAME = 'multi-touch,n66-dry'
FIRMWARE_KEY = 'C1F5C,1'
FIRMWARE = Path('rootfs-source/tree/usr/share/firmware/multitouch/N66.mtprops')   # under the 20H392 target's work
VARIANTS = {
    't1': {'replace': {'IONameMatch': [DRY_NAME]}},
    't2': {'add': {'SurrenderPowerControl': True}},
    't3': {'add': {'PowerOnly': True}},
    't4': {},
    't4f': {'firmware': True},
    't3f': {'firmware': True, 'add': {'PowerOnly': True}},
}
# Variants whose start path calls the real Chestnut LDO2 function (AppleDisplayPMU setLDO 0xfffffff005e39990 through
# function-power_ana): they need the Chestnut devicetree patch. t1 (dry, no node) and t2 (SurrenderPowerControl:
# Z2 callPowerFunction 0xfffffff006064da4 logs **LYING** and calls neither power function) do not.
POWERED_TOUCH_VARIANTS = ('t3', 't3f', 't4', 't4f')
CHESTNUT_PATCH_ID = 'TOUCH-CHESTNUT-A_power_ana_options_off'
CHESTNUT_OPTIONS_BYTE = 9           # function-power_ana = phandle(4) 'ELpd'(4) select(1)=0x02 options(1) 00 00
CHESTNUT_NODE = '/device-tree/arm-io/spi2/multi-touch'
CHESTNUT_OLD = '4e000000454c706402030000'   # phandle 0x4e (Chestnut), 'ELpd' (LDOEnable), LDO2, options 0x03 (stock)
FORBIDDEN_KEYS = ('Placement',)
# What each variant is expected to drive on the phone (56-touch-plan.md variant table and Staged test plan). The boot
# paths name it in a variant-specific confirmation; every stage still needs the owner's approvals listed in the plan.
STAGE_HARDWARE = {
    't1': 'Stage 1, dry name: the personality matches no node, so no new hardware activity is expected.',
    't2': 'Stage 2, SurrenderPowerControl: D2255 register 0x319 bit 0 cleared once (rail 0x19, off direction, extra-care '
          'PMU), the first iOS 17 GPIO 0x4b reset / 0x2c CS toggles, TCLK enable and an SPI probe of the touch '
          'controller (first coprocessor contact; the chip is probably unpowered).',
    't3': 'Stage 3 (old design, superseded by t3f): PowerOnly without firmware cannot hold power. D2255 rail 0x19 and '
          'Chestnut LDO2 (options 0) on for about 45 ms around one HBPP probe of the powered touch controller, then off '
          '(coprocessor contact, no firmware).',
    't3f': 'Stage 3 (t4f + PowerOnly): Chestnut LDO2 on with options 0 (bit 0x10 only, never the panel\'s shared bits) and '
           'D2255 rail 0x19 on, reset released, the HBPP probe of the powered touch controller (first powered contact '
           'with the touch controller), registerService (HID Bootloadable visible). The bootload TIMER (0x6059b50) skips the bootload under PowerOnly '
           'and the chip stays powered (inferred). The boot-time mtmergeprops then sends driver request 1: one more '
           'reset-line pulse of the powered chip (assert, hold, one dummy SPI transfer, release; traced offline), and its bootload is skipped by '
           'the same PowerOnly check. No firmware is loaded into the touch controller: every path to the download runs '
           'through that check (traced in d5d). With options 0, touch power relies on the panel already holding '
           'display-PMU register 0x05 bits 0x03/0x04 on (inferred): no "detected HBPP" with a lit screen may be a supply '
           'dependency, not a dead chip.',
    't4': 'Stage 4, full personality: rail 0x19 and Chestnut LDO2 (options 0) on, the HBPP probe, then the touch-controller '
          'firmware bootload once N66.mtprops is merged (coprocessor bring-up).',
    't4f': 'Stage 4 fallback: rail 0x19 and Chestnut LDO2 (options 0) on, the HBPP probe, then a firmware bootload from '
           "the personality's own Constructed Firmware (coprocessor bring-up; unproven route).",
}


def canonical_sha256(value) -> str:
    """sha256 of the dict as sorted-key JSON, data as hex (the plan's canonical form)."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=lambda b: b.hex()).encode()).hexdigest()


def _escape(text: str) -> str:
    return text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


def to_xml(value) -> str:
    """Prelink-plist XML for a decoded value: no ID/IDREF, integers as <integer size="64">0x..</integer>."""
    if isinstance(value, bool):
        return '<true/>' if value else '<false/>'
    if isinstance(value, int):
        require(0 <= value < 1 << 64, f'Integer {value} does not fit an unsigned 64-bit plist integer.')
        return f'<integer size="64">{value:#x}</integer>'
    if isinstance(value, str):
        return f'<string>{_escape(value)}</string>'
    if isinstance(value, bytes):
        return f'<data>{base64.b64encode(value).decode()}</data>'
    if isinstance(value, list):
        return '<array>' + ''.join(to_xml(v) for v in value) + '</array>'
    if isinstance(value, dict):
        require(all(isinstance(k, str) for k in value), 'Plist dict keys must be strings.')
        return '<dict>' + ''.join(f'<key>{_escape(k)}</key>{to_xml(v)}' for k, v in value.items()) + '</dict>'
    raise TypeError(f'Cannot write {type(value).__name__} into the prelink XML.')


def parse_fragment(xml: str):
    """One XML value decoded by both parsers the gates use (kc.plist on ElementTree, and plistlib); they must agree."""
    from .kc import plist
    a = plist(xml.encode())
    b = plistlib.loads(f'<?xml version="1.0" encoding="UTF-8"?><plist version="1.0">{xml}</plist>'.encode())
    require(a == b, 'kc.plist and plistlib decode the personality XML differently.')
    return a


def check_personality(bundle: str, value: dict) -> None:
    """The touch personality's identity: started from `bundle` itself, AppleMultitouchN1SPI on AppleARMSPIDevice,
    never a Placement key."""
    require(isinstance(value, dict), 'A personality is a dict.')
    require(value.get('CFBundleIdentifier') == bundle,
            f"Personality CFBundleIdentifier is {value.get('CFBundleIdentifier')!r}, not {bundle}.")
    require(value.get('IOClass') == IOCLASS, f"Personality IOClass is {value.get('IOClass')!r}, not {IOCLASS}.")
    require(value.get('IOProviderClass') == PROVIDER,
            f"Personality IOProviderClass is {value.get('IOProviderClass')!r}, not {PROVIDER}.")
    for key in FORBIDDEN_KEYS:
        require(key not in value, f'The touch personality must not carry {key}.')


def _prelink(kernel: bytes, kc) -> tuple[dict, int, bytes]:
    seg = next(s for s in kc.segments if s['name'] == '__PRELINK_INFO')
    at = kc.offset(seg['addr'])
    return seg, at, kernel[at:at + seg['size']].rstrip(b'\0')


def _room(seg: dict) -> int:
    """Bytes the XML (plus its NUL terminator) may use: __PRELINK_INFO,__info, the section the kernel parses the XML
    from. It must start at the segment and lie inside it (on d5d it spans the whole 0x30c000-byte segment)."""
    info = [s for s in seg.get('sections') or [] if s['name'] == '__info']
    require(len(info) == 1 and info[0]['addr'] == seg['addr'] and info[0]['size'] <= seg['size'],
            'Touch gate: __PRELINK_INFO has no __info section at its start.')
    return info[0]['size']


def add_personality(kernel: bytes, kc, bundle: str, name: str, xml: str, value: dict) -> bytes:
    """Add one whole IOKit personality to a kext whose IOKitPersonalities is empty (styled like
    kernel_display_17.add_personality_key). The entry must hold exactly one `<key>IOKitPersonalities</key><dict></dict>`
    (or `<dict/>`); `<key>name</key>xml` goes inside it. The XML may grow into __PRELINK_INFO's zero padding; every
    other prelink entry and every other key decode unchanged, and no ID/IDREF is added."""
    from .kc import plist
    from .kernel_pmu import entry_range
    check_personality(bundle, value)
    require(' ID=' not in xml and 'IDREF' not in xml, 'The personality XML must not use ID/IDREF.')
    require(parse_fragment(xml) == value, 'The personality XML does not decode to the personality.')
    seg, at, old = _prelink(kernel, kc)
    entries = plist(old)['_PrelinkInfoDictionary']
    have = [(e['CFBundleIdentifier'], n) for e in entries for n in (e.get('IOKitPersonalities') or {}) if n == name]
    require(not have, f'Personality name {name!r} already exists in {have}.')
    a, z = entry_range(old, bundle)
    entry = old[a:z]
    require(entry.count(b'<key>IOKitPersonalities</key>') == 1, f'{bundle}: IOKitPersonalities is not listed exactly once.')
    empty = [m for m in re.finditer(rb'<key>IOKitPersonalities</key>\s*(<dict></dict>|<dict/>)', entry)]
    require(len(empty) == 1, f'{bundle}: IOKitPersonalities is not empty; refusing to add {name!r} (already a touch '
                             'kernel, or not the pinned base).')
    insert = b'<dict><key>' + _escape(name).encode() + b'</key>' + xml.encode() + b'</dict>'
    m = empty[0]
    patched = old[:a] + entry[:m.start(1)] + insert + entry[m.end(1):] + old[z:]
    room = _room(seg)
    require(len(patched) < room, f'{name}: no room left in __PRELINK_INFO,__info ({len(patched)} >= {room}).')
    ET.fromstring(patched)                                   # the whole XML still parses
    before, after = plist(old), plist(patched)
    require(len(before['_PrelinkInfoDictionary']) == len(after['_PrelinkInfoDictionary']), 'Prelink entry count changed.')
    expect = copy.deepcopy(before)
    hit = [e for e in expect['_PrelinkInfoDictionary'] if e['CFBundleIdentifier'] == bundle]
    require(len(hit) == 1 and not hit[0].get('IOKitPersonalities'), f'{bundle}: not exactly one entry with no personality.')
    hit[0]['IOKitPersonalities'] = {name: value}
    require(after == expect, f'The prelink XML changed beyond {bundle}.IOKitPersonalities[{name!r}].')
    out = bytearray(kernel)
    out[at:at + seg['size']] = patched + b'\0' * (seg['size'] - len(patched))
    require(len(out) == len(kernel), 'Kernel size changed.')
    return bytes(out)


def donor_personality(donor, spec: dict) -> dict:
    """The donor's `AppleMultitouchSPI - C1,N66`, checked against the pinned canonical sha256."""
    d = spec['donor']
    entry = donor.kexts.get(d['bundle'])
    require(entry is not None, f"The donor has no {d['bundle']}.")
    require(entry.get('CFBundleVersion') == d['version'], f"Donor {d['bundle']} is {entry.get('CFBundleVersion')}.")
    value = (entry.get('IOKitPersonalities') or {}).get(d['personality'])
    require(value is not None, f"The donor has no personality {d['personality']!r}.")
    require(canonical_sha256(value) == d['canonical_sha256'],
            f"The donor personality is not the pinned one (canonical sha256 {canonical_sha256(value)[:16]}...).")
    check_personality(AMSPI, value)
    return copy.deepcopy(value)


def firmware_keys(path: Path, spec: dict) -> dict:
    """The C1F5C,1 dict of the phone's own stock N66.mtprops (sha256-pinned)."""
    fw = spec['firmware']
    blob = Path(path).read_bytes()
    require(hashlib.sha256(blob).hexdigest() == fw['sha256'], f'{path} is not the pinned N66.mtprops.')
    keys = plistlib.loads(blob)[fw['key']]
    require(sorted(keys) == sorted(fw['keys']), f"N66.mtprops {fw['key']} keys are {sorted(keys)}.")
    sizes = [len(x) for x in keys['Constructed Firmware']]
    require(sizes == fw['constructed_firmware_sizes'], f'Constructed Firmware sizes {sizes}.')
    return keys


def variant_personality(donor_value: dict, variant: str, firmware: dict | None = None) -> dict:
    """The donor dict with the variant's explicit replace/add map applied."""
    require(variant in VARIANTS, f'Unknown touch variant {variant!r}; use one of {", ".join(VARIANTS)}.')
    rule = VARIANTS[variant]
    out = copy.deepcopy(donor_value)
    for key, val in rule.get('replace', {}).items():
        require(key in out, f'{variant}: {key} is not in the donor personality.')
        out[key] = copy.deepcopy(val)
    adds = {}
    if rule.get('firmware'):        # firmware keys first, then the variant's own adds (t3f = t4f + PowerOnly)
        require(firmware is not None, f'{variant} needs the N66.mtprops {FIRMWARE_KEY} keys.')
        adds.update(copy.deepcopy(firmware))
    else:
        require(firmware is None, f'{variant} takes no firmware.')
    for key, val in rule.get('add', {}).items():
        require(key not in adds, f'{variant}: {key} is also a firmware key.')
        adds[key] = val
    for key, val in adds.items():
        require(key not in out, f'{variant}: {key} is already in the donor personality.')
        out[key] = val
    check_personality(AMSPI, out)
    return out


def string_xrefs(kc, bundle: str, text: str) -> list[list[str]]:
    """[adrp, add] of every ADRP + ADD (same register, within 8 instructions) in the kext's __TEXT_EXEC that forms the
    address of the whole C string `text` in its __TEXT."""
    segs = {s['name']: s for s in kc.ksegments(bundle)}
    t = segs['__TEXT']
    blob = kc.read(t['addr'], t['size'])
    needle = b'\0' + text.encode() + b'\0'
    targets, i = set(), blob.find(needle)
    while i >= 0:
        targets.add(t['addr'] + i + 1)
        i = blob.find(needle, i + 1)
    x = segs['__TEXT_EXEC']
    code = kc.read(x['addr'], x['size'])
    out = []
    for i in range(0, len(code) - 4, 4):
        w = struct.unpack_from('<I', code, i)[0]
        if w & 0x9f000000 != 0x90000000:
            continue
        rd = w & 31
        imm = ((w >> 29) & 3) | (((w >> 5) & 0x7ffff) << 2)
        imm -= (1 << 21) if imm & (1 << 20) else 0
        pc = x['addr'] + i
        page = (pc & ~0xfff) + (imm << 12)
        for j in range(1, 9):
            if i + 4 * j >= len(code):
                break
            w2 = struct.unpack_from('<I', code, i + 4 * j)[0]
            if w2 & 0xffc00000 == 0x91000000 and (w2 >> 5) & 31 == rd:
                if page + ((w2 >> 10) & 0xfff) in targets:
                    out.append([f'{pc:#x}', f'{pc + 4 * j:#x}'])
                break
    return out


def spi_personalities(kc) -> list[list[str]]:
    """[bundle, personality] of every personality whose IOProviderClass is AppleARMSPIDevice."""
    return sorted([b, n] for b, e in kc.kexts.items() for n, p in (e.get('IOKitPersonalities') or {}).items()
                  if p.get('IOProviderClass') == PROVIDER)


def name_scan(kc, names) -> dict:
    """{name: [[bundle, personality], ...]} of IONameMatch hits for every name IOKit compares for the node."""
    from .kernel_rehost import name_matchers
    return {n: [list(hit) for hit in name_matchers(kc, n)] for n in names}


def _power_consumers(kc, spec: dict) -> dict:
    from .kernel_pcie_17 import class_name_owners
    out = {}
    for name, want in spec['checks']['power_consumers'].items():
        have = class_name_owners(kc, name)
        require(have == sorted(want), f'Touch gate: {name} is named by {have}, expected {sorted(want)}.')
        out[name] = have
    return out


def require_input(kernel: bytes, spec: dict) -> str:
    """The input is the pinned base, and never one of this stage's own outputs."""
    digest = hashlib.sha256(kernel).hexdigest()
    require(digest not in (spec.get('outputs') or {}).values(),
            'Touch gate: the input is already a touch kernel (one of this stage\'s own outputs).')
    require(digest == spec['input_raw_sha256'],
            f"Touch gate: the input kernel (sha256 {digest[:16]}...) is not the pinned display {spec['display_variant']} "
            f"base {spec['input_raw_sha256'][:16]}... Re-pin {PROFILE} and re-run every gate if the display moved.")
    return digest


def input_gates(kernel: bytes, kc, spec: dict) -> dict:
    """Before the edit, on the pinned base: AMSPI is the pinned code with no personality, its power-control strings are
    referenced from the pinned sites, the TOUCH hold is in place, nothing names the node, AMSPI alone owns the touch
    power functions, and the D2255 rail-0x19 row is the pinned one."""
    c = spec['checks']
    digest = require_input(kernel, spec)
    entry = kc.kexts.get(AMSPI)
    require(entry is not None and entry.get('CFBundleVersion') == c['amspi_version'], f'Touch gate: {AMSPI} is missing or not {c["amspi_version"]}.')
    require(entry.get('IOKitPersonalities') == {}, f'Touch gate: {AMSPI} IOKitPersonalities is not empty.')
    segs = {s['name']: s for s in kc.ksegments(AMSPI)}
    for name, pin in c['amspi_segments'].items():
        s = segs[name]
        got = hashlib.sha256(kc.read(s['addr'], s['size'])).hexdigest()
        require(f"{s['addr']:#x}" == pin['addr'] and got == pin['sha256'],
                f'Touch gate: {AMSPI} {name} at {s["addr"]:#x} is not the pinned code.')
    xrefs = {}
    for text, want in c['string_xrefs'].items():
        have = string_xrefs(kc, AMSPI, text)
        require(have == want, f'Touch gate: {text!r} is referenced from {have}, expected {want}.')
        xrefs[text] = len(have)
    seg, at, xml = _prelink(kernel, kc)
    require(xml.count(c['hold'].encode()) == 1, f"Touch gate: {c['hold']!r} is not in the prelink XML exactly once.")
    require(b'multi-touch' not in xml, 'Touch gate: some prelink XML already names multi-touch.')
    scan = name_scan(kc, [*c['node_names'], c['hold']])
    want = {n: [] for n in c['node_names']}
    want[c['hold']] = c['hold_owner']
    require(scan == want, f'Touch gate: names {scan}, expected {want}.')
    require(spi_personalities(kc) == c['spi_personalities'], f'Touch gate: SPI-device personalities {spi_personalities(kc)}.')
    rail = c['d2255_rail']
    row = kc.read(int(rail['table'], 16) + rail['index'] * 12, 12).hex()
    require(row == rail['row'], f"Touch gate: D2255 rail {rail['index']:#x} row is {row}, not {rail['row']}.")
    return {'input_raw_sha256': digest, 'amspi_segments': len(c['amspi_segments']), 'string_xrefs': xrefs,
            'hold': c['hold'], 'power_consumers': _power_consumers(kc, spec), 'd2255_rail_0x19': row,
            'prelink_free': _room(seg) - len(xml)}


def output_gates(before: bytes, after: bytes, before_kc, after_kc, spec: dict, variant: str, value: dict) -> dict:
    """After the edit: only __PRELINK_INFO changed, the plist differs only in AMSPI's personality (equal to the pinned
    donor dict plus the variant map), no new ID/IDREF, it fits, and the name scan is exactly the variant's."""
    from .kc import plist
    c = spec['checks']
    require(len(before) == len(after), 'Touch gate: kernel size changed.')
    seg, at, old = _prelink(before, before_kc)
    _, _, new = _prelink(after, after_kc)
    require(before[:at] == after[:at] and before[at + seg['size']:] == after[at + seg['size']:],
            'Touch gate: bytes outside __PRELINK_INFO changed.')
    # _prelink strips the trailing NULs, so what matters is that the XML ends (NUL terminator) inside the parsed section.
    require(len(new) < _room(seg), 'Touch gate: the XML has no NUL terminator inside __PRELINK_INFO,__info.')
    for tag in (b' ID="', b'IDREF="'):
        require(old.count(tag) == new.count(tag), f'Touch gate: {tag.decode()} count changed.')
    ET.fromstring(new)
    full_before, full_after = plist(old), plist(new)
    require(len(full_before['_PrelinkInfoDictionary']) == len(full_after['_PrelinkInfoDictionary']),
            'Touch gate: prelink entry count changed.')
    expect = copy.deepcopy(full_before)
    next(e for e in expect['_PrelinkInfoDictionary'] if e['CFBundleIdentifier'] == AMSPI)['IOKitPersonalities'] = {
        PERSONALITY: value}
    require(full_after == expect, 'Touch gate: the plist differs beyond AMSPI.IOKitPersonalities.')
    got = after_kc.kexts[AMSPI]['IOKitPersonalities'][PERSONALITY]
    require(canonical_sha256(got) == canonical_sha256(value), 'Touch gate: the written personality decodes differently.')
    starts = sorted([b, n] for b, e in after_kc.kexts.items() for n, p in (e.get('IOKitPersonalities') or {}).items()
                    if p.get('CFBundleIdentifier') == AMSPI)
    require(starts == [[AMSPI, PERSONALITY]], f'Touch gate: {AMSPI} is started by {starts}.')
    for bundle in c['personality_free']:
        require(not after_kc.kexts[bundle].get('IOKitPersonalities'), f'Touch gate: {bundle} has a personality.')
    require(spi_personalities(after_kc) == sorted([*c['spi_personalities'], [AMSPI, PERSONALITY]]),
            f'Touch gate: SPI-device personalities {spi_personalities(after_kc)}.')
    want = c['name_match_dry'] if variant == 't1' else c['name_match']
    scan = name_scan(after_kc, list(want))
    require(scan == want, f'Touch gate ({variant}): names {scan}, expected {want}.')
    require(after.count(c['hold'].encode()) == before.count(c['hold'].encode()), 'Touch gate: the TOUCH hold changed.')
    return {'name_match': scan, 'power_consumers': _power_consumers(after_kc, spec),
            'prelink_xml_growth': len(new) - len(old), 'prelink_free': _room(seg) - len(new)}


def apply_touch(kernel: bytes, donor, spec: dict, variant: str, work: Path, firmware: Path | None = None) -> tuple[bytes, dict]:
    """The touch personality on the pinned base `kernel` (thin arm64 kernelcache) with every gate; (bytes, record)."""
    from .kc import KC
    require(variant in VARIANTS, f'Unknown touch variant {variant!r}; use one of {", ".join(VARIANTS)}.')
    require(spec.get('schema') == 1 and spec.get('display_variant') == TOUCH_DISPLAY, f'Unexpected {PROFILE}.')
    require_input(kernel, spec)
    temp = Path(tempfile.mkdtemp(prefix='touch-', dir=work))
    try:
        source = temp / 'touch-source.raw'
        source.write_bytes(kernel)
        kc = KC(source)
        record = {'variant': variant, 'input_gates': input_gates(kernel, kc, spec)}
        base = donor_personality(donor, spec)
        fw = firmware_keys(firmware, spec) if VARIANTS[variant].get('firmware') else None
        value = variant_personality(base, variant, fw)
        data = add_personality(kernel, kc, AMSPI, PERSONALITY, to_xml(value), value)
        out = temp / 'touch-out.raw'
        out.write_bytes(data)
        record['output_gates'] = output_gates(kernel, data, kc, KC(out), spec, variant, value)
        digest = hashlib.sha256(data).hexdigest()
        pinned = (spec.get('outputs') or {}).get(variant)
        require(pinned is None or pinned == digest,
                f'Touch gate: the {variant} output (sha256 {digest[:16]}...) is not the pinned {pinned[:16] if pinned else ""}...')
        record.update(personality=PERSONALITY, bundle=AMSPI, personality_canonical_sha256=canonical_sha256(value),
                      added={k: (v if not isinstance(v, (bytes, list, dict)) else f'<{type(v).__name__}>')
                             for k, v in value.items() if k not in base or base[k] != v},
                      output_raw_sha256=digest, output_pinned=pinned is not None)
        return data, record
    finally:
        shutil.rmtree(temp, ignore_errors=True)


def require_touch_display(display: str | None, touch: str | None) -> None:
    """A touch build sits only on the display variant its base was pinned with (never change both in one boot)."""
    if touch is None:
        return
    require(touch in VARIANTS, f'Unknown touch variant {touch!r}; use one of {", ".join(VARIANTS)}.')
    require(display == TOUCH_DISPLAY, f'Touch {touch} is pinned on display {TOUCH_DISPLAY} (the last clean boot), not '
                                      f'{display!r}: never change a display variant and a touch variant together.')


def recorded_touch(project: Project, record: dict, sha_key: str = 'raw_sha256') -> str | None:
    """The touch variant a kernel stage (record['touch'] = {'variant': ..}) or a bundle receipt (record['touch'] = the
    variant) carries. A record written before it carried 'touch' is also caught: its raw kernel sha256 (`sha_key`) is
    compared with this target's pinned touch outputs (touch-17.json), so an older touch bundle is never taken for a
    normal one."""
    touch = record.get('touch')
    if isinstance(touch, dict):
        touch = touch.get('variant')
    if touch is not None:
        return touch
    path = project.target_dir / PROFILE
    if not path.is_file():
        return None
    outputs = load_json(path).get('outputs') or {}
    return next((v for v, sha in outputs.items() if sha and sha == record.get(sha_key)), None)


def require_touch_allowed(touch: str | None, allowed: str | None, what: str) -> None:
    """A touch kernel only rides in the boot it was approved for: `allowed` is that boot's variant (None = none)."""
    require(touch == allowed,
            f'{what} carries touch {touch!r}, but this boot allows {allowed!r} (56-touch-plan.md: a touch kernel only '
            'rides in an owner-approved touch storage boot with STORAGE_TOUCH set to that variant). Rebuild the kernel '
            'without --touch (or set STORAGE_TOUCH for an approved stage), then rebuild the bundle with --replace.')


def touch_confirmation(touch: str) -> tuple[str, str]:
    """(text, token) of the variant-specific confirmation a touch boot asks for before the DFU."""
    require(touch in STAGE_HARDWARE, f'Unknown touch variant {touch!r}.')
    return (f'This boot carries the EXPERIMENTAL touch kernel {touch} (56-touch-plan.md). {STAGE_HARDWARE[touch]} '
            'Go ahead only with the owner\'s approval for this stage and its hardware.', f'TOUCH {touch.upper()}')


def firmware_path(project: Project) -> Path:
    board = Project(project.root, project.target.replace('21H461', '20H392'))
    path = board.work / FIRMWARE
    require(path.is_file(), f'N66.mtprops is not prepared ({path}): build the {board.target} rootfs source once.')
    return path


def apply_touch_17(project: Project, kernel: bytes, work: Path, variant: str) -> tuple[bytes, dict]:
    """build_ios17_kernel's hook: touch-17.json on the finished thin kernel, the pinned n66ap 15.8.8 donor."""
    from .kc import KC
    from .kernel_d2255_17 import DONOR_RAW_SHA256, donor_path
    spec = load_json(project.profile_path(PROFILE))
    require(spec['donor']['raw_sha256'] == DONOR_RAW_SHA256, f'{PROFILE} pins a donor other than the D2255 stage\'s.')
    firmware = firmware_path(project) if VARIANTS.get(variant, {}).get('firmware') else None
    return apply_touch(kernel, KC(donor_path(project)), spec, variant, work, firmware)


def check_devicetree(blob: bytes, spec: dict) -> dict:
    """The phone's devicetree (decoded image, before iBoot): exactly one multi-touch node at the pinned path with the
    pinned names and power/reset/clock functions. The image compatible is 'multi-touch,n66,2'; iBoot hands the kernel
    'multi-touch,n66' NUL '2' (live boot56, 16.1), so both forms are in the name scan."""
    from .devicetree import parse
    want = spec['checks']['devicetree']
    nodes = [n for n in parse(blob) if n['props'].get('name', b'').rstrip(b'\0') == b'multi-touch']
    require(len(nodes) == 1, f'Devicetree: {len(nodes)} multi-touch nodes.')
    node = nodes[0]
    require(node['path'] == want['path'], f"Devicetree: the multi-touch node is {node['path']}.")
    props = node['props']
    compat = [x.decode() for x in props.get('compatible', b'').split(b'\0') if x]
    require(compat == want['compatible_image'], f'Devicetree: multi-touch compatible {compat}.')
    require(props.get('device_type', b'').rstrip(b'\0').decode() == want['device_type'], 'Devicetree: device_type changed.')
    for key, value in want['functions'].items():
        require(props.get(key, b'').hex() == value, f'Devicetree: {key} is {props.get(key, b"").hex()}, not {value}.')
    names = spec['checks']['node_names']
    require(all(n in names for n in [*compat, *want['compatible_live'], 'multi-touch']),
            'Devicetree: a node name is missing from the name scan.')
    # No other node offers a name the touch personality (or its dry form) could match, through name, compatible or
    # device_type ('2' alone, from iBoot's split of the live compatible, is matched by no personality: name_match).
    offered = {n for n in names if 'multi-touch' in n} | {DRY_NAME}
    hits = sorted(n['path'] for n in parse(blob)
                  if offered & {x.decode(errors='replace') for key in ('name', 'compatible', 'device_type')
                                for x in n['props'].get(key, b'').split(b'\0') if x})
    require(hits == [want['path']], f'Devicetree: nodes offering a touch name: {hits}.')
    require(DRY_NAME.encode() not in blob, f'Devicetree: {DRY_NAME!r} appears in the devicetree.')
    return {'node': node['path'], 'compatible': compat, 'functions': sorted(want['functions']), 'touch_name_nodes': hits}


def touch_powers_chip(touch: str | None) -> bool:
    """True for a variant whose start path calls the real Chestnut LDO2 / D2255 power functions."""
    require(touch is None or touch in VARIANTS, f'Unknown touch variant {touch!r}.')
    return touch in POWERED_TOUCH_VARIANTS


def require_chestnut_patch(patch: dict, spec: dict | None = None) -> dict:
    """The one devicetree patch allowed to use replace-bytes / requires_touch_power: Chestnut mitigation (a) on the
    multi-touch node, old CHESTNUT_OLD -> new with only the options byte changed, 03 -> 00 (setLDO 0xfffffff005e39990:
    with options 0 both `tbz w20` gates skip the shared panel bits 0x03/0x04 on enable 0x5e39a40/0x5e39a5c and disable
    0x5e39a98). With `spec` (touch-17.json) the old value must also be its devicetree pin (what check_devicetree
    accepts) and its chestnut_mitigation block must name the same patch and the powered variants."""
    old = bytes.fromhex(CHESTNUT_OLD)
    new = bytearray(old)
    new[CHESTNUT_OPTIONS_BYTE] = 0x00
    expect = {'id': CHESTNUT_PATCH_ID, 'kind': 'replace-bytes', 'node': CHESTNUT_NODE, 'property': 'function-power_ana',
              'old': old.hex(), 'new': bytes(new).hex(), 'requires_touch_power': True}
    got = {k: patch.get(k) for k in expect}
    require(got == expect, f"Devicetree patch {patch.get('id')!r} is not the pinned Chestnut mitigation: {got} != {expect}.")
    require(not patch.get('requires_pmu'), f'{CHESTNUT_PATCH_ID} must not be requires_pmu-gated (touch power gates it).')
    if spec is not None:
        want = spec['checks']['devicetree']
        require((want['path'], want['functions']['function-power_ana']) == (CHESTNUT_NODE, CHESTNUT_OLD),
                f"{PROFILE}: the multi-touch devicetree pin moved ({want['path']} "
                f"{want['functions']['function-power_ana']}); re-check Chestnut mitigation (a) before changing it.")
        pin = spec.get('chestnut_mitigation') or {}
        require({k: pin.get(k) for k in ('patch_id', 'node', 'property', 'old', 'new')} ==
                {'patch_id': CHESTNUT_PATCH_ID, 'node': expect['node'], 'property': expect['property'],
                 'old': expect['old'], 'new': expect['new']}, f'{PROFILE} chestnut_mitigation does not match {CHESTNUT_PATCH_ID}.')
        require(sorted(pin.get('applies_to') or []) == sorted(POWERED_TOUCH_VARIANTS),
                f'{PROFILE} chestnut_mitigation.applies_to is not {list(POWERED_TOUCH_VARIANTS)}.')
    return expect


def check_touch_power_patches(patches: list[dict], spec: dict | None) -> list[str]:
    """Every devicetree patch that is replace-bytes or requires_touch_power (enabled or not) must be the pinned Chestnut
    entry, at most once (a powered touch bundle without it is refused by require_chestnut_in_bundle). `spec` =
    touch-17.json, or None on a board without the touch profile (n66map: devicetree-patches.json is shared by both
    boards, and the entry stays inert there because no touch kernel can be built without the profile). Returns ids."""
    found = [p for p in patches if p.get('kind') == 'replace-bytes' or 'requires_touch_power' in p]
    for patch in found:
        require_chestnut_patch(patch, spec)
    require(len(found) <= 1, f'More than one Chestnut patch: {[p.get("id") for p in found]}.')
    return [p['id'] for p in found]


def require_chestnut_in_bundle(touch: str | None, devicetree_patches: list, what: str) -> None:
    """A powered touch bundle must carry the Chestnut patch, and no other bundle may (56-touch-plan.md, 0d)."""
    have = CHESTNUT_PATCH_ID in (devicetree_patches or [])
    if touch_powers_chip(touch):
        require(have, f'{what} carries touch {touch}, which powers the touch chip through Chestnut LDO2, but its '
                      f'devicetree lacks {CHESTNUT_PATCH_ID}: touch\'s first power-off could clear the panel\'s shared '
                      'supply bits (61-touch-stage0.md 0d). Enable it in devicetree-patches.json and rebuild.')
    else:
        require(not have, f'{what} carries {CHESTNUT_PATCH_ID} without a powered touch kernel (touch {touch!r}).')
