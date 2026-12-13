"""Apple flattened devicetree (as loaded by iBoot): parse and add properties, nothing else.

Layout per node: u32 property count, u32 child count, then each property as name[32], u32 length
(top bit is a flag) and the value padded to 4 bytes, then the child nodes. A patch may only ADD a
property that the node lacks; every other byte of the tree is kept, and the result is re-parsed to
prove that only that property changed.
"""

import struct

from .core import require

_NAME = 32


def _node(blob: bytes, offset: int, path: str, out: list):
    require(offset + 8 <= len(blob), 'Truncated devicetree node header.')
    nprops, nchildren = struct.unpack_from('<II', blob, offset)
    header, cursor, props = offset, offset + 8, {}
    for _ in range(nprops):
        require(cursor + _NAME + 4 <= len(blob), 'Truncated devicetree property.')
        name = blob[cursor:cursor + _NAME].split(b'\0')[0].decode('ascii')
        length = struct.unpack_from('<I', blob, cursor + _NAME)[0] & 0x7fffffff
        start = cursor + _NAME + 4
        require(start + length <= len(blob), 'Devicetree property exceeds the image.')
        props[name] = blob[start:start + length]
        cursor = start + ((length + 3) & ~3)
    me = path + '/' + props.get('name', b'').split(b'\0')[0].decode('ascii', 'replace')
    out.append({'path': me, 'header': header, 'props_end': cursor, 'props': props})
    for _ in range(nchildren):
        cursor = _node(blob, cursor, me, out)
    return cursor


def parse(blob: bytes) -> list[dict]:
    nodes = []
    end = _node(blob, 0, '', nodes)
    require(end <= len(blob) and not blob[end:].strip(b'\0'), 'Unexpected data after the devicetree.')
    return nodes


def find(nodes: list[dict], path: str) -> dict:
    hits = [n for n in nodes if n['path'] == path]
    require(len(hits) == 1, f'Devicetree node {path} not found exactly once.')
    return hits[0]


def phandle(nodes: list[dict], path: str) -> int:
    value = find(nodes, path)['props'].get('AAPL,phandle')
    require(value is not None and len(value) == 4, f'{path} has no AAPL,phandle.')
    return struct.unpack('<I', value)[0]


def add_property(blob: bytes, path: str, name: str, value: bytes) -> bytes:
    require(0 < len(name.encode('ascii')) < _NAME, 'Invalid devicetree property name.')
    nodes = parse(blob)
    node = find(nodes, path)
    require(name not in node['props'], f'{path} already has {name}; patches may only add missing properties.')
    record = name.encode('ascii').ljust(_NAME, b'\0') + struct.pack('<I', len(value)) + value + b'\0' * (-len(value) % 4)
    at, header = node['props_end'], node['header']
    nprops = struct.unpack_from('<I', blob, header)[0]
    patched = bytearray(blob[:at] + record + blob[at:])
    struct.pack_into('<I', patched, header, nprops + 1)
    patched = bytes(patched)
    # Prove the edit: same nodes in the same order, same properties, plus exactly the new one.
    after = parse(patched)
    require([n['path'] for n in after] == [n['path'] for n in nodes], 'Devicetree node order changed.')
    for old, new in zip(nodes, after):
        expected = dict(old['props'])
        if old['path'] == path:
            expected[name] = value
        require(new['props'] == expected, f'Devicetree properties changed unexpectedly in {old["path"]}.')
    return patched


