"""iOS 17 ACM-V0: talk to the phone's 15.8.8 SEP credential manager in its own (pre-iOS 16) request format.

78-baseband-plan.md sections 23-26 (2026-12-12). On this phone the SEP runs the 15.8.8 sepOS. Its credential manager
accepts the one-time init (req=1, 8 bytes 'SCRD' 0x0a ..) from the iOS 17 kernel and answers every later command
(req=4) with acmErr -3, ping included, on the full S2 boot and on a bare-ramdisk E1 boot alike; the stock 15.8.8 kernel
on the same phone, sepOS and RAM xART gets answers (init 0, ping 0, unknown command 240 -3).

Cause (read in the 15.8.8, 16.7 and 17 kernels): from iOS 16 on, AppleCredentialManager::_performCommand builds a 28-byte
request header {u32 0x001c0001 (version 1, size 0x1c), u32 sequence, u32 0, u32 context, u64 0, u32 0} and
sendSEPCommand (0xfffffff0068eddf0 in 21H461) writes it in front of every req=4 command (`cmp w20, #4; b.ne` -> with
header). The 15.8.8 kernel has no such header: its sendSEPCommand writes the command alone (writeToSEPBuffer(cmd, len)),
so its SEP finds the 'SCRD' magic at offset 0. The 15.8.8 SEP therefore reads the header as the command and refuses it
(kACMErrorBadParameter). The reply side differs only in its length floor: 15.8.8 needs >= 8 bytes (an 8-byte v1 reply
header), iOS 17 >= 12 (`cmp x9, #0xb`); both then skip the header by its own size field (u16 at +2) and copy the rest;
iOS 17's requestId/responseId comparison only logs.

Change (two words in sendSEPCommand, both reviewed against the 15.8.8 code):
  request: `b.ne <no-header path>` -> `b <no-header path>`: req=4 writes the command alone, exactly as req=1 does and as
           15.8.8 does for every request. The header is still built and only read by logging and the id log.
  reply:   `cmp xN, #0xb` -> `cmp xN, #0x7`: accept the 8-byte reply header 15.8.8's SEP sends.
Nothing else in the path changes. Fail-closed: the sites are pinned (profiles/targets/<t>/acm-v0-17.json) and
re-derived from the code shape by find_sites(); any other kernel is refused, not patched. Applied on the e3 storage
kernel with ACM-NOWAIT and ACM-SCRD-RETRY.
"""
from __future__ import annotations

import struct

from .core import require
from .kc import KC
from .kernel_acmnowait_17 import ACM, _acm_text

PROFILE = 'acm-v0-17.json'
REQUEST_ID = 'req4_without_v1_header'
REPLY_ID = 'reply_floor_v1_header_8'


def _signed(value: int, bits: int) -> int:
    return value - (1 << bits) if value & (1 << (bits - 1)) else value


def _bcond(pc: int, w: int):
    """(cond, target) of a b.cond, or None."""
    if w & 0xff000010 != 0x54000000:
        return None
    return w & 0xf, pc + 4 * _signed((w >> 5) & 0x7ffff, 19)


def _b_encode(pc: int, target: int) -> int:
    delta = (target - pc) >> 2
    require(-(1 << 25) <= delta < (1 << 25), f'b from {pc:#x} to {target:#x} is out of range.')
    return 0x14000000 | (delta & 0x3ffffff)


def _b_target(pc: int, w: int):
    return pc + 4 * _signed(w & 0x3ffffff, 26) if w & 0xfc000000 == 0x14000000 else None


def _cmp_w_imm(w: int):
    """(Rn, imm) of `cmp wN, #imm` (subs wzr, wN, #imm, no shift), or None."""
    return ((w >> 5) & 31, (w >> 10) & 0xfff) if w & 0xffc0001f == 0x7100001f else None


def _cmp_x_imm(w: int):
    return ((w >> 5) & 31, (w >> 10) & 0xfff) if w & 0xffc0001f == 0xf100001f else None


def _cbz_x(w: int):
    return w & 31 if w & 0xff000000 == 0xb4000000 else None


def _ldrh_imm(w: int):
    """(Rt, Rn, byte offset) of `ldrh wT, [xN, #imm]`, or None."""
    return (w & 31, (w >> 5) & 31, ((w >> 10) & 0xfff) * 2) if w & 0xffc00000 == 0x79400000 else None


def _ldr_x_imm(w: int):
    return (w & 31, (w >> 5) & 31, ((w >> 10) & 0xfff) * 8) if w & 0xffc00000 == 0xf9400000 else None


