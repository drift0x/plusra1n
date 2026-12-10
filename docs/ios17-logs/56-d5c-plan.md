# Boot 56 plan: display d5c (compression off + verify_swap logging), iOS 17 EXPERIMENTAL

Follows `55-verify-swap-analysis.md`. RAM-only: the kernel changes, nothing is written to disk1s8.

## What d5c changes (on top of d5b)

1. **NOCOMP.** The carrier's `AppleADBE0-S8000` personality gains `IOMFBCompressionSupport = false`. The personality
   that creates AppleMobileADBE0 has its keys published on that service (BacklightMatching already is, boot 55).
   QuartzCore reads the key on the framebuffer service (0x18958ebd0). A CFBoolean is taken as
   `!= kCFBooleanFalse` (0x1895394c8), so `false` clears "compression allowed" (display+0x6d28 bit 9). Without
   the key that bit stays set by default, the A9 ChipID is not on the off-list, and CoreAnimation submits
   compressed (`&`) surfaces. H9P's format table has no compressed formats, so verify_swap rejected every frame
   (0xe00002c2), and AppleARMBacklight never turned on.
2. **VLOG-\*.** 8 words in AppleMobileDispH9P. Each of the verify_swap sub-check failure logs moves from
   stub 0x5d24a60 (the GOT entry is an empty function) to the IOLog stub 0x5d249c4. Every site passes a
   format string in x0 and its arguments on the stack. The scaling site's x0 is x25, which is always one of
   the two scaling format strings on every path into the block (branches 0x5cf8438/48/6c/74 all come after
   0x5cf842c). Behaviour is unchanged: the check still fails the same way. It only becomes visible, as an
   IOLog frame in a stackshot, and the return address names the check:

   | return address | check |
   |---|---|
   | 0x5d01c04 | unsupported pixel format |
   | 0x5d01c9c | more than 2 active layers |
   | 0x5cf84b0 | scaling ratio |
   | 0x5cf8208 | buffer size |
   | 0x5cf7c2c | plane count |
   | 0x5cf80ec | source rect |
   | 0x5d01dc8 | video downscale |
   | 0x5cf8370 | YUV pitch |

`boot17.STORAGE_DISPLAY` is now `d5c`, and the storage boot refuses a kernel stage built with anything else.

## Expected on the probe boot

- **Pass:** the Apple logo, then the lock screen appears by itself (first frames accepted, so the backlight turns
  on), with no button press needed. AppleARMBacklight power state above 0, and AppleMobileADBE0 swaps advancing.
  `ioreg` shows `IOMFBCompressionSupport = No` on AppleMobileADBE0.
- **Partial:** the key is present but the screen stays dark. Then a spindump during a Home press shows the
  failing check by its IOLog return address (table above), and that names the next fix: for example
  `IOMFBNumLayers`, or the RGhA/EDR path.
- **Fail-safe:** any panic is a kernel fault in this build. The phone force-resets to Recovery, as on boots 52-55.

Battery floor: 10%, read right after the iOS 17 boot.
