"""iOS 17 research: the phone's display in the re-hosted 21H461 kernel (REHOST.md "Display route decided: (c)").

Route (c): keep iOS 17's IOMobileGraphicsFamily + AppleMobileDispH9P and graft the four A9 (H8) block-driver leaf classes
and H8's SoC-profile semantics into H9P; the display PMU (Chestnut) and panel (Pinot) come from the iPhone 8 16.7.x donor.
The stages land one at a time, each behind a hold, one variable per RAM-only boot (route2/decision.md).

NAMES: the variant names here are the code's, not decision.md's. decision.md's "D0" is the Chestnut/Pinot stage
(boot ladder B1/B2) and it has no name for the backlight hold. Here: d0 = the backlight hold (booted as B0');
d1a = decision.md B1 (Chestnut only); d1 = decision.md B2 (Chestnut + Pinot present but held).


- D0 (variant 'd0'): hold AppleARMBacklight. Review finding: H9P serves callPlatformFunction 'ADPa', the
  phone's backlight node points function-disp_aap_ctrl at disp0, and H9P runs BacklightMatching / enableBacklight_gated,
  while AppleARMBacklight (AppleARMPlatform, IONameMatch 'backlight') is already instantiated and waiting on today's chain,
  with outputs to both LM3539 (I2C) and dwi. Releasing the display driver could therefore drive the backlight before that
  is intended. D0 renames its IONameMatch, same length, so it never matches: B0' boots D0 alone as the new baseline
  (expected: no AppleARMBacklight object, console unchanged, LM3539 drivers unchanged).
- D1 (display-rehost.json's stages, same engine as rehost.json with the per-stage donor pin): DP1
  AppleChestnutDisplayPMU into AppleAOPVoiceTrigger's allocation (decision.md: not AppleCS42L83Audio, whose __DATA is
  exactly Chestnut's 0x150), DP2 ApplePinotLCD into AppleCS46L10Audio's, both from the iPhone 8 16.7.x kernel.
  Variant 'd1a' (B1) = D0 + DP1 + the TOUCH hold (Chestnut's LDO2 consumer; DP2 is not run). Variant 'd1' (B2) = D0 +
  DP1 + DP2 + the PINOT and TOUCH holds. Held (equal-length personality renames):
    PINOT  ApplePinotLCD IONameMatch lcd,pinot -> lcdp-hold (it powers the panel through Chestnut LDO1, lcd_ldo);
    TOUCH  AppleSPU AppleSPUControl IONameMatch item multi-touch -> mtouch-hold (the only k17 personality naming the
           phone's multi-touch node, whose power_ana is Chestnut LDO2; the review found it cannot bind today because it
           wants AppleARMIODevice, so this hold only makes that certain);
    ADBE   not a rename: D1 does not touch AppleMobileDispH9P at all (gated: its code, data and prelink entry are
           unchanged and nothing matches adbe0,s8000).
  Expected at both boots (B1 d1a, then B2 d1): AppleChestnutDisplayPMU on display-pmu@27, ONE read of register 0x05
  (handleStart, donor 0x61218cc), ZERO writes; no ApplePinotLCD object; console and backlight unchanged.

SAFETY (display PMU): Chestnut's only I2C write is donor 0x6121b3c (register 0x05 read-modify-write in setLDO; with a
zero refcount it may also set bits 0x03 or 4<<[+0x98], not only the requested LDO bit). setLDO (0x6121990) is reached
only through vtable +0x548, loaded once, in AppleDisplayPMUFunctionLDOEnable::callFunction (0x61214cc/0x61214dc), the
'dpLE' platform function that only the devicetree's lcd function-lcd_ldo (LDO1) and multi-touch function-power_ana
(LDO2) name. The gates pin exactly that, on the donor and again on the transplanted code. No code holds in D1.
- D2/D3 (variants 'd2' = boot B3, 'd3' = boot B4; REHOST.md "Display D2/D3 (not booted)", route2/d2-design.md): d1's
  stages, then kernel_display_graft_17 (display-graft.json): the four H8 leaf classes of the iPad 16.7.16 AppleH8ADBE0
  extracted into the carrier com.plusra1n.driver.H8DisplayLeaves (AppleANXDPTX's allocation) and H9P patched to create
  them (graft-plan with vt23 nulled, allocation thunks, register fixes S1-S5). The carrier lists H9P as a library and
  carries AppleMobileADBE0's only phone-matching personality, AppleADBE0-S8000 (IONameMatch adbe0,s8000), plus
  CarrierLoad (IOResources / IOService / own category) so B3 loads the carrier, H9P and IOMGF and starts nothing.
  d2 keeps D0, PINOT and TOUCH and adds the ADBE hold (adbe0,s8000 -> adbe0-hold0, same length); d3 = d2 with ADBE
  released (B4: AppleMobileADBE0 on disp0; "backlight matching timed out" and no lcd_enable provider are expected).
A built kernel is not a tested one: follow the B0'/B1... ladder in route2/decision.md.
"""
import copy
import hashlib
import shutil
import struct
import tempfile
from pathlib import Path

from .core import Project, load_json, require

PROFILE = 'display-rehost.json'
CHESTNUT, PINOT = 'com.apple.driver.AppleChestnutDisplayPMU', 'com.apple.driver.ApplePinotLCD'
H9P = 'com.apple.driver.AppleMobileDispH9P'
HOLDS = {
    'D0': ('com.apple.driver.AppleARMPlatform', 'AppleARMBacklight', 'IONameMatch', 'backlight', 'bklt-hold'),
    'PINOT': (PINOT, 'ApplePinotLCD', 'IONameMatch', 'lcd,pinot', 'lcdp-hold'),
}
# Holds of one item of an IONameMatch array (kernel_d2255_17.hold_personality only renames a plain string value).
LIST_HOLDS = {
    'TOUCH': ('com.apple.driver.AppleSPU', 'AppleSPUControl', 'IONameMatch', 'multi-touch', 'mtouch-hold'),
}
VARIANTS = {'d0': ('D0',), 'd1a': ('D0', 'TOUCH'), 'd1': ('D0', 'PINOT', 'TOUCH'),
            'd2': ('D0', 'PINOT', 'TOUCH', 'ADBE'), 'd3': ('D0', 'PINOT', 'TOUCH'),
            'd4': ('D0', 'TOUCH'),             # B6: d3 with the Pinot panel driver released (b6-check: no patch needed)
            'd5': ('TOUCH',),                  # B8: d4 with AppleARMBacklight released (it waits for IONVRAM forever)
            'd5b': ('TOUCH',),                 # B8b: d5 + NVWAIT (b7b8-2 study; quiet boot, no framebuffer client)
            'd5c': ('TOUCH',),                 # 55-verify-swap: d5b + VLOG-* words + NOCOMP personality key
            'd5d': ('TOUCH',)}                 # 56-compression: d5c + NOSETMAX word + MAXSRC personality key
