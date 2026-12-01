"""Compress a source-rebuilt kernel and preserve clean IPSW IM4P metadata.

Two containers are supported:
- A10 (iPhone 7 / HC3): LZFSE IM4P, 5 fields, no trailer.
- A7-A9 (n66): `complzss` IM4P, 4 fields, LZSS stream followed by the 0xC000-byte KPP
  monitor (a Mach-O). The trailer is kept byte for byte from the same IPSW kernel, so the
  monitor always matches the kernel build it was shipped with.
"""

from .console import say

import ctypes
import hashlib
import plistlib
import struct
import tempfile
import zlib
from pathlib import Path

from .core import digest_file, load_json, publish_directory, require, save_json
from .assets import bootstrap_ticket
from .firmware import resource
from .img4 import children, pack, split_image, ticket_hash, wrap


def captured_ticket_unchanged(ticket: bytes, capture: dict) -> bool:
    """Integrity of the captured device IM4M: its recorded SHA-256 (all new captures), else the legacy
    iPhone 7 rule where the Preboot hash was the SHA-384 of this same ticket."""
    import hashlib
    if capture.get('ticket_sha256'):
        return hashlib.sha256(ticket).hexdigest() == capture['ticket_sha256']
    return ticket_hash(ticket, 96) == capture['preboot_hash']


def compress(data):
    lib = ctypes.CDLL('/usr/lib/libcompression.dylib')
    for name in ['compression_encode_buffer', 'compression_decode_buffer']:
        fn = getattr(lib, name)
        fn.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_int]
        fn.restype = ctypes.c_size_t
    source = ctypes.create_string_buffer(data)
    output = ctypes.create_string_buffer(len(data) + 65536)
    count = lib.compression_encode_buffer(output, len(output), source, len(data), None, 0x891)
    require(0 < count < len(data), 'LZFSE_SMALL compression failed.')
    encoded = output.raw[:count]
    require(encoded.startswith(b'bvx2') and encoded.endswith(b'bvx$'), 'Unexpected LZFSE_SMALL stream.')
    decoded = ctypes.create_string_buffer(len(data))
    length = lib.compression_decode_buffer(decoded, len(data), output, count, None, 0x891)
    require(length == len(data) and decoded.raw == data, 'Native decompression differs from the rebuilt kernel.')
    return encoded


LZSS_HEADER = 0x180
KPP_SIZE = 0xC000
MACHO_ARM64 = bytes.fromhex('cffaedfe0c000001')


def lzss_layout(field: bytes):
    """Split a complzss payload into (header fields, stream, trailer) after checking every rule."""
    require(field.startswith(b'complzss') and len(field) >= LZSS_HEADER, 'Not a complzss kernel payload.')
    magic, adler, size, packed, reserved = struct.unpack('>8sIIII', field[:24])
    require(reserved == 1, f'Unexpected complzss header word {reserved} (Apple A9 kernels use 1).')
    require(not any(field[24:LZSS_HEADER]), 'complzss header padding is not zero.')
    require(LZSS_HEADER + packed + KPP_SIZE == len(field),
            f'complzss payload is not header + stream + 0x{KPP_SIZE:x} KPP trailer.')
    trailer = field[LZSS_HEADER + packed:]
    require(trailer.startswith(MACHO_ARM64), 'The KPP trailer is not an arm64 Mach-O.')
    return {'adler32': adler, 'size': size, 'packed': packed}, field[LZSS_HEADER:LZSS_HEADER + packed], trailer


def bpatch(base: bytes, data: bytes) -> str:
    """kerneldiff's text format: one line per changed byte (offset, old, new)."""
    require(len(base) == len(data), 'An LZSS repack via img4 -P needs the rebuilt kernel to keep the IPSW kernel size.')
    lines = ['#AMFI\n\n']
    lines += [f'0x{i:x} 0x{x:x} 0x{y:x}\n' for i, (x, y) in enumerate(zip(base, data)) if x != y]
    return ''.join(lines)


