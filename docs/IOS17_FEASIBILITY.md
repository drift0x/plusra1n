# iOS 17 on the iPhone 6s Plus (A9) — feasibility probe

Date: 2026-12-02. Read-only static comparison on the Mac; no device work. Reference A10 is the
iPad 6 (iPad7,5, J71bAP), the oldest A-series that received iPadOS 17 (17.7.11 / 21H461).

## Kernels compared (release kernelcaches, decompressed arm64 Mach-O)
| Kernel | SoC | Instr. lines | LSE atomics | ldxr/stxr pairs | KTRR regs (S3_4_C15_C2_x) |
|---|---|---|---|---|---|
| iPad5 16.7.16 (ipad6f) | A9  | 1,748,463 | 0 | 33,864 | 0 |
| iPhone7 16.x (iphone10) | A10 | 1,691,157 | 16,609 | 372 | 44 |
| iPad6 17.7.11 (ipad7b) | A10 | 1,813,790 | **0** | 37,411 | 16 |

## Findings
1. **No instruction-set blocker (the big surprise, verified two ways).** A10 is ARMv8.1 and its iOS 16
   kernel uses ~16.6k LSE atomics (`ldadd`/`cas`/`swp`...), which an A9 (ARMv8.0) cannot execute. But the
   **iOS 17 iPad6/7 kernel uses ZERO LSE atomics** — it falls back to `ldxr/stxr` exclusive pairs, which the
   A9 runs fine. So Apple's iOS 17 A10 kernel does not require A10-only instructions. This was expected to be
   the hardest wall; it is not there.
2. **KTRR vs KPP is the real divergence.** The 17 A10 kernel writes the A10 KTRR lockdown registers
   (`S3_4_C15_C2_x`, 16 refs); the A9 has no KTRR hardware (it uses KPP/GXF). Those MSRs would fault on A9.
   This is bounded, well-understood code (RoRgn/AMCC lockdown in `arm_vm_init`/`start.s`) that would need to
   be stubbed or swapped for the A9 KPP path — the existing 16 port already keeps the A9 KPP trailer, so the
   machinery to reason about this is present.
3. **No A9 iOS 17 donor exists.** The whole 16 port works by transplanting A9 platform pieces from the
   A9 iPad5 iOS 16 kernel. For 17 there is no A9 iOS 17 kernel to borrow from, so every A9 platform driver
   (AIC, timers, AMCC, PMGR, clock topology, the ~13 NT/NB stages) would have to be **back-ported into the 17
   A10 kernel** rather than transplanted. That is the bulk of the effort and the main risk.

## Verdict
Harder than 16 but **not obviously impossible**, and one feared wall (A10-only atomics) is absent. The
remaining work is: (a) replace KTRR lockdown with the A9 KPP path, (b) re-create all A9 platform/driver
stages against the 17 kernel from scratch (no donor), (c) the usual rootfs/SEP/boot-arg work. Estimate:
substantially more than the weeks 16 took, with a real chance of a dead end at the monitor/boot stage.
Recommend treating it as a separate research track, started only after the 16.1/16.7.16 app is proven on
hardware end to end.
