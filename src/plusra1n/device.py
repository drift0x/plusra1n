"""Live identity checks and explicit SSHRD collection; no global fake device."""

from __future__ import annotations

import os
import getpass
import plistlib
import re
import shlex
import subprocess
import tempfile
import time
import sys
from pathlib import Path
from xml.parsers.expat import ExpatError

from .confirm import confirm_action, require_confirmed
from .core import PortError, Project, digest_file, load_json, require, save_json
from .console import paint, say
from .img4 import PREBOOT_HASH_RE, im4p_type, split_image, ticket_hash

STOCK_VERSION_PATH = "/mnt1/System/Library/CoreServices/SystemVersion.plist"
SEP_PATH_PATTERN = r"/mnt6/(" + PREBOOT_HASH_RE + r")/usr/standalone/firmware/sep-firmware\.img4"
# A9 only: Preboot's ApTicket, whose SHA-1 names the 40-hex boot directory (session 4).
APTICKET_PATH_PATTERN = r"/mnt6/([0-9A-Fa-f]{40})/System/Library/Caches/apticket\.der"


def parse_query(text: str) -> dict:
    result = {}
    for line in text.splitlines():
        key, separator, value = line.partition(":")
        if separator and re.fullmatch(r"[A-Z][A-Z0-9_]*", key.strip()):
            result[key.strip()] = value.strip()
    for key in ["CPID", "ECID", "MODEL", "PRODUCT", "MODE"]:
        require(key in result, f"Live irecovery query is missing {key}.")
    for key in ["CPID", "ECID"]:
        require(bool(re.fullmatch(r"(?:0[xX])?[0-9a-fA-F]+", result[key])), f"Invalid device {key}.")
        result[key] = hex(int(result[key], 16))
    require(int(result["ECID"], 16) > 0, "A real nonzero ECID is required.")
    return result


def validate_device(project: Project, identity: dict, *, require_dfu=False):
    expected = project.profile["device"]
    require(identity["PRODUCT"] == expected["product"] and identity["MODEL"].lower() == expected["model"],
            f"Only a real {project.device_label} is accepted for this target. Build-time iPad overrides cannot be used for device queries.")
    require(identity["CPID"] == expected["cpid"], "Unexpected device CPID.")
    if require_dfu:
        require(identity["MODE"].upper() == "DFU", "Put the same phone in DFU mode, then rerun this command.")


def query_device(project: Project, *, require_dfu=False) -> dict:
    result = project.run([project.tool("irecovery"), "-q"], private=True, timeout=15)
    identity = parse_query(result.stdout)
    validate_device(project, identity, require_dfu=require_dfu)
    previous = project.read_state()["stages"].get("device")
    require(not previous or previous["identity"]["ECID"] == identity["ECID"],
            "A different ECID is connected. Use a separate project state for another phone.")
    project.record("device", {"identity": identity})
    say(f"Live device verified: {identity['PRODUCT']} / {identity['MODEL']} / {identity['MODE']}", 'success')
    return identity



def ssh_options():
    """OpenSSH options for every phone connection (ramdisk and installed system)."""
    return ["-F", "/dev/null", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "GlobalKnownHostsFile=/dev/null", "-o", "CheckHostIP=no", "-o", "UpdateHostKeys=no",
            "-o", "LogLevel=ERROR",
            # Password-only: skip agent/keys (SSHRD and the installed system use different host keys)
            # and fail a dead login after one prompt so quiet retries can open a fresh connection.
            "-o", "PubkeyAuthentication=no", "-o", "PreferredAuthentications=password",
            "-o", "NumberOfPasswordPrompts=1",
            "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=2"]


