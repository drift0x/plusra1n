"""iOS 17 modem stage: the phone's own personalized Mav13 modem firmware on disk1s8 (docs/ios17-logs/78-baseband-plan.md M8).

The modem is flashless: at every boot the modem manager (BootControllerLegacy::prepare -> BBUpdater `performBootup`)
loads its images into the modem's RAM from /usr/local/standalone/firmware/Baseband/<chip>, and for radio 2 (patch v2,
telephony-modem-vendor) the chip folder is Mav13. A normal iOS keeps that folder on the Preboot volume; our storage
boots never mount Preboot, so the modem manager stopped with "Baseband Firmware Path Not Found".

These are the phone's own files from its Preboot (Mav13-12.00.00, personalized by the Dec 2 15.8.8 restore,
bbticket.der included), read only on the iOS 16 ramdisk and pinned by sha256 in the 21H461 profile (baseband-fw.json).
`install17 baseband-fw` only ADDS them on disk1s8 (root:wheel 0644 in 0755 folders); a file is never overwritten unless
it is already the pinned copy. Data files: no storage-boot rebuild. `install17 baseband-fw-remove` takes exactly these
away again. Preboot itself is never written.
"""
import re
import shutil

from .confirm import confirm_action
from .console import say
from .core import Project, load_json, require

STAGE = 'install17-baseband-fw'
PIN = 'baseband-fw.json'
FOLDER = '/usr/local/standalone/firmware/Baseband/Mav13'
NAMES = {'acdb.mbn', 'apps.mbn', 'bbcfg.mbn', 'bbticket.der', 'dsp3.mbn', 'mba.mbn', 'qdsp6sw.mbn', 'rpm.mbn', 'sbl1.mbn',
         'tz.mbn', 'wdt.mbn'}
TOKEN = 'INSTALL MODEM FIRMWARE'
REMOVE_TOKEN = 'REMOVE MODEM FIRMWARE'


def load_pins(project: Project) -> dict:
    """The pinned files, checked: exactly the 11 Mav13 names in the one allowed folder, 64-hex sha256, positive size,
    and a source folder inside the private research tree. Returns the spec."""
    spec = load_json(project.profile_path(PIN))
    require(spec.get('schema') == 1 and spec.get('folder') == FOLDER, f'{PIN}: unexpected schema or folder.')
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
    size and sha256, and pack them root-owned into one tar (paths relative to /usr/local/standalone). No phone."""
    from .ios17_tests import RESEARCH, sha256 as file_sha256
    spec = load_pins(project)
    source = (RESEARCH / spec['source']).resolve()
    require(source.is_relative_to(RESEARCH.resolve()) and source.is_dir(), f"The firmware copy {source} is missing.")
    out = project.work / 'basebandfw17'
    shutil.rmtree(out, ignore_errors=True)
    rel = FOLDER.removeprefix('/usr/local/standalone/')
    tree = out / 'tree'
    target = tree / rel
    target.mkdir(parents=True)
    for folder in [p for p in tree.rglob('*') if p.is_dir()]:
        folder.chmod(0o755)
    for entry in spec['files']:
        dst = target / entry['name']
        shutil.copyfile(source / entry['name'], dst)
        dst.chmod(0o644)
        require(dst.stat().st_size == int(entry['size']) and file_sha256(dst) == entry['sha256'],
                f"{entry['name']} does not match its pin; refusing to build.")
    tar = out / 'plusra1n-basebandfw.tar'
    names = sorted(f"{rel}/{e['name']}" for e in spec['files'])
    project.run([project.tool('gtar'), '--format=posix', '--no-xattrs', '--no-acls', '--owner=0', '--group=0',
                 '--numeric-owner', '-cf', tar, '-C', tree, *names], timeout=300)
    built = {'tar': tar, 'tar_sha256': file_sha256(tar), 'files': {e['name']: e['sha256'] for e in spec['files']}}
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


def install_basebandfw17(project: Project, ssh, writer: Project, verify):
    """Add the pinned firmware files under /usr/local/standalone/firmware/Baseband/Mav13 on disk1s8. verify(): install17's
    target check. Only disk1s8 is written, only that folder (and its missing parents), only new (or identical) files."""
    from .install import TARGET
    built = build_basebandfw17(project)
    stage = verify()
    folder = TARGET + FOLDER
    require(ssh.run(f'[ -d {TARGET}/usr/local/bin ] && echo ok || echo no').strip() == 'ok',
            f'{TARGET}/usr/local does not look like the plusra1n storage payload (no usr/local/bin).')
    states = remote_states(ssh, folder, built['files'])
    foreign = [n for n, s in states.items() if s == 'foreign']
    require(not foreign, f'These exist on disk1s8 and are not the pinned copies; refusing to touch them: {foreign}')
    new = sorted(n for n, s in states.items() if s == 'absent')
    if not new:
        say('The modem firmware is already on disk1s8 (every hash matches); nothing to write.', 'success')
    else:
        confirm_action(f'Add {len(new)} modem firmware files to the iOS 17 system (disk1s8) in {FOLDER}: your phone\'s own '
                       'personalized Mav13 12.00.00 firmware, copied read-only from its Preboot volume. Only new files; '
                       'nothing iOS 17 ships is replaced. Data, xART and Preboot are not touched.', TOKEN)
        remote_tar = TARGET + '/plusra1n-basebandfw.tar'
        ssh.upload(built['tar'], remote_tar)
        size = built['tar'].stat().st_size
        rel = FOLDER.removeprefix('/usr/local/standalone/')
        names = ' '.join(f'{rel}/{n}' for n in new)
        ssh.script(f"""[ "$(wc -c < {remote_tar})" -eq {size} ]
