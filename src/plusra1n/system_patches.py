"""Small, reviewed binary patches to the installed target system (research, n66).

backboardd-proximity (2026-11-30, PORTING_NOTES "backboardd crash ROOT CAUSE"): on the iPhone 6s Plus the proximity
sensor is part of the touch controller. Its HID service advertises proximity (usage 0xFF00/8) but, being plugin-backed,
can never expose the `Placement` property that iOS 16 expects from a discrete prox sensor. backboardd's proximity
instantiate block then returns nil, and -applyUIMode: sent to that empty slot aborts backboardd in a loop (blank
screen). The patch NOPs the two branches that send "no Placement" / "Placement != 1" to the nil path, so a proximity
wrapper is created as for a top-placed sensor.

  - iOS 16.1  (20B82):  block ~0x100043680; NOP at file 0x436c4 (cbz) and 0x436d4 (b.ne)
  - iOS 16.7.16 (20H392): block ~0x100047134; NOP at file 0x47178 (cbz) and 0x47188 (b.ne)
    (same instruction words; only the file offsets moved)
  - iOS 17.7.11 (21H461): block ~0x10005972c; NOP at file 0x59770 (cbz) and 0x59780 (b.ne), both to the same nil tail
    0x100059864 (67-touch-t4f-plan.md: instruction-for-instruction the same block; iOS 17 also sends
    updateCharacteristics: to every wrapper, so the nil slot crashes there too). On the iOS 17 storage boot the
    re-signed file must be in the RAM trust cache: install17 `prox` records its cdhash (installed_cdhashes), build ios17
    adds it, and boot ios17 refuses a bundle that does not match (boot17).

virtualaudio-haptics (2026-11-30, PORTING_NOTES "Taptic Engine"): no vibration. The HAL plug-in VirtualAudio maps the
MGGetProductType code to a product enum and switches on it to build the actuator settings. iOS 16 dropped the case for
the 6s Plus (MG product 0x0f16befd → enum 104), so it throws "Invalid Product Type" and mediaserverd discards the
Actuator device. The patch redirects jump-table entry 104 onto a shared actuator-settings case that still exists.

  - iOS 16.1  (20B82): halfword table @ 0x4f429c, base 0x33f948; word @ 0x4f436c 0x01960196 → 0x0196015f
    (entry 104: throw 0x196 → actuator case 0x15f / 0x33fec4, formerly shared with enum 106)
  - iOS 16.7.16 (20H392): byte table @ 0x499250, base 0x2fdbe0; word @ 0x4992b8 0x7f7f7f7f → 0x7f7f7f00
    (entry 104: throw 0x7f → shared actuator case 0x00 / 0x2fdbe0; enum 106 also throws in this build)

telephony-modem-vendor (2026-12-11, docs/ios17-logs/78-baseband-plan.md M6): CommCenter loads its modem driver
library from TelephonyRadiosGetRadioVendor() (libTelephonyUtilDynamic, in the iOS 17 shared cache). That value comes
from a product table keyed on MobileGestalt HWModelStr; 21H461's table has no N66/N71 (iPhone 6s / 6s Plus), so the
"no match" path stores product 0, radio 0, vendor 0 and CommCenter loads no driver (kNoBaseband; no IMEI, no
activation). The Mav13-era models in the table (J72a, J72t-68, J99, J128) are radio 1, which iOS 17 no longer supports:
the Qualcomm factory's signal-strength driver exists only for radio >= 2 (78 M7), so a radio-1 profile crashes
CommCenter in SignalStrengthController. The patch makes ONLY the no-match path branch to the table's own J72 product-73
entry (product 73, radio 2, vendor 1) instead of storing zeros. ProductType, serial and IMEI are untouched.

  - iOS 17.7.11 (21H461): dyld_shared_cache_arm64.07 (code mapping VA 0x1948b4000 = file offset 0): the first word of
    the no-match path, adrp x9 at 0x1961187ac (file 0x18647ac), becomes b 0x1961188e0 (product-73 handler). The
    cache file is not code-signed by codesign: its embedded SHA-256 CodeDirectory (16 KiB pages) gets the one changed
    page hash rewritten, every page is re-verified, and the new cdhash goes into the storage-boot trust cache (the
    original is trusted by cdhash in the system cryptex trust cache; the main cache lists .07 only by its unchanged
    header UUID).

The patched binary is re-signed ad hoc on the Mac with Apple's own codesign, matching the original signature shape
(identifier, original entitlements if any, 4 KB code pages, adhoc flag). Install keeps the original beside it
(<file>.plusra1n-orig) and `restore` puts it back.
"""

