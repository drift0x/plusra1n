"""Staging the 16.1 removable apps: pure parts (no phone, no image)."""

import io
import plistlib
import tarfile
import tempfile
import unittest
from pathlib import Path

from plusra1n.core import PortError
from plusra1n.system_apps import apps_tar, edited_migration, file_tar, staged_apps


class MigrationPlistTests(unittest.TestCase):
    def plist(self, last):
        return plistlib.dumps({'LastSystemVersion': last, 'DMLastMigrationResults': {'buildVersion': '20B82', 'success': True}},
                              fmt=plistlib.FMT_BINARY)

    def test_sets_previous_build_and_keeps_the_rest(self):
        out = plistlib.loads(edited_migration(self.plist('20B82')))
        self.assertEqual(out['LastSystemVersion'], '19H422')
        self.assertEqual(out['DMLastMigrationResults'], {'buildVersion': '20B82', 'success': True})

    def test_rerun_is_idempotent(self):
        self.assertEqual(plistlib.loads(edited_migration(self.plist('19H422')))['LastSystemVersion'], '19H422')

    def test_refuses_unknown_build(self):
        with self.assertRaises(PortError):
            edited_migration(self.plist('21A329'))


class TarTests(unittest.TestCase):
    def test_file_tar_owner_and_mode(self):
        with tarfile.open(fileobj=io.BytesIO(file_tar([('a.plist', b'x')]))) as archive:
            info = archive.getmember('a.plist')
            self.assertEqual((info.uid, info.gid, info.mode), (501, 501, 0o600))

    def test_apps_tar_holds_only_the_staged_apps(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            staged = root / 'private/var/staged_system_apps'
            (staged / 'Tips.app').mkdir(parents=True)
            (staged / 'Tips.app/Tips').write_bytes(b'bin')
            (staged / 'README').write_text('not an app')
            self.assertEqual(staged_apps(root), ['Tips.app'])
            size = apps_tar(root, root / 'out.tar')
            self.assertGreater(size, 0)
            with tarfile.open(root / 'out.tar') as archive:
                self.assertEqual(sorted(archive.getnames()), ['Tips.app', 'Tips.app/Tips'])


class VerifyFullSystemTests(unittest.TestCase):
    """verify_full_system once referenced undefined names (crashed every `system-apps` run)."""

    def test_returns_the_target_build(self):
        from unittest.mock import Mock
        from plusra1n.system_apps import verify_full_system
        project = Mock(profile={'target': {'build': '20H392', 'version': '16.7.16'}})
        ssh = Mock()
        ssh.run.side_effect = [b'/dev/disk1s8 on / (apfs, sealed)\n',
                               plistlib.dumps({'ProductBuildVersion': '20H392'})]
        self.assertEqual(verify_full_system(ssh, project), '20H392')

    def test_refuses_another_build(self):
        from unittest.mock import Mock
        from plusra1n.system_apps import verify_full_system
        project = Mock(profile={'target': {'build': '20H392', 'version': '16.7.16'}})
        ssh = Mock()
        ssh.run.side_effect = [b'/dev/disk1s8 on / (apfs, sealed)\n', plistlib.dumps({'ProductBuildVersion': '20B82'})]
        with self.assertRaises(PortError):
            verify_full_system(ssh, project)
