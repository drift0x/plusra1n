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
