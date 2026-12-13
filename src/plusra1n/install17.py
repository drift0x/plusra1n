"""Install iOS 17.7.11 into disk1s8 from the proven iOS 16 SSH ramdisk (INSTALL_PLAN.md approach A, W1-W2).

The iOS 17 kernel never runs during the install. The writer is the iOS 16 SSH ramdisk of the target that holds the
records of the phone's current layout (today n66ap-20H392: it reclaimed disk1s1, made the placeholder and wrote the
16.7.16 system), so the same apfs_invert that last wrote this container writes iOS 17. The only approval is the typed
`DELETE disk1s8` token (the existing iOS 16 system volume is replaced). Data, xART, Preboot, Baseband, Hardware, Update,
the placeholder at disk1s1, the GPT and NVRAM are not written. Preboot and finalize are verify-only for iOS 17."""

import json
import shlex
import uuid
from pathlib import Path

from .confirm import confirm_action
from .console import progress, say, sub_span
from .core import PortError, Project, load_json, require, save_json
from .install import (MARKER, TARGET, VOLUME, InstallSSH, container_free_bytes, container_mounts, cryptex_extract_script,
                      delete_tool, deletion_plan, inspect, installation_lock, mount_target, ramdisk_root, read_registry,
                      sep_booted, stock_slots, unmount_container, walk)
from .install_media17 import media_folder17
from .sshrd import forward

WRITER_BUILDS = ('20H392', '20B82')        # iOS 16 ramdisks that have written this phone's system volume
RECORDS17 = ('install17-rootfs', 'install17-cryptex', 'install17-patches')
MARGIN = 1024**3                           # room kept free after the install (the plan's trims start below this)


def board(project: Project) -> str:
    return project.target.split('-')[0]


def writer_project(project: Project) -> Project:
    """The iOS 16 ramdisk target that holds the records of the phone's current layout (the latest install-rootfs)."""
    best = None
    for build in WRITER_BUILDS:
        candidate = Project(project.root, f'{board(project)}-{build}')
        stages = candidate.read_state().get('stages', {})
        if 'device' in stages and 'boot-ios16-sshrd' in stages:
            at = stages.get('install-rootfs', {}).get('at', '')
            if best is None or at > best[0]:
                best = (at, candidate)
    require(best is not None, 'No iOS 16 SSH ramdisk target with a recorded device and boot was found for this phone.')
    return best[1]


def reclaim_record(project: Project, container_uuid: str):
    for build in WRITER_BUILDS:
        record = Project(project.root, f'{board(project)}-{build}').read_state().get('stages', {}).get('reclaim-stock-system')
        if record and record.get('container_uuid') == container_uuid:
            return record
    return None


def verify_writer_ramdisk(project: Project, writer: Project, ssh) -> dict:
    """The phone must be on the writer's iOS 16 SSH ramdisk (not full iOS), with this project's ECID and model."""
    identity = writer.stage('device')['identity']
    try:
        output = ssh.run('/usr/bin/sw_vers')
    except PortError as error:
        raise PortError(f'The phone is not on an SSH ramdisk. Boot "iOS {writer.profile["target"]["version"]} SSH ramdisk" '
                        'first. Nothing was changed.') from error
    version = dict(line.split(':', 1) for line in output.splitlines() if ':' in line)
    version = {key.strip(): value.strip() for key, value in version.items()}
    require(version.get('ProductVersion') == writer.profile['target']['version']
            and version.get('BuildVersion') == writer.profile['target']['build'],
            f"The iOS 17 install runs from the iOS {writer.profile['target']['version']} SSH ramdisk; the phone reports "
            f"{version.get('ProductVersion')} ({version.get('BuildVersion')}). Boot that ramdisk first. Nothing was changed.")
    require(ramdisk_root(ssh.run('/sbin/mount')), 'The root filesystem is not a ramdisk. Never run the installer in full iOS.')
    chosen = read_registry(ssh.run('/usr/sbin/ioreg -l -w 0 -p IODeviceTree -r -n chosen'))
    values = set()
    for node in walk(chosen):
        for key in ('unique-chip-id', 'ecid', 'ECID'):
            value = node.get(key)
            if isinstance(value, bytes) and len(value) == 8:
                values.update(int.from_bytes(value, order) for order in ('little', 'big'))
            elif isinstance(value, int):
                values.add(value)
    require(int(identity['ECID'], 16) in values, 'The SSH-connected phone does not match this project.')
    require(ssh.run('/usr/sbin/sysctl -n hw.machine').strip() == project.profile['device']['product'],
            'Unsupported SSH-connected device model.')
    info = inspect(ssh)
    if 1 not in info['volumes']:
        require(reclaim_record(project, info['uuid']) is not None,
                'disk1s1 is missing, but no reclaim is recorded for this container. Stopping.')
    say(f"On the iOS {writer.profile['target']['version']} SSH ramdisk; device and layout checked.", 'success')
    return info


def media17(project: Project) -> dict:
    receipt = media_folder17(project) / 'media.json'
    require(receipt.is_file(), "The iOS 17 install media isn't prepared. Run 'prepare-install17' first.")
    return load_json(receipt)


def space_needed(media: dict) -> int:
    """Bytes the new volume needs: the system container plus the unpacked Cryptex files (+ the archive being extracted)."""
    unpacked = sum(entry.get('size', 0) for key in ('system', 'app') for entry in media['artifacts'][key]['entries'])
    largest_archive = max(media['artifacts'][key]['size'] for key in ('system', 'app'))
    return media['artifacts']['root']['size'] + unpacked + largest_archive + MARGIN


