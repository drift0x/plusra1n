"""iOS 17 research: the phone's GPU kernel stack in the re-hosted 21H461 kernel (REHOST.md "GPU under iOS 17", option b).

iOS 17 ships only the A10's AGXG9P on IOGPUFamily 93.40.4; the A9's AGXG5P cannot sit on 93 (3 parent layouts changed,
a mid-vtable slot added). Three re-host stages (gpu-rehost.json, same engine and schema as rehost.json, derived by
tools/derive_rehost_bindings.py from the 16.7.16 iPad donor against the PCIe output of the current chain):
- G1: 16.7.16 IOGPUFamily 65.60.1 replaces 93.40.4 in its own allocation (same-bundle replace, both ADRP folds:
  ADD and LDR/STR); AGXG9P, the only kext that points into it, is evicted;
- G2: AGXG5P 227.6.5 into AGXG9P's allocation (free since R2 moved to AppleAOPAudio); its 309 IOGPUFamily targets are
  {"stage": "G1"}, the other 16 are reviewed bindings;
- G3: AGXFirmwareKextG5P (non-RTKit firmware, matches IOResources) into AGXFirmwareKextG9PRTBuddy's allocation.
Runs after the PCIe stage. Before it, gates refuse the build unless every kext the bindings point into, and the three
kexts the stages replace or evict, are byte-for-byte the code the profile was derived against (so R2 still sitting in
the AGXG9P allocation refuses it); after it, the kalloc walk must reach the same kexts (two renamed), the GPU class
names exist only in their new kexts, the A10 GPU classes are gone, and gpu,s8000 is matched by AGXG5P_C0 alone.

By default kernel only (the stack that passed on hardware: AGXAcceleratorG5P_C0 matched, firmware loaded, GPU powered).
With shims=True (ios17-kernel ... --gpu --gpu-shims) kernel_gpu_shims_17 then adds the user-client and kernel-command
shims IOGPU.framework 93 needs (4 external traps on vtable slot 185, the selector-20 thunk, kernel commands 11-14
skipped instead of faulting the queue). A built kernel is not a tested one. RESEARCH; the shims are unverified on hardware.
"""
import shutil
import tempfile
from pathlib import Path

from .core import Project, load_json, require
from .kernel_pcie_17 import class_name_owners, check_unique_classes, kext_digest

PROFILE = 'gpu-rehost.json'
RENAMED = {'com.apple.AGXG9P': 'com.apple.AGXG5P',
           'com.apple.AGXFirmwareKextG9PRTBuddy': 'com.apple.AGXFirmwareKextG5P'}
G2_SLOT = 'com.apple.AGXG9P'


def gates(kc, spec: dict) -> dict:
    """Refuse unless the GPU slots are still the stock iOS 17 GPU kexts (R2 moved out of AGXG9P) and every kext the
    bindings reach is the code they were derived against."""
    if G2_SLOT not in kc.kexts and 'com.apple.driver.AppleS8000' in kc.kexts:
        require(False, 'GPU gate: AGXG9P is not in the kernel (R2 AppleS8000 still lives in its allocation?); the GPU '
                       'stage needs rehost.json with R2 in AppleAOPAudio.')
    for bundle, digest in spec['checks']['kext_sha256'].items():
        require(bundle in kc.kexts, f'GPU gate: {bundle} is not in the kernel.')
        require(kext_digest(kc, bundle) == digest,
                f'GPU gate: {bundle} is not the code {PROFILE} was derived against; re-derive the bindings.')
    return {'kexts': len(spec['checks']['kext_sha256'])}


def check_result(kc, spec: dict) -> dict:
    """After the stages: the A10 GPU classes are gone, the GPU class names exist only in their new kexts, and each
    pinned devicetree name is matched by exactly the pinned personalities."""
    from .kernel_rehost import name_matchers
    for name in spec['checks']['absent_class_names']:
        owners = class_name_owners(kc, name)
        require(not owners, f'GPU check: {name} is still named by {owners}.')
    matches = {}
    for word, want in spec['checks']['name_match'].items():
        have = [list(hit) for hit in name_matchers(kc, word)]
        require(have == want, f'GPU check: {word!r} is matched by {have}, expected {want}.')
        matches[word] = have
    return {'unique_classes': check_unique_classes(kc, spec),
            'absent_classes': len(spec['checks']['absent_class_names']), 'name_match': matches}


def apply_gpu_17(project: Project, kernel: bytes, work: Path, shims: bool = False) -> tuple[bytes, dict]:
    from .kc import KC
    from .kernel_d2255_17 import prelink_walk
    from .kernel_rehost import apply_stages, donor_path
    spec = load_json(project.profile_path(PROFILE))
    source, staged = work / 'gpu-source.raw', work / 'gpu-out.raw'
    try:                                   # two 45 MB temporaries: never leave them behind on a failed check
        source.write_bytes(kernel)
        kc = KC(source)
        record = {'gates': gates(kc, spec)}
        before = prelink_walk(kc)
        stage_work = Path(tempfile.mkdtemp(prefix='gpu-', dir=work))
        try:
            data, receipt = apply_stages(kernel, donor_path(project), spec, stage_work)
        finally:
            shutil.rmtree(stage_work, ignore_errors=True)
        staged.write_bytes(data)
        after_kc = KC(staged)
        after = prelink_walk(after_kc)
        expected = [RENAMED.get(b, b) for b in before]
        require(after == expected, f'kalloc walk reaches {len(after)} kexts after the GPU stages, {len(before)} before.')
        record.update(receipt=receipt, kalloc_walk_kexts=len(after), **check_result(after_kc, spec))
        if shims:
            from .kernel_gpu_shims_17 import apply_shims, check_applied
            patched = bytearray(data)
            record['shims'] = apply_shims(patched, after_kc, receipt['stages'][0])
            data = bytes(patched)
            staged.write_bytes(data)
            record['shims']['changed_bytes'] = check_applied(after_kc.data, KC(staged))
    finally:
        source.unlink(missing_ok=True)
        staged.unlink(missing_ok=True)
    return data, record