def lzss_payload(project, data, source, work):
    """Repack like SSHRD_Script: img4 decodes the IPSW IM4P, applies a bpatch and re-encodes LZSS,
    keeping the KPP extra. Every field of the result is then checked against the source."""
    fields = children(source)
    require(len(fields) == 4 and fields[0][1] == b'IM4P' and fields[1][1] == b'krnl' and fields[3][0] == 4,
            'Unexpected original IPSW kernel container (A9 complzss).')
    original, _, trailer = lzss_layout(fields[3][1])
    source_file, base_file, patch_file, out_file = (work / n for n in
        ('source.im4p', 'pristine.raw', 'kernel.bpatch', 'kernelcache.im4p'))
    source_file.write_bytes(source)
    project.run([project.tool('img4'), '-i', source_file, '-o', base_file])
    base = base_file.read_bytes()
    require(len(base) == original['size'] and zlib.adler32(base) == original['adler32'],
            'img4 decoded the IPSW kernel to bytes that do not match its own complzss header.')
    patch_file.write_text(bpatch(base, data))
    project.run([project.tool('img4'), '-i', source_file, '-o', out_file, '-T', 'rkrn', '-P', patch_file])
    payload = out_file.read_bytes()
    out = children(payload)
    require(len(out) == 4 and out[0][2] == fields[0][2] and out[1][2] == pack(0x16, b'rkrn') and
            out[2][2] == fields[2][2] and out[3][0] == 4, 'Repacked IM4P fields differ from the IPSW kernel.')
    header, _, new_trailer = lzss_layout(out[3][1])
    require(header['size'] == len(data) and header['adler32'] == zlib.adler32(data),
            'Repacked complzss header does not describe the rebuilt kernel.')
    require(new_trailer == trailer, 'The KPP trailer changed during repacking.')
    info = {'container': 'complzss+kpp', 'lzss_packed_size': header['packed'], 'adler32': f"{header['adler32']:08x}",
            'kpp_trailer_sha256': hashlib.sha256(trailer).hexdigest(), 'kpp_trailer_from': 'ipad_target IPSW kernel',
            'bpatch_changed_bytes': sum(1 for x, y in zip(base, data) if x != y)}
    for name in ('source.im4p', 'pristine.raw', 'kernel.bpatch'):
        (work / name).unlink()
    return payload, info


def package(project, raw):
    lock = load_json(project.profile_path('kernel-reference.json'))
    data = raw.read_bytes()
    raw_sha256 = hashlib.sha256(data).hexdigest()
    research = lock['raw_sha256'] is None
    if research:
        require(project.research, 'Kernel acceptance hash is not pinned for this target.')
        project.research_record('kernel/raw_sha256', raw_sha256)
    else:
        require(len(data) == lock['raw_size'] and raw_sha256 == lock['raw_sha256'], 'HC3 raw acceptance hash mismatch.')
    source = resource(project, 'ipad_target', 'KernelCache').read_bytes()
    fields = children(source)
    if len(fields) == 4 and fields[3][1].startswith(b'complzss'):
        return package_lzss(project, raw, data, raw_sha256, source, research)
    require(len(fields) == 5 and fields[0][1] == b'IM4P' and fields[1][1] == b'krnl' and
            fields[3][0] == 4 and fields[3][1].startswith(b'bvx2'), 'Unexpected original IPSW kernel container.')
    encoded = compress(data)
    payload = pack(0x30, b''.join(pack(0x16, b'rkrn') if i == 1 else pack(4, encoded) if i == 3 else row[2]
                                  for i,row in enumerate(fields)))
    im4p_sha256 = hashlib.sha256(payload).hexdigest()
    if research:
        project.research_record('kernel/im4p_sha256', im4p_sha256)
    else:
        require(im4p_sha256 == lock['im4p_sha256'],
                'Raw HC3 matches, but compressed IM4P differs. Check compressor/toolchain versions before publishing.')
    capture = project.read_state()['stages'].get('capture')
    if capture:
        ticket = Path(capture['ticket']).read_bytes()
        require(captured_ticket_unchanged(ticket, capture), 'Captured device IM4M changed.')
        ticket_kind = 'captured-device'
    else:
        ticket = bootstrap_ticket(project)
        ticket_kind = 'temporary-bootstrap-preset'
    image = wrap(payload, ticket)
    digest = hashlib.sha256(image).hexdigest()
    destination = project.work / 'kernel-source' / digest
    if not destination.exists():
        destination.parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix='.pack-', dir=destination.parent))
        path = staging / 'kernelcache.img4'
        path.write_bytes(image)
        try:
            first, second = staging / 'img4-decoded.raw', staging / 'img4tool-decoded.raw'
            project.run([project.tool('img4'), '-i', path, '-o', first])
            project.run([project.tool('img4tool'), '-e', '-o', second, path])
            require(first.read_bytes() == second.read_bytes() == data, 'Independent IMG4 decoders disagree with HC3.')
            require(split_image(path.read_bytes()) == (payload, ticket), 'Final IMG4 metadata or ticket changed.')
            record = {'mode': 'source-rebuilt', 'image': str(destination / 'kernelcache.img4'),
                      'image_hashes': digest_file(path), 'raw_sha256': raw_sha256,
                      'im4p_sha256': im4p_sha256, 'clean_rebuild_complete': True, 'research_unverified': research,
                      'ticket_kind': ticket_kind, 'raw': str(raw), 'decoder_checks_passed': True}
            save_json(staging / 'receipt.json', record)
            publish_directory(staging, destination)
        except BaseException:
            import shutil
            shutil.rmtree(staging, ignore_errors=True)
            raise
    else:
        record = load_json(destination / 'receipt.json')
        require((destination / 'kernelcache.img4').read_bytes() == image, 'Existing source-built image changed.')
    project.record('kernel', record)
    if research:
        say(f'RESEARCH kernel packaged for {project.target}: UNVERIFIED, boot-test it and pin the hashes once it works.', 'warning')
    else:
        say('Source-built HC3 accepted: raw kernel and complete compressed IM4P are byte-identical to the reference.', 'success')
    say(f'Generated image: {destination / "kernelcache.img4"}', 'info')
    return record