def append_compatible(blob: bytes, path: str, entry: str) -> bytes:
    """Add one more string to a node's 'compatible' list (so an extra driver can match it). The original entries stay
    first and every other byte of the tree is kept; the re-parse proves that only that property changed."""
    nodes = parse(blob)
    node = find(nodes, path)
    old = node['props'].get('compatible')
    require(old is not None, f'{path} has no compatible property.')
    entries = [x for x in old.split(b'\0') if x]
    require(entry.encode('ascii') not in entries, f'{path} is already compatible with {entry}.')
    value = b'\0'.join(entries + [entry.encode('ascii')]) + b'\0'
    cursor = node['header'] + 8
    while True:                                          # find the record (parse() keeps values, not offsets)
        name = blob[cursor:cursor + _NAME].split(b'\0')[0]
        raw_length = struct.unpack_from('<I', blob, cursor + _NAME)[0]
        length = raw_length & 0x7fffffff
        end = cursor + _NAME + 4 + ((length + 3) & ~3)
        if name == b'compatible':
            break
        require(end <= node['props_end'], f'compatible record not found in {path}.')
        cursor = end
    record = (blob[cursor:cursor + _NAME] + struct.pack('<I', (raw_length & 0x80000000) | len(value)) + value
              + b'\0' * (-len(value) % 4))
    patched = blob[:cursor] + record + blob[end:]
    after = parse(patched)
    require([n['path'] for n in after] == [n['path'] for n in nodes], 'Devicetree node order changed.')
    for before, new in zip(nodes, after):
        expected = dict(before['props'])
        if before['path'] == path:
            expected['compatible'] = value
        require(new['props'] == expected, f'Devicetree properties changed unexpectedly in {before["path"]}.')
    return patched


def replace_string_entry(blob: bytes, path: str, name: str, old: str, new: str) -> bytes:
    """Replace one NUL-separated string entry of a node's property in place, same length (research holds: rename a
    compatible so no driver matches it). `old` must occur exactly once in the property; the re-parse proves that only
    that property changed."""
    require(len(old) == len(new) and old != new and old and '\0' not in old + new, 'Entry replacement must keep the length.')
    nodes = parse(blob)
    node = find(nodes, path)
    value = node['props'].get(name)
    require(value is not None, f'{path} has no {name}.')
    entries = value.split(b'\0')
    require(entries.count(old.encode('ascii')) == 1, f'{path} {name}: {old!r} is not exactly one entry.')
    require(new.encode('ascii') not in entries, f'{path} {name} already has {new!r}.')
    replaced = b'\0'.join(new.encode('ascii') if e == old.encode('ascii') else e for e in entries)
    cursor = node['header'] + 8
    while True:
        prop = blob[cursor:cursor + _NAME].split(b'\0')[0]
        length = struct.unpack_from('<I', blob, cursor + _NAME)[0] & 0x7fffffff
        start = cursor + _NAME + 4
        if prop == name.encode('ascii'):
            break
        cursor = start + ((length + 3) & ~3)
        require(cursor < node['props_end'], f'{name} record not found in {path}.')
    patched = blob[:start] + replaced + blob[start + length:]
    after = parse(patched)
    require([n['path'] for n in after] == [n['path'] for n in nodes], 'Devicetree node order changed.')
    for before, now in zip(nodes, after):
        expected = dict(before['props'])
        if before['path'] == path:
            expected[name] = replaced
        require(now['props'] == expected, f'Devicetree properties changed unexpectedly in {before["path"]}.')
    return patched


REPLACE_BYTES_MAX = 64


