"""iOS 17 phone diagnostics and the same-boot modem actions (docs/ios17-logs/78-baseband-plan.md sections 27-34).

Everything here runs over the iOS 17 storage boot's launchd SSH (phone port 2223) on a phone that is already booted.
These are the steps that were run by hand on 2026-12-12, made safe and repeatable:

- diag (read-only): battery from AppleARMPMUCharger only (never a full `ioreg -l`: it hangs the stock ramdisk and is
  refused here everywhere), RAM /private/var space, the Hardware volume mount, CommCenter's identity entries
  (IMEI/MEID present or not; the values are never printed or saved in the report), the newest activation log lines
  (long digit runs redacted) and the modem's kernel state.
- phone-logs (read-only on the phone): copies the unified log (/private/var/db/diagnostics, plus uuidtext into a shared
  Mac cache) and turns it into a .logarchive and a text log on the Mac, with the activation log and CommCenter's prefs.
  Everything lands under work/ (git-ignored; it can hold personal data).
- hardware-ro: mounts the phone's own Hardware volume (disk1s5, factory data) read-only at /private/var/hardware, as a
  stock iOS does; refuses anything but the volume named Hardware, and checks the mount is read-only.
- commcenter-restart (asks first): stops CommCenter; launchd starts a new one, which power-cycles the modem and asks it
  again for its identity. Writes nothing.
- var-trim (asks first): empties the location and analytics caches in the RAM /private/var (truncates the files, which
  frees the space even while a daemon holds them open). RAM only; refused unless /private/var is the tmpfs.
"""
from __future__ import annotations

import json
import plistlib
import re
import shutil
import subprocess
import tarfile
import time
import uuid
from pathlib import Path

from .confirm import confirm_action
from .console import say
from .core import Project, require
from .ios17_tests import LAUNCHD_SSH, Phone, connect, save_run, stamp, tests_dir

DIAG_PORT = 2224
NOBACKUP_PREFS = '/private/var/wireless/Library/Preferences/com.apple.commcenter.device_specific_nobackup.plist'
ACTIVATION_LOG = '/private/var/mobile/Library/Logs/mobileactivationd/mobileactivationd.log.0'
HARDWARE_VOLUME = '/dev/disk1s5'
HARDWARE_MOUNT = '/private/var/hardware'
FACTORY_DATA = HARDWARE_MOUNT + '/FactoryData/System/Library/Caches/com.apple.factorydata'
TRIM_DIRS = ('/private/var/mobile/Library/LASD', '/private/var/db/analyticsd')
LONG_DIGITS = re.compile(r'\d{14,}')
APFS_UTIL = '/System/Library/Filesystems/apfs.fs/apfs.util'


def redact(text: str) -> str:
    """Hide anything that could be an IMEI/MEID/serial-like digit run."""
    return LONG_DIGITS.sub('<digits>', text)


def _phone(project: Project, port: int):
    return connect(project, port, remote_port=LAUNCHD_SSH)


def _wait_ios17(phone: Phone):
    rc, text = 255, ''
    for _ in range(12):
        rc, text = phone.sh('uname -r', 20)
        if rc == 0 and text.strip():
            break
        time.sleep(5)
    require(rc == 0 and text.strip().split('.')[0] == '23',
            'The phone did not answer as iOS 17 on its launchd SSH (port 2223). Boot iOS 17 first.')


def _require_ram_var(phone: Phone):
    mounts = phone.out('/sbin/mount', 20)
    require(re.search(r'^tmpfs on /private/var \(tmpfs', mounts, re.M),
            '/private/var is not the RAM tmpfs on this boot; refusing.')
    return mounts


# ------------------------------------------------------------------------------------------------------------- parsing

BATTERY_KEYS = ('CurrentCapacity', 'MaxCapacity', 'Voltage', 'Temperature', 'IsCharging', 'ExternalConnected',
                'CapacityEstimated', 'BootVoltage')


def parse_battery(text: str) -> dict:
    """The battery fields from `ioreg -r -c AppleARMPMUCharger -w0 -l` (top-level keys only)."""
    out = {}
    for key in BATTERY_KEYS:
        found = re.search(r'^\s*\|?\s*"%s" = ([^\s]+)' % key, text, re.M)
        if found:
            out[key] = found.group(1)
    soc = re.search(r'"StateOfCharge"=(\d+)', text)     # the gauge's own value inside BatteryData
    if soc:
        out['StateOfCharge'] = soc.group(1)
    return out


def battery_summary(fields: dict) -> str:
    if not fields:
        return 'battery: no AppleARMPMUCharger values'
    if fields.get('CapacityEstimated') == 'Yes':        # the ramdisks: placeholder values (BootVoltage 65535 is normal)
        return 'battery: not measurable on this boot (the charger reports placeholder values)'
    parts = [f"{fields.get('CurrentCapacity', '?')} %"]
    if 'StateOfCharge' in fields:
        parts[0] += f" (gauge {fields['StateOfCharge']} %)"
    if 'Voltage' in fields:
        parts.append(f"{int(fields['Voltage']) / 1000:.3f} V")
    if fields.get('Temperature', '').isdigit():
        parts.append(f"{int(fields['Temperature']) / 100:.1f} °C")
    parts.append('charging' if fields.get('IsCharging') == 'Yes' else 'not charging')
    parts.append('external power' if fields.get('ExternalConnected') == 'Yes' else 'on battery')
    return 'battery: ' + ', '.join(parts)


