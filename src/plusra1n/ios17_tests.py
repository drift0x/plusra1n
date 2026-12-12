"""iOS 17 research tests that run over SSH after a RAM-only iOS 17 boot (or, for the Secure Enclave test's capture and
check steps, on the iOS 16.1 SSH ramdisk): the GPU Metal test, the display colour-bar / splash test, a battery gauge
reading, the attended charging monitor and the RAM-only Secure Enclave test (docs/research/ios17/SEP_TEST_PLAN.md).

Nothing here writes the phone's storage. Test programs and the extracted Apple libraries the GPU test needs are private
(never committed): `ios17-test import` copies them from the research folder into work/, checks each one against the
cdhashes pinned in the iOS 17 trust-cache profile, and every test refuses to run without them.

All phone commands go through root@127.0.0.1 over a USB forward (the same as the boot's own SSH check)."""

import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import struct
import subprocess
import tarfile
import tempfile
import threading
import time
import zlib
from pathlib import Path

from .confirm import confirm_action
from .console import say
from .core import PortError, Project, require
from .device import SSH, ssh_options
from .sshrd import forward

PATH = 'export PATH=/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:/usr/libexec; '
RESEARCH = Path.home() / 'Developer/plusra1n-research/ios17'
GPU_STAGE = '2026-12-05-gpu/userland/stage'
# (tar in the stage folder, folder under /mnt1 on the phone)
GPU_TARS = [('usr_lib', 'usr_lib'), ('System_Library_PrivateFrameworks', 'PF'), ('System_Library_Frameworks', 'F'),
            ('System_Library_Extensions', 'SystemLibraryExtensi'), ('mnt1', 't')]
COLOURBARS = '2026-12-05-display/b5/colourbars/colourbars'
GL_SIZE = 6291456


# ---------------------------------------------------------------------------------------------------------------- files

def tests_dir(project: Project) -> Path:
    return project.work / 'ios17-tests'


def runs_dir(project: Project) -> Path:
    path = tests_dir(project) / 'runs'
    path.mkdir(parents=True, exist_ok=True)
    return path


def stamp() -> str:
    return time.strftime('%Y%m%d-%H%M%S')


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for block in iter(lambda: handle.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def pinned_cdhashes(project: Project) -> dict:
    """cdhash -> id for the test programs pinned in this board's iOS 17 trust-cache profile."""
    board = project.target.split('-')[0]
    path = project.root / 'profiles/targets' / f'{board}-21H461' / 'trustcache-extra.json'
    require(path.is_file(), f'No iOS 17 trust-cache profile for {board} ({path.name}).')
    data = json.loads(path.read_text())
    return {e['cdhash']: e['id'] for e in data['cdhashes'] if e['id'].startswith(('gpu-test:', 'display-test:'))}


def is_macho(path: Path) -> bool:
    try:
        with open(path, 'rb') as handle:
            return handle.read(4) in (b'\xcf\xfa\xed\xfe', b'\xca\xfe\xba\xbe', b'\xbe\xba\xfe\xca')
    except OSError:
        return False


def cdhash_of(path: Path):
    result = subprocess.run(['codesign', '-dvvv', str(path)], capture_output=True, text=True)
    found = re.findall(r'^CDHash=([0-9a-f]{40})$', result.stderr + result.stdout, re.M)
    return found[0] if found else None


def imported(project: Project) -> bool:
    """True when every imported file is present and unchanged since its import."""
    manifest = tests_dir(project) / 'manifest.json'
    if not manifest.is_file():
        return False
    files = json.loads(manifest.read_text()).get('files', {})
    return bool(files) and all((tests_dir(project) / name).is_file() and sha256(tests_dir(project) / name) == digest
                               for name, digest in files.items())


def import_assets(project: Project, source: Path = None, force=False):
    """Copy the private test files into work/ios17-tests and check them against the pinned cdhashes (skipped when they
    are already imported and unchanged, unless forced or a source folder is given)."""
    if not force and source is None and imported(project):
        say('iOS 17 test files already imported and unchanged.', 'success')
        return None
    source = Path(source or RESEARCH).expanduser()
    require(source.is_dir(), f'Research folder not found: {source}. Pass --from <folder> (the ios17 research folder).')
    dest = tests_dir(project)
    (dest / 'gpu').mkdir(parents=True, exist_ok=True)
    (dest / 'display').mkdir(parents=True, exist_ok=True)
    files = [(source / GPU_STAGE / f'{name}.tar', dest / 'gpu' / f'{name}.tar') for name, _ in GPU_TARS]
    files.append((source / GPU_STAGE / 'headers.tar', dest / 'gpu' / 'headers.tar'))
    files.append((source / COLOURBARS, dest / 'display' / 'colourbars'))
    missing = [str(s) for s, _ in files if not s.is_file()]
    require(not missing, 'Missing test files:\n  ' + '\n  '.join(missing))
    pinned = pinned_cdhashes(project)
    found = {}
    with tempfile.TemporaryDirectory(dir=project.work) as tmp:
        for s, _ in files:
            if s.suffix == '.tar':
                with tarfile.open(s) as archive:
                    members = [m for m in archive.getmembers() if m.isfile()]
                    archive.extractall(Path(tmp) / s.stem, members=members, filter='data')
            else:
                shutil.copy2(s, Path(tmp) / s.name)
        for path in Path(tmp).rglob('*'):
            if path.is_file() and is_macho(path):
                cd = cdhash_of(path)
                if cd in pinned:
                    found[cd] = path.name
    absent = {cd: name for cd, name in pinned.items() if cd not in found}
    require(not absent, 'These pinned test programs were not found in the research files (cdhash mismatch):\n  '
            + '\n  '.join(f'{name} ({cd[:12]}…)' for cd, name in absent.items()))
    record = {'at': time.strftime('%Y-%m-%dT%H:%M:%S'), 'files': {}}
    for s, d in files:
        shutil.copy2(s, d)
        if d.name == 'colourbars':
            os.chmod(d, 0o755)
        record['files'][str(d.relative_to(dest))] = sha256(d)
    record['cdhashes_matched'] = len(found)
    (dest / 'manifest.json').write_text(json.dumps(record, indent=2) + '\n')
    say(f'Imported {len(files)} test files; all {len(pinned)} pinned test programs match their cdhashes.', 'success')
    return record


def require_assets(project: Project, *names):
    dest = tests_dir(project)
    manifest = dest / 'manifest.json'
    require(manifest.is_file(), "The iOS 17 test files aren't imported yet. Run 'ios17-test import' first.")
    files = json.loads(manifest.read_text())['files']
    for name in names:
        path = dest / name
        require(path.is_file() and files.get(name) == sha256(path),
                f"Test file {name} is missing or changed since import. Run 'ios17-test import' again.")
    return dest


def build_battery_helper(project: Project) -> Path:
    """Build and sign tools/battery/plusra1n-battery for iOS (Mac only; cached until its source changes)."""
    source = project.root / 'tools/battery/plusra1n-battery.c'
    entitlements = project.root / 'tools/battery/battery-entitlements.plist'
    require(source.is_file() and entitlements.is_file(), 'Missing tools/battery sources.')
    out = tests_dir(project) / 'battery'
    out.mkdir(parents=True, exist_ok=True)
    binary, key_file = out / 'plusra1n-battery', out / 'source.sha256'
    key = sha256(source) + sha256(entitlements)
    if binary.is_file() and key_file.is_file() and key_file.read_text().strip() == key:
        return binary
    sdk = subprocess.run(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], capture_output=True, text=True).stdout.strip()
    require(bool(sdk), 'The iOS SDK (Xcode) is needed to build the battery helper.')
    project.run(['xcrun', '--sdk', 'iphoneos', 'clang', '-arch', 'arm64', '-miphoneos-version-min=15.0', '-Os',
                 '-isysroot', sdk, '-framework', 'IOKit', '-framework', 'CoreFoundation', '-o', binary, source], timeout=300)
    project.run(['codesign', '-f', '-s', '-', '--entitlements', entitlements, binary], timeout=60)
    key_file.write_text(key + '\n')
    return binary



RAMDISK_HELPER = 'tools/xart/plusra1n-ramdisk.c'
RAMDISK_ENTITLEMENTS = 'tools/xart/ramdisk-entitlements.plist'


def build_ramdisk_helper(project: Project) -> Path:
    """Build and sign tools/xart/plusra1n-ramdisk for iOS (Mac only; cached until its source changes). The guarded
    RAM-disk helper for the storage boot (plan 76 step 3d): finds the hdik RAM disk through IOKit, never by number."""
    source, entitlements = project.root / RAMDISK_HELPER, project.root / RAMDISK_ENTITLEMENTS
    require(source.is_file() and entitlements.is_file(), 'Missing tools/xart sources.')
    out = tests_dir(project) / 'xart'
    out.mkdir(parents=True, exist_ok=True)
    binary, key_file = out / 'plusra1n-ramdisk', out / 'source.sha256'
    key = sha256(source) + sha256(entitlements)
    if binary.is_file() and key_file.is_file() and key_file.read_text().strip() == key:
        return binary
    test = out / 'plusra1n-ramdisk-test'
    project.run(['clang', '-DPLUSRA1N_RAMDISK_TEST', '-o', test, source], timeout=120)
    project.run([test], timeout=60)
    sdk = subprocess.run(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], capture_output=True, text=True).stdout.strip()
    require(bool(sdk), 'The iOS SDK (Xcode) is needed to build the RAM-disk helper.')
    project.run(['xcrun', '--sdk', 'iphoneos', 'clang', '-arch', 'arm64', '-miphoneos-version-min=15.0', '-Os',
                 '-isysroot', sdk, '-framework', 'IOKit', '-framework', 'CoreFoundation', '-o', binary, source], timeout=300)
    project.run(['codesign', '-f', '-s', '-', '--entitlements', entitlements, binary], timeout=60)
    key_file.write_text(key + '\n')
    return binary

# ------------------------------------------------------------------------------------------------------------------ SSH

class Phone:
    """Commands on the booted ramdisk over the USB forward (password login, nothing persistent)."""

    def __init__(self, project: Project, port: int):
        self.project, self.port = project, port
        self.ssh = SSH(project, port)

    def base(self):
        return [self.project.tool('sshpass'), '-e', 'ssh', *ssh_options(), '-p', str(self.port), 'root@127.0.0.1']

    def env(self):
        return self.ssh.environment()

    def sh(self, command: str, timeout=120) -> tuple:
        """(exit status, output). Never raises on a non-zero remote status."""
        try:
            result = subprocess.run(self.base() + [PATH + command + '; echo "__RC=$?"'], capture_output=True, text=True,
                                    errors='replace', timeout=timeout, env=self.env())
        except subprocess.TimeoutExpired:
            return 124, ''
        text = re.sub(r'\x1b\[[0-9;]*m', '', result.stdout + result.stderr)
        found = re.search(r'__RC=(\d+)\s*$', text)
        return (int(found.group(1)) if found else 255), re.sub(r'__RC=\d+\s*$', '', text)

    def out(self, command: str, timeout=120) -> str:
        return self.sh(command, timeout)[1]

    def push(self, local: Path, remote_command: str, timeout=900):
        """Stream a local file into a remote command's stdin (e.g. `cat > /mnt9/x` or `cd /mnt1/F && tar -xf -`)."""
        with open(local, 'rb') as handle:
            result = subprocess.run(self.base() + [PATH + remote_command], stdin=handle, capture_output=True,
                                    timeout=timeout, env=self.env())
        require(result.returncode == 0, f'Copy to the phone failed ({remote_command}): '
                + result.stderr.decode(errors='replace')[-300:])

    def pull(self, remote_path: str, local: Path, timeout=300):
        with open(local, 'wb') as handle:
            result = subprocess.run(self.base() + ['cat ' + shlex.quote(remote_path)], stdout=handle,
                                    stderr=subprocess.PIPE, timeout=timeout, env=self.env())
        require(result.returncode == 0, f'Copy from the phone failed ({remote_path}).')

    def read_bytes(self, command: str, timeout=300) -> bytes:
        """The stdout of a read-only remote command, as bytes; raises on a non-zero ssh status."""
        result = subprocess.run(self.base() + [PATH + command], stdin=subprocess.DEVNULL, capture_output=True,
                                timeout=timeout, env=self.env())
        require(result.returncode == 0, f'Reading from the phone failed ({command}).')
        return result.stdout

    def remote_sha256(self, remote_path: str) -> str:
        digest = hashlib.sha256()
        process = subprocess.Popen(self.base() + ['cat ' + shlex.quote(remote_path)], stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, env=self.env())
        for block in iter(lambda: process.stdout.read(1 << 20), b''):
            digest.update(block)
        process.wait(timeout=120)
        return digest.hexdigest()

    def stream(self, command: str, local: Path):
        """Start a long-running remote command whose output goes to a local file; returns the Popen (the caller stops it)."""
        with open(local, 'wb') as handle:
            # Its own process group, so stopping it reaches the ssh under sshpass and nothing else.
            return subprocess.Popen(self.base() + [PATH + command], stdin=subprocess.DEVNULL, stdout=handle,
                                    stderr=subprocess.DEVNULL, env=self.env(), start_new_session=True)

    def darwin_major(self) -> int:
        found = re.search(r'(\d+)\.\d+', self.out('uname -r', 30))
        return int(found.group(1)) if found else 0

    def tmpfs(self, mount_point: str, size='200m'):
        """Mount a RAM tmpfs (only if nothing is mounted there; refuses anything that is not a tmpfs)."""
        status = self.out(f'if mount | grep -q " on {mount_point} ("; then mount | grep -q " on {mount_point} (tmpfs" '
                          f'&& echo TMPFS || echo OTHER; else mkdir -p {mount_point}; mount_tmpfs -s {size} {mount_point} '
                          f'&& echo TMPFS; fi', 30)
        require('TMPFS' in status, f'{mount_point} is not a RAM tmpfs ({status.strip()}); refusing to use it.')


def connect(project: Project, port: int, clear_leftover=True, remote_port=22):
    """The USB forward. The SEP steps pass clear_leftover=False: a busy port is refused, never cleared, so no iproxy that
    this run did not start is ever stopped."""
    return forward(project, port, clear_leftover=clear_leftover, remote_port=remote_port)


def require_ios17(phone: Phone):
    major = phone.darwin_major()
    require(major == 23, f'This test needs the phone on an iOS 17 RAM-only boot (Darwin 23); it is on Darwin {major}. '
            'Boot one of the iOS 17 kernel tests first.')


def require_ios16_ramdisk(phone: Phone):
    major = phone.darwin_major()
    require(major == 22, f'This step needs the phone on the iOS 16.1 SSH ramdisk (Darwin 22); it is on Darwin {major}.')


def save_run(project: Project, name: str, text: str) -> Path:
    path = runs_dir(project) / f'{name}-{stamp()}.txt'
    path.write_text(text)
    return path


def show(text: str, pattern=r'STEP|PASS|FAIL|SKIP|SUMMARY|EXIT=|Library not loaded|Reason|INFO', limit=80):
    shown = 0
    for line in text.splitlines():
        if re.search(pattern, line) and shown < limit:
            tone = 'error' if re.search(r'FAIL|Library not loaded', line) else 'success' if 'PASS' in line else 'info'
            say(line, tone)
            shown += 1


def summary_ok(text: str) -> bool:
    return bool(re.search(r'EXIT=0\b', text)) and not re.search(r'^FAIL', text, re.M)


# ------------------------------------------------------------------------------------------------------------------ GPU

RENDER_TEST = '2026-12-09-metaltest-R/metaltest'   # under RESEARCH: the owner's private build (not in git)
LAUNCHD_SSH = 2223                                 # the iOS 17 storage boot's launchd SSH (com.plusra1n.dropbear-svc)
RENDER_DIR = '/private/var/tmp'


def storage_test_programs(project: Project) -> dict:
    """cdhash -> id of the enabled storage-boot test programs (the ones the storage boot's trust cache includes)."""
    board = project.target.split('-')[0]
    path = project.root / 'profiles/targets' / f'{board}-21H461' / 'storage-test-cdhashes.json'
    require(path.is_file(), f'No iOS 17 storage-test profile for {board} ({path.name}).')
    data = json.loads(path.read_text())
    require(data.get('schema') == 1, f'Unexpected {path.name}.')
    return {e['cdhash']: e['id'] for e in data['programs'] if e.get('enabled', False)}


def render_test(project: Project, source: Path = None, port=2224, wait=240):
    """After the iOS 17 storage boot (full system): run the GPU render matrix (metaltest -R) the way iOS draws, over
    the launchd SSH on phone port 2223 (port 22's SSH is a boot task, which iOS refuses the shader compiler). The program
    must be the one the boot trusts (cdhash in storage-test-cdhashes.json). Its only write is the program itself, into
    the RAM /private/var/tmp, removed afterwards; refuses if /private/var is not a RAM tmpfs."""
    binary = Path(source).expanduser() if source else RESEARCH / RENDER_TEST
    if binary.is_dir():
        binary = binary / 'metaltest'
    require(binary.is_file(), f'Render test program not found: {binary}. Pass --from <file or folder>.')
    programs = storage_test_programs(project)
    cd = cdhash_of(binary)
    require(cd in programs, f'{binary.name} (cdhash {(cd or "none")[:12]}…) is not a test program this storage boot '
            'trusts (storage-test-cdhashes.json). Rebuild the boot after enabling it, or use the pinned build.')
    local_sha = sha256(binary)
    with connect(project, port, remote_port=LAUNCHD_SSH):
        phone = Phone(project, port)
        for _ in range(6):
            rc, text = phone.sh('uname -r', 20)
            if rc == 0 and text.strip():
                break
            time.sleep(10)
        require(rc == 0 and text.strip().split('.')[0] == '23',
                'The phone did not answer as iOS 17 on its launchd SSH (port 2223). Boot the iOS 17 full system '
                '(installed with the current boot programs) first.')
        mounts = phone.out('/sbin/mount', 20)
        require(re.search(r' on /private/var \((tmpfs|mount_tmpfs)', mounts),
                '/private/var is not the RAM tmpfs on this boot; refusing to copy anything.')
        remote = RENDER_DIR + '/metaltest'
        phone.push(binary, f'/bin/cat > {remote} && /bin/chmod 755 {remote}')
        require(phone.remote_sha256(remote) == local_sha, 'The copy on the phone does not match; not running it.')
        say(f'Running the GPU render matrix (up to {wait} s)…', 'info')
        _, text = phone.sh(f'cd {RENDER_DIR} && ./metaltest -R -t 10 -W {wait} 2>&1; echo EXIT=$?; /bin/rm -f {remote}',
                           wait + 60)
    path = save_run(project, 'render', text)
    show(text, r'^(FAIL|PASS)|SUMMARY|EXIT=')
    found = re.search(r'SUMMARY pass=(\d+) fail=(\d+)', text)
    if found and summary_ok(text):
        say(f'GPU render matrix: all {found.group(1)} checks passed. Log: {path.name}', 'success')
    else:
        say('GPU render matrix: ' + (f'{found.group(2)} of {int(found.group(1)) + int(found.group(2))} checks failed'
            if found else 'no summary (the program did not finish)') + f'. Log: {path}', 'error')
    return text

def gpu_test(project: Project, mode='blit', port=2222):
    """Stage the Metal test files into a RAM tmpfs and run metaltest (blit = stock path, compile = in-process compiler)."""
    require(mode in ('blit', 'compile'), 'GPU test mode is blit or compile.')
    dest = require_assets(project, *[f'gpu/{name}.tar' for name, _ in GPU_TARS], 'gpu/headers.tar')
    with connect(project, port):
        phone = Phone(project, port)
        require_ios17(phone)
        gpu = phone.out('ioreg -w0 | grep -m1 AGXAcceleratorG5P', 60)
        require('AGXAcceleratorG5P' in gpu, 'The A9 GPU driver is not running: boot the iOS 17 "GPU" or "display" kernel test.')
        if phone.sh('test -x /mnt1/t/metaltest')[0] != 0:
            say('Copying the Metal test files to the phone (RAM only, about 150 MB)…')
            phone.tmpfs('/mnt1', '200m')
            phone.out('mkdir -p /mnt1/usr_lib /mnt1/PF /mnt1/F /mnt1/SystemLibraryExtensi /mnt1/t /mnt1/hdr')
            for name, folder in GPU_TARS:
                phone.push(dest / 'gpu' / f'{name}.tar', f'cd /mnt1/{folder} && tar -xf -')
            phone.push(dest / 'gpu' / 'headers.tar', 'cd /mnt1/hdr && tar -xf -')
            phone.out('mkdir -p /mnt1/PF/GPUCompiler.framework/Libraries/lib /mnt1/usr_lib/lib /mnt1/lib; '
                      'mv /mnt1/hdr/clang /mnt1/PF/GPUCompiler.framework/Libraries/lib/ && '
                      'ln -s /mnt1/PF/GPUCompiler.framework/Libraries/lib/clang /mnt1/usr_lib/lib/clang && '
                      'ln -s /mnt1/PF/GPUCompiler.framework/Libraries/lib/clang /mnt1/lib/clang')
            # dylibs nested in frameworks are linked by full path; DYLD_LIBRARY_PATH matches by leaf name
            phone.out('for f in $(find /mnt1/F /mnt1/PF -name "*.dylib" -type f); do mv $f /mnt1/usr_lib/; done')
            say('Test files staged.', 'success')
        env = 'DYLD_FRAMEWORK_PATH=/mnt1/F:/mnt1/PF DYLD_LIBRARY_PATH=/mnt1/usr_lib'
        if mode == 'compile':
            phone.out('cp /mnt1/t/Metal.monolithic /mnt1/F/Metal.framework/Metal')
            command = f'cd /mnt1/t && {env} MTL_MONOLITHIC_COMPILER=1 ./metaltest -t 10 -W 120 -P 2>&1; echo EXIT=$?'
        else:
            command = f'cd /mnt1/t && {env} ./metaltest -t 10 -W 60 -S -P 2>&1; echo EXIT=$?'
        say(f'Running the Metal test ({mode})…')
        text = phone.out(command, 300)
    path = save_run(project, f'gpu-{mode}', text)
    show(text)
    ok = summary_ok(text)
    say(f'Metal test {"passed" if ok else "did not pass"}. Full log: {path}', 'success' if ok else 'error')
    require(ok, 'The Metal test did not pass; see the log above.')


# -------------------------------------------------------------------------------------------------------------- display

def display_preflight(phone: Phone) -> list:
    """Swap safety (fail closed): the swap path is only reviewed with the backlight driver, the panel driver and soft power
    all still off (the 'display, panel held' kernel test, --display d3)."""
    tree = phone.out('ioreg -l -w 0', 120)
    bad = []
    if '<class AppleMobileADBE0' not in tree:
        bad.append('no display driver (AppleMobileADBE0)')
    if '"backlight-control" = ' in tree or '<class AppleARMBacklight' in tree:
        bad.append('the backlight driver is running')
    if re.search(r'<class [A-Za-z]*Pinot', tree):
        bad.append('the panel driver (Pinot) is running')
    if '"DisplayWidth" = ' in tree:
        bad.append('display soft power is on')
    return bad


