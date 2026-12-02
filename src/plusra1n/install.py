"""Explicit SSHRD deployment to disk1s8; never invoke mount_filesystems."""

import json
import fcntl
import plistlib
import re
import shlex
import subprocess
import threading
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .confirm import confirm_action, require_confirmed
from .console import progress, say, sub_span
from .core import PortError, Project, require, save_json
from .img4 import PREBOOT_HASH_RE
from .device import SSH
from .install_media import media_folder
from .registry import read_registry

TARGET = '/mnt8'
CONTAINER = '/dev/disk0s1'
VOLUME = '/dev/disk1s8'
MARKER = TARGET + '/.plusra1n-install.json'
ENV = 'export PATH=/usr/local/bin:/usr/local/sbin:/usr/bin:/bin:/usr/sbin:/sbin\nset -eu\numask 022\n'


@contextmanager
def installation_lock(project):
    project.initialize()
    path = project.work / 'install.lock'
    require(not path.is_symlink(), 'Refusing a symbolic installation lock.')
    with path.open('a+') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise PortError('Another installation or install-media preparation is active.') from exc
        yield


def walk(nodes):
    if isinstance(nodes, dict):
        yield nodes
        yield from walk(nodes.get('IORegistryEntryChildren', []))
    elif isinstance(nodes, list):
        for node in nodes:
            yield from walk(node)


def inventory(data):
    nodes = read_registry(data)
    physical = [node for node in walk(nodes) if node.get('BSD Name') == 'disk0s1']
    require(len(physical) == 1, 'Cannot uniquely locate the disk0s1 physical store.')
    media = [node for node in walk(physical[0]) if node.get('BSD Name') == 'disk1']
    require(len(media) == 1, 'disk1 is not the verified synthesized container of disk0s1.')
    containers = [node for node in walk(media[0]) if node.get('IOClass') == 'AppleAPFSContainer']
    require(len(containers) == 1 and containers[0].get('UUID'), 'Cannot uniquely identify the APFS container.')
    volumes = {}
    for node in walk(containers[0]):
        name = node.get('BSD Name', '')
        if re.fullmatch(r'disk1s[1-9][0-9]*', name):
            index = int(name[6:])
            require(index not in volumes and node.get('UUID'), 'Duplicate or unidentified APFS volume.')
            volumes[index] = {'device': '/dev/' + name, 'uuid': node['UUID'],
                              'name': node.get('FullName', node.get('IORegistryEntryName', name)),
                              'role': node.get('RoleValue')}
    # A 16 GB phone has no room for 16.1 beside stock 15: `install reclaim-stock-system` deletes the stock System
    # volume (slot 1). APFS then leaves slot 1 empty and appends new volumes, so 16.1 still becomes disk1s8.
    # verify_ramdisk() accepts the missing slot only when that reclaim is recorded for this container.
    require(set(range(2, 8)).issubset(volumes), 'Expected the stock volumes disk1s2 through disk1s7.')
    require([volumes[n]['role'] for n in range(2, 8)] == [64, 256, 128, 320, 16, 192] and
            (1 not in volumes or volumes[1]['role'] == 1),
            'Stock APFS roles differ from the supported D10 layout. No volume will be changed.')
    return {'uuid': containers[0]['UUID'], 'volumes': volumes}


PLACEHOLDER = 'Plusra1nReclaimed'   # an empty volume an earlier reclaim attempt created (it landed in disk1s8)


def stock_slots(info):
    return set(range(1, 8)) if 1 in info['volumes'] else set(range(2, 8))


def require_known_layout(project, info):
    if 1 not in info['volumes']:
        stages = project.read_state().get('stages', {})
        record = stages.get('reclaim-stock-system')
        require(record is not None and record.get('container_uuid') == info['uuid'],
                'disk1s1 (stock System) is missing, but no reclaim is recorded for this container. Stopping.')


def mounts(text):
    result = []
    for line in text.splitlines():
        match = re.fullmatch(r'(\S+) on (.+?) \([^\n]*\)', line.strip())
        require(match is not None, f'Cannot parse mounted filesystem: {line!r}')
        result.append((match[1], match[2]))
    return result


def container_mounts(text):
    return [(device, path) for device, path in mounts(text)
            if re.fullmatch(r'/dev/disk1(?:s[0-9]+)*|/dev/disk0s1(?:s[0-9]+)*', device)]


def ramdisk_root(text):
    roots = [device for device, path in mounts(text) if path == '/']
    if len(roots) != 1:
        return False
    if re.fullmatch(r'/dev/md[0-9]+(?:s[0-9]+)*', roots[0]):
        return True
    # This generated SSHRD reports its HFS memory disk as root_device rather
    # than a BSD md node. The alias alone is insufficient: full iOS may also
    # use it, so require the HFS filesystem in this compatibility case.
    return roots[0] == 'root_device' and any(
        re.fullmatch(r'root_device on / \(hfs(?:, [^\n()]*)?\)', line.strip())
        for line in text.splitlines())


def deletion_plan(info):
    return [info['volumes'][index] for index in sorted(info['volumes'], reverse=True) if index >= 8]


class InstallSSH(SSH):
    def script(self, script, timeout=180, label=None, live=False):
        lines = [line.strip() for line in script.splitlines() if line.strip()]
        summary = label or ('ssh script: ' + '; '.join(lines[:2]) + (f' [{len(lines)} lines]' if len(lines) > 2 else ''))
        return self.execute([self.project.tool('sshpass'), '-e', 'ssh', *self.options(), '-p', str(self.port),
                                 'root@127.0.0.1', '/bin/sh -s'], input=ENV + script,
                                timeout=timeout, label=summary, live=live).stdout

    def upload(self, source, destination, timeout=3600):
        require(Path(source).is_file(), f'Missing upload source: {source}')
        require(destination.startswith('/mnt8/') and '\n' not in destination,
                'Unexpected installation upload path.')
        name = Path(source).name
        say(f'Uploading: {name}')
        total = Path(source).stat().st_size
        stop = threading.Event()
        watcher = threading.Thread(target=self._watch_upload, args=(name, destination, total, stop), daemon=True)
        watcher.start()
        try:
            self.transfer(Path(source).absolute(), 'root@127.0.0.1:' + shlex.quote(destination), timeout=timeout)
        finally:
            stop.set()
            watcher.join(timeout=15)
        progress(1.0, f'Uploaded {name}')

    def _watch_upload(self, name, destination, total, stop):
        """Report the upload's progress from the file's growing size on the phone (its own SSH connection; scp itself
        is untouched). Any failure here only means no percentage is shown."""
        command = [self.project.tool('sshpass'), '-e', 'ssh', *self.options(), '-p', str(self.port), 'root@127.0.0.1',
                   '/bin/ls -ln ' + shlex.quote(destination)]
        gb = total / 1024**3
        while not stop.wait(3):
            try:
                result = subprocess.run(command, capture_output=True, text=True, timeout=10, env=self.environment())
                sent = int(result.stdout.split()[4])
            except (OSError, ValueError, IndexError, subprocess.SubprocessError):
                continue
            if 0 < sent <= total and not stop.is_set():
                size = f'{sent / 1024**3:.1f} / {gb:.1f} GB' if gb >= 1 else f'{sent // 1024**2} / {total // 1024**2} MB'
                progress(sent / total, f'Uploading {name} ({size})')

    def target_version(self):
        with tempfile.TemporaryDirectory(prefix='install-version-', dir=self.project.work) as temp:
            path = Path(temp) / 'SystemVersion.plist'
            self.transfer('root@127.0.0.1:/mnt8/System/Library/CoreServices/SystemVersion.plist', path)
            return plistlib.loads(path.read_bytes())