def identity_summary(prefs: dict) -> dict:
    """IMEI/MEID presence from CommCenter's device_specific_nobackup prefs; values are never returned."""
    imeis = prefs.get('imeis')
    imei_present = False
    if isinstance(imeis, dict):
        imei_present = any(isinstance(v, str) and v for v in imeis.values())
    elif isinstance(imeis, (list, tuple)):
        imei_present = any((isinstance(v, str) and v) or (isinstance(v, dict) and any(v.values())) for v in imeis)
    elif isinstance(imeis, str):
        imei_present = bool(imeis)
    meid = prefs.get('meid')
    return {'imei_present': imei_present, 'meid_present': isinstance(meid, str) and bool(meid),
            'imei_svn_present': bool(prefs.get('imei_svns'))}


def df_summary(text: str) -> str:
    for line in text.splitlines():
        cols = line.split()
        if len(cols) >= 6 and cols[-1] == '/private/var':
            used, avail = int(cols[2]), int(cols[3])
            total = used + avail
            return f'/private/var: {used // 1024} of {total // 1024} MB used, {avail // 1024} MB free'
    return '/private/var: unknown'


# ---------------------------------------------------------------------------------------------------------------- diag

def activation_lines(text: str, keep=4):
    """The newest log statements of mobileactivationd.log (its plist bodies and base64 blobs left out, so a request or
    reply dump does not hide the result), and its newest failure line, if any."""
    statements = [l for l in text.splitlines()
                  if re.match(r'^[A-Z][a-z]{2} [A-Z][a-z]{2} +\d+ \d\d:\d\d:\d\d \d{4} ', l)]
    error = next((l for l in reversed(statements) if 'Failed' in l or 'Error Domain' in l), None)
    return statements[-keep:], error


def diag(project: Project, port=DIAG_PORT) -> dict:
    """Read-only state of the running iOS 17 boot: battery, RAM space, factory data, modem identity, activation."""
    with _phone(project, port):
        phone = Phone(project, port)
        _wait_ios17(phone)
        mounts = phone.out('/sbin/mount', 20)
        battery = parse_battery(phone.out('/usr/sbin/ioreg -r -c AppleARMPMUCharger -w0 -l', 60))
        df = phone.out('df -k /private/var', 20)
        try:
            prefs = plistlib.loads(phone.read_bytes(f'cat {NOBACKUP_PREFS}', 60))
        except Exception:
            prefs = None
        activation = phone.out(f'tail -400 {ACTIVATION_LOG} 2>/dev/null', 30)
        commcenter = phone.out('ps -A -o pid,etime,comm | grep -E "/CommCenter$"', 20).strip()
    identity = identity_summary(prefs) if isinstance(prefs, dict) else None
    hw_line = next((l for l in mounts.splitlines() if ' on /private/var/hardware ' in l), '')
    hardware = bool(hw_line)
    cc = commcenter.split()
    report = [
        battery_summary(battery),
        df_summary(df),
        'Hardware volume (factory data): ' + ('mounted read-only' if 'read-only' in hw_line else
                                              'mounted' if hw_line else 'not mounted'),
        'CommCenter: ' + (f'pid {cc[0]}, up {cc[1]}' if len(cc) >= 2 else 'not running'),
    ]
    if identity is None:
        report.append('modem identity: CommCenter prefs not readable yet')
    else:
        report.append(f"modem identity: IMEI {'present' if identity['imei_present'] else 'MISSING'}, MEID "
                      f"{'present' if identity['meid_present'] else 'missing'}, IMEI SVN "
                      f"{'present' if identity['imei_svn_present'] else 'missing'}")
    lines, error = activation_lines(activation)
    report.append('activation log (newest):')
    report += ['  ' + redact(l.split('MA: ', 1)[-1])[:200] for l in lines]
    if error:
        report.append('activation error (newest): ' + redact(error.split('MA: ', 1)[-1])[:400])
    for line in report:
        say(line, 'warning' if 'MISSING' in line or ' 0 MB free' in line else 'info')
    path = save_run(project, 'diag', '\n'.join(report))
    say(f'Diagnostics saved: {path}', 'success')
    return {'battery': battery, 'identity': identity, 'hardware_mounted': hardware, 'activation_error': error}


# ---------------------------------------------------------------------------------------------------------- phone-logs

def boot_uuid(timesync_dir: Path) -> str:
    """The newest boot UUID in a unified-log timesync folder (boot records start 0xb0 0xbb; UUID at +8)."""
    files = sorted(timesync_dir.glob('*.timesync'))
    require(files, 'No timesync file in the copied log.')
    data = files[-1].read_bytes()
    found, i = [], 0
    while i + 24 <= len(data):
        if data[i:i + 2] == b'\xb0\xbb':
            found.append(str(uuid.UUID(bytes=data[i + 8:i + 24])).upper())
            i += 48
        else:
            i += 1
    require(found, 'No boot record in the timesync file.')
    return found[-1]


