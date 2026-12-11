"""iOS 17 ACM-SCRD-RETRY: a failed SCRD init no longer latches (e3 storage boot, companion of ACM-NOWAIT).

78-baseband-plan.md section 13 (2026-12-11, read by hand in the 21H461 kernel and the S2/3c logs): every ACM command on
the S2 boots (25, 36, 51) comes back from the SEP with acmErr -3, so ACMContextCreate fails with 0xe00002c9 for
mobileactivationd, coreauthd, SpringBoard and identityservicesd.

Cause. Before its first command, AppleCredentialManager::_performCommand calls performSCRDInitialization
(0xfffffff0068edc20), which sends the SEP's credential manager a one-time init: req=1, 8 bytes, 'SCRD' magic
(0x53435244) + 0x0a (logged as "SEP cmd(10)"). Done flag: byte [this+0x171]. On failure the code logs the assert at
AppleCredentialManager.cpp:1344 and then branches back to the flag store, so the flag is set even when the init never
reached the SEP, and nothing ever clears it (iOS 16.7 latches the same way, at [this+0x179]).
A stock kernel never hits this: getSEPEndpoint waits forever, so the first command blocks until the SEP is up. With
ACM-NOWAIT the lookup checks once, and on our boots the first command (AMFI's developer-mode query) runs about 0.1 s
after the kext starts, ~50 s before plusra1n-sep boots the SEP. The init fails with 0xe00002db (not ready), the flag
latches, and the SEP rejects every later command. Evidence: every S2 boot logs `req=1 ... inLen=8` failing with
0xe00002db followed by the line-1344 assert, and no `cmd(10)` after the endpoint is enabled; on the 3c RAM boot the
SEP was already up at the first command and `cmd(10) ... acmErr=0`.

Change (one word): the error path's `b <flag store>` becomes `b <flag store + 4>`, so a failed init leaves the flag
clear and the next command sends it again. Before the SEP is up each retry fails fast as before (ACM-NOWAIT); the first
command after it is up delivers the init. The success path is untouched, and the message bytes do not depend on when
it is sent (byte 5, [this+0x170], is set to 0x28 when the object is set up, as iOS 16.7's [this+0x178], and has no
writer after that). Fail-closed: nothing reports success.

Sites are pinned in profiles/targets/<target>/acm-scrd-retry-17.json; find_sites() re-derives the site from the code
shape so the pin can be checked against the kernel. Applied on the e3 kernel together with ACM-NOWAIT (without
ACM-NOWAIT the kernel waits and the init cannot fail this way).
"""
from __future__ import annotations

import struct

from .core import require
from .kc import KC
from .kernel_acmnowait_17 import ACM, _acm_text, _bl_target

PROFILE = 'acm-scrd-retry-17.json'
SCRD_MAGIC_WORDS = (0xd28a4888,     # mov  x8, #0x5244
                    0xf2aa6868,     # movk x8, #0x5343, lsl #16   ('SCRD')
                    0xf2c00148)     # movk x8, #0xa, lsl #32      (init version byte, logged as cmd 10)
MOV_W1_1 = 0x52800021               # req = 1
MOV_W4_8 = 0x52800104               # length = 8
SITE_ID = 'scrd_init_failure_keeps_retry'


def _signed(value: int, bits: int) -> int:
    return value - (1 << bits) if value & (1 << (bits - 1)) else value


def _b_target(pc: int, w: int):
    return pc + 4 * _signed(w & 0x3ffffff, 26) if w & 0xfc000000 == 0x14000000 else None


def _b_encode(pc: int, target: int) -> int:
    delta = (target - pc) >> 2
    require(-(1 << 25) <= delta < (1 << 25), f'b from {pc:#x} to {target:#x} is out of range.')
    return 0x14000000 | (delta & 0x3ffffff)


def _cbnz_w0_target(pc: int, w: int):
    return pc + 4 * _signed((w >> 5) & 0x7ffff, 19) if w & 0xff00001f == 0x35000000 else None


def _strb_imm(w: int):
    """(Rt, Rn, offset) of `strb wT, [xN, #imm]` (unsigned offset form), or None."""
    return (w & 31, (w >> 5) & 31, (w >> 10) & 0xfff) if w & 0xffc00000 == 0x39000000 else None


def _ldrb_imm(w: int):
    return (w & 31, (w >> 5) & 31, (w >> 10) & 0xfff) if w & 0xffc00000 == 0x39400000 else None


