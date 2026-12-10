"""storage-test-cdhashes.json: opt-in research test programs for the iOS 17 storage-boot trust cache."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from plusra1n.boot17 import STORAGE_TESTS, storage_test_cdhashes
from plusra1n.core import PortError

ROOT = Path(__file__).resolve().parents[1]
A, B = 'a' * 40, 'b' * 40


class StorageTestCdhashes(unittest.TestCase):
    def run_spec(self, spec):
        with tempfile.TemporaryDirectory() as tmp:
            if spec is not None:
                (Path(tmp) / STORAGE_TESTS).write_text(json.dumps(spec))
            return storage_test_cdhashes(SimpleNamespace(target_dir=Path(tmp)))

    def test_missing_file_is_none(self):
        self.assertEqual(self.run_spec(None), {})

    def test_only_enabled_programs(self):
        spec = {'schema': 1, 'programs': [{'id': 'on', 'cdhash': A, 'enabled': True},
                                          {'id': 'off', 'cdhash': B, 'enabled': False},
                                          {'id': 'default-off', 'cdhash': B}]}
        self.assertEqual(self.run_spec(spec), {'on': A})

    def test_bad_cdhash_refused(self):
        with self.assertRaises(PortError):
            self.run_spec({'schema': 1, 'programs': [{'id': 'x', 'cdhash': 'zz', 'enabled': True}]})

    def test_bad_schema_refused(self):
        with self.assertRaises(PortError):
            self.run_spec({'schema': 2, 'programs': []})

    def test_build_merges_them(self):
        text = (ROOT / 'src/plusra1n/boot17.py').read_text()
        self.assertIn('**installed[\'cdhashes\'], **gpu_userland, **system_patches, **storage_tests', text)
        self.assertIn("'storage_tests': sorted(storage_tests)", text)

    def test_profile_parses(self):
        path = ROOT / 'profiles/targets/n66ap-21H461' / STORAGE_TESTS
        if path.is_file():
            storage_test_cdhashes(SimpleNamespace(target_dir=path.parent))


if __name__ == '__main__':
    unittest.main()
