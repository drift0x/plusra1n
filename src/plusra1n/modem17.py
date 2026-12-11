"""iOS 17 modem stage (docs/ios17-logs/78-baseband-plan.md): hold iOS 17's modem firmware aside on disk1s8.

disk1s8 carries /usr/standalone/update/Mav13.Release.bbfw (21H461, Mav13-11.00.01), an OLDER image for this phone's
modem family than the Mav13-12.00.00 the modem has run since its 15.8.8 restore. On a normal boot nothing should flash
the modem (M1: the flash commands live only in the restore-oriented libBBUpdaterDynamic), but the owner's rule is that
firmware updaters stay blocked, and a failed modem flash could lose the IMEI for good. So before any modem boot the file
is renamed to Mav13.Release.bbfw.plusra1n-held: no path on the phone has an image to write. plusra1n-bbfs refuses to
serve the modem file system unless the block is in place.

`install17 modem-block` renames it (only when it is iOS 17's own file, by sha256); `install17 modem-unblock` puts it
back. Both rename within the same folder on disk1s8; nothing is deleted or rewritten. State: stage install17-modem-block
({'state': 'held' | 'restored'}).
"""
from .confirm import confirm_action
from .console import say
from .core import Project, require

STAGE = 'install17-modem-block'
TOKEN = 'HOLD MODEM FIRMWARE'
RESTORE_TOKEN = 'RESTORE MODEM FIRMWARE'


def firmware_pin(project: Project) -> str:
    from .boot17 import bbfs_asset
    return bbfs_asset(project)['firmware_sha256']


def firmware_states(ssh, digest: str) -> tuple:
    """(state of the firmware path, state of the held path): each 'absent', 'ours' (iOS 17's file by sha256) or
    'foreign'."""
    from .boot17 import MODEM_FIRMWARE, MODEM_FIRMWARE_HELD
    from .install import TARGET
    from .system_patches import remote_sha256
    states = []
    for path in (MODEM_FIRMWARE, MODEM_FIRMWARE_HELD):
        remote = remote_sha256(ssh, TARGET + path)
        states.append('absent' if remote is None else 'ours' if remote == digest else 'foreign')
    return tuple(states)


def block_modem17(project: Project, ssh, writer: Project, verify, *, restore=False):
    """Rename the iOS 17 modem firmware aside (restore=False) or back (restore=True) on disk1s8. verify(): install17's
    target check. Refuses on anything but iOS 17's own file in exactly one of the two places."""
    from .boot17 import MODEM_FIRMWARE, MODEM_FIRMWARE_HELD
    from .install import TARGET
    digest = firmware_pin(project)
    stage = verify()
    live, held = firmware_states(ssh, digest)
    require('foreign' not in (live, held), f'{MODEM_FIRMWARE} or its held copy is not iOS 17\'s own file; refusing.')
    want = ('absent', 'ours') if not restore else ('ours', 'absent')
    have = ('ours', 'absent') if not restore else ('absent', 'ours')
    if (live, held) == want:
        say(f"iOS 17's modem firmware is already {'held aside' if not restore else 'in place'}; nothing to write.", 'success')
    else:
        require((live, held) == have, f'Unexpected firmware state: {MODEM_FIRMWARE} {live}, held copy {held}; refusing.')
        src, dst = (MODEM_FIRMWARE, MODEM_FIRMWARE_HELD) if not restore else (MODEM_FIRMWARE_HELD, MODEM_FIRMWARE)
        if not restore:
            confirm_action(f'Hold iOS 17\'s modem firmware aside on disk1s8: rename {MODEM_FIRMWARE} to '
                           f'{MODEM_FIRMWARE_HELD.rsplit("/", 1)[1]} in the same folder (nothing deleted or rewritten), so '
                           'nothing on the phone has an image to flash the modem with. Data, xART and Preboot are not '
                           'touched.', TOKEN)
        else:
            confirm_action(f'Put iOS 17\'s modem firmware back on disk1s8: rename {MODEM_FIRMWARE_HELD.rsplit("/", 1)[1]} '
                           f'to {MODEM_FIRMWARE}. Only do this with the modem stage off. Nothing else is touched.',
                           RESTORE_TOKEN)
        ssh.script(f'[ -e {TARGET}{src} ]\n[ ! -e {TARGET}{dst} ]\nmv {TARGET}{src} {TARGET}{dst}\nsync\n',
                   label='ssh: rename the iOS 17 modem firmware on /mnt8')
        require(firmware_states(ssh, digest) == want, 'The modem firmware is not where it should be after the rename.')
    project.record(STAGE, {'installation_id': stage['installation_id'], 'state': 'held' if not restore else 'restored'})
    say(f"iOS 17's modem firmware {'held aside' if not restore else 'back in place'} on disk1s8 (sha256 checked).", 'success')


def check_modem_block17(project: Project, ssh):
    """install17 check: when recorded, the firmware is where the record says (by sha256)."""
    stage = project.read_state()['stages'].get(STAGE) or {}
    if not stage:
        return
    digest = firmware_pin(project)
    want = ('absent', 'ours') if stage['state'] == 'held' else ('ours', 'absent')
    require(firmware_states(ssh, digest) == want, f"The iOS 17 modem firmware on disk1s8 is not {stage['state']} as recorded.")
    say(f"iOS 17 modem firmware {stage['state']} (hash checked).", 'success')
