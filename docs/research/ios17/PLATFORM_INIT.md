# iOS 17 on the A9: platform init — which drivers are missing, and a devicetree shortcut to try first

**Date:** 2026-12-02. Static, no device. Tool: `tools/ios17_dt_gaps.py` (result: `dt-driver-gaps.json`). Inputs: the
phone's 15.8.8 DeviceTree (what every plusra1n boot uses), the A9 16.7.16 port kernel, the iPad 6 17.7.11 kernel and
the iPad 6's own 17.7.11 DeviceTree (`j71bap`).

## The gap is small, but one node blocks everything
Matching every node of the phone's devicetree against each kernel's IOKit personalities (`IONameMatch` on
`compatible`/`name`): only **18 nodes** have a driver under the A9 kernel and none under iOS 17.

| node | A9 driver | matters for a first SSH-ramdisk boot? |
|---|---|---|
| **`arm-io`** (`arm-io,s8000`) | `AppleS8000IO` | **yes: nothing under arm-io (UART, SPI, I2C, USB, ...) is published without it** |
| **`arm-io/pmgr`** (`pmgr1,s8000`) | `AppleS8000PMGR` | **yes: arm-io's clock/power-gate functions** |
| `pmgr/soc-tuner`, `pmgr/clpc`, `mcc`, `error-handler` | AppleS8000 family | not for a first boot (tuning, perf, memory-cache stats, error reporting) |
| `i2c0/pmu` (D2255), `i2c0/display-pmu`, `i2c1/tigris` (charger), the CS42L71/CS35L19 audio parts, `lcd`, `disp0`, `ave`, `sgx` | phone/A9 drivers | no (power button/charging/audio/display/GPU) |
| `apcie`, `nvme-mmu0` | AppleS8000PCIe / S800xPCIe | no for the ramdisk (NAND storage + Wi-Fi need them later) |

Every other node — the UARTs, SPI, I2C buses, USB, interrupt controller, timers, SEP, ... — **does** match an iOS 17
driver (A9 and A10 share many IP blocks). They simply can't attach until something publishes `arm-io`.

## The shortcut: let the iOS 17 drivers take the A9 nodes (devicetree aliases)
- **`arm-io`:** iOS 17's `AppleT8010` kext implements the shared `AppleT801xIO` class. Its only devicetree requirements
  (from its own error strings) are `function-clock_gate` and `function-power_gate`. The phone's `arm-io` node has both,
  pointing at its `pmgr` exactly like the iPad 6 node; the only differences are the iPad's A10-only
  `acc-impl-tunables` (deliberately not copied: A10 CPU-complex values) and the phone's `interrupt-parent`.
- **`pmgr`:** both kernels ship a **generic, SoC-independent `AppleBringUpPMGR`** (in `ApplePMGR`, "Bring up mode",
  matching `pmgr1,bring-up`). It drives power/clock gating from the devicetree's own pmgr data, so the phone's pmgr
  node can use it instead of the A9-only `AppleS8000PMGR`.

So the iOS 17 kernel test applies two **add-only, RAM-only** devicetree edits (`profiles/targets/<board>-21H461/
devicetree-patches.json`, new patch kind `append-compatible`; the original compatible stays first):
- **DT17-1** `arm-io` += `arm-io,t8010`
- **DT17-2** `arm-io/pmgr` += `pmgr1,bring-up`

They are applied **only** to the iOS 17 kernel-swap bundle (`build_kernel_swap_sshrd` repackages that bundle's
devicetree with the kernel target's patches); never to 16.x bundles, where two PMGR drivers would match one node (a
test enforces this). Verified to apply cleanly to the phone's real devicetree.

**2026-12-03: both aliases are now `enabled: false`** (re-host boots, [REHOST.md](REHOST.md)): stage R2 brings the A9
`AppleS8000IO`, which matches the phone's own `arm-io,s8000`; with DT17-1 on, `AppleT8010` would match too, load
`AppleHurricaneErrorHandler` and register a second `AppleARM64ErrorHandler` class next to R1's. The build refuses an
enabled t8010/hurricane alias while the re-host is on. Re-enable them only with `ios17-kernel --no-rehost`.

## First-boot plan (each a RAM-only boot from DFU; film the screen — the ramdisk boot is verbose)
1. As built (A10 CPU fixes + CTRR + no monitor + DT17-1/2). Success signal: verbose text past CPU bring-up; best case
   USB comes up and SSH answers.
2. If it stops at `arm-io`/`pmgr` matching or panics in `AppleT801xIO`/`AppleBringUpPMGR`: disable DT17-1 and/or
   DT17-2 (`"enabled": false`) to bisect.
3. Then the real work (FEASIBILITY §3–4): re-host `AppleS8000IO`/`AppleS8000PMGR` (and later PCIe/NVMe) if the aliases
   aren't enough.

Unknowns only a boot settles: SoC-specific register writes in `AppleT801xIO`; whether bring-up PMGR's idea of the
power domains fits the A9's pmgr data; the A9 interrupt controller/timer under the 17 kernel; anything A10-specific in
architectural register values (TCR/SCTLR) not covered by [A10_CPU.md](A10_CPU.md).

## Update 2026-12-03: the first-boot blocker is IOPMrootDomain, not the chip PMGR

On hardware the 17 kernel now runs all the way into IOKit driver start (past machine_init, the sysctl startup
entries, and into AppleImage4). The stop is a kernel data abort inside **AppleImage4** (decoded from the panic
screen: pc `0xfffffff005b5f930`, lr `0xfffffff005b5b9e0`, both in `com.apple.security.AppleImage4`; message
"Kernel data abort.").

