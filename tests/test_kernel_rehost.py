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
        self.assertEqual(list(inspect.signature(apply).parameters)[-5:],
                         ['version_marker', 'same_bundle', 'rebind_words', 'evict', 'fold_adrp_add'])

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

    def test_opt_out_refuses_markers(self):
        from plusra1n.kernel_transplant import apply
        with self.assertRaisesRegex(PortError, 'Markers given'):
            apply('/nonexistent', '/nonexistent', Path('.'), 'a', 'b', b'marker', version_marker=False)

    def test_only_the_rehost_opts_out(self):
        users = sorted(p.name for p in (ROOT / 'src/plusra1n').glob('*.py') if 'version_marker' in p.read_text())
        self.assertEqual(users, ['kernel_rehost.py', 'kernel_transplant.py'])
        self.assertIn('version_marker=False', (ROOT / 'src/plusra1n/kernel_rehost.py').read_text())


class ProfileTests(unittest.TestCase):
    def test_both_boards_are_equal(self):
        self.assertEqual(*(profile(board) for board in BOARDS))

    def test_stages_are_r1_twister_then_r2_s8000(self):
        p = profile()
        rehost.validate_profile(p)
        self.assertEqual([(s['id'], s['donor'], s['slot']) for s in p['stages']],
                         [('R1', 'com.apple.driver.AppleTwisterErrorHandler', 'com.apple.driver.ApplePencilDriver'),
                          ('R2', 'com.apple.driver.AppleS8000', 'com.apple.AGXG9P')])
        self.assertTrue(all(isinstance(s['enabled'], bool) for s in p['stages']))
        self.assertIs(stage(p, 'R2')['keep_personalities'], True)
        self.assertEqual(len(stage(p, 'R1')['bindings']), 6)
        self.assertEqual(len(stage(p, 'R2')['bindings']), 96)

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
                self.assertNotIn(int(key, 16), rehost.KNOWN_CORRECTIONS)
                if 'target' in row:
                    self.assertNotIn(int(row['target'], 16), wrong | set(rehost.KNOWN_CORRECTIONS.values()))
                    self.assertTrue(row['why'].startswith('AppleARMPlatform'), key)    # R1/R2 only reach AppleARMPlatform

    def test_no_binding_points_into_an_evicted_slot(self):
        p = profile()
        ranges = [(int(a, 16), int(b, 16)) for s in p['stages'] for a, b in s['slot_segments'].values()]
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


class DevicetreeTests(unittest.TestCase):
    def test_aliases_are_disabled_with_a_reason_on_both_boards(self):
        for board in BOARDS:
            spec = json.loads((ROOT / 'profiles/targets' / board / 'devicetree-patches.json').read_text())
            self.assertEqual({p['id']: p['enabled'] for p in spec['patches']},
                             {'DT17-1_arm_io_t8010': False, 'DT17-2_pmgr_bring_up': False})
            self.assertTrue(all('re-host' in p['disabled_because'] for p in spec['patches']))
            rehost.check_devicetree(spec)

    def test_an_enabled_t8010_alias_is_refused(self):
        spec = json.loads((ROOT / 'profiles/targets/n66ap-21H461/devicetree-patches.json').read_text())
        spec['patches'][0]['enabled'] = True
        with self.assertRaisesRegex(PortError, 'DT17-1'):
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
        for name in ('com.apple.driver.AppleTwisterErrorHandler', 'com.apple.driver.AppleS8000'):
            self.assertIn(name, self.result.kexts)
            self.assertEqual(self.result.kexts[name]['IOKitPersonalities'], self.donor.kexts[name]['IOKitPersonalities'])
            for library in self.result.kexts[name]['OSBundleLibraries']:
                self.assertIn(library, self.result.kexts)
        self.assertEqual(sorted(self.result.kexts['com.apple.driver.AppleS8000']['IOKitPersonalities']),
                         ['AppleARMCPUPerformanceArbiter', 'AppleS8000IO', 'AppleS8000MemCacheController',
                          'AppleS8000PerformanceController', 'AppleS8000PlatformErrorHandler'])

    def test_slots_are_gone_and_twins_untouched(self):
        self.assertNotIn('com.apple.driver.ApplePencilDriver', self.result.kexts)
        self.assertNotIn('com.apple.AGXG9P', self.result.kexts)
        self.assertEqual(len(self.result.kexts), len(self.kc.kexts))
        for twin in ('com.apple.driver.AppleHurricaneErrorHandler', 'com.apple.driver.AppleT8010'):
            self.assertEqual(self.result.kexts[twin], self.kc.kexts[twin])

    def test_r1_r2_output_is_byte_identical_to_before_r3(self):
        # sha256 of the R1 and R2 outputs as built before the R3 engine options existed (commit 355f69b)
        self.assertEqual([s['output_raw_sha256'] for s in self.receipt['stages'][:2]],
                         ['e50a7316901886e801fb4acbcc7e77711ad6cecee8de1e1828fbaa94fbf35d55',
                          'e01ff2023d7ab6e33900093a5cedd822295535606cba58e511e5c9872921bc09'])

    def test_cpu_ctrr_and_errata_words_are_unchanged(self):
        spans = rehost.patched_spans(self.cpu, self.ctrr, self.errata_profile, self.errata)
        self.assertEqual(rehost.require_unchanged(self.before, self.after, self.kc, spans), 1053 + 22 + len(
            self.errata_profile['nop']) + len(self.errata_profile['patch']) + 3)
        self.assertIn((0xfffffff005b55010, 4), spans)                                  # AppleImage4 errata site
        self.assertNotEqual(self.after, self.before)

    def test_result_is_still_a_kernelcache_with_the_same_outer_layout(self):
        self.assertEqual(self.result.segments, self.kc.segments)
        self.assertEqual(len(self.after), len(self.before))
        self.assertEqual([s['id'] for s in self.receipt['stages']], ['R1', 'R2'])
        self.assertEqual([s['private_bindings'] for s in self.receipt['stages']], [6, 96])

    def test_profile_matches_its_derivation(self):
        sys.path.insert(0, str(ROOT / 'tools'))
        import derive_rehost_bindings
        p = profile()
        fresh = copy.deepcopy(p)
        seeds = json.loads((ROOT / 'docs/research/ios17/rehost/core-private-17.json').read_text())['mapped']
        unresolved = derive_rehost_bindings.derive(self.donor, self.kc, {int(a, 16): int(b, 16) for a, b in seeds.items()},
                                                   fresh)
        self.assertEqual(unresolved, {'R1': [], 'R2': []})
        self.assertEqual(fresh, p)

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