def archive_info(boot: str, wall_ns: int) -> bytes:
    ref = {'ContinuousTime': 0, 'UUID': boot}
    info = {'ArchiveIdentifier': str(uuid.uuid4()).upper(), 'OSArchiveVersion': 4,
            'EndTimeRef': {'ContinuousTime': 10 ** 15, 'UUID': boot, 'WallTime': wall_ns}}
    for key in ('HighVolumeMetadata', 'LiveMetadata', 'PersistMetadata', 'SignpostMetadata', 'SpecialMetadata'):
        info[key] = {'OldestTimeRef': dict(ref)}
    return plistlib.dumps(info, fmt=plistlib.FMT_XML)


def _extract(blob: bytes, dest: Path, keep_existing=False):
    import io
    with tarfile.open(fileobj=io.BytesIO(blob)) as tar:
        for member in tar.getmembers():
            name = Path(member.name)
            require(not name.is_absolute() and '..' not in name.parts, f'Unsafe path in the log copy: {member.name}')
            if not (member.isfile() or member.isdir()):
                continue
            target = dest / name
            if keep_existing and target.exists() and member.isfile():
                continue
            tar.extract(member, dest, filter='data')


def phone_logs(project: Project, port=DIAG_PORT) -> Path:
    """Copy the phone's unified log and turn it into a .logarchive + all.log on the Mac (read-only on the phone)."""
    root = tests_dir(project) / 'logs'
    folder = root / stamp()
    shared = root / 'uuidtext'                                    # shared cache of format files across copies
    folder.mkdir(parents=True)
    with _phone(project, port):
        phone = Phone(project, port)
        _wait_ios17(phone)
        diagnostics = phone.read_bytes('cd /private/var/db && tar -cf - diagnostics', 600)
        uuidtext = phone.read_bytes('cd /private/var/db && tar -cf - uuidtext', 900)
        (folder / 'mobileactivationd.log').write_text(redact(phone.out(f'cat {ACTIVATION_LOG} 2>/dev/null', 30)))
        try:
            (folder / 'commcenter-nobackup.plist').write_bytes(phone.read_bytes(f'cat {NOBACKUP_PREFS}', 60))
        except Exception:
            pass
        (folder / 'var-df.txt').write_text(phone.out('df -k /private/var', 20))
    archive = folder / 'phone.logarchive'
    archive.mkdir()
    _extract(diagnostics, folder / 'copy')
    _extract(uuidtext, root, keep_existing=True)                  # merges into logs/uuidtext
    for item in (folder / 'copy' / 'diagnostics').iterdir():
        shutil.move(str(item), archive / item.name)
    shutil.rmtree(folder / 'copy')
    for item in shared.iterdir():                                 # APFS clones: no extra disk space
        subprocess.run(['cp', '-Rc', str(item), str(archive / item.name)], check=True)
    (archive / 'Info.plist').write_bytes(archive_info(boot_uuid(archive / 'timesync'), time.time_ns()))
    text = folder / 'all.log'
    with open(text, 'w') as handle:
        result = subprocess.run(['/usr/bin/log', 'show', '--archive', str(archive), '--info', '--debug',
                                 '--style', 'compact'], stdout=handle, stderr=subprocess.PIPE, text=True)
    require(result.returncode == 0, f'log show failed: {result.stderr.strip()[-300:]}')
    lines = sum(1 for _ in open(text, errors='replace'))
    say(f'Phone logs copied: {folder} ({lines} log lines in all.log; it can hold personal data, keep it local).',
        'success')
    return folder


# ------------------------------------------------------------------------------------------------------- hardware-ro

def hardware_ro(project: Project, port=DIAG_PORT) -> dict:
    """Mount the phone's own Hardware volume (factory data) read-only at /private/var/hardware, as stock iOS does."""
    with _phone(project, port):
        phone = Phone(project, port)
        _wait_ios17(phone)
        mounts = _require_ram_var(phone)
        if ' on /private/var/hardware ' not in mounts:
            name = phone.out(f'{APFS_UTIL} -p {HARDWARE_VOLUME}', 20).strip()
            require(name == 'Hardware', f'{HARDWARE_VOLUME} is not the Hardware volume ({name!r}); refusing.')
            listing = phone.out(f'ls -A {HARDWARE_MOUNT}', 20).strip()
            require(listing == '', f'{HARDWARE_MOUNT} is not the empty RAM folder; refusing.')
            phone.out(f'mount_apfs -o ro,nodev,nosuid {HARDWARE_VOLUME} {HARDWARE_MOUNT} 2>&1', 60)
            mounts = phone.out('/sbin/mount', 20)
        line = next((l for l in mounts.splitlines() if ' on /private/var/hardware ' in l), '')
        require(line.startswith(HARDWARE_VOLUME + ' ') and 'read-only' in line,
                f'The Hardware volume is not mounted read-only ({line or "not mounted"}).')
        names = phone.out(f'ls {FACTORY_DATA} 2>/dev/null', 20).split()
    kinds = sorted({n.split('-', 1)[0] for n in names})
    say(f'Hardware volume mounted read-only at {HARDWARE_MOUNT}; factory records: {", ".join(kinds) or "none"}.',
        'success')
    for want in ('bbcl', 'bbpv', 'bbpc'):
        say(f'  baseband record {want}: {"present" if want in kinds else "missing"}', 'info')
    return {'records': kinds}