def install_rootfs17(project: Project, ssh, writer: Project, media: dict) -> dict:
    """W1: delete disk1s8 (typed token), check space, newfs disk1s8, upload root.dmg, apfs_invert, verify 17.7.11."""
    info = verify_writer_ramdisk(project, writer, ssh)
    old = deletion_plan(info)
    tool = delete_tool(ssh) if old else None
    ssh.script('[ -x /sbin/newfs_apfs ]\n[ -x /sbin/mount_apfs ]\n[ -x /System/Library/Filesystems/apfs.fs/apfs_invert ]\n')
    require(not sep_booted(ssh), 'The Secure Enclave was started in this ramdisk session; boot the ramdisk again first. '
            'Nothing was changed.')
    needed = space_needed(media)
    free_now = container_free_bytes(ssh)
    say(f'iOS 17 needs about {needed / 1024**3:.1f} GB; the container has {free_now / 1024**3:.1f} GB free now '
        '(the old system frees its space when deleted; checked again before anything is created).', 'info')
    if old:
        for volume in old:
            say(f"DELETE: {volume['device']}  name={volume['name']}  role={volume['role']}  UUID={volume['uuid']}", 'warning')
        token = 'DELETE ' + ' '.join(volume['device'].removeprefix('/dev/') for volume in old)
        confirm_action('iOS 17.7.11 replaces the iOS 16 system on disk1s8: these volumes are permanently removed, so iOS 16 '
                       'will no longer boot from storage. Data, xART, Preboot, Baseband, Hardware, Update, the placeholder '
                       'at disk1s1, the partition table and NVRAM are not written. The way back is reinstalling iOS 16 '
                       'from the Mac (its media is kept) or a DFU restore.', token)
    else:
        require(free_now >= needed, f'Not enough space for iOS 17 ({free_now / 1024**3:.1f} GB free).')
        confirm_action('Create disk1s8 and install iOS 17.7.11. Nothing else on the phone is written.', 'INSTALL DISK1S8')
    require(inspect(ssh) == info, 'The storage layout changed during confirmation. Run the command again.')
    state = project.read_state()
    # A new disk1s8 has the stock system files, so earlier system-patch records (install17 prox) no longer apply.
    stale = list(RECORDS17) + [name for name in state['stages'] if name.startswith('system-patch-')]
    if any(state['stages'].pop(name, None) is not None for name in stale):
        save_json(project.work / 'state.json', state)
    unmount_container(ssh)
    for volume in old:
        current = inspect(ssh)
        require(current['uuid'] == info['uuid'] and current['volumes'].get(int(volume['device'][11:])) == volume,
                'Deletion target changed; stopping.')
        require(not container_mounts(ssh.run('/sbin/mount')), 'A container volume was remounted before deletion.')
        ssh.run(tool + ' ' + shlex.quote(volume['device']), timeout=180)
        require(volume['device'] not in [v['device'] for v in inspect(ssh)['volumes'].values()],
                'Volume deletion was not reflected in the registry.')
    current = inspect(ssh)
    require(current['uuid'] == info['uuid'] and set(current['volumes']) == stock_slots(info),
            'Expected exactly the stock volumes before creation.')
    free_after = container_free_bytes(ssh)
    require(free_after >= needed, f'After removing the old system there is {free_after / 1024**3:.1f} GB free; iOS 17 needs '
            f'{needed / 1024**3:.1f} GB. Stopped before creating anything: reinstall iOS 16 from the Mac or free space on '
            'the phone first.')
    ssh.run('/sbin/newfs_apfs -A -D -o role=r -v Xystem /dev/disk0s1', timeout=180)
    created = inspect(ssh)
    require(created['uuid'] == info['uuid'] and set(created['volumes']) == stock_slots(info) | {8},
            'Volume creation did not produce exactly disk1s8.')
    require(created['volumes'][8]['role'] == 4 and created['volumes'][8]['name'] == 'Xystem',
            'New disk1s8 has an unexpected name or role.')
    mount_target(ssh)
    root = media_folder17(project) / 'root.dmg'
    with sub_span(0.0, 0.85):
        ssh.upload(root, TARGET + '/root.dmg')
    progress(0.88, 'Converting the system image')
    ssh.run('/bin/sync')
    unmount_container(ssh)
    require(inspect(ssh) == created, 'Container layout changed before invert.')
    require(not container_mounts(ssh.run('/sbin/mount')), 'All disk0s1 volumes must be unmounted before invert.')
    say('Running apfs_invert (all volumes unmounted).')
    ssh.run('/System/Library/Filesystems/apfs.fs/apfs_invert -d /dev/disk0s1 -s 8 -n root.dmg', timeout=3600)
    mount_target(ssh)
    final = inspect(ssh)
    require(final['uuid'] == info['uuid'] and set(final['volumes']) == stock_slots(info) | {8},
            'Unexpected layout after invert.')
    version = ssh.target_version()
    require(version.get('ProductVersion') == project.profile['target']['version']
            and version.get('ProductBuildVersion') == project.profile['target']['build'],
            'The installed system is not iOS 17.7.11 (21H461).')
    record = {'installation_id': uuid.uuid4().hex, 'ecid': writer.stage('device')['identity']['ECID'],
              'container_uuid': final['uuid'], 'volume_uuid': final['volumes'][8]['uuid'],
              'root_sha256': media['artifacts']['root']['sha256'], 'volume': VOLUME, 'build': project.profile['target']['build'],
              'writer': writer.target}
    require(ssh.run(f'if [ -e {MARKER} ] || [ -L {MARKER} ]; then echo EXISTS; fi').strip() == '',
            'Unexpected installation marker in the new system.')
    ssh.script(f"printf '%s\\n' {shlex.quote(json.dumps(record))} > {MARKER}\nchmod 600 {MARKER}\nsync\n")
    project.record('install17-rootfs', record)
    say('iOS 17.7.11 system installed on disk1s8 and mounted on /mnt8.', 'success')
    return record


