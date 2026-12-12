"""iOS 17 modem stage: the phone's own personalized Mav13 modem firmware on disk1s8 (docs/ios17-logs/78-baseband-plan.md M8).

The modem is flashless: at every boot the modem manager (BootControllerLegacy::prepare -> BBUpdater `performBootup`)
loads its images into the modem's RAM from <firmwarePrefix>/usr/local/standalone/firmware/Baseband/<chip>; for radio 2
(patch v2, telephony-modem-vendor) the chip folder is Mav13, and the prefix is /private/preboot/<iOS 17 boot-manifest
hash> (2026-12-11 log: 'FW path "/private/preboot/D21E5FAD…/usr/local/standalone/firmware/Baseband/Mav13" does not
exist'). A normal iOS has the Preboot volume mounted there; our storage boots never mount Preboot, so /private/preboot is
the system volume's own empty mount-point folder, and the files go into it on disk1s8 (the real Preboot, disk1s6, is
never written; the SEP's usr/standalone is not created there).

These are the phone's own files from its Preboot (Mav13-12.00.00, personalized by the 15.8.8 restore, bbticket.der
included), read only on the iOS 16 ramdisk (`ios17-test baseband-fw-capture --pin`) and pinned by sha256 in the 21H461
profile (baseband-fw.json). The folder they go into is named after the ticket the iOS 17 storage boot is signed with
(the iOS 16.1 target's captured ticket; SHA-1 on the A9: 2026-12-12, D21E5FAD… = SHA-1 of that ticket, while the real
Preboot folder they are read from is named after its own apticket.der, DC69CDE1…). So the folder is computed from that
ticket (ios17_boot_hash) and the pin must agree with it; it is never a constant here.
`install17 baseband-fw` only ADDS them on disk1s8 (root:wheel 0644 in 0755 folders); a file is never overwritten unless
it is already the pinned copy. It refuses unless /mnt8/private/preboot is a plain folder (no volume mounted on it) that
holds nothing but this hash folder, and it removes the pinned copies an earlier version put at LEGACY_FOLDER. Data files: no storage-boot rebuild. `install17 baseband-fw-remove` takes exactly these
away again. Preboot itself is never written.
"""
import re
import shutil

from .confirm import confirm_action
from .console import say
from .core import Project, load_json, require

STAGE = 'install17-baseband-fw'
PIN = 'baseband-fw.json'
PREBOOT = '/private/preboot'
INNER = 'usr/local/standalone/firmware/Baseband/Mav13'          # tar member folder, relative to the hash folder
FOLDER_RE = re.compile(r'/private/preboot/([0-9A-F]{40}|[0-9A-F]{96})/' + re.escape(INNER))
USTAR_NAME_MAX = 100   # longer names go into pax 'path' records, which the ramdisk's GNU tar 1.17 cannot match
LEGACY_FOLDER = '/usr/local/standalone/firmware/Baseband/Mav13'   # 2026-12-11 2:00 PM install (wrong prefix)
NAMES = {'acdb.mbn', 'apps.mbn', 'bbcfg.mbn', 'bbticket.der', 'dsp3.mbn', 'mba.mbn', 'qdsp6sw.mbn', 'rpm.mbn', 'sbl1.mbn',
         'tz.mbn', 'wdt.mbn'}
TOKEN = 'INSTALL MODEM FIRMWARE'
REMOVE_TOKEN = 'REMOVE MODEM FIRMWARE'


def ios17_boot_hash(project: Project) -> str:
    """The hash the modem manager uses for /private/preboot/<hash> on the iOS 17 storage boot: SHA-1 (A9) of the ticket
    every image of that boot is signed with, which is the iOS 16.1 target's captured ticket (sshrd.build_kernel_swap_sshrd
    and boot17 use project.stage('capture')['ticket'] of the 20B82 target)."""
    from pathlib import Path
    from .img4 import ticket_hash
    builder = Project(project.root, f"{project.target.split('-')[0]}-20B82")
    ticket = Path(builder.stage('capture')['ticket'])
    require(ticket.is_file(), f'The iOS 16.1 target has no captured ticket ({ticket}); capture it on the Install screen.')
    return ticket_hash(ticket.read_bytes(), 40)