from __future__ import annotations

import hashlib
import plistlib
import shlex
import struct
import subprocess
import tempfile
from pathlib import Path

from .confirm import confirm_action
from .console import say
from .core import PortError, Project, require

NOP = 0xd503201f

# Per-build patch specs. 20B82 entries are the original pins; 20H392 is the 16.7.16 port.
PATCHES_BY_BUILD = {
    '20B82': {
        'backboardd-proximity': {
            'path': 'usr/libexec/backboardd',
            'identifier': 'com.apple.backboardd',
            'original_sha256': '636a605a903541a09908d53ba0cf10770b88893ab61394e620e64d5729a56245',
            'edits': [(0x436c4, 0xb40007a0, NOP),    # cbz x0, … (Placement missing)
                      (0x436d4, 0x54000721, NOP)],   # b.ne …      (Placement != 1)
            'restart': 'backboardd',
        },
        'virtualaudio-haptics': {
            'path': 'Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin/VirtualAudio',
            'identifier': 'com.apple.audio.CoreAudio.VirtualAudio',
            'original_sha256': 'de3455faeecf315b5a9f28128e4e1324ea660d12f50969ca4b517c2bd70fb7a6',
            # jump table at 0x4f429c (halfword offsets from 0x33f948): entry 104 0x196 (throw) -> 0x15f (0x33fec4)
            'edits': [(0x4f436c, 0x01960196, 0x0196015f)],
            'restart': 'mediaserverd',
        },
    },
    '20H392': {
        'backboardd-proximity': {
            'path': 'usr/libexec/backboardd',
            'identifier': 'com.apple.backboardd',
            'original_sha256': '7aa6f8bf5ea2c3634fb8c8916a4e9c3c84508de78eccf57ca65c1ae4f676267c',
            'edits': [(0x47178, 0xb40007a0, NOP),    # cbz x0, 0x10004726c
                      (0x47188, 0x54000721, NOP)],   # b.ne 0x10004726c
            'restart': 'backboardd',
        },
        'virtualaudio-haptics': {
            'path': 'Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin/VirtualAudio',
            'identifier': 'com.apple.audio.CoreAudio.VirtualAudio',
            'original_sha256': '9a0ad6191f3d61ab148810895520b41f23dcaf5ecac0541e2406d8e82f3eb8ff',
            # byte table at 0x499250 (offsets from 0x2fdbe0). On 20H392 MG 0x0f16befd (6s Plus) and 0x931d6b2f map to
            # enum 108 (not 104 as on 20B82), whose entry is 0x7f (throw @ 0x2fdddc). Its 15.8.8 sibling pair
            # (0x7c0dba68/0x80e7df83) is enum 110 = 0x69 -> 0x2fdd84 -> 0x2fdeb8, the same psV0/psI0 'tlfd' actuator
            # setup the 20B82 patch uses. Word 0x4992bc = entries 108..111.
            'edits': [(0x4992bc, 0x7f697f7f, 0x7f697f69)],
            'restart': 'mediaserverd',
        },
    },
    '21H461': {
        'backboardd-proximity': {
            'path': 'usr/libexec/backboardd',
            'identifier': 'com.apple.backboardd',
            'original_sha256': '6e362a46a2b46eb2741ecc6fcb50ffecb2fbc299641159045475361e62b34634',
            'edits': [(0x59770, 0xb40007a0, NOP),    # cbz x0, 0x100059864 (Placement missing)
                      (0x59780, 0x54000721, NOP)],   # b.ne 0x100059864    (Placement != 1)
            'restart': 'backboardd',
        },
        'mobileactivationd-internal': {
            'path': 'usr/libexec/mobileactivationd',
            'identifier': 'com.apple.mobileactivationd',
            'original_sha256': '9eccf095b345afd5a324938c1d7a4583f91b1080da20bb765883bc277da535b4',
            # -[DeviceType is_internal_build] (0x1000160fc): ldrb w0,[x0,#0x14] -> movz w0,#0, so the method always
            # returns false (78-baseband-plan.md 40-41: our CSR-disabled boot makes os_variant report internal, which
            # pushes activation onto QA certs the device lacks -> -42052). Original kept; experiment.
            'edits': [(0x160fc, 0x39405000, 0x52800000)],
            'restart': 'mobileactivationd',
        },
        'mobileactivationd-hactivate': {
            'path': 'usr/libexec/mobileactivationd',
            'identifier': 'com.apple.mobileactivationd',
            'original_sha256': '9eccf095b345afd5a324938c1d7a4583f91b1080da20bb765883bc277da535b4',
            # -[DeviceType should_hactivate] (0x1000160f4): ldrb w0,[x0,#0x13] -> movz w0,#1, so it returns true and
            # _dealwith_activation takes Apple's hactivation short-circuit (writes the activation state, skips the
            # record load; 78-baseband-plan.md 43). LOCAL activation bypass, not real activation. is_internal_build is
            # left stock here (true on our CSR-disabled boot), in case the '(not supported)' guard wants internal.
            'edits': [(0x160f4, 0x39404c00, 0x52800020)],
            'restart': 'mobileactivationd',
        },
        'telephony-modem-vendor': {
            'kind': 'dyld-cache',
            'source': 'cryptex-system',
            'path': 'System/Library/Caches/com.apple.dyld/dyld_shared_cache_arm64.07',
            'original_sha256': 'f76a51ec092995f08e167c773adec916a09aa91ee879fa387e7bfe96dc2d0f5a',
            # no-match path of the radio product table: adrp x9 at 0x1961187ac -> b 0x1961188e0, the table's J72
            # product-73 handler (product 73, radio 2, vendor 1; radio 2 -> QMISignalStrengthCommandDriver, 78 M7).
            # Replaces the first (2026-12-11 12:39) five-word radio-1 edit, which crashed CommCenter.
            'edits': [(0x18647ac, 0xf02f4ea9, 0x1400004d)],
        },
    },
}
# install17 commands per patch (the message shown when an install or restore did not finish).
COMMANDS = {'backboardd-proximity': ('install17 prox', 'install17 prox-restore'),
            'telephony-modem-vendor': ('install17 modem-vendor', 'install17 modem-vendor-restore'),
            'mobileactivationd-internal': ('install17 activation-internal-patch',
                                           'install17 activation-internal-patch-restore'),
            'mobileactivationd-hactivate': ('install17 activation-hactivate', 'install17 activation-hactivate-restore')}

