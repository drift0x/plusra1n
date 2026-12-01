"""Collect fixed N66/D10 hardware resources from stock 15.8.8 (build 19H422).

Every file in stock-resources.json is byte-identical across devices for that IPSW
build (pinned SHA-256). Capture normally reads them from the mounted stock System
on /mnt1. When /mnt1 is an empty Plusra1nSystem placeholder from an earlier
install, the same files are recovered from, in order:

  1. A verified local stock-resources (or stock-d10) cache under work/
  2. The phone's existing Xystem volume (disk0s1s8 / disk1s8), mounted read-only
  3. The local 15.8.8 IPSW OS rootfs DMG via hdiutil, when free disk space allows
"""

from __future__ import annotations

import plistlib
import re
import shlex
import shutil
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

from .console import say
from .core import PortError, digest_file, load_json, publish_directory, require


def spec(project):
    data = load_json(project.profile_path('stock-resources.json'))
    require(data.get('schema') == 1 and data.get('build') == '19H422', 'Unexpected stock-resource profile.')
    for row in data['files']:
        path = PurePosixPath(row['path'])
        require(not path.is_absolute() and '..' not in path.parts, 'Invalid stock-resource path.')
    return data


def verify_stock(project, folder):
    data = spec(project)
    for row in data['files']:
        path = folder / row['path']
        require(path.is_file() and path.resolve().is_relative_to(folder.resolve()),
                f'Missing original D10 resource: {row["path"]}. Run capture in the 15.6 SSHRD.')
        require(path.stat().st_size == row['size'] and digest_file(path, ('sha256',))['sha256'] == row['sha256'],
                f'Original D10 resource differs from stock 15.8.8: {row["path"]}')
    return data


def stock_folder(project):
    require('stock-rootfs-resources' in project.read_state()['stages'],
            'Original D10 resources have not been collected. Run ./run.sh capture in the 15.6 SSHRD first.')
    stage = project.stage('stock-rootfs-resources')
    folder = project.root / stage['folder']
    require(folder.resolve().is_relative_to(project.work.resolve()), 'Stock-resource cache must remain inside this project.')
    identity = project.read_state()['stages'].get('device', {}).get('identity')
    if identity:
        require(stage.get('ecid') == identity['ECID'], 'Stock resources were captured for a different device.')
    require(stage.get('build') == '19H422', 'Stock resources are not from the supported 15.8.8 baseline.')
    verify_stock(project, folder)
    return folder


def _clear_tree(folder: Path) -> None:
    if not folder.exists():
        return
    for child in folder.iterdir():
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink()


def _copy_stock_files(source: Path, staging: Path, data: dict) -> None:
    for row in data['files']:
        src = source / row['path']
        require(src.is_file(), f'Missing stock resource in {source}: {row["path"]}')
        dst = staging / row['path']
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)


def iter_stock_cache_candidates(project):
    """Local folders that may already hold the pinned 19H422 hardware files."""
    seen: set[Path] = set()

    def consider(path: Path):
        if not path.is_dir():
            return
        resolved = path.resolve()
        if resolved in seen:
            return
        seen.add(resolved)
        yield path

    devices = project.work / 'devices'
    if devices.is_dir():
        for path in sorted(devices.glob('*/stock-resources')):
            yield from consider(path)
    yield from consider(project.work / 'rootfs-source' / 'inputs' / 'stock-d10')

    targets_root = project.root / 'work' / 'targets'
    if targets_root.is_dir():
        for path in sorted(targets_root.glob('*/devices/*/stock-resources')):
            yield from consider(path)
        for path in sorted(targets_root.glob('*/rootfs-source/inputs/stock-d10')):
            yield from consider(path)


def find_verified_stock_cache(project, *, exclude: Path | None = None) -> Path | None:
    """Return the first local cache that passes verify_stock (files are not per-device)."""
    exclude_resolved = exclude.resolve() if exclude is not None and exclude.exists() else None
    for candidate in iter_stock_cache_candidates(project):
        if exclude_resolved is not None and candidate.resolve() == exclude_resolved:
            continue
        try:
            verify_stock(project, candidate)
        except PortError:
            continue
        return candidate
    return None


