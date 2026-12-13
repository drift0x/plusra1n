"""iOS 17 first storage boots (INSTALL_PLAN.md W3, F0 / F3-noSEP): the system-volume edits that make iOS 17 start from
disk1s8 without the Secure Enclave and without ever mounting the Data volume.

- launchd's embedded boot-task list (__TEXT,__config) is rewritten in place, same length: the tasks that would mount or
  check the Data volume, start the keybag / data protection, obliterate, write NVRAM or run accessory / software-update
  early-boot steps point at /usr/local/bin/plusra1n-noop (exits 0); `mount-phase-1` points at plusra1n-earlyboot
  (RAM /private/var + SSH on port 22).
- The patched launchd and the small programs (noop, earlyboot, usb) are signed ad hoc; their cdhashes join the merged
  trust cache. plusra1n-earlyboot starts dropbear and plusra1n-usb, which sets the usbmux USB description that configd
  would set on a normal boot (see tools/ios17-boot/plusra1n-usb.c).
- launchd checks every spawned boot task's code-signing identifier before resuming it: it must equal the task's
  `CSIdentityOverride`, else `com.apple.<program basename>`; a mismatch is a userspace panic (reboot RB_PANIC, "code
  signing identity mismatch for a boot-task"). Each replaced task therefore gets `CSIdentityOverride` set to the
  identifier its replacement program is signed with (program_identifier), replacing e.g. data-protection's
  com.apple.seputil.
Mac-side only; writing them to disk1s8 is an install step."""

import plistlib
import re
import struct
import subprocess
from pathlib import Path

from .core import Project, require
from .sshrd import parse_cdhash

NOOP = '/usr/local/bin/plusra1n-noop'
EARLYBOOT = '/usr/local/bin/plusra1n-earlyboot'
# 77-sep-storage-plan.md: the SEP and keybag boot tasks. Both exit at once unless the boot-args turn them on
# (plusra1n-sep=1 / plusra1n-keybag=1, set only by a SEP stage bundle, STORAGE_SEP), so every other storage boot is unchanged.
SEP_PROGRAM = '/usr/local/bin/plusra1n-sep'
SEP_SHARE = '/usr/local/share/plusra1n/sep'      # plusra1n-sep's pinned sepOS + gigalocker copy (must match plusra1n-sep.c)
KEYBAG_PROGRAM = '/usr/local/bin/plusra1n-keybag'
# 78-baseband-plan.md: the modem's own file system (bbfs/efs1.bin from the phone's Baseband Data volume, read-only
# backup) is copied onto disk1s8 root-only and served from RAM at boot by plusra1n-bbfs (finish-obliteration slot).
BBFS_PROGRAM = '/usr/local/bin/plusra1n-bbfs'
BBFS_SHARE = '/usr/local/share/plusra1n/bbfs'      # must match plusra1n-bbfs.c
BBFS_PIN = 'bbfs-baseline.json'                    # 21H461 profile: sha256 and size of the backup
MODEM_FIRMWARE = '/usr/standalone/update/Mav13.Release.bbfw'   # iOS 17's (older) modem firmware, held aside on modem boots
MODEM_FIRMWARE_HELD = MODEM_FIRMWARE + '.plusra1n-held'
IDENTIFIER_PREFIX = 'com.plusra1n.'


def program_identifier(program: str) -> str:
    """Code-signing identifier of one of our boot programs (path or basename); build_programs signs with it and
    patch_config tells launchd to expect it."""
    return IDENTIFIER_PREFIX + program.rsplit('/', 1)[-1]


def expected_identity(task: dict) -> str:
    """The identifier launchd 17 requires of a boot task's program: CSIdentityOverride if set, else com.apple.<basename
    of Program, or of ProgramArguments[0] when there is no Program>."""
    if 'CSIdentityOverride' in task:
        return task['CSIdentityOverride']
    program = task.get('Program') or task['ProgramArguments'][0]
    return 'com.apple.' + program.rsplit('/', 1)[-1]


# task -> program (ProgramArguments are replaced by [basename] so nothing is passed through)
F0_TASKS = {
    'mount-phase-1': EARLYBOOT,       # data-volume mount -> RAM /private/var + SSH
    'mount-phase-2': NOOP,
    'keybag': KEYBAG_PROGRAM,         # S2 only (plusra1n-keybag=1): fresh no-passcode system keybag in RAM /private/var
    'data-protection': SEP_PROGRAM,   # S1/S2 only (plusra1n-sep=1): SEP + xART served from RAM (stock: init_data_protection)
    'fsck-safe': NOOP,
    'fsck': NOOP,
    'finish-obliteration': BBFS_PROGRAM,   # stock: mobile_obliterator (never on these boots). plusra1n-bbfs does nothing
                                           # without plusra1n-modem=1 (78-baseband-plan.md)
    'finish-restore': NOOP,
    'recovery-mode': NOOP,            # `nvram auto-boot=false`: an NVRAM write
    'auearlyboot': NOOP,              # accessory firmware updates
    'MSUEarlyBootTask': NOOP,         # software update
}


def macho_section(data: bytes, segment: bytes, section: bytes):
    """(file offset, size) of a section in a thin arm64 Mach-O."""
    magic, _, _, _, ncmds = struct.unpack_from('<IiiII', data, 0)
    require(magic == 0xfeedfacf, 'launchd is not a thin 64-bit Mach-O.')
    offset = 32
    for _ in range(ncmds):
        cmd, size = struct.unpack_from('<II', data, offset)
        if cmd == 0x19:                                   # LC_SEGMENT_64
            nsects, = struct.unpack_from('<I', data, offset + 64)
            for index in range(nsects):
                base = offset + 72 + 80 * index
                if data[base:base + 16].rstrip(b'\0') == section and data[base + 16:base + 32].rstrip(b'\0') == segment:
                    _, sect_size, file_offset = struct.unpack_from('<QQI', data, base + 32)
                    return file_offset, sect_size
        offset += size
    raise AssertionError(f'No {segment.decode()},{section.decode()} section in launchd.')


def patch_config(config: bytes, tasks: dict = F0_TASKS) -> bytes:
    """Rewrite the boot-task plist so each listed task runs its replacement program, keeping the exact byte length
    (the plist is re-serialised smaller and padded with spaces before </plist>)."""
    plist = plistlib.loads(config)
    boot = plist.get('Boot', {})
    missing = sorted(set(tasks) - set(boot))
    require(not missing, f'launchd has no boot task(s) {missing}; refusing to guess.')
    for name, program in tasks.items():
        task = boot[name]
        require('Block' not in task, f'Boot task {name} is a built-in block, not a program.')
        task['Program'] = program
        task['ProgramArguments'] = [program.rsplit('/', 1)[1]]
        task['CSIdentityOverride'] = program_identifier(program)   # else launchd panics on the identity check
    body = plistlib.dumps(plist, fmt=plistlib.FMT_XML)
    body = re.sub(rb'\n\s*', b'', body)                   # compact: launchd's parser ignores whitespace between tags
    end = b'</plist>'
    require(body.endswith(end), 'Unexpected plist serialisation.')
    require(config.rstrip().endswith(end), 'launchd __config does not end with </plist>.')
    pad = len(config) - len(body) - 1                     # -1: keep the stock tail, '</plist>\n'
    require(pad >= 0, 'The patched boot-task list does not fit in launchd\'s __config section.')
    # Pad with spaces between </dict> and </plist>: the stock list has whitespace there, so this stays on a path
    # libxpc's xpc_create_from_plist tokenizer is known to take (it skips space/tab/CR/LF between tags).
    out = body[:-len(end)] + b' ' * pad + end + b'\n'
    require(len(out) == len(config), 'Patched config length mismatch.')
    check = plistlib.loads(out)
    for name, program in tasks.items():
        require(check['Boot'][name]['Program'] == program, f'Patch of {name} did not round-trip.')
        require(expected_identity(check['Boot'][name]) == program_identifier(program),
                f'launchd would expect another code-signing identity for {name}.')
    return out


def patch_launchd(original: bytes, tasks: dict = F0_TASKS) -> bytes:
    offset, size = macho_section(original, b'__TEXT', b'__config')
    config = original[offset:offset + size]
    require(config.startswith(b'<?xml'), 'launchd __config is not an XML plist.')
    return original[:offset] + patch_config(config, tasks) + original[offset + size:]


def sign(project: Project, path: Path, identifier: str, entitlements: Path = None, preserve=False) -> str:
    """Ad hoc signature (keeping the original entitlements when preserve); returns the cdhash."""
    args = ['codesign', '-f', '-s', '-', '-i', identifier]
    if preserve:
        args += ['--preserve-metadata=entitlements']
    elif entitlements:
        args += ['--entitlements', entitlements]
    project.run(args + [path], timeout=120)
    result = subprocess.run(['codesign', '-dvvv', str(path)], capture_output=True, text=True)
    return parse_cdhash(result.stderr + result.stdout)


