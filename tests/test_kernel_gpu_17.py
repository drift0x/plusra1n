import copy
import hashlib
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from plusra1n.core import PortError

ROOT = Path(__file__).resolve().parents[1]
RESEARCH = Path.home() / 'Developer/plusra1n-research/ios17'
# The GPU stage input: the PCIe e2 output of the current chain (R2 in AppleAOPAudio), thin raw fe153824...
KC_IN = RESEARCH / '2026-12-05-gpu/kgpu-in.raw'
KC_P5_OLD = RESEARCH / '2026-12-05-pcie-study/k743602c2.raw'      # the earlier P5 kernel: R2 still in AGXG9P
DONOR = RESEARCH / 'k16-ipad6f.raw'
PROFILE = ROOT / 'profiles/targets/n66ap-21H461/gpu-rehost.json'
IOGPU, G5P, G9P = 'com.apple.iokit.IOGPUFamily', 'com.apple.AGXG5P', 'com.apple.AGXG9P'


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.spec = json.loads(PROFILE.read_text())

    def test_profile_validates_as_a_rehost_profile(self):
        from plusra1n.kernel_rehost import validate_profile
        stages = validate_profile(self.spec)
        self.assertEqual([(s['id'], s['donor'].rsplit('.', 1)[-1], s['slot'].rsplit('.', 1)[-1]) for s in stages],
                         [('G1', 'IOGPUFamily', 'IOGPUFamily'), ('G2', 'AGXG5P', 'AGXG9P'),
                          ('G3', 'AGXFirmwareKextG5P', 'AGXFirmwareKextG9PRTBuddy')])
        self.assertEqual([len(s['bindings']) for s in stages], [45, 325, 0])

    def test_g1_replaces_iogpufamily_in_place_and_evicts_only_agxg9p(self):
        g1 = self.spec['stages'][0]
        self.assertTrue(g1['same_bundle'] and g1['fold_adrp_add'] and g1['fold_adrp_ldst'])
        self.assertEqual(g1['rebind'], {})
        self.assertEqual(list(g1['evict']), [G9P])
        self.assertEqual(g1['evict'][G9P]['stale_pointers'], 613)

    def test_agxg5p_reaches_iogpufamily_only_through_g1(self):
        g2 = self.spec['stages'][1]
        from_g1 = [row for row in g2['bindings'].values() if row.get('stage') == 'G1']
        self.assertEqual(len(from_g1), 309)
        self.assertEqual(sum('target' in row for row in g2['bindings'].values()), 16)

    def test_the_iosurface_conflict_and_the_unmapped_targets_are_resolved_with_evidence(self):
        g1, g2 = self.spec['stages'][0]['bindings'], self.spec['stages'][1]['bindings']
        # 0x...be9480's callee maps to 0x...b92970, the callee of 0x...ba43f0; 0x...ba4428 is a new iOS 17 twin
        self.assertEqual(g1['0xfffffff005be9480']['target'], '0xfffffff005ba43f0')
        self.assertNotIn('0xfffffff005ba4428', json.dumps(self.spec['stages']))
        self.assertEqual(g2['0xfffffff005bd5da8']['target'], '0xfffffff005b901fc')
        self.assertEqual(g2['0xfffffff005bdba48']['target'], '0xfffffff005b95f08')
        self.assertIn('call sites', g1['0xfffffff005be3410']['why'])
        for stage in self.spec['stages']:
            for row in stage['bindings'].values():
                self.assertGreater(len(row['why']), 20)

    def test_g3_lists_the_fairplay_data_word_that_decodes_into_the_firmware_slot(self):
        g3 = self.spec['stages'][2]
        self.assertEqual({va: row['kext'] for va, row in g3['non_instruction_words'].items()},
                         {'0xfffffff00631475c': 'com.apple.driver.FairPlayIOKit'})

    def test_gates_pin_every_kext_the_bindings_reach_and_the_replaced_ones(self):
        self.assertEqual(sorted(self.spec['checks']['kext_sha256']), [
            'com.apple.AGXFirmwareKextG9PRTBuddy', G9P, 'com.apple.driver.AppleARMPlatform',
            'com.apple.driver.AppleMobileFileIntegrity', 'com.apple.iokit.CoreAnalyticsFamily', IOGPU,
            'com.apple.iokit.IOSurface', 'com.apple.kec.Libm'])
        self.assertEqual(self.spec['checks']['name_match'], {'gpu,s8000': [[G5P, 'AGXG5P_C0']], 'gpu,t8010': []})

    def test_build_requires_the_pcie_kernel_and_is_opt_in(self):
        import inspect
        from plusra1n.kernel_ios17 import build_ios17_kernel
        self.assertIs(inspect.signature(build_ios17_kernel).parameters['gpu'].default, False)
        src = (ROOT / 'src/plusra1n/kernel_ios17.py').read_text()
        self.assertIn("require(pcie in ('e2', 'e3'), '--gpu is profiled on the PCIe e2 kernel", src)
        self.assertLess(src.index('apply_pcie_17(project'), src.index('apply_gpu_17(project'))
        self.assertLess(src.index('apply_gpu_17(project'), src.index('apply_fb_ladder(patched'))
        self.assertIn("gpu=args.gpu", (ROOT / 'src/plusra1n/cli.py').read_text())

    def test_the_tsmc_target_does_not_carry_the_gpu_profile(self):
        self.assertFalse((ROOT / 'profiles/targets/n66map-21H461/gpu-rehost.json').exists())
        self.assertIn("'gpu-rehost.json'", (ROOT / 'tools/derive_tsmc_target.py').read_text())