def inspect(ssh):
    return inventory(ssh.run('/usr/sbin/ioreg -l -w 0', timeout=45))


def not_ramdisk(project) -> str:
    version = project.profile.get('target', {}).get('version', '16')
    return (f'The phone is running normal iOS, not the iOS {version} SSH ramdisk. This step only runs from the ramdisk: '
            f'put the phone in DFU, boot "iOS {version} SSH ramdisk" on the Boot screen, then try again. Nothing was changed.')


def verify_ramdisk(project, ssh, check_layout=True):
    require_confirmed(project)
    project.stage('boot-ios16-sshrd')
    identity = project.stage('device')['identity']
    try:
        output = ssh.run('/usr/bin/sw_vers')
    except PortError as error:
        # The full 16.1 system has no sw_vers: say so plainly instead of the raw "command returned 127".
        raise PortError(not_ramdisk(project)) from error
    version = {}
    for line in output.splitlines():
        key, separator, value = line.partition(':')
        if separator:
            version[key.strip()] = value.strip()
    require(version.get('ProductVersion') == project.profile['target']['version'] and
            version.get('BuildVersion') == project.profile['target']['build'],
            f"sw_vers must report iOS {project.profile['target']['version']} / {project.profile['target']['build']}. Boot the prepared SSHRD first.")
    say(f"SSHRD sw_vers verified: iOS {project.profile['target']['version']} / {project.profile['target']['build']}.", 'success')
    require(ramdisk_root(ssh.run('/sbin/mount')),
            'The root filesystem is not a ramdisk. Never run the installer in full iOS.')
    say('Reading live device identity from the registry.')
    chosen = read_registry(ssh.run('/usr/sbin/ioreg -l -w 0 -p IODeviceTree -r -n chosen'))
    values = set()
    for node in walk(chosen):
        for key in ('unique-chip-id', 'ecid', 'ECID'):
            value = node.get(key)
            if isinstance(value, bytes) and len(value) == 8:
                values.update(int.from_bytes(value, order) for order in ('little', 'big'))
            elif isinstance(value, int):
                values.add(value)
    require(int(identity['ECID'], 16) in values, 'The SSH-connected phone ECID does not match this project.')
    require(ssh.run('/usr/sbin/sysctl -n hw.machine').strip() == project.profile['device']['product'], 'Unsupported SSH-connected device model.')
    say('Checking the APFS container and volume layout.')
    info = inspect(ssh)
    if check_layout:
        require_known_layout(project, info)
    return info


def unmount_container(ssh, keep=()):
    """Unmount every container volume except the mount points in `keep` (e.g. xART while the SEP holds it)."""
    rows = [row for row in container_mounts(ssh.run('/sbin/mount')) if row[1] not in keep]
    require(all(path != '/' for _, path in rows), 'Refusing to unmount a live system root.')
    for _, path in sorted(rows, key=lambda row: len(Path(row[1]).parts), reverse=True):
        say(f'Unmounting container volume: {path}')
        ssh.run('/sbin/umount ' + shlex.quote(path))
    require(not [row for row in container_mounts(ssh.run('/sbin/mount')) if row[1] not in keep],
            'An APFS container volume is still mounted; stopping before invert.')


def mount_target(ssh):
    rows = mounts(ssh.run('/sbin/mount'))
    require(not any(path == TARGET and device != VOLUME for device, path in rows), '/mnt8 is occupied by another filesystem.')
    if (VOLUME, TARGET) not in rows:
        require(not any(device == VOLUME for device, _ in rows), 'disk1s8 is already mounted elsewhere.')
        ssh.script('[ ! -L /mnt8 ]\nmkdir -p /mnt8\n/sbin/mount_apfs /dev/disk1s8 /mnt8\n')
    require((VOLUME, TARGET) in mounts(ssh.run('/sbin/mount')), 'disk1s8 did not mount on /mnt8.')


# Free-space preflight (session 4): the iPhone 7 path never checked space. On a 16 GB 6s Plus the image upload,
# apfs_invert and Cryptex extraction could fill the container mid-install. Margin covers invert overhead,
# rootfs patches and APFS metadata; it is an estimate, deliberately generous.
INSTALL_SPACE_MARGIN = 2 * 1024**3
DF_CANDIDATES = ('/bin/df', '/usr/bin/df', '/sbin/df', '/usr/sbin/df')
SPACE_PROBE = '/mnt6'
PREBOOT = '/dev/disk1s6'


def install_space_needed(media) -> int:
    unpacked = sum(entry['size'] for key in ('system', 'app')
                   for entry in media['artifacts'].get(key, {}).get('entries', []) if entry['kind'] == 'file')
    return media['artifacts']['root']['size'] + unpacked + INSTALL_SPACE_MARGIN


def parse_df_available(text: str) -> int:
    """Available bytes from POSIX 'df -k <path>' output (last line, 4th column, 1K blocks)."""
    rows = [line.split() for line in text.strip().splitlines() if line.strip()]
    require(len(rows) >= 2 and len(rows[-1]) >= 4 and rows[-1][3].isdigit(), f'Cannot parse df output: {text!r}')
    return int(rows[-1][3]) * 1024


STATFS_HELPER = '/usr/local/bin/plusra1n-statfs'   # tools/statfs, built into the SSH ramdisk (16.1 SSHRD has no df)


def parse_statfs_available(text: str) -> int:
    """'<available-bytes> <block-size> <total-blocks> <mount>' from plusra1n-statfs."""
    fields = text.strip().split()
    require(len(fields) >= 3 and fields[0].isdigit(), f'Cannot parse plusra1n-statfs output: {text!r}')
    return int(fields[0])


def container_free_bytes(ssh) -> int:
    """Free space of the APFS container (all volumes share it), read-only."""
    command = ('for p in ' + ' '.join((STATFS_HELPER,) + DF_CANDIDATES) +
               '; do if [ -x "$p" ]; then printf "%s\\n" "$p"; break; fi; done\n')
    tool = ssh.script(command).strip()
    require(tool in (STATFS_HELPER,) + DF_CANDIDATES,
            'Neither plusra1n-statfs nor df is in this SSHRD, so free space cannot be verified. Refusing to install. '
            'Rebuild the 16.1 SSHRD (its ramdisk now bundles plusra1n-statfs).')
    measure = ((lambda path: parse_statfs_available(ssh.run(f'{tool} {shlex.quote(path)}'))) if tool == STATFS_HELPER
               else (lambda path: parse_df_available(ssh.run(f'{tool} -k {shlex.quote(path)}'))))
    mounted = container_mounts(ssh.run('/sbin/mount'))
    if mounted:
        return measure(mounted[0][1])
    require(not any(path == SPACE_PROBE for _, path in mounts(ssh.run('/sbin/mount'))), f'{SPACE_PROBE} is occupied.')
    ssh.script(f'[ ! -L {SPACE_PROBE} ]\nmkdir -p {SPACE_PROBE}\n/sbin/mount_apfs -o ro {PREBOOT} {SPACE_PROBE}\n')
    try:
        return measure(SPACE_PROBE)
    finally:
        ssh.run(f'/sbin/umount {SPACE_PROBE}')


