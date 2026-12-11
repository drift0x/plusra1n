"""iOS 17 Wi-Fi files for the N66's BCM4350 (board "pinotnoir"), added to the iPad AppleBCMWLAN dext on disk1s8.

Why: on the S2 storage boot (2026-12-11, docs/ios17-logs/77-s2-boot.md) the iOS 17 driver found the chip (productID
0x43a3, AppleBCMWLANChipManagerPCIe4350 is in the 21H461 dext) and read its MAC address, then failed on
PlatformConfig/iOS/pinotnoir-PlatformConfig.plist and Firmware/C-4350__s-C5/pinotnoir.trx: the iPad's dext ships only
C-4355__s-C1 firmware and the figaro board configs. These are the same 34 files the iOS 16 port adds (WL1 firmware
from the phone's own stock 15.8.8 resources, WL2 board config), pinned by sha256 in the 21H461 profile
(wifi-files.json). The firmware allowlist edit iOS 16.1 needed (WL3) is not done: ioimageloader.debug.csr-access=1,
which the storage boot carries, skips that check (as on 16.7.16).

What it writes: only NEW files inside the dext folder on disk1s8 (two new firmware folders and one new plist). Nothing
iOS 17 ships is replaced, and a file is never overwritten unless it is already this exact pinned copy. Data files, not
code: the storage-boot trust cache does not change. `install17 wifi-remove` takes exactly these files away again.
"""
import re
import shutil
from pathlib import Path

from .confirm import confirm_action
from .console import say
from .core import Project, load_json, require

STAGE = 'install17-wifi'
PIN = 'wifi-files.json'
DEXT = '/System/Library/DriverExtensions/com.apple.DriverKit-AppleBCMWLAN.dext'
DEXT_BINARY = 'com.apple.DriverKit-AppleBCMWLAN'
# The only places a pinned file may go inside the dext (relative paths), and the folders that are ours to create.
ALLOWED = re.compile(r'^(?:Firmware/C-4350__s-C[25]/[A-Za-z0-9_.-]+|PlatformConfig/iOS/pinotnoir-PlatformConfig\.plist)$')
OUR_FOLDERS = ('Firmware/C-4350__s-C2', 'Firmware/C-4350__s-C5')
TOKEN = 'INSTALL WIFI FILES'
REMOVE_TOKEN = 'REMOVE WIFI FILES'


def load_pins(project: Project) -> list:
    """The pinned file list, checked: every path inside the allowed places, a 64-hex sha256, a positive size, and a
    source that is either the phone's stock resources or a project file."""
    spec = load_json(project.profile_path(PIN))
    require(spec.get('schema') == 1 and spec.get('dext') == DEXT, f'{PIN}: unexpected schema or dext folder.')
    files = spec['files']
    require(files and len({f['path'] for f in files}) == len(files), f'{PIN}: empty or duplicate paths.')
    for f in files:
        require(ALLOWED.match(f['path']) is not None and '..' not in f['path'], f"{PIN}: path not allowed: {f['path']}")
        require(re.fullmatch(r'[0-9a-f]{64}', f['sha256']) is not None and int(f['size']) > 0, f"{PIN}: bad pin {f['path']}")
        kind, _, rel = f['source'].partition(':')
        require(kind in ('stock', 'project') and rel and '..' not in rel, f"{PIN}: bad source {f['source']}")
    return files


def source_file(project: Project, writer: Project, entry: dict) -> Path:
    kind, _, rel = entry['source'].partition(':')
    if kind == 'stock':
        from .stock_resources import stock_folder
        root = stock_folder(writer)      # the phone's own captured 15.8.8 resources, re-verified against stock
    else:
        root = project.root
    path = (root / rel).resolve()
    require(path.is_relative_to(root.resolve()) and path.is_file(), f"Missing Wi-Fi source file: {entry['source']}")
    return path


def build_wifi17(project: Project, writer: Project) -> dict:
    """Mac only: copy the 34 pinned files into a tree laid out like the dext folder, check every size and sha256, and pack
    them root-owned (0644) into one tar. No phone."""
    from .ios17_tests import sha256 as file_sha256
    files = load_pins(project)
    out = project.work / 'wifi17'
    shutil.rmtree(out, ignore_errors=True)
    tree = out / 'tree'
    for entry in files:
        source = source_file(project, writer, entry)
        target = tree / entry['path']
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        target.chmod(0o644)
        require(target.stat().st_size == int(entry['size']) and file_sha256(target) == entry['sha256'],
                f"{entry['path']} does not match its pin; refusing to build.")
    tar = out / 'plusra1n-wifi.tar'
    names = sorted(entry['path'] for entry in files)
    project.run([project.tool('gtar'), '--format=posix', '--no-xattrs', '--no-acls', '--owner=0', '--group=0',
                 '--numeric-owner', '--mode=u=rwX,go=rX', '-cf', tar, '-C', tree, *names], timeout=300)
    built = {'tar': tar, 'tar_sha256': file_sha256(tar), 'files': {e['path']: e['sha256'] for e in files}}
    say(f"Wi-Fi files built for disk1s8: {len(files)} (BCM4350 C2/C5 firmware + pinotnoir board config), tar sha256 "
        f"{built['tar_sha256'][:16]}….", 'success')
    return built


