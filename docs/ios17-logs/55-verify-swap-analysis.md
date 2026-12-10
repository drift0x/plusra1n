# Why ADBE verify_swap rejects the AGXMetalA9 CoreAnimation frames: offline analysis (2026-12-09)

Read-only, multi-agent: three traces (kernel verify_swap checks in the booted kernel raw a1390434; what iOS 17
IOMobileFramebuffer/QuartzCore submit, from the 21H461 shared cache subcaches extracted temporarily and deleted; project
history), each re-derived by an adversarial verifier. The synthesis uses only upheld claims. Kernel VAs are often written
0x5xxxxxx for 0xfffffff005xxxxxx; userland addresses are 21H461 shared-cache addresses.

SYNTHESIS: why verify_swap rejects the AGXMetalA9 CoreAnimation frames (boot 52)

This uses only the claims the verifiers upheld. Refuted claims are not used: the history lens's "DRM is a constant return 1", the userland lens's "compression is impossible", the tracer's "force-true by replacing `br x2`", and "no frame ever reached the screen". I did no new device or kernel work.

0. Framing (verified)
- verify_swap is not 16.7 code. It is the iOS 17 AppleMobileDispH9P code (AppleH7DisplayPipe / AppleMobileADBE0, vtable 0xfffffff006d60910).
- IOMobileGraphicsFamily 343 is also the iOS 17 one: selector 5 takes a 0x508-byte record, and the swap ID is read at +0x98 (0x5cd12c0).
- Userland IOMobileFramebuffer sends the same 0x508 record. So a 16-vs-17 swap-structure change is ruled out.
- Check order:
  - base 0x5cf8568, per enabled layer: DRM, then format vt+0xb98 = 0x5d01830, then planes 0x5cf7864, then source rect 0x5cf8004, then buffer size 0x5cf8108, then YUV pitch 0x5cf826c, then scaling ratio 0x5cf8390;
  - then passthrough 0x5d02380;
  - then 0x5d01cb8;
  - then verify_scaling 0x5d01e40;
  - then layer count 0x5d01c34;
  - then regions 0x5d01f7c;
  - then clock 0x5d02124.
  The first false becomes 0xe00002c2 (0x5cd2f20).

1. Which check rejects the frames
It cannot be decided statically. Shortlist, most likely first:
- (a) **Format check 0x5d01830.** It fails silently (0x5d01c00, returns 0x5d01c04).
- (b) **Layer count 0x5d01c34.** It fails silently when 3 or more layers are active (`cmp w22,#3` at 0x5d01c78).
- (c) **Scaling ratio 0x5cf8390 or buffer size 0x5cf8108.** Both fail silently: scale outside 1/4..4, a buffer under 32x32, or a buffer shorter than the source rect.

Evidence:
- Verified: boot 52 had 3 of 3 samples inside swap_queue's own "verify_swap failed" IOLog (0x5cd2f20 → 0x77a7648) and none in a sub-check IOLog.
- Verified: the format, plane, layer-count, scaling, buffer and downscale failures log through stub 0x5d24a60, whose GOT 0x6d5bab8 points to the empty function 0x5cc8540. verify_scaling, regions, clock, passthrough and DRM log through real IOLog.
- Inferred: the failing check is a silent one. This is weak evidence, about a 1/8 chance of being wrong.

Ruled out (verified):
- ABI mismatch.
- Passthrough: it only applies to the '===N' formats.
- YUV pitch: it only applies to YUV formats.
- The 4096-pixel / 16.7 Mpx source limits.
- DRM. For AppleMobileADBE0, vt+0x7e8 = 0x5d0d6a8 returns 1 while +0xadf8 is null. That field is only written in the DisplayPort hot-plug path. It is a real check, not a constant pass, but it passes on the internal panel.

Plane count 0x5cf7864 is only reached after the format check passes, so it matters only for a listed format allocated with the wrong number of planes.

2. The surface property behind it
- **Leading candidate (inferred): CoreAnimation picks a compressed '&' framebuffer format.** Each of these steps was verified by the userland refuter:
  - QuartzCore's display init sets the "compression allowed" bit (display+0x6d28 bit 9) to 1 by default (0x18958e5d0-0x18958e5e4).
  - IOMFBCompressionSupport only clears it if the key exists (cbz at 0x18958ebe0). The key is absent from AppleMobileADBE0 and from built.raw.
  - The ChipID gate 0x1f48cddc0 is off only for 0x7000, 0x8010, 0x8011 and 0x8015 (table 0x18970ff50). The A9 ChipID (0x8000/0x8003), not an iOS 17 chip, therefore gets compression on. On a real T8010 device the gate would be off, so this is a re-host artefact.
  - vt+0x880 (0x18951da54) then turns the format into a '&' fourcc via 0x18951df90.
  - H9P's format table has 35 formats and no '&' entry, so the frame is rejected silently at 0x5d01c00. This matches the stack evidence.
  - Still unresolved: the remaining vt+0x880 gates (+0x6c70 width limit, +0x6c80, +0x6bd5, vt+0x608 = byte +0x6be9, orientation).
  - Why only with Metal is inferred: compressed surfaces can only be produced by the GPU, so CoreAnimation chooses them only when it has a Metal renderer. Boot 51's CPU renderer gave plain BGRA, the colourbars shape that is known to pass (REHOST.md:2983-2986; the completion run was on another build of the same H9P code).
