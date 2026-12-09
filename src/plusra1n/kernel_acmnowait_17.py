"""iOS 17 SEP-less ACM endpoint check: ask once instead of waiting forever (e3 storage boot, stage ACM-NOWAIT).

46-autoboot5 (2026-12-09): SpringBoard's lock-screen bring-up (SBLockScreenBiometricAuthenticationCoordinator ->
ACMContextCreate, command 36) blocks in the kernel. AppleSEPCredentialManager waits with timeout UINT64_MAX for the
coprocessor endpoint `sep-endpoint,scrd`, which only a running sepOS publishes, and the SEP is never started on this
boot. Two functions wait (both read by hand in the 21H461 kernel, docs/ios17-progress-log.md):

* waitForSEPEndpointOutsideACMCommandGate -> helper 0xfffffff0068eae48: serviceMatching("AppleSEPManager") and
  nameMatching("sep-endpoint,scrd"), each waitForMatchingService(dict, -1).
* getSEPEndpoint 0xfffffff0068efe0c: the same two lookups, each waitForMatchingService(dict, -1).

Each lookup is the same eight-instruction sequence:
    adrp x0, str ; add x0, x0, str ; mov x1, #0 ; bl <matching> ; cbz x0, <log+return> ; mov xN, x0 ;
    mov x1, #-1 ; bl <waitForMatchingService>
The stage changes only `mov x1, #-1` (0x92800001) to `mov x1, #0` (0xd2800001) at the four lookups.

Why this is enough and changes nothing when the endpoint exists (21H461 XNU IOService::waitForMatchingService,
0xfffffff0077c09b0, read by hand): it first returns an already-registered match (copyExistingServices) whatever the
timeout; only timeout == UINT64_MAX (`cmn x23, #1`) sleeps forever; any other value sleeps to now + timeout, then
removes its notifier and returns NULL. With 0 a missing service gives NULL at once. Both ACM functions already handle
NULL (log, release, return; nothing cached, so every later call looks again), and the send helper then returns
0xe00002c9 (kIOReturnInternalError) from sendSEPCommand without its 5/10 s reply wait: the same code iOS 16's
ACMContextCreate returns on this phone. Fail-closed: the request errors, nothing is reported as authenticated.

Sites are pinned in profiles/targets/<target>/acm-nowait-17.json; find_sites() re-derives them from the string
anchors so the pin can be checked against the kernel. Applied only on the e3 (storage boot) kernel.
"""
from __future__ import annotations

import struct

from .core import require
from .kc import KC

PROFILE = 'acm-nowait-17.json'
ACM = 'com.apple.driver.AppleSEPCredentialManager'
MOV_X1_FOREVER = 0x92800001     # mov x1, #-1   (timeout UINT64_MAX)
MOV_X1_ZERO = 0xd2800001        # mov x1, #0    (check once)
TARGETS = {b'AppleSEPManager\0': 'sepmanager', b'sep-endpoint,scrd\0': 'scrd'}
FUNCTIONS = ('wait1', 'wait2')  # by address order: the wait-1 helper (0x...eae48) precedes getSEPEndpoint


def _signed(value: int, bits: int) -> int:
    return value - (1 << bits) if value & (1 << (bits - 1)) else value


def _bl_target(pc: int, w: int):
    return pc + 4 * _signed(w & 0x3ffffff, 26) if w & 0xfc000000 == 0x94000000 else None


def _adrp_add(pc: int, adrp: int, add: int):
    """VA formed by `adrp x0, page ; add x0, x0, off`, or None."""
    if adrp & 0x9f00001f != 0x90000000 or add & 0xffc003ff != 0x91000000:
        return None
    imm = ((adrp >> 29) & 3) | (((adrp >> 5) & 0x7ffff) << 2)
    return (pc & ~4095) + (_signed(imm, 21) << 12) + ((add >> 10) & 4095)


def _acm_text(kc: KC):
    segs = [s for s in kc.ksegments(ACM) if s['name'] == '__TEXT_EXEC']
    require(len(segs) == 1, f'{ACM} __TEXT_EXEC: {len(segs)} segments')
    return segs[0]


