# iOS 17 milestone #1 (no-KPP boot): iBEC already supports a monitor-less kernel

**Date:** 2026-12-02. Static RE of the 6s Plus **iBoot-7459.140.15** (15.8.8 iBEC, `s8000`, load base
`0x870000000`), read-only, no device. Decrypted iBEC from the project's `stock-sshrd-chain` build.

## The question
The A9 boot gate for iOS 17 (`docs/research/ios17/FEASIBILITY.md` §2a): the A9 kernelcache normally carries a
0xC000-byte **KPP monitor** Mach-O as a trailer after the LZSS stream; iBoot loads it into TZ0 and the monitor
launches the kernel. The iOS 17 A10 kernel has **no** such monitor (it uses CTRR). Does booting it on A9 require
patching iBoot to skip the monitor, or does iBoot already handle a monitor-less kernelcache?

## Finding: iBoot has a native no-monitor path — no iBoot patch needed
The monitor dispatcher (function entry ~`0x870037240`) does, in order:
- `bl 0x870037038` — locate/validate the monitor image embedded in the loaded kernelcache. Returns a pointer, or
  **NULL** when there is no monitor (its body dispatches on image-type codes `0x100/0x200/0x300` and panics
  `0x14d`/`0x166` on a malformed one).
- `0x870037288: cbz x0, 0x8700372d0` — **if the locate call returned NULL, branch past *all* monitor setup** to the
  normal kernel-entry path. Only when a monitor is present does it version-check it and call the TZ0 setup
  (`0x8700373e4`), which is the routine that checks the monitor fits TZ0 (`cmp x8,x19; b.hs`, else panics
  `"monitor too large"` @ `0x870037430`) and programs the region.

So **iBoot already boots a kernelcache that has no monitor, directly, with no TZ0 setup.** There is nothing to patch
in iBoot for the no-KPP path.

## What this actually changes
Milestone #1 is therefore **not an iBoot-patching problem** (hard, and what I first assumed) but a **kernel-packaging**
one (bounded, implementable and unit-testable off-device):

- The A9 packager (`src/plusra1n/kernel_image.package_lzss` / `lzss_layout`) *requires* the 0xC000 KPP trailer and
  keeps it byte-for-byte from the A9 IPSW kernel. For iOS 17 we need a **monitor-less complzss IMG4**: `complzss`
  header + LZSS stream of the CTRR-disabled 17 kernel (`kernel_ctrr.apply_ctrr_disable`), **no trailer**. iBoot's
  `0x37038` then returns NULL and boots it.
- Kernel side: the 17 kernel must not itself fault without an active monitor. Its CTRR *use* is already neutralised by
  `kernel_ctrr`; whether any remaining monitor/`gxf` dependency panics is the first thing a boot would show.

## Concrete next implementation step (off-device, testable)
Add a research packaging mode to `kernel_image` that emits a trailer-less `complzss` IMG4 (guarded to A9 research
targets), round-trip-checked: `lzss_layout` of the output must be `header + stream` with no 0xC000 tail, and the
LZSS must decompress back to the input Mach-O. Then the existing kernel-swap boot (`build/boot ios16-sshrd
--kernel-from n66ap-21H461`) can carry the monitor-less 17 kernel for the first hardware boot attempt — which,
unlike a blind attempt, has a defined expectation (iBoot reaches kernel entry; the kernel then either prints or
panics at platform init for lack of the A9 SoC drivers, the §4 work).

## Packaging: compressed vs uncompressed (to settle at the first boot)
iBEC references the Mach-O magic `0xfeedfacf` in several places (`0x8700103c8`, `0x870011688`, `0x8700121cc`),
including inside the monitor-locate path — i.e. it inspects the kernelcache as a Mach-O. It does **not** build the
`complzss` magic (`0x63 0x6f 0x6d 0x70 ...`) from immediates, and the string `complzss` is absent from this image.
That strongly suggests this iBEC will accept a **raw (uncompressed) Mach-O** kernelcache (`rkrn`), which would make the
monitor-less iOS 17 package trivial: wrap `kernel_ctrr.apply_ctrr_disable(17-kernel)` as an IM4P `rkrn` **with no
compression and no 0xC000 trailer** — no LZSS encoder needed. The two viable packagings, in order of preference:
1. **Uncompressed** `rkrn` IM4P of the CTRR-disabled kernel, no trailer (trivial, fully testable off-device for the
   round-trip; iBoot path unconfirmed).
2. If iBoot rejects uncompressed, a **trailer-less `complzss`** (needs an Apple-LZSS encoder, which the repo does not
   yet have — the current A9 path only re-encodes via `img4 -P` bpatch over the *same-size* IPSW stream).
Which one is a single boot experiment; until then do not wire either into the production packager.

## Addresses (iBoot-7459.140.15, base 0x870000000)
| what | VA |
|---|---|
| monitor dispatcher entry | ~`0x870037240` |
| monitor-locate call | `0x870037038` |
| **no-monitor skip** `cbz x0` | `0x870037288` → `0x8700372d0` |
| TZ0/monitor-fits-setup fn | `0x8700373e4` |
| `"monitor too large"` panic | `0x870037430` (string VA `0x870059101`) |

Reproduce: decrypt the 15.8.8 iBEC (kept by `boot-stock-sshrd` in `build/stock-sshrd-chain-*/iBEC.dec`); it is a raw
arm64 image at base `0x870000000`; scan for the string ADR and walk the callers (Xcode's `llvm-objdump` can't do raw
binaries — a tiny in-repo ARM64 decoder was used).
