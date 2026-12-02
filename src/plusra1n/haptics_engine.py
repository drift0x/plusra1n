"""Experiment (opt-in, reversible): give the 6s Plus the iOS 16 actuator data so the Taptic Engine can vibrate.

Why (docs/research/HAPTICS.md): VirtualAudio is the same binary on iPhone and iPad; what an actuator iPhone has and the
port lacks is data. Two files are added, taken from the iPhone 8 (D20) 16.7.16 system image and renamed for N66:
- `Library/Audio/Tunings/N66/VAD/n66_actuator_general.austrip`: the actuator DSP strip (AUHapticsProtection, the motor's
  over-drive protection, then AUVolume). The AUVolume level is lowered (STRENGTH) for the first tests.
- `Library/Audio/Tunings/N66/Haptics/hapticengineconfig.plist`: the haptic engine's waveforms (150 Hz root, inside the
  6s Plus actuator's 100-200 Hz window).
The iPhone 8's ButtonHaptics is not added: the 6s Plus has a mechanical Home button.

Risk (owner-approved 2026-12-02 at reduced strength): the protection model is tuned for the iPhone 8 motor. Its coil
resistance (~8 ohm) is lower than the 6s Plus coil (10-16.6 ohm per its iOS 15 VibeEngine config), so the same drive
gives the 6s Plus less current: a mismatch errs toward weaker, not stronger. Nothing is overwritten; `remove` deletes
exactly the two files (only if they are still ours).
"""
import hashlib
import plistlib
import shlex
import struct
from pathlib import Path

from .confirm import confirm_action
from .console import say
from .core import Project, require, save_json

STRENGTH = 0.5          # fraction of the iPhone 8 AUVolume level for the first tests

FILES = [
    {'source': 'Library/Audio/Tunings/D20/VAD/d20_actuator_general.austrip',
     'source_sha256': 'bfb55ca9d722aab911eb0b7ef21b14d9713c465a6790346aae49fa63a47b3bce',
     'target': 'Library/Audio/Tunings/N66/VAD/n66_actuator_general.austrip', 'kind': 'austrip'},
    {'source': 'Library/Audio/Tunings/D20/Haptics/hapticengineconfig.plist',
     'source_sha256': '521fc5835589a7d980e713311695030bbc068098403527f2303407598e75597a',
     'target': 'Library/Audio/Tunings/N66/Haptics/hapticengineconfig.plist', 'kind': 'copy'},
]
STAGE = 'system-haptics-engine'


def scale_volume(austrip: bytes, strength: float = STRENGTH) -> bytes:
    """Rename the strip for N66 and scale AUVolume's two level parameters ('volt', 'volv'); nothing else changes."""
    require(0 < strength <= 1, 'Strength must be in (0, 1].')
    strip = plistlib.loads(austrip)
    require(strip.get('name') == 'd20_actuator_general', 'Unexpected actuator strip.')
    effects = strip['strips'][0]['effects']
    names = [effect.get('displayname') for effect in effects]
    require(names == ['Apple: AUHapticsProtection', 'Apple: AUVolume'], f'Unexpected actuator strip effects: {names}')
    data = bytearray(effects[1]['aupreset']['data'])
    found = 0
    for tag in (b'volt', b'volv'):
        at = data.find(tag)
        require(at >= 0 and at + 8 <= len(data), f'AUVolume parameter {tag.decode()} not found.')
        value = struct.unpack('>f', data[at + 4:at + 8])[0]
        require(0 < value <= 16, f'Unexpected AUVolume {tag.decode()} level {value}.')
        struct.pack_into('>f', data, at + 4, value * strength)
        found += 1
    require(found == 2, 'AUVolume levels not found.')
    effects[1]['aupreset']['data'] = bytes(data)
    strip['name'] = strip['displayname'] = 'n66_actuator_general'
    return plistlib.dumps(strip, fmt=plistlib.FMT_BINARY)


