"""Research: an iOS 16.x A9 kernel with the KPP monitor removed (otherwise byte-identical).

Why (docs/research/CELLULAR.md): the baseband drivers need ~22 KB of writable data and ~415 KB of code; with the KPP
monitor running, only space that is already writable can hold donor data, and the phone's kernel doesn't have enough
of it. Without the monitor nothing enforces the read-only regions on A9 (PongoOS-based tools boot A9 kernels this way).
The 6s Plus iBEC already boots a monitor-less kernelcache without any patch (docs/research/ios17/IBEC_NO_KPP.md).

This builder takes another target's packaged kernel (e.g. n66ap-20H392), drops the 0xC000 monitor trailer from its
complzss payload, and checks that the kernel it decodes to is unchanged. The result is recorded as this target's kernel
stage, so `boot ios16-sshrd --kernel-from <this target>` (on the 16.1 target) boots it, RAM only, through the same
kernel-test path that is hardware-verified for the 16.7.16 kernel. The normal 16.x boots are not affected.
"""
import hashlib
import shutil
import tempfile
from pathlib import Path

from .console import say
from .core import Project, publish_replacing, require
from .img4 import children, im4p_type, pack


def strip_monitor(im4p: bytes) -> tuple[bytes, dict]:
    """Return the IM4P with the complzss KPP trailer removed, plus what was removed."""
    from .kernel_image import lzss_layout
    rows = children(im4p)
    require(len(rows) == 4 and rows[0][1] == b'IM4P' and rows[3][0] == 4, 'Unexpected A9 kernel IM4P layout.')
    header, stream, trailer = lzss_layout(rows[3][1])          # requires header + stream + 0xC000 Mach-O trailer
    field = rows[3][1][:len(rows[3][1]) - len(trailer)]
    require(field.endswith(stream) and len(field) == len(rows[3][1]) - 0xC000, 'Could not separate the monitor trailer.')
    out = pack(0x30, b''.join(pack(4, field) if index == 3 else row[2] for index, row in enumerate(rows)))
    return out, {'monitor_removed_sha256': hashlib.sha256(trailer).hexdigest(), 'lzss_packed_size': header['packed']}


def build_nokpp_kernel(project: Project) -> dict:
    source_target = project.profile.get('kernel_from_target')
    require(project.research and source_target, 'This builder is for the no-KPP kernel research targets.')
    source = Project(project.root, source_target)
    require(source.profile['device'] == project.profile['device'], 'The source kernel is for another phone board.')
    version = source.profile['target']['version']
    require('kernel' in source.read_state()['stages'],
            f'The iOS {version} kernel isn\'t built yet. Select iOS {version} in the app and run its "Build kernel" '
            'step first, then try this boot again.')
    kstage = source.stage('kernel')
    original = Path(kstage['im4p']).read_bytes()
    require(hashlib.sha256(original).hexdigest() == kstage['im4p_sha256'], f'{source_target} kernel IM4P changed.')
    payload, info = strip_monitor(original)
    require(im4p_type(payload) == im4p_type(original), 'The IM4P type changed.')
    parent = project.work / 'build'
    parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='nokpp-kernel-', dir=parent))
    try:
        images = work / 'images'
        images.mkdir()
        (images / 'kernelcache.im4p').write_bytes(payload)
        decoded = work / 'decoded.raw'
        project.run([project.tool('img4'), '-i', images / 'kernelcache.im4p', '-o', decoded])
        raw_sha256 = hashlib.sha256(decoded.read_bytes()).hexdigest()
        require(raw_sha256 == kstage['raw_sha256'], 'Removing the monitor changed the decoded kernel; refusing.')
        decoded.unlink()
        destination = project.output / 'kernel'
        kept = publish_replacing(images, destination)
        if kept:
            say(f'Previous kernel kept aside (not deleted): {kept}', 'info')
    except BaseException:
        say(f'Build workspace retained: {work}', 'info')
        raise
    shutil.rmtree(work, ignore_errors=True)
    final = destination / 'kernelcache.im4p'
    record = {'im4p': str(final), 'im4p_sha256': hashlib.sha256(payload).hexdigest(), 'raw_sha256': raw_sha256,
              'monitor': None, 'kernel_from_target': source_target, 'source_im4p_sha256': kstage['im4p_sha256'], **info}
    project.record('kernel', record)
    say(f'iOS {version} kernel without the KPP monitor is ready (kernel itself unchanged): {final}', 'success')
    return record