# ------------------------------------------------------------------------------------------------- commcenter-restart

def commcenter_restart(project: Project, port=DIAG_PORT, ask=input) -> dict:
    """Stop CommCenter so launchd starts a fresh one; the modem is power-cycled and asked for its identity again."""
    confirm_action('Restart CommCenter on the phone: launchd starts a new one, which power-cycles the modem and asks it '
                   'again for its identity. Nothing is written to the phone\'s storage.', 'RESTART COMMCENTER', ask=ask)
    with _phone(project, port):
        phone = Phone(project, port)
        _wait_ios17(phone)
        old = phone.out('ps -A -o pid,comm | grep -E "/CommCenter$"', 20).split()
        require(old and old[0].isdigit(), 'CommCenter is not running.')
        phone.out(f'kill -9 {old[0]}', 20)
        new = None
        for _ in range(12):
            time.sleep(5)
            row = phone.out('ps -A -o pid,comm | grep -E "/CommCenter$"', 20).split()
            if row and row[0].isdigit() and row[0] != old[0]:
                new = row[0]
                break
    require(new, 'launchd did not start a new CommCenter within a minute.')
    say(f'CommCenter restarted ({old[0]} -> {new}); give the modem ~30 s, then run diag.', 'success')
    return {'old': int(old[0]), 'new': int(new)}


# ------------------------------------------------------------------------------------------------------------ var-trim

def var_trim(project: Project, port=DIAG_PORT, ask=input) -> dict:
    """Empty the location and analytics caches in the RAM /private/var (the 2026-12-12 full-/var fix)."""
    confirm_action('Empty the location (LASD) and analytics caches in the phone\'s RAM /private/var. RAM only; iOS rebuilds '
                   'them. Nothing on the phone\'s storage is touched.', 'TRIM RAM VAR', ask=ask)
    with _phone(project, port):
        phone = Phone(project, port)
        _wait_ios17(phone)
        _require_ram_var(phone)
        before = df_summary(phone.out('df -k /private/var', 20))
        globs = ' '.join(f'{d}/* {d}/*/* {d}/*/*/*' for d in TRIM_DIRS)
        out = phone.out(f'n=0; for f in {globs}; do [ -f "$f" ] && : > "$f" && n=$((n+1)); done; echo TRUNCATED=$n', 120)
        after = df_summary(phone.out('df -k /private/var', 20))
    count = re.search(r'TRUNCATED=(\d+)', out)
    say(f'{count.group(1) if count else "?"} cache files emptied. Before: {before}. After: {after}.', 'success')
    return {'before': before, 'after': after}


# ------------------------------------------------------------------------------------------------------- bbfs-capture

BASEBAND_VOLUME = '/dev/disk1s4'
BBFS_MOUNT = '/mnt4'
EFS_SIZE = 1 << 20