def folder(project: Project) -> Path:
    return project.work / 'haptics-engine'


def build(project: Project) -> list[dict]:
    """Read the two iPhone 8 files (pinned) from its extracted system image and write the N66 versions."""
    from .firmware import resource
    from .sshrd import attached
    out = folder(project)
    out.mkdir(parents=True, exist_ok=True)
    mount = project.work / 'rootfs-source' / 'mount-iphone8_donor-root'
    built = []
    with attached(project, resource(project, 'iphone8_donor', 'OS'), mount, readonly=True) as root:
        for item in FILES:
            data = (Path(root) / item['source']).read_bytes()
            require(hashlib.sha256(data).hexdigest() == item['source_sha256'], f'{item["source"]} is not the pinned file.')
            result = scale_volume(data) if item['kind'] == 'austrip' else data
            path = out / Path(item['target']).name
            path.write_bytes(result)
            built.append({**item, 'local': str(path), 'sha256': hashlib.sha256(result).hexdigest()})
    save_json(out / 'build.json', {'strength': STRENGTH, 'files': built})
    return built


def install(project: Project, ssh, *, remove=False):
    """From the target SSHRD: add the two files (refusing to overwrite anything), or remove exactly those two."""
    from .install import TARGET, verify_target
    from .system_patches import remote_sha256
    version = project.profile['target']['version']
    verify_target(project, ssh)
    if remove:
        record = project.read_state()['stages'].get(STAGE, {})
        ours = {f['target']: f['sha256'] for f in record.get('files', [])}
        require(ours, 'The haptics engine experiment is not installed; nothing to remove.')
        confirm_action(f'Remove the two haptics engine files from the installed {version} system.', 'REMOVE HAPTICS ENGINE')
        for target, sha in ours.items():
            live = f'{TARGET}/{target}'
            current = remote_sha256(ssh, live)
            if current is None:
                continue
            require(current == sha, f'{target} on the phone is not the file this experiment added; leaving it alone.')
            ssh.script(f'rm {shlex.quote(live)}\nsync\n')
        project.record(STAGE, {'state': 'removed'})
        say('Haptics engine experiment removed; the phone is back to no actuator data.', 'success')
        return
    built = build(project)
    for item in built:
        current = remote_sha256(ssh, f'{TARGET}/{item["target"]}')
        require(current in (None, item['sha256']),
                f'{item["target"]} already exists on the phone with other contents; stopping.')
    say(f'ADD: {len(built)} actuator files for the Taptic Engine (from the iPhone 8, {int(STRENGTH * 100)}% strength).',
        'warning')
    confirm_action(f'Add the iPhone 8 actuator data to the installed {version} system so the Taptic Engine can vibrate, '
                   f'at {int(STRENGTH * 100)}% strength. Experimental: if vibration sounds harsh or rattles, remove it.',
                   'ADD HAPTICS ENGINE')
    for item in built:
        live = f'{TARGET}/{item["target"]}'
        parent = str(Path(live).parent)
        ssh.script(f'mkdir -p {shlex.quote(parent)}\nchown 0:0 {shlex.quote(parent)}\nchmod 755 {shlex.quote(parent)}\n')
        staging = live + '.plusra1n-new'
        ssh.upload(Path(item['local']), staging)
        ssh.script(f'chmod 644 {shlex.quote(staging)}\nchown 0:0 {shlex.quote(staging)}\n'
                   f'mv {shlex.quote(staging)} {shlex.quote(live)}\nsync\n')
        require(remote_sha256(ssh, live) == item['sha256'], f'{item["target"]} did not land intact.')
    project.record(STAGE, {'state': 'installed', 'strength': STRENGTH,
                           'files': [{'target': i['target'], 'sha256': i['sha256']} for i in built]})
    say('Haptics engine files added. Boot iOS, then flip the ring/silent switch to test.', 'success')
