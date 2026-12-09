"""iOS 17 SEP-less device-lock-state override for the e3 storage boot (option 1: report the device as unlocked, so
containermanagerd hands out data containers and lsd / SpringBoard stop waiting).

The 2026-12-07 stackshot showed SpringBoard waiting on lsd, lsd waiting on containermanagerd, and containermanagerd
idle: with no SEP the keybag never signals unlock, so AppleCredentialManager's ACMKeybagKernelService keeps reporting
deviceLockState = Locked. On this boot /private/var is a RAM tmpfs (plusra1n-earlyboot) and the Data volume is never
mounted, so container creation under /var does not need real data-protection class keys — only the *reported* state
gates the waiters. The phone's own boot log prints "deviceLockState =LOCKED(1)", so Locked = 1 and Unlocked = 0.

Two sites in ACMKeybagKernelService::_currentDeviceStateFromKeybag (two compiled copies in the kernelcache). Each ends
by writing the computed device lock state through the caller's out-pointer; we force that written value to Unlocked (0):

1. Operative copy (reached from checkInitialLockStateOnce): the mapping call whose result is stored, found by the
   unique triple  `bl <map>` ; `mov w21, #0` ; `strb w0, [x20]`.  The `bl` becomes `mov w0, #0`.
2. Inline copy: `csel w8, w9, wzr, lo` ; `strb w8, [x20]`.  The `csel` becomes `mov w8, #0`.

Each site is verified against its exact original words before patching, so a kernel that does not match is refused
rather than corrupted. UNPROVEN on hardware: whether reporting Unlocked is sufficient to unblock the home screen is
what the boot test decides.
"""
from __future__ import annotations

import struct

from .core import require
from .kc import KC

UNLOCKED = 0

# Operative copy: bl <mapper> ; mov w21,#0 ; strb w0,[x20]
OP_MOV_W21_0 = 0x52800015
OP_STRB_W0_X20 = 0x39000280
OP_REPLACEMENT = 0x52800000            # mov w0, #0
# Inline copy: csel w8,w9,wzr,lo ; strb w8,[x20]
IN_CSEL = 0x1a9f3128
IN_STRB_W8_X20 = 0x39000288
IN_REPLACEMENT = 0x52800008            # mov w8, #0


def _all_exec(kc: KC):
    """(va, [words]) for every __TEXT_EXEC segment in the base kernel and all bundles (deduped by address)."""
    seen = set()
    groups = [kc.segments]
    for name in kc.kexts:
        try:
            groups.append(kc.ksegments(name))
        except (KeyError, StopIteration, ValueError, AssertionError):
            continue
    for segs in groups:
        for s in segs or []:
            if s['name'] == '__TEXT_EXEC' and s['size'] and s['addr'] not in seen:
                seen.add(s['addr'])
                data = kc.read(s['addr'], s['size'])
                yield s['addr'], list(struct.unpack_from(f'<{len(data) // 4}I', data))


def _is_bl(w: int) -> bool:
    return w & 0xfc000000 == 0x94000000


def find_sites(kc: KC) -> dict:
    """Locate both _currentDeviceStateFromKeybag device-state stores by their unique instruction patterns. Raises on
    anything but exactly one match each, so an ambiguous or changed kernel is refused."""
    operative, inline = [], []
    for base, words in _all_exec(kc):
        for i in range(len(words) - 1):
            if words[i] == IN_CSEL and words[i + 1] == IN_STRB_W8_X20:
                inline.append((base + 4 * i, words[i]))
            if i + 2 < len(words) and _is_bl(words[i]) and words[i + 1] == OP_MOV_W21_0 and words[i + 2] == OP_STRB_W0_X20:
                operative.append((base + 4 * i, words[i]))
    require(len(operative) == 1,
            f'operative _currentDeviceStateFromKeybag store (bl; mov w21,#0; strb w0,[x20]): {[hex(a) for a, _ in operative]}')
    require(len(inline) == 1,
            f'inline _currentDeviceStateFromKeybag store (csel w8,w9,wzr,lo; strb w8,[x20]): {[hex(a) for a, _ in inline]}')
    return {
        'schema': 1,
        'sites': [
            {'id': 'acm_devicestate_operative', 'va': hex(operative[0][0]), 'expected': hex(operative[0][1]),
             'replacement': hex(OP_REPLACEMENT), 'kind': 'bl_to_mov_w0',
             'why': 'bl <keybag-state mapper> whose result is stored as deviceLockState -> mov w0, #0 (Unlocked)'},
            {'id': 'acm_devicestate_inline', 'va': hex(inline[0][0]), 'expected': hex(IN_CSEL),
             'replacement': hex(IN_REPLACEMENT), 'kind': 'csel_to_mov_w8',
             'why': 'csel w8,w9,wzr,lo feeding strb w8,[x20] (deviceLockState) -> mov w8, #0 (Unlocked)'},
        ],
    }


def _check_kind(site: dict, expected: int, replacement: int) -> None:
    kind = site['kind']
    if kind == 'bl_to_mov_w0':
        require(_is_bl(expected) and replacement == OP_REPLACEMENT, f'{site["id"]}: not bl -> mov w0, #0')
    elif kind == 'csel_to_mov_w8':
        require(expected == IN_CSEL and replacement == IN_REPLACEMENT, f'{site["id"]}: not csel -> mov w8, #0')
    else:
        require(False, f'{site["id"]}: unknown kind {kind!r}')


def apply_lockstate_17(kernel: bytes, kc: KC, profile: dict) -> tuple[bytes, dict]:
    """Apply the pinned device-lock-state sites. `kc` must map VA->offset in the same bytes as `kernel`. Each site's
    exact original word is verified before the write, and the two sites' neighbours (the strb that consumes the value)
    are checked as guards, so a non-matching kernel is refused rather than corrupted."""
    require(profile.get('schema') == 1, 'Unexpected lockstate-17 schema.')
    out = bytearray(kernel)
    applied = []
    for site in profile['sites']:
        va = int(site['va'], 16)
        expected = int(site['expected'], 16)
        replacement = int(site['replacement'], 16)
        _check_kind(site, expected, replacement)
        off = kc.offset(va)
        actual = struct.unpack_from('<I', out, off)[0]
        require(actual == expected,
                f'{site["id"]} at {va:#x}: kernel word {actual:#010x} != expected {expected:#010x}; refusing.')
        # Guard: the store that consumes the value must be right where we expect, so we only patch the real site.
        guard_off = off + (8 if site['kind'] == 'bl_to_mov_w0' else 4)
        guard = struct.unpack_from('<I', out, guard_off)[0]
        want = OP_STRB_W0_X20 if site['kind'] == 'bl_to_mov_w0' else IN_STRB_W8_X20
        require(guard == want, f'{site["id"]} guard at {va + (guard_off - off):#x}: {guard:#010x} != {want:#010x}; refusing.')
        struct.pack_into('<I', out, off, replacement)
        applied.append({'id': site['id'], 'va': va, 'old': expected, 'new': replacement, 'why': site['why']})
    require(len(applied) == len(profile['sites']) == 2, 'lockstate-17 must apply exactly the two pinned sites.')
    return bytes(out), {'sites': applied, 'schema': 1}