# Back-compat for tests/imports that still read PATCHES (always the 20B82 pins).
PATCHES = PATCHES_BY_BUILD['20B82']


def patch_spec(project: Project, name: str) -> dict:
    build = project.profile['target']['build']
    table = PATCHES_BY_BUILD.get(build)
    require(table is not None, f'No system patches are defined for build {build}.')
    require(name in table, f'Unknown system patch {name!r} for build {build}.')
    return table[name]


def patch_bytes(data: bytes, spec: dict) -> bytes:
    """Apply the instruction edits after checking the original hash and every original word. Pure."""
    build = spec.get('build_label', 'target')
    require(hashlib.sha256(data).hexdigest() == spec['original_sha256'],
            f'The original binary is not the expected {build} build.')
    out = bytearray(data)
    for offset, original, replacement in spec['edits']:
        require(struct.unpack_from('<I', out, offset)[0] == original,
                f'Unexpected instruction at {offset:#x}; refusing to patch.')
        struct.pack_into('<I', out, offset, replacement)
    changed = [i for i in range(len(data)) if data[i] != out[i]]
    require(len(changed) <= 4 * len(spec['edits']), 'The patch changed more than the listed instructions.')
    return bytes(out)


def folder(project: Project) -> Path:
    path = project.work / 'system-patches'
    path.mkdir(parents=True, exist_ok=True)
    return path


