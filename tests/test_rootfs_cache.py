"""Stale rootfs-source / install-patches caches are detected and rebuilt after a profile update."""

import hashlib
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from plusra1n.core import Project, save_json
from plusra1n.rootfs_patches import patches_are_current, patches_folder, reference_sha256
from plusra1n.rootfs_source import (prepare_patches, reconstruct, rootfs_prep_status, rootfs_source_is_current,
                                    status_stages)

ROOT = Path(__file__).resolve().parents[1]


def sha(data):
    return hashlib.sha256(data).hexdigest()


class StaleRootfsCacheTests(unittest.TestCase):
    def project(self, directory, data=b'hello'):
        root = Path(directory)
        (root / 'profiles').mkdir()
        for name in ('d10-20b82.json', 'sources.lock.json'):
            (root / 'profiles' / name).write_bytes((ROOT / 'profiles' / name).read_bytes())
        resource = 'resources/rootfs/files/file0.txt'
        (root / resource).parent.mkdir(parents=True, exist_ok=True)
        (root / resource).write_bytes(data)
        dest = 'usr/share/file0.txt'
        save_json(root / 'profiles/rootfs-reference.json', {
            'schema': 1, 'build': '20B82', 'kind': 'firmware-derived', 'components': ['TEST'],
            'files': [{'path': dest, 'source': dest, 'sha256': sha(data), 'size': len(data),
                       'mode': 420, 'component': 'TEST'}],
        })
        save_json(root / 'profiles/rootfs-recipes.json', {
            'schema': 1, 'build': '20B82', 'stock_build': '19H422',
            'files': [{'path': dest, 'sha256': sha(data), 'size': len(data), 'mode': 420,
                       'method': 'project', 'resource': resource}],
        })
        return Project(root)

    def update_profile(self, project, data):
        resource = 'resources/rootfs/files/file0.txt'
        (project.root / resource).write_bytes(data)
        dest = 'usr/share/file0.txt'
        save_json(project.root / 'profiles/rootfs-reference.json', {
            'schema': 1, 'build': '20B82', 'kind': 'firmware-derived', 'components': ['TEST'],
            'files': [{'path': dest, 'source': dest, 'sha256': sha(data), 'size': len(data),
                       'mode': 420, 'component': 'TEST'}],
        })
        save_json(project.root / 'profiles/rootfs-recipes.json', {
            'schema': 1, 'build': '20B82', 'stock_build': '19H422',
            'files': [{'path': dest, 'sha256': sha(data), 'size': len(data), 'mode': 420,
                       'method': 'project', 'resource': resource}],
        })

    def stage_patches(self, project, lock=None):
        folder = patches_folder(project)
        folder.mkdir(parents=True, exist_ok=True)
        save_json(folder / 'patches.json', {
            'schema': 1, 'build': project.profile['target']['build'],
            'source_lock_sha256': lock if lock is not None else reference_sha256(project),
        })

    def test_status_marks_stale_prep_incomplete_after_reference_changes(self):
        with tempfile.TemporaryDirectory() as temp, redirect_stdout(io.StringIO()):
            project = self.project(temp)
            reconstruct(project)
            self.stage_patches(project)
            self.assertEqual(rootfs_prep_status(project),
                             {'rootfs-source': True, 'prepare-rootfs-patches': True})
            project.record('install-preboot', {'installation_id': 'abc'})
            self.assertIn('install-preboot', status_stages(project))

            self.update_profile(project, b'hello!')
            self.assertEqual(rootfs_prep_status(project),
                             {'rootfs-source': False, 'prepare-rootfs-patches': False})
            self.assertNotIn('install-preboot', status_stages(project))

    def test_status_marks_source_stale_when_only_recipes_change(self):
        with tempfile.TemporaryDirectory() as temp, redirect_stdout(io.StringIO()):
            project = self.project(temp)
            reconstruct(project)
            self.assertTrue(rootfs_source_is_current(project))
            recipes = project.profile_path('rootfs-recipes.json')
            data = __import__('json').loads(recipes.read_text())
            data['note'] = 'profile update'
            save_json(recipes, data)
            self.assertFalse(rootfs_source_is_current(project))
            self.assertFalse(rootfs_prep_status(project)['rootfs-source'])

    def test_reconstruct_rebuilds_stale_tree_without_manual_delete(self):
        with tempfile.TemporaryDirectory() as temp, redirect_stdout(io.StringIO()):
            project = self.project(temp, b'hello')
            first = reconstruct(project)
            self.assertEqual((first / 'usr/share/file0.txt').read_bytes(), b'hello')
            self.update_profile(project, b'hello!')
            second = reconstruct(project)
            self.assertEqual(second, first)
            self.assertEqual((second / 'usr/share/file0.txt').read_bytes(), b'hello!')
            self.assertTrue(rootfs_source_is_current(project))

    def test_prepare_patches_rebuilds_stale_staging_without_manual_delete(self):
        with tempfile.TemporaryDirectory() as temp, redirect_stdout(io.StringIO()):
            project = self.project(temp)
            folder = patches_folder(project)
            folder.mkdir(parents=True)
            leftover = folder / 'stale.txt'
            leftover.write_text('old-cache')
            self.stage_patches(project, lock='0' * 64)
            self.assertFalse(patches_are_current(project))

            def fake_import(imported_project, tree):
                self.assertFalse(leftover.exists())
                self.assertFalse(folder.exists())
                folder.mkdir(parents=True)
                save_json(folder / 'patches.json', {
                    'schema': 1, 'build': imported_project.profile['target']['build'],
                    'source_lock_sha256': reference_sha256(imported_project),
                })
                return {'rebuilt': True, 'tree': str(tree)}

            with patch('plusra1n.rootfs_source.import_patches', side_effect=fake_import) as import_patches, \
                 patch('plusra1n.rootfs_source.reconstruct', return_value=project.work / 'rootfs-source/tree') as reconstruct_fn:
                (project.work / 'rootfs-source/tree').mkdir(parents=True)
                result = prepare_patches(project)
            self.assertEqual(result['rebuilt'], True)
            reconstruct_fn.assert_called_once()
            import_patches.assert_called_once()
            self.assertTrue(patches_are_current(project))
            self.assertFalse(leftover.exists())

    def test_prepare_patches_reuses_current_staging(self):
        with tempfile.TemporaryDirectory() as temp, redirect_stdout(io.StringIO()):
            project = self.project(temp)
            self.stage_patches(project)
            with patch('plusra1n.rootfs_source.verify_patches', return_value={'current': True}) as verify, \
                 patch('plusra1n.rootfs_source.import_patches') as import_patches, \
                 patch('plusra1n.rootfs_source.reconstruct') as reconstruct_fn:
                self.assertEqual(prepare_patches(project), {'current': True})
            verify.assert_called_once()
            import_patches.assert_not_called()
            reconstruct_fn.assert_not_called()


if __name__ == '__main__':
    unittest.main()