class SSH:
    def __init__(self, project: Project, port: int, *, system=False, require_device=True):
        require(1 <= port <= 65535, "Invalid local SSH port.")
        self.project, self.port = project, port
        # The device stage records the real phone's identity (ECID/model) and gates every write/boot path.
        # A read-only diagnostic over an already-open USB forward never writes and never needs that gate, so it may
        # pass require_device=False to talk to whatever phone is answering on the port (worst case: it reads the
        # wrong phone's logs — never touches storage). Everything else keeps the strict identity check.
        if require_device:
            project.stage("device")
        # All callers address only root@127.0.0.1 through USB forwarding.
        # SSHRD and installed iOS intentionally have different/rebuilt keys.
        # The system argument remains accepted for existing command lines.

    def options(self):
        return ssh_options()

    def environment(self, extra=None):
        env = os.environ.copy()
        env['SSHPASS'] = getattr(self.project, '_ssh_password', 'alpine')
        env.update(extra or {})
        return env

    def execute(self, arguments, *, env_extra=None, **kwargs):
        """Retry rejected authentication, never ordinary remote/file errors."""
        quiet_retries = 3     # the ramdisk's SSH server sometimes refuses one login right after heavy work (seen after
        while True:           # apfs_invert): retry with the same password before asking (the app can't answer a prompt)
            try:
                return self.project.run(arguments, env=self.environment(env_extra), private=True, **kwargs)
            except PortError:
                report = load_json(self.project.root / 'logs/last-command.json', {})
                # PTY-backed scp (live_run) turns \n into \r\n, so normalize CRs before matching.
                output = (report.get('stderr', '') + '\n' + report.get('stdout', '')).replace('\r', '')
                # sshpass -e ssh returns 5 on auth failure; plain ssh returns 255; scp -S ssh-transport.sh
                # returns 1 when the transport's ssh/sshpass login is rejected. Match on the auth text so
                # scp's exit 1 still quiet-retries (filesystem "scp: path: Permission denied" does not match).
                rejected = report.get('returncode') in (1, 5, 255) and re.search(
                    r'permission denied, please try again|permission denied \([^\n]*(?:password|publickey)|authentication failed',
                    output, re.IGNORECASE)
                if not rejected:
                    raise
                if quiet_retries > 0:
                    quiet_retries -= 1
                    say('The phone refused an SSH login; trying again.', 'warning')
                    time.sleep(3)
                    continue
                # Plusra1n.app runs the engine in a terminal it can't type a password into: stop with a message.
                require(sys.stdin.isatty() and not os.environ.get('PLUSRA1N_APP'),
                        'The phone keeps refusing the SSH login. Reboot the ramdisk (DFU, then run the step again); '
                        'if it persists, the phone may have a changed root password.')
                say('SSH authentication failed. Enter the current root password to retry.', 'warning')
                password = getpass.getpass('Root SSH password (hidden; Ctrl-C cancels): ')
                require(bool(password), 'Password entry cancelled; no retry was started.')
                # Keep credentials in memory for this invocation only. Never
                # write configuration or place the password in argv/log files.
                self.project._ssh_password = password

    def run(self, command: str, timeout=60):
        return self.execute([self.project.tool("sshpass"), "-e", "ssh", *self.options(), "-p", str(self.port),
                                 "root@127.0.0.1", command], timeout=timeout,
                                live=command.startswith(('/sbin/newfs_apfs ', '/sbin/apfs_deletefs ', '/sbin/apfs_delfs ',
                                                         '/System/Library/Filesystems/apfs.fs/apfs_invert '))).stdout

    def transfer(self, source, destination, timeout=3600, *, recursive=False):
        transport = self.project.root / 'resources/ssh-transport.sh'
        require(transport.is_file() and os.access(transport, os.X_OK), 'Missing executable resources/ssh-transport.sh.')
        return self.execute(['scp', *(['-r'] if recursive else []), '-S', transport, '-O', *self.options(), '-P', str(self.port),
                                 str(source), str(destination)], timeout=timeout,
                            env_extra={'PLUSRA1N_SSHPASS': self.project.tool('sshpass')}, live=True)

    def interactive(self):
        """Attach SSH directly to the user's terminal without capturing commands."""
        # Authenticate separately so exiting a successful shell with code 5 or
        # 255 is not mistaken for a password rejection and replayed.
        self.run(':', timeout=30)
        env = self.environment()
        say(f'Opening interactive SSH: root@127.0.0.1:{self.port}')
        say("Type 'exit' or press Ctrl-D to disconnect.")
        result = subprocess.run([self.project.tool('sshpass'), '-e', 'ssh',
                                 *self.options(), '-t', '-p', str(self.port),
                                 'root@127.0.0.1'], env=env)
        # Inherit stdin/stdout/stderr and impose no session timeout. Interactive
        # commands and their output must never go through Project.run/logging.
        if result.returncode:
            say(f'SSH session ended with exit code {result.returncode}.', 'error')
        else:
            say('SSH session closed.', 'success')
        return result.returncode if result.returncode >= 0 else 128 - result.returncode

    def download(self, source: str, destination: Path):
        require(source == STOCK_VERSION_PATH or re.fullmatch(SEP_PATH_PATTERN, source) is not None
                or re.fullmatch(APTICKET_PATH_PATTERN, source) is not None,
                "Unexpected SSHRD collection source path.")
        require(not destination.exists(), f"Refusing to overwrite collected file: {destination}")
        self.transfer('root@127.0.0.1:' + shlex.quote(source), destination)