def folder_for(boot_hash: str) -> str:
    return f'{PREBOOT}/{boot_hash}/{INNER}'


def boot_hash_of(folder: str) -> str:
    match = FOLDER_RE.fullmatch(folder or '')
    require(match is not None, f'{PIN}: unexpected firmware folder {folder!r}.')
    return match[1]


def load_pins(project: Project) -> dict:
    """The pinned files, checked: exactly the 11 Mav13 names in /private/preboot/<boot hash>/usr/local/standalone/
    firmware/Baseband/Mav13, 64-hex sha256, positive size, and a source folder inside the private research tree.
    Returns the spec."""
    spec = load_json(project.profile_path(PIN))
    require(spec.get('schema') == 1, f'{PIN}: unexpected schema.')
    boot_hash_of(spec.get('folder'))
    source = spec.get('source', '')
    require(re.fullmatch(r'[A-Za-z0-9._/-]+', source) is not None and '..' not in source and not source.startswith('/'),
            f'{PIN}: bad source.')
    files = spec.get('files') or []
    require({f['name'] for f in files} == NAMES and len(files) == len(NAMES), f'{PIN}: not exactly the 11 Mav13 files.')
    for f in files:
        require(re.fullmatch(r'[0-9a-f]{64}', f['sha256']) is not None and int(f['size']) > 0, f"{PIN}: bad pin {f['name']}")
    return spec


def build_basebandfw17(project: Project) -> dict:
    """Mac only: copy the pinned files from the research folder into a tree laid out like the target folder, check every
    size and sha256, and pack them root-owned into one tar. Member names are relative to the hash folder (about 50 characters):
the ramdisk's GNU tar 1.17 lists but cannot match names over 100 characters (pax 'path' records; 2026-12-11 4:21 PM the
first install refused with 'Not found in archive', nothing written). No phone."""
    from .ios17_tests import RESEARCH, sha256 as file_sha256
    spec = load_pins(project)
    source = (RESEARCH / spec['source']).resolve()
    require(source.is_relative_to(RESEARCH.resolve()) and source.is_dir(), f"The firmware copy {source} is missing.")
    out = project.work / 'basebandfw17'
    shutil.rmtree(out, ignore_errors=True)
    tree = out / 'tree'
    target = tree / INNER
    target.mkdir(parents=True)
    for entry in spec['files']:
        dst = target / entry['name']
        shutil.copyfile(source / entry['name'], dst)
        dst.chmod(0o644)
        require(dst.stat().st_size == int(entry['size']) and file_sha256(dst) == entry['sha256'],
                f"{entry['name']} does not match its pin; refusing to build.")
    tar = out / 'plusra1n-basebandfw.tar'
    names = sorted(f"{INNER}/{e['name']}" for e in spec['files'])
    require(all(len(n) <= USTAR_NAME_MAX for n in names), 'A tar member name is too long for the ramdisk tar.')
    project.run([project.tool('gtar'), '--format=posix', '--no-xattrs', '--no-acls', '--owner=0', '--group=0',
                 '--numeric-owner', '-cf', tar, '-C', tree, *names], timeout=300)
    built = {'tar': tar, 'tar_sha256': file_sha256(tar), 'files': {e['name']: e['sha256'] for e in spec['files']},
             'folder': spec['folder']}
    say(f"Modem firmware for disk1s8: {len(names)} files (Mav13 12.00.00, personalized), tar sha256 "
        f"{built['tar_sha256'][:16]}….", 'success')
    return built


