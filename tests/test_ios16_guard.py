"""disk1s8 holds one system: the iOS 16 full-system boot is refused once iOS 17 is installed over it (2026-12-12)."""
import json
import tempfile
import unittest
from pathlib import Path

from plusra1n.core import PortError
from plusra1n.sshrd import installed_systems, require_ios16_on_disk


class FakeProject:
    def __init__(self, root, target='n66ap-20B82'):
        self.root, self.target = Path(root), target


def write_state(root, target, stages):
    folder = Path(root) / 'work/targets' / target
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'state.json').write_text(json.dumps({'schema': 1, 'stages': stages}))


class Ios16GuardTests(unittest.TestCase):
    def test_refused_after_install17(self):
        with tempfile.TemporaryDirectory() as root:
            write_state(root, 'n66ap-20H392', {'install-rootfs': {'at': '2026-12-02T22:23:53+00:00'}})
            write_state(root, 'n66ap-21H461', {'install17-rootfs': {'at': '2026-12-06T16:30:13+00:00'}})
            with self.assertRaisesRegex(PortError, 'disk1s8 holds iOS 17'):
                require_ios16_on_disk(FakeProject(root))

    def test_allowed_when_ios16_is_newer_or_ios17_never_installed(self):
        with tempfile.TemporaryDirectory() as root:
            write_state(root, 'n66ap-20H392', {'install-rootfs': {'at': '2026-12-08T00:00:00+00:00'}})
            write_state(root, 'n66ap-21H461', {'install17-rootfs': {'at': '2026-12-06T16:30:13+00:00'}})
            require_ios16_on_disk(FakeProject(root))
        with tempfile.TemporaryDirectory() as root:
            write_state(root, 'n66ap-20B82', {'install-rootfs': {'at': '2026-11-30T00:00:00+00:00'}})
            require_ios16_on_disk(FakeProject(root))

    def test_other_board_does_not_count(self):
        with tempfile.TemporaryDirectory() as root:
            write_state(root, 'n66map-21H461', {'install17-rootfs': {'at': '2026-12-06T16:30:13+00:00'}})
            self.assertEqual(installed_systems(FakeProject(root))['ios17'], '')


if __name__ == '__main__':
    unittest.main()