def require_install_space(ssh, media):
    need, free = install_space_needed(media), container_free_bytes(ssh)
    gib = 1024**3
    say(f'APFS container free space: {free / gib:.2f} GiB; this install needs about {need / gib:.2f} GiB '
        f'(image + unpacked Cryptexes + {INSTALL_SPACE_MARGIN / gib:.0f} GiB margin).', 'info')
    require(free >= need, f'Not enough free space in the APFS container: {free / gib:.2f} GiB free, about {need / gib:.2f} GiB '
            'needed. Nothing was changed. Free space on the stock system first (this phone is 16 GB).')
    return free, need


def delete_tool(ssh):
    candidates = ['/sbin/apfs_deletefs', '/usr/sbin/apfs_deletefs', '/usr/bin/apfs_deletefs',
                  '/sbin/apfs_delfs', '/usr/sbin/apfs_delfs', '/usr/bin/apfs_delfs']
    command = 'for p in ' + ' '.join(candidates) + '; do if [ -x "$p" ]; then printf "%s\\n" "$p"; break; fi; done\n'
    path = ssh.script(command).strip()
    require(path in candidates, 'No supported apfs_delfs/apfs_deletefs utility is installed in SSHRD.')
    return path


SYSTEM_PLACEHOLDER = 'Plusra1nSystem'
SYSTEM_ROLE_LETTER = 's'    # newfs_apfs role letter for APFS role 0x1 (System)
# APFS may place a System-role volume in the free stock System slot (fs index 0 = disk1s1) or append it (disk1s9).
SYSTEM_PLACEHOLDER_SLOTS = (1, 9)


def is_system_placeholder(volume):
    return volume is not None and volume['name'] == SYSTEM_PLACEHOLDER and volume['role'] == 1


def reclaim_stock_system(project, ssh, media):
    """Delete the stock iOS 15 System volume (disk1s1) to make room for 16.1 on a 16 GB phone.

    Only when the install does not fit (checked here). Stock 15 must never boot again after 16.1 migrates the shared
    Data volume anyway; the way back is a restore. Data, Preboot and disk1s2-disk1s7 are kept. Also finishes an
    interrupted earlier attempt: if disk1s1 is already gone and the only extra volume is the empty placeholder that
    attempt created, the placeholder is removed.

    Idempotent for an existing Plusra1n layout (Plusra1nSystem already occupying a System-role slot, with or without
    an earlier Xystem on disk1s8): stock System is already gone, so reclaim is recorded as satisfied and install-rootfs
    recreates Xystem."""
    gib = 1024**3
    info = verify_ramdisk(project, ssh, check_layout=False)     # identity, build, ramdisk root; layout checked here
    tool = delete_tool(ssh)
    placeholders = [n for n in SYSTEM_PLACEHOLDER_SLOTS if is_system_placeholder(info['volumes'].get(n))]
    if placeholders:
        # Existing Plusra1n install: stock System was already replaced. Keep Data/Preboot/disk1s2-7; leave Xystem
        # alone here (install-rootfs deletes and recreates volumes >= 8).
        require(set(range(2, 8)).issubset(info['volumes']),
                'Expected stock volumes disk1s2 through disk1s7 alongside Plusra1nSystem.')
        extras = set(info['volumes']) - set(range(2, 8)) - set(placeholders)
        if extras:
            require(extras == {8} and info['volumes'][8]['role'] == 4 and info['volumes'][8]['name'] == 'Xystem',
                    f'Unexpected extra volumes {sorted(extras)} alongside Plusra1nSystem; stopping.')
        say(f"Stock System already replaced by {SYSTEM_PLACEHOLDER} "
            f"(slot{'s' if len(placeholders) > 1 else ''} {', '.join(str(n) for n in placeholders)}"
            + ("; existing Xystem on disk1s8 will be replaced by install-rootfs" if 8 in info['volumes'] else "")
            + '). Reclaim is already satisfied.', 'success')
        project.record('reclaim-stock-system', {
            'ecid': project.stage('device')['identity']['ECID'],
            'container_uuid': info['uuid'],
            'state': 'already-plusra1n',
            'placeholder_slots': placeholders,
            'xystem': info['volumes'].get(8),
            'kept': {str(n): v for n, v in info['volumes'].items()},
        })
        return container_free_bytes(ssh)
    if 1 in info['volumes']:
        stock = info['volumes'][1]
        require(set(info['volumes']) == set(range(1, 8)), 'Reclaim needs exactly the seven stock volumes (no disk1s8 yet).')
        need, free = install_space_needed(media), container_free_bytes(ssh)
        if free >= need:
            # Bigger phones: there's room already. Record it so the setup list moves on.
            say(f'The install already fits ({free / gib:.2f} GiB free, {need / gib:.2f} GiB needed). Nothing to do.', 'success')
            project.record('reclaim-stock-system', {'ecid': project.stage('device')['identity']['ECID'],
                                                    'container_uuid': info['uuid'], 'state': 'not-needed'})
            return free
        say(f'APFS container free space: {free / gib:.2f} GiB; the install needs about {need / gib:.2f} GiB.', 'info')
        say(f"DELETE: {stock['device']}  name={stock['name']}  role={stock['role']} (System)  UUID={stock['uuid']}", 'warning')
        confirm_action('Permanently delete the stock iOS 15 System volume disk1s1 to make room for iOS 16.1. Data, Preboot '
                       'and disk1s2-disk1s7 are retained. Afterwards the phone only boots the tethered 16.1 system; '
                       'returning to stock needs a restore.', 'DELETE STOCK SYSTEM DISK1S1')
        require(inspect(ssh) == info, 'APFS layout changed during confirmation. Run the command again.')
        unmount_container(ssh)
        ssh.run(tool + ' /dev/disk1s1', timeout=300)
        current = inspect(ssh)
        require(current['uuid'] == info['uuid'] and set(current['volumes']) == set(range(2, 8)),
                'Unexpected layout after deleting disk1s1; stopping.')
        deleted = stock
    else:
        # Resume: an earlier attempt deleted disk1s1 and created an empty placeholder (it landed in disk1s8).
        extra = {n: v for n, v in info['volumes'].items() if n >= 8}
        require(set(info['volumes']) - set(extra) == set(range(2, 8)) and
                (not extra or (set(extra) == {8} and extra[8]['name'] == PLACEHOLDER and not extra[8]['role'])),
                'disk1s1 is missing and the extra volumes are not the known reclaim placeholder. Stopping.')
        deleted = {'device': '/dev/disk1s1', 'note': 'deleted by the earlier attempt (see PORTING_NOTES)'}
        if extra:
            say(f"Removing the empty placeholder {extra[8]['device']} ({PLACEHOLDER}) left by the earlier attempt.", 'warning')
            unmount_container(ssh)
            ssh.run(tool + ' ' + shlex.quote(extra[8]['device']), timeout=180)
        current = inspect(ssh)
        require(set(current['volumes']) == set(range(2, 8)) and current['uuid'] == info['uuid'], 'Unexpected layout; stopping.')
        for n in range(2, 8):
            require(current['volumes'][n] == info['volumes'][n], f'disk1s{n} changed; stopping.')
    project.record('reclaim-stock-system', {'ecid': project.stage('device')['identity']['ECID'],
                                            'container_uuid': current['uuid'], 'deleted': deleted,
                                            'kept': {str(n): v for n, v in current['volumes'].items()}})
    verify_ramdisk(project, ssh)          # identity + layout, now that the reclaim is recorded
    freed = container_free_bytes(ssh)
    say(f'Stock System removed (disk1s1 slot left empty). Free space now {freed / gib:.2f} GiB '
        f'(the install needs about {install_space_needed(media) / gib:.2f} GiB).', 'success')
    return freed


