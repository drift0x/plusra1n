"""Route 1 step 3 (78-baseband-plan.md section 53, EXPERIMENTAL): the persistent iOS 17 Data volume.

Real activation needs a real, persistent system keybag, which needs /private/var on a persistent content-protected
volume instead of the RAM tmpfs. This module makes that volume from the iOS 16 SSH ramdisk (the same writer and checks
as install17), beside the existing volumes in the one shared APFS container: no repartition, nothing existing deleted.

  install17 data-probe   read-only: records the phone's own newfs_apfs and mount_apfs usage text, so the
                         content-protection option is chosen from the phone's tools, never guessed.
  install17 data         typed token CREATE DATA17: newfs_apfs -A one Data-role volume 'Data17' (slot 9), a marker file
                         on it, record install17-data. Refuses until DATA_NEWFS_OPTIONS is set from the probe.
  install17 data-remove  typed token DELETE disk1s9: deletes exactly the recorded Data17 volume (the undo).

Only a realkeybag storage boot uses the volume (boot17 passes plusra1n-datavol=<slot>; plusra1n-earlyboot mounts it after
checking the marker). This step itself writes no Effaceable, NVRAM, GPT, xART, Preboot or iOS 16 volume; the realkeybag
boot's first keybag create later replaces the Effaceable key iOS 16 uses (Route 1 accepts losing iOS 16's Data)."""

import hashlib
import json
import shlex
import uuid

from .confirm import confirm_action
from .console import say
from .core import Project, require, save_json
from .install import container_free_bytes, container_mounts, delete_tool, inspect, sep_booted, stock_slots, unmount_container

DATA_NAME = 'Data17'
DATA_ROLE = 64                    # APFS Data role (newfs_apfs role letter 'd'); iOS 16's own Data volume, disk1s2, has it
DATA_SLOT = 9                     # the next slot after the stock volumes (2-7), the placeholder (1) and disk1s8
DATA_MIN_FREE = 3 * 1024**3       # free container space required before creating it
WORK_MOUNT = '/mnt17data'         # where the new volume is mounted on the ramdisk to write its marker
MARKER_NAME = '.plusra1n-data17'  # at the volume root, so /private/var/.plusra1n-data17 on the boot (plusra1n-earlyboot)
MARKER_PREFIX = 'plusra1n-data17 '
# newfs_apfs option(s) that give the volume content protection (MNT_CPROTECT when mounted), as the phone's own newfs_apfs
# names them. None until chosen from the recorded data-probe: `install17 data` refuses while this is None.
DATA_NEWFS_OPTIONS = None
PROBE_RECORD = 'install17-data-probe'
DATA_RECORD = 'install17-data'


def device(slot: int) -> str:
    return f'/dev/disk1s{slot}'


def usage_text(ssh, tool: str) -> str:
    """A tool's usage text: run with no arguments it prints usage and exits non-zero, touching nothing."""
    require(tool in ('/sbin/newfs_apfs', '/sbin/mount_apfs'), f'Not a probed tool: {tool}')
    return ssh.script(f'[ -x {tool} ] || {{ echo MISSING; exit 0; }}\n{tool} 2>&1 || true\n')


def probe_data17(project: Project, ssh, verify) -> dict:
    """Read-only: record the phone's newfs_apfs / mount_apfs usage (the content-protection option is chosen from it)."""
    stage = verify()
    texts = {tool: usage_text(ssh, tool) for tool in ('/sbin/newfs_apfs', '/sbin/mount_apfs')}
    require(all('MISSING' != text.strip() for text in texts.values()), 'newfs_apfs or mount_apfs is missing on this ramdisk.')
    hints = sorted({line.strip() for text in texts.values() for line in text.splitlines()
                    if any(word in line.lower() for word in ('protect', 'class', 'encrypt', 'role'))})
    record = {'installation_id': stage['installation_id'], 'usage': texts, 'hints': hints,
              'sha256': hashlib.sha256(json.dumps(texts, sort_keys=True).encode()).hexdigest()}
    project.record(PROBE_RECORD, record)
    for line in hints:
        say(f'  {line}', 'info')
    say('newfs_apfs and mount_apfs usage recorded (read-only; nothing on the phone changed). Choose DATA_NEWFS_OPTIONS in '
        'data17.py from it before install17 data.', 'success')
    return record


def require_options_in_probe(probe: dict, options: str) -> None:
    """Every flag in DATA_NEWFS_OPTIONS must appear in the phone's own newfs_apfs usage text."""
    usage = probe['usage']['/sbin/newfs_apfs']
    for flag in options.split():
        if flag.startswith('-'):
            require(flag in usage, f'newfs_apfs on this phone does not list {flag}; refusing.')


def create_command(options: str) -> str:
    return f'/sbin/newfs_apfs -A {options} -o role=d -v {DATA_NAME} /dev/disk0s1'