# Pinned code words applied after the holds and after check_result, per variant: (bundle, va, old, new, gate {va: word},
# gate strings {va: bytes}). Each is refused unless every gate word/string and the old word match.
WORDS = {
    'NVWAIT': ('com.apple.driver.AppleARMPlatform', 0xfffffff005a6f020, 0x94003cb8, 0xd503201f,
               dict(zip(range(0xfffffff005a6f00c, 0xfffffff005a6f044, 4),
                        (0xf0ffc840, 0x91290c00, 0xd2800001, 0x94003ccc, 0xd2800001, 0x94003cb8, 0xb4000d00, 0xb0ffc840,
                         0x91332000, 0xd2800001, 0x94003cbf, 0xd2800001, 0x94003cb1, 0xf9005e60))),
               {0xfffffff00537aa43: b'IONVRAM\0', 0xfffffff005378cc8: b'IODTNVRAM\0', 0xfffffff005378cd2: b'backlight-level\0'}),
}
# NVWAIT: AppleARMBacklight::start's waitForService(resourceMatching("IONVRAM")) (bl 0x5a7e300, NULL timeout = forever)
# becomes a nop; x0 stays the non-null matching dict, so it falls through to the IODTNVRAM wait (0x5a6f03c, kept), which
# returns at once. IONVRAM is never published here because hold H5a keeps NVRAM RAM-only (never release H5a for this).
# VLOG-*: docs/ios17-logs/55-verify-swap-analysis.md. AppleMobileDispH9P's verify_swap sub-checks log their failure
# through stub 0x5d24a60, whose GOT entry is an empty function, so a rejected swap (0xe00002c2) never says which check
# failed. Each word re-targets one of those `bl 0x5d24a60` to the IOLog stub 0x5d249c4 (same variadic arguments), so
# the failing check shows as its own IOLog frame in a stackshot; the return address names it. Behaviour is unchanged.
_LOG_STUBS = {0xfffffff005d24a60: 0xf00081b0, 0xfffffff005d24a64: 0xf9455e10, 0xfffffff005d24a68: 0xd61f0200,
              0xfffffff005d249c4: 0xf00081b0, 0xfffffff005d249c8: 0xf9452610, 0xfffffff005d249cc: 0xd61f0200}
VLOG = {  # id: (call site, old `bl 0x5d24a60`, new `bl 0x5d249c4`), check named by the call site's return address
    'VLOG-planes': (0xfffffff005cf7c28, 0x9400b38e, 0x9400b367),     # verify_surface plane count
    'VLOG-srcrect': (0xfffffff005cf80e8, 0x9400b25e, 0x9400b237),    # source rect / max input
    'VLOG-bufsize': (0xfffffff005cf8204, 0x9400b217, 0x9400b1f0),    # buffer size, under 32x32, height
    'VLOG-yuvpitch': (0xfffffff005cf836c, 0x9400b1bd, 0x9400b196),   # YUV pitch
    'VLOG-scaling': (0xfffffff005cf84ac, 0x9400b16d, 0x9400b146),    # scaling ratio outside 1/4..4
    'VLOG-format': (0xfffffff005d01c00, 0x94008b98, 0x94008b71),     # unsupported pixel format
    'VLOG-layers': (0xfffffff005d01c98, 0x94008b72, 0x94008b4b),     # more than 2 active layers
    'VLOG-downscale': (0xfffffff005d01dc4, 0x94008b27, 0x94008b00),  # video downscale width
}
for _wid, (_va, _old, _new) in VLOG.items():
    WORDS[_wid] = (H9P, _va, _old, _new, dict(_LOG_STUBS), {})
# NOSETMAX (docs/ios17-logs/56-compression-analysis.md): AppleDisplayPipe::setSizeProperties (0x5cf63a4) builds
# IOMFBMaxSrcPixels in code (7 numeric limits) and publishes it with this->setProperty (vt+0xc0, blr x8 at 0x5cf64d4),
# replacing whatever the personality put there. QuartzCore reads IOMFBCompressionSupport only INSIDE that dictionary
# (CFDictionaryGetValue at 0x18958ebd0 on the IOMFBMaxSrcPixels value fetched at 0x18958e8a0), so d5c's top-level key
# was never seen. The nop drops only that publish: w21=1 is still returned and both exits (0x5cf6514, 0x5cf64ec) release
# the builder's own dictionary and symbol, so nothing leaks. MAXSRC then supplies the dictionary from the personality.
WORDS['NOSETMAX'] = (H9P, 0xfffffff005cf64d4, 0xd63f0100, 0xd503201f,
                     {0xfffffff005cf63dc: 0xd0ffbaa0, 0xfffffff005cf63e0: 0x91074400,      # x19 = OSSymbol 'IOMFBMaxSrcPixels'
                      0xfffffff005cf64c0: 0xf94002a8, 0xfffffff005cf64c4: 0xf9406108,      # x8 = this->vt[0xc0]
                      0xfffffff005cf64c8: 0xaa1503e0, 0xfffffff005cf64cc: 0xaa1303e1,      # (this, symbol,
                      0xfffffff005cf64d0: 0xaa1403e2, 0xfffffff005cf64d8: 0x52800035,      #  dict); w21 = 1
                      0xfffffff005cf64dc: 0x1400000e, 0xfffffff005cf6514: 0xf9400288,      # b release; dict->release
                      0xfffffff005cf6518: 0xf9401508, 0xfffffff005cf651c: 0xaa1403e0, 0xfffffff005cf6520: 0xd63f0100},
                     {0xfffffff00544c1d1: b'IOMFBMaxSrcPixels\0'})