# program -> entitlements file in tools/ios17-boot. plusra1n-usb alone needs com.apple.private.usbdevice.setdescription:
# IOUSBDeviceFamily refuses IOUSBDeviceControllerSetDescription from any task without it (kIOReturnNotPrivileged), and
# on stock iOS 17 only configd has it. The other two keep their original entitlements, so plusra1n-noop's cdhash does
# not change.
PROGRAMS = {
    'plusra1n-noop': 'entitlements.plist',
    # plusra1n-earlyboot: + com.apple.private.bindfs-allow, which the kernel requires for the factory-data bindfs mount
    # (as stock /sbin/mount has; 78-baseband-plan.md section 35).
    'plusra1n-earlyboot': 'earlyboot-entitlements.plist',
    'plusra1n-usb': 'usb-entitlements.plist',
    'plusra1n-persona': 'entitlements.plist',
    'plusra1n-sep': 'entitlements.plist',          # spawns hdik/newfs_apfs/mount_apfs/seputil, which carry their own
    # plusra1n-keybag: + com.apple.keystore.device, the one extra right AKS selector 5 (set_system) and the handle-0
    # save need (k17 user client, 77-sep-storage-plan.md 4.4 F6). It does nothing without plusra1n-keybag=1.
    'plusra1n-keybag': 'keybag-entitlements.plist',
    'plusra1n-bbfs': 'entitlements.plist',         # copies the modem file system into RAM; no IOKit
}
# Extra link flags per program (plusra1n-persona reads and writes the persona keybags with CoreFoundation; plusra1n-sep
# finds the RAM disk and the SEP endpoint through IOKit).
LINK = {'plusra1n-persona': ['-framework', 'CoreFoundation'],
        'plusra1n-sep': ['-framework', 'IOKit', '-framework', 'CoreFoundation'],
        'plusra1n-keybag': ['-framework', 'IOKit', '-framework', 'CoreFoundation']}


def sep_assets(project: Project) -> dict:
    """The two files plusra1n-sep needs on disk1s8 and their pinned hashes (77-sep-storage-plan.md): the verified xART
    gigalocker backup (xart-baseline.json, sep-backup) and the phone's own captured sepOS (the file `sep-ram` loaded on
    E1). Looked up in this board's iOS 17 test folders (ios17-test runs under the n66ap-20B82 target)."""
    from .ios17_tests import XART_BASELINE, handshake_sepos, ram_gl_source
    board = project.target.split('-')[0]
    candidates = [project] + [Project(project.root, folder.name)
                              for folder in sorted((project.root / 'work/targets').glob(f'{board}-*'))
                              if folder.name != project.target]
    for candidate in candidates:
        if (candidate.work / 'ios17-tests/sep' / XART_BASELINE).is_file():
            gl, gl_name, gl_sha = ram_gl_source(candidate)
            sepos, sepos_sha, origin = handshake_sepos(candidate)
            return {'gl': gl, 'gl_name': gl_name, 'gl_sha256': gl_sha, 'sepos': sepos, 'sepos_sha256': sepos_sha,
                    'sepos_origin': origin, 'tests_target': candidate.target}
    raise AssertionError(f'No verified xART backup for {board} (ios17-test sep-backup); the SEP boot program needs it.')


def bbfs_asset(project: Project) -> dict:
    """The verified backup of the phone's modem file system (Baseband Data volume, bbfs/efs1.bin, read only on the iOS 16
    ramdisk 2026-12-11): {'file', 'sha256', 'size'}. Pinned in the 21H461 profile; the copy lives in the private research
    folder, never in git."""
    from .ios17_tests import RESEARCH, sha256 as file_sha256
    from .core import load_json
    pin = load_json(project.profile_path(BBFS_PIN))
    require(re.fullmatch(r'[0-9a-f]{64}', pin.get('sha256', '')) and pin.get('size') == 1048576
            and re.fullmatch(r'[A-Za-z0-9._/-]+', pin.get('file', '')) and '..' not in pin['file'], f'{BBFS_PIN}: bad pin.')
    path = RESEARCH / pin['file']
    require(path.is_file() and path.stat().st_size == pin['size'] and file_sha256(path) == pin['sha256'],
            f'The modem file-system backup {path} is missing or does not match {BBFS_PIN}.')
    return {'file': path, 'sha256': pin['sha256'], 'size': pin['size'], 'firmware_sha256': pin['firmware_sha256']}


def program_defines(project: Project, name: str) -> list:
    """Compile-time pins: plusra1n-sep refuses any sepOS or gigalocker copy that does not hash to these; plusra1n-bbfs
    refuses any modem file-system copy but the verified backup, and recognises iOS 17's modem firmware by its hash."""
    if name == 'plusra1n-bbfs':
        asset = bbfs_asset(project)
        require(re.fullmatch(r'[0-9a-f]{64}', asset['firmware_sha256']), f'{BBFS_PIN}: bad firmware pin.')
        return [f'-DPLUSRA1N_EFS_SHA256="{asset["sha256"]}"', f'-DPLUSRA1N_MODEM_FW_SHA256="{asset["firmware_sha256"]}"']
    if name != 'plusra1n-sep':
        return []
    assets = sep_assets(project)
    require(re.fullmatch(r'[0-9A-F-]{36}\.gl', assets['gl_name']) and re.fullmatch(r'[0-9a-f]{64}', assets['gl_sha256'])
            and re.fullmatch(r'[0-9a-f]{64}', assets['sepos_sha256']), 'Unexpected SEP asset record.')
    return [f'-DPLUSRA1N_GL_NAME="{assets["gl_name"]}"', f'-DPLUSRA1N_GL_SHA256="{assets["gl_sha256"]}"',
            f'-DPLUSRA1N_SEPOS_SHA256="{assets["sepos_sha256"]}"']


def build_programs(project: Project, out: Path) -> dict:
    """Compile and sign the iOS 17 boot programs (tools/ios17-boot): plusra1n-noop, plusra1n-earlyboot and
    plusra1n-usb (USB device mode) and plusra1n-persona (the user persona set), both started by plusra1n-earlyboot. Returns {name: (path, cdhash)}."""
    source = project.root / 'tools/ios17-boot'
    sdk = subprocess.run(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], capture_output=True, text=True).stdout.strip()
    require(bool(sdk), 'The iOS SDK (Xcode) is needed to build the iOS 17 boot programs.')
    out.mkdir(parents=True, exist_ok=True)
    built = {}
    for name, entitlements in PROGRAMS.items():
        binary = out / name
        project.run(['xcrun', '--sdk', 'iphoneos', 'clang', '-arch', 'arm64', '-miphoneos-version-min=17.0', '-Os',
                     '-isysroot', sdk, *LINK.get(name, []), *program_defines(project, name), '-o', binary,
                     source / f'{name}.c'], timeout=300)
        built[name] = (binary, sign(project, binary, program_identifier(name), source / entitlements))
    return built


def build_launchd(project: Project, original: Path, out: Path) -> tuple:
    """The system's launchd with the F0 boot-task list, signed ad hoc with its own entitlements. Returns (path, cdhash)."""
    out.mkdir(parents=True, exist_ok=True)
    patched = out / 'launchd'
    patched.write_bytes(patch_launchd(original.read_bytes()))
    patched.chmod(0o755)
    return patched, sign(project, patched, 'com.apple.xpc.launchd', preserve=True)


# F3 hold-back test: launchd services that must not start on these boots. Set via the signed launchd service cache
# (/System/Library/xpc/launchd.plist): launchd_cache_loader only hands launchd a cache whose detached signature's cdhash is in
# the trust cache, so the edited cache gets an ad hoc detached signature whose cdhash joins the storage-boot trust cache
# (the stock cache.sig cdhash is in Apple's trust cache the same way). `Disabled: true` is the stock mechanism (29 stock
# entries use it). The originals stay on disk as launchd.plist.orig / launchd.plist.sig.orig.
LAUNCHD_CACHE = 'System/Library/xpc/launchd.plist'
# 28-gpudisp: display stage the storage-boot kernel must carry (route (c), d5b = B8b, proven RAM-only).
# 2026-12-09 (boots 52-55, 55-verify-swap-analysis.md): d5c = d5b + VLOG-* (verify_swap sub-checks log) + NOCOMP
# (IOMFBCompressionSupport=false on AppleMobileADBE0, so CoreAnimation does not submit compressed frames H9P rejects).
# 2026-12-09 boot 56 (56-compression-analysis.md): d5c's top-level key is never read; d5d = d5c + NOSETMAX + MAXSRC.
STORAGE_DISPLAY = 'd5d'
# 56-touch-plan.md (EXPERIMENTAL): touch variant the storage-boot kernel carries (kernel_touch_17: t1 dry, t2, t3, t4,
# t4f). None = no touch personality: the normal storage boot is unchanged. A touch kernel is pinned on display d5d, so
# a touch storage boot refuses any other STORAGE_DISPLAY (never change display and touch in the same boot). Set it only
# for an owner-approved touch stage; t2 and later touch the D2255 rail, Chestnut LDO2 and the touch controller.
STORAGE_TOUCH = 't4f'
# 77-sep-storage-plan.md (EXPERIMENTAL): the Secure Enclave on the storage boot, one stage per boot, each owner-approved.
# None = the SEP-less boot (NOSEP-1, aks-endpoint=0, kernel H6 only). 'sep' (S1) = plusra1n-sep starts the phone's own
# sepOS in the data-protection boot task with xART served from RAM: NOSEP-1 off, kernel H6 + H6R, boot-arg
# plusra1n-sep=1, aks-endpoint=0 kept (AKS still fails fast, so only SEP + xART change). 'keybag' (S2) = S1 + the
# devicetree property /defaults no-effaceable-storage, aks-endpoint=0 removed, boot-arg plusra1n-keybag=1: plusra1n-keybag
# creates a fresh no-passcode system keybag in RAM /private/var. No stage writes xART, Preboot or disk1s8.
STORAGE_SEP = 'keybag'   # 2026-12-11: S2 build (S1 proven on boot 3; step F done, plan 77 sections 8-9)
# 78-baseband-plan.md: None = the modem stays held (devicetree P1-hold-baseband + kernel H2). 'modem' = both released on
# the S2 (keybag) storage boot, boot-arg plusra1n-modem=1 (plusra1n-bbfs serves the modem file system from RAM), and the
# iOS 17 modem firmware held aside on disk1s8 (install17 modem-block). Never on without the owner's approval.
STORAGE_MODEM = 'modem'   # 2026-12-11: first modem-stage build (owner OK; 78-baseband-plan.md section 7)
MODEM_ARG = 'plusra1n-modem=1'
# 78-baseband-plan.md section 33: the RAM /private/var size (MB) plusra1n-earlyboot mounts (default 512 without it; read only
# by an earlyboot installed after 2026-12-12). 768 leaves room for the services a working SEP starts.
VAR_SIZE_MB = 768
VAR_SIZE_ARG = f'plusra1n-varsize={VAR_SIZE_MB}'
MODEM_PATCH = 'P1-hold-baseband'
# 78 section 49, Route 1 (EXPERIMENTAL, not wired to any boot): 'realkeybag' = S2 switches + plusra1n-realkeybag=1, the
# switch plusra1n-keybag reads to create a REAL persistent system keybag (effaceable-backed) instead of the RAM bag.
SEP_STAGE_ARGS = {None: (), 'sep': ('plusra1n-sep=1',), 'keybag': ('plusra1n-sep=1', 'plusra1n-keybag=1'),
                  'realkeybag': ('plusra1n-sep=1', 'plusra1n-keybag=1', 'plusra1n-realkeybag=1')}
