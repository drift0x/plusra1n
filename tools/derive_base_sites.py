"""Research: derive the base-stage (D..O) constants for another iPad 16.1 kernel.

Read-only on both kernels. Every constant in kernel_base.py is classified and
re-derived from the new kernel by content, never by arithmetic on addresses:

* code sites: unique masked instruction match in the same kext (port_sites.py)
* kernel exports: the new kernel's own LC_SYMTAB
* the interrupt-state stub: the one stub in the same kext whose GOT holds
  _ml_get_interrupts_enabled
* strings: unique content match
* the ARM function resolver: followed from the mapped BL through its stub and GOT,
  then checked to carry the same symbol name as in the reference kernel

Writes a site map: {reference VA: new VA}. kernel_base applies it for targets
that declare one; the 20B82 iPhone 7 path is untouched.

usage: PYTHONPATH=src:tools python3 tools/derive_base_sites.py REF.raw NEW.raw OUT.json
"""
import json
import struct
import sys

from plusra1n.kc import KC
from plusra1n.kernel_base import symbols, signed
from port_sites import find_site

CODE = [
    ('com.apple.driver.AppleARMWatchdogTimer', 0xfffffff006c378a8),
    ('com.apple.driver.AppleARMWatchdogTimer', 0xfffffff006c39268),
    ('com.apple.driver.AppleEmbeddedUSB', 0xfffffff005f3c1c0),
    ('com.apple.driver.AppleEmbeddedUSB', 0xfffffff005f3a228),
    ('com.apple.driver.AppleEmbeddedUSB', 0xfffffff005f3bdec),
    ('com.apple.driver.AppleEmbeddedUSB', 0xfffffff005f3e8a0),
    ('com.apple.driver.AppleS5L8960XUSB', 0xfffffff006c7a228),
    ('com.apple.iokit.IOUSBDeviceFamily', 0xfffffff005f6e61c),
    ('com.apple.iokit.IOUSBDeviceFamily', 0xfffffff005f6e620),
    ('com.apple.iokit.IOUSBDeviceFamily', 0xfffffff005f6e624),
    ('com.apple.driver.AppleSynopsysOTGDevice', 0xfffffff00627c1f0),
    ('com.apple.driver.AppleSynopsysOTGDevice', 0xfffffff00627c79c),
    ('com.apple.driver.AppleSynopsysOTGDevice', 0xfffffff00627e0b4),
    ('com.apple.driver.AppleSynopsysOTGDevice', 0xfffffff00627e854),
    ('com.apple.driver.AppleSynopsysOTGDevice', 0xfffffff00627ea44),
    ('com.apple.driver.AppleSynopsysOTGDevice', 0xfffffff00627f71c),
    ('com.apple.driver.AppleSynopsysOTGDevice', 0xfffffff00627c2d4),
    ('XNU', 0xfffffff0075f196c),
    ('XNU', 0xfffffff0075f1970),
    ('com.apple.filesystems.apfs', 0xfffffff006402120),
    ('com.apple.filesystems.apfs', 0xfffffff006402124),
    ('com.apple.filesystems.apfs', 0xfffffff0064023a4),
    ('com.apple.filesystems.apfs', 0xfffffff0064023a8),
    ('com.apple.driver.AppleFirmwareUpdateKext', 0xfffffff005b0f9b4),
    ('com.apple.driver.AppleM68Buttons', 0xfffffff006b9c454),
    ('com.apple.driver.AppleM68Buttons', 0xfffffff006b9c48c),
]
EXPORTS = {0xfffffff007215444: '_printf', 0xfffffff0077bb330: '_IOLog'}
STRINGS = {0xfffffff005795f72: b'function-wake_button_%s\0',
           0xfffffff007072a89: b'rootvp not authenticated after mounting'}
INTERRUPT_STUB = 0xfffffff00628e24c
RESOLVER_GOT, RESOLVER = 0xfffffff006fbd400, 0xfffffff005836224
BUTTON_PC = 0xfffffff006b9c48c
BUTTON_FILE_OFFSET = 0x024ac4a8


def fail(message):
    sys.exit(f'FAILED: {message}')


def stub_got(k, pc):
    a, b, c = struct.unpack('<III', k.read(pc, 12))
    if a & 0x9f00001f != 0x90000010 or b & 0xffc003ff != 0xf9400210 or c != 0xd61f0200:
        return None
    immediate = signed(((a >> 5) & 0x7ffff) * 4 + ((a >> 29) & 3), 21)
    return (pc & ~4095) + (immediate << 12) + ((b >> 10) & 4095) * 8


