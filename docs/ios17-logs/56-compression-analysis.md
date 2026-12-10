# Boot 56 (d5c) result and the d5d fix: compressed CoreAnimation frames (iOS 17 EXPERIMENTAL)

## Boot 56 result

- The boot itself worked: USB at +26 s, SSH, SpringBoard and backboardd running, NOSLEEP held, battery 24 % at 8:41 PM
  (not charging on storage boots).
- `IOMFBCompressionSupport = No` was published at the top level of AppleMobileADBE0, as d5c intended.
- The screen showed the verbose console until the display idled. Home presses: the kernel powered the panel on (ADBE0
  thread, 0x5d095bc panel-on branch), but no frame was ever shown.
- **The verify_swap logs (VLOG-\*) named the failure.** IOLog lines no longer reach the screen once backboardd owns the
  display, and `/dev/klog` is not supported, so the phone's unified log was copied read-only (tar of
  `/private/var/db/diagnostics` plus the display kexts' uuidtext; /private/var is RAM on these boots). The tracev3
  chunks were LZ4-decoded on the Mac (libcompression, `bv41` framing). Firehose entries on thread 0x434
  (`com.apple.coreanimation.display.primary`):

  | count | message (format location, public string arguments) |
  |---|---|
  | 7233 | `0xebef6` ("AppleMobileADBE0", "&BGA"): the VLOG-format line, `%s: unsupported format %s` |
  | 7233 | `0xe1bdd` ("AppleMobileADBE0", counter): the paired swap error |
  | 3 | `request_power_change` |
  | 1 | `default_fb_surface` |

  No other sub-check (layers, scaling, planes, size, pitch, downscale) fired. **Every frame fails only because it is
  compressed (`&BGA`, compressed BGRA).**
- Stackshots at 20 ms caught none of these calls (they are fast). Boot 55's stackshot did not catch a rejection either;
  the rejection evidence before boot 56 came from boot 52.

## Why d5c did not work (multi-agent analysis, refuted and re-checked)

- QuartzCore reads `IOMFBCompressionSupport` only **inside** the `IOMFBMaxSrcPixels` dictionary. Display init fetches
  that dictionary at 0x18958e8a0-8c0 (helper 0x18958fb4c, a non-recursive registry search on the framebuffer service).
  It then calls CFDictionaryGetValue on that dictionary at 0x18958ebd0. This is the only code reference to the key
  string. A top-level key is never read.
- The kernel builds `IOMFBMaxSrcPixels` in code: AppleDisplayPipe::setSizeProperties 0x5cf63a4 creates an
  OSDictionary of 7 limits and publishes it with `this->setProperty` (vt+0xc0, `blr x8` at 0x5cf64d4). That replaces any
  personality value.
- With no key, bit 9 of display+0x6d28 ("compression allowed") keeps its default 1 (0x18958e5d0-e4). The framebuffer
  format chooser vt+0x880 = 0x18951da54 tests bit 9 (0x18951dadc) and the global gate 0x1f48cddc0, picks converter
  mode 2/3, and 0x189520324 maps 'BGRA' to '&BGA'. The gate is set by a once-block (0x189583f68) that turns compression
  off only for MobileGestalt ChipIDs 0x7000, 0x8010, 0x8011 and 0x8015 (and 0xfe00). The A9 is not on that list.
- Value handling (0x1895394c8): a CFBoolean gives `!= kCFBooleanFalse`, and a CFNumber gives its int value. So
  `<false/>` clears bit 9.

## d5d (RAM-only kernel)

d5d = d5c + 2 changes:
- **NOSETMAX:** the word at 0x5cf64d4 changes from `d63f0100` (`blr x8`, setProperty) to a nop. The word is gated on
  the 13 surrounding words and the string 'IOMFBMaxSrcPixels'. w21 = 1 is still returned, and both exits release the
  builder's own dictionary (0x5cf6514) and symbol (0x5cf64ec), so nothing leaks. The string has one cross-reference in
  the kernel.
- **MAXSRC:** the carrier's AppleADBE0-S8000 personality gains `IOMFBMaxSrcPixels` with the 7 limits exactly as boot
  56 published them, plus `IOMFBCompressionSupport = false`:
  - MaxSrcRectWidth 4096
  - MaxSrcRectTotal 16777216
  - MaxSrcBufferWidth 65536
  - MaxSrcBufferHeight 65536
  - MaxVideoSrcDownscalingWidth 3888
  - VideoClock 200000000
  - PixelClock 360000000

Rejected options:
- Accepting `&` formats in H9P: the display engine cannot scan out AGX-compressed surfaces.
- A personality dictionary without the nop: it is overwritten, as d5c's key was.
- Deleting `IOMFBMaxSrcPixels`: the read is then skipped and bit 9 stays 1.
- Spoofing the ChipID: device-wide side effects.

Fallback, if `&` frames remain (for example from gate-only sites such as `_CAIOSurfaceCreateDefault` 0x189582ec4):
`CAEnableIOSurfaceCompression = false` for backboardd. It is read once per process at 0x189584038-4c and overrides
the gate. It needs a preference file present before backboardd starts. That needs the owner's approval, and a disk
write if it is made permanent.

## Expected on the d5d boot

- Registry: AppleMobileADBE0 has `IOMFBMaxSrcPixels` with 8 keys, including `IOMFBCompressionSupport = No`. If the
  dictionary is missing, QuartzCore logs `kIOMFBSourceLimitsKey missing!`; that is the failure signature.
- Unified log: no `unsupported format &...` entries on the display thread. Either accepted swaps, so the lock screen
  appears, or a different VLOG line names the next check.
