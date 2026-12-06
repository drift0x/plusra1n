"""Trust-cache v2 support (plusra1n.trustcache): the iPad 21H461 OS trust caches are v2, the restore ramdisk one v1.

Install plan M3 / blocker B1: one merged loaded trust cache = OS static + SystemOS + AppOS + extra cdhashes."""
import random
import struct
import unittest
from pathlib import Path

from plusra1n.core import PortError
from plusra1n.sshrd import augment_trustcache as sshrd_augment
from plusra1n.trustcache import (augment_trustcache, im4p_trustcache_payload, is_sorted, merge_trustcaches,
                                 parse_trustcache, serialize_trustcache)

UUID = bytes(range(16))
RESEARCH = Path.home() / 'Developer' / 'plusra1n-research' / 'ios17'
REAL_FILES = {   # 21H461 (iPad 17.7.11) trust-cache IM4Ps kept by earlier research runs; skipped when absent
    'rtsc': RESEARCH / 'ramdisk17' / '044-75545-038.dmg.trustcache',
    'trst': RESEARCH / '2026-12-05-gaps' / 'install' / '044-75473-038.dmg.trustcache',
    'trcs': RESEARCH / '2026-12-05-gaps' / 'install' / '044-75414-038.dmg.trustcache',
    'trca': RESEARCH / '2026-12-05-gaps' / 'install' / '044-75188-038.dmg.trustcache',
}


def h(n):
    return bytes([n]) * 20


def build(version, records, uuid=UUID, sort=True):
    """records: [(cdhash, attrs)] written as given (sorted unless sort=False)."""
    records = sorted(records) if sort else list(records)
    return struct.pack('<I', version) + uuid + struct.pack('<I', len(records)) + b''.join(a + b for a, b in records)


def v2(n, category=0, hash_type=2, flags=0):
    return h(n), bytes([hash_type, flags, category, 0])


def old_v1_augment(blob, extra_cdhashes):
    """The v1-only sshrd.augment_trustcache before v2 support, kept verbatim as the byte-identity reference."""
    version, = struct.unpack_from('<I', blob, 0)
    assert version == 1
    uuid = blob[4:20]
    count, = struct.unpack_from('<I', blob, 20)
    ENTRY = 22
    assert len(blob) == 24 + count * ENTRY
    entries = {blob[24 + i * ENTRY: 24 + i * ENTRY + 20]: blob[24 + i * ENTRY + 20: 24 + i * ENTRY + ENTRY]
               for i in range(count)}
    for cd in extra_cdhashes:
        hh = bytes.fromhex(cd['cdhash'])
        assert len(hh) == 20
        entries[hh] = bytes([int(cd.get('hash_type', 2)), int(cd.get('flags', 0))])
    ordered = sorted(entries.items())
    body = b''.join(x + tail for x, tail in ordered)
    return struct.pack('<I', version) + uuid + struct.pack('<I', len(ordered)) + body


class Parse(unittest.TestCase):
    def test_v2_parse_and_round_trip(self):
        blob = build(2, [v2(0x30, 4), v2(0x10, 2), v2(0x20)])
        tc = parse_trustcache(blob)
        self.assertEqual((tc.version, tc.uuid, len(tc.entries)), (2, UUID, 3))
        self.assertEqual(tc.entries[0], (h(0x10), bytes([2, 0, 2, 0])))
        self.assertTrue(is_sorted(tc))
        self.assertEqual(serialize_trustcache(tc.version, tc.uuid, tc.entries), blob)

    def test_v0_and_v1_parse(self):
        self.assertEqual(parse_trustcache(build(0, [(h(1), b'')])).entries, [(h(1), b'')])
        self.assertEqual(parse_trustcache(build(1, [(h(1), b'\x02\x00')])).entries, [(h(1), b'\x02\x00')])

    def test_refuses_bad_sizes_and_versions(self):
        good = build(2, [v2(1)])
        for bad in (good[:-1], good + b'\0', good[:20], build(3, []), build(1, [v2(1)])):
            with self.assertRaises(PortError):
                parse_trustcache(bad)

    def test_unsorted_input_is_detected_and_output_sorted(self):
        blob = build(2, [v2(0x90), v2(0x10)], sort=False)
        self.assertFalse(is_sorted(parse_trustcache(blob)))
        out = augment_trustcache(blob, [])
        self.assertTrue(is_sorted(parse_trustcache(out)))