def bbfs_capture(project: Project, port=2222, pin=False, ask=input) -> dict:
    """Read-only copy of the phone's own modem file system (Baseband Data, disk1s4: bbfs/efs1.bin) on the iOS 16 SSH
    ramdisk, read twice and compared, for a fresh install after a restore (78-baseband-plan.md sections 10 and 32). Only
    `mount_apfs -o ro`, reads and `umount`; the container checkpoint must be unchanged afterwards. The pin
    (bbfs-baseline.json) is not changed: the result says how to update it."""
    import json as _json
    from .ios17_tests import RESEARCH, container_xids, require_ios16_ramdisk, sha256
    out_root = RESEARCH if RESEARCH.is_dir() else tests_dir(project)
    folder = out_root / f'{time.strftime("%Y-%m-%d")}-baseband-data-{stamp()}'
    with connect(project, port, clear_leftover=False):
        phone = Phone(project, port)
        require_ios16_ramdisk(phone)
        mounted = phone.out('mount', 30)
        require(not re.search(r'^/dev/disk\d+s\d+ on ', mounted, re.M) and f' on {BBFS_MOUNT} ' not in mounted,
                'A storage volume (or /mnt4) is already mounted; stopped before mounting anything.\n' + mounted.strip())
        name = phone.out(f'{APFS_UTIL} -p {BASEBAND_VOLUME}', 30).strip()
        require(name == 'Baseband Data', f'{BASEBAND_VOLUME} is not the Baseband Data volume ({name!r}); stopped.')
        before = container_xids(phone)
        phone.out(f'mkdir -p {BBFS_MOUNT}', 20)
        phone.out(f'mount_apfs -o ro {BASEBAND_VOLUME} {BBFS_MOUNT} 2>&1', 60)
        try:
            line = next((l for l in phone.out('mount', 30).splitlines() if f' on {BBFS_MOUNT} ' in l), '')
            require(line.startswith(BASEBAND_VOLUME + ' ') and 'read-only' in line,
                    f'Baseband Data is not mounted read-only ({line or "not mounted"}); stopped.')
            listing = phone.out(f'ls -laR {BBFS_MOUNT}/bbfs', 30)
            folder.mkdir(parents=True)
            phone.pull(f'{BBFS_MOUNT}/bbfs/efs1.bin', folder / 'efs1.bin')
            second = phone.read_bytes(f'dd if={BBFS_MOUNT}/bbfs/efs1.bin bs=1048576 2>/dev/null')
        finally:
            phone.out(f'umount {BBFS_MOUNT}', 30)
        after = container_xids(phone)
    data = (folder / 'efs1.bin').read_bytes()
    require(data == second, 'The two reads of efs1.bin differ; stopped (both kept).')
    require(len(data) == EFS_SIZE and data[0x28:0x2f] == b'IMGEFS1', 'efs1.bin is not a 1 MiB IMGEFS1 image; stopped.')
    require(before == after, f'The container checkpoint changed during a read-only copy ({before} -> {after}).')
    digest = sha256(folder / 'efs1.bin')
    (folder / 'listing.txt').write_text(listing)
    record = {'sha256': digest, 'size': len(data), 'container': after, 'at': time.strftime('%Y-%m-%dT%H:%M:%S')}
    (folder / 'capture.json').write_text(_json.dumps(record, indent=2) + '\n')
    for path in folder.iterdir():
        path.chmod(0o600)
    pin_file = project.root / 'profiles/targets' / f'{project.target.split("-")[0]}-21H461' / 'bbfs-baseline.json'
    pinned = _json.loads(pin_file.read_text()).get('sha256') if pin_file.is_file() else None
    say(f'Modem file system copied read-only: sha256 {digest[:12]}…, read twice and matched, container unchanged. '
        f'Saved in {folder}.', 'success')
    if pinned and pinned != digest and not pin:
        say(f'It differs from the pinned copy ({pinned[:12]}…). After a restore, run bbfs-capture --pin to serve this one '
            '(then install17 patches); the old copy is kept.', 'warning')
    elif pin and pinned != digest:
        require(folder.parent == RESEARCH and pin_file.is_file(), 'The pin needs the private research folder and the profile.')
        confirm_action(f'Point the modem file-system pin at this copy ({digest[:12]}…; was {(pinned or "none")[:12]}…)? Only '
                       'after a restore: the modem file system on the phone was rewritten by the restore. The old copy and '
                       'its pin note are kept.', 'NEW MODEM BASELINE', ask=ask)
        spec = _json.loads(pin_file.read_text())
        spec.setdefault('previous', []).append({'file': spec.get('file'), 'sha256': spec.get('sha256')})
        spec.update({'file': f'{folder.name}/efs1.bin', 'sha256': digest, 'size': len(data)})
        pin_file.write_text(_json.dumps(spec, indent=2) + '\n')
        say(f'Modem file-system pin updated ({pin_file.name}); run install17 patches to install it.', 'success')
    return record



# ---------------------------------------------------------------------------------------------- baseband-fw-capture

PREBOOT_MOUNT = '/mnt6'


