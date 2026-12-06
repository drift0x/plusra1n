"""iOS 17 first storage boots (INSTALL_PLAN.md W3, F0 / F3-noSEP): the system-volume edits that make iOS 17 start from
disk1s8 without the Secure Enclave and without ever mounting the Data volume.

- launchd's embedded boot-task list (__TEXT,__config) is rewritten in place, same length: the tasks that would mount or
  check the Data volume, start the keybag / data protection, obliterate, write NVRAM or run accessory / software-update
  early-boot steps point at /usr/local/bin/plusra1n-noop (exits 0); `mount-phase-1` points at plusra1n-earlyboot
  (RAM /private/var + SSH on port 22).
- The patched launchd and the two small programs are signed ad hoc; their cdhashes join the merged trust cache.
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
# task -> program (ProgramArguments are replaced by [basename] so nothing is passed through)
F0_TASKS = {
    'mount-phase-1': EARLYBOOT,       # data-volume mount -> RAM /private/var + SSH
    'mount-phase-2': NOOP,
    'keybag': NOOP,
    'data-protection': NOOP,
    'fsck-safe': NOOP,
    'fsck': NOOP,
    'finish-obliteration': NOOP,      # mobile_obliterator: never on these boots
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
    (the plist is re-serialised smaller and padded with an XML comment before </plist>)."""
    plist = plistlib.loads(config)
    boot = plist.get('Boot', {})
    missing = sorted(set(tasks) - set(boot))
    require(not missing, f'launchd has no boot task(s) {missing}; refusing to guess.')
    for name, program in tasks.items():
        task = boot[name]
        require('Block' not in task, f'Boot task {name} is a built-in block, not a program.')
        task['Program'] = program
        task['ProgramArguments'] = [program.rsplit('/', 1)[1]]
    body = plistlib.dumps(plist, fmt=plistlib.FMT_XML)
    body = re.sub(rb'\n\s*', b'', body)                   # compact: launchd's parser ignores whitespace between tags
    end = b'</plist>'
    require(body.endswith(end), 'Unexpected plist serialisation.')
    pad = len(config) - len(body) - len('<!---->')
    require(pad >= 0, 'The patched boot-task list does not fit in launchd\'s __config section.')
    out = body[:-len(end)] + b'<!--' + b' ' * pad + b'-->' + end
    require(len(out) == len(config), 'Patched config length mismatch.')
    check = plistlib.loads(out)
    for name, program in tasks.items():
        require(check['Boot'][name]['Program'] == program, f'Patch of {name} did not round-trip.')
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


def build_programs(project: Project, out: Path) -> dict:
    """Compile and sign plusra1n-noop and plusra1n-earlyboot for iOS (tools/ios17-boot). Returns {name: (path, cdhash)}."""
    source = project.root / 'tools/ios17-boot'
    sdk = subprocess.run(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], capture_output=True, text=True).stdout.strip()
    require(bool(sdk), 'The iOS SDK (Xcode) is needed to build the iOS 17 boot programs.')
    out.mkdir(parents=True, exist_ok=True)
    built = {}
    for name in ('plusra1n-noop', 'plusra1n-earlyboot'):
        binary = out / name
        project.run(['xcrun', '--sdk', 'iphoneos', 'clang', '-arch', 'arm64', '-miphoneos-version-min=17.0', '-Os',
                     '-isysroot', sdk, '-o', binary, source / f'{name}.c'], timeout=300)
        built[name] = (binary, sign(project, binary, f'com.plusra1n.{name}', source / 'entitlements.plist'))
    return built


def build_launchd(project: Project, original: Path, out: Path) -> tuple:
    """The system's launchd with the F0 boot-task list, signed ad hoc with its own entitlements. Returns (path, cdhash)."""
    out.mkdir(parents=True, exist_ok=True)
    patched = out / 'launchd'
    patched.write_bytes(patch_launchd(original.read_bytes()))
    patched.chmod(0o755)
    return patched, sign(project, patched, 'com.apple.xpc.launchd', preserve=True)
