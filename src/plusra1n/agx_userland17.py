"""iOS 17 storage boot: the A9 Metal user driver (AGXMetalA9) on disk1s8.

The iOS 17 system ships AGXMetalA10.bundle only; the A9 GPU kernel driver (AGXAcceleratorG5P_C0, `--gpu`) names
`AGXMetalA9` as its Metal plug-in, so no process gets a Metal device and CoreAnimation draws without the GPU (no blur,
"slide show" animations on boot 51). The iOS 16.7.16 AGXMetalA9 passed metaltest 30/0 under iOS 17 RAM-only on
2026-12-05 (REHOST.md, GPU userland runs 1-5) with libagxshim.dylib providing what Metal 17 removed.

This stage builds the bundle for the full system:
- the driver gets `LC_LOAD_DYLIB @loader_path/libagxshim.dylib` (in the load-command padding) and its one import Metal 17
  no longer exports (`_copyAndNullifyRefsInDescriptor`) is bound to that dylib, so every process that loads the driver
  loads the shim with it (no DYLD_* variables, works for launchd daemons). Every changed byte is checked against the
  pinned profile before it is written;
- two loads in the driver are moved from MTLTextureDescriptorPrivate+0xb8 to +0xc0 (`code_patches`): Metal 17 inserted
  colorSpaceConversionMatrix before resolvedUsage/cpuCacheMode/storageMode, so storageMode moved from +0xb8 to +0xc0
  (-[MTLTextureDescriptorInternal setStorageMode:] stores at +0xb8 in Metal 16 0x181a30e78, at +0xc0 in Metal 17
  0x187a72a10). Unpatched, the 16 driver reads cpuCacheMode as the storage mode, never sees a memoryless texture, and
  puts memoryless attachments (resource ID 0) into the kernel resource list: AGXG5P rejects the whole command buffer
  (kIOGPUCommandBufferCallbackErrorInvalidResource, metaltest -R R8b/R8d, CoreAnimation on boot 59);
- the driver is re-signed ad hoc (ldid) and its cdhash must equal the pinned one; the shim is used as is (pinned);
- the result is a root-owned tar of one NEW folder, /System/Library/Extensions/AGXMetalA9.bundle. Nothing the iOS 17
  system already has is replaced; removing that folder undoes the change.
Mac only here; install17 `gpu` / `gpu-remove` put it on (or take it off) disk1s8 from the iOS 16 SSH ramdisk."""

import hashlib
import shutil
import struct
import subprocess
import tarfile
import tempfile
from pathlib import Path

from .core import Project, load_json, require

PROFILE = 'agx-userland-17.json'
RESEARCH = Path.home() / 'Developer/plusra1n-research/ios17'
STAGE = 'install17-gpu'
BUNDLE = 'AGXMetalA9.bundle'

MH_MAGIC_64 = 0xfeedfacf
LC_SEGMENT_64 = 0x19
LC_SYMTAB = 0x2
LC_LOAD_DYLIB = 0xc
DYLIB_COMMANDS = (0xc, 0x80000018, 0x8000001f, 0x80000023)   # LOAD, LOAD_WEAK, REEXPORT, LOAD_UPWARD
N_UNDF_EXT = 0x01


def load_profile(project: Project) -> dict:
    board = project.target.split('-')[0]
    path = project.root / 'profiles/targets' / f'{board}-21H461' / PROFILE
    require(path.is_file(), f'No A9 Metal userland profile for {board} ({path.name}).')
    profile = load_json(path)
    require(profile.get('schema') == 1, f'{path.name}: unsupported schema {profile.get("schema")!r}.')
    return profile


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _commands(data: bytes):
    require(len(data) >= 32 and struct.unpack_from('<I', data, 0)[0] == MH_MAGIC_64, 'Not a 64-bit Mach-O.')
    ncmds, sizeofcmds = struct.unpack_from('<II', data, 16)
    off = 32
    for _ in range(ncmds):
        cmd, size = struct.unpack_from('<II', data, off)
        require(size >= 8 and off + size <= 32 + sizeofcmds, 'Malformed load command.')
        yield off, cmd, size
        off += size


