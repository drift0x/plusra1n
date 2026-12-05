"""Re-host the A9 SoC drivers in the iOS 17 kernel test (stages R1, R2, ...; docs/research/ios17/REHOST.md).

Each stage transplants one driver from the iPad6,11 iPadOS 16.7.16 kernel (the A9 donor, pinned by its raw sha256)
into the allocation of an A10-only kext of the stock iOS 17 kernel that nothing depends on, with the existing slot
engine (`kernel_transplant.apply`, version_marker=False: the stock kernel carries no chain marker). The donor's
pointers into other kexts are rebound through the stage's reviewed private bindings (rehost.json, seeded from
docs/research/ios17/rehost/core-private-17.json by tools/derive_rehost_bindings.py, each with a short "why"):
- {"target": "0x..."}: an address in the iOS 17 kernel;
- {"stage": "R1"}: an address inside the driver an earlier stage transplanted (resolved from that stage's placement).
Every private target of the donor must have a binding and every binding must be used, or the build stops.

A stage may also replace a kext that others depend on by the donor's copy of the same bundle (R3a: the iOS 16
ApplePMGR into the iOS 17 ApplePMGR's allocation): "same_bundle": true, "rebind" (the dependents' pointer words into
the slot, each pinned to its old target and moved to a reviewed donor address) and "evict" (kexts that still point into
the slot and are made unable to load). After every such stage no pointer outside the slot, the evicted kexts and the
re-hosted donors may point into the slot except the rebind words (check_slot_pointers).

The engine changes only the slot's four segments and the prelink XML, so the A10-CPU/CTRR/A9-errata words, their code
caves (in XNU's own __TEXT_EXEC) and the AppleImage4 errata site (another kext) are untouched; build_ios17_kernel
runs the re-host after the A9 errata and before the framebuffer markers, and checks those words again afterwards.
RESEARCH, unverified on hardware.
"""
import hashlib
import re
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
# A stage may pin another donor than the iPad one (per-stage donor_raw_sha256), only when the caller passes it in
# `donors` (kernel_display_17: the iPhone 8 16.7.x kernel, decoded, for AppleChestnutDisplayPMU and ApplePinotLCD; its
# AppleARMPlatform UUID b66083b8 equals the iPad donor's). rehost.json and the PCIe/GPU profiles stay iPad-only.
IPHONE8_DONOR_SHA256 = 'd41bdecb25fe2cf95fd59df26dfcff7987504ec51fc0624946bebb4354512659'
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
# With R3 the phone's pmgr node (pmgr1,s8000) is driven by the transplanted iOS 16 ApplePMGR + AppleS8000PMGR; an
# alias to the generic bring-up PMGR (DT17-2) would start a second PMGR driver on the same registers.
FORBIDDEN_ALIASES = TWIN_COMPATIBLES + ('bring-up',)
# The phone's pmgr node: exactly one driver may match it once R3b runs, and nothing may match the A10's.
PHONE_PMGR, A10_PMGR = 'pmgr1,s8000', 'pmgr1,t8010'
SEGMENTS = ('__TEXT', '__TEXT_EXEC', '__DATA', '__DATA_CONST')
HEX = re.compile(r'0xfffffff0[0-9a-f]{8}')


def segment_ranges(segs, what: str) -> dict[str, tuple[int, int]]:
    require(isinstance(segs, dict) and set(segs) == set(SEGMENTS), f'{what} must list {", ".join(SEGMENTS)}.')
    ranges = {n: (int(a, 16), int(b, 16)) for n, (a, b) in segs.items()}
    require(all(a < b for a, b in ranges.values()), f'{what}: empty segment.')
    return ranges


