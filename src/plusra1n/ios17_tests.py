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
import subprocess
import tarfile
import tempfile
import time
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


# ------------------------------------------------------------------------------------------------------------------ SSH

class Phone:
    """Commands on the booted ramdisk over the USB forward (password login, nothing persistent)."""

    def __init__(self, project: Project, port: int, *, require_device=True):
        self.project, self.port = project, port
        self.ssh = SSH(project, port, require_device=require_device)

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

    def remote_sha256(self, remote_path: str) -> str:
        digest = hashlib.sha256()
        process = subprocess.Popen(self.base() + ['cat ' + shlex.quote(remote_path)], stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, env=self.env())
        for block in iter(lambda: process.stdout.read(1 << 20), b''):
            digest.update(block)
        process.wait(timeout=120)
        return digest.hexdigest()

    def darwin_major(self) -> int:
        found = re.search(r'(\d+)\.\d+', self.out('uname -r', 30))
        return int(found.group(1)) if found else 0

    def tmpfs(self, mount_point: str, size='200m'):
        """Mount a RAM tmpfs (only if nothing is mounted there; refuses anything that is not a tmpfs)."""
        status = self.out(f'if mount | grep -q " on {mount_point} ("; then mount | grep -q " on {mount_point} (tmpfs" '
                          f'&& echo TMPFS || echo OTHER; else mkdir -p {mount_point}; mount_tmpfs -s {size} {mount_point} '
                          f'&& echo TMPFS; fi', 30)
        require('TMPFS' in status, f'{mount_point} is not a RAM tmpfs ({status.strip()}); refusing to use it.')