def placeholder_plan(project, info):
    """What `install system-role-placeholder` would do on this layout: 'create', 'present' when it already exists, or
    'not-needed' when the stock System volume (role 1) is still there (it already provides the System role).
    Pure (no device I/O) so it can be tested. Requires the reclaimed layout with the installed 16.1 system:
    disk1s2-disk1s7 stock, disk1s8 = the recorded Xystem (role 4), and nothing else except an existing placeholder."""
    placed = [n for n in SYSTEM_PLACEHOLDER_SLOTS if is_system_placeholder(info['volumes'].get(n))]
    if 1 in info['volumes'] and placed != [1]:
        require(info['volumes'][1]['role'] == 1, 'disk1s1 is not a System-role volume. Stopping.')
        return 'not-needed'
    if not placed:
        require_known_layout(project, info)
    else:
        stages = project.read_state().get('stages', {})
        record = stages.get('reclaim-stock-system')
        require(record is not None and record.get('container_uuid') == info['uuid'],
                'No reclaim is recorded for this container. Stopping.')
    stage = project.stage('install-rootfs')
    xystem = info['volumes'].get(8)
    require(xystem is not None and xystem['role'] == 4 and xystem['uuid'] == stage['volume_uuid'] and
            info['uuid'] == stage['container_uuid'], 'disk1s8 is not the recorded installed 16.1 system (Xystem, role 4).')
    extra = set(info['volumes']) - set(range(2, 9))
    if not extra:
        return 'create'
    require(len(extra) == 1 and extra == set(placed),
            f'Unexpected extra volumes {sorted(extra)}; stopping without changes.')
    return 'present'


def system_role_placeholder(project, ssh):
    """Create an empty APFS volume with the System role (role 1) in the phone's container.

    Why (PORTING_NOTES 2026-11-30, apfs.kext getBootContainer): iOS finds its "boot container" as the container that
    holds a role-1 System volume; libignition and `mount -P 1` (which also mounts xART read-write before the SEP loads)
    fail without one. Upstream's iPhone 7 keeps the stock System volume for this; here `reclaim-stock-system` removed
    it. The placeholder restores the same situation: a role-1 volume exists, root stays on Xystem (disk1s8). Empty,
    nearly no space; removing it undoes this. A later rootfs reinstall deletes every volume >= disk1s8 (including
    this one) so 16.1 lands in disk1s8 again; run this step again afterwards."""
    info = verify_ramdisk(project, ssh, check_layout=False)     # layout checked by placeholder_plan
    plan = placeholder_plan(project, info)
    if plan == 'not-needed':
        say('The stock System volume (disk1s1, role 1) is still present, so iOS finds its boot container. Nothing to do.', 'success')
        project.record('system-role-placeholder', {'ecid': project.stage('device')['identity']['ECID'],
                                                    'container_uuid': info['uuid'], 'state': 'not-needed'})
        return None
    if plan == 'present':
        volume = next(info['volumes'][n] for n in SYSTEM_PLACEHOLDER_SLOTS if is_system_placeholder(info['volumes'].get(n)))
        say(f"The System-role placeholder already exists: {volume['device']}. Nothing to do.", 'success')
    else:
        tool = delete_tool(ssh)
        ssh.script('[ -x /sbin/newfs_apfs ]\n')
        say(f'CREATE: empty APFS volume {SYSTEM_PLACEHOLDER} with role 1 (System) in container {info["uuid"]}; '
            'expected at disk1s1 (the free stock System slot) or disk1s9. Nothing else changes.', 'warning')
        confirm_action('Create an empty volume with the System role so iOS can find its boot container. '
                       'disk1s2-disk1s8 (including Data, xART, Preboot and the installed 16.1 system) are not touched; '
                       'deleting this one empty volume undoes it.', 'CREATE SYSTEM PLACEHOLDER')
        require(inspect(ssh) == info, 'APFS layout changed during confirmation. Run the command again.')
        # Adding a volume works on a live container; xART stays mounted if the SEP (started for Data) holds it.
        held = ('/mnt7',) if sep_booted(ssh) else ()
        unmount_container(ssh, keep=held)
        # Role letters are lowercase in this newfs_apfs (decoded 2026-11-30): s=0x1 System, r=0x4 Recovery (Xystem),
        # d=0x40 Data, b=0x10 Preboot, x=0x100 xART. Uppercase S is 0x1c0 (refused: "not supported in container").
        ssh.run(f'/sbin/newfs_apfs -A -o role={SYSTEM_ROLE_LETTER} -v {SYSTEM_PLACEHOLDER} /dev/disk0s1', timeout=180)
        created = inspect(ssh)
        new = set(created['volumes']) - set(info['volumes'])
        require(created['uuid'] == info['uuid'] and len(new) == 1 and set(info['volumes']) <= set(created['volumes']),
                f'Volume creation did not add exactly one volume (new: {sorted(new)}); stopping.')
        for n in info['volumes']:
            require(created['volumes'][n] == info['volumes'][n], f'disk1s{n} changed; stopping.')
        slot = new.pop()
        volume = created['volumes'][slot]
        if slot not in SYSTEM_PLACEHOLDER_SLOTS or not is_system_placeholder(volume):
            say(f"The new volume came out wrong ({volume['device']}, name {volume['name']}, role {volume['role']}); "
                'deleting it again (it is empty and was created just now).', 'error')
            unmount_container(ssh, keep=held)
            ssh.run(tool + ' ' + shlex.quote(volume['device']), timeout=180)
            require(inspect(ssh) == info, 'Layout differs after removing the wrong volume; stopping.')
            require(False, 'The System-role placeholder could not be created as expected; the layout is back to before.')
        say(f"Created {volume['device']} ({SYSTEM_PLACEHOLDER}, role 1 System, UUID {volume['uuid']}).", 'success')
    project.record('system-role-placeholder', {'ecid': project.stage('device')['identity']['ECID'],
                                                'container_uuid': info['uuid'], 'volume': volume})
    return volume


