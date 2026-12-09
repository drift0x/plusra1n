# 28-dtcompat: stopped before building (2026-12-07 ET)
Pressure test of DT compat patch (disp0 += disp0,t8010; sgx += gpu,t8010) found blockers:
1. GPU: storage kernel 2b46d857 (state: gpu=None, display=None) still has stock AGXG9P (A10, IONameMatch gpu,t8010, RTKit fw via
   AGXFirmwareKextG9PRTBuddy). REHOST.md "GPU under iOS 17": A9 needs AGXG5P + non-RTKit AGXFirmwareKextG5P. A10 driver on A9 GPU
   = wrong GPU generation/firmware model -> expected start failure or hang/panic.
2. Display: disp0,t8010 would start stock AppleMobileDispH9P with its A10 profile and none of the H8 leaf classes.
   REHOST.md route (c): needs the H8 leaf graft (ADBE0H8Driver, AAPDriverH8, DPBDriverV1, DitherDriverH6) + adbe0,s8000
   personality; B4 without a correct leaf panicked (null+8). D0 safety: H9P drives the backlight (ADPa / BacklightMatching).
3. Backlight: no compat needed (AppleARMBacklight matches 'backlight'); it waits on IONVRAM unless the d5b NVWAIT fix is in.
4. Red/white bands on screen = fb-ladder checkpoint bands (kernel fb_marker), not a display driver.
Already proven RAM-only (REHOST.md): --gpu --gpu-shims (AGXG5P, metaltest 30/0), --display d3..d5b (AppleMobileADBE0 on disp0,
splash swap PASS, AppleARMBacklight runs with d5b). Dry build e3 + GPU + display d5b = raw 785f4d8b4c14 (never booted from storage).
Recommended instead: rebuild the storage kernel with --gpu --gpu-shims --display d5b (kernel-only change, DT untouched).
Userland caveat: GPU used 16.7.16 AGXMetalA9 + in-process compiler staged by hand; not on disk1s8 -> QuartzCore/backboardd
would still lack a Metal driver for A9 (needs a disk change, separate approval).
No code changed, no commit, no build, no DFU.
