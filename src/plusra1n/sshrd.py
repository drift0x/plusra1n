"""Isolated two-stage builds derived from SSHRD_Script, with explicit sources."""

from __future__ import annotations

from .console import say

import hashlib
import json
import os
import platform
import plistlib
import re
import shutil
import struct
import socket
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from .confirm import confirm_action, require_confirmed
from .assets import asset, bootstrap_ticket
from .core import PortError, Project, digest_file, load_json, aside_name, publish_directory, publish_replacing, require, save_json
from .device import parse_query, query_device
from .firmware import fetch_bootstrap, resource
from .img4 import im4p_type, reticket, retag, split_image, wrap
from .trustcache import augment_trustcache
from .kernel import bootstrap_donor_folder, prepare_bootstrap_donor, reference


@contextmanager
def attached(project: Project, image: Path, mountpoint: Path, *, readonly=False):
    mountpoint.mkdir(parents=True, exist_ok=True)
    arguments = ["hdiutil", "attach", "-nobrowse", "-owners", "off", "-mountpoint", mountpoint]
    if readonly:
        arguments.append("-readonly")
    with open(image, 'rb') as stream:                      # a bare APFS container (e.g. iOS 17 Cryptex images)
        if stream.read(36)[32:36] == b'NXSB':
            arguments += ["-imagekey", "diskimage-class=CRawDiskImage"]
    project.run([*arguments, image], timeout=180)
    try:
        yield mountpoint
    finally:
        # Never continue with a possibly mounted, incomplete image.
        project.run(["hdiutil", "detach", mountpoint], timeout=90)


def ssh_archive(project: Project) -> Path:
    return asset(project, 'ssh.tar.gz')


def build_ramdisk(project: Project, role: str, work: Path, output: Path, ticket: bytes, *, source_im4p: Path | None = None):
    source = work / "source-ramdisk.dmg"
    writable = work / "ssh-ramdisk.dmg"
    image = source_im4p if source_im4p is not None else resource(project, role, "RestoreRamDisk")
    project.run([project.tool("img4"), "-i", image, "-o", source])
    with attached(project, source, work / "mount-source", readonly=True) as mount:
        # -copyuid root makes macOS ask for an administrator password (SecurityAgent dialog).
        # Root ownership is required: launchd plists and setuid tools on the ramdisk must be root-owned.
        say("macOS will now ask for an administrator password so the ramdisk files are owned by root. "
            "Approve it in the dialog; this step waits until you do.", 'warning')
        project.run(["hdiutil", "create", "-size", "384m", "-fs", "HFS+", "-layout", "NONE", "-format", "UDRW",
                     "-srcfolder", mount, "-copyuid", "root", writable], timeout=600)
    with attached(project, writable, work / "mount-ssh") as mount:
        project.run([project.tool("gtar"), "-x", "--no-overwrite-dir", "-f", ssh_archive(project), "-C", mount])
        require((mount / "usr/bin/mount_filesystems").is_file(), "The SSH payload does not provide mount_filesystems.")
        require((mount / "usr/local/bin/dropbear").is_file(), "The SSH payload does not provide Dropbear.")
        install_statfs_helper(project, work, mount / "usr/local/bin/plusra1n-statfs")
        install_statfs_helper(project, work, mount / "usr/local/bin/plusra1n-dmesg", name='plusra1n-dmesg')
    project.run(["hdiutil", "resize", "-sectors", "min", writable])
    make_image(project, writable, output, ticket, "rdsk", raw=True)


def install_statfs_helper(project: Project, work: Path, destination: Path, *, name='plusra1n-statfs'):
    """Build tools/statfs/<name>.c for arm64 iOS, ad-hoc sign it, and place it in the ramdisk. The SSHRDs have no
    df or dmesg: plusra1n-statfs feeds the install free-space preflight, plusra1n-dmesg reads the kernel log."""
    source = project.root / f'tools/statfs/{name}.c'
    require(source.is_file(), f'Missing tools/statfs/{name}.c.')
    binary = work / name
    # Shipped prebuilt (built and ad-hoc signed once by a developer with Xcode), keyed by the source and flags,
    # so end users need neither Xcode nor ldid. Rebuilt only when the source changes.
    flags = ['-arch', 'arm64', '-miphoneos-version-min=12.0', '-O2']
    # Signed with the same two entitlements as the SSH payload's own tools (platform-application, container-required
    # false): iOS 17's Sandbox kills an entitlement-less ad-hoc binary spawned from a shell ("only launchd is allowed to
    # spawn untrusted binaries", hardware 2026-12-04). The entitlements are part of the prebuilt key.
    entitlements = project.root / 'tools/statfs/helper-entitlements.plist'
    require(entitlements.is_file(), 'Missing tools/statfs/helper-entitlements.plist.')
    key = hashlib.sha256(' '.join(flags).encode() + b'\0' + source.read_bytes() + b'\0' +
                         entitlements.read_bytes()).hexdigest()[:24]
    prebuilt = Path(__file__).resolve().parents[2] / 'resources' / 'prebuilt' / 'ramdisk' / f'{name}-{key}'
    if prebuilt.is_file():
        shutil.copyfile(prebuilt, binary)
    else:
        require(shutil.which('xcrun') is not None and shutil.which('ldid') is not None,
                f'No prebuilt {name} for this source and Xcode/ldid are not installed. Reinstall Plusra1n.')
        project.run(['xcrun', '--sdk', 'iphoneos', 'clang', *flags, '-o', binary, source])
        project.run(['ldid', f'-S{entitlements}', binary])
        prebuilt.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(binary, prebuilt)
    shutil.copyfile(binary, destination)
    destination.chmod(0o755)


def make_image(project: Project, source: Path, output: Path, ticket: bytes, kind: str, *, raw=False):
    ticket_file = output.parent / "build.im4m"
    ticket_file.write_bytes(ticket)
    ticket_file.chmod(0o600)
    arguments = [project.tool("img4"), "-i", source, "-o", output, "-M", ticket_file, "-T", kind]
    if raw:
        arguments.append("-A")
    project.run(arguments)
    _, actual_ticket = split_image(output.read_bytes())
    require(actual_ticket == ticket, f"Ticket mismatch after building {output.name}.")


def receipt(project: Project, folder: Path, stage: str, ticket: bytes, identity: dict, extra=None):
    images = {}
    for path in sorted(folder.glob("*.img4")):
        _, actual_ticket = split_image(path.read_bytes())
        require(actual_ticket == ticket, f"Mixed IM4M inputs: {path.name}")
        images[path.name] = digest_file(path)
    record = {"stage": stage, "ecid": identity["ECID"], "cpid": identity["CPID"],
              "real_product": identity["PRODUCT"], "real_model": identity["MODEL"],
              "ticket_sha256": hashlib.sha256(ticket).hexdigest(), "images": images,
              "boot_args": project.profile["ramdisk_boot_args"], **(extra or {})}
    save_json(folder / "receipt.json", record)
    return record


def build_bootstrap(project: Project):
    require_confirmed(project)
    require(platform.system() == "Darwin", "The initial release builds ramdisks on macOS only.")
    # Verify all local resources before asking the phone to change state.
    fetch_bootstrap(project)
    for name in ["iBSS", "iBEC", "KernelCache", "DeviceTree", "RestoreRamDisk", "RestoreTrustCache"]:
        resource(project, "iphone7_bootstrap", name)
    prepare_bootstrap_donor(project)
    ssh_archive(project)
    ticket = bootstrap_ticket(project)
    destination = project.output / "bootstrap-15.6"
    require(not destination.exists(), f"Output already exists: {destination}")
    confirm_action("Decrypt and build the 15.6 SSHRD using the connected D10 in DFU mode. No partitions will be created.", "BUILD BOOTSTRAP")
    identity = query_device(project, require_dfu=True)
    project.run([project.tool("gaster"), "pwn"], private=True, timeout=90)
    parent = project.work / "build"
    parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="bootstrap-", dir=parent))
    images = work / "images"
    images.mkdir()
    try:
        for component, kind in [("iBSS", "ibss"), ("iBEC", "ibec")]:
            decoded, patched = work / f"{component}.dec", work / f"{component}.patched"
            project.run([project.tool("gaster"), "decrypt", resource(project, "iphone7_bootstrap", component), decoded])
            command = [project.tool("iBoot64Patcher"), decoded, patched]
            if component == "iBEC":
                command += ["-b", project.profile["ramdisk_boot_args"], "-n"]
            project.run(command)
            make_image(project, patched, images / f"{component}.img4", ticket, kind, raw=True)
        donor_folder = bootstrap_donor_folder(project)
        patched, patch = donor_folder / "kernel.sshrd.raw", donor_folder / "kernel.bpatch"
        source_kernel = resource(project, "iphone7_bootstrap", "KernelCache")
        ticket_file = images / "build.im4m"
        ticket_file.write_bytes(ticket)
        project.run([project.tool("img4"), "-i", source_kernel, "-o", images / "kernelcache.img4",
                     "-M", ticket_file, "-T", "rkrn", "-P", patch])
        # The migration donor is the SSHRD-patched kernel, not a pristine IPSW kernel.
        donor = work / "plusra1n-15.6-sshrd.raw"
        project.run([project.tool("img4"), "-i", images / "kernelcache.img4", "-o", donor])
        require(donor.read_bytes() == patched.read_bytes(), "Packed bootstrap kernel differs from the patcher output.")
        donor_hash = digest_file(donor, ("sha256",))["sha256"]
        expected_donor = load_json(project.profile_path("kernel-reference.json"))["research_input_raw_sha256"]["iphone7_bootstrap"]
        say(f"15.6 SSHRD-patched donor SHA256: {donor_hash}", 'success')
        say(f"Matches the historical research donor: {donor_hash == expected_donor}", 'success' if donor_hash == expected_donor else 'warning')
        make_image(project, resource(project, "iphone7_bootstrap", "DeviceTree"), images / "devicetree.img4", ticket, "rdtr")
        make_image(project, resource(project, "iphone7_bootstrap", "RestoreTrustCache"), images / "trustcache.img4", ticket, "rtsc")
        build_ramdisk(project, "iphone7_bootstrap", work, images / "ramdisk.img4", ticket)
        record = receipt(project, images, "bootstrap", ticket, identity, {"version": "15.6", "sep_loaded_by_mount_filesystems": True})
        publish_directory(images, destination)
        project.record("build-bootstrap", {"folder": str(destination), "receipt": record,
                       "patched_donor": str(donor), "patched_donor_sha256": donor_hash,
                       "historical_donor_match": donor_hash == expected_donor})
        say("15.6 bootstrap SSHRD built. Run 'boot bootstrap' when ready.", 'success')
    finally:
        # Retain failed build work for diagnosis; never remove a mounted directory.
        say(f"Build workspace retained: {work}", 'info')


A9_CPIDS = frozenset({'0x8000', '0x8003'})


