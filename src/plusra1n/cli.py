"""English-only terminal entry point. Device actions are explicit stages."""

import argparse
import json
import platform
import shutil
import subprocess
from pathlib import Path

from . import __version__
from .accessibility import Lockdown, enable_assistive_touch
from .clean import clean
from .confirm import confirm_preconditions, require_confirmed
from .core import PortError, Project, require
from .device import SSH, collect, offer_reboot, query_device
from .console import paint, say
from .firmware import fetch_bootstrap, locate_sources, prepare
from .kernel import import_reference, prepare_bootstrap_donor, prepare_research_input
from .kernel_chain import rebuild
from .install import InstallSSH, stage_system_apps, replace_system_apps, reclaim_stock_system, system_role_placeholder, install_rootfs, install_cryptex, install_preboot, finalize_install, verify_ramdisk, installation_lock
from .install_media import prepare_install, read_media_receipt, verify_media
from .rootfs_patches import install_patches, installed_patches_are_current, verify_patches
from .rootfs_source import prepare_patches, rootfs_prep_status, status_stages
from .assets import ASSETS, asset
from .trollstore import install_trollstore
from .sshrd import boot, boot_stock_sshrd, build_bootstrap, build_ios16, build_system, forward, prepare_stock_sshrd


def parser():
    root = argparse.ArgumentParser(description="Experimental iPhone 7 Global / iOS 16.1 preparation tool")
    root.add_argument("--project", type=Path, default=Path(__file__).resolve().parents[2])
    root.add_argument("--version", action="version", version=__version__)
    root.add_argument("--target", help="Port target under profiles/targets (default 20B82 / iOS 16.1; also PLUSRA1N_TARGET)")
    commands = root.add_subparsers(dest="command")
    survey = commands.add_parser("survey", help="Research: report kernel format and transplant slot/donor kexts for the selected target; no phone required")
    survey.add_argument("--json", type=Path, help="Also write the full report to this file")
    commands.add_parser("start", help="Confirm each prerequisite and prepare firmware resources; never boots automatically")
    commands.add_parser("confirm", help="Confirm every prerequisite individually")
    commands.add_parser("status", help="Show local progress without exposing device identifiers")
    commands.add_parser("doctor", help="Check host tools and local resource availability")
    cleanup = commands.add_parser("clean", help="Remove disposable installation files and logs; preserve boot bundles, device state and IPSWs")
    cleanup_mode = cleanup.add_mutually_exclusive_group()
    cleanup_mode.add_argument('--install', action='store_true', help='Reset only installation media and rootfs archives; also preserve logs')
    cleanup_mode.add_argument('--all', dest='all_files', action='store_true', help='Delete ALL generated state, boot bundles, captured tickets and IPSW archives; preparation must be repeated')
    commands.add_parser("fetch-bootstrap", help="Fetch only pinned 15.6 SSHRD components; no full 15.6 IPSW or phone required")
    commands.add_parser("bootstrap-donor", help="Reproduce the exact SSHRD-patched 15.6 donor kernel; no phone required")
    inputs = commands.add_parser("kernel-input", help="Reproduce a pinned research kernel input, preserving its original patch state")
    inputs.add_argument("role", choices=["iphone7_bootstrap", "ipad_target", "iphone8_donor"])
    chain = commands.add_parser("kernel-build", help="Rebuild source kernel stages with full historical raw-hash checkpoints")
    chain.add_argument("--through", default=None, help="Stop after an explicit checkpoint (default: the target's final stage, HC3 for 16.1)")
    chain.add_argument("--attempt-unported", action="store_true", help="Research: run stages not yet ported to this target to locate the first mismatch")
    chain.add_argument("--package", action="store_true", help="Research: also package the --through checkpoint (A9: LZSS IM4P with the KPP trailer kept)")
    chain.add_argument("--fresh", action="store_true", help="Rebuild in an empty private workspace, reusing only verified IPSW components")
    source = commands.add_parser("prepare", help="Verify MD5/SHA1 and safely extract pinned IPSW components")
    source.add_argument("--verify-only", action="store_true")
    source.add_argument("--allow-missing", action="store_true", help="Verify present files only; this does not complete resource preparation")
    commands.add_parser("device", help="Query and verify the real device; no fake ECID/serial/nonces")
    kernel = commands.add_parser("kernel", help="Stage the exact local HC3 development reference")
    kernel.add_argument("--reference", required=True, type=Path)
    build = commands.add_parser("build", help="Build an SSHRD or full-iOS boot bundle in an isolated workspace")
    build.add_argument("stage", choices=["bootstrap", "ios16-sshrd", "ios16", "ios17"])
    build.add_argument('--replace', action='store_true', help='A9 research: keep the existing bundle aside (renamed, never deleted) and rebuild')
    build.add_argument('--kernel-from', metavar='TARGET', help='A9 research (ios16-sshrd): this SSHRD with only the kernel replaced by TARGET\'s packaged kernel')
    build.add_argument('--keep-sep-node', action='store_true', help='A9 research (with --kernel-from): leave the SEP node unrenamed (no NOSEP-1) in this kernel-swap bundle, for the RAM-only SEP tests (sep-ram with the acmprobe, 78 sections 24-25)')
    start = commands.add_parser("boot", help="Explicitly boot an SSHRD or full iOS on its verified device")
    start.add_argument("stage", choices=["bootstrap", "ios16-sshrd", "ios16", "ios17"])
    start.add_argument('--plan', action='store_true', help='A9 research: verify the bundle and print every device step; never touches USB')
    start.add_argument('--port', type=int, default=2222, help='A9 research: local forwarded SSH port (default: 2222)')
    start.add_argument('--no-ssh-wait', action='store_true', help='A9 research: send the boot commands but do not wait for SSH')
    start.add_argument('--kernel-from', metavar='TARGET', help='A9 research (ios16-sshrd): boot the kernel-swap bundle built with build --kernel-from')
    start.add_argument('--panic-reboot', action='store_true', help='A9 research (ios16): full boot with debug=, panic-wait-forever=1, wdt=-1 removed (warning: arms the watchdog, which resets the ported kernel at the root mount)')
    start.add_argument('--panic-hold', action='store_true', help='A9 research (ios16): full boot with only debug= removed (wdt=-1 kept); a kernel panic reboots')
    start.add_argument('--verbose', action='store_true', dest='verbose',
                       help='Full iOS boot: keep -v in the iBEC boot args (scrolling verbose text). Default is a clean Apple logo.')
    start.add_argument('--no-verbose', action='store_false', dest='verbose',
                       help='Full iOS boot: strip -v for a clean Apple logo (default)')
    start.set_defaults(verbose=False)
    capture = commands.add_parser("capture", help="Run mount_filesystems and collect stock SEP/IM4M and D10 hardware resources")
    capture.add_argument("--port", type=int, default=2222)
    capture.add_argument("--preboot-hash")
    capture.add_argument("--already-mounted", action="store_true")
    capture.add_argument("--existing-forward", action="store_true")
    ssh = commands.add_parser("ssh", help="Open an interactive root shell through USB; type exit to disconnect")
    ssh.add_argument("--port", type=int, default=2222, help="Local forwarded SSH port (default: 2222)")
    ssh.add_argument("--existing-forward", action="store_true", help="Allow reuse of an existing local port forward")
    ssh.add_argument('--system', action='store_true', help='Compatibility flag; USB SSH accepts changing host keys in both SSHRD and full iOS')
    assistive = commands.add_parser('assistive-touch', help='Enable the floating Home button in full iOS over USB lockdown; no SSH or iproxy needed')
    assistive.add_argument('--udid', help='Select a USB device explicitly when multiple devices are attached')
    commands.add_parser('prepare-stock-sshrd', help='Research (n66): build the phone-free half of the first stock-15.8.8 validation SSHRD (kernel, ramdisk, devicetree, trustcache); never touches the phone')
    stock_boot = commands.add_parser('boot-stock-sshrd', help='Research (n66): checkm8 + boot the stock-15.8.8 SSHRD from prepare-stock-sshrd and verify SSH over USB; --plan checks everything without the phone')
    stock_boot.add_argument('--plan', action='store_true', help='Verify the bundle, inputs and tools and print every device step; never touches USB')
    stock_boot.add_argument('--port', type=int, default=2222, help='Local forwarded SSH port (default: 2222)')
    stock_boot.add_argument('--no-ssh-wait', action='store_true', help='Send the boot commands but do not wait for SSH')
    stock_boot.add_argument('--with-sep', action='store_true', help='Research: also send the captured SEP image (rsepfirmware), as the 16.1 SSHRD does')
    stock_boot.add_argument('--with-rsep', action='store_true', help='Research (H3): send the captured SEP retagged as RestoreSEP (rsep, same ticket) via rsepfirmware')
    stock_boot.add_argument('--panic-reboot', action='store_true', help='Research (H7): boot with an iBEC whose boot args let a kernel panic reboot (debug=, panic-wait-forever=1 and wdt=-1 removed)')
    stock_boot.add_argument('--panic-hold', action='store_true', help='Research (H7): boot with an iBEC whose boot args keep a kernel panic on screen (only debug= removed)')
    stock_boot.add_argument('--no-storage', action='store_true', help='Research (78 section 20): boot the stock-sshrd-nostorage variant (devicetree holds apcie,s8000 and nvme-mmu,s8000: no NVMe, Effaceable or real xART on that boot) for the RAM-only SEP baseline (ios17-test sep-ram-stock)')
    stock_boot.add_argument('--keep-watchdog', action='store_true', help='Reboot experiment: boot with an iBEC that leaves the watchdog on (wdt=-1 removed)')
    commands.add_parser('reset-phone-steps', help='After a restore: forget this phone\'s setup progress (saved first); keeps firmware and kernel work')
    commands.add_parser('nokpp-kernel', help='Research (no-KPP kernel targets): the 16.x kernel with its KPP monitor removed (kernel unchanged), for a RAM-only kernel test; no phone required')
    ios17 = commands.add_parser('ios17-kernel', help='Research (iOS 17 kernel targets): fetch the iPad iOS 17 kernel, disable CTRR and package it without a KPP monitor for an A9 kernel-test boot; no phone required')
    ios17.add_argument('--format', choices=['lzss', 'plain'], default='lzss', help='lzss: Apple\'s A9 kernel format without the monitor (default); plain: uncompressed fallback')
    ios17.add_argument('--trailer', choices=['none', 'zeros', 'monitor16'], default='none', help='Bytes after the LZSS stream: none (default), zeros (a zero block the size of the A9 monitor), or monitor16 (the 16.7.16 KPP monitor; iBEC requires a Mach-O there)')
    ios17.add_argument('--fb-marker', action='store_true', help='Paint the top of the screen at kernel entry (before any console), to tell a reached-entry boot from one that dies earlier; see docs/research/ios17/IBEC_NO_KPP.md')
    ios17.add_argument('--fb-ladder', action='store_true', help='Entry band plus one band per checkpoint in the target\'s fb-ladder.json (start path, before the MMU switch): the lowest band shown is the last checkpoint reached')
    ios17.add_argument('--userland', choices=['16', '17'], default='16', help='Ramdisk userland the kernel will run: 16 (the 16.1 SSHRD; applies the iOS 16 MIG ABI shims) or 17 (the iPad 17.7.11 restore ramdisk; no shims). The kernel-swap bundle follows this choice')
    ios17.add_argument('--pmu', action='store_true', help='Research, SAFETY-CRITICAL: transplant the phone\'s D2255 PMU driver into the D2365 slot (d2255-bindings.json, identity-gated); see the PMU plan in docs/research/ios17/REHOST.md')
    ios17.add_argument('--sn2400', action='store_true', help='Research, SAFETY-CRITICAL: also transplant the phone\'s SN2400 (tigris) charger-chip driver into the AppleOrion slot (needs --pmu; sn2400-bindings.json, identity-gated)')
    ios17.add_argument('--pcie', choices=['e1', 'e2', 'e3'], help='Research (storage): also re-host the phone\'s PCIe stack (16.7.16 AppleEmbeddedPCIE + AppleS800xPCIe + AppleS8000PCIe, pcie-rehost.json) with holds: e1 = NVMe controller and baseband PCI held (no NAND access); e2 = NVMe controller released read-only (baseband, Effaceable, APFS and NVRAM/raw-namespace writes held); e3 = e2 with the APFS container allowed to attach only with H6 on (every APFS container read-only); needs --pmu --sn2400 --charging')
    ios17.add_argument('--gpu', action='store_true', help='Research (GPU): also re-host the phone\'s 16.7.16 GPU kernel stack (IOGPUFamily 65.60.1 in place of 93.40.4, AGXG5P into AGXG9P, AGXFirmwareKextG5P into AGXFirmwareKextG9PRTBuddy; gpu-rehost.json, identity-gated); kernel only unless --gpu-shims; needs --pcie')
    ios17.add_argument('--gpu-shims', action='store_true', help='Research (GPU, userland Metal): with --gpu, also add the IOGPUFamily 65 user-client shims IOGPU.framework 93 needs (4 external traps on vtable slot 185, the selector-20 thunk, kernel commands 11-14 skipped instead of faulting the queue); kernel_gpu_shims_17.py, pinned; unverified on hardware')
    ios17.add_argument('--no-acm-nowait', action='store_true', help='Research (ACM-NOWAIT, e3 storage boot): do NOT make AppleSEPCredentialManager check once for the SEP endpoint. By default the e3 kernel turns its four forever-waits for AppleSEPManager / sep-endpoint,scrd into a single check so ACM requests fail fast (0xe00002c9) when no SEP is running; pass this when the SEP is brought up.')
    ios17.add_argument('--no-sep-unlock', action='store_true', help='Research (F4, e3 storage boot): do NOT force the SEP-less device lock state to Unlocked. By default the e3 kernel patches ACM _currentDeviceStateFromKeybag to report Unlocked (0) so containermanagerd/lsd/SpringBoard stop waiting; pass this to A/B that patch out.')
    ios17.add_argument('--display', choices=['d0', 'd1a', 'd1', 'd2', 'd3', 'd4', 'd5', 'd5b', 'd5c', 'd5d'], help='Research (display, route (c)): display stages on the GPU kernel; d0 = hold AppleARMBacklight (IONameMatch backlight -> bklt-hold) so a future display driver cannot drive the backlight; d1a (decision.md B1) = d0 + the iPhone 8 16.7.x AppleChestnutDisplayPMU only (into AppleAOPVoiceTrigger) with touch held; d1 (decision.md B2) = d0 + the iPhone 8 16.7.x AppleChestnutDisplayPMU (into AppleAOPVoiceTrigger) and ApplePinotLCD (into AppleCS46L10Audio) re-hosted (display-rehost.json, identity-gated), with Pinot (lcd,pinot -> lcdp-hold) and touch (AppleSPUControl multi-touch -> mtouch-hold) held so nothing can call Chestnut\'s only write site, H9P untouched; d2 (decision.md B3) = d1 + the four H8 display leaf classes (iPad 16.7.16 AppleH8ADBE0) grafted into a carrier kext in AppleANXDPTX\'s allocation and H9P patched to create them (display-graft.json, kernel_display_graft_17.py), with the carrier\'s AppleADBE0-S8000 personality held (adbe0,s8000 -> adbe0-hold0); d3 (B4) = d2 with that hold released; d4 (B6) = d3 with Pinot released (lcd,pinot); d5 (B8) = d4 with AppleARMBacklight released; d5b (B8b) = d5 + NVWAIT (AppleARMBacklight stops waiting for IONVRAM); kernel_display_17.py; needs --gpu --gpu-shims')
    ios17.add_argument('--touch', choices=['t1', 't2', 't3', 't3f', 't4', 't4f'], help='Research (touch, docs/ios17-logs/56-touch-plan.md, EXPERIMENTAL, RAM-only): add the n66ap 15.8.8 AppleMultitouchSPI - C1,N66 personality to AppleMultitouchSPI (prelink XML only, no code; kernel_touch_17.py, touch-17.json), applied last, after the display stage; pinned on the booted d5d storage kernel, so it needs --pcie e3 --pmu --sn2400 --charging --gpu --gpu-shims --display d5d --userland 17. t1 = dry (IONameMatch multi-touch,n66-dry, matches nothing); t2 = + SurrenderPowerControl; t3 = + PowerOnly; t4 = donor verbatim; t4f = t4 + the stock N66.mtprops C1F5C,1 firmware keys; t3f = t4f + PowerOnly (bootload timer skipped, chip left powered; mtmergeprops request 1 is one reset pulse, its bootload is skipped too: traced, no firmware load). t3/t3f/t4/t4f storage bundles carry the Chestnut devicetree patch TOUCH-CHESTNUT-A (function-power_ana options 03 -> 00). t2-t4f touch the D2255 rail, Chestnut LDO2 and the touch controller: owner approvals per stage')
    i17 = commands.add_parser('install17', help='Install iOS 17.7.11 into disk1s8 from the iOS 16 SSH ramdisk that last wrote this phone (replaces the iOS 16 system after a typed DELETE token; Data, xART, Preboot and the rest are not written). Steps: rootfs, cryptex, check (read-only), all; gpu-build (Mac only), gpu / gpu-remove (add or remove the A9 Metal user driver folder; not part of all); prox-build (Mac only), prox / prox-restore (backboardd proximity Placement patch, 67-touch-t4f-plan.md: replace /usr/libexec/backboardd with the re-signed patched build, original kept beside it, or put the original back; then build ios17 --replace; not part of all); wifi-build (Mac only), wifi / wifi-remove (add or remove the BCM4350 Wi-Fi firmware and pinotnoir board config in the AppleBCMWLAN dext, profile wifi-files.json; data files only, no rebuild; not part of all); keyboard-build (Mac only), keyboard / keyboard-remove (add or remove TextInputUI KBLayouts_iPhone.dat, a copy of the same build KBLayouts_iPad.dat, profile keyboard-files.json; data file only, no rebuild; not part of all); modem-block / modem-unblock (78-baseband-plan.md: rename iOS 17 modem firmware Mav13.Release.bbfw aside on disk1s8 or back, by sha256; needed before any modem-stage boot; not part of all); modem-vendor-build (Mac only), modem-vendor / modem-vendor-restore (78 M6: shared-cache patch dyld_shared_cache_arm64.07 so the radio table gives this phone the iPad 6 modem profile, original kept beside it; then build ios17 --replace; not part of all); baseband-fw-build (Mac only), baseband-fw / baseband-fw-remove (78 M8: add or remove the phone own personalized Mav13 firmware at /usr/local/standalone/firmware/Baseband/Mav13, profile baseband-fw.json; data files, no rebuild; not part of all)')
    i17.add_argument('step', choices=['rootfs', 'cryptex', 'patches', 'check', 'all', 'gpu-build', 'gpu', 'gpu-remove',
                                      'prox-build', 'prox', 'prox-restore', 'wifi-build', 'wifi', 'wifi-remove',
                                      'keyboard-build', 'keyboard', 'keyboard-remove', 'modem-block', 'modem-unblock',
                                      'modem-vendor-build', 'modem-vendor', 'modem-vendor-restore',
                                      'baseband-fw-build', 'baseband-fw', 'baseband-fw-remove',
                                      'activation-internal-patch-build', 'activation-internal-patch',
                                      'activation-internal-patch-restore', 'activation-hactivate-build',
                                      'activation-hactivate', 'activation-hactivate-restore',
                                      'data-probe', 'data', 'data-remove'],
                     help='data-probe (read-only), data / data-remove: the persistent iOS 17 Data volume for the '
                          'experimental realkeybag boot (78 section 53, data17.py; not part of all)')
    i17.add_argument('--port', type=int, default=2222)
    commands.add_parser('ios17-lockprobe', help='Research (iOS 17, Mac only, read-only): decode the pinned iOS 17 kernel and dump the keystore lock-state logic (strings + code windows) to work/ios17-lockprobe.txt; no phone, no kernel change')
    commands.add_parser('ios17-aksprobe', help='Research (iOS 17, Mac only, read-only): decode the pinned iOS 17 kernel and dump the AppleSEPKeyStore/AKS dispatch, the "SEP not booted" gate and every 0xe00002d8 error-return site to work/ios17-aksprobe.txt; no phone, no kernel change')
    commands.add_parser('ios17-aksprobe2', help='Research (iOS 17, Mac only, read-only): decode the pinned iOS 17 kernel and dump the base-kernel APFS keybag/class-key consumer functions (apfs_keybag_load_class_keys, aks_unwrap_ekwk, ...) and the aks-cache-device-state property to work/ios17-aksprobe2.txt; no phone, no kernel change')
    commands.add_parser('ios17-aksprobe3', help='Research (iOS 17, Mac only, read-only): decode the pinned iOS 17 kernel and dump the content-protection set-protection-class / key-wrap functions (kernel side of F_SETPROTECTIONCLASS), flagging which build 0xe00002d8, to work/ios17-aksprobe3.txt; no phone, no kernel change')
    commands.add_parser('prepare-install17', help='iOS 17 install media on the Mac (INSTALL_PLAN.md M1/M2): partial download of the OS image, both Cryptexes and their trust caches, checked against the pinned BuildManifest; OS image decoded straight to a raw APFS container; no phone')
    t17 = commands.add_parser('ios17-test', help='Research (iOS 17, after a RAM-only iOS 17 boot): GPU Metal test, display colour-bar/splash test, battery reading, charging monitor, and the RAM-only Secure Enclave test (capture/verify on the iOS 16.1 SSH ramdisk; sep-run = full RAM-xART run, sep-handshake = seputil --load only, no xART, on the E1 storage-link boot; sep-ram = the same boot with xART served from a RAM disk); never writes the phone\'s storage')
    t17.add_argument('action', choices=['import', 'status', 'gpu', 'display', 'battery', 'charge', 'sep-capture', 'sep-backup', 'sep-run', 'sep-handshake', 'sep-ram', 'sep-verify', 'system', 'render', 'sep-check', 'acm-probe', 'sep-ram-stock', 'diag', 'phone-logs', 'hardware-ro', 'commcenter-restart', 'var-trim', 'bbfs-capture', 'fdr-bind', 'bbfs-save', 'bbfs-serve', 'modem-identity', 'baseband-fw-capture'])
    t17.add_argument('--from', dest='source', help='import: the ios17 research folder (default ~/Developer/plusra1n-research/ios17); render: the metaltest program or its folder')
    t17.add_argument('--mode', help='gpu: blit (default) or compile; display: probe (default), fill or swap')
    t17.add_argument('--pattern', help='display: vbars, bands, splash or solid:RRGGBB')
    t17.add_argument('--irq', action='store_true', help='display: also print the display interrupt counters')
    t17.add_argument('--trace', action='store_true', help='display: kernel trace of the swap')
    t17.add_argument('--wait-mode', type=int, choices=[0, 1], help='display swap: SwapWait mode (1 = return once shown)')
    t17.add_argument('--force', action='store_true', help='import: copy and check again even if already imported')
    t17.add_argument('--port', type=int, default=2222)
    t17.add_argument('--rebaseline', action='store_true', help='sep-backup only, and only after a restore: record a changed xART as the new verified baseline (asks first; the old one is kept)')
    t17.add_argument('--efs', type=Path, help='bbfs-serve: a modem file system saved by bbfs-save (default: the newest saved with the IMEI present)')
    t17.add_argument('--pin', action='store_true', help='bbfs-capture / baseband-fw-capture only, and only after a restore: point bbfs-baseline.json / baseband-fw.json at the new copy (asks first; the old pin is kept in the file)')
    t17.add_argument('--reuse-ram-xart', action='store_true', help='sep-ram: same E1 boot after a sep-ram that stopped before the SEP: re-prove the RAM xART it built (no write) and continue')
    ios17.add_argument('--charging', action='store_true', help='Research, SAFETY-CRITICAL (P5): restore Apple\'s function-usb_500_100 lookup (drop change #4) so USB current reaches the charger; needs --pmu --sn2400 and the charger released')
    ios17.add_argument('--no-rehost', action='store_true', help='Skip the A9 driver re-host stages in rehost.json (R1 AppleTwisterErrorHandler, R2 AppleS8000, R3a iOS 16 ApplePMGR, R3b AppleS8000PMGR), to bisect a boot')
    ios17.add_argument('--rehost-donor', type=Path, default=None, help='Path to the decoded iPad6,11 16.7.16 kernel (kernelcache.release.ipad6f, raw sha256 4242a4d2...), if the 20H392 target has not decoded it; any other file is refused')
    ios17.add_argument('--fb-colour', '--fb-color', dest='fb_colour', default='0xffffffff', help='Marker colour as a 32-bit hex value (default white 0xffffffff)')
    status = commands.add_parser('ramdisk-status', help='Read-only: is the phone on a responsive ramdisk? Prints one JSON line')
    status.add_argument('--expect', choices=['target', 'stock'], default='target',
                        help='target = the 16.1 ramdisk (default), stock = the stock ramdisk used for capture')
    commands.add_parser('system-apps', help='Full iOS 16.1 booted: stage the 16.1 builds of the removable Apple apps (Tips, Stocks, Calendar, …) and re-run the update migration at the next boot')
    live = commands.add_parser('console', help='Live phone console: stream the kernel log (the verbose text on the screen) over USB SSH, save it, and report when the phone stops answering')
    live.add_argument('--port', type=int, default=2222, help='Local forwarded SSH port (default: 2222; an existing forward is reused)')
    live.add_argument('--format', choices=['text', 'app'], default='text', help='app: one tab-separated record per line for the Mac app')
    live.add_argument('--interval', type=float, default=0.25, help='Seconds between kernel-log polls (default 0.25)')
    live.add_argument('--remote-port', type=int, help='Phone SSH port (default: try 22, then 2223, the iOS 17 launchd SSH)')
    bootlog = commands.add_parser('bootlog', help='Research (n66): boot-time logger for the full system (install / remove in the 16.1 SSHRD; fetch after a boot attempt)')
    bootlog.add_argument('action', choices=['install', 'remove', 'fetch'])
    bootlog.add_argument('--port', type=int, default=2222)
    bootlog.add_argument('--existing-forward', action='store_true')
    commands.add_parser('prepare-install', help='Prepare root.dmg, both Cryptex archives and rootfs fixes from firmware and captured stock files; no phone action')
    commands.add_parser('prepare-rootfs-patches', aliases=['import-rootfs-patches'], help='Reconstruct rootfs fixes from bundled recipes, IPSWs and captured stock files; no phone action')
    install = commands.add_parser('install', help='Explicitly deploy rootfs, Cryptex files, patches and Preboot in the 16.1 SSHRD')
    install.add_argument('step', nargs='?', choices=['all', 'rootfs', 'cryptex', 'patches', 'preboot', 'finalize', 'trollstore', 'reclaim-stock-system', 'system-role-placeholder', 'backboardd-proximity-patch', 'backboardd-proximity-restore', 'virtualaudio-haptics-patch', 'virtualaudio-haptics-restore', 'haptics-engine', 'haptics-engine-remove', 'staged-apps', 'replace-apple-apps'], default='all')
    install.add_argument('--port', type=int, default=2222)
    install.add_argument('--host-app', default='Tips', help='trollstore: removable Apple app that hosts the persistence helper')
    install.add_argument('--existing-forward', action='store_true')
    install.add_argument('--without-ssh', action='store_true', help='Do not install the optional full-system SSH server')
    return root