def verify_target17(project: Project, writer: Project, ssh) -> dict:
    info = verify_writer_ramdisk(project, writer, ssh)
    stage = project.stage('install17-rootfs')
    require(info['uuid'] == stage['container_uuid'] and 8 in info['volumes'] and info['volumes'][8]['uuid'] == stage['volume_uuid'],
            'disk1s8 no longer matches the recorded iOS 17 install.')
    mount_target(ssh)
    require(json.loads(ssh.run('/bin/cat ' + MARKER)) == {k: v for k, v in stage.items() if k != 'at'},
            'Installation marker mismatch; refusing to modify this system.')
    return stage


def install_cryptex17(project: Project, ssh, writer: Project, media: dict):
    """W2: stream both Cryptex archives into /mnt8 (link-preserving extract, as on iOS 16)."""
    stage = verify_target17(project, writer, ssh)
    previous = project.read_state()['stages'].get('install17-cryptex', {})
    require(previous.get('installation_id') != stage['installation_id'], 'Both Cryptex archives are already installed.')
    for number, key in enumerate(('system', 'app')):
        item = media['artifacts'][key]
        path = TARGET + '/' + item['filename']
        local = media_folder17(project) / item['filename']
        remote = ssh.run(f'if [ -f {shlex.quote(path)} ] && [ ! -L {shlex.quote(path)} ]; then /usr/bin/wc -c < {shlex.quote(path)}; fi').strip()
        if not (remote.isdigit() and int(remote) == local.stat().st_size):
            if remote:
                ssh.run('/bin/rm -f ' + shlex.quote(path))
            with sub_span(number / 2, (number + 0.7) / 2):
                ssh.upload(local, path)
        progress((number + 0.75) / 2, f'Extracting the {key} Cryptex files')
        ssh.script(cryptex_extract_script(item['entries'], path), timeout=1800,
                   label=f'ssh: prepare Cryptex directories; tar -zxpf {path} -C /mnt8', live=True)
        ssh.run('/bin/rm ' + shlex.quote(path))
    ssh.script('/usr/sbin/chown -R -h root:wheel /mnt8/System /mnt8/usr\nsync\n', timeout=600)
    project.record('install17-cryptex', {'installation_id': stage['installation_id'],
                                         'archives': {k: media['artifacts'][k]['sha256'] for k in ('system', 'app')}})
    say('Both iOS 17 Cryptex archives installed.', 'success')


def build_storage_payload(project: Project, media: dict) -> dict:
    """Mac side of W3: the SSH payload (re-stamped dropbear as on the iOS 17 ramdisk) plus plusra1n-noop,
    plusra1n-earlyboot and plusra1n-usb as one root-owned tar that only ADDS files (anything the iOS 17 system already has is left out),
    and launchd with the F0 boot-task list. Returns paths and the cdhashes the storage-boot trust cache needs."""
    import shutil
    import tarfile
    import tempfile
    from .boot17 import build_launchd, build_programs
    from .sshrd import attached, restamp_binary, ssh_archive
    out = project.work / 'storage-boot'
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    extra = load_json(project.profile_path('ramdisk-extra.json'))
    dropbear_spec = next(item for item in extra['restamp'] if item['id'] == 'dropbear')
    with tempfile.TemporaryDirectory(dir=project.work) as tmp:
        tree = Path(tmp) / 'payload'
        tree.mkdir()
        with tarfile.open(ssh_archive(project)) as archive:
            archive.extractall(tree, filter='tar')
        dropbear = tree / dropbear_spec['path']
        require(dropbear.is_file(), 'The SSH payload has no dropbear.')
        cdhashes = {'dropbear': restamp_binary(project, dropbear, dropbear_spec)}
        for name, (binary, cdhash) in build_programs(project, out / 'programs').items():
            shutil.copy2(binary, tree / 'usr/local/bin' / name)
            cdhashes[name] = cdhash
        # 77-sep-storage-plan.md: plusra1n-sep's two inputs, pinned into it at compile time (program_defines): the
        # phone's own captured sepOS and the verified xART gigalocker backup. Root-only; read by the boot task only.
        from .boot17 import SEP_SHARE, sep_assets
        from .ios17_tests import sha256 as file_sha256
        assets = sep_assets(project)
        share = tree / SEP_SHARE.lstrip('/')
        share.mkdir(parents=True, exist_ok=True)
        for parent in (share, share.parent):
            parent.chmod(0o700 if parent == share else 0o755)
        for source, name, digest in ((assets['sepos'], 'sep-firmware.img4', assets['sepos_sha256']),
                                     (assets['gl'], assets['gl_name'], assets['gl_sha256'])):
            target = share / name
            shutil.copyfile(source, target)
            target.chmod(0o600)
            require(file_sha256(target) == digest, f'{name} does not hash to its pinned value; refusing to build.')
        sep_files = {f'{SEP_SHARE}/sep-firmware.img4': assets['sepos_sha256'],
                     f"{SEP_SHARE}/{assets['gl_name']}": assets['gl_sha256']}
        # 78-baseband-plan.md: plusra1n-bbfs's input, the verified backup of the modem's own file system (Baseband Data
        # bbfs/efs1.bin). Root-only on disk1s8; plusra1n-bbfs copies it into RAM on the modem stage only.
        from .boot17 import BBFS_SHARE, bbfs_asset
        bbfs = bbfs_asset(project)
        bbfs_dir = tree / BBFS_SHARE.lstrip('/')
        bbfs_dir.mkdir(parents=True, exist_ok=True)
        bbfs_dir.chmod(0o700)
        target = bbfs_dir / 'efs1.bin'
        shutil.copyfile(bbfs['file'], target)
        target.chmod(0o600)
        require(file_sha256(target) == bbfs['sha256'], 'efs1.bin does not hash to its pinned value; refusing to build.')
        bbfs_files = {f'{BBFS_SHARE}/efs1.bin': bbfs['sha256']}
        with attached(project, media_folder17(project) / 'root.dmg', Path(tmp) / 'root', readonly=True) as root:
            launchd, cdhashes['launchd'] = build_launchd(project, root / 'sbin/launchd', out)
            skipped = sorted(str(path.relative_to(tree)) for path in tree.rglob('*')
                             if not path.is_dir() and (root / path.relative_to(tree)).exists())
        for name in skipped:
            (tree / name).unlink()
        payload = out / 'storage17-payload.tar'
        project.run([project.tool('gtar'), '--format=posix', '--no-xattrs', '--no-acls', '--owner=0', '--group=0',
                     '--numeric-owner', '-cf', payload, '-C', tree, '.'], timeout=600)
    say(f'Storage-boot payload built (left out, already in iOS 17: {", ".join(skipped) or "nothing"}).', 'info')
    return {'payload': payload, 'launchd': launchd, 'cdhashes': cdhashes, 'skipped': skipped, 'sep_files': sep_files,
            'bbfs_files': bbfs_files}