def baseband_fw_capture(project: Project, port=2222, pin=False, ask=input) -> dict:
    """Read-only copy of the phone's own personalized modem firmware (Mav13, flashless: loaded into the modem at every
    boot) from its Preboot volume, on the iOS 16 SSH ramdisk, for a fresh install after a restore (basebandfw17,
    78-baseband-plan.md M8). Finds the Preboot volume by name, mounts it read-only, takes the one boot-hash folder that
    holds usr/local/standalone/firmware/Baseband/Mav13, reads the 11 files twice and compares; only `mount_apfs -o ro`,
    reads and `umount`, and the container checkpoint must be unchanged. --pin (asks) points baseband-fw.json at the copy;
    its install folder is named after the iOS 17 boot's ticket (basebandfw17.ios17_boot_hash), not the Preboot folder
    it was read from (the old pin is kept under 'previous'); install17 baseband-fw then installs it."""
    import json as _json
    from .basebandfw17 import NAMES, PIN, boot_hash_of, folder_for, ios17_boot_hash
    from .img4 import PREBOOT_HASH_RE
    from .ios17_tests import RESEARCH, container_xids, require_ios16_ramdisk, sha256
    out_root = RESEARCH if RESEARCH.is_dir() else tests_dir(project)
    folder = out_root / f'{time.strftime("%Y-%m-%d")}-baseband-fw-{stamp()}'
    inner = 'usr/local/standalone/firmware/Baseband/Mav13'
    with connect(project, port, clear_leftover=False):
        phone = Phone(project, port)
        require_ios16_ramdisk(phone)
        mounted = phone.out('mount', 30)
        require(not re.search(r'^/dev/disk\d+s\d+ on ', mounted, re.M) and f' on {PREBOOT_MOUNT} ' not in mounted,
                'A storage volume (or /mnt6) is already mounted; stopped before mounting anything.\n' + mounted.strip())
        names = {i: phone.out(f'{APFS_UTIL} -p /dev/disk1s{i} 2>/dev/null', 20).strip() for i in range(1, 13)}
        preboot = [f'/dev/disk1s{i}' for i, n in names.items() if n == 'Preboot']
        require(len(preboot) == 1, f'Expected exactly one volume named Preboot, found {preboot}; stopped.')
        volume = preboot[0]
        before = container_xids(phone)
        phone.out(f'mkdir -p {PREBOOT_MOUNT}', 20)
        phone.out(f'mount_apfs -o ro {volume} {PREBOOT_MOUNT} 2>&1', 60)
        try:
            line = next((l for l in phone.out('mount', 30).splitlines() if f' on {PREBOOT_MOUNT} ' in l), '')
            require(line.startswith(volume + ' ') and 'read-only' in line,
                    f'Preboot is not mounted read-only ({line or "not mounted"}); stopped.')
            found = phone.out(f'for d in {PREBOOT_MOUNT}/*; do [ -d "$d/{inner}" ] && echo "${{d##*/}}"; done', 30).split()
            hashes = [h for h in found if re.fullmatch(PREBOOT_HASH_RE, h)]
            require(len(hashes) == 1 and hashes == found,
                    f'Expected exactly one Preboot boot-hash folder with the Mav13 firmware, found {found}; stopped.')
            preboot_hash = hashes[0].upper()
            source = f'{PREBOOT_MOUNT}/{hashes[0]}/{inner}'
            listing = phone.out(f'ls -la {source}', 30)
            present = set(phone.out(f'ls {source}', 30).split())
            require(present == NAMES, f'The Mav13 folder does not hold exactly the 11 expected files: {sorted(present)}')
            (folder / 'Mav13').mkdir(parents=True)
            seconds = {}
            for name in sorted(NAMES):
                phone.pull(f'{source}/{name}', folder / 'Mav13' / name)
                seconds[name] = phone.read_bytes(f'cat {source}/{name}')
        finally:
            phone.out(f'umount {PREBOOT_MOUNT}', 30)
        after = container_xids(phone)
    require(before == after, f'The container checkpoint changed during a read-only copy ({before} -> {after}).')
    files = []
    for name in sorted(NAMES):
        path = folder / 'Mav13' / name
        data = path.read_bytes()
        require(data == seconds[name] and len(data) > 0, f'The two reads of {name} differ (or it is empty); stopped.')
        files.append({'name': name, 'sha256': sha256(path), 'size': len(data)})
        path.chmod(0o600)
    boot_hash = ios17_boot_hash(project)
    record = {'preboot_hash': preboot_hash, 'boot_hash': boot_hash, 'files': files, 'container': after,
              'at': time.strftime('%Y-%m-%dT%H:%M:%S')}
    (folder / 'listing.txt').write_text(listing)
    (folder / 'capture.json').write_text(_json.dumps(record, indent=2) + '\n')
    for path in (folder / 'listing.txt', folder / 'capture.json'):
        path.chmod(0o600)
    say(f'Modem firmware copied read-only: 11 files from Preboot folder {preboot_hash[:8]}…, each read twice and matched, '
        f'container unchanged; the iOS 17 boot looks for it under {boot_hash[:8]}…. Saved in {folder}.', 'success')
    pin_file = project.root / 'profiles/targets' / f'{project.target.split("-")[0]}-21H461' / PIN
    spec = _json.loads(pin_file.read_text()) if pin_file.is_file() else None
    same = bool(spec) and spec.get('folder') == folder_for(boot_hash) and \
        sorted((f['name'], f['sha256']) for f in spec.get('files', [])) == sorted((f['name'], f['sha256']) for f in files)
    if same:
        say('It matches the pinned modem firmware; nothing to change.', 'success')
    elif not pin:
        say('It differs from the pinned modem firmware. After a restore, run baseband-fw-capture --pin to use this one '
            '(then install17 baseband-fw); the old copy is kept.', 'warning')
    else:
        require(folder.parent == RESEARCH and spec is not None, 'The pin needs the private research folder and the profile.')
        old = spec.get('folder', '')
        confirm_action(f'Point the modem firmware pin at this copy (install folder {boot_hash[:8]}…; was '
                       f'{(old.split("/")[3] if old.count("/") > 3 else "none")[:8]}…)? Only after a restore: the restore '
                       're-personalized the firmware. The old copy and its pin are kept.', 'NEW MODEM FIRMWARE BASELINE',
                       ask=ask)
        spec.setdefault('previous', []).append({'folder': spec.get('folder'), 'source': spec.get('source'),
                                                'files': spec.get('files')})
        spec.update({'folder': folder_for(boot_hash), 'source': f'{folder.name}/Mav13', 'files': files,
                     'preboot_folder': preboot_hash})
        boot_hash_of(spec['folder'])
        pin_file.write_text(_json.dumps(spec, indent=2) + '\n')
        say(f'Modem firmware pin updated ({pin_file.name}); install17 baseband-fw installs it.', 'success')
    return record


# ------------------------------------------------------------------------------------------------------------ fdr-bind

FDRBIND_COPY = '/private/var/plusra1n-fdrbind'
FACTORY_DEST = '/System/Library/Caches/com.apple.factorydata'