def build_ios16_a9(project: Project, *, replace=False):
    """n66 16.1 SSHRD: the phone's own 15.8.8 iBSS/iBEC/devicetree (as booted by boot-stock-sshrd), the iPad 5
    16.1 restore ramdisk + trustcache, the NT6 research kernel, and the captured SEP. Phone-free; every image but
    the untouched SEP is re-ticketed with the captured device IM4M."""
    require(project.research and project.profile['device']['cpid'] in A9_CPIDS, 'This builder is for the A9 research targets.')
    require(platform.system() == 'Darwin', 'The ramdisk is built on macOS only.')
    identity = project.stage('device')['identity']
    capture = project.stage('capture')
    require(capture['ecid'] == identity['ECID'], 'Captured firmware belongs to a different ECID.')
    original_sep = Path(capture['sep'])
    require(digest_file(original_sep) == capture['sep_hashes'], 'Collected SEP image changed.')
    _, ticket = split_image(original_sep.read_bytes())
    require(ticket == Path(capture['ticket']).read_bytes() and hashlib.sha256(ticket).hexdigest() == capture.get('ticket_sha256'),
            'Captured device IM4M changed.')
    bundle, _, generic = check_stock_sshrd(project)
    chain = check_stock_chain(project, generic)
    require(chain is not None, 'No verified 15.8.8 iBSS/iBEC chain. Run boot-stock-sshrd once (it decrypts and keeps them).')
    kstage = project.stage('kernel')
    if kstage.get('ticket_kind') != 'captured-device' or not kstage.get('image'):
        raw_path = kstage.get('raw')
        require(bool(raw_path) and Path(raw_path).is_file(),
                'Re-package the kernel after capture: kernel-build --through NT7 --package.')
        say('Packaging rebuilt kernel with the captured device ticket...', 'info')
        from .kernel_image import package as package_kernel
        package_kernel(project, Path(raw_path))
        kstage = project.stage('kernel')
    kernel = reference(project)
    require(kstage.get('ticket_kind') == 'captured-device', 'Re-package the kernel after capture: kernel-build --through NT7 --package.')
    for name in ('RestoreRamDisk', 'RestoreTrustCache'):
        resource(project, 'ipad_target', name)
    destination = project.output / 'ios16-sshrd'
    previous = None
    if destination.exists():
        require(replace, f'Output already exists: {destination}. Use --replace to keep it aside and rebuild.')
        previous = destination          # stays in place (and bootable) until the new bundle is ready
    dt_patches = []
    # Optional per target (the TSMC targets have none); profile_path() would refuse a missing file.
    if (project.target_dir / 'devicetree-patches.json').is_file():
        spec = load_json(project.profile_path('devicetree-patches.json'))
        require(spec.get('schema') == 1, 'Unexpected devicetree-patches.json.')
        # Never a requires_touch_power entry (the Chestnut touch patch): this bundle never carries a touch kernel that
        # powers the chip (kernel_touch_17.POWERED_TOUCH_VARIANTS), so the patch would only change panel power sharing.
        dt_patches = [p for p in spec['patches'] if p.get('enabled', True) and not p.get('requires_touch_power')]
    parent = project.work / 'build'
    parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='ios16-a9-', dir=parent))
    try:
        images = work / 'images'
        images.mkdir()
        # The phone's own 15.8.8 bootchain and devicetree (patched/verified for the stock SSHRD), now device-ticketed.
        for name in ('iBSS.img4', 'iBEC.img4'):
            (images / name).write_bytes(reticket((chain / name).read_bytes(), ticket))
        if dt_patches:
            from .devicetree import apply_patches
            stock_dt = work / 'devicetree.stock.dtb'
            project.run([project.tool('img4'), '-i', bundle / 'devicetree.img4', '-o', stock_dt])
            patched_dt = work / 'devicetree.patched.dtb'
            patched_dt.write_bytes(apply_patches(stock_dt.read_bytes(), dt_patches))
            make_image(project, patched_dt, images / 'devicetree.img4', ticket, 'rdtr', raw=True)
        else:
            (images / 'devicetree.img4').write_bytes(reticket((bundle / 'devicetree.img4').read_bytes(), ticket))
        (images / 'sep.img4').write_bytes(original_sep.read_bytes())
        (images / 'kernelcache.img4').write_bytes(reticket(kernel.read_bytes(), ticket))
        make_image(project, resource(project, 'ipad_target', 'RestoreTrustCache'), images / 'trustcache.img4', ticket, 'rtsc')
        reused = None
        if previous is not None:
            try:
                old = check_images(previous)
            except PortError:
                old = None
            if old and old.get('stage') == 'ios16-sshrd' and old.get('ticket_sha256') == hashlib.sha256(ticket).hexdigest():
                shutil.copyfile(previous / 'ramdisk.img4', images / 'ramdisk.img4')   # verified by check_images above
                reused = str(aside_name(destination) / 'ramdisk.img4')   # where it will be kept
                say('Reusing the verified ramdisk from the previous bundle (no admin dialog needed).', 'info')
        if reused is None:
            build_ramdisk(project, 'ipad_target', work, images / 'ramdisk.img4', ticket)
        payload = split_image((images / 'kernelcache.img4').read_bytes())[0]
        require(hashlib.sha256(payload).hexdigest() == kstage['im4p_sha256'], 'The NT6 kernel IM4P changed during wrapping.')
        raw = work / 'final-kernel.raw'
        project.run([project.tool('img4'), '-i', images / 'kernelcache.img4', '-o', raw])
        require(digest_file(raw, ('sha256',))['sha256'] == kstage['raw_sha256'], 'Final kernel payload is not the NT6 build.')
        raw.unlink()
        record = receipt(project, images, 'ios16-sshrd', ticket, identity,
                         {'version': project.profile['target']['version'],
                          'resource_product': project.profile['target']['resource_product'],
                          'resource_model': project.profile['target']['resource_model'],
                          'bootchain': 'phone 15.8.8 iBSS/iBEC (stock-sshrd-chain) + phone 15.8.8 devicetree',
                          'kernel_raw_sha256': kstage['raw_sha256'], 'kernel_im4p_sha256': kstage['im4p_sha256'],
                          'research_unverified': True, 'device_preboot_hash': capture['preboot_hash'],
                          'devicetree_patches': [p['id'] for p in dt_patches], 'ramdisk_reused_from': reused})
        kept = publish_replacing(images, destination)
        if kept:
            say(f'Previous bundle kept aside (not deleted): {kept}', 'info')
    except BaseException:
        say(f'Build workspace retained: {work}', 'info')
        raise
    project.record('build-ios16-sshrd', {'folder': str(destination), 'receipt': record})
    say(f"n66 iOS 16.1 SSHRD built: phone 15.8.8 bootchain/DT, iPad 5 16.1 ramdisk, kernel raw {kstage['raw_sha256'][:12]}, "
        'captured SEP. RESEARCH, never boot-tested.', 'success')


def build_ios16(project: Project, *, replace=False):
    if project.research and project.profile['device']['cpid'] in A9_CPIDS:
        return build_ios16_a9(project, replace=replace)
    require(not replace, '--replace is only implemented for the A9 research builder.')
    require_confirmed(project)
    require(platform.system() == "Darwin", "The initial release builds ramdisks on macOS only.")
    capture = project.stage("capture")
    identity = project.stage("device")["identity"]
    require(capture["ecid"] == identity["ECID"], "Captured firmware belongs to a different ECID.")
    original_sep = Path(capture["sep"])
    require(digest_file(original_sep) == capture["sep_hashes"], "Collected SEP image changed.")
    _, ticket = split_image(original_sep.read_bytes())
    require(ticket == Path(capture["ticket"]).read_bytes(), "Captured IM4M changed.")
    bootstrap = Path(project.stage("build-bootstrap")["folder"])
    check_images(bootstrap)
    kernel = reference(project)
    for name in ["RestoreRamDisk", "RestoreTrustCache"]:
        resource(project, "ipad_target", name)
    destination = project.output / "ios16-sshrd"
    require(not destination.exists(), f"Output already exists: {destination}")
    parent = project.work / "build"
    parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="ios16-", dir=parent))
    images = work / "images"
    images.mkdir()
    # These are D10 bootstrap payloads, not iPad DFU/DT payloads.
    for name in ["iBSS.img4", "iBEC.img4", "devicetree.img4"]:
        (images / name).write_bytes(reticket((bootstrap / name).read_bytes(), ticket))
    (images / "sep.img4").write_bytes(original_sep.read_bytes())
    (images / "kernelcache.img4").write_bytes(reticket(kernel.read_bytes(), ticket))
    make_image(project, resource(project, "ipad_target", "RestoreTrustCache"), images / "trustcache.img4", ticket, "rtsc")
    build_ramdisk(project, "ipad_target", work, images / "ramdisk.img4", ticket)
    # IMG4 bytes change with the user's ticket; the compressed IM4P must not.
    require(split_image((images / "kernelcache.img4").read_bytes())[0] == split_image(kernel.read_bytes())[0],
            "The HC3 kernel IM4P changed during device-ticket wrapping.")
    raw = work / "final-kernel.raw"
    project.run([project.tool("img4"), "-i", images / "kernelcache.img4", "-o", raw])
    lock = load_json(project.profile_path("kernel-reference.json"))
    require(digest_file(raw, ("sha256",))["sha256"] == lock["raw_sha256"], "Final kernel payload is not byte-identical to HC3.")
    record = receipt(project, images, "ios16-sshrd", ticket, identity,
                     {"version": project.profile["target"]["version"], "resource_product": project.profile["target"]["resource_product"], "resource_model": project.profile["target"]["resource_model"],
                      "kernel_raw_sha256": lock["raw_sha256"], "device_ticket_sha384": capture["preboot_hash"]})
    publish_directory(images, destination)
    project.record("build-ios16-sshrd", {"folder": str(destination), "receipt": record})
    say("iOS 16.1 SSHRD built with D10 bootloaders/DT, stock SEP, device IM4M, and exact HC3 kernel payload.", 'success')


def check_images(folder: Path) -> dict:
    record = load_json(folder / "receipt.json")
    require(record.get("stage") in {"bootstrap", "ios16-sshrd", "ios16", "ios17"}, "Unrecognized boot bundle stage.")
    expected_names = {"iBSS.img4", "iBEC.img4", "devicetree.img4", "kernelcache.img4", "trustcache.img4", "ramdisk.img4"}
    if record["stage"] != "bootstrap":
        expected_names.add("sep.img4")
    if record['stage'] in ('ios16', 'ios17'):
        expected_names.remove('ramdisk.img4')
        require(record.get('boot_args', '').split().count('rd=disk1s8') == 1 and
                not any(arg.startswith(('rd=', 'rootdev=')) and arg != 'rd=disk1s8'
                        for arg in record['boot_args'].split()), 'Full iOS must boot disk1s8, never a ramdisk.')
    require(set(record["images"]) == expected_names, "The boot bundle does not contain exactly the required images.")
    for name, expected in record["images"].items():
        path = folder / name
        require(path.is_file() and digest_file(path) == expected, f"Boot image changed or missing: {name}")
        _, ticket = split_image(path.read_bytes())
        require(hashlib.sha256(ticket).hexdigest() == record["ticket_sha256"], f"Mixed ticket in {name}")
    return record


def retained_stock_ibec(project: Project) -> Path:
    """The decrypted 15.8.8 iBEC kept by build_stock_chain, found by the plaintext hash its receipt records."""
    record = load_json(project.output / 'stock-sshrd-chain' / 'receipt.json')
    expected = record['plaintext']['iBEC']
    for candidate in sorted((project.work / 'build').glob('stock-sshrd-chain-*/iBEC.dec')):
        if digest_file(candidate, ('sha256',))['sha256'] == expected:
            return candidate
    raise PortError('The decrypted stock iBEC is not retained. Move stock-sshrd-chain aside and run boot-stock-sshrd '
                    'once to decrypt it again.')


def build_system_a9(project: Project, *, replace=False):
    """n66 full-system bundle: the verified 16.1 SSHRD bundle without the ramdisk, iBEC re-patched for disk1s8."""
    require(project.research and project.profile['device']['cpid'] in A9_CPIDS, 'This builder is for the A9 research targets.')
    source = Path(project.stage('build-ios16-sshrd')['folder'])
    source_record = check_images(source)
    identity = project.stage('device')['identity']
    require(source_record['stage'] == 'ios16-sshrd' and source_record['ecid'] == identity['ECID'],
            'Build the 16.1 SSHRD for this phone first.')
    capture = project.stage('capture')
    _, ticket = split_image((source / 'sep.img4').read_bytes())
    require(capture['ecid'] == identity['ECID'] and ticket == Path(capture['ticket']).read_bytes(),
            'The full-system bundle must use this phone\'s captured ticket.')
    arguments = project.profile['system_boot_args']
    require(arguments.split().count('rd=disk1s8') == 1 and
            not any(arg.startswith(('rd=', 'rootdev=')) and arg != 'rd=disk1s8' for arg in arguments.split()),
            'Full-system boot arguments must select disk1s8 only.')
    decoded = retained_stock_ibec(project)
    destination = project.output / 'ios16'
    if destination.exists():
        require(replace, f'Output already exists: {destination}. Use --replace to keep it aside and rebuild.')
    parent = project.work / 'build'
    parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='ios16-a9-system-', dir=parent))
    images = work / 'images'
    images.mkdir()
    # Prove the retained plaintext reproduces the SSHRD iBEC exactly before trusting it for a new patch.
    original, reproduced = work / 'sshrd-ibec.raw', work / 'sshrd-ibec.reproduced'
    project.run([project.tool('img4'), '-i', source / 'iBEC.img4', '-o', original])
    project.run([project.tool('iBoot64Patcher'), decoded, reproduced, '-b', project.profile['ramdisk_boot_args'], '-n'])
    require(original.read_bytes() == reproduced.read_bytes(), 'Retained iBEC.dec does not reproduce the verified SSHRD iBEC.')
    patched = work / 'iBEC.disk1s8'
    project.run([project.tool('iBoot64Patcher'), decoded, patched, '-b', arguments, '-n'])
    require(arguments.encode() + b'\0' in patched.read_bytes(), 'The patched iBEC does not contain the requested boot arguments.')
    for name in ('iBSS.img4', 'devicetree.img4', 'trustcache.img4', 'sep.img4', 'kernelcache.img4'):
        shutil.copyfile(source / name, images / name)
    make_image(project, patched, images / 'iBEC.img4', ticket, 'ibec', raw=True)
    record = receipt(project, images, 'ios16', ticket, identity,
                     {'version': project.profile['target']['version'], 'boot_args': arguments, 'root_volume': '/dev/disk1s8',
                      'device_preboot_hash': capture['preboot_hash'], 'kernel_raw_sha256': source_record['kernel_raw_sha256'],
                      'devicetree_patches': source_record.get('devicetree_patches', []), 'research_unverified': True})
    check_images(images)
    publish_replacing(images, destination)
    project.record('build-ios16', {'folder': str(destination), 'receipt': record})
    say(f"n66 full iOS 16.1 boot bundle built: disk1s8, kernel raw {source_record['kernel_raw_sha256'][:12]} with the "
        'SSHRD\'s SEP/DT, no ramdisk. RESEARCH.', 'success')
    return record


