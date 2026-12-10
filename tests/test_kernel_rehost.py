"""iOS 17 re-host stages R1/R2 (kernel_rehost, rehost.json): donor pin, engine opt-in, profile shape, real kernels."""
import copy
import hashlib
import inspect
import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from plusra1n.core import PortError, Project
from plusra1n import kernel_rehost as rehost

ROOT = Path(__file__).resolve().parents[1]
RESEARCH = Path.home() / 'Developer/plusra1n-research/ios17'
K17, DONOR, WRONG_DONOR = RESEARCH / 'k17.raw', RESEARCH / 'k16-ipad6f.raw', RESEARCH / 'k15-iphone.raw'
BOARDS = ('n66ap-21H461', 'n66map-21H461')
RESEARCH_DT = RESEARCH / '2026-12-04-pmu-study/checker/dt.bin'      # the phone's devicetree, decoded
PHONE_DT = Path.home() / 'plusra1n/work/targets/n66ap-20H392/extracted/iphone7_bootstrap/Firmware/all_flash/DeviceTree.n66ap.im4p'


def profile(board='n66ap-21H461'):
    return json.loads((ROOT / 'profiles/targets' / board / 'rehost.json').read_text())


def stage(p, sid):
    return next(s for s in p['stages'] if s['id'] == sid)


class PinTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.temp)
        self.cache = self.temp / 'cache/kernel.raw'

    def test_the_pin_is_the_ipad6f_16_7_16_kernel(self):
        self.assertTrue(rehost.DONOR_SHA256.startswith('4242a4d2cc20e08b'))
        for board in BOARDS:
            p = profile(board)
            self.assertEqual(p['donor']['raw_sha256'], rehost.DONOR_SHA256)
            self.assertEqual({s['donor_raw_sha256'] for s in p['stages']}, {rehost.DONOR_SHA256})

    def test_any_other_file_is_refused_and_not_cached(self):
        other = self.temp / 'k15.raw'
        other.write_bytes(b'not the donor')
        with self.assertRaisesRegex(PortError, 'not the pinned re-host donor'):
            rehost.pinned_donor([other], self.cache)
        self.assertFalse(self.cache.exists())

    def test_nothing_found_names_the_ways_to_provide_it(self):
        with self.assertRaisesRegex(PortError, '--rehost-donor'):
            rehost.pinned_donor([None, self.temp / 'missing.raw'], self.cache)

    def test_a_pinned_file_is_copied_to_the_cache_and_a_changed_cache_is_refused(self):
        good = self.temp / 'good.raw'
        good.write_bytes(b'donor bytes')
        pin = hashlib.sha256(b'donor bytes').hexdigest()
        self.assertEqual(rehost.pinned_donor([good], self.cache, pin), self.cache)
        self.assertEqual(self.cache.read_bytes(), b'donor bytes')
        good.unlink()
        self.assertEqual(rehost.pinned_donor([], self.cache, pin), self.cache)     # served from the cache
        self.cache.write_bytes(b'tampered')
        with self.assertRaisesRegex(PortError, 'changed'):
            rehost.pinned_donor([], self.cache, pin)

    def test_explicit_path_must_exist(self):
        project = Project(ROOT, 'n66ap-21H461')
        project.work = self.temp / 'work'
        with self.assertRaisesRegex(PortError, 'does not exist'):
            rehost.donor_path(project, self.temp / 'nope.raw')

    def test_the_sibling_20H392_build_copy_is_a_candidate(self):
        # Same file the 20H392 chain decodes for its ipad_target role (kernel.source.raw, read only).
        project = Project(ROOT, 'n66map-21H461')
        project.work = self.temp / 'work'
        seen = []
        original = rehost.pinned_donor
        rehost.pinned_donor = lambda candidates, cache, pin=rehost.DONOR_SHA256: seen.extend(candidates) or cache
        try:
            rehost.donor_path(project)
        finally:
            rehost.pinned_donor = original
        self.assertEqual(seen, [Project(ROOT, 'n66map-20H392').work / 'kernel-inputs/ipad_target/kernel.source.raw'])

    @unittest.skipUnless(WRONG_DONOR.is_file(), 'research kernels absent')
    def test_the_iphone_15_kernel_is_refused(self):
        with self.assertRaisesRegex(PortError, 'not the pinned'):
            rehost.pinned_donor([WRONG_DONOR], self.cache)


class EngineOptInTests(unittest.TestCase):
    def test_default_keeps_the_marker_requirement(self):
        from plusra1n.kernel_transplant import apply
        parameter = inspect.signature(apply).parameters['version_marker']
        self.assertIs(parameter.default, True)
        # appended after version_marker, all off by default: every earlier position and default is kept
        self.assertEqual(list(inspect.signature(apply).parameters)[-6:],
                         ['version_marker', 'same_bundle', 'rebind_words', 'evict', 'fold_adrp_add', 'fold_adrp_ldst'])

    def test_r3_options_are_off_by_default_and_used_only_by_the_rehost(self):
        from plusra1n.kernel_transplant import apply, xml_replace_entry
        parameters = inspect.signature(apply).parameters
        self.assertEqual({n: parameters[n].default
                          for n in ('same_bundle', 'rebind_words', 'evict', 'fold_adrp_add', 'fold_adrp_ldst')},
                         {'same_bundle': False, 'rebind_words': None, 'evict': None, 'fold_adrp_add': False,
                          'fold_adrp_ldst': False})
        self.assertIsNone(inspect.signature(xml_replace_entry).parameters['source'].default)
        for option in ('same_bundle', 'rebind_words', 'fold_adrp_add', 'fold_adrp_ldst'):
            users = sorted(p.name for p in (ROOT / 'src/plusra1n').glob('*.py') if option in p.read_text())
            self.assertEqual(users, ['kernel_rehost.py', 'kernel_transplant.py'], option)

    def test_branch_targets_sees_every_direct_branch_kind(self):
        import struct
        from plusra1n.kernel_transplant import branch_targets
        words = [0x14000004,                 # b      +0x10
                 0x94000004,                 # bl     +0x10
                 0x54000080,                 # b.eq   +0x10
                 0xb4000080,                 # cbz    x0, +0x10
                 0x36000080,                 # tbz    w0, #0, +0x10
                 0xd503201f]                 # nop
        raw = struct.pack('<6I', *words)
        self.assertEqual(branch_targets(raw, 0x1000), {0x1010, 0x1014, 0x1018, 0x101c, 0x1020})

    def test_class_scanner_follows_page_value_veneers(self):
        from plusra1n.kernel_rehost import _adrp_add_loads
        # 0: adrp x1, page+1 ; 1: add x1, x1, #0x10 ; 2: b veneer(4) ; 3: add x0, x0, #0x8
        # 4: adrp x0, page+2 ; 5: add x0, x0, #0x20 ; 6: b 3
        words = (0xb0000001, 0x91004021, 0x14000002, 0x91002000, 0xd0000000, 0x91008000, 0x17fffffd)
        self.assertEqual(list(_adrp_add_loads(words, 0x10000)),
                         [(0, 1, 0x11010), (2, 0, 0x12028), (4, 0, 0x12020)])

    def test_opt_out_refuses_markers(self):
        from plusra1n.kernel_transplant import apply
        with self.assertRaisesRegex(PortError, 'Markers given'):
            apply('/nonexistent', '/nonexistent', Path('.'), 'a', 'b', b'marker', version_marker=False)

    def test_only_the_rehost_opts_out(self):
        users = sorted(p.name for p in (ROOT / 'src/plusra1n').glob('*.py') if 'version_marker' in p.read_text())
        self.assertEqual(users, ['kernel_rehost.py', 'kernel_sn2400_17.py', 'kernel_transplant.py'])   # stock iOS 17 kernel: no chain marker
        self.assertIn('version_marker=False', (ROOT / 'src/plusra1n/kernel_rehost.py').read_text())


