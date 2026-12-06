"""Image4 trust-cache payloads (v0, v1, v2): parse, add cdhashes, merge several into one, serialize.

Layout, checked against the real iPad 21H461 files (17.7.11): u32 version, 16-byte uuid, u32 entry count, then
count fixed-size records sorted by cdhash (the kernel binary-searches them):
  v0: 20 bytes  {cdhash}
  v1: 22 bytes  {cdhash, u8 hash_type, u8 flags}                       (the 21H461 restore ramdisk cache, 'rtsc')
  v2: 24 bytes  {cdhash, u8 hash_type, u8 flags, u8 category, u8 0}    (the 21H461 OS caches 'trst', 'trcs', 'trca')
category is the launch-constraint category (iOS 16+); 0 means no constraint. In the real 21H461 v2 caches
hash_type is normally 2 (SHA-256 truncated to 20 bytes; two 'trst' records use 1), flags is 0 except for one
'trst' record (1), categories seen range from 0 to 18, and the last byte is always 0. The code keeps whatever
bytes a file has; these are observations, not checks.

Payload work only: wrapping into IM4P/IMG4 stays with the img4 tool. stdlib only."""

from __future__ import annotations

import struct
from typing import NamedTuple

from .core import require
from .img4 import children

HEADER = 24
ENTRY_SIZE = {0: 20, 1: 22, 2: 24}
# IM4P types that carry a trust-cache payload: restore ramdisk, OS static, SystemOS cryptex, AppOS cryptex.
TRUSTCACHE_TYPES = ('rtsc', 'trst', 'trcs', 'trca')


class TrustCache(NamedTuple):
    version: int
    uuid: bytes
    entries: list        # [(cdhash 20 bytes, attrs bytes)] in file order; attrs is 0, 2 or 4 bytes by version


def parse_trustcache(blob: bytes) -> TrustCache:
    """Parse a raw trust-cache payload. Checks the version, the size against the count; keeps file order."""
    require(len(blob) >= HEADER, 'Trust cache is shorter than its 24-byte header.')
    version, = struct.unpack_from('<I', blob, 0)
    require(version in ENTRY_SIZE, f'Unexpected trust-cache version {version}; only v0, v1 and v2 are understood.')
    count, = struct.unpack_from('<I', blob, 20)
    size = ENTRY_SIZE[version]
    require(len(blob) == HEADER + count * size,
            f'Trust-cache size does not match its entry count (v{version}, {count} entries of {size} bytes, '
            f'{len(blob)} bytes total).')
    entries = []
    for i in range(count):
        at = HEADER + i * size
        entries.append((bytes(blob[at:at + 20]), bytes(blob[at + 20:at + size])))
    return TrustCache(version, bytes(blob[4:20]), entries)


def is_sorted(tc: TrustCache) -> bool:
    """True when the cdhashes are strictly ascending (sorted, no repeats), as the kernel's binary search needs."""
    hashes = [h for h, _ in tc.entries]
    return all(a < b for a, b in zip(hashes, hashes[1:]))


def serialize_trustcache(version: int, uuid: bytes, entries) -> bytes:
    """entries: {cdhash: attrs} or [(cdhash, attrs)] with unique cdhashes. Output is sorted by cdhash."""
    require(version in ENTRY_SIZE, f'Cannot write trust-cache version {version}.')
    require(len(uuid) == 16, 'Trust-cache uuid must be 16 bytes.')
    items = sorted(entries.items() if isinstance(entries, dict) else entries)
    tail = ENTRY_SIZE[version] - 20
    body = []
    for i, (h, attrs) in enumerate(items):
        require(len(h) == 20 and len(attrs) == tail, f'Trust-cache record {i} does not fit v{version}.')
        require(i == 0 or items[i - 1][0] != h, f'Duplicate cdhash {h.hex()} in trust-cache output.')
        body.append(h + attrs)
    return struct.pack('<I', version) + uuid + struct.pack('<I', len(items)) + b''.join(body)


def _byte(item, key, default):
    value = int(item.get(key, default))
    require(0 <= value <= 255, f"Trust-cache {key} for {item.get('id', '?')} must fit in one byte.")
    return value


def extra_entry(item, version: int) -> tuple[bytes, bytes]:
    """One extra cdhash item {'id', 'cdhash' (40 hex), 'hash_type'?=2, 'flags'?=0, 'category'?=0} as a record."""
    h = bytes.fromhex(item['cdhash'])
    require(len(h) == 20, f"Trust-cache cdhash for {item.get('id', '?')} must be 20 bytes (40 hex chars).")
    category = _byte(item, 'category', 0)
    if version == 0:
        require(category == 0 and _byte(item, 'flags', 0) == 0 and _byte(item, 'hash_type', 2) == 2,
                f"{item.get('id', '?')} sets a category, flags or hash type, which a v0 trust cache cannot hold.")
        return h, b''
    attrs = bytes([_byte(item, 'hash_type', 2), _byte(item, 'flags', 0)])
    if version == 1:
        require(category == 0, f"{item.get('id', '?')} asks for launch-constraint category {category}, "
                               'which a v1 trust cache cannot hold.')
        return h, attrs
    return h, attrs + bytes([category, 0])