def build_system(project: Project, *, replace=False):
    """Reuse the verified 16.1 bundle, rebuilding only the D10 iBEC arguments."""
    if project.research and project.profile['device']['cpid'] in A9_CPIDS:
        return build_system_a9(project, replace=replace)
    require(not replace, '--replace is only implemented for the A9 research builders.')
    require_confirmed(project)
    source = Path(project.stage('build-ios16-sshrd')['folder'])
    source_record = check_images(source)
    identity = project.stage('device')['identity']
    require(source_record['stage'] == 'ios16-sshrd' and source_record['ecid'] == identity['ECID'],
            'Build the 16.1 SSHRD for this phone first.')
    capture = project.stage('capture')
    _, ticket = split_image((source / 'sep.img4').read_bytes())
    require(capture['ecid'] == identity['ECID'] and ticket == Path(capture['ticket']).read_bytes(),
            'The full-iOS bundle must use this phone\'s captured ticket.')
    destination = project.output / 'ios16'
    require(not destination.exists(), f'Output already exists: {destination}')
    # Retained stock plaintext from the bootstrap build avoids needing a second
    # DFU decryption. Reproduce the original patch before trusting this input.
    bootstrap_stage = project.stage('build-bootstrap')
    bootstrap = Path(bootstrap_stage['folder'])
    check_images(bootstrap)
    decoded = Path(bootstrap_stage['patched_donor']).parent / 'iBEC.dec'
    require(decoded.is_file(), 'Missing retained bootstrap iBEC.dec. Rebuild the bootstrap before creating full-iOS boot files.')
    parent = project.work / 'build'
    parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='ios16-system-', dir=parent))
    images = work / 'images'
    images.mkdir()
    original = work / 'bootstrap-ibec.raw'
    reproduced = work / 'bootstrap-ibec.reproduced'
    project.run([project.tool('img4'), '-i', bootstrap / 'iBEC.img4', '-o', original])
    project.run([project.tool('iBoot64Patcher'), decoded, reproduced,
                 '-b', project.profile['ramdisk_boot_args'], '-n'])
    require(original.read_bytes() == reproduced.read_bytes(), 'Retained iBEC.dec does not reproduce the verified bootstrap iBEC.')
    arguments = project.profile['system_boot_args']
    require(arguments.split().count('rd=disk1s8') == 1 and
            not any(arg.startswith(('rd=', 'rootdev=')) and arg != 'rd=disk1s8' for arg in arguments.split()),
            'Full-system boot arguments must select disk1s8 only.')
    patched = work / 'iBEC.disk1s8'
    project.run([project.tool('iBoot64Patcher'), decoded, patched, '-b', arguments, '-n'])
    require(arguments.encode() + b'\0' in patched.read_bytes(), 'The patched iBEC does not contain the requested boot arguments.')
    for name in ('iBSS.img4', 'devicetree.img4', 'trustcache.img4', 'sep.img4', 'kernelcache.img4'):
        shutil.copyfile(source / name, images / name)
    make_image(project, patched, images / 'iBEC.img4', ticket, 'ibec', raw=True)
    record = receipt(project, images, 'ios16', ticket, identity,
                     {'version': project.profile['target']['version'], 'boot_args': arguments, 'root_volume': '/dev/disk1s8',
                      'device_ticket_sha384': capture['preboot_hash'],
                      'kernel_raw_sha256': source_record['kernel_raw_sha256']})
    check_images(images)
    publish_directory(images, destination)
    project.record('build-ios16', {'folder': str(destination), 'receipt': record})
    say('Full iOS 16.1 boot bundle built: disk1s8, unchanged HC3 kernel, no AVE and no ramdisk.', 'success')


def installed_systems(project: Project) -> dict:
    """{'ios16': newest install-rootfs time, 'ios17': newest install17-rootfs time} over this board's targets (ISO strings)."""
    board = project.target.split('-')[0]
    found = {'ios16': '', 'ios17': ''}
    for folder in sorted((project.root / 'work/targets').glob(f'{board}-*')):
        state = folder / 'state.json'
        if not state.is_file():
            continue
        try:
            stages = json.loads(state.read_text()).get('stages', {})
        except ValueError:
            continue
        for key, slot in (('install-rootfs', 'ios16'), ('install17-rootfs', 'ios17')):
            at = (stages.get(key) or {}).get('at') or ''
            found[slot] = max(found[slot], at)
    return found


def require_ios16_on_disk(project: Project):
    """disk1s8 holds one system. install17 replaces iOS 16 with iOS 17, so an iOS 16 full-system boot afterwards would run
    the iOS 16 kernel against the iOS 17 system (and a full boot mounts volumes writable): refused until iOS 16 is
    installed again (2026-12-12, app cleanup)."""
    systems = installed_systems(project)
    require(not systems['ios17'] or systems['ios16'] > systems['ios17'],
            f"disk1s8 holds iOS 17 (installed {systems['ios17'][:16].replace('T', ' ')}), not iOS 16; the iOS 16 full-system "
            'boot is refused. Boot iOS 17 instead, or reinstall iOS 16 first.')


def boot(project: Project, stage: str, *, port=2222, plan=False, wait_ssh=True, kernel_from=None, panic_reboot=False,
         panic_hold=False, verbose=False):
    require(kernel_from is None or stage == 'ios16-sshrd', '--kernel-from only applies to ios16-sshrd.')
    require(not (panic_reboot or panic_hold) or stage == 'ios16', '--panic-reboot/--panic-hold apply to the full-system boot (ios16) only.')
    if stage == 'ios16-sshrd' and project.research and project.profile['device']['cpid'] in A9_CPIDS:
        return boot_ios16_sshrd_a9(project, port=port, plan=plan, wait_ssh=wait_ssh, kernel_from=kernel_from)
    if stage == 'ios16':
        require_ios16_on_disk(project)
    if stage == 'ios16' and project.research and project.profile['device']['cpid'] in A9_CPIDS:
        return boot_ios16_a9(project, plan=plan, panic_reboot=panic_reboot, panic_hold=panic_hold, verbose=verbose)
    require(not plan, '--plan is only implemented for the A9 research boots.')
    require_confirmed(project)
    state_name = 'build-' + stage
    if stage == 'ios16':
        installed = project.stage('install-rootfs')
        require(project.stage('install-finalize')['installation_id'] == installed['installation_id'],
                'Run install finalize for this installation before the first full-iOS boot.')
    folder = (system_boot_folder(project, verbose=verbose, panic_reboot=panic_reboot, panic_hold=panic_hold)
              if stage == 'ios16' else Path(project.stage(state_name)["folder"]))
    record = check_images(folder)
    require(record['stage'] == stage, 'Boot bundle stage mismatch.')
    confirm_action(f"Boot {stage} on the same iPhone. This changes its running boot state but does not format storage.",
                   'BOOT IOS16' if stage == 'ios16' else 'BOOT RAMDISK')
    identity = query_device(project, require_dfu=True)
    require(identity["ECID"] == record["ecid"], "Boot artifacts were created for another phone.")
    project.run([project.tool("gaster"), "pwn"], private=True, timeout=90)
    project.run([project.tool("gaster"), "reset"], private=True)
    def recovery(*args):
        project.run([project.tool("irecovery"), "-i", identity["ECID"], *args], private=True, timeout=120, live=True)
    recovery("-f", folder / "iBSS.img4")
    time.sleep(2)
    recovery("-f", folder / "iBEC.img4")
    recovery("-c", "go")
    time.sleep(2)
    if stage != 'ios16':
        recovery("-f", folder / "ramdisk.img4")
        recovery("-c", "ramdisk")
    recovery("-f", folder / "devicetree.img4")
    recovery("-c", "devicetree")
    if stage == 'ios16':
        recovery('-f', folder / 'trustcache.img4')
        recovery('-c', 'firmware')
    if stage != "bootstrap":
        recovery("-f", folder / "sep.img4")
        recovery("-c", "rsepfirmware")
    if stage != 'ios16':
        recovery("-f", folder / "trustcache.img4")
        recovery("-c", "firmware")
    recovery("-f", folder / "kernelcache.img4")
    recovery("-c", "bootx")
    project.record('boot-' + stage,
                   {"ecid": identity["ECID"], "commands_sent": True, "ssh_verified": False})
    if stage == 'ios16':
        say('Full-iOS boot commands sent. Allow first-boot migration to finish, then connect with ./run.sh ssh --system.', 'success')
        say('Built-in iOS apps may crash after migration. This is a known issue; delete the affected apps and download them again from the App Store to fix it.', 'warning')
    else:
        say("Boot commands sent. This does not prove the ramdisk has booted; verify SSH before collecting files.", 'success')


@contextmanager
def forward(project: Project, port: int, *, use_existing=False, clear_leftover=True, remote_port=22):
    """USB forward 127.0.0.1:<port> -> phone:<remote_port> (22 = the boot SSH; 2223 = the iOS 17 launchd SSH)."""
    require(1 <= port <= 65535 and 1 <= remote_port <= 65535, "Invalid port.")
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.3):
            occupied = True
    except OSError:
        occupied = False
    if occupied and not use_existing and clear_leftover:
        # A leftover of our own (an engine run that was stopped can leave its `iproxy <port> 22` behind): clear it.
        # Anything else on the port is left alone.
        own = subprocess.run(['pgrep', '-f', f'iproxy {port} {remote_port}$'], capture_output=True, text=True).stdout.split()
        if own:
            subprocess.run(['kill', *own], capture_output=True)
            time.sleep(1)
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.3):
                    occupied = True
            except OSError:
                occupied = False
            if not occupied:
                say(f'Cleared a leftover USB forward on port {port}.', 'warning')
    if occupied:
        require(use_existing, f"Port {port} is already in use. Keep its owner untouched; choose another port or explicitly use --existing-forward.")
        yield
        return
    process = subprocess.Popen([project.tool("iproxy"), str(port), str(remote_port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            require(process.poll() is None, "iproxy exited before opening the local port.")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.3):
                    break
            except OSError:
                time.sleep(0.2)
        else:
            require(False, "iproxy did not open the local port in time.")
        yield
    finally:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def prepare_stock_sshrd(project: Project):
    """Phone-free half of the first stock-15.8.8 SSHRD validation boot (n66 research targets).

    Builds the four images that are NOT GID-encrypted (kernel, ramdisk, devicetree, trustcache)
    from the phone's own stock IPSW, wrapped with the bundled generic per-CPID ticket (valid in
    pwned DFU, where the IM4M signature is not checked). iBSS/iBEC are AES-GID encrypted, so they
    are decrypted on the phone at boot time; this step never touches the phone. The boot kernel is
    the phone's stock kernelcache run through KPlooshFinder once (SSHRD_Script's own patcher),
    so no ported transplant code runs on this first boot."""
    require(project.research, 'The stock SSHRD validation boot is a research-target aid.')
    role = 'iphone7_bootstrap'  # inherited name: this phone's own stock firmware
    ticket = bootstrap_ticket(project)
    for name in ['iBSS', 'iBEC', 'KernelCache', 'DeviceTree', 'RestoreRamDisk', 'RestoreTrustCache']:
        resource(project, role, name)
    ssh_archive(project)
    destination = project.output / 'stock-sshrd'
    require(not destination.exists(), f'Output already exists: {destination}')
    parent = project.work / 'build'
    parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='stock-sshrd-', dir=parent))
    images = work / 'images'
    images.mkdir()
    try:
        # Boot kernel: stock kernelcache + KPlooshFinder, in a path of its own (never the shared
        # transplant-donor path, which NT1 uses for the PRISTINE 15.8.8 kernel).
        raw, patched, patch = work / 'kernel.raw', work / 'kernel.patched', work / 'kernel.bpatch'
        source_kernel = resource(project, role, 'KernelCache')
        project.run([project.tool('img4'), '-i', source_kernel, '-o', raw])
        project.run([project.tool('KPlooshFinder'), raw, patched])
        project.run([project.tool('kerneldiff'), raw, patched, patch])
        ticket_file = images / 'build.im4m'
        ticket_file.write_bytes(ticket)
        ticket_file.chmod(0o600)
        project.run([project.tool('img4'), '-i', source_kernel, '-o', images / 'kernelcache.img4',
                     '-M', ticket_file, '-T', 'rkrn', '-P', patch])
        roundtrip = work / 'kernel.roundtrip'
        project.run([project.tool('img4'), '-i', images / 'kernelcache.img4', '-o', roundtrip])
        require(roundtrip.read_bytes() == patched.read_bytes(), 'Packed stock kernel differs from the patcher output.')
        make_image(project, resource(project, role, 'DeviceTree'), images / 'devicetree.img4', ticket, 'rdtr')
        make_image(project, resource(project, role, 'RestoreTrustCache'), images / 'trustcache.img4', ticket, 'rtsc')
        build_ramdisk(project, role, work, images / 'ramdisk.img4', ticket)
        built = {}
        for path in sorted(images.glob('*.img4')):
            _, actual_ticket = split_image(path.read_bytes())
            require(actual_ticket == ticket, f'Mixed IM4M in {path.name}')
            built[path.name] = digest_file(path)
        record = {'stage': 'stock-sshrd-prep', 'phone_free': True, 'boot_kernel': 'stock-15.8.8-KPlooshFinder',
                  'ticket_kind': 'bundled-generic-cpid', 'ticket_sha256': hashlib.sha256(ticket).hexdigest(),
                  'cpid': project.profile['device']['cpid'], 'images_built_without_phone': built,
                  'on_phone_remaining': ['gaster pwn', 'gaster decrypt iBSS', 'gaster decrypt iBEC',
                                         'iBoot64Patcher iBEC with ramdisk_boot_args', 'assemble + boot'],
                  'boot_args': project.profile['ramdisk_boot_args'], 'sep_loaded': False}
        save_json(images / 'receipt.json', record)
        publish_directory(images, destination)
        project.record('prepare-stock-sshrd', {'folder': str(destination), 'receipt': record})
        say('Stock SSHRD prepared WITHOUT the phone: kernel (stock 15.8.8 + KPlooshFinder), ramdisk, '
            'devicetree and trustcache are wrapped with the generic ticket.', 'success')
        say('Remaining steps need the phone in pwned DFU (iBSS/iBEC are GID-encrypted). STOP here and '
            'ask the user before connecting the phone.', 'warning')
        say(f'Prepared bundle: {destination}', 'info')
        return record
    except BaseException:
        say(f'Build workspace retained: {work}', 'info')
        raise


