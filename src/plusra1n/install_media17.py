"""iOS 17.7.11 install media on the Mac (INSTALL_PLAN.md M1/M2, inputs for M3), without `hdiutil convert`.

Only the needed IPSW members are downloaded (pzb partial download) and each is checked against the pinned BuildManifest's
SHA-384 digest. The OS image (UDIF) is decoded in-process straight to its raw APFS container (`root.dmg`, what the
16.1 SSH ramdisk's `apfs_invert` takes), so the Mac never holds a second converted copy. The two Cryptex images are
attached read-only and archived like the iOS 16 media; their trust caches are kept for the merged trust cache.
Nothing here touches the phone."""

import ctypes
import os
import plistlib
import shutil
import struct
import tempfile
import zlib
from pathlib import Path

from .console import progress, say
from .core import Project, digest_file, load_json, require, save_json
from .firmware import safe_member, select_identity
from .install_media import apfs_size, archive_entries
from .sshrd import attached
from .trustcache import im4p_trustcache_payload, merge_trustcaches

SECTOR = 512
CHUNK_ZERO, CHUNK_RAW, CHUNK_IGNORE = 0x0, 0x1, 0x2
CHUNK_ZLIB, CHUNK_LZFSE, CHUNK_COMMENT, CHUNK_END = 0x80000005, 0x80000007, 0x7ffffffe, 0xffffffff
COMPRESSION_LZFSE = 0x801


def media_folder17(project: Project) -> Path:
    return project.work / 'install-media'


# ---------------------------------------------------------------------------------------------------------------- UDIF

def _lzfse_decoder():
    lib = ctypes.CDLL('/usr/lib/libcompression.dylib')
    fn = lib.compression_decode_buffer
    fn.restype = ctypes.c_size_t
    fn.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_int]

    def decode(data: bytes, size: int) -> bytes:
        out = ctypes.create_string_buffer(size)
        got = fn(out, size, data, len(data), None, COMPRESSION_LZFSE)
        require(got == size, f'LZFSE chunk decoded to {got} bytes, expected {size}.')
        return out.raw
    return decode


def udif_partitions(path: Path) -> tuple:
    """(koly info, [(name, first_sector, sector_count, [chunks])]) of a UDIF image."""
    with open(path, 'rb') as handle:
        handle.seek(-512, 2)
        tail = handle.read(512)
        require(tail[:4] == b'koly', 'Not a UDIF image (no koly trailer).')
        data_fork_offset, = struct.unpack('>Q', tail[0x18:0x20])
        xml_offset, xml_length = struct.unpack('>QQ', tail[0xd8:0xe8])
        handle.seek(xml_offset)
        plist = plistlib.loads(handle.read(xml_length))
    parts = []
    for entry in plist['resource-fork']['blkx']:
        data = entry['Data']
        signature, _, first, count, table_offset = struct.unpack('>4sIQQQ', data[:32])
        require(signature == b'mish', 'Unexpected blkx block.')
        chunks = []
        number, = struct.unpack('>I', data[0xc8:0xcc])
        for index in range(number):
            kind, _, start, sectors, offset, length = struct.unpack('>IIQQQQ', data[0xcc + 40 * index:0xcc + 40 * (index + 1)])
            chunks.append((kind, start, sectors, table_offset + offset, length))
        parts.append((entry.get('Name') or entry.get('CFName') or '', first, count, chunks))
    return {'data_fork_offset': data_fork_offset}, parts


def udif_apfs_to_raw(source: Path, target: Path) -> int:
    """Decode the image's single Apple_APFS partition to a raw container file. Returns its size."""
    info, parts = udif_partitions(source)
    apfs = [p for p in parts if 'Apple_APFS' in p[0]]
    require(len(apfs) == 1, f'Expected one Apple_APFS partition in the OS image, found {len(apfs)}.')
    name, first, count, chunks = apfs[0]
    size = count * SECTOR
    require(shutil.disk_usage(target.parent).free >= size + 1024**3, 'Not enough free space on the Mac for the raw container.')
    lzfse = _lzfse_decoder()
    base = info['data_fork_offset']
    written = 0
    with open(source, 'rb') as src, open(target, 'xb') as dst:
        for kind, start, sectors, offset, length in chunks:
            if kind in (CHUNK_COMMENT, CHUNK_END):
                continue
            out_size = sectors * SECTOR
            require(start * SECTOR == written, f'UDIF chunks are not contiguous at sector {start}.')
            if kind in (CHUNK_ZERO, CHUNK_IGNORE):
                dst.seek(out_size, 1)
            else:
                src.seek(base + offset)
                data = src.read(length)
                require(len(data) == length, 'The OS image ended early.')
                if kind == CHUNK_RAW:
                    block = data
                elif kind == CHUNK_LZFSE:
                    block = lzfse(data, out_size)
                elif kind == CHUNK_ZLIB:
                    block = zlib.decompress(data)
                else:
                    raise AssertionError(f'Unsupported UDIF chunk type {kind:#x}.')
                require(len(block) == out_size, 'A UDIF chunk decoded to the wrong size.')
                dst.write(block)
            written += out_size
            if written % (256 * 1024**2) < out_size:
                progress(written / size, f'Decoding the iOS 17 system image ({written / 1024**3:.1f} / {size / 1024**3:.1f} GB)')
        require(written == size, f'Decoded {written} bytes, expected {size}.')
        dst.truncate(size)
    return size