def install_patches17(project: Project, ssh, writer: Project, media: dict):
    """W3 on the phone: add the SSH payload and the boot programs (noop, earlyboot, usb) to /mnt8, put the F0 launchd in place (the
    original is kept as /sbin/launchd.orig) and, when boot17.HOLDBACK_SERVICES or boot17.EXTRA_DAEMONS is set, the edited
    launchd service cache + signature (originals kept as launchd.plist(.sig).orig). Only disk1s8 is written."""
    stage = verify_target17(project, writer, ssh)
    from .boot17 import DROPBEAR_SVC_LABEL, DROPBEAR_SVC_PORT, EXTRA_DAEMONS, HOLDBACK_SERVICES
    added = ('; launchd\'s service cache gets the job(s) ' + ', '.join(job['Label'] for job in EXTRA_DAEMONS.values())
             + f' ({DROPBEAR_SVC_LABEL} = a second SSH server on port {DROPBEAR_SVC_PORT})' if EXTRA_DAEMONS else '')
    if HOLDBACK_SERVICES:
        added += ('; these jobs are held back (Disabled): '
                  + ', '.join(path.rsplit('/', 1)[1].removesuffix('.plist') for path in HOLDBACK_SERVICES))
    confirm_action('Install the iOS 17 boot programs (SSH, early boot, USB) and the boot-task launchd onto the iOS 17 system '
                   f'(disk1s8){added}. Originals are kept as *.orig. Data, xART and Preboot are not touched.',
                   'INSTALL IOS17 BOOT PROGRAMS')
    built = build_storage_payload(project, media)
    xpc = f'{TARGET}/System/Library/xpc'
    # Build the edited launchd cache BEFORE anything is written (review 2026-12-10): a failed download/build then
    # leaves disk1s8 untouched instead of half-patched with a stale record.
    if HOLDBACK_SERVICES or EXTRA_DAEMONS:
        # Edited launchd service cache (F3 hold-back: services Disabled; EXTRA_DAEMONS: added jobs, today the launchd
        # dropbear on port 2223) and its detached signature, originals kept as *.orig. Built from the phone's own cache
        # (the installed one, which the Cryptex install replaced; root.dmg's is a different, smaller cache), preferring
        # launchd.plist.orig so a re-run always starts from the untouched original.
        from .boot17 import build_launchd_cache
        source = ssh.run(f'if [ -f {xpc}/launchd.plist.orig ]; then echo launchd.plist.orig; else echo launchd.plist; fi').strip()
        require(source in ('launchd.plist', 'launchd.plist.orig'), f'Unexpected answer: {source!r}')
        device = project.work / 'storage-boot' / 'xpc-device'
        device.mkdir(parents=True, exist_ok=True)
        ssh.transfer(f'root@127.0.0.1:{xpc}/{source}', device / 'launchd.plist')
        built['cache'], built['cache_sig'], built['cdhashes']['launchd-cache'] = build_launchd_cache(
            project, device / 'launchd.plist', project.work / 'storage-boot' / 'xpc', HOLDBACK_SERVICES, EXTRA_DAEMONS)
        say(f'Edited launchd service cache built from the phone\'s {source} ({(device / "launchd.plist").stat().st_size} '
            f'bytes): {len(HOLDBACK_SERVICES)} held back, added {", ".join(job["Label"] for job in EXTRA_DAEMONS.values()) or "nothing"}.',
            'info')
    remote_tar = TARGET + '/plusra1n-payload.tar'
    ssh.upload(built['payload'], remote_tar)
    ssh.script(f'cd {TARGET}\n/usr/bin/tar -xpf {remote_tar} -C {TARGET}\nrm {remote_tar}\nsync\n', timeout=600,
               label='ssh: add the SSH payload and boot programs to /mnt8')
    size = built['launchd'].stat().st_size
    from .boot17 import PROGRAMS
    programs = ' '.join(f'{TARGET}/usr/local/bin/{name}' for name in PROGRAMS)
    ssh.upload(built['launchd'], TARGET + '/sbin/launchd.plusra1n')
    ssh.script(f"""[ "$(wc -c < {TARGET}/sbin/launchd.plusra1n)" -eq {size} ]
[ -e {TARGET}/sbin/launchd.orig ] || mv {TARGET}/sbin/launchd {TARGET}/sbin/launchd.orig
mv {TARGET}/sbin/launchd.plusra1n {TARGET}/sbin/launchd
chown root:wheel {TARGET}/sbin/launchd {programs}
chmod 755 {TARGET}/sbin/launchd {programs}
sync
""", label='ssh: put the F0 launchd in place (original kept as launchd.orig)')
    if HOLDBACK_SERVICES or EXTRA_DAEMONS:
        sizes = {name: built[key].stat().st_size for name, key in (('launchd.plist', 'cache'), ('launchd.plist.sig', 'cache_sig'))}
        ssh.upload(built['cache'], f'{xpc}/launchd.plist.plusra1n')
        ssh.upload(built['cache_sig'], f'{xpc}/launchd.plist.sig.plusra1n')
        ssh.script(f"""[ "$(wc -c < {xpc}/launchd.plist.plusra1n)" -eq {sizes['launchd.plist']} ]
[ "$(wc -c < {xpc}/launchd.plist.sig.plusra1n)" -eq {sizes['launchd.plist.sig']} ]
[ -e {xpc}/launchd.plist.orig ] || cp -p {xpc}/launchd.plist {xpc}/launchd.plist.orig
[ -e {xpc}/launchd.plist.sig.orig ] || cp -p {xpc}/launchd.plist.sig {xpc}/launchd.plist.sig.orig
mv {xpc}/launchd.plist.plusra1n {xpc}/launchd.plist
mv {xpc}/launchd.plist.sig.plusra1n {xpc}/launchd.plist.sig
chown root:wheel {xpc}/launchd.plist {xpc}/launchd.plist.sig
chmod 644 {xpc}/launchd.plist {xpc}/launchd.plist.sig
sync
""", label='ssh: put the edited launchd service cache in place (originals kept as *.orig)')
    else:
        # Stock cache: restore the phone's own original cache and Apple's signature if an earlier run replaced them.
        built['cdhashes'].pop('launchd-cache', None)
        ssh.script(f"""if [ -e {xpc}/launchd.plist.orig ]; then cp -p {xpc}/launchd.plist.orig {xpc}/launchd.plist; fi
if [ -e {xpc}/launchd.plist.sig.orig ]; then cp -p {xpc}/launchd.plist.sig.orig {xpc}/launchd.plist.sig; fi
sync
""", label='ssh: stock launchd service cache (restore launchd.plist/.sig from *.orig if present)')
        sizes = {name: int(ssh.run(f'wc -c < {xpc}/{name}').strip()) for name in ('launchd.plist', 'launchd.plist.sig')}
        say(f'Stock launchd service cache in place ({sizes}).', 'info')
    project.record('install17-patches', {'installation_id': stage['installation_id'], 'cdhashes': built['cdhashes'],
                                         'skipped': built['skipped'], 'launchd_cache_sizes': sizes,
                                         'launchd_cache_holdback': list(HOLDBACK_SERVICES),
                                         'launchd_cache_extra': {job['Label']: path for path, job in EXTRA_DAEMONS.items()},
                                         'sep_files': built.get('sep_files', {}),
                                         'bbfs_files': built.get('bbfs_files', {})})
    say('iOS 17 first-boot changes installed: SSH payload, RAM /var early-boot program, USB device-mode program, '
        'F0 launchd' + (', launchd service cache with ' + ', '.join(job['Label'] for job in EXTRA_DAEMONS.values())
                        if EXTRA_DAEMONS else '') + '. Rebuild the storage boot (build ios17 --replace) before booting.',
        'success')