def fdrbind_binary(project: Project):
    """The pinned fdrbind build (private research folder or tools/ios17-tests/fdrbind), or None."""
    from .ios17_tests import RESEARCH, cdhash_of, storage_test_programs
    programs = storage_test_programs(project)
    for candidate in (RESEARCH / 'tools/fdrbind/fdrbind', project.root / 'tools/ios17-tests/fdrbind/fdrbind'):
        if candidate.is_file() and cdhash_of(candidate) in programs:
            return candidate
    return None


def fdr_bind(project: Project, port=DIAG_PORT) -> dict:
    """78-baseband-plan.md section 35: give iOS 17 the phone's own factory data the way iOS's mount phase does: the
    Hardware volume read-only at /private/var/hardware (hardware-ro), then fdrbind's one read-only bindfs mount of its
    FactoryData/System/Library/Caches/com.apple.factorydata onto /System/Library/Caches/com.apple.factorydata, the only
    place libamsupport (AMFDRDataLocalCopy) reads. RAM only: the helper goes into the RAM /private/var; nothing is
    written to the phone's storage. Then restart CommCenter (commcenter-restart) so the modem is set up with it."""
    from .ios17_tests import sha256
    binary = fdrbind_binary(project)
    require(binary is not None, 'fdrbind is missing or not a test program this boot trusts (storage-test-cdhashes.json). '
            'Build tools/ios17-tests/fdrbind, keep its pin enabled and rebuild the boot (build ios17 --replace) first.')
    hardware_ro(project, port=port)
    with _phone(project, port):
        phone = Phone(project, port)
        _wait_ios17(phone)
        _require_ram_var(phone)
        phone.push(binary, f'cat > {FDRBIND_COPY} && chmod 755 {FDRBIND_COPY}')
        require(phone.remote_sha256(FDRBIND_COPY) == sha256(binary), 'The fdrbind copy on the phone differs.')
        rc, out = phone.sh(f'{FDRBIND_COPY} 2>&1', 60)
        names = phone.out(f'ls {FACTORY_DEST} 2>/dev/null', 20).split()
    kinds = sorted({n.split('-', 1)[0] for n in names})
    say(redact(out.strip()), 'success' if rc == 0 else 'error')
    require(rc == 0, 'The factory-data bind mount did not succeed (see the line above).')
    say(f'Factory data now visible at {FACTORY_DEST}: {", ".join(kinds) or "nothing"}. Next: restart CommCenter so the '
        'modem is set up with it, then run diag.', 'success' if 'bbcl' in kinds else 'warning')
    return {'records': kinds}


# ------------------------------------------------------------------------------------------- bbfs-save / bbfs-serve

RAM_EFS = '/private/var/wireless/baseband_data/bbfs/efs1.bin'
DEFAULTED_EFS = {'0649980e5592f9fb39736d60c7109700bedec02c1a39c3af34512875eeb88e21'}   # 2026-12-12: no IMEI/MEID (78 s31)


def _efs_root(project: Project) -> Path:
    from .ios17_tests import RESEARCH
    return (RESEARCH if RESEARCH.is_dir() else tests_dir(project)) / 'efs-saves'


def _identity_now(phone: Phone):
    try:
        return identity_summary(plistlib.loads(phone.read_bytes(f'cat {NOBACKUP_PREFS}', 60)))
    except Exception:
        return None


def bbfs_save(project: Project, port=DIAG_PORT) -> dict:
    """78-baseband-plan.md sections 31-35: keep what the modem saved this boot. A stock iPhone writes every modem sync to
    Baseband Data; our boots serve a RAM copy and lose it at power-off, so the modem is fed an old image next time. This
    copies the RAM bbfs/efs1.bin to the Mac (read twice, must match) with whether the modem had its IMEI at that moment.
    Read-only on the phone."""
    import json as _json
    from .ios17_tests import sha256
    root = _efs_root(project)
    root.mkdir(parents=True, exist_ok=True)
    with _phone(project, port):
        phone = Phone(project, port)
        _wait_ios17(phone)
        first = phone.read_bytes(f'cat {RAM_EFS}', 120)
        second = phone.read_bytes(f'cat {RAM_EFS}', 120)
        identity = _identity_now(phone)
        boot = phone.out('sysctl -n kern.boottime', 20).strip()
    require(first == second, 'The two reads of the RAM efs1.bin differ (the modem was syncing); try again.')
    require(len(first) == EFS_SIZE and first[0x28:0x2f] == b'IMGEFS1', 'The RAM efs1.bin is not a 1 MiB IMGEFS1 image.')
    imei = bool(identity and identity['imei_present'])
    path = root / f'efs1-{stamp()}-{"imei" if imei else "noimei"}.bin'
    path.write_bytes(first)
    path.chmod(0o600)
    digest = sha256(path)
    record = {'sha256': digest, 'imei_present': imei, 'identity': identity, 'boot': boot,
              'at': time.strftime('%Y-%m-%dT%H:%M:%S')}
    path.with_suffix('.json').write_text(_json.dumps(record, indent=2) + '\n')
    say(f'Modem file system saved: {path.name} (sha256 {digest[:12]}…, IMEI {"present" if imei else "MISSING"} when saved).',
        'success' if imei else 'warning')
    return record