def doctor(project: Project):
    print(f"Host: {platform.system()} {platform.machine()}")
    for tool in ["irecovery", "gaster", "img4", "img4tool", "iBoot64Patcher", "KPlooshFinder", "Kernel64Patcher3", "kerneldiff", "gtar", "iproxy", "sshpass", "pzb"]:
        try:
            print(f"{paint('OK:', 'success')} {tool}: {project.tool(tool)}")
        except PortError as exc:
            say(f"MISSING: {exc}", 'error')
    try:
        print(f"{paint('OK:', 'success')} ld64.lld: {project.linker()}")
    except PortError as exc:
        say(f'MISSING: {exc}', 'error')
    ready = bool(shutil.which('xcrun'))
    print(f"{paint('OK:' if ready else 'MISSING:', 'success' if ready else 'error')} xcrun / Xcode iPhoneOS SDK required for kernel helper compilation")
    for name in ASSETS:
        try:
            print(f"{paint('OK:', 'success')} pinned SSHRD resource: {asset(project, name)}")
        except PortError as exc:
            say(f'MISSING: {exc}', 'error')
    try:
        lockdown = Lockdown(project)
        for name, loaded in [('libimobiledevice', lockdown.mobile), ('libplist', lockdown.plist)]:
            print(f"{paint('OK:', 'success')} {name} (AssistiveTouch): {loaded._name}")
        say('USB lockdown libraries and required APIs loaded successfully.', 'success')
    except PortError as exc:
        say(f'MISSING: Optional AssistiveTouch dependency: {exc}', 'error')
        say('Install/update with: brew install libimobiledevice', 'warning')
    locate_sources(project, allow_missing=True)
    print("Device operations are not performed by doctor.")