def _check_dependents(stage: dict, ranges: dict, evicted: list) -> None:
    """rebind/evict/defines_once of one stage (see the module docstring)."""
    sid, same = stage['id'], stage.get('same_bundle', False)
    require(isinstance(same, bool) and same == (stage['donor'] == stage['slot']),
            f'{sid}: same_bundle must be true exactly when the donor replaces its own bundle id.')
    for va, row in (stage.get('rebind') or {}).items():
        require(same, f'{sid}: rebind is only for a same_bundle stage.')
        require(bool(HEX.fullmatch(va)) and isinstance(row.get('kext'), str) and row['kext'].startswith('com.apple.'),
                f'{sid} rebind {va}: needs the owning kext.')
        require(isinstance(row.get('why'), str) and len(row['why']) > 10, f'{sid} rebind {va}: no "why".')
        require(all(HEX.fullmatch(str(row.get(key, ''))) for key in ('old', 'donor')), f'{sid} rebind {va}: bad old/donor.')
        require(any(a <= int(row['old'], 16) < b for a, b in ranges.values()),
                f'{sid} rebind {va}: its old target is not in the slot.')
        require(not any(a <= int(va, 16) < b for a, b in ranges.values()), f'{sid} rebind {va}: the word is in the slot.')
    for name, row in (stage.get('evict') or {}).items():
        require(same, f'{sid}: evict is only for a same_bundle stage.')
        require(name.startswith('com.apple.') and name != stage['slot'], f'{sid}: bad eviction {name}.')
        require(isinstance(row.get('why'), str) and len(row['why']) > 10, f'{sid} evict {name}: no "why".')
        require(isinstance(row.get('stale_pointers'), int), f'{sid} evict {name}: stale_pointers must be counted.')
        evicted.append((sid, name, segment_ranges(row.get('segments'), f'{sid} evict {name}: segments')))
    for va, row in (stage.get('non_instruction_words') or {}).items():
        # Words of other kexts' code that decode as B/BL into the slot but are data (FairPlayIOKit), each pinned by its
        # bytes; any stage (G3: the AGXFirmwareKextG9PRTBuddy allocation is mostly a firmware blob in __TEXT).
        require(bool(HEX.fullmatch(va)) and bool(re.fullmatch(r'[0-9a-f]{16}', str(row.get('bytes')))),
                f'{sid} non-instruction word {va}: bad address or bytes.')
        require(isinstance(row.get('why'), str) and len(row['why']) > 10, f'{sid} non-instruction word {va}: no "why".')
    require(isinstance(stage.get('fold_adrp_add', False), bool), f'{sid}: fold_adrp_add must be a boolean.')
    require(isinstance(stage.get('fold_adrp_ldst', False), bool), f'{sid}: fold_adrp_ldst must be a boolean.')
    for va, row in (stage.get('slot_overrides') or {}).items():
        require(bool(HEX.fullmatch(va)) and bool(HEX.fullmatch(str(row.get('target', '')))),
                f'{sid} slot override {va}: bad donor slot or target.')
        require(isinstance(row.get('why'), str) and len(row['why']) > 10, f'{sid} slot override {va}: no "why".')
    defines = stage.get('defines_once', [])
    require(isinstance(defines, list) and all(isinstance(c, str) and c for c in defines),
            f'{sid}: defines_once must list class names.')
    for name, row in (stage.get('idle') or {}).items():
        names = row.get('name_match') if isinstance(row, dict) else None
        require(name.startswith('com.apple.') and name not in (stage['slot'], stage['donor']), f'{sid}: bad idle kext {name}.')
        require(isinstance(row.get('why'), str) and len(row['why']) > 10, f'{sid} idle {name}: no "why".')
        require(isinstance(names, list) and names and all(isinstance(n, str) and n for n in names),
                f'{sid} idle {name}: name_match must list the IONameMatch words it may carry.')