# Stages where AKS must reach the running SEP, so the fast-fail arg is dropped (every other stage keeps it).
AKS_LIVE_STAGES = ('keybag', 'realkeybag')
# 78 section 53 (Route 1 step 3, EXPERIMENTAL): the realkeybag stage alone carries plusra1n-datavol=<slot>, the APFS slot
# of the persistent iOS 17 Data volume install17 data made (record install17-data). plusra1n-earlyboot mounts /dev/disk1s<slot>
# on /private/var only after checking its marker, and never a slot below 9 (1-8 are the stock volumes and disk1s8).
DATA_VOLUME_ARG = 'plusra1n-datavol'
DATA_SLOTS = range(9, 33)
AKS_FAST_FAIL_ARG = 'aks-endpoint=0'
# 70-cpu-pin-plan.md (EXPERIMENTAL): Apple's ApplePMGRCPUFixedFreq boot-arg pins the CPU speed (AppleS8000PMGR, read per
# perf domain; no CLPC is loaded, so without it the CPU stays at 396 MHz). Only these table states may ever be set: the
# kernel maps any value above 1848 to 1848 MHz at 1125 mV, and nothing manages CPU heat on this boot. 396 = no change.
CPU_FIXED_FREQ_ARG = 'ApplePMGRCPUFixedFreq'
CPU_FIXED_MHZ = (396, 600, 912)
# The iBEC copies boot-args into a 608-byte (0x260) buffer and panics when they do not fit; it may append backlight-level.
BOOT_ARGS_MAX = 560
HOLDBACK_SERVICES = (
    # Jobs set Disabled in the edited launchd service cache that install17 patches builds from the phone's own
    # launchd.plist(.orig); its cdhash goes into the storage-boot trust cache. Undo: empty this tuple, run install17
    # patches again, rebuild the storage boot (never copy launchd.plist.orig back by hand: that drops dropbear-svc).
    # 2026-12-10 (hold-back review, 72-cpu912-boot.md): daemons that only crash-loop on this SEP-less boot.
    # NOT bluetoothd: held back on boot 73 (74-holdback-boot.md), audiomxd's BTAudioHALPlugin then spun on the missing
    #   service (27 % CPU) and launchd answered its lookups (50 %): far worse than bluetoothd's own crash loop.
    # cryptexd: SIGSEGV in img4_chip_select_personalized_ap before it creates its listener, so it has never answered
    #   anyone on this boot; the OS and App cryptexes are already unpacked on disk1s8 (install17 cryptex).
    '/System/Library/LaunchDaemons/com.apple.security.cryptexd.plist',
    # DumpPanic: no Mach services; traps every ~2 min (no NVMe panic-log namespace service on this boot).
    '/System/Library/LaunchDaemons/com.apple.DumpPanic.plist',
    # 2026-12-11 (owner decision, 77-HANDOFF.md step A): kept off once the SEP runs on the storage boot.
    # mobile_obliterator: Mach service started on demand; with a live SEP it can ask the SEP to obliterate the
    #   gigalockers / class D key (77-research verify-aks-kernel-0, research-keybag-userland).
    '/System/Library/LaunchDaemons/com.apple.mobile.obliteration.plist',
    # SepUpdateTimer: seputil --daemonize-update-timer, an hourly SEP update activity (firmware updaters stay blocked).
    '/System/Library/LaunchDaemons/com.apple.SepUpdateTimer.plist',
)


def detached_cdhash(signature: bytes) -> str:
    """cdhash the kernel uses for a detached signature: SHA-256 of the SHA-256 CodeDirectory, first 20 bytes."""
    import hashlib
    magic, _, count = struct.unpack_from('>III', signature, 0)
    require(magic == 0xfade0cc0, 'Not a code-signing superblob.')
    for index in range(count):
        _, offset = struct.unpack_from('>II', signature, 12 + 8 * index)
        blob_magic, length = struct.unpack_from('>II', signature, offset)
        if blob_magic == 0xfade0c02 and signature[offset + 37] == 2:      # CodeDirectory, hashType SHA-256
            return hashlib.sha256(signature[offset:offset + length]).digest()[:20].hex()
    raise AssertionError('No SHA-256 CodeDirectory in the detached signature.')


def detached_page_shifts(signature: bytes) -> list:
    _, _, count = struct.unpack_from('>III', signature, 0)
    shifts = []
    for index in range(count):
        _, offset = struct.unpack_from('>II', signature, 12 + 8 * index)
        if struct.unpack_from('>I', signature, offset)[0] == 0xfade0c02:
            shifts.append(signature[offset + 39])
    return shifts


# Second SSH server as an ordinary launchd daemon (2026-12-10). The early-boot dropbear on port 22 is started by
# plusra1n-earlyboot, which launchd runs as the `mount-phase-1` BOOT TASK, so everything run over it is attributed to the
# boot task: `launchctl print/bootstrap` fail with 141 "Reentrancy avoided", `launchctl submit` does nothing, and XPC
# services refuse it (Metal newLibraryWithSource: XPC_ERROR_CONNECTION_INVALID from MTLCompilerService). A job from the
# service cache is a normal system-domain daemon, so a shell under it is a normal launchd-job descendant.
# Same binary as earlyboot's (/usr/local/bin/dropbear, re-stamped, its cdhash already in the storage-boot trust cache),
# same host keys (/private/etc/dropbear/*, on disk1s8 from the SSH payload; /private/var is the only RAM tmpfs, so there
# is no ordering on earlyboot). -F: launchd supervises it, so it must not fork into the background. Own pid file, so the
# two servers do not overwrite each other's /var/run/dropbear.pid. Port 22 stays earlyboot's (fallback).
DROPBEAR = '/usr/local/bin/dropbear'
DROPBEAR_SVC_LABEL = 'com.plusra1n.dropbear-svc'
DROPBEAR_SVC_PORT = 2223


def dropbear_service_job(label: str = DROPBEAR_SVC_LABEL, port: int = DROPBEAR_SVC_PORT) -> dict:
    """The cache entry for the second dropbear: shaped like the stock root daemons with RunAtLoad + KeepAlive
    (com.apple.fseventsd, com.apple.mtmergeprops): no LaunchOnlyOnce, no MachServices, Interactive spawn type."""
    require(port != 22, 'Port 22 is the early-boot dropbear (boot task); the launchd one needs another port.')
    return {
        'Label': label,
        'Program': DROPBEAR,
        'ProgramArguments': ['dropbear', '-F', '-E', '-p', str(port), '-P', f'/var/run/{label}.pid'],
        'UserName': 'root',
        'RunAtLoad': True,
        'KeepAlive': True,
        'ThrottleInterval': 10,
        'POSIXSpawnType': 'Interactive',
        'EnableTransactions': False,
        'EnablePressuredExit': False,
        # Shells on 2223 find /usr/local/bin tools by name; System session like stock fseventsd (review 2026-12-10).
        'EnvironmentVariables': {'PATH': '/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin'},
        'LimitLoadToSessionType': 'System',
    }


# Opt-in jobs added to the launchd service cache by install17 patches: {cache path: job}. The path only names the entry
# (stock caches hold entries whose plist file is not on disk, e.g. /Library/LaunchDaemons/com.apple.factory.NFQRCoded);
# no file is written under /System/Library/LaunchDaemons. Empty = no added job.
EXTRA_DAEMONS = {
    f'/System/Library/LaunchDaemons/{DROPBEAR_SVC_LABEL}.plist': dropbear_service_job(),
}


def edit_launchd_cache(cache: dict, services=HOLDBACK_SERVICES, extra=EXTRA_DAEMONS) -> dict:
    """In place: `services` set Disabled, `extra` jobs added. Refuses a missing hold-back path, and an added path or
    Label the cache already has (the cache is always built from the phone's untouched original)."""
    daemons = cache.get('LaunchDaemons')
    require(isinstance(daemons, dict) and daemons, 'launchd cache has no LaunchDaemons; refusing to guess.')
    missing = [path for path in services if path not in daemons]
    require(not missing, f'launchd cache has no {missing}; refusing to guess.')
    for path in services:
        daemons[path]['Disabled'] = True
    labels = {job.get('Label') for job in daemons.values() if isinstance(job, dict)}
    for path, job in extra.items():
        require(path.startswith('/') and path.endswith('.plist'), f'Unexpected launchd cache path {path!r}.')
        require(path not in daemons, f'launchd cache already has {path}; build it from the original cache.')
        require(job['Label'] not in labels, f"launchd cache already has a job labelled {job['Label']}.")
        require(path.rsplit('/', 1)[1] == job['Label'] + '.plist', f'{path} does not name the job {job["Label"]}.')
        require('LaunchOnlyOnce' not in job, f"{job['Label']} must be an ordinary daemon (no LaunchOnlyOnce).")
        daemons[path] = dict(job)
        labels.add(job['Label'])
    return cache