def add_load_dylib(data: bytes, name: str) -> tuple:
    """Append LC_LOAD_DYLIB `name` in the header padding. Returns (bytes, the new dylib's library ordinal)."""
    out = bytearray(data)
    ncmds, sizeofcmds = struct.unpack_from('<II', out, 16)
    first = None
    dylibs = 0
    for off, cmd, _ in _commands(out):
        if cmd == LC_SEGMENT_64:
            for i in range(struct.unpack_from('<I', out, off + 64)[0]):
                fileoff = struct.unpack_from('<I', out, off + 72 + i * 80 + 48)[0]
                if fileoff and (first is None or fileoff < first):
                    first = fileoff
        elif cmd in DYLIB_COMMANDS:
            dylibs += 1
            dylib_name = out[off + struct.unpack_from('<I', out, off + 8)[0]:off + struct.unpack_from('<I', out, off + 4)[0]]
            require(dylib_name.split(b'\0')[0] != name.encode(), f'{name} is already linked.')
    encoded = name.encode() + b'\0'
    size = (24 + len(encoded) + 7) & ~7
    end = 32 + sizeofcmds
    require(first is not None and end + size <= first, 'No room for the new load command before the first section.')
    require(not any(out[end:end + size]), 'The load-command padding is not empty.')
    out[end:end + size] = struct.pack('<IIIIII', LC_LOAD_DYLIB, size, 24, 2, 0x10000, 0x10000) + encoded.ljust(size - 24, b'\0')
    struct.pack_into('<II', out, 16, ncmds + 1, sizeofcmds + size)
    return bytes(out), dylibs + 1


def _undefined_symbol(data: bytes, symbol: str) -> list:
    hits = []
    for off, cmd, _ in _commands(data):
        if cmd == LC_SYMTAB:
            symoff, nsyms, stroff, _ = struct.unpack_from('<4I', data, off + 8)
            for i in range(nsyms):
                entry = symoff + i * 16
                strx, ntype, _, ndesc = struct.unpack_from('<IBBH', data, entry)
                if data[stroff + strx:data.index(b'\0', stroff + strx)] == symbol.encode():
                    hits.append((entry, ntype, ndesc))
    return hits


def _text_section(data: bytes) -> tuple:
    """(file offset, size, vm address) of __TEXT,__text."""
    for off, cmd, _ in _commands(data):
        if cmd == LC_SEGMENT_64:
            for i in range(struct.unpack_from('<I', data, off + 64)[0]):
                sect = off + 72 + i * 80
                if data[sect:sect + 16].rstrip(b'\0') == b'__text' and data[sect + 16:sect + 32].rstrip(b'\0') == b'__TEXT':
                    addr, size, fileoff = struct.unpack_from('<QQI', data, sect + 32)
                    return fileoff, size, addr
    require(False, 'No __TEXT,__text section.')


LDR_X_UIMM = 0xf9400000     # LDR Xt, [Xn, #imm12*8] (64-bit, unsigned offset)


def _ldr_fields(word: int) -> tuple:
    """(Rt, Rn, byte offset) of LDR Xt, [Xn, #off]; refuses any other instruction."""
    require(word & 0xffc00000 == LDR_X_UIMM, f'{word:#010x} is not LDR Xt, [Xn, #imm].')
    return word & 0x1f, (word >> 5) & 0x1f, ((word >> 10) & 0xfff) * 8


def _apply_load_offset_patch(out: bytearray, patch: dict):
    """Move one LDR from the 16 descriptor field offset to the 17 one. Only the immediate may change."""
    at, vaddr = int(patch['offset'], 16), int(patch['vaddr'], 16)
    old, new = int(patch['old'], 16), int(patch['new'], 16)
    fileoff, size, addr = _text_section(bytes(out))
    require(fileoff <= at and at + 4 <= fileoff + size and at % 4 == 0 and addr + at - fileoff == vaddr,
            f"Code patch {patch['offset']}: not the pinned instruction at {patch['vaddr']} in __TEXT,__text.")
    found = struct.unpack_from('<I', out, at)[0]
    require(found == old, f"Code patch {patch['offset']}: found {found:#010x}, expected {old:#010x}.")
    (rt, rn, from_off), (rt2, rn2, to_off) = _ldr_fields(old), _ldr_fields(new)
    require((rt, rn) == (rt2, rn2) and from_off == int(patch['from_field'], 16) and to_off == int(patch['to_field'], 16),
            f"Code patch {patch['offset']}: the new word changes more than the field offset.")
    struct.pack_into('<I', out, at, new)


