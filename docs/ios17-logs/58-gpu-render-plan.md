# Boot 57 (d5d): glitchy lock screen - merged causes and fix plan

Scope: read-only analysis off the phone. Nothing here was run on the device. "Proven" means shown in static code or in the decoded boot-57 log. "Inferred" means not shown.

## What actually runs (proven)

- **Kernel GPU stack:** from the d5d `gpu` + `gpu-shims` stage (kernel_gpu_17.py). It is the iPadOS 16.7.16 pair:
  - IOGPUFamily 65.60.1, which replaces 93.40.4 (__TEXT 0xfffffff0054e09c0, __TEXT_EXEC 0xfffffff005fc5000)
  - AGXG5P 227.6.5 and AGXFirmwareKextG5P 227.6.5
  - the shim blob at 0xfffffff005feaa00
- **Userland GPU stack:** iOS 17 Metal and IOGPU.framework, plus AGXMetalA9 (16.7.16) with libagxshim.

## Causes

### 1. Every rejected CoreAnimation command buffer comes from one resource-list entry with ID 0 (proven, new in this merge)

I traced the full kernel path. Addresses are in the booted kernel k57/kernel.raw:

1. `IOGPUCommandQueue::processCommandBuffer` (0xfffffff005fe3694) is the AGX queue's vtable slot +0xa8.
   - The AGX queue vtable is 0xfffffff006e18728.
   - Slot +0xa8 is at 0xfffffff006e187d0 and holds 0xfffffff005fe3694.
2. Inside it, at 0xfffffff005fe3a24, it calls queue slot **+0xc0**. That slot (0xfffffff006e187e8) holds **AGXG5P 0xfffffff005ffef40**. The arguments are the queue, the device (queue+0x488) and the command buffer's resource-list header.
3. 0x5ffef40 creates a resource-list object (vtable 0xfffffff006e17ec8 stored at 0x5ffefa8). It then calls that object's slot +0x78, **0xfffffff005ff97dc**, at 0x5ffefcc, and returns NULL if the call returns false.
4. 0x5ff97dc walks the list:
   - Entries are 64 bytes, starting at header+0x20. The entry count is at header+0x1c, the same layout processCommandBuffer checks at 0x5fe39a4-0x5fe39bc.
   - Each entry holds up to 6 u32 resource IDs (count at entry+0x5e, IDs at +0x20, u16 flags at +0x50).
   - For each ID it calls stub 0x602e598. That stub goes through GOT 0xfffffff006e16ba0, which holds 0xfffffff005fdad74 (verified). 0xfffffff005fdad74 loads device+0x10 and jumps to the logging lookup 0x5fc69fc.
5. If an ID is 0, the lookup logs **"trying to get apparently bogus texture handle %d"** (0xfffffff0054e5073, logger 0x5fc624c) and returns NULL. Then:
   - `cbz x0` at 0x5ff9974 jumps to 0x5ff9c74 (return false).
   - 0x5ffef40 returns NULL.
   - processCommandBuffer takes `cbz x27, 0x5fe3bfc` at 0x5fe3a34, which runs `mov w8,#9; str w8,[queue,#0x520]`.
   - 9 is **kIOGPUCommandBufferCallbackErrorInvalidResource**.

This matches the log:

| Log signal | Count |
|---|---|
| "bogus texture handle" entries, all handle 0 | 2,714 (2,709 on backboardd display thread 0x44e) |
| "Invalid Resource (00000009:kIOGPUCommandBufferCallbackErrorInvalidResource)" | about 2,718 |

Most of the Invalid Resource entries are labelled `com.apple.coreanimation.command-buffer`. There is one ID-0 resource-list entry per rejected CoreAnimation command buffer. The walk stops at the first bad ID, so the log shows one line per buffer. The rate is about one per frame, roughly 405k ticks apart (inferred to be 16.7 ms).