def install_rootfs(project, ssh, media):
    info = verify_ramdisk(project, ssh)
    old = deletion_plan(info)
    tool = delete_tool(ssh) if old else None
    ssh.script('[ -x /sbin/newfs_apfs ]\n[ -x /sbin/mount_apfs ]\n[ -x /System/Library/Filesystems/apfs.fs/apfs_invert ]\n')
    if not old:
        # Before any confirmation: refuse early if the image and Cryptexes cannot fit. (When old extra volumes
        # are deleted first, their space is reclaimed, so the check would under-count; it is skipped there.)
        require_install_space(ssh, media)
    # apfs_invert needs every container volume unmounted; xART can't be while the SEP (started earlier in this
    # ramdisk session for a Data step) holds it. Stop before anything is deleted.
    require(not sep_booted(ssh), 'The Secure Enclave was started earlier in this ramdisk session, so the system volume '
            "can't be rewritten now. Boot the ramdisk again (DFU), then run Install again. Nothing was changed.")
    if old:
        for volume in old:
            say(f"DELETE: {volume['device']}  name={volume['name']}  role={volume['role']}  UUID={volume['uuid']}", 'warning')
        token = 'DELETE ' + ' '.join(volume['device'].removeprefix('/dev/') for volume in old)
        confirm_action('These existing additional volumes will be permanently removed before disk1s8 is recreated. Stock disk1s1 through disk1s7 are retained.', token)
    else:
        kept = 'Stock disk1s2 through disk1s7 (disk1s1 was reclaimed)' if 1 not in info['volumes'] else 'Stock disk1s1 through disk1s7'
        confirm_action(f"Create disk1s8 and install the iPad-based iOS {project.profile['target']['version']} root filesystem. {kept} are retained.", 'INSTALL DISK1S8')
    initial = inspect(ssh)
    require(initial == info, 'APFS layout changed during confirmation. Run the command again.')
    # From here the old 16.x volume is replaced: forget the install records that describe it, so an interrupted
    # run restarts the install instead of failing every retry on "no longer matches the recorded installation".
    forget_install_records(project)
    # Every stock and additional container volume must be unmounted, not just /mnt8.
    unmount_container(ssh)
    for volume in old:
        # Recheck identity/layout after each deletion, before addressing the next node.
        current = inspect(ssh)
        require(current['uuid'] == info['uuid'] and current['volumes'].get(int(volume['device'][11:])) == volume,
                'Deletion target changed; stopping.')
        require(not container_mounts(ssh.run('/sbin/mount')), 'A container volume was remounted before deletion.')
        ssh.run(tool + ' ' + shlex.quote(volume['device']), timeout=180)
        require(volume['device'] not in [v['device'] for v in inspect(ssh)['volumes'].values()], 'Volume deletion was not reflected in the registry.')
    current = inspect(ssh)
    require(current['uuid'] == info['uuid'] and set(current['volumes']) == stock_slots(info),
            'Expected exactly the stock volumes before creation.')
    ssh.run('/sbin/newfs_apfs -A -D -o role=r -v Xystem /dev/disk0s1', timeout=180)
    created = inspect(ssh)
    require(created['uuid'] == info['uuid'] and set(created['volumes']) == stock_slots(info) | {8}, 'Volume creation did not produce exactly disk1s8.')
    require(created['volumes'][8]['role'] == 4 and created['volumes'][8]['name'] == 'Xystem', 'New disk1s8 has an unexpected name or role.')
    mount_target(ssh)
    root = media_folder(project) / 'root.dmg'
    with sub_span(0.0, 0.85):                        # the image upload is most of this part
        ssh.upload(root, TARGET + '/root.dmg')
    progress(0.88, 'Converting the system image')
    ssh.run('/bin/sync')
    unmount_container(ssh)
    require(inspect(ssh) == created, 'Container layout changed before invert.')
    require(not container_mounts(ssh.run('/sbin/mount')), 'All disk0s1 volumes must be unmounted before invert.')
    say('Running apfs_invert. All volumes in disk0s1 are unmounted.')
    ssh.run('/System/Library/Filesystems/apfs.fs/apfs_invert -d /dev/disk0s1 -s 8 -n root.dmg', timeout=3600)
    mount_target(ssh)
    final = inspect(ssh)
    require(final['uuid'] == info['uuid'] and set(final['volumes']) == stock_slots(info) | {8}, 'Unexpected APFS layout after invert.')
    version = ssh.target_version()
    require(version.get('ProductVersion') == project.profile['target']['version'] and version.get('ProductBuildVersion') == project.profile['target']['build'], 'Inverted rootfs does not match the selected target build.')
    record = {'installation_id': uuid.uuid4().hex, 'ecid': project.stage('device')['identity']['ECID'],
              'container_uuid': final['uuid'], 'volume_uuid': final['volumes'][8]['uuid'],
              'root_sha256': media['artifacts']['root']['sha256'], 'volume': VOLUME, 'build': project.profile['target']['build']}
    require(ssh.run(f'if [ -e {MARKER} ] || [ -L {MARKER} ]; then echo EXISTS; fi').strip() == '', 'Unexpected installation marker in the source rootfs.')
    ssh.script(f"printf '%s\\n' {shlex.quote(json.dumps(record))} > {MARKER}\nchmod 600 {MARKER}\nsync\n")
    project.record('install-rootfs', record)
    say('rootfs installed and mounted on /mnt8.', 'success')
    return record


INSTALL_RECORDS = ('install-rootfs', 'install-cryptex', 'install-staged-apps', 'install-patches', 'install-preboot',
                   'install-finalize')


def forget_install_records(project):
    path = project.work / 'state.json'
    state = project.read_state()
    if any(state['stages'].pop(name, None) is not None for name in INSTALL_RECORDS):
        save_json(path, state)                           # atomic: an interrupted write can't truncate the state


def verify_target(project, ssh):
    info = verify_ramdisk(project, ssh)
    stage = project.stage('install-rootfs')
    require(info['uuid'] == stage['container_uuid'] and 8 in info['volumes'] and info['volumes'][8]['uuid'] == stage['volume_uuid'],
            'The installed system volume no longer matches the recorded installation (for example after the phone '
            'was restored). Use "Start over" on the Install screen, then install again.')
    mount_target(ssh)
    require(json.loads(ssh.run('/bin/cat ' + MARKER)) == {key: value for key, value in stage.items() if key != 'at'},
            'Installation marker mismatch; refusing to modify this rootfs.')
    return stage


def cryptex_extract_script(entries, archive, target=TARGET):
    directories = {str(parent) for entry in entries for parent in Path(entry['path']).parents if str(parent) != '.'}
    directories.update(entry['path'] for entry in entries if entry['kind'] == 'dir')
    commands = []
    for relative in sorted(directories, key=lambda name: (len(Path(name).parts), name)):
        path = shlex.quote(target + '/' + relative)
        backup = shlex.quote(target + '/' + relative + '.bak')
        commands.append(f'''if [ -L {path} ]; then
    if [ -e {backup} ] || [ -L {backup} ]; then
        echo {shlex.quote('Cannot preserve Cryptex directory link: backup already exists for ' + relative)} >&2; exit 22
    fi
    echo {shlex.quote('Preserving Cryptex directory link as .bak: ' + relative)}
    mv {path} {backup}
elif [ -e {path} ] && [ ! -d {path} ]; then
    echo {shlex.quote('Cryptex directory is occupied by a file: ' + relative)} >&2; exit 23
fi
mkdir -p {path}
''')
    commands.append('/usr/bin/tar -zxpf ' + shlex.quote(archive) + ' -C ' + shlex.quote(target))
    return '\n'.join(commands) + '\n'


def install_cryptex(project, ssh, media):
    stage = verify_target(project, ssh)
    previous = project.read_state()['stages'].get('install-cryptex', {})
    require(previous.get('installation_id') != stage['installation_id'], 'Both Cryptex archives are already installed for this target.')
    for number, key in enumerate(('system', 'app')):
        item = media['artifacts'][key]
        span = sub_span(number / 2, (number + 0.7) / 2)  # each archive: upload, then extraction
        path = TARGET + '/' + item['filename']
        local = media_folder(project) / item['filename']
        # Reuse an earlier upload only when it is complete: an interrupted scp leaves a cut-off archive behind.
        remote = ssh.run(f'if [ -f {shlex.quote(path)} ] && [ ! -L {shlex.quote(path)} ]; then /usr/bin/wc -c < {shlex.quote(path)}; fi').strip()
        if remote.isdigit() and int(remote) == local.stat().st_size:
            say(f'Using the already uploaded archive: {path}')
        else:
            if remote:
                say(f'Replacing an incomplete earlier upload of {item["filename"]}.', 'warning')
                ssh.run('/bin/rm -f ' + shlex.quote(path))
            with span:
                ssh.upload(local, path)
        progress((number + 0.75) / 2, f'Extracting the {key} Cryptex files')
        say(f'Extracting {key} Cryptex files into /mnt8.')
        ssh.script(cryptex_extract_script(item['entries'], path), timeout=1800,
                   label=f'ssh: prepare Cryptex directories; tar -zxpf {path} -C /mnt8', live=True)
        ssh.run('/bin/rm ' + shlex.quote(path))
    ssh.script('/usr/sbin/chown -R -h root:wheel /mnt8/System /mnt8/usr\nsync\n', timeout=600)
    project.record('install-cryptex', {'installation_id': stage['installation_id'],
                                     'archives': {key: media['artifacts'][key]['sha256'] for key in ('system', 'app')}})
    say('Both Cryptex archives extracted; System and usr ownership repaired.', 'success')


