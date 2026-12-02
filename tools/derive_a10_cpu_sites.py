#!/usr/bin/env python3
"""Derive the A10-only CPU instruction sites of an iOS 17 (A10) kernel that an A9 cannot execute.

Method (docs/research/ios17/A10_CPU.md): every MSR/MRS and MSR-immediate in the kernel's and kexts' executable
segments is compared with the A9 kernels plusra1n already boots (the ported 16.7.16 kernel and the phone's own 15.8.8
kernel). An encoding no A9 kernel ever uses is A10-only:
- PSTATE.PAN (`msr pan, #imm`, ARMv8.1): UNDEFINED on the ARMv8.0 A9          -> NOP
- `mrs xN, PAN`: the A9 has no PAN, so it architecturally reads 0           -> MOVZ xN, #0
- reserved ID registers (ID_AA64SMFR0_EL1, ID_AA64ISAR2_EL1): RAZ on v8.0    -> MOVZ xN, #0
- A10-only Apple IMPDEF registers (HID errata bits, PMC8/PMC9, ...)         -> writes NOP, reads MOVZ xN, #0
CTRR (`S3_4_C15_C2_*`) has its own reviewed profile (ctrr-disable.json) and is excluded here. Sites in FairPlayIOKit's
obfuscated code are excluded: they follow an indirect branch and would fault on an A10 too, so they never execute.

    python3 tools/derive_a10_cpu_sites.py A9_16.raw A9_15.raw K17.raw > profiles/targets/n66ap-21H461/a10-cpu.json
"""
import hashlib
import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from plusra1n.kc import KC  # noqa: E402

EXEC = ('__TEXT_EXEC', '__PLK_TEXT_EXEC')
CTRR = {(3, 4, 15, 2, n) for n in range(5)}
PAN_REG = (3, 0, 4, 2, 3)
ID_RAZ = {(3, 0, 0, 4, 5): 'ID_AA64SMFR0_EL1', (3, 0, 0, 6, 2): 'ID_AA64ISAR2_EL1'}
EXCLUDED_KEXTS = {'com.apple.driver.FairPlayIOKit'}
NOP = 0xd503201f


def words(kc):
    for segment in kc.segments:
        if segment['name'] in EXEC:
            count = segment['size'] // 4
            data = struct.unpack_from(f'<{count}I', kc.data, kc.base + segment['offset'])
            for index, word in enumerate(data):
                yield segment['addr'] + index * 4, word


def sysreg(word):
    if (word & 0xffd00000) != 0xd5100000:
        return None
    key = (2 + ((word >> 19) & 1), (word >> 16) & 7, (word >> 12) & 15, (word >> 8) & 15, (word >> 5) & 7)
    return key, bool(word & (1 << 21)), word & 0x1f       # register, is-read, Rt


def is_pan_imm(word):
    return (word & 0xfffff0ff) == 0xd500409f


def name(key):
    if key == PAN_REG:
        return 'PAN'
    return ID_RAZ.get(key) or 'S{}_{}_C{}_C{}_{}'.format(*key)


def kext_ranges(kc):
    ranges = []
    for kext in kc.kexts:
        for segment in kc.ksegments(kext):
            if 'TEXT_EXEC' in segment['name']:
                ranges.append((segment['addr'], segment['addr'] + segment['size'], kext))
    return ranges


def owner(ranges, va):
    return next((kext for start, end, kext in ranges if start <= va < end), 'kernel')


def derive(a9_paths, k17_path):
    known = set()
    for path in a9_paths:
        known |= {hit[0] for _, word in words(KC(path)) if (hit := sysreg(word))}
    kc = KC(k17_path)
    ranges = kext_ranges(kc)
    sites, excluded = [], []
    for va, word in words(kc):
        if is_pan_imm(word):
            site = {'va': f'{va:#x}', 'kind': 'nop_pstate', 'reg': 'PAN', 'expected': f'{word:#010x}', 'replacement': f'{NOP:#010x}'}
        elif (hit := sysreg(word)) and hit[0] not in known and hit[0] not in CTRR:
            key, read, rt = hit
            if read:
                site = {'va': f'{va:#x}', 'kind': 'read_zero', 'reg': name(key), 'expected': f'{word:#010x}',
                        'replacement': f'{0xd2800000 | rt:#010x}'}
            else:
                site = {'va': f'{va:#x}', 'kind': 'nop_write', 'reg': name(key), 'expected': f'{word:#010x}',
                        'replacement': f'{NOP:#010x}'}
        else:
            continue
        site['in'] = owner(ranges, va)
        (excluded if site['in'] in EXCLUDED_KEXTS else sites).append(site)
    return {'schema': 1,
            'kernel_raw_sha256': hashlib.sha256(Path(k17_path).read_bytes()).hexdigest(),
            'note': ('A10-only CPU instructions in the iPad 6 iOS 17.7.11 kernel, neutralised for the ARMv8.0 A9. '
                     'Derived by tools/derive_a10_cpu_sites.py against the A9 16.7.16 port kernel and the phone\'s '
                     '15.8.8 kernel; see docs/research/ios17/A10_CPU.md. CTRR is in ctrr-disable.json.'),
            'excluded': excluded, 'sites': sites}


if __name__ == '__main__':
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    print(json.dumps(derive(sys.argv[1:3], sys.argv[3]), indent=1))