def patch_driver(data: bytes, spec: dict) -> bytes:
    """The unsigned patched driver: shim linked, the one import re-bound to it, the texture storage-mode loads moved to
    the Metal 17 descriptor layout. Every changed byte is checked first."""
    require(sha256_bytes(data) == spec['input_sha256'],
            f"{spec['name']} is not the pinned 16.7.16 driver (sha256 {sha256_bytes(data)[:16]}…).")
    out, ordinal = add_load_dylib(data, spec['add_dylib'])
    require(ordinal == spec['new_library_ordinal'] and ordinal <= 15,
            f'The shim would be library ordinal {ordinal}, the profile says {spec["new_library_ordinal"]}.')
    out = bytearray(out)
    bind = spec['bind_opcode']
    at, old, new = int(bind['offset'], 16), int(bind['old'], 16), int(bind['new'], 16)
    require(out[at] == old, f'Bind opcode at {bind["offset"]} is {out[at]:#04x}, expected {old:#04x}.')
    require(new == 0x10 | ordinal, f'The new bind opcode {new:#04x} does not select ordinal {ordinal}.')
    out[at] = new
    hits = _undefined_symbol(bytes(out), spec['symbol'])
    require(len(hits) == 1, f"{spec['symbol']}: expected one symbol-table entry, found {len(hits)}.")
    entry, ntype, ndesc = hits[0]
    nlist = spec['nlist']
    require(entry == int(nlist['offset'], 16) and ntype == N_UNDF_EXT and ndesc == int(nlist['old_desc'], 16)
            and ndesc >> 8 == spec['old_library_ordinal'],
            f"{spec['symbol']}: symbol-table entry {entry:#x} (type {ntype:#x}, desc {ndesc:#06x}) is not the pinned one.")
    new_desc = int(nlist['new_desc'], 16)
    require(new_desc >> 8 == ordinal and new_desc & 0xff == ndesc & 0xff, 'The new n_desc changes more than the library.')
    struct.pack_into('<H', out, entry + 6, new_desc)
    for patch in spec['code_patches']:
        _apply_load_offset_patch(out, patch)
    result = bytes(out)
    require(sha256_bytes(result) == spec['patched_sha256_unsigned'],
            f'Patched driver sha256 {sha256_bytes(result)[:16]}… differs from the pinned result.')
    return result


def cdhash(path: Path) -> str:
    from .sshrd import parse_cdhash
    info = subprocess.run(['codesign', '-dvvv', str(path)], capture_output=True, text=True)
    return parse_cdhash(info.stderr + info.stdout)


def sign_driver(project: Project, unsigned: bytes, spec: dict, folder: Path) -> Path:
    """Ad hoc signature (ldid, identifier = file name as for every other plusra1n program); the cdhash must be the pinned one."""
    for tool in ('ldid', 'codesign'):
        require(shutil.which(tool) is not None, f'{tool} is needed to sign {spec["name"]}.')
    binary = folder / spec['identifier']
    binary.write_bytes(unsigned)
    project.run(['ldid', '-S', binary], label=f'ldid: sign {spec["name"]} ad hoc')
    info = subprocess.run(['codesign', '-dvvv', str(binary)], capture_output=True, text=True)
    require(f"Identifier={spec['identifier']}\n" in info.stderr, f"{spec['name']}: signed identifier changed.")
    found = cdhash(binary)
    require(found == spec['output_cdhash'], f"{spec['name']}: cdhash {found} differs from the pinned {spec['output_cdhash']}.")
    return binary