# ---------------------------------------------------------------------------
# Stock-15.8.8 SSHRD validation boot (n66 research targets).
#
# Sequence and per-chip rules follow the pinned SSHRD_Script (d99ec4a, sshrd.sh 'boot'):
#   gaster pwn; gaster reset; iBSS; sleep 2; iBEC; [go: A10/A11 ONLY]; sleep 2;
#   ramdisk; devicetree; trustcache (iOS >= 11 on non-T8012 chips); kernelcache; bootx.
# A9 (0x8000/0x8003) iBSS jumps to iBEC as soon as it is received, so 'go' is NOT sent there.

STOCK_SSHRD_IMAGES = ('devicetree.img4', 'kernelcache.img4', 'ramdisk.img4', 'trustcache.img4')
STOCK_CHAIN_IMAGES = ('iBSS.img4', 'iBEC.img4')
# SSHRD_Script sends 'go' after iBEC only on these chips.
GO_AFTER_IBEC_CPIDS = frozenset({'0x8010', '0x8011', '0x8012', '0x8015'})
STOCK_SSHRD_TOOLS = ('gaster', 'irecovery', 'iBoot64Patcher', 'img4', 'iproxy', 'sshpass')


def check_ramdisk_boot_args(arguments: str):
    words = arguments.split()
    require(words.count('rd=md0') == 1 and not any(word.startswith(('rd=', 'rootdev=')) and word != 'rd=md0'
                                                      for word in words),
            'The stock SSHRD must boot the ramdisk (rd=md0) and nothing else.')


def check_stock_sshrd(project: Project, name: str = 'stock-sshrd') -> tuple[Path, dict, bytes]:
    """Verify the phone-free bundle from prepare-stock-sshrd (or its no-storage variant). Reads files only."""
    require(project.research, 'The stock SSHRD validation boot is a research-target aid.')
    require(name in ('stock-sshrd', STOCK_NOSTORAGE), f'Unknown stock SSHRD bundle {name!r}.')
    folder = project.output / name
    require((folder / 'receipt.json').is_file(), f'No stock SSHRD bundle at {folder}. Run prepare-stock-sshrd first.')
    record = load_json(folder / 'receipt.json')
    require(record.get('stage') == 'stock-sshrd-prep' and record.get('sep_loaded') is False,
            'Unrecognized stock SSHRD receipt.')
    require(record.get('cpid') == project.profile['device']['cpid'], 'The stock SSHRD bundle was built for another chip.')
    ticket = bootstrap_ticket(project)
    require(record.get('ticket_sha256') == hashlib.sha256(ticket).hexdigest(),
            'The stock SSHRD bundle does not use this target\'s generic ticket.')
    require(record.get('boot_args') == project.profile['ramdisk_boot_args'],
            'The stock SSHRD boot arguments differ from the target profile.')
    check_ramdisk_boot_args(record['boot_args'])
    images = record.get('images_built_without_phone', {})
    require(set(images) == set(STOCK_SSHRD_IMAGES), 'The stock SSHRD bundle does not contain exactly the four phone-free images.')
    for name, expected in images.items():
        path = folder / name
        require(path.is_file() and digest_file(path) == expected, f'Stock SSHRD image changed or missing: {name}')
        _, actual = split_image(path.read_bytes())
        require(actual == ticket, f'Mixed ticket in {name}')
    if folder.name == STOCK_NOSTORAGE:
        require(record.get('variant') == 'nostorage' and record.get('devicetree_holds') == [list(h) for h in STORAGE_HOLDS],
                'The no-storage stock SSHRD receipt does not list exactly the reviewed devicetree holds.')
    return folder, record, ticket


# 78 section 20: the stock 15.8.8 SSHRD with the phone's storage hidden, so the RAM-only SEP baseline (sep-ram-stock)
# runs where no NVMe, Effaceable or real xART exists, as plan 76 requires for formatting a RAM disk. Same-length
# compatible renames: only AppleS8000PCIe matches 'apcie,s8000' and only AppleNVMeMMU matches 'nvme-mmu,s8000' in the
# 15.8.8 kernel, so the PCIe complex (NVMe s3e, Wi-Fi, modem) never comes up. Kernel, ramdisk and trust cache are the
# stock bundle's files, byte for byte.
STOCK_NOSTORAGE = 'stock-sshrd-nostorage'
STORAGE_HOLDS = (('/device-tree/arm-io/apcie', 'compatible', 'apcie,s8000', 'apcie,h8000'),
                 ('/device-tree/arm-io/nvme-mmu0', 'compatible', 'nvme-mmu,s8000', 'nvme-mmu,h8000'))


def prepare_stock_sshrd_nostorage(project: Project):
    """Phone-free: the stock 15.8.8 SSHRD bundle with only its devicetree changed (STORAGE_HOLDS). Never touches the
    phone. The stock bundle must exist and verify first."""
    from .devicetree import parse, replace_string_entry
    stock, record, ticket = check_stock_sshrd(project)
    destination = project.output / STOCK_NOSTORAGE
    require(not destination.exists(), f'Output already exists: {destination}')
    parent = project.work / 'build'
    parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='stock-sshrd-nostorage-', dir=parent))
    images = work / 'images'
    images.mkdir()
    try:
        for name in ('kernelcache.img4', 'ramdisk.img4', 'trustcache.img4'):
            shutil.copyfile(stock / name, images / name)
        dtb = work / 'devicetree.dtb'
        project.run([project.tool('img4'), '-i', stock / 'devicetree.img4', '-o', dtb])
        original = dtb.read_bytes()
        patched = original
        for path, prop, old, new in STORAGE_HOLDS:
            patched = replace_string_entry(patched, path, prop, old, new)
        require(len(patched) == len(original), 'The devicetree size changed.')
        changed = sum(1 for a, b in zip(original, patched) if a != b)
        require(changed == 2, f'Expected exactly two changed devicetree bytes (s->h twice), found {changed}.')
        comps = {n['path']: n['props'].get('compatible', b'') for n in parse(patched)}
        require(b'apcie,s8000' not in b'|'.join(comps.values()) and b'nvme-mmu,s8000' not in b'|'.join(comps.values()),
                'A storage compatible string is still present after the holds.')
        (work / 'devicetree.patched.dtb').write_bytes(patched)
        make_image(project, work / 'devicetree.patched.dtb', images / 'devicetree.img4', ticket, 'rdtr', raw=True)
        roundtrip = work / 'devicetree.roundtrip'
        project.run([project.tool('img4'), '-i', images / 'devicetree.img4', '-o', roundtrip])
        require(roundtrip.read_bytes() == patched, 'The packed devicetree does not decode to the patched one.')
        built = {}
        for path in sorted(images.glob('*.img4')):
            _, actual_ticket = split_image(path.read_bytes())
            require(actual_ticket == ticket, f'Mixed IM4M in {path.name}')
            built[path.name] = digest_file(path)
        for name in ('kernelcache.img4', 'ramdisk.img4', 'trustcache.img4'):
            require(built[name] == record['images_built_without_phone'][name], f'{name} differs from the stock bundle.')
        new_record = {**record, 'images_built_without_phone': built, 'variant': 'nostorage',
                      'devicetree_holds': [list(h) for h in STORAGE_HOLDS], 'stock_devicetree': stock.name}
        save_json(images / 'receipt.json', new_record)
        ticket_file = images / 'build.im4m'
        ticket_file.write_bytes(ticket)
        ticket_file.chmod(0o600)
        publish_directory(images, destination)
        project.record('prepare-stock-sshrd-nostorage', {'folder': str(destination), 'receipt': new_record})
        say('Stock SSHRD (no storage) prepared WITHOUT the phone: stock kernel, ramdisk and trust cache; devicetree '
            'holds apcie,s8000 and nvme-mmu,s8000, so no NVMe, Effaceable or real xART exists on that boot.', 'success')
        return new_record
    finally:
        shutil.rmtree(work, ignore_errors=True)


def check_stock_chain(project: Project, ticket: bytes) -> Path | None:
    """Return the retained, verified iBSS/iBEC from an earlier boot, or None if there is none."""
    folder = project.output / 'stock-sshrd-chain'
    if not (folder / 'receipt.json').is_file():
        return None
    record = load_json(folder / 'receipt.json')
    require(record.get('stage') == 'stock-sshrd-chain' and record.get('cpid') == project.profile['device']['cpid'],
            'Unrecognized stock iBSS/iBEC receipt.')
    require(record.get('boot_args') == project.profile['ramdisk_boot_args'],
            'Retained iBEC was patched with other boot arguments; move stock-sshrd-chain aside to rebuild it.')
    require(set(record.get('images', {})) == set(STOCK_CHAIN_IMAGES), 'Retained chain is incomplete.')
    for name, expected in record['images'].items():
        path = folder / name
        require(path.is_file() and digest_file(path) == expected, f'Retained chain image changed or missing: {name}')
        _, actual = split_image(path.read_bytes())
        require(actual == ticket, f'Mixed ticket in retained {name}')
    return folder


def a9_boot_sequence(bootchain: Path, images: Path, cpid: str, *, sep: bool, ramdisk: bool = True) -> list[tuple]:
    """Device steps after 'gaster pwn' + 'gaster reset' for an A9-style chain, as data (tested without a phone)."""
    # After iBSS there is NO Recovery mode to wait for: on checkm8 the pwned bootrom jumps to iBSS,
    # which re-presents a DFU/upload interface and takes iBEC via 'irecovery -f' (SSHRD_Script d99ec4a
    # just does `-f iBSS; sleep 2; -f iBEC`). Recovery mode only appears once iBEC runs, so the wait
    # belongs after iBEC, not after iBSS (session 3 stall, fixed session 4; see PORTING_NOTES).
    steps = [('send', bootchain / 'iBSS.img4'), ('sleep', 2),
             ('send', bootchain / 'iBEC.img4')]
    if cpid in GO_AFTER_IBEC_CPIDS:
        steps.append(('command', 'go'))
    steps += [('sleep', 2), ('wait', 'Recovery')]
    if ramdisk:
        steps += [('send', images / 'ramdisk.img4'), ('command', 'ramdisk'),
                  ('send', images / 'devicetree.img4'), ('command', 'devicetree')]
        if sep:
            # Same place as the iPhone 7 16.1 SSHRD boot: after the devicetree, before trustcache and kernel.
            steps += [('send', images / 'sep.img4'), ('command', 'rsepfirmware')]
        steps += [('send', images / 'trustcache.img4'), ('command', 'firmware')]
    else:
        # Full system (iPhone 7 ios16 order): devicetree, trustcache, SEP, kernel; no ramdisk.
        steps += [('send', images / 'devicetree.img4'), ('command', 'devicetree'),
                  ('send', images / 'trustcache.img4'), ('command', 'firmware')]
        if sep:
            steps += [('send', images / 'sep.img4'), ('command', 'rsepfirmware')]
    steps += [('send', images / 'kernelcache.img4'), ('command', 'bootx')]
    return steps


def stock_boot_sequence(bundle: Path, chain: Path, cpid: str, *, sep: Path | None = None) -> list[tuple]:
    """The exact device steps after 'gaster pwn' + 'gaster reset', as data (tested without a phone). With `sep`
    (research, --with-sep), the captured SEP image is also sent, at the same point as in the 16.1 SSHRD."""
    steps = a9_boot_sequence(chain, bundle, cpid, sep=False)
    if sep is None:
        return steps
    at = steps.index(('command', 'devicetree')) + 1
    return steps[:at] + [('send', sep), ('command', 'rsepfirmware')] + steps[at:]


