import json
import shutil
import tempfile
import unittest
from pathlib import Path

from plusra1n import install17
from plusra1n.core import PortError, Project

ROOT = Path(__file__).resolve().parents[1]


class Install17Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / 'profiles').symlink_to(ROOT / 'profiles')

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def state(self, target, stages):
        folder = self.tmp / 'work/targets' / target
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'state.json').write_text(json.dumps({'schema': 1, 'stages': stages}))

    def test_writer_is_the_target_with_the_latest_install(self):
        booted = {'device': {'identity': {'ECID': '0x1'}}, 'boot-ios16-sshrd': {}}
        self.state('n66ap-20B82', {**booted, 'install-rootfs': {'at': '2026-11-30T10:00:00'}})
        self.state('n66ap-20H392', {**booted, 'install-rootfs': {'at': '2026-12-02T10:00:00'}})
        project = Project(self.tmp, 'n66ap-21H461')
        self.assertEqual(install17.writer_project(project).target, 'n66ap-20H392')

    def test_no_writer_without_a_booted_ramdisk(self):
        self.state('n66ap-20B82', {'device': {'identity': {'ECID': '0x1'}}})
        with self.assertRaises(PortError):
            install17.writer_project(Project(self.tmp, 'n66ap-21H461'))

    def test_space_needed_counts_container_unpacked_files_archive_and_margin(self):
        media = {'artifacts': {'root': {'size': 6 * 1024**3},
                               'system': {'size': 1024**3, 'entries': [{'size': 2 * 1024**3}, {'size': 0}]},
                               'app': {'size': 1024**2, 'entries': [{'size': 1024**2}]}}}
        self.assertEqual(install17.space_needed(media), 6 * 1024**3 + 2 * 1024**3 + 1024**2 + 1024**3 + install17.MARGIN)


if __name__ == '__main__':
    unittest.main()