VARIANT_WORDS = {'d5b': ('NVWAIT',), 'd5c': ('NVWAIT', *VLOG), 'd5d': ('NVWAIT', *VLOG, 'NOSETMAX')}
# Personality keys added after the words, per variant: (bundle, personality, key, plist XML value, parsed value).
# NOCOMP: with a Metal renderer QuartzCore turns IOSurface compression on unless the framebuffer publishes
# IOMFBCompressionSupport (read at 0x18958ebd0; a CFBoolean is taken as != kCFBooleanFalse, 0x1895394c8). H9P's format
# table has no compressed formats, so those frames fail verify_swap. The carrier's AppleADBE0-S8000 personality creates
# AppleMobileADBE0 and its keys are published on it (BacklightMatching is, on boot 55), so the key goes there.
KEYS = {'NOCOMP': ('com.plusra1n.driver.H8DisplayLeaves', 'AppleADBE0-S8000', 'IOMFBCompressionSupport', '<false/>', False)}
# MAXSRC: the 7 limits exactly as AppleDisplayPipe published them on boot 56 (registry), plus IOMFBCompressionSupport =
# false where QuartzCore reads it (a CFBoolean false clears display+0x6d28 bit 9, helper 0x1895394c8; with bit 9 clear
# the framebuffer format chooser 0x18951da54 keeps plain 'BGRA' instead of mapping it to '&BGA' at 0x189520324).
_MAXSRC = {'MaxSrcRectWidth': 4096, 'MaxSrcRectTotal': 16777216, 'MaxSrcBufferWidth': 65536, 'MaxSrcBufferHeight': 65536,
           'MaxVideoSrcDownscalingWidth': 3888, 'VideoClock': 200000000, 'PixelClock': 360000000}
KEYS['MAXSRC'] = ('com.plusra1n.driver.H8DisplayLeaves', 'AppleADBE0-S8000', 'IOMFBMaxSrcPixels',
                  '<dict>' + ''.join(f'<key>{k}</key><integer>{v}</integer>' for k, v in _MAXSRC.items()) +
                  '<key>IOMFBCompressionSupport</key><false/></dict>',
                  {**_MAXSRC, 'IOMFBCompressionSupport': False})
VARIANT_KEYS = {'d5c': ('NOCOMP',), 'd5d': ('NOCOMP', 'MAXSRC')}
# variants that run display-rehost.json's stages (only these, in profile order) before their holds
VARIANT_STAGES = {'d1a': ('DP1',), 'd1': ('DP1', 'DP2'), 'd2': ('DP1', 'DP2'), 'd3': ('DP1', 'DP2'), 'd4': ('DP1', 'DP2'),
                  'd5': ('DP1', 'DP2'), 'd5b': ('DP1', 'DP2'), 'd5c': ('DP1', 'DP2'),
                  'd5d': ('DP1', 'DP2')}
STAGED = set(VARIANT_STAGES)
# variants that graft the H8 leaves (kernel_display_graft_17, display-graft.json) after the stages, before the holds
GRAFTED = {'d2', 'd3', 'd4', 'd5', 'd5b', 'd5c', 'd5d'}
CARRIER = 'com.plusra1n.driver.H8DisplayLeaves'
# d2 holds the carrier's AppleADBE0-S8000 personality (the only one naming the phone's disp0); d3 releases it
HOLDS['ADBE'] = (CARRIER, 'AppleADBE0-S8000', 'IONameMatch', 'adbe0,s8000', 'adbe0-hold0')
LEAF_CLASSES = ('ADBE0H8Driver', 'AAPDriverH8', 'DitherDriverH6', 'DPBDriverV1')
SLOT_CLASSES = ('AppleANXDPTXController', 'AppleS8000DPTXController', 'AppleS8000LPDPTXPHY')
CS46L10 = 'com.apple.driver.AppleCS46L10Audio'
RENAMED = {'com.apple.driver.AppleAOPVoiceTrigger': CHESTNUT, CS46L10: PINOT}
# The iPhone 8 16.7.x kernel, decoded: the 20H392 board target prepares it for its own chain (role iphone8_donor).
DONOR_CACHE = Path('kernel-inputs/display_donor/kernel.raw')
SIBLING_DONOR = Path('kernel-inputs/iphone8_donor/kernel.research.raw')

LDR_X_IMM = 0xffc00000, 0xf9400000           # LDR Xt, [Xn, #imm] (unsigned offset)
BLR = 0xfffffc1f, 0xd63f0000
MOVZ_W1 = 0x52800001                         # mov w1, #imm16 is MOVZ_W1 | imm << 5


def donor_path(project: Project, explicit: Path | None = None) -> Path:
    """The pinned iPhone 8 16.7.x donor (kernel_rehost.IPHONE8_DONOR_SHA256), cached in this target's work dir."""
    from .kernel_rehost import IPHONE8_DONOR_SHA256, pinned_donor
    board = project.target.replace('21H461', '20H392')
    sibling = None
    if board != project.target and (project.root / 'profiles/targets' / board).is_dir():
        sibling = Project(project.root, board).work / SIBLING_DONOR
    cache = project.work / DONOR_CACHE
    require(cache.is_file() or (explicit and Path(explicit).is_file()) or (sibling and sibling.is_file()),
            f'The iPhone 8 16.7.x donor kernel (decoded, sha256 {IPHONE8_DONOR_SHA256[:16]}...) is not prepared: build '
            f'the {board} kernel chain once (it decodes it as iphone8_donor).')
    return pinned_donor([explicit, sibling], cache, IPHONE8_DONOR_SHA256)