def find_sites(kc: KC) -> list[dict]:
    """The `b <flag store>` at the end of performSCRDInitialization's failure path. Shape (21H461):
        ldrb wA, [xN, #F] ; cbnz wA, <after store> ; mov x8, 'SCRD' ; movk ... ; ... mov w1, #1 ; ... mov w4, #8 ;
        ... bl <sendSEPCommand> ; cbnz w0, <err> ; strb wB, [xN, #F] ; ...   <err>: assert log ... ; b <strb>
    Raises PortError unless exactly one such site exists in the ACM kext."""
    seg = _acm_text(kc)
    data = kc.read(seg['addr'], seg['size'])
    words = struct.unpack_from(f'<{len(data) // 4}I', data)
    base = seg['addr']
    hits = []
    for i in range(24, len(words)):
        store = _strb_imm(words[i])
        err = _cbnz_w0_target(base + 4 * (i - 1), words[i - 1])
        send = _bl_target(base + 4 * (i - 2), words[i - 2])
        if not (store and err and send):
            continue
        window = words[i - 24:i - 2]
        magic = next((j for j in range(len(window) - 2) if tuple(window[j:j + 3]) == SCRD_MAGIC_WORDS), None)
        if magic is None or MOV_W1_1 not in window[magic:] or MOV_W4_8 not in window[magic:]:
            continue
        # the flag check guarding the init: ldrb wA, [xN, #F] ; cbnz wA, <store + 4>
        head = i - 24 + magic - 2
        load = _ldrb_imm(words[head])
        skip = words[head + 1]
        if not (load and load[1:] == store[1:] and skip & 0xff00001f == 0x35000000 | load[0]):
            continue
        if base + 4 * head + 4 + 4 * _signed((skip >> 5) & 0x7ffff, 19) != base + 4 * (i + 1):
            continue
        store_va = base + 4 * i
        e = (err - base) // 4
        backs = [k for k in range(e, min(e + 40, len(words))) if _b_target(base + 4 * k, words[k]) == store_va]
        if len(backs) != 1:
            continue
        site = base + 4 * backs[0]
        hits.append({'id': SITE_ID, 'va': site, 'expected': words[backs[0]],
                     'replacement': _b_encode(site, store_va + 4), 'store': store_va, 'store_word': words[i],
                     'send': send, 'flag_offset': store[2]})
    require(len(hits) == 1, f'ACM SCRD init failure branch: {[hex(h["va"]) for h in hits]} (want exactly one)')
    return hits


def apply_acmscrd_17(kernel: bytes, kc: KC, profile: dict) -> tuple[bytes, dict]:
    """Apply the pinned site. `kc` must map VA->offset in the same bytes as `kernel`. The original word, the guards and
    the branch arithmetic are verified first, so a different kernel is refused, not corrupted."""
    require(profile.get('schema') == 1, 'Unexpected acm-scrd-retry-17 schema.')
    require(len(profile['sites']) == 1, 'acm-scrd-retry-17 must pin exactly one site.')
    seg = _acm_text(kc)
    out = bytearray(kernel)
    applied = []
    for site in profile['sites']:
        va, expected, replacement = (int(site[k], 16) for k in ('va', 'expected', 'replacement'))
        require(seg['addr'] <= va < seg['addr'] + seg['size'], f'{site["id"]} at {va:#x} is outside {ACM} __TEXT_EXEC.')
        old_target, new_target = _b_target(va, expected), _b_target(va, replacement)
        require(old_target is not None and new_target == old_target + 4,
                f'{site["id"]}: only `b <flag store>` -> `b <flag store + 4>` is reviewed.')
        off = kc.offset(va)
        actual = struct.unpack_from('<I', out, off)[0]
        require(actual == expected, f'{site["id"]} at {va:#x}: kernel word {actual:#010x} != expected {expected:#010x}; '
                                    'refusing.')
        guards = site.get('guards') or {}
        require(str(old_target - va) in guards, f'{site["id"]}: the flag store at the branch target must be guarded.')
        require(_strb_imm(int(guards[str(old_target - va)], 16)) is not None,
                f'{site["id"]}: the branch target guard is not a strb.')
        for delta, want in guards.items():
            got = struct.unpack_from('<I', out, off + int(delta))[0]
            require(got == int(want, 16), f'{site["id"]} guard at {va + int(delta):#x}: {got:#010x} != {want}; refusing.')
        struct.pack_into('<I', out, off, replacement)
        applied.append({'id': site['id'], 'va': hex(va), 'old': hex(expected), 'new': hex(replacement),
                        'why': site['why']})
    return bytes(out), {'schema': 1, 'sites': applied}