def build_launchd_cache(project: Project, original: Path, out: Path, services=HOLDBACK_SERVICES,
                        extra=EXTRA_DAEMONS) -> tuple:
    """The system's launchd service cache with `services` set Disabled and the `extra` jobs added, plus its ad hoc
    detached signature. Returns (plist path, signature path, cdhash)."""
    import hashlib
    cache = edit_launchd_cache(plistlib.loads(original.read_bytes()), services, extra)
    out.mkdir(parents=True, exist_ok=True)
    plist, sig = out / 'launchd.plist', out / 'launchd.plist.sig'
    plist.write_bytes(plistlib.dumps(cache, fmt=plistlib.FMT_BINARY))
    check = plistlib.loads(plist.read_bytes())['LaunchDaemons']
    require(all(check[path].get('Disabled') is True for path in services), 'Hold-back did not round-trip.')
    require(all(check.get(path) == job for path, job in extra.items()), 'Added launchd jobs did not round-trip.')
    sig.unlink(missing_ok=True)
    identifier = 'launchd-' + hashlib.sha1(plist.read_bytes()).hexdigest()     # the stock cache's identifier scheme
    project.run(['codesign', '-f', '-s', '-', '-i', identifier, '--pagesize', '4096', '--detached', sig, plist], timeout=120)
    signature = sig.read_bytes()
    cdhash = detached_cdhash(signature)
    require(all(page == 12 for page in detached_page_shifts(signature)), 'The cache signature must hash 4 KiB pages like the stock one.')
    result = subprocess.run(['codesign', '-dvvv', '--detached', str(sig), str(plist)], capture_output=True, text=True)
    require(parse_cdhash(result.stderr + result.stdout) == cdhash, 'codesign and the parsed CodeDirectory disagree on the cdhash.')
    return plist, sig, cdhash


# ------------------------------------------------------------------------------------------- storage-boot bundle (M6)

STAGE = 'ios17'
OUTPUT = 'ios17-storage'


NOSLEEP_PATCH = 'NOSLEEP-1_defaults_sleep_disabled'
STORAGE_TESTS = 'storage-test-cdhashes.json'


def storage_test_cdhashes(other) -> dict:
    """{id: cdhash} of the enabled research test programs for the storage-boot trust cache (2026-12-09, metaltest render
    matrix). Missing file = none. Each entry: id, cdhash (40 hex), enabled (default False: a program is trusted only when
    it is switched on explicitly)."""
    import re
    from .core import load_json
    spec_file = other.target_dir / STORAGE_TESTS
    if not spec_file.is_file():
        return {}
    spec = load_json(spec_file)
    require(spec.get('schema') == 1, f'Unexpected {STORAGE_TESTS}.')
    out = {}
    for e in spec['programs']:
        require(re.fullmatch(r'[0-9a-f]{40}', e['cdhash'] or ''), f"{STORAGE_TESTS}: bad cdhash for {e['id']!r}.")
        if e.get('enabled', False):
            out[e['id']] = e['cdhash']
    return out


def enabled_swap_devicetree_patches(other: Project, kstage: dict, sep_stage=None) -> list:
    """The devicetree patch ids build_kernel_swap_sshrd applies for this kernel and SEP stage (same filter as there)."""
    from .core import load_json
    spec_file = other.target_dir / 'devicetree-patches.json'
    if not spec_file.is_file():
        return []
    from .devicetree import swap_patches
    from .kernel_touch_17 import recorded_touch, touch_powers_chip
    spec = load_json(spec_file)
    touch = recorded_touch(other, kstage)
    return [p['id'] for p in swap_patches(spec['patches'], pmu=bool(kstage.get('pmu')), touch_power=touch_powers_chip(touch),
                                          sep_stage=sep_stage, modem=bool(kstage.get('modem')))]


def kernel_project(project: Project) -> Project:
    return Project(project.root, project.target.split('-')[0] + '-21H461')


def storage_boot_args(project: Project, sep_stage=None, modem=None, data_slot=None) -> str:
    # iOS 17 storage boot only (F3-noSEP): extra args such as aks-endpoint=0 (AppleSEPKeyStore's "SEP not expected" path, so AKS
    # requests fail fast instead of waiting forever for sep-endpoint,sks). Kept out of system_boot_args, which the iOS 16.1
    # full boot also uses with a real SEP. SEP stages (STORAGE_SEP): plusra1n-sep=1 / plusra1n-keybag=1 turn the SEP and
    # keybag boot tasks on; the keybag stage alone drops aks-endpoint=0 (AKS must reach the running SEP there).
    from .devicetree import SEP_STAGES
    require(sep_stage in SEP_STAGES, f'Unknown SEP stage {sep_stage!r}.')
    words = ' '.join(filter(None, [project.profile['system_boot_args'],
                                   project.profile.get('ios17_storage_extra_boot_args', '')])).split()
    require(not any(w.startswith('plusra1n-') for w in words),
            'The plusra1n-sep / plusra1n-keybag switches come from the SEP stage only, never from the profile.')
    require(words.count(AKS_FAST_FAIL_ARG) == 1, f'The storage profile must carry {AKS_FAST_FAIL_ARG} exactly once.')
    if sep_stage in AKS_LIVE_STAGES:
        words.remove(AKS_FAST_FAIL_ARG)
    require(modem in (None, 'modem'), f'Unknown modem stage {modem!r}.')
    require(modem is None or sep_stage in AKS_LIVE_STAGES,
            'The modem stage needs the SEP + keybag stage (activation needs both).')
    require((data_slot is not None) == (sep_stage == 'realkeybag'),
            'The persistent Data volume slot goes with the realkeybag stage, and only with it.')
    require(data_slot is None or data_slot in DATA_SLOTS, f'Data volume slot {data_slot!r} is outside {DATA_SLOTS}.')
    # The larger RAM /var only on the SEP stages (the services a working SEP starts fill 512 MB); the SEP-less boot is unchanged.
    arguments = ' '.join(words + ([VAR_SIZE_ARG] if sep_stage else [])
                         + ([f'{DATA_VOLUME_ARG}={data_slot}'] if data_slot is not None else [])
                         + list(SEP_STAGE_ARGS[sep_stage]) + ([MODEM_ARG] if modem else []))
    require(arguments.split().count('rd=disk1s8') == 1 and
            not any(arg.startswith(('rd=', 'rootdev=')) and arg != 'rd=disk1s8' for arg in arguments.split()),
            'Storage-boot arguments must select disk1s8 only.')
    require(len(arguments) <= BOOT_ARGS_MAX,
            f'Storage-boot arguments are {len(arguments)} characters; the iBEC buffer allows {BOOT_ARGS_MAX} here.')
    if cpu_fixed_mhz(arguments) is not None:
        require(project.profile['device']['cpid'] == '0x8000',
                'The CPU speed pin was traced on the Samsung S8000 (cpid 0x8000) table only.')
    return arguments


def cpu_fixed_mhz(arguments: str):
    """The CPU speed pin in the profile's boot-args (70-cpu-pin-plan.md): None when absent, else one of CPU_FIXED_MHZ.
    Refuses any other speed or spelling, a repeated pin, CLPC speed args, and CPU-count / idle args (cpus=1 wfi=0 come
    only from the iBEC patch IB17-2, never from the profile)."""
    for word in _boot_words(arguments):
        name = word.split('=', 1)[0].lower()
        require(not name.startswith('clpc') and 'cpu-mhz' not in name,
                f'{word}: CLPC speed arguments are not allowed on the storage boot (no CLPC is loaded).')
        require(name not in ('cpus', 'cpumask', 'wfi'),
                f'{word}: CPU count and idle arguments come only from the iBEC patch IB17-2.')
    return pin_in(arguments)


def pin_in(arguments: str):
    """The pin as the kernel will read it, from any boot-args string (also the post-IB17 iBEC one). The value must be
    exactly the ASCII text of an allowed state: PE_parse_boot_argn reads a leading 0 as octal and copies anything it
    cannot parse as a number into the 4-byte value, which the PMGR then treats as a huge MHz (1848 MHz, 1125 mV)."""
    pins = [w for w in _boot_words(arguments) if 'fixedfreq' in w.lower()]
    if not pins:
        return None
    require(len(pins) == 1, f'More than one CPU speed pin in the storage-boot arguments: {pins}.')
    name, _, value = pins[0].partition('=')
    require(name == CPU_FIXED_FREQ_ARG and value in {str(mhz) for mhz in CPU_FIXED_MHZ},
            f'{pins[0]}: only {CPU_FIXED_FREQ_ARG}=' + '/'.join(map(str, CPU_FIXED_MHZ)) + ' is allowed.')
    return int(value)


def _boot_words(arguments: str) -> list:
    # The kernel splits boot-args only on space, tab and NUL; anything else (newline, NBSP, non-ASCII) stays in a value.
    require(re.fullmatch(r'[!-~]+( +[!-~]+)*', arguments) is not None,
            'Boot-args must be printable ASCII words separated by spaces.')
    return [w for w in arguments.split(' ') if w]


def effective_ibec_args(arguments: str, patches: list) -> str:
    """The boot-args as the patched iBEC holds them: the profile string after the same-length IB17 string patches."""
    for patch in patches:
        if 'find_ascii' in patch:
            require(arguments.count(patch['find_ascii']) == 1, f"Boot-args do not contain {patch['find_ascii']!r} once.")
            arguments = arguments.replace(patch['find_ascii'], patch['replace_ascii'])
    return arguments


