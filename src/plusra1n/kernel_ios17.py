"""Build the iOS 17 kernel for an A9 kernel-test boot: CTRR disabled.

CORRECTION (hardware 2026-12-02, confirmed again by F1 2026-12-06): the "no monitor" packaging described below does not
boot. iBEC refuses an lzss kernelcache unless an arm64 Mach-O follows the LZSS stream; use `--trailer monitor16` (the app
always does; `--pcie e3` turns it on automatically, and the storage boot refuses anything else). The paragraph below is
kept as the original hypothesis.

Why no monitor (docs/research/ios17/IBEC_NO_KPP.md): the 6s Plus iBEC (iBoot-7459.140.15) looks for a KPP monitor
appended to the kernelcache and, when there is none, skips all monitor/TZ0 setup and enters the kernel directly. The
A10 iOS 17 kernel has no monitor (it relies on CTRR, which `kernel_ctrr` neutralises), so no iBoot patch is needed.

Formats (`--format`):
- `lzss` (default): Apple's A9 kernel format exactly -- a thin Mach-O in a `complzss` payload -- minus the 0xC000
  monitor trailer. Built by img4lib itself (`-P` byte patch over Apple's IM4P, `-J` LZFSE->LZSS, `-T rkrn`).
- `plain`: the patched kernel stored uncompressed (`-R`). The fallback experiment if iBoot refuses the first.

The A10-only CPU instructions (PAN, A10 Apple registers; `kernel_a10cpu`) are neutralised too, and the A9 SoC drivers
are re-hosted from the pinned 16.7.16 iPad kernel (`kernel_rehost`, rehost.json; rehost=False / --no-rehost skips it). Every output is decoded again and compared byte for byte with the intended kernel before it is recorded. The result
is recorded as this target's `kernel` stage, so `boot ios16-sshrd --kernel-from <this target>` (on the 16.1 target)
builds a kernel-swap bundle with the phone's own ticket and boots it. RAM only. UNVERIFIED on hardware.
"""
import hashlib
import shutil
import struct
import tempfile
import zlib
from pathlib import Path

from .console import say
from .core import PortError, Project, digest_file, load_json, publish_replacing, require
from .img4 import im4p_type

FORMATS = ('lzss', 'plain')
LZSS_HEADER = 0x180
# Bytes after the LZSS stream. Hardware (2026-12-02): iBEC refuses an lzss kernel whose stream ends the payload (both
# the monitor-less iOS 17 kernel and the stripped 16.7.16 one dropped straight back to Recovery). 'zeros' puts a
# zero-filled block of the real monitor's size there: it satisfies the size check without being a monitor image.
TRAILERS = {'none': 0, 'zeros': 0xC000, 'monitor16': 0xC000}
# Hardware (2026-12-02): the zero block was refused too (iBEC error 339, the same exit): what follows the stream must be
# a Mach-O. 'monitor16' appends the KPP monitor from the phone's own working 16.7.16 kernel (pinned). It only starts
# protecting memory when the kernel asks it to, which the A10 iOS 17 kernel (built for CTRR) never does.
MONITOR16_SHA256 = 'c463fae06c69ce8820ebb0d055ee161542fcccdb0bad55ee653a40da16174691'


def kernel_source(project: Project) -> dict:
    source = next((row for row in project.sources if row.get('role') == 'ipad_target' and 'kernelcache' in row), None)
    require(source is not None, f'{project.target} has no pinned iOS 17 kernelcache source.')
    return source


