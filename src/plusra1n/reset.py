"""Start over after the phone was restored: forget this phone's setup progress, keep the Mac-only work.

The stages below describe the phone (capture, confirmations, install, fixes, boots). After an erase-restore they are
all stale. Mac-only, device-independent work (firmware extraction, kernel build, install media) is kept. The old
state is saved beside it first, so nothing is lost.
"""

import json
import shutil
import time

from .console import say
from .core import Project, save_json

PHONE_STAGES = (
    'device', 'capture', 'stock-rootfs-resources', 'post-capture-reboot', 'confirmation', 'reclaim-stock-system',
    'install-rootfs', 'install-cryptex', 'install-staged-apps', 'install-patches', 'install-preboot', 'install-finalize',
    'post-install-reboot', 'boot-stock-sshrd', 'system-role-placeholder', 'system-patch-backboardd-proximity',
    'system-patch-virtualaudio-haptics', 'system-apps-staged', 'install-replaced-apps', 'boot-ios16-sshrd',
    'install-trollstore', 'boot-ios16', 'build-ios16-sshrd', 'build-ios16',
)


def reset_phone_steps(project: Project) -> list[str]:
    path = project.work / 'state.json'
    if path.exists():
        backup = path.with_name('state.before-reset-' + time.strftime('%Y%m%d-%H%M%S') + '.json')
        shutil.copy2(path, backup)
        say(f'Saved the current progress as {backup.name}.')
    state = project.read_state()
    # Kernel-test bundles carry the old phone's ticket too.
    stale = [*PHONE_STAGES, *(name for name in state['stages'] if name.startswith('build-ios16-sshrd-kernel-'))]
    removed = [name for name in stale if state['stages'].pop(name, None) is not None]
    save_json(path, state)                               # atomic: an interrupted write can't truncate the state
    say(f'Cleared {len(removed)} phone steps; kept the Mac-only work (firmware, kernel). Start again from '
        '"Boot stock ramdisk" with the freshly restored phone.', 'success')
    return removed
