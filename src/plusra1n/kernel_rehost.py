"""Re-host the A9 SoC drivers in the iOS 17 kernel test (stages R1, R2, ...; docs/research/ios17/REHOST.md).

Each stage transplants one driver from the iPad6,11 iPadOS 16.7.16 kernel (the A9 donor, pinned by its raw sha256)
into the allocation of an A10-only kext of the stock iOS 17 kernel that nothing depends on, with the existing slot
engine (`kernel_transplant.apply`, version_marker=False: the stock kernel carries no chain marker). The donor's
pointers into other kexts are rebound through the stage's reviewed private bindings (rehost.json, seeded from
docs/research/ios17/rehost/core-private-17.json by tools/derive_rehost_bindings.py, each with a short "why"):
- {"target": "0x..."}: an address in the iOS 17 kernel;
- {"stage": "R1"}: an address inside the driver an earlier stage transplanted (resolved from that stage's placement).
Every private target of the donor must have a binding and every binding must be used, or the build stops.

The engine changes only the slot's four segments and the prelink XML, so the A10-CPU/CTRR/A9-errata words, their code
caves (in XNU's own __TEXT_EXEC) and the AppleImage4 errata site (another kext) are untouched; build_ios17_kernel
runs the re-host after the A9 errata and before the framebuffer markers, and checks those words again afterwards.
RESEARCH, unverified on hardware.
"""
import hashlib
import shutil
import struct
import tempfile
from pathlib import Path

from .console import say
from .core import Project, digest_file, require

PROFILE = 'rehost.json'
# iPad6,11 iPadOS 16.7.16 (20H392) kernelcache.release.ipad6f, decoded (img4 -i): the kernel core-private-17.json was
# mapped from. A research copy once named k16.raw was the iPhone 15.8.8 kernel; anything but this file is refused.
DONOR_SHA256 = '4242a4d2cc20e08bc6abe69546c540a884209e6c85a0638841e592ca1f1e57a2'
DONOR_CACHE = Path('kernel-inputs/rehost_donor/kernel.raw')
# The 20H392 board target already decodes this kernel for its own chain (role ipad_target, kernel.source.raw).
SIBLING_SOURCE = Path('kernel-inputs/ipad_target/kernel.source.raw')
# REHOST.md audit: core-private-17 maps these five ApplePMGR targets wrongly (writeReg32 0x...a30424 went to writeReg64
# 0x...ac568c, ...). They belong to the PMGR stage (R3); any stage that binds them must use these corrections.
KNOWN_CORRECTIONS = {0xfffffff005a30424: 0xfffffff005ac6424, 0xfffffff005a2eb6c: 0xfffffff005ac4b20,
                     0xfffffff005a2ee28: 0xfffffff005ac4db8, 0xfffffff005a2f060: 0xfffffff005ac4ff0,
                     0xfffffff005a2e588: 0xfffffff005ac4268}
# Devicetree compatibles that would start the iOS 17 twins of R1/R2 (AppleHurricaneErrorHandler defines the same
# AppleARM64ErrorHandler class as AppleTwisterErrorHandler; AppleT8010 depends on it): never alongside the re-host.
TWIN_COMPATIBLES = ('t8010', 'hurricane', 'cpu-error-handler')
SEGMENTS = ('__TEXT', '__TEXT_EXEC', '__DATA', '__DATA_CONST')