def _extract(tar: Path, members: list, dest: Path):
    with tarfile.open(tar) as archive:
        wanted = [m for m in archive.getmembers() if m.isfile() and m.name.lstrip('./') in members]
        archive.extractall(dest, members=wanted, filter='data')


def build_agx17(project: Project, source: Path = None) -> dict:
    """Mac side: the bundle tar for disk1s8 and the two cdhashes the storage-boot trust cache needs."""
    profile = load_profile(project)
    spec, shim = profile['driver'], profile['shim']
    source = Path(source or RESEARCH).expanduser() / profile['source']['research_stage']
    bundle_tar, shim_tar = source / profile['source']['bundle_tar'], source / profile['source']['shim_tar']
    require(bundle_tar.is_file() and shim_tar.is_file(), f'Research GPU stage not found under {source}.')
    out = project.work / 'storage-boot' / 'agx'
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    with tempfile.TemporaryDirectory(dir=project.work) as tmp:
        tmp = Path(tmp)
        names = [f'{BUNDLE}/{name}' for name in [spec['name'], *profile['bundle_files']]]
        _extract(bundle_tar, names, tmp / 'in')
        _extract(shim_tar, [shim['name']], tmp / 'in')
        bundle = tmp / 'in' / BUNDLE
        present = sorted(str(p.relative_to(bundle)) for p in bundle.rglob('*') if p.is_file())
        require(present == sorted([spec['name'], *profile['bundle_files']]),
                f'The research bundle does not hold exactly the pinned files ({len(present)} found).')
        for name, digest in profile['bundle_files'].items():
            require(sha256_bytes((bundle / name).read_bytes()) == digest, f'{BUNDLE}/{name} differs from the pinned file.')
        shim_path = tmp / 'in' / shim['name']
        require(sha256_bytes(shim_path.read_bytes()) == shim['sha256'], f"{shim['name']} differs from the pinned file.")
        require(cdhash(shim_path) == shim['cdhash'], f"{shim['name']}: cdhash differs from the pinned one.")
        require(cdhash(bundle / spec['name']) == spec['input_cdhash'], f"{spec['name']}: input cdhash differs.")
        unsigned = patch_driver((bundle / spec['name']).read_bytes(), spec)
        sign = tmp / 'sign'
        sign.mkdir()
        signed = sign_driver(project, unsigned, spec, sign)
        shutil.copyfile(signed, bundle / spec['name'])
        shutil.copyfile(shim_path, bundle / shim['name'])
        for path in [bundle, *bundle.rglob('*')]:
            path.chmod(0o755 if path.is_dir() else 0o644)
        tar = out / 'agx-userland17.tar'
        project.run([project.tool('gtar'), '--format=posix', '--no-xattrs', '--no-acls', '--owner=0', '--group=0',
                     '--numeric-owner', '--sort=name', '--mtime=2026-12-05 00:00:00Z',
                     '--pax-option=exthdr.name=%d/PaxHeaders/%f,delete=atime,delete=ctime', '-cf', tar, '-C', tmp / 'in', BUNDLE],
                    timeout=300, label='gtar: AGXMetalA9.bundle (root-owned)')
        sizes = {f'{BUNDLE}/{p.relative_to(bundle)}': p.stat().st_size for p in sorted(bundle.rglob('*')) if p.is_file()}
    return {'tar': tar, 'tar_sha256': sha256_bytes(tar.read_bytes()), 'sizes': sizes,
            'cdhashes': {f"agx17:{spec['name']}": spec['output_cdhash'], f"agx17:{shim['name']}": shim['cdhash']},
            'folder': profile['install_folder']}


def installed_cdhashes(project: Project) -> dict:
    """The cdhashes to trust on the storage boot: only while install17 `gpu` is recorded and not removed.
    Keyed `name=cdhash`: the storage-boot record keeps only these keys (boot17 `agx_userland`) and the boot compares
    them, so a storage bundle built before a re-install with new cdhashes is refused instead of booting with
    AGXMetalA9 untrusted (no Metal device)."""
    record = project.read_state()['stages'].get(STAGE)
    if not record or record.get('removed'):
        return {}
    return {f'{name}={digest}': digest for name, digest in (record.get('cdhashes') or {}).items()}
