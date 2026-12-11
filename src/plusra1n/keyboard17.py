"""iOS 17 on-screen keyboard for the N66: add TextInputUI.framework/KBLayouts_iPhone.dat to disk1s8.

Why (S2 boot, 2026-12-11, docs/ios17-logs/77-s2-boot.md): TextInputUI opens "KBLayouts_%@.dat" by device family, so on
this iPhone it asks for KBLayouts_iPhone.dat. The iPad 21H461 system image ships only KBLayouts_iPad.dat and
KBLayouts_Dynamic.dat, so UIKit logs "LayoutStar keyboardName iPhone-Portrait-QWERTY resulted in (null)" and the
keyboard is 0x0: a text field gets the cursor and no keyboard (Setup's Wi-Fi password, the Dec 9 passcode prompt).

What it writes: one NEW file, a byte copy of the same build's own KBLayouts_iPad.dat (same format; it carries all the
iPhone-* layouts too, 922 of them, including iPhone-Portrait-QWERTY), pinned by sha256 in the 21H461 profile
(keyboard-files.json). Nothing iOS 17 ships is replaced; an existing file is never overwritten unless it is already this
exact copy. A data file, not code: the storage boot needs no rebuild. `install17 keyboard-remove` takes it away again.
"""
import re
import shutil
import tempfile
from pathlib import Path

from .confirm import confirm_action
from .console import say
from .core import Project, load_json, require

STAGE = 'install17-keyboard'
PIN = 'keyboard-files.json'
FOLDER = '/System/Library/PrivateFrameworks/TextInputUI.framework'
TARGET_NAME = 'KBLayouts_iPhone.dat'
SOURCE_NAME = 'KBLayouts_iPad.dat'
TOKEN = 'INSTALL KEYBOARD LAYOUTS'
REMOVE_TOKEN = 'REMOVE KEYBOARD LAYOUTS'


def load_pin(project: Project) -> dict:
    """The one pinned file, checked: exactly TextInputUI.framework/KBLayouts_iPhone.dat, from the same framework's
    KBLayouts_iPad.dat in the install media's root.dmg, a 64-hex sha256 and a positive size."""
    spec = load_json(project.profile_path(PIN))
    require(spec.get('schema') == 1 and len(spec.get('files', [])) == 1, f'{PIN}: unexpected schema or file count.')
    entry = spec['files'][0]
    require(entry['path'] == f'{FOLDER}/{TARGET_NAME}', f"{PIN}: path not allowed: {entry['path']}")
    require(entry['source'] == f'root.dmg:{FOLDER}/{SOURCE_NAME}', f"{PIN}: source not allowed: {entry['source']}")
    require(re.fullmatch(r'[0-9a-f]{64}', entry['sha256']) is not None and int(entry['size']) > 0, f'{PIN}: bad pin.')
    return entry


def build_keyboard17(project: Project) -> dict:
    """Mac only: copy KBLayouts_iPad.dat out of the install media's root.dmg (mounted read-only) and check it against
    the pin. No phone."""
    from .install_media17 import media_folder17
    from .ios17_tests import sha256 as file_sha256
    from .sshrd import attached
    entry = load_pin(project)
    out = project.work / 'keyboard17'
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    copy = out / TARGET_NAME
    with tempfile.TemporaryDirectory(dir=project.work) as tmp:
        with attached(project, media_folder17(project) / 'root.dmg', Path(tmp) / 'root', readonly=True) as root:
            source = root / entry['source'].partition(':')[2].lstrip('/')
            require(source.is_file(), f"{entry['source']} is not in the install media.")
            shutil.copyfile(source, copy)
    copy.chmod(0o644)
    require(copy.stat().st_size == int(entry['size']) and file_sha256(copy) == entry['sha256'],
            f'{SOURCE_NAME} from root.dmg does not match the pin; refusing to build.')
    say(f"{TARGET_NAME} built for disk1s8 ({entry['size']} bytes, sha256 {entry['sha256'][:16]}…).", 'success')
    return {'file': copy, 'path': entry['path'], 'sha256': entry['sha256'], 'size': int(entry['size'])}