def check17(project: Project, ssh, writer: Project):
    """Read-only: the installed iOS 17 system, its marker, Cryptex presence and Preboot's /Cryptexes links (W4/W5)."""
    stage = verify_target17(project, writer, ssh)
    report = ssh.run('ls -ld /mnt8/System/Cryptexes/OS /mnt8/System/Cryptexes/App 2>&1; '
                     'ls /mnt8/System/Library/Caches/com.apple.dyld/ 2>&1 | head -5; df -k /mnt8 | tail -1')
    say(report.strip())
    patches = project.read_state()['stages'].get('install17-patches') or {}
    sizes = patches.get('launchd_cache_sizes')
    if sizes:   # F3 hold-back: the edited launchd service cache and signature are the ones install17 patches put there
        xpc = '/mnt8/System/Library/xpc'
        for name, size in sizes.items():
            remote = ssh.run(f'wc -c < {xpc}/{name}').strip()
            require(remote == str(size), f'{xpc}/{name} is {remote} bytes, expected {size} (hold-back cache).')
        say(ssh.run(f'ls -l {xpc}/').strip())
        say('Recorded launchd service cache in place (edited ones keep the originals as *.orig).', 'success')
    from .system_patches import remote_sha256
    for path, digest in (patches.get('sep_files') or {}).items():   # plusra1n-sep's pinned sepOS and gigalocker copy
        require(remote_sha256(ssh, TARGET + path) == digest, f'{path} on disk1s8 does not hash to its recorded value.')
    if patches.get('sep_files'):
        say(f"SEP boot files in place ({len(patches['sep_files'])}, hashes match).", 'success')
    for path, digest in (patches.get('bbfs_files') or {}).items():  # the modem file-system copy plusra1n-bbfs serves
        require(remote_sha256(ssh, TARGET + path) == digest, f'{path} on disk1s8 does not hash to its recorded value.')
    if patches.get('bbfs_files'):
        say(f"Modem file-system copy in place ({len(patches['bbfs_files'])}, hash matches).", 'success')
    from .modem17 import check_modem_block17
    check_modem_block17(project, ssh)          # iOS 17 modem firmware held aside (install17 modem-block), when recorded
    gpu = project.read_state()['stages'].get('install17-gpu') or {}
    if gpu and not gpu.get('removed'):   # A9 Metal user driver: every file of the recorded bundle, by size
        parent = TARGET + gpu['folder'].rsplit('/', 1)[0]
        for name, size in gpu['sizes'].items():
            remote = ssh.run(f'wc -c < {parent}/{name}').strip()
            require(remote == str(size), f'{name} on disk1s8 is {remote} bytes, expected {size} (install17 gpu).')
        say(f"A9 Metal user driver in place ({len(gpu['sizes'])} files).", 'success')
    prox = project.read_state()['stages'].get(f'system-patch-{PROX}') or {}
    from .system_patches import PATCHES_BY_BUILD, remote_sha256
    spec = PATCHES_BY_BUILD.get(project.profile['target']['build'], {}).get(PROX)
    if spec:   # backboardd proximity patch: the file on disk1s8 must be what the record says (stock when none), by sha256
        state = prox.get('state') or 'stock'
        require(state in ('installed', 'restored', 'stock'),
                f"install17 {'prox' if state == 'installing' else 'prox-restore'} did not finish; run it again.")
        want = prox['patched_sha256'] if state == 'installed' else spec['original_sha256']
        require(remote_sha256(ssh, f"{TARGET}/{spec['path']}") == want,
                f"{spec['path']} on disk1s8 is not the {state} file the records expect.")
        say(f"backboardd: {state} ({spec['path']} matches the record).", 'success')
    vendor = project.read_state()['stages'].get(f'system-patch-{MODEM_VENDOR}') or {}
    vspec = PATCHES_BY_BUILD.get(project.profile['target']['build'], {}).get(MODEM_VENDOR)
    if vspec and vendor:   # 78 M6: the shared-cache file the modem-vendor patch replaces, by sha256 as recorded
        state = vendor.get('state')
        require(state in ('installed', 'restored'),
                f"install17 {'modem-vendor' if state == 'installing' else 'modem-vendor-restore'} did not finish; run it again.")
        want = vendor['patched_sha256'] if state == 'installed' else vspec['original_sha256']
        require(remote_sha256(ssh, f"{TARGET}/{vspec['path']}") == want,
                f"{vspec['path']} on disk1s8 is not the {state} file the records expect.")
        say(f"Modem-vendor cache patch: {state} ({vspec['path'].rsplit('/', 1)[1]} matches the record).", 'success')
    act = project.read_state()['stages'].get(f'system-patch-{ACTIVATION_INTERNAL}') or {}
    aspec = PATCHES_BY_BUILD.get(project.profile['target']['build'], {}).get(ACTIVATION_INTERNAL)
    if aspec and act:   # 78 40-41: mobileactivationd is_internal_build patch, by sha256 as recorded
        state = act.get('state')
        require(state in ('installed', 'restored'),
                f"install17 {'activation-internal-patch' if state == 'installing' else 'activation-internal-patch-restore'} "
                'did not finish; run it again.')
        want = act['patched_sha256'] if state == 'installed' else aspec['original_sha256']
        require(remote_sha256(ssh, f"{TARGET}/{aspec['path']}") == want,
                f"{aspec['path']} on disk1s8 is not the {state} file the records expect.")
        say(f"mobileactivationd internal-build patch: {state} (matches the record).", 'success')
    hac = project.read_state()['stages'].get(f'system-patch-{ACTIVATION_HACTIVATE}') or {}
    hspec = PATCHES_BY_BUILD.get(project.profile['target']['build'], {}).get(ACTIVATION_HACTIVATE)
    if hspec and hac:
        state = hac.get('state')
        require(state in ('installed', 'restored'),
                f"install17 {'activation-hactivate' if state == 'installing' else 'activation-hactivate-restore'} "
                'did not finish; run it again.')
        want = hac['patched_sha256'] if state == 'installed' else hspec['original_sha256']
        require(remote_sha256(ssh, f"{TARGET}/{hspec['path']}") == want,
                f"{hspec['path']} on disk1s8 is not the {state} file the records expect.")
        say(f"mobileactivationd hactivation patch: {state} (matches the record).", 'success')
    from .wifi17 import check_wifi17
    check_wifi17(project, ssh)                 # BCM4350 Wi-Fi files (install17 wifi), when recorded: every sha256
    from .basebandfw17 import check_basebandfw17
    check_basebandfw17(project, ssh)           # Mav13 modem firmware (install17 baseband-fw), when recorded: every sha256
    from .keyboard17 import check_keyboard17
    check_keyboard17(project, ssh)             # KBLayouts_iPhone.dat (install17 keyboard), when recorded: its sha256
    say(f"iOS 17 install {stage['installation_id'][:8]} verified read-only.", 'success')