def read_stock_version(project: Project, ssh: SSH) -> dict:
    """Read XML or binary plist bytes without assuming plutil exists in SSHRD."""
    with tempfile.TemporaryDirectory(prefix=".stock-version-", dir=project.work) as temporary:
        local = Path(temporary) / "SystemVersion.plist"
        ssh.download(STOCK_VERSION_PATH, local)
        require(local.is_file() and 0 < local.stat().st_size <= 1024 * 1024, "Invalid mounted stock SystemVersion.plist size.")
        try:
            version = plistlib.loads(local.read_bytes())
        except (plistlib.InvalidFileException, ValueError, TypeError, OverflowError, ExpatError) as exc:
            raise PortError("Cannot parse the mounted stock SystemVersion.plist on the Mac.") from exc
        require(isinstance(version, dict) and isinstance(version.get("ProductBuildVersion"), str)
                and isinstance(version.get("ProductVersion"), str), "Mounted stock version plist is missing its version/build fields.")
        return version


def ticket_personalization(img4tool_text: str) -> list[tuple[str, str]]:
    """Signed manifest fields from 'img4tool -a', minus the per-response TSS server nonce (srvn)."""
    rows = re.findall(r"^\s*([A-Za-z0-9]{4}):\s+\1:\s+(\S+)\s*$", img4tool_text, re.M)
    return sorted((key, value) for key, value in rows if key != "srvn")


def select_sep(candidates: list[str], active: str, requested: str | None) -> str:
    valid = []
    for path in candidates:
        match = re.fullmatch(SEP_PATH_PATTERN, path)
        if match:
            valid.append((match[1].upper(), path))
    if requested:
        require(bool(re.fullmatch(PREBOOT_HASH_RE, requested)), "Preboot hash must contain exactly 40 or 96 hexadecimal characters.")
        valid = [row for row in valid if row[0] == requested.upper()]
    elif re.fullmatch(PREBOOT_HASH_RE, active):
        valid = [row for row in valid if row[0] == active.upper()]
    require(len(valid) == 1, "Cannot uniquely identify the active SEP image. Inspect Preboot, then use --preboot-hash explicitly.")
    return valid[0][1]


def apfs_volume_name(ssh: SSH, device: str) -> str:
    """Best-effort APFS volume name. apfs.util -p often exits 255; stdout still carries the name.

    Missing devices (e.g. disk0s1s8 on fresh stock 15.8.8) yield empty string rather than error text.
    """
    require(re.fullmatch(r'/dev/disk[0-9]+s[0-9]+(?:s[0-9]+)?', device) is not None, f'Unexpected APFS device: {device}')
    name = ssh.run('/System/Library/Filesystems/apfs.fs/apfs.util -p ' + device + ' || true').strip()
    # Success is a single volume-name token; ignore multi-word diagnostics and paths.
    if not name or any(ch.isspace() for ch in name) or '/' in name or len(name) > 64:
        return ''
    return name