def _ensure_install_media(project: Project, *, full: bool = True):
    try:
        return verify_media(project) if full else read_media_receipt(project)
    except PortError as exc:
        if 'prepare-install' not in str(exc):
            raise
        say('Installation media not prepared yet; preparing it now...', 'info')
        with installation_lock(project):
            prepare_patches(project)
            prepare_install(project)
        return verify_media(project) if full else read_media_receipt(project)


def main(argv=None):
    import signal
    # The app stops a run with SIGTERM/SIGINT: turn SIGTERM into Ctrl-C so `finally` blocks run (they close the
    # iproxy forwards; a forward left behind blocks every later step on that port).
    def _stop(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, _stop)
    args = parser().parse_args(argv)
    try:
        project = Project(args.project, args.target)
    except PortError as exc:
        say(str(exc), 'error')
        return 2
    if project.research:
        say(f"RESEARCH TARGET {project.target}: unpinned checkpoints are recorded, not verified. Experimental phone only.", 'warning')
    try:
        if args.command is None:
            say("iPhone 7 Global / iOS 16.1 Port Tool (development preview)", 'title')
            print("Run './run.sh start' for individual prerequisite confirmations.")
            print("Run './run.sh doctor' to inspect tools and missing firmware without touching the phone.")
            print("Run './run.sh prepare-install' before the explicit SSHRD rootfs installation stage.")
            return 0
        if args.command == "start":
            confirm_preconditions(project)
            prepare(project)
            say("Resources prepared. Next: './run.sh fetch-bootstrap', then './run.sh kernel-build'. No device action has started.", 'success')
        elif args.command == "confirm":
            confirm_preconditions(project)
        elif args.command == "survey":
            from .survey import run_survey
            run_survey(project, args.json)
        elif args.command == "status":
            payload = status_stages(project)
            for name, current in rootfs_prep_status(project).items():
                if current:
                    payload[name] = {**payload.get(name, {}), 'current': True}
            print(json.dumps(payload, indent=2))
        elif args.command == "doctor":
            doctor(project)
        elif args.command == "clean":
            clean(project, install_only=args.install, all_files=args.all_files)
        elif args.command == "prepare":
            prepare(project, extract=not args.verify_only, allow_missing=args.allow_missing)
        elif args.command == "fetch-bootstrap":
            fetch_bootstrap(project)
        elif args.command == "bootstrap-donor":
            fetch_bootstrap(project)
            prepare_bootstrap_donor(project)
        elif args.command == "kernel-input":
            if args.role == "iphone7_bootstrap":
                fetch_bootstrap(project)
            prepare_research_input(project, args.role)
        elif args.command == "kernel-build":
            rebuild(project, args.through, fresh=args.fresh, attempt_unported=args.attempt_unported, package_checkpoint=args.package)
        elif args.command == "device":
            query_device(project)
        elif args.command == "kernel":
            import_reference(project, args.reference.expanduser().resolve())
        elif args.command == "build":
            if args.stage == 'ios16-sshrd' and args.kernel_from:
                from .sshrd import build_kernel_swap_sshrd
                build_kernel_swap_sshrd(project, args.kernel_from, replace=args.replace, keep_sep_node=args.keep_sep_node)
            elif args.stage == 'ios16-sshrd':
                build_ios16(project, replace=args.replace)
            elif args.stage == 'ios16':
                build_system(project, replace=args.replace)
            elif args.stage == 'ios17':
                from .boot17 import build_storage17
                build_storage17(project, replace=args.replace)
            else:
                require(not args.replace, '--replace is only implemented for the A9 research builders.')
                build_bootstrap(project)
        elif args.command == "boot" and args.stage == 'ios17':
            from .boot17 import boot_storage17
            boot_storage17(project, port=args.port, plan=args.plan, wait_ssh=not args.no_ssh_wait)
        elif args.command == "boot":
            boot(project, args.stage, port=args.port, plan=args.plan, wait_ssh=not args.no_ssh_wait, kernel_from=args.kernel_from, panic_reboot=args.panic_reboot, panic_hold=args.panic_hold, verbose=args.verbose)
        elif args.command == "capture":
            # collect() picks the booted SSHRD stage (boot-bootstrap or n66 boot-stock-sshrd) and its gate.
            with forward(project, args.port, use_existing=args.existing_forward):
                ssh = collect(project, args.port, args.preboot_hash, args.already_mounted)
                offer_reboot(project, ssh)
        elif args.command == "ssh":
            ssh = SSH(project, args.port, system=args.system)
            with forward(project, args.port, use_existing=args.existing_forward):
                return ssh.interactive()
        elif args.command == 'assistive-touch':
            enable_assistive_touch(project, args.udid)
        elif args.command == 'prepare-stock-sshrd':
            prepare_stock_sshrd(project)
        elif args.command == 'boot-stock-sshrd':
            boot_stock_sshrd(project, port=args.port, plan=args.plan, wait_ssh=not args.no_ssh_wait, keep_watchdog=args.keep_watchdog, with_sep=args.with_sep, with_rsep=args.with_rsep, panic_reboot=args.panic_reboot, panic_hold=args.panic_hold, no_storage=args.no_storage)
        elif args.command == 'prepare-install':
            with installation_lock(project):
                prepare_patches(project)
                prepare_install(project)
        elif args.command in ('prepare-rootfs-patches', 'import-rootfs-patches'):
            with installation_lock(project):
                prepare_patches(project)
        elif args.command == 'nokpp-kernel':
            from .kernel_nokpp import build_nokpp_kernel
            build_nokpp_kernel(project)
        elif args.command == 'ios17-kernel':
            from .kernel_ios17 import build_ios17_kernel
            build_ios17_kernel(project, fmt=args.format, fb_marker=args.fb_marker, marker_colour=int(args.fb_colour, 16), trailer=args.trailer, fb_ladder=args.fb_ladder,
                               rehost=not args.no_rehost, rehost_donor=args.rehost_donor, userland=args.userland, pmu=args.pmu, sn2400=args.sn2400, charging=args.charging, pcie=args.pcie, gpu=args.gpu, gpu_shims=args.gpu_shims, display=args.display, sep_unlock=not args.no_sep_unlock, acm_nowait=not args.no_acm_nowait, touch=args.touch)
        elif args.command == 'install17':
            from .install17 import run as run_install17
            run_install17(project, args.step, port=args.port)
        elif args.command == 'ios17-lockprobe':
            from .kernel_lockprobe_17 import probe as lockprobe17
            lockprobe17(project)
        elif args.command == 'ios17-aksprobe':
            from .kernel_aksprobe_17 import probe as aksprobe17
            aksprobe17(project)
        elif args.command == 'ios17-aksprobe2':
            from .kernel_aksprobe2_17 import probe as aksprobe2_17
            aksprobe2_17(project)
        elif args.command == 'ios17-aksprobe3':
            from .kernel_aksprobe3_17 import probe as aksprobe3_17
            aksprobe3_17(project)
        elif args.command == 'prepare-install17':
            from .install_media17 import prepare_install17
            prepare_install17(project)
        elif args.command == 'ios17-test':
            from . import ios17_tests as t
            if args.action == 'import':
                t.import_assets(project, args.source, force=args.force)
            elif args.action == 'status':
                t.status(project)
            elif args.action == 'gpu':
                t.gpu_test(project, args.mode or 'blit', port=args.port)
            elif args.action == 'display':
                t.display_test(project, args.mode or 'probe', args.pattern, args.irq, args.trace, args.wait_mode, port=args.port)
            elif args.action == 'battery':
                t.battery_reading(project, port=args.port)
            elif args.action == 'charge':
                t.charge_monitor(project, port=args.port)
            elif args.action == 'sep-capture':
                t.sep_capture(project, port=args.port)
            elif args.action == 'sep-backup':
                t.sep_backup(project, port=args.port, rebaseline=args.rebaseline)
            elif args.action == 'sep-run':
                t.sep_run(project, port=args.port)
            elif args.action == 'sep-handshake':
                t.sep_handshake(project, port=args.port)
            elif args.action == 'sep-ram':
                t.sep_ram(project, port=args.port, reuse=args.reuse_ram_xart)
            elif args.action == 'sep-check':
                t.sep_check(project, port=args.port if args.port != 2222 else 2224)
            elif args.action == 'sep-ram-stock':
                t.sep_ram(project, port=args.port, variant='stock15')
            elif args.action == 'acm-probe':
                t.acm_probe(project, port=args.port if args.port != 2222 else 2224)
            elif args.action == 'modem-identity':
                from . import ios17_diag as d
                d.modem_identity(project, port=args.port if args.port != 2222 else d.DIAG_PORT)
            elif args.action in ('bbfs-save', 'bbfs-serve'):
                from . import ios17_diag as d
                port = args.port if args.port != 2222 else d.DIAG_PORT
                if args.action == 'bbfs-save':
                    d.bbfs_save(project, port=port)
                else:
                    d.bbfs_serve(project, args.efs, port=port)
            elif args.action == 'bbfs-capture':
                from . import ios17_diag as d
                d.bbfs_capture(project, port=args.port, pin=args.pin)
            elif args.action == 'baseband-fw-capture':
                from . import ios17_diag as d
                d.baseband_fw_capture(project, port=args.port, pin=args.pin)
            elif args.action in ('diag', 'phone-logs', 'hardware-ro', 'commcenter-restart', 'var-trim', 'fdr-bind'):
                from . import ios17_diag as d
                port = args.port if args.port != 2222 else d.DIAG_PORT
                {'diag': d.diag, 'phone-logs': d.phone_logs, 'hardware-ro': d.hardware_ro,
                 'commcenter-restart': d.commcenter_restart, 'var-trim': d.var_trim,
                 'fdr-bind': d.fdr_bind}[args.action](project, port=port)
            elif args.action == 'system':
                t.system_check(project, port=args.port)
            elif args.action == 'render':
                t.render_test(project, args.source, port=args.port)
            else:
                t.sep_verify(project, port=args.port)
        elif args.command == 'reset-phone-steps':
            from .reset import reset_phone_steps
            reset_phone_steps(project)
        elif args.command == 'ramdisk-status':
            import json as _json
            from .install import ramdisk_status
            print(_json.dumps(ramdisk_status(project, expect=args.expect)), flush=True)
        elif args.command == 'system-apps':
            from .system_apps import stage_system_apps as stage_apps_for_update
            stage_apps_for_update(project)
        elif args.command == 'console':
            from .phone_console import console
            console(project, port=args.port, fmt=args.format, interval=args.interval, remote_port=args.remote_port)
        elif args.command == 'bootlog':
            from .bootlog import install_bootlog, remove_bootlog, fetch_bootlog
            ssh = InstallSSH(project, args.port)
            with installation_lock(project), forward(project, args.port, use_existing=args.existing_forward):
                {'install': install_bootlog, 'remove': remove_bootlog, 'fetch': fetch_bootlog}[args.action](project, ssh)
        elif args.command == 'install':
            # Check all host inputs before opening a device connection or
            # offering any destructive action.
            require_confirmed(project)
            if args.step == 'trollstore':
                ssh = InstallSSH(project, args.port)
                with installation_lock(project), forward(project, args.port, use_existing=args.existing_forward):
                    installed = install_trollstore(project, ssh, args.host_app)
                return 0 if installed else 3      # nothing installed: tell the app so the switch doesn't flip silently
            if args.step in ('staged-apps', 'replace-apple-apps'):
                ssh = InstallSSH(project, args.port)
                with installation_lock(project), forward(project, args.port, use_existing=args.existing_forward):
                    (stage_system_apps if args.step == 'staged-apps' else replace_system_apps)(project, ssh)
                return 0
            if args.step == 'reclaim-stock-system':
                media = _ensure_install_media(project, full=True)
                ssh = InstallSSH(project, args.port)
                with installation_lock(project), forward(project, args.port, use_existing=args.existing_forward):
                    reclaim_stock_system(project, ssh, media)
                return 0
            if args.step in ('haptics-engine', 'haptics-engine-remove'):
                from .haptics_engine import install as install_haptics_engine
                ssh = InstallSSH(project, args.port)
                with installation_lock(project), forward(project, args.port, use_existing=args.existing_forward):
                    install_haptics_engine(project, ssh, remove=args.step.endswith('remove'))
                return 0
            if args.step.endswith(('-patch', '-restore')):
                from .system_patches import install as install_system_patch
                name = args.step.rsplit('-', 1)[0]
                ssh = InstallSSH(project, args.port)
                with installation_lock(project), forward(project, args.port, use_existing=args.existing_forward):
                    install_system_patch(project, ssh, name, restore=args.step.endswith('restore'))
                return 0
            if args.step == 'system-role-placeholder':
                ssh = InstallSSH(project, args.port)
                with installation_lock(project), forward(project, args.port, use_existing=args.existing_forward):
                    system_role_placeholder(project, ssh)
                return 0
            if args.step == 'finalize':
                ssh = InstallSSH(project, args.port)
                with installation_lock(project), forward(project, args.port, use_existing=args.existing_forward):
                    finalize_install(project, ssh)
                    offer_reboot(project, ssh, completed_stage='install-finalize')
                return 0
            say('Using prepared root.dmg.' if args.step == 'rootfs' else 'Checking prepared installation media on the Mac.')
            media = _ensure_install_media(project, full=(args.step != 'rootfs'))
            if args.step in ('all', 'patches'):
                say('Checking prepared rootfs patch archives on the Mac.')
                try:
                    patches = verify_patches(project)
                except PortError:
                    say('Rootfs patches not prepared yet; preparing them now...', 'info')
                    with installation_lock(project):
                        prepare_patches(project)
                    patches = verify_patches(project)
            else:
                patches = None
            with_ssh = not args.without_ssh
            ssh = InstallSSH(project, args.port)
            with installation_lock(project), forward(project, args.port, use_existing=args.existing_forward):
                verify_ramdisk(project, ssh)
                if args.step in ('all', 'patches') and with_ssh:
                    import sys
                    require(sys.stdin.isatty(), 'SSH selection requires an interactive terminal.')
                    answer = input(paint('Install full-system SSH? Recommended for first-boot setup and debugging. [Y/n]: ', 'warning')).strip().lower()
                    require(answer in ('', 'y', 'yes', 'n', 'no'), 'Please enter y or n.')
                    with_ssh = answer not in ('n', 'no')
                if args.step in ('all', 'patches') and with_ssh:
                    ssh.script('[ -x /usr/local/bin/dropbearkey ]\n')
                # `install all` resumes: parts already recorded for the current installation are skipped (an
                # interrupted run can simply be run again). Single-part steps still run as asked.
                stages = project.read_state()['stages']
                current = stages.get('install-rootfs', {}).get('installation_id')

                def done(name):
                    if not (args.step == 'all' and current is not None and stages.get(name, {}).get('installation_id') == current):
                        return False
                    if name == 'install-patches':
                        return installed_patches_are_current(project, patches)
                    return True

                # Share of the progress bar per part (the system image upload dominates).
                from .console import progress, set_span
                parts = {'rootfs': (0.0, 0.55), 'cryptex': (0.55, 0.77), 'apps': (0.77, 0.88), 'patches': (0.88, 0.97),
                         'preboot': (0.97, 1.0)}

                def part(name, text):
                    if args.step == 'all':
                        set_span(*parts[name])
                        progress(0, text)

                part('rootfs', 'Installing the system image')
                if args.step == 'rootfs' or (args.step == 'all' and current is None):
                    install_rootfs(project, ssh, media)
                elif args.step == 'all':
                    from .install import verify_target
                    verify_target(project, ssh)          # the recorded 16.1 volume is still the one on the phone
                    say('System image already installed for this install; continuing.', 'success')
                    stages = project.read_state()['stages']
                part('cryptex', 'Installing the Cryptex files')
                if args.step in ('all', 'cryptex'):
                    if done('install-cryptex'):
                        say('Cryptexes already installed; continuing.', 'success')
                    else:
                        install_cryptex(project, ssh, media)
                part('apps', 'Staging the iOS 16 Apple apps')
                if args.step == 'all':
                    if done('install-staged-apps'):
                        say('Apple apps already staged for this install; continuing.', 'success')
                    else:
                        # Staging the 16.x Apple apps needs the SEP and Data. If that fails, finish the system install anyway:
                        # the apps can be repaired later from the Research screen; patches and Preboot are what the phone needs.
                        try:
                            stage_system_apps(project, ssh)
                        except PortError as error:
                            say(f'Could not stage the Apple apps ({error}). Continuing; repair them later from Research.', 'warning')
                part('patches', 'Applying the system patches')
                if args.step in ('all', 'patches'):
                    if done('install-patches'):
                        say('Rootfs patches already installed; continuing.', 'success')
                    else:
                        install_patches(project, ssh, patches, with_ssh=with_ssh)
                part('preboot', 'Preparing the boot partition')
                if args.step in ('all', 'preboot'):
                    if done('install-preboot'):
                        say('Preboot already prepared; continuing.', 'success')
                    else:
                        install_preboot(project, ssh)
                if args.step == 'all':
                    progress(1.0, 'Installed')
            say('Requested installation stage completed. The iPhone remains in SSHRD; full-iOS boot preparation is a separate stage.', 'success')
        return 0
    except PortError as exc:
        say(f"ERROR: {exc}", 'error')
        return 2
    except subprocess.TimeoutExpired as exc:
        # A tool or the phone stopped answering (hdiutil, codesign, ssh): report it instead of a traceback.
        say(f"ERROR: {Path(str(exc.cmd[0] if isinstance(exc.cmd, (list, tuple)) else exc.cmd)).name} did not finish within "
            f"{int(exc.timeout)} s. Check the phone's connection and run the step again.", 'error')
        return 2
    except subprocess.SubprocessError as exc:
        say(f"ERROR: A helper tool failed: {exc}.", 'error')
        return 2
    except (OSError, ValueError, KeyError) as exc:
        say(f"ERROR: Local input or state is invalid: {exc}. No subsequent stage will run.", 'error')
        return 2
    except (KeyboardInterrupt, EOFError):
        say("\nStopped by the user. Completed stage records are preserved.", 'warning')
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
