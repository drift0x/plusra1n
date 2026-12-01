"""Research: the N66 AVCaptureSession.plist change for iOS 16, as a rootfs recipe delta.

The iPhone 7 recipe adds stillImageNoiseReductionAndFusionScheme = 2 to both D10
cameras: the value the A10/A11 16.1 devices use (J71b, D20). The 15.8.8 plist
predates the key. On A9, the 16.1 iPad 5 (J71s) uses 1 on the back camera
(position 1) and leaves the front camera without the key, so N66/N66m get exactly
that. Writes a minimal byte delta in the format rootfs_source.apply_delta reads
and switches the board's SC2_CAMERA row from copy to delta.

usage: python3 tools/n66_camera_delta.py PHONE_MOUNT
"""
import base64
import bz2
import hashlib
import json
import plistlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KEY = 'stillImageNoiseReductionAndFusionScheme'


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


def main():
    mount = Path(sys.argv[1])
    for target, board in [('n66ap-20B82', 'N66'), ('n66map-20B82', 'N66m')]:
        relative = f'System/Library/PrivateFrameworks/CMCapture.framework/{board}/AVCaptureSession.plist'
        source = (mount / relative).read_bytes()
        data = plistlib.loads(source)
        devices = data['AVCaptureDevices']
        back = [d for d in devices if d.get('position') == 1]
        assert len(back) == 1 and all(KEY not in d for d in devices), 'unexpected camera layout'
        back[0][KEY] = 1
        target_bytes = plistlib.dumps(data, fmt=plistlib.FMT_BINARY, sort_keys=False)
        assert plistlib.loads(target_bytes) == data
        delta = {'schema': 1, 'source_sha256': hashlib.sha256(source).hexdigest(), 'source_size': len(source),
                 'target_sha256': hashlib.sha256(target_bytes).hexdigest(), 'target_size': len(target_bytes),
                 'writes': writes(source, target_bytes)}
        blob = bz2.compress(json.dumps(delta, separators=(',', ':')).encode())
        name = f'resources/rootfs/deltas/{hashlib.sha256(blob).hexdigest()[:24]}.json.bz2'
        (ROOT / name).write_bytes(blob)
        folder = ROOT / 'profiles/targets' / target
        recipe = json.loads((folder / 'rootfs-recipes.json').read_text())
        reference = json.loads((folder / 'rootfs-reference.json').read_text())
        row = next(r for r in recipe['files'] if r['path'] == relative)
        assert row['source_sha256'] == delta['source_sha256']
        row.update(method='delta', delta=name, delta_sha256=hashlib.sha256(blob).hexdigest(),
                   sha256=delta['target_sha256'], size=delta['target_size'])
        ref = next(r for r in reference['files'] if r['path'] == relative)
        ref.update(sha256=delta['target_sha256'], size=delta['target_size'])
        (folder / 'rootfs-recipes.json').write_text(json.dumps(recipe, indent=1) + '\n')
        (folder / 'rootfs-reference.json').write_text(json.dumps(reference, indent=1) + '\n')
        print(f'{target}: {board} back camera {KEY}=1, {len(delta["writes"])} writes, {name}')


if __name__ == '__main__':
    main()