def detect_existing_plusra1n(ssh: SSH, mount_text: str) -> dict:
    """Recognize a phone that already has Plusra1nSystem (+ optional Xystem) instead of stock System.

    Stock 15.8.8 SSHRD names volumes disk0s1sN. An earlier Plusra1n install leaves:
      disk0s1s1 = Plusra1nSystem (empty role-1 placeholder)
      disk0s1s8 = Xystem (previous ported system), when present
    /mnt1 may be the empty placeholder (mount_filesystems) or, after a manual remount, Xystem.
    """
    s1 = apfs_volume_name(ssh, '/dev/disk0s1s1')
    s8 = apfs_volume_name(ssh, '/dev/disk0s1s8')
    mnt1 = None
    for line in mount_text.splitlines():
        match = re.fullmatch(r'(\S+) on (.+?) \([^\n]*\)', line.strip())
        if match and match[2] == '/mnt1':
            mnt1 = match[1]
            break
    return {
        'existing_plusra1n': s1 == 'Plusra1nSystem',
        'system_volume': s1,
        'xystem_volume': s8,
        'mnt1_device': mnt1,
    }


def collect(project: Project, port=2222, preboot_hash=None, already_mounted=False):
    # The n66 research targets capture from the stock-15.8.8 SSHRD (boot-stock-sshrd); the iPhone 7
    # path captures from the 15.6 bootstrap SSHRD (boot-bootstrap). Pick by what was actually booted.
    stages = project.read_state().get("stages", {})
    stock_sshrd = "boot-stock-sshrd" in stages and "boot-bootstrap" not in stages
    if stock_sshrd:
        bootstrap_stage = "boot-stock-sshrd"
        # One typed token covers the whole RAM-only capture, including the mount. Nothing is written
        # to the phone's storage. This mirrors boot-stock-sshrd rather than the 24 h install attestation.
        confirm_action("Collect the stock SEP image and device IM4M from the booted 15.8.8 SSHRD. This "
                       "mounts stock volumes to read SEP and writes nothing to the phone's storage.", "CAPTURE STOCK SEP")
    else:
        bootstrap_stage = "boot-bootstrap"
        require_confirmed(project)
    project.stage(bootstrap_stage)
    ssh = SSH(project, port)
    try:
        version = ssh.run("/usr/bin/sw_vers -productVersion").strip()
    except PortError as error:
        raise PortError('The phone is not answering on the stock ramdisk (it was restarted, or is in DFU). Run '
                        '"Boot stock ramdisk" first, then capture again. Nothing was changed.') from error
    if stock_sshrd:
        # The exact restore-ramdisk sw_vers string is not pinned for n66; the authoritative guarantee
        # that we are on the right stock system is the mounted /mnt6 build check below. Here we only
        # refuse to collect from full iOS (the port target version, e.g. 16.1).
        require(version != project.profile["target"]["version"],
                f"sw_vers reports {version!r}, the full-iOS target version. Collect from the stock SSHRD, not full iOS.")
    else:
        require(version == "15.6", f"Expected the 15.6 bootstrap SSHRD, received {version!r}. Do not collect from full iOS.")
    if not already_mounted and re.search(r" on /mnt6(?: |\()", ssh.run("/sbin/mount")):
        # A previous (interrupted) capture in this same ramdisk session already ran mount_filesystems; running it
        # again fails with "Resource busy" (exit 75). Reuse the existing mounts.
        say('Stock volumes are already mounted from an earlier attempt in this session; reusing them.')
        already_mounted = True
    if not already_mounted:
        if not stock_sshrd:
            confirm_action("Run SSHRD /usr/bin/mount_filesystems. This mounts stock volumes and may initialize SEP/xART state.", "MOUNT FILESYSTEMS")
        ssh.run("/usr/bin/mount_filesystems", timeout=240)
    mount = ssh.run("/sbin/mount")
    require(bool(re.search(r" on /mnt6(?: |\()", mount)), "Preboot is not mounted on /mnt6. Mount it manually and use --already-mounted.")
    layout = detect_existing_plusra1n(ssh, mount)
    extra = {}
    if layout["existing_plusra1n"]:
        # Stock System was already replaced by an earlier Plusra1n install. SEP/ticket still live in Preboot.
        build = project.profile["stock"]["build"]
        say(f"Existing Plusra1n layout on the phone "
            f"(disk0s1s1={layout['system_volume']!r}"
            + (f", disk0s1s8={layout['xystem_volume']!r}" if layout["xystem_volume"] else "")
            + (f", /mnt1={layout['mnt1_device']}" if layout["mnt1_device"] else ", /mnt1 not mounted")
            + "). Stock SystemVersion.plist is not required; capturing SEP/ticket from Preboot.", "warning")
        extra = {"existing_plusra1n": True,
                 "system_volume": layout["system_volume"],
                 "xystem_volume": layout["xystem_volume"] or None,
                 "mnt1_device": layout["mnt1_device"],
                 "stock_version": project.profile["stock"]["version"]}
    else:
        system = read_stock_version(project, ssh)
        build = system["ProductBuildVersion"]
        require(build == project.profile["stock"]["build"] and system["ProductVersion"] == project.profile["stock"]["version"],
                "Mounted stock rootfs is not the required 15.8.8 / 19H422 installation.")
    active = ssh.run("if [ -f /mnt6/active ]; then /bin/cat /mnt6/active; fi").strip()
    candidates = ssh.run("/usr/bin/find /mnt6 -name sep-firmware.img4 -type f", timeout=90).splitlines()
    source = select_sep(candidates, active, preboot_hash)
    identity = project.stage("device")["identity"]
    folder = project.work / "devices" / identity["ECID"] / "stock"
    if folder.exists() and "capture" not in project.read_state().get("stages", {}):
        # Files from an earlier install of this phone (e.g. before a restore): its tickets are no longer valid.
        # Keep them, but out of the way, and capture fresh instead of refusing to overwrite.
        archived = folder.with_name("stock.previous-" + time.strftime("%Y%m%d-%H%M%S"))
        folder.rename(archived)
        say(f"Moved files from an earlier capture of this phone to {archived.name}; capturing fresh.", "warning")
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    sep = folder / "sep-firmware.img4"
    if not sep.exists():
        ssh.download(source, sep)
    else:
        say('Reusing the collected SEP image; checking its ticket against the live stock system.')
    require(0 < sep.stat().st_size < 16 * 1024 * 1024, "Unexpected SEP image size.")
    payload, ticket = split_image(sep.read_bytes())
    require(im4p_type(payload) in ("sepi", "rsep"), "The collected image is not a SEP firmware image.")
    ticket_file = folder / "device.im4m"
    ticket_file.write_bytes(ticket)
    ticket_file.chmod(0o600)
    sep.chmod(0o600)
    details = project.run([project.tool("img4tool"), "-a", ticket_file], private=True).stdout
    ecid = re.search(r"ECID:\s+ECID:\s+(\d+)", details)
    chip = re.search(r"CHIP:\s+CHIP:\s+(\d+)", details)
    require(ecid is not None and int(ecid[1]) == int(identity["ECID"], 16), "Collected ticket ECID does not match the live device.")
    require(chip is not None and int(chip[1]) == int(identity["CPID"], 16), "Collected ticket CPID does not match the live device.")
    directory_hash = source.split("/")[2].upper()
    if len(directory_hash) == 96:
        # iPhone 7 (A10): the Preboot directory is the SHA-384 of the very ticket embedded in the SEP image.
        hash_value = ticket_hash(ticket, 96)
        require(hash_value == directory_hash, "The SEP ticket hash does not match its Preboot directory; review before reusing it.")
    else:
        # A9 (N66AP, session 4): the directory is the SHA-1 of Preboot's apticket.der, and the SEP image embeds a
        # second TSS signature of the same personalization (only the server nonce 'srvn' differs). Verify the
        # directory against apticket.der and require both tickets to describe the same personalization.
        preboot_ticket = folder / "preboot-apticket.der"
        # Re-running a capture must refresh this file: download to a new name, then replace the old one.
        fresh = folder / "preboot-apticket.der.new"
        fresh.unlink(missing_ok=True)
        ssh.download("/mnt6/" + source.split("/")[2] + "/System/Library/Caches/apticket.der", fresh)
        fresh.chmod(0o600)
        fresh.replace(preboot_ticket)
        hash_value = ticket_hash(preboot_ticket.read_bytes(), len(directory_hash))
        require(hash_value == directory_hash, "Preboot apticket.der does not hash to its Preboot directory; review before reusing it.")
        other = project.run([project.tool("img4tool"), "-a", preboot_ticket], private=True).stdout
        require(ticket_personalization(details) == ticket_personalization(other) and ticket_personalization(details),
                "The SEP ticket and Preboot apticket.der differ beyond the server nonce; review before reusing them.")
        extra.update({"preboot_ticket": str(preboot_ticket), "preboot_ticket_sha256": digest_file(preboot_ticket, ("sha256",))["sha256"]})
    receipt = {"ecid": identity["ECID"], "source": source, "preboot_hash": hash_value, "sep": str(sep),
               "ticket": str(ticket_file), "ticket_sha256": digest_file(ticket_file, ("sha256",))["sha256"],
               "sep_hashes": digest_file(sep), "stock_build": build, **extra}
    from .stock_resources import capture_stock
    capture_stock(project, ssh, require_mnt1=not layout["existing_plusra1n"])
    save_json(folder / "receipt.json", receipt)
    project.record("capture", receipt)
    say("Collected the stock SEP image and matching device IM4M. Private artifacts remain under work/devices/.", 'success')
    return ssh


