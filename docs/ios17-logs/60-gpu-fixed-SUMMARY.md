# Boots 58-60: GPU rendering fixed, first clean iOS 17 UI on the 6s Plus (iOS 17 EXPERIMENTAL)

Date: 2026-12-10 (times ET). Kernel unchanged all day: d5d (raw f87d94ecfb5c). Every disk write below was approved by
the owner ("yes, write"); Data, xART and Preboot were never touched.

## Result

The lock-screen static and flashing from boot 57 are gone. iOS 17 now draws its real UI through the A9 GPU with no
glitches. The owner photographed four screens, all clean:
- SpringBoard's "Enter Passcode / iPhone requires your passcode after restarting" page, with status bar and Emergency
  button;
- the Setup Assistant "Hello" screen, with its animated handwritten hello, "Press home to open" and the (i) button;
- the power-off menu (slider, dimmed background, Cancel).

The kernel log shows 0 "trying to get apparently bogus texture handle" lines; boot 57 had about 2,714.

## Root cause

Metal 17 inserted a field (`colorSpaceConversionMatrix`) into `MTLTextureDescriptorPrivate`, ahead of `resolvedUsage`,
`cpuCacheMode` and `storageMode`. So `storageMode` moved from +0xb8 to +0xc0. Evidence: `-[MTLTextureDescriptorInternal
setStorageMode:]` stores at +0xb8 in Metal 16 (0x181a30e78) and at +0xc0 in Metal 17 (0x187a72a10).

The 16.7.16 AGXMetalA9 still read +0xb8 (now `cpuCacheMode`). It does this at its only two loads of that field:
- 0x207d897dc, in `-[AGXA9FamilyTexture initImplWithDevice:...]`;
- 0x207dc959c, in `-[AGXTextureLayout initWithDevice:...]`.

So it never saw a texture as memoryless. IOGPU gives memoryless resources kernel ID 0 in both 16 and 17. The 16 driver
used to keep them out of the command-buffer resource list through its memoryless-attachment mask, but that mask was now
always empty. Memoryless attachments therefore reached AGXG5P's resource-list walk with ID 0. IOGPUFamily logged "bogus
texture handle 0", and the whole command buffer was rejected (kIOGPUCommandBufferCallbackErrorInvalidResource, 9).
CoreAnimation hit this on nearly every frame.

**Fix** (commit 7aa1327): when the bundle is built, `agx_userland17.py` re-points both loads to +0xc0.
- File offset 0xf17dc: `f9405f2a` -> `f940632a`.
- File offset 0x13159c: `f9405ec5` -> `f94062c5`.
- The old words are checked first, and the new sha256 and cdhash are pinned.
- New AGXMetalA9 cdhash: 56fb8dc7… (bundle tar 6eee769a). The other 47 bundle files are unchanged; the old tar is kept
  for rollback.

## How it was found: metaltest -R render matrix (commit c94f3c1)

| boot | how run | result |
|---|---|---|
| 58 (8:28) | over the early-boot SSH (port 22) | shader compiler refused (`XPC_ERROR_CONNECTION_INVALID`); AGX aborted on an internal blit shader |
| 59 (9:51) | over the new launchd SSH (port 2223) | 33 pass, 2 fail: only the memoryless cases fail. R8b (memoryless depth) and R8d (MSAA memoryless colour) both give Code=9 InvalidResource. Plain, IOSurface, '&BGA' compressed, heap, view, depth and MSAA-private cases all pass. |
| 60 (10:44) | port 2223, fixed driver | 37 pass, 0 fail |

## Side fix: SSH as a launchd daemon (commit a9f7974)

dropbear on port 22 is started by plusra1n-earlyboot, the `mount-phase-1` boot task. Processes run over it count as
part of that boot task, so:
- `launchctl print` answers `141: Reentrancy avoided`;
- `launchctl submit` silently does nothing;
- Metal's MTLCompilerService XPC connection is refused.

`install17 patches` now adds one job to launchd's service cache: `com.plusra1n.dropbear-svc`, the same re-stamped
dropbear on port 2223 (`-F -E`, RunAtLoad, KeepAlive, System session, PATH set). Port 22 is unchanged as the fallback.
On boot 59 the job ran with PPID 1, and shaders compiled over it. Its `/bin/launchctl` is not a platform binary, so it
answers `154`; that is harmless.

## Open
- SpringBoard asks for a passcode after restart. The phone has none, but with no SEP iOS cannot confirm it.
- Setup Assistant still runs (the "Hello" screen), so there is no wallpaper.
- Touch is not wired (plan: docs/ios17-logs/56-touch-plan.md).
- The CPU is stuck at 396 MHz, so boot reaches the UI only after about 6 minutes.
- The battery is not charged on storage boots (78 % at 10:53).

Captures (private, not in git): `plusra1n-research/ios17/2026-12-10-boot58/`, `-boot59/`, `-boot60/` (metaltest
logs, photos) and `2026-12-10-agx-rollback/` (previous driver tar).