def bl_target(k, pc):
    op = struct.unpack('<I', k.read(pc, 4))[0]
    if op & 0xfc000000 != 0x94000000:
        fail(f'expected BL at {pc:#x}')
    return pc + 4 * signed(op & 0x3ffffff, 26)


def string_va(k, needle):
    hits, start = [], 0
    while (i := k.data.find(needle, start)) >= 0:
        hits.append(i)
        start = i + 1
    if len(hits) != 1:
        fail(f'{needle!r} occurs {len(hits)} times')
    off = hits[0]
    seg = next(s for s in k.segments if k.base + s['offset'] <= off < k.base + s['offset'] + s['size'])
    return seg['addr'] + off - k.base - seg['offset']


def main():
    ref, new, out = KC(sys.argv[1]), KC(sys.argv[2]), sys.argv[3]
    site, notes = {}, {}
    for kext, address in CODE:
        status, where, detail = find_site(ref, new, kext, address)
        if status != 'FOUND' or detail != 'same instruction bytes':
            fail(f'{kext} {address:#x}: {status} {detail}')
        site[address] = where
    rs, ns = symbols(ref), symbols(new)
    for address, name in EXPORTS.items():
        if rs.get(name) != address:
            fail(f'reference {name} is not {address:#x}')
        site[address] = ns[name]
    interrupts = ns['_ml_get_interrupts_enabled']
    otg = [s for s in new.ksegments('com.apple.driver.AppleSynopsysOTGDevice') if s['name'] == '__TEXT_EXEC'][0]
    stubs = [pc for pc in range(otg['addr'], otg['addr'] + otg['size'] - 8, 4)
             if (g := stub_got(new, pc)) and struct.unpack('<Q', new.read(g, 8))[0] == interrupts]
    if len(stubs) != 1:
        fail(f'{len(stubs)} interrupt-state stubs')
    if stub_got(ref, INTERRUPT_STUB) is None:
        fail('reference interrupt stub shape')
    site[INTERRUPT_STUB] = stubs[0]
    for address, needle in STRINGS.items():
        if ref.read(address, len(needle)) != needle:
            fail(f'reference string at {address:#x}')
        site[address] = string_va(new, needle)
    # Resolver: BL at the button site -> stub -> GOT -> function; names must agree.
    got = stub_got(new, bl_target(new, site[BUTTON_PC]))
    if got is None or stub_got(ref, bl_target(ref, BUTTON_PC)) != RESOLVER_GOT:
        fail('button resolver stub')
    resolver = struct.unpack('<Q', new.read(got, 8))[0]
    # The resolver is unexported: prove identity by its code. Find its owner in the
    # reference kernel, match its first instructions in the new kernel, and require
    # that to be exactly where the new GOT points.
    owners = [n for n, e in ref.kexts.items() if e.get('_PrelinkExecutableLoadAddr') and any(
        s['name'] == '__TEXT_EXEC' and s['addr'] <= RESOLVER < s['addr'] + s['size'] for s in ref.ksegments(n))]
    if len(owners) != 1:
        fail(f'resolver owner: {owners}')
    status, where, detail = find_site(ref, new, owners[0], RESOLVER, before=0, after=24)
    if status != 'FOUND' or where != resolver:
        fail(f'resolver body: {status} {where} vs GOT {resolver:#x}')
    site[RESOLVER_GOT], site[RESOLVER] = got, resolver
    notes['resolver'] = f'{owners[0]} function at reference {RESOLVER:#x} ({detail})'
    if ref.offset(BUTTON_PC) != BUTTON_FILE_OFFSET:
        fail('reference button file offset')
    notes['button_file_offset'] = hex(new.offset(site[BUTTON_PC]))
    report = {'schema': 1, 'reference_kernel': 'iPad7,5 iPadOS 16.1 20B82 (A10) research input',
              'kernel': 'derived by tools/derive_base_sites.py; see PORTING_NOTES.md',
              'sites': {hex(a): hex(b) for a, b in sorted(site.items())},
              'offsets': {hex(BUTTON_FILE_OFFSET): notes['button_file_offset']},
              'resolver': notes['resolver']}
    open(out, 'w').write(json.dumps(report, indent=2) + '\n')
    afu = new.offset(site[0xfffffff005b0f9b4])
    print(f'AppleFirmwareUpdate site file offset {afu:#x} (Kernel64Patcher3 -f reported 0x121d9b4 on the 20B82 A9 input)')
    print(f'{len(site)} constants derived; resolver {notes["resolver"]}; written {out}')


if __name__ == '__main__':
    main()