# Removable Apple apps (PORTING_NOTES 2026-11-30 "Removable Apple apps crash at launch"). A real update leaves the new
# builds in Data's /private/var/staged_system_apps and the SystemAppMigrator installs them at the first boot of the
# new OS. The 16.1 rootfs carries them in its own private/var/staged_system_apps; copy them to Data during install so
# the first 16.1 boot (no passcode yet, attested before install) upgrades the iOS 15 apps itself.
DATA_DEVICE = '/dev/disk1s2'
DATA_MOUNT = '/mnt2'
ROOTFS_STAGED = TARGET + '/private/var/staged_system_apps'
DATA_STAGED = DATA_MOUNT + '/staged_system_apps'
DATA_BUNDLES = DATA_MOUNT + '/containers/Bundle/Application'
APP_BACKUPS = DATA_MOUNT + '/root/plusra1n-app-backups'
# New files created in the app containers before the first unlock get a passcode-locked protection class (EPERM from
# the ramdisk). Files created under /mnt2/root don't, and a rename on the same volume keeps a file's class: so copy
# there first, then move into the container.
APP_STAGING = DATA_MOUNT + '/root/plusra1n-app-staging'


def sep_booted(ssh, timeout=60) -> bool:
    return 'Yes' in ssh.run('/usr/sbin/ioreg -r -l -w0 -c AppleSEPManager | /usr/bin/grep sep-booted || true', timeout=timeout)


def start_sep(project, ssh):
    """The SSHRD doesn't start the SEP, and Data (encrypted) can't mount without it: mount_apfs just waits. Start it the
    way docs/sep-research.md §7 found works: Preboot read-only on /mnt6, xART READ-WRITE on /mnt7 (the SEP must write
    its locker there or AppleSEPManager panics), gigalocker-init, then load the phone's own sep-firmware.img4."""
    if sep_booted(ssh):
        return
    preboot_hash = project.stage('capture')['preboot_hash']
    # apfs.util -p prints the volume name and always exits 255, so ignore its status and read the names.
    names = ssh.script('for s in 3 6; do /System/Library/Filesystems/apfs.fs/apfs.util -p /dev/disk1s$s || true; echo; done').split()
    require(names[:2] == ['xART', 'Preboot'], f'Unexpected volumes at disk1s3/disk1s6: {names[:2]}; not starting the SEP.')
    image = f'/mnt6/{preboot_hash}/usr/standalone/firmware/sep-firmware.img4'
    say('Starting the Secure Enclave in the ramdisk (needed to open the encrypted Data volume).')
    ssh.script(f'''mkdir -p /mnt6 /mnt7
/sbin/mount | /usr/bin/grep -q " on /mnt6 " || /sbin/mount_apfs /dev/disk1s6 /mnt6
/sbin/mount | /usr/bin/grep -q " on /mnt7 " || /sbin/mount_apfs /dev/disk1s3 /mnt7
[ -f {shlex.quote(image)} ]
/usr/libexec/seputil --gigalocker-init >/dev/null 2>&1 || true
/usr/libexec/seputil --load {shlex.quote(image)} >/dev/null 2>&1 || true
''', timeout=120, label='ssh: start the SEP (xART rw, seputil --load)')
    for _ in range(20):
        if sep_booted(ssh):
            say('Secure Enclave is up.', 'success')
            return
        time.sleep(1)
    raise PortError('The Secure Enclave did not start in the ramdisk, so Data cannot be opened. Nothing was changed.')


def ramdisk_status(project, port=2225, expect='target') -> dict:
    """Quick, read-only readiness check for ramdisk repairs (the app polls it). Never mounts or writes anything.
    state: ready | no-phone | not-ramdisk | stuck | busy."""
    import socket
    from .sshrd import forward
    # forward() clears a leftover forward of our own on this port; only a foreign one is "busy".
    try:
        with forward(project, port):
            ssh = InstallSSH(project, port)
            try:
                probe = ssh.run('[ -x /usr/bin/sw_vers ] && /usr/bin/sw_vers -productVersion || echo NO_SW_VERS', timeout=12).strip()
            except PortError:
                return {'state': 'no-phone', 'detail': 'The phone is not answering on the ramdisk.'}
            if 'NO_SW_VERS' in probe or not ramdisk_root(ssh.run('/sbin/mount', timeout=12)):
                return {'state': 'not-ramdisk', 'detail': 'The phone is running normal iOS, not the ramdisk.'}
            wanted = project.profile['target']['version']
            if expect == 'stock':
                # The stock (15.x) ramdisk: any non-target version is fine for capture.
                if probe == wanted:
                    return {'state': 'not-ramdisk', 'detail': f'This is the iOS {wanted} ramdisk, not the stock one.'}
                return {'state': 'ready', 'detail': f'Stock ramdisk (iOS {probe}) is up.'}
            if probe != wanted:
                return {'state': 'not-ramdisk', 'detail': f'This is the iOS {probe} ramdisk, not the {project.profile["target"]["version"]} one.'}
            # apfs.util -p always exits 255; only a timeout (no answer) means the container is stuck.
            try:
                name = ssh.run('/System/Library/Filesystems/apfs.fs/apfs.util -p /dev/disk1s6 || true', timeout=12).strip()
            except PortError:
                return {'state': 'stuck', 'detail': 'The ramdisk\'s storage is not answering (an earlier attempt may have frozen it). Boot the ramdisk again from DFU.'}
            if name != 'Preboot':
                return {'state': 'stuck', 'detail': f'Unexpected answer from the storage check ({name!r}). Boot the ramdisk again from DFU.'}
            mounted = mounts(ssh.run('/sbin/mount', timeout=12))
            return {'state': 'ready', 'detail': 'Ramdisk is up and responsive.', 'sep': sep_booted(ssh, timeout=12),
                    'data': (DATA_DEVICE, DATA_MOUNT) in mounted}
    except PortError as error:
        if 'already in use' in str(error):
            return {'state': 'busy', 'detail': f'Port {port} is in use by another tool.'}
        return {'state': 'no-phone', 'detail': str(error)}


def mount_data(ssh, project=None):
    if project is not None:
        start_sep(project, ssh)
    rows = mounts(ssh.run('/sbin/mount'))
    require(not any(path == DATA_MOUNT and device != DATA_DEVICE for device, path in rows), f'{DATA_MOUNT} is occupied by another filesystem.')
    if (DATA_DEVICE, DATA_MOUNT) not in rows:
        require(not any(device == DATA_DEVICE for device, _ in rows), 'Data (disk1s2) is already mounted elsewhere.')
        ssh.script(f'[ ! -L {DATA_MOUNT} ]\nmkdir -p {DATA_MOUNT}\n/sbin/mount_apfs {DATA_DEVICE} {DATA_MOUNT}\n')
    require((DATA_DEVICE, DATA_MOUNT) in mounts(ssh.run('/sbin/mount')), 'Data did not mount on /mnt2.')


