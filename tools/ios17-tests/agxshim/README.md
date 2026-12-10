# libagxshim.dylib + metaltest (GPU userland, task B)

Off-phone build only. Nothing here has run on the phone.

## Build (this Mac, Xcode iphoneos SDK 26.5, arm64, deployment 16.0)
- `shim/build.sh`: links libobjc and libSystem only, install name `@loader_path/libagxshim.dylib`, signed `ldid -S` (ad hoc,
  no entitlements; entitlements on a dylib are ignored). Exports `_copyAndNullifyRefsInDescriptor`, `_agxshim_install`,
  `_agxshim_status`.
- `test/build.sh`: builds `metaltest` (Foundation + Metal, libagxshim weak-linked), signed `ldid -Sgpu-entitlements.plist`
  the same way plusra1n-battery was signed (`tools/battery/battery-entitlements.plist` pattern: platform-application,
  container-required false, iokit-user-client-class = IOGPUDeviceUserClient, AGXDeviceUserClient, IOGPUMemoryInfoUserClient,
  IOSurfaceRootUserClient). It embeds `kernels.metallib` only if the Xcode Metal toolchain is installed
  (`xcodebuild -downloadComponent MetalToolchain`, not installed now); otherwise the precompiled step SKIPs unless
  `-L file.metallib` is given.

## How AGXMetalA9 binds `_copyAndNullifyRefsInDescriptor` (decision)
AGXMetalA9 imports the symbol two-level from Metal (ordinal = Metal). Metal 17 does not export it, so dyld refuses the image.
DYLD_INSERT_LIBRARIES alone does not fix a two-level bind.
1. **Primary: link it.** When AGXMetalA9 is extracted from the 16 cache, add `LC_LOAD_DYLIB @loader_path/libagxshim.dylib`
   and set the symbol's library ordinal to that new dylib. Put libagxshim.dylib next to AGXMetalA9 (in AGXMetalA9.bundle).
   Every process that loads AGXMetalA9 then loads the shim. The shim's constructor runs after the whole load batch is mapped
   by the ObjC runtime and before AGXMetalA9's initializers, so the categories are in place before the driver runs (on macOS
   27, a dependent's classes are visible in its dependency's constructor). No environment variable is needed, so this also
   works for launchd-spawned daemons.
2. **Fallback:** set the ordinal to `BIND_SPECIAL_DYLIB_FLAT_LOOKUP` (-2). The shim must already be loaded: metaltest
   weak-links `@loader_path/libagxshim.dylib` (so copy the shim next to metaltest), or use DYLD_INSERT_LIBRARIES. Categories
   that target classes loaded later are installed on a global queue after each image load, because
   `objc_addLoadImageFunc` calls back with the runtime lock held (objc_getClass there aborts, seen on macOS). metaltest also
   calls `agxshim_install()` synchronously right after `MTLCreateSystemDefaultDevice`.

Weak-binding the symbol is wrong: it is called at 6 sites (ray tracing), and each site releases the result.

## Texture storage mode (memoryless): fixed in the driver packaging, not in the shim (2026-12-10)
Metal 17 inserted `colorSpaceConversionMatrix` into `MTLTextureDescriptorPrivate` before `resolvedUsage`, `cpuCacheMode`,
`storageMode`, so `storageMode` moved from +0xb8 to +0xc0 (`-[MTLTextureDescriptorInternal setStorageMode:]` stores at
+0xb8 in Metal 16 0x181a30e78, at +0xc0 in Metal 17 0x187a72a10). AGXMetalA9 reads +0xb8 through `descriptorPrivate` at
two sites (0x207d897dc, 0x207dc959c), so on 17 it took `cpuCacheMode` (0) as the storage mode and never treated a
memoryless texture as memoryless. Those textures have resource ID 0 in IOGPU (16 and 17 alike), and the 16 driver keeps
them out of the kernel resource list only when it knows they are memoryless (inferred; confirmed only when metaltest -R
R8b/R8d pass); on 17 they went in and AGXG5P rejected the
command buffer ("bogus texture handle 0", Code=9: metaltest -R R8b/R8d, CoreAnimation). `agx_userland17.patch_driver`
moves both loads to +0xc0 (`code_patches` in `agx-userland-17.json`, old and new words checked). No shim change.

## What the shim provides (evidence in `evidence/`)
| item | 16 behaviour (16.7.16 cache) | shim on 17 |
|---|---|---|
| `copyAndNullifyRefsInDescriptor(desc)` | Metal 0x181ace718: `[desc copy]`, clears every MTLBuffer reference (triangle: vertex+index, motion triangle: keyframe buffers+index, motion bbox: keyframe buffers, bbox: bbox buffer; all: primitive data; instance: instance descriptor buffer, instanced AS array, motion transform buffer and count). Returns +1 | same order and selectors. Each setter is guarded with respondsToSelector:. Also clears 17's curve and indirect-instance buffers |
| `-getPipelineScript` (4 descriptor classes) | `const PipelineScript*` = GetRoot of an "AIRP" flatbuffer owned by the descriptor (0x181aca004) | `-newPipelineScript` (+1 dispatch_data) is mapped contiguous and held by the descriptor until the next call; returns the root |
| `-pipelineScript` / `-setPipelineScript:` (MTLCompileFunctionRequestData) | raw pointer ivar +0x90 | `-airScript` / `-setAirScript:` (dispatch_data). A root → data table maps a pointer back to its data |
| substream `...Descriptor:` / `...AccelerationStructures:` | SW ray-tracing encoder | forwards to `...:access:` with `AGXSHIM_SUBSTREAM_ACCESS` (default 3) |
| `-waitUntilSignaledValue:timeoutMS:` | not in A9 / 17 chain | polls `-signaledValue` (on `_IOGPUMetalMTLLateEvalEvent`, else `AGXA9FamilyLateEvalEvent`) |

Methods are added only where no class in the chain implements the selector, so the shim never overrides anything.
`AGXSHIM_VERBOSE=1` logs to stderr.

## Phone run (to do; needs the owner's go-ahead and a Metal/IOGPU/AGX userland, which the ramdisk does not have)
`/mnt1/metaltest [-t 10] [-L kernels.metallib]` with libagxshim.dylib in /mnt1. Both cdhashes go into the trust cache
(trustcache-extra.json style). Expected output: `---- STEP` / PASS / FAIL / SKIP / INFO lines, then
`SUMMARY pass= fail= skip=`. Exit code = number of FAILs; 100+ = aborted; 101 = watchdog.