This settles a disagreement between the investigators. The handle-0 lines are not about events, fences or the submit-queue lookups (the iogpu investigator's guess, which its refuter rejected). They come from the resource list that AGXMetalA9 fills through IOGPU 17's `IOGPUResourceListAddResource`:

- AGXMetalA9 has 322 references to that function.
- At 0x207cb5010-0x207cb5038, for example, it copies a 24-byte args block from the resource object, at ivar offset +0x20..+0x38, and passes it in.

Inferred: some resource that CoreAnimation binds every frame reaches the list with kernel resource ID 0. Earlier metaltest runs (compute, blit, compute-texture) passed, so ordinary buffers and textures get real IDs. The leading suspects, all inferred, are:

- IOSurface-backed textures: CA render targets, framebuffer surfaces, layer backing stores
- compressed ('&BGA') IOSurfaces
- an IOGPU 17 resource type, such as a suballocated, heap or view resource, whose ID the 16.x driver copies from the wrong place

Visible effect (inferred): a rejected command buffer never writes its target. The display then swaps out surfaces holding stale or uninitialised memory, which shows as random-coloured static. Frames where the target was written earlier, or where a buffer succeeded, show text, so the text appears to flash. This fits the owner's report: sharp "Press home to open" and (i) next to noisy blocks.

### 2. The CA "Metal failed to load render pipeline / Failed to find reflection in binary archives" lines are harmless and independent (proven, with one small gap)

- QuartzCore's loader 0x18955c468 uses `newRenderPipelineStateWithDescriptor:options:4` (FailOnBinaryArchiveMiss) against the default.metallib archive. That archive has no G5P binaries, so every lookup misses.
- The builder 0x18955c000 then compiles at run time (0x18955c210 / 0x18955c26c).
- A runtime compile failure would be loud: CA logs "Metal failed to build render pipeline", retries once, then calls abort_with_payload at 0x18955c460. That would crash backboardd.
- In all six tracev3 stores there are 0 "Metal failed to build render pipeline" entries. In stackshot sd57a, backboardd 0x44e is idle and not waiting on MTLCompilerService.

So the pipelines compile. They do not cause the bogus handles and have no link to compression. Remaining gap: the silent no-compile exit at spec+0xd bit 2 (0x18955c0a0) is unresolved.

Separately, RenderBox cannot open `default.pipelinelib/pipelines.g5p` (MTLLibraryErrorDomain 6). That is also a precompiled-cache miss and minor.

### 3. IOSurface compression is still on in every CoreAnimation process (gate proven; effect inferred)

- iOS 17 QuartzCore once-block 0x189583f68 sets gate 0x1f48cddc0 = 1 for any ChipID other than 0x7000 and the table at 0x18970ff58 (0x8010/0x8011/0x8015). The A9 is not in that table.
- iOS 16.7.16 listed the A9 (table 0x1884ee7d8 includes 0x8000/0x8003/0x8001), so Apple never turned compression on for A9.
- The override is the preference `CAEnableIOSurfaceCompression`, read with CFPreferencesGetAppBooleanValue and kCFPreferencesCurrentApplication. The gate is overwritten at 0x18958404c.

Not proven:
- That any boot-57 surface was actually compressed. There is no pixel-format dump.
- That `_CAIOSurfaceCreateDefault` is on the render path. It has no direct callers in .03.
- That compression produces the ID-0 resource.

Correction: at site 0x1895261f0, with gate=1 and universal-buffer-compression=0, the code stores mode 0 (0x18952624c). So that site does not compress.

The interaction is open. Compression may be the source of the ID-0 resource, or it may be an independent cause of the static, or it may do nothing. The RAM-only repro in step 1 of the plan tells these apart.

### 4. The black wallpaper is mostly not a GPU problem (proven from the log)

SpringBoard is showing the setup cover sheet (SBDashBoardSetupViewController). The CSWallpaperComponents in that state are `hidden: YES; alpha: 0.00` and purplebuddy holds SBLayoutRolePrimary. PosterBoard is idle (2.8 MB).

It is still unknown why setup runs, given that earlyboot writes SetupDone and SetupVersion 11.

## Ranked fix plan

### 1. Userland repro matrix with metaltest (RAM-only, no disk write)

Extend metaltest with a render pass. For each case, check `commandBuffer.status` and `error`:

- (a) a render pipeline drawing into a plain MTLTexture
- (b) the same, rendering into an IOSurface-backed texture (`newTextureWithDescriptor:iosurface:plane:`) with format 'BGRA'
- (c) the same with a compressed '&BGA' IOSurface
- (d) a fragment shader that samples an IOSurface-backed texture
- (e) a buffer or texture allocated from an MTLHeap, plus a texture view

Run it the same way as the earlier 30-pass metaltest.

What to look for: the case that returns MTLCommandBufferErrorDomain Code=9, together with one new kernel "bogus texture handle 0" line in the decoded log, names the resource type. If only (c) fails, compression is the root of the handle-0 problem.

Then trace that type's resource-ID source off the phone. Compare AGXMetalA9's inline copy at 0x207cb5010 (ivar via GOT 0x207e20da0) with IOGPU 17's resource layout and IOGPUResourceListAddResource.

### 2. Kernel variant d5d+skip0: tolerate a failed resource-list lookup (RAM-only, tethered kernel)

One word changes in AGXG5P:

| Address | Old | New |
|---|---|---|
| 0xfffffff005ff9974 | 0xb4001800 (`cbz x0, 0x5ff9c74`) | 0xb4fffe80 (`cbz x0, 0x5ff9944`) |

A NULL lookup then skips that ID and moves to the next one, instead of failing the whole list. The logger still fires, so the signal is kept.

Pin it as a new variant with before/after words and the same gates as d5d. Change only this on that boot.

What to look for:
- The bogus-handle lines stay at about one per frame.
- The Invalid Resource / Code=9 count drops to about 0.
- AGX PerformanceStatistics recoveryCount stays 0 and there are no "GPU Hang - Channel Restart" lines.
- The owner sees a stable lock screen with no static.

Risks:
- If the skipped resource's memory is mapped only through residency, the GPU may fault. That would show as a hang/restart, a black frame or a panic. It is tethered and RAM-only, so a reboot recovers.
- This hides the userland bug rather than fixing it. Use it as a test and as a stopgap.

### 3. Real fix for the ID-0 resource, depending on what step 1 finds (libagxshim or IOGPU-side)

- **If the IOSurface path fails:** make the IOSurface texture get a kernel resource ID, by fixing the args copy or the creation path in the shim.
- **If only compressed surfaces fail:** go to step 4.

A shim change can be tested RAM-only first (DYLD_INSERT with metaltest). Installing it into the AGXMetalA9.bundle on disk1s8 needs the owner's typed "yes, write".

### 4. Compression off: `CAEnableIOSurfaceCompression=false` (needs "yes, write")

Add write_mobile_prefs calls in plusra1n-earlyboot.c for:
- com.apple.backboardd
- com.apple.springboard
- com.apple.PosterBoard
- purplebuddy: its file already exists and the helper uses O_EXCL, so it needs merge logic

Each one gets `<key>CAEnableIOSurfaceCompression</key><false/>`. The file itself lives in the RAM /var, but the earlyboot binary sits on disk1s8, so this needs the owner's typed "yes, write". Do this only if step 1 shows '&' surfaces fail, or if a read-only check shows compressed surfaces exist.

What to look for:
- In `log stream --level info`: "IOSurface Compression Enabled: NO" for each process.
- No '&' pixel formats.
- The static and Code=9 counts compared with boot 57.

### 5. Wallpaper / setup state (read-only first)

On the next boot, decode the SetupAssistant "BYSetupAssistantNeedsToRun" reasons (subcache .13) and find why purplebuddy runs. Any purplebuddy-key fix is again an earlyboot change and needs "yes, write". Even after setup finishes, a fresh RAM /var has no poster, so expect black or a default wallpaper (inferred).

### Not recommended

- **CA_DISABLE_PRECOMPILED_PIPELINES:** unverified, needs a disk write, and would at most remove the log noise.
- **Silencing ID-0 logging:** it hides the signal.
- **Any ChipID spoof:** forbidden.

## Owner's note: "it turned off before I could get a clean shot"

A new photo is not needed. The decoded log already pins the fault. For the next test boots, start a video before pressing Home and keep recording. The lock screen goes dark again after its idle timeout, which is normal.
