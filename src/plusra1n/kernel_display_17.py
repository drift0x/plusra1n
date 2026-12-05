"""iOS 17 research: the phone's display in the re-hosted 21H461 kernel (REHOST.md "Display route decided: (c)").

Route (c): keep iOS 17's IOMobileGraphicsFamily + AppleMobileDispH9P and graft the four A9 (H8) block-driver leaf classes
and H8's SoC-profile semantics into H9P; the display PMU (Chestnut) and panel (Pinot) come from the iPhone 8 16.7.x donor.
The stages land one at a time, each behind a hold, one variable per RAM-only boot (route2/decision.md):

- D0 (this module, variant 'd0'): hold AppleARMBacklight. Review finding: H9P serves callPlatformFunction 'ADPa', the
  phone's backlight node points function-disp_aap_ctrl at disp0, and H9P runs BacklightMatching / enableBacklight_gated,
  while AppleARMBacklight (AppleARMPlatform, IONameMatch 'backlight') is already instantiated and waiting on today's chain,
  with outputs to both LM3539 (I2C) and dwi. Releasing the display driver could therefore drive the backlight before that
  is intended. D0 renames its IONameMatch, same length, so it never matches: B0' boots D0 alone as the new baseline
  (expected: no AppleARMBacklight object, console unchanged, LM3539 drivers unchanged).
- Later variants add Chestnut (read-only: Pinot and touch held), Pinot held, the H9P graft with the ADBE personality held,
  then releases one by one. They are not built yet.

SAFETY (display PMU / backlight): D0 adds no code; it only removes one driver from matching.
A built kernel is not a tested one: follow the B0'/B1... ladder in route2/decision.md.
"""
from pathlib import Path

from .core import Project, require

HOLDS = {
    'D0': ('com.apple.driver.AppleARMPlatform', 'AppleARMBacklight', 'IONameMatch', 'backlight', 'bklt-hold'),
}
VARIANTS = {'d0': ('D0',)}


def apply_display_17(project: Project, kernel: bytes, work: Path, variant: str = 'd0') -> tuple[bytes, dict]:
    from .kc import KC, plist
    from .kernel_d2255_17 import hold_personality
    require(variant in VARIANTS, f'Unknown display variant {variant!r}; use one of {", ".join(VARIANTS)}.')
    source = work / 'display-source.raw'
    source.write_bytes(kernel)
    kc = KC(source)
    data = kernel
    holds = []
    for hid in VARIANTS[variant]:
        bundle, personality, key, old, new = HOLDS[hid]
        require(new.encode() not in data, f'{hid}: the hold string {new!r} already occurs in the kernel.')
        data = hold_personality(data, kc, bundle, personality, key, old, new)
        holds.append(hid)
    out = work / 'display-out.raw'
    out.write_bytes(data)
    # nothing else in the prelink XML may still match a node named 'backlight' by name
    seg = next(s for s in kc.segments if s['name'] == '__PRELINK_INFO')
    info = plist(data[kc.offset(seg['addr']):kc.offset(seg['addr']) + seg['size']].rstrip(b'\0'))['_PrelinkInfoDictionary']
    def names(p):
        m = p.get('IONameMatch')
        return m if isinstance(m, list) else [m]
    left = sorted(f"{e['CFBundleIdentifier']}:{n}" for e in info for n, p in (e.get('IOKitPersonalities') or {}).items()
                  if 'backlight' in names(p))
    require(not left, f'Still matching name "backlight" after D0: {left}.')
    return data, {'variant': variant, 'holds': holds}