REBOOT_REQUEST = "/bin/sh -c '[ -x /sbin/reboot ] || exit 127; trap \"\" HUP; (/bin/sleep 2; /sbin/reboot) </dev/null >/dev/null 2>&1 & echo REBOOT_SCHEDULED'"


def offer_reboot(project: Project, ssh: SSH, ask=input, *, completed_stage='capture'):
    """Schedule reboot after SSH exits; never wait for the device to return."""
    project.stage(completed_stage)
    record_name = 'post-capture-reboot' if completed_stage == 'capture' else 'post-install-reboot'
    if project.research and project.profile['device']['cpid'] in ('0x8000', '0x8003'):
        # Session 4: a software reboot from the n66 16.1 SSHRD left the phone off USB entirely (see PORTING_NOTES).
        # Until the restart path is understood, never send it on A9; the user force-restarts instead.
        project.record(record_name, {'requested': False, 'status': 'a9-force-restart-advised'})
        say('Complete. The iPhone stays in SSHRD. To leave it, hold Side + Home until the Apple logo '
            '(a software reboot is not used on this chip yet).', 'success')
        return False
    if not sys.stdin.isatty() and ask is input:
        project.record(record_name, {'requested': False, 'status': 'noninteractive-skipped'})
        say('Complete. Reboot skipped because no interactive terminal is available.', 'success')
        return False
    while True:
        answer = ask(paint('Reboot the iPhone now? [y/N]: ', 'warning')).strip().lower()
        if answer in {'', 'n', 'no'}:
            project.record(record_name, {'requested': False, 'status': 'declined'})
            say('Complete. Reboot skipped; the iPhone remains in SSHRD.', 'success')
            return False
        if answer in {'y', 'yes'}:
            break
        say('Please enter y or n; Enter keeps the iPhone in SSHRD.', 'warning')
    project.record(record_name, {'requested': True, 'status': 'sending'})
    try:
        ssh.run(REBOOT_REQUEST, timeout=15)
    except PortError:
        report = load_json(project.root / 'logs/last-command.json', {})
        closed = re.search(r'connection.*(?:closed|reset)|broken pipe', report.get('stderr', ''), re.IGNORECASE)
        if report.get('returncode') == 255 and closed:
            project.record(record_name, {'requested': True, 'status': 'request-sent-disconnected'})
            say('Complete. Reboot request sent; SSH disconnected. Exiting without waiting for the device.', 'success')
            return True
        project.record(record_name, {'requested': True, 'status': 'failed'})
        raise
    project.record(record_name, {'requested': True, 'status': 'scheduled'})
    say('Complete. Reboot scheduled; exiting without waiting for the device.', 'success')
    return True