def describe_stock_boot(project: Project, bundle: Path, chain: Path | None, port: int, sep: Path | None = None) -> list[str]:
    cpid = project.profile['device']['cpid']
    lines = ['irecovery -q: require the same phone (%s / %s / CPID %s) in DFU mode'
             % (project.profile['device']['product'], project.profile['device']['model'], cpid),
             'gaster pwn  (checkm8; bootrom exploit in RAM only, nothing is written to the phone)']
    if chain is None:
        lines += ['gaster decrypt iBSS and iBEC (stock 15.8.8, with the phone\'s GID key)',
                  'iBoot64Patcher iBSS; iBoot64Patcher iBEC -b "%s" -n' % project.profile['ramdisk_boot_args'],
                  'img4 -A: wrap both with the generic %s ticket; keep them in output/.../stock-sshrd-chain' % cpid]
    else:
        lines.append(f'reuse verified iBSS/iBEC from {chain}')
    lines.append('gaster reset')
    placeholder = chain or project.output / 'stock-sshrd-chain'
    for kind, value in stock_boot_sequence(bundle, placeholder, cpid, sep=sep):
        lines.append({'send': lambda v: f'irecovery -f {v}', 'command': lambda v: f'irecovery -c {v}',
                      'sleep': lambda v: f'wait {v} s', 'wait': lambda v: f'wait until the phone shows up in {v} mode'}[kind](value))
    lines += [f'iproxy {port} 22, then SSH root@127.0.0.1:{port} (password alpine) until it answers, up to 180 s',
              'nothing is mounted, formatted or written; a normal reboot returns to stock iOS 15.8.8']
    return lines


def wait_for_mode(project: Project, ecid: str, mode: str, timeout=30):
    deadline = time.monotonic() + timeout
    while True:
        try:
            result = project.run([project.tool('irecovery'), '-i', ecid, '-q'], private=True, timeout=10,
                                 label=f'irecovery -q (waiting for {mode})')
            identity = parse_query(result.stdout)
            if identity['ECID'] == ecid and identity['MODE'].lower() == mode.lower():
                return identity
        except PortError:
            pass
        require(time.monotonic() < deadline, f'The phone did not come back in {mode} mode within {timeout} s. '
                'Nothing was written; hold Side + Home to force a restart.')
        time.sleep(1)


def build_stock_chain(project: Project, ticket: bytes) -> Path:
    """Decrypt (needs the pwned phone) and patch the stock iBSS/iBEC, then retain them."""
    role = 'iphone7_bootstrap'
    parent = project.work / 'build'
    parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='stock-sshrd-chain-', dir=parent))
    images = work / 'images'
    images.mkdir()
    arguments = project.profile['ramdisk_boot_args']
    record = {'stage': 'stock-sshrd-chain', 'cpid': project.profile['device']['cpid'], 'boot_args': arguments,
              'ticket_sha256': hashlib.sha256(ticket).hexdigest(), 'plaintext': {}}
    for component, kind in (('iBSS', 'ibss'), ('iBEC', 'ibec')):
        decoded, patched = work / f'{component}.dec', work / f'{component}.patched'
        project.run([project.tool('gaster'), 'decrypt', resource(project, role, component), decoded], private=True, timeout=90)
        require(decoded.is_file() and decoded.stat().st_size > 0, f'gaster did not decrypt {component}.')
        command = [project.tool('iBoot64Patcher'), decoded, patched]
        if component == 'iBEC':
            command += ['-b', arguments, '-n']
        project.run(command)
        if component == 'iBEC':
            require(arguments.encode() + b'\0' in patched.read_bytes(), 'The patched iBEC does not contain the boot arguments.')
        make_image(project, patched, images / f'{component}.img4', ticket, kind, raw=True)
        record['plaintext'][component] = digest_file(decoded, ('sha256',))['sha256']
    record['images'] = {name: digest_file(images / name) for name in STOCK_CHAIN_IMAGES}
    save_json(images / 'receipt.json', record)
    destination = project.output / 'stock-sshrd-chain'
    publish_directory(images, destination)
    say(f'Stock iBSS/iBEC decrypted, patched and kept for later boots: {destination} (plaintext in {work})', 'success')
    return destination


def watchdog_boot_args(arguments: str) -> str:
    """The ramdisk boot arguments with the watchdog left on (wdt=-1 removed), for the reboot experiment."""
    words = arguments.split()
    require(words.count('wdt=-1') == 1, 'The ramdisk boot arguments do not disable the watchdog; nothing to remove.')
    return ' '.join(w for w in words if w != 'wdt=-1')


def panic_reboot_boot_args(arguments: str) -> str:
    """H7 research: the ramdisk boot arguments without debug=, panic-wait-forever=1 and wdt=-1, so a kernel panic
    reboots the phone (and can leave its panic string) instead of waiting forever in the debugger."""
    words = arguments.split()
    debug = [w for w in words if w.startswith('debug=')]
    require(len(debug) == 1 and words.count('panic-wait-forever=1') == 1 and words.count('wdt=-1') == 1,
            'The ramdisk boot arguments do not carry exactly one debug=, panic-wait-forever=1 and wdt=-1.')
    return ' '.join(w for w in words if w not in (debug[0], 'panic-wait-forever=1', 'wdt=-1'))


def panic_hold_boot_args(arguments: str) -> str:
    """H7 research: only debug= removed. panic-wait-forever=1 keeps a panic on screen (no reboot), and without the
    debugger flags the kernel prints the panic text instead of blanking the screen (what we saw with debug=0x2014e)."""
    words = arguments.split()
    debug = [w for w in words if w.startswith('debug=')]
    require(len(debug) == 1 and words.count('panic-wait-forever=1') == 1,
            'The ramdisk boot arguments do not carry exactly one debug= and panic-wait-forever=1.')
    return ' '.join(w for w in words if w != debug[0])


def build_panic_hold_chain(project: Project, chain: Path, ticket: bytes) -> Path:
    return build_variant_chain(project, chain, ticket, 'panic-hold', panic_hold_boot_args(project.profile['ramdisk_boot_args']))


def build_watchdog_chain(project: Project, chain: Path, ticket: bytes) -> Path:
    """Reboot experiment: the retained stock iBSS plus an iBEC re-patched from the retained plaintext without wdt=-1.
    Kept apart from stock-sshrd-chain; needs no phone."""
    return build_variant_chain(project, chain, ticket, 'watchdog', watchdog_boot_args(project.profile['ramdisk_boot_args']))


def build_panic_reboot_chain(project: Project, chain: Path, ticket: bytes) -> Path:
    """H7 research: like the watchdog chain, but a panic reboots (see panic_reboot_boot_args)."""
    return build_variant_chain(project, chain, ticket, 'panic-reboot',
                               panic_reboot_boot_args(project.profile['ramdisk_boot_args']))


def build_variant_chain(project: Project, chain: Path, ticket: bytes, variant: str, arguments: str) -> Path:
    """The retained stock iBSS plus an iBEC re-patched from the retained plaintext with other boot arguments, kept in
    output/.../stock-sshrd-chain-<variant>; needs no phone."""
    destination = project.output / f'stock-sshrd-chain-{variant}'
    if (destination / 'receipt.json').is_file():
        record = load_json(destination / 'receipt.json')
        if record.get('boot_args') == arguments and all(
                (destination / n).is_file() and digest_file(destination / n) == record['images'][n] for n in STOCK_CHAIN_IMAGES):
            return destination
    decoded = retained_stock_ibec(project)
    parent = project.work / 'build'
    work = Path(tempfile.mkdtemp(prefix=f'stock-sshrd-{variant}-', dir=parent))
    patched = work / 'iBEC.patched'
    project.run([project.tool('iBoot64Patcher'), decoded, patched, '-b', arguments, '-n'])
    require(arguments.encode() + b'\0' in patched.read_bytes(), 'The patched iBEC does not contain the boot arguments.')
    images = work / 'images'; images.mkdir()
    shutil.copy2(chain / 'iBSS.img4', images / 'iBSS.img4')
    make_image(project, patched, images / 'iBEC.img4', ticket, 'ibec', raw=True)
    record = {'stage': f'stock-sshrd-chain-{variant}', 'cpid': project.profile['device']['cpid'], 'boot_args': arguments,
              'ticket_sha256': hashlib.sha256(ticket).hexdigest(),
              'images': {n: digest_file(images / n) for n in STOCK_CHAIN_IMAGES}}
    save_json(images / 'receipt.json', record)
    if destination.exists():
        destination.rename(destination.with_name(destination.name + f'.prev-{int(time.time())}'))
    publish_directory(images, destination)
    say(f'{variant} iBEC built (boot args: {arguments}): {destination}', 'success')
    return destination


def wait_for_ssh(project: Project, port: int, timeout=180) -> str:
    from .device import SSH
    ssh = SSH(project, port)
    deadline = time.monotonic() + timeout
    while True:
        try:
            output = ssh.run('echo PLUSRA1N_SSH_OK; /usr/bin/uname -a 2>/dev/null || /bin/uname -a 2>/dev/null || true', timeout=20)
            if 'PLUSRA1N_SSH_OK' in output:
                return output
        except PortError:
            pass
        require(time.monotonic() < deadline, f'SSH did not answer within {timeout} s. Read the verbose text on the phone '
                'screen (a panic stays on screen: panic-wait-forever=1) before retrying.')
        time.sleep(3)


def run_boot_steps(project: Project, ecid: str, steps: list[tuple]):
    for kind, value in steps:
        if kind == 'send':
            project.run([project.tool('irecovery'), '-i', ecid, '-f', value], private=True, timeout=180, live=True)
        elif kind == 'command':
            project.run([project.tool('irecovery'), '-i', ecid, '-c', value], private=True, timeout=120, live=True)
        elif kind == 'sleep':
            time.sleep(value)
        else:
            wait_for_mode(project, ecid, value)


def apply_verbose_boot_args(arguments: str, verbose: bool = False) -> str:
    """Keep or strip the kernel `-v` flag. Default (False) is a clean Apple logo; True scrolls verbose text."""
    words = arguments.split()
    if verbose:
        if '-v' not in words:
            words.append('-v')
        return ' '.join(words)
    return ' '.join(word for word in words if word != '-v')


def system_boot_arguments(project, *, verbose=False, panic_reboot=False, panic_hold=False) -> str:
    arguments = project.profile['system_boot_args']
    if panic_reboot:
        arguments = panic_reboot_boot_args(arguments)
    elif panic_hold:
        arguments = panic_hold_boot_args(arguments)
    return apply_verbose_boot_args(arguments, verbose)


def system_boot_variant(*, verbose=False, panic_reboot=False, panic_hold=False) -> str:
    name = 'panic-reboot' if panic_reboot else 'panic-hold' if panic_hold else 'system'
    return f'{name}-verbose' if verbose else f'{name}-quiet'


def retained_system_ibec(project: Project) -> Path:
    if project.research and project.profile['device']['cpid'] in A9_CPIDS:
        return retained_stock_ibec(project)
    decoded = Path(project.stage('build-bootstrap')['patched_donor']).parent / 'iBEC.dec'
    require(decoded.is_file(), 'Missing retained bootstrap iBEC.dec. Rebuild the bootstrap before creating full-iOS boot files.')
    return decoded


def build_system_args_variant(project: Project, variant: str, arguments: str) -> Path:
    """The verified full-system bundle with only the iBEC re-patched for these boot arguments."""
    source = Path(project.stage('build-ios16')['folder'])
    source_record = check_images(source)
    destination = project.output / f'ios16-{variant}'
    if (destination / 'receipt.json').is_file():
        record = load_json(destination / 'receipt.json')
        if (record.get('boot_args') == arguments and record.get('source_images') == source_record['images']):
            check_images(destination)
            return destination
    _, ticket = split_image((source / 'sep.img4').read_bytes())
    decoded = retained_system_ibec(project)
    parent = project.work / 'build'
    parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=f'ios16-{variant}-', dir=parent))
    images = work / 'images'
    images.mkdir()
    patched = work / f'iBEC.{variant}'
    project.run([project.tool('iBoot64Patcher'), decoded, patched, '-b', arguments, '-n'])
    require(arguments.encode() + b'\0' in patched.read_bytes(), 'The patched iBEC does not contain the boot arguments.')
    for name in ('iBSS.img4', 'devicetree.img4', 'trustcache.img4', 'sep.img4', 'kernelcache.img4'):
        shutil.copyfile(source / name, images / name)
    make_image(project, patched, images / 'iBEC.img4', ticket, 'ibec', raw=True)
    record = {**{k: v for k, v in source_record.items() if k != 'images'}, 'boot_args': arguments,
              'source_images': source_record['images'], 'variant': variant,
              'images': {n: digest_file(images / n) for n in source_record['images']}}
    save_json(images / 'receipt.json', record)
    check_images(images)
    if destination.exists():
        destination.rename(destination.with_name(destination.name + f'.prev-{int(time.time())}'))
    publish_directory(images, destination)
    say(f'Full-system {variant} iBEC built (boot args: {arguments}): {destination}', 'success')
    return destination