def display_test(project: Project, mode='probe', pattern=None, irq=False, trace=False, wait_mode=None, port=2222):
    """Run the colourbars test (probe = read-only, fill = draw into the current frame, swap = hand a new frame to the
    display driver; patterns vbars | bands | splash | solid:RRGGBB)."""
    require(mode in ('probe', 'fill', 'swap'), 'Display test mode is probe, fill or swap.')
    require(pattern is None or re.fullmatch(r'vbars|bands|splash|solid:[0-9a-fA-F]{6}', pattern), 'Unknown pattern.')
    require(wait_mode in (None, 0, 1), 'Wait mode is 0 or 1.')
    dest = require_assets(project, 'display/colourbars')
    with connect(project, port):
        phone = Phone(project, port)
        require_ios17(phone)
        if mode == 'swap':
            bad = display_preflight(phone)
            require(not bad, 'Swap refused (safety check): ' + '; '.join(bad)
                    + '. Swaps are only reviewed on the "display, panel held" kernel test.')
            say('Swap safety check passed.', 'success')
        phone.tmpfs('/mnt1', '200m')
        phone.out('mkdir -p /mnt1/cb')
        phone.push(dest / 'display/colourbars', 'cat > /mnt1/cb/colourbars && chmod 755 /mnt1/cb/colourbars')
        options = []
        if pattern:
            options += ['-p', pattern]
        if irq:
            options.append('-I')
        if trace:
            options.append('-K')
        if wait_mode is not None:
            options += ['-M', str(wait_mode)]
        say(f'Running colourbars {mode} {" ".join(options)} — watch the phone screen.')
        text = phone.out(f'cd /mnt1/cb && ./colourbars {" ".join(options)} {mode} 2>&1; echo EXIT=$?', 300)
    path = save_run(project, f'display-{mode}', text)
    show(text, limit=160 if irq else 80)
    ok = summary_ok(text)
    say(f'Display test {"passed" if ok else "did not pass"}. Full log: {path}', 'success' if ok else 'error')
    require(ok, 'The display test did not pass; see the log above.')


# -------------------------------------------------------------------------------------------------------------- battery

def battery_reading(project: Project, port=2222):
    """One battery gauge reading (read-only: temperature, voltage, current, charge)."""
    binary = build_battery_helper(project)
    with connect(project, port):
        phone = Phone(project, port)
        require_ios17(phone)
        phone.tmpfs('/mnt1', '200m')
        phone.push(binary, 'cat > /mnt1/plusra1n-battery && chmod 755 /mnt1/plusra1n-battery')
        rc, text = phone.sh('/mnt1/plusra1n-battery', 60)
    require(rc == 0 and text.strip(), 'The battery helper did not run (is this a "power" or later iOS 17 kernel test?).')
    say(text.strip(), 'success')
    found = re.search(r'temp_0\.1K=(\d+)', text)
    if found:
        celsius = int(found.group(1)) / 10 - 273.15
        say(f'Battery temperature {celsius:.1f} °C.', 'warning' if celsius >= 40 else 'success')
    return text


def charge_monitor(project: Project, port=2222):
    """The attended charging monitor (tools/battery/charge_monitor.py, read-only, stops at its limits)."""
    binary = build_battery_helper(project)
    script = project.root / 'tools/battery/charge_monitor.py'
    require(script.is_file(), 'Missing tools/battery/charge_monitor.py.')
    with connect(project, port):
        phone = Phone(project, port)
        require_ios17(phone)
        phone.tmpfs('/mnt1', '200m')
        phone.push(binary, 'cat > /mnt1/plusra1n-battery && chmod 755 /mnt1/plusra1n-battery')
        wrapper = tests_dir(project) / 'ssh-phone.sh'
        wrapper.write_text('#!/bin/sh\nexec ' + ' '.join(shlex.quote(str(a)) for a in phone.base()) + ' "$1"\n')
        os.chmod(wrapper, 0o700)
        log = runs_dir(project) / f'charge-{stamp()}.txt'
        say('Charging monitor running (stays attended; stop it any time). It stops by itself at its limits.', 'warning')
        result = subprocess.run(['python3', '-I', script, log, wrapper], env=phone.env())
    say(f'Charging monitor ended (log: {log}).', 'success' if result.returncode == 0 else 'error')
    require(result.returncode == 0, 'The charging monitor stopped at a limit: unplug the phone and check it.')


# --------------------------------------------------------------------------------------------------- Secure Enclave test

def sep_dir(project: Project) -> Path:
    path = tests_dir(project) / 'sep'
    path.mkdir(parents=True, exist_ok=True)
    return path


def latest_capture(project: Project) -> Path:
    captures = sorted(p for p in sep_dir(project).glob('capture-*') if (p / 'capture.json').is_file())
    require(captures, "No Secure Enclave capture yet: run 'ios17-test sep-capture' on the iOS 16.1 SSH ramdisk first.")
    return captures[-1]


def captured_sep_sha256(project: Project):
    """The sha256 of the phone's own sepOS recorded at capture time (any target of this board that has it)."""
    board = project.target.split('-')[0]
    for state in sorted((project.root / 'work/targets').glob(f'{board}-*/state.json')):
        try:
            capture = json.loads(state.read_text())['stages'].get('capture', {})
        except (OSError, ValueError, KeyError):
            continue
        hashes = capture.get('sep_hashes')
        if isinstance(hashes, dict) and hashes.get('sha256'):
            return hashes['sha256']
    return None


def mount_xart_preboot_readonly(phone: Phone):
    names = phone.out('for s in 3 6; do /System/Library/Filesystems/apfs.fs/apfs.util -p /dev/disk1s$s; echo; done', 60)
    require(names.split()[:2] == ['xART', 'Preboot'], f'disk1s3/disk1s6 are not xART/Preboot ({names.split()}); stopped.')
    phone.out('mkdir -p /mnt6 /mnt7; mount | grep -q " on /mnt7 " || mount_apfs -o ro /dev/disk1s3 /mnt7; '
              'mount | grep -q " on /mnt6 " || mount_apfs -o ro /dev/disk1s6 /mnt6', 60)
    mounts = phone.out('mount | grep -E " on /mnt[67] "', 30)
    lines = [l for l in mounts.splitlines() if l.strip()]
    if len(lines) != 2 or not all('read-only' in l for l in lines):
        phone.out('umount /mnt7; umount /mnt6', 30)
        raise PortError('xART/Preboot are not both mounted read-only; unmounted and stopped. ' + mounts.strip())


def gl_files(phone: Phone) -> list:
    listing = phone.out('ls -ln /mnt7', 30)
    return [(int(m.group(1)), m.group(2)) for m in re.finditer(r'\s(\d+)\s+\w+\s+\d+\s+[\d:]+\s+(\S+\.gl)$', listing, re.M)]


def nvram_snapshot(phone: Phone) -> tuple:
    text = phone.out('nvram -p', 30)
    generation = re.search(r'"Generation" = (\d+)', phone.out('ioreg -r -c IODTNVRAMDiags -l -w0', 60))
    return text, int(generation.group(1)) if generation else None


def sep_capture(project: Project, port=2222):
    """Boot A (iOS 16.1 SSH ramdisk, read-only): copy xART's gigalocker and the phone's sepOS to the Mac, record NVRAM,
    then build the RAM xART image the iOS 17 run uses."""
    folder = sep_dir(project) / f'capture-{stamp()}'
    (folder / 'xart').mkdir(parents=True)
    expected_sep = captured_sep_sha256(project)
    require(expected_sep, 'No recorded sepOS hash for this board (state.json stages.capture.sep_hashes); stopped before '
            'touching the phone.')
    with connect(project, port, clear_leftover=False):
        phone = Phone(project, port)
        require_ios16_ramdisk(phone)
        mount_xart_preboot_readonly(phone)
        try:
            gls = gl_files(phone)
            require(len(gls) == 1 and gls[0][0] == GL_SIZE, f'Expected one 6 MiB gigalocker in xART, found {len(gls)}.')
            name = gls[0][1]
            (folder / 'xart-attrs.txt').write_text(phone.out('ls -lan /mnt7; ls -lO /mnt7', 30))
            local = folder / 'xart' / name
            phone.pull(f'/mnt7/{name}', local)
            second = phone.remote_sha256(f'/mnt7/{name}')
            require(sha256(local) == second and local.stat().st_size == GL_SIZE, 'The two xART copies differ; stopped.')
            seps = phone.out('ls /mnt6/*/usr/standalone/firmware/sep-firmware.img4', 30).split()
            require(len(seps) == 1, f'Expected one sep-firmware.img4 on Preboot, found {len(seps)}.')
            phone.pull(seps[0], folder / 'sep.img4')
            sep_sha = sha256(folder / 'sep.img4')
            require(sep_sha == expected_sep,
                    f'Preboot sepOS {sep_sha[:12]}… differs from the captured one {expected_sep[:12]}…; stopped.')
            nvram, generation = nvram_snapshot(phone)
            require('oblit-inprogress' not in nvram, 'NVRAM has oblit-inprogress; stopped (do not run the SEP test).')
            (folder / 'nvram.txt').write_text(nvram)
        finally:
            phone.out('umount /mnt7; umount /mnt6', 60)
    image = folder / 'xart-ram.dmg'
    source = folder / 'xart-src'
    source.mkdir()
    shutil.copy2(folder / 'xart' / name, source / name)
    project.run(['hdiutil', 'create', '-quiet', '-size', '32m', '-fs', 'APFS', '-volname', 'xART', '-layout', 'NONE',
                 '-format', 'UDRW', '-srcfolder', source, image], timeout=300)
    shutil.rmtree(source)
    record = {'gl': name, 'gl_sha256': sha256(folder / 'xart' / name), 'sep_sha256': sep_sha,
              'nvram_generation': generation, 'image_sha256': sha256(image), 'at': time.strftime('%Y-%m-%dT%H:%M:%S')}
    (folder / 'capture.json').write_text(json.dumps(record, indent=2) + '\n')
    say(f'Capture saved (xART copied twice and matched, sepOS {sep_sha[:12]}…, NVRAM generation {generation}). '
        'Nothing was written to the phone. Next: boot the iOS 17 "storage link" kernel test and run the SEP test.', 'success')


# ------------------------------------------------------------------------------------------- xART backup (read-only)

GL_SLOT = 0x9000
XART_BASELINE = 'xart-baseline.json'  # in sep_dir: {"gl": name, "sha256": …}; the last verified copy (local only)