def fetch_kernel(project: Project) -> Path:
    """The pinned iPad kernelcache IM4P, fetched from Apple's IPSW by partial download (about 16 MB)."""
    source = kernel_source(project)
    spec = source['kernelcache']
    folder = project.work / 'kernel-inputs'
    path = folder / spec['member']
    if path.is_file() and digest_file(path, ('sha256',))['sha256'] == spec['sha256']:
        return path
    folder.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix='.kernel-', dir=folder))
    try:
        say(f"Downloading only the iOS {source['version']} kernel ({spec['size'] // 1024**2} MB) from Apple's IPSW...", 'info')
        # pzb strips directory prefixes, so it runs in a private folder.
        project.run([project.tool('pzb'), '-g', spec['member'], '-o', 'kernel.download', source['url']], cwd=staging, timeout=900)
        downloaded = staging / 'kernel.download'
        require(downloaded.is_file() and downloaded.stat().st_size == spec['size'],
                'The downloaded kernel has the wrong size. Check the internet connection and try again.')
        require(digest_file(downloaded, ('sha256',))['sha256'] == spec['sha256'],
                'The downloaded kernel does not match its pinned checksum; refusing to use it.')
        downloaded.replace(path)
        return path
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def fat_slice(data: bytes) -> tuple[int, int]:
    """(offset, size) of the single arm64 slice in a fat kernel, or (0, len) for a thin one."""
    if data[:4] != bytes.fromhex('cafebabe'):
        require(data[:4] == bytes.fromhex('cffaedfe'), 'The kernel is not an arm64 Mach-O.')
        return 0, len(data)
    count = struct.unpack_from('>I', data, 4)[0]
    require(count == 1, f'Expected one slice in the fat kernel, found {count}.')
    _, _, offset, size, _ = struct.unpack_from('>5I', data, 8)
    require(data[offset:offset + 4] == bytes.fromhex('cffaedfe') and offset + size == len(data), 'Unexpected fat kernel layout.')
    return offset, size


def complzss_layout(payload_field: bytes, expected_trailer: int = 0, trailer_bytes: bytes | None = None) -> dict:
    """Header of a complzss payload, checked for the expected trailer after the stream (0 = monitor-less)."""
    require(payload_field.startswith(b'complzss') and len(payload_field) >= LZSS_HEADER, 'Not a complzss payload.')
    _, adler, size, packed, _ = struct.unpack('>8sIIII', payload_field[:24])
    trailer = len(payload_field) - (LZSS_HEADER + packed)
    require(trailer == expected_trailer,
            f'The complzss payload carries a {trailer}-byte trailer; expected {expected_trailer}.')
    if expected_trailer:
        want = b'\0' * expected_trailer if trailer_bytes is None else trailer_bytes
        require(payload_field[LZSS_HEADER + packed:] == want,
                'The trailer is not the zero block.' if trailer_bytes is None else 'The trailer is not the pinned monitor.')
    return {'adler32': adler, 'size': size, 'packed': packed, 'trailer': trailer}


MACHO_ARM64 = bytes.fromhex('cffaedfe')


def monitor_trailer_report(image: bytes) -> dict:
    """What follows the LZSS stream of a packaged kernel (IM4P or IMG4). iBEC 7459.140.15 on the 6s Plus boots an lzss
    kernelcache only when an arm64 Mach-O (the 0xC000 KPP monitor) follows the stream; with none, or a zero block, it
    drops straight back to Recovery with a blank screen (hardware 2026-12-02, IBEC_NO_KPP.md; again F1 2026-12-06)."""
    from .img4 import children, split_image
    if children(image)[0][1] == b'IMG4':
        image = split_image(image)[0]
    field = payload_field(image)
    if not field.startswith(b'complzss') or len(field) < LZSS_HEADER:
        return {'format': 'other', 'trailer': 0, 'macho': False, 'sha256': None}
    packed = struct.unpack('>I', field[16:20])[0]
    tail = field[LZSS_HEADER + packed:]
    return {'format': 'complzss', 'trailer': len(tail), 'macho': tail[:4] == MACHO_ARM64,
            'sha256': hashlib.sha256(tail).hexdigest() if tail else None}


def require_monitor_trailer(image: bytes, what: str = 'The kernelcache') -> dict:
    """Refuse a kernel image iBEC is known to reject (see monitor_trailer_report)."""
    report = monitor_trailer_report(image)
    require(report['format'] == 'complzss' and report['trailer'] == TRAILERS['monitor16'] and report['macho'],
            f"{what} has no KPP monitor trailer after its LZSS stream (format {report['format']}, trailer "
            f"{report['trailer']} bytes): iBEC refuses it and the phone drops back to Recovery with a blank screen "
            "(F1, 2026-12-06). Rebuild the kernel with --trailer monitor16 (automatic for --pcie e3).")
    return report