def system_boot_folder(project: Project, *, verbose=False, panic_reboot=False, panic_hold=False) -> Path:
    """Select or rebuild the full-system bundle whose iBEC matches the requested boot arguments.

    The default `ios16` bundle and legacy `ios16-panic-hold` / `ios16-panic-reboot` caches are reused when their
    recorded boot_args already match; otherwise a distinct `ios16-<variant>` folder is built so toggling verbose
    never reuses the wrong iBEC.
    """
    require(not (panic_reboot and panic_hold), 'Use --panic-reboot or --panic-hold, not both.')
    arguments = system_boot_arguments(project, verbose=verbose, panic_reboot=panic_reboot, panic_hold=panic_hold)
    source = Path(project.stage('build-ios16')['folder'])
    source_record = check_images(source)
    candidates = [source]
    if panic_reboot:
        candidates.append(project.output / 'ios16-panic-reboot')
    elif panic_hold:
        candidates.append(project.output / 'ios16-panic-hold')
    variant = system_boot_variant(verbose=verbose, panic_reboot=panic_reboot, panic_hold=panic_hold)
    candidates.append(project.output / f'ios16-{variant}')
    seen = set()
    for folder in candidates:
        resolved = folder.resolve() if folder.exists() else folder
        if resolved in seen or not (folder / 'receipt.json').is_file():
            continue
        seen.add(resolved)
        record = load_json(folder / 'receipt.json')
        if record.get('boot_args') != arguments:
            continue
        if folder.resolve() != source.resolve() and record.get('source_images') not in (None, source_record['images']):
            continue
        check_images(folder)
        return folder
    return build_system_args_variant(project, variant, arguments)


def build_system_panic_reboot(project: Project, variant='panic-reboot', *, verbose=True) -> Path:
    """H7 research: the verified full-system bundle with only the iBEC re-patched. 'panic-reboot' drops debug=,
    panic-wait-forever=1 and wdt=-1 (on the ported kernel that also arms the watchdog, which resets the phone at the
    root mount: 2026-11-30); 'panic-hold' drops only debug= (keeps wdt=-1; a panic still reboots). rd=disk1s8 kept."""
    return system_boot_folder(project, verbose=verbose, panic_reboot=variant == 'panic-reboot',
                             panic_hold=variant == 'panic-hold')


def boot_ios16_a9(project: Project, *, plan=False, panic_reboot=False, panic_hold=False, verbose=False):
    """Boot the installed n66 iOS 16.1 system (disk1s8) from the full-system bundle. Does not write storage itself;
    first-boot migration happens in iOS. panic_reboot: research variant whose iBEC lets a kernel panic reboot."""
    require(project.research and project.profile['device']['cpid'] in A9_CPIDS, 'This boot is for the A9 research targets.')
    require(not (panic_reboot and panic_hold), 'Use --panic-reboot or --panic-hold, not both.')
    folder = system_boot_folder(project, verbose=verbose, panic_reboot=panic_reboot, panic_hold=panic_hold)
    if panic_reboot or panic_hold:
        say('Research (H7): full boot with boot args that let a kernel panic reboot (film the screen).', 'warning')
    record = check_images(folder)
    require(record['stage'] == 'ios16' and record['cpid'] == project.profile['device']['cpid'], 'Boot bundle stage or chip mismatch.')
    if not plan:
        installed = project.stage('install-rootfs')
        require(project.stage('install-finalize')['installation_id'] == installed['installation_id'],
                'Run install finalize for this installation before the first full-iOS boot.')
    cpid = project.profile['device']['cpid']
    sequence = a9_boot_sequence(folder, folder, cpid, sep=True, ramdisk=False)
    steps = [f"irecovery -q: require ECID {record['ecid']} in DFU mode", 'gaster pwn', 'gaster reset']
    steps += [{'send': lambda v: f'irecovery -f {v}', 'command': lambda v: f'irecovery -c {v}',
               'sleep': lambda v: f'wait {v} s', 'wait': lambda v: f'wait until the phone shows up in {v} mode'}[k](v)
              for k, v in sequence]
    say('n66 full iOS 16.1 boot plan (disk1s8, NT6 kernel, captured SEP; RESEARCH):', 'title')
    for number, line in enumerate(steps, 1):
        say(f'  {number:2}. {line}', 'info')
    if plan:
        say('Plan only: the bundle is verified. Nothing was sent to the phone.', 'success')
        return steps
    confirm_action('Boot the installed iOS 16.1 system on the connected iPhone in DFU mode. First boot migrates the '
                   'shared Data volume; never boot stock iOS 15 afterwards.', 'BOOT IOS16')
    identity = query_device(project, require_dfu=True)
    require(identity['ECID'] == record['ecid'], 'Boot artifacts were created for another phone.')
    project.run([project.tool('gaster'), 'pwn'], private=True, timeout=90)
    project.run([project.tool('gaster'), 'reset'], private=True)
    run_boot_steps(project, identity['ECID'], sequence)
    project.record('boot-ios16', {'ecid': identity['ECID'], 'commands_sent': True})
    say('Full-iOS boot commands sent. Allow first-boot migration to finish; a panic stays on screen.', 'success')
    return steps


def boot_ios16_sshrd_a9(project: Project, *, port=2222, plan=False, wait_ssh=True, kernel_from=None):
    """Boot the n66 16.1 SSHRD (ported kernel, captured SEP) and verify SSH over USB. RAM only. With kernel_from, the
    kernel-swap bundle (same SSHRD, another target's kernel) is booted instead."""
    require(project.research and project.profile['device']['cpid'] in A9_CPIDS, 'This boot is for the A9 research targets.')
    if kernel_from and f'build-ios16-sshrd-kernel-{kernel_from}' not in project.read_state()['stages']:
        # First use: build the kernel-swap bundle now (Mac only, no phone needed) instead of failing.
        other = Project(project.root, kernel_from)
        version = other.profile['target']['version']
        if 'kernel' not in other.read_state()['stages'] and other.profile.get('kernel_only'):
            # Kernel-only research targets build in seconds on the Mac: do it now.
            if other.profile.get('kernel_from_target'):
                from .kernel_nokpp import build_nokpp_kernel
                build_nokpp_kernel(other)
            else:
                from .kernel_ios17 import build_ios17_kernel
                try:
                    build_ios17_kernel(other)
                except PortError as error:
                    raise PortError(f'{error} Build the kernel first with "ios17-kernel" (add --rehost-donor PATH, or '
                                    '--no-rehost to test without the A9 drivers), then try this boot again.') from error
        require('kernel' in other.read_state()['stages'],
                f'The iOS {version} kernel isn\'t built yet. Select iOS {version} in the app and run its '
                '"Build kernel" step first, then try this boot again.')
        say(f'Building the kernel-test bundle with the iOS {version} kernel first (on the Mac, no phone needed)...', 'info')
        build_kernel_swap_sshrd(project, kernel_from, replace=True)
    folder = (Path(project.stage(f'build-ios16-sshrd-kernel-{kernel_from}')['folder']) if kernel_from
              else Path(project.stage('build-ios16-sshrd')['folder']))
    record = check_images(folder)
    require(record['stage'] == 'ios16-sshrd' and record['cpid'] == project.profile['device']['cpid'],
            'Boot bundle stage or chip mismatch.')
    if kernel_from:     # 56-touch-plan.md: a touch kernel only boots in an owner-approved touch storage boot (boot ios17)
        from .kernel_touch_17 import recorded_touch, require_touch_allowed
        require_touch_allowed(recorded_touch(Project(project.root, kernel_from), record, 'kernel_raw_sha256'), None,
                              f'The {kernel_from} kernel-swap bundle')
    for name in STOCK_SSHRD_TOOLS:
        project.tool(name)
    cpid = project.profile['device']['cpid']
    steps = [f"irecovery -q: require ECID {record['ecid']} ({project.profile['device']['product']} / "
             f"{project.profile['device']['model']} / CPID {cpid}) in DFU mode",
             'gaster pwn  (checkm8; bootrom exploit in RAM only, nothing is written to the phone)', 'gaster reset']
    for kind, value in a9_boot_sequence(folder, folder, cpid, sep=True):
        steps.append({'send': lambda v: f'irecovery -f {v}', 'command': lambda v: f'irecovery -c {v}',
                      'sleep': lambda v: f'wait {v} s', 'wait': lambda v: f'wait until the phone shows up in {v} mode'}[kind](value))
    steps += [f'iproxy {port} 22, then SSH root@127.0.0.1:{port} (password alpine) until it answers, up to 180 s',
              'nothing is mounted, formatted or written; a normal reboot returns to stock iOS 15.8.8']
    say('n66 iOS 16.1 SSHRD boot plan (NT6 ported kernel, iPad 5 16.1 ramdisk, captured SEP; RESEARCH):', 'title')
    for number, line in enumerate(steps, 1):
        say(f'  {number:2}. {line}', 'info')
    if plan:
        say('Plan only: the bundle and tools are verified. Nothing was sent to the phone.', 'success')
        return steps
    confirm_action('Boot the ported iOS 16.1 SSH ramdisk (first boot of the NT6 kernel) on the connected iPhone in DFU '
                   'mode. RAM only; it does not restore, format or write storage. A panic stays on screen.',
                   'BOOT IOS16 RAMDISK')
    identity = query_device(project, require_dfu=True)
    require(identity['ECID'] == record['ecid'], 'Boot artifacts were created for another phone.')
    ecid = identity['ECID']
    project.run([project.tool('gaster'), 'pwn'], private=True, timeout=90)
    project.run([project.tool('gaster'), 'reset'], private=True)
    run_boot_steps(project, ecid, a9_boot_sequence(folder, folder, cpid, sep=True))
    project.record('boot-ios16-sshrd', {'ecid': ecid, 'commands_sent': True, 'ssh_verified': False, 'kernel_from': kernel_from})
    say('Boot commands sent. Watch the phone: verbose text should scroll. A panic stays on screen.', 'success')
    if not wait_ssh:
        return steps
    with forward(project, port):
        output = wait_for_ssh(project, port)
    project.record('boot-ios16-sshrd', {'ecid': ecid, 'commands_sent': True, 'ssh_verified': True, 'kernel_from': kernel_from,
                                        'ssh_banner': output.strip()[-400:]})
    say(f'SSH over USB works on the ported kernel: {output.strip()}', 'success')
    return steps


def kernel_swap_folder(project: Project, kernel_target: str) -> Path:
    return project.output / f'ios16-sshrd-kernel-{kernel_target}'


def apply_ibec_patches(data: bytes, patches: list) -> bytes:
    """Research-only iBEC patches, each checked first: words ({'offset', 'expected', 'replacement'}) or same-length
    strings found exactly once ({'find_ascii', 'replace_ascii'}, e.g. boot-args)."""
    out = bytearray(data)
    for patch in patches:
        if 'find_ascii' in patch:                      # same-length string replacement (boot-args), unique match
            old, new = patch['find_ascii'].encode(), patch['replace_ascii'].encode()
            require(len(old) == len(new), 'iBEC string patches must keep the length.')
            require(out.count(old) == 1, f'iBEC string {old!r} is not present exactly once; refusing to patch.')
            at = out.find(old)
            out[at:at + len(old)] = new
            continue
        offset, expected, replacement = (int(patch[k], 16) for k in ('offset', 'expected', 'replacement'))
        require(offset % 4 == 0 and offset + 4 <= len(out), f'iBEC patch offset {offset:#x} is outside the image.')
        actual = struct.unpack_from('<I', out, offset)[0]
        require(actual == expected, f'iBEC word at {offset:#x} is {actual:#010x}, not {expected:#010x}; refusing to patch.')
        struct.pack_into('<I', out, offset, replacement)
    return bytes(out)


def parse_cdhash(codesign_output: str) -> str:
    """The `CDHash=` line of `codesign -dvvv` (40 hex chars: the 20-byte cdhash the trust cache holds)."""
    found = re.findall(r'^CDHash=([0-9a-f]{40})$', codesign_output, re.M)
    require(len(found) == 1, 'codesign did not report exactly one CDHash.')
    return found[0]


def rebind_import(data: bytes, old: str, new: str) -> bytes:
    """Point a thin arm64 Mach-O's lazy-bound import `old` at `new`, another import of the same length that the binary
    already binds (research: a same-length symbol-name swap inside LC_DYLD_INFO lazy-bind opcodes, nothing else)."""
    require(len(old) == len(new) and old != new, f'rebind {old} -> {new}: names must differ and have the same length.')
    magic, _, _, _, ncmds = struct.unpack_from('<IiiII', data, 0)
    require(magic == 0xfeedfacf, 'rebind: not a thin 64-bit Mach-O.')
    offset, dyld = 32, None
    for _ in range(ncmds):
        cmd, size = struct.unpack_from('<II', data, offset)
        if cmd in (0x22, 0x80000022):                      # LC_DYLD_INFO(_ONLY)
            dyld = struct.unpack_from('<10I', data, offset + 8)
        offset += size
    require(dyld is not None, 'rebind: no LC_DYLD_INFO (chained fixups are not supported).')
    bind = data[dyld[2]:dyld[2] + dyld[3]]
    lazy_off, lazy_size = dyld[6], dyld[7]
    lazy = data[lazy_off:lazy_off + lazy_size]
    needle, other = old.encode() + b'\0', new.encode() + b'\0'
    require(lazy.count(needle) == 1, f'rebind: {old} is not lazily bound exactly once.')
    require(other in lazy or other in bind, f'rebind: {new} is not already an import.')
    at = lazy_off + lazy.index(needle)
    return data[:at] + other + data[at + len(other):]


