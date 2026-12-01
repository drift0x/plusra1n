"""Research survey: can this target's iPad kernel take the Plusra1n driver transplants?

Read-only and phone-free. For the selected target it decodes the extracted
kernels, reports their container format and XNU version, and checks every
transplant in the 16.1 recipe:

* the *slot* kext in the iPad kernel that a donor driver replaces,
* the *donor* kext in the iPhone 7 / iPhone 8 kernel,
* whether the iPad kernel already ships the donor driver natively.

It answers "which stages still apply, which need a new slot, and which
donors still exist" before anyone spends time re-deriving ABI profiles.
"""

from __future__ import annotations

import json
import re
import struct
import tempfile
from pathlib import Path

from .console import say
from .core import Project, PortError, load_json, save_json, utc_now
from .firmware import resource
from .kc import plist

# Mirrors kernel_chain.py: (stage, donor role, donor kext, slot kext in the iPad kernel or None for append).
TRANSPLANTS = [
    ('CH1', 'iphone8_donor', 'com.apple.driver.AppleChestnutDisplayPMU', None),
    ('DS2', 'iphone7_bootstrap', 'com.apple.driver.AppleD2333PMU', 'com.apple.driver.AppleD2365PMU'),
    ('AU3', 'iphone8_donor', 'com.apple.driver.AppleCS35L26Amp', 'com.apple.driver.AppleOrion'),
    ('AU4', 'iphone7_bootstrap', 'com.apple.driver.AppleVirtualMCA', 'com.apple.driver.AppleDPDisplay'),
    ('AU6', 'iphone8_donor', 'com.apple.driver.AppleAD81006', 'com.apple.driver.AppleCS42L83Audio'),
    ('MG1', 'iphone7_bootstrap', 'com.apple.driver.AppleMaggieARCAudio', 'com.apple.plugin.IOgPTPPlugin'),
    ('BT1', 'iphone7_bootstrap', 'com.apple.driver.AppleSN2400Charger', 'com.apple.driver.AppleUSBCardReader'),
    ('MC1', 'iphone7_bootstrap', 'com.apple.driver.AppleCS42L71Audio', 'com.apple.driver.AppleANXDPTX'),
    ('HU9', 'iphone7_bootstrap', 'com.apple.driver.AppleHIDTransportUART', 'com.apple.iokit.IODisplayPortFamily'),
    ('HC1', 'iphone7_bootstrap', 'com.apple.driver.AppleHomerDriver', 'com.apple.driver.AppleALSColorSensor'),
]

MH_MAGIC_64 = 0xfeedfacf
MH_FILESET = 0xc
LC_SEGMENT_64 = 0x19
LC_FILESET_ENTRY = 0x80000035


def macho_base(data: bytes) -> int:
    if data[:4] == bytes.fromhex('cafebabe'):
        return struct.unpack_from('>I', data, 16)[0]
    return 0


def inspect(data: bytes) -> dict:
    """Describe a raw kernelcache without assuming the legacy prelinked layout."""
    base = macho_base(data)
    magic, _, _, filetype, ncmds = struct.unpack_from('<IiiII', data, base)
    if magic != MH_MAGIC_64:
        raise PortError('Not a 64-bit Mach-O kernelcache.')
    version = re.search(rb'Darwin Kernel Version [^\0]{0,160}', data)
    info = {'filetype': filetype, 'format': 'fileset' if filetype == MH_FILESET else 'legacy-prelinked',
            'xnu': version.group().decode(errors='replace') if version else None, 'kexts': {}}
    off = base + 32
    prelink = None
    for _ in range(ncmds):
        cmd, size = struct.unpack_from('<II', data, off)
        if cmd == LC_SEGMENT_64 and data[off + 8:off + 24].split(b'\0')[0] == b'__PRELINK_INFO':
            fileoff, filesize = struct.unpack_from('<QQ', data, off + 40)
            prelink = data[base + fileoff:base + fileoff + filesize].rstrip(b'\0')
        elif cmd == LC_FILESET_ENTRY:
            name_off = struct.unpack_from('<I', data, off + 24)[0]
            name = data[off + name_off:off + size].split(b'\0')[0].decode()
            info['kexts'][name] = {}
        off += size
    if prelink:
        for entry in plist(prelink).get('_PrelinkInfoDictionary', []):
            name = entry.get('CFBundleIdentifier')
            if name:
                info['kexts'][name] = {'version': entry.get('CFBundleVersion'),
                                       'linked': bool(entry.get('_PrelinkExecutableLoadAddr'))}
    info['kext_count'] = len(info['kexts'])
    return info


def decode(project: Project, role: str, folder: Path) -> bytes:
    raw = folder / f'{role}.raw'
    project.run([project.tool('img4'), '-i', resource(project, role, 'KernelCache'), '-o', raw])
    return raw.read_bytes()