def build_gpu17(project: Project) -> dict:
    """Mac only: the A9 Metal user-driver bundle (agx_userland17), checked against its pins. No phone."""
    from .agx_userland17 import build_agx17
    built = build_agx17(project)
    say(f"AGXMetalA9.bundle built for disk1s8: {len(built['sizes'])} files, tar sha256 {built['tar_sha256'][:16]}…, "
        f"cdhashes {', '.join(f'{k} {v[:12]}…' for k, v in built['cdhashes'].items())}.", 'success')
    return built


def gpu_folder_state(ssh, folder: str) -> str:
    """absent, ours (a plusra1n copy: it holds libagxshim.dylib) or foreign."""
    state = ssh.run(f'if [ -e {folder} ]; then if [ -e {folder}/libagxshim.dylib ]; then echo ours; else echo foreign; fi; '
                    f'else echo absent; fi').strip()
    require(state in ('absent', 'ours', 'foreign'), f'Unexpected answer: {state!r}')
    return state


def install_gpu17(project: Project, ssh, writer: Project):
    """Add /System/Library/Extensions/AGXMetalA9.bundle (A9 Metal user driver + libagxshim) to disk1s8 as a NEW folder.
    Nothing the iOS 17 system already has is replaced; `gpu-remove` takes the folder away again. Only disk1s8 is written."""
    from .agx_userland17 import STAGE
    built = build_gpu17(project)
    stage = verify_target17(project, writer, ssh)
    folder = TARGET + built['folder']
    parent = folder.rsplit('/', 1)[0]
    state = gpu_folder_state(ssh, folder)
    require(state != 'foreign', f'{folder} exists and is not a plusra1n install; refusing to touch it.')
    require(ssh.run(f'[ -d {parent}/AGXMetalA10.bundle ] && echo ok || echo no').strip() == 'ok',
            f'{parent} does not look like the iOS 17 driver folder (no AGXMetalA10.bundle).')
    free = container_free_bytes(ssh)     # the iOS 16 ramdisk has no df on PATH: plusra1n-statfs, as install17 rootfs uses
    require(free > 64 * 1024**2, f'Only {free // 1024**2} MB free in the APFS container.')
    confirm_action(f'Add the A9 Metal user driver to the iOS 17 system (disk1s8): a new folder {built["folder"]} with '
                   f'{len(built["sizes"])} files (iOS 16.7.16 AGXMetalA9 + libagxshim). Nothing that iOS 17 ships is replaced'
                   + (' (only the earlier plusra1n copy of this same folder)' if state == 'ours' else '')
                   + '. Data, xART and Preboot are not touched.', 'INSTALL A9 METAL DRIVER')
    remote_tar = TARGET + '/plusra1n-agx.tar'
    ssh.upload(built['tar'], remote_tar)
    size = built['tar'].stat().st_size
    ssh.script(f"""[ "$(wc -c < {remote_tar})" -eq {size} ]
rm -rf {folder}
/usr/bin/tar -xpf {remote_tar} -C {parent}
rm {remote_tar}
chown -R root:wheel {folder}
sync
""", label='ssh: add AGXMetalA9.bundle to /mnt8/System/Library/Extensions')
    for name, expected in built['sizes'].items():
        remote = ssh.run(f'wc -c < {parent}/{name}').strip()
        require(remote == str(expected), f'{name} on disk1s8 is {remote} bytes, expected {expected}.')
    project.record(STAGE, {'installation_id': stage['installation_id'], 'folder': built['folder'],
                           'tar_sha256': built['tar_sha256'], 'sizes': built['sizes'], 'cdhashes': built['cdhashes']})
    say(f'A9 Metal user driver installed on disk1s8 ({len(built["sizes"])} files checked). Rebuild the storage boot '
        '(build ios17 --replace) so its trust cache includes the two cdhashes.', 'success')