def restamp_binary(project: Project, binary: Path, spec: dict) -> str:
    """Give a legacy LC_VERSION_MIN_IPHONEOS Mach-O a modern LC_BUILD_VERSION (vtool), re-sign it ad hoc keeping its
    identifier (ldid names it after the file), and return its new cdhash. Research, macOS + Xcode + ldid only."""
    for tool in ('xcrun', 'ldid', 'codesign'):
        require(shutil.which(tool) is not None, f'{tool} is needed to re-stamp {binary.name} (research only).')
    identifier = spec.get('identifier', binary.name)
    folder = Path(tempfile.mkdtemp(prefix='restamp-', dir=binary.parent))
    try:
        named = folder / identifier
        stamped = folder / f'{identifier}.stamped'
        shutil.copyfile(binary, named)
        project.run(['xcrun', 'vtool', '-set-build-version', spec.get('platform', 'ios'), spec['minos'], spec['sdk'],
                     '-replace', '-output', stamped, named])
        stamped.replace(named)
        for swap in spec.get('rebind', []):
            named.write_bytes(rebind_import(named.read_bytes(), swap['from'], swap['to']))
        project.run(['ldid', '-S', named])
        info = subprocess.run(['codesign', '-dvvv', named], capture_output=True, text=True)
        require(f'Identifier={identifier}\n' in info.stderr, f'{identifier}: re-signed identifier changed.')
        lc = subprocess.run(['otool', '-l', named], capture_output=True, text=True).stdout
        require('LC_VERSION_MIN_IPHONEOS' not in lc and 'LC_BUILD_VERSION' in lc, f'{identifier}: re-stamp failed.')
        cdhash = parse_cdhash(info.stderr)
        binary.write_bytes(named.read_bytes())   # same inode: keeps the ramdisk file's root owner and mode
        return cdhash
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def patch_words(data: bytes, patches: list) -> bytes:
    """Replace 32-bit little-endian words at file offsets; each original word is checked, so a different binary is refused."""
    out = bytearray(data)
    for p in patches:
        offset, expected, replacement = int(p['offset'], 16), int(p['expected'], 16), int(p['replacement'], 16)
        require(offset % 4 == 0 and offset + 4 <= len(out), f"Patch offset {p['offset']} is outside the binary.")
        actual = struct.unpack_from('<I', out, offset)[0]
        require(actual == expected, f"Patch at {p['offset']}: found {actual:#010x}, expected {p['expected']}.")
        struct.pack_into('<I', out, offset, replacement)
    return bytes(out)


def patch_binary(project: Project, binary: Path, spec: dict) -> str:
    """Research: word-patch a ramdisk binary and re-sign it ad hoc with the SAME identifier and entitlements (nothing else
    changes: no load-command re-stamp). Checks the file's sha256 first when pinned. Returns the new cdhash."""
    for tool in ('ldid', 'codesign'):
        require(shutil.which(tool) is not None, f'{tool} is needed to patch {binary.name} (research only).')
    data = binary.read_bytes()
    if spec.get('sha256'):
        require(hashlib.sha256(data).hexdigest() == spec['sha256'], f"{spec['path']}: not the pinned binary.")
    identifier = spec.get('identifier', binary.name)
    folder = Path(tempfile.mkdtemp(prefix='patch-', dir=binary.parent))
    try:
        named = folder / identifier
        named.write_bytes(patch_words(data, spec['patches']))
        ents = folder / 'entitlements.plist'
        extracted = subprocess.run(['ldid', '-e', binary], capture_output=True)
        ents.write_bytes(extracted.stdout)
        project.run(['ldid', f'-S{ents}' if extracted.stdout.strip() else '-S', named])
        info = subprocess.run(['codesign', '-dvvv', named], capture_output=True, text=True)
        require(f'Identifier={identifier}\n' in info.stderr, f'{identifier}: re-signed identifier changed.')
        after = subprocess.run(['ldid', '-e', named], capture_output=True).stdout
        require(after.strip() == extracted.stdout.strip(), f'{identifier}: entitlements changed while re-signing.')
        patched = named.read_bytes()
        cdhash = parse_cdhash(info.stderr)
        binary.write_bytes(patched)       # same inode: keeps the ramdisk file's owner and mode
        return cdhash
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def apply_ramdisk_extra(project: Project, work: Path, images: Path, ticket: bytes, spec: dict) -> list:
    """Research-only ramdisk edits for a kernel-swap bundle (profiles/targets/<t>/ramdisk-extra.json): re-stamp the
    listed binaries in place and return their new cdhashes as trust-cache entries."""
    require(spec.get('schema') == 1, 'Unexpected ramdisk-extra.json.')
    items = [r for r in spec.get('restamp', []) if r.get('enabled', True)]
    patches = [r for r in spec.get('patch', []) if r.get('enabled', True)]
    if not items and not patches:
        return []
    dmg = work / 'ramdisk.dmg'
    project.run([project.tool('img4'), '-i', images / 'ramdisk.img4', '-o', dmg])
    entries = []
    with attached(project, dmg, work / 'mount-ramdisk') as mount:
        for item in items:
            target = mount / item['path']
            require(target.is_file(), f"Ramdisk has no {item['path']}.")
            cdhash = restamp_binary(project, target, item)
            entries.append({'id': f"{item['id']} (re-stamped)", 'cdhash': cdhash, 'hash_type': 2, 'flags': 0})
            swaps = ', '.join(f"{r['from']} -> {r['to']}" for r in item.get('rebind', []))
            say(f"Ramdisk for this kernel test: {item['path']} re-stamped to LC_BUILD_VERSION "
                f"{item.get('platform', 'ios')} {item['minos']}/{item['sdk']}" + (f", rebind {swaps}" if swaps else '') +
                f" (cdhash {cdhash[:12]})", 'info')
        for item in patches:
            target = mount / item['path']
            require(target.is_file(), f"Ramdisk has no {item['path']}.")
            cdhash = patch_binary(project, target, item)
            if item.get('trustcache'):
                entries.append({'id': f"{item['id']} (patched)", 'cdhash': cdhash, 'hash_type': 2, 'flags': 0})
            say(f"Ramdisk for this kernel test: {item['path']} patched ({len(item['patches'])} word(s); cdhash {cdhash[:12]}, "
                f"{'trust-cached' if item.get('trustcache') else 'ad hoc as before'})", 'info')
    make_image(project, dmg, images / 'ramdisk.img4', ticket, 'rdsk', raw=True)
    (images / 'build.im4m').unlink(missing_ok=True)
    dmg.unlink()
    return entries


def fetch_userland17(project: Project) -> dict:
    """The pinned iOS 17 restore ramdisk and trust cache IM4Ps (userland17.json) for an iOS 17 kernel target, fetched from
    Apple's IPSW by partial download (pzb) and checked by size and sha256; cached under work/userland-inputs."""
    spec = load_json(project.profile_path('userland17.json'))
    require(spec.get('schema') == 1, 'Unexpected userland17.json.')
    source = next((row for row in project.sources if row.get('role') == 'ipad_target'), None)
    require(source is not None and source.get('url'), f'{project.target} has no pinned iOS 17 IPSW source.')
    folder = project.work / 'userland-inputs'
    folder.mkdir(parents=True, exist_ok=True)
    out = {}
    for key in ('ramdisk', 'trustcache'):
        item = spec[key]
        path = folder / Path(item['member']).name
        if not (path.is_file() and digest_file(path, ('sha256',))['sha256'] == item['sha256']):
            staging = Path(tempfile.mkdtemp(prefix='.userland-', dir=folder))
            try:
                say(f"Downloading only {item['member']} ({max(1, item['size'] // 1024**2)} MB) from Apple's IPSW...", 'info')
                project.run([project.tool('pzb'), '-g', item['member'], '-o', 'member.download', source['url']],
                            cwd=staging, timeout=1800)
                downloaded = staging / 'member.download'
                require(downloaded.is_file() and downloaded.stat().st_size == item['size'],
                        f"{item['member']}: wrong size; check the internet connection and try again.")
                require(digest_file(downloaded, ('sha256',))['sha256'] == item['sha256'],
                        f"{item['member']}: does not match its pinned checksum; refusing to use it.")
                downloaded.replace(path)
            finally:
                shutil.rmtree(staging, ignore_errors=True)
        out[key] = path
    return out