def package_lzss(project, raw, data, raw_sha256, source, research):
    """A9: publish the verified IM4P; wrap it in IMG4 only once a ticket exists (capture)."""
    require(research, 'A9 kernel packaging is research-only until a boot test pins its hashes.')
    parent = project.work / 'kernel-source'
    parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix='.pack-', dir=parent))
    try:
        payload, info = lzss_payload(project, data, source, staging)
        im4p_sha256 = hashlib.sha256(payload).hexdigest()
        project.research_record('kernel/im4p_sha256', im4p_sha256)
        im4p = staging / 'kernelcache.im4p'
        first, second = staging / 'img4-decoded.raw', staging / 'img4tool-decoded.raw'
        project.run([project.tool('img4'), '-i', im4p, '-o', first])
        project.run([project.tool('img4tool'), '-e', '-o', second, im4p])
        require(first.read_bytes() == second.read_bytes() == data, 'Independent decoders disagree with the rebuilt kernel.')
        first.unlink(); second.unlink()
        capture = project.read_state()['stages'].get('capture')
        ticket, ticket_kind = None, None
        if capture:
            ticket = Path(capture['ticket']).read_bytes()
            require(captured_ticket_unchanged(ticket, capture), 'Captured device IM4M changed.')
            ticket_kind = 'captured-device'
        image = None
        if ticket is not None:
            image = staging / 'kernelcache.img4'
            image.write_bytes(wrap(payload, ticket))
            require(split_image(image.read_bytes()) == (payload, ticket), 'Final IMG4 metadata or ticket changed.')
        record = {'mode': 'source-rebuilt', 'raw_sha256': raw_sha256, 'raw': str(raw), 'im4p_sha256': im4p_sha256,
                  'research_unverified': True, 'decoder_checks_passed': True, 'ticket_kind': ticket_kind,
                  'clean_rebuild_complete': True, **info}   # same meaning as package(): built from the full stage chain
        destination = parent / ('im4p-' + im4p_sha256 if image is None else hashlib.sha256(image.read_bytes()).hexdigest())
        record['im4p'] = str(destination / 'kernelcache.im4p')
        record['image'] = str(destination / 'kernelcache.img4') if image is not None else None
        if image is not None:
            record['image_hashes'] = digest_file(image)
        save_json(staging / 'receipt.json', record)
        if destination.exists():
            require((destination / 'kernelcache.im4p').read_bytes() == payload, 'Existing packaged IM4P changed.')
            import shutil
            shutil.rmtree(staging, ignore_errors=True)
            record = load_json(destination / 'receipt.json')
        else:
            publish_directory(staging, destination)
    except BaseException:
        import shutil
        shutil.rmtree(staging, ignore_errors=True)
        raise
    project.record('kernel', record)
    say(f"RESEARCH A9 kernel packaged (LZSS + KPP trailer kept): UNVERIFIED. IM4P {im4p_sha256[:16]}...", 'warning')
    if record['image'] is None:
        say('No IMG4 yet: this phone has no captured IM4M. The IM4P is wrapped with the ticket after capture.', 'info')
    say(f"Generated: {record['image'] or record['im4p']}", 'info')
    return record
