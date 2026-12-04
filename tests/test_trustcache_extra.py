"""iOS 17 trust-cache augmentation (sshrd.augment_trustcache + per-target trustcache-extra.json).

A loaded-trust-cache cdhash is how AMFI marks a no-CMS SSHRD binary as a valid platform binary on iOS 17, so
launchd does not RB_PANIC "unexpected exec of non-platform binary" on /usr/local/bin/restored_external."""
import json
import struct
import unittest
from pathlib import Path

from plusra1n.sshrd import augment_trustcache

ROOT = Path(__file__).resolve().parents[1]


def build_tc(cdhashes):
    """A minimal v1 image4 trust cache: u32 version, 16-byte uuid, u32 count, count * 22-byte records."""
    body = b''.join(h + bytes([2, 0]) for h in sorted(cdhashes))
    return struct.pack('<I', 1) + bytes(range(16)) + struct.pack('<I', len(cdhashes)) + body


def entries(blob):
    count, = struct.unpack_from('<I', blob, 20)
    return [blob[24 + i * 22: 24 + i * 22 + 20] for i in range(count)]


class TrustCacheExtra(unittest.TestCase):
    def test_adds_sorted_without_duplicates(self):
        base = build_tc([bytes([0x10]) * 20, bytes([0x90]) * 20])
        extra = [{'id': 'a', 'cdhash': '55' * 20}, {'id': 'b', 'cdhash': '05' * 20}]
        out = augment_trustcache(base, extra)
        ents = entries(out)
        self.assertEqual(len(ents), 4)
        self.assertEqual(ents, sorted(ents), 'entries must stay sorted for the kernel binary search')
        self.assertIn(bytes([0x55]) * 20, ents)
        self.assertIn(bytes([0x05]) * 20, ents)

    def test_idempotent_and_preserves_header(self):
        base = build_tc([bytes([0x42]) * 20])
        extra = [{'id': 'x', 'cdhash': '42' * 20, 'hash_type': 2, 'flags': 0}]
        once = augment_trustcache(base, extra)
        self.assertEqual(struct.unpack_from('<I', once, 20)[0], 1, 'duplicate cdhash must not grow the cache')
        self.assertEqual(once[4:20], base[4:20], 'uuid preserved')
        self.assertEqual(augment_trustcache(once, extra), once, 'augmentation is idempotent')

    def test_entry_record_is_20_byte_cdhash_plus_hashtype_flags(self):
        base = build_tc([])
        out = augment_trustcache(base, [{'id': 'x', 'cdhash': 'ab' * 20, 'hash_type': 2, 'flags': 0}])
        self.assertEqual(len(out), 24 + 22)
        self.assertEqual(out[24:44], bytes([0xab]) * 20)
        self.assertEqual(out[44:46], bytes([2, 0]))

    def test_rejects_bad_cdhash_length(self):
        with self.assertRaises(Exception):
            augment_trustcache(build_tc([]), [{'id': 'x', 'cdhash': 'ab' * 10}])

    def test_ios17_targets_ship_restored_external_and_dropbear(self):
        for target in ('n66ap-21H461', 'n66map-21H461'):
            spec = json.loads((ROOT / 'profiles' / 'targets' / target / 'trustcache-extra.json').read_text())
            self.assertEqual(spec['schema'], 1)
            ids = {c['id'] for c in spec['cdhashes']}
            self.assertIn('restored_external', ids)
            self.assertIn('dropbear', ids)
            for c in spec['cdhashes']:
                self.assertEqual(len(bytes.fromhex(c['cdhash'])), 20, f"{c['id']} cdhash must be 20 bytes")


if __name__ == '__main__':
    unittest.main()
