# iOS 17 on the iPhone 6s Plus (A9) — static feasibility study

**Date:** 2026-12-02. All work is read-only static analysis on the Mac — **no device**.
Supersedes the short `docs/IOS17_FEASIBILITY.md` note with measured numbers.

## What was compared
| Kernel | SoC | Role here |
|---|---|---|
| `kernelcache.release.ipad6f`, iPadOS 16.7.16 (A9, iPad5) | A9 Twister | the kernel plusra1n **already boots** on the 6s Plus |
| `kernelcache.release.ipad7b`, iPadOS 17.7.11 / 21H461 (A10, iPad6 `J71bAP`) | A10 Hurricane/Zephyr | the **oldest** iOS 17 kernel; the port target |

A10 (iPad6/7) is the oldest A-series Apple shipped iOS 17 on. **No A9 device ever received iOS 17**, so unlike the
iOS 16 port there is no A9 iOS 17 donor kernel to transplant from — every A9 platform driver has to be re-hosted in
the A10 iOS 17 kernel.

## Findings

### 1. No instruction-set wall (the decisive good news, verified two ways)
A10 is ARMv8.1 and can use LSE atomics (`ldadd`/`cas`/`swp`...) that the ARMv8.0 A9 cannot execute. The A10's **iOS 16**
kernel uses ~16.6k of them. But the **iOS 17 iPad6/7 kernel uses ZERO LSE atomics** — it falls back to `ldxr/stxr`
exclusive pairs (37,411 of them), which run on A9. Counts (two independent passes agreed):

| Kernel | LSE atomics | ldxr/stxr | total instr |
|---|---|---|---|
| A9 iOS16 | 0 | 33,864 | 1.75 M |
| A10 iOS16 | 16,609 | 372 | 1.69 M |
| **A10 iOS17** | **0** | 37,411 | 1.81 M |

This was expected to be the single hardest wall (you cannot hand-fix ~16k instruction sites). **It is absent.**