def replace_property_bytes(blob: bytes, path: str, name: str, old: bytes, new: bytes) -> bytes:
    """Replace one property's WHOLE value in place with a value of the same length (touch Chestnut mitigation (a):
    multi-touch function-power_ana options 03 -> 00). The property must currently equal `old` exactly (no substring
    match), so any other devicetree is refused; the re-parse proves that only that one value changed and the image size
    is unchanged."""
    require(isinstance(old, bytes) and isinstance(new, bytes) and 0 < len(old) <= REPLACE_BYTES_MAX,
            f'Byte replacement must be 1..{REPLACE_BYTES_MAX} bytes.')
    require(len(old) == len(new) and old != new, 'Byte replacement must keep the length and change something.')
    nodes = parse(blob)
    node = find(nodes, path)
    value = node['props'].get(name)
    require(value is not None, f'{path} has no {name}.')
    require(value == old, f'{path} {name} is {value.hex()}, not {old.hex()}; refusing to replace it.')
    cursor = node['header'] + 8
    while True:
        prop = blob[cursor:cursor + _NAME].split(b'\0')[0]
        length = struct.unpack_from('<I', blob, cursor + _NAME)[0] & 0x7fffffff
        start = cursor + _NAME + 4
        if prop == name.encode('ascii'):
            break
        cursor = start + ((length + 3) & ~3)
        require(cursor < node['props_end'], f'{name} record not found in {path}.')
    require(length == len(old) and blob[start:start + length] == old, f'{path} {name}: record does not hold the value.')
    patched = blob[:start] + new + blob[start + length:]
    require(len(patched) == len(blob), 'Devicetree size changed.')
    after = parse(patched)
    require([n['path'] for n in after] == [n['path'] for n in nodes], 'Devicetree node order changed.')
    for before, now in zip(nodes, after):
        expected = dict(before['props'])
        if before['path'] == path:
            expected[name] = new
        require(now['props'] == expected, f'Devicetree properties changed unexpectedly in {before["path"]}.')
    return patched


def function_value(target_phandle: int, function: bytes, argument: int = 0) -> bytes:
    """A 'function-*' property: target phandle, 4-character function code as stored, argument."""
    require(len(function) == 4, 'Function codes are 4 bytes.')
    return struct.pack('<I', target_phandle) + function + struct.pack('<I', argument)


def rename_node(blob: bytes, path: str, old: str, new: str) -> bytes:
    """Rename one node in place by rewriting its `name` property, same length (iOS 17 SEP-less: hide /arm-io/sep from
    MobileGestalt's HasSEP probe while every driver keeps matching the node by `compatible`). Only that node's name and
    the paths below it may change: every node keeps its properties byte for byte apart from that one `name`."""
    require(len(old) == len(new) and old != new and old and '\0' not in old + new and '/' not in new,
            'Node rename must keep the length.')
    nodes = parse(blob)
    node = find(nodes, path)
    require(path.rsplit('/', 1)[-1] == old, f'{path} is not named {old!r}.')
    value = node['props'].get('name')
    require(value is not None and value.split(b'\0')[0] == old.encode('ascii'), f'{path} name is not {old!r}.')
    parent = path.rsplit('/', 1)[0]
    require(not any(n['path'] == parent + '/' + new for n in nodes), f'{parent}/{new} already exists.')
    cursor = node['header'] + 8
    while True:
        prop = blob[cursor:cursor + _NAME].split(b'\0')[0]
        length = struct.unpack_from('<I', blob, cursor + _NAME)[0] & 0x7fffffff
        start = cursor + _NAME + 4
        if prop == b'name':
            break
        cursor = start + ((length + 3) & ~3)
        require(cursor < node['props_end'], f'name record not found in {path}.')
    patched = blob[:start] + new.encode('ascii') + blob[start + len(old):]
    after = parse(patched)
    require(len(after) == len(nodes), 'Devicetree node count changed.')
    renamed = parent + '/' + new
    for before, now in zip(nodes, after):
        expected = renamed + before['path'][len(path):] if (before['path'] == path or before['path'].startswith(path + '/')) \
            else before['path']
        require(now['path'] == expected, f'Unexpected node path {now["path"]} (expected {expected}).')
        props = dict(before['props'])
        if before['path'] == path:
            props['name'] = value.replace(old.encode('ascii'), new.encode('ascii'), 1)
        require(now['props'] == props, f'{now["path"]}: properties changed beyond the rename.')
    require(len(patched) == len(blob), 'Devicetree size changed.')
    return patched