class ProfileTests(unittest.TestCase):
    def test_both_boards_are_equal(self):
        self.assertEqual(*(profile(board) for board in BOARDS))

    def test_stages_are_r1_twister_r2_s8000_then_r3_the_pmgr_stack(self):
        p = profile()
        rehost.validate_profile(p)
        self.assertEqual([(s['id'], s['donor'], s['slot']) for s in p['stages']],
                         [('R1', 'com.apple.driver.AppleTwisterErrorHandler', 'com.apple.driver.ApplePencilDriver'),
                          ('R2', 'com.apple.driver.AppleS8000', 'com.apple.driver.AppleAOPAudio'),
                          ('R3a', 'com.apple.driver.ApplePMGR', 'com.apple.driver.ApplePMGR'),
                          ('R3b', 'com.apple.driver.AppleS8000PMGR', 'com.apple.driver.AppleT8010PMGR')])
        self.assertTrue(all(isinstance(s['enabled'], bool) for s in p['stages']))
        self.assertIs(stage(p, 'R2')['keep_personalities'], True)
        self.assertEqual([len(s['bindings']) for s in p['stages']], [6, 96, 14, 83])
        self.assertEqual([s.get('same_bundle', False) for s in p['stages']], [False, False, True, False])

    def test_r2_leaves_agxg9p_idle_for_the_gpu_plan(self):
        # R2 moved out of AGXG9P (GPU plan: AGXG5P goes there); AGXG9P stays in place, matching only gpu,t8010.
        p = profile()
        self.assertEqual({s['id']: sorted(s.get('idle') or {}) for s in p['stages']},
                         {'R1': [], 'R2': ['com.apple.AGXG9P'], 'R3a': [], 'R3b': []})
        self.assertEqual(stage(p, 'R2')['idle']['com.apple.AGXG9P']['name_match'], ['gpu,t8010'])

    def test_no_clpc_soctuner_or_pmp_firmware_is_rehosted(self):
        donors = {s['donor'] for s in profile()['stages']}
        for name in ('AppleS8000CLPC', 'AppleS8000SOCTuner', 'ApplePMPFirmware', 'AppleS8000SmartIO'):
            self.assertNotIn(f'com.apple.driver.{name}', donors)

    def test_r3a_rebinds_exactly_amfis_three_words(self):
        r3a = stage(profile(), 'R3a')
        amfi = 'com.apple.driver.AppleMobileFileIntegrity'
        self.assertEqual({va: (row['kext'], row['old'], row['donor']) for va, row in r3a['rebind'].items()}, {
            '0xfffffff006d0a1c8': (amfi, '0xfffffff005ae0adc', '0xfffffff005a45734'),   # ApplePMGRNub forwarder
            '0xfffffff006d0a1d0': (amfi, '0xfffffff005adf0ec', '0xfffffff005a43dbc'),   # ApplePMGRNub forwarder
            '0xfffffff006d0a1d8': (amfi, '0xfffffff006cf7898', '0xfffffff006d105f8')})  # ApplePMGRNub vtable header
        self.assertTrue(all('ApplePMGRNub' in row['why'] or 'code' in row['why'] for row in r3a['rebind'].values()))

    def test_r3a_evicts_the_a10_pmgr_clpc_and_soctuner(self):
        r3a = stage(profile(), 'R3a')
        self.assertEqual({n: row['stale_pointers'] for n, row in r3a['evict'].items()},
                         {'com.apple.driver.AppleT8010PMGR': 86, 'com.apple.driver.AppleT8010CLPC': 12,
                          'com.apple.driver.AppleT8010SOCTuner': 21})
        self.assertEqual(r3a['defines_once'], ['ApplePMGR', 'ApplePMGRNub'])
        self.assertIs(r3a['fold_adrp_add'], True)
        self.assertEqual(list(r3a['non_instruction_words']), ['0xfffffff0062cab74'])     # FairPlayIOKit data in code

    def test_r3b_reaches_applepmgr_only_through_r3a(self):
        p = profile()
        r3b = stage(p, 'R3b')['bindings']
        pmgr = [k for k in r3b if 0xfffffff005a17000 <= int(k, 16) < 0xfffffff005a4fbec
                or 0xfffffff006d0ac40 <= int(k, 16) < 0xfffffff006d11e10 or 0xfffffff007a071c0 <= int(k, 16) < 0xfffffff007a076a0]
        self.assertEqual(len(pmgr), 79)
        self.assertTrue(all(r3b[k] == {**r3b[k], 'stage': 'R3a'} for k in pmgr))
        self.assertEqual(sorted(k for k, row in r3b.items() if 'target' in row),
                         ['0xfffffff005c75048', '0xfffffff005c75068', '0xfffffff005c75300', '0xfffffff006ce9f18'])
        # the five audited-wrong core-private-17 seeds are reached only through R3a, never by a target address
        for va in rehost.KNOWN_CORRECTIONS:
            self.assertEqual(r3b[f'{va:#x}']['stage'], 'R3a')

    def test_every_binding_explains_itself_and_targets_are_unique(self):
        for s in profile()['stages']:
            targets = [row['target'] for row in s['bindings'].values() if 'target' in row]
            self.assertEqual(len(targets), len(set(targets)), s['id'])
            for key, row in s['bindings'].items():
                self.assertTrue(row['why'], key)
                self.assertTrue(re.fullmatch(r'0xfffffff0[0-9a-f]{8}', key), key)

    def test_r2_reaches_r1_code_only_through_the_stage(self):
        r2 = stage(profile(), 'R2')['bindings']
        self.assertEqual(sorted(k for k, row in r2.items() if 'stage' in row), ['0xfffffff00642b158', '0xfffffff00642b168'])

    def test_no_pmgr_binding_and_none_of_the_audited_wrong_ones(self):
        wrong = {0xfffffff005ac568c}
        for s in profile()['stages']:
            for key, row in s['bindings'].items():
                if 'target' in row:
                    self.assertNotIn(int(key, 16), rehost.KNOWN_CORRECTIONS)
                    self.assertNotIn(int(row['target'], 16), wrong | set(rehost.KNOWN_CORRECTIONS.values()))
                    self.assertFalse(0xfffffff005aac000 <= int(row['target'], 16) < 0xfffffff005aee6bc, key)  # 17 PMGR
                    if s['id'] in ('R1', 'R2'):
                        self.assertTrue(row['why'].startswith('AppleARMPlatform'), key)  # R1/R2 only reach it

    def test_no_binding_points_into_an_evicted_slot_or_kext(self):
        p = profile()
        ranges = [(int(a, 16), int(b, 16)) for s in p['stages'] for a, b in s['slot_segments'].values()]
        ranges += [(int(a, 16), int(b, 16)) for s in p['stages'] for row in (s.get('evict') or {}).values()
                   for a, b in row['segments'].values()]
        for s in p['stages']:
            for row in s['bindings'].values():
                if 'target' in row:
                    self.assertFalse(any(a <= int(row['target'], 16) < b for a, b in ranges))

    def broken(self, edit, message):
        p = copy.deepcopy(profile())
        edit(p)
        with self.assertRaisesRegex(PortError, message):
            rehost.validate_profile(p)

    def test_validation_refuses_broken_profiles(self):
        first = lambda p, sid: next(iter(stage(p, sid)['bindings'].values()))
        self.broken(lambda p: first(p, 'R1').pop('why'), 'no "why"')
        self.broken(lambda p: stage(p, 'R2').update(donor_raw_sha256='407e192b' + '0' * 56), 'donor pin')
        self.broken(lambda p: p['donor'].update(raw_sha256='0' * 64), 'must pin')
        self.broken(lambda p: stage(p, 'R1').update(enabled='yes'), 'enabled')
        self.broken(lambda p: stage(p, 'R2').update(keep_personalities='no'), 'keep_personalities')
        r1 = lambda p: list(stage(p, 'R1')['bindings'].values())
        self.broken(lambda p: r1(p)[1].update(target=r1(p)[0]['target']), 'same target')
        only_r1 = '0xfffffff006ce9898'                     # the AppleARMIO vtable header: R1 only
        self.broken(lambda p: stage(p, 'R1')['bindings'][only_r1].update(
            target=stage(p, 'R2')['slot_segments']['__TEXT_EXEC'][0]), 'evicted slot')
        self.broken(lambda p: stage(p, 'R1')['bindings'].update({'0xfffffff005a30424': {
            'target': '0xfffffff005ac568c', 'why': 'core-private-17 seed (writeReg32)'}}), 'known-wrong ApplePMGR')
        self.broken(lambda p: stage(p, 'R1')['bindings'].update({'0xfffffff00642b158': {
            'stage': 'R2', 'why': 'refers forward to a later stage'}}), 'not an earlier stage')
        self.broken(lambda p: first(p, 'R1').update(stage='R1'), 'exactly one of target/stage')
        agx = lambda p: stage(p, 'R2')['idle']['com.apple.AGXG9P']
        self.broken(lambda p: agx(p).pop('why'), 'no "why"')
        self.broken(lambda p: agx(p).update(name_match=[]), 'name_match')
        self.broken(lambda p: stage(p, 'R2')['idle'].update({'com.apple.driver.AppleAOPAudio': agx(p)}), 'bad idle')
        self.broken(lambda p: stage(p, 'R1').update(idle={'com.apple.driver.AppleT8010CLPC': agx(p)}), 'idle kext is also')

    def test_validation_refuses_broken_r3_profiles(self):
        r3a = lambda p: stage(p, 'R3a')
        a1c8 = lambda p: r3a(p)['rebind']['0xfffffff006d0a1c8']
        clpc = lambda p: r3a(p)['evict']['com.apple.driver.AppleT8010CLPC']
        self.broken(lambda p: r3a(p).update(same_bundle=False), 'same_bundle')
        self.broken(lambda p: stage(p, 'R3b').update(same_bundle=True), 'same_bundle')
        self.broken(lambda p: stage(p, 'R2').update(rebind={'0xfffffff006d0a1c8': {}}), 'same_bundle|rebind')
        self.broken(lambda p: a1c8(p).pop('why'), 'no "why"')
        self.broken(lambda p: a1c8(p).update(old='0xfffffff005a45734'), 'old target is not in the slot')
        self.broken(lambda p: a1c8(p).update(donor='nonsense'), 'bad old/donor')
        self.broken(lambda p: clpc(p).pop('why'), 'no "why"')
        self.broken(lambda p: clpc(p).pop('stale_pointers'), 'stale_pointers')
        self.broken(lambda p: clpc(p).pop('segments'), 'segments')
        self.broken(lambda p: r3a(p)['evict'].update({'com.apple.driver.AppleS8000PMGR': clpc(p)}), 'also evicted')
        self.broken(lambda p: r3a(p)['non_instruction_words']['0xfffffff0062cab74'].update(bytes='17df'), 'bytes')
        self.broken(lambda p: r3a(p).update(fold_adrp_add='yes'), 'fold_adrp_add')
        self.broken(lambda p: r3a(p).update(fold_adrp_ldst=1), 'fold_adrp_ldst')
        self.broken(lambda p: r3a(p).update(defines_once='ApplePMGRNub'), 'defines_once')
        # a target binding into an evicted kext (AppleT8010CLPC's code) is refused like one into a slot
        self.broken(lambda p: stage(p, 'R3b')['bindings']['0xfffffff005c75048'].update(target='0xfffffff006c4f010'),
                    'evicted kext')


