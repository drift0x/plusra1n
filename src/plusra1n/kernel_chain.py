"""Run source kernel stages with full-payload checkpoints and private outputs."""

from .console import say

import hashlib
import fcntl
import shutil
import tempfile
from pathlib import Path

from .core import digest_file, load_json, publish_directory, require, save_json
from .kernel import bootstrap_donor_folder, prepare_research_input, prepare_bootstrap_donor
from . import kernel_base, kernel_d2255, kernel_personality
from . import kernel_chestnut, kernel_ch2, kernel_d2333, kernel_ag1, kernel_transplant, kernel_vmca, kernel_aop
from . import kernel_maggie, kernel_ak1, kernel_ak2
from . import kernel_amp, kernel_battery, kernel_microphone
from . import kernel_panic, kernel_mc2
from . import kernel_uart
from . import kernel_uart_fixes, kernel_homer_consumer
from . import kernel_home_records
from .kc import KC
from .kernel_image import package


def rebuild(project, through=None, *, fresh=False, attempt_unported=False, package_checkpoint=False):
    project.initialize()
    with (project.work / 'kernel-build.lock').open('a+') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            require(False, 'Another kernel build is already running for this project. Wait for it to finish.')
        through = through or final_stage(project)
        require(not package_checkpoint or project.research,
                '--package is for research targets; pinned targets package only their final stage.')
        if fresh:
            from .core import Project
            folder = Path(tempfile.mkdtemp(prefix='kernel-fresh-', dir=project.work))
            (folder / 'extracted').symlink_to(project.work / 'extracted', target_is_directory=True)
            isolated = Project(project.root, project.target)
            isolated.work = folder
            raw = _rebuild(isolated, through, attempt_unported, package_checkpoint)
            if through == final_stage(project):
                project.record('kernel', isolated.stage('kernel'))
                project.record('kernel-clean-validation', {'workspace': str(folder), 'raw_sha256': digest_file(raw, ('sha256',))['sha256'],
                               'all_stages_rebuilt': True, 'prior_kernel_cache_used': False})
            return raw
        return _rebuild(project, through, attempt_unported, package_checkpoint)


# N66 stages that use kernel_transplant's slot engine (reviewed: see PORTING_NOTES.md).
SLOT_TRANSPLANTS = {'NT2', 'NT3', 'NT5'}
# N66 stages that swap a codeless personality kext (prelink XML only).
PERSONALITY_SWAPS = {'NT4'}
# N66 CS42L71: upstream MC1's engine with the N66 translated profile (cs42l71-abi.json).
CODEC_TRANSPLANTS = {'NT6'}
AMP_TRANSPLANTS = {'NT7'}


def final_stage(project):
    return load_json(project.profile_path('kernel-stages.json'))['target']


# Stage fields that only document a stage; changing them must not invalidate a cached checkpoint.
DOC_FIELDS = frozenset({'purpose', 'safety', 'milestone', 'note', 'equivalent'})
HASH_FIELDS = frozenset({'input_raw_sha256', 'output_raw_sha256'})
RECIPE_FIELDS = frozenset({'id', 'name', 'role', 'base', 'engine', 'options', 'donor', 'donor_role', 'slot', 'dt_node',
                           'markers', 'bindings', 'source_tag', 'ported', 'personality_overrides'})


def bindings_hash(project, stage: dict):
    """Content hash of a stage's bindings/ABI profile, so editing that file invalidates the cached checkpoint."""
    if not stage.get('bindings'):
        return None
    import hashlib
    name = stage['bindings'].split()[0]          # some stages annotate it: "d2255-bindings.json (tools/derive_...)"
    return hashlib.sha256(project.profile_path(name).read_bytes()).hexdigest()


def recipe_of(record: dict) -> dict:
    """The build-relevant part of a stage (or of a receipt that embeds one)."""
    return {key: record.get(key) for key in RECIPE_FIELDS}