def append_trailer(im4p: bytes, trailer: bytes) -> bytes:
    """The same IM4P with `trailer` appended to its payload field (everything else byte-identical)."""
    from .img4 import children, pack
    rows = children(im4p)
    require(rows[0][1] == b'IM4P' and rows[3][0] == 4, 'Unexpected IM4P layout.')
    body = b''.join(pack(4, rows[3][1] + trailer) if index == 3 else raw for index, (_, _, raw) in enumerate(rows))
    result = pack(0x30, body)
    require(payload_field(result) == rows[3][1] + trailer, 'IM4P trailer append failed.')
    return result


def payload_field(im4p: bytes) -> bytes:
    from .img4 import children
    rows = children(im4p)
    require(rows[0][1] == b'IM4P' and rows[3][0] == 4, 'Unexpected IM4P layout.')
    return rows[3][1]


def apply_monitor_patches(project: Project, trailer: bytes) -> bytes:
    """Research-only word patches to the pinned monitor (profiles/targets/<target>/monitor-patches.json), each checked
    against its expected word first. Applied after the sha256 pin, so the pin still names the original monitor."""
    path = project.profile_path('monitor-patches.json')
    if not path.is_file():
        return trailer
    spec = load_json(path)
    require(spec.get('schema') == 1, 'Unexpected monitor-patches.json.')
    from .sshrd import apply_ibec_patches            # same checked word-patch format
    return apply_ibec_patches(trailer, [p for p in spec['patches'] if p.get('enabled', True)])


def monitor16(project: Project) -> bytes:
    """The KPP monitor trailer of this board's working 16.7.16 kernelcache (already downloaded), checked by sha256."""
    board = Project(project.root, project.target.replace('21H461', '20H392'))
    for im4p in sorted((board.work / 'kernel-source').glob('*/kernelcache.im4p')):
        field = payload_field(im4p.read_bytes())
        if not field.startswith(b'complzss'):
            continue
        packed = struct.unpack('>I', field[16:20])[0]
        trailer = field[LZSS_HEADER + packed:]
        if hashlib.sha256(trailer).hexdigest() == MONITOR16_SHA256:
            return apply_monitor_patches(project, trailer)
    raise PortError(f'The 16.7.16 KPP monitor was not found: build or boot {board.target} once so its kernel is '
                    'downloaded.')