class DevicetreeTests(unittest.TestCase):
    def test_aliases_are_disabled_with_a_reason_on_both_boards(self):
        for board in BOARDS:
            spec = json.loads((ROOT / 'profiles/targets' / board / 'devicetree-patches.json').read_text())
            aliases = [p for p in spec['patches'] if not p.get('requires_pmu') and not p.get('requires_touch_power')
                       and p['kind'] not in ('rename-node', 'add-property')]
            # PMU P1 holds, the NOSEP node rename and NOSLEEP-1 (add-property) are tested elsewhere
            self.assertEqual({p['id']: p['enabled'] for p in aliases},
                             {'DT17-1_arm_io_t8010': False, 'DT17-2_pmgr_bring_up': False})
            self.assertTrue(all('re-host' in p['disabled_because'] for p in aliases))
            rehost.check_devicetree(spec)

    def test_an_enabled_t8010_alias_is_refused(self):
        spec = json.loads((ROOT / 'profiles/targets/n66ap-21H461/devicetree-patches.json').read_text())
        spec['patches'][0]['enabled'] = True
        with self.assertRaisesRegex(PortError, 'DT17-1'):
            rehost.check_devicetree(spec)

    def test_an_enabled_bring_up_pmgr_alias_is_refused(self):
        spec = json.loads((ROOT / 'profiles/targets/n66ap-21H461/devicetree-patches.json').read_text())
        spec['patches'][1]['enabled'] = True
        with self.assertRaisesRegex(PortError, 'DT17-2.*PMGR'):
            rehost.check_devicetree(spec)

    def test_any_field_of_any_kind_is_checked_but_not_commentary(self):
        sneaky = {'patches': [{'id': 'X', 'kind': 'add-function', 'node': '/device-tree/arm-io',
                               'properties': {'compatible': ['cpu-error-handler,t8010']}, 'enabled': True}]}
        with self.assertRaisesRegex(PortError, 'X is enabled'):
            rehost.check_devicetree(sneaky)
        harmless = {'patches': [{'id': 'Y', 'kind': 'append-compatible', 'node': '/device-tree/arm-io', 'entry': 'x,s8000',
                                 'note': 'unlike the t8010 alias', 'enabled': True}]}
        rehost.check_devicetree(harmless)

    def test_the_bundle_builder_rechecks_a_rehosted_kernel(self):
        src = (ROOT / 'src/plusra1n/sshrd.py').read_text()
        self.assertIn("if kstage.get('rehost'):", src)
        self.assertIn('check_devicetree(spec)', src)

    @unittest.skipUnless(PHONE_DT.is_file() and (ROOT / 'Darwin/img4tool').is_file(), "phone's DeviceTree not extracted")
    def test_the_phone_matches_the_donors_and_never_the_twins(self):
        import subprocess
        sys.path.insert(0, str(ROOT / 'tests'))
        from test_devicetree import parse, find
        with tempfile.TemporaryDirectory() as temp:
            raw = Path(temp) / 'dt'
            subprocess.run([str(ROOT / 'Darwin/img4tool'), '-e', '-o', raw, PHONE_DT], check=True, capture_output=True)
            tree = parse(raw.read_bytes())
        compatible = lambda path: find(tree, path)['props']['compatible'].rstrip(b'\0').split(b'\0')
        self.assertEqual(compatible('/device-tree/arm-io'), [b'arm-io,s8000'])          # AppleS8000IO (R2)
        self.assertEqual(compatible('/device-tree/arm-io/pmgr'), [b'pmgr1,s8000'])      # AppleS8000PMGR (R3)
        self.assertEqual(compatible('/device-tree/arm-io/mcc'), [b'mcc,s8000'])
        self.assertEqual(compatible('/device-tree/arm-io/error-handler'), [b'error-handler,s8000'])
        every = b'\0'.join(n['props'].get('compatible', b'') for n in tree)
        for word in (b't8010', b'hurricane', b'cpu-error-handler'):
            self.assertNotIn(word, every)          # nothing can start AppleT8010 / AppleHurricaneErrorHandler

    @unittest.skipUnless(K17.is_file() and RESEARCH_DT.is_file(), "k17.raw or the phone's decoded devicetree absent")
    def test_r2s_slot_and_the_idle_agxg9p_match_nothing_on_the_phone(self):
        # AppleAOPAudio (R2's slot) and AGXG9P (left idle) by every IONameMatch and IOPropertyMatch compatible word.
        sys.path.insert(0, str(ROOT / 'tests'))
        from test_devicetree import parse
        from plusra1n.kc import KC
        tree, kc = parse(RESEARCH_DT.read_bytes()), KC(K17)
        words = {w for n in tree for key in ('name', 'compatible', 'device_type')
                 for w in n['props'].get(key, b'').rstrip(b'\0').split(b'\0') if w}
        self.assertIn(b'gpu,s8000', words)
        for bundle in ('com.apple.driver.AppleAOPAudio', 'com.apple.AGXG9P'):
            entry, wanted = kc.kexts[bundle], set()
            self.assertEqual([n for n, e in kc.kexts.items() if bundle in e.get('OSBundleLibraries', {})], [])
            for personality in entry['IOKitPersonalities'].values():
                match = personality.get('IONameMatch', [])
                wanted |= {match} if isinstance(match, str) else set(match)
                wanted |= {str(personality.get('IOPropertyMatch', {}).get('compatible', ''))} - {''}
                self.assertTrue(wanted, bundle)
            self.assertFalse({w.encode() for w in wanted} & words, bundle)

    @unittest.skipUnless(DONOR.is_file(), 'research kernels absent')
    def test_donor_name_matches(self):
        from plusra1n.kc import KC
        d = KC(DONOR)
        personalities = d.kexts['com.apple.driver.AppleS8000']['IOKitPersonalities']
        self.assertEqual(personalities['AppleS8000IO']['IONameMatch'], 'arm-io,s8000')
        self.assertEqual(personalities['AppleS8000MemCacheController']['IONameMatch'], 'mcc,s8000')
        self.assertEqual(personalities['AppleS8000PlatformErrorHandler']['IONameMatch'], 'error-handler,s8000')
        self.assertEqual(d.kexts['com.apple.driver.AppleS8000PMGR']['IOKitPersonalities']['AppleS8000PMGR']['IONameMatch'],
                         'pmgr1,s8000')