def remove_gpu17(project: Project, ssh, writer: Project):
    """Take /System/Library/Extensions/AGXMetalA9.bundle off disk1s8 again (only a plusra1n copy: it holds libagxshim)."""
    from .agx_userland17 import STAGE, load_profile
    stage = verify_target17(project, writer, ssh)
    folder = TARGET + load_profile(project)['install_folder']
    state = gpu_folder_state(ssh, folder)
    require(state != 'foreign', f'{folder} is not a plusra1n install; refusing to remove it.')
    if state == 'ours':
        confirm_action(f'Remove {folder} (the plusra1n A9 Metal user driver) from disk1s8. Nothing else is touched.',
                       'REMOVE A9 METAL DRIVER')
        ssh.script(f'rm -rf {folder}\nsync\n', label='ssh: remove AGXMetalA9.bundle from /mnt8')
        require(ssh.run(f'[ -e {folder} ] && echo present || echo gone').strip() == 'gone', f'{folder} is still there.')
    project.record(STAGE, {'installation_id': stage['installation_id'], 'removed': True})
    say('A9 Metal user driver is not on disk1s8. Rebuild the storage boot so its trust cache drops the two cdhashes.',
        'success')


PROX = 'backboardd-proximity'
MODEM_VENDOR = 'telephony-modem-vendor'   # 78-baseband-plan.md M6: shared-cache patch, iPad 6 modem profile for N66
ACTIVATION_INTERNAL = 'mobileactivationd-internal'   # 78-baseband-plan.md 40-41: force is_internal_build false (-42052 experiment)
ACTIVATION_HACTIVATE = 'mobileactivationd-hactivate'   # 78-baseband-plan.md 43: force should_hactivate true (activation bypass)


def build_prox17(project: Project) -> dict:
    """Mac only: the 21H461 backboardd with the proximity Placement branches NOPed, re-signed ad hoc, and its cdhash
    (system_patches; original from install-media/root.dmg mounted read-only). No phone."""
    from .system_patches import build
    receipt = build(project, PROX)
    say(f"backboardd (proximity patch) for disk1s8: sha256 {receipt['patched_sha256'][:16]}…, cdhash {receipt['cdhash']}.",
        'success')
    return receipt


def install_prox17(project: Project, ssh, writer: Project, *, restore=False):
    """Replace /usr/libexec/backboardd on disk1s8 with the proximity-patched build (original kept beside it as
    backboardd.plusra1n-orig), or put the original back. Only that one file on disk1s8 is written. Its cdhash is recorded
    (system-patch-backboardd-proximity); boot ios17 refuses until build ios17 --replace has put it in the trust cache."""
    from .system_patches import install
    install(project, ssh, PROX, restore=restore, verify=lambda: verify_target17(project, writer, ssh),
            restore_command='install17 prox-restore',
            after=' Rebuild the storage boot (build ios17 --replace) so its trust cache matches; boot ios17 refuses until then.')