def classify(stage, donor_role, donor, slot, kernels):
    target, source = kernels.get('ipad_target'), kernels.get(donor_role)
    row = {'stage': stage, 'donor_role': donor_role, 'donor': donor, 'slot': slot}
    row['donor_present'] = None if source is None else donor in source['kexts']
    row['donor_version'] = (source or {}).get('kexts', {}).get(donor, {}).get('version')
    row['native_in_target'] = donor in target['kexts']
    row['slot_present'] = None if slot is None else slot in target['kexts']
    if row['native_in_target']:
        row['verdict'] = 'NATIVE: target already ships this driver; transplant may be unnecessary'
    elif row['donor_present'] is False:
        row['verdict'] = 'BLOCKED: donor driver missing'
    elif slot is not None and not row['slot_present']:
        row['verdict'] = 'NEW SLOT NEEDED: replaced kext no longer exists in target'
    else:
        row['verdict'] = 'PORTABLE: re-derive ABI profile against the new target'
    return row


def driver_diff(phone: dict, ipad: dict) -> dict:
    """Kexts only the phone has are transplant candidates; iPad-only kexts are possible slots."""
    phone_names, ipad_names = set(phone['kexts']), set(ipad['kexts'])
    def kind(name):
        return 'driver' if '.driver.' in name else 'family' if '.iokit.' in name else 'other'
    return {
        'phone_only': [{'kext': n, 'kind': kind(n), 'version': phone['kexts'][n].get('version')} for n in sorted(phone_names - ipad_names)],
        'ipad_only': [{'kext': n, 'kind': kind(n), 'version': ipad['kexts'][n].get('version')} for n in sorted(ipad_names - phone_names)],
        'shared': len(phone_names & ipad_names),
    }


def run_survey(project: Project, output: Path | None = None) -> dict:
    project.initialize()
    kernels = {}
    with tempfile.TemporaryDirectory(dir=project.work) as folder:
        for role in ('ipad_target', 'iphone7_bootstrap', 'iphone8_donor'):
            try:
                kernels[role] = inspect(decode(project, role, Path(folder)))
            except PortError as exc:
                say(f'{role}: not surveyed ({exc})', 'warning')
    if 'ipad_target' not in kernels:
        raise PortError("The iPad target kernel is not extracted. Run './run.sh --target %s prepare' first." % project.target)
    for role, info in kernels.items():
        say(f"{role}: {info['format']}, {info['kext_count']} kexts, {info['xnu'] or 'unknown XNU'}", 'info')
    if kernels['ipad_target']['format'] != 'legacy-prelinked':
        say('Target kernel is a FILESET kernelcache. kc.KC and the transplant engine only read legacy prelinked '
            'kernels; a fileset reader must be written before any stage can run.', 'error')
    # The known transplant recipe is the iPhone 7 one; other phones start from the driver diff.
    if project.profile['device']['product'] == 'iPhone9,1':
        recipe = TRANSPLANTS
    else:
        # A drafted recipe for this phone lists donor/slot on each stage; check it against the real kernels.
        stages = load_json(project.profile_path('kernel-stages.json')).get('stages', [])
        recipe = [(s['id'], s['donor_role'], s['donor'], s.get('slot')) for s in stages if s.get('donor')]
    rows = [classify(*entry, kernels) for entry in recipe]
    diff = driver_diff(kernels['iphone7_bootstrap'], kernels['ipad_target']) if 'iphone7_bootstrap' in kernels else None
    if diff:
        say(f"Driver diff vs {project.device_label}: {len(diff['phone_only'])} phone-only kexts (transplant candidates), "
            f"{len(diff['ipad_only'])} iPad-only kexts (possible slots), {diff['shared']} shared.", 'info')
        for row in diff['phone_only']:
            say(f"  PHONE-ONLY {row['kind']:<6} {row['kext']}", 'warning' if row['kind'] == 'driver' else 'info')
    for row in rows:
        tone = 'success' if row['verdict'].startswith(('PORTABLE', 'NATIVE')) else 'warning'
        say(f"{row['stage']:>4}  {row['donor'].split('.')[-1]:<26} -> slot {str(row['slot']).split('.')[-1]:<22} {row['verdict']}", tone)
    report = {'schema': 1, 'at': utc_now(), 'target': project.target,
              'kernels': {role: {k: v for k, v in info.items() if k != 'kexts'} for role, info in kernels.items()},
              'device': project.profile['device'],
              'transplants': rows,
              'driver_diff': diff,
              }
    save_json(project.work / 'survey.json', report)
    if output:
        output.write_text(json.dumps(report, indent=2) + '\n')
    say(f"Survey saved: {project.work / 'survey.json'}", 'success')
    return report