def remote_states(ssh, folder: str, files: dict) -> dict:
    """{name: 'absent' | 'ours' | 'foreign'} for every pinned file on the phone (sha256 against the pin)."""
    from .system_patches import remote_sha256
    out = {}
    for name, digest in files.items():
        remote = remote_sha256(ssh, f'{folder}/{name}')
        out[name] = 'absent' if remote is None else 'ours' if remote == digest else 'foreign'
    return out


def require_preboot_folder(ssh, target: str, boot_hash: str):
    """/mnt8/private/preboot must be a plain folder on disk1s8: no volume mounted on it, and nothing in it but our hash
    folder. Writes nothing."""
    path = target + PREBOOT
    mounted = ssh.run('/sbin/mount').splitlines()
    require(not any(f' on {path} ' in line or line.rstrip().endswith(f' on {path}') for line in mounted),
            f'A volume is mounted on {path}; refusing (the real Preboot must never be written).')
    listing = ssh.run(f'[ -d {path} ] && [ ! -L {path} ] && ls -A {path} || echo __NOTDIR__').split()
    require('__NOTDIR__' not in listing, f'{path} is not a plain folder on disk1s8.')
    require(set(listing) <= {boot_hash}, f'{path} on disk1s8 holds unexpected entries: {listing}')


def remove_legacy(ssh, target: str, files: dict):
    """Remove the pinned copies an earlier version installed at LEGACY_FOLDER (only files that hash to their pins), then
    its now-empty folders up to /usr/local/standalone. Anything else there is left alone."""
    legacy = target + LEGACY_FOLDER
    ours = sorted(n for n, s in remote_states(ssh, legacy, files).items() if s == 'ours')
    if not ours:
        return
    lines = [f'rm {legacy}/{n}' for n in ours]
    lines += [f'rmdir {target}{d} 2>/dev/null || true' for d in (LEGACY_FOLDER, '/usr/local/standalone/firmware/Baseband',
                                                                  '/usr/local/standalone/firmware', '/usr/local/standalone')]
    ssh.script('\n'.join(lines + ['sync', '']), label='ssh: remove the earlier modem firmware copy from /mnt8/usr/local')
    say(f'Removed the earlier copy at {LEGACY_FOLDER} ({len(ours)} files).', 'info')


def install_basebandfw17(project: Project, ssh, writer: Project, verify):
    """Add the pinned firmware files under /usr/local/standalone/firmware/Baseband/Mav13 on disk1s8. verify(): install17's
    target check. Only disk1s8 is written, only that folder (and its missing parents), only new (or identical) files."""
    from .install import TARGET
    built = build_basebandfw17(project)
    stage = verify()
    fw_folder = built['folder']
    boot_hash = boot_hash_of(fw_folder)
    expected = ios17_boot_hash(project)
    require(boot_hash == expected, f'{PIN} names the folder {boot_hash[:8]}…, but the iOS 17 boot is signed with ticket '
            f'{expected[:8]}…, so the modem would not find the firmware. Run ios17-test baseband-fw-capture --pin on the '
            'iOS 16 ramdisk first.')
    folder = TARGET + fw_folder
    require_preboot_folder(ssh, TARGET, boot_hash)
    states = remote_states(ssh, folder, built['files'])
    foreign = [n for n, s in states.items() if s == 'foreign']
    require(not foreign, f'These exist on disk1s8 and are not the pinned copies; refusing to touch them: {foreign}')
    new = sorted(n for n, s in states.items() if s == 'absent')
    if not new:
        say('The modem firmware is already on disk1s8 (every hash matches); nothing to write.', 'success')
    else:
        confirm_action(f'Add {len(new)} modem firmware files to the iOS 17 system (disk1s8) in {fw_folder} (inside the '
                       'system volume\'s own empty /private/preboot folder; the Preboot volume is not mounted and not '
                       'touched): your phone\'s own personalized Mav13 12.00.00 firmware. Only new files; nothing iOS 17 '
                       'ships is replaced; the earlier copy in /usr/local/standalone is removed. Data and xART are not '
                       'touched.', TOKEN)
        remote_tar = TARGET + '/plusra1n-basebandfw.tar'
        ssh.upload(built['tar'], remote_tar)
        size = built['tar'].stat().st_size
        names = ' '.join(f'{INNER}/{n}' for n in new)
        top = f'{TARGET}{PREBOOT}/{boot_hash}'
        ssh.script(f"""[ "$(wc -c < {remote_tar})" -eq {size} ]
[ ! -L {TARGET}{PREBOOT} ] && [ -d {TARGET}{PREBOOT} ]
[ ! -L {top} ]
[ -d {top} ] || mkdir -m 755 {top}
/usr/bin/tar -xpf {remote_tar} -C {top} {names}
rm {remote_tar}
chown -R 0:0 {top}
find {top} -type d -exec chmod 755 {{}} +
sync
""", label='ssh: add the Mav13 modem firmware under /mnt8/private/preboot/<boot hash>')
    after = remote_states(ssh, folder, built['files'])
    bad = [n for n, s in after.items() if s != 'ours']
    require(not bad, f'These firmware files are not in place after the write: {bad}')
    remove_legacy(ssh, TARGET, built['files'])
    project.record(STAGE, {'installation_id': stage['installation_id'], 'files': built['files'],
                           'tar_sha256': built['tar_sha256'], 'folder': fw_folder})
    say(f'Modem firmware on disk1s8: {len(after)} files checked by sha256. Data files only: no storage-boot rebuild.',
        'success')