def volume_superblock_incompat(container: Path) -> int:
    """incompatible_features of the first APFS volume superblock (APSB) in a raw container (scan of the first 64 MiB)."""
    with open(container, 'rb') as handle:
        for index in range(16384):
            block = handle.read(4096)
            if len(block) < 4096:
                break
            if block[32:36] == b'APSB':
                return struct.unpack_from('<Q', block, 56)[0]
    raise AssertionError('No APFS volume superblock found near the start of the container.')


# ---------------------------------------------------------------------------------------------------------------- fetch

def fetch_member(project: Project, url: str, member: str, staging: Path, timeout=7200) -> Path:
    name = 'member.download'
    (staging / name).unlink(missing_ok=True)
    project.run([project.tool('pzb'), '-g', safe_member(member), '-o', name, url], cwd=staging, timeout=timeout)
    path = staging / name
    require(path.is_file() and path.stat().st_size > 0, f'Download of {member} failed.')
    return path


def check_digest(path: Path, expected: bytes, label: str):
    algorithm = {20: 'sha1', 32: 'sha256', 48: 'sha384'}.get(len(expected))
    require(algorithm is not None, f'Unsupported manifest digest for {label}.')
    require(digest_file(path, (algorithm,))[algorithm] == expected.hex(), f'{label} does not match Apple\'s BuildManifest; refusing it.')


def merge_system_trustcaches(folder: Path, artifacts: dict) -> tuple:
    """One v2 payload of the OS static + SystemOS + AppOS trust caches (INSTALL_PLAN.md M3; boot extras are added when the
    boot bundle is built). Refuses any cdhash listed twice with different attributes."""
    blobs = []
    for key, kind in (('trustcache-os', 'trst'), ('trustcache-system', 'trcs'), ('trustcache-app', 'trca')):
        found, payload = im4p_trustcache_payload((folder / artifacts[key]['filename']).read_bytes())
        require(found == kind, f'{key} is an IM4P of type {found!r}, expected {kind!r}.')
        blobs.append(payload)
    merged, report = merge_trustcaches(blobs, version=2)
    return merged, report


