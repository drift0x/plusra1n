"""Install the iOS 16.1 builds of Apple's removable apps on a phone that kept its iOS 15.8.8 Data volume.

Why (PORTING_NOTES 2026-11-30 "Removable Apple apps crash at launch"): Tips, Stocks, Calendar, Weather, Notes, Mail
and the rest live on Data (/private/var/containers/Bundle/Application). On a real update, iOS puts the new builds in
/private/var/staged_system_apps and the SystemAppMigrator installs them at the first boot of the new OS. Our install
left that folder empty, so the first 16.1 boot migrated (LastSystemVersion 19H422 → 20B82) without new apps and the
iOS 15 builds stayed; they now crash at launch with dyld "Symbol not found" against the 16.1 frameworks.

What this does, over the FULL SYSTEM's SSH (iOS booted and unlocked, so the passcode-protected Data is open):
1. Streams the 16.1 staged apps from the install image (root.dmg, mounted read-only on the Mac) into
   /private/var/staged_system_apps, owners and modes as in the image (mobile:staff).
2. Backs up /private/var/mobile/Library/Preferences/com.apple.migration.plist (…plusra1n-bak) and sets its
   LastSystemVersion back to the previous build (19H422), so the next boot runs the data migration again, which is
   what a real 15.8.8 → 16.1 update does, and the SystemAppMigrator installs the staged apps over the old ones (app
   data containers are kept).
The phone then needs a normal reboot (tethered: DFU + boot ios16). Nothing on the system volume changes.
"""

from __future__ import annotations

import io
import plistlib
import subprocess
import tarfile
import time
from contextlib import contextmanager
from pathlib import Path

from .confirm import confirm_action
from .console import say
from .core import Project, require

STAGED = '/private/var/staged_system_apps'
MIGRATION = '/private/var/mobile/Library/Preferences/com.apple.migration.plist'
BACKUP_NAME = 'com.apple.migration.plist.plusra1n-bak'
PREVIOUS_BUILD = '19H422'          # the stock iOS 15.8.8 this phone was installed from
TARGET_BUILD = '20B82'  # default/fallback for pure helpers; install path uses project.profile
SYSTEM_PORT = 2322                 # local port forwarded to the full system's SSH (device port 22)


@contextmanager
def mounted_image(project: Project):
    from .install_media import media_folder
    image = media_folder(project) / 'root.dmg'
    require(image.is_file(), 'The install image root.dmg is missing (prepare-install).')
    attach = subprocess.run(['hdiutil', 'attach', '-readonly', '-nobrowse', '-noverify', '-noautoopen', str(image)],
                            capture_output=True, text=True, timeout=300)
    require(attach.returncode == 0, 'Could not mount root.dmg read-only.')
    volumes = [line.split('\t')[-1].strip() for line in attach.stdout.splitlines() if '/Volumes/' in line]
    require(bool(volumes), 'root.dmg mounted without a volume; eject it in Finder and try again.')
    mount = volumes[-1]
    try:
        yield Path(mount)
    finally:
        subprocess.run(['hdiutil', 'detach', mount, '-quiet'], timeout=120)


def staged_apps(root: Path) -> list[str]:
    folder = root / STAGED.lstrip('/')
    require(folder.is_dir(), 'The install image has no private/var/staged_system_apps.')
    apps = sorted(p.name for p in folder.iterdir() if p.suffix == '.app' and p.is_dir() and not p.is_symlink())
    require(apps, 'The install image has no staged system apps.')
    return apps


def apps_tar(root: Path, destination: Path) -> int:
    """GNU tar of the staged .app folders with the image's numeric owners/modes; no macOS metadata. Returns bytes."""
    folder = root / STAGED.lstrip('/')
    with tarfile.open(destination, 'w', format=tarfile.GNU_FORMAT) as archive:
        for app in staged_apps(root):
            archive.add(folder / app, arcname=app, recursive=True)
    return destination.stat().st_size


def edited_migration(original: bytes, previous=PREVIOUS_BUILD, target=TARGET_BUILD) -> bytes:
    """The migration plist with LastSystemVersion set back to the previous build. Pure; refuses anything unexpected."""
    data = plistlib.loads(original)
    require(isinstance(data, dict), 'com.apple.migration.plist is not a dictionary.')
    require(data.get('LastSystemVersion') in (target, previous),
            f"Unexpected LastSystemVersion {data.get('LastSystemVersion')!r}; stopping.")
    data['LastSystemVersion'] = previous
    return plistlib.dumps(data, fmt=plistlib.FMT_BINARY)


def file_tar(entries: list[tuple[str, bytes]], uid=501, gid=501, mode=0o600) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode='w', format=tarfile.GNU_FORMAT) as archive:
        for name, data in entries:
            info = tarfile.TarInfo(name)
            info.size, info.uid, info.gid, info.mode, info.mtime = len(data), uid, gid, mode, int(time.time())
            info.uname, info.gname = 'mobile', 'mobile'
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