def rootfs_staged_apps(ssh) -> list[str]:
    names = [line.strip() for line in ssh.run(f'/bin/ls {ROOTFS_STAGED}').splitlines() if line.strip().endswith('.app')]
    require(names, 'The installed iOS 16 system has no staged system apps.')
    return sorted(names)


def stage_apps_script(apps, source=ROOTFS_STAGED, destination=DATA_STAGED, staging=None):
    """Copy each 16.1 app into a scratch folder under /mnt2/root (new files there are readable from the ramdisk), then
    move it into Data's staged_system_apps: new files created directly in that folder from the ramdisk are
    protection-locked (EPERM), and a rename keeps a file's class. Replaces whatever is there (e.g. a half-copied app)."""
    staging = staging or (DATA_MOUNT + '/root/plusra1n-staged-apps')
    quoted = ' '.join(shlex.quote(app) for app in apps)
    return f'''[ -d {destination} ] && [ ! -L {destination} ] || {{ echo 'Data has no staged_system_apps folder.' >&2; exit 30; }}
mkdir -p {staging}
for app in {quoted}; do
    [ -d {source}/"$app" ] && [ ! -L {source}/"$app" ] || {{ echo "missing source $app" >&2; exit 31; }}
    /bin/rm -rf {staging}/"$app"
    /bin/cp -a {source}/"$app" {staging}/"$app" || {{ echo "copy failed for $app" >&2; exit 32; }}
    /usr/sbin/chown -R 501:20 {staging}/"$app"
    /bin/rm -rf {destination}/"$app"
    /bin/mv {staging}/"$app" {destination}/"$app" || {{ echo "move failed for $app" >&2; exit 33; }}
done
sync
'''


def stage_system_apps(project, ssh):
    """Copy the 16.1 removable apps into Data's staging folder for the first 16.1 boot to install. Idempotent."""
    stage = verify_target(project, ssh)
    mount_data(ssh, project)
    apps = rootfs_staged_apps(ssh)
    say(f"Staging {len(apps)} iOS {project.profile['target']['version']} Apple apps on Data for the first boot to install.")
    ssh.script(stage_apps_script(apps), timeout=1800, label='ssh: copy the 16.1 staged system apps to Data')
    landed = sorted(line.strip() for line in ssh.run(f'/bin/ls {DATA_STAGED}').splitlines() if line.strip().endswith('.app'))
    require(set(apps) <= set(landed), f'Only {len(set(apps) & set(landed))} of {len(apps)} apps reached Data.')
    project.record('install-staged-apps', {'installation_id': stage['installation_id'], 'apps': apps})
    say(f"{len(apps)} Apple apps staged; the first iOS {project.profile['target']['version']} boot installs them "
        '(keep the phone without a passcode until then).', 'success')


def replace_apps_script(pairs, source=ROOTFS_STAGED, backups=APP_BACKUPS, staging=APP_STAGING):
    """pairs: (container folder, app name). Per app: copy the 16.1 bundle to the staging folder (outside the
    containers), give it installd's owner, move the old bundle to the backups, then move the new one in. If anything
    fails, the old bundle goes back."""
    lines = [f'mkdir -p {backups} {staging}']
    for container, app in pairs:
        old, new, keep, ready = (shlex.quote(f'{container}/{app}'), shlex.quote(f'{source}/{app}'),
                                 shlex.quote(f'{backups}/{Path(container).name}-{app}'),
                                 shlex.quote(f'{staging}/{Path(container).name}-{app}'))
        lines.append(f'''[ -d {old} ] && [ ! -L {old} ] && [ -d {new} ] && [ ! -L {new} ] || {{ echo "skip {app}" >&2; exit 40; }}
if [ -e {keep} ]; then echo "backup exists for {app}; refusing" >&2; exit 41; fi
/bin/rm -rf {ready}
if ! /bin/cp -a {new} {ready} || ! /usr/sbin/chown -R 33:33 {ready}; then
    /bin/rm -rf {ready}; echo "copy failed for {app}; nothing changed" >&2; exit 42
fi
/bin/mv {old} {keep}
if /bin/mv {ready} {old}; then echo "replaced {app}"; else
    /bin/mv {keep} {old}; echo "move failed for {app}; original restored" >&2; exit 43
fi''')
    lines.append('sync')
    return '\n'.join(lines) + '\n'


def replace_system_apps(project, ssh):
    """One-time repair from the 16.1 SSHRD for a phone whose first 16.1 boot happened without staged apps: replace each
    installed iOS 15 bundle in place (same container, so app data stays) with the 16.1 build. Backups in /mnt2/root."""
    verify_target(project, ssh)
    mount_data(ssh, project)
    apps = set(rootfs_staged_apps(ssh))
    found = [line.strip() for line in ssh.run(f'/bin/ls -d {DATA_BUNDLES}/*/*.app').splitlines() if line.strip()]
    pairs = []
    for path in found:
        container, app = path.rsplit('/', 1)
        if app in apps and re.fullmatch(re.escape(DATA_BUNDLES) + r'/[0-9A-Fa-f-]{36}', container):
            pairs.append((container, app))
    helper = project.read_state()['stages'].get('install-trollstore', {}).get('executable', '')
    if helper:
        # Keep the TrollStore helper's host app as it is: replacing it would remove the helper.
        pairs = [(c, a) for c, a in pairs if not helper.startswith(f'{c}/{a}/')]
        say(f'Skipping the app that hosts the TrollStore helper ({helper.rsplit("/", 2)[-2]}).')
    require(pairs, 'No installed Apple apps with an iOS 16 build were found on Data.')
    say(f'Plan: replace {len(pairs)} Apple apps with their iOS 16 builds in place ({", ".join(a[:-4] for _, a in pairs)}). '
        f'Each original is kept in {APP_BACKUPS}. App data is not touched.', 'warning')
    confirm_action('Replace the installed iOS 15 Apple apps with the iOS 16 builds (originals kept).', 'REPLACE APPLE APPS')
    output = ssh.script(replace_apps_script(pairs), timeout=1800, label='ssh: replace Apple app bundles with 16.1 builds')
    done = [line for line in output.splitlines() if line.startswith('replaced ')]
    require(len(done) == len(pairs), f'Only {len(done)} of {len(pairs)} apps were replaced.')
    project.record('install-replaced-apps', {'apps': [app for _, app in pairs], 'backups': APP_BACKUPS})
    say(f"{len(done)} Apple apps replaced. Boot iOS {project.profile['target']['version']} and try them.", 'success')