def find_sites(kc: KC) -> list[dict]:
    """The four `mov x1, #-1` words before waitForMatchingService for AppleSEPManager / sep-endpoint,scrd in ACM.
    Raises PortError unless there are exactly two lookups of each name, in two functions, all calling one wait stub."""
    seg = _acm_text(kc)
    data = kc.read(seg['addr'], seg['size'])
    words = struct.unpack_from(f'<{len(data) // 4}I', data)
    hits = []
    for i in range(len(words) - 7):
        pc = seg['addr'] + 4 * i
        if words[i + 6] != MOV_X1_FOREVER or words[i + 2] != MOV_X1_ZERO:
            continue
        va = _adrp_add(pc, words[i], words[i + 1])
        if va is None:
            continue
        name = next((tag for text, tag in TARGETS.items() if kc.read(va, len(text)) == text), None)
        builder, wait = _bl_target(pc + 12, words[i + 3]), _bl_target(pc + 28, words[i + 7])
        cbz_x0 = words[i + 4] & 0xff00001f == 0xb4000000
        mov_from_x0 = words[i + 5] & 0xffffffe0 == 0xaa0003e0
        if name and builder and wait and cbz_x0 and mov_from_x0:
            hits.append({'va': pc + 24, 'name': name, 'builder': builder, 'wait': wait, 'guard': words[i + 7]})
    require(len(hits) == 4, f'ACM endpoint lookups (mov x1,#-1 before waitForMatchingService): '
                            f'{[(hex(h["va"]), h["name"]) for h in hits]}')
    require(len({h['wait'] for h in hits}) == 1, 'ACM endpoint lookups call different wait stubs.')
    require([h['name'] for h in hits] == ['sepmanager', 'scrd', 'sepmanager', 'scrd'],
            f'unexpected lookup order: {[h["name"] for h in hits]}')
    sites = []
    for n, hit in enumerate(hits):
        fn = FUNCTIONS[n // 2]
        sites.append({'id': f'{fn}_{hit["name"]}', 'va': hit['va'], 'expected': MOV_X1_FOREVER,
                      'replacement': MOV_X1_ZERO, 'guard': hit['guard']})
    return sites


def apply_acmnowait_17(kernel: bytes, kc: KC, profile: dict) -> tuple[bytes, dict]:
    """Apply the pinned sites. `kc` must map VA->offset in the same bytes as `kernel`. Each site's original word and
    the `bl waitForMatchingService` after it are verified first, so a different kernel is refused, not corrupted."""
    require(profile.get('schema') == 1, 'Unexpected acm-nowait-17 schema.')
    require(len(profile['sites']) == 4, 'acm-nowait-17 must pin exactly four sites.')
    seg = _acm_text(kc)
    out = bytearray(kernel)
    applied = []
    for site in profile['sites']:
        va, expected, replacement = (int(site[k], 16) for k in ('va', 'expected', 'replacement'))
        require(expected == MOV_X1_FOREVER and replacement == MOV_X1_ZERO,
                f'{site["id"]}: only mov x1, #-1 -> mov x1, #0 is reviewed.')
        require(seg['addr'] <= va < seg['addr'] + seg['size'], f'{site["id"]} at {va:#x} is outside {ACM} __TEXT_EXEC.')
        off = kc.offset(va)
        actual = struct.unpack_from('<I', out, off)[0]
        require(actual == expected, f'{site["id"]} at {va:#x}: kernel word {actual:#010x} != expected {expected:#010x}; '
                                    'refusing.')
        for delta, want in (site.get('guards') or {}).items():
            got = struct.unpack_from('<I', out, off + int(delta))[0]
            require(got == int(want, 16), f'{site["id"]} guard at {va + int(delta):#x}: {got:#010x} != {want}; refusing.')
        struct.pack_into('<I', out, off, replacement)
        applied.append({'id': site['id'], 'va': hex(va), 'old': hex(expected), 'new': hex(replacement),
                        'why': site['why']})
    return bytes(out), {'schema': 1, 'sites': applied}
