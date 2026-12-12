"""Live phone console: streams the phone's kernel log (the verbose text on its screen) to the Mac over USB SSH.

`./run.sh --target <t> console` forwards SSH, makes sure the plusra1n-dmesg helper is on the phone (built into the
16.1 SSH ramdisk; copied into a RAM tmpfs on others), polls the kernel message buffer 4x/s and prints only the lines
that are new. Everything is also saved under work/targets/<t>/diagnostics/console-<time>.log. When the phone stops
answering, it says so with the time and the last line received (including a half-written last line), then keeps
waiting for SSH to come back (for example a reboot into another ramdisk), until stopped.

Read-only on the phone except a RAM tmpfs on /mnt9 for the helper (gone at reboot). Limit: anything printed after
USB dies (a panic message, for example) never reaches the Mac; that needs a panic-reboot boot or a serial cable.

`--format app` prints one record per line for the Mac app: `K<TAB>text` for a console line, `P<TAB>text` for a
half-written last line, `S<TAB>state<TAB>text` for status (state: file, waiting, connected, gap, lost, stopped).
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from datetime import datetime
from pathlib import Path

from .console import say
from .core import Project, require

MARK = '@@PLUSRA1N-CONSOLE@@'
# The console's own copy has its own name: research scripts copy /mnt9/plusra1n-dmesg, and overwriting a binary
# while the console loop runs it made the console go silent (2026-11-30).
OWN_COPY = '/mnt9/plusra1n-console-dmesg'
# iOS 17 storage boot: the system volume is read-only and has no /mnt9 to mount over, but /private/var is a RAM tmpfs
# (plusra1n-earlyboot), so the helper goes there. Only on iOS 17 (Darwin 23), which in this project never mounts a Data
# volume.
RAM_VAR_COPY = '/private/var/plusra1n-console-dmesg'
HELPER_PATHS = ('/usr/local/bin/plusra1n-dmesg', OWN_COPY, RAM_VAR_COPY)
SNAPSHOT_LINES = 300
ANSI = re.compile(r'\x1b\[[0-9;]*m')


def push_script() -> str:
    """Copy the helper (stdin) onto the phone; prints `PUSHED <path>`. iOS 17 (Darwin 23, storage read-only, /private/var
    in RAM): straight into /private/var with cat + chmod only, because that system has no mkdir, mv or rm. Ramdisks:
    /mnt9 (a tmpfs) with the copy-then-rename that keeps a running copy intact. Writes nothing anywhere else."""
    return ('if [ "$(uname -r | sed -e "s/[.].*//")" = 23 ]; then '
            'cat > ' + RAM_VAR_COPY + ' && chmod 755 ' + RAM_VAR_COPY + ' && echo "PUSHED ' + RAM_VAR_COPY + '"; '
            'elif mount | grep -q " /mnt9 " || mount_tmpfs /mnt9 2>/dev/null; then '
            'cat > ' + OWN_COPY + '.tmp && chmod 755 ' + OWN_COPY + '.tmp && mv ' + OWN_COPY + '.tmp ' + OWN_COPY
            + ' && echo "PUSHED ' + OWN_COPY + '"; '
            'else echo NOWHERE; fi')


class ConsoleDiff:
    """Turns repeated snapshots of the kernel ring buffer into the stream of new lines.

    Each snapshot is the tail of the buffer. The newest lines already emitted are located in the new snapshot (as a
    run of up to `anchor` consecutive lines, timestamps included, so repeated messages don't confuse it) and only
    what follows is new. If they can't be found (the ring moved on faster than we polled), the whole snapshot is
    new and a gap is reported. A last line without its newline is held back until it is complete.
    """

    def __init__(self, anchor=3):
        self.anchor = anchor
        self.emitted: list[str] = []
        self.partial = ''

    def feed(self, snapshot: list[str], complete: bool) -> tuple[list[str], bool]:
        """Returns (new complete lines, gap). `complete` is False when the last line had no newline yet."""
        lines = [ANSI.sub('', l).rstrip('\r') for l in snapshot]
        self.partial = '' if complete or not lines else lines.pop()
        if not self.emitted:
            new, gap = lines, False
        else:
            start = self._resume_at(lines)
            new, gap = (lines, True) if start is None else (lines[start:], False)
        self.emitted = (self.emitted + new)[-max(self.anchor, 50):]
        return new, gap

    def _resume_at(self, lines: list[str]):
        for size in range(min(self.anchor, len(self.emitted)), 0, -1):
            tail = self.emitted[-size:]
            for i in range(len(lines) - size, -1, -1):
                if lines[i:i + size] == tail:
                    return i + size
        return None


def split_snapshot(block: list[str]) -> tuple[list[str], bool]:
    """The remote loop prints the tail, then '\\n' + MARK. An empty last line before the mark means the buffer ended
    with a newline (complete); otherwise the last line is still being written."""
    if block and block[-1] == '':
        return block[:-1], True
    return block, False


def helper_binary(project: Project) -> Path:
    """plusra1n-dmesg for arm64 iOS: an already built copy, else built from tools/statfs (xcrun + ldid)."""
    cached = project.work / 'tools' / 'plusra1n-dmesg'
    if cached.is_file():
        return cached
    built = sorted((project.work / 'build').glob('*/plusra1n-dmesg'))
    cached.parent.mkdir(parents=True, exist_ok=True)
    if built:
        shutil.copy2(built[-1], cached)
        return cached
    from .sshrd import install_statfs_helper
    with tempfile.TemporaryDirectory(dir=project.work) as work:
        install_statfs_helper(project, Path(work), cached, name='plusra1n-dmesg')
    return cached


# Phone SSH ports the console tries in turn when none is given: 2223 first (the iOS 17 storage boot's launchd SSH; its
# port 22 is earlyboot's SSH, whose sessions drop at once), then 22 (the ramdisks and iOS 16; 2223 is closed there, so
# that try fails fast). 2026-12-12: the app's console never showed iOS 17 kernel lines before this.
AUTO_REMOTE_PORTS = (2223, 22)


class Console:
    def __init__(self, project: Project, port: int, fmt: str, interval: float, remote_port=None):
        require(remote_port is None or 1 <= remote_port <= 65535, 'Invalid phone SSH port.')
        self.remote_port = remote_port
        require(fmt in ('text', 'app'), 'Unknown console format.')
        require(0.1 <= interval <= 5, 'The poll interval must be between 0.1 and 5 seconds.')
        self.project, self.port, self.fmt, self.interval = project, port, fmt, interval
        folder = project.work / 'diagnostics'
        folder.mkdir(parents=True, exist_ok=True)
        self.path = folder / f'console-{datetime.now():%Y%m%d-%H%M%S}.log'
        self.file = self.path.open('a', encoding='utf-8')
        self.last_line = ''
        self.last_data = None
        self.parent = os.getppid()

    def orphaned(self) -> bool:
        """True once whoever started the console (the Mac app or a terminal) has gone away."""
        return os.getppid() != self.parent

    # output -------------------------------------------------------------------------------------------------
    def line(self, text: str, partial=False):
        self.last_data = time.time()
        if text.strip():
            self.last_line = text
        self.file.write(('[partial] ' if partial else '') + text + '\n'); self.file.flush()
        print(f'{"P" if partial else "K"}\t{text}' if self.fmt == 'app' else text, flush=True)

    def status(self, state: str, text: str):
        stamp = datetime.now().strftime('%H:%M:%S')
        self.file.write(f'### {stamp} {state}: {text}\n'); self.file.flush()
        if self.fmt == 'app':
            print(f'S\t{state}\t{text}', flush=True)
        else:
            say(f'[{stamp}] {text}', {'connected': 'success', 'lost': 'error', 'waiting': 'info'}.get(state, 'info'))

    # phone --------------------------------------------------------------------------------------------------
    def ssh(self, command: str, *, stdin=None, timeout=15, stream=False):
        arguments = [self.project.tool('sshpass'), '-e', 'ssh', '-F', '/dev/null', '-o', 'StrictHostKeyChecking=no',
                     '-o', 'UserKnownHostsFile=/dev/null', '-o', 'LogLevel=ERROR', '-o', 'ConnectTimeout=5',
                     '-o', 'ServerAliveInterval=1', '-o', 'ServerAliveCountMax=3', '-p', str(self.port),
                     'root@127.0.0.1', 'export PATH=/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin; ' + command]
        env = {**os.environ, 'SSHPASS': getattr(self.project, '_ssh_password', 'alpine')}
        if stream:
            return subprocess.Popen(arguments, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, text=True, errors='replace', bufsize=1)
        return subprocess.run(arguments, env=env, input=stdin, capture_output=True, timeout=timeout)

    def helper(self) -> str | None:
        """Path of a working plusra1n-dmesg on the phone, copying it into a RAM tmpfs if the ramdisk lacks it."""
        probe = self.ssh('for p in ' + ' '.join(HELPER_PATHS) + '; do [ -x $p ] && { echo $p; exit 0; }; done; echo NONE')
        found = probe.stdout.decode(errors='replace').strip().splitlines()
        if probe.returncode != 0 or not found:
            return None
        if found[-1] != 'NONE':
            return found[-1]
        binary = helper_binary(self.project).read_bytes()
        push = self.ssh(push_script(), stdin=binary, timeout=30)
        found = re.search(rb'PUSHED (\S+)', push.stdout)
        return found.group(1).decode() if found else None

    def session(self) -> bool:
        """One connected stretch. Returns False if SSH never came up."""
        try:
            path = self.helper()
        except (subprocess.TimeoutExpired, OSError):
            path = None
        if not path:
            return False
        self.status('connected', f'Connected; reading the kernel log with {path}')
        loop = (f'while true; do {path} 2>/dev/null | tail -n {SNAPSHOT_LINES}; printf "\\n{MARK}\\n"; '
                f'sleep {self.interval}; done')
        process = self.ssh(loop, stream=True)
        diff, block = ConsoleDiff(), []
        try:
            for raw in process.stdout:
                if self.orphaned():
                    raise KeyboardInterrupt
                text = raw.rstrip('\n')
                if text != MARK:
                    block.append(text); continue
                lines, complete = split_snapshot(block); block = []
                new, gap = diff.feed(lines, complete)
                if gap:
                    self.status('gap', 'Some lines scrolled past between polls and are missing here.')
                for line in new:
                    self.line(line)
        finally:
            if process.poll() is None:
                process.terminate()
        if block:                 # the phone died mid-snapshot: what arrived is the newest data, last line maybe cut
            new, gap = diff.feed(block, False)
            if gap:
                self.status('gap', 'Some lines scrolled past between polls and are missing here.')
            for line in new:
                self.line(line)
        when = datetime.fromtimestamp(self.last_data).strftime('%H:%M:%S') if self.last_data else 'unknown'
        if diff.partial:
            self.line(diff.partial, partial=True)
        self.status('lost', f'The phone stopped answering (last data {when}). Last line: {diff.partial or self.last_line}')
        return True

    def run(self):
        from .sshrd import forward
        if self.fmt == 'text':
            say(f'Console saved to {self.path}', 'info')
        else:
            print(f'S\tfile\t{self.path}', flush=True)
        stop = {'now': False}

        def handler(*_):
            stop['now'] = True
            raise KeyboardInterrupt
        signal.signal(signal.SIGTERM, handler)
        remotes = (self.remote_port,) if self.remote_port else AUTO_REMOTE_PORTS
        tries = 10 ** 9 if len(remotes) == 1 else 3     # alternate between the ports when none was given
        try:
            waiting_said = False
            turn = 0
            while not stop['now'] and not self.orphaned():
                remote = remotes[turn % len(remotes)]
                turn += 1
                with forward(self.project, self.port, use_existing=True, remote_port=remote):
                    for _ in range(tries):
                        if stop['now'] or self.orphaned():
                            break
                        if not waiting_said:
                            self.status('waiting', 'Waiting for the phone to answer over USB SSH…')
                            waiting_said = True
                        if self.session():
                            waiting_said = False
                        time.sleep(2)
        except KeyboardInterrupt:
            pass
        finally:
            self.status('stopped', f'Console stopped. Saved to {self.path}')
            self.file.close()


def console(project: Project, *, port=2222, fmt='text', interval=0.25, remote_port=None):
    Console(project, port, fmt, interval, remote_port=remote_port).run()