def validate_profile(profile: dict) -> list[dict]:
    """Static checks of rehost.json; returns its stages."""
    require(profile.get('schema') == 1, f'Unexpected {PROFILE} schema.')
    require(profile.get('donor', {}).get('raw_sha256') == DONOR_SHA256,
            f'{PROFILE} must pin the iPad6,11 16.7.16 donor kernel ({DONOR_SHA256[:16]}...).')
    stages, seen, slots = profile.get('stages') or [], [], []
    require(stages, f'{PROFILE} has no stages.')
    by_donor_va = {}
    for stage in stages:
        sid = stage.get('id')
        require(isinstance(sid, str) and sid not in seen, f'Bad or duplicate re-host stage id {sid!r}.')
        require(isinstance(stage.get('enabled'), bool), f'{sid}: "enabled" must be true or false.')
        require(stage.get('donor_raw_sha256') == DONOR_SHA256, f'{sid}: the donor pin is not the 16.7.16 iPad kernel.')
        require(isinstance(stage.get('keep_personalities', True), bool), f'{sid}: keep_personalities must be a boolean.')
        for key in ('donor', 'slot'):
            require(isinstance(stage.get(key), str) and stage[key].startswith('com.apple.'), f'{sid}: bad {key}.')
        segs = stage.get('slot_segments') or {}
        require(set(segs) == set(SEGMENTS), f'{sid}: slot_segments must list {", ".join(SEGMENTS)}.')
        ranges = {n: (int(a, 16), int(b, 16)) for n, (a, b) in segs.items()}
        require(all(a < b for a, b in ranges.values()), f'{sid}: empty slot segment.')
        slots.append((sid, ranges))
        targets = {}
        for donor_va, row in (stage.get('bindings') or {}).items():
            va = int(donor_va, 16)
            require(isinstance(row.get('why'), str) and len(row['why']) > 10, f'{sid} {donor_va}: binding has no "why".')
            require(('target' in row) != ('stage' in row), f'{sid} {donor_va}: give exactly one of target/stage.')
            if 'stage' in row:
                require(row['stage'] in seen, f'{sid} {donor_va}: stage {row["stage"]!r} is not an earlier stage.')
                continue
            target = int(row['target'], 16)
            require(va not in KNOWN_CORRECTIONS or KNOWN_CORRECTIONS[va] == target,
                    f'{sid} {donor_va}: known-wrong ApplePMGR binding; use the audited correction (REHOST.md).')
            require(target not in targets, f'{sid}: {donor_va} and {targets.get(target)} bind to the same target {target:#x}.')
            targets[target] = donor_va
            require(by_donor_va.setdefault(va, target) == target, f'{donor_va}: stages disagree on its target.')
        seen.append(sid)
    for sid, ranges in slots:
        for other in stages:
            for donor_va, row in (other.get('bindings') or {}).items():
                if 'target' in row:
                    t = int(row['target'], 16)
                    require(not any(a <= t < b for a, b in ranges.values()),
                            f'{other["id"]} {donor_va}: binds into {sid}\'s evicted slot.')
    return stages


def check_devicetree(patches: dict) -> None:
    """No enabled devicetree patch may start R1/R2's iOS 17 twins (AppleT8010, AppleHurricaneErrorHandler).

    Every string the patch carries is checked (any kind, any field), except its own commentary."""
    commentary = {'id', 'hypothesis', 'safety', 'note', 'disabled_because', 'why'}

    def strings(value):
        if isinstance(value, str):
            yield value
        elif isinstance(value, dict):
            for key, item in value.items():
                if key not in commentary:
                    yield from strings(item)
        elif isinstance(value, list):
            for item in value:
                yield from strings(item)

    for patch in patches.get('patches', []):
        if patch.get('enabled', True):
            text = ' '.join(strings(patch)).lower()
            require(not any(word in text for word in TWIN_COMPATIBLES),
                    f"Devicetree patch {patch['id']} is enabled: with the re-host it would start a second "
                    'AppleARM64ErrorHandler/arm-io driver. Disable it (enabled=false) or build with --no-rehost.')


def pinned_donor(candidates: list[Path], cache: Path, pin: str = DONOR_SHA256) -> Path:
    """The first existing candidate whose sha256 is the pin, copied into `cache`; any other file is refused."""
    if cache.is_file():
        require(digest_file(cache, ('sha256',))['sha256'] == pin, f'The cached re-host donor {cache} changed; delete it.')
        return cache
    for path in candidates:
        if path is None or not Path(path).is_file():
            continue
        actual = digest_file(path, ('sha256',))['sha256']
        require(actual == pin, f'{path} is not the pinned re-host donor (sha256 {actual[:16]}..., need {pin[:16]}...); '
                               'refusing it.')
        cache.parent.mkdir(parents=True, exist_ok=True)
        temp = cache.with_name(cache.name + '.partial')
        shutil.copyfile(path, temp)
        require(digest_file(temp, ('sha256',))['sha256'] == pin, 'The re-host donor changed while being copied.')
        temp.replace(cache)
        return cache
    require(False, 'The re-host donor (iPad6,11 iPadOS 16.7.16 kernel, decoded) is not available: build the 20H392 '
                   'target\'s kernel once (it decodes the same file), or pass --rehost-donor PATH to the decoded '
                   f'kernelcache.release.ipad6f (sha256 {pin[:16]}...). Or build with --no-rehost.')