@unittest.skipUnless(K17.is_file() and DONOR.is_file(), 'research kernels absent (k17.raw, k16-ipad6f.raw)')
class RealKernelTests(unittest.TestCase):
    """R1+R2 on the stock iOS 17.7.11 kernel after the A10-CPU, CTRR and A9-errata steps, as build_ios17_kernel runs it."""

    @classmethod
    def setUpClass(cls):
        from plusra1n.kc import KC
        from plusra1n.kernel_a10cpu import apply_a10_cpu
        from plusra1n.kernel_a9errata import apply_a9_errata
        from plusra1n.kernel_ctrr import apply_ctrr_disable
        target = ROOT / 'profiles/targets/n66ap-21H461'
        load = lambda name: json.loads((target / name).read_text())
        original = K17.read_bytes()
        cls.kc = KC(K17)
        cls.cpu, cls.ctrr, cls.errata_profile = load('a10-cpu.json'), load('ctrr-disable.json'), load('a9-errata.json')
        patched = apply_a10_cpu(original, cls.kc, cls.cpu, slice_offset=0, slice_size=len(original))
        patched = apply_ctrr_disable(patched, cls.kc, cls.ctrr)
        cls.errata = apply_a9_errata(patched, cls.kc, cls.errata_profile, original=original)
        cls.before = cls.errata.pop('patched')
        cls.temp = Path(tempfile.mkdtemp())
        cls.after, cls.receipt = rehost.apply_stages(cls.before, DONOR, profile(), cls.temp)
        (cls.temp / 'out.raw').write_bytes(cls.after)
        cls.result, cls.donor = KC(cls.temp / 'out.raw'), KC(DONOR)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.temp, ignore_errors=True)

    def test_donors_are_present_with_their_personalities(self):
        for name in ('com.apple.driver.AppleTwisterErrorHandler', 'com.apple.driver.AppleS8000',
                     'com.apple.driver.ApplePMGR', 'com.apple.driver.AppleS8000PMGR'):
            self.assertIn(name, self.result.kexts)
            self.assertEqual(self.result.kexts[name]['IOKitPersonalities'], self.donor.kexts[name]['IOKitPersonalities'])
            for library in self.result.kexts[name]['OSBundleLibraries']:
                self.assertIn(library, self.result.kexts)
        self.assertEqual(sorted(self.result.kexts['com.apple.driver.AppleS8000']['IOKitPersonalities']),
                         ['AppleARMCPUPerformanceArbiter', 'AppleS8000IO', 'AppleS8000MemCacheController',
                          'AppleS8000PerformanceController', 'AppleS8000PlatformErrorHandler'])

    def test_slots_are_gone_and_twins_untouched(self):
        for gone in ('com.apple.driver.ApplePencilDriver', 'com.apple.driver.AppleAOPAudio', 'com.apple.driver.AppleT8010PMGR'):
            self.assertNotIn(gone, self.result.kexts)
        self.assertEqual(len(self.result.kexts), len(self.kc.kexts))
        for twin in ('com.apple.driver.AppleHurricaneErrorHandler', 'com.apple.driver.AppleT8010', 'com.apple.AGXG9P'):
            self.assertEqual(self.result.kexts[twin], self.kc.kexts[twin])

    def test_agxg9p_is_untouched_and_idle(self):
        segments = lambda kc, data: b''.join(data[kc.offset(s['addr']):kc.offset(s['addr']) + s['size']]
                                             for s in self.kc.ksegments('com.apple.AGXG9P') if s['size'])
        self.assertEqual(segments(self.kc, self.after), segments(self.kc, self.before))
        self.assertEqual(self.receipt['checks']['idle com.apple.AGXG9P'], ['gpu,t8010'])
        stages = copy.deepcopy(profile()['stages'])
        stage({'stages': stages}, 'R2')['idle']['com.apple.AGXG9P']['name_match'] = ['gpu,s8000']
        with self.assertRaisesRegex(PortError, 'idle com.apple.AGXG9P personality'):
            rehost.check_result(self.result, stages, [s['id'] for s in stages], set(rehost.evicted_ranges(stages)))

    def test_r1_r2_outputs_are_pinned(self):
        # sha256 of the R1 and R2 outputs. R1: as built before the R3 engine options existed (commit 355f69b). R2: re-pinned
        # when it moved from the AGXG9P to the AppleAOPAudio allocation (GPU plan; it was e01ff202... in AGXG9P). A9-errata
        # sites added since 355f69b are restored to their original words first, so this pins the re-host alone.
        import struct
        later_errata = {'0xfffffff0072782bc', '0xfffffff0072782cc',     # zalloc_ro_mut const check (after 355f69b)
                        '0xfffffff00733c55c',                           # EL0 SIMD-trap tripwire
                        '0xfffffff0061fa1b8',                           # AppleEmbeddedUSB no-pmu branch (NB1 port)
                        '0xfffffff0065a22d4'}                           # OTG start: function-usb_500_100 lookup -> NULL
        base = bytearray(self.before)
        for site in self.errata_profile['patch']:
            if site['va'] in later_errata:
                struct.pack_into('<I', base, self.kc.offset(int(site['va'], 16)), int(site['expected'], 16))
        for r in self.errata_profile.get('rewrite', []):                # rewrite blocks are all after the pin
            for n, w in enumerate(r['expected']):
                struct.pack_into('<I', base, self.kc.offset(int(r['va'], 16) + 4 * n), int(w, 16))
        only = profile()
        only['stages'] = [s for s in only['stages'] if s['id'] in ('R1', 'R2')]
        work = Path(tempfile.mkdtemp())
        try:
            _, receipt = rehost.apply_stages(bytes(base), DONOR, only, work)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        self.assertEqual([s['output_raw_sha256'] for s in receipt['stages'][:2]],
                         ['e50a7316901886e801fb4acbcc7e77711ad6cecee8de1e1828fbaa94fbf35d55',
                          '1c8a5566f78dfa92c577842fe1b778bd4fc26477972302d1ab7c2fd584f1e10b'])

    def test_the_ios17_applepmgr_is_replaced_by_the_ios16_one(self):
        entry, donor = self.result.kexts['com.apple.driver.ApplePMGR'], self.donor.kexts['com.apple.driver.ApplePMGR']
        self.assertEqual(entry['IOKitPersonalities'], donor['IOKitPersonalities'])
        self.assertEqual(entry['_PrelinkExecutableLoadAddr'], self.kc.kexts['com.apple.driver.ApplePMGR']['_PrelinkExecutableLoadAddr'])
        sizes = {s['name']: s['size'] for s in self.result.ksegments('com.apple.driver.ApplePMGR')}
        self.assertEqual((sizes['__DATA'], sizes['__DATA_CONST']), (0x4e0, 0x71d0))       # the iOS 16 sizes

    def test_a10_pmgr_clpc_and_soctuner_can_never_load(self):
        for name in ('com.apple.driver.AppleT8010CLPC', 'com.apple.driver.AppleT8010SOCTuner'):
            entry = self.result.kexts[name]
            self.assertNotIn('IOKitPersonalities', entry)
            self.assertNotIn('OSBundleRequired', entry)
            self.assertEqual({k: v for k, v in entry.items() if k != 'IOKitPersonalities'},
                             {k: v for k, v in self.kc.kexts[name].items() if k != 'IOKitPersonalities'})
            self.assertFalse([n for n, e in self.result.kexts.items() if name in e.get('OSBundleLibraries', {})])
            for seg in self.kc.ksegments(name):                                    # their code and data are untouched
                if seg['size'] and seg['addr']:
                    self.assertEqual(self.result.read(seg['addr'], seg['size']), self.kc.read(seg['addr'], seg['size']))
        self.assertEqual(rehost.name_matchers(self.result, 'pmgr1,t8010'), [])

    def test_exactly_one_driver_matches_the_phone_pmgr_and_classes_are_defined_once(self):
        self.assertEqual(rehost.name_matchers(self.result, rehost.PHONE_PMGR),
                         [('com.apple.driver.AppleS8000PMGR', 'AppleS8000PMGR')])
        self.assertEqual(rehost.class_definers(self.result, 'ApplePMGRNub'), ['com.apple.driver.ApplePMGR'])
        self.assertEqual(rehost.class_definers(self.kc, 'ApplePMGRNub'), ['com.apple.driver.ApplePMGR'])
        self.assertEqual(rehost.class_definers(self.result, 'AppleS8000PMGR'), ['com.apple.driver.AppleS8000PMGR'])
        self.assertEqual(rehost.class_definers(self.result, 'AppleT8010PMGR'), [])
        self.assertEqual(self.receipt['checks']['pmgr1,s8000'], 'AppleS8000PMGR')

    def test_amfi_words_point_at_the_transplanted_nub(self):
        import struct
        r3a = next(s for s in self.receipt['stages'] if s['id'] == 'R3a')
        donor_segs = {s['name']: s for s in self.donor.ksegments('com.apple.driver.ApplePMGR')}

        def placed(va):
            name = next(n for n, s in donor_segs.items() if s['addr'] <= va < s['addr'] + s['size'])
            return int(r3a['destination'][name]['addr'], 16) + va - donor_segs[name]['addr']
        word = lambda kc, va: struct.unpack('<Q', kc.read(va, 8))[0]
        for va, (old, target) in {0xfffffff006d0a1c8: (0xfffffff005ae0adc, 0xfffffff005a45734),
                                  0xfffffff006d0a1d0: (0xfffffff005adf0ec, 0xfffffff005a43dbc),
                                  0xfffffff006d0a1d8: (0xfffffff006cf7898, 0xfffffff006d105f8)}.items():
            self.assertEqual(word(self.kc, va), old)
            self.assertEqual(word(self.result, va), placed(target))
        # the forwarders (ldr x0,[x0,#0x88]; cbz; ldr x8,[x0]; ldr x1/x2,[x8,#slot]; br) arrive byte for byte
        for target in (0xfffffff005a45734, 0xfffffff005a43dbc):
            self.assertEqual(self.result.read(placed(target), 20), self.donor.read(target, 20))
        # the vtable header points at the transplanted ApplePMGRNub metaclass (its own pointer, relocated)
        self.assertEqual(word(self.result, placed(0xfffffff006d105f8)), placed(word(self.donor, 0xfffffff006d105f8)))
        # nothing else of AMFI changed
        for seg in self.kc.ksegments('com.apple.driver.AppleMobileFileIntegrity'):
            if seg['size'] and seg['addr']:
                a, b = bytearray(self.kc.read(seg['addr'], seg['size'])), bytearray(self.result.read(seg['addr'], seg['size']))
                for va in (0xfffffff006d0a1c8, 0xfffffff006d0a1d0, 0xfffffff006d0a1d8):   # R3a rebind words (8 bytes)
                    if seg['addr'] <= va < seg['addr'] + seg['size']:
                        a[va - seg['addr']:va - seg['addr'] + 8] = b[va - seg['addr']:va - seg['addr'] + 8]
                for va, length in ((0xfffffff005b6eb64, 4),                                 # a9-errata launch-constraint word
                                   (0xfffffff005b71f70, 20),                                 # a9-errata AMFI no-CMS rewrite
                                   (0xfffffff005b65fb4, 16),                                # a9-errata platform-bit cave
                                   (0xfffffff005b72cc8, 4),                                  # a9-errata final-gate platform edit
                                   (0xfffffff005b47068, 28)):                                # a9-errata final-gate platform cave
                    if seg['addr'] <= va < seg['addr'] + seg['size']:
                        a[va - seg['addr']:va - seg['addr'] + length] = b[va - seg['addr']:va - seg['addr'] + length]
                self.assertEqual(a, b)
        self.assertEqual(self.result.kexts['com.apple.driver.AppleMobileFileIntegrity'],
                         self.kc.kexts['com.apple.driver.AppleMobileFileIntegrity'])

    def test_no_other_pointer_into_the_replaced_applepmgr(self):
        r3a = stage(profile(), 'R3a')
        exempt = {'com.apple.driver.AppleT8010CLPC', 'com.apple.driver.AppleT8010SOCTuner',
                  'com.apple.driver.AppleS8000PMGR'}
        self.assertEqual(rehost.check_slot_pointers(self.result, r3a, exempt), 3 + 12 + 21 + 80)
        with self.assertRaisesRegex(PortError, 'still points into'):
            rehost.check_slot_pointers(self.result, r3a, exempt - {'com.apple.driver.AppleT8010CLPC'})

    def test_cpu_ctrr_and_errata_words_are_unchanged(self):
        spans = rehost.patched_spans(self.cpu, self.ctrr, self.errata_profile, self.errata)
        self.assertEqual(rehost.require_unchanged(self.before, self.after, self.kc, spans), 1053 + 22 + len(
            self.errata_profile['nop']) + len(self.errata_profile['patch']) + 3)
        self.assertIn((0xfffffff005b55010, 4), spans)                                  # AppleImage4 errata site
        self.assertNotEqual(self.after, self.before)

    def test_result_is_still_a_kernelcache_with_the_same_outer_layout(self):
        self.assertEqual(self.result.segments, self.kc.segments)
        self.assertEqual(len(self.after), len(self.before))
        self.assertEqual([s['id'] for s in self.receipt['stages']], ['R1', 'R2', 'R3a', 'R3b'])
        self.assertEqual([s['private_bindings'] for s in self.receipt['stages']], [6, 96, 14, 83])
        r3a = self.receipt['stages'][2]
        self.assertEqual(r3a['stale_evicted_pointers'], {'com.apple.driver.AppleT8010PMGR': 86,
                                                         'com.apple.driver.AppleT8010CLPC': 12,
                                                         'com.apple.driver.AppleT8010SOCTuner': 21})
        self.assertEqual(len(r3a['rebound_dependent_words']), 3)

    def test_profile_matches_its_derivation(self):
        sys.path.insert(0, str(ROOT / 'tools'))
        import derive_rehost_bindings
        p = profile()
        fresh = copy.deepcopy(p)
        seeds = json.loads((ROOT / 'docs/research/ios17/rehost/core-private-17.json').read_text())['mapped']
        unresolved = derive_rehost_bindings.derive(self.donor, self.kc, {int(a, 16): int(b, 16) for a, b in seeds.items()},
                                                   fresh)
        self.assertEqual(unresolved, {'R1': [], 'R2': [], 'R3a': [], 'R3b': []})
        self.assertEqual(fresh, p)

    def r3_variant(self, edit):
        p = profile()
        edit(p)
        temp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, temp, True)
        return rehost.apply_stages(self.before, DONOR, p, temp)

    def test_a_dependent_pointer_neither_rebound_nor_evicted_stops_the_build(self):
        with self.assertRaisesRegex(PortError, 'External pointer into Orion|dependent bundle'):
            self.r3_variant(lambda p: stage(p, 'R3a')['rebind'].pop('0xfffffff006d0a1d8'))
        with self.assertRaisesRegex(PortError, 'External pointer into Orion|dependent bundle'):
            self.r3_variant(lambda p: stage(p, 'R3a')['evict'].pop('com.apple.driver.AppleT8010CLPC'))

    def test_a_moved_rebind_word_or_wrong_stale_count_stops_the_build(self):
        with self.assertRaisesRegex(PortError, 'Rebind word changed'):
            self.r3_variant(lambda p: stage(p, 'R3a')['rebind']['0xfffffff006d0a1c8'].update(old='0xfffffff005ae0ae0'))
        with self.assertRaisesRegex(PortError, 'pointers into'):
            self.r3_variant(lambda p: stage(p, 'R3a')['evict']['com.apple.driver.AppleT8010CLPC'].update(stale_pointers=11))

    def test_r3b_without_r3a_stops_the_build(self):
        with self.assertRaisesRegex(PortError, 'needs stage R3a'):
            self.r3_variant(lambda p: stage(p, 'R3a').update(enabled=False))

    def test_r3a_alone_leaves_the_phone_pmgr_unmatched(self):
        # bisect mode: the iOS 16 ApplePMGR only as AMFI's library, no PMGR driver for pmgr1,s8000, A10 PMGR evicted
        out, receipt = self.r3_variant(lambda p: stage(p, 'R3b').update(enabled=False))
        path = self.temp / 'r3a-only.raw'
        path.write_bytes(out)
        from plusra1n.kc import KC
        kc = KC(path)
        self.assertEqual(rehost.name_matchers(kc, rehost.PHONE_PMGR), [])
        self.assertEqual(rehost.name_matchers(kc, rehost.A10_PMGR), [])
        self.assertNotIn('IOKitPersonalities', kc.kexts['com.apple.driver.AppleT8010PMGR'])
        self.assertEqual(receipt['stages'][3], {'id': 'R3b', 'enabled': False})

    def test_an_unresolved_binding_stops_the_build(self):
        p = profile()
        stage(p, 'R1')['bindings'].pop('0xfffffff007a05c68')
        with tempfile.TemporaryDirectory() as temp, self.assertRaisesRegex(PortError, 'no binding'):
            rehost.apply_stages(self.before, DONOR, p, Path(temp))

    def test_a_stale_binding_stops_the_build(self):
        p = profile()
        stage(p, 'R1')['bindings']['0xfffffff0059c3a9c'] = {'target': '0xfffffff005a54a18', 'why': 'used only by R2'}
        with tempfile.TemporaryDirectory() as temp, self.assertRaisesRegex(PortError, 'not used'):
            rehost.apply_stages(self.before, DONOR, p, Path(temp))

    def test_r2_without_r1_stops_the_build(self):
        p = profile()
        stage(p, 'R1')['enabled'] = False
        with tempfile.TemporaryDirectory() as temp, self.assertRaisesRegex(PortError, 'AppleTwisterErrorHandler|needs stage R1'):
            rehost.apply_stages(self.before, DONOR, p, Path(temp))

    def test_registration_only_drops_the_personalities(self):
        p = profile()
        stage(p, 'R2')['keep_personalities'] = False
        with tempfile.TemporaryDirectory() as temp:
            out, _ = rehost.apply_stages(self.before, DONOR, p, Path(temp))
            (Path(temp) / 'r.raw').write_bytes(out)
            from plusra1n.kc import KC
            entry = KC(Path(temp) / 'r.raw').kexts['com.apple.driver.AppleS8000']
        self.assertNotIn('IOKitPersonalities', entry)

    def test_the_default_engine_still_demands_the_chain_marker(self):
        from plusra1n.kernel_transplant import apply
        with tempfile.TemporaryDirectory() as temp, self.assertRaisesRegex(PortError, 'AG1 version marker differs'):
            apply(K17, DONOR, Path(temp), 'com.apple.driver.ApplePencilDriver',
                  'com.apple.driver.AppleTwisterErrorHandler', b'\x1b[33mAG1:%.128s\x1b[0m\n\0',
                  private_bindings={int(k, 16): int(r['target'], 16)
                                    for k, r in stage(profile(), 'R1')['bindings'].items()})

    def test_the_wrong_donor_is_refused(self):
        if not WRONG_DONOR.is_file():
            self.skipTest('k15-iphone.raw absent')
        with tempfile.TemporaryDirectory() as temp, self.assertRaisesRegex(PortError, 'not the pinned'):
            rehost.apply_stages(self.before, WRONG_DONOR, profile(), Path(temp))