def stock_ibec(project: Project) -> Path:
    """The phone's decrypted stock 15.8.8 iBEC: this target's retained copy, or any board target's copy whose sha256 is
    the plaintext hash this target's stock chain recorded (it is the same phone's same iBEC)."""
    from .core import PortError, digest_file, load_json
    from .sshrd import retained_stock_ibec
    try:
        return retained_stock_ibec(project)
    except PortError:
        expected = load_json(project.output / 'stock-sshrd-chain' / 'receipt.json')['plaintext']['iBEC']
        board = project.target.split('-')[0]
        for candidate in sorted(project.root.glob(f'work/targets/{board}-*/build/stock-sshrd-chain-*/iBEC.dec')):
            if digest_file(candidate, ('sha256',))['sha256'] == expected:
                return candidate
        raise


NOSEP_PATCH = 'NOSEP-1_hide_sep_from_mobilegestalt'
NOEFF_PATCH = 'NOEFF-1_defaults_no_effaceable_storage'


def require_sep_stage_kernel(kstage: dict, sep_stage) -> None:
    """77-sep-storage-plan.md: a SEP stage needs the kernel's H6R (one RAM disk's APFS container may mount read-write;
    every NVMe container stays read-only under H6); the SEP-less boot must not carry it (one change at a time)."""
    h6r = (kstage.get('h6r') or {})
    has = bool(h6r.get('sites'))
    require(has == (sep_stage is not None),
            f'SEP stage {sep_stage!r} needs a kernel {"with" if sep_stage else "without"} H6R, and the recorded kernel '
            f'is {"with" if has else "without"} it. Rebuild with build ios17 --replace.')
    # Route 1 (78 section 49): the 'realkeybag' stage needs the H6R Route-1 extension, where the internal NVMe container
    # may mount read-write (the plain H6R only lets the external RAM xART disk). Any other stage must NOT carry it.
    require(bool(h6r.get('data_rw')) == (sep_stage == 'realkeybag'),
            f'SEP stage {sep_stage!r}: the kernel must {"" if sep_stage == "realkeybag" else "not "}carry the H6R '
            'Route-1 data-rw extension. Rebuild with build ios17 --replace.')


def require_sep_stage_devicetree(patch_ids: list, sep_stage) -> None:
    """NOSEP-1 exactly on the SEP-less boot; no-effaceable-storage exactly on the keybag stage."""
    require((NOSEP_PATCH in patch_ids) == (sep_stage is None),
            f'SEP stage {sep_stage!r}: the devicetree must {"" if sep_stage is None else "not "}carry {NOSEP_PATCH}.')
    require((NOEFF_PATCH in patch_ids) == (sep_stage == 'keybag'),
            f'SEP stage {sep_stage!r}: the devicetree must {"" if sep_stage == "keybag" else "not "}carry {NOEFF_PATCH}.')


def require_modem_stage(kstage: dict, patch_ids: list, modem) -> None:
    """78-baseband-plan.md: kernel and devicetree agree with the modem stage. The kernel releases H2 exactly on the modem
    stage (receipt 'modem'), and the devicetree carries P1-hold-baseband exactly when it does not."""
    require(bool(kstage.get('modem')) == (modem is not None),
            f"Modem stage {modem!r}, but the kernel was built with modem={bool(kstage.get('modem'))}: rebuild with build "
            'ios17 --replace.')
    require((MODEM_PATCH in patch_ids) == (modem is None),
            f'Modem stage {modem!r}: the devicetree must {"not " if modem else ""}carry {MODEM_PATCH}.')


def require_modem_install(other: Project, installed: dict) -> None:
    """78-baseband-plan.md: before a modem boot, disk1s8 holds the pinned modem file-system copy (install17 patches)
    and the iOS 17 modem firmware is held aside (install17 modem-block)."""
    asset = bbfs_asset(other)
    require((installed.get('bbfs_files') or {}) == {f'{BBFS_SHARE}/efs1.bin': asset['sha256']},
            'The modem stage needs the modem file-system copy on disk1s8: run install17 patches.')
    block = other.read_state()['stages'].get('install17-modem-block') or {}
    require(block.get('state') == 'held', 'The modem stage needs iOS 17\'s modem firmware held aside first: install17 '
            'modem-block.')


def data_volume_slot(project: Project) -> int:
    """The slot of the persistent iOS 17 Data volume (install17 data), for the realkeybag stage only. Refuses unless it
    was made on the current disk1s8 install (a reinstalled system needs its own Data volume record)."""
    state = project.read_state().get('stages', {})
    record = state.get('install17-data')
    require(record is not None, "The realkeybag stage needs the persistent Data volume: run 'install17 data' first.")
    rootfs = state.get('install17-rootfs') or {}
    require(record.get('installation_id') == rootfs.get('installation_id'),
            'The Data volume record belongs to an earlier disk1s8 install; refusing.')
    require(record.get('slot') in DATA_SLOTS, f"Recorded Data volume slot {record.get('slot')!r} is outside {DATA_SLOTS}.")
    return record['slot']


def require_sep_stage_args(arguments: str, sep_stage, modem=None) -> None:
    """The boot-args of a bundle agree with its SEP stage: the switches exactly as SEP_STAGE_ARGS (plus plusra1n-modem=1
    on the modem stage), aks-endpoint=0 on every stage but keybag (where AKS must reach the running SEP)."""
    words = arguments.split()
    require(sum(w.startswith('plusra1n-varsize=') for w in words) <= 1, 'More than one plusra1n-varsize= boot-arg.')
    datavol = [w.split('=', 1)[1] for w in words if w.startswith(DATA_VOLUME_ARG + '=')]
    require(len(datavol) == (1 if sep_stage == 'realkeybag' else 0),
            f'SEP stage {sep_stage!r}: {DATA_VOLUME_ARG}= must be {"present once" if sep_stage == "realkeybag" else "absent"}.')
    require(all(v.isdigit() and int(v) in DATA_SLOTS for v in datavol), f'{DATA_VOLUME_ARG}= is outside {DATA_SLOTS}.')
    switches = tuple(w for w in words if w.startswith('plusra1n-') and not w.startswith('plusra1n-varsize=')
                     and not w.startswith(DATA_VOLUME_ARG + '='))
    wanted = SEP_STAGE_ARGS[sep_stage] + ((MODEM_ARG,) if modem else ())
    require(switches == wanted, f'SEP stage {sep_stage!r} / modem {modem!r} needs the switches {wanted}, the boot-args have '
            f'{switches}.')
    require((AKS_FAST_FAIL_ARG in words) == (sep_stage not in AKS_LIVE_STAGES),
            f'SEP stage {sep_stage!r}: {AKS_FAST_FAIL_ARG} must be '
            f'{"absent" if sep_stage in AKS_LIVE_STAGES else "present"}.')