def connect(project: Project, port: int):
    return forward(project, port)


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
    with connect(project, port):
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
            require(expected_sep is None or sep_sha == expected_sep,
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


def sep_run(project: Project, port=2222, watch_seconds=120):
    """Boot B (iOS 17, storage-link kernel: no storage visible): start the phone's own sepOS against a RAM copy of xART."""
    capture = latest_capture(project)
    record = json.loads((capture / 'capture.json').read_text())
    folder = capture / f'run-{stamp()}'
    folder.mkdir()
    log = []

    def note(name, text):
        (folder / f'{name}.txt').write_text(text)
        log.append(f'== {name}\n{text}')

    with connect(project, port):
        phone = Phone(project, port)
        require_ios17(phone)
        storage = phone.out('ioreg -r -c AppleEmbeddedNVMeController -w0 | head -3; echo NVME_END; ls /dev/disk* 2>&1; mount')
        note('storage-before', storage)
        require('AppleEmbeddedNVMeController' not in storage and 'No such file' in storage,
                'Storage is visible on this boot. The SEP test needs the iOS 17 "storage link" kernel test (no storage).')
        sep = phone.out('ioreg -r -l -w0 -c AppleSEPManager | grep sep-booted')
        require('No' in sep, 'The Secure Enclave is already marked booted; stopped.')
        dt = phone.out('ioreg -p IODeviceTree -n xART -w0 | grep -c "o xART"')
        require(dt.strip().startswith('1'), 'No xART devicetree node; stopped.')
        uuid = re.search(r'"IOPlatformUUID" = "([0-9A-F-]+)"', phone.out('ioreg -rd1 -c IOPlatformExpertDevice -w0'))
        require(uuid and f'{uuid.group(1)}.gl' == record['gl'], 'The host UUID does not match the captured gigalocker; stopped.')
        say('Checks passed: iOS 17, no storage visible, SEP not started, UUID matches.', 'success')
        phone.tmpfs('/mnt1', '64m')
        phone.tmpfs('/mnt9', '64m')
        phone.out('cp /usr/local/bin/plusra1n-dmesg /mnt1/ && chmod 755 /mnt1/plusra1n-dmesg')
        phone.push(capture / 'sep.img4', 'cat > /mnt9/sep.img4')
        phone.push(capture / 'xart-ram.dmg', 'cat > /mnt9/xart-ram.dmg')
        require(phone.remote_sha256('/mnt9/sep.img4') == record['sep_sha256']
                and phone.remote_sha256('/mnt9/xart-ram.dmg') == record['image_sha256'], 'Copies on the phone differ; stopped.')
        note('hdik', phone.out('hdik -nomount /mnt9/xart-ram.dmg 2>&1; ls /dev/disk*', 120))
        media = phone.out('ioreg -r -c IOMedia -w0 | grep "+-o" | sed "s/<class.*//"')
        note('media', media)
        require('NVMe' not in media and 'Apple disk image Media' in media, 'Unexpected disks after attaching the image; stopped.')
        volumes = phone.out('for d in /dev/disk*s1; do echo $d $(/System/Library/Filesystems/apfs.fs/apfs.util -p $d); done')
        xart = [l.split()[0] for l in volumes.splitlines() if l.strip().endswith(' xART')]
        require(len(xart) == 1, f'Expected one xART volume in the RAM image, found {len(xart)}.')
        rc, mounted = phone.sh(f'mkdir -p /mnt7; mount_apfs {xart[0]} /mnt7 2>&1; mount | grep " on /mnt7 "')
        note('mount', mounted)
        require(' on /mnt7 ' in mounted and 'read-only' not in mounted,
                'The RAM xART copy could not be mounted read-write (iOS 17 refuses it: known open issue, '
                'REHOST.md "T2 run 1"). Stopped before starting the Secure Enclave; nothing else was done.')
        gl = record['gl']
        phone.out(f'chown 0:0 /mnt7/{gl}; chmod 600 /mnt7/{gl}')
        confirm_action('All checks passed. Next: start the phone\'s own Secure Enclave software against the RAM copy of '
                       'xART (RAM only; a hang or panic needs a force reset, a DFU restore is the worst case).', 'LOAD SEP')
        init = phone.out('/usr/libexec/seputil --gigalocker-init 2>&1', 120)
        note('gigalocker-init', init)
        require('completed' in init.lower(), 'Gigalocker initialisation did not complete; stopped before loading. Force-reset the phone.')
        note('load', phone.out('/usr/libexec/seputil --load /mnt9/sep.img4 2>&1 | head -8; echo LOAD_RETURNED', 180))
        note('dmesg-after-load', phone.out('/mnt1/plusra1n-dmesg', 60))
        watch = []
        for second in range(5, watch_seconds + 1, 5):
            time.sleep(5)
            state = phone.out('ioreg -r -l -w0 -c AppleSEPManager | grep sep-booted; /usr/libexec/seputil --ping 2>&1 | head -1', 20)
            watch.append(f'+{second}s ' + ' '.join(state.split()))
            say(watch[-1])
        note('watch', '\n'.join(watch))
        note('securitymode', phone.out('/usr/libexec/seputil --securitymode 2>&1', 60))
        note('drivers', phone.out('for c in AppleSEPManager AppleSEPKeyStore AppleSEPXART AppleCredentialManager; '
                                  'do echo "== $c"; ioreg -r -c $c -w0 | head -4; done', 120))
        note('dmesg-after-watch', phone.out('/mnt1/plusra1n-dmesg', 60))
        phone.pull(f'/mnt7/{gl}', folder / 'gl-after.bin')
    changed = sha256(folder / 'gl-after.bin') != record['gl_sha256']
    booted = any('Yes' in line for line in watch[-3:])
    say(f'SEP test finished: sep-booted {"Yes" if booted else "No"} at the end; the RAM xART copy was '
        f'{"changed by the SEP" if changed else "not changed"}. Logs: {folder}. Next: force-reset, boot the iOS 16.1 SSH '
        "ramdisk and run 'ios17-test sep-verify'.", 'success' if booted else 'warning')


def sep_verify(project: Project, port=2222):
    """Boot C (iOS 16.1 SSH ramdisk, read-only): the real xART gigalocker and NVRAM must be unchanged since the capture."""
    capture = latest_capture(project)
    record = json.loads((capture / 'capture.json').read_text())
    with connect(project, port):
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


def status(project: Project):
    manifest = tests_dir(project) / 'manifest.json'
    say(f'Test files: {"imported " + json.loads(manifest.read_text())["at"] if manifest.is_file() else "not imported"}')
    captures = sorted(sep_dir(project).glob('capture-*'))
    say(f'Secure Enclave captures: {len(captures)}' + (f' (latest {captures[-1].name})' if captures else ''))
    runs = sorted(runs_dir(project).glob('*.txt'))[-5:]
    for run in runs:
        say(f'  run: {run.name}')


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
        # Read-only check: skip the DFU device-identity gate so a booted (non-DFU) phone can be read over the open
        # USB forward without re-entering DFU. The check only reads logs; it never writes storage.
        phone = Phone(project, port, require_device=False)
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