def apply_patches(blob: bytes, patches: list[dict]) -> bytes:
    """Apply reviewed patches from a target's devicetree-patches.json (add a property, or extend a compatible list)."""
    for patch in patches:
        nodes = parse(blob)
        if patch['kind'] == 'append-compatible':
            blob = append_compatible(blob, patch['node'], patch['entry'])
            continue
        if patch['kind'] == 'rename-node':
            blob = rename_node(blob, patch['node'], patch['old'], patch['new'])
            continue
        if patch['kind'] == 'replace-string-entry':
            blob = replace_string_entry(blob, patch['node'], patch['property'], patch['old'], patch['new'])
            continue
        if patch['kind'] == 'replace-bytes':
            # Only ever with a powered touch kernel (requires_touch_power; kernel_touch_17.require_chestnut_patch pins
            # the one allowed entry before a bundle build applies it).
            require(patch.get('requires_touch_power') is True, f"{patch['id']}: replace-bytes needs requires_touch_power.")
            blob = replace_property_bytes(blob, patch['node'], patch['property'], bytes.fromhex(patch['old']),
                                          bytes.fromhex(patch['new']))
            continue
        if patch['kind'] == 'add-function':
            value = function_value(phandle(nodes, patch['target_node']), patch['function'].encode('ascii'),
                                   int(patch.get('argument', 0)))
        elif patch['kind'] == 'add-property':
            # A plain value, given as hex bytes exactly as stored (NOSLEEP-1: /defaults sleep-disabled = <01000000>).
            value = bytes.fromhex(patch['value'])
            require(0 < len(value) <= 4096, f"{patch['id']}: unexpected value size {len(value)}.")
        else:
            raise ValueError(f"Unknown devicetree patch kind {patch['kind']!r}")
        blob = add_property(blob, patch['node'], patch['property'], value)
    return blob


# 'realkeybag' (78 section 49, Route 1, EXPERIMENTAL, not wired to any boot yet): like 'keybag' but real persistent Data
# Protection — the no-effaceable-storage property is DROPPED (effaceable returns, kernel hold H3 un-held) and the kernel
# carries the H6R Route-1 extension (the internal NVMe container may mount read-write, not only the RAM xART disk).
SEP_STAGES = (None, 'sep', 'keybag', 'realkeybag')


def swap_patches(patches: list[dict], *, pmu: bool, touch_power: bool, sep_stage: str | None = None,
                 modem: bool = False) -> list[dict]:
    """The devicetree-patches.json entries an iOS 17 kernel-swap bundle applies: enabled ones, requires_pmu only with a
    --pmu kernel, requires_touch_power only with a touch kernel that powers the touch chip (kernel_touch_17
    POWERED_TOUCH_VARIANTS). build_kernel_swap_sshrd and boot17.enabled_swap_devicetree_patches both use this one
    filter, so the storage build's reuse check can never disagree with the bundle it built.

    sep_stage (77-sep-storage-plan.md; boot17.STORAGE_SEP): None = the SEP-less boot; 'sep' = the SEP is started on the
    storage boot; 'keybag' = SEP + RAM system keybag; 'realkeybag' = Route 1, real persistent keybag (no NOEFF). Entries
    with `sep_stages` (a list of stage names, null for None) apply only in those stages: NOSEP-1 only without the SEP,
    the no-effaceable-storage property only with 'keybag' (never 'realkeybag', where effaceable must return).

    modem (78-baseband-plan.md; the kernel receipt's 'modem'): entries with `modem_off_only` (P1-hold-baseband) are
    left out on the modem stage, so AppleBasebandN71 matches the phone's baseband node."""
    require(sep_stage in SEP_STAGES, f'Unknown SEP stage {sep_stage!r}.')
    return [p for p in patches if p.get('enabled', True) and (not p.get('requires_pmu') or pmu)
            and (not p.get('requires_touch_power') or touch_power)
            and ('sep_stages' not in p or sep_stage in p['sep_stages'])
            and not (modem and p.get('modem_off_only'))]