def validate_profile(profile: dict, donors: tuple[str, ...] = (DONOR_SHA256,)) -> list[dict]:
    """Static checks of rehost.json; returns its stages. `donors`: the donor kernels (raw sha256) the profile and each
    stage may pin; by default only the iPad6,11 16.7.16 kernel."""
    require(profile.get('schema') == 1, f'Unexpected {PROFILE} schema.')
    require(profile.get('donor', {}).get('raw_sha256') in donors,
            f'{PROFILE} must pin the iPad6,11 16.7.16 donor kernel ({DONOR_SHA256[:16]}...).' if donors == (DONOR_SHA256,)
            else 'The profile donor is not one of the allowed donor kernels.')
    stages, seen, slots, evicted = profile.get('stages') or [], [], [], []
    require(stages, f'{PROFILE} has no stages.')
    by_donor_va, pins = {}, {}
    for stage in stages:
        sid = stage.get('id')
        require(isinstance(sid, str) and sid not in seen, f'Bad or duplicate re-host stage id {sid!r}.')
        require(isinstance(stage.get('enabled'), bool), f'{sid}: "enabled" must be true or false.')
        pin = stage.get('donor_raw_sha256')
        require(pin in donors, f'{sid}: the donor pin is not the 16.7.16 iPad kernel.' if donors == (DONOR_SHA256,)
                else f'{sid}: the donor pin is not one of the allowed donor kernels.')
        require(isinstance(stage.get('keep_personalities', True), bool), f'{sid}: keep_personalities must be a boolean.')
        for key in ('donor', 'slot'):
            require(isinstance(stage.get(key), str) and stage[key].startswith('com.apple.'), f'{sid}: bad {key}.')
        ranges = segment_ranges(stage.get('slot_segments'), f'{sid}: slot_segments')
        slots.append((sid, ranges))
        _check_dependents(stage, ranges, evicted)
        targets = {}
        for donor_va, row in (stage.get('bindings') or {}).items():
            va = int(donor_va, 16)
            require(isinstance(row.get('why'), str) and len(row['why']) > 10, f'{sid} {donor_va}: binding has no "why".')
            require(('target' in row) != ('stage' in row), f'{sid} {donor_va}: give exactly one of target/stage.')
            if 'stage' in row:
                require(row['stage'] in seen, f'{sid} {donor_va}: stage {row["stage"]!r} is not an earlier stage.')
                # a donor VA means nothing in another donor's segments
                require(pins[row['stage']] == pin, f'{sid} {donor_va}: stage {row["stage"]!r} used another donor kernel.')
                continue
            target = int(row['target'], 16)
            # the corrections are iPad donor addresses: they say nothing about another donor's
            require(pin != DONOR_SHA256 or va not in KNOWN_CORRECTIONS or KNOWN_CORRECTIONS[va] == target,
                    f'{sid} {donor_va}: known-wrong ApplePMGR binding; use the audited correction (REHOST.md).')
            require(target not in targets, f'{sid}: {donor_va} and {targets.get(target)} bind to the same target {target:#x}.')
            targets[target] = donor_va
            require(by_donor_va.setdefault((pin, va), target) == target, f'{donor_va}: stages disagree on its target.')
        seen.append(sid)
        pins[sid] = pin
    regions = [(sid, 'slot', ranges) for sid, ranges in slots]
    regions += [(sid, f'kext {name}', ranges) for sid, name, ranges in evicted]
    for sid, what, ranges in regions:
        for other in stages:
            for donor_va, row in (other.get('bindings') or {}).items():
                if 'target' in row:
                    t = int(row['target'], 16)
                    require(not any(a <= t < b for a, b in ranges.values()),
                            f'{other["id"]} {donor_va}: binds into {sid}\'s evicted {what}.')
    require(not {s['donor'] for s in stages} & {name for _, name, _ in evicted}, 'A re-host donor is also evicted.')
    idle = {name for s in stages for name in s.get('idle') or {}}
    require(not idle & ({s['slot'] for s in stages} | {s['donor'] for s in stages} | {n for _, n, _ in evicted}),
            'An idle kext is also a re-host slot, donor or evicted kext.')
    return stages


def evicted_ranges(stages: list[dict]) -> dict[str, dict[str, tuple[int, int]]]:
    """{bundle: segment ranges} of every kext an enabled stage evicts."""
    return {name: segment_ranges(row['segments'], name) for stage in stages if stage['enabled']
            for name, row in (stage.get('evict') or {}).items()}