def donor_path(project: Project, explicit: Path | None = None) -> Path:
    sibling = None
    if '21H461' in project.target:
        board = project.target.replace('21H461', '20H392')
        if (project.root / 'profiles/targets' / board).is_dir():
            sibling = Project(project.root, board).work / SIBLING_SOURCE
    explicit_list = [Path(explicit)] if explicit else []
    if explicit:
        require(Path(explicit).is_file(), f'--rehost-donor: {explicit} does not exist.')
    return pinned_donor(explicit_list + [sibling], project.work / DONOR_CACHE)


def private_targets(donor, kernel, bundle: str) -> dict[int, list[int]]:
    """{donor VA: [donor pointer slots]} for the donor bundle's pointers the engine cannot relink by itself
    (not inside the bundle, and not an exported symbol present in `kernel`): exactly what needs a private binding."""
    from .kernel_chestnut import relocations
    from .kernel_transplant import fast_symbols
    segs = [s for s in donor.ksegments(bundle) if s['size']]
    inside = lambda a: any(s['addr'] <= a < s['addr'] + s['size'] for s in segs)
    _, donor_names = fast_symbols(donor)
    names, _ = fast_symbols(kernel)
    base, offsets = relocations(donor)
    found = {}
    for off in offsets:
        slot = base + off
        if not inside(slot):
            continue
        value = struct.unpack('<Q', donor.read(slot, 8))[0]
        if inside(value) or any(n in names for n in donor_names.get(value, [])):
            continue
        found.setdefault(value, []).append(slot)
    return found


def slot_segments(kernel, bundle: str) -> dict[str, list[str]]:
    return {s['name']: [f"{s['addr']:#x}", f"{s['addr'] + s['size']:#x}"] for s in kernel.ksegments(bundle)
            if s['name'] in SEGMENTS}


def apply_stages(kernel: bytes, donor: Path, profile: dict, work: Path, *, enabled_only: bool = True) -> tuple[bytes, dict]:
    """Run the enabled stages in order on `kernel` (thin or fat Mach-O bytes); returns (bytes, receipt)."""
    from .kc import KC
    from .kernel_transplant import apply
    stages = validate_profile(profile)
    require(digest_file(donor, ('sha256',))['sha256'] == DONOR_SHA256, f'{donor} is not the pinned re-host donor.')
    d = KC(donor)
    placed, receipt = {}, {'donor_raw_sha256': DONOR_SHA256, 'input_raw_sha256': hashlib.sha256(kernel).hexdigest(),
                           'stages': []}
    current = kernel
    for stage in stages:
        sid = stage['id']
        if enabled_only and not stage['enabled']:
            receipt['stages'].append({'id': sid, 'enabled': False})
            continue
        source = work / f'{sid}.in.raw'
        source.write_bytes(current)
        k = KC(source)
        name, old = stage['donor'], stage['slot']
        require(name in d.kexts, f'{sid}: {name} is not in the donor kernel.')
        require(name not in k.kexts, f'{sid}: {name} is already in the kernel.')
        require(old in k.kexts, f'{sid}: slot {old} is not in the kernel.')
        require(slot_segments(k, old) == stage['slot_segments'], f'{sid}: the slot {old} is not where {PROFILE} says.')
        missing = sorted(lib for lib in d.kexts[name].get('OSBundleLibraries', {}) if lib not in k.kexts)
        require(not missing, f'{sid}: {name} needs {", ".join(missing)}, which the kernel does not have (yet).')
        bindings = {}
        for key, row in stage['bindings'].items():
            va = int(key, 16)
            if 'target' in row:
                bindings[va] = int(row['target'], 16)
            else:
                require(row['stage'] in placed, f"{sid}: binding {key} needs stage {row['stage']}, which did not run.")
                owner, ds, dst = placed[row['stage']]
                hits = [n for n, s in ds.items() if s['addr'] <= va < s['addr'] + s['size']]
                require(len(hits) == 1, f"{sid}: {key} is not inside {owner}.")
                bindings[va] = dst[hits[0]] + va - ds[hits[0]]['addr']
        needed = private_targets(d, k, name)
        unresolved = sorted(set(needed) - set(bindings))
        require(not unresolved, f"{sid}: {len(unresolved)} private target(s) of {name} have no binding: "
                                f"{', '.join(f'{v:#x}' for v in unresolved[:8])}. The build stops instead of skipping them.")
        unused = sorted(set(bindings) - set(needed))
        require(not unused, f"{sid}: binding(s) {', '.join(f'{v:#x}' for v in unused[:8])} are not used by {name}; "
                            f'{PROFILE} is stale.')
        out = work / sid
        out.mkdir()
        keep = stage.get('keep_personalities', True)
        current, edits = apply(source, donor, out, old, name, None, version_marker=False,
                               private_bindings=bindings, registration_only=not keep)
        source.unlink()
        after = KC(out / 'kernelcache.raw')
        require(name in after.kexts and old not in after.kexts, f'{sid}: the transplant did not replace {old}.')
        placed[sid] = (name, {s['name']: s for s in d.ksegments(name) if s['name'] in SEGMENTS},
                       {n: int(v['addr'], 16) for n, v in edits['destination'].items()})
        receipt['stages'].append({'id': sid, 'enabled': True, 'donor': name, 'slot': old, 'keep_personalities': keep,
                                  'private_bindings': len(bindings), 'rebound_pointers': edits['rebound_pointer_count'],
                                  'destination': edits['destination'], 'veneer_end': edits['veneer_end'],
                                  'output_raw_sha256': hashlib.sha256(current).hexdigest()})
        (out / 'kernelcache.raw').unlink()
        say(f"Re-host {sid}: {name} now lives in {old}'s allocation ({len(bindings)} private bindings, "
            f"{'personalities kept' if keep else 'registration only, no personalities'}).", 'info')
    receipt['output_raw_sha256'] = hashlib.sha256(current).hexdigest()
    return current, receipt