def _volume_name(ssh, device: str) -> str:
    require(device.startswith('/dev/disk'), f'Unexpected APFS device: {device}')
    name = ssh.run('/System/Library/Filesystems/apfs.fs/apfs.util -p ' + device + ' || true').strip()
    if not name or any(ch.isspace() for ch in name) or '/' in name or len(name) > 64:
        return ''
    return name


def find_xystem_device(ssh) -> str | None:
    """Stock SSHRD names volumes disk0s1sN; the 16.1 installer SSHRD uses disk1sN."""
    for device in ('/dev/disk0s1s8', '/dev/disk1s8'):
        if _volume_name(ssh, device) == 'Xystem':
            return device
    return None


def copy_stock_from_xystem(project, ssh, staging: Path, data: dict) -> str:
    """Mount the existing Plusra1n Xystem read-only and copy the pinned hardware files."""
    device = find_xystem_device(ssh)
    require(device is not None, 'No Xystem volume (disk0s1s8 / disk1s8) is present on the phone.')
    mounted = []
    for line in ssh.run('/sbin/mount').splitlines():
        match = re.fullmatch(r'(\S+) on (.+?) \([^\n]*\)', line.strip())
        if match and match[2] == '/mnt8':
            mounted.append(match[1])
    require(not mounted or mounted == [device], '/mnt8 is occupied by another filesystem.')
    already = mounted == [device]
    if not already:
        ssh.script('[ ! -L /mnt8 ]\nmkdir -p /mnt8\n/sbin/mount_apfs -o ro ' + shlex.quote(device) + ' /mnt8\n')
    try:
        say(f'Collecting original hardware resources from phone Xystem ({device}) mounted read-only on /mnt8.')
        for relative in data['capture_directories']:
            target = staging / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            ssh.transfer('root@127.0.0.1:' + shlex.quote('/mnt8/' + relative), target.parent, recursive=True)
        for relative in data['capture_files']:
            target = staging / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            ssh.transfer('root@127.0.0.1:' + shlex.quote('/mnt8/' + relative), target)
    finally:
        if not already:
            ssh.run('/sbin/umount /mnt8')
    return device


def _stock_ipsw_and_os_member(project):
    """Locate a local 19H422 IPSW and the OS rootfs DMG member for this device model."""
    from .firmware import locate_sources, safe_member, select_identity

    located = locate_sources(project, allow_missing=True)
    preferred = []
    for source in project.sources:
        if source.get('build') != '19H422' or source['role'] not in located:
            continue
        rank = 0 if source['role'] in {'iphone7_bootstrap', 'iphone7_restore'} else 1
        preferred.append((rank, source, located[source['role']]))
    require(preferred, 'No local 15.8.8 / 19H422 IPSW was found under inputs/ipsw/.')
    preferred.sort(key=lambda row: row[0])
    source, archive_path = preferred[0][1], preferred[0][2]
    model = project.profile['device']['model']
    with zipfile.ZipFile(archive_path) as archive:
        manifest = plistlib.loads(archive.read('BuildManifest.plist'))
        identity = select_identity(manifest, model)
        entry = identity.get('Manifest', {}).get('OS')
        require(entry is not None and entry.get('Info', {}).get('Path'),
                f'BuildManifest for {model} has no OS rootfs in {archive_path.name}.')
        member = safe_member(entry['Info']['Path'])
        require(member in archive.namelist(), f'OS image {member} is missing from {archive_path.name}.')
        size = archive.getinfo(member).file_size
    return source, archive_path, member, size


