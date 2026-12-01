"""Boot logger for the ported full system (diagnostics for a boot that shows nothing and never reaches USB).

`bootlog install` (in the 16.1 SSHRD) puts tools/statfs/plusra1n-bootlog.c, built for arm64 and ad-hoc signed, at
/usr/local/bin/plusra1n-bootlog on disk1s8 and points the existing launchd job com.plusra1n.ssh1.capture at it by
replacing only its shell script (/usr/local/libexec/ssh1/capture.sh; the original is kept as capture.sh.bak). The
signed launchd cache is not touched. `bootlog remove` puts the original script back. `bootlog fetch` (in the SSHRD,
after a full-system boot attempt) copies /plusra1n-bootlog from Preboot to work/targets/<t>/diagnostics/."""

import hashlib
import shlex
import shutil
import tempfile
import time
from pathlib import Path

from .console import say
from .core import Project, require
from .install import TARGET, mounts, verify_ramdisk, verify_target

SCRIPT = 'usr/local/libexec/ssh1/capture.sh'
BINARY = 'usr/local/bin/plusra1n-bootlog'
PREBOOT, PREBOOT_MOUNT = '/dev/disk1s6', '/mnt6'


def original_script_sha256(project: Project) -> str:
    """The SSH2 capture.sh exactly as the with-ssh patch archive installed it."""
    import json
    record = json.loads((project.work / 'install-patches/patches.json').read_text())
    rows = [row for row in record['variants']['with-ssh']['files'] if row['path'] == SCRIPT]
    require(len(rows) == 1, 'The with-ssh patch manifest has no capture.sh.')
    return rows[0]['sha256']


def build_binary(project: Project, work: Path) -> Path:
    from .sshrd import install_statfs_helper
    destination = work / 'plusra1n-bootlog'
    install_statfs_helper(project, work / 'build', destination, name='plusra1n-bootlog')
    return destination


def install_bootlog(project: Project, ssh):
    verify_target(project, ssh)                           # SSHRD, this phone, the recorded installation, /mnt8 mounted
    script, backup = f'{TARGET}/{SCRIPT}', f'{TARGET}/{SCRIPT}.bak'
    ours = (project.root / 'resources/bootlog/capture.sh').read_bytes()
    current = ssh.script(f'[ -f {script} ] && /bin/cat {script} || true\n')
    if current.encode() != ours:
        require(hashlib.sha256(current.encode()).hexdigest() == original_script_sha256(project),
                'capture.sh is neither the installed SSH2 original nor the boot logger; refusing to replace it.')
        require(ssh.run(f'[ -e {backup} ] && echo EXISTS || true').strip() == '', 'capture.sh.bak already exists; refusing to overwrite it.')
        ssh.run(f'/bin/mv {script} {backup}')
    with tempfile.TemporaryDirectory(prefix='bootlog-', dir=project.work) as temp:
        work = Path(temp); (work / 'build').mkdir()
        binary = build_binary(project, work)
        local_script = work / 'capture.sh'; local_script.write_bytes(ours)
        ssh.upload(binary, f'{TARGET}/{BINARY}')
        ssh.upload(local_script, script)
    ssh.script(f'chmod 755 {TARGET}/{BINARY} {script}\nchown 0:0 {TARGET}/{BINARY} {script}\nsync\n')
    require(ssh.script(f'/bin/cat {script}\n').encode() == ours, 'The boot logger script did not land intact.')
    project.record('bootlog', {'installed': True, 'script': SCRIPT, 'binary': BINARY, 'backup': SCRIPT + '.bak'})
    say('Boot logger installed (launchd job com.plusra1n.ssh1.capture now runs plusra1n-bootlog; cache unchanged). '
        'Boot full iOS, wait ~10 min, then DFU, boot the SSHRD and run: bootlog fetch', 'success')


def remove_bootlog(project: Project, ssh):
    verify_target(project, ssh)
    script, backup = f'{TARGET}/{SCRIPT}', f'{TARGET}/{SCRIPT}.bak'
    require(ssh.run(f'[ -f {backup} ] && echo YES || true').strip() == 'YES', 'No capture.sh.bak to restore.')
    ssh.script(f'/bin/mv {backup} {script}\n/bin/rm -f {TARGET}/{BINARY}\nsync\n')
    require(hashlib.sha256(ssh.script(f'/bin/cat {script}\n').encode()).hexdigest() == original_script_sha256(project),
            'Restored capture.sh does not match the original.')
    project.record('bootlog', {'installed': False})
    say('Boot logger removed; the original SSH2 capture.sh is back.', 'success')


def fetch_bootlog(project: Project, ssh) -> Path:
    verify_ramdisk(project, ssh)
    rows = mounts(ssh.run('/sbin/mount'))
    mounted_here = (PREBOOT, PREBOOT_MOUNT) not in rows
    if mounted_here:
        require(not any(path == PREBOOT_MOUNT for _, path in rows), f'{PREBOOT_MOUNT} is occupied by another filesystem.')
        ssh.script(f'mkdir -p {PREBOOT_MOUNT}\n/sbin/mount_apfs -o ro {PREBOOT} {PREBOOT_MOUNT}\n')
    try:
        listing = ssh.run(f'ls -la {PREBOOT_MOUNT}/plusra1n-bootlog 2>&1 || true')
        say(listing.strip() or '(empty)', 'info')
        require('No such file' not in listing, 'No /plusra1n-bootlog on Preboot: the logger never ran during the full boot.')
        destination = project.work / 'diagnostics' / time.strftime('bootlog-%Y%m%d-%H%M%S')
        destination.mkdir(parents=True)
        ssh.transfer(f'root@127.0.0.1:{PREBOOT_MOUNT}/plusra1n-bootlog', destination, recursive=True)
    finally:
        if mounted_here:
            ssh.run(f'/sbin/umount {PREBOOT_MOUNT}')
    say(f'Boot log copied to {destination}', 'success')
    return destination