def newest_imei_save(project: Project):
    """The newest image saved by bbfs-save while the IMEI was present, or None."""
    import json as _json
    root = _efs_root(project)
    good = []
    for record in sorted(root.glob('efs1-*-imei.json')):
        try:
            if _json.loads(record.read_text()).get('imei_present') is True and record.with_suffix('.bin').is_file():
                good.append(record.with_suffix('.bin'))
        except ValueError:
            continue
    return good[-1] if good else None


def bbfs_serve(project: Project, efs: Path = None, port=DIAG_PORT, ask=input) -> dict:
    """Feed the modem a saved file system (from bbfs-save) on this boot: write it over the RAM bbfs/efs1.bin (RAM only;
    owner and mode kept), then restart CommCenter so the modem is power-cycled and loads it. Only images saved while the
    IMEI was present; never the known defaulted image."""
    import json as _json
    from .ios17_tests import sha256
    if efs is None:
        efs = newest_imei_save(project)
        require(efs is not None, 'No modem file system saved with the IMEI present yet (bbfs-save on a boot where diag '
                'shows the IMEI).')
    efs = Path(efs)
    require(efs.is_file() and efs.with_suffix('.json').is_file(), f'{efs} is not a saved image (bbfs-save) with its record.')
    record = _json.loads(efs.with_suffix('.json').read_text())
    digest = sha256(efs)
    require(digest == record.get('sha256'), 'The saved image does not match its record.')
    require(digest not in DEFAULTED_EFS, 'That is the known defaulted image (no IMEI/MEID); refusing.')
    require(record.get('imei_present') is True, 'That image was saved while the modem had no IMEI; refusing to serve it.')
    data = efs.read_bytes()
    require(len(data) == EFS_SIZE and data[0x28:0x2f] == b'IMGEFS1', 'Not a 1 MiB IMGEFS1 image.')
    confirm_action(f'Serve the saved modem file system {efs.name} ({digest[:12]}…) on this boot: it replaces the RAM copy '
                   'and CommCenter is restarted so the modem loads it. RAM only; nothing on the phone\'s storage changes.',
                   'SERVE MODEM FILE SYSTEM', ask=ask)
    with _phone(project, port):
        phone = Phone(project, port)
        _wait_ios17(phone)
        _require_ram_var(phone)
        phone.push(efs, f'cat > {RAM_EFS}')
        require(phone.remote_sha256(RAM_EFS) == digest, 'The served copy on the phone differs.')
    commcenter_restart(project, port=port, ask=lambda prompt: 'RESTART COMMCENTER')
    say('Served. Give the modem ~30 s, then run diag (IMEI present?).', 'success')
    return {'served': digest}



# ------------------------------------------------------------------------------------------------------ modem-identity

def modem_identity(project: Project, port=DIAG_PORT, ask=input, wait=120) -> dict:
    """78-baseband-plan.md sections 35-36, the recipe that gave the modem its IMEI back (2026-12-12): give iOS its
    factory data (fdr-bind: read-only bind, as iOS's mount phase does), restart CommCenter (asks) so the modem is set up
    with it, wait for the IMEI, then save the modem's file system to the Mac (bbfs-save). RAM only on the phone;
    nothing is written to its storage. Since install17 patches put the bind into earlyboot (2026-12-12, 3:00 PM ET) the
    IMEI is normally there from the start: then nothing is restarted and only the file system is saved."""
    with _phone(project, port):
        phone = Phone(project, port)
        _wait_ios17(phone)
        early = _identity_now(phone)
    if early and early['imei_present']:
        say('Modem identity already present (factory data bound at boot); no restart needed.', 'success')
        saved = bbfs_save(project, port=port)
        say('Ready for activation on the phone (Setup). Keep tapping the screen: on this port a slept screen does not '
            'wake.', 'success')
        return {'imei_present': True, 'identity': early, 'saved': saved['sha256'], 'restarted': False}
    fdr_bind(project, port=port)
    commcenter_restart(project, port=port, ask=ask)
    identity = None
    deadline = time.monotonic() + wait
    with _phone(project, port):
        phone = Phone(project, port)
        while time.monotonic() < deadline:
            time.sleep(10)
            identity = _identity_now(phone)
            if identity and identity['imei_present']:
                break
    if not (identity and identity['imei_present']):
        say(f'No IMEI after {wait} s (modem identity: {identity or "prefs not readable"}). Run Check phone; the '
            'factory data may be missing or the modem file system defaulted.', 'error')
        return {'imei_present': False, 'identity': identity}
    say(f"Modem identity: IMEI present, MEID {'present' if identity['meid_present'] else 'missing'}, IMEI SVN "
        f"{'present' if identity['imei_svn_present'] else 'missing'}.", 'success')
    saved = bbfs_save(project, port=port)
    say('Ready for activation on the phone (Setup). Keep tapping the screen: on this port a slept screen does not wake.',
        'success')
    return {'imei_present': True, 'identity': identity, 'saved': saved['sha256'], 'restarted': True}
