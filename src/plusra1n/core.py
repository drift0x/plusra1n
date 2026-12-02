"""Private state, checked subprocesses, and immutable artifact publication."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import subprocess
import tempfile
import shlex
from datetime import datetime, timezone
from pathlib import Path
from .console import paint
from .process import live_run


class PortError(Exception):
    """An actionable failure that must stop the current stage."""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise PortError(message)


ROSETTA_REQUIRED = 'ROSETTA_REQUIRED: Plusra1n needs Rosetta for some of its tools. Install it from the app (one click).'
_CPU = {0x01000007: 'x86_64', 0x0100000C: 'arm64'}


def macho_archs(path) -> set:
    """Architectures in a Mach-O (thin or fat) file, read from its header (no lipo/Xcode needed)."""
    import struct
    with open(path, 'rb') as handle:
        head = handle.read(8)
        if len(head) < 8:
            return set()
        magic = struct.unpack('>I', head[:4])[0]
        if magic in (0xCAFEBABE, 0xCAFEBABF):                      # fat, big-endian
            count = struct.unpack('>I', head[4:8])[0]
            size = 20 if magic == 0xCAFEBABE else 32
            table = handle.read(count * size)
            return {_CPU.get(struct.unpack_from('>I', table, i * size)[0], 'other') for i in range(count)}
        if struct.unpack('<I', head[:4])[0] in (0xFEEDFACF, 0xFEEDFACE):  # thin, little-endian
            return {_CPU.get(struct.unpack('<I', head[4:8])[0], 'other')}
    return set()


def rosetta_installed() -> bool:
    return Path('/Library/Apple/usr/share/rosetta/rosetta').exists()



def host_arch() -> str:
    return platform.machine()


def command_display(command, private):
    name = Path(command[0]).name
    if not private:
        return shlex.join(command)
    if name == 'sshpass' and '-e' in command:
        if 'scp' in command:
            return f'scp {command[-2]} -> {command[-1]}'
        if 'ssh' in command and 'root@127.0.0.1' in command:
            index = command.index('root@127.0.0.1')
            return 'ssh: ' + ' '.join(command[index + 1:])
    if name == 'scp':
        return f'scp {command[-2]} -> {command[-1]}'
    if name == 'irecovery':
        args = list(command[1:])
        if '-i' in args and args.index('-i') + 1 < len(args):
            args[args.index('-i') + 1] = '<device>'
        return shlex.join([name, *args])
    if name == 'gaster':
        return shlex.join([name, *command[1:2]])
    return name


def digest_file(path: Path, algorithms=("md5", "sha1", "sha256")) -> dict:
    hashes = {name: hashlib.new(name) for name in algorithms}
    with path.open("rb") as stream:
        while chunk := stream.read(8 * 1024 * 1024):
            for hasher in hashes.values():
                hasher.update(chunk)
    return {name: hasher.hexdigest() for name, hasher in hashes.items()}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def save_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(prefix=".state-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(value, stream, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        path.chmod(0o600)
    finally:
        Path(temporary).unlink(missing_ok=True)


def load_json(path: Path, default=None):
    if not path.exists() and default is not None:
        return default
    return json.loads(path.read_text())


DEFAULT_TARGET = "20B82"

# Host tooling profiles are valid for every target. Everything else is
# device- or build-specific: a non-default target must ship its own copy, or
# list a default profile in target.json "shared_profiles" (for example an
# iPhone 7 target reusing the iPhone 7 stock-resources list). 16.1 hashes,
# addresses and D10 hardware files are never silently applied elsewhere.
SHARED_PROFILES = {"dependencies.lock.json", "toolchain-reference.json"}


def selected_target(explicit=None) -> str:
    target = explicit or os.environ.get("PLUSRA1N_TARGET") or DEFAULT_TARGET
    require(target.replace("-", "").replace("_", "").isalnum(), f"Invalid target name: {target!r}")
    return target


class Project:
    def __init__(self, root: Path, target: str | None = None):
        self.root = root.resolve()
        self.target = selected_target(target)
        self.default_target = self.target == DEFAULT_TARGET
        if self.default_target:
            self.target_dir = self.root / "profiles"
            self.work = self.root / "work"
            self.output = self.root / "output"
        else:
            self.target_dir = self.root / "profiles/targets" / self.target
            require(self.target_dir.is_dir(), f"Unknown target {self.target}: {self.target_dir} does not exist.")
            # Separate state so 16.1 caches, receipts and boot bundles are never mixed with research builds.
            self.work = self.root / "work/targets" / self.target
            self.output = self.root / "output/targets" / self.target
        self.host_arch = host_arch()
        self.shared_profiles = set(SHARED_PROFILES)
        self.profile = load_json(self.profile_path("target.json" if not self.default_target else "d10-20b82.json"))
        # A research target has unverified checkpoints that are recorded instead of enforced.
        self.research = bool(self.profile.get("research", False))
        self.shared_profiles |= set(self.profile.get("shared_profiles", []))
        self.sources = load_json(self.profile_path("sources.lock.json"))["sources"]
        # Configuration is fixed by the bundled profiles. Legacy local.json
        # files are deliberately not read.

    def profile_path(self, name: str) -> Path:
        """Resolve a profile for the selected target without cross-target fallback."""
        require(Path(name).name == name, f"Unexpected profile name: {name}")
        if self.default_target or name in self.shared_profiles:
            return self.root / "profiles" / name
        path = self.target_dir / name
        require(path.is_file(), f"Target {self.target} has no {name} yet. This stage has not been ported to "
                                f"{self.target}; see PORTING_NOTES.md.")
        return path

    @property
    def device_label(self) -> str:
        d = self.profile["device"]
        name = d.get('name') or ('iPhone 7 Global' if d['product'] == 'iPhone9,1' else d['product'])
        return f"{name} ({d['product']} / {d['model'].upper()})"

    def research_record(self, key: str, value) -> None:
        """Remember a hash observed in research mode so it can be reviewed and pinned later."""
        require(self.research, "Research records are only written for research targets.")
        path = self.work / "research-observed.json"
        data = load_json(path, {"schema": 1, "target": self.target, "observed": {}})
        data["observed"][key] = {"at": utc_now(), "value": value}
        save_json(path, data)

    def initialize(self):
        for path in [self.work, self.output, self.root / "logs"]:
            path.mkdir(parents=True, exist_ok=True, mode=0o700)
            path.chmod(0o700)

    def read_state(self) -> dict:
        return load_json(self.work / "state.json", {"schema": 1, "stages": {}})

    def record(self, stage: str, result: dict):
        state = self.read_state()
        state["stages"][stage] = {"at": utc_now(), **result}
        save_json(self.work / "state.json", state)

    def stage(self, name: str) -> dict:
        state = self.read_state()["stages"]
        require(name in state, f"Stage '{name}' has not completed.")
        return state[name]

    def tool(self, name: str) -> str:
        from .dependencies import dependency

        # Use the project-bundled (or pinned, auto-downloaded) Darwin/ tools on both Apple Silicon and Intel
        # whenever they contain a slice this Mac can run. Many are Intel or universal builds: on Apple Silicon those
        # run through Rosetta. PATH (e.g. Homebrew) is only a fallback for a tool that isn't bundled.
        if platform.system() == "Darwin":
            for candidate in (dependency(self, 'Darwin/' + name), self.root / 'Darwin' / name):
                if candidate is None or not Path(candidate).exists():
                    continue
                candidate = Path(candidate)
                require(candidate.is_file() and os.access(candidate, os.X_OK), f"Tool is not executable: {candidate}")
                archs = macho_archs(candidate)
                if not archs or self.host_arch in archs:       # scripts (no Mach-O header) run anywhere
                    # Preserve the executable name: ld64.lld selects its mode from argv[0].
                    return str(candidate.absolute())
                if self.host_arch == 'arm64' and 'x86_64' in archs:
                    require(rosetta_installed(), ROSETTA_REQUIRED + f' ({name} is an Intel build.)')
                    return str(candidate.absolute())
                break
        found = shutil.which(name)
        require(bool(found),
                f"Missing tool '{name}'. Download and reinstall Plusra1n (its bundled tools are missing).")
        return found

    def linker(self) -> str:
        if platform.system() == "Darwin" and self.host_arch == "arm64":
            # Apple Silicon: use the bundled ld64.lld Mach-O (tested).
            bundled = self.root / 'Darwin/ld64.lld'
            if bundled.exists():
                require(bundled.is_file() and os.access(bundled, os.X_OK),
                        f'Linker is not executable: {bundled}')
                from .host_runtime import prepare_linker
                prepare_linker(self)
                return str(bundled.absolute())
            found = shutil.which('ld64.lld')
            require(bool(found), 'Missing ld64.lld. Restore the bundled Darwin/ directory or install it in PATH.')
            return found
        # Intel macOS: LLD ships as ld.lld / ld64.lld on PATH (brew install llvm).
        found = shutil.which('ld.lld') or shutil.which('ld64.lld')
        require(bool(found),
                'Missing host linker (ld.lld / ld64.lld). On Intel macOS install '
                'llvm via Homebrew (brew install llvm).')
        return found

    def run(self, arguments, *, timeout=180, private=False, env=None, cwd=None, input=None, label=None, live=False) -> subprocess.CompletedProcess:
        self.initialize()
        # Device identities, passwords, nonces, and raw command output stay local.
        command = [str(item) for item in arguments]
        display = label or command_display(command, private)
        print(f"{paint('Running:')} {display}", flush=True)
        try:
            if live:
                result = live_run(command, timeout=timeout, env=env, cwd=cwd, input=input)
            else:
                result = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=timeout, env=env, cwd=cwd, input=input)
        except (OSError, subprocess.SubprocessError) as exc:
            save_json(self.root / "logs/last-command.json", {
                "at": utc_now(), "command": [Path(command[0]).name] if private else command,
                "error": type(exc).__name__, "timeout": timeout, "action": display,
            })
            raise PortError(f"Command failed or timed out: {display}. {type(exc).__name__}") from exc
        report = {"at": utc_now(), "command": [Path(command[0]).name] if private else command, "action": display,
                  "returncode": result.returncode, "stdout": result.stdout, "stderr": result.stderr}
        if input is not None:
            report['script'] = input
        log_fd, log_name = tempfile.mkstemp(prefix="command-", suffix=".json", dir=self.root / "logs")
        os.close(log_fd)
        save_json(Path(log_name), report)
        save_json(self.root / "logs/last-command.json", report)
        if result.returncode:
            suffix = ' See logs/last-command.json (private).'
            if not live:
                suffix += '\n' + (result.stderr or result.stdout)[-2000:]
            raise PortError(f"Command returned {result.returncode}: {display}.{suffix}")
        return result


def aside_name(destination: Path) -> Path:
    """Where publish_replacing() will keep an existing folder: the first free <name>.prev-N."""
    number = 1
    while destination.with_name(f'{destination.name}.prev-{number}').exists():
        number += 1
    return destination.with_name(f'{destination.name}.prev-{number}')


def publish_replacing(staging: Path, destination: Path) -> Path | None:
    """Publish a finished build over an existing one. The old folder is moved aside (.prev-N, never deleted) only now,
    after the new build succeeded, so a failed or cancelled rebuild leaves the working bundle where it was."""
    previous = None
    if destination.exists():
        previous = aside_name(destination)
        destination.rename(previous)
    try:
        publish_directory(staging, destination)
    except BaseException:
        if previous is not None and not destination.exists():
            previous.rename(destination)
        raise
    return previous


def publish_directory(staging: Path, destination: Path):
    require(not destination.exists(), f"Output already exists: {destination}. Keep it or explicitly move it aside.")
    os.replace(staging, destination)