def _rebuild(project, through, attempt_unported=False, package_checkpoint=False):
    require(__debug__, 'Kernel reconstruction requires Python assertions; do not use python -O.')
    project.initialize()
    lock = load_json(project.profile_path('kernel-stages.json'))
    stages = lock['stages']
    require(stages, f"No kernel stages are defined for {project.target} yet. Run survey, then design this device's "
                    "transplant recipe in kernel-stages.json (see PORTING_NOTES.md).")
    require(through in {s['id'] for s in stages}, f'Unknown kernel stage {through}.')
    prepare_research_input(project, 'ipad_target')
    source = project.work / 'kernel-inputs/ipad_target/kernel.research.raw'
    target = project.work / 'kernel-chain'
    target.mkdir(parents=True, exist_ok=True)
    completed = []
    stage_ids = [s['id'] for s in stages]
    total_stages = stage_ids.index(through) + 1
    for position, stage in enumerate(stages, 1):
        if position <= total_stages:
            say(f"Kernel stage {position} of {total_stages}: {stage['id']}", 'info')      # read by the app's progress bar
        actual = digest_file(source, ('sha256',))['sha256']
        expected_in, expected_out = stage.get('input_raw_sha256'), stage.get('output_raw_sha256')
        if expected_in is None:
            require(project.research, f"Stage {stage['id']} has no pinned input hash.")
        else:
            require(actual == expected_in, f"Kernel input checkpoint failed before {stage['id']}.")
        destination = target / stage['name']
        output = destination / 'kernelcache.raw'
        if destination.exists() and expected_in is None:
            # Research checkpoints are keyed on input AND recipe: a changed stage option (e.g. n66 NB4
            # keep_chrg_lookup, session 4) or a rebuilt earlier stage must not reuse a stale output.
            receipt = load_json(destination / 'receipt.json')
            stale = [why for why, bad in (('input', receipt.get('observed_input_raw_sha256') != actual),
                                          ('recipe', recipe_of(receipt) != recipe_of(stage)),
                                          ('bindings profile', receipt.get('bindings_sha256') != bindings_hash(project, stage)))
                     if bad]
            if stale:
                aside = destination.with_name(destination.name + '.stale-1')
                n = 1
                while aside.exists():
                    n += 1
                    aside = destination.with_name(f'{destination.name}.stale-{n}')
                destination.rename(aside)
                say(f"Rebuilding {stage['id']}: cached checkpoint has a different {' and '.join(stale)}; kept as {aside.name}.", 'warning')
        if destination.exists():
            receipt = load_json(destination / 'receipt.json')
            require(receipt['observed_input_raw_sha256' if expected_in is None else 'input_raw_sha256'] == actual and
                    digest_file(output, ('sha256',))['sha256'] == (expected_out or receipt['observed_output_raw_sha256']),
                    f"Cached kernel checkpoint changed: {stage['id']}")
            say(f"VERIFIED cached kernel checkpoint: {stage['id']}", 'success')
        else:
            # A stage with "base" reuses one upstream base patch (D..O) through kernel_base's
            # derived site map. It never routes to transplant code written for another phone.
            require(stage.get('base') in {*kernel_base.FUNCTIONS, 'I'} if 'base' in stage else
                    stage['id'] in {*kernel_base.FUNCTIONS, 'I', 'NT1', *SLOT_TRANSPLANTS, *PERSONALITY_SWAPS, *CODEC_TRANSPLANTS, *AMP_TRANSPLANTS, 'CH1', 'CH2', 'DS2', 'AG1', 'AU3', 'AU4', 'AU5', 'AU6', 'MG1', 'AK1', 'AK2', 'BT1', 'MC1', 'MC1D', 'MC2D', 'HU9', 'HU10', 'HU11', 'HU12', 'HC1', 'HC3'},
                    f"Stage {stage['id']} is not ported yet. Earlier verified checkpoints are preserved; no final kernel was published.")
            if stage.get('ported') is False:
                require(attempt_unported, f"Stage {stage['id']} has not been ported to {project.target} yet. "
                        f"Re-run with --attempt-unported to try the 16.1 recipe and see exactly where it breaks.")
                say(f"ATTEMPTING unported stage {stage['id']}: 16.1 addresses and ABI data are expected to fail.", 'warning')
            staging = Path(tempfile.mkdtemp(prefix='.' + stage['id'] + '-', dir=target))
            try:
                if 'base' in stage:
                    data, edits = kernel_base.apply(stage['base'], source, project, staging, stage.get('options'))
                elif stage['id'] in AMP_TRANSPLANTS:
                    require(stage.get('engine') == 'cs35l19-amp' and stage.get('slot') == kernel_amp.SLOT and
                            stage.get('donor') == kernel_amp.DONOR, f"Stage {stage['id']} must use the cs35l19-amp recipe.")
                    prepare_research_input(project, stage['donor_role'])
                    donor = project.work / 'kernel-inputs' / stage['donor_role'] / 'kernel.research.raw'
                    before_marker, after_marker = (b'\x1b[36m' + m.encode() + b':%.128s\x1b[0m\n\0' for m in stage['markers'])
                    data, edits = kernel_amp.apply(source, donor, staging, project.profile_path(stage['bindings']),
                                                   before_marker, after_marker)
                elif stage['id'] in CODEC_TRANSPLANTS:
                    require(stage.get('engine') == 'mc1-codec' and stage['slot'] == kernel_microphone.OLD,
                            f"Stage {stage['id']} must use MC1's slot geometry ({kernel_microphone.OLD}).")
                    prepare_research_input(project, stage['donor_role'])
                    donor = project.work / 'kernel-inputs' / stage['donor_role'] / 'kernel.research.raw'
                    profile = project.profile_path(stage['bindings'])
                    plan = load_json(profile)
                    cfg = kernel_microphone.config_from_profile(plan)
                    private, review, slots, patches, extra, skip, finish = kernel_microphone.prepare(KC(donor), KC(source), profile, cfg)
                    before_marker, after_marker = (b'\x1b[36m' + m.encode() + b':%.128s\x1b[0m\n\0' for m in stage['markers'])
                    data, edits = kernel_transplant.apply(source, donor, staging,
                        kernel_microphone.OLD, kernel_microphone.NAME, before_marker, after_marker,
                        private_bindings=private, private_review=review, slot_overrides=slots, donor_word_patches=patches,
                        finalize=finish, extra_donor_slots=extra, skip_donor_slots=skip, expanded_segments={'__DATA_CONST': 0x6000+32+285*8},
                        non_instruction_words={int(a, 16): v for a, v in plan['config']['non_instruction_words'].items()})
                elif stage['id'] in PERSONALITY_SWAPS:
                    require(stage.get('engine') == 'personality-swap', f"Stage {stage['id']} has no personality-swap recipe.")
                    prepare_research_input(project, stage['donor_role'])
                    donor = project.work / 'kernel-inputs' / stage['donor_role'] / 'kernel.research.raw'
                    before_marker, after_marker = (b'\x1b[36m' + m.encode() + b':%.128s\x1b[0m\n\0' for m in stage['markers'])
                    data, edits = kernel_personality.apply(source, donor, staging, stage['slot'], stage['donor'],
                                                           before_marker, after_marker,
                                                           overrides=stage.get('personality_overrides'))
                elif stage['id'] in SLOT_TRANSPLANTS:
                    # Reviewed N66 slot transplants: donor, slot and markers come from the
                    # stage; only ids listed in SLOT_TRANSPLANTS can take this path.
                    require(stage.get('engine') == 'slot-transplant', f"Stage {stage['id']} has no slot-transplant recipe.")
                    prepare_research_input(project, stage['donor_role'])
                    donor = project.work / 'kernel-inputs' / stage['donor_role'] / 'kernel.research.raw'
                    before_marker, after_marker = (b'\x1b[36m' + m.encode() + b':%.128s\x1b[0m\n\0' for m in stage['markers'])
                    private = review = None
                    if stage.get('bindings'):
                        # Cross-version private dependencies, derived and proven by a tools/derive_* script.
                        profile = load_json(project.profile_path(stage['bindings']))
                        private = {int(a, 16): int(b, 16) for a, b in profile['bindings'].items()}
                        review = profile.get('checks')
                    source_tag = stage.get('source_tag')
                    def tag(entry):
                        if source_tag:
                            for personality in entry['IOKitPersonalities'].values():
                                personality[stage['id'] + '-PortSource'] = source_tag
                    data, edits = kernel_transplant.apply(source, donor, staging, stage['slot'], stage['donor'],
                                                          before_marker, after_marker, private_bindings=private,
                                                          private_review=review, entry_transform=tag)
                elif stage['id'] == 'NT1':
                    prepare_research_input(project, 'iphone7_bootstrap')
                    donor = project.work / 'kernel-inputs/iphone7_bootstrap/kernel.research.raw'
                    data, edits = kernel_d2255.apply(source, donor, project.profile_path('d2255-bindings.json'), staging)
                elif stage['id'] == 'CH1':
                    prepare_research_input(project, 'iphone8_donor')
                    donor = project.work / 'kernel-inputs/iphone8_donor/kernel.research.raw'
                    data, edits = kernel_chestnut.apply(source, donor, staging)
                elif stage['id'] == 'CH2':
                    data, edits = kernel_ch2.apply(source, project, staging)
                elif stage['id'] == 'DS2':
                    prepare_bootstrap_donor(project)
                    donor = bootstrap_donor_folder(project) / 'kernel.sshrd.raw'
                    data, edits = kernel_d2333.apply(source, donor, project.profile_path('d2333-bindings.json'), staging)
                elif stage['id'] == 'AG1':
                    data, edits = kernel_ag1.apply(source, project, staging)
                elif stage['id'] == 'AU3':
                    prepare_research_input(project, 'iphone8_donor')
                    donor = project.work / 'kernel-inputs/iphone8_donor/kernel.research.raw'
                    data, edits = kernel_transplant.apply(source, donor, staging,
                        'com.apple.driver.AppleOrion', 'com.apple.driver.AppleCS35L26Amp', b'\x1b[33mAG1:%.128s\x1b[0m\n\0')
                elif stage['id'] == 'AU4':
                    prepare_bootstrap_donor(project)
                    donor = bootstrap_donor_folder(project) / 'kernel.sshrd.raw'
                    bindings, review = kernel_vmca.bind(KC(donor), KC(source), project.profile_path('virtualmca-bindings.json'))
                    data, edits = kernel_transplant.apply(source, donor, staging,
                        'com.apple.driver.AppleDPDisplay', 'com.apple.driver.AppleVirtualMCA',
                        b'\x1b[35mAU3:%.128s\x1b[0m\n\0', b'\x1b[35mAU4:%.128s\x1b[0m\n\0',
                        private_bindings=bindings, private_review=review)
                elif stage['id'] == 'AU5':
                    data, edits = kernel_aop.apply(source, project, staging)
                elif stage['id'] == 'AU6':
                    prepare_research_input(project, 'iphone8_donor')
                    donor = project.work / 'kernel-inputs/iphone8_donor/kernel.research.raw'
                    data, edits = kernel_transplant.apply(source, donor, staging,
                        'com.apple.driver.AppleCS42L83Audio', 'com.apple.driver.AppleAD81006',
                        b'\x1b[35mAU4:%.128s\x1b[0m\n\0', b'\x1b[35mAU6:%.128s\x1b[0m\n\0')
                elif stage['id'] == 'MG1':
                    prepare_bootstrap_donor(project)
                    donor = bootstrap_donor_folder(project) / 'kernel.sshrd.raw'
                    private, review, slots, extra, patches, finish = kernel_maggie.prepare(KC(donor), KC(source), project.profile_path('maggie-abi.json'))
                    data, edits = kernel_transplant.apply(source, donor, staging,
                        kernel_maggie.OLD, kernel_maggie.NAME, b'\x1b[35mAU6:%.128s\x1b[0m\n\0', b'\x1b[35mMG1:%.128s\x1b[0m\n\0',
                        private_bindings=private, private_review=review, slot_overrides=slots,
                        extra_donor_slots=extra, donor_word_patches=patches, finalize=finish,
                        non_instruction_words={0xfffffff0059f4bf8: {'bytes': '887d16946d80b93f', 'reason': 'Reviewed Libm F64 literal'}})
                elif stage['id'] in {'AK1', 'AK2'}:
                    data, edits = (kernel_ak1 if stage['id'] == 'AK1' else kernel_ak2).apply(source, staging)
                elif stage['id'] == 'BT1':
                    prepare_bootstrap_donor(project)
                    donor = bootstrap_donor_folder(project) / 'kernel.sshrd.raw'
                    private, review = kernel_battery.prepare(KC(donor), KC(source), project.profile_path('d2333-bindings.json'), project.profile_path('battery-bindings.json'))
                    def tag(entry):
                        entry['IOKitPersonalities']['Tigris']['BT1-PortSource'] = 'D10 iOS15.6 SN2400, native16 dependencies'
                    data, edits = kernel_transplant.apply(source, donor, staging,
                        'com.apple.driver.AppleUSBCardReader', kernel_battery.NAME,
                        b'\x1b[35mMG1:%.128s\x1b[0m\n\0', b'\x1b[32mBT1:%.128s\x1b[0m\n\0',
                        private_bindings=private, private_review=review, entry_transform=tag)
                elif stage['id'] == 'MC1':
                    prepare_bootstrap_donor(project)
                    donor = bootstrap_donor_folder(project) / 'kernel.sshrd.raw'
                    private, review, slots, patches, extra, skip, finish = kernel_microphone.prepare(KC(donor), KC(source), project.profile_path('microphone-abi.json'))
                    data, edits = kernel_transplant.apply(source, donor, staging,
                        kernel_microphone.OLD, kernel_microphone.NAME, b'\x1b[32mBT1:%.128s\x1b[0m\n\0', b'\x1b[33mMC1:%.128s\x1b[0m\n\0',
                        private_bindings=private, private_review=review, slot_overrides=slots, donor_word_patches=patches,
                        finalize=finish, extra_donor_slots=extra, skip_donor_slots=skip, expanded_segments={'__DATA_CONST': 0x6000+32+285*8},
                        non_instruction_words={0xfffffff0059f4bf8: {'bytes': '887d16946d80b93f', 'reason': 'Reviewed Libm F64 literal'}})
                elif stage['id'] == 'MC1D':
                    battery = target / 'BT1_AK2_SN2400_battery/kernelcache.raw'
                    data, edits = kernel_panic.apply(source, battery, project, staging)
                elif stage['id'] == 'MC2D':
                    prepare_bootstrap_donor(project)
                    donor = bootstrap_donor_folder(project) / 'kernel.sshrd.raw'
                    data, edits = kernel_mc2.apply(source, donor, project, staging)
                elif stage['id'] == 'HU9':
                    prepare_bootstrap_donor(project)
                    donor = bootstrap_donor_folder(project) / 'kernel.sshrd.raw'
                    data, edits = kernel_uart.apply(source, donor, project, staging)
                elif stage['id'] in {'HU10', 'HU11'}:
                    donor = bootstrap_donor_folder(project) / 'kernel.sshrd.raw'
                    meta = load_json(target / 'HU9_MC2D_UART_ABI_trace/receipt.json')['edits']
                    function = kernel_uart_fixes.hu10 if stage['id'] == 'HU10' else kernel_uart_fixes.hu11
                    data, edits = function(source, donor, meta)
                elif stage['id'] == 'HU12':
                    data, edits = kernel_uart_fixes.hu12(source, project.profile_path('homer-management.json'))
                elif stage['id'] == 'HC1':
                    donor = bootstrap_donor_folder(project) / 'kernel.sshrd.raw'
                    data, edits = kernel_homer_consumer.apply(source, donor, project, staging)
                elif stage['id'] == 'HC3':
                    original = target / 'HU12_management_dispatch/kernelcache.raw'
                    data, edits = kernel_home_records.apply(source, original, project, staging)
                else:
                    data, edits = kernel_base.apply(stage['id'], source, project, staging)
                result = hashlib.sha256(data).hexdigest()
                if expected_out is None:
                    # Research: nothing to compare against yet. Keep the build and record what it produced.
                    project.research_record(f"kernel-stage/{stage['id']}", {'input': actual, 'output': result})
                    say(f"RESEARCH: stage {stage['id']} built UNVERIFIED (output {result[:16]}...). Boot-test before pinning.", 'warning')
                elif result != expected_out:
                    failure = project.work / 'kernel-failures' / stage['id']
                    failure.mkdir(parents=True, exist_ok=True)
                    (failure / 'kernelcache.raw').write_bytes(data)
                    save_json(failure / 'comparison.json', {'expected': stage['output_raw_sha256'], 'actual': result})
                require(expected_out is None or result == expected_out, f"Full kernel output differs at stage {stage['id']}; refusing this checkpoint.")
                raw = staging / 'kernelcache.raw'
                raw.write_bytes(data)
                before, after = KC(source), KC(raw)
                require(before.segments == after.segments and (stage['id'] in {'NT1', *SLOT_TRANSPLANTS, *PERSONALITY_SWAPS, *CODEC_TRANSPLANTS, *AMP_TRANSPLANTS, 'CH1', 'DS2', 'AU3', 'AU4', 'AU6', 'MG1', 'BT1', 'MC1', 'HU9', 'HU10', 'HC1'} or before.xml == after.xml),
                        f"Unexpected base-stage Mach-O or prelink change: {stage['id']}")
                receipt = {**stage, 'bindings_sha256': bindings_hash(project, stage), 'edits': edits, 'full_raw_hash_match': expected_out is not None,
                           'observed_input_raw_sha256': actual, 'observed_output_raw_sha256': result,
                           'unchanged_outer_layout': True, 'prelink_changed': before.xml != after.xml}
                save_json(staging / 'receipt.json', receipt)
                publish_directory(staging, destination)
                if expected_out is not None:
                    say(f"BUILT kernel checkpoint: {stage['id']} / full payload matches the historical artifact", 'success')
            except BaseException:
                shutil.rmtree(staging, ignore_errors=True)
                raise
        completed.append(stage['id'])
        source = output
        project.record('kernel-chain', {'completed': completed, 'last_stage': stage['id'],
                       'last_raw': str(output), 'last_raw_sha256': digest_file(output, ('sha256',))['sha256'],
                       'clean_rebuild_complete': stage['id'] == final_stage(project)})
        if stage['id'] == through:
            if through == final_stage(project) or package_checkpoint:
                package(project, output)
            return output
    raise RuntimeError('Kernel stage traversal did not reach its requested target.')