mkdir -p {TARGET}/usr/local/standalone
chmod 755 {TARGET}/usr/local/standalone
/usr/bin/tar -xpf {remote_tar} -C {TARGET}/usr/local/standalone {names}
rm {remote_tar}
chown -R 0:0 {TARGET}/usr/local/standalone/firmware
sync
""", label='ssh: add the Mav13 modem firmware to /mnt8/usr/local/standalone')
    after = remote_states(ssh, folder, built['files'])
    bad = [n for n, s in after.items() if s != 'ours']
    require(not bad, f'These firmware files are not in place after the write: {bad}')
    project.record(STAGE, {'installation_id': stage['installation_id'], 'files': built['files'],
                           'tar_sha256': built['tar_sha256']})
    say(f'Modem firmware on disk1s8: {len(after)} files checked by sha256. Data files only: no storage-boot rebuild.',
        'success')


def check_basebandfw17(project: Project, ssh):
    """install17 check: when recorded, every pinned file on disk1s8 must hash to its pin."""
    from .install import TARGET
    stage = project.read_state()['stages'].get(STAGE) or {}
    if not stage or stage.get('removed'):
        return
    bad = [n for n, s in remote_states(ssh, TARGET + FOLDER, stage['files']).items() if s != 'ours']
    require(not bad, f'Modem firmware on disk1s8 does not match the record: {bad}')
    say(f"Modem firmware in place ({len(stage['files'])}, hashes match).", 'success')


def remove_basebandfw17(project: Project, ssh, writer: Project, verify):
    """Take the pinned firmware files off disk1s8 again (only pinned copies), then the Mav13 folder if it is empty."""
    from .install import TARGET
    files = {e['name']: e['sha256'] for e in load_pins(project)['files']}
    stage = verify()
    folder = TARGET + FOLDER
    ours = sorted(n for n, s in remote_states(ssh, folder, files).items() if s == 'ours')
    if ours:
        confirm_action(f'Remove the {len(ours)} plusra1n modem firmware files from {FOLDER} on disk1s8 (only files that '
                       'match their pins). Nothing else is touched.', REMOVE_TOKEN)
        lines = [f'rm {folder}/{n}' for n in ours] + [f'rmdir {folder} 2>/dev/null || true']
        ssh.script('\n'.join(lines + ['sync', '']), label='ssh: remove the plusra1n modem firmware from /mnt8')
    left = [n for n, s in remote_states(ssh, folder, files).items() if s == 'ours']
    require(not left, f'Still on disk1s8: {left}')
    project.record(STAGE, {'installation_id': stage['installation_id'], 'removed': True})
    say('The plusra1n modem firmware is not on disk1s8.', 'success')
