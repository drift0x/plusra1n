"""Install only the upstream embedded persistence helper into one of Data's removable Apple apps (Tips by default).

TrollStore's persistence helper can live in any removable system app; the user picks which one. Only Apple's
removable apps installed in Data's app containers are offered, each with its known bundle executable name. The
chosen app's executable is kept beside it as <executable>.bak.
"""

import re
import shlex
import uuid
from pathlib import Path

from .console import say
from .core import require
from .install import APP_STAGING, mount_data, mounts, verify_ramdisk

URL = 'https://github.com/opa334/TrollStore/releases/download/2.1.1/PersistenceHelper_Embedded'
BASE = '/mnt2/containers/Bundle/Application'
# Shown name -> (bundle folder, executable). Removable Apple apps that live in Data's app containers on iOS 16.
HOST_APPS = {
    'Tips': ('Tips.app', 'Tips'),
    'Stocks': ('Stocks.app', 'Stocks'),
    'Weather': ('Weather.app', 'Weather'),
    'Measure': ('Measure.app', 'Measure'),
    'Compass': ('Compass.app', 'Compass'),
    'Voice Memos': ('VoiceMemos.app', 'VoiceMemos'),
}
DEFAULT_HOST = 'Tips'


def host_pattern(app=DEFAULT_HOST):
    bundle, executable = HOST_APPS[app]
    return re.compile(re.escape(BASE) + r'/[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}/'
                      + re.escape(bundle) + '/' + re.escape(executable))


TIPS = host_pattern('Tips')


def download_helper(project):
    folder = project.work / 'downloads/trollstore-2.1.1'
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / 'PersistenceHelper_Embedded'
    require(not target.is_symlink(), 'Refusing a symbolic persistence-helper download path.')
    if not target.is_file():
        partial = folder / ('download-' + uuid.uuid4().hex + '.part')
        say('Downloading TrollStore 2.1.1 embedded persistence helper.')
        try:
            project.run(['curl', '-fL', '--retry', '2', '--connect-timeout', '15', '--max-time', '180',
                         URL, '-o', partial], timeout=240, live=True)
            with partial.open('rb') as stream:
                magic = stream.read(4)
            require(magic in (b'\xcf\xfa\xed\xfe', b'\xfe\xed\xfa\xcf', b'\xca\xfe\xba\xbe',
                              b'\xbe\xba\xfe\xca', b'\xca\xfe\xba\xbf', b'\xbf\xba\xfe\xca'),
                    'The downloaded persistence helper is not a Mach-O binary.')
            partial.replace(target)
        finally:
            partial.unlink(missing_ok=True)
    return target


def host_search_script(app=DEFAULT_HOST, base=BASE):
    bundle, executable = (shlex.quote(part) for part in HOST_APPS[app])
    parents = [str(parent) for parent in reversed(Path(base).parents) if str(parent) != '/'] + [base]
    return f'''for parent in {' '.join(map(shlex.quote, parents))}; do
    if [ -L "$parent" ]; then echo 'Refusing a symbolic app container path.' >&2; exit 20; fi
done
for container in {shlex.quote(base)}/*; do
    app="$container/"{bundle}
    if [ ! -d "$app" ] && [ ! -L "$app" ]; then continue; fi
    if [ -L "$container" ] || [ -L "$app" ] || [ -L "$app/"{executable} ]; then
        echo 'Refusing a symbolic application path.' >&2; exit 20
    fi
    if [ -d "$app" ] && [ -f "$app/"{executable} ]; then printf '%s\\n' "$app/"{executable}; fi
done
'''


def tips_search_script(base=BASE):
    return host_search_script('Tips', base)


def replacement_script(executable, staged):
    original, new, backup = map(shlex.quote, (executable, staged, executable + '.bak'))
    return f'''[ -f {original} ] && [ ! -L {original} ]
if [ -e {backup} ] || [ -L {backup} ]; then
    echo 'A .bak backup already exists; the existing backup will not be overwritten.' >&2; exit 21
fi
[ -f {new} ] && [ ! -L {new} ]
chmod 0755 {new}
chown 33:33 {new}
mv {original} {backup}
if ! mv {new} {original}; then
    mv {backup} {original}
    echo 'Could not replace the app executable; the original was restored.' >&2; exit 22
fi
sync
'''


def install_trollstore(project, ssh, app=DEFAULT_HOST):
    require(app in HOST_APPS, f'Unknown host app {app!r}. Choose one of: {", ".join(HOST_APPS)}.')
    bundle, _ = HOST_APPS[app]
    verify_ramdisk(project, ssh)
    rows = mounts(ssh.run('/sbin/mount'))
    if not any(path == '/mnt2' and device in ('/dev/disk1s2', '/dev/disk0s1s2') for device, path in rows):
        # Starts the SEP first (Data can't open without it), then mounts Data on /mnt2.
        mount_data(ssh, project)
    say(f'Searching {BASE}/*/{bundle} for {app}.')
    paths = [line.strip() for line in ssh.script(host_search_script(app)).splitlines() if line.strip()]
    if not paths:
        say(f'{app} was not found. Boot iOS, install {app} from the App Store, then return to SSHRD and rerun install '
            'trollstore (or pick another app). No files were changed.', 'warning')
        return False
    require(len(paths) == 1 and host_pattern(app).fullmatch(paths[0]) is not None,
            f'Cannot uniquely identify a real {app} executable in the Data app containers.')
    executable = paths[0]
    backup = shlex.quote(executable + '.bak')
    ssh.script(f'''if [ -e {backup} ] || [ -L {backup} ]; then
    echo 'The app already has a .bak backup (the helper may already be installed); refusing to overwrite it.' >&2; exit 21
fi
''')
    helper = download_helper(project)
    # Upload outside the app containers, then move it in: before the first unlock (passcode), new files created inside
    # the containers are passcode-locked and can't be written from the ramdisk; a rename keeps the file's class.
    ssh.script(f'mkdir -p {APP_STAGING}')
    staged = f'{APP_STAGING}/.plusra1n-helper-' + uuid.uuid4().hex
    say(f'Uploading the embedded persistence helper for {app}.')
    ssh.transfer(helper, 'root@127.0.0.1:' + shlex.quote(staged))
    ssh.script(replacement_script(executable, staged), label=f'ssh: keep the original {app} executable as .bak; install embedded persistence helper')
    project.record('install-trollstore', {'version': '2.1.1', 'source': URL, 'app': app, 'executable': executable,
                                        'backup': executable + '.bak', 'persistence_helper_only': True})
    say(f'Embedded persistence helper installed in {app}. After booting iOS, open {app} to install TrollStore.', 'success')
    return True