def gl_slot_table(data: bytes) -> list:
    """The used slots of a gigalocker file, each checked. Layout (same in the 15.8.8, 16.7.16 and 17.7.11 kernels,
    docs/ios17-logs/76-sep-xart-plan.md): 0x9000-byte slots; type at +1 (1-4), uuid at +2, payload length at +0x12
    (1..0x8000), CRC32 of the payload at +0x16, revision at +0x1a, payload at +0x22. Raises on any bad slot."""
    require(len(data) == GL_SIZE, f'The gigalocker copy is {len(data)} bytes, not {GL_SIZE}.')
    slots, seen = [], set()
    for index in range(len(data) // GL_SLOT):
        slot = data[index * GL_SLOT:(index + 1) * GL_SLOT]
        if not any(slot):
            continue
        kind, uuid = slot[1], slot[2:0x12]
        length = int.from_bytes(slot[0x12:0x16], 'little')
        require(1 <= kind <= 4 and 1 <= length <= 0x8000, f'Gigalocker slot {index} has an invalid header.')
        require(zlib.crc32(slot[0x22:0x22 + length]) == int.from_bytes(slot[0x16:0x1a], 'little'),
                f'Gigalocker slot {index} fails its CRC32.')
        require((kind, uuid) not in seen, f'Gigalocker slot {index} repeats a record id.')
        seen.add((kind, uuid))
        slots.append({'slot': index, 'type': kind, 'uuid': uuid.hex(), 'length': length,
                      'revision': int.from_bytes(slot[0x1a:0x22], 'little')})
    require(slots, 'The gigalocker copy holds no records.')
    return slots


def nx_xids(block0: bytes, descriptors: bytes) -> dict:
    """Container change detector: the xid in APFS block 0 and the newest container superblock in the checkpoint
    descriptor area (contiguous area only)."""
    require(len(block0) >= 0x78 and block0[0x20:0x24] == b'NXSB', 'Block 0 is not an APFS container superblock.')
    size = int.from_bytes(block0[0x24:0x28], 'little')
    newest = 0
    for offset in range(0, len(descriptors) - size + 1, size):
        block = descriptors[offset:offset + size]
        if block[0x20:0x24] == b'NXSB':
            newest = max(newest, int.from_bytes(block[0x10:0x18], 'little'))
    return {'block0_xid': int.from_bytes(block0[0x10:0x18], 'little'), 'newest_checkpoint_xid': newest or None}


def container_xids(phone: 'Phone', node='/dev/rdisk0s1'):
    """Read-only reads of the container's block 0 and checkpoint descriptor area (dd with if= only). None if the node
    does not hold an APFS container superblock."""
    block0 = phone.read_bytes(f'dd if={node} bs=4096 count=1 2>/dev/null', 60)
    if len(block0) < 0x78 or block0[0x20:0x24] != b'NXSB':
        return None
    blocks = int.from_bytes(block0[0x68:0x6c], 'little')
    base = int.from_bytes(block0[0x70:0x78], 'little', signed=True)
    if blocks & 0x80000000 or not 0 < base < 1 << 32 or not 0 < blocks <= 4096:
        return nx_xids(block0, b'')
    return nx_xids(block0, phone.read_bytes(f'dd if={node} bs=4096 skip={base} count={blocks} 2>/dev/null', 120))


def xart_readonly_mount(phone: 'Phone'):
    phone.out('mkdir -p /mnt7; mount_apfs -o ro /dev/disk1s3 /mnt7', 60)
    lines = [l for l in phone.out('mount', 30).splitlines() if ' on /mnt7 ' in l]
    if len(lines) != 1 or not lines[0].startswith('/dev/disk1s3 on /mnt7 ') or 'read-only' not in lines[0]:
        phone.out('umount /mnt7', 30)
        raise PortError('xART is not mounted read-only from /dev/disk1s3 on /mnt7; unmounted and stopped. ' + ' | '.join(lines))


def sep_backup(project: Project, port=2222, rebaseline=False, ask=input):
    """Read-only backup of xART on the iOS 16.1 SSH ramdisk (76-sep-xart-plan.md section 5). xART holds one file, the
    gigalocker; an APFS volume has no byte image of its own and the container is 15 GB, so the backup is that file, read
    three times (cat, dd, cat after a read-only remount), every slot CRC-checked, plus metadata, the snapshot list and the
    container xids before and after. Nothing is written to the phone: only `mount_apfs -o ro`, reads and `umount`."""
    folder = Path(tempfile.mkdtemp(prefix=f'backup-{stamp()}-', dir=sep_dir(project)))
    baseline_path = sep_dir(project) / XART_BASELINE
    baseline = json.loads(baseline_path.read_text()) if baseline_path.is_file() else None
    with connect(project, port, clear_leftover=False):
        phone = Phone(project, port)
        require_ios16_ramdisk(phone)
        mounted = phone.out('mount', 30)
        require(not re.search(r'^/dev/disk\d+s\d+ on ', mounted, re.M) and ' on /mnt7 ' not in mounted,
                'A storage volume (or /mnt7) is already mounted; stopped before mounting anything.\n' + mounted.strip())
        require('"sep-booted" = No' in phone.out('ioreg -r -c AppleSEPManager -w0 | grep sep-booted', 60),
                'The SEP is not reported as off (sep-booted = No); stopped before mounting xART.')
        require(phone.out('/System/Library/Filesystems/apfs.fs/apfs.util -p /dev/disk1s3', 30).split()[:1] == ['xART'],
                'disk1s3 is not the xART volume; stopped.')
        nvram, generation = nvram_snapshot(phone)
        require('oblit-inprogress' not in nvram, 'NVRAM has oblit-inprogress; stopped.')
        uuid = re.search(r'"IOPlatformUUID" = "([0-9A-F-]{36})"',
                         phone.out('ioreg -d2 -c IOPlatformExpertDevice -w0 | grep IOPlatformUUID', 30))
        require(uuid, 'Could not read the IOPlatformUUID (the gigalocker name); stopped.')
        xids_before = container_xids(phone)
        reads = {}
        xart_readonly_mount(phone)
        try:
            gls = gl_files(phone)
            require(len(gls) == 1 and gls[0][0] == GL_SIZE, f'Expected one 6 MiB gigalocker in xART, found {gls}.')
            name = gls[0][1]
            require(name == uuid.group(1) + '.gl', f'The gigalocker {name} is not named after this boot\'s IOPlatformUUID.')
            (folder / 'xart-metadata.txt').write_text(
                phone.out('ls -laeO@iR /mnt7; echo; stat -x /mnt7/' + shlex.quote(name) + '; echo; echo snapshots:; snaputil -l /mnt7', 60))
            phone.pull(f'/mnt7/{name}', folder / 'read1.gl')
            (folder / 'read2.gl').write_bytes(phone.read_bytes(f'dd if=/mnt7/{shlex.quote(name)} bs=1048576 2>/dev/null'))
            phone.out('umount /mnt7', 30)
            xart_readonly_mount(phone)
            phone.pull(f'/mnt7/{name}', folder / 'read3.gl')
        finally:
            phone.out('umount /mnt7', 30)
        xids_after = container_xids(phone)
    for index in (1, 2, 3):
        reads[index] = sha256(folder / f'read{index}.gl')
    require(len(set(reads.values())) == 1, f'The three reads of the gigalocker differ ({reads}); stopped.')
    slots = gl_slot_table((folder / 'read1.gl').read_bytes())
    for index in (2, 3):
        (folder / f'read{index}.gl').unlink()
    (folder / 'read1.gl').rename(folder / name)
    digest = reads[1]
    record = {'gl': name, 'sha256': digest, 'size': GL_SIZE, 'slots': slots, 'nvram_generation': generation,
              'container_before': xids_before, 'container_after': xids_after,
              'baseline': baseline, 'matches_baseline': bool(baseline) and baseline.get('sha256') == digest,
              'at': time.strftime('%Y-%m-%dT%H:%M:%S')}
    (folder / 'backup.json').write_text(json.dumps(record, indent=2) + '\n')
    (folder / 'nvram.txt').write_text(nvram)
    for path in folder.iterdir():
        path.chmod(0o600)
    if baseline and not record['matches_baseline']:
        if not rebaseline:
            raise PortError(f'xART changed since the last verified copy ({baseline.get("sha256", "?")[:12]}… → {digest[:12]}…). '
                            f'Both copies are kept ({folder}); stopped. Nothing approved should have written xART. '
                            'Only after a restore: run sep-backup --rebaseline.')
        # 78 section 34 / app reinstall flow: after a restore xART is new; the owner confirms, the old baseline is kept.
        from .confirm import confirm_action
        confirm_action(f'xART differs from the last verified copy ({baseline.get("sha256", "?")[:12]}… -> {digest[:12]}…). '
                       'That is expected only after a restore. Record this copy as the new baseline (the old one is kept)?',
                       'NEW XART BASELINE', ask=ask)
        baseline_path.rename(baseline_path.with_name(f'xart-baseline.before-{stamp()}.json'))
        baseline = None
    if not baseline:
        baseline_path.write_text(json.dumps({'gl': name, 'sha256': digest, 'source': str(folder)}, indent=2) + '\n')
    say(f'xART backed up read-only: {name}, sha256 {digest[:12]}…, read three times and matched, {len(slots)} records '
        f'CRC-checked{", same as the last verified copy" if baseline else ""}. Saved in {folder}. Nothing was written.',
        'success')
    return record


def sep_run(project: Project, port=2222, watch_seconds=120, load_timeout=180):
    """Boot B (iOS 17, storage-link kernel: no storage visible): start the phone's own sepOS against a RAM copy of xART.

    The image is attached with `hdik -nomount /mnt9/xart-ram.dmg` (the ramdisk's hdik has no -shadow: it prints "-shadow
    option not supported" and exits). Run 1 (REHOST.md "T2 run 1") got EACCES on the read-write mount; until that cause is
    found this run stops at the read-write gate, before any SEP step. Before any step that can write, the mounted xART must
    be positively on the disk image (ram_disk_check), /mnt9 must still be a tmpfs, and Effaceable / IONVRAM must still be
    absent. After the load: SSH loss and alarm / no-go lines in the live kernel log end the run at once."""
    bundle = e1_bundle_check(project)
    capture = latest_capture(project)
    record = json.loads((capture / 'capture.json').read_text())
    expected = captured_sep_sha256(project)
    require(expected and record.get('sep_sha256') == expected and sha256(capture / 'sep.img4') == expected,
            'The capture\'s sepOS does not match the sepOS hash recorded at install capture (state.json); stopped.')
    folder = capture / f'run-{stamp()}'
    folder.mkdir()
    log = []
    (folder / 'bundle.json').write_text(json.dumps(bundle, indent=2) + '\n')

    def note(name, text):
        (folder / f'{name}.txt').write_text(text)
        log.append(f'== {name}\n{text}')

    summary = {'mode': 'full', 'at': time.strftime('%Y-%m-%dT%H:%M:%S'), 'sepos_sha256_prefix': expected[:12],
               'kernel_raw_prefix': bundle['kernel_raw_sha256'][:12], 'devicetree_patches': bundle['devicetree_patches'],
               'load_attempted': False, 'ssh_lost': False}
    stream, watch, image_same = None, [], None
    try:
        with connect(project, port, clear_leftover=False):
            phone = Phone(project, port)
            try:
                summary['b0'] = b0_checks(phone, note)
                uuid = re.search(r'"IOPlatformUUID" = "([0-9A-F-]+)"',
                                 phone.out('ioreg -rd1 -c IOPlatformExpertDevice -w0'))
                require(uuid and f'{uuid.group(1)}.gl' == record['gl'],
                        'The host UUID does not match the captured gigalocker; stopped.')
                say('Checks passed: iOS 17 RAM boot, no storage / Effaceable / IONVRAM, SEP not started, UUID matches.',
                    'success')
                phone.tmpfs('/mnt1', '64m')
                phone.tmpfs('/mnt9', '128m')
                phone.out('cp /usr/local/bin/plusra1n-dmesg /mnt1/ && chmod 755 /mnt1/plusra1n-dmesg')
                phone.push(capture / 'sep.img4', 'cat > /mnt9/sep.img4')
                phone.push(capture / 'xart-ram.dmg', 'cat > /mnt9/xart-ram.dmg')
                require(phone.remote_sha256('/mnt9/sep.img4') == expected
                        and phone.remote_sha256('/mnt9/xart-ram.dmg') == record['image_sha256'],
                        'Copies on the phone differ; stopped.')
                before = phone.out('ls /dev/disk* 2>&1')
                note('disks-before-attach', before)
                require(not storage_problems(before),
                        'Disk nodes exist (or "ls /dev/disk*" did not answer "No such file") before the RAM image is '
                        'attached; stopped.')
                attached = phone.out('hdik -nomount /mnt9/xart-ram.dmg 2>&1; echo HDIK_END; ls /dev/disk* 2>&1', 120)
                note('hdik', attached)
                hdik_out = attached.split('HDIK_END')[0]
                require('not supported' not in attached and disk_nodes(attached),
                        'hdik did not attach the RAM image: ' + hdik_out.strip()[-200:])
                media = phone.out('ioreg -r -c IOMedia -w0 | grep "+-o" | sed "s/<class.*//"')
                note('media', media)
                require('NVMe' not in media and 'Apple disk image Media' in media,
                        'Unexpected disks after attaching the image; stopped.')
                volumes = phone.out('for d in /dev/disk*s1; do echo $d $(/System/Library/Filesystems/apfs.fs/apfs.util '
                                    '-p $d); done')
                xart = [l.split()[0] for l in volumes.splitlines() if l.strip().endswith(' xART')]
                require(len(xart) == 1, f'Expected one xART volume in the RAM image, found {len(xart)}.')
                ram_disk_check(phone, xart[0], note)
                rc, mounted = phone.sh(f'mkdir -p /mnt7; mount_apfs {xart[0]} /mnt7 2>&1; mount | grep " on /mnt7 "')
                note('mount', mounted)
                require(' on /mnt7 ' in mounted and 'read-only' not in mounted,
                        'The RAM xART copy could not be mounted read-write (as in REHOST.md "T2 run 1": the cause of '
                        'that EACCES is still open). Stopped before starting the Secure Enclave; nothing else was done.')
                on_mnt7 = re.search(r'^(/dev/disk\S+) on /mnt7 ', mounted, re.M)
                require(on_mnt7 and on_mnt7.group(1) == xart[0],
                        f'/mnt7 is not the checked RAM xART volume ({mounted.strip()}); stopped.')
                ram_disk_check(phone, on_mnt7.group(1), note)
                probe_rc, probe = phone.sh('touch /mnt7/.plusra1n_rwtest && rm -f /mnt7/.plusra1n_rwtest && echo RW_OK')
                note('write-probe', probe)
                require(probe_rc == 0 and 'RW_OK' in probe,
                        'The RAM xART volume is not writable; stopped before the Secure Enclave.')
                gl = record['gl']
                phone.out(f'chown 0:0 /mnt7/{gl}; chmod 600 /mnt7/{gl}')
                stream = DmesgStream(phone, folder / 'dmesg-stream.raw')
                stream.start()
                print_owner_rules()
                confirm_action('All checks passed (xART is the RAM image, writable, on the disk-image device; live kernel '
                               'log running). Next: start the phone\'s own Secure Enclave software against the RAM copy of '
                               'xART (RAM only; a hang or panic needs a force reset, a DFU restore is the worst case).',
                               'LOAD SEP')
                ram_disk_check(phone, xart[0], note)
                held_checks(phone, note, 'effaceable-nvram-before-init')
                mounts = phone.out('mount | grep -E " on /mnt[79] "', 30)
                note('mounts-before-init', mounts)
                now7 = re.search(r'^(/dev/disk\S+) on /mnt7 \(([^)]*)\)', mounts, re.M)
                require(now7 and now7.group(1) == xart[0] and 'read-only' not in now7.group(2),
                        f'/mnt7 is no longer the checked read-write RAM xART volume ({mounts.strip()}); stopped.')
                require(re.search(r' on /mnt9 \(tmpfs', mounts), '/mnt9 is no longer a RAM tmpfs; stopped.')
                early = live_stop(stream)
                require(not early, f'The live kernel log shows {early}; stopped before the Secure Enclave.')
                summary['load_attempted'] = True
                rc, init, lost = run_watched(phone, '/usr/libexec/seputil --gigalocker-init 2>&1', 120, stream)
                note('gigalocker-init', f'rc={rc}\n{init}')
                if lost or phone_gone(rc):
                    ssh_lost_now(summary, already_said=lost)
                else:
                    require('completed' in init.lower(), 'Gigalocker initialisation did not complete; stopped before '
                            'loading. Photograph the screen, then force reset (Side + Home ~10 s).')
                    loaded(phone, stream, summary, note, load_timeout)
                if not summary['ssh_lost']:
                    watch = watch_sep(phone, stream, watch_seconds, SEP_POLL + '; /usr/libexec/seputil --ping 2>&1 | '
                                      'head -1', summary)
                    note('watch', '\n'.join(watch))
                if not summary['ssh_lost'] and not summary.get('live_stop'):
                    note('securitymode', phone.out('/usr/libexec/seputil --securitymode 2>&1', 60))
                    note('drivers', phone.out('for c in AppleSEPManager AppleSEPKeyStore AppleSEPXART '
                                              'AppleCredentialManager; do echo "== $c"; ioreg -r -c $c -w0 | head -4; '
                                              'done', 120))
                    note('dmesg-after-watch', phone.out('/mnt1/plusra1n-dmesg', 60))
                    phone.pull(f'/mnt7/{gl}', folder / 'gl-after.bin')
                    image_same = phone.remote_sha256('/mnt9/xart-ram.dmg') == record['image_sha256']
            finally:
                if stream:
                    stream.stop(remote=not summary['ssh_lost'])
                    (folder / 'dmesg-stream.txt').write_text('\n'.join(stream.lines()) + '\n')
    except PortError as error:
        summary['stopped'] = str(error)
        interrupted_after_load(summary)
        raise
    except BaseException:
        interrupted_after_load(summary)
        raise
    finally:
        stream_text = (folder / 'dmesg-stream.txt').read_text() if (folder / 'dmesg-stream.txt').is_file() else ''
        summary.update(classify_sep_log(stream_text + '\n' + '\n'.join(log)))
        after = folder / 'gl-after.bin'
        summary.update(sep_booted_at_end=any('= Yes' in line for line in watch[-3:]), watch=watch[-5:],
                       ram_gl_changed=(sha256(after) != record['gl_sha256']) if after.is_file() else None,
                       pushed_image_unchanged=image_same)
        (folder / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    booted = summary['sep_booted_at_end']
    changed = summary['ram_gl_changed']
    say(f'SEP test finished: verdict {summary["verdict"].upper()}; sep-booted {"Yes" if booted else "No"} at the end; '
        + ('SSH was lost; ' if summary['ssh_lost'] else '')
        + ('stopped on ' + summary['live_stop'] + '; ' if summary.get('live_stop') else '')
        + 'the RAM xART copy was ' + {True: 'changed by the SEP', False: 'not changed', None: 'not read back'}[changed]
        + '; the pushed image ' + {True: 'is unchanged', False: 'CHANGED', None: 'was not re-checked'}[image_same]
        + f'. Logs: {folder}. Now: photograph the screen if it shows a panic, then force reset (Side + Home ~10 s). Next boot '
        "(iOS 16.1 SSH ramdisk + 'ios17-test sep-verify') only when asked.", 'success' if booted else 'warning')
    return summary


def sep_verify(project: Project, port=2222):
    """Boot C (iOS 16.1 SSH ramdisk, read-only): the real xART gigalocker and NVRAM must be unchanged since the capture."""
    capture = latest_capture(project)
    record = json.loads((capture / 'capture.json').read_text())
    with connect(project, port, clear_leftover=False):
        phone = Phone(project, port)
        require_ios16_ramdisk(phone)
        mount_xart_preboot_readonly(phone)
        try:
            gls = gl_files(phone)
            now = phone.remote_sha256(f'/mnt7/{record["gl"]}')
            nvram, generation = nvram_snapshot(phone)
        finally:
            phone.out('umount /mnt7; umount /mnt6', 60)
    (capture / f'verify-{stamp()}.txt').write_text(nvram)
    same_gl = now == record['gl_sha256'] and len(gls) == 1
    same_nvram = nvram == (capture / 'nvram.txt').read_text()
    say(f'xART gigalocker {"unchanged" if same_gl else "CHANGED"}; NVRAM variables {"unchanged" if same_nvram else "CHANGED"}; '
        f'generation {record["nvram_generation"]} -> {generation} (iBoot and the 16.1 ramdisk add a few per boot).',
        'success' if same_gl and same_nvram else 'error')
    require(same_gl and same_nvram, 'Something on storage changed since the capture; keep the logs and stop.')


# ------------------------------------------------------------------------------------ SEP: shared checks and log tools

# The E1 "storage link" kernel (ios17-kernel --trailer monitor16 --fb-ladder --userland 17 --pmu --sn2400 --charging
# --pcie e1): raw sha256 after the 2026-12-04 R2 slot move (REHOST.md "T2 run 1" and the 2026-12-06 kernel-build check).
# SEP_TEST_PLAN.md still names the older 6d3a52ce. Only this 12-hex prefix is recorded anywhere; pin it in full once the
# morning rebuild prints the whole hash.
E1_LINK_RAW = '70dde81a7d25'
# What the kernel-swap bundle's boot-args must keep (ios17-sep-investigation.md "Next experiment": never the H7
# panic-reboot set). The iBEC patch IB17-2 overwrites "keepsyms=1 panic=0" in place, so only these are checked at runtime.
E1_BOOT_ARGS = ('rd=md0', 'wdt=-1', 'panic-wait-forever=1')
NOSEP_DT = 'NOSEP-1_hide_sep_from_mobilegestalt'
# seputil's output goes to a tmpfs file, not a pipe: `| head` could SIGPIPE seputil mid-load, and LOAD_RC is seputil's own.
SEP_LOAD = ('/usr/libexec/seputil --load /mnt9/sep.img4 > /mnt1/load.txt 2>&1; echo "LOAD_RC=$?"; head -40 /mnt1/load.txt; '
            'echo LOAD_RETURNED')
# The manager node only (-d1): sep-booted is AppleSEPManager's own property (2026-12-06 B-sep-before.txt); no subtree dump.
SEP_POLL = 'ioreg -r -d1 -w0 -c AppleSEPManager | grep sep-booted'
STORAGE_PROBE = 'ioreg -r -c AppleEmbeddedNVMeController -w0 | head -3; echo NVME_END; ls /dev/disk* 2>&1; mount'
# Ends by itself (about 15 min at most) or when the stop file appears; cpus=1, so twice a second, 300 lines per read.
DMESG_LOOP = ('n=0; while [ $n -lt 1800 ] && [ ! -e {stop} ]; do /mnt1/plusra1n-dmesg | tail -300; echo -----; '
              'sleep 0.5; n=$((n+1)); done')
SSH_LOST = 'SSH LOST. Photograph the screen now, then force reset within about 60 s (Side + Home ~10 s).'

# Kernel log strings (ios17-sep-investigation.md "Expected signal"; SEP_TEST_PLAN.md sections 6-7).
# In boot order (kernel strings in the k57 kernel.raw). Only "SEP/OS is alive" is a go: the earlier ones are printed before
# BootTmmManifest / IMG4 can still fail, and every "SEP Boot Failure: ..." is a panic string that shows on the screen,
# not in the streamed log.
SEP_GO = ('SEP accepted Tz0', 'SEP booting', 'SEP accepted TMM manifest', 'SEP accepted patches', 'SEP accepted IMG4',
          'starting trace boot timer', 'SEP/OS is alive')
SEP_NO_GO = (('SEP ROM timeout', r'SEP ROM timeout'), ('SEP Boot Failure', r'SEP Boot Failure'),
             ('SEP/OS failed at stage', r'SEP/OS failed to \S+ at stage \d+'),
             ('SEP bootstrap failed', r'SEP bootstrap failed'),
             ('BootTmmManifest failed', r'BootTmmManifest failed'), ('epoch assert', r'EPOCH_COUNT\s*=='),
             ('bncn error', r'(?i)bncn.*(?:error|fail|assert)|(?:error|fail|assert).*bncn'))
SEP_MANIFEST = ('Sending MANIFEST', 'Error return on MANIFEST', 'Timeout on MANIFEST', 'SEP Panic', 'AppleSEPManager panic for')
SEP_ALARMS = r'Detected oblit-inprogress|AppleEmbeddedNVMe|IONVMe|NANDStatus|AppleEffaceable|nvmefwupdater|newfs|fsck_apfs'


def disk_nodes(text: str) -> list:
    """BSD disk names (disk0, disk1s1, ...) named anywhere in `ls /dev/disk*` / `mount` output."""
    return sorted(set(re.findall(r'/dev/(disk\d+(?:s\d+)*)', text)))


def storage_problems(text: str) -> list:
    """Output of STORAGE_PROBE -> what shows storage is reachable (empty list = none, as on the E1 kernel)."""
    problems = []
    if re.search(r'AppleEmbeddedNVMe|IONVMe', text):
        problems.append('an NVMe controller is attached')
    if disk_nodes(text):
        problems.append('disk nodes exist: ' + ', '.join(disk_nodes(text)))
    if 'No such file' not in text:
        problems.append('"ls /dev/disk*" did not answer "No such file"')
    return problems


def b0_checks(phone, note, ram_image=False) -> dict:
    """Phase B0 (SEP_TEST_PLAN.md steps 12-15, abort rules section 7), read-only: an iOS 17 RAM boot with the E1 boot
    arguments, no storage, no Effaceable, no IONVRAM resource, the SEP not started, one xART devicetree node.
    ram_image=True (sep-ram --reuse-ram-xart): disk nodes may exist; the caller proves with ram_disk_check that every one
    of them is this boot's RAM disk image before anything else runs. An NVMe controller is still a stop."""
    require_ios17(phone)
    args = phone.out('sysctl -n kern.bootargs', 30)
    note('bootargs', args)
    missing = [a for a in E1_BOOT_ARGS if a not in args.split()]
    require(not missing, f'The booted kernel arguments lack {" ".join(missing)} (not the E1 kernel-swap bundle); stopped.')
    storage = phone.out(STORAGE_PROBE)
    note('storage-before', storage)
    problems = storage_problems(storage)
    if ram_image:
        problems = [p for p in problems if not p.startswith(('disk nodes exist', '"ls /dev/disk*"'))]
    require(not problems, f'Storage is visible on this boot ({"; ".join(problems)}). The SEP test needs the iOS 17 '
            '"storage link" (E1) kernel: nothing ran; force-reset.')
    held_checks(phone, note)
    sep = phone.out('ioreg -r -d1 -w0 -c AppleSEPManager | grep -E "sep-booted|class"')
    note('sep-before', sep)
    booted = re.findall(r'"sep-booted" = (\w+)', sep)
    require(booted == ['No'], f'The Secure Enclave is not in the expected not-booted state ({booted or "no answer"}); stopped.')
    dt = phone.out('ioreg -p IODeviceTree -n xART -w0 | grep -c "o xART"').strip()
    require(dt == '1', f'Expected exactly one xART devicetree node, found {dt or "none"}; stopped.')
    dt_info = phone.out('ioreg -p IODeviceTree -r -d1 -n iop-sep-nub -w0 | grep -E "rsepfirmware|sepfw"; '
                        'ioreg -p IODeviceTree -r -d1 -n chosen -w0 | grep -E "protected-data-access|sepfw-load-at-boot"; '
                        'echo NSP=$(ioreg -p IODeviceTree -n nsp -w0 | grep -c "o nsp")')
    note('sep-dt', dt_info)
    return {'bootargs': 'E1', 'storage': 'ram image only' if ram_image else 'none', 'effaceable': 'none', 'ionvram': 'not published', 'sep_booted': 'No',
            'xart_dt_node': 1, 'dt_sep_node_renamed_nsp': 'NSP=1' in dt_info.replace(' ', '')}


def b0_stock_checks(phone, note, boot_args: str) -> dict:
    """78 section 20, the stock 15.8.8 no-storage SSHRD version of b0_checks (read-only): Darwin 21, the stock ramdisk
    boot arguments, the devicetree storage holds live (apcie,h8000), no PCIe / NVMe-MMU driver, no disk nodes, no NVMe,
    no Effaceable, no IONVRAM resource, the SEP not started, one xART devicetree node."""
    major = phone.darwin_major()
    require(major == 21, f'This baseline needs the stock 15.8.8 ramdisk (Darwin 21); the phone is on Darwin {major}; stopped.')
    args = phone.out('sysctl -n kern.bootargs', 30)
    note('bootargs', args)
    require(args.split() == boot_args.split(), f'The booted arguments are not the stock ramdisk ones ({args.strip()}); stopped.')
    storage = phone.out(STORAGE_PROBE)
    note('storage-before', storage)
    problems = storage_problems(storage)
    require(not problems, f'Storage is visible on this boot ({"; ".join(problems)}): not the no-storage bundle. Nothing '
            'ran; force-reset.')
    pcie = phone.out('ioreg -r -c AppleS8000PCIe -w0 | head -2; ioreg -r -c AppleNVMeMMU -w0 | head -2; echo PCIE_END; '
                     'ioreg -p IODeviceTree -r -d1 -n apcie -w0 | grep compatible', 60)
    note('pcie-held', pcie)
    head, _, dt = pcie.partition('PCIE_END')
    require('AppleS8000PCIe' not in head and 'AppleNVMeMMU' not in head, 'A PCIe or NVMe-MMU driver is attached; stopped.')
    require('apcie,h8000' in dt and 'apcie,s8000' not in dt, 'The live devicetree does not carry the apcie hold; stopped.')
    held_checks(phone, note)
    sep = phone.out('ioreg -r -d1 -w0 -c AppleSEPManager | grep -E "sep-booted|class"')
    note('sep-before', sep)
    booted = re.findall(r'"sep-booted" = (\w+)', sep)
    require(booted == ['No'], f'The Secure Enclave is not in the expected not-booted state ({booted or "no answer"}); stopped.')
    dt_count = phone.out('ioreg -p IODeviceTree -n xART -w0 | grep -c "o xART"').strip()
    require(dt_count == '1', f'Expected exactly one xART devicetree node, found {dt_count or "none"}; stopped.')
    return {'bootargs': 'stock ramdisk', 'storage': 'none (apcie held)', 'effaceable': 'none', 'ionvram': 'not published',
            'sep_booted': 'No', 'xart_dt_node': 1}


def stock_nostorage_check(project: Project) -> dict:
    """Mac side for the stock baseline: the no-storage bundle verifies, and the last recorded stock SSHRD boot used it
    (no_storage, SSH verified) after it was built. Nothing touches the phone."""
    from .sshrd import STOCK_NOSTORAGE, check_stock_sshrd
    folder, record, _ = check_stock_sshrd(project, STOCK_NOSTORAGE)
    stages = project.read_state().get('stages', {})
    boot, build = stages.get('boot-stock-sshrd') or {}, stages.get('prepare-stock-sshrd-nostorage') or {}
    require(boot.get('no_storage') is True and boot.get('ssh_verified') is True and boot.get('at'),
            'The last recorded stock SSHRD boot was not the no-storage bundle with SSH verified. Boot it with '
            '"boot-stock-sshrd --no-storage" first.')
    require(build.get('at') and _when(boot['at']) >= _when(build['at']),
            'The no-storage bundle was rebuilt after the last boot; stopped.')
    return {'nosep_dt': False, 'kernel_raw_sha256': record['images_built_without_phone']['kernelcache.img4']['sha256'],
            'devicetree_patches': ['HOLD ' + h[2] for h in record['devicetree_holds']], 'boot_args': record['boot_args']}


def held_checks(phone, note, name='effaceable-nvram'):
    """No Effaceable storage class and no published IONVRAM resource (ioreg must be seen answering)."""
    held = phone.out('for c in AppleEffaceableStorage AppleEffaceableBlockDevice; do ioreg -r -c $c -w0 | head -2; done; '
                     'echo EFF_END; ioreg -rd1 -c IOResources -w0', 60)
    note(name, held)
    require('IOResources' in held, 'Could not read IOResources; stopped.')
    require('AppleEffaceable' not in held.split('EFF_END')[0], 'Effaceable storage is published on this boot; stopped.')
    require(not re.search(r'"IONVRAM"\s*=', held), 'The IONVRAM resource is published (NVRAM has a backing store on this '
            'boot); stopped.')


def ram_disk_check(phone, device: str, note, whole=False, name='ram-disk-check'):
    """Owner rule for any SEP step that can write: `device` must be a volume of the RAM disk image (an IOHDIXController
    descendant) and every /dev/disk* node on the phone must belong to that image. On E1 no storage node exists, so the
    image itself becomes disk0 (2026-12-06 B-hdik.txt): the proof is membership in the disk-image tree, not the number.
    whole=True also accepts the image's whole-disk node (for the format step of sep-ram)."""
    require(re.fullmatch(r'/dev/disk\d+s\d+(?:s1)?', device or '') or (whole and re.fullmatch(r'/dev/disk\d+', device or '')),
            f'{device!r} is not a {"node" if whole else "volume node"} of the RAM image; stopped.')
    text = phone.out('ls /dev/disk* 2>&1; echo HDIX_BEGIN; ioreg -r -c IOHDIXController -l -w0 | grep "BSD Name"; '
                     'echo HDIX_END; ioreg -r -c AppleEmbeddedNVMeController -w0 | head -3', 60)
    note(name, text)
    nodes_part, _, rest = text.partition('HDIX_BEGIN')
    image_part, _, nvme_part = rest.partition('HDIX_END')
    image = set(re.findall(r'"BSD Name" = "(disk\d+(?:s\d+)*)"', image_part))
    nodes = set(disk_nodes(nodes_part))
    require(image, 'No disk-image device (IOHDIXController) is attached; stopped before the Secure Enclave.')
    require(device[len('/dev/'):] in image, f'{device} is not on the RAM disk image; stopped before the Secure Enclave.')
    require(nodes <= image, f'Disk nodes that are not the RAM image exist ({", ".join(sorted(nodes - image))}); '
            'stopped before the Secure Enclave.')
    require('AppleEmbeddedNVMeController' not in nvme_part, 'An NVMe controller is attached; stopped.')


def e1_bundle_check(project: Project) -> dict:
    """Mac side: the kernel-swap bundle the phone booted is the E1 storage-link kernel (receipt kernel raw), its files
    still match its receipt, its boot-args keep the E1 set, and the last recorded SSH-ramdisk boot used it after it was
    built. Nothing touches the phone."""
    from .sshrd import kernel_swap_folder
    board = project.target.split('-')[0]
    kernel_target = f'{board}-21H461'
    folder = kernel_swap_folder(project, kernel_target)
    receipt_file = folder / 'receipt.json'
    require(receipt_file.is_file(), f'No iOS 17 kernel-swap bundle for {board} yet. Build the E1 storage-link kernel and '
            'its bundle first (see the morning commands).')
    receipt = json.loads(receipt_file.read_text())
    raw = receipt.get('kernel_raw_sha256') or ''
    require(raw.startswith(E1_LINK_RAW), f'The kernel-swap bundle carries kernel {raw[:12] or "?"}…, not the E1 storage-link '
            f'kernel {E1_LINK_RAW}…. Rebuild: ios17-kernel --trailer monitor16 --fb-ladder --userland 17 --pmu --sn2400 '
            '--charging --pcie e1, then build ios16-sshrd --kernel-from ' + kernel_target + ' --replace --keep-sep-node. If the rebuilt '
            'raw differs, stop and find out why before any boot.')
    require(str(receipt.get('userland')) == '17', 'The kernel-swap bundle is not the iOS 17 userland one; stopped.')
    shipped = ((receipt.get('images') or {}).get('kernelcache.img4') or {}).get('sha256')
    require(shipped and (folder / 'kernelcache.img4').is_file() and sha256(folder / 'kernelcache.img4') == shipped,
            'The bundle\'s kernelcache.img4 does not match its receipt; stopped.')
    args = (receipt.get('boot_args') or '').split()
    require(all(a in args for a in E1_BOOT_ARGS), f'The bundle\'s boot-args lack {E1_BOOT_ARGS}; stopped.')
    stages = project.read_state().get('stages', {})
    boot, build = stages.get('boot-ios16-sshrd') or {}, stages.get(f'build-ios16-sshrd-kernel-{kernel_target}') or {}
    require(boot.get('kernel_from') == kernel_target and boot.get('at'),
            'The last recorded SSH-ramdisk boot was not the iOS 17 kernel-swap bundle. Boot it with '
            f'"boot ios16-sshrd --kernel-from {kernel_target}" first.')
    require(build.get('at') and _when(boot['at']) >= _when(build['at']),
            'The kernel-swap bundle was rebuilt after the last boot, so the phone may be running an older kernel; stopped.')
    patches = list(receipt.get('devicetree_patches') or [])
    return {'kernel_raw_sha256': raw, 'kernelcache_img4_sha256': shipped, 'boot_args': receipt.get('boot_args'),
            'devicetree_patches': patches, 'nosep_dt': NOSEP_DT in patches, 'booted_at': boot['at'], 'built_at': build['at'],
            'folder': str(folder)}


def bundle_trusts(folder: Path, cdhash: str) -> bool:
    """Whether a bundle's own trustcache.img4 (the one sent to the phone) lists `cdhash` (40 hex)."""
    from .img4 import split_image
    from .trustcache import im4p_trustcache_payload, parse_trustcache
    im4p = split_image((Path(folder) / 'trustcache.img4').read_bytes())[0]
    _, payload = im4p_trustcache_payload(im4p)
    wanted = bytes.fromhex(cdhash)
    return any(entry == wanted for entry, _ in parse_trustcache(payload).entries)


def _when(text: str):
    from datetime import datetime, timezone
    value = datetime.fromisoformat(str(text).replace('Z', '+00:00'))
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


class DmesgStream:
    """The live kernel log (SEP_TEST_PLAN.md step 20): plusra1n-dmesg is a one-shot read of the log buffer, so it is
    looped on the phone and streamed to a Mac file, started (and seen working) before the load."""

    def __init__(self, phone, raw: Path):
        self.phone, self.raw, self.process = phone, raw, None
        self.stop_file = f'/mnt1/dmesg.stop.{os.getpid()}.{int(time.time())}'   # new per run: no rm on the phone

    def start(self, wait=20):
        self.process = self.phone.stream(DMESG_LOOP.format(stop=self.stop_file), self.raw)
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            text = self.raw.read_text(errors='replace') if self.raw.is_file() else ''
            if '-----' in text and any(l.strip() and l != '-----' for l in text.splitlines()):
                say('Live kernel log running (Mac file: ' + self.raw.name + ').', 'success')
                return
            if self.process.poll() is not None:
                break
            time.sleep(0.5)
        self.stop()
        raise PortError('The live kernel log did not start (no output from /mnt1/plusra1n-dmesg); stopped before the '
                        'Secure Enclave load.')

    def stop(self, remote=True):
        """End the phone-side loop (stop file in tmpfs; skipped when SSH is lost) and our own local ssh process group."""
        if self.process is None:
            return
        if remote:
            try:
                self.phone.sh(f': > {self.stop_file}', 10)
            except PortError:
                pass
        if self.process.poll() is not None:
            return
        pid = getattr(self.process, 'pid', None)
        try:
            own_group = isinstance(pid, int) and os.getpgid(pid) == pid   # started with start_new_session=True
        except OSError:
            own_group = False

        def signal_it(number, fallback):
            if own_group:
                try:
                    os.killpg(pid, number)
                except ProcessLookupError:
                    pass
            else:
                fallback()

        signal_it(signal.SIGTERM, self.process.terminate)
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            signal_it(signal.SIGKILL, self.process.kill)
            self.process.wait(timeout=5)

    def dead(self) -> bool:
        return self.process is not None and self.process.poll() is not None

    def lines(self) -> list:
        """Each line once, separators dropped (awk '$0 != "-----" && !seen[$0]++')."""
        text = self.raw.read_text(errors='replace') if self.raw.is_file() else ''
        seen, out = set(), []
        for line in text.splitlines():
            if line != '-----' and line not in seen:
                seen.add(line)
                out.append(line)
        return out


def classify_sep_log(text: str) -> dict:
    """Go / partial / no-go / inconclusive from the kernel log (ios17-sep-investigation.md "Expected signal"). Go: "SEP/OS
    is alive". Partial: earlier boot lines only (Tz0, booting, TMM manifest, IMG4, ...): the SEP started but the panic
    photo decides. No-go: a ROM timeout, boot failure, failed stage, bootstrap failure, BootTmmManifest, epoch or bncn
    error. Silence is inconclusive, never no-go. A MANIFEST error/panic after alive is the expected end of a
    handshake-only run (no gigalocker)."""
    lines = text.splitlines()

    def hits(pattern, literal=True):
        return [l.strip()[:240] for l in lines if (pattern in l if literal else re.search(pattern, l))][:5]

    evidence = {}
    reached = []
    for marker in SEP_GO:
        found = hits(marker)
        if found:
            reached.append(marker)
            evidence[marker] = found
    no_go = []
    for name, pattern in SEP_NO_GO:
        found = hits(pattern, literal=False)
        if found:
            no_go.append(name)
            evidence[name] = found
    manifest = [l for marker in SEP_MANIFEST for l in hits(marker)]
    waits = [name for name in ('IODTNVRAM', 'IONVRAM')
             if f'Waiting for {name}' in text and f'Got {name} OK' not in text]
    verdict = ('no-go' if no_go else 'go' if 'SEP/OS is alive' in reached else 'partial' if reached
               else 'inconclusive')
    return {'verdict': verdict, 'reached': reached, 'last_stage': reached[-1] if reached else None,
            'alive': 'SEP/OS is alive' in reached, 'no_go': no_go,
            'manifest': manifest[:10], 'gigalocker_panic': 'Failed to initialize Gigalocker' in text,
            'nvram_waits_unmatched': waits, 'alarms': hits(SEP_ALARMS, literal=False), 'evidence': evidence,
            'log_lines': len([l for l in lines if l.strip()])}


def print_owner_rules():
    for line in ('Stay with the phone for the whole run: wdt=-1 is set and the battery helper does not run, so a hung '
                 'phone will NOT reset by itself.',
                 'If a panic screen appears (green with text, or yellow), PHOTOGRAPH it: the photo is the main result.',
                 'If USB or SSH is lost, force reset within about 60 s: hold Side + Home until the screen goes off (~10 s).',
                 'Touch the phone now and then: warm (about 40 °C) or getting warmer = unplug at the phone and force reset.',
                 'Do not put the phone into DFU for another boot until you have been asked.'):
        say('  ' + line, 'warning')


def phone_gone(rc) -> bool:
    """Phone.sh status of a command that never answered (124: our timeout; 255: ssh gave up / no __RC)."""
    return rc in (124, 255)


def ssh_lost_now(summary: dict, already_said=False):
    summary['ssh_lost'] = True
    if not already_said:
        say(SSH_LOST, 'error')


def interrupted_after_load(summary: dict):
    if summary.get('load_attempted'):
        say('Run interrupted after the Secure Enclave step: photograph the screen, then force reset (Side + Home ~10 s).',
            'error')


def live_stop(stream, ignore=frozenset(), extra=None, baseline=frozenset()):
    """SEP_TEST_PLAN.md "stop at once" (abort rules): the first alarm (oblit-inprogress, NVMe / NAND / Effaceable,
    firmware update, format) or no-go line already in the live kernel log, or None. Lines in `ignore` are skipped (sep-ram:
    its own RAM-disk format lines from before the SEP steps); `extra` is a further alarm pattern checked only on lines
    that are not in `baseline` (the kernel log as it was just before the stream started)."""
    if stream is None:
        return None
    lines = [l for l in stream.lines() if l not in ignore]
    live = classify_sep_log('\n'.join(lines))
    if live['alarms']:
        return 'alarm line: ' + live['alarms'][0]
    if live['no_go']:
        return 'no-go line: ' + live['evidence'][live['no_go'][0]][0]
    if extra:
        for line in lines:
            if line not in baseline and re.search(extra, line):
                return 'alarm line: ' + line.strip()[:240]
    return None


def run_watched(phone, command: str, timeout: int, stream) -> tuple:
    """(rc, output, lost) of one blocking phone command, while watching the live-log ssh (ServerAliveInterval 5 x 2, so
    it ends about 10-15 s after the phone stops answering). If that ssh ends and a quick `echo ok` gets no answer, SSH
    LOST is said at once and this returns without waiting for the command's own timeout."""
    result = {}

    def work():
        try:
            result['answer'] = phone.sh(command, timeout)
        except BaseException as error:  # handed to the caller below
            result['error'] = error

    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    checked = False
    while worker.is_alive():
        worker.join(1)
        if worker.is_alive() and not checked and stream is not None and stream.dead():
            checked = True
            if phone_gone(phone.sh('echo ok', 8)[0]):
                say(SSH_LOST, 'error')
                return 255, '', True
    if 'error' in result:
        raise result['error']
    rc, text = result['answer']
    return rc, text, False


def loaded(phone, stream, summary: dict, note, load_timeout: int):
    """`seputil --load` (SEP_LOAD) under run_watched, then an `echo ok` check; SSH loss is said at once and ends the run.
    Only if the phone still answers: one quick kernel-log snapshot."""
    say("Loading the Secure Enclave now: watch the phone's screen.", 'warning')
    rc, text, lost = run_watched(phone, SEP_LOAD, load_timeout, stream)
    note('load', f'rc={rc}\n{text}')
    found = re.search(r'LOAD_RC=(\d+)', text)
    summary.update(ssh_rc=rc, load_rc=int(found.group(1)) if found else None, load_timed_out=rc == 124,
                   load_returned='LOAD_RETURNED' in text)
    if lost or phone_gone(rc) or 'LOAD_RETURNED' not in text or phone_gone(phone.sh('echo ok', 8)[0]):
        ssh_lost_now(summary, already_said=lost)
        return
    note('dmesg-after-load', phone.out('/mnt1/plusra1n-dmesg', 15))


def watch_sep(phone, stream, watch_seconds: int, poll: str, summary: dict, **stop_rules) -> list:
    """Poll every 5 s for `watch_seconds`. Ends at once on: an alarm or no-go line in the live log (summary live_stop),
    two polls in a row with no answer, or the live-log ssh ending with the phone not answering `echo ok` (ssh_lost)."""
    watch, misses, stream_checked = [], 0, False
    for second in range(5, watch_seconds + 1, 5):
        time.sleep(5)
        if stream is not None and stream.dead() and not stream_checked:
            stream_checked = True
            if phone_gone(phone.sh('echo ok', 8)[0]):
                watch.append(f'+{second}s (live kernel log ended and the phone does not answer)')
                ssh_lost_now(summary)
                break
        rc, state = phone.sh(poll, 10)
        misses = misses + 1 if phone_gone(rc) else 0
        watch.append(f'+{second}s ' + (' '.join(state.split()) or f'(no answer, rc {rc})'))
        say(watch[-1])
        stop = live_stop(stream, **stop_rules)
        if stop:
            summary['live_stop'] = stop
            say(f'STOP: {stop}. Photograph the screen, then force reset now (Side + Home ~10 s).', 'error')
            break
        if misses >= 2:
            ssh_lost_now(summary)
            break
    return watch


# --------------------------------------------------------------------------------- SEP: handshake-only (no xART) run

FIRMWARE_TOOLS = r'nvmefwupdater|orionmicroupdate|TiSerialFlasher|usbcfwflasher|update_mcdp29xx'
HANDSHAKE_FORBIDDEN = (
    (r'seputil(?!\s+--load\s+/mnt9/sep\.img4\s)', 'seputil may only run --load /mnt9/sep.img4'),
    (r'(?i)gigalocker', 'no gigalocker step in the handshake run'),
    (r'\b(?:nvram|hdik|hdiutil|mount_apfs|umount|newfs\w*|fsck\w*|asr|keybagd|dd|rm|mv|ln|touch|tee|chown|chflags|'
     r'diskutil|bless|launchctl|reboot|halt|shutdown|kill|pkill|killall)\b', 'a command that can write, mount or kill'),
    (FIRMWARE_TOOLS, 'a firmware tool'),
    (r'\bmount\s+-', 'mount with options'),
    (r'\bmount\b(?!\s*(?:\||;|&|$|\)))', 'mount of a device'),
    (r'\bmount_(?!tmpfs\b)\w+', 'a mount tool'),
    (r'\bsysctl\s+(?:-w|\S+=)', 'a sysctl write'),
    # Each lookahead runs to the end of the simple command, so a second argument cannot slip through.
    (r'\bmount_tmpfs\b(?!\s+-s\s+\d+m\s+/mnt[19]\s*(?:;|&&|\|\||$))', 'mount_tmpfs other than /mnt1 or /mnt9'),
    (r'\bmkdir\b(?!\s+-p\s+/mnt[19]\s*(?:;|&&|\|\||$))', 'mkdir other than /mnt1 or /mnt9'),
    (r'\bcp\b(?!\s+/usr/local/bin/plusra1n-dmesg\s+/mnt1/\s*(?:;|&&|\|\||$))', 'cp other than plusra1n-dmesg into /mnt1'),
    (r'\bchmod\b(?!\s+755\s+/mnt1/plusra1n-dmesg\s*(?:;|&&|\|\||$))', 'chmod other than /mnt1/plusra1n-dmesg'),
    (r'(?:^|[\s;|&(`/])(?:xxd|tar|gzip|gunzip|split|cpio|pax|ditto|install|mknod|truncate|mkfile|nano|rnano|vi|scp|sftp|wget|'
     r'apfs_deletefs|apfs_hfs_convert|snaputil|asr|img4|img4tool|ldid2?|sqlite3|plconvert|trollstoreinstaller|'
     r'restored_update|xargs|find)(?=$|[\s;|&)])', 'a tool that can write files'),
    (r'\bsed\b[^|;&]*\s-i', 'sed -i'),
    (r'apfs\.util(?!\s+-p\s)', 'apfs.util other than -p'),
    (r'>\|', 'a >| redirect'),
)


def handshake_refusal(command: str):
    """Why `command` may not be sent in the handshake run, or None. Enforces SEP_TEST_PLAN.md's never-run list and the
    owner's no-write rule: only reads, RAM tmpfs at /mnt1 and /mnt9, and `seputil --load` of the pushed sepOS."""
    for pattern, reason in HANDSHAKE_FORBIDDEN:
        if re.search(pattern, command):
            return reason
    for segment in re.findall(r'\bioreg\b[^|;&]*', command):
        flags = re.findall(r'(?:^|\s)-(\w+)', segment[len('ioreg'):])
        if any('l' in f for f in flags) and not (any('r' in f for f in flags) and re.search(r'\s-[cn]\s', segment)):
            return 'an ioreg -l dump (only -r with -c or -n may show properties)'
    for dup, target in re.findall(r'>{1,2}(&?)\s*([^\s;|&)<>]*)', command):
        if dup:
            if not re.fullmatch(r'\d+|-', target):
                return f'a >& redirect to {target or "?"}'
            continue
        if '..' in target or not (target == '' or target.startswith(('/mnt1/', '/mnt9/')) or target == '/dev/null'):
            return f'a redirect to {target}'
    return None


class HandshakePhone:
    """A Phone whose every command passes handshake_refusal() first (and is kept in .sent)."""

    def __init__(self, phone):
        self.phone, self.sent = phone, []

    def _check(self, command: str):
        reason = handshake_refusal(command)
        require(reason is None, f'Refused to send to the phone in the handshake run ({reason}): {command}')
        self.sent.append(command)

    def out(self, command: str, timeout=120) -> str:
        self._check(command)
        return self.phone.out(command, timeout)

    def sh(self, command: str, timeout=120) -> tuple:
        self._check(command)
        return self.phone.sh(command, timeout)

    def push(self, local: Path, remote_command: str, timeout=900):
        self._check(remote_command)
        return self.phone.push(local, remote_command, timeout)

    def remote_sha256(self, remote_path: str) -> str:
        self._check('cat ' + shlex.quote(remote_path))
        return self.phone.remote_sha256(remote_path)

    def stream(self, command: str, local: Path):
        self._check(command)
        return self.phone.stream(command, local)

    darwin_major = Phone.darwin_major
    tmpfs = Phone.tmpfs


def handshake_sepos(project: Project) -> tuple:
    """(file, sha256, origin) of the phone's own Preboot sepOS for the load: the latest sep-capture copy, else the stock
    copy captured at install time (work/targets/<board>-*/devices/*/stock/sep-firmware.img4). Either must hash to the
    sepOS sha256 recorded at capture (state.json); never the bundle's iBoot-sent sep.img4 (a different file)."""
    expected = captured_sep_sha256(project)
    require(expected, 'No recorded sepOS hash for this board (state.json stages.capture.sep_hashes); stopped.')
    for capture in sorted(sep_dir(project).glob('capture-*'), reverse=True):
        if (capture / 'capture.json').is_file() and (capture / 'sep.img4').is_file():
            record = json.loads((capture / 'capture.json').read_text())
            require(record.get('sep_sha256') == expected and sha256(capture / 'sep.img4') == expected,
                    f'The latest capture\'s sepOS does not match the recorded {expected[:12]}…; stopped.')
            return capture / 'sep.img4', expected, 'capture'
    board = project.target.split('-')[0]
    for path in sorted(project.root.glob(f'work/targets/{board}-*/devices/*/stock/sep-firmware.img4')):
        if sha256(path) == expected:
            return path, expected, 'stock'
    raise PortError(f'No sepOS copy matching the recorded {expected[:12]}… (no sep-capture and no matching stock copy). '
                    "Run 'ios17-test sep-capture' on the iOS 16.1 SSH ramdisk first.")


def sep_handshake(project: Project, port=2222, watch_seconds=120, load_timeout=90):
    """Boot B, handshake-only (ios17-sep-investigation.md "Step 1"): on the E1 storage-link iOS 17 boot, with no xART at
    all, load the phone's own sepOS with `seputil --load` only and record whether it boots (Tz0 / IMG4 / alive) under the
    iOS 17 kernel. Expected end: an error or panic at MANIFEST (no gigalocker exists). No image is attached, nothing is
    mounted but RAM tmpfs, no gigalocker-init, no other seputil option, no NVRAM command."""
    bundle = e1_bundle_check(project)
    source, sep_sha, origin = handshake_sepos(project)
    folder = sep_dir(project) / f'handshake-{stamp()}'
    folder.mkdir(parents=True)
    log = []

    def note(name, text):
        (folder / f'{name}.txt').write_text(text)
        log.append(f'== {name}\n{text}')

    summary = {'mode': 'handshake', 'at': time.strftime('%Y-%m-%dT%H:%M:%S'), 'sepos_origin': origin,
               'sepos_sha256_prefix': sep_sha[:12], 'kernel_raw_prefix': bundle['kernel_raw_sha256'][:12],
               'devicetree_patches': bundle['devicetree_patches'], 'load_attempted': False, 'ssh_lost': False}
    say(f'E1 bundle checked (kernel {E1_LINK_RAW}…, booted after it was built); sepOS {sep_sha[:12]}… from the {origin} '
        'copy.', 'success')
    if bundle['nosep_dt']:
        say(f'Note: this bundle renames the devicetree SEP node ({NOSEP_DT}). AppleSEPManager still matches the nub, but '
            'that rename is a second variable besides the kernel; recorded in the summary.', 'warning')
    stream, watch = None, []
    try:
        with connect(project, port, clear_leftover=False):
            phone = HandshakePhone(Phone(project, port))
            try:
                summary['b0'] = b0_checks(phone, note)
                say('B0 passed: iOS 17 RAM boot with E1 arguments, no storage / Effaceable / IONVRAM, SEP not started.',
                    'success')
                phone.tmpfs('/mnt1', '64m')
                phone.tmpfs('/mnt9', '64m')
                phone.out('cp /usr/local/bin/plusra1n-dmesg /mnt1/ && chmod 755 /mnt1/plusra1n-dmesg')
                require(phone.out('/mnt1/plusra1n-dmesg | tail -3', 30).strip(), 'plusra1n-dmesg printed nothing; stopped.')
                phone.push(source, 'cat > /mnt9/sep.img4')
                require(phone.remote_sha256('/mnt9/sep.img4') == sep_sha, 'The sepOS copy on the phone differs; stopped.')
                note('dmesg-before', phone.out('/mnt1/plusra1n-dmesg', 60))
                stream = DmesgStream(phone, folder / 'dmesg-stream.raw')
                stream.start()
                print_owner_rules()
                confirm_action('All checks passed and the live kernel log is running. Next: load the phone\'s own Secure '
                               'Enclave software with "seputil --load" only (RAM only: no xART, no gigalocker). Expected: '
                               'the SEP boots, then an error or panic at MANIFEST. A hang or panic needs a force reset; a '
                               'DFU restore is the worst case.', 'LOAD SEP')
                last = phone.out(STORAGE_PROBE)
                note('storage-before-load', last)
                require(not storage_problems(last), 'Storage appeared since the checks; stopped before the load.')
                held_checks(phone, note, 'effaceable-nvram-before-load')
                early = live_stop(stream)
                require(not early, f'The live kernel log shows {early}; stopped before the load.')
                summary['load_attempted'] = True
                loaded(phone, stream, summary, note, load_timeout)
                if not summary['ssh_lost']:
                    watch = watch_sep(phone, stream, watch_seconds, SEP_POLL, summary)
                note('watch', '\n'.join(watch))
                if not summary['ssh_lost'] and not summary.get('live_stop'):
                    note('dmesg-after-watch', phone.out('/mnt1/plusra1n-dmesg', 60))
            finally:
                if stream:
                    stream.stop(remote=not summary['ssh_lost'])
                    (folder / 'dmesg-stream.txt').write_text('\n'.join(stream.lines()) + '\n')
                summary['commands_sent'] = len(phone.sent)
    except PortError as error:
        summary['stopped'] = str(error)
        interrupted_after_load(summary)
        raise
    except BaseException:
        interrupted_after_load(summary)
        raise
    finally:
        stream_text = (folder / 'dmesg-stream.txt').read_text() if (folder / 'dmesg-stream.txt').is_file() else ''
        summary.update(classify_sep_log(stream_text + '\n' + '\n'.join(log)))
        summary.update(sep_booted_at_end=any('= Yes' in line for line in watch[-3:]), watch=watch[-5:])
        (folder / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    verdict = summary['verdict']
    say(f'Handshake verdict: {verdict.upper()}. Reached: {", ".join(summary["reached"]) or "none"}'
        + (f'; no-go: {", ".join(summary["no_go"])}' if summary['no_go'] else '')
        + (f'; MANIFEST lines: {len(summary["manifest"])}' if summary['manifest'] else '')
        + (f'; NVRAM wait with no "Got": {", ".join(summary["nvram_waits_unmatched"])}'
           if summary['nvram_waits_unmatched'] else '')
        + ('; SSH was lost' if summary['ssh_lost'] else '')
        + (f'; stopped on {summary["live_stop"]}' if summary.get('live_stop') else '') + '.',
        {'go': 'success', 'no-go': 'error'}.get(verdict, 'warning'))
    if summary['alarms']:
        say('ALARM lines in the kernel log (storage / obliteration): ' + ' | '.join(summary['alarms']), 'error')
    if verdict == 'partial':
        say(f'The SEP started but did not report alive (furthest line: {summary["last_stage"]}): the panic-screen photo '
            'decides (likely the BootTmmManifest / IMG4 stage).', 'warning')
    if verdict == 'inconclusive':
        say('A silent log is not a no-go: the panic-screen photo decides.', 'warning')
    say(f'Logs and summary.json: {folder}', 'info')
    say('Now: photograph the screen if it shows a panic, then force reset (Side + Home ~10 s). Nothing on the phone\'s '
        'storage was reachable on this boot. Next boot only when asked (optional check: iOS 16.1 SSH ramdisk + '
        "'ios17-test sep-verify' if a sep-capture exists).", 'warning')
    return summary


# ------------------------------------------------------------------------------- SEP: RAM-only xART on E1 (plan 76 R1-E1)

RAM_XART_SECTORS = 65536                  # hdik ram://65536: 32 MiB, no backing file, created writable (plan 76 s3)
RAM_XART_BYTES = RAM_XART_SECTORS * 512
RAM_XART_ATTACH = f'hdik -nomount ram://{RAM_XART_SECTORS} 2>&1; echo HDIK_END; ls /dev/disk* 2>&1'
# Stock 15.8.8 (78 section 22): its APFS only probes media typed as an APFS partition, so newfs_apfs on the bare ram://
# disk leaves no volume node, and file-backed hdik images attach read-only (newfs/mount: Permission denied). Writing a
# GPT onto the RAM disk makes the kernel re-probe it on close (disk0s1, APFS type); newfs_apfs of disk0s1 then gives
# the xART volume disk0s1s1, which mounts read-write. Proven on the phone 2026-12-11 9:39-9:41 PM ET (RAM only).
RAM_GPT_HEAD = '/mnt9/gpt-head.bin'
RAM_GPT_TAIL = '/mnt9/gpt-tail.bin'
APFS_PART_TYPE = '7C3457EF-0000-11AA-AA11-00306543ECAC'


def ram_gpt_layout(sectors=RAM_XART_SECTORS) -> tuple:
    """(head, tail): a deterministic GPT for a `sectors`-sector disk with one APFS partition. head = LBA 0-39
    (protective MBR, primary header, 128 entries, padding), tail = LBA sectors-33 .. sectors-1 (backup entries and
    header). Partition LBA 40 .. last usable rounded down to 4 KiB, as hdiutil's GPTSPUD lays it out."""
    import uuid
    require(65536 <= sectors <= 0xFFFFFFFF, f'Unexpected RAM disk size ({sectors} sectors).')
    last_usable = sectors - 34
    first, last = 40, 40 + ((last_usable - 40 + 1) // 8) * 8 - 1
    entry = bytearray(128)
    entry[0:16] = uuid.UUID(APFS_PART_TYPE).bytes_le
    entry[16:32] = uuid.UUID('504C5553-5241-314E-0000-0000000000A1').bytes_le
    struct.pack_into('<QQQ', entry, 32, first, last, 0)
    entries = bytes(entry) + bytes(127 * 128)
    entries_crc = zlib.crc32(entries) & 0xFFFFFFFF

    def header(current, backup, entries_lba):
        h = bytearray(512)
        h[0:8] = b'EFI PART'
        struct.pack_into('<IIIIQQQQ', h, 8, 0x00010000, 92, 0, 0, current, backup, 34, last_usable)
        h[56:72] = uuid.UUID('504C5553-5241-314E-0000-0000000000A0').bytes_le
        struct.pack_into('<QIII', h, 72, entries_lba, 128, 128, entries_crc)
        struct.pack_into('<I', h, 16, zlib.crc32(bytes(h[:92])) & 0xFFFFFFFF)
        return bytes(h)

    mbr = bytearray(512)
    mbr[446:462] = bytes([0, 0, 2, 0, 0xEE, 0xFF, 0xFF, 0xFF]) + struct.pack('<II', 1, min(sectors - 1, 0xFFFFFFFF))
    mbr[510:512] = b'\x55\xaa'
    head = bytes(mbr) + header(1, sectors - 1, 2) + entries + bytes(6 * 512)
    tail = entries + header(sectors - 1, 1, sectors - 33)
    return head, tail
GL_INIT = '/usr/libexec/seputil --gigalocker-init 2>&1'
UF_COMPRESSED = 0x20
# Plan 76 section 6 stop lines for the SEP steps (checked live on kernel lines that are new since the SEP baseline).
RAM_ALARMS = (r'System Policy: .*deny.*(?:/mnt7|/private/xarts|/dev/r?disk|mount|seputil)|\[effaceable:|D-key effaceable|'
              r'Initialize effacable d_key|wipe effaceable|effacement notification|FATAL KEYBAG|REBOOTING INTO RECOVERY|'
              r'EFFACEABLE ROLL|storeBlastableBytes|effaceBlastableBytes|mobile_obliterator|hibernate-lock.*r/o|'
              r'AppleSEPManagerARM\.cpp:(?:3600|3607|3622|3786)|commitEpochs|bncn_generate|Failed to initialize Gigalocker|'
              # S2 (77-sep-storage-plan.md 4.4, keybag skeptic): usermanagerd's own recovery path (NVRAM usermanagerd=...,
              # auto-boot=false, reboot), its volume-crypto panics, and any other Effaceable/BAG1/passcode activity.
              r'UMD:FATAL OTI LOAD ERROR|UMD:REBOOTING INTO RECOVERY MODE|FATAL:Entering RECOVERYMODE|CALLING PANIC|'
              r'MigrateMediaKey Faled|storeWipeIDInfo|loadBlastableBytes|Can\'t find EffaceableStorage kext|'
              r'changeSystemSecret')
# MobileKeyBag prints this before its no-effaceable-storage gate, so it is expected on a keybag boot whose live /defaults
# carries the property (keybag lane F5) and an alarm on any other boot.
EFFACEABLE_ROLL_SAFE = 'Saving SystemBag with EFFACEABLE ROLL'
# The only proof that the kernel opened the RAM gigalocker (plan 76 section 1; iOS 16: "apfs_rawdev_create:637: disk1s3
# Enable bypass mode on inode 16 on xART@disk1 as 2.0").
XART_BYPASS = r'apfs_rawdev_create:\d+: (disk\d+s\d+) Enable bypass mode on inode (\d+) on (\S+)@(disk\d+)'
XART_SERVED = r'AppleSEPXART::_handle_sep_driven_msg.*(?:Fetched (?:SEP|USER)-xART|Saving|Replied to xART app)'
GL_ERRNO = '0x1e read-only mount, 0x19 not APFS, 0x10 clone or busy, 0x16 size or type'


def ram_gl_source(project: Project) -> tuple:
    """(file, name, sha256) of the verified xART gigalocker copy on the Mac: the newest sep-backup whose file hashes to
    xart-baseline.json, with a valid slot table. Never the phone's xART itself."""
    baseline_file = sep_dir(project) / XART_BASELINE
    require(baseline_file.is_file(), "No xart-baseline.json: run 'ios17-test sep-backup' on the iOS 16.1 SSH ramdisk first.")
    baseline = json.loads(baseline_file.read_text())
    name, expected = baseline.get('gl') or '', baseline.get('sha256') or ''
    require(re.fullmatch(r'[0-9A-F-]{36}\.gl', name) and re.fullmatch(r'[0-9a-f]{64}', expected),
            'xart-baseline.json is not a gigalocker record; stopped.')
    for backup in sorted(sep_dir(project).glob('backup-*'), reverse=True):
        path = backup / name
        if path.is_file() and sha256(path) == expected:
            gl_slot_table(path.read_bytes())
            return path, name, expected
    raise PortError(f'No sep-backup copy of {name} matches the baseline {expected[:12]}…; stopped.')


class RamXartPhone(HandshakePhone):
    """The handshake guard, plus exact one-time commands that sep_ram allows only after the check that precedes each one
    passed (attach the RAM disk, format it, mount it, copy the gigalocker in, gigalocker-init). Anything else that can
    write or mount is still refused; nothing here unmounts (plan 76: never unmount)."""

    def __init__(self, phone):
        super().__init__(phone)
        self.allowed = []

    def allow(self, command: str):
        self.allowed.append(command)

    def _check(self, command: str):
        if command in self.allowed:
            self.allowed.remove(command)
            self.sent.append(command)
            return
        super()._check(command)

    def pull(self, remote_path: str, local: Path, timeout=300):
        self._check('cat ' + shlex.quote(remote_path))
        return self.phone.pull(remote_path, local, timeout)


def hdix_media(phone, note) -> dict:
    """BSD name -> (size, writable) of every IOMedia under the disk-image controller."""
    text = phone.out('ioreg -r -c IOHDIXController -l -w0 | grep -E \'"(BSD Name|Size|Writable)" =\'', 60)
    note('hdix-media', text)
    media, current = {}, {}
    for line in text.splitlines():
        found = re.search(r'"(BSD Name|Size|Writable)" = "?([^"\s]+)', line)
        if not found:
            continue
        current[found.group(1)] = found.group(2)
        if 'BSD Name' in current and 'Size' in current and 'Writable' in current:
            media[current['BSD Name']] = (int(current['Size']), current['Writable'] == 'Yes')
            current = {}
    return media


def check_gl_copy(phone, note, target: str, gl_sha: str) -> dict:
    """The RAM gigalocker is a plain byte copy: same sha256 and size, owned by root, not compressed, and at least the full
    size allocated (not sparse or short). APFS may allocate more than the size (2026-12-11 on E1: 13248 blocks for 12288
    of data after sync), which is not a different file; the count is recorded."""
    got = phone.remote_sha256(target)
    info = phone.out(f'stat -f "%z %b %f %u %p" {target}; ls -lO /mnt7', 30)
    note('gl-on-ram', f'sha256 {got}\n{info}')
    fields = info.split()
    require(got == gl_sha and len(fields) >= 5 and fields[0] == str(GL_SIZE) and fields[1].isdigit()
            and int(fields[1]) * 512 >= GL_SIZE and fields[2].isdigit() and not int(fields[2]) & UF_COMPRESSED
            and fields[3] == '0',
            f'The RAM gigalocker is not a plain byte copy ({got[:12]}…, {" ".join(fields[:5])}); stopped.')
    return {'gl_blocks': int(fields[1]), 'gl_data_blocks': GL_SIZE // 512}


def previous_ram_run(project: Project) -> dict:
    """The newest earlier sep-ram summary (reuse needs it: same kind of run, stopped before the SEP, SSH not lost)."""
    runs = sorted(p for p in sep_dir(project).glob('ram-*') if (p / 'summary.json').is_file())
    return json.loads((runs[-1] / 'summary.json').read_text()) if runs else {}


def reuse_ram_xart(phone, note, target: str, gl_sha: str) -> tuple:
    """--reuse-ram-xart: the RAM xART an earlier sep-ram built on this same boot, re-proven read-only with no write at
    all: exactly one volume mounted at /mnt7, read-write, the only xART volume; every disk node and every disk-image
    medium is the 32 MiB writable RAM image; /mnt7 holds only the gigalocker, a verified byte copy."""
    mounts = phone.out('mount; echo MNT7=$([ -d /mnt7 ] && echo dir)', 30)
    note('mounts-before', mounts)
    on_mnt7 = re.findall(r'^(/dev/disk\S+) on /mnt7 \(([^)]*)\)', mounts, re.M)
    require(len(on_mnt7) == 1 and re.fullmatch(r'/dev/disk\d+s\d+', on_mnt7[0][0]) and 'read-only' not in on_mnt7[0][1],
            f'/mnt7 is not one read-write RAM volume ({" ".join(l for l in mounts.splitlines() if "/mnt7" in l) or "nothing"}); '
            'stopped.')
    volume = on_mnt7[0][0]
    others = [d for d in disk_nodes(mounts) if '/dev/' + d != volume]
    require(not others, f'Other disks are mounted ({", ".join(others)}); stopped.')
    volumes = phone.out('for d in /dev/disk*s*; do echo $d $(/System/Library/Filesystems/apfs.fs/apfs.util '
                        '-p $d 2>/dev/null); done')
    note('volumes', volumes)
    xart = [l.split()[0] for l in volumes.splitlines() if l.strip().endswith(' xART')]
    require(xart == [volume], f'The xART volumes ({", ".join(xart) or "none"}) are not exactly {volume}; stopped.')
    ram_disk_check(phone, volume, note, name='ram-disk-check-volume')
    media = hdix_media(phone, note)
    require(media and all(v == (RAM_XART_BYTES, True) for v in media.values()),
            f'The disk-image media are not all the 32 MiB writable RAM disk ({media}); stopped.')
    wholes = sorted(n for n in media if re.fullmatch(r'disk\d+', n))
    require(wholes, 'The RAM image has no whole-disk node; stopped.')
    for whole in wholes:
        ram_disk_check(phone, '/dev/' + whole, note, whole=True, name=f'ram-disk-check-{whole}')
    listing = phone.out('ls -a /mnt7', 30)
    note('mnt7-listing', listing)
    require(sorted(listing.split()) == sorted(['.', '..', target.rsplit('/', 1)[1]]),
            f'/mnt7 holds more than the gigalocker ({" ".join(listing.split())}); stopped.')
    return volume, check_gl_copy(phone, note, target, gl_sha)


def sep_ram(project: Project, port=2222, watch_seconds=120, load_timeout=90, reuse=False, variant='e1'):
    """Plan 76 step 3c (R1-E1): on the E1 storage-link iOS 17 boot (no storage reachable at all), serve xART from RAM and
    start the phone's own sepOS. A 32 MiB `hdik ram://` disk (no backing file), formatted APFS there, mounted read-write
    at /mnt7 on its first and only mount, gets a byte copy of the verified gigalocker backup; then `seputil
    --gigalocker-init` and `seputil --load`. Never unmounts, never touches NVMe / Effaceable / NVRAM; every write is to
    the RAM disk and is allowed one exact command at a time after its check.
    reuse=True (--reuse-ram-xart): the same boot after an earlier sep-ram stopped before the SEP; nothing is written,
    the RAM xART it built is re-proven (reuse_ram_xart) and the run continues from the kernel-log baseline.
    variant='stock15' (78 section 20, `ios17-test sep-ram-stock`): the same steps on the stock 15.8.8 SSHRD with the
    phone's storage hidden (boot-stock-sshrd --no-storage), then the pinned acmprobe in raw mode once the SEP is up."""
    require(variant in ('e1', 'stock15'), f'Unknown sep-ram variant {variant!r}.')
    if variant == 'stock15':
        require(not reuse, '--reuse-ram-xart is for the E1 run only.')
        bundle = stock_nostorage_check(project)
        probe = acmprobe_binary(project)
        require(probe is not None, 'The pinned acmprobe (storage-test-cdhashes.json) is missing; stopped.')
    else:
        bundle = e1_bundle_check(project)
        # 78 section 24: the same probe on the iOS 17 kernel with the bare ramdisk userland, when this bundle trusts it.
        try:
            probe = acmprobe_binary(project)
        except PortError:
            probe = None
        if probe is not None and not bundle_trusts(bundle['folder'], cdhash_of(probe)):
            probe = None
    if reuse:
        previous = previous_ram_run(project)
        require(previous.get('mode') == 'ram-xart' and previous.get('load_attempted') is False
                and previous.get('ssh_lost') is False and previous.get('stopped'),
                'Reuse needs the last sep-ram run to have stopped before the Secure Enclave on this boot (no '
                'gigalocker-init, SSH kept); it did not. Force reset and run sep-ram on a fresh E1 boot; stopped.')
    require(not bundle['nosep_dt'], f'The E1 bundle still renames the SEP node ({NOSEP_DT}): AppleSEPXART needs '
            '/arm-io/sep/iop-sep-nub/xART. Rebuild it with build ios16-sshrd --kernel-from <board>-21H461 --replace --keep-sep-node; stopped.')
    source, sep_sha, origin = handshake_sepos(project)
    gl_file, gl, gl_sha = ram_gl_source(project)
    gl_bytes = gl_file.read_bytes()
    require(len(gl_bytes) == GL_SIZE, 'The gigalocker copy is not 6 MiB; stopped.')
    folder = sep_dir(project) / f'ram-{stamp()}'
    folder.mkdir(parents=True)
    log = []

    def note(name, text):
        (folder / f'{name}.txt').write_text(text)
        log.append(f'== {name}\n{text}')

    summary = {'mode': 'ram-xart', 'variant': variant, 'at': time.strftime('%Y-%m-%dT%H:%M:%S'), 'sepos_origin': origin,
               'sepos_sha256_prefix': sep_sha[:12], 'kernel_raw_prefix': bundle['kernel_raw_sha256'][:12],
               'devicetree_patches': bundle['devicetree_patches'], 'gl_sha256_prefix': gl_sha[:12],
               'gl_source': str(gl_file.parent.name), 'load_attempted': False, 'ssh_lost': False,
               'reused_ram_xart': reuse}
    say(('Stock 15.8.8 no-storage bundle checked (devicetree holds apcie and nvme-mmu)' if variant == 'stock15' else
         f'E1 bundle checked (kernel {E1_LINK_RAW}…, SEP node not renamed)') + f'; sepOS {sep_sha[:12]}… ({origin}); gigalocker '
        f'{gl_sha[:12]}… from {gl_file.parent.name}.', 'success')
    stream, watch, after_sha = None, [], None
    baseline, own_format, xart_volume = frozenset(), frozenset(), None
    try:
        with connect(project, port, clear_leftover=False):
            phone = RamXartPhone(Phone(project, port))
            try:
                summary['b0'] = (b0_stock_checks(phone, note, bundle['boot_args']) if variant == 'stock15'
                                 else b0_checks(phone, note, ram_image=reuse))
                summary['boot_session'] = phone.out('sysctl -n kern.bootsessionuuid', 30).strip()
                uuid = re.search(r'"IOPlatformUUID" = "([0-9A-F-]+)"', phone.out('ioreg -rd1 -c IOPlatformExpertDevice -w0'))
                require(uuid and f'{uuid.group(1)}.gl' == gl, 'The phone\'s UUID does not match the gigalocker; stopped.')
                say(('B0 passed: stock 15.8.8 ramdisk, storage held' if variant == 'stock15' else
                     'B0 passed: iOS 17 RAM boot with E1 arguments') + ', no storage / Effaceable / IONVRAM, SEP not '
                    'started, UUID matches.', 'success')
                phone.tmpfs('/mnt1', '64m')
                phone.tmpfs('/mnt9', '64m')
                phone.out('cp /usr/local/bin/plusra1n-dmesg /mnt1/ && chmod 755 /mnt1/plusra1n-dmesg')
                require(phone.out('/mnt1/plusra1n-dmesg | tail -3', 30).strip(), 'plusra1n-dmesg printed nothing; stopped.')
                phone.push(source, 'cat > /mnt9/sep.img4')
                require(phone.remote_sha256('/mnt9/sep.img4') == sep_sha, 'The sepOS copy on the phone differs; stopped.')
                target = f'/mnt7/{gl}'
                if reuse:
                    xart_volume, copy = reuse_ram_xart(phone, note, target, gl_sha)
                    summary.update(copy)
                    say(f'Reusing the RAM xART from the stopped run: {xart_volume} read-write at /mnt7, the only disk '
                        'image, gigalocker verified; nothing was written.', 'success')
                else:
                    # RAM disk: attach (first disk node on E1), check it is the 32 MiB writable disk image and nothing else.
                    mounts = phone.out('mount; echo MNT7=$([ -d /mnt7 ] && echo dir)', 30)
                    note('mounts-before', mounts)
                    require(' on /mnt7 ' not in mounts and 'MNT7=dir' in mounts, '/mnt7 is in use or missing; stopped.')
                    before = phone.out('ls /dev/disk* 2>&1')
                    note('disks-before', before)
                    require(not disk_nodes(before) and 'No such file' in before, 'Disk nodes exist before the RAM disk is '
                            'attached; stopped.')
                    phone.allow(RAM_XART_ATTACH)
                    attached = phone.out(RAM_XART_ATTACH, 120)
                    note('hdik', attached)
                    nodes = disk_nodes(attached.split('HDIK_END')[-1])
                    require(len(nodes) == 1 and re.fullmatch(r'disk\d+', nodes[0]),
                            f'hdik did not give exactly one new whole disk ({attached.strip()[-200:]}); stopped.')
                    disk = '/dev/' + nodes[0]
                    ram_disk_check(phone, disk, note, whole=True, name='ram-disk-check-whole')
                    media = hdix_media(phone, note)
                    require(media.get(nodes[0]) == (RAM_XART_BYTES, True),
                            f'{disk} is not the 32 MiB writable RAM disk ({media.get(nodes[0])}); stopped.')
                    format_target = disk
                    if variant == 'stock15':
                        # 78 section 22: give the RAM disk a GPT (written only to this checked RAM disk) so the 15.8.8
                        # kernel re-probes it into one APFS-typed partition; that partition is what gets formatted.
                        head, tail = ram_gpt_layout()
                        for remote, data in ((RAM_GPT_HEAD, head), (RAM_GPT_TAIL, tail)):
                            local = folder / Path(remote).name
                            local.write_bytes(data)
                            phone.push(local, f'cat > {remote}')
                            require(phone.remote_sha256(remote) == sha256(local),
                                    f'The copy of {remote} on the phone differs; stopped.')
                        ram_disk_check(phone, disk, note, whole=True, name='ram-disk-check-before-gpt')
                        raw = '/dev/r' + nodes[0]
                        for remote, seek, count in ((RAM_GPT_HEAD, 0, len(head) // 512),
                                                    (RAM_GPT_TAIL, RAM_XART_SECTORS - 33, len(tail) // 512)):
                            dd = f'dd if={remote} of={raw} bs=512 seek={seek} conv=notrunc 2>&1'
                            phone.allow(dd)
                            rc, text = phone.sh(dd, 60)
                            note('gpt-dd', f'{dd}\nrc={rc}\n{text}')
                            require(rc == 0 and f'{count}+0 records out' in text,
                                    f'Writing the GPT to the RAM disk failed (rc {rc}): {text.strip()[-200:]}; stopped.')
                        part = disk + 's1'
                        for _ in range(10):
                            after = phone.out('ls /dev/disk* 2>&1', 30)
                            if nodes[0] + 's1' in disk_nodes(after):
                                break
                            phone.out('sleep 1', 30)
                        note('disks-after-gpt', after)
                        require(disk_nodes(after) == [nodes[0], nodes[0] + 's1'],
                                f'The RAM disk did not come back as one partition ({after.strip()}); stopped.')
                        ram_disk_check(phone, part, note, name='ram-disk-check-partition')
                        format_target = part
                    # Format the RAM disk (it is the only disk on this boot).
                    newfs = f'newfs_apfs -v xART {format_target} 2>&1'
                    phone.allow(newfs)
                    rc, text = phone.sh(newfs, 120)
                    note('newfs', f'rc={rc}\n{text}')
                    require(rc == 0, f'newfs_apfs on the RAM disk failed (rc {rc}): {text.strip()[-200:]}; stopped.')
                    list_volumes = ('for d in /dev/disk*s*; do echo $d $(/System/Library/Filesystems/apfs.fs/apfs.util '
                                    '-p $d 2>/dev/null); done')
                    for _ in range(10):
                        volumes = phone.out(list_volumes)
                        if any(l.strip().endswith(' xART') for l in volumes.splitlines()):
                            break
                        phone.out('sleep 1', 30)
                    note('volumes', volumes)
                    xart = [l.split()[0] for l in volumes.splitlines() if l.strip().endswith(' xART')]
                    require(len(xart) == 1, f'Expected one xART volume on the RAM disk, found {len(xart)}; stopped.')
                    xart_volume = xart[0]
                    ram_disk_check(phone, xart_volume, note, name='ram-disk-check-volume')
                    # First and only mount: read-write at /mnt7.
                    mount = f'mount_apfs {xart[0]} /mnt7 2>&1; mount | grep " on /mnt7 "'
                    phone.allow(mount)
                    mounted = phone.out(mount, 60)
                    note('mount', mounted)
                    on_mnt7 = re.findall(r'^(/dev/disk\S+) on /mnt7 \(([^)]*)\)', mounted, re.M)
                    require(len(on_mnt7) == 1 and on_mnt7[0][0] == xart[0] and 'read-only' not in on_mnt7[0][1],
                            f'/mnt7 is not the RAM xART volume mounted read-write ({mounted.strip()}); stopped. Nothing '
                            'is unmounted: force reset.')
                    # Byte copy of the gigalocker, then prove it.
                    phone.allow(f'cat > {target}')
                    phone.push(gl_file, f'cat > {target}')
                    phone.allow(f'chmod 600 {target}; sync')
                    phone.out(f'chmod 600 {target}; sync', 30)
                    summary.update(check_gl_copy(phone, note, target, gl_sha))
                # Kernel log as it is now: the format and mount lines in it are this run's own (only the RAM disk exists),
                # so they are not storage alarms; the section 6 stop lines are checked on newer lines only.
                before_sep = phone.out('/mnt1/plusra1n-dmesg', 60)
                note('dmesg-before-sep', before_sep)
                baseline = frozenset(before_sep.splitlines())
                own_format = frozenset(l for l in baseline if re.search(r'newfs|fsck_apfs', l)
                                       and not re.search(r'oblit|NVMe|NAND|Effaceable|nvmefwupdater', l))
                stop_rules = {'ignore': own_format, 'extra': RAM_ALARMS, 'baseline': baseline}
                summary['own_format_lines'] = len(own_format)
                stream = DmesgStream(phone, folder / 'dmesg-stream.raw')
                stream.start()
                print_owner_rules()
                confirm_action('All checks passed: xART is a 32 MiB RAM disk (the only disk on this boot), mounted '
                               'read-write at /mnt7 with a verified byte copy of the gigalocker; live kernel log running. '
                               'Next: "seputil --gigalocker-init", then load the phone\'s own Secure Enclave software '
                               '(RAM only). A hang or panic needs a force reset; a DFU restore is the worst case.', 'LOAD SEP')
                ram_disk_check(phone, xart_volume, note, name='ram-disk-check-before-init')
                held_checks(phone, note, 'effaceable-nvram-before-init')
                now = phone.out('mount | grep -E " on /mnt[79] "', 30)
                note('mounts-before-init', now)
                now7 = re.findall(r'^(/dev/disk\S+) on /mnt7 \(([^)]*)\)', now, re.M)
                require(len(now7) == 1 and now7[0][0] == xart_volume and 'read-only' not in now7[0][1],
                        f'/mnt7 is no longer the read-write RAM xART volume ({now.strip()}); stopped.')
                require(re.search(r' on /mnt9 \(tmpfs', now), '/mnt9 is no longer a RAM tmpfs; stopped.')
                early = live_stop(stream, **stop_rules)
                require(not early, f'The live kernel log shows {early}; stopped before the Secure Enclave.')
                summary['load_attempted'] = True
                phone.allow(GL_INIT)
                rc, init, lost = run_watched(phone, GL_INIT, 120, stream)
                note('gigalocker-init', f'rc={rc}\n{init}')
                summary['gigalocker_init'] = ' '.join(init.split())[-300:]
                if lost or phone_gone(rc):
                    ssh_lost_now(summary, already_said=lost)
                else:
                    require('completed' in init and 'exists' in init and "doesn't exist" not in init,
                            'gigalocker-init did not find the copied file and complete; stopped before the load. '
                            'Photograph the screen, then force reset (Side + Home ~10 s).')
                    loaded(phone, stream, summary, note, load_timeout)
                if not summary['ssh_lost']:
                    watch = watch_sep(phone, stream, watch_seconds, SEP_POLL, summary, **stop_rules)
                note('watch', '\n'.join(watch))
                if not summary['ssh_lost'] and not summary.get('live_stop'):
                    note('drivers', phone.out('for c in AppleSEPManager AppleSEPKeyStore AppleSEPXART '
                                              'AppleCredentialManager; do echo "== $c"; ioreg -r -c $c -w0 | head -4; '
                                              'done', 120))
                    note('dmesg-after-watch', phone.out('/mnt1/plusra1n-dmesg', 60))
                    if probe is not None and any('= Yes' in line for line in watch[-3:]):
                        # 78 sections 20 and 24: the SEP is up; ask its credential manager (raw mode).
                        phone.push(probe, f'cat > {ACMPROBE_COPY_STOCK}')
                        require(phone.remote_sha256(ACMPROBE_COPY_STOCK) == sha256(probe),
                                'The acmprobe copy on the phone differs; not running it.')
                        phone.allow(f'chmod 755 {ACMPROBE_COPY_STOCK}')
                        phone.out(f'chmod 755 {ACMPROBE_COPY_STOCK}', 30)
                        raw = phone.out(f'{ACMPROBE_COPY_STOCK} raw 2>&1', 300)
                        note('acmprobe-raw', raw)
                        after_probe = phone.out('/mnt1/plusra1n-dmesg', 60)
                        note('dmesg-after-probe', after_probe)
                        summary['acmprobe_raw'] = [l for l in raw.splitlines() if l.strip()][:12]
                        summary['acm_sep_answers'] = acm_tally(after_probe)
                    try:
                        phone.pull(target, folder / 'gl-after.bin')
                        after_sha = sha256(folder / 'gl-after.bin')
                    except PortError as error:
                        # 2026-12-11 on E1: once the kernel serves the file in bypass mode it cannot be read back
                        # through the file system; that is not a failed run.
                        summary['gl_after'] = 'unreadable while served (bypass mode)'
                        note('gl-after', str(error))
            finally:
                if stream:
                    stream.stop(remote=not summary['ssh_lost'])
                    (folder / 'dmesg-stream.txt').write_text('\n'.join(stream.lines()) + '\n')
                summary['commands_sent'] = len(phone.sent)
    except PortError as error:
        summary['stopped'] = str(error)
        interrupted_after_load(summary)
        raise
    except BaseException:
        interrupted_after_load(summary)
        raise
    finally:
        stream_text = (folder / 'dmesg-stream.txt').read_text() if (folder / 'dmesg-stream.txt').is_file() else ''
        summary.update(classify_sep_log(stream_text + '\n' + '\n'.join(log)))
        # Alarms and proof come from kernel text only (the stream and the dmesg snapshots), never from command notes.
        kernel = [l for l in (stream_text + '\n' + '\n'.join(
            (folder / f'{n}.txt').read_text() for n in ('dmesg-after-load', 'dmesg-after-watch')
            if (folder / f'{n}.txt').is_file())).splitlines() if l.strip() and l not in own_format]
        summary['alarms'] = classify_sep_log('\n'.join(kernel))['alarms'] + [
            l.strip()[:240] for l in kernel if l not in baseline and re.search(RAM_ALARMS, l)][:5]
        bypass = [m for m in (re.search(XART_BYPASS, l) for l in kernel) if m]
        summary['xart_bypass'] = [m.group(0) for m in bypass][:3]
        summary['xart_bypass_on_ram'] = bool(bypass and xart_volume) and all(
            m.group(1) == xart_volume[len('/dev/'):] and m.group(3) == 'xART' for m in bypass)
        summary['xart_served'] = [l.strip()[:200] for l in kernel if re.search(XART_SERVED, l)][:8]
        summary.update(sep_booted_at_end=any('= Yes' in line for line in watch[-3:]), watch=watch[-5:],
                       ram_gl_changed=(after_sha != gl_sha) if after_sha else None)
        if summary['xart_bypass'] and not summary['xart_bypass_on_ram']:
            summary['verdict'] = 'stop-bypass-not-ram'
        elif summary.get('load_attempted') and summary['ssh_lost'] and not summary['xart_bypass']:
            summary['verdict'] = 'lost-after-load'
        elif summary['verdict'] == 'go' and summary['sep_booted_at_end'] and summary['xart_bypass_on_ram']:
            summary['verdict'] = 'xart-served'
        (folder / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    booted, changed = summary['sep_booted_at_end'], summary['ram_gl_changed']
    served = summary['verdict'] == 'xart-served'
    say(f'RAM-xART SEP run: verdict {summary["verdict"].upper()}; sep-booted {"Yes" if booted else "No"} at the end; '
        + (f'the kernel opened the RAM gigalocker (bypass line on {xart_volume})' if summary['xart_bypass_on_ram']
           else 'NO bypass line on the RAM disk: the gigalocker is not proven open')
        + ('; SSH was lost' if summary['ssh_lost'] else '')
        + (f'; stopped on {summary["live_stop"]}' if summary.get('live_stop') else '')
        + '; the RAM gigalocker was ' + {True: 'changed by the SEP', False: 'not changed', None: 'not read back'}[changed]
        + (' (held by the kernel in bypass mode)' if summary.get('gl_after') else '')
        + f'. Logs: {folder}', 'success' if served else 'warning')
    if summary['verdict'] == 'lost-after-load':
        say('SSH was lost after the load with no bypass line: read the panic screen. If it says "Failed to initialize '
            f'Gigalocker ... ret 0x..", the errno is one of: {GL_ERRNO}. Photograph it.', 'error')
    if summary['verdict'] == 'stop-bypass-not-ram':
        say('STOP: the bypass line names something other than the RAM xART volume: ' + summary['xart_bypass'][0], 'error')
    if summary['alarms']:
        say('ALARM lines in the kernel log (storage / obliteration): ' + ' | '.join(summary['alarms']), 'error')
    say('Now: photograph the screen if it shows a panic. The phone stays on this boot until you force reset (Side + Home '
        '~10 s); the RAM disk goes with it. Nothing on the phone\'s storage was reachable.', 'warning')
    return summary


def status(project: Project):
    manifest = tests_dir(project) / 'manifest.json'
    say(f'Test files: {"imported " + json.loads(manifest.read_text())["at"] if manifest.is_file() else "not imported"}')
    captures = sorted(sep_dir(project).glob('capture-*'))
    say(f'Secure Enclave captures: {len(captures)}' + (f' (latest {captures[-1].name})' if captures else ''))
    handshakes = sorted(sep_dir(project).glob('handshake-*'))
    if handshakes:
        latest = handshakes[-1] / 'summary.json'
        verdict = json.loads(latest.read_text()).get('verdict', '?') if latest.is_file() else 'no summary'
        say(f'Secure Enclave handshake runs: {len(handshakes)} (latest {handshakes[-1].name}: {verdict})')
    runs = sorted(runs_dir(project).glob('*.txt'))[-5:]
    for run in runs:
        say(f'  run: {run.name}')



# ------------------------------------------------------------------------------------- SEP on the storage boot (77)

# The kernel log as plusra1n-sep started (about 1 s after disk1's mount): keeps the H6 "hibernate-lock" line that the live
# buffer had lost by sep-check time on the second S1 boot (2026-12-11). Read together with the live log.
SEP_DMESG_COPY = '/private/var/log/plusra1n-sep-dmesg.txt'
SEP_BOOT_LOGS = ('/private/var/log/plusra1n-sep.log', '/private/var/log/plusra1n-sep-init.txt',
                 '/private/var/log/plusra1n-sep-load.txt', '/private/var/log/plusra1n-keybag.log',
                 '/private/var/log/plusra1n-keybag.result', '/private/var/log/plusra1n-bbfs.log', SEP_DMESG_COPY)
MKBSTATE = 'mkbstate'                                # tools/ios17-tests/mkbstate (pinned in storage-test-cdhashes.json)
MKBSTATE_COPY = '/private/var/plusra1n-mkbstate'   # RAM_TMP (the earlyboot tmpfs)
# NVMe container baseline: the newest checkpoint xid after the last owner-approved disk1s8 write; the SEP stages must leave
# it unchanged (plan 76 section 6). Every approved install17 write advances it, so re-read it after each one (ramdisk,
# container_xids) and update here with the owner's OK. 3461: SEP-less boot 2026-12-10 9:40 PM ET. 3468: after the
# 2026-12-11 7:01 AM ET install17 patches (fixed plusra1n-sep), read on the ramdisk (block 0 3465, newest checkpoint 3468).
# 3471: after the 8:46 AM ET install17 patches (sep-init rule), read twice on the ramdisk (block 0 3468, newest 3471).
# 3474: after the 9:54 AM ET install17 patches (S2 programs), read twice on the ramdisk (block 0 3471, newest 3474).
# 3475: after the 10:20 AM ET install17 wifi (BCM4350 files), read twice on the ramdisk (block 0 3474, newest 3475).
# 3476: after the 10:42 AM ET install17 keyboard (KBLayouts_iPhone.dat), read twice (block 0 3475, newest 3476).
# 3480: after the 11:35 AM ET install17 patches + modem-block (78 modem stage), read twice (block 0 3476, newest 3480).
# 3483: after the 12:39 PM ET install17 modem-vendor (shared-cache patch), read twice (block 0 3480, newest 3483).
# 3484: after the 1:01 PM ET install17 modem-vendor v2 (radio-2 branch), read twice (block 0 3483, newest 3484).
# 3485: after the 2:00 PM ET install17 baseband-fw (Mav13 firmware), read twice (block 0 3484, newest 3485).
# 3489: after the 4:30 PM ET install17 baseband-fw at /private/preboot/<hash> (4:21 PM refused attempt included), read
#       twice (block 0 3485, newest 3489).
NVME_XID_BASELINE = 3489
HIBERNATE_LOCK = r'nx_mount:\d+: (disk\d+) hibernate-lock mount, mount r/o'
NX_CHECKPOINT = r'nx_mount:\d+: (disk\d+) checkpoint search: largest xid (\d+)'
# Kernel lines that mean an AKS request was refused: e00002d8 is AKS's "SEP not available" on these boots.
AKS_REFUSED = r'e00002d8'
# H6R verifiers: the RAM container must never meet nx_rw_update's H6 answer (a read-only first open, then rw), and
# no device other than the helper's RAM disk may read 'external' to APFS on this boot.
RW_UPDATE_REFUSED = r'nx_rw_update:\d+: (disk\d+) hibernate unlock mode: r/w update not allowed'
DEV_EXTERNAL = r'dev_init:\d+: (disk\d+(?:s\d+)?) .*\bexternal\b'


def ram_volume_from_ioreg(text: str) -> tuple:
    """(whole disks, volumes) under IOHDIXController from `ioreg -r -c IOHDIXController -l -w0` BSD Name lines."""
    names = re.findall(r'"BSD Name" = "(disk\d+(?:s\d+)?)"', text)
    return sorted({n for n in names if 's' not in n[4:]}), sorted({n for n in names if 's' in n[4:]})


def sep_boot_findings(kernel_log: str, mounts: str, hdix: str, volume_roles: str, noeff: bool = False) -> dict:
    """The plan-76 section 6 stop rules that can be read after the boot, from the kernel log, the mount table, the
    disk-image media and the APFS volume roles. noeff: the live /defaults carries no-effaceable-storage (S2), which makes
    MobileKeyBag's "Saving SystemBag with EFFACEABLE ROLL" line expected. Pure (unit-tested on the Mac)."""
    wholes, ram_volumes = ram_volume_from_ioreg(hdix)
    found = {'ram_disks': wholes, 'ram_volumes': ram_volumes, 'alarms': [], 'notes': []}
    xarts = re.findall(r'^(/dev/disk\S+) on /private/xarts \(([^)]*)\)', mounts, re.M)
    found['xarts_mount'] = xarts
    if len(xarts) != 1:
        found['alarms'].append(f'/private/xarts: {len(xarts)} mounts (expected exactly the RAM volume)')
    else:
        device, flags = xarts[0]
        if device.rsplit('/', 1)[-1] not in ram_volumes:
            found['alarms'].append(f'/private/xarts is {device}, not a volume of the RAM disk {ram_volumes}')
        if 'read-only' in flags:
            found['alarms'].append('/private/xarts is mounted read-only (H6R not in effect)')
    # Any mounted xART-role volume other than the RAM volume = the real xART (disk1s3) or worse.
    for line in volume_roles.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[-1] == 'xART' and parts[0].rsplit('/', 1)[-1] not in ram_volumes \
                and re.search(r'^' + re.escape(parts[0]) + r' on ', mounts, re.M):
            found['alarms'].append(f'a non-RAM xART volume is mounted: {parts[0]}')
    bypass = re.findall(XART_BYPASS, kernel_log)
    found['bypass'] = bypass
    for volume, inode, name, container in bypass:
        if volume not in ram_volumes:
            found['alarms'].append(f'gigalocker bypass on {volume} ({name}@{container}), not the RAM volume')
    found['xart_served'] = len(re.findall(XART_SERVED, kernel_log))
    locked = set(re.findall(HIBERNATE_LOCK, kernel_log))
    found['hibernate_locked'] = sorted(locked)
    if not locked:
        found['alarms'].append('no "hibernate-lock mount, mount r/o" line: H6 on the NVMe container not seen')
    for disk in locked:
        if disk in wholes or any(v.startswith(disk + 's') for v in ram_volumes):
            found['alarms'].append(f'the RAM disk {disk} was forced read-only (H6R not in effect)')
    # The RAM raw disk, its APFS container media (the whole disk a RAM volume sits on) and the volumes themselves.
    ram_names = set(wholes) | set(ram_volumes) | {re.match(r'disk\d+', v).group(0) for v in ram_volumes}
    for disk in sorted(set(re.findall(RW_UPDATE_REFUSED, kernel_log))):
        if disk in ram_names:
            found['alarms'].append(f'nx_rw_update refused read-write on the RAM disk {disk} (line 2129: a read-only '
                                   'first open, so H6R did not help)')
    found['external_devices'] = sorted(set(re.findall(DEV_EXTERNAL, kernel_log)))
    for disk in found['external_devices']:
        if disk not in ram_names:
            found['alarms'].append(f'{disk} reads external to APFS but is not the helper\'s RAM disk')
    xids = {disk: int(x) for disk, x in re.findall(NX_CHECKPOINT, kernel_log)}
    found['checkpoint_xids'] = xids
    for disk, xid in xids.items():
        if disk in locked and xid > NVME_XID_BASELINE:
            found['alarms'].append(f'{disk} checkpoint xid {xid} is above the baseline {NVME_XID_BASELINE}')
    for line in kernel_log.splitlines():
        # hibernate-lock lines are judged above (expected on NVMe, an alarm only on the RAM disk); format lines are
        # plusra1n-sep's own newfs_apfs on the RAM disk.
        if noeff and EFFACEABLE_ROLL_SAFE in line and not re.search(RAM_ALARMS, line.replace(EFFACEABLE_ROLL_SAFE, '')):
            continue
        if re.search(RAM_ALARMS, line) and not re.search(r'newfs|fsck_apfs|hibernate-lock', line):
            found['alarms'].append('kernel: ' + line.strip()[:200])
    found['sep_alive'] = 'SEP/OS is alive' in kernel_log
    found['aks_negotiated'] = bool(re.search(r'AppleSEPKeyStore.*negotiated', kernel_log))
    found['aks_refused'] = len(re.findall(AKS_REFUSED, kernel_log))
    found['panic_lines'] = [l.strip()[:200] for l in kernel_log.splitlines() if re.search(r'panic|REQUIRE', l)][:10]
    return found


# NVRAM watch (keybag skeptic): keybagd and usermanagerd write these on their fatal or report paths; AppleSEPManager reads
# oblit-inprogress. Baseline = the phone's own `nvram -p` (2026-12-09 boot 53 and the 2026-12-10 xART backup, identical):
# auto-boot true, the two leftovers of the old iOS 16 erase unchanged, none of the others present.
NVRAM_BASELINE = {'auto-boot': 'true', 'obliteration': 'handle_message: Obliteration Complete%0a',
                  'oblit-begins': 'OblitType: ObliterateDataPartition. Reason: EACS-Settings'}
NVRAM_MUST_BE_ABSENT = ('usermanagerd', 'keybagd', 'mkb-reports', 'seshat-count', 'oblit-inprogress')
NOEFF_LIVE = 'ioreg -p IODeviceTree -n defaults -r -d1 -w0 -l | grep -c no-effaceable-storage'
KEYBAG_RESULT = '/private/var/log/plusra1n-keybag.result'


def nvram_findings(text: str) -> list:
    """Alarms from `nvram -p` (tab-separated name and value) against NVRAM_BASELINE. Pure."""
    values = {}
    for line in text.splitlines():
        if '\t' in line:
            name, value = line.split('\t', 1)
            values[name.strip()] = value.rstrip('\r')
    if not values:
        return ['NVRAM could not be read (nvram -p gave nothing): the NVRAM watch cannot be proven']
    alarms = [f'NVRAM {k} = {values.get(k)!r}, baseline {v!r}' for k, v in NVRAM_BASELINE.items() if values.get(k) != v]
    alarms += [f'NVRAM {k} is set ({values[k][:80]!r})' for k in NVRAM_MUST_BE_ABSENT if k in values]
    return alarms


# 78-baseband-plan.md: the baseband updater's flash / erase / NV-sync commands (libBBUpdaterDynamic command names and
# its completion line). Any of them in the modem manager's own logs on a modem boot is a stop.
MODEM_UPDATER_ALARMS = (r'\b(?:EraseEFS|UpdateMain|UpdateGold|SyncCalibration|SyncFATPCalibration|SyncStatic|SyncDynamic|'
                        r'SyncStaticDynamic|ProvisionQuery)\b|Baseband Update is complete|BBUpdaterExtremeCreate|'
                        r'Beginning IMEI SVN check and update|restoring baseband migration data')
ABM_LOGS = '/private/var/wireless/Library/Logs/AppleBasebandManager'
MODEM_KERNEL = r'AppleBaseband|baseband-pcie|pci-bridge2|apcie2|BasebandN71|MAVControl|MAVPDP|bb_on|bb_ldo|pmu_exton'


def modem_findings(bootargs: str, bbfs_log: str, abm_text: str, firmware_listing: str) -> list:
    """Modem-stage stop rules (78-baseband-plan.md). Pure.
    - On a modem boot plusra1n-bbfs must have served the modem file system from RAM; on any other boot it must be silent.
    - iOS 17's modem firmware must not be at its update path (held aside) on a modem boot.
    - No baseband updater flash / erase / sync command in the modem manager's logs."""
    alarms = []
    modem = 'plusra1n-modem=1' in bootargs.split()
    served = 'modem file system in RAM' in bbfs_log
    if modem and not served:
        alarms.append('plusra1n-bbfs did not serve the modem file system from RAM: '
                      + (bbfs_log.strip().splitlines() or ['(no log)'])[-1][:200])
    if not modem and bbfs_log.strip() and not bbfs_log.startswith('cat: '):
        alarms.append('plusra1n-bbfs ran on a boot without plusra1n-modem=1')
    if modem and 'Mav13.Release.bbfw' in firmware_listing.replace('Mav13.Release.bbfw.plusra1n-held', ''):
        alarms.append('iOS 17 modem firmware is at its update path on a modem boot (block not in place)')
    for line in abm_text.splitlines():
        if re.search(MODEM_UPDATER_ALARMS, line):
            alarms.append('modem updater: ' + line.strip()[:200])
    return alarms


def sep_stage_findings(bootargs: str, noeff_count: str, sep_log: str, keybag_log: str) -> list:
    """Stage-level stop rules (77-sep-storage-plan.md 4.3/4.4). Pure.
    - The live /defaults carries no-effaceable-storage exactly on the keybag stage (NOEFF-1).
    - A plusra1n-sep step that hit its time limit (a possible AKS-gate deadlock) is a stop.
    - plusra1n-keybag's create step with an UNKNOWN outcome (still in the kernel at the watchdog) is a stop."""
    alarms = []
    keybag_stage = 'plusra1n-keybag=1' in bootargs.split()
    try:
        noeff = int(noeff_count.strip().splitlines()[-1]) > 0
    except (ValueError, IndexError):
        noeff = None
    if noeff is None:
        alarms.append('the live /defaults could not be read for no-effaceable-storage')
    elif noeff != keybag_stage:
        alarms.append(f'live /defaults no-effaceable-storage is {"present" if noeff else "absent"} on a '
                      f'{"keybag" if keybag_stage else "non-keybag"} boot')
    for line in sep_log.splitlines():
        if line.startswith('HANG:') or 'still running after' in line:
            alarms.append('plusra1n-sep: ' + line.strip()[:200])
    for line in keybag_log.splitlines():
        if 'outcome UNKNOWN' in line:
            alarms.append('plusra1n-keybag: ' + line.strip()[:200])
    return alarms


def mkbstate_binary(project: Project) -> Path:
    """The pinned mkbstate build (private research folder or tools/ios17-tests/mkbstate), checked against the trust
    profile; None when it is missing or not trusted (the check then skips the lock-state probe)."""
    programs = storage_test_programs(project)
    for candidate in (RESEARCH / 'tools/mkbstate/mkbstate', project.root / 'tools/ios17-tests/mkbstate/mkbstate'):
        if candidate.is_file() and cdhash_of(candidate) in programs:
            return candidate
    return None


def sep_check(project: Project, port=2224):
    """After a SEP-stage storage boot (77-sep-storage-plan.md): read-only report of the Secure Enclave, the RAM xART, AKS
    and the lock state, against plan 76's stop rules. Uses the launchd SSH (phone port 2223). Its only writes are the
    kernel-log helper and the mkbstate probe, copied into the RAM /private/var (refused unless /private/var is the
    tmpfs). Never runs seputil, mount, umount, an NVRAM write or anything that writes storage; NVRAM is only read
    (`nvram -p`, the NVRAM watch)."""
    report, saved = [], {}
    with connect(project, port, remote_port=LAUNCHD_SSH):
        phone = Phone(project, port)
        for _ in range(12):
            rc, text = phone.sh('uname -r', 20)
            if rc == 0 and text.strip():
                break
            time.sleep(5)
        require(rc == 0 and text.strip().split('.')[0] == '23',
                'The phone did not answer as iOS 17 on its launchd SSH (port 2223).')
        mounts = phone.out('/sbin/mount', 20)
        saved['mount'] = mounts
        require(re.search(r' on /private/var \((tmpfs|mount_tmpfs)', mounts),
                '/private/var is not the RAM tmpfs on this boot; refusing to copy anything.')
        bootargs = phone.out('sysctl -n kern.bootargs', 10).strip()
        _, boot = phone.sh('sysctl -n kern.boottime; date +%s', 20)
        started, now = re.search(r'sec = (\d+)', boot), re.search(r'^(\d{9,})\s*$', boot, re.M)
        report.append(f'Boot args: {bootargs}')
        if started and now:
            report.append(f'Uptime: {int(now.group(1)) - int(started.group(1))} s.')
        for path in SEP_BOOT_LOGS:
            rc, body = phone.sh(f'cat {path} 2>&1', 20)
            saved[path.rsplit('/', 1)[-1]] = body
        sep_log = saved['plusra1n-sep.log']
        report.append('plusra1n-sep said:')
        report += ['  ' + l[:200] for l in sep_log.splitlines() if l.strip()][-25:]
        if 'plusra1n-modem=1' in bootargs.split():
            report.append('plusra1n-bbfs said:')
            report += ['  ' + l[:200] for l in saved['plusra1n-bbfs.log'].splitlines() if l.strip()][-10:]
        if 'plusra1n-keybag=1' in bootargs.split():
            report.append('plusra1n-keybag said:')
            report += ['  ' + l[:200] for l in saved['plusra1n-keybag.log'].splitlines() if l.strip()][-25:]
            report.append('plusra1n-keybag result: ' + ' | '.join(l.strip() for l in
                                                                  saved['plusra1n-keybag.result'].splitlines() if l.strip()))
        saved['sep-booted'] = phone.out(SEP_POLL, 30)
        report.append('AppleSEPManager: ' + (saved['sep-booted'].strip() or '(no sep-booted property)'))
        hdix = phone.out('ioreg -r -c IOHDIXController -l -w0 | grep -E \'"(BSD Name|Size|Writable)" =\'', 30)
        saved['hdix'] = hdix
        roles = phone.out('for d in /dev/disk*s*; do echo $d $(/System/Library/Filesystems/apfs.fs/apfs.util -p $d '
                          '2>/dev/null); done', 60)
        saved['volume-roles'] = roles
        from .phone_console import helper_binary
        helper = RAM_TMP + '/plusra1n-check-dmesg'
        phone.push(helper_binary(project), f'cat > {helper} && chmod 755 {helper}')
        kernel_log = phone.out(f'{helper} 2>/dev/null', 60)
        saved['kernel-log'] = kernel_log
        early = saved.get(SEP_DMESG_COPY.rsplit('/', 1)[-1], '')
        early = '' if early.startswith('cat: ') else early               # 'cat: ...: No such file' when it was not kept
        saved['noeff-live'] = phone.out(NOEFF_LIVE, 30)
        saved['nvram'] = phone.out('nvram -p 2>&1', 30)
        noeff_live = saved['noeff-live'].strip().splitlines()[-1:] == ['1']
        found = sep_boot_findings(early + '\n' + kernel_log, mounts, hdix, roles, noeff=noeff_live)
        found['alarms'] += nvram_findings(saved['nvram'])
        found['alarms'] += sep_stage_findings(bootargs, saved['noeff-live'], saved['plusra1n-sep.log'],
                                              saved['plusra1n-keybag.log'])
        # 78-baseband-plan.md: the modem stage (read-only: the modem manager's own log files, the update folder listing).
        saved['abm-logs'] = phone.out(f"find {ABM_LOGS} -type f 2>/dev/null | head -50 | while read f; do echo \"== $f\"; "
                                      f"tail -n 400 \"$f\"; done", 60)
        saved['modem-firmware'] = phone.out('ls -la /usr/standalone/update/ 2>&1', 20)
        saved['modem-boot-fw'] = phone.out('ls -la /private/preboot/*/usr/local/standalone/firmware/Baseband/Mav13/ 2>&1; '
                                           'cat /private/var/wireless/Library/Logs/log-bb-live-stats.txt 2>&1', 20)
        found['alarms'] += modem_findings(bootargs, saved['plusra1n-bbfs.log'], saved['abm-logs'], saved['modem-firmware'])
        if 'plusra1n-modem=1' in bootargs.split() and 'bbticket.der' not in saved['modem-boot-fw']:
            found['alarms'].append('modem boot firmware folder /private/preboot/<hash>/usr/local/standalone/firmware/'
                                   'Baseband/Mav13 is missing')
        found['modem_kernel'] = [l.strip()[:200] for l in (early + '\n' + kernel_log).splitlines()
                                 if re.search(MODEM_KERNEL, l)][-40:]
        probe = mkbstate_binary(project)
        if probe:
            phone.push(probe, f'cat > {MKBSTATE_COPY} && chmod 755 {MKBSTATE_COPY}')
            require(phone.remote_sha256(MKBSTATE_COPY) == sha256(probe), 'The mkbstate copy on the phone differs.')
            saved['mkbstate'] = phone.out(f'{MKBSTATE_COPY} 2>&1', 60)
        else:
            saved['mkbstate'] = '(mkbstate not available or not trusted by this boot: skipped)'
        _, ps = phone.sh('ps -axo pid=,etime=,comm= 2>&1 | grep -E "SpringBoard|keybagd|usermanagerd|seputil|'
                         'mobile_obliterator|containermanagerd|backboardd|CommCenter|abm-helper|WirelessRadioManager" | grep -v grep', 20)
        saved['ps'] = ps
        pattern = '|'.join(WATCHED + ('keybagd', 'seputil'))
        _, log = phone.sh(f"grep -h -E '{pattern}' {LAUNCHD_LOGS} 2>/dev/null | head -n 4000", 60)
        saved['launchd'] = log
    report.append(f"RAM disk {', '.join(found['ram_disks']) or 'none'}, volume {', '.join(found['ram_volumes']) or 'none'}; "
                  f"/private/xarts: {found['xarts_mount'] or 'not mounted'}")
    report.append(f"Kernel: SEP/OS alive {'yes' if found['sep_alive'] else 'NO'}; gigalocker bypass "
                  f"{found['bypass'] or 'not seen'}; xART served lines {found['xart_served']}; AKS negotiated "
                  f"{'yes' if found['aks_negotiated'] else 'no'}; e00002d8 lines {found['aks_refused']}")
    report.append(f"APFS: hibernate-lock (read-only) on {found['hibernate_locked'] or 'NOTHING'}; checkpoint xids "
                  f"{found['checkpoint_xids'] or 'not in the log'} (NVMe baseline {NVME_XID_BASELINE})")
    if found.get('modem_kernel'):
        report.append('Modem (kernel lines):')
        report += ['  ' + l for l in found['modem_kernel']]
    report.append('Lock state (mkbstate):')
    report += ['  ' + l[:300] for l in saved['mkbstate'].splitlines() if l.strip()][:12]
    report.append('Processes:')
    report += ['  ' + l.strip()[:160] for l in saved['ps'].splitlines() if l.strip()]
    exits = tally_exits([l for l in saved['launchd'].splitlines() if l.strip()])
    report.append('Exits (launchd log): ' + ', '.join(f'{n} {e["exits"]}x' for n, e in exits.items() if e['exits'])
                  or 'Exits (launchd log): none of the watched services exited')
    if found['panic_lines']:
        report.append('Kernel panic/REQUIRE lines: ' + ' | '.join(found['panic_lines']))
    report.append('STOP-RULE ALARMS: ' + ('; '.join(found['alarms']) if found['alarms'] else 'none'))
    text = '\n'.join(report)
    path = save_run(project, 'sep-check', text + ''.join(f'\n\n--- {k} ---\n{v}' for k, v in saved.items()))
    for line in report:
        say(line, 'error' if line.startswith('STOP-RULE ALARMS: ') and found['alarms'] else 'info')
    say(f'SEP check saved: {path}', 'success' if not found['alarms'] else 'error')
    return found


ACMPROBE_COPY = '/private/var/plusra1n-acmprobe'   # RAM_TMP (the earlyboot tmpfs)
ACMPROBE_COPY_STOCK = '/mnt1/plusra1n-acmprobe'      # sep-ram-stock: the ramdisk's RAM tmpfs
ACM_KERNEL = re.compile(r'SEP cmd\(|handleSEPMessage|AppleCredentialManagerUserClient|SEPEndpoint enabled|'
                        r'SEP/OS is alive|ACMContextCreate')


def acm_tally(kernel_log: str) -> dict:
    """'cmd N: acmErr E' -> count, from the kernel's "SEP cmd(N)~... acmErr=E" lines."""
    tally = {}
    for cmd, err in re.findall(r'SEP cmd\((\d+)\)~\d+ .*?acmErr=(-?\d+)', kernel_log):
        key = f'cmd {cmd}: acmErr {err}'
        tally[key] = tally.get(key, 0) + 1
    return tally


def acmprobe_binary(project: Project) -> Path:
    """The pinned acmprobe build (private research folder or tools/ios17-tests/acmprobe), checked against the trust
    profile; None when it is missing or not trusted by this boot."""
    programs = storage_test_programs(project)
    for candidate in (RESEARCH / 'tools/acmprobe/acmprobe', project.root / 'tools/ios17-tests/acmprobe/acmprobe'):
        if candidate.is_file() and cdhash_of(candidate) in programs:
            return candidate
    return None


def acm_probe(project: Project, port=2224):
    """78-baseband-plan.md section 15: after a SEP-stage storage boot, ask the SEP's credential manager the simplest
    questions (ping, get-environment-variable 0..47, one context create that is deleted at once) through iOS 17's own
    LocalAuthentication, then read the kernel's ACM lines. Uses the launchd SSH (phone port 2223). Its only writes are
    the probe and the kernel-log helper, copied into the RAM /private/var (refused unless /private/var is the tmpfs)."""
    probe = acmprobe_binary(project)
    require(probe is not None, 'acmprobe is missing or not a test program this boot trusts (storage-test-cdhashes.json). '
            'Build tools/ios17-tests/acmprobe, enable its pin and rebuild the boot (build ios17 --replace) first.')
    saved = {}
    with connect(project, port, remote_port=LAUNCHD_SSH):
        phone = Phone(project, port)
        for _ in range(12):
            rc, text = phone.sh('uname -r', 20)
            if rc == 0 and text.strip():
                break
            time.sleep(5)
        require(rc == 0 and text.strip().split('.')[0] == '23',
                'The phone did not answer as iOS 17 on its launchd SSH (port 2223).')
        mounts = phone.out('/sbin/mount', 20)
        require(re.search(r' on /private/var \((tmpfs|mount_tmpfs)', mounts),
                '/private/var is not the RAM tmpfs on this boot; refusing to copy anything.')
        phone.push(probe, f'cat > {ACMPROBE_COPY} && chmod 755 {ACMPROBE_COPY}')
        require(phone.remote_sha256(ACMPROBE_COPY) == sha256(probe), 'The acmprobe copy on the phone differs.')
        saved['acmprobe'] = phone.out(f'{ACMPROBE_COPY} 2>&1', 180)
        saved['acmprobe-raw'] = phone.out(f'{ACMPROBE_COPY} raw 2>&1', 300)   # 78 section 18: hand-built pings
        from .phone_console import helper_binary
        helper = RAM_TMP + '/plusra1n-check-dmesg'
        phone.push(helper_binary(project), f'cat > {helper} && chmod 755 {helper}')
        saved['kernel-log'] = phone.out(f'{helper} 2>/dev/null', 60)
    acm_lines = [l.strip()[:220] for l in saved['kernel-log'].splitlines() if ACM_KERNEL.search(l)]
    summary = [l for l in saved['acmprobe'].splitlines() if not l.startswith('ACMGetEnvironmentVariable(')]
    report = ['acmprobe said:'] + ['  ' + l[:220] for l in summary if l.strip()]
    report += ['acmprobe raw said:'] + ['  ' + l[:220] for l in saved['acmprobe-raw'].splitlines() if l.strip()][:40]
    report += ['Kernel ACM lines (last 40):'] + ['  ' + l for l in acm_lines[-40:]]
    text = '\n'.join(report)
    path = save_run(project, 'acm-probe', text + ''.join(f'\n\n--- {k} ---\n{v}' for k, v in saved.items()))
    for line in report:
        say(line, 'info')
    say(f'ACM probe saved: {path}', 'success')
    return saved


# -------------------------------------------------------------------------------------------------------- system check

LAUNCHD_LOGS = '/private/var/log/com.apple.xpc.launchd/launchd.log*'
CRASH_DIRS = ('/private/var/mobile/Library/Logs/CrashReporter', '/private/var/mobile/Library/Logs/CrashReporter/Retired')
CONTAINER_DIRS = ('/private/var/containers/Data/InternalDaemon', '/private/var/containers/Data/PluginKitPlugin',
                  '/private/var/mobile/Containers/Data/System')
LISTED_DIRS = ('/private/var/containers', '/private/var/containers/Data', '/private/var/mobile/Containers',
               '/private/var/mobile/Containers/Data')
# The services whose state decides whether the home screen can come up (docs/ios17-progress-log.md section 1).
# usermanagerd is the persona source: pkd/lsd resolve their data container against a personal persona it must list,
# and a SEP-less boot that never ran Setup has an empty/incomplete persona table (see the persona findings in the log).
WATCHED = ('pkd', 'lsd', 'SpringBoard', 'backboardd', 'containermanagerd', 'cfprefsd', 'cryptexd', 'bluetoothd',
           'usermanagerd')
CRASH_DETAIL = ('pkd', 'lsd', 'SpringBoard', 'usermanagerd')
# persona.kb / usersession.kb: written by usermanagerd on the earlyboot keybags tmpfs. The persona IDs that actually
# exist are logged by the kernel ("Allocated kernel persona with ID: N") and by usermanagerd ("Loaded persona manifest
# ... N user(s)"); a healthy table has the personal persona id 100 that Setup assigns. Reading the .kb binary directly
# is unreliable, so the probe reads those log lines plus the persona-resolve errors downstream clients print.
PERSONA_KB = ('/private/var/keybags/persona.kb', '/private/var/keybags/usersession.kb')
PERSONA_LOG_TERMS = ('Allocated kernel persona', 'persona manifest', 'personal persona', 'resolvePersona',
                    'invalid persona', 'persona-less', 'no personal persona', 'PersonaID', 'persona id')
# RAM only: everything the check writes on the phone goes here, and only when /private/var is the earlyboot tmpfs.
RAM_TMP = '/private/var'   # the earlyboot tmpfs root: always there (the phone has no mkdir, mv or rm)
# Where the check may write (the log helper and the stackshot): every iOS 17 (Darwin 23) boot in this project keeps the
# phone's storage read-only (the e3 kernel's H6 hold on the storage boot; a ramdisk on the RAM-only tests), so its
# /private/var is RAM. The check has already required Darwin 23 before it writes anything. (A boot-args test and a
# `mount | grep` test both answered no on the 2026-12-07 storage boots, so neither is used.)
# The stackshot settings that worked on the 24-stack / 28-gpudisp storage boots (docs/ios17-logs).
SPINDUMP = ('/usr/sbin/spindump -noIPC -notarget 1 100 -stackshotsOnly -noProcessingWhileSampling -noSymbolicate '
            '-noBulkSymbolication -noText -o ')


def label_service(line: str):
    """(watched service, pid) a launchd line is about: taken from its label, e.g. `(user/501/com.apple.pluginkit.pkd
    [214])`, so `sent by backboardd[64]` inside a SpringBoard line is not counted for backboardd."""
    found = re.search(r'\(([^()\s]+) \[(\d+)\]\)', line)
    if not found:
        return None, None
    parts = found.group(1).split('/')[-1].split('.')
    for name in WATCHED:
        if name in parts:
            return name, found.group(2)
    return None, None


def tally_exits(lines: list) -> dict:
    """{service: {'exits', 'signals': {SIG: n}, 'codes': {code: n}, 'pids', 'ran_ms'}} from launchd log lines. One exit
    is the `exited due to …` / `exited with exit code …` line (not the `service state: exited` echo of it)."""
    found = {name: {'exits': 0, 'signals': {}, 'codes': {}, 'pids': [], 'ran_ms': []} for name in WATCHED}
    for line in lines:
        name, pid = label_service(line)
        if not name:
            continue
        entry = found[name]
        if pid not in entry['pids']:
            entry['pids'].append(pid)
        signal = re.search(r'exited due to (SIG[A-Z]+)', line)
        code = re.search(r'exited with exit code:? (-?\d+)', line)
        if signal or code:
            entry['exits'] += 1
            key, bucket = (signal.group(1), 'signals') if signal else (code.group(1), 'codes')
            entry[bucket][key] = entry[bucket].get(key, 0) + 1
            ran = re.search(r'ran for (\d+)ms', line)
            if ran:
                entry['ran_ms'].append(int(ran.group(1)))
    return found


def tally_crash_reports(names: list) -> dict:
    """{process: count} from crash report file names such as pkd-2026-12-07-133612.ips."""
    counts = {}
    for name in names:
        found = re.match(r'([A-Za-z][\w.]*?)-\d{4}-\d{2}-\d{2}-', name.strip())
        if found and name.strip().endswith('.ips'):
            counts[found.group(1)] = counts.get(found.group(1), 0) + 1
    return counts


def crash_reason(text: str, frames=8) -> list:
    """Short reason from one .ips crash report (a JSON header line, then the JSON body): exception, termination,
    the application-specific messages (an uncaught NSException's reason lands here) and the crashing thread's top
    frames. Format-tolerant: anything missing is just left out."""
    header, _, rest = text.partition('\n')
    try:
        body = json.loads(rest)
    except ValueError:
        return ['(crash report not readable as JSON)']
    out = []
    exc = body.get('exception') or {}
    if exc:
        out.append('exception: ' + ' '.join(str(exc[k]) for k in ('type', 'signal', 'subtype') if exc.get(k)))
    term = body.get('termination') or {}
    if term:
        reasons = term.get('reasons') or []
        out.append('termination: ' + ' '.join(str(x) for x in [term.get('namespace'), term.get('indicator')] if x)
                   + (' | ' + ' | '.join(map(str, reasons))[:300] if reasons else ''))
    for image, messages in (body.get('asi') or {}).items():
        for message in (messages if isinstance(messages, list) else [messages]):
            out.append(f'message ({image}): {str(message)[:400]}')
    images = [i.get('name') or i.get('path', '?').rsplit('/', 1)[-1] for i in body.get('usedImages') or []]
    trace = body.get('lastExceptionBacktrace')
    if not trace:
        threads = body.get('threads') or []
        index = body.get('faultingThread', 0)
        thread = threads[index] if isinstance(index, int) and index < len(threads) else {}
        trace = thread.get('frames') or []
        if thread.get('queue'):
            out.append(f'crashing queue: {thread["queue"]}')
    for frame in trace[:frames]:
        image = images[frame['imageIndex']] if isinstance(frame.get('imageIndex'), int) and frame['imageIndex'] < len(images) else '?'
        out.append(f'  at {image} ' + (frame.get('symbol') or f'+{frame.get("imageOffset", "?")}'))
    return out or ['(no reason fields in the crash report)']


def spindump_process(text: str, name='SpringBoard', limit=60) -> list:
    """From a decoded spindump: the named process's threads, their queue names, and what each waits on / is blocked
    by (the lines that say where it is stuck)."""
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if re.match(r'Process:\s+' + re.escape(name) + r'\b', line)), None)
    if start is None:
        return [f'({name} not in the snapshot)']
    out = []
    for line in lines[start:]:
        if out and re.match(r'Process:\s+', line):
            break
        if re.search(r'^Process:|^\s*Thread 0x|DispatchQueue|[Bb]locked by|waiting on|[Ww]aiting for|turnstile|mach_msg|'
                     r'__psynch|semaphore|ulock|workq_kernreturn', line):
            out.append(line.rstrip()[:220])
        if len(out) >= limit:
            out.append('  …')
            break
    return out


def kernel_patch_stamp(project: Project) -> list:
    """What the last kernel build on this Mac put in the kernelcache, and whether the kernelcache the boot actually
    shipped to the phone matches that build. This answers the one thing every earlier system check left ambiguous:
    step 2 doesn't rebuild the kernel (it reuses the one `ios17-kernel` built under the iOS 17 kernel target), so
    identical crash behaviour tells us nothing unless we know the patched kernel is the one that ran. Reads the
    recorded 'kernel' stage from the iOS 17 kernel target (not the 20B82 target that runs this check) and compares
    the kernelcache.img4 that shipped in the storage-boot bundle to that build's hash. Nothing touches the phone."""
    # The kernel target: the project that `ios17-kernel` writes to. Same mapping build_storage17 uses.
    from .boot17 import kernel_project, OUTPUT as STORAGE_OUTPUT
    try:
        kproj = kernel_project(project)
    except Exception as error:
        return [f'Kernel build: (could not resolve kernel target: {error})']
    rec = kproj.read_state().get('stages', {}).get('kernel')
    if not rec:
        return [f'Kernel build: NO record in {kproj.target}/work/state.json — the iOS 17 kernel has never been built '
                'on this Mac, so the booted kernelcache is whatever was there before. Run step 2 to rebuild (the '
                'ios17-kernel step is now part of its prepare).']
    parts = [f"{rec.get('format', '?')}/{rec.get('trailer', '?')}"]

    def _sites(key):
        sub = rec.get(key)
        if isinstance(sub, dict) and isinstance(sub.get('sites'), list):
            return len(sub['sites'])
        return None

    rootful, lockstate = _sites('rootful'), _sites('lockstate')
    parts.append(f'rootful {rootful} sites' if rootful is not None else 'rootful OFF')
    parts.append(f'sep-unlock {lockstate} sites' if lockstate is not None
                 else 'sep-unlock OFF (built with --no-sep-unlock or before the patch landed)')
    acm_nowait = _sites('acm_nowait')
    parts.append(f'acm-nowait {acm_nowait} sites' if acm_nowait is not None
                 else 'acm-nowait OFF (built with --no-acm-nowait or before the patch landed)')
    acm_scrd = _sites('acm_scrd')
    parts.append(f'acm-scrd-retry {acm_scrd} site' if acm_scrd is not None
                 else 'acm-scrd-retry OFF (no ACM-NOWAIT, or built before the patch landed)')
    acm_v0 = _sites('acm_v0')
    parts.append(f'acm-v0 {acm_v0} sites' if acm_v0 is not None
                 else 'acm-v0 OFF (no ACM-NOWAIT, or built before the patch landed)')
    for key, label in (('pcie', 'pcie'), ('gpu', 'gpu'), ('display', 'display'), ('pmu', 'pmu'), ('sn2400', 'sn2400')):
        if rec.get(key):
            parts.append(label)
    report = [f'Kernel build ({kproj.target}): ' + ' · '.join(parts) + '.']

    # The storage-boot bundle's receipt.json records the kernel_raw_sha256 it was built against. Compare to this
    # kernel build's raw_sha256: equal -> the booted kernel IS this build; different -> step 2's `build ios17` has
    # not been rerun since the kernel was rebuilt, so the phone is still booting the previous kernel.
    import json
    want_raw = rec.get('raw_sha256')
    at = rec.get('at')
    if at:
        report.append(f'  Kernel stage recorded at: {at} UTC.')
    receipt = project.output / STORAGE_OUTPUT / 'receipt.json'
    if want_raw and receipt.is_file():
        try:
            shipped_raw = json.loads(receipt.read_text()).get('kernel_raw_sha256')
        except Exception as error:
            shipped_raw = None
            report.append(f'  (could not read {receipt}: {error})')
        if shipped_raw == want_raw:
            report.append(f'  Booted kernel matches this build (raw sha {want_raw[:12]}…).')
        elif shipped_raw:
            report.append(f'  WARNING: the storage boot was built against kernel {shipped_raw[:12]}…, not the current '
                          f'build {want_raw[:12]}…. The phone just booted the OLD kernel. Rerun step 2.')
        else:
            report.append(f'  (receipt.json has no kernel_raw_sha256.)')
    elif want_raw:
        report.append(f'  (no storage-boot receipt at {receipt}.)')
    # Ground-truth check: decode the published kernelcache with the img4 tool and run find_sites on it. If the sites
    # are found (count == 1 each), the kernel is UNPATCHED. If an error is raised, the kernel was patched (patterns
    # no longer match). Deterministic — does not depend on state.json.
    report += lockstate_bytes_check(project, kproj)
    return report


def lockstate_bytes_check(project, kernel_project) -> list:
    """Independent of state.json: decode the published kernelcache with `img4` and run find_sites on the raw bytes.
    If find_sites succeeds -> the kernel is UNPATCHED (the pre-patch patterns are still there). If it raises -> the
    kernel IS patched (patterns gone)."""
    import tempfile, subprocess
    from pathlib import Path
    im4p = kernel_project.output / 'kernel' / 'kernelcache.im4p'
    if not im4p.is_file():
        return [f'  Lockstate bytes check: skipped (no {im4p}).']
    try:
        from .kc import KC
        from .kernel_lockstate_17 import find_sites
        from .core import PortError
        img4 = project.tool('img4')
        with tempfile.TemporaryDirectory(prefix='lockcheck-') as d:
            decoded = Path(d) / 'raw'
            project.run([img4, '-i', str(im4p), '-o', str(decoded)])
            kc = KC(decoded)
            try:
                find_sites(kc)
            except PortError as error:
                return [f'  Lockstate bytes check: PATCHED (find_sites refused the kernel: {str(error)[:120]}). '
                        'The sep-unlock patch IS in the booted kernel.']
            return ['  Lockstate bytes check: UNPATCHED (find_sites found the pre-patch sites in the booted kernel). '
                    'The sep-unlock patch is NOT in effect this run — the auto-rebuild on `build ios17 --replace` '
                    'did not run or `--no-sep-unlock` was passed.']
    except Exception as error:
        return [f'  Lockstate bytes check: skipped ({type(error).__name__}: {str(error)[:120]}).']


# The System container that LaunchServices (lsd) opens for its database. On this SEP-less, Data-never-mounted boot the
# container tree lives on the earlyboot RAM tmpfs; the question each run answers is whether this subtree survives past
# containermanagerd's own first pass (~1 min in) or gets rebuilt without the System container lsd needs.
FORENSIC_TREES = ('/private/var/mobile/Containers/Data', '/private/var/containers/Data')
# os_log / launchd lines that explain who creates or refuses the System container and whether the device reads as locked.
FORENSIC_LOG_TERMS = ('containermanagerd', 'mobile_installation', 'installd', 'MCMContainer', 'System container',
                      'deviceLockState', 'lockState', 'keybag', 'launchservices', 'LaunchServices')
# The decisive question probe v3 left open: when containermanagerd fails to finish a container, WHICH error does it get —
# the SEP IOReturn 0xe00002d8 (a keystore/keybag call), a plain POSIX errno from the content-protection fcntl
# (ENOTSUP 45 on tmpfs / EPERM 1 / EROFS 30 / EINVAL 22), or a persona/ownership refusal? The answer picks the patch.
# These are the words/codes that carry that answer in any log on the device.
CPROTECT_ERROR_TERMS = ('e00002d8', 'e00002', 'MKBGetDeviceLockState', 'MobileKeyBag', 'AppleKeyStore', 'keystore',
                        'keybag', 'SEP is not booted', 'protection class', 'SETPROTECTIONCLASS', 'cp_vnode_setclass',
                        'cprotect', 'set_protection_class', 'class key', 'unwrap', 'Operation not permitted',
                        'errno', 'ENOTSUP', 'not supported', 'EPERM', 'content protection', 'setProtectionClass')
# Every place a daemon's own os_log/stderr can land on a SEP-less storage boot (logd may be down, so cast wide).
CPROTECT_LOG_GLOBS = (LAUNCHD_LOGS, '/private/var/log/*.log', '/private/var/log/asl/*',
                      '/private/var/mobile/Library/Logs/CrashReporter/*.ips', '/private/var/tmp/*.log')
# containermanagerd records each container's intended owner/class in this metadata plist; a half-made one often names
# the step that failed.
CM_METADATA = '.com.apple.mobile_container_manager.metadata.plist'


def system_container_forensics(phone) -> tuple:
    """Read-only capture aimed at the real wall: the full, timestamped container-data trees (not the 80-line head the
    overview prints) and the log lines about who builds/refuses the System container. Returns (report lines, saved
    blobs). Never writes to the phone."""
    report, saved = [], {}
    for tree in FORENSIC_TREES:
        _, listing = phone.sh(f'ls -laR {tree} 2>&1 | head -n 200', 30)
        saved[f'tree{tree.replace("/", "_")}'] = listing
    data = saved.get('tree_private_var_mobile_Containers_Data', '')
    has_system = bool(re.search(r'(^|/)System\b', data, re.M)) or '/System:' in data
    report.append('System container under mobile/Containers/Data: ' + ('present in the tree' if has_system
                  else 'ABSENT — lsd has no System container to open its LaunchServices database in.'))
    pattern = '|'.join(FORENSIC_LOG_TERMS)
    _, logs = phone.sh(f"grep -h -iE '{pattern}' {LAUNCHD_LOGS} 2>/dev/null | tail -n 60", 40)
    saved['container-logs'] = logs
    picked = [ln.strip() for ln in logs.splitlines() if ln.strip()]
    report.append(f'Container / lock-state log lines: {len(picked)} found' + (':' if picked else ' (none).'))
    report += ['  ' + ln[:200] for ln in picked[-18:]]
    return report, saved


def persona_forensics(phone) -> tuple:
    """Read-only probe for the persona blocker: a SEP-less boot never runs Setup, so usermanagerd's persona table has
    no personal persona (id 100) and every client that resolves a container against it (pkd, lsd, installd) fails. Reports
    the keybag file sizes, which persona IDs the kernel/usermanagerd actually created, and any persona-resolve errors.
    Returns (report lines, saved blobs). Never writes to the phone."""
    report, saved = [], {}
    for kb in PERSONA_KB:
        _, info = phone.sh(f'ls -l {kb} 2>&1', 15)
        report.append(f'  {kb}: ' + (info.strip().split("\n")[0] if info.strip() else '(no answer)'))
    pattern = '|'.join(PERSONA_LOG_TERMS)
    _, logs = phone.sh(f"grep -h -iE '{pattern}' {LAUNCHD_LOGS} 2>/dev/null | tail -n 80", 40)
    saved['persona-logs'] = logs
    lines = [ln.strip() for ln in logs.splitlines() if ln.strip()]
    # Which persona IDs exist: the kernel logs one line per persona it allocates.
    ids = sorted({m.group(1) for ln in lines for m in [re.search(r'persona.{0,12}ID[:\s]+(\d+)', ln, re.I)] if m})
    report.append('Persona IDs the kernel/usermanagerd created: ' + (', '.join(ids) if ids else 'NONE found in the log.'))
    if ids and '100' not in ids:
        report.append('  -> personal persona id 100 is ABSENT. This is the SEP-less "never ran Setup" blocker: clients '
                      'that resolve their data container against the personal persona (pkd, lsd) cannot, and abort.')
    elif '100' in ids:
        report.append('  -> personal persona id 100 IS present (table looks more complete than expected — re-read the clients).')
    manifest = [ln for ln in lines if 'persona manifest' in ln.lower()]
    report += ['  ' + ln[:200] for ln in manifest[-4:]]
    errors = [ln for ln in lines if re.search(r'invalid persona|no personal persona|persona-less|resolvePersona', ln, re.I)]
    report.append(f'Persona-resolve errors downstream: {len(errors)} found' + (':' if errors else ' (none).'))
    report += ['  ' + ln[:200] for ln in errors[-10:]]
    return report, saved


def cprotect_failure_probe(phone) -> tuple:
    """Read-only: pin the EXACT error containermanagerd gets at the moment a container fails to complete, so we know which
    lever is real (probe v3 showed the kernel content-protection layer never emits 0xe00002d8 — that code is only the SEP
    keystore kext, reached by a separate keybag call). Three independent reads, none of which writes to the phone:

      1. Every log line on the device that carries the error vocabulary (the SEP IOReturn, the keystore/keybag call names,
         or a plain POSIX errno from the set-protection-class fcntl), with 2 lines of context, correlated so the call and
         its returned code sit together.
      2. The half-made System containers themselves: directories owned nobody / mode 000, with their BSD flags, and —
         where it exists — the container-manager metadata plist that names the owner/class the daemon was trying to set.
      3. containermanagerd's own recent os_log, via `log show` if logd happens to be up (best-effort, short timeout; skipped
         cleanly when the logging stack is down, which is common on a SEP-less boot).

    Returns (report lines, saved blobs)."""
    report, saved = [], {}

    # 1. Error vocabulary with context, across every log location (logd may be down, so read the files directly).
    pattern = '|'.join(re.escape(t) for t in CPROTECT_ERROR_TERMS)
    globs = ' '.join(CPROTECT_LOG_GLOBS)
    _, hits = phone.sh(f"grep -h -iE -B2 -A2 '{pattern}' {globs} 2>/dev/null | tail -n 300", 60)
    saved['cprotect-error-log'] = hits
    lines = [ln.rstrip() for ln in hits.splitlines() if ln.strip() and ln.strip() != '--']
    # Lines that actually carry a return code or errno are the ones that answer the question — surface those first.
    coded = [ln for ln in lines if re.search(r'0xe0[0-9a-f]{6}|\berrno\b|=\s*-?\d{1,3}\b|ENOTSUP|EPERM|EROFS|EINVAL'
                                             r'|not permitted|not supported', ln, re.I)]
    seen_e00002d8 = any('e00002d8' in ln.lower() for ln in lines)
    report.append(f'Error-vocabulary log lines: {len(lines)} found ({len(coded)} carry a code/errno).')
    report.append(f'  SEP IOReturn 0xe00002d8 seen in a log: {"YES" if seen_e00002d8 else "no"} '
                  '(YES => a keystore/keybag call is the blocker, not the content-protection fcntl).')
    report += ['  ' + ln[:200] for ln in (coded or lines)[-24:]]

    # 2. The half-made System containers: who owns them, their flags, and the metadata plist naming the intended step.
    failed = []
    for tree in FORENSIC_TREES:
        # Depth-2 so we see the per-UUID container dirs, not every file inside them.
        _, bad = phone.sh(f"find {tree} -maxdepth 2 \\( -user nobody -o -perm 000 \\) -print 2>/dev/null | head -n 40", 40)
        failed += [ln.strip() for ln in bad.splitlines() if ln.strip()]
    report.append(f'Half-made containers (owned nobody or mode 000): {len(failed)} found'
                  + (':' if failed else ' (none — the wall is upstream of container creation).'))
    for path in failed[:6]:
        _, attrs = phone.sh(f'ls -ldO {path} 2>&1', 15)
        report.append('  ' + attrs.strip()[:200])
        rc, meta = phone.sh(f'cat "{path}/{CM_METADATA}" 2>/dev/null | strings | head -n 40', 20)
        if rc == 0 and meta.strip():
            saved[f'meta{path.replace("/", "_")}'] = meta
            wanted = [m.strip() for m in meta.splitlines()
                      if re.search(r'class|persona|owner|Identity|uid|gid|Protection', m, re.I)]
            report += ['      ' + w[:160] for w in wanted[:8]]

    # 3. containermanagerd's own os_log, only if the logging stack is actually up.
    rc, probe = phone.sh('command -v log >/dev/null 2>&1 && echo yes || echo no', 15)
    if probe.strip() == 'yes':
        rc, shown = phone.sh("log show --last 10m --style compact "
                             "--predicate 'process == \"containermanagerd\" OR process == \"pkd\"' 2>&1 | tail -n 80", 90)
        if rc == 0 and shown.strip() and 'failed to' not in shown.lower()[:200] and 'error' not in shown.lower()[:40]:
            saved['containermanagerd-oslog'] = shown
            picked = [ln.strip() for ln in shown.splitlines()
                      if re.search(r'|'.join(re.escape(t) for t in CPROTECT_ERROR_TERMS), ln, re.I)]
            report.append(f'containermanagerd/pkd os_log (logd is up): {len(picked)} relevant lines:')
            report += ['  ' + ln[:200] for ln in picked[-16:]]
        else:
            report.append('containermanagerd os_log: logd did not answer (expected on a SEP-less boot) — '
                           'relying on the direct log read above.')
    else:
        report.append('containermanagerd os_log: no `log` tool on the device — relying on the direct log read above.')
    return report, saved


def system_check(project: Project, port=2222, wait=180):
    """After the iOS 17 storage boot: which home-screen services are crash-looping (launchd log), why pkd / lsd /
    SpringBoard crashed (their newest crash reports), which container directories exist and whether
    plusra1n-earlyboot created them (its own console lines), and what SpringBoard's threads are waiting on (a stackshot,
    decoded on the Mac). Reads the phone; the only things it writes are a log helper and the stackshot file, both in
    the RAM /private/var/tmp, and only when /private/var is the earlyboot tmpfs. Waits `wait` seconds after the boot
    so ~40 s crash loops show up, and retries through the known SSH gap (+40..+64 s)."""
    say(f'System check: letting iOS 17 run for {wait} s first (the crash loops repeat about every 40 s)…', 'info')
    time.sleep(wait)
    report, saved = [], {}
    with connect(project, port):
        phone = Phone(project, port)
        for attempt in range(6):
            rc, text = phone.sh('uname -r', 20)
            if rc == 0 and text.strip():
                break
            time.sleep(10)
        require(rc == 0 and text.strip().split('.')[0] == '23',
                f'The phone did not answer as iOS 17 over SSH (got {text.strip()[:60]!r}).')
        _, boot = phone.sh('sysctl -n kern.boottime; date +%s', 20)
        started, now = re.search(r'sec = (\d+)', boot), re.search(r'^(\d{9,})\s*$', boot, re.M)
        if started and now:
            report.append(f'Uptime: {int(now.group(1)) - int(started.group(1))} s.')
        rc_tmp, out_tmp = phone.sh('ls -ld ' + RAM_TMP, 20)
        ram = rc_tmp == 0
        bootargs = phone.sh('sysctl -n kern.bootargs', 10)[1].strip()
        saved['bootargs'], saved['mount'] = bootargs, phone.sh('mount', 10)[1]
        report.append('Boot args: ' + (bootargs[:220] or '(empty answer)'))
        report += kernel_patch_stamp(project)
        if not ram:
            report.append(f'Could not use {RAM_TMP} (exit {rc_tmp}): {out_tmp.strip()[:200] or "no output"}. '
                          'So no stackshot and no earlyboot lines this time.')

        # 1. The F4 folders, and earlyboot's own console lines (needs the kernel-log helper, copied into RAM).
        states = []
        for d in CONTAINER_DIRS:
            _, answer = phone.sh(f'ls -ld {d} 2>&1', 20)
            state = ('present' if answer.lstrip().startswith('d') else 'blocked by iOS (cannot look inside)'
                     if 'not permitted' in answer else 'MISSING' if 'No such file' in answer
                     else 'unknown: ' + answer.strip()[:80])
            states.append(f'{d.split("/private/var/", 1)[-1]}: {state}')
        report.append('F4 container directories: ' + '; '.join(states))
        _, listing = phone.sh(' '.join(['ls', '-la'] + list(LISTED_DIRS)) + ' 2>&1 | head -n 80', 20)
        saved['folders'] = listing
        report.append('Folders:')
        report += ['  ' + line[:160] for line in listing.splitlines() if line.strip()][:40]
        earlyboot = []
        if ram:
            try:
                from .phone_console import helper_binary
                helper = RAM_TMP + '/plusra1n-check-dmesg'
                phone.push(helper_binary(project), f'cat > {helper} && chmod 755 {helper}')
                _, kernel_log = phone.sh(f'{helper} 2>/dev/null', 60)
                saved['kernel-log'] = kernel_log
                earlyboot = [line for line in kernel_log.splitlines() if 'plusra1n-earlyboot' in line]
                report.append(f'Kernel log read: {len(kernel_log.splitlines())} lines.')
            except (PortError, OSError, subprocess.TimeoutExpired) as error:
                earlyboot = [f'(could not read the kernel log: {error})']
        report.append('plusra1n-earlyboot said: ' + ('' if earlyboot else 'nothing found in the kernel log '
                                                       '(it may have scrolled out of the buffer).'))
        report += ['  ' + line.strip()[:160] for line in earlyboot[:10]]

        # Forensics on the real wall: the full container-data trees and who builds/refuses the System container.
        fr_report, fr_saved = system_container_forensics(phone)
        report += fr_report
        saved.update(fr_saved)
        # The persona blocker upstream of the containers: is the personal persona (id 100) present at all?
        pf_report, pf_saved = persona_forensics(phone)
        report += pf_report
        saved.update(pf_saved)
        # The decisive read: the exact error code at the container-creation failure (0xe00002d8 vs a POSIX errno).
        report.append('')
        report.append('== content-protection failure (exact error at the wall) ==')
        cp_report, cp_saved = cprotect_failure_probe(phone)
        report += cp_report
        saved.update(cp_saved)

        # 2. Crash loops from launchd's own log.
        pattern = '|'.join(WATCHED)
        _, log = phone.sh(f"grep -h -E '{pattern}' {LAUNCHD_LOGS} 2>/dev/null | head -n 4000", 60)
        lines = [line for line in log.splitlines() if line.strip()]
        saved['launchd'] = '\n'.join(lines)
        exits = tally_exits(lines)

        # 3. Why pkd / lsd / SpringBoard crashed: their newest crash report each.
        _, crash_names = phone.sh('ls -1t ' + ' '.join(CRASH_DIRS) + ' 2>/dev/null | head -n 500', 30)
        saved['crash-reports'] = crash_names
        reasons = {}
        for name in CRASH_DETAIL:
            newest = next((n.strip() for n in crash_names.splitlines() if n.strip().startswith(name + '-')
                           and n.strip().endswith('.ips')), None)
            if newest:
                rc, body = phone.sh(f'cat {CRASH_DIRS[0]}/{newest} 2>/dev/null || cat {CRASH_DIRS[1]}/{newest}', 30)
                saved[f'crash-{newest}'] = body
                reasons[name] = (newest, crash_reason(body, frames=14))

        # 4. SpringBoard: still running? And a stackshot of what its threads wait on.
        springboard = None
        if exits['SpringBoard']['pids']:
            pid = exits['SpringBoard']['pids'][-1]
            rc, ps = phone.sh(f'ps -p {pid} -o pid=,etime=,comm=', 15)
            springboard = (pid, ps.strip() if rc == 0 and ps.strip() else '')
        stack = []
        if ram:
            shot = RAM_TMP + '/plusra1n-check.spindump'
            rc, out = phone.sh(f'{SPINDUMP}{shot} >/dev/null 2>&1; ls -l {shot}', 90)
            local = runs_dir(project) / f'system-check-{stamp()}.spindump'
            if rc == 0 and shot in out:
                try:
                    phone.pull(shot, local)
                    decoded = subprocess.run(['/usr/sbin/spindump', '-i', str(local)], capture_output=True, text=True,
                                             errors='replace', timeout=180, stdin=subprocess.DEVNULL)
                    if decoded.returncode == 0 and decoded.stdout.strip():
                        saved['spindump'] = decoded.stdout
                        stack = spindump_process(decoded.stdout)
                    else:
                        stack = [f'(the Mac could not decode the snapshot: {(decoded.stderr or decoded.stdout).strip()[:200]}; '
                                 f'raw file kept: {local})']
                except (PortError, OSError, subprocess.TimeoutExpired) as error:
                    stack = [f'(could not fetch or decode the snapshot: {error})']
            else:
                stack = [f'(the snapshot was not taken on the phone: exit {rc}, {out.strip()[:200] or "no output"})']

    report.append(f'launchd log: {len(lines)} lines about the watched services.')
    for name in WATCHED:
        entry = exits[name]
        detail = ', '.join([f'{k} {v}' for k, v in sorted(entry['signals'].items())]
                           + [f'exit code {k} x{v}' for k, v in sorted(entry['codes'].items())])
        ran = f'; ran {min(entry["ran_ms"]) // 1000}-{max(entry["ran_ms"]) // 1000} s each' if entry['ran_ms'] else ''
        verdict = 'no exits' if not entry['exits'] else f'exited {entry["exits"]}x ({detail}){ran}'
        report.append(f'  {name}: {verdict}' + (f'; pids {", ".join(entry["pids"][-6:])}' if entry['pids'] else ''))
    if springboard:
        pid, ps = springboard
        report.append(f'SpringBoard newest pid {pid}: ' + (f'running ({ps})' if ps else 'not running (or ps unavailable)'))
    counts = tally_crash_reports(crash_names.splitlines())
    report.append('Crash reports: ' + (', '.join(f'{n} {c}' for n, c in sorted(counts.items(), key=lambda x: -x[1])) or 'none'))
    for name in CRASH_DETAIL:
        if name in reasons:
            newest, why = reasons[name]
            report.append(f'Why {name} crashed ({newest}):')
            report += ['  ' + line for line in why]
    report.append('What SpringBoard is waiting on (stackshot):')
    report += ['  ' + line for line in stack]
    text = '\n'.join(report)
    extra = ''.join(f'\n\n--- {key} ---\n{value}' for key, value in saved.items())
    path = save_run(project, 'system-check', text + extra)
    for line in report:
        say(line, 'warning' if re.search(r'exited \d+x|MISSING|not running|could not', line) else 'info')
    say(f'System check saved: {path}', 'success')
    return text