def augment_trustcache(blob: bytes, extra_cdhashes) -> bytes:
    """Add cdhash entries to a trust-cache payload, keeping its version and uuid, and return the new payload.

    Idempotent: a cdhash already present is replaced, not duplicated. Output sorted by cdhash. For v2 the
    launch-constraint category comes from the item ('category', default 0). The v1 output is byte-for-byte what
    the v1-only version of this function produced."""
    tc = parse_trustcache(blob)
    entries = dict(tc.entries)
    for item in extra_cdhashes:
        h, attrs = extra_entry(item, tc.version)
        entries[h] = attrs
    return serialize_trustcache(tc.version, tc.uuid, entries)


def convert_attrs(attrs: bytes, source: int, target: int, *, allow_lossy=False) -> bytes:
    """Re-shape one record's attributes. v1 -> v2 is lossless (category 0). v2 -> v1 drops the category: refused
    unless it is 0 (and the last byte 0) or allow_lossy. Anything to or from v0 is refused (v0 has no hash type)."""
    if source == target:
        return attrs
    require(source in (1, 2) and target in (1, 2), f'Converting a v{source} trust cache to v{target} is not supported.')
    if target == 2:
        return attrs + b'\x00\x00'
    require(allow_lossy or attrs[2:] == b'\x00\x00',
            f'A v2 entry has launch-constraint category {attrs[2]}; writing it as v1 would drop it.')
    return attrs[:2]


def merge_trustcaches(blobs, extra=(), *, version=None, uuid=None, allow_lossy=False):
    """Merge several trust-cache payloads (and extra cdhash items) into one payload.

    version: the output version. Left out, all inputs must share one version. Given, inputs are converted
    (v1 -> v2 lossless; v2 -> v1 only when every category is 0, or allow_lossy). uuid: the output uuid, default
    the first input's. The same cdhash in two inputs with the same attributes is kept once; with different
    attributes the merge is refused (listed in the error). A v1 record converted to
    v2 has no real category (v1 does not say 0, it says nothing): when the same cdhash is also in a v2 input with
    the same hash type and flags, the v2 record wins without a conflict and is listed under 'category_from_v2'.
    An extra item replaces any input record on purpose
    and is reported as 'replaced' when the attributes differ. Returns (payload, report)."""
    parsed = [parse_trustcache(b) for b in blobs]
    require(parsed or extra, 'Nothing to merge.')
    versions = sorted({tc.version for tc in parsed})
    if version is None:
        require(len(versions) <= 1, f'Trust caches of different versions {versions}; pass version= to convert.')
        version = versions[0] if versions else 2
    require(version in ENTRY_SIZE, f'Cannot write trust-cache version {version}.')
    if uuid is None:
        require(bool(parsed), 'Give a uuid when merging extras only.')
        uuid = parsed[0].uuid
    merged, origin, conflicts, repeats = {}, {}, [], 0
    unknown_category = set()     # cdhashes whose v2 category was filled in from a v1 record
    report = {'version': version, 'inputs': [], 'unsorted_inputs': [], 'duplicates_identical': 0,
              'conflicts': conflicts, 'category_from_v2': [], 'replaced': [], 'added': 0}
    for index, tc in enumerate(parsed):
        report['inputs'].append({'index': index, 'version': tc.version, 'entries': len(tc.entries),
                                 'uuid': tc.uuid.hex()})
        if not is_sorted(tc):
            report['unsorted_inputs'].append(index)
        for h, attrs in tc.entries:
            attrs = convert_attrs(attrs, tc.version, version, allow_lossy=allow_lossy)
            filled = version == 2 and tc.version == 1
            if h in merged:
                if merged[h] == attrs and (h in unknown_category) == filled:
                    repeats += 1
                elif version == 2 and merged[h][:2] == attrs[:2] and (h in unknown_category) != filled:
                    # One side is a v1 record with no category: take the v2 record's category.
                    if h in unknown_category:
                        merged[h], origin[h] = attrs, index
                        unknown_category.discard(h)
                    report['category_from_v2'].append({'cdhash': h.hex(), 'category': merged[h][2]})
                else:
                    conflicts.append({'cdhash': h.hex(), 'inputs': [origin[h], index],
                                      'attrs': [merged[h].hex(), attrs.hex()]})
                continue
            merged[h], origin[h] = attrs, index
            if filled:
                unknown_category.add(h)
    report['duplicates_identical'] = repeats
    require(not conflicts, f'{len(conflicts)} cdhash(es) appear with different attributes in the inputs: '
            + ', '.join(f"{c['cdhash']} (inputs {c['inputs']}: {c['attrs']})" for c in conflicts[:5]))
    for item in extra:
        h, attrs = extra_entry(item, version)
        if h in merged and merged[h] != attrs:
            report['replaced'].append({'id': item.get('id', '?'), 'cdhash': h.hex(),
                                       'old': merged[h].hex(), 'new': attrs.hex()})
        elif h not in merged:
            report['added'] += 1
        merged[h] = attrs
    out = serialize_trustcache(version, uuid, merged)
    report.update(entries=len(merged), size=len(out))
    return out, report


def im4p_trustcache_payload(im4p: bytes) -> tuple[str, bytes]:
    """(type, payload) of an unsigned trust-cache IM4P ('rtsc', 'trst', 'trcs', 'trca'). Refuses compressed or
    keyed payloads; the payload is returned unchanged."""
    rows = children(im4p)
    require(len(rows) == 4 and rows[0][1] == b'IM4P' and rows[3][0] == 0x04,
            'Expected a plain IM4P (IM4P, type, description, payload) with no compression or keybags.')
    kind = rows[1][1].decode('ascii', 'replace')
    require(kind in TRUSTCACHE_TYPES, f'IM4P type {kind!r} is not a trust cache.')
    return kind, rows[3][1]