def prepare_install17(project: Project):
    """Fetch, verify and prepare the iOS 17.7.11 install media (root.dmg, two Cryptex archives, three trust caches)."""
    project.initialize()
    spec = load_json(project.profile_path('install17.json'))
    require(spec.get('schema') == 1, 'Unexpected install17.json.')
    source = next((row for row in project.sources if row.get('role') == 'ipad_target'), None)
    require(source is not None and source.get('url'), f'{project.target} has no pinned iOS 17 IPSW source.')
    folder = media_folder17(project)
    receipt = folder / 'media.json'
    if receipt.exists():
        record = load_json(receipt)
        for item in record['artifacts'].values():
            require(digest_file(folder / item['filename'], ('sha256',))['sha256'] == item['sha256'],
                    f"{item['filename']} changed since it was prepared; move the folder aside and prepare again.")
        say('Using verified iOS 17 install media. No device action was performed.', 'success')
        return record
    # Resumable: finished parts are recorded in progress.json and re-checked by sha256 instead of downloaded again.
    folder.mkdir(mode=0o700, exist_ok=True)
    progress_file = folder / 'progress.json'
    artifacts = load_json(progress_file, {}) if progress_file.exists() else {}
    for key, item in list(artifacts.items()):
        path = folder / item['filename']
        if not (path.is_file() and digest_file(path, ('sha256',))['sha256'] == item['sha256']):
            artifacts.pop(key)
    done = lambda key, item: (artifacts.__setitem__(key, item), save_json(progress_file, artifacts))
    if artifacts:
        say(f'Resuming: {", ".join(sorted(artifacts))} already prepared and verified.', 'success')
    staging = Path(tempfile.mkdtemp(prefix='.download-', dir=folder))
    try:
        say('iOS 17 install media: step 1 of 5 (BuildManifest)', 'info')
        manifest_path = fetch_member(project, source['url'], spec['manifest']['member'], staging, timeout=300)
        require(digest_file(manifest_path, ('sha256',))['sha256'] == spec['manifest']['sha256'],
                'The BuildManifest does not match its pinned checksum.')
        identity = select_identity(plistlib.loads(manifest_path.read_bytes()), spec['manifest']['model'])
        components = {key: identity['Manifest'][name] for key, name in spec['components'].items()}

        def get(key, label):
            component = components[key]
            member = component['Info']['Path']
            say(f'Downloading {label} ({member}) from Apple\'s IPSW…', 'info')
            path = fetch_member(project, source['url'], member, staging)
            check_digest(path, component['Digest'], label)
            return path, member

        for key in ('trustcache-os', 'trustcache-system', 'trustcache-app'):
            if key in artifacts:
                continue
            path, member = get(key, key)
            target = folder / f'{key}.im4p'
            path.replace(target)
            done(key, {'filename': target.name, 'member': member, 'size': target.stat().st_size,
                       **digest_file(target, ('sha256',))})

        root = folder / 'root.dmg'
        if 'root' not in artifacts and root.is_file() and root.stat().st_size == spec['expected']['container_size']:
            # decoded by an earlier run that stopped later on: accept it after the same checks
            say('Checking the system container from the earlier run…', 'info')
            incompat = volume_superblock_incompat(root)
            require(apfs_size(root) == root.stat().st_size and incompat & 0x30 == 0, 'The earlier root.dmg is not valid.')
            done('root', {'filename': 'root.dmg', 'member': components['root']['Info']['Path'], 'size': root.stat().st_size,
                          'volume_incompat': incompat, **digest_file(root, ('sha256',))})
        if 'root' not in artifacts:
            say('iOS 17 install media: step 2 of 5 (system image, about 5 GB)', 'info')
            os_image, member = get('root', 'the iOS 17 system image')
            say('iOS 17 install media: step 3 of 5 (decoding the system image to a raw APFS container)', 'info')
            root.unlink(missing_ok=True)
            udif_apfs_to_raw(os_image, root)
            os_image.unlink()
            size = apfs_size(root)
            require(size == spec['expected']['container_size'],
                    f'The container is {size} bytes, expected {spec["expected"]["container_size"]}.')
            incompat = volume_superblock_incompat(root)
            require(incompat & 0x30 == 0, f'The system volume has unexpected incompat flags {incompat:#x}.')
            root.chmod(0o600)
            done('root', {'filename': 'root.dmg', 'member': member, 'size': size, 'volume_incompat': incompat,
                          **digest_file(root, ('sha256',))})

        env = os.environ.copy()
        env['COPYFILE_DISABLE'] = '1'
        for number, (key, label) in enumerate((('system', 'SystemOS Cryptex'), ('app', 'AppOS Cryptex')), 4):
            if key in artifacts:
                continue
            say(f'iOS 17 install media: step {number} of 5 ({label})', 'info')
            image, member = get(key, label)
            target = folder / f'cryptex-{key}.tar.gz'
            with attached(project, image, folder / f'mount-{key}', readonly=True) as mount:
                roots = sorted(item.name for item in mount.iterdir() if item.name in {'System', 'usr', 'Library', 'Applications'})
                require(roots, f'Unexpected {label} layout.')
                excludes = [f'--exclude={p}' for p in spec.get('cryptex_exclude', []) if (mount / p).exists()]
                project.run([project.tool('gtar'), '--format=posix', '--no-xattrs', '--no-acls', '--hard-dereference',
                             '--owner=0', '--group=0', '--numeric-owner', *excludes, '-czf', target, '-C', mount,
                             *roots], timeout=3600, env=env)
            image.unlink()
            target.chmod(0o600)
            done(key, {'filename': target.name, 'member': member, 'size': target.stat().st_size,
                        'excluded': [e.split('=', 1)[1] for e in excludes],
                        **digest_file(target, ('sha256',)), 'entries': archive_entries(target)})
        say('Merging the three iOS 17 trust caches (OS, SystemOS, AppOS)…', 'info')
        merged, report = merge_system_trustcaches(folder, artifacts)
        target = folder / 'trustcache-merged.bin'
        target.write_bytes(merged)
        done('trustcache-merged', {'filename': target.name, 'size': len(merged), 'entries': report['entries'],
                                   'version': report['version'], **digest_file(target, ('sha256',))})
        record = {'schema': 1, 'version': project.profile['target']['version'], 'build': project.profile['target']['build'],
                  'role': 'ipad_target', 'manifest_sha256': spec['manifest']['sha256'], 'artifacts': artifacts}
        save_json(receipt, record)
        progress_file.unlink(missing_ok=True)
        project.record('install-media-17', {'folder': str(folder)})
        say('iOS 17 install media ready: raw root.dmg, both Cryptex archives and the three trust caches. '
            'No phone action was performed.', 'success')
        return record
    except BaseException:
        say('Preparation stopped. Incomplete files are kept for diagnosis; no receipt was written.', 'warning')
        raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)