def install_preboot(project, ssh):
    stage = verify_target(project, ssh)
    require(project.stage('install-cryptex')['installation_id'] == stage['installation_id'], 'Install both Cryptex archives before preparing Preboot.')
    capture = project.stage('capture')
    boot_hash = capture['preboot_hash']
    require(re.fullmatch(PREBOOT_HASH_RE, boot_hash) is not None, 'Invalid captured device boot hash.')
    table = ssh.run('/sbin/mount')
    if any(line.startswith('/dev/disk1s6 on /mnt6 ') and 'read-only' in line for line in table.splitlines()):
        # Mounted read-only earlier (e.g. to start the SEP); this step writes to Preboot, so remount it.
        ssh.run('/sbin/umount /mnt6')
        table = ssh.run('/sbin/mount')
    rows = mounts(table)
    require(not any(path == '/mnt6' and device != '/dev/disk1s6' for device, path in rows), '/mnt6 is occupied by another filesystem.')
    if ('/dev/disk1s6', '/mnt6') not in rows:
        require(not any(device == '/dev/disk1s6' for device, _ in rows), 'Preboot is already mounted elsewhere.')
        ssh.script('[ ! -L /mnt6 ]\nmkdir -p /mnt6\n/sbin/mount_apfs /dev/disk1s6 /mnt6\n')
    firmware = '/mnt6/' + boot_hash + '/usr/standalone/firmware'
    # Reuse the actual ticket-derived firmware directory; do not invent a hash
    # or replace the stock firmware directory with an empty substitute.
    present = ssh.run(f'if [ -d {firmware} ] && [ -f {firmware}/sep-firmware.img4 ]; then echo FOUND; fi').strip()
    require(present == 'FOUND', 'The ticket-matched stock firmware directory is missing from Preboot. Restore it before continuing; no empty replacement was created.')
    script = ''
    # Use subdirectories rather than linking all of /System: the latter would
    # recurse through /System/Cryptexes back into the same compatibility tree.
    paths = ('System/Library', 'System/DriverKit', 'usr/lib', 'usr/libexec', 'usr/bin', 'usr/sbin', 'usr/share')
    preflight = ''
    for kind in ('OS', 'App'):
        base = '/mnt6/Cryptexes/' + kind
        for parent in ('/mnt6/Cryptexes', base, base + '/System', base + '/usr'):
            preflight += f'[ ! -L {parent} ]\n'
            script += f'[ ! -L {parent} ]\nmkdir -p {parent}\n'
        for name in paths:
            dest, target = base + '/' + name, '/' + name
            preflight += f'''[ -d /mnt8/{name} ]
if [ -e {dest} ] && [ ! -L {dest} ]; then
    echo 'Conflicting Preboot Cryptex directory: {dest}' >&2; exit 21
fi
'''
            script += f'''if [ -e {dest} ] && [ ! -L {dest} ]; then
    echo 'Conflicting Preboot Cryptex directory: {dest}' >&2; exit 21
fi
ln -sfn {target} {dest}
'''
    # Preflight all conflicts before creating links.
    ssh.script(preflight)
    ssh.script(script + 'sync\n')
    project.record('install-preboot', {'installation_id': stage['installation_id'], 'preboot_hash': boot_hash})
    say('Preboot Cryptex compatibility paths prepared; stock firmware files retained.', 'success')


def kernelcache_backup_script(paths):
    """Preflight every stock copy before renaming any; never overwrite .bak."""
    script = 'found=0\n'
    for path in paths:
        original, backup = shlex.quote(path), shlex.quote(path + '.bak')
        for parent in reversed(Path(path).parents):
            script += f'[ ! -L {shlex.quote(str(parent))} ]\n'
        script += f'''if [ -L {original} ] || [ -L {backup} ]; then
    echo 'Refusing a symbolic stock kernelcache or backup.' >&2; exit 24
fi
if [ -e {original} ]; then
    [ -f {original} ] || {{ echo 'Stock kernelcache is not a regular file.' >&2; exit 24; }}
    if [ -e {backup} ]; then
        echo 'Stock kernelcache.bak already exists beside an active kernelcache; refusing to overwrite.' >&2; exit 24
    fi
    found=1
elif [ -e {backup} ]; then
    [ -f {backup} ] || {{ echo 'Stock kernelcache.bak is not a regular file.' >&2; exit 24; }}
    found=1
fi
'''
    script += '[ "$found" = 1 ] || { echo "No stock kernelcache or kernelcache.bak found in the supported System/Preboot paths." >&2; exit 25; }\n'
    for path in paths:
        original, backup = shlex.quote(path), shlex.quote(path + '.bak')
        script += f'''if [ -f {original} ]; then
    mv {original} {backup}
    printf 'RENAMED\\t%s\\n' {original}
elif [ -f {backup} ]; then
    printf 'ALREADY_BACKED_UP\\t%s\\n' {original}
fi
'''
    return script + 'sync\n'


def finalize_install(project, ssh):
    """Disable stock boot only after all deployment phases and boot preparation."""
    from .sshrd import check_images
    ready = check_images(Path(project.stage('build-ios16')['folder']))
    require(ready['stage'] == 'ios16' and ready['ecid'] == project.stage('device')['identity']['ECID'],
            'Build the full-iOS boot bundle for this phone before finalizing.')
    stage = verify_target(project, ssh)
    for name in ('install-cryptex', 'install-patches', 'install-preboot'):
        require(project.stage(name)['installation_id'] == stage['installation_id'],
                f'Complete {name} for the current installation before finalizing.')
    boot_hash = project.stage('install-preboot')['preboot_hash']
    require(re.fullmatch(PREBOOT_HASH_RE, boot_hash) is not None, 'Invalid Preboot hash.')
    rows = mounts(ssh.run('/sbin/mount'))
    # Preboot was mounted by its own step; never invoke mount_filesystems or
    # mount Data. A user who unmounted Preboot can rerun install preboot.
    require(('/dev/disk1s6', '/mnt6') in rows, 'Mount Preboot with install preboot before finalizing.')
    # Stock System deleted by reclaim-stock-system for this container (verify_target checked the layout): only
    # the Preboot kernelcache copy exists.
    reclaim = project.read_state().get('stages', {}).get('reclaim-stock-system')
    # A 'not-needed' reclaim (bigger phones) left the stock System in place: its kernelcache must be handled too.
    reclaimed = (reclaim is not None and reclaim.get('container_uuid') == stage['container_uuid']
                 and reclaim.get('state') != 'not-needed')
    stock = [(device, path) for device, path in rows
             if device in ('/dev/disk1s1', '/dev/disk0s1s1')]
    require(not any(path == '/mnt1' and device not in ('/dev/disk1s1', '/dev/disk0s1s1')
                    for device, path in rows), '/mnt1 is occupied by another filesystem.')
    require(not stock or len(stock) == 1 and stock[0][1] == '/mnt1', 'Stock System is mounted elsewhere; refusing to guess a path.')
    mounted_here = not stock and not reclaimed
    if mounted_here:
        ssh.script('[ ! -L /mnt1 ]\nmkdir -p /mnt1\n/sbin/mount_apfs -o rw /dev/disk1s1 /mnt1\n')
    paths = ([] if reclaimed else ['/mnt1/System/Library/Caches/com.apple.kernelcaches/kernelcache']) + \
            ['/mnt6/' + boot_hash + '/System/Library/Caches/com.apple.kernelcaches/kernelcache']
    say('Preserving stock iOS15 kernelcache copies as kernelcache.bak. Stock iOS15 must not boot after shared Data migration.', 'warning')
    try:
        output = ssh.script(kernelcache_backup_script(paths), label='ssh: rename stock iOS15 kernelcache to kernelcache.bak')
        changed = [line.split('\t', 1)[1] for line in output.splitlines()
                   if line.startswith(('RENAMED\t', 'ALREADY_BACKED_UP\t'))]
        require(changed and all(path in paths for path in changed), 'No stock kernelcache backup was reported.')
        project.record('install-finalize', {'installation_id': stage['installation_id'],
                                          'kernel_backups': [{'original': path, 'backup': path + '.bak'} for path in changed]})
    finally:
        if mounted_here:
            ssh.run('/sbin/umount /mnt1')
    say('Installation finalized. Original stock kernelcache files are retained as .bak.', 'success')