if __name__ == '__main__':
    unittest.main()


class IndirectLandingTests(unittest.TestCase):
    def test_jump_table_entry_landing_on_an_add_is_found(self):
        import struct
        from plusra1n.kernel_transplant import indirect_landings
        start = 0x10000
        # cmp w8,#1 ; b.hi +0x20 ; adrp x11,page ; add x11,x11,#0x100 ; adr x9,L(=pc+0x14) ; ldrb w10,[x11,x8] ;
        # add x9,x9,x10,lsl#2 ; br x9 ; L: nop ; adrp x0,page ; add x0,x0,#8 ; ret
        words = [0x7100051f, 0x54000108, 0x9000000b, 0x9104016b, 0x10000089, 0x3868696a, 0x8b0a0929, 0xd61f0120,
                 0xd503201f, 0x90000000, 0x91002000, 0xd65f03c0]
        raw = b''.join(struct.pack('<I', w) for w in words)
        table = {0x10100: bytes([0, 2])}          # entries: L+0 (nop) and L+8 (the ADD of the ADRP/ADD pair)
        read = lambda va, n: (table[va] + bytes(n))[:n]
        landings = indirect_landings(raw, start, read)
        self.assertIn(start + 0x20, landings)     # L
        self.assertIn(start + 0x28, landings)     # the ADD: this pair must not be folded

    def test_code_pointers_inside_the_code_are_landings(self):
        from plusra1n.kernel_transplant import indirect_landings
        raw = bytes(16)
        self.assertEqual(indirect_landings(raw, 0x1000, lambda va, n: bytes(n), [0x1008, 0x9000]), {0x1008})