def copy_stock_from_ipsw(project, staging: Path, data: dict) -> str:
    """Extract/mount the stock OS DMG from the local 15.8.8 IPSW and copy pinned files."""
    from .sshrd import attached

    source, archive_path, member, size = _stock_ipsw_and_os_member(project)
    free = shutil.disk_usage(project.work if project.work.exists() else project.root).free
    need = size + 512 * 1024**2
    require(free >= need,
            f'Not enough free space to extract the 15.8.8 OS rootfs from {archive_path.name}: '
            f'{free / 1024**3:.2f} GiB free, need about {need / 1024**3:.2f} GiB.')
    work = project.work / 'stock-resources-ipsw'
    work.mkdir(parents=True, exist_ok=True)
    extract_dir = Path(tempfile.mkdtemp(prefix='.os-dmg-', dir=work))
    mountpoint = work / 'mount-os'
    try:
        say(f'Extracting {member} from {archive_path.name} to read stock hardware resources '
            f'({size / 1024**3:.2f} GiB; temporary, removed afterwards).')
        with zipfile.ZipFile(archive_path) as archive:
            info = archive.getinfo(member)
            dmg = extract_dir / PurePosixPath(member).name
            with archive.open(info) as src, dmg.open('xb') as dst:
                shutil.copyfileobj(src, dst, 8 * 1024 * 1024)
            require(dmg.stat().st_size == info.file_size, f'Incomplete extraction of {member}.')
        with attached(project, dmg, mountpoint, readonly=True) as mount:
            say('Collecting original hardware resources from the mounted 15.8.8 IPSW rootfs.')
            _copy_stock_files(mount, staging, data)
        return f'{archive_path.name}:{member} ({source["role"]})'
    finally:
        if mountpoint.exists():
            try:
                project.run(['hdiutil', 'detach', mountpoint], timeout=90)
            except Exception:
                pass
        shutil.rmtree(extract_dir, ignore_errors=True)
        if mountpoint.exists():
            shutil.rmtree(mountpoint, ignore_errors=True)


def populate_stock_without_mnt1(project, ssh, staging: Path) -> str:
    """Fill staging with verified 19H422 hardware files when /mnt1 is not stock System."""
    data = spec(project)
    attempts: list[str] = []

    cached = find_verified_stock_cache(project, exclude=staging)
    if cached is not None:
        say(f'Reusing verified 15.8.8 / 19H422 hardware resources from {cached} '
            f'(byte-identical across devices; /mnt1 is Plusra1nSystem).')
        _copy_stock_files(cached, staging, data)
        return f'local cache:{cached}'
    attempts.append('no verified local stock-resources / stock-d10 cache under work/')

    try:
        device = copy_stock_from_xystem(project, ssh, staging, data)
        return f'xystem:{device}'
    except PortError as exc:
        _clear_tree(staging)
        attempts.append(f'phone Xystem: {exc}')

    try:
        label = copy_stock_from_ipsw(project, staging, data)
        return f'ipsw:{label}'
    except PortError as exc:
        _clear_tree(staging)
        attempts.append(f'15.8.8 IPSW rootfs: {exc}')

    require(False,
            'Original D10/N66 resources are not on /mnt1 (existing Plusra1n layout with Plusra1nSystem), '
            'and none of the fallbacks produced a verified 19H422 set:\n- ' + '\n- '.join(attempts))


def capture_stock(project, ssh, require_mnt1=True):
    """Collect fixed hardware resources from /mnt1, or from local/Xystem/IPSW fallbacks.

    require_mnt1=False is for an existing Plusra1n layout (empty Plusra1nSystem on disk0s1s1).
    Fresh stock 15.8.8 installs keep require_mnt1=True (default) and still read /mnt1 only.
    """
    identity = project.stage('device')['identity']
    folder = project.work / 'devices' / identity['ECID'] / 'stock-resources'
    source = 'mnt1'
    if folder.exists():
        verify_stock(project, folder)
        source = 'existing-folder'
    elif not require_mnt1:
        folder.parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix='.stock-resources-', dir=folder.parent))
        try:
            source = populate_stock_without_mnt1(project, ssh, staging)
            verify_stock(project, staging)
            publish_directory(staging, folder)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
    else:
        folder.parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix='.stock-resources-', dir=folder.parent))
        try:
            data = spec(project)
            say('Collecting original D10 audio, touch, camera and wireless resources from /mnt1.')
            for relative in data['capture_directories']:
                target = staging / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                ssh.transfer('root@127.0.0.1:' + shlex.quote('/mnt1/' + relative), target.parent, recursive=True)
            for relative in data['capture_files']:
                target = staging / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                ssh.transfer('root@127.0.0.1:' + shlex.quote('/mnt1/' + relative), target)
            verify_stock(project, staging)
            publish_directory(staging, folder)
            source = 'mnt1'
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
    project.record('stock-rootfs-resources', {'folder': str(folder.relative_to(project.root)),
                                            'ecid': identity['ECID'], 'build': '19H422',
                                            'file_count': len(spec(project)['files']),
                                            'source': source})
    say('Original D10 hardware resources collected for standalone patch preparation.', 'success')
    return folder