### 2a. The first boot gate is the KPP monitor, not the drivers (2026-12-02, with phone access available)
The A9 kernel **image format itself** requires a 0xC000-byte **KPP monitor** Mach-O trailer, kept byte-for-byte from
the A9 IPSW kernel (`kernel_image.lzss_layout` / `package_lzss`): on A9, iBEC loads that monitor to protect the kernel.
The iOS 17 A10 kernel is LZFSE (`bvx2`), 5 fields, **no KPP trailer** — it relies on CTRR hardware instead. So the CTRR
text patch (#2 / `kernel_ctrr.py`) neutralises the kernel's *use* of CTRR but does **not** by itself make a bootable A9
image: there is no KPP monitor matching the 17 kernel's layout, and grafting the A9 16.x monitor on would protect the
wrong regions. **The first real boot milestone is therefore "boot the 17 kernel with no monitor"** — iBEC patched to
skip KPP handoff (the palera1n/checkra1n approach) — which comes *before* any driver work. A blind boot attempt
without serial or screen yields no signal, so this is design/RE work that device access alone does not unblock.
Revised order: (1) a no-KPP iBEC boot path for the 17 kernel; (2) CTRR-disable (done); (3) SoC driver re-hosting (#4);
(4) rootfs/SEP.

### 2. Memory protection: CTRR (A10) vs KPP (A9) — bounded, but woven into pmap
The iOS 17 kernel programs the A10 **CTRR**/KTRR lockdown registers (`S3_4_C15_C2_x`, 18 sites) that A9 hardware
lacks; the A9 iOS16 kernel touches them once. These are **not** a single boot-time stub — they sit inside pmap/PPL
functions (`pmap_find_phys`, the PPL `write_random`/trust-cache region, and the boot CPU-bring-up at
`_invalidate_icache64+0xac…`). The A9 uses KPP (an AMCC/GXF monitor, the 0xC000 trailer plusra1n already preserves)
for the same job. Both kernels contain PPL (`ppl_` strings: 99 in 17, 58 in A9-16), and **the A9 iOS16 kernel plusra1n
already boots contains PPL**, so PPL itself is not new or A10-only. The task is to replace the ~18 CTRR
read/write sites with the A9 KPP path — bounded and localizable, but deeper than a one-liner because it is in the
hot pmap code.

### 3. The real bulk: re-host the A9 SoC platform drivers in the 17 kernel (no donor)
Driver-set diff: A9-iOS16 has 220 kexts, A10-iOS17 has 226, 192 in common. **28 kexts exist only in the A9 kernel**
(`docs/research/ios17/kext-diff.json`) — these are the A9-specific pieces that must be transplanted into the 17
kernel. The boot-critical subset is the **S8000 (Twister SoC) family**. For each, `tools/transplant_imports.py`
counted the pointers that leave the driver and must be re-bound by hand to the 17 kernel (the same work
`kernel_d2333`/`kernel_transplant` + `*-bindings.json` already do for the 16 port). Full data in
`docs/research/ios17/imports/`:

| A9 driver (only in 16) | distinct private bindings | boot-critical? |
|---|---|---|
| AppleS8000 (SoC platform) | 96 | **yes** |
| AppleS8000PMGR (power) | 83 | **yes** |
| AppleS8000CLPC (perf) | 24 | **yes** |
| AppleS8000SmartIO | 27 | **yes** |
| AppleS8000SOCTuner | 19 | **yes** |
| AppleS8000PMPFirmware | 15 | **yes** |
| AppleTwisterErrorHandler | 6 | **yes** |
| AppleS8000PCIe / S8003PCIe / S800xPCIe | 196 / 196 / 150 | storage/Wi-Fi |
| AppleH8ADBE0 (display backend) | 223 | screen only (SSH boot is headless) |
| AppleH6CameraInterface | 26 | no (deferrable) |
| AppleAVEH8 (video encoder) | 17 | no (deferrable) |
| **total across all 13** | **1,078** | — |

Core-SoC-only (the seven "yes" rows above, excluding PCIe): **~270 bindings**. The private targets land in generic
drivers that **do** exist in the 17 kernel (`AppleARMPlatform`, `ApplePMGR`, `IOPCIFamily`, `AppleEmbeddedPCIE`,
`RTBuddy`, `IOSlaveProcessor`), which is the thing that makes re-binding possible at all.

### 4. Re-hosting the SoC bindings cannot be automated by name — and is boot-gated (superseded: 90–97% map *structurally*, see REHOST.md)
Measured against the iOS 17 symbol table: of the ~270 core-SoC private bindings, **0 resolve by exact symbol name**
and **0 by a renamed symbol** — all 270 are **anonymous** (they point mid-function into generic drivers like
`ApplePMGR`/`AppleARMPlatform`, whose internal symbols release kernels strip). So each binding must be matched
*structurally* (find the function in iOS 17's `ApplePMGR` that corresponds to "A9 `ApplePMGR`+0x1234"), exactly the
hand/`derive_*`-tool work the 16 `*-bindings.json` stages did — and each match is only confirmed by a boot. **This
step therefore cannot be finished as verified code off-device**; it is inherently iterative against a running kernel.

### 4. Unquantifiable risk
The A9 drivers were built against the iOS 16 XNU ABI. Their ~900 export bindings re-link by name, but if iOS 17
changed a struct layout or a contract, a driver can bind cleanly and still fault at runtime — only a boot test
(device work, out of scope here) settles it. The 6s Plus boot ROM accepts the kernel via checkm8 regardless of
version, so there is no signing obstacle to trying.

## Verdict
**Harder than iOS 16, but not blocked by an impossible wall.** The feared instruction-set barrier is gone (#1). The
remaining work is well-shaped and matches machinery plusra1n already has:
1. Replace ~18 CTRR pmap sites with the A9 KPP path (bounded; deeper than the 16 KPP trailer work).
2. Re-host ~270 core-SoC bindings (then PCIe/storage) into the 17 kernel via the existing transplant engine, with
   no donor — each driver's bindings derived against the 17 kernel like the 16 `*-bindings.json` stages.
3. The usual rootfs/SEP/boot-arg/DeviceTree work, using the A9 DeviceTree.

Estimate: several times the effort iOS 16 took, with a genuine chance of a dead end at the pmap/CTRR or a hidden ABI
fault. **Recommended as a staged research track**, started only after the 16.1/16.7.16 app is proven end-to-end on
hardware. First concrete milestone to attempt: a repackaged 17 kernel with the CTRR sites neutralised that reaches
the A9 platform init far enough to print over serial — a phone-side test, so it waits for device access.

## Reproducing
```
# kernels (no device): pzb the ipad7b kernelcache from the 17.7.11 IPSW; img4tool -e; lipo -thin arm64
PYTHONPATH=src python3 -c "from plusra1n.kc import KC; ..."          # kext diff
PYTHONPATH=src:tools python3 tools/transplant_imports.py k16a9.raw k17.raw com.apple.driver.AppleS8000 --json out
```
Big binaries are intentionally not committed; only the derived JSON under `docs/research/ios17/` is.

## Progress since (2026-12-02, later)
- **Milestone #1 is built:** `ios17-kernel` (targets `n66ap-21H461` / `n66map-21H461`) fetches only Apple's kernel,
  disables CTRR, neutralises **all A10-only CPU instructions** (1010 PAN toggles that would have killed the boot
  silently, PMC8/9, A10 HID bits; see [A10_CPU.md](A10_CPU.md)), and packages it in Apple's A9 format **without a KPP
  monitor**, which the iBEC skips ([IBEC_NO_KPP.md](IBEC_NO_KPP.md)). Byte-for-byte verified; unit-tested on the real
  kernel.
- **Platform init mapped:** only 18 devicetree nodes lose their driver on iOS 17, and `arm-io` blocks the rest. The
  17 kernel's own `AppleT801xIO` and the generic `AppleBringUpPMGR` fit the phone's nodes, so the kernel test adds two
  devicetree aliases (DT17-1/2) instead of re-hosting AppleS8000 first ([PLATFORM_INIT.md](PLATFORM_INIT.md)).
- **§4 corrected — re-hosting is mostly automatable:** by *structure* (not name), the existing
  `tools/rechain_bindings.py` re-finds **225/249 (90%)** core-SoC and **146/151 (97%)** PCIe private bindings in the
  iOS 17 kernel; ~30 remain for hand work ([REHOST.md](REHOST.md)).
- **The first boot is one action:** `boot ios16-sshrd --kernel-from <board>-21H461` on the 16.1 target (the app's Research
  target "iOS 17.7.11 Kernel test") builds what's missing and boots it. RAM only. Expected stop: platform init (§4).

## What is / isn't doable off a device (as of 2026-12-02)
**Done off-device (committed):** this study with measured data; the CTRR-disable patch
(`src/plusra1n/kernel_ctrr.py` + `profiles/targets/n66ap-21H461/ctrr-disable.json`, unit-tested against the real
kernel). **Not doable off-device:** the SoC driver re-hosting (#4, 270 anonymous structural bindings that only a boot
confirms), the pmap/CTRR integration test, rootfs/SEP bring-up. Those resume when A9 iOS-17 device bring-up starts.