def check_devicetree(patches: dict) -> None:
    """No enabled devicetree patch may start R1/R2's iOS 17 twins (AppleT8010, AppleHurricaneErrorHandler) or a
    second PMGR driver next to R3's (the generic bring-up PMGR).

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
            require(not any(word in text for word in FORBIDDEN_ALIASES),
                    f"Devicetree patch {patch['id']} is enabled: with the re-host it would start a second "
                    'AppleARM64ErrorHandler/arm-io/PMGR driver. Disable it (enabled=false) or build with --no-rehost.')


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


def _adrp_add_loads(words: tuple, start: int):
    """(index, destination register, address) for each ADRP + ADD (immediate) pair, the ADD within 4 instructions.
    A transplant's page-value veneer (the ADRP replaced by B to ADRP; ADD; B back) counts as an ADRP at the B, with
    the veneer's value as its page."""
    def page_of(w, pc):
        imm = ((w >> 29) & 3) | (((w >> 5) & 0x7ffff) << 2)
        return (pc & ~0xfff) + ((imm - (1 << 21) if imm >> 20 else imm) << 12)

    def adrp(i):
        w = words[i]
        if w & 0x9f000000 == 0x90000000:
            return w & 31, page_of(w, start + 4 * i)
        if w & 0xfc000000 == 0x14000000:                   # B: a veneer?
            j = i + ((w & 0x3ffffff) - (1 << 26) if w & (1 << 25) else w & 0x3ffffff)
            if 0 <= j and j + 2 < len(words) and words[j] & 0x9f000000 == 0x90000000:
                reg, add, back = words[j] & 31, words[j + 1], words[j + 2]
                k = j + 2 + ((back & 0x3ffffff) - (1 << 26) if back & (1 << 25) else back & 0x3ffffff)
                if (add & 0xffc00000 == 0x91000000 and (add >> 5) & 31 == reg == add & 31
                        and back & 0xfc000000 == 0x14000000 and k == i + 1):
                    return reg, page_of(words[j], start + 4 * j) + ((add >> 10) & 0xfff)
        return None

    for i in range(len(words)):
        hit = adrp(i)
        if hit is None:
            continue
        reg, page = hit
        for a in words[i + 1:i + 5]:
            if a & 0xffc00000 == 0x91000000 and (a >> 5) & 31 == reg:
                yield i, a & 31, page + ((a >> 10) & 0xfff)
                break