def install_data17(project: Project, ssh, verify) -> dict:
    """Create the persistent iOS 17 Data volume (typed token CREATE DATA17)."""
    stage = verify()
    state = project.read_state()['stages']
    probe = state.get(PROBE_RECORD)
    require(probe is not None and probe.get('installation_id') == stage['installation_id'],
            "Run 'install17 data-probe' first (read-only) on this disk1s8 install.")
    require(DATA_NEWFS_OPTIONS is not None, 'DATA_NEWFS_OPTIONS is not chosen yet: pick the content-protection option '
            'from the recorded data-probe (78 section 53). Nothing was changed.')
    require_options_in_probe(probe, DATA_NEWFS_OPTIONS)
    previous = state.get(DATA_RECORD)
    require(previous is None, f"A Data volume is already recorded ({device(previous['slot']) if previous else ''}); "
            "run 'install17 data-remove' first. Nothing was changed.")
    require(not sep_booted(ssh), 'The Secure Enclave was started in this ramdisk session; boot the ramdisk again first. '
            'Nothing was changed.')
    info = inspect(ssh)
    require(1 in info['volumes'] and set(info['volumes']) == stock_slots(info) | {8} == set(range(1, DATA_SLOT)),
            'Expected exactly the stock volumes, the disk1s1 placeholder and disk1s8, so the new volume lands in slot 9.')
    require(all(v['name'] != DATA_NAME for v in info['volumes'].values()), f'A volume named {DATA_NAME} already exists.')
    free = container_free_bytes(ssh)
    require(free >= DATA_MIN_FREE, f'Only {free / 1024**3:.1f} GB free; the Data volume needs {DATA_MIN_FREE / 1024**3:.0f} GB.')
    say(f'CREATE: {DATA_NAME} (APFS Data role) in the shared container, expected at {device(DATA_SLOT)}; '
        f'{free / 1024**3:.1f} GB free.', 'warning')
    confirm_action(f'Create one new APFS volume, {DATA_NAME}, in the phone\'s shared container for the experimental '
                   'realkeybag boot (Route 1). No existing volume is deleted or rewritten; Effaceable, NVRAM, the partition '
                   'table, xART and Preboot are not written by this step. A later realkeybag boot replaces the Effaceable '
                   'key iOS 16 uses, which makes iOS 16\'s Data unreadable. Undo for this step: install17 data-remove.',
                   'CREATE DATA17')
    require(inspect(ssh) == info, 'The storage layout changed during confirmation. Run the command again.')
    unmount_container(ssh)
    ssh.run(create_command(DATA_NEWFS_OPTIONS), timeout=180)
    created = inspect(ssh)
    require(created['uuid'] == info['uuid'] and set(created['volumes']) == set(info['volumes']) | {DATA_SLOT},
            f'Volume creation did not produce exactly {device(DATA_SLOT)}; stopping (nothing else is written).')
    volume = created['volumes'][DATA_SLOT]
    require(volume['name'] == DATA_NAME and volume['role'] == DATA_ROLE,
            f"{device(DATA_SLOT)} has name {volume['name']!r} role {volume['role']!r}, not {DATA_NAME} / {DATA_ROLE}.")
    installation_id = uuid.uuid4().hex
    marker = f'{MARKER_PREFIX}{installation_id}\n'
    ssh.script(f'[ ! -L {WORK_MOUNT} ]\nmkdir -p {WORK_MOUNT}\n/sbin/mount_apfs {device(DATA_SLOT)} {WORK_MOUNT}\n'
               f'[ ! -e {WORK_MOUNT}/{MARKER_NAME} ]\nprintf %s {shlex.quote(marker)} > {WORK_MOUNT}/{MARKER_NAME}\n'
               f'chmod 600 {WORK_MOUNT}/{MARKER_NAME}\nsync\n/sbin/umount {WORK_MOUNT}\n')
    require(not any(path == WORK_MOUNT for _, path in container_mounts(ssh.run('/sbin/mount'))),
            f'{WORK_MOUNT} is still mounted.')
    record = {'installation_id': stage['installation_id'], 'data_id': installation_id, 'container_uuid': created['uuid'],
              'slot': DATA_SLOT, 'volume_uuid': volume['uuid'], 'name': DATA_NAME, 'role': DATA_ROLE,
              'newfs_options': DATA_NEWFS_OPTIONS, 'marker': marker.strip()}
    project.record(DATA_RECORD, record)
    say(f'{DATA_NAME} created at {device(DATA_SLOT)} with its marker. Only a realkeybag storage boot uses it.', 'success')
    return record


def remove_data17(project: Project, ssh, verify) -> None:
    """Delete exactly the recorded Data17 volume (typed token DELETE disk1s<slot>)."""
    verify()
    record = project.read_state()['stages'].get(DATA_RECORD)
    require(record is not None, 'No Data volume is recorded. Nothing was changed.')
    info = inspect(ssh)
    volume = info['volumes'].get(record['slot'])
    require(info['uuid'] == record['container_uuid'] and volume is not None and volume['uuid'] == record['volume_uuid']
            and volume['name'] == DATA_NAME, f"{device(record['slot'])} is not the recorded {DATA_NAME}; refusing.")
    tool = delete_tool(ssh)
    say(f"DELETE: {device(record['slot'])}  name={volume['name']}  UUID={volume['uuid']}", 'warning')
    confirm_action(f'Delete the iOS 17 Data volume {DATA_NAME} (everything the realkeybag boot stored in /private/var). '
                   'No other volume is touched.', f"DELETE disk1s{record['slot']}")
    require(inspect(ssh) == info, 'The storage layout changed during confirmation. Run the command again.')
    unmount_container(ssh)
    ssh.run(tool + ' ' + shlex.quote(device(record['slot'])), timeout=180)
    require(record['slot'] not in inspect(ssh)['volumes'], 'Volume deletion was not reflected in the registry.')
    state = project.read_state()
    state['stages'].pop(DATA_RECORD, None)
    save_json(project.work / 'state.json', state)
    say(f"{DATA_NAME} deleted from {device(record['slot'])}.", 'success')
