# Boot 57: display d5d, first CoreAnimation frames on screen (iOS 17 EXPERIMENTAL)

Bundle: kernel raw f87d94ec… (d5d = d5c + NOSETMAX + MAXSRC; it differs from the booted d5c only in the nop at
0x5cf64d4 and in the prelink XML). Trust cache 5ccf190e, devicetree e36e724c (NOSLEEP-1), same iBSS, iBEC and SEP.
No disk write.

## Timeline (ET)
- 9:35 DFU, iOS 16 SSH ramdisk, `install17 check` read-only (install 88fc0bcd, AGXMetalA9 48 files).
- 9:37 DFU, `boot ios17`: USB iOS at +25 s, SSH OK. Battery 28 % (not charging), backlight power 1.
- Registry: AppleMobileADBE0 `IOMFBMaxSrcPixels` has 8 keys, `IOMFBCompressionSupport = No` inside it. **The fix landed
  where QuartzCore reads it.**
- 9:39-9:42: the owner sees the verbose console. The log shows QuartzCore powering the display on
  (`IOMFBDisplay::update_power_state`, `set power state`, `set_enabled_`, `Display::complete_powering_on`) and **no**
  `unsupported format` rejections. Boot 56 had 7233 by then.
- ~9:43: **the console was replaced by a black frame with the backlight on**, without any press. This is the first
  CoreAnimation frame shown on iOS 17.
- ~9:45, after one Home press: lock-screen UI elements appeared ("Press home to open", the (i) button). There was **no
  wallpaper** (black), and the text was glitchy and flashing, with random static colours. The display idled before a
  clean photo could be taken. Battery 27 % at 9:49.

## Decoded unified log (backboardd display thread 0x44e)

| count | source | message |
|---|---|---|
| 2709 | IOGPUFamily (kernel) | `trying to get apparently bogus texture handle %d` |
| 32+ | QuartzCore | `Metal failed to load render pipeline` |
| many | QuartzCore | `pipeline=<name> sdk=21H420` / `Failed to find reflection in binary archives` |
| 0 | AppleMobileADBE0 | `unsupported format` (verify_swap) |

Examples of failing pipeline names: PBGRABsovXm_TimgA2S1Xhfn_IsrcCrd, PBGRAXm_A2Xhf, PBGRAXm_TimgA2Xhf_IsrcCcl.

## Reading
- The display path works: swaps are accepted and scanned out, and the backlight follows.
- The remaining faults are GPU rendering ones:
  - CoreAnimation's precompiled pipelines are not found for the A9, so some layers are not drawn (no wallpaper).
  - The kernel IOGPUFamily rejects texture handles, which garbles the textures that are drawn.
- Possibly related: QuartzCore's global IOSurface-compression gate is still on for A9 (ChipID off-list), so layer
  surfaces may still be compressed. The analysis is in progress (multi-agent, read-only).

Captures (private, not in git): `plusra1n-research/ios17/2026-12-09-boot57/` (registry, stackshots, unified log tar
and decoded blobs).