def check_basebandfw17(project: Project, ssh):
    """install17 check: when recorded, every pinned file on disk1s8 must hash to its pin."""
    from .install import TARGET
    stage = project.read_state()['stages'].get(STAGE) or {}
    if not stage or stage.get('removed'):
        return
    folder = stage.get('folder', LEGACY_FOLDER)     # records before 2026-12-11 2:30 PM have no folder: the old place
    require(folder == LEGACY_FOLDER or FOLDER_RE.fullmatch(folder) is not None,
            f'Unexpected recorded firmware folder {folder!r}.')
    bad = [n for n, s in remote_states(ssh, TARGET + folder, stage['files']).items() if s != 'ours']
    require(not bad, f'Modem firmware on disk1s8 does not match the record: {bad}')
    say(f"Modem firmware in place ({len(stage['files'])}, hashes match, {folder}).", 'success')


def remove_basebandfw17(project: Project, ssh, writer: Project, verify):
    """Take the pinned firmware files off disk1s8 again (only pinned copies), then the Mav13 folder if it is empty."""
    from .install import TARGET
    spec = load_pins(project)
    files = {e['name']: e['sha256'] for e in spec['files']}
    fw_folder = spec['folder']
    stage = verify()
    folder = TARGET + fw_folder
    ours = sorted(n for n, s in remote_states(ssh, folder, files).items() if s == 'ours')
    if ours:
        confirm_action(f'Remove the {len(ours)} plusra1n modem firmware files from {fw_folder} on disk1s8 (only files that '
                       'match their pins). Nothing else is touched.', REMOVE_TOKEN)
        parts = fw_folder.split('/')                      # Mav13, Baseband, firmware, standalone, local, usr, <boot hash>
        dirs = ['/'.join(parts[:i]) for i in range(len(parts), len(PREBOOT.split('/')), -1)]
        lines = [f'rm {folder}/{n}' for n in ours] + [f'rmdir {TARGET}{d} 2>/dev/null || true' for d in dirs]
        ssh.script('\n'.join(lines + ['sync', '']), label='ssh: remove the plusra1n modem firmware from /mnt8')
    left = [n for n, s in remote_states(ssh, folder, files).items() if s == 'ours']
    require(not left, f'Still on disk1s8: {left}')
    project.record(STAGE, {'installation_id': stage['installation_id'], 'removed': True})
    say('The plusra1n modem firmware is not on disk1s8.', 'success')