class SystemSSH:
    """root SSH to the booted full system through iproxy (device port 22)."""

    def __init__(self, project: Project, port=SYSTEM_PORT):
        self.project, self.port = project, port

    def command(self, remote: str):
        from .device import ssh_options
        # Same options as the ramdisk SSH: keep-alives make a pulled cable fail in ~10 s instead of hanging until
        # the timeout, and password-only auth avoids "Too many authentication failures" from agent keys.
        return [self.project.tool('sshpass'), '-e', 'ssh', *ssh_options(), '-p', str(self.port), 'root@127.0.0.1',
                'export PATH=/usr/bin:/bin:/usr/sbin:/sbin; ' + remote]

    def run(self, remote: str, *, stdin=None, timeout=120) -> bytes:
        import os
        env = dict(os.environ, SSHPASS='alpine')
        result = subprocess.run(self.command(remote), input=stdin if isinstance(stdin, bytes) else None,
                                stdin=None if isinstance(stdin, bytes) or stdin is None else stdin,
                                capture_output=True, env=env, timeout=timeout)
        require(result.returncode == 0, f'Phone command failed ({result.returncode}): {result.stderr.decode(errors="replace").strip()[:300]}')
        return result.stdout


@contextmanager
def system_forward(project: Project, port=SYSTEM_PORT):
    import socket
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=0.3):
            yield
            return
    except OSError:
        pass
    process = subprocess.Popen([project.tool('iproxy'), str(port), '22'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(1.5)
        yield
    finally:
        process.terminate()


def verify_full_system(ssh: SystemSSH, project: Project) -> str:
    """The booted full system of this target: root on disk1s8 and the target's build. Returns that build."""
    mounts = ssh.run('mount').decode()
    require(any(line.startswith('/dev/disk1s8 on / ') for line in mounts.splitlines()),
            f'The phone is not running the installed iOS {project.profile["target"]["version"]} system (root is not disk1s8). '
            f'Boot "iOS {project.profile["target"]["version"]} Full system" and unlock it, then try again. Nothing was changed.')
    version = plistlib.loads(ssh.run('cat /System/Library/CoreServices/SystemVersion.plist'))
    target_build = project.profile['target']['build']
    require(version.get('ProductBuildVersion') == target_build,
            f'The phone runs {version.get("ProductBuildVersion")}, not {target_build}.')
    return target_build


def stage_system_apps(project: Project):
    with system_forward(project), mounted_image(project) as root:
        ssh = SystemSSH(project)
        target_build = verify_full_system(ssh, project)
        apps = staged_apps(root)
        present = [name for name in ssh.run(f'ls {STAGED}').decode().split('\n') if name.strip()]
        require(set(present) <= set(apps), f'{STAGED} holds unexpected items {sorted(set(present) - set(apps))}; stopping.')
        original = ssh.run(f'cat {MIGRATION}')
        edited = edited_migration(original, target=target_build)
        has_backup = BACKUP_NAME in ssh.run('ls /private/var/mobile/Library/Preferences').decode().split()
        say(f'Plan: copy {len(apps)} iOS {project.profile["target"]["version"]} apps ({", ".join(a[:-4] for a in apps)}) into {STAGED}; set '
            f'LastSystemVersion {plistlib.loads(original).get("LastSystemVersion")} → {PREVIOUS_BUILD} (backup {BACKUP_NAME}). '
            'Then reboot the phone so iOS installs them. Your app data is kept.', 'warning')
        confirm_action(f'Copy the iOS {project.profile["target"]["version"]} apps to the phone and re-run the update migration at the next boot.', 'STAGE SYSTEM APPS')
        work = project.work / 'system-apps'
        work.mkdir(parents=True, exist_ok=True)
        archive = work / 'staged_system_apps.tar'
        size = apps_tar(root, archive)
        say(f'Uploading {size // (1024 * 1024)} MB of apps…')
        with archive.open('rb') as stream:
            ssh.run(f'tar -x -p -f - -C {STAGED}', stdin=stream, timeout=1800)
        archive.unlink(missing_ok=True)
        landed = [name for name in ssh.run(f'ls {STAGED}').decode().split('\n') if name.strip()]
        require(sorted(landed) == apps, f'Only {len(landed)} of {len(apps)} apps landed in {STAGED}.')
        entries = ([] if has_backup else [(BACKUP_NAME, original)]) + [('com.apple.migration.plist', edited)]
        ssh.run('tar -x -p -f - -C /private/var/mobile/Library/Preferences', stdin=file_tar(entries))
        check = plistlib.loads(ssh.run(f'cat {MIGRATION}'))
        require(check.get('LastSystemVersion') == PREVIOUS_BUILD, 'The migration plist was not updated.')
    project.record('system-apps-staged', {'apps': apps, 'previous_build': PREVIOUS_BUILD, 'backup': BACKUP_NAME})
    say(f'{len(apps)} iOS {project.profile["target"]["version"]} apps staged and the update migration is armed. Reboot the phone now (DFU, then Boot '
        f'"iOS {project.profile["target"]["version"]} Full system"); the first boot takes a little longer while the apps install.', 'success')
