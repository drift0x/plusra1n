"""Neutralise the A10-only CPU instructions an iPadOS 17 kernel uses, so it can run on the ARMv8.0 A9.

Companion to `kernel_ctrr` (which handles the CTRR lockdown registers). The sites are a reviewed, hash-checked list in
`profiles/targets/<target>/a10-cpu.json`, derived by `tools/derive_a10_cpu_sites.py`
(docs/research/ios17/A10_CPU.md):
- `msr pan, #imm` (PSTATE.PAN, ARMv8.1) is UNDEFINED on the A9: it becomes NOP (PAN stays off, as on any v8.0 CPU).
- reads of PAN, of reserved ID registers, and of A10-only Apple registers become `MOVZ Xt, #0` (what a CPU without
  them reports); writes to A10-only Apple registers (HID errata bits, PMC8/PMC9, ...) become NOP, as the A9 kernels
  never write them.
Without this, the first PAN toggle faults and the exception path faults again: the boot dies with nothing on screen.

UNVERIFIED on hardware. Pure function, unit-tested against the real kernel bytes.
"""
import hashlib
import struct

from .core import require

NOP = 0xd503201f
KINDS = ('nop_pstate', 'nop_write', 'read_zero')


def check_site(site: dict, expected: int, replacement: int):
    kind, va = site['kind'], site['va']
    require(kind in KINDS, f'Unknown A10 CPU site kind {kind!r} at {va}.')
    if kind == 'nop_pstate':
        require(expected & 0xfffff0ff == 0xd500409f and replacement == NOP, f'{va}: not an msr pan,#imm -> NOP site.')
    elif kind == 'nop_write':
        require(expected & 0xfff00000 == 0xd5100000 and replacement == NOP,
                f'{va}: not a system-register write -> NOP site.')
    else:
        require(expected & 0xfff00000 == 0xd5300000 and replacement == 0xd2800000 | (expected & 0x1f),
                f'{va}: not a system-register read -> MOVZ Xt,#0 (same register) site.')


def apply_a10_cpu(kernel: bytes, kc, profile: dict, *, slice_offset: int = 0, slice_size: int | None = None) -> bytes:
    """Return a copy of the (thin, or fat with its slice given) kernel with every A10-only site neutralised."""
    require(profile.get('schema') == 1, 'Unexpected a10-cpu schema.')
    size = len(kernel) - slice_offset if slice_size is None else slice_size
    actual = hashlib.sha256(kernel[slice_offset:slice_offset + size]).hexdigest()
    require(actual == profile['kernel_raw_sha256'],
            'The kernel is not the one the A10 CPU sites were derived from; refusing to patch.')
    out = bytearray(kernel)
    for site in profile['sites']:
        expected, replacement = int(site['expected'], 16), int(site['replacement'], 16)
        check_site(site, expected, replacement)
        offset = kc.offset(int(site['va'], 16))
        word = struct.unpack_from('<I', out, offset)[0]
        require(word == expected, f"A10 CPU site {site['va']}: kernel word {word:#010x} != expected {expected:#010x}.")
        struct.pack_into('<I', out, offset, replacement)
    return bytes(out)