def remote_state(ssh, path: str, digest: str) -> str:
    from .system_patches import remote_sha256
    remote = remote_sha256(ssh, path)
    return 'absent' if remote is None else 'ours' if remote == digest else 'foreign'


def require_folder(ssh, folder: str):
    answer = ssh.run(f'[ -d {folder} ] && [ -f {folder}/{SOURCE_NAME} ] && echo ok || echo no').strip()
    require(answer == 'ok', f'{folder} does not look like the iOS 17 TextInputUI framework (no {SOURCE_NAME}).')


def install_keyboard17(project: Project, ssh, writer: Project, verify):
    """Add KBLayouts_iPhone.dat to TextInputUI.framework on disk1s8. verify(): install17's target check. Only that one
    new file is written (uploaded beside it under a temporary name, size-checked, then renamed into place)."""
    from .install import TARGET
    built = build_keyboard17(project)
    stage = verify()
    folder = TARGET + FOLDER
    require_folder(ssh, folder)
    target = TARGET + built['path']
    state = remote_state(ssh, target, built['sha256'])
    require(state != 'foreign', f'{target} exists and is not the pinned copy; refusing to touch it.')
    if state == 'ours':
        say(f'{TARGET_NAME} is already on disk1s8 (hash matches); nothing to write.', 'success')
    else:
        confirm_action(f'Add one file to the iOS 17 system (disk1s8): {built["path"]}, a copy of the same build\'s own '
                       f'{SOURCE_NAME} (the iPhone keyboard layouts). Nothing iOS 17 ships is replaced. Data, xART and '
                       'Preboot are not touched.', TOKEN)
        part = target + '.plusra1n-part'
        ssh.upload(built['file'], part)
        ssh.script(f"""[ "$(wc -c < {part})" -eq {built['size']} ]
[ ! -e {target} ]
chown root:wheel {part}
chmod 644 {part}
mv {part} {target}
sync
""", label=f'ssh: add {TARGET_NAME} to TextInputUI.framework on /mnt8')
    require(remote_state(ssh, target, built['sha256']) == 'ours', f'{target} is not the pinned copy after the write.')
    project.record(STAGE, {'installation_id': stage['installation_id'], 'path': built['path'],
                           'sha256': built['sha256'], 'size': built['size']})
    say(f'{TARGET_NAME} on disk1s8, checked by sha256. Data file only: the storage boot needs no rebuild.', 'success')


def check_keyboard17(project: Project, ssh):
    """install17 check: when recorded, the file on disk1s8 must hash to its pin."""
    from .install import TARGET
    stage = project.read_state()['stages'].get(STAGE) or {}
    if not stage or stage.get('removed'):
        return
    require(remote_state(ssh, TARGET + stage['path'], stage['sha256']) == 'ours',
            f"{stage['path']} on disk1s8 does not match the record.")
    say(f'Keyboard layouts in place ({TARGET_NAME}, hash matches).', 'success')


def remove_keyboard17(project: Project, ssh, writer: Project, verify):
    """Take KBLayouts_iPhone.dat off disk1s8 again, only if it is the pinned copy."""
    from .install import TARGET
    entry = load_pin(project)
    stage = verify()
    target = TARGET + entry['path']
    state = remote_state(ssh, target, entry['sha256'])
    require(state != 'foreign', f'{target} is not the pinned copy; refusing to remove it.')
    if state == 'ours':
        confirm_action(f"Remove {entry['path']} (the plusra1n keyboard layout copy) from disk1s8. Nothing else is touched.",
                       REMOVE_TOKEN)
        ssh.script(f'rm {target}\nsync\n', label=f'ssh: remove {TARGET_NAME} from /mnt8')
    require(remote_state(ssh, target, entry['sha256']) == 'absent', f'{target} is still there.')
    project.record(STAGE, {'installation_id': stage['installation_id'], 'removed': True})
    say(f'{TARGET_NAME} is not on disk1s8.', 'success')