class Augment(unittest.TestCase):
    def test_v2_adds_sorted_with_category(self):
        base = build(2, [v2(0x10, 2), v2(0x90, 5)])
        out = augment_trustcache(base, [{'id': 'a', 'cdhash': '55' * 20, 'category': 3},
                                        {'id': 'b', 'cdhash': '05' * 20}])
        tc = parse_trustcache(out)
        self.assertEqual(tc.version, 2)
        self.assertEqual(tc.uuid, UUID)
        self.assertTrue(is_sorted(tc))
        self.assertEqual(dict(tc.entries)[h(0x55)], bytes([2, 0, 3, 0]))
        self.assertEqual(dict(tc.entries)[h(0x05)], bytes([2, 0, 0, 0]), 'default category is 0')
        self.assertEqual(dict(tc.entries)[h(0x90)], bytes([2, 0, 5, 0]), 'existing categories kept')
        self.assertEqual(len(out), 24 + 4 * 24)

    def test_v2_idempotent_replace(self):
        base = build(2, [v2(0x42, 1)])
        extra = [{'id': 'x', 'cdhash': '42' * 20, 'category': 0}]
        once = augment_trustcache(base, extra)
        self.assertEqual(struct.unpack_from('<I', once, 20)[0], 1)
        self.assertEqual(dict(parse_trustcache(once).entries)[h(0x42)], bytes([2, 0, 0, 0]), 'extra replaces')
        self.assertEqual(augment_trustcache(once, extra), once)

    def test_v1_refuses_a_category(self):
        with self.assertRaises(PortError):
            augment_trustcache(build(1, []), [{'id': 'x', 'cdhash': 'ab' * 20, 'category': 2}])

    def test_bad_cdhash_and_byte_ranges(self):
        for item in ({'cdhash': 'ab' * 10}, {'cdhash': 'ab' * 20, 'category': 256},
                     {'cdhash': 'ab' * 20, 'hash_type': -1}):
            with self.assertRaises(PortError):
                augment_trustcache(build(2, []), [item])

    def test_v1_behaviour_is_byte_identical_to_the_old_function(self):
        rng = random.Random(17)
        for _ in range(50):
            base = build(1, [(rng.randbytes(20), bytes([2, 0])) for _ in range(rng.randrange(0, 40))])
            extra = [{'id': str(i), 'cdhash': rng.randbytes(20).hex(), 'hash_type': rng.choice([1, 2]),
                      'flags': rng.choice([0, 1])} for i in range(rng.randrange(0, 6))]
            if base[24:44] and extra:
                extra.append({'id': 'dup', 'cdhash': base[24:44].hex()})
            self.assertEqual(augment_trustcache(base, extra), old_v1_augment(base, extra))
            self.assertEqual(sshrd_augment(base, extra), old_v1_augment(base, extra))


class Merge(unittest.TestCase):
    def test_merge_v2_inputs_and_extras(self):
        a = build(2, [v2(0x10, 2), v2(0x30, 4)], uuid=b'A' * 16)
        b = build(2, [v2(0x20, 1), v2(0x30, 4)], uuid=b'B' * 16)
        out, report = merge_trustcaches([a, b], [{'id': 'dropbear', 'cdhash': '05' * 20},
                                                 {'id': 'relabel', 'cdhash': '10' * 20, 'category': 0}])
        tc = parse_trustcache(out)
        self.assertEqual((tc.version, tc.uuid), (2, b'A' * 16))
        self.assertEqual([x for x, _ in tc.entries], [h(0x05), h(0x10), h(0x20), h(0x30)])
        self.assertEqual(report['duplicates_identical'], 1)
        self.assertEqual(report['added'], 1)
        self.assertEqual([r['id'] for r in report['replaced']], ['relabel'])
        self.assertEqual((report['entries'], report['size']), (4, 24 + 4 * 24))

    def test_merge_refuses_conflicting_duplicates(self):
        a = build(2, [v2(0x10, 2)])
        b = build(2, [v2(0x10, 3)])
        with self.assertRaises(PortError) as caught:
            merge_trustcaches([a, b])
        self.assertIn('10' * 20, str(caught.exception))

    def test_mixed_versions_need_an_explicit_version(self):
        one = build(1, [(h(0x10), b'\x02\x00')])
        two = build(2, [v2(0x20, 4)])
        with self.assertRaises(PortError):
            merge_trustcaches([one, two])
        out, _ = merge_trustcaches([one, two], version=2)
        self.assertEqual(dict(parse_trustcache(out).entries)[h(0x10)], bytes([2, 0, 0, 0]), 'v1 -> v2 lossless')

    def test_v2_to_v1_only_when_lossless_or_forced(self):
        plain = build(2, [v2(0x10, 0)])
        out, _ = merge_trustcaches([plain], version=1)
        self.assertEqual(out, build(1, [(h(0x10), b'\x02\x00')]))
        constrained = build(2, [v2(0x10, 4)])
        with self.assertRaises(PortError):
            merge_trustcaches([constrained], version=1)
        out, _ = merge_trustcaches([constrained], version=1, allow_lossy=True)
        self.assertEqual(parse_trustcache(out).version, 1)

    def test_v1_category_is_unknown_not_zero(self):
        # The same cdhash in a v1 and a v2 input: the v1 record has no category, so the v2 one wins, either order.
        one = build(1, [(h(0x10), b'\x02\x00'), (h(0x11), b'\x02\x00')])
        two = build(2, [v2(0x10, 4), v2(0x20, 1)])
        for inputs in ([one, two], [two, one]):
            out, report = merge_trustcaches(inputs, version=2)
            entries = dict(parse_trustcache(out).entries)
            self.assertEqual(entries[h(0x10)], bytes([2, 0, 4, 0]))
            self.assertEqual(entries[h(0x11)], bytes([2, 0, 0, 0]))
            self.assertEqual(report['category_from_v2'], [{'cdhash': '10' * 20, 'category': 4}])
            self.assertEqual(report['conflicts'], [])
        # A different hash type or flags is still a real conflict.
        clash = build(1, [(h(0x10), b'\x01\x00')])
        with self.assertRaises(PortError):
            merge_trustcaches([clash, two], version=2)

    def test_v0_refuses_attributes_it_cannot_hold(self):
        base = build(0, [])
        for item in ({'category': 3}, {'flags': 1}, {'hash_type': 1}):
            with self.subTest(item=item), self.assertRaises(PortError):
                augment_trustcache(base, [dict(item, id='x', cdhash='ab' * 20)])
        out = augment_trustcache(base, [{'id': 'x', 'cdhash': 'ab' * 20, 'category': 0, 'hash_type': 2}])
        self.assertEqual(parse_trustcache(out).entries, [(bytes.fromhex('ab' * 20), b'')])

    def test_v0_is_not_converted(self):
        with self.assertRaises(PortError):
            merge_trustcaches([build(0, [(h(1), b'')])], version=2)

    def test_uuid_override(self):
        out, _ = merge_trustcaches([build(2, [v2(1)])], uuid=b'U' * 16)
        self.assertEqual(parse_trustcache(out).uuid, b'U' * 16)