def build_storage17(project: Project, *, replace=False) -> dict:
    """INSTALL_PLAN.md M6: boot iOS 17 from disk1s8. Kernel, devicetree, SEP and iBSS come from the iOS 17 kernel-swap
    bundle built with the current e3 kernel (the same builder the RAM-only iOS 17 tests use); the iBEC gets the
    full-system arguments (rd=disk1s8) plus the iOS 17 iBEC patches; the trust cache is the merged OS + SystemOS + AppOS
    cache plus the first-boot programs' cdhashes. Mac only.

    With --replace, rebuild the iOS 17 kernel first (under the kernel target) with the storage profile — e3 + PMU +
    SN2400 + charging + GPU + GPU shims + display d5d, userland 17, sep-unlock on by default. This guarantees that
    every `build ios17 --replace` on the storage profile tests the current source of the kernel patches; without it,
    step 2 would silently reuse whatever kernel was last built (which is why three boots on 2026-12-07 ran
    pre-lockstate kernels)."""
    import shutil
    import tempfile
    from .install_media17 import media_folder17
    from .sshrd import (apply_ibec_patches, build_kernel_swap_sshrd, check_images, kernel_swap_folder, make_image,
                        receipt, retained_stock_ibec)
    from .core import load_json, publish_replacing
    from .trustcache import merge_trustcaches
    from .img4 import split_image
    other = kernel_project(project)
    from .kernel_touch_17 import require_touch_display
    require_touch_display(STORAGE_DISPLAY, STORAGE_TOUCH)
    if replace:
        from .kernel_ios17 import build_ios17_kernel
        from .console import say
        say(f"Rebuilding iOS 17 kernel under {other.target} with the storage profile "
            "(e3 + pmu + sn2400 + charging + gpu + gpu-shims + display d5d, userland 17, sep-unlock + acm-nowait on"
            f"{', touch ' + STORAGE_TOUCH if STORAGE_TOUCH else ''})…", 'info')
        build_ios17_kernel(other, userland='17', pcie='e3', pmu=True, sn2400=True, charging=True,
                           gpu=True, gpu_shims=True, display=STORAGE_DISPLAY, touch=STORAGE_TOUCH,
                           h6r=STORAGE_SEP is not None, modem=STORAGE_MODEM is not None,
                           data_rw=STORAGE_SEP == 'realkeybag')
    kstage = other.stage('kernel')
    require(kstage.get('userland') == '17', 'The iOS 17 kernel must be built with --userland 17.')
    require((kstage.get('pcie') or {}).get('variant') == 'e3',
            'The storage boot needs an e3 kernel (H6: every APFS container read-only). Build it with --pcie e3 first.')
    require(kstage.get('rootful') and len((kstage.get('rootful') or {}).get('sites') or []) == 3,
            'The storage boot needs the e3 rootful (sealed-root) patch. Rebuild the kernel with --pcie e3.')
    # F1 overnight: without the framebuffer ladder the phone stayed blank and the stop was unreadable.
    # e3 builds now auto-enable it; refuse an older kernel that was built without it.
    require(len((kstage.get('acm_nowait') or {}).get('sites') or []) == 4,
            'The storage boot needs the e3 ACM-NOWAIT patch (SEP endpoint checked once, not waited for forever). '
            'Rebuild the kernel with --pcie e3 (without --no-acm-nowait).')
    # 78 section 13: ACM-NOWAIT without ACM-SCRD-RETRY latches a failed SEP init, and every ACM command then fails.
    require(len((kstage.get('acm_scrd') or {}).get('sites') or []) == 1,
            'The storage boot needs the e3 ACM-SCRD-RETRY patch with ACM-NOWAIT (a failed SEP init must be retried, '
            'not latched). Rebuild with build ios17 --replace.')
    # 78 section 26: without ACM-V0 the 15.8.8 SEP refuses every ACM command (v1 request header it does not know).
    require(len((kstage.get('acm_v0') or {}).get('sites') or []) == 2,
            'The storage boot needs the e3 ACM-V0 patch (SEP commands in the 15.8.8 format). Rebuild with build ios17 '
            '--replace.')
    require(kstage.get('fb_marker') and (kstage.get('fb_marker') or {}).get('panic_text'),
            'The storage boot needs an e3 kernel with --fb-ladder (panic text + checkpoint bands). '
            'Rebuild with --pcie e3 (fb-ladder is enabled automatically for e3).')
    # F1 (2026-12-06): a kernel without the KPP monitor trailer is refused by iBEC (blank, back to Recovery).
    require(kstage.get('trailer') == 'monitor16',
            f"The storage boot needs the kernel built with --trailer monitor16 (this one: {kstage.get('trailer')!r}); "
            'iBEC refuses an lzss kernel without it. Rebuild with --pcie e3 (monitor16 is now automatic for e3).')
    # 28-gpudisp (2026-12-07, UNPROVEN on the storage boot): the UI needs the A9 GPU and display kernel stacks that passed
    # RAM-only (GPU metaltest 30/0; display d5b: AppleMobileADBE0 on disp0, splash swap, AppleARMBacklight). 27-bbd (no GPU,
    # no display) left disp0 and sgx without drivers and SpringBoard in a SIGABRT loop. Kernel only; the A9 Metal userland
    # is NOT installed on disk1s8 by this change.
    require((kstage.get('gpu') or {}).get('shims') and (kstage.get('display') or {}).get('variant') == STORAGE_DISPLAY,
            f'The storage boot needs the GPU + display kernel: rebuild with --pcie e3 --gpu --gpu-shims --display '
            f'{STORAGE_DISPLAY} (this one: gpu={bool(kstage.get("gpu"))}, '
            f'display={(kstage.get("display") or {}).get("variant")!r}).')
    # 56-touch-plan.md: the kernel's touch variant must be exactly STORAGE_TOUCH (None = no touch personality), so a
    # touch kernel built by hand never rides in a normal storage boot and a touch boot never runs without it.
    require((kstage.get('touch') or {}).get('variant') == STORAGE_TOUCH,
            f'The storage boot expects touch {STORAGE_TOUCH!r} but the kernel carries '
            f'{(kstage.get("touch") or {}).get("variant")!r}: rebuild with build ios17 --replace.')
    installed = other.read_state()['stages'].get('install17-patches')
    require(installed is not None, "iOS 17 is not installed with its first-boot changes yet ('install17 all').")
    require_sep_stage_kernel(kstage, STORAGE_SEP)
    # This engine's launchd runs plusra1n-sep (data-protection) and plusra1n-keybag (keybag) on EVERY storage boot (they
    # do nothing without their boot-args), so once it is installed both programs must be: launchd spawning a missing
    # program in a RequireSuccess boot task must never happen, SEP stage or not.
    programs = installed.get('cdhashes') or {}
    if STORAGE_SEP or 'plusra1n-sep' in programs or 'plusra1n-keybag' in programs:
        require('plusra1n-sep' in programs and 'plusra1n-keybag' in programs,
                'The installed launchd runs plusra1n-sep and plusra1n-keybag as boot tasks, but disk1s8 does not have '
                'both: run install17 patches.')
    if STORAGE_SEP:   # plusra1n-sep's pinned files must be on disk1s8 too (install17 patches with this engine)
        require(len(installed.get('sep_files') or {}) == 2,
                'The SEP stage needs the sepOS + gigalocker copies on disk1s8: run install17 patches.')
    # 78-baseband-plan.md: a launchd that runs plusra1n-bbfs (finish-obliteration) needs the program on disk1s8; the
    # modem stage also needs its file-system copy there and the iOS 17 modem firmware held aside.
    if STORAGE_MODEM or 'plusra1n-bbfs' in programs:
        require('plusra1n-bbfs' in programs, 'The installed launchd runs plusra1n-bbfs, but disk1s8 does not have it: run '
                'install17 patches.')
    if STORAGE_MODEM:
        require_modem_install(other, installed)
    swap = kernel_swap_folder(project, other.target)
    # Reuse the kernel-swap bundle only if it has this kernel AND today's devicetree patch list (a profile change such as
    # NOSLEEP-1 leaves the kernel hash unchanged, so the hash alone would keep a stale devicetree).
    wanted_dt = enabled_swap_devicetree_patches(other, kstage, STORAGE_SEP)
    swap_ok = (swap.is_dir() and load_json(swap / 'receipt.json').get('kernel_raw_sha256') == kstage['raw_sha256']
               and load_json(swap / 'receipt.json').get('devicetree_patches', []) == wanted_dt
               and load_json(swap / 'receipt.json').get('sep_stage') == STORAGE_SEP)
    if not swap_ok:
        build_kernel_swap_sshrd(project, other.target, replace=True, allow_touch=STORAGE_TOUCH, sep_stage=STORAGE_SEP)
    source = check_images(swap)
    require_sep_stage_devicetree(source.get('devicetree_patches', []), STORAGE_SEP)
    require_modem_stage(kstage, source.get('devicetree_patches', []), STORAGE_MODEM)
    # 2026-12-09 (boots 51-53): the storage boot idle-slept ~7-8 min in and never woke; sleep must stay off (REHOST.md P1-P4).
    require(NOSLEEP_PATCH in source.get('devicetree_patches', []),
            f'The storage boot needs the devicetree patch {NOSLEEP_PATCH} (/defaults sleep-disabled): without it the phone '
            'idle-sleeps and never wakes. Enable it in devicetree-patches.json and rebuild.')
    from .kernel_touch_17 import require_chestnut_in_bundle
    require_chestnut_in_bundle(STORAGE_TOUCH, source.get('devicetree_patches', []), 'The kernel-swap bundle')
    identity = project.stage('device')['identity']
    _, ticket = split_image((swap / 'sep.img4').read_bytes())
    arguments = storage_boot_args(project, STORAGE_SEP, STORAGE_MODEM,
                                  data_volume_slot(project) if STORAGE_SEP == 'realkeybag' else None)
    require_sep_stage_args(arguments, STORAGE_SEP, STORAGE_MODEM)
    destination = project.output / OUTPUT
    if destination.exists():
        require(replace, f'Output already exists: {destination}. Use --replace to rebuild.')
    parent = project.work / 'build'
    parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='ios17-storage-', dir=parent))
    images = work / 'images'
    images.mkdir()
    try:
        ibec = work / 'iBEC.disk1s8'
        project.run([project.tool('iBoot64Patcher'), stock_ibec(project), ibec, '-b', arguments, '-n'])
        spec = load_json(other.target_dir / 'ibec-patches.json')
        ibec.write_bytes(apply_ibec_patches(ibec.read_bytes(), spec['patches']))
        # Read back: the exact boot-args (with the CPU speed pin, if any) are in the patched iBEC once, NUL-terminated.
        effective = effective_ibec_args(arguments, spec['patches']).encode()
        patched = ibec.read_bytes()
        require(patched.count(effective + b'\0') == 1,
                'The patched iBEC does not hold the expected boot-args string exactly once; refusing to build.')
        require(pin_in(effective.decode()) == cpu_fixed_mhz(arguments), 'CPU speed pin changed in the iBEC.')
        make_image(project, ibec, images / 'iBEC.img4', ticket, 'ibec', raw=True)
        for name in ('iBSS.img4', 'devicetree.img4', 'sep.img4', 'kernelcache.img4'):
            shutil.copyfile(swap / name, images / name)
        from .kernel_ios17 import require_monitor_trailer
        require_monitor_trailer((images / 'kernelcache.img4').read_bytes(), 'The storage-boot kernelcache.img4')
        # A9 Metal user driver (install17 gpu): AGXMetalA9 + libagxshim, only while it is recorded as installed.
        from .agx_userland17 import installed_cdhashes
        gpu_userland = installed_cdhashes(other)
        # Research test programs (storage-test-cdhashes.json, each opt-in): trusted in this RAM trust cache only; the
        # programs themselves are copied into the RAM /private/var over SSH, never onto disk1s8.
        storage_tests = storage_test_cdhashes(other)
        # Re-signed system binaries on disk1s8 (install17 prox: backboardd proximity patch), only while recorded installed.
        from .system_patches import installed_cdhashes as patched_cdhashes
        system_patches = patched_cdhashes(other)
        extra = [{'id': name, 'cdhash': cdhash, 'hash_type': 2, 'flags': 0, 'category': 0}
                 for name, cdhash in {**installed['cdhashes'], **gpu_userland, **system_patches, **storage_tests}.items()]
        merged, report = merge_trustcaches([(media_folder17(other) / 'trustcache-merged.bin').read_bytes()], extra,
                                           version=2)
        tc = work / 'trustcache.bin'
        tc.write_bytes(merged)
        make_image(project, tc, images / 'trustcache.img4', ticket, 'rtsc', raw=True)
        (images / 'build.im4m').unlink(missing_ok=True)
        record = receipt(project, images, STAGE, ticket, identity,
                         {'version': other.profile['target']['version'], 'build': other.profile['target']['build'],
                          'boot_args': arguments, 'root_volume': '/dev/disk1s8',
                          'cpu_fixed_mhz': cpu_fixed_mhz(arguments),
                          'kernel_raw_sha256': kstage['raw_sha256'], 'pcie': 'e3',
                          'touch': (kstage.get('touch') or {}).get('variant'),
                          'agx_userland': sorted(gpu_userland),
                          'system_patches': sorted(system_patches),
                          'storage_tests': sorted(storage_tests),
                          'launchd_cache_cdhash': installed['cdhashes'].get('launchd-cache'),
                          'trustcache': {'entries': report['entries'], 'size': report['size'], 'added': report['added']},
                          'ibec_patches': [p['id'] for p in spec['patches']],
                          'devicetree_patches': source.get('devicetree_patches', []),
                          'sep_stage': STORAGE_SEP, 'h6r': bool((kstage.get('h6r') or {}).get('sites')),
                          'modem': STORAGE_MODEM,
                          'research_unverified': True})
        check_images(images)
        publish_replacing(images, destination)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    project.record('build-ios17', {'folder': str(destination), 'receipt': record})
    from .console import say
    say(f"iOS 17 storage-boot bundle built: disk1s8, e3 kernel {kstage['raw_sha256'][:12]}, trust cache "
        f"{report['entries']} entries. RESEARCH, never booted.", 'success')
    return record


