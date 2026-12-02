# iOS 17 on the A9: A10-only CPU instructions (PAN, Apple registers) — found and neutralised

**Date:** 2026-12-02. Static analysis, no device. Kernels: the iPad 6 (A10) iOS 17.7.11 kernel (`ipad7b`), the A9
16.7.16 port kernel, and the phone's own 15.8.8 kernel. Tool: `tools/derive_a10_cpu_sites.py`; profile:
`profiles/targets/<board>-21H461/a10-cpu.json`; module: `src/plusra1n/kernel_a10cpu.py`.

## Why this mattered
FEASIBILITY.md ruled out the LSE-atomics wall (0 in the 17 kernel). But the A10 is ARMv8.1 and the A9 is ARMv8.0, and
the kernel is compiled for the A10, so any other v8.1 or A10-only instruction is UNDEFINED on the A9. The worst kind is
one in the exception path: the fault handler faults again and the boot dies **before anything reaches the screen**,
which would have made the first iOS 17 boot attempt tell us nothing.

## Method
Every MSR/MRS and MSR-immediate in `__TEXT_EXEC` + `__PLK_TEXT_EXEC` of the 17 kernel was compared with both A9
kernels. Anything no A9 kernel ever uses is A10-only. Each site was then disassembled in context (objdump / Capstone).

## Findings
| class | sites | what it is | treatment |
|---|---|---|---|
| `msr pan, #imm` | **1010** | PSTATE.PAN (ARMv8.1), toggled around every user-memory access and in exception entry. **UNDEFINED on A9** | NOP (PAN stays off, as on any v8.0 CPU) |
| `mrs xN, PAN` | 2 | "is PAN on?" checks (`mrs; cbz`) | `MOVZ xN, #0` (architecturally what a CPU without PAN reports) |
| `ID_AA64SMFR0_EL1`, `ID_AA64ISAR2_EL1` | 2 | feature probes | `MOVZ #0` (RAZ on v8.0 anyway) |
| HID `S3_0_C15_C0/C1/C3/C3_1/C5`, `S3_3_C15_C1_0` | 12 | A10 errata/tuning bits set at CPU start | writes NOP, reads 0 (the A9 kernels write none of these) |
| `S3_2_C15_C9_0` / `C10_0` = **PMC8 / PMC9** | 16 | performance counters 9 and 10 (47-bit, overflow bit 47); the A9 has 8 | reads 0, writes NOP |
| `S3_5_C15_C6_0`, `S3_5_C15_C10_1` | 5 | A10 context-switch / debugger bits | NOP / 0 |
| `S3_3_C15_C2_0`, `S3_4_C15_C0_2/4` | 4 | error-status reads (3 in **AppleHurricaneErrorHandler**, the A10 error kext; 1 in kdp) | read 0 |
| CTRR `S3_4_C15_C2_0..4` | 16 | (already handled by `ctrr-disable.json`) | — |
| excluded: `S2_1_C9_C5_0` in FairPlayIOKit | 1 | junk after an indirect branch in obfuscated code; would fault on A10 too, so never executed | left alone |

**Total: 1053 A10-only sites + 16 CTRR = 1069 instruction words changed, nothing else.** Checked on the real kernel.
Also verified absent: LSE atomics (0), LOR `ldlar/stllr` (0), VHE `*_EL12` registers (0; the `S3_5_C15_*` hits are Apple
registers, two of which A9 kernels use too).

## Safety of the rewrite
The profile is pinned to the pristine kernel's SHA-256; every site's expected word is checked; each replacement must
be exactly what its kind allows (`msr pan` → NOP; MSR → NOP; MRS → `MOVZ` of the same register) — enforced in
`kernel_a10cpu.check_site` and unit-tested. The rewrite only removes A10-only state, mirroring what the A9 kernels do.

## Where this leaves the first boot
`ios17-kernel` now produces a kernel with **no KPP monitor, CTRR disabled and all A10-only CPU instructions
neutralised**. Expected first-boot outcome on the A9 (RAM only, 16.1 ramdisk): iBoot enters the kernel (no monitor);
the kernel should get past CPU bring-up and print verbose text; the expected stop is platform init (no
`AppleS8000`/`AppleS8000IO` drivers in the 17 kernel, so `arm-io` devices — UART, SPI, USB — don't attach). That is the
§4 driver re-hosting work, which needs boot iteration.

Not covered: IMPDEF registers both CPUs have but with different bit meanings (the A9 kernels also access them, so they
are not flagged), and A10-specific values written to architectural registers (e.g. TCR/SCTLR bits). Those can only be
judged from the first boot's output.