def original_from_media(project: Project, spec: dict, destination: Path):
    """Copy the original file out of the install image (root.dmg, mounted read-only on the Mac), or for a file of the
    iOS 17 OS cryptex (spec 'source' cryptex-system) out of cryptex-system.tar.gz."""
    if spec.get('source') == 'cryptex-system':
        import tarfile
        from .install_media17 import media_folder17
        archive = media_folder17(project) / 'cryptex-system.tar.gz'
        require(archive.is_file(), 'The iOS 17 cryptex archive is missing (prepare-install17).')
        with tarfile.open(archive) as tar:
            member = tar.getmember(spec['path'])
            require(member.isfile(), f"{spec['path']} is not a file in the cryptex archive.")
            with tar.extractfile(member) as stream, open(destination, 'wb') as out:
                while True:
                    block = stream.read(1 << 20)
                    if not block:
                        break
                    out.write(block)
        return
    from .install_media import media_folder
    image = media_folder(project) / 'root.dmg'
    require(image.is_file(), 'The install image root.dmg is missing (prepare-install).')
    attach = subprocess.run(['hdiutil', 'attach', '-readonly', '-nobrowse', '-noverify', '-noautoopen', str(image)],
                            capture_output=True, text=True, timeout=300)
    require(attach.returncode == 0, 'Could not mount root.dmg read-only.')
    volumes = [line.split('\t')[-1].strip() for line in attach.stdout.splitlines() if '/Volumes/' in line]
    require(bool(volumes), 'root.dmg mounted without a volume; eject it in Finder and try again.')
    mount = volumes[-1]
    try:
        destination.write_bytes((Path(mount) / spec['path']).read_bytes())
    finally:
        subprocess.run(['hdiutil', 'detach', mount, '-quiet'], timeout=120)


CS_CODEDIRECTORY, CS_SUPERBLOB = 0xfade0c02, 0xfade0cc0