@unittest.skipUnless(KC_IN.is_file() and DONOR.is_file(), 'GPU stage input or the 16.7.16 iPad donor not present on this Mac')
class BuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from plusra1n.kc import KC
        cls.kc, cls.donor = KC(KC_IN), KC(DONOR)
        cls.spec = json.loads(PROFILE.read_text())
        cls.data = KC_IN.read_bytes()

    def test_the_input_is_the_pinned_pcie_kernel(self):
        self.assertEqual(hashlib.sha256(self.data).hexdigest(), self.spec['input_raw_sha256'])

    def test_gates_pass_on_the_stage_input(self):
        from plusra1n.kernel_gpu_17 import gates
        self.assertEqual(gates(self.kc, self.spec), {'kexts': 8})

    def test_a_changed_dependency_is_refused(self):
        from plusra1n.kernel_gpu_17 import gates
        bad = copy.deepcopy(self.spec)
        bad['checks']['kext_sha256']['com.apple.iokit.IOSurface'] = '0' * 64
        with self.assertRaisesRegex(PortError, 'IOSurface is not the code'):
            gates(self.kc, bad)

    @unittest.skipUnless(KC_P5_OLD.is_file(), 'earlier P5 kernel not present')
    def test_a_kernel_with_r2_still_in_agxg9p_is_refused(self):
        from plusra1n.kc import KC
        from plusra1n.kernel_gpu_17 import gates
        with self.assertRaisesRegex(PortError, 'R2 AppleS8000 still lives in its allocation'):
            gates(KC(KC_P5_OLD), self.spec)

    def test_the_ios17_gpu_stack_fails_the_result_checks(self):
        from plusra1n.kernel_gpu_17 import check_result
        with self.assertRaisesRegex(PortError, 'AGXAcceleratorG9P_A0'):
            check_result(self.kc, self.spec)

    def test_profile_matches_its_derivation(self):
        sys.path.insert(0, str(ROOT / 'tools'))
        import derive_rehost_bindings
        fresh = copy.deepcopy(self.spec)
        seeds = {int(a, 16): int(b, 16) for a, b in self.spec['seeds']['mapped'].items()}
        unresolved = derive_rehost_bindings.derive(self.donor, self.kc, seeds, fresh)
        self.assertEqual(unresolved, {'G1': [], 'G2': [], 'G3': []})
        self.assertEqual(fresh, self.spec)
        # the third pass is opt-in: without it the call-site/order evidence is not used
        plain = copy.deepcopy(self.spec)
        plain['stages'][0].pop('order_evidence')
        self.assertEqual(derive_rehost_bindings.derive(self.donor, self.kc, seeds, plain)['G1'], [0xfffffff005be3410])

    def test_stages_build_and_pass_every_check(self):
        from plusra1n import kernel_rehost
        from plusra1n.core import Project
        from plusra1n.kernel_gpu_17 import apply_gpu_17
        temp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, temp, True)
        saved = kernel_rehost.donor_path
        kernel_rehost.donor_path = lambda project, explicit=None: DONOR
        try:
            out, record = apply_gpu_17(Project(ROOT, 'n66ap-21H461'), self.data, temp)
        finally:
            kernel_rehost.donor_path = saved
        self.assertEqual(hashlib.sha256(out).hexdigest(),
                         'f05662020fd6785ac26b0c462e2f36e02a2e988928e737edcddb45fe1ed8aa81')
        self.assertEqual(record['kalloc_walk_kexts'], 214)
        self.assertEqual(record['unique_classes'], 6)
        self.assertEqual(record['name_match'], {'gpu,s8000': [[G5P, 'AGXG5P_C0']], 'gpu,t8010': []})
        stages = record['receipt']['stages']
        self.assertEqual([s['private_bindings'] for s in stages], [45, 325, 0])
        self.assertEqual(stages[0]['stale_evicted_pointers'], {G9P: 613})
        self.assertEqual(record['receipt']['checks']['gpu,s8000'], 'AGXG5P_C0')
        self.assertEqual(sorted(temp.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
