"""Research: derive an N66 rootfs recipe + reference from the iPhone 7 (D10) ones.

The iPad 5 and iPad 6 share the same 16.1 system image and Cryptexes, so every
iPad-side delta in the D10 recipe applies to the same source bytes. Only the
phone's own stock files and two Wi-Fi pieces are device-specific. This:

* drops the 248 stock-d10 rows (D10 audio, touch, camera, kristoff Wi-Fi)
* adds this board's rows from its stock-resources.json, at the same places the
  D10 ones went (Wi-Fi firmware goes into the BCMWLAN dext)
* takes jetsam from the iPhone 8 16.1 system (same RAM, iOS 16 daemons) as N66
* replaces kristoff-PlatformConfig.plist with pinotnoir (copy of figaroa)
* drops the kristoff dext binary + CodeResources deltas (they whitelist and seal
  the iPhone 7's firmware). Held: see PORTING_NOTES.md, Wi-Fi
* copies the board's AVCaptureSession.plist; run tools/n66_camera_delta.py afterwards
  to apply the A9 iOS 16 camera key (it turns that row into a delta)

Origin 'stock-d10' is kept as the engine's name for "this phone's captured stock
files" (like the inherited iphone7_* role names).

usage: python3 tools/derive_n66_rootfs.py TARGET IPHONE8_MOUNT IPAD_MOUNT
"""
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEXT = 'System/Library/DriverExtensions/com.apple.DriverKit-AppleBCMWLAN.dext'
BOARD = {'n66ap-20B82': ('N66', 'N66AP'), 'n66map-20B82': ('N66m', 'N66mAP')}


def component(path):
    if path.startswith('usr/share/firmware/wifi/'):
        return 'WL1_FIRMWARE'
    if path.startswith('usr/share/firmware/multitouch/'):
        return 'TF1_TOUCH'
    if path.startswith('Library/Audio/Tunings/'):
        return 'AU1_AUDIO'
    if path.endswith('/CameraSetup.plist'):
        return 'SC1_CAMERA'
    if path.endswith('/AVCaptureSession.plist'):
        return 'SC2_CAMERA'
    if path.startswith('System/Library/ThermalMonitor/'):
        return 'TM1_THERMAL'
    raise SystemExit(f'No component for stock file {path}')


def stat(root, relative):
    path = Path(root) / relative
    data = path.read_bytes()
    return hashlib.sha256(data).hexdigest(), len(data), os.stat(path).st_mode & 0o777


def main():
    target, iphone8, ipad = sys.argv[1:4]
    camera, thermal = BOARD[target]
    recipe = json.loads((ROOT / 'profiles/rootfs-recipes.json').read_text())
    reference = json.loads((ROOT / 'profiles/rootfs-reference.json').read_text())
    stock = json.loads((ROOT / f'profiles/targets/{target}/stock-resources.json').read_text())
    ref = {r['path']: r for r in reference['files']}
    dropped = {'stock-d10': 0, 'wifi-driver': 0}
    rows, refs = [], []
    for row in recipe['files']:
        path = row['path']
        if row.get('origin') == 'stock-d10':
            dropped['stock-d10'] += 1
            continue
        if path in (f'{DEXT}/com.apple.DriverKit-AppleBCMWLAN', f'{DEXT}/_CodeSignature/CodeResources'):
            dropped['wifi-driver'] += 1
            continue
        if path.endswith('/kristoff-PlatformConfig.plist'):
            new = path.replace('kristoff-', 'pinotnoir-')
            row = {**row, 'path': new}
            rows.append(row)
            refs.append({**ref[path], 'path': new, 'source': new})
            continue
        rows.append(row)
        refs.append(ref[path])
    for item in stock['files']:
        relative = item['path']
        if relative.startswith('System/Library/LaunchDaemons/com.apple.jetsamproperties.'):
            continue  # stock 15.8.8 jetsam lacks iOS 16 daemons; the iPhone 8 16.1 one is used below
        path = relative
        if relative.startswith('usr/share/firmware/wifi/'):
            path = f'{DEXT}/Firmware/' + relative.removeprefix('usr/share/firmware/wifi/')
        mode = 0o644
        rows.append({'origin': 'stock-d10', 'relative': relative, 'source_sha256': item['sha256'],
                     'source_size': item['size'], 'path': path, 'method': 'copy',
                     'sha256': item['sha256'], 'size': item['size'], 'mode': mode})
        refs.append({'path': path, 'source': path, 'sha256': item['sha256'], 'size': item['size'],
                     'mode': mode, 'component': component(relative), 'ssh_only': False})
    jetsam = 'System/Library/LaunchDaemons/com.apple.jetsamproperties.D20.plist'
    sha, size, mode = stat(iphone8, jetsam)
    path = f'System/Library/LaunchDaemons/com.apple.jetsamproperties.{camera}.plist'
    rows.append({'origin': 'iphone8_donor-root', 'relative': jetsam, 'source_sha256': sha, 'source_size': size,
                 'path': path, 'method': 'copy', 'sha256': sha, 'size': size, 'mode': mode})
    refs.append({'path': path, 'source': path, 'sha256': sha, 'size': size, 'mode': mode,
                 'component': 'TM2_JETSAM', 'ssh_only': False})
    # The pinotnoir PlatformConfig source must still be the iPad's figaroa file.
    figaroa = f'{DEXT}/PlatformConfig/iOS/figaroa-PlatformConfig.plist'
    pin = next(r for r in rows if r['path'].endswith('/pinotnoir-PlatformConfig.plist'))
    assert (pin['relative'], pin['source_sha256']) == (figaroa, stat(ipad, figaroa)[0]), 'figaroa source changed'
    paths = [r['path'] for r in rows]
    assert len(paths) == len(set(paths)) == len(refs), 'duplicate paths'
    components = list(dict.fromkeys(reference['components'] + ['TM1_THERMAL', 'TM2_JETSAM']))
    components.remove('WL3_DRIVER')
    out = ROOT / f'profiles/targets/{target}'
    (out / 'rootfs-recipes.json').write_text(json.dumps({**{k: v for k, v in recipe.items() if k != 'files'},
                                                         'files': rows}, indent=1) + '\n')
    (out / 'rootfs-reference.json').write_text(json.dumps({**{k: v for k, v in reference.items() if k not in ('files', 'components')},
                                                           'components': components, 'files': refs}, indent=1) + '\n')
    print(f'{target}: {len(rows)} files (dropped {dropped}); thermal {thermal}, camera/jetsam {camera}')


if __name__ == '__main__':
    main()