def remote_states(ssh, dext: str, files: dict) -> dict:
    """{path: 'absent' | 'ours' | 'foreign'} for every pinned file on the phone (sha256 against the pin)."""
    from .system_patches import remote_sha256
    states = {}
    for rel, digest in files.items():
        remote = remote_sha256(ssh, f'{dext}/{rel}')
        states[rel] = 'absent' if remote is None else 'ours' if remote == digest else 'foreign'
    return states


def require_dext(ssh, dext: str):
    answer = ssh.run(f'[ -d {dext}/Firmware ] && [ -d {dext}/PlatformConfig/iOS ] && [ -f {dext}/{DEXT_BINARY} ] '
                     f'&& echo ok || echo no').strip()
    require(answer == 'ok', f'{dext} does not look like the iOS 17 Wi-Fi driver folder.')


def install_wifi17(project: Project, ssh, writer: Project, verify):
    """Add the pinned Wi-Fi files to the dext folder on disk1s8. verify(): install17's target check (returns the
    installation stage). Only disk1s8 is written, only inside the dext folder, only new (or identical) files."""
    from .install import TARGET
    built = build_wifi17(project, writer)
    stage = verify()
    dext = TARGET + DEXT
    require_dext(ssh, dext)
    states = remote_states(ssh, dext, built['files'])
    foreign = [rel for rel, state in states.items() if state == 'foreign']
    require(not foreign, f'These exist on disk1s8 and are not the pinned copies; refusing to touch them: {foreign[:5]}')
    new = [rel for rel, state in states.items() if state == 'absent']
    if not new:
        say('All Wi-Fi files are already on disk1s8 (every hash matches); nothing to write.', 'success')
    else:
        confirm_action(f'Add {len(new)} Wi-Fi files to the iOS 17 system (disk1s8), inside {DEXT}: the BCM4350 firmware '
                       f'folders Firmware/C-4350__s-C2 and C-4350__s-C5 (your phone\'s own stock 15.8.8 files) and '
                       'PlatformConfig/iOS/pinotnoir-PlatformConfig.plist. Only new files; nothing iOS 17 ships is replaced. '
                       'Data, xART and Preboot are not touched.', TOKEN)
        remote_tar = TARGET + '/plusra1n-wifi.tar'
        ssh.upload(built['tar'], remote_tar)
        size = built['tar'].stat().st_size
        # Extract only the absent files, by name (all match ALLOWED: no spaces or shell characters), so an existing file
        # (only ever an identical pinned copy, checked above) is never overwritten.
        names = ' '.join(sorted(new))
        ssh.script(f"""[ "$(wc -c < {remote_tar})" -eq {size} ]
/usr/bin/tar -xpf {remote_tar} -C {dext} {names}
rm {remote_tar}
sync
""", label='ssh: add the BCM4350 Wi-Fi files to the AppleBCMWLAN dext on /mnt8')
    after = remote_states(ssh, dext, built['files'])
    bad = [rel for rel, state in after.items() if state != 'ours']
    require(not bad, f'These Wi-Fi files are not in place after the write: {bad[:5]}')
    project.record(STAGE, {'installation_id': stage['installation_id'], 'files': built['files'],
                           'tar_sha256': built['tar_sha256']})
    say(f'Wi-Fi files on disk1s8: {len(after)} checked by sha256. Data files only: the storage boot needs no rebuild.',
        'success')


def check_wifi17(project: Project, ssh):
    """install17 check: when recorded, every pinned file on disk1s8 must hash to its pin."""
    from .install import TARGET
    stage = project.read_state()['stages'].get(STAGE) or {}
    if not stage or stage.get('removed'):
        return
    states = remote_states(ssh, TARGET + DEXT, stage['files'])
    bad = [rel for rel, state in states.items() if state != 'ours']
    require(not bad, f'Wi-Fi files on disk1s8 do not match the record: {bad[:5]}')
    say(f"Wi-Fi files in place ({len(states)}, hashes match).", 'success')


def remove_wifi17(project: Project, ssh, writer: Project, verify):
    """Take the pinned Wi-Fi files off disk1s8 again: only files that hash to their pin, then our two firmware folders if
    they are empty. Anything else is left alone."""
    from .install import TARGET
    files = {e['path']: e['sha256'] for e in load_pins(project)}
    stage = verify()
    dext = TARGET + DEXT
    require_dext(ssh, dext)
    states = remote_states(ssh, dext, files)
    ours = [rel for rel, state in states.items() if state == 'ours']
    if ours:
        confirm_action(f'Remove the {len(ours)} plusra1n Wi-Fi files from {DEXT} on disk1s8 (only files that match their '
                       'pins; nothing iOS 17 ships). Nothing else is touched.', REMOVE_TOKEN)
        lines = [f'rm {dext}/{rel}' for rel in sorted(ours)]
        lines += [f'rmdir {dext}/{folder} 2>/dev/null || true' for folder in OUR_FOLDERS]
        ssh.script('\n'.join(lines + ['sync', '']), label='ssh: remove the plusra1n Wi-Fi files from /mnt8')
    left = [rel for rel, state in remote_states(ssh, dext, files).items() if state == 'ours']
    require(not left, f'Still on disk1s8: {left[:5]}')
    project.record(STAGE, {'installation_id': stage['installation_id'], 'removed': True})
    say('The plusra1n Wi-Fi files are not on disk1s8.', 'success')