class RealFiles(unittest.TestCase):
    """The 21H461 files on this Mac (research copies, read-only). Skips cleanly when they are not here."""

    def load(self, kind):
        path = REAL_FILES[kind]
        if not path.is_file():
            self.skipTest(f'{path.name} not on this machine')
        got_kind, payload = im4p_trustcache_payload(path.read_bytes())
        self.assertEqual(got_kind, kind)
        return payload

    def test_versions_and_byte_identical_round_trip(self):
        for kind, version in (('rtsc', 1), ('trst', 2), ('trcs', 2), ('trca', 2)):
            with self.subTest(kind=kind):
                payload = self.load(kind)
                tc = parse_trustcache(payload)
                self.assertEqual(tc.version, version)
                self.assertTrue(is_sorted(tc))
                self.assertEqual(serialize_trustcache(tc.version, tc.uuid, tc.entries), payload)
                self.assertEqual(augment_trustcache(payload, []), payload)

    def test_ramdisk_and_os_caches_merge(self):
        payloads = [self.load(k) for k in ('trst', 'trcs', 'trca', 'rtsc')]
        out, report = merge_trustcaches(payloads, version=2)
        tc = parse_trustcache(out)
        self.assertTrue(is_sorted(tc))
        self.assertEqual(report['conflicts'], [])
        os_records = {}
        for payload in payloads[:3]:
            os_records.update(parse_trustcache(payload).entries)
        self.assertTrue(report['category_from_v2'], 'the ramdisk shares cdhashes with the OS caches')
        merged = dict(tc.entries)
        for row in report['category_from_v2']:
            cdhash = bytes.fromhex(row['cdhash'])
            self.assertEqual(merged[cdhash], os_records[cdhash], 'the OS (v2) record wins')

    def test_os_caches_merge_into_one_v2(self):
        payloads = [self.load(k) for k in ('trst', 'trcs', 'trca')]
        total = sum(len(parse_trustcache(p).entries) for p in payloads)
        out, report = merge_trustcaches(payloads, [{'id': 'dropbear', 'cdhash': 'ea3d358ad2a0035bbf0355ff56e0b788117dbbd0'}])
        tc = parse_trustcache(out)
        self.assertEqual(tc.version, 2)
        self.assertTrue(is_sorted(tc))
        self.assertEqual(report['conflicts'], [])
        self.assertEqual(len(tc.entries), total - report['duplicates_identical'] + report['added'])
        self.assertEqual(len(out), 24 + 24 * len(tc.entries))


if __name__ == '__main__':
    unittest.main()
