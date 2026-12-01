"""Research: build the N66 AppleBCMWLAN dext (binary + CodeResources) as rootfs deltas.

Method, confirmed on the iPhone 7: re-running it on the iPad dext plus the kristoff
files reproduces the iPhone 7 CodeResources byte for byte, and three of its four
allowlist writes are the SHA-1s of kristoff.txcb / .trx / .clmb.

For N66:
* Firmware/C-4350__s-C2 and C-4350__s-C5 (the phone's stock 15.8.8 files) plus
  pinotnoir-PlatformConfig.plist (copy of figaroa) are added to the bundle.
* C2 is fully allowlisted in the 16.1 dext already. For C5, its trx, txcb and clmb
  SHA-1s go into the three slots the iPhone 7 used. Their old values match no
  firmware the iPad ships (checked below).
* The bundle is ad-hoc re-signed, keeping identifier, entitlements and flags.

Writes byte deltas for the binary and CodeResources, adds them to both n66
recipes/references as component WL3_DRIVER, and checks that every firmware file's
raw SHA-1 is in an allowlist slot.

usage: python3 tools/n66_wifi_dext.py IPAD_MOUNT PHONE_MOUNT WORKDIR
"""
import base64
import bz2
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEXT = 'System/Library/DriverExtensions/com.apple.DriverKit-AppleBCMWLAN.dext'
BINARY = 'com.apple.DriverKit-AppleBCMWLAN'
SEAL = '_CodeSignature/CodeResources'
SLOTS = {'kristoff.txcb': 2105048, 'kristoff.trx': 2105880, 'kristoff.clmb': 2108376}  # iPhone 7 slot use
C5 = {'pinotnoir.txcb': 2105048, 'pinotnoir.trx': 2105880, 'pinotnoir.clmb': 2108376}


def writes(old, new):
    out, i = [], 0
    while i < len(new):
        if i < len(old) and old[i] == new[i]:
            i += 1
            continue
        j = i
        while j < len(new) and not (j < len(old) and old[j] == new[j]):
            j += 1
        out.append([i, base64.b64encode(new[i:j]).decode()])
        i = j
    return out


def allowed(blob, digest):
    at = blob.find(digest)
    while at >= 0:
        if blob[at + 20:at + 32] == bytes(12):
            return True
        at = blob.find(digest, at + 1)
    return False


def delta_file(source, target):
    delta = {'schema': 1, 'source_sha256': hashlib.sha256(source).hexdigest(), 'source_size': len(source),
             'target_sha256': hashlib.sha256(target).hexdigest(), 'target_size': len(target),
             'writes': writes(source, target)}
    blob = bz2.compress(json.dumps(delta, separators=(',', ':')).encode())
    name = f'resources/rootfs/deltas/{hashlib.sha256(blob).hexdigest()[:24]}.json.bz2'
    (ROOT / name).write_bytes(blob)
    return name, hashlib.sha256(blob).hexdigest(), delta


def main():
    ipad, phone, work = map(Path, sys.argv[1:4])
    original = ipad / DEXT
    bundle = work / 'com.apple.DriverKit-AppleBCMWLAN.dext'
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    shutil.copytree(original, bundle)
    for path in bundle.rglob('*'):
        path.chmod(0o755 if path.is_dir() else 0o644)
    shipped = {hashlib.sha1(p.read_bytes()).digest() for p in (original / 'Firmware').rglob('*') if p.is_file()}
    for revision in ('C-4350__s-C2', 'C-4350__s-C5'):
        shutil.copytree(phone / 'usr/share/firmware/wifi' / revision, bundle / 'Firmware' / revision)
    config = bundle / 'PlatformConfig/iOS'
    shutil.copyfile(config / 'figaroa-PlatformConfig.plist', config / 'pinotnoir-PlatformConfig.plist')
    binary = bytearray((bundle / BINARY).read_bytes())
    for name, offset in C5.items():
        old = bytes(binary[offset:offset + 20])
        assert binary[offset + 20:offset + 32] == bytes(12) and old not in shipped, f'slot {offset} is in use'
        binary[offset:offset + 20] = hashlib.sha1((bundle / 'Firmware/C-4350__s-C5' / name).read_bytes()).digest()
    (bundle / BINARY).write_bytes(binary)
    for path in (bundle / 'Firmware').rglob('*'):
        if path.is_file():
            assert allowed(binary, hashlib.sha1(path.read_bytes()).digest()), f'not allowlisted: {path}'
    subprocess.run(['/usr/bin/codesign', '--force', '--sign', '-', '--preserve-metadata=entitlements,identifier,flags',
                    str(bundle)], check=True, capture_output=True)
    subprocess.run(['/usr/bin/codesign', '--verify', '--strict', str(bundle)], check=True)
    rows = {}
    for relative in (BINARY, SEAL):
        name, blob_sha, delta = delta_file((original / relative).read_bytes(), (bundle / relative).read_bytes())
        rows[f'{DEXT}/{relative}'] = (relative, name, blob_sha, delta)
    for target in ('n66ap-20B82', 'n66map-20B82'):
        folder = ROOT / 'profiles/targets' / target
        recipe = json.loads((folder / 'rootfs-recipes.json').read_text())
        reference = json.loads((folder / 'rootfs-reference.json').read_text())
        recipe['files'] = [r for r in recipe['files'] if r['path'] not in rows]
        reference['files'] = [r for r in reference['files'] if r['path'] not in rows]
        for path, (relative, name, blob_sha, delta) in rows.items():
            mode = 0o755 if relative == BINARY else 0o644
            recipe['files'].append({'origin': 'ipad_target-root', 'relative': f'{DEXT}/{relative}',
                                    'source_sha256': delta['source_sha256'], 'source_size': delta['source_size'],
                                    'delta': name, 'delta_sha256': blob_sha, 'path': path, 'method': 'delta',
                                    'sha256': delta['target_sha256'], 'size': delta['target_size'], 'mode': mode})
            reference['files'].append({'path': path, 'source': path, 'sha256': delta['target_sha256'],
                                       'size': delta['target_size'], 'mode': mode, 'component': 'WL3_DRIVER',
                                       'ssh_only': False})
        if 'WL3_DRIVER' not in reference['components']:
            reference['components'].insert(reference['components'].index('WL2_PLATFORM_RESOURCES') + 1, 'WL3_DRIVER')
        (folder / 'rootfs-recipes.json').write_text(json.dumps(recipe, indent=1) + '\n')
        (folder / 'rootfs-reference.json').write_text(json.dumps(reference, indent=1) + '\n')
        print(f'{target}: {len(recipe["files"])} files')
    for path, (relative, name, _, delta) in rows.items():
        print(f'{relative}: {delta["source_size"]} -> {delta["target_size"]} bytes, {len(delta["writes"])} writes, {name}')


if __name__ == '__main__':
    main()