# Each row: (module to import to detect the patch in the engine, record key the build writes into the kernel stage,
# short human description). When any module can be imported but its record key is missing or empty in the kernel
# stage, the kernel on disk predates that patch and needs to be rebuilt before the next boot.
STORAGE_KERNEL_PATCH_CHECKS = [
    ('plusra1n.kernel_lockstate_17', 'lockstate', 'SEP-less device-lock-state override (force Unlocked)'),
    ('plusra1n.kernel_acmnowait_17', 'acm_nowait', 'SEP-less ACM endpoint check (no forever wait)'),
    ('plusra1n.kernel_acmscrd_17', 'acm_scrd', 'ACM SCRD init retried, not latched (ACM-SCRD-RETRY)'),
    ('plusra1n.kernel_acmv0_17', 'acm_v0', 'ACM commands in the 15.8.8 SEP format (ACM-V0)'),
]


def _rebuild_if_kernel_is_stale(project: Project) -> None:
    """If the recorded kernel stage is missing any patch the current engine ships, rebuild the storage boot first.
    Avoids running step 2 on a stale kernel after a mid-session code sync (the app's prepare cache would otherwise
    skip the rebuild). No-op when everything is fresh."""
    import importlib
    from .console import say
    other = kernel_project(project)
    try:
        kstage = other.read_state().get('stages', {}).get('kernel', {})
    except Exception:
        kstage = {}
    stale = []
    for module_name, record_key, description in STORAGE_KERNEL_PATCH_CHECKS:
        try:
            importlib.import_module(module_name)
        except ImportError:
            continue        # the engine does not ship this patch, nothing to check
        rec = kstage.get(record_key)
        has_record = isinstance(rec, dict) and rec.get('sites')
        if not has_record:
            stale.append(description)
    if not stale:
        return
    say(f"Stale kernel detected: missing {'; '.join(stale)}. Rebuilding iOS 17 storage boot first "
        "(~1 minute) — safe to repeat.", 'info')
    build_storage17(project, replace=True)


def require_cache_trusted(record: dict, patches: dict) -> None:
    """The bundle's trust cache must hold the cdhash of the launchd service cache install17 patches put on disk1s8
    (none for the stock cache). launchd_cache_loader refuses a cache whose signature is not trusted, and launchd needs
    every system service from the cache ("system services must be in cache")."""
    on_disk = (patches.get('cdhashes') or {}).get('launchd-cache')
    in_bundle = record.get('launchd_cache_cdhash')
    require(on_disk == in_bundle,
            'The storage-boot trust cache does not match the launchd service cache on disk1s8 '
            f'(bundle: {in_bundle or "stock"}; disk: {on_disk or "stock"}). Rebuild it with build ios17 --replace.')


EARLY_LOG_PATTERN = r'multitouch|N1SPI|HBPP|LYING|LDOEnable|setLDO|bootload'
MSGBUF_BYTES = 1 << 20       # kern.msgbuf after the early capture (XNU's limit is 1 MiB); the default buffer is small


def capture_boot_kernel_log(project: Project, port: int) -> dict:
    """Right after SSH first answers: save the kernel message buffer to the Mac before boot-time driver lines (touch
    bring-up) scroll out, then raise kern.msgbuf so later lines are kept. The d5d kernel has no msgbuf boot-arg (its only
    'msgbuf' is the kern.msgbuf sysctl leaf, a writable int), so this is the earliest RAM-only capture. Writes only the
    log helper into the RAM /private/var (phone_console.push_script). Best effort: never fails the boot."""
    from .console import say
    from .phone_console import helper_binary, push_script
    from .ios17_tests import Phone, runs_dir, stamp
    import re
    result = {'saved': None, 'lines': 0, 'touch_lines': 0, 'msgbuf': None}
    try:
        phone = Phone(project, port)
        with open(helper_binary(project), 'rb') as helper:
            pushed = subprocess.run(phone.base() + [push_script()], stdin=helper, capture_output=True, text=True,
                                    errors='replace', timeout=60, env=phone.env()).stdout
        found = re.search(r'PUSHED (\S+)', pushed)
        if not found:
            say('Early kernel log: could not copy the log helper (skipped).', 'warning')
            return result
        rc, text = phone.sh(found.group(1) + ' 2>/dev/null', 60)
        path = runs_dir(project) / f'boot17-early-dmesg-{stamp()}.txt'
        path.write_text(text)
        touch = [line for line in text.splitlines() if re.search(EARLY_LOG_PATTERN, line, re.I)]
        result.update(saved=path.name, lines=len(text.splitlines()), touch_lines=len(touch))
        rc, answer = phone.sh(f'sysctl -w kern.msgbuf={MSGBUF_BYTES} 2>&1; sysctl -n kern.msgbuf', 20)
        result['msgbuf'] = answer.strip().splitlines()[-1] if answer.strip() else None
        say(f'Early kernel log saved ({result["lines"]} lines, {len(touch)} touch/power lines): {path.name}; '
            f'kern.msgbuf now {result["msgbuf"]}.', 'info')
        for line in touch[:12]:
            say('  ' + line.strip()[:200], 'info')
    except Exception as exc:  # noqa: BLE001 - diagnostics only; the boot already succeeded
        say(f'Early kernel log not captured ({exc.__class__.__name__}: {str(exc)[:120]}).', 'warning')
    return result