def _words(kc, va: int, size: int) -> tuple:
    blob = kc.read(va, size)
    return struct.unpack(f'<{len(blob) // 4}I', blob[:len(blob) // 4 * 4])


def _segment(kc, bundle: str, name: str) -> dict:
    return next(s for s in kc.ksegments(bundle) if s['name'] == name)


def vtable_loads(kc, bundle: str, offset: int) -> list[tuple[int, int]]:
    """(load VA, call VA) of every LDR Xt,[Xn,#offset] in the kext's __TEXT_EXEC and the BLR Xt that follows it within
    8 instructions (call VA 0 if none)."""
    seg = _segment(kc, bundle, '__TEXT_EXEC')
    words, out = _words(kc, seg['addr'], seg['size']), []
    want = LDR_X_IMM[1] | (offset // 8) << 10
    for i, w in enumerate(words):
        if w & 0xfffffc00 == want & 0xfffffc00 and offset % 8 == 0:
            reg = w & 31
            call = next((seg['addr'] + 4 * j for j in range(i + 1, min(i + 9, len(words)))
                         if words[j] & BLR[0] == BLR[1] and (words[j] >> 5) & 31 == reg), 0)
            out.append((seg['addr'] + 4 * i, call))
    return out


def _w1_before(kc, load: int, call: int) -> int | None:
    """The immediate of the last mov w1,#imm between a vtable load and its call."""
    found = None
    for w in _words(kc, load, call - load):
        if w & 0xffe0001f == MOVZ_W1:
            found = (w >> 5) & 0xffff
    return found


def high_vtable_loads(kc, bundle: str) -> dict[str, int]:
    """{offset: count} of every LDR Xt,[Xn,#imm] (unsigned offset) with imm >= 0x400 in the kext's __TEXT_EXEC: past
    OSObject's and most of IOService's slots, so these are the subclass-only and the IIC-nub methods. (LDUR cannot reach
    0x400; register-offset loads are not covered here, the donor __TEXT_EXEC sha256 pin covers them.)"""
    seg = _segment(kc, bundle, '__TEXT_EXEC')
    out = {}
    for w in _words(kc, seg['addr'], seg['size']):
        if w & LDR_X_IMM[0] == LDR_X_IMM[1] and ((w >> 10) & 0xfff) * 8 >= 0x400:
            key = f'{((w >> 10) & 0xfff) * 8:#x}'
            out[key] = out.get(key, 0) + 1
    return dict(sorted(out.items()))


def check_chestnut_code(kc, bundle: str, spec: dict, slide: int = 0) -> dict:
    """Chestnut's I2C and setLDO dispatch sites, by exact address (`slide` = where the code now lives minus the donor
    address): exactly the pinned IIC vt+0x560 loads (each with its BLR and w1 = 1 read / 2 write), exactly one vt+0x548
    (setLDO) load, in LDOEnable::callFunction, and the LDO-number bound cmp w1,#3 ; b.ls."""
    checks = spec['checks']
    high = high_vtable_loads(kc, bundle)
    require(high == checks['chestnut_high_vtable_loads'], f'Chestnut gate: its vtable loads at +0x400 or more are {high}, '
                                                          f'expected exactly {checks["chestnut_high_vtable_loads"]}.')
    sites = {int(va, 16): row for va, row in checks['chestnut_iic_sites'].items()}
    have = vtable_loads(kc, bundle, 0x560)
    want = sorted((va + slide, int(row['call'], 16) + slide) for va, row in sites.items())
    require(sorted(have) == want, f'Chestnut gate: IIC vt+0x560 loads/calls are {[(hex(a), hex(b)) for a, b in have]}, '
                                  f'expected exactly {[(hex(a), hex(b)) for a, b in want]}.')
    for va, row in sites.items():
        w1 = _w1_before(kc, va + slide, int(row['call'], 16) + slide)
        require(w1 == row['w1'], f'Chestnut gate: the IIC call at {int(row["call"], 16):#x} passes w1={w1}, not {row["w1"]}.')
    setldo = checks['chestnut_setldo']
    have = vtable_loads(kc, bundle, 0x548)
    want = [(int(setldo['load'], 16) + slide, int(setldo['call'], 16) + slide)]
    require(have == want, f'Chestnut gate: setLDO (vt+0x548) loads/calls are {[(hex(a), hex(b)) for a, b in have]}, '
                          f'expected only LDOEnable::callFunction {[(hex(a), hex(b)) for a, b in want]}.')
    bound = checks['chestnut_ldo_bound']
    va = int(bound['va'], 16) + slide
    got = [f'{w:08x}' for w in _words(kc, va, 4 * len(bound['words']))]
    require(got == bound['words'], f'Chestnut gate: the LDO bound at {va:#x} reads {got}, not {bound["words"]}.')
    return {'iic_sites': len(sites), 'setldo_loads': 1, 'ldo_bound': f'{va:#x}'}


def check_setldo_reach(kc, bundle: str, spec: dict, slide: int = 0, data_const_slide: int = 0) -> int:
    """setLDO's entry is named by exactly one pointer in the kext, its vtable slot +0x548 (`slide` = where the code now
    lives minus the donor address, `data_const_slide` the same for __DATA_CONST), and is no direct B/BL target."""
    setldo = spec['checks']['chestnut_setldo']
    entry, slot = int(setldo['entry'], 16) + slide, int(setldo['vtable_word'], 16) + data_const_slide
    hits = []
    for name in ('__DATA', '__DATA_CONST'):
        seg = _segment(kc, bundle, name)
        blob = kc.read(seg['addr'], seg['size'])
        hits += [seg['addr'] + o for o in range(0, len(blob) - 7, 8) if struct.unpack_from('<Q', blob, o)[0] == entry]
    require(hits == [slot], f'Chestnut gate: setLDO {entry:#x} is named by {[hex(h) for h in hits]}, expected only '
                            f'the vtable word {slot:#x}.')
    seg = _segment(kc, bundle, '__TEXT_EXEC')
    for i, w in enumerate(_words(kc, seg['addr'], seg['size'])):
        if w & 0x7c000000 == 0x14000000:          # B / BL
            imm = w & 0x3ffffff
            imm -= (1 << 26) if imm >> 25 else 0
            require(seg['addr'] + 4 * i + 4 * imm != entry, f'Chestnut gate: {seg["addr"] + 4 * i:#x} branches to setLDO.')
    return len(hits)


def donor_gates(donor, spec: dict) -> dict:
    """On the iPhone 8 donor: Chestnut's and Pinot's code are the bytes the sites were read from, and the sites hold."""
    for bundle, digest in spec['checks']['donor_text_exec_sha256'].items():
        seg = _segment(donor, bundle, '__TEXT_EXEC')
        require(hashlib.sha256(donor.read(seg['addr'], seg['size'])).hexdigest() == digest,
                f'Display gate: the donor {bundle} code is not the code {PROFILE} was read from.')
    record = check_chestnut_code(donor, CHESTNUT, spec)
    record['setldo_pointers'] = check_setldo_reach(donor, CHESTNUT, spec)
    return record


def gates(kc, spec: dict) -> dict:
    """On the stage input: every kext the bindings reach, the two slots, Pinot's DSI controller, H9P and AppleSPU are
    the code the profile was derived against, and the provider vtable slots Chestnut and Pinot call are still there."""
    from .kernel_pcie_17 import kext_digest
    for bundle, digest in spec['checks']['kext_sha256'].items():
        require(bundle in kc.kexts, f'Display gate: {bundle} is not in the kernel.')
        require(kext_digest(kc, bundle) == digest,
                f'Display gate: {bundle} is not the code {PROFILE} was derived against; re-derive the bindings.')
    for row in spec['checks']['vtable_slots']:
        word = int(row['vptr'], 16) + int(row['offset'], 16)
        require(struct.unpack('<Q', kc.read(word, 8))[0] == int(row['target'], 16),
                f"Display gate: {row['class']} +{row['offset']} is not {row['target']} in this kernel.")
    for bundle in (CHESTNUT, PINOT):
        require(bundle not in kc.kexts, f'Display gate: {bundle} is already in the kernel.')
    return {'kexts': len(spec['checks']['kext_sha256']), 'vtable_slots': len(spec['checks']['vtable_slots'])}


def power_consumers(kc, spec: dict) -> dict:
    """Kexts whose __TEXT carries a devicetree function name that reaches Chestnut's LDOs must be exactly the pinned
    ones (each reviewed: held, or without a personality, or not on the phone), and the library-only one keeps no
    personality."""
    from .kernel_pcie_17 import class_name_owners
    out = {}
    for name, want in spec['checks']['power_consumers'].items():
        have = class_name_owners(kc, name)
        require(have == sorted(want), f'Display check: {name} is named by {have}, expected {sorted(want)}.')
        out[name] = have
    for bundle in spec['checks']['personality_free']:
        require(not kc.kexts[bundle].get('IOKitPersonalities'), f'Display check: {bundle} has a personality.')
        users = [(n, key) for n, e in kc.kexts.items() for key, p in (e.get('IOKitPersonalities') or {}).items()
                 if p.get('CFBundleIdentifier') == bundle]
        require(not users, f'Display check: {users} start {bundle}.')
    return out


def hold_list_item(kernel: bytes, kc, bundle: str, personality: str, key: str, old: str, new: str) -> bytes:
    """Research hold: rename one item of one personality's array value (e.g. IONameMatch), same length; every other
    prelink entry, personality and item decodes unchanged."""
    from .kc import plist
    from .kernel_d2255_17 import json_copy
    from .kernel_pmu import entry_range
    require(len(old) == len(new) and old != new, 'A personality hold must keep the string length.')
    value = ((kc.kexts.get(bundle) or {}).get('IOKitPersonalities') or {}).get(personality, {}).get(key)
    require(isinstance(value, list) and value.count(old) == 1,
            f'{bundle} {personality}: {key} is not an array that lists {old} exactly once.')
    seg = next(s for s in kc.segments if s['name'] == '__PRELINK_INFO')
    at = kc.offset(seg['addr'])
    xml = kernel[at:at + seg['size']].rstrip(b'\0')
    a, z = entry_range(xml, bundle)
    entry = xml[a:z]
    pa = entry.index(b'<key>' + personality.encode() + b'</key><dict>')
    head = b'<key>' + key.encode() + b'</key><array>'
    ka = entry.index(head, pa) + len(head)
    kz = entry.index(b'</array>', ka)
    item = b'<string>' + old.encode() + b'</string>'
    require(entry[ka:kz].count(item) == 1, f'{bundle} {personality}: {key} does not list {old} exactly once.')
    first = ka + entry[ka:kz].index(item) + len(b'<string>')
    patched = xml[:a] + entry[:first] + new.encode() + entry[first + len(old):] + xml[z:]
    before, after = plist(xml)['_PrelinkInfoDictionary'], plist(patched)['_PrelinkInfoDictionary']
    require(len(before) == len(after), 'Prelink entry count changed.')
    for x, y in zip(before, after):
        if x['CFBundleIdentifier'] != bundle:
            require(x == y, 'An unrelated prelink entry changed.')
            continue
        expect = json_copy(x)
        items = expect['IOKitPersonalities'][personality][key]
        items[items.index(old)] = new
        require(y == expect, f'{bundle}: more than {personality}.{key} item {old} changed.')
    out = bytearray(kernel)
    out[at:at + len(patched)] = patched
    return bytes(out)


def renamed(spec: dict) -> dict:
    """{slot: donor} of the stages this (variant) spec runs."""
    out = {st['slot']: st['donor'] for st in spec['stages'] if st['enabled']}
    require(out and all(RENAMED.get(slot) == donor for slot, donor in out.items()), f'Unexpected display stages {out}.')
    return out


def variant_spec(spec: dict, variant: str) -> dict:
    """display-rehost.json for one variant: only its stages enabled, and for d1a (no DP2) the checks that name Pinot
    or its slot follow from that: AppleCS46L10Audio stays, with its own name, and nothing holds Pinot. For the grafted
    variants (d2, d3) H9P's code and prelink entry are expected to change (checked by the graft gates and by
    check_graft_result instead), AppleANXDPTX's classes are gone, the leaf classes exist only in the carrier, and
    adbe0,s8000 is matched by nothing (d2: held as adbe0-hold0) or exactly the carrier (d3)."""
    from .kernel_d2255_17 import json_copy
    out = json_copy(spec)
    run = VARIANT_STAGES[variant]
    ids = [st['id'] for st in out['stages']]
    require(ids == ['DP1', 'DP2'] and all(st['enabled'] for st in out['stages']),
            f'{PROFILE} must list DP1 and DP2, both enabled; the variant picks which run.')
    for st in out['stages']:
        st['enabled'] = st['id'] in run
    if 'DP2' not in run:
        c = out['checks']
        require(c['unique_class_names'].pop(PINOT, None) is not None, 'd1a: no Pinot class check to drop.')
        c['absent_class_names'].remove('AppleCS46L10Audio')
        require(c['name_match'].pop('lcdp-hold', None) is not None, 'd1a: no Pinot hold check to drop.')
        # the slot keeps its stock personality; lcd,pinot stays pinned to nothing (Pinot is not in the kernel at all)
        c['name_match']['audio-control,cs46l10'] = [[CS46L10, 'AppleCS46L10Audio']]
        c['power_consumers']['function-lcd_ldo'].remove(PINOT)
    if 'DP2' in run and 'PINOT' not in VARIANTS[variant]:
        c = out['checks']          # Pinot released: only ApplePinotLCD matches the lcd node, nothing matches the hold string
        p = HOLDS['PINOT']
        require(c['name_match'].get(p[3]) == [] and c['name_match'].get(p[4]) == [[p[0], p[1]]], 'Unexpected Pinot name checks.')
        c['name_match'][p[3]] = [[p[0], p[1]]]
        c['name_match'][p[4]] = []
    if 'D0' not in VARIANTS[variant]:
        c = out['checks']          # backlight released: only AppleARMBacklight matches the backlight node
        b = HOLDS['D0']
        require(c['name_match'].get(b[3]) == [] and c['name_match'].get(b[4]) == [[b[0], b[1]]], 'Unexpected backlight name checks.')
        c['name_match'][b[3]] = [[b[0], b[1]]]
        c['name_match'][b[4]] = []
    if variant in GRAFTED:
        c = out['checks']
        c['unchanged_kexts'].remove(H9P)
        c['unchanged_entries'].remove(H9P)
        c['absent_class_names'] += list(SLOT_CLASSES)
        c['unique_class_names'][CARRIER] = {name: [] for name in LEAF_CLASSES}
        hold = HOLDS['ADBE']
        if 'ADBE' in VARIANTS[variant]:
            c['name_match'][hold[3]] = []
            c['name_match'][hold[4]] = [[CARRIER, hold[1]]]
        else:
            c['name_match'][hold[3]] = [[CARRIER, hold[1]]]
            c['name_match'][hold[4]] = []
    return out


def check_result(kc, before_kc, spec: dict, grafted: bool = False) -> dict:
    """After the stages and holds: the class names exist only in their new kexts (the slots' are gone), the pinned
    kexts are unchanged (H9P above all), every pinned devicetree name is matched by exactly the pinned personalities,
    the transplanted Chestnut has the same sites, and the LDO consumers are the reviewed ones."""
    from .kernel_d2255_17 import prelink_walk
    from .kernel_pcie_17 import check_unique_classes, class_name_owners, kext_digest
    from .kernel_rehost import name_matchers
    checks = spec['checks']
    for name in checks['absent_class_names']:
        owners = class_name_owners(kc, name)
        require(not owners, f'Display check: {name} is still named by {owners}.')
    for bundle in checks['unchanged_kexts']:            # code and data; the held ones' prelink entries do change
        require(kext_digest(kc, bundle) == checks['kext_sha256'][bundle], f'Display check: {bundle} code changed.')
    for bundle in checks['unchanged_entries']:          # H9P (ADBE) and the DSI controller: not even their metadata
        require(kc.kexts[bundle] == before_kc.kexts[bundle], f'Display check: the {bundle} prelink entry changed.')
    matches = {}
    for word, want in checks['name_match'].items():
        have = [list(hit) for hit in name_matchers(kc, word)]
        require(have == want, f'Display check: {word!r} is matched by {have}, expected {want}.')
        matches[word] = have
    after = prelink_walk(kc)
    moved = renamed(spec)
    if grafted:
        moved['com.apple.driver.AppleANXDPTX'] = CARRIER
        want = copy.deepcopy(before_kc.kexts[H9P])
        want['OSBundleCompatibleVersion'] = want['CFBundleVersion']
        require(kc.kexts[H9P] == want, 'Display check: the H9P prelink entry is not stock + OSBundleCompatibleVersion.')
        require(not set(kc.kexts[CARRIER].get('OSBundleLibraries', {})) - {*before_kc.kexts[H9P]['OSBundleLibraries'], H9P},
                'Display check: the carrier lists a library outside H9P\'s set.')
        require(CARRIER not in kc.kexts[H9P].get('OSBundleLibraries', {}), 'Display check: H9P lists the carrier.')
        users = sorted(n for n, e in kc.kexts.items() if CARRIER in (e.get('OSBundleLibraries') or {}))
        require(not users, f'Display check: {users} list the carrier.')
        # H9P must load only as the carrier's library (its own personality matches nothing on the phone), so its parent
        # metaclasses exist before the carrier's static inits: the carrier lists H9P and nothing else does.
        require(H9P in (kc.kexts[CARRIER].get('OSBundleLibraries') or {}), 'Display check: the carrier does not list H9P.')
        h9p_users = sorted(n for n, e in kc.kexts.items() if H9P in (e.get('OSBundleLibraries') or {}))
        require(h9p_users == [CARRIER], f'Display check: H9P is listed by {h9p_users}, expected only the carrier.')
        adbe = [(n, key) for n, e in kc.kexts.items() for key, p in (e.get('IOKitPersonalities') or {}).items()
                if p.get('IOClass') == 'AppleMobileADBE0']
        require(sorted(adbe) == sorted([(H9P, 'AppleADBE0-8970X'), (CARRIER, 'AppleADBE0-S8000')]),
                f'Display check: AppleMobileADBE0 personalities are {adbe}.')
        res = [(n, key) for n, e in kc.kexts.items() for key, p in (e.get('IOKitPersonalities') or {}).items()
               if n == CARRIER and p.get('IOProviderClass') == 'IOResources']
        require(res == [(CARRIER, 'CarrierLoad')], f'Display check: carrier IOResources personalities {res}.')
    expected = [moved.get(b, b) for b in prelink_walk(before_kc)]
    require(after == expected, f'kalloc walk reaches {len(after)} kexts after the display stages, {len(expected)} before.')
    code = _segment(kc, CHESTNUT, '__TEXT_EXEC')['addr']
    slide = code - int(checks['donor_chestnut_text_exec'], 16)
    data_const = _segment(kc, CHESTNUT, '__DATA_CONST')['addr']
    data_const_slide = data_const - int(checks['donor_chestnut_data_const'], 16)
    return {'unique_classes': check_unique_classes(kc, spec), 'absent_classes': len(checks['absent_class_names']),
            'unchanged_kexts': len(checks['unchanged_kexts']), 'unchanged_entries': len(checks['unchanged_entries']),
            'name_match': matches, 'kalloc_walk_kexts': len(after),
            'chestnut_transplanted': {**check_chestnut_code(kc, CHESTNUT, spec, slide),
                                      'setldo_pointers': check_setldo_reach(kc, CHESTNUT, spec, slide,
                                                                            data_const_slide),
                                      'setldo_vtable_word': f"{int(checks['chestnut_setldo']['vtable_word'], 16) + data_const_slide:#x}",
                                      'text_exec': f'{code:#x}'},
            'power_consumers': power_consumers(kc, spec)}


def check_devicetree(blob: bytes, spec: dict) -> dict:
    """The phone's devicetree (decoded, as iBoot loads it): exactly one display-pmu,chestnut node, at the pinned I2C
    address, and the only function-* properties that point at its phandle are the pinned lcd_ldo / power_ana (with
    their LDO numbers). The kernel builder does not see the devicetree: run this on the bundle's devicetree."""
    from .devicetree import parse
    want = spec['checks']['devicetree']
    nodes = parse(blob)
    pmus = [n for n in nodes if n['props'].get('compatible', b'').split(b'\0')[0] == want['compatible'].encode()]
    require(len(pmus) == 1, f'Devicetree: {len(pmus)} {want["compatible"]} nodes.')
    node = pmus[0]
    require(node['path'] == want['path'], f'Devicetree: the display PMU is {node["path"]}, not {want["path"]}.')
    reg = struct.unpack_from('<I', node['props'].get('reg', b'\0' * 4))[0]
    require(reg == int(want['reg'], 16), f'Devicetree: display PMU reg {reg:#x}, not {want["reg"]}.')
    handle = struct.unpack('<I', node['props']['AAPL,phandle'])[0]
    require(handle == int(want['phandle'], 16), f'Devicetree: display PMU phandle {handle:#x}, not {want["phandle"]}.')
    consumers = {}
    for n in nodes:
        for name, value in n['props'].items():
            if name.startswith('function-') and len(value) >= 12 and struct.unpack_from('<I', value)[0] == handle:
                consumers[f"{n['path']}:{name}"] = value.hex()
    require(consumers == want['consumers'], f'Devicetree: the display PMU functions are {consumers}, '
                                            f'expected {want["consumers"]}.')
    # AppleM68Buttons (running today) watches for IOService name 'displayport,*' with function-lcd_ldo and, on a match,
    # looks that function up and calls it with 0 (LDO off: a register 0x05 write). No node may carry such a name.
    watch = want['m68buttons_watch']
    prefix = watch['name_prefix'].lower().encode()
    named = sorted({n['path'] for n in nodes for key in ('name', 'compatible', 'device_type')
                    for item in n['props'].get(key, b'').split(b'\0') if item.lower().startswith(prefix)})
    require(not named, f'Devicetree: {named} carry a {watch["name_prefix"]}* name, which AppleM68Buttons watches.')
    return {'node': node['path'], 'reg': f'{reg:#x}', 'consumers': sorted(consumers)}


def _stages(project: Project, kernel: bytes, work: Path, spec: dict) -> tuple[bytes, dict]:
    """display-rehost.json's stages on `kernel` with every gate; returns (bytes, record)."""
    from .kc import KC
    from .kernel_rehost import IPHONE8_DONOR_SHA256, apply_stages
    source = work / 'display-source.raw'
    source.write_bytes(kernel)
    kc = KC(source)
    record = {'gates': gates(kc, spec)}
    donor = donor_path(project)
    record['donor_gates'] = donor_gates(KC(donor), spec)
    stage_work = Path(tempfile.mkdtemp(prefix='display-', dir=work))
    try:
        data, receipt = apply_stages(kernel, {IPHONE8_DONOR_SHA256: donor}, spec, stage_work)
    finally:
        shutil.rmtree(stage_work, ignore_errors=True)
    record['receipt'] = receipt
    return data, record


def graft_donor_path(project: Project) -> Path:
    """The pinned iPad6,11 16.7.16 donor (kernel_rehost.DONOR_SHA256): the graft's source of the H8 leaves."""
    from .kernel_rehost import donor_path as rehost_donor
    return rehost_donor(project)


def _graft(project: Project, data: bytes, work: Path) -> tuple[bytes, dict]:
    """kernel_display_graft_17 on the stage output `data`, with display-graft.json and the pinned iPad donor."""
    from .kc import KC
    from .kernel_display_graft_17 import PROFILE as GRAFT_PROFILE, apply_graft
    spec = load_json(project.profile_path(GRAFT_PROFILE))
    require(hashlib.sha256(data).hexdigest() in (spec['input_raw_sha256'], *spec.get('also_derived_on', {})),
            f'Display graft: the stage output is not the kernel {GRAFT_PROFILE} was derived on.')
    staged = work / 'display-graft-in.raw'
    staged.write_bytes(data)
    try:
        return apply_graft(data, KC(staged), KC(graft_donor_path(project)), spec, work)
    finally:
        staged.unlink(missing_ok=True)


def apply_word(data: bytes, kc, wid: str) -> bytes:
    """One pinned code word (WORDS[wid]) after its gate; the output differs from the input in exactly those 4 bytes."""
    bundle, va, old, new, gate, strings = WORDS[wid]
    seg = next(s for s in kc.ksegments(bundle) if s['name'] == '__TEXT_EXEC')
    require(seg['addr'] <= va < seg['addr'] + seg['size'], f'{wid}: {va:#x} is not in {bundle} __TEXT_EXEC.')
    word = lambda a: struct.unpack_from('<I', data, kc.offset(a))[0]
    for a, w in gate.items():
        require(word(a) == w, f'{wid} gate: {a:#x} is {word(a):#010x}, not {w:#010x}.')
    for a, b in strings.items():
        o = kc.offset(a)
        require(data[o:o + len(b)] == b, f'{wid} gate: string at {a:#x} is not {b!r}.')
    require(word(va) == old, f'{wid}: {va:#x} is {word(va):#010x}, not {old:#010x}.')
    out = bytearray(data)
    struct.pack_into('<I', out, kc.offset(va), new)
    require(sum(x != y for x, y in zip(out, data)) <= 4 and len(out) == len(data), f'{wid}: more than one word changed.')
    return bytes(out)


def add_personality_key(kernel: bytes, kc, bundle: str, personality: str, key: str, xml_value: str, value) -> bytes:
    """Add one key to one IOKit personality of the prelink XML (inserted first in that personality's dict). The XML
    may grow into __PRELINK_INFO's zero padding; every other prelink entry and every other key decode unchanged."""
    import re
    from .kc import plist
    from .kernel_d2255_17 import json_copy
    from .kernel_pmu import entry_range
    seg = next(s for s in kc.segments if s['name'] == '__PRELINK_INFO')
    at = kc.offset(seg['addr'])
    xml = kernel[at:at + seg['size']].rstrip(b'\0')
    a, z = entry_range(xml, bundle)
    entry = xml[a:z]
    opens = list(re.finditer(rb'<key>' + re.escape(personality.encode()) + rb'</key>\s*<dict(?: [^>]*)?>', entry))
    require(len(opens) == 1, f'{bundle}: personality {personality} not found exactly once.')
    insert = b'<key>' + key.encode() + b'</key>' + xml_value.encode()
    patched = xml[:a] + entry[:opens[0].end()] + insert + entry[opens[0].end():] + xml[z:]
    require(len(patched) < seg['size'], f'{key}: no room left in __PRELINK_INFO.')
    before, after = plist(xml)['_PrelinkInfoDictionary'], plist(patched)['_PrelinkInfoDictionary']
    require(len(before) == len(after), 'Prelink entry count changed.')
    for x, y in zip(before, after):
        if x['CFBundleIdentifier'] != bundle:
            require(x == y, 'An unrelated prelink entry changed.')
            continue
        require(key not in x['IOKitPersonalities'][personality], f'{bundle} {personality} already has {key}.')
        expect = json_copy(x)
        expect['IOKitPersonalities'][personality][key] = value
        require(y == expect, f'{bundle}: more than {personality}.{key} changed.')
    out = bytearray(kernel)
    out[at:at + seg['size']] = patched + b'\0' * (seg['size'] - len(patched))
    require(len(out) == len(kernel), 'Kernel size changed.')
    return bytes(out)


def apply_display_17(project: Project, kernel: bytes, work: Path, variant: str = 'd0') -> tuple[bytes, dict]:
    from .kc import KC, plist
    from .kernel_d2255_17 import hold_personality
    require(variant in VARIANTS, f'Unknown display variant {variant!r}; use one of {", ".join(VARIANTS)}.')
    source, staged, out = work / 'display-source.raw', work / 'display-staged.raw', work / 'display-out.raw'
    try:
        spec, record = None, {}
        data = kernel
        if variant in STAGED:
            spec = variant_spec(load_json(project.profile_path(PROFILE)), variant)
            data, record = _stages(project, kernel, work, spec)
            if variant in GRAFTED:
                data, record['graft'] = _graft(project, data, work)
        else:
            source.write_bytes(kernel)
        input_kc = KC(source)
        staged.write_bytes(data)
        kc = KC(staged)
        holds = []
        for hid in VARIANTS[variant]:
            bundle, personality, key, old, new = HOLDS.get(hid) or LIST_HOLDS[hid]
            require(new.encode() not in data, f'{hid}: the hold string {new!r} already occurs in the kernel.')
            hold = hold_list_item if hid in LIST_HOLDS else hold_personality
            data = hold(data, kc, bundle, personality, key, old, new)
            holds.append(hid)
        out.write_bytes(data)
        # nothing else in the prelink XML may still match a node named 'backlight' by name
        seg = next(s for s in kc.segments if s['name'] == '__PRELINK_INFO')
        info = plist(data[kc.offset(seg['addr']):kc.offset(seg['addr']) + seg['size']].rstrip(b'\0'))['_PrelinkInfoDictionary']

        def names(p):
            m = p.get('IONameMatch')
            return m if isinstance(m, list) else [m]
        left = sorted(f"{e['CFBundleIdentifier']}:{n}" for e in info for n, p in (e.get('IOKitPersonalities') or {}).items()
                      if 'backlight' in names(p))
        if 'D0' in VARIANTS[variant]:
            require(not left, f'Still matching name "backlight" after D0: {left}.')
        else:
            require(left == [f'{HOLDS["D0"][0]}:{HOLDS["D0"][1]}'], f'Backlight released: unexpected matchers {left}.')
        if spec is None:
            return data, {'variant': variant, 'holds': holds}
        record['checks'] = check_result(KC(out), input_kc, spec, variant in GRAFTED)
        for wid in VARIANT_WORDS.get(variant, ()):
            data = apply_word(data, kc, wid)
            record.setdefault('words', []).append(wid)
        for kid in VARIANT_KEYS.get(variant, ()):
            data = add_personality_key(data, kc, *KEYS[kid])
            record.setdefault('keys', []).append(kid)
        adbe = ('ADBE AppleMobileDispH9P unchanged (not grafted)' if variant not in GRAFTED else
                None if 'ADBE' in VARIANTS[variant] else 'ADBE released: carrier AppleADBE0-S8000 matches adbe0,s8000')
        record.update(variant=variant, holds=[f'{hid} {" ".join((HOLDS.get(hid) or LIST_HOLDS[hid])[:3])} '
                                              f'{(HOLDS.get(hid) or LIST_HOLDS[hid])[3]} -> {(HOLDS.get(hid) or LIST_HOLDS[hid])[4]}'
                                              for hid in holds] + ([adbe] if adbe else []))
        return data, record
    finally:
        for path in (source, staged, out):
            path.unlink(missing_ok=True)