def run(project: Project, step: str, port=2222):
    if step == 'gpu-build':
        build_gpu17(project)
        return
    if step == 'prox-build':
        build_prox17(project)
        return
    if step == 'wifi-build':
        from .wifi17 import build_wifi17
        build_wifi17(project, writer_project(project))
        return
    if step == 'modem-vendor-build':
        from .system_patches import build
        receipt = build(project, MODEM_VENDOR)
        say(f"Modem-vendor cache patch for disk1s8: sha256 {receipt['patched_sha256'][:16]}…, cdhash {receipt['cdhash']}.",
            'success')
        return
    if step == 'activation-internal-patch-build':
        from .system_patches import build
        receipt = build(project, ACTIVATION_INTERNAL)
        say(f"mobileactivationd internal-build patch for disk1s8: sha256 {receipt['patched_sha256'][:16]}…, cdhash "
            f"{receipt['cdhash']}.", 'success')
        return
    if step == 'activation-hactivate-build':
        from .system_patches import build
        receipt = build(project, ACTIVATION_HACTIVATE)
        say(f"mobileactivationd hactivation patch for disk1s8: sha256 {receipt['patched_sha256'][:16]}…, cdhash "
            f"{receipt['cdhash']}.", 'success')
        return
    if step == 'baseband-fw-build':
        from .basebandfw17 import build_basebandfw17
        build_basebandfw17(project)
        return
    if step == 'keyboard-build':
        from .keyboard17 import build_keyboard17
        build_keyboard17(project)
        return
    writer = writer_project(project)
    media = media17(project)
    ssh = InstallSSH(writer, port)
    with installation_lock(project), forward(writer, port):
        if step == 'rootfs':
            install_rootfs17(project, ssh, writer, media)
        elif step == 'cryptex':
            install_cryptex17(project, ssh, writer, media)
        elif step == 'patches':
            install_patches17(project, ssh, writer, media)
        elif step == 'check':
            check17(project, ssh, writer)
        elif step == 'gpu':
            install_gpu17(project, ssh, writer)
        elif step == 'gpu-remove':
            remove_gpu17(project, ssh, writer)
        elif step == 'prox':
            install_prox17(project, ssh, writer)
        elif step == 'prox-restore':
            install_prox17(project, ssh, writer, restore=True)
        elif step == 'wifi':
            from .wifi17 import install_wifi17
            install_wifi17(project, ssh, writer, verify=lambda: verify_target17(project, writer, ssh))
        elif step == 'wifi-remove':
            from .wifi17 import remove_wifi17
            remove_wifi17(project, ssh, writer, verify=lambda: verify_target17(project, writer, ssh))
        elif step == 'keyboard':
            from .keyboard17 import install_keyboard17
            install_keyboard17(project, ssh, writer, verify=lambda: verify_target17(project, writer, ssh))
        elif step == 'keyboard-remove':
            from .keyboard17 import remove_keyboard17
            remove_keyboard17(project, ssh, writer, verify=lambda: verify_target17(project, writer, ssh))
        elif step in ('modem-vendor', 'modem-vendor-restore'):
            from .system_patches import install
            install(project, ssh, MODEM_VENDOR, restore=step == 'modem-vendor-restore',
                    verify=lambda: verify_target17(project, writer, ssh), restore_command='install17 modem-vendor-restore',
                    after=' Rebuild the storage boot (build ios17 --replace) so its trust cache matches; boot ios17 '
                          'refuses until then.')
        elif step in ('activation-internal-patch', 'activation-internal-patch-restore'):
            from .system_patches import install
            install(project, ssh, ACTIVATION_INTERNAL, restore=step == 'activation-internal-patch-restore',
                    verify=lambda: verify_target17(project, writer, ssh),
                    restore_command='install17 activation-internal-patch-restore',
                    after=' Rebuild the storage boot (build ios17 --replace) so its trust cache trusts the re-signed '
                          'mobileactivationd; boot ios17 refuses until then.')
        elif step in ('activation-hactivate', 'activation-hactivate-restore'):
            from .system_patches import install
            install(project, ssh, ACTIVATION_HACTIVATE, restore=step == 'activation-hactivate-restore',
                    verify=lambda: verify_target17(project, writer, ssh),
                    restore_command='install17 activation-hactivate-restore',
                    after=' Rebuild the storage boot (build ios17 --replace) so its trust cache trusts the re-signed '
                          'mobileactivationd; boot ios17 refuses until then.')
        elif step == 'baseband-fw':
            from .basebandfw17 import install_basebandfw17
            install_basebandfw17(project, ssh, writer, verify=lambda: verify_target17(project, writer, ssh))
        elif step == 'baseband-fw-remove':
            from .basebandfw17 import remove_basebandfw17
            remove_basebandfw17(project, ssh, writer, verify=lambda: verify_target17(project, writer, ssh))
        elif step in ('data-probe', 'data', 'data-remove'):
            from .data17 import install_data17, probe_data17, remove_data17
            action = {'data-probe': probe_data17, 'data': install_data17, 'data-remove': remove_data17}[step]
            action(project, ssh, verify=lambda: verify_target17(project, writer, ssh))
        elif step in ('modem-block', 'modem-unblock'):
            from .modem17 import block_modem17
            block_modem17(project, ssh, writer, verify=lambda: verify_target17(project, writer, ssh),
                          restore=step == 'modem-unblock')
        else:
            install_rootfs17(project, ssh, writer, media)
            install_cryptex17(project, ssh, writer, media)
            install_patches17(project, ssh, writer, media)
            check17(project, ssh, writer)