def cache_codedirectory(data: bytes) -> tuple:
    """(offset of the CodeDirectory in `data`, its length, hash offset, page shift, code pages, code limit) of a dyld
    shared cache file's embedded signature: exactly one SHA-256 CodeDirectory is accepted."""
    require(data[:7] == b'dyld_v1', 'Not a dyld shared cache file.')
    cs_off, cs_size = struct.unpack_from('<QQ', data, 0x28)
    require(0 < cs_off and cs_off + cs_size <= len(data), 'The cache code signature is outside the file.')
    magic, _, count = struct.unpack_from('>III', data, cs_off)
    require(magic == CS_SUPERBLOB, 'The cache code signature is not a SuperBlob.')
    directories = []
    for i in range(count):
        _, off = struct.unpack_from('>II', data, cs_off + 12 + 8 * i)
        if struct.unpack_from('>I', data, cs_off + off)[0] == CS_CODEDIRECTORY:
            directories.append(cs_off + off)
    require(len(directories) == 1, f'Expected one CodeDirectory in the cache signature, found {len(directories)}.')
    cd = directories[0]
    (_, length, _, _, hash_off, _, _, n_code, code_limit, hash_size, hash_type, _, page_shift) = \
        struct.unpack_from('>IIIIIIIIIBBBB', data, cd)
    require(hash_type == 2 and hash_size == 32 and page_shift in (12, 14), 'Unsupported cache CodeDirectory format.')
    require(code_limit == cs_off and n_code == -(-code_limit // (1 << page_shift)), 'Unexpected cache code coverage.')
    return cd, length, cd + hash_off, page_shift, n_code, code_limit


def rehash_cache(original: bytes, patched: bytes, edits) -> tuple:
    """Write the new SHA-256 page hashes for the pages the edits changed into the cache's own CodeDirectory, then
    verify every page. Returns (bytes, cdhash). Refuses if any page outside the edited ones differs."""
    cd, length, hashes, shift, pages, limit = cache_codedirectory(patched)
    require(cache_codedirectory(original)[:5] == (cd, length, hashes, shift, pages), 'The signature layout moved.')
    out = bytearray(patched)
    edited = {offset >> shift for offset, _, _ in edits}
    require(all(offset + 4 <= limit for offset, _, _ in edits), 'An edit is outside the signed code.')
    for page in range(pages):
        chunk = bytes(out[page << shift:min((page + 1) << shift, limit)])
        digest = hashlib.sha256(chunk).digest()
        stored = bytes(out[hashes + 32 * page:hashes + 32 * (page + 1)])
        if digest != stored:
            require(page in edited, f'Cache page {page} differs but holds no edit; refusing.')
            out[hashes + 32 * page:hashes + 32 * (page + 1)] = digest
    for page in range(pages):     # every page hash now matches its page
        chunk = bytes(out[page << shift:min((page + 1) << shift, limit)])
        require(hashlib.sha256(chunk).digest() == bytes(out[hashes + 32 * page:hashes + 32 * (page + 1)]),
                f'Cache page {page} still does not match its hash.')
    return bytes(out), hashlib.sha256(bytes(out[cd:cd + length])).hexdigest()[:40]


def build(project: Project, name: str) -> dict:
    """Phone-free: original from the install image → patched → re-signed (a dyld cache file: its own CodeDirectory
    re-hashed). Returns the receipt."""
    build_id = project.profile['target']['build']
    version = project.profile['target']['version']
    spec = {**patch_spec(project, name), 'build_label': f'{version} / {build_id}'}
    work = folder(project)
    original = work / f'{name}.original'
    if not original.is_file() or hashlib.sha256(original.read_bytes()).hexdigest() != spec['original_sha256']:
        original_from_media(project, spec, original)
    data = original.read_bytes()
    patched = patch_bytes(data, spec)
    if spec.get('kind') == 'dyld-cache':
        signed, cdhash = rehash_cache(data, patched, spec['edits'])
        changed = sum(1 for a, b in zip(data, signed) if a != b)
        require(changed <= 4 * len(spec['edits']) + 32 * len({o >> 14 for o, _, _ in spec['edits']}),
                'The cache patch changed more than the listed words and their page hashes.')
        out = work / f'{name}.patched'
        out.write_bytes(signed)
        receipt = {'name': name, 'path': spec['path'], 'build': build_id, 'original_sha256': spec['original_sha256'],
                   'patched_sha256': hashlib.sha256(signed).hexdigest(), 'edits': [hex(o) for o, _, _ in spec['edits']],
                   'cdhash': cdhash}
        say(f"{name}: patched for {version}/{build_id} ({receipt['patched_sha256'][:16]}…, cdhash {cdhash[:12]}…), "
            f"original {spec['original_sha256'][:16]}…", 'success')
        return receipt
    with tempfile.TemporaryDirectory(dir=work) as temp:
        unsigned, ents = Path(temp) / 'binary', Path(temp) / 'entitlements.plist'
        unsigned.write_bytes(patched)
        extracted = subprocess.run(['codesign', '-d', '--entitlements', ':-', str(original)], capture_output=True, timeout=60)
        require(extracted.returncode == 0, 'Could not read the original signature.')
        has_entitlements = bool(extracted.stdout.strip())       # plug-ins (dylibs) carry none
        command = ['codesign', '-f', '-s', '-', '-i', spec['identifier'], '--pagesize', '4096']
        if has_entitlements:
            ents.write_bytes(extracted.stdout)
            command += ['--entitlements', str(ents), '--generate-entitlement-der']
        sign = subprocess.run(command + [str(unsigned)], capture_output=True, text=True, timeout=120)
        require(sign.returncode == 0, f'codesign failed: {sign.stderr.strip()}')
        verify = subprocess.run(['codesign', '--verify', str(unsigned)], capture_output=True, timeout=60)
        require(verify.returncode == 0, 'The re-signed binary does not verify.')
        check = subprocess.run(['codesign', '-d', '--entitlements', ':-', str(unsigned)], capture_output=True, timeout=60)
        if has_entitlements:
            require(plistlib.loads(check.stdout) == plistlib.loads(extracted.stdout), 'Entitlements changed while re-signing.')
        else:
            require(not check.stdout.strip(), 'Re-signing added entitlements to a binary that had none.')
        signed = unsigned.read_bytes()
    for offset, _, replacement in spec['edits']:
        require(struct.unpack_from('<I', signed, offset)[0] == replacement, 'Signing moved the patched code.')
    out = work / f'{name}.patched'
    out.write_bytes(signed)
    receipt = {'name': name, 'path': spec['path'], 'build': build_id,
               'original_sha256': spec['original_sha256'],
               'patched_sha256': hashlib.sha256(signed).hexdigest(), 'edits': [hex(o) for o, _, _ in spec['edits']],
               'cdhash': file_cdhash(out)}
    say(f"{name}: patched and re-signed for {version}/{build_id} ({receipt['patched_sha256'][:16]}…), "
        f"original {spec['original_sha256'][:16]}…", 'success')
    return receipt


def file_cdhash(path: Path) -> str:
    """The 40-hex cdhash of a signed file (what a trust cache holds)."""
    from .sshrd import parse_cdhash
    info = subprocess.run(['codesign', '-dvvv', str(path)], capture_output=True, text=True, timeout=60)
    return parse_cdhash(info.stderr + info.stdout)


def installed_cdhashes(project) -> dict:
    """{'system-patch:<name>=<cdhash>': cdhash} for every system patch recorded as installed with a cdhash (iOS 17
    storage boot: the patched file is ad hoc signed, so it must be in the RAM trust cache). Keyed name=digest like
    agx_userland17.installed_cdhashes: boot17 stores and compares the keys, so a bundle built before an install, a
    re-install with a new cdhash or a restore is refused instead of booting an untrusted system binary."""
    stages = project.read_state()['stages']
    out = {}
    for name in sorted({n for table in PATCHES_BY_BUILD.values() for n in table}):
        record = stages.get(f'system-patch-{name}') or {}
        install_cmd, restore_cmd = COMMANDS.get(name, ('install17 prox', 'install17 prox-restore'))
        unfinished = {'installing': install_cmd, 'restoring': restore_cmd}.get(record.get('state'))
        require(unfinished is None,
                f'system-patch-{name}: an earlier `{unfinished}` did not finish, so the file on disk1s8 is unknown. Run '
                f'`{unfinished}` again from the iOS 16 SSH ramdisk (it re-checks the file by sha256) before building or '
                'booting iOS 17.')
        digest = record.get('cdhash')
        if record.get('state') == 'installed' and digest:
            require(len(digest) == 40 and all(c in '0123456789abcdef' for c in digest),
                    f'system-patch-{name}: bad recorded cdhash.')
            out[f'system-patch:{name}={digest}'] = digest
    return out


def remote_sha256(ssh, path: str) -> str | None:
    """Hash a file on the phone by streaming it to the Mac (the ramdisk has no shasum)."""
    result = subprocess.run([ssh.project.tool('sshpass'), '-e', 'ssh', *ssh.options(), '-p', str(ssh.port), 'root@127.0.0.1',
                             f'[ -f {shlex.quote(path)} ] && /bin/cat {shlex.quote(path)} || echo __MISSING__'],
                            capture_output=True, env=ssh.environment(), timeout=300)
    require(result.returncode == 0, f'Could not read {path} on the phone.')
    if result.stdout.strip() == b'__MISSING__':
        return None
    return hashlib.sha256(result.stdout).hexdigest()


def install(project: Project, ssh, name: str, *, restore=False, verify=None, after='', restore_command=None):
    """From the target SSHRD: put the patched file in place (original kept as <file>.plusra1n-orig), or restore it.
    `verify` checks the phone and mounts /mnt8 read-write (default: the iOS 16 install.verify_target; iOS 17 passes
    install17.verify_target17). `after` is appended to the success message."""
    from .install import verify_target, TARGET
    version = project.profile['target']['version']
    build_id = project.profile['target']['build']
    spec = {**patch_spec(project, name), 'build_label': f'{version} / {build_id}'}
    receipt = None if restore else build(project, name)
    if verify is None:
        verify_target(project, ssh)             # identity, ramdisk root, recorded install, /mnt8 mounted rw
    else:
        verify()
    live = f'{TARGET}/{spec["path"]}'
    backup = live + '.plusra1n-orig'
    current, saved = remote_sha256(ssh, live), remote_sha256(ssh, backup)
    if restore:
        require(saved == spec['original_sha256'], 'No verified original backup on the phone; nothing to restore.')
        confirm_action(f'Put the original {spec["path"]} back on the installed {version} system.',
                       'RESTORE ' + name.upper())
        # Fail closed (review 2026-12-10): mark the change unfinished before touching the live file, so an interrupted
        # restore blocks build/boot ios17 (installed_cdhashes) until this command is run again.
        project.record(f'system-patch-{name}', {'state': 'restoring', 'build': build_id})
        ssh.script(f'cp -p {shlex.quote(backup)} {shlex.quote(live)}\nsync\n')
        require(remote_sha256(ssh, live) == spec['original_sha256'], 'Restore did not produce the original file.')
        project.record(f'system-patch-{name}', {'state': 'restored', 'build': build_id})
        say(f'{spec["path"]} restored to the original.{after}', 'success')
        return
    if current == receipt['patched_sha256']:
        say(f'{spec["path"]} is already patched. Nothing to do.{after}', 'success')
        project.record(f'system-patch-{name}', {'state': 'installed', **receipt})
        return
    # An earlier build of this patch is fine to replace when the verified original is backed up beside it
    # (e.g. the 20H392 haptics patch that edited the wrong table entry).
    require(current == spec['original_sha256'] or saved == spec['original_sha256'],
            f'{spec["path"]} on the phone is neither the original nor a patch with its original backed up; stopping.')
    if current != spec['original_sha256']:
        say(f'Replacing an earlier patched build of {spec["path"]} (the original stays backed up).', 'warning')
    require(saved in (None, spec['original_sha256']), 'An unexpected backup file exists; stopping.')
    say(f'PATCH: {spec["path"]} on the installed {version} ({build_id}) system '
        f'({4 * len(spec["edits"])} bytes, re-signed); original kept as {Path(backup).name}.', 'warning')
    confirm_action(f'Replace {spec["path"]} on the installed {version} system with the patched build. The original is kept '
                   f'beside it and `{restore_command or f"install {name}-restore"}` puts it back.', 'PATCH ' + name.upper())
    if saved is None:
        ssh.script(f'cp -p {shlex.quote(live)} {shlex.quote(backup)}\nsync\n')
        require(remote_sha256(ssh, backup) == spec['original_sha256'], 'Backup copy does not match the original.')
    staging = live + '.plusra1n-new'
    ssh.upload(folder(project) / f'{name}.patched', staging)
    require(remote_sha256(ssh, staging) == receipt['patched_sha256'], 'The uploaded file does not match the patched build.')
    # Fail closed (review 2026-12-10): recorded as unfinished before the live file is replaced, so a failure between the
    # mv and the final record blocks build/boot ios17 instead of booting an unrecorded ad hoc binary.
    project.record(f'system-patch-{name}', {'state': 'installing', **receipt})
    ssh.script(f'chmod 755 {shlex.quote(staging)}\nchown 0:0 {shlex.quote(staging)}\n'
               f'mv {shlex.quote(staging)} {shlex.quote(live)}\nsync\n')
    require(remote_sha256(ssh, live) == receipt['patched_sha256'], 'The installed file does not match the patched build.')
    project.record(f'system-patch-{name}', {'state': 'installed', **receipt})
    say(f'{spec["path"]} patched (original kept as {Path(backup).name}).{after}', 'success')