def class_definers(kc, cls: str, only=None) -> list[str]:
    """Kexts whose code constructs an OSMetaClass named `cls`: an ADRP+ADD of the class-name string into x1 next to
    (within 8 instructions of) an ADRP+ADD of an address in the same kext's __DATA/__DATA_CONST into x0, as every
    OSMetaClass constructor call does. A kext that only looks the class up by name (x0 = the string) does not count.
    `only` limits the search to those kexts."""
    needle, found = cls.encode() + b'\0', []
    for name, entry in kc.kexts.items():
        if not entry.get('_PrelinkExecutableLoadAddr') or (only is not None and name not in only):
            continue
        segs = {s['name']: s for s in kc.ksegments(name) if s['size'] and s['addr']}
        if '__TEXT' not in segs or '__TEXT_EXEC' not in segs:
            continue
        text = kc.read(segs['__TEXT']['addr'], segs['__TEXT']['size'])
        strings, at = set(), text.find(needle)
        while at >= 0:                  # the linker may merge a name into the tail of a longer string: any start counts
            strings.add(segs['__TEXT']['addr'] + at)
            at = text.find(needle, at + 1)
        if not strings:
            continue
        data = [(s['addr'], s['addr'] + s['size']) for n, s in segs.items() if n in ('__DATA', '__DATA_CONST')]
        code = segs['__TEXT_EXEC']
        blob = kc.read(code['addr'], code['size'])
        loads = list(_adrp_add_loads(struct.unpack(f'<{len(blob) // 4}I', blob[:len(blob) // 4 * 4]), code['addr']))
        names = [i for i, reg, addr in loads if reg == 1 and addr in strings]
        objects = [i for i, reg, addr in loads if reg == 0 and any(a <= addr < b for a, b in data)]
        if any(abs(i - j) <= 8 for i in names for j in objects):
            found.append(name)
    return sorted(found)


def name_matchers(kc, name: str) -> list[tuple[str, str]]:
    """(bundle, personality) of every IOKit personality whose IONameMatch (a string or a list) contains `name`."""
    out = []
    for bundle, entry in kc.kexts.items():
        for key, personality in (entry.get('IOKitPersonalities') or {}).items():
            match = personality.get('IONameMatch', [])
            if name in ([match] if isinstance(match, str) else match):
                out.append((bundle, key))
    return sorted(out)


def check_slot_pointers(kc, stage: dict, exempt: set[str]) -> int:
    """After a same_bundle stage: every pointer into the slot from outside it comes from the slot itself, an `exempt`
    kext (evicted, or a later re-hosted donor that binds into it) or is one of the stage's rebind words, and every
    rebind word points into the slot. Returns how many pointers into the slot were checked."""
    from .kernel_chestnut import relocations
    from .kernel_transplant import owner, owner_ranges
    ranges = segment_ranges(stage['slot_segments'], stage['id']).values()
    inside = lambda a: any(lo <= a < hi for lo, hi in ranges)
    rebind = {int(va, 16) for va in stage.get('rebind') or {}}
    owners, (base, offsets) = owner_ranges(kc), relocations(kc)
    seen, count = set(), 0
    for off in offsets:
        a = base + off
        if inside(a) or not inside(struct.unpack('<Q', kc.read(a, 8))[0]):
            continue
        count += 1
        if a in rebind:
            seen.add(a)
            continue
        who = owner(owners, a)[0]
        require(who in exempt, f"{stage['id']}: {who} still points into the replaced {stage['slot']} at {a:#x}; "
                               'rebind or evict it.')
    require(seen == rebind, f"{stage['id']}: rebind word(s) {', '.join(f'{a:#x}' for a in sorted(rebind - seen))} "
                            'do not point into the transplanted driver.')
    return count


def check_result(kc, stages: list[dict], ran: list[str], evicted: set[str]) -> dict:
    """Whole-kernel checks after the stages: the evicted kexts cannot load, nothing matches the A10 PMGR, exactly one
    driver matches the phone's pmgr node once a stage brought its driver, every name the re-hosted donors match is
    matched by them alone, each defines_once class is defined by exactly one kext, and each idle kext can only match its
    pinned names."""
    done = [s for s in stages if s['id'] in ran]
    for name in evicted:
        entry = kc.kexts.get(name)
        require(entry is None or not entry.get('IOKitPersonalities') and 'OSBundleRequired' not in entry,
                f'{name} is evicted but can still load.')
        require(not [n for n, e in kc.kexts.items() if name in e.get('OSBundleLibraries', {}) and n not in evicted],
                f'{name} is evicted but a loadable kext links against it.')
    if evicted:                     # nor may any other kext's personality start an evicted bundle or one of its classes
        wanted = {}
        for name, entry in kc.kexts.items():
            for key, personality in (entry.get('IOKitPersonalities') or {}).items():
                wanted.setdefault(str(personality.get('IOClass', '')), []).append((name, key))
                require(personality.get('CFBundleIdentifier') not in evicted,
                        f'{name} personality {key} names the evicted {personality.get("CFBundleIdentifier")}.')
        for cls, users in wanted.items():
            if cls and any(definer in evicted for definer in class_definers(kc, cls, only=evicted)):
                require(False, f'{users[0][0]} personality {users[0][1]} starts {cls}, a class an evicted kext defines.')
    report = {}
    if evicted:
        require(not name_matchers(kc, A10_PMGR), f'A driver still matches {A10_PMGR}.')
    for stage in done:
        for key, personality in (kc.kexts[stage['donor']].get('IOKitPersonalities') or {}).items():
            match = personality.get('IONameMatch', [])
            for word in [match] if isinstance(match, str) else match:
                hits = name_matchers(kc, word)
                require(len(hits) == 1, f"{stage['id']}: {len(hits)} drivers match {word!r}: {hits}.")
                report[word] = hits[0][1]
        for name, row in (stage.get('idle') or {}).items():
            # A kext left in place, loadable but idle (R2: AGXG9P after AppleS8000 moved out of its allocation): every
            # personality may match by name only, only the pinned names (none of which the phone's devicetree has).
            entry = kc.kexts.get(name)
            require(entry is not None, f"{stage['id']}: idle kext {name} is not in the kernel.")
            for key, personality in (entry.get('IOKitPersonalities') or {}).items():
                match = personality.get('IONameMatch')
                words = [match] if isinstance(match, str) else list(match or [])
                require(words and set(words) <= set(row['name_match']),
                        f"{stage['id']}: idle {name} personality {key} matches {words or 'without IONameMatch'}, "
                        f"not only {row['name_match']}.")
            report[f'idle {name}'] = sorted(row['name_match'])
        for cls in stage.get('defines_once', []):
            definers = class_definers(kc, cls)
            require(definers == [stage['donor']], f"{stage['id']}: class {cls} is defined by {definers or 'no kext'}, "
                                                  f"not only by {stage['donor']}.")
            report[f'class {cls}'] = definers[0]
    return report


def apply_stages(kernel: bytes, donor: Path | dict[str, Path], profile: dict, work: Path, *,
                 enabled_only: bool = True) -> tuple[bytes, dict]:
    """Run the enabled stages in order on `kernel` (thin or fat Mach-O bytes); returns (bytes, receipt).

    `donor`: the iPad 16.7.16 donor file, or {raw sha256: file} of every donor the stages may pin (each stage then takes
    the donor its donor_raw_sha256 names; every file is checked against its sha256)."""
    from .kc import KC
    from .kernel_transplant import apply
    files = dict(donor) if isinstance(donor, dict) else {DONOR_SHA256: donor}
    stages = validate_profile(profile, tuple(files))
    for pin, path in files.items():
        require(digest_file(path, ('sha256',))['sha256'] == pin, f'{path} is not the pinned re-host donor.')
    kcs = {}
    placed, receipt = {}, {'donor_raw_sha256': DONOR_SHA256 if not isinstance(donor, dict)
                           else profile['donor']['raw_sha256'],
                           'input_raw_sha256': hashlib.sha256(kernel).hexdigest(), 'stages': []}
    current, ran, final = kernel, [], None
    evicted = evicted_ranges(stages) if enabled_only else {
        name: segment_ranges(row['segments'], name) for s in stages for name, row in (s.get('evict') or {}).items()}
    for stage in stages:
        sid = stage['id']
        if enabled_only and not stage['enabled']:
            receipt['stages'].append({'id': sid, 'enabled': False})
            continue
        source = work / f'{sid}.in.raw'
        source.write_bytes(current)
        k = KC(source)
        pin = stage['donor_raw_sha256']
        donor_file = files[pin]
        d = kcs[pin] = kcs.get(pin) or KC(donor_file)
        name, old = stage['donor'], stage['slot']
        same = stage.get('same_bundle', False)
        require(name in d.kexts, f'{sid}: {name} is not in the donor kernel.')
        require(same or name not in k.kexts, f'{sid}: {name} is already in the kernel.')
        require(old in k.kexts, f'{sid}: slot {old} is not in the kernel.')
        require(slot_segments(k, old) == stage['slot_segments'], f'{sid}: the slot {old} is not where {PROFILE} says.')
        evict = sorted(stage.get('evict') or {})
        for victim in evict:
            require(victim in k.kexts and slot_segments(k, victim) == stage['evict'][victim]['segments'],
                    f'{sid}: the evicted {victim} is not where {PROFILE} says.')
        rebind = {int(va, 16): (int(row['old'], 16), int(row['donor'], 16)) for va, row in (stage.get('rebind') or {}).items()}
        missing = sorted(lib for lib in d.kexts[name].get('OSBundleLibraries', {}) if lib not in k.kexts)
        require(not missing, f'{sid}: {name} needs {", ".join(missing)}, which the kernel does not have (yet).')
        bindings, from_stage = {}, set()
        for key, row in stage['bindings'].items():
            va = int(key, 16)
            if 'target' in row:
                bindings[va] = int(row['target'], 16)
            else:
                require(row['stage'] in placed, f"{sid}: binding {key} needs stage {row['stage']}, which did not run.")
                owner, ds, dst, used = placed[row['stage']]
                require(used == pin, f"{sid}: binding {key} names stage {row['stage']}, which used another donor.")
                hits = [n for n, s in ds.items() if s['addr'] <= va < s['addr'] + s['size']]
                require(len(hits) == 1, f"{sid}: {key} is not inside {owner}.")
                bindings[va] = dst[hits[0]] + va - ds[hits[0]]['addr']
                from_stage.add(va)
        needed = private_targets(d, k, name)
        unresolved = sorted(set(needed) - set(bindings))
        require(not unresolved, f"{sid}: {len(unresolved)} private target(s) of {name} have no binding: "
                                f"{', '.join(f'{v:#x}' for v in unresolved[:8])}. The build stops instead of skipping them.")
        unused = sorted(set(bindings) - set(needed))
        require(not unused, f"{sid}: binding(s) {', '.join(f'{v:#x}' for v in unused[:8])} are not used by {name}; "
                            f'{PROFILE} is stale.')
        for va, target in bindings.items():
            if va in from_stage:      # into an earlier stage's donor, which may live in an evicted kext's allocation (PC2)
                continue
            hit = [n for n, ranges in evicted.items() if any(a <= target < b for a, b in ranges.values())]
            require(not hit, f'{sid}: binding {va:#x} -> {target:#x} lands in the evicted {hit and hit[0]}.')
        out = work / sid
        out.mkdir()
        keep = stage.get('keep_personalities', True)
        extra = dict(same_bundle=True, rebind_words=rebind, evict=evict) if same else {}
        if stage.get('non_instruction_words'):
            extra['non_instruction_words'] = {int(va, 16): {'bytes': row['bytes']}
                                              for va, row in stage['non_instruction_words'].items()}
        if stage.get('fold_adrp_add'):
            extra['fold_adrp_add'] = True
        if stage.get('fold_adrp_ldst'):
            # opt-in ADRP + unsigned-offset LDR/STR folding (kernel_transplant.adrp_ldst_fold) for a donor whose
            # page-value veneers would not fit the slot's spare __TEXT_EXEC.
            extra['fold_adrp_ldst'] = True
        if stage.get('slot_overrides'):
            # An inherited vtable slot whose parent method moved in iOS 17 (the donor's word points at the iOS 16
            # parent's method, a target the bindings cannot name because it is an export of another build).
            extra['slot_overrides'] = {int(va, 16): {'kind': 'target', 'target': int(row['target'], 16)}
                                       for va, row in stage['slot_overrides'].items()}
        current, edits = apply(source, donor_file, out, old, name, None, version_marker=False,
                               private_bindings=bindings, registration_only=not keep, **extra)
        source.unlink()
        after = KC(out / 'kernelcache.raw')
        if same:
            sizes = {s['name']: s['size'] for s in after.ksegments(name)}
            require(all(sizes[n] == s['size'] for n, s in edits['destination'].items() if n in ('__DATA', '__DATA_CONST')),
                    f'{sid}: {old} still has its own segments.')
        else:
            require(name in after.kexts and old not in after.kexts, f'{sid}: the transplant did not replace {old}.')
        placed[sid] = (name, {s['name']: s for s in d.ksegments(name) if s['name'] in SEGMENTS},
                       {n: int(v['addr'], 16) for n, v in edits['destination'].items()}, pin)
        row = {'id': sid, 'enabled': True, 'donor': name, 'slot': old, 'keep_personalities': keep,
               'private_bindings': len(bindings), 'rebound_pointers': edits['rebound_pointer_count'],
               'destination': edits['destination'], 'veneer_end': edits['veneer_end']}
        if isinstance(donor, dict):
            row['donor_raw_sha256'] = pin
        if same:
            stale = edits['stale_evicted_pointers']
            for victim in evict:
                require(stale.get(victim, 0) == stage['evict'][victim]['stale_pointers'],
                        f"{sid}: {victim} has {stale.get(victim, 0)} pointers into {old}, {PROFILE} counted "
                        f"{stage['evict'][victim]['stale_pointers']}.")
            row.update(rebound_dependent_words=edits['rebound_dependent_words'], evicted=evict, stale_evicted_pointers=stale)
            later = {s['donor'] for s in stages[stages.index(stage) + 1:]}
            row['pointers_into_slot_checked'] = check_slot_pointers(after, stage, set(evict) | later)
        receipt['stages'].append({**row, 'output_raw_sha256': hashlib.sha256(current).hexdigest()})
        ran.append(sid)
        final = after
        (out / 'kernelcache.raw').unlink()
        say(f"Re-host {sid}: {name} now lives in {old}'s allocation ({len(bindings)} private bindings, "
            f"{'personalities kept' if keep else 'registration only, no personalities'}"
            f"{f', {len(rebind)} dependent words rebound, {len(evict)} kexts evicted' if same else ''}).", 'info')
    if final is not None:
        for stage in stages:
            if stage['id'] in ran and stage.get('same_bundle'):
                exempt = set(evicted) | {s['donor'] for s in stages if s['id'] in ran and s is not stage}
                check_slot_pointers(final, stage, exempt)
        receipt['checks'] = check_result(final, stages, ran, set(evicted))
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