def build_ios17_kernel(project: Project, *, fmt: str = 'lzss', fb_marker: bool = False,
                       marker_colour: int = 0xffffffff, trailer: str = 'none', fb_ladder: bool = False,
                       rehost: bool = True, rehost_donor: Path | None = None, userland: str = '16', pmu: bool = False, sn2400: bool = False, charging: bool = False,
                       pcie: str | None = None, gpu: bool = False, gpu_shims: bool = False, display: str | None = None,
                       sep_unlock: bool = True, acm_nowait: bool = True, touch: str | None = None,
                       h6r: bool = False, modem: bool = False, data_rw: bool = False) -> dict:
    from .kc import KC
    from .kernel_ctrr import apply_ctrr_disable
    from .kernel_image import bpatch
    require(fmt in FORMATS, f'Unknown kernel format {fmt!r}; use one of {", ".join(FORMATS)}.')
    require(trailer in TRAILERS, f'Unknown trailer {trailer!r}; use one of {", ".join(TRAILERS)}.')
    require(trailer == 'none' or fmt == 'lzss', 'A trailer only applies to the lzss format.')
    require(project.research and project.profile['target']['version'].startswith('17'),
            'This builder is for the iOS 17 kernel research targets.')
    if charging:   # P5: only on top of the whole B3 power chain, else the restored usb_500_100 lookup blocks USB
        require(pmu and sn2400 and rehost, '--charging needs --pmu and --sn2400 (the B3 power chain).')
        require(load_json(project.profile_path('d2255-bindings.json')).get('hold_charger', True) is False,
                '--charging needs the charger personality released (d2255-bindings.json hold_charger false).')
    # H6R (77-sep-storage-plan.md): only on the e3 storage kernel, on top of H6. The variant passed down becomes 'e3r';
    # every other `pcie == 'e3'` decision below (rootful, lockstate, trailer, touch) is unchanged.
    require(not h6r or pcie == 'e3', '--h6r is an e3 storage-kernel stage (it needs H6): add --pcie e3.')
    # 78-baseband-plan.md: the modem stage releases kernel hold H2 (AppleBasebandPCI) as the LAST stage, after H6R, on the
    # e3 storage kernel (it only runs on the SEP + keybag storage boot); the devicetree hold P1-hold-baseband follows the
    # receipt's 'modem'.
    require(not modem or (pcie == 'e3' and h6r), '--modem is an e3 storage-kernel option with H6R: add --pcie e3 --h6r.')
    # 78 section 50 (Route 1, EXPERIMENTAL): the fail-open H6R cave (internal NVMe container mounts read-write) plus the
    # effaceable un-hold (H3 reversed). Needs H6R (it replaces its cave body) on the e3 storage kernel.
    require(not data_rw or (pcie == 'e3' and h6r), '--data-rw is the Route-1 H6R option: add --pcie e3 --h6r.')
    require(gpu or not gpu_shims, '--gpu-shims patches the re-hosted GPU stack: add --gpu.')
    require(display is None or (gpu and gpu_shims), '--display is profiled on the GPU kernel with shims: add --gpu --gpu-shims.')
    if touch is not None:     # 56-touch-plan.md: pinned on the last clean display boot (d5d), e3 storage kernel only
        from .kernel_touch_17 import require_touch_display
        require_touch_display(display, touch)
        require(pcie == 'e3' and userland == '17' and fmt == 'lzss',
                '--touch is pinned on the d5d storage kernel: add --pcie e3 --pmu --sn2400 --charging --gpu --gpu-shims '
                '--display d5d --userland 17.')
    # F1 (2026-12-06): an e3 kernel built with the CLI default `--trailer none` was refused by iBEC (no monitor after the
    # LZSS stream -> straight back to Recovery, blank screen, kernel never ran). Every kernel that ever booted on the
    # phone carried monitor16 (the app always passes it), so the storage (e3) kernel gets it automatically.
    if pcie == 'e3' and fmt == 'lzss' and trailer == 'none':
        trailer = 'monitor16'
        say('e3 storage kernel: using --trailer monitor16 (iBEC refuses an lzss kernel without the monitor; F1 was '
            'never started).', 'info')
    profile = load_json(project.profile_path('ctrr-disable.json'))
    source_im4p = fetch_kernel(project)
    img4 = project.tool('img4')
    parent = project.work / 'build'
    parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='ios17-kernel-', dir=parent))
    try:
        original = work / 'original.fat'
        project.run([img4, '-i', source_im4p, '-o', original])
        data = original.read_bytes()
        offset, size = fat_slice(data)
        kc = KC(original)
        # A10-only CPU instructions (PAN, A10 Apple registers) first: their profile is pinned to the pristine kernel.
        # Without this the first PAN toggle faults and the boot dies silently.
        from .kernel_a10cpu import apply_a10_cpu
        cpu = load_json(project.profile_path('a10-cpu.json'))
        patched = apply_a10_cpu(data, kc, cpu, slice_offset=offset, slice_size=size)
        cpu_sites = len(cpu['sites'])
        patched = apply_ctrr_disable(patched, kc, profile)
        sites = len(profile['sites'])
        # The A9's boot-CPU errata instead of the A10's (before the markers, so they take the next free cave).
        from .kernel_a9errata import apply_a9_errata
        errata = apply_a9_errata(patched, kc, load_json(project.profile_path('a9-errata.json')), original=data, userland=userland,
                                 drop=('charging',) if charging else ())
        patched = errata.pop('patched')
        # Re-host the A9 SoC drivers (rehost.json, R1/R2/R3a/R3b): rewrites only the slot kexts' segments, the prelink
        # XML and (R3a) AMFI's three ApplePMGR import words, so the CPU/CTRR/errata words above and the marker caves
        # below (XNU __TEXT_EXEC) are untouched.
        rehosted = None
        if rehost:
            from .kernel_rehost import apply_rehost
            before = patched
            patched, rehosted = apply_rehost(project, patched, donor=rehost_donor)
            if rehosted and patched != before:
                from .kernel_rehost import patched_spans, require_unchanged
                require_unchanged(before, patched, kc, patched_spans(
                    cpu, profile, load_json(project.profile_path('a9-errata.json')), errata))
        # Research (iOS 17 PMU plan, REHOST.md): the phone's D2255 PMU driver into the D2365 slot, after the re-host.
        # Only the slot segments and the prelink info change; identity gates guard the register primitives.
        pmu_record = None
        if pmu:
            require(rehost, 'The D2255 PMU stage is profiled on the re-hosted kernel; drop --no-rehost.')
            from .kernel_d2255_17 import apply_d2255_17
            patched, pmu_record = apply_d2255_17(project, patched, work)
        # Research (SN2400 plan, REHOST.md): the phone's tigris charger-chip driver into the AppleOrion slot, after the PMU.
        sn2400_record = None
        if sn2400:
            require(pmu, 'The SN2400 stage needs the D2255 PMU stage (--pmu): tigris interrupts and the charger hold come from it.')
            from .kernel_sn2400_17 import apply_sn2400_17
            patched, sn2400_record = apply_sn2400_17(project, patched, work)
        # Research (storage plan, REHOST.md): the phone's PCIe stack (PC1-PC3, pcie-rehost.json) with NVMe held.
        pcie_record = None
        if pcie:
            require(sn2400 and charging, '--pcie is profiled on the P5 charging kernel: add --pmu --sn2400 --charging.')
            from .kernel_pcie_17 import apply_pcie_17
            patched, pcie_record = apply_pcie_17(project, patched, work, pcie)
        # F0 blocker B2 (2026-12-06): sealed-root auth in bsd_init. Same three sites as iOS 16 kernel_base.rootful();
        # only on e3 (storage boot), after H6. XNU + APFS code is untouched by the PCIe re-host; KC is rebuilt from the
        # current bytes so file offsets match any earlier same-size edits.
        rootful_record = None
        if pcie == 'e3':
            from .kernel_rootful_17 import apply_rootful_17, PROFILE as ROOTFUL_PROFILE
            rootful_path = work / 'rootful-input.raw'
            rootful_path.write_bytes(patched)
            patched, rootful_record = apply_rootful_17(patched, KC(rootful_path),
                                                      load_json(project.profile_path(ROOTFUL_PROFILE)))
            rootful_path.unlink(missing_ok=True)
            say(f"e3 rootful (sealed-root): {len(rootful_record['sites'])} sites "
                f"({', '.join(s['id'] for s in rootful_record['sites'])}).", 'info')
        # Research (GPU plan, REHOST.md): the phone's 16.7.16 GPU kernel stack (G1-G3, gpu-rehost.json), after the PCIe stage.
        gpu_record = None
        if gpu:
            require(pcie in ('e2', 'e3'), '--gpu is profiled on the PCIe e2 kernel (gpu-rehost.json input; e3 differs only in APFS '
                    'holds): add --pcie e2 or e3 (and --pmu --sn2400 --charging).')
            from .kernel_gpu_17 import apply_gpu_17
            patched, gpu_record = apply_gpu_17(project, patched, work, shims=gpu_shims)
        # Research (display plan, REHOST.md "Display route decided"): display stages, one hold released per boot.
        display_record = None
        if display:
            from .kernel_display_17 import apply_display_17
            patched, display_record = apply_display_17(project, patched, work, display)
        # F4 (2026-12-07 stackshot): SEP-less boot reports deviceLockState=Locked, so containermanagerd never hands out
        # data containers and lsd/SpringBoard wait forever. On this boot /var is RAM tmpfs and Data is never mounted, so
        # only the reported state gates the waiters. Force ACM _currentDeviceStateFromKeybag to report Unlocked (0).
        # UNPROVEN: whether this reaches the home screen is what the boot test decides. e3 only. Runs AFTER display so
        # display-graft.json's input_raw_sha256 check still passes on the pre-lockstate kernel (lockstate only patches
        # AppleCredentialManager, which the display stages do not touch).
        lockstate_record = None
        if pcie == 'e3' and sep_unlock:
            from .kernel_lockstate_17 import apply_lockstate_17, find_sites as lockstate_sites
            ls_path = work / 'lockstate-input.raw'
            ls_path.write_bytes(patched)
            ls_kc = KC(ls_path)
            patched, lockstate_record = apply_lockstate_17(patched, ls_kc, lockstate_sites(ls_kc))
            ls_path.unlink(missing_ok=True)
            say(f"e3 SEP-less device-lock-state: {len(lockstate_record['sites'])} sites forced to Unlocked "
                f"({', '.join(s['id'] for s in lockstate_record['sites'])}).", 'info')
        # 46-autoboot5 (2026-12-09): SpringBoard's lock-screen bring-up blocks in ACMContextCreate (cmd 36) because
        # AppleSEPCredentialManager waits with timeout UINT64_MAX for sep-endpoint,scrd, which no sepOS publishes on
        # this boot. ACM-NOWAIT: the four endpoint lookups check once (timeout 0) and the request fails fast with
        # 0xe00002c9, as on iOS 16. Unchanged when the endpoint exists. e3 only, after lockstate (both patch ACM only).
        acm_nowait_record = None
        if pcie == 'e3' and acm_nowait:
            from .kernel_acmnowait_17 import apply_acmnowait_17, PROFILE as ACM_NOWAIT_PROFILE
            nw_path = work / 'acm-nowait-input.raw'
            nw_path.write_bytes(patched)
            patched, acm_nowait_record = apply_acmnowait_17(patched, KC(nw_path),
                                                            load_json(project.profile_path(ACM_NOWAIT_PROFILE)))
            nw_path.unlink(missing_ok=True)
            say(f"e3 SEP-less ACM endpoint check: {len(acm_nowait_record['sites'])} waits check once instead of "
                f"forever ({', '.join(s['id'] for s in acm_nowait_record['sites'])}).", 'info')
        # F1 (2026-12-06 overnight): e3 storage boot without --fb-ladder was blank after bootx (SSH timeout).
        # F0 (same e3, no rootful) had all 36 ladder hooks including io_panic and painted the rootvp panic.
        # Auto-enable the ladder on e3 so the next stop is visible (bands and/or held panic text). GPU/display
        # are still optional; F0 proved panic text does not need them when the ladder is present.
        if pcie == 'e3' and not fb_ladder:
            fb_ladder = True
            say('e3 storage kernel: enabling --fb-ladder (panic text + checkpoint bands; F1 was blind without it).',
                'info')
        marker = None
        if fb_ladder:
            from .kernel_fbmark import apply_fb_ladder
            ladder = load_json(project.profile_path('fb-ladder.json'))
            require(ladder.get('schema') == 1, 'Unexpected fb-ladder schema.')
            marker = apply_fb_ladder(patched, kc, slice_offset=offset, checkpoints=ladder['checkpoints'],
                                     cumulative=bool(ladder.get('cumulative')),
                                     io_map=ladder.get('ml_io_map'), status_slot=ladder.get('status_slot'))
            patched = marker.pop('patched')
        elif fb_marker:
            from .kernel_fbmark import apply_fb_marker
            marker = apply_fb_marker(patched, kc, slice_offset=offset, colour=marker_colour)
            patched = marker.pop('patched')
        # Research (touch, docs/ios17-logs/56-touch-plan.md Stage 0a): one AppleMultitouchSPI personality in the prelink
        # XML, no code bytes. LAST, after display and every e3 code patch (none of them touch the prelink XML), so its
        # input is byte for byte the kernel that booted cleanly with display d5d (touch-17.json input_raw_sha256).
        touch_record = None
        if touch:
            from .kernel_touch_17 import apply_touch_17
            sliced, touch_record = apply_touch_17(project, patched[offset:offset + size], work, touch)
            patched = patched[:offset] + sliced + patched[offset + size:]
            say(f"Touch {touch}: {touch_record['personality']} in {touch_record['bundle']} "
                f"(prelink XML +{touch_record['output_gates']['prelink_xml_growth']} bytes; RAM-only, not a tested kernel).", 'info')
        # H6R (77-sep-storage-plan.md): the LAST code stage, after touch, so every input-sha gate above saw the bytes it
        # pins. Lets one exactly-32 MiB external (RAM) APFS container mount read-write; every NVMe container stays
        # read-only under H6, and nx_rw_update keeps H6's constant answer.
        h6r_record = None
        if h6r:
            from .kernel_pcie_17 import apply_h6r_17
            h6r_path = work / 'h6r-input.raw'
            h6r_path.write_bytes(patched)
            patched, h6r_record = apply_h6r_17(patched, KC(h6r_path), data_rw=data_rw)
            h6r_path.unlink(missing_ok=True)
            if data_rw:
                say(f"e3 H6R Route-1: {len(h6r_record['sites'])} sites, {h6r_record['pins']} pins; the INTERNAL NVMe "
                    'container may mount read-write (iOS 16 Data + xART exposed), every other device as under H6.', 'warning')
            else:
                say(f"e3 H6R: {len(h6r_record['sites'])} sites, {h6r_record['pins']} pins; only an exactly-32 MiB external "
                    'APFS container may mount read-write, every NVMe container stays read-only (H6).', 'info')
        modem_record = None
        if modem:   # after H6R: the last stage, so no earlier input-sha gate sees it
            from .kernel_pcie_17 import release_modem_hold_17
            modem_path = work / 'modem-input.raw'
            modem_path.write_bytes(patched)
            patched, modem_record = release_modem_hold_17(patched, KC(modem_path))
            modem_path.unlink(missing_ok=True)
            say(f"Modem: hold H2 released last ({modem_record['bundle'].rsplit('.', 1)[-1]} {modem_record['key']} "
                f"{modem_record['value']}); the devicetree drops P1-hold-baseband with it.", 'info')
        # 78 section 50 (Route 1, EXPERIMENTAL): un-hold the effaceable driver (H3 reversed) so the real per-device key
        # returns. A prelink-XML personality change only (no code bytes), so it may run after the code stages above;
        # only on a Route-1 (data_rw) kernel. On every other build H3 stays held and effaceable stays absent.
        effaceable_record = None
        if data_rw:
            from .kernel_pcie_17 import release_effaceable_hold_17
            eff_path = work / 'effaceable-input.raw'
            eff_path.write_bytes(patched)
            patched, effaceable_record = release_effaceable_hold_17(patched, KC(eff_path))
            eff_path.unlink(missing_ok=True)
            say(f"Route-1 effaceable: hold H3 released ({effaceable_record['bundle'].rsplit('.', 1)[-1]} "
                f"{effaceable_record['key']} {effaceable_record['value']}); AppleEffaceableStorage returns.", 'warning')
        # 78 section 13 (2026-12-11): with ACM-NOWAIT the one-time SCRD init (performSCRDInitialization) runs before
        # plusra1n-sep boots the SEP, fails, and latches its done flag, so the SEP rejects every later ACM command
        # (acmErr -3, ACMContextCreate 0xe00002c9). ACM-SCRD-RETRY: a failed init leaves the flag clear and the next
        # command sends it again. Applied with ACM-NOWAIT (without it the kernel waits and the init cannot fail this
        # way). After modem, the last code stage, so the touch input-sha gate and H6R's word gates never see it.
        acm_scrd_record = None
        if pcie == 'e3' and acm_nowait:
            from .kernel_acmscrd_17 import apply_acmscrd_17, PROFILE as ACM_SCRD_PROFILE
            sc_path = work / 'acm-scrd-input.raw'
            sc_path.write_bytes(patched)
            patched, acm_scrd_record = apply_acmscrd_17(patched, KC(sc_path),
                                                        load_json(project.profile_path(ACM_SCRD_PROFILE)))
            sc_path.unlink(missing_ok=True)
            say(f"e3 ACM SCRD init retry: {len(acm_scrd_record['sites'])} site (a failed SEP init is sent again "
                "instead of latching).", 'info')
        # 78 section 26 (2026-12-12): the phone's 15.8.8 SEP predates the iOS 16+ 28-byte request header and refuses
        # every req=4 command that carries it (acmErr -3). ACM-V0: req=4 is written without the header and the reply
        # floor is the 15.8.8 one (8 bytes). Same condition and place as ACM-SCRD-RETRY.
        acm_v0_record = None
        if pcie == 'e3' and acm_nowait:
            from .kernel_acmv0_17 import apply_acmv0_17, PROFILE as ACM_V0_PROFILE
            v0_path = work / 'acm-v0-input.raw'
            v0_path.write_bytes(patched)
            patched, acm_v0_record = apply_acmv0_17(patched, KC(v0_path), load_json(project.profile_path(ACM_V0_PROFILE)))
            v0_path.unlink(missing_ok=True)
            say(f"e3 ACM 15.8.8 request format: {len(acm_v0_record['sites'])} sites (no v1 header on SEP commands, "
                "8-byte reply header accepted).", 'info')
        if fmt == 'lzss':
            # img4lib re-encodes the patched payload as LZSS and keeps only the arm64 slice, like Apple's A9 kernels.
            (work / 'kernel.bpatch').write_text(bpatch(data, patched))
            out = work / 'kernelcache.im4p'
            project.run([img4, '-i', source_im4p, '-o', out, '-T', 'rkrn', '-P', work / 'kernel.bpatch', '-J'])
            expected = patched[offset:offset + size]
        else:
            (work / 'patched.fat').write_bytes(patched)
            out = work / 'kernelcache.im4p'
            project.run([img4, '-i', source_im4p, '-o', out, '-T', 'rkrn', '-R', work / 'patched.fat'])
            expected = patched
        tail = monitor16(project) if trailer == 'monitor16' else b'\0' * TRAILERS[trailer]
        if tail:
            out.write_bytes(append_trailer(out.read_bytes(), tail))
        payload = out.read_bytes()
        require(im4p_type(payload) == 'rkrn', 'The packaged kernel is not type rkrn.')
        decoded = work / 'decoded.raw'
        project.run([img4, '-i', out, '-o', decoded])
        require(decoded.read_bytes() == expected, 'The packaged kernel does not decode to the CTRR-patched kernel.')
        info = {'format': fmt, 'monitor': None, 'ctrr_sites': sites, 'a10_cpu_sites': cpu_sites,
                'fb_marker': marker, 'trailer': trailer, 'a9_errata': errata, 'rehost': rehosted, 'pmu': pmu_record, 'sn2400': sn2400_record, 'pcie': pcie_record, 'rootful': rootful_record, 'lockstate': lockstate_record, 'acm_nowait': acm_nowait_record, 'acm_scrd': acm_scrd_record, 'acm_v0': acm_v0_record,'h6r': h6r_record, 'modem': modem_record, 'effaceable': effaceable_record, 'gpu': gpu_record, 'display': display_record,
                'touch': touch_record, 'source_im4p_sha256': kernel_source(project)['kernelcache']['sha256']}
        if fmt == 'lzss':
            header = complzss_layout(payload_field(payload), len(tail), tail if trailer == 'monitor16' else None)
            require(header['size'] == len(expected) and header['adler32'] == zlib.adler32(expected),
                    'The complzss header does not describe the patched kernel.')
            info['lzss_packed_size'] = header['packed']
        images = work / 'images'
        images.mkdir()
        shutil.copyfile(out, images / 'kernelcache.im4p')
        destination = project.output / 'kernel'
        kept = publish_replacing(images, destination)
        if kept:
            say(f'Previous kernel kept aside (not deleted): {kept}', 'info')
    except BaseException:
        say(f'Build workspace retained: {work}', 'info')
        raise
    shutil.rmtree(work, ignore_errors=True)
    final = destination / 'kernelcache.im4p'
    record = {'im4p': str(final), 'im4p_sha256': hashlib.sha256(payload).hexdigest(),
              'raw_sha256': hashlib.sha256(expected).hexdigest(), **info, 'userland': userland}
    project.record('kernel', record)
    say(f"iOS {project.profile['target']['version']} kernel ready ({fmt}, trailer {trailer}, {sites} CTRR sites, A9 errata block, "
        f"{cpu_sites} A10-only CPU instructions neutralised): {final}", 'success')
    if rehosted:
        ran = [stage['id'] for stage in rehosted['stages'] if stage.get('enabled')]
        say(f"A9 drivers re-hosted: {', '.join(ran) or 'none (all stages disabled)'} (rehost.json; --no-rehost skips).",
            'info')
    elif not rehost:
        say('Re-host skipped (--no-rehost): the A9 SoC drivers are not in this kernel.', 'warning')
    if marker:
        bands = marker['bands']
        layout = ('one block from the top, in the colour of the last checkpoint reached, its height in sixteenths'
                  if marker.get('cumulative') else 'one band per checkpoint from the top, each 1/16 of the screen')
        say(f"Framebuffer markers ON: {len(bands)} checkpoints, {layout}, painted before any console:", 'info')
        for band in bands:
            say(f"  band {band['band']} ({band['colour']}): {band['label']}", 'info')
        if marker.get('panic_text'):
            text = marker['panic_text']
            say(f"Panic text screen ON: renderer at {text['va']} ({text['size']} bytes, vinfo {text['vinfo']}); a panic "
                "after the console is up shows its full message and holds, earlier panics show the stripe codes.", 'info')
    say(f"Next: on the iOS 16.1 target, boot ios16-sshrd --kernel-from {project.target} (RAM only). RESEARCH, never booted.",
        'info')
    return record