def patched_spans(cpu: dict, ctrr: dict, errata_profile: dict, errata: dict) -> list[tuple[int, int]]:
    """(va, bytes) of everything build_ios17_kernel patched before the re-host: A10-CPU and CTRR sites, the A9 errata
    NOP/patch sites (incl. AppleImage4's), the removed A10 block, the hook and the errata cave."""
    spans = [(int(site['va'], 16), 4) for site in cpu['sites'] + ctrr['sites']]
    spans += [(int(site['va'], 16), 4) for site in errata_profile.get('nop', []) + errata_profile.get('patch', [])]
    spans.append((int(errata_profile['remove']['va'], 16), 4 * len(errata_profile['remove']['words'])))
    spans.append((int(errata['hook_va'], 16), 4))
    spans.append((int(errata['cave_va'], 16), 4 * (len(errata_profile['block']['words']) + 2)))
    return spans


def require_unchanged(before: bytes, after: bytes, kc, spans: list[tuple[int, int]]) -> int:
    """Every span reads the same in both images; returns how many were checked."""
    require(len(before) == len(after), 'The re-host changed the kernel size.')
    for va, size in spans:
        off = kc.offset(va)
        require(before[off:off + size] == after[off:off + size], f'The re-host changed a patched word at {va:#x}.')
    return len(spans)


def apply_rehost(project: Project, kernel: bytes, *, donor: Path | None = None) -> tuple[bytes, dict | None]:
    """build_ios17_kernel's hook: the target's rehost.json stages on `kernel`, or (kernel, None) without a profile."""
    from .core import load_json
    if not (project.target_dir / PROFILE).is_file():
        return kernel, None
    profile = load_json(project.profile_path(PROFILE))
    validate_profile(profile)
    if not any(stage['enabled'] for stage in profile['stages']):
        return kernel, {'stages': [{'id': s['id'], 'enabled': False} for s in profile['stages']]}
    if (project.target_dir / 'devicetree-patches.json').is_file():
        check_devicetree(load_json(project.profile_path('devicetree-patches.json')))
    path = donor_path(project, donor)
    parent = project.work / 'build'
    parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='rehost-', dir=parent))
    try:
        result = apply_stages(kernel, path, profile, work)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return result