def find_sites(kc: KC) -> list[dict]:
    """The two sites in sendSEPCommand. Shapes (21H461):
        request: cmp wR, #4 ; b.ne T ; cbz xH, .. ; ldrh w2, [xH, #2]        (T: cbz x<cmd>, ..)  -> b.ne becomes b T
        reply:   cmp wR, #4 ; b.ne .. ; cbz xB, .. ; ldr xN, [x19, #L] ; cmp xN, #0xb ; b.ls ..    -> #0xb becomes #0x7
    Both must use the same request register, the reply site must follow the request site within the same function
    (under 0x800 bytes), and each shape must occur exactly once in the ACM kext. Raises PortError otherwise."""
    seg = _acm_text(kc)
    data = kc.read(seg['addr'], seg['size'])
    words = struct.unpack_from(f'<{len(data) // 4}I', data)
    base = seg['addr']
    requests, replies = [], []
    for i in range(1, len(words) - 6):
        pc = base + 4 * i
        cmp = _cmp_w_imm(words[i - 1])
        br = _bcond(pc, words[i])
        if cmp and cmp[1] == 4 and br and br[0] == 1:
            header = _cbz_x(words[i + 1])
            size = _ldrh_imm(words[i + 2])
            target = (br[1] - base) // 4
            if header is not None and size and size[0] == 2 and size[1] == header and size[2] == 2 \
                    and 0 <= target < len(words) and _cbz_x(words[target]) is not None:
                requests.append({'id': REQUEST_ID, 'va': pc, 'expected': words[i],
                                 'replacement': _b_encode(pc, br[1]), 'target': br[1], 'reg': cmp[0]})
        floor = _cmp_x_imm(words[i])
        if floor and floor[1] == 0xb and i >= 4:
            load = _ldr_x_imm(words[i - 1])
            ls = _bcond(pc + 4, words[i + 1])
            c4 = _cmp_w_imm(words[i - 4])
            ne = _bcond(pc - 12, words[i - 3])
            if load and load[0] == floor[0] and load[1] == 19 and ls and ls[0] == 9 and c4 and c4[1] == 4 \
                    and ne and ne[0] == 1 and _cbz_x(words[i - 2]) is not None:
                replies.append({'id': REPLY_ID, 'va': pc, 'expected': words[i],
                                'replacement': words[i] - (4 << 10), 'reg': c4[0]})
    require(len(requests) == 1, f'ACM req=4 header branch: {[hex(h["va"]) for h in requests]} (want exactly one)')
    require(len(replies) == 1, f'ACM reply length floor: {[hex(h["va"]) for h in replies]} (want exactly one)')
    req, rep = requests[0], replies[0]
    require(req['reg'] == rep['reg'] and 0 < rep['va'] - req['va'] < 0x800,
            'ACM-V0: the two sites are not in the same sendSEPCommand; refusing.')
    return [req, rep]


def apply_acmv0_17(kernel: bytes, kc: KC, profile: dict) -> tuple[bytes, dict]:
    """Apply the two pinned sites. `kc` must map VA->offset in the same bytes as `kernel`. Each original word, its
    guards and the exact reviewed rewrite are checked first, so a different kernel is refused, not corrupted."""
    require(profile.get('schema') == 1, 'Unexpected acm-v0-17 schema.')
    sites = profile.get('sites') or []
    require(sorted(s['id'] for s in sites) == sorted((REQUEST_ID, REPLY_ID)),
            'acm-v0-17 must pin exactly the request and reply sites.')
    seg = _acm_text(kc)
    out = bytearray(kernel)
    applied = []
    for site in sites:
        va, expected, replacement = (int(site[k], 16) for k in ('va', 'expected', 'replacement'))
        require(seg['addr'] <= va < seg['addr'] + seg['size'], f'{site["id"]} at {va:#x} is outside {ACM} __TEXT_EXEC.')
        if site['id'] == REQUEST_ID:
            br = _bcond(va, expected)
            require(br is not None and br[0] == 1 and _b_target(va, replacement) == br[1],
                    f'{site["id"]}: only `b.ne T` -> `b T` is reviewed.')
        else:
            old, new = _cmp_x_imm(expected), _cmp_x_imm(replacement)
            require(old is not None and new is not None and old[0] == new[0] and old[1] == 0xb and new[1] == 0x7
                    and expected - replacement == 4 << 10, f'{site["id"]}: only `cmp xN, #0xb` -> `#0x7` is reviewed.')
        off = kc.offset(va)
        actual = struct.unpack_from('<I', out, off)[0]
        require(actual == expected, f'{site["id"]} at {va:#x}: kernel word {actual:#010x} != expected {expected:#010x}; '
                                    'refusing.')
        guards = site.get('guards') or {}
        require(len(guards) >= 3, f'{site["id"]}: at least three guard words are required.')
        for delta, want in guards.items():
            got = struct.unpack_from('<I', out, off + int(delta))[0]
            require(got == int(want, 16), f'{site["id"]} guard at {va + int(delta):#x}: {got:#010x} != {want}; refusing.')
        struct.pack_into('<I', out, off, replacement)
        applied.append({'id': site['id'], 'va': hex(va), 'old': hex(expected), 'new': hex(replacement),
                        'why': site['why']})
    return bytes(out), {'schema': 1, 'sites': applied}