def boot_storage17(project: Project, *, port=2222, plan=False, wait_ssh=True):
    """Boot the installed iOS 17 from disk1s8 (SEP-less first boot: RAM /var, Data never mounted, APFS read-only).

    Before reading the storage-boot bundle, rebuild it if the kernel on disk is missing a patch the current engine
    would apply. Needed because the app caches 'already prepared' per session and skips step 2's prepare after the
    first boot — so when the user syncs a code change mid-session, `boot ios17` runs with a stale kernel. The check
    below is the thing that stops that: for any patch the engine advertises, require a matching stage record.
    Extending it: when a new patch lands, add its module->record key below so stale kernels get rebuilt once."""
    from .confirm import confirm_action
    from .console import say
    from .device import query_device
    from .sshrd import a9_boot_sequence, check_images, forward, run_boot_steps, wait_for_ssh
    from .kernel_ios17 import require_monitor_trailer
    from .usb_timeline import UsbTimeline, label
    if not plan:
        _rebuild_if_kernel_is_stale(project)
    folder = Path(project.stage('build-ios17')['folder'])
    record = check_images(folder)
    # Checked on the bytes that will be sent, so a bundle built before this guard (F1's) is refused too.
    require_monitor_trailer((folder / 'kernelcache.img4').read_bytes(), f'{folder.name}/kernelcache.img4')
    require(record['stage'] == STAGE, 'Not an iOS 17 storage-boot bundle.')
    # 77-sep-storage-plan.md: the bundle's SEP stage is the one the engine is set to, and its kernel, devicetree and
    # boot-args agree with it (a SEP bundle never boots by accident after STORAGE_SEP went back to None).
    require(record.get('sep_stage') == STORAGE_SEP,
            f"This storage bundle is SEP stage {record.get('sep_stage')!r}; the engine is set to {STORAGE_SEP!r}. "
            'Rebuild it: build ios17 --replace.')
    require(record.get('modem') == STORAGE_MODEM,
            f"This storage bundle is modem stage {record.get('modem')!r}; the engine is set to {STORAGE_MODEM!r}. "
            'Rebuild it: build ios17 --replace.')
    require_sep_stage_args(record.get('boot_args') or '', STORAGE_SEP, STORAGE_MODEM)
    require_sep_stage_devicetree(record.get('devicetree_patches', []), STORAGE_SEP)
    require(bool(record.get('h6r')) == (STORAGE_SEP is not None), 'The bundle receipt and the SEP stage disagree on H6R.')
    require(NOSLEEP_PATCH in record.get('devicetree_patches', []),
            f'This storage bundle was built without {NOSLEEP_PATCH}: the phone would idle-sleep and never wake '
            '(boots 51-53). Rebuild it: build ios17 --replace.')
    other = kernel_project(project)
    # 56-touch-plan.md: the bundle's touch variant is checked at boot too (a cached touch bundle must never boot after
    # STORAGE_TOUCH went back to None), and the bundle must carry the kernel recorded now (no stale kernel rides along).
    from .kernel_touch_17 import recorded_touch, require_chestnut_in_bundle, require_touch_allowed, touch_confirmation
    touch = recorded_touch(other, record, 'kernel_raw_sha256')
    require_touch_allowed(touch, STORAGE_TOUCH, 'This storage bundle')
    # 61-touch-stage0.md 0d: a powered touch kernel boots only with the Chestnut devicetree patch (options 03 -> 00).
    require_chestnut_in_bundle(touch, record.get('devicetree_patches', []), 'This storage bundle')
    require_sep_stage_kernel(other.stage('kernel'), STORAGE_SEP)
    require_modem_stage(other.stage('kernel'), record.get('devicetree_patches', []), STORAGE_MODEM)
    if STORAGE_MODEM:
        require_modem_install(other, other.read_state()['stages'].get('install17-patches') or {})
    require(record.get('kernel_raw_sha256') == other.stage('kernel')['raw_sha256'],
            f"This storage bundle carries kernel {str(record.get('kernel_raw_sha256'))[:12]}, but the recorded iOS 17 "
            f"kernel is {other.stage('kernel')['raw_sha256'][:12]}. Rebuild it: build ios17 --replace.")
    installed = other.read_state()['stages'].get('install17-rootfs')
    require(installed is not None, 'iOS 17 is not installed on this phone (install17 rootfs).')
    # The trust cache must match the A9 Metal user driver on disk1s8 (install17 gpu / gpu-remove): a bundle built before
    # the install would leave AGXMetalA9 untrusted (no Metal device, no change seen), one built before a removal trusts
    # files that are gone.
    from .agx_userland17 import installed_cdhashes
    require(sorted(record.get('agx_userland') or []) == sorted(installed_cdhashes(other)),
            'The storage-boot trust cache does not match the A9 Metal user driver recorded on disk1s8 '
            f"(bundle: {sorted(record.get('agx_userland') or []) or 'none'}; disk: {sorted(installed_cdhashes(other)) or 'none'}). "
            'Rebuild it with build ios17 --replace.')
    # Same for re-signed system binaries (install17 prox / prox-restore): an untrusted ad hoc backboardd would not start
    # (launchd: unexpected exec of non-platform binary), so the bundle must match what is recorded on disk1s8.
    from .system_patches import installed_cdhashes as patched_cdhashes
    require(sorted(record.get('system_patches') or []) == sorted(patched_cdhashes(other)),
            'The storage-boot trust cache does not match the patched system binaries recorded on disk1s8 '
            f"(bundle: {sorted(record.get('system_patches') or []) or 'none'}; disk: {sorted(patched_cdhashes(other)) or 'none'}). "
            'Rebuild it with build ios17 --replace.')
    require_cache_trusted(record, other.read_state()['stages'].get('install17-patches') or {})
    # 70-cpu-pin-plan.md: the recorded pin is re-checked against the allowed table states before anything is sent.
    pin = cpu_fixed_mhz(record.get('boot_args') or '')
    require(pin == record.get('cpu_fixed_mhz'), 'The bundle receipt and its boot-args disagree on the CPU speed pin.')
    require(pin is None or project.profile['device']['cpid'] == '0x8000',
            'The CPU speed pin was traced on the Samsung S8000 (cpid 0x8000) table only.')
    cpid = project.profile['device']['cpid']
    steps = [(kind, value) for kind, value in a9_boot_sequence(folder, folder, cpid, sep=True, ramdisk=False)]
    say('iOS 17 storage boot plan (disk1s8, e3 kernel: APFS read-only, RAM /var, no Data, '
        + {None: 'no SEP start', 'sep': 'SEP started with RAM xART (H6R), AKS still fast-fail',
           'keybag': 'SEP + RAM no-passcode system keybag',
           'realkeybag': 'SEP + REAL persistent keybag (Route 1: internal container read-write, effaceable returns)',
           }[STORAGE_SEP] + '):', 'title')
    for number, (kind, value) in enumerate(steps, 1):
        say(f'  {number:2}. {kind} {value if kind != "send" else Path(value).name}', 'info')
    if pin:
        say(f'CPU speed pinned at {pin} MHz ({CPU_FIXED_FREQ_ARG}); no CLPC, so heat and drain are watched by hand.',
            'warning')
    if plan:
        say('Plan only: nothing was sent to the phone.', 'success')
        return steps
    confirm_action('Boot iOS 17 from the phone\'s storage (disk1s8). Its kernel keeps every APFS container read-only and '
                   'never mounts Data; the first boot is text-only with SSH. A panic stays on screen.', 'BOOT IOS17')
    if STORAGE_SEP:
        confirm_action('This boot starts the phone\'s own Secure Enclave (plusra1n-sep, data-protection boot task) with xART '
                       'served from a 32 MiB RAM disk holding a copy of the verified backup; the real xART is never mounted '
                       'and nothing is written outside RAM.'
                       + (' AKS talks to the running SEP and plusra1n-keybag creates a fresh no-passcode system keybag in '
                          'RAM /private/var (no-effaceable-storage set; Effaceable stays held).' if STORAGE_SEP == 'keybag'
                          else ' AKS talks to the running SEP and plusra1n-keybag creates a REAL persistent system keybag '
                          '(Route 1: the internal NVMe container mounts read-write and Effaceable returns; iOS 16 Data '
                          'Protection is exposed).' if STORAGE_SEP == 'realkeybag'
                          else ' AKS keeps failing fast (aks-endpoint=0): no keybag on this boot.'),
                       {'sep': 'START SEP', 'keybag': 'SEP KEYBAG', 'realkeybag': 'SEP REALKEYBAG'}[STORAGE_SEP])
    if STORAGE_MODEM:
        confirm_action('This boot also releases the cellular modem (78-baseband-plan.md): the devicetree and kernel holds '
                       'come off, so AppleBasebandN71 powers the modem through the PMU and AppleBasebandPCI links it on PCIe '
                       'port 2. plusra1n-bbfs serves the modem\'s own file system from RAM (a copy of the Baseband Data '
                       'backup); the real volume is never mounted. iOS 17\'s modem firmware is held aside on disk1s8, so '
                       'nothing can flash the modem. Do not use any Reset in Settings on this boot.', 'START MODEM')
    if touch:
        confirm_action(*touch_confirmation(touch))
    if pin and pin != 396:
        confirm_action(f'The CPU runs pinned at {pin} MHz for this whole boot (more drain and heat; the battery does not '
                       'charge on iOS 17). Stop at the plan\'s first limit: current, temperature, voltage, charge or time.',
                       f'CPU {pin}')
    identity = query_device(project, require_dfu=True)
    require(identity['ECID'] == record['ecid'], 'Boot artifacts were created for another phone.')
    project.run([project.tool('gaster'), 'pwn'], private=True, timeout=90)
    project.run([project.tool('gaster'), 'reset'], private=True)
    run_boot_steps(project, identity['ECID'], steps)
    project.record('boot-ios17', {'commands_sent': True, 'ssh_verified': False})
    say('Boot commands sent. Watch the phone: verbose text should scroll.', 'success')
    if wait_ssh:
        from .core import PortError
        # USB timeline from bootx on (read-only ioreg, 1/s): tells "bootx refused" (Recovery throughout) from "kernel ran,
        # stopped before USB" (off USB) from "kernel + USB up, userspace silent" (normal device, no SSH). An SSH
        # "Connection reset by peer" cannot: the Mac's own iproxy produces it when nothing answers.
        timeline = UsbTimeline(on_change=lambda at, modes: say(f'USB +{at:.0f} s: {label(modes)}', 'info'))
        try:
            with timeline, forward(project, port):
                output = wait_for_ssh(project, port)
                early_log = capture_boot_kernel_log(project, port)
        except PortError as exc:
            # Soft USB-mode probe: after bootx, Recovery should be gone. Logging MODE (or "no-usb") stops us
            # guessing from an unlogged manual check (F1 overnight: "still Recovery" was unverified).
            mode = 'unreachable'
            detail = ''
            try:
                probed = project.run([project.tool('irecovery'), '-q'], private=True, timeout=15)
                detail = (probed.stdout or '').strip()
                for line in detail.splitlines():
                    if line.upper().startswith('MODE:'):
                        mode = line.split(':', 1)[1].strip()
                        break
                else:
                    mode = 'responded-without-MODE'
            except Exception as probe_exc:  # noqa: BLE001 — best-effort diagnostics only
                detail = str(probe_exc)
                mode = f'unreachable ({probe_exc.__class__.__name__})'
            usb = timeline.record()
            project.record('boot-ios17', {'commands_sent': True, 'ssh_verified': False,
                                          'ssh_timeout': True, 'post_boot_usb_mode': mode,
                                          'post_boot_irecovery': detail[-800:], 'usb_timeline': usb})
            say(f'SSH timed out. Post-boot USB mode: {mode}. USB timeline: {usb["verdict"]}. '
                f'iOS-mode USB serials seen: {", ".join(usb["ios_serials"]) or "none"}. '
                f'Read the phone screen (plusra1n-usb lines, fb-ladder bands / held panic text).', 'error')
            raise PortError(f'{exc} Post-boot USB mode: {mode}. USB timeline: {usb["verdict"]}') from exc
        project.record('boot-ios17', {'commands_sent': True, 'ssh_verified': True, 'ssh_banner': output.strip()[-400:],
                                      'usb_timeline': timeline.record(), 'early_kernel_log': early_log})
        say(f'SSH over USB works on iOS 17 from storage: {output.strip()}', 'success')
    return steps