- **Second candidate: 'RGhA'.** CoreAnimation chooses it on the EDR/deep path, or on the wide-colour path (csel at 0x1895205d0-0x1895205e0). It also fails the format check silently.
- **Third candidate: more than 2 active layers.** IOMFBNumLayers is absent, so CoreAnimation keeps its multi-layer bit 0x400 (0x18958ec08), while H9P can blend at most 2 layers.
- Nothing yet ties any candidate directly to the boot-51 vs boot-52 difference. The only change between those boots was the trust cache plus the AGXMetalA9 bundle (verified).

3. Smallest fix, lowest risk first
- **(i) Userland default: CAEnableIOSurfaceCompression = NO** (key CFString 0x1e68fc940), set in backboardd's preferences.
  - It writes a prefs plist on the phone's data volume, so it needs the owner's typed approval. It is trivially reversible.
  - Before using it, confirm offline which preferences domain QuartzCore reads.
  - If the cause is RGhA instead: CAEnableDeepFramebuffer = NO. It only overrides the MobileGestalt answer 'Aixt/MEN2O2B7f+8m4TxUA' and may not cover the wide-colour path.
- **(ii) Kernel, in RAM in the boot bundle, no phone disk write: publish IOMFBCompressionSupport = false on AppleMobileADBE0.**
  - This takes a setProperty in a cave, in display-graft.json 'h9p' following the S5 cave precedent.
  - CoreAnimation reads the key at 0x18958ebd0-0x18958ebfc and clears bit 9. Check offline what value type it expects (boolean or number).
  - This also tells CoreAnimation the truth: A9 scan-out cannot decode compressed formats.
  - If the cause is the layer count, publish IOMFBNumLayers {MaxNumLayers = 2} the same way.
- **(iii) Shim: a libagxshim constructor that sets the preference in-process** before QuartzCore's once-block 0x189583f68 runs.
  - It needs a shim rebuild and a trust-cache change (a disk write), and the load order is a risk.
- **Rejected options:**
  - Adding '&' or RGhA formats to 0x5d01830 / 0x5cf7864: the hardware cannot scan them out, and the plane table expects 0 planes for them.
  - Raising the layer or scaling limits.
- **Proof-only, not a fix:** make verify_swap always return true by changing one word at 0x5d02370 from 52800000 to 52800020. The tracer's `br x2` → `mov w0,#1` version would double-pop the stack and panic.

4. Cheapest decisive test
- **Offline first, zero risk.** Re-extract subcache .03 under wf56 (under 2 GB, deleted afterwards). Resolve the remaining vt+0x880 gates for this display, the preferences domain for CAEnableIOSurfaceCompression, and how IOMFBCompressionSupport is parsed.
- **Next boot, RAM kernel only, nothing written to the phone.** Apply the 8-word logger redirect. All encodings were verified: 0x5cf7c28, 0x5cf80e8, 0x5cf8204, 0x5cf836c, 0x5cf84ac, 0x5d01c00, 0x5d01c98 and 0x5d01dc4, each changing a `bl` to 0x5d24a60 into a `bl` to 0x5d249c4.
  - Then take one 10 ms spindump of backboardd while frames are being rejected. The new IOLog frame's return address names the failing branch:

| Return address | Check |
|---|---|
| 0x5d01c04 | format |
| 0x5d01c9c | layer count |
| 0x5cf84b0 | scaling ratio |
| 0x5cf8208 | buffer size |
| 0x5cf7c2c | plane count |
| 0x5cf80ec | source rect |
| 0x5d01dc8 | video downscale |
| 0x5cf8370 | YUV pitch |

  - If the property cave from (ii) is ready, add it in the same boot. If frames are then accepted and the backlight lights on wake, compression is confirmed and fixed in one boot. If frames are still rejected, the diagnostic names the branch: 0x5d01c04 with compression off points to RGhA, and 0x5d01c9c means the layer count.
- **Clean confirmation (disk write, owner approval):** `install17 gpu-remove`, as an A/B test against boot 51.
