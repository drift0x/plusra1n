import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from plusra1n import install_media17 as m


@unittest.skipUnless(shutil.which('hdiutil') and shutil.which('fsck_apfs'), 'needs macOS hdiutil / fsck_apfs')
class UdifDecodeTests(unittest.TestCase):
    def test_lzfse_image_decodes_to_a_mountable_raw_container(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / 'src').mkdir()
            (tmp / 'src/data.bin').write_bytes(bytes(range(256)) * 40000 + b'plusra1n\n' * 200000)
            image = tmp / 't.dmg'
            subprocess.run(['hdiutil', 'create', '-quiet', '-size', '40m', '-fs', 'APFS', '-volname', 'T', '-srcfolder',
                            tmp / 'src', '-format', 'ULFO', '-layout', 'GPTSPUD', image], check=True)
            _, parts = m.udif_partitions(image)
            self.assertEqual(len([p for p in parts if 'Apple_APFS' in p[0]]), 1)
            raw = tmp / 'raw.bin'
            size = m.udif_apfs_to_raw(image, raw)
            self.assertEqual(raw.stat().st_size, size)
            self.assertEqual(raw.read_bytes()[32:36], b'NXSB')
            self.assertEqual(m.volume_superblock_incompat(raw) & 0x30, 0)
            check = subprocess.run(['fsck_apfs', '-n', '-l', raw], capture_output=True, text=True)
            self.assertIn('appears to be OK', check.stdout + check.stderr)
            mount = tmp / 'mnt'
            mount.mkdir()
            subprocess.run(['hdiutil', 'attach', '-quiet', '-readonly', '-nobrowse', '-mountpoint', mount, '-imagekey',
                            'diskimage-class=CRawDiskImage', raw], check=True)
            try:
                self.assertEqual((mount / 'data.bin').read_bytes(), (tmp / 'src/data.bin').read_bytes())
            finally:
                subprocess.run(['hdiutil', 'detach', '-quiet', mount])

    def test_rejects_non_udif(self):
        with tempfile.NamedTemporaryFile() as handle:
            handle.write(b'\0' * 4096)
            handle.flush()
            with self.assertRaises(Exception):
                m.udif_partitions(Path(handle.name))


if __name__ == '__main__':
    unittest.main()