class AdrpLdstFoldTests(unittest.TestCase):
    # x8 = register 8. Every sequence starts with `adrp x8, page` at 0x1000.
    ADRP = 0x90000008

    def fold(self, *words, landing=()):
        import struct
        from plusra1n.kernel_transplant import adrp_ldst_fold
        raw = struct.pack(f'<{len(words) + 1}I', self.ADRP, *words)
        return adrp_ldst_fold(raw, 0, set(landing), 0x1000)

    def test_decoder_scales(self):
        from plusra1n.kernel_transplant import ldst_unsigned
        self.assertEqual(ldst_unsigned(0xf9400508), (8, 8, 3, 'load'))      # ldr  x8, [x8, #8]
        self.assertEqual(ldst_unsigned(0xb9400509), (9, 8, 2, 'load'))      # ldr  w9, [x8, #4]
        self.assertEqual(ldst_unsigned(0x39400509), (9, 8, 0, 'load'))      # ldrb w9, [x8, #1]
        self.assertEqual(ldst_unsigned(0x79800509), (9, 8, 1, 'load'))      # ldrsh x9, [x8, #2]
        self.assertEqual(ldst_unsigned(0xf9000509), (9, 8, 3, 'store'))     # str  x9, [x8, #8]
        self.assertEqual(ldst_unsigned(0x3dc00500), (0, 8, 4, 'fp'))        # ldr  q0, [x8, #0x10]
        self.assertEqual(ldst_unsigned(0xfd400500), (0, 8, 3, 'fp'))        # ldr  d0, [x8, #8]
        self.assertEqual(ldst_unsigned(0xf9800500), (0, 8, 3, 'prfm'))      # prfm pldl1keep, [x8, #8]
        self.assertIsNone(ldst_unsigned(0xb9c00509))                        # ldrsw with size 2 opc 3: unallocated
        self.assertIsNone(ldst_unsigned(0xf8408509))                        # ldr x9, [x8], #8 (post-index)
        self.assertIsNone(ldst_unsigned(0x91000508))                        # add

    def test_a_load_into_the_adrp_register_folds(self):
        self.assertEqual(self.fold(0xf9400508), 3)                          # ldr x8, [x8, #8]
        self.assertEqual(self.fold(0xb9400508), 2)                          # ldr w8, [x8, #4]

    def test_a_landing_on_the_load_keeps_the_veneer(self):
        self.assertIsNone(self.fold(0xf9400508, landing={0x1004}))
        self.assertEqual(self.fold(0xf9400508, landing={0x1000, 0x1008}), 3)

    def test_other_bases_and_non_ldst_do_not_fold(self):
        self.assertIsNone(self.fold(0xf9400529))                            # ldr x9, [x9, #8]
        self.assertIsNone(self.fold(0xf8408508))                            # ldr x8, [x8], #8
        self.assertIsNone(self.fold())                                      # adrp is the last word

    def test_a_store_of_the_page_itself_never_folds(self):
        self.assertIsNone(self.fold(0xf9000508, 0xd2800008))                # str x8, [x8, #8]; mov x8, #0

    def test_other_destinations_need_the_register_proven_dead(self):
        ldr_x9 = 0xf9400509                                                 # ldr x9, [x8, #8]
        self.assertEqual(self.fold(ldr_x9, 0xd2800008), 3)                  # mov x8, #0 kills x8
        self.assertEqual(self.fold(ldr_x9, 0xaa0903e0, 0x90000008), 3)      # mov x0, x9 ; adrp x8 kills
        self.assertEqual(self.fold(ldr_x9, 0xb9400148), 3)                  # ldr w8, [x10] kills (zero-extends)
        self.assertEqual(self.fold(0xf9000509, 0x52800028), 3)              # str x9 ; mov w8, #1 kills
        self.assertIsNone(self.fold(ldr_x9, 0xf940050a))                    # ldr x10, [x8, #8]: page reused
        self.assertIsNone(self.fold(ldr_x9, 0x91002108))                    # add x8, x8, #8 reads x8
        self.assertIsNone(self.fold(ldr_x9, 0xf2800028))                    # movk x8: reads x8
        self.assertIsNone(self.fold(ldr_x9, 0xd65f03c0))                    # ret before any kill
        self.assertIsNone(self.fold(ldr_x9, 0x94000004, 0xd2800008))        # bl before the kill
        self.assertIsNone(self.fold(ldr_x9, 0xd503201f, 0xd2800008))        # even a hint stops the proof
        self.assertIsNone(self.fold(ldr_x9))                                # end of code: unproven
        self.assertIsNone(self.fold(ldr_x9, *([0xd2800009] * 40), 0xd2800008))   # beyond the 32-word window

    def test_an_unrelated_register_in_any_field_stops_the_proof_conservatively(self):
        self.assertIsNone(self.fold(0xf9400509, 0x8b080120, 0xd2800008))    # add x0, x9, x8 reads x8
        self.assertEqual(self.fold(0xf9400509, 0x8b0a0120, 0xd2800008), 3)  # add x0, x9, x10 does not

    def test_the_final_address_is_rescaled_and_misaligned_finals_keep_the_veneer(self):
        from plusra1n.kernel_transplant import ldst_fold_final
        # ldr x9, [x8, #0xff8] with the page moved to 0x5010: final 0x6008 -> adrp 0x6000, ldr x9, [x8, #8]
        self.assertEqual(ldst_fold_final(0x5010, 0xf947fd09, 3), (0x6008, 0x6000, 0xf9400509))
        # ldr q0, [x8, #0x10] with the page at 0x5020: 0x5030 is 16-byte aligned
        self.assertEqual(ldst_fold_final(0x5020, 0x3dc00500, 4), (0x5030, 0x5000, 0x3dc00d00))
        self.assertIsNone(ldst_fold_final(0x5004, 0xf9400509, 3))           # 0x500c not 8-aligned
        self.assertIsNone(ldst_fold_final(0x5008, 0x3dc00500, 4))           # 0x5018 not 16-aligned
        self.assertEqual(ldst_fold_final(0x5001, 0x39400509, 0)[0], 0x5002)  # bytes always fold


class EvictedPersonalityTests(unittest.TestCase):
    def test_a_personality_that_would_start_an_evicted_kext_is_refused(self):
        from unittest import mock

        class FakeKC:
            def __init__(self, personalities):
                self.kexts = {'com.apple.driver.AppleT8010PMGR': {},
                              'com.apple.other': {'IOKitPersonalities': personalities}}
        evicted = {'com.apple.driver.AppleT8010PMGR'}
        by_id = FakeKC({'x': {'CFBundleIdentifier': 'com.apple.driver.AppleT8010PMGR', 'IOClass': 'Y'}})
        with self.assertRaisesRegex(PortError, 'names the evicted'):
            rehost.check_result(by_id, [], [], evicted)
        by_class = FakeKC({'x': {'CFBundleIdentifier': 'com.apple.other', 'IOClass': 'AppleT8010PMGR'}})
        with mock.patch.object(rehost, 'class_definers', return_value=['com.apple.driver.AppleT8010PMGR']):
            with self.assertRaisesRegex(PortError, 'a class an evicted kext defines'):
                rehost.check_result(by_class, [], [], evicted)
