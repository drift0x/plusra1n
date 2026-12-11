"""iOS 17 acmprobe (78-baseband-plan.md section 15): read-only ACM questions to the SEP, run by `ios17-test acm-probe`."""
import plistlib
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / 'tools/ios17-tests/acmprobe'


class SourceSafetyTests(unittest.TestCase):
    def setUp(self):
        self.src = (TOOL / 'acmprobe.c').read_text()
        self.code = re.sub(r'/\*.*?\*/', '', self.src, flags=re.S)

    def test_only_the_four_reviewed_acm_calls(self):
        looked_up = set(re.findall(r'dlsym\(la, "([A-Za-z]+)"\)', self.code))
        self.assertEqual(looked_up, {'ACMPing', 'ACMGetEnvironmentVariable', 'ACMContextCreate', 'ACMContextDelete'})
        for forbidden in ('Set', 'KernelControl', 'TRM', 'SEPControl', 'Credential', 'Publish', 'Unlock', 'dlsym(RTLD'):
            self.assertNotIn(forbidden, self.code, forbidden)

    def test_a_created_context_is_deleted_at_once(self):
        create = self.code.index('create(&ctx)')
        self.assertIn('if (rc == 0 && ctx && delete_ctx) printf("ACMContextDelete=%d\\n", delete_ctx(ctx, 1));',
                      self.code[create:create + 300])
        self.assertEqual(self.code.count('create(&ctx)'), 1)

    def test_reads_only_variables_0_to_47(self):
        self.assertIn('for (uint32_t var = 0; var < 48; var++)', self.code)

    def test_entitlements_are_exactly_the_reviewed_four(self):
        ents = plistlib.loads((TOOL / 'acmprobe-entitlements.plist').read_bytes())
        self.assertEqual(ents, {'platform-application': True, 'com.apple.private.security.container-required': False,
                                'com.apple.private.applecredentialmanager.allow': True,
                                'com.apple.security.iokit-user-client-class': ['AppleCredentialManagerUserClient']})


class WiringTests(unittest.TestCase):
    def test_cli_and_runner(self):
        cli = (ROOT / 'src/plusra1n/cli.py').read_text()
        self.assertIn("'sep-check', 'acm-probe'])", cli)
        self.assertIn("t.acm_probe(project, port=args.port if args.port != 2222 else 2224)", cli)
        src = (ROOT / 'src/plusra1n/ios17_tests.py').read_text()
        body = src[src.index('def acm_probe('):src.index('# ----', src.index('def acm_probe('))]
        self.assertIn('remote_port=LAUNCHD_SSH', body)
        self.assertIn("'/private/var is not the RAM tmpfs on this boot; refusing to copy anything.'", body)
        self.assertIn('phone.remote_sha256(ACMPROBE_COPY) == sha256(probe)', body)
        self.assertIn('acmprobe_binary(project)', body)
        for forbidden in ('seputil', 'nvram -', 'mount -', 'umount', ' rm '):
            self.assertNotIn(forbidden, body, forbidden)


if __name__ == '__main__':
    unittest.main()