def build_kernel_swap_sshrd(project: Project, kernel_target: str, *, replace=False, allow_touch=None, sep_stage=None,
                            keep_sep_node=False):
    """Research, one variable: this target's verified 16.1 SSHRD with ONLY the kernel replaced by another target's
    packaged kernel (e.g. the 16.7.16 chain). Same bootchain, DT, SEP, ramdisk and trustcache, same ticket; the
    ramdisk only provides SSH, so this tests the other kernel on its own. No admin dialog, phone-free.
    allow_touch: the touch variant (56-touch-plan.md) the kernel may carry; only the owner-approved touch storage build
    passes one (STORAGE_TOUCH). Any other touch kernel is refused."""
    from .img4 import wrap
    require(project.research and project.profile['device']['cpid'] in A9_CPIDS, 'This builder is for the A9 research targets.')
    require(kernel_target != project.target, 'Pick another target for the kernel.')
    source = Path(project.stage('build-ios16-sshrd')['folder'])
    base = check_images(source)
    identity = project.stage('device')['identity']
    require(base['stage'] == 'ios16-sshrd' and base['ecid'] == identity['ECID'], 'Build this target\'s 16.1 SSHRD first.')
    ticket = Path(project.stage('capture')['ticket']).read_bytes()
    require(hashlib.sha256(ticket).hexdigest() == base['ticket_sha256'], 'The SSHRD bundle is not on the captured ticket.')
    other = Project(project.root, kernel_target)
    require(other.research and other.profile['device'] == project.profile['device'], 'The kernel target is for another device.')
    kstage = other.stage('kernel')
    from .kernel_touch_17 import recorded_touch, require_touch_allowed
    touch = recorded_touch(other, kstage)
    require_touch_allowed(touch, allow_touch, f'The {kernel_target} kernel')
    im4p = Path(kstage['im4p'])
    payload = im4p.read_bytes()
    require(hashlib.sha256(payload).hexdigest() == kstage['im4p_sha256'], f'{kernel_target} kernel IM4P changed.')
    base_kernel = split_image((source / 'kernelcache.img4').read_bytes())[0]
    require(im4p_type(payload) == im4p_type(base_kernel), 'The kernel target IM4P type differs from the bundle\'s kernel.')
    destination = kernel_swap_folder(project, kernel_target)
    if destination.exists():
        require(replace, f'Output already exists: {destination}. Use --replace to keep it aside and rebuild.')
    parent = project.work / 'build'
    parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='kernel-swap-', dir=parent))
    images = work / 'images'
    images.mkdir()
    for name in base['images']:
        if name != 'kernelcache.img4':
            shutil.copyfile(source / name, images / name)
    (images / 'kernelcache.img4').write_bytes(wrap(payload, ticket))
    # The kernel decides the userland (ios17-kernel --userland): an iOS 17 kernel built without the iOS 16 MIG shims
    # gets the iPad 17.7.11 restore ramdisk + trust cache with the same SSH payload, instead of the 16.1 ones.
    userland = kstage.get('userland', '16')
    require(userland in ('16', '17'), f'{kernel_target} kernel records an unknown userland {userland!r}.')
    if userland == '17':
        inputs = fetch_userland17(other)
        build_ramdisk(project, 'ipad_target', work, images / 'ramdisk.img4', ticket, source_im4p=inputs['ramdisk'])
        tc_raw = work / 'trustcache17.bin'
        project.run([project.tool('img4'), '-i', inputs['trustcache'], '-o', tc_raw])
        make_image(project, tc_raw, images / 'trustcache.img4', ticket, 'rtsc', raw=True)
        (images / 'build.im4m').unlink(missing_ok=True)
        say('Userland for this kernel test: iPad 17.7.11 restore ramdisk + trust cache, with the SSH payload', 'info')
    # The kernel target may need extra cdhashes in the LOADED trust cache so AMFI marks those binaries as valid
    # platform binaries through its designed trust-cache path (iOS 17 no longer grants platform to cs_enforcement_disable
    # no-CMS binaries, so the SSHRD shim restored_external / dropbear must be trust-cached or launchd RB_PANICs
    # "unexpected exec of non-platform binary"). Only this research bundle's trustcache is augmented.
    # iOS 17 kills a main binary that still carries the legacy LC_VERSION_MIN_IPHONEOS (the SSHRD dropbear): the
    # research ramdisk may re-stamp such binaries; their new cdhashes join the trust cache below.
    restamped = []
    rd_file = other.target_dir / 'ramdisk-extra.json'
    if rd_file.is_file():
        restamped = apply_ramdisk_extra(project, work, images, ticket, load_json(rd_file))
    tc_file = other.target_dir / 'trustcache-extra.json'
    if tc_file.is_file() or restamped:
        tc_spec = load_json(tc_file) if tc_file.is_file() else {'schema': 1, 'cdhashes': []}
        require(tc_spec.get('schema') == 1, 'Unexpected trustcache-extra.json.')
        extra = [c for c in tc_spec['cdhashes'] if c.get('enabled', True)] + restamped
        if extra:
            base_tc = work / 'trustcache.base.bin'
            project.run([project.tool('img4'), '-i', images / 'trustcache.img4', '-o', base_tc])
            augmented = augment_trustcache(base_tc.read_bytes(), extra)
            patched_tc = work / 'trustcache.aug.bin'
            patched_tc.write_bytes(augmented)
            make_image(project, patched_tc, images / 'trustcache.img4', ticket, 'rtsc', raw=True)
            (images / 'build.im4m').unlink(missing_ok=True)
            say(f"Trust cache for this kernel test: +{len(extra)} cdhash(es) ({', '.join(c.get('id', '?') for c in extra)})", 'info')
    # The kernel target may need devicetree aliases for its own drivers (iOS 17: DT17-*). Only this bundle gets them.
    swap_dt = []
    spec_file = other.target_dir / 'devicetree-patches.json'
    if spec_file.is_file():
        spec = load_json(spec_file)
        require(spec.get('schema') == 1, 'Unexpected devicetree-patches.json.')
        # Entries marked requires_pmu (P1 holds) only go with a kernel built with --pmu; requires_touch_power (the
        # Chestnut mitigation, pinned against touch-17.json) only with a touch kernel that powers the chip.
        from .devicetree import swap_patches
        from .kernel_touch_17 import PROFILE as TOUCH_PROFILE, check_touch_power_patches, touch_powers_chip
        touch_file = other.target_dir / TOUCH_PROFILE
        check_touch_power_patches(spec['patches'], load_json(touch_file) if touch_file.is_file() else None)
        swap_dt = swap_patches(spec['patches'], pmu=bool(kstage.get('pmu')), touch_power=touch_powers_chip(touch),
                               sep_stage=sep_stage, modem=bool(kstage.get('modem')))
        if keep_sep_node:
            # 78 sections 24-25 (E1 + probe, sep-ram): the RAM SEP test needs /arm-io/sep/iop-sep-nub/xART, so the
            # SEP-hiding rename (NOSEP-1) is left out of this bundle only; the profile is not edited.
            require(sep_stage is None, '--keep-sep-node is for the RAM-only kernel tests (no SEP stage).')
            swap_dt = [p for p in swap_dt if not p['id'].startswith('NOSEP-')]
        if kstage.get('rehost'):   # a re-hosted kernel: no alias may also start the A10 twins (checked again here,
            from .kernel_rehost import check_devicetree    # because the aliases are applied at bundle time)
            check_devicetree(spec)
    from .kernel_touch_17 import require_chestnut_in_bundle
    require_chestnut_in_bundle(touch, [p['id'] for p in swap_dt], f'The {kernel_target} kernel-swap bundle')
    if swap_dt:
        from .devicetree import apply_patches
        base_dt = work / 'devicetree.base.dtb'
        project.run([project.tool('img4'), '-i', source / 'devicetree.img4', '-o', base_dt])
        patched_dt = work / 'devicetree.patched.dtb'
        patched_dt.write_bytes(apply_patches(base_dt.read_bytes(), swap_dt))
        make_image(project, patched_dt, images / 'devicetree.img4', ticket, 'rdtr', raw=True)
        (images / 'build.im4m').unlink(missing_ok=True)
        say(f"Devicetree for this kernel test: {', '.join(p['id'] for p in swap_dt)}", 'info')
    # Research-only iBEC changes for this kernel test (iOS 17: do not arm the SoC watchdog, so a stop holds the screen).
    swap_ibec = []
    ibec_file = other.target_dir / 'ibec-patches.json'
    if ibec_file.is_file():
        ibec_spec = load_json(ibec_file)
        require(ibec_spec.get('schema') == 1, 'Unexpected ibec-patches.json.')
        swap_ibec = [p for p in ibec_spec['patches'] if p.get('enabled', True)]
    if swap_ibec:
        base_ibec = work / 'iBEC.base.raw'
        project.run([project.tool('img4'), '-i', source / 'iBEC.img4', '-o', base_ibec])
        patched_ibec = work / 'iBEC.patched.raw'
        patched_ibec.write_bytes(apply_ibec_patches(base_ibec.read_bytes(), swap_ibec))
        make_image(project, patched_ibec, images / 'iBEC.img4', ticket, 'ibec', raw=True)
        (images / 'build.im4m').unlink(missing_ok=True)
        say(f"iBEC for this kernel test: {', '.join(p['id'] for p in swap_ibec)}", 'info')
    raw = work / 'kernel.raw'
    project.run([project.tool('img4'), '-i', images / 'kernelcache.img4', '-o', raw])
    require(digest_file(raw, ('sha256',))['sha256'] == kstage['raw_sha256'], 'The wrapped kernel does not decode to the recorded raw kernel.')
    raw.unlink()
    record = receipt(project, images, 'ios16-sshrd', ticket, identity,
                     {'version': base.get('version'), 'kernel_from': kernel_target, 'kernel_raw_sha256': kstage['raw_sha256'],
                      'userland': userland, 'touch': touch,
                      'devicetree_patches': [p['id'] for p in swap_dt], 'ibec_patches': [p['id'] for p in swap_ibec],
                      'sep_stage': sep_stage,
                      'ramdisk_restamped': [{'id': r['id'], 'cdhash': r['cdhash']} for r in restamped],
                      'base_bundle': str(source), 'research_unverified': True,
                      'note': (f'{project.target} SSHRD with only the kernel replaced by the {kernel_target} kernel' if userland == '16'
                               else f'{kernel_target} kernel with the iOS 17 restore ramdisk + SSH payload on {project.target}\'s bootchain')})
    check_images(images)
    publish_replacing(images, destination)
    # The workspace holds the decoded/rebuilt ramdisk images (about 400 MB with the iOS 17 userland): drop it once the
    # bundle is published (a failed build keeps it for inspection).
    shutil.rmtree(work, ignore_errors=True)
    project.record(f'build-ios16-sshrd-kernel-{kernel_target}', {'folder': str(destination), 'receipt': record})
    say(f'Kernel-swap SSHRD built: {project.target} bundle with the {kernel_target} kernel (raw {kstage["raw_sha256"][:12]}). '
        f'RESEARCH, never booted: {destination}', 'success')
    return record


def restore_sep_image(project: Project) -> Path:
    """H3 research (docs/sep-research.md): the captured Preboot SEP (type sepi) retagged as Apple's RestoreSEP
    (type rsep), with the same phone ticket. Fails closed unless the result hashes to the BuildManifest RestoreSEP
    digest for this board, which is also what the phone's ticket signs."""
    capture = project.stage('capture')
    source = Path(capture['sep'])
    require(digest_file(source) == capture['sep_hashes'], 'Collected SEP image changed.')
    payload, ticket = split_image(source.read_bytes())
    require(im4p_type(payload) == 'sepi', 'The captured SEP image is not type sepi.')
    manifest = plistlib.loads((project.work / 'extracted' / 'iphone7_bootstrap' / 'BuildManifest.plist').read_bytes())
    model = project.profile.get('model', project.target.split('-')[0])
    digests = {identity['Manifest']['RestoreSEP']['Digest'] for identity in manifest['BuildIdentities']
               if identity['Info'].get('DeviceClass', '').lower() == model and 'RestoreSEP' in identity['Manifest']}
    require(len(digests) == 1, f'Expected one RestoreSEP digest for {model} in the BuildManifest.')
    restore = retag(payload, 'rsep')
    expected = digests.pop()
    actual = (hashlib.sha1 if len(expected) == 20 else hashlib.sha384)(restore).digest()
    require(actual == expected, 'The retagged SEP does not match the BuildManifest RestoreSEP digest.')
    out = project.work / 'research' / 'rsep' / 'rsep.img4'
    out.parent.mkdir(parents=True, exist_ok=True)
    image = wrap(restore, ticket)
    require(split_image(image) == (restore, ticket), 'rsep IMG4 validation failed.')
    out.write_bytes(image)
    return out


def boot_stock_sshrd(project: Project, *, port=2222, plan=False, wait_ssh=True, keep_watchdog=False, with_sep=False,
                     with_rsep=False, panic_reboot=False, panic_hold=False, no_storage=False):
    """Boot the stock 15.8.8 SSHRD (no ported code) on the phone and verify SSH over USB. no_storage=True boots the
    STOCK_NOSTORAGE variant (78 section 20): the phone's storage stays hidden; the SEP is loaded later from RAM."""
    if no_storage:
        require(not (with_sep or with_rsep or keep_watchdog or panic_reboot),
                'The no-storage stock SSHRD sends no SEP image and keeps the plain chain (only --panic-hold may be added).')
        if not plan and not (project.output / STOCK_NOSTORAGE / 'receipt.json').is_file():
            say('No-storage stock SSHRD bundle not built yet; preparing it now (Mac only)...', 'info')
            prepare_stock_sshrd_nostorage(project)
    elif not plan and not (project.output / 'stock-sshrd' / 'receipt.json').is_file():
        say('Stock SSHRD bundle not built yet; preparing it now...', 'info')
        prepare_stock_sshrd(project)
    bundle, record, ticket = check_stock_sshrd(project, STOCK_NOSTORAGE if no_storage else 'stock-sshrd')
    chain = check_stock_chain(project, ticket)
    require(sum((keep_watchdog, panic_reboot, panic_hold)) <= 1, 'Use only one of --keep-watchdog, --panic-reboot, --panic-hold.')
    if keep_watchdog:
        require(chain is not None, 'Boot the plain stock SSHRD once first (it decrypts and keeps the stock iBEC).')
        chain = build_watchdog_chain(project, chain, ticket)
        say('Reboot experiment: the iBEC leaves the watchdog on (no wdt=-1).', 'warning')
    if panic_reboot:
        require(chain is not None, 'Boot the plain stock SSHRD once first (it decrypts and keeps the stock iBEC).')
        chain = build_panic_reboot_chain(project, chain, ticket)
        say('Research (H7): a kernel panic reboots (no debug=, panic-wait-forever=1 or wdt=-1).', 'warning')
    if panic_hold:
        require(chain is not None, 'Boot the plain stock SSHRD once first (it decrypts and keeps the stock iBEC).')
        chain = build_panic_hold_chain(project, chain, ticket)
        say('Research (H7): a kernel panic stays on screen (debug= removed; panic-wait-forever=1 kept).', 'warning')
    for name in ('iBSS', 'iBEC'):
        payload = resource(project, 'iphone7_bootstrap', name).read_bytes()
        require(im4p_type(payload) == name.lower(), f'The stock {name} resource has the wrong IM4P type.')
    missing = []
    for name in STOCK_SSHRD_TOOLS:
        try:
            project.tool(name)
        except PortError:
            missing.append(name)
    require(not missing, f'Missing tools: {", ".join(missing)}. Run doctor.')
    sep = None
    if with_sep:
        capture = project.stage('capture')
        sep = Path(capture['sep'])
        require(digest_file(sep) == capture['sep_hashes'], 'Collected SEP image changed.')
        say('Research: the captured SEP image is also sent (rsepfirmware), as in the 16.1 SSHRD.', 'warning')
    require(not (with_sep and with_rsep), 'Use --with-sep or --with-rsep, not both.')
    if with_rsep:
        sep = restore_sep_image(project)
        say(f'Research (H3): the RestoreSEP image (rsep, digest verified) is sent via rsepfirmware: {sep}', 'warning')
    steps = describe_stock_boot(project, bundle, chain, port, sep)
    say('Stock 15.8.8 SSHRD boot plan (stock kernel + KPlooshFinder, no ported code, '
        + ('research SEP image sent):' if sep else 'no SEP):'), 'title')
    for number, line in enumerate(steps, 1):
        say(f'  {number:2}. {line}', 'info')
    if plan:
        say('Plan only: the bundle, tools and inputs are verified. Nothing was sent to the phone.', 'success')
        return steps
    confirm_action('Boot the stock 15.8.8 SSH ramdisk on the connected iPhone in DFU mode. This runs checkm8 and '
                   'boots from RAM only; it does not restore, format or write storage.', 'BOOT STOCK RAMDISK')
    identity = query_device(project, require_dfu=True)
    ecid = identity['ECID']
    project.run([project.tool('gaster'), 'pwn'], private=True, timeout=90)
    if chain is None:
        chain = build_stock_chain(project, ticket)
    project.run([project.tool('gaster'), 'reset'], private=True)
    run_boot_steps(project, ecid, stock_boot_sequence(bundle, chain, identity['CPID'], sep=sep))
    project.record('boot-stock-sshrd', {'ecid': ecid, 'commands_sent': True, 'ssh_verified': False, 'no_storage': no_storage, 'keep_watchdog': keep_watchdog, 'panic_reboot': panic_reboot, 'panic_hold': panic_hold,
                                        'bundle_ticket_sha256': record['ticket_sha256']})
    say('Boot commands sent. Watch the phone: verbose text should scroll. A panic stays on screen.', 'success')
    if not wait_ssh:
        return steps
    with forward(project, port):
        output = wait_for_ssh(project, port)
    project.record('boot-stock-sshrd', {'ecid': ecid, 'commands_sent': True, 'ssh_verified': True, 'no_storage': no_storage,
                                        'bundle_ticket_sha256': record['ticket_sha256'], 'ssh_banner': output.strip()[-400:]})
    say(f'SSH over USB works: {output.strip()}', 'success')
    say(f'Open a shell with ./run.sh --target {project.target} ssh --port {port}. Nothing is mounted.', 'info')
    return steps