What the code and the console agree on:
- AppleImage4's nonce-manager setup function (`0xfffffff005b5403c`) looks up **`/IOPowerConnection/IOPMrootDomain`**
  — IOKit's *generic* power-management root (`IOPMrootDomain`), created at runtime by the platform expert, **not**
  the SoC clock/power driver (`AppleBringUpPMGR`/`AppleS8000PMGR`). When it is absent it logs
  "root power domain not yet available: 19" (ENODEV) — the last console line on the phone.
- That same function then calls the DER/property path (`…b5b750` → `…b5b97c`, lr matches) whose leaf
  (`0xfffffff005b5f904`) reads `ctx[0x40 + 8*idx]` from a context pointer that is NULL/near-NULL → the abort.
- So AppleImage4 proceeds without `IOPMrootDomain` and dereferences the NULL it got back.

Static facts (no device):
- The alias drivers the DT patches target both exist in the 17 kernel: `arm-io,t8010` (AppleT8010 IO, 60 refs) and
  `pmgr1,bring-up` (AppleBringUpPMGR, 2 refs) each have exactly one match personality. So arm-io/pmgr have candidate
  drivers; whether they attach and raise the power plane is a runtime question.
- `IOPMrootDomain` is not a match personality (0 refs in prelink info): it is constructed during IOKit startup, so
  its absence is an ordering/bring-up problem, not a missing kext.

Open question that decides the fix: **why is `IOPMrootDomain` not published when AppleImage4's nonce manager runs?**
Either (a) IOKit power-plane bring-up never completes because the platform expert / arm-io / pmgr bring-up is stuck
or non-fatally failed earlier, or (b) AppleImage4's nonce manager is started too early relative to `IOPMrootDomain`.

Next steps:
- Off-phone: establish how AppleImage4's nonce manager is entered (IOService match vs a kernel startup callout) and
  what in this kernel publishes `IOPMrootDomain` and what it waits on. This separates (a) from (b).
- One instrumented boot (with the user): confirm whether `arm-io`/`pmgr` attach and whether `IOPMrootDomain` is ever
  published. A deliberately tolerant AppleImage4 path (NULL-guarded) is a *diagnostic* to reveal the next blocker and
  to see whether `IOPMrootDomain` appears later (pure ordering) — not the fix.
- Fix, once (a)/(b) is known: either make `IOPMrootDomain` available before the nonce manager (ordering / platform
  bring-up) or supply the missing platform power service. Any device-tree change that drives real power/GPIO hardware
  is applied only with the user present.

## Update 2026-12-03 (later): the real cause is SHA-1, not IOPMrootDomain
An off-phone trace (three independent investigations plus an adversarial re-check against k17.raw/k16.raw) refutes
the IOPMrootDomain reading above. "root power domain not yet available: 19" comes from a boot-UUID helper
(0xfffffff005b54050) that logs and returns cleanly; it does not lead to the fault (AppleImage4's kmod start can run
before the platform expert creates IOPMrootDomain; harmless here).
The fault: AppleImage4's kmod start instantiates the AP "chip" through the chip getter 0xfffffff005b54f9c, which reads
/chosen crypto-hash-method. The phone's devicetree says "sha1" (A9 boot chain); the iPad 6's says "sha2-384". iOS 16's
AppleImage4 maps "sha1" to a real 'sha1 arm ap' chip; iOS 17's (6.3.0) has no SHA1 AP chip and returns NULL, which the
DER property walk then dereferences (pc 0x...5f930, lr 0x...5b9e0). Fix under test (a9-errata `cbz_to_b`, RAM-only, no
hardware access): the "sha1" branch at 0xfffffff005b55010 now takes the CHIP_AP_SHA2_384 ('aps2') path. Possible next
stops: AppleImage4 digest-length checks against the 20-byte SHA1 boot data, the IOAESAccelerator wait in its finalize,
then the arm-io (AppleT8010IO wants reg[3], GPIO) and pmgr (AppleBringUpPMGR wants misc-cores-offset/misc-acg-offset)
items, which were reported but not re-verified and would drive hardware.

## Update 2026-12-03 (evening): AMFI requires PMGR; the arm-io alias cannot start
Green panic screen (34/35 photo columns): format 0xfffffff0053c4bad = "AMFI: No PMGR?" from
com.apple.driver.AppleMobileFileIntegrity (caller 0xfffffff005b85420, ConfigurationSettings.cpp). AMFI looks up
the `ApplePMGRNub` service (developer-mode latch in a PMGR always-on register, "AMFI: PMGRAON latched to: %x") and
panics without it; iOS 16's AMFI has no such panic. PMGR drivers attach under arm-io (provider AppleARMIODevice), so
the chain is: AppleT8010IO (DT17-1 alias) fails start because it maps arm-io reg[3] (GPIO, the iPad has
0x20f100000/0x4000; the phone's arm-io reg has 3 entries) -> nothing under arm-io is published (pmgr, UART, SPI, I2C,
USB) -> no ApplePMGRNub -> AMFI panic. AppleBringUpPMGR (DT17-2) would panic anyway on the required pmgr properties
misc-cores-offset / misc-acg-offset, whose A9 values are unknown. iOS 17 ships AppleT8010PMGR (A10) and no S8000 PMGR.
Without arm-io there is no USB, so an SSH ramdisk needs a working arm-io + PMGR regardless of AMFI.
Options: (1) re-host the A9's own AppleS8000 (arm-io) and AppleS8000PMGR from 16.7.16 with the transplant engine
(REHOST.md: ~90% of bindings mapped structurally, ~30 hand-checked) -- the A9's own register programming; (2) keep the
A10 drivers and fake the missing device-tree data (arm-io reg[3], PMGR offsets), which runs A10 register sequences on
A9 hardware. Both change only RAM-loaded code/data, but (2) programs the A9 power manager with A10 assumptions.
