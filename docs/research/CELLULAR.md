# Cellular (baseband) on the 6s Plus 16.x port — off-device analysis and plan

**Date:** 2026-12-02. Static analysis only; no third-party tools run. Approach reference: yigitzra1n v2.2
(github.com/yigitocak0-sys/yigitzra1n, MIT, (c) Yigit Ocak), which reports working mobile data on the iPhone 6s with
iOS 16.7.16 (calls/SMS with known issues). Its source was **read only**: no code copied, nothing run (its scripts send
telemetry by default). Credit it for the donor idea below.

## Correction
Earlier I said no device with the 6s Plus's modem got iOS 16. Wrong: the **iPad Pro 9.7" cellular (iPad6,4, J128)**
shipped iOS 16.7.16 with the same Qualcomm modem family, and its kernel still carries a driver named
`AppleBasebandN71` (N71 = iPhone 6s).

## Kernel side: the drivers fit the phone's hardware description, and every binding maps
Donor: `kernelcache.release.ipad6b` from `iPadPro_9.7_16.7.16_20H392_Restore.ipsw` (fetched alone with our pinned
`pzb`; SHA-1 matches the BuildManifest; sha256 `d644b284…`). Our 16.7.16 kernel has **no** baseband drivers (the iPad
5 cellular models share its kernel but don't use these).

| donor kext | code | writable data | read-only data | matches |
|---|---|---|---|---|
| AppleBasebandN71 | 0xb518 | 0x252 | 0x3af0 | `baseband,n41` |
| AppleBasebandPCI | 0x361ec | 0x3718 | 0x12790 | `baseband-pcie` |
| AppleBasebandPCIMAVControl | 0x1c1a4 | 0x1970 | 0x96e0 | (on AppleBaseband) |
| AppleBasebandPCIMAVPDP | 0x7e2c | 0x230 | 0x3568 | (on the PCI interface) |
| **total** | **0x656d4 (~415 KB)** | **0x550a (~22 KB)** | **0x22ec8** | |

- The **phone's own devicetree already has both nodes**: `/device-tree/baseband` (`compatible = baseband,n41`) and
  `/device-tree/arm-io/apcie/pci-bridge2/baseband-pcie`. No aliasing needed.
- Every outside dependency (IOSkywalkFamily, IOPCIFamily, AppleEmbeddedPCIE, CoreAnalyticsFamily, AppleARMPlatform,
  AppleIPAppender, IONetworkingFamily, AppleOnboardSerial) exists in our kernel.
- **Private bindings: 167 / 167 mapped** by `tools/rechain_bindings.py` (same iOS build, A9X → A9): 141 by unique masked
  code match, the rest by data offsets and references. Exports (~5,800 slots) link by name.

## The real blocker: space, because our boot keeps KPP
The transplant engine places a donor driver in an existing kext ("slot"). In our kernel, no free slot fits
`AppleBasebandPCI`, and the others only fit kexts the phone needs (`AGXG5P` GPU, `AppleH8ADBE0` display). yigitzra1n
instead **evicts** unneeded kexts (DisplayPort, Smart Keyboard top case, gPTP, MikeyBus, the HSIC cellular stub) and
packs the drivers into the freed space — including read-only regions for writable data, which is fine there because
its PongoOS boot never runs the **KPP monitor**. Ours does, and KPP protects text and read-only data, so donor data
must go in space that is already writable:

- writable data needed: **~22 KB**; available by evicting every eligible name-matched driver whose hardware the phone
  lacks (and isn't already a slot): **~6.5 KB** (plus ~7 KB in the kexts yigitzra1n evicts) → **does not fit**.

## The way through: boot the 16.x kernel without the monitor
The 6s Plus iBEC already boots a monitor-less kernelcache with no patch (`ios17/IBEC_NO_KPP.md`). So:

1. **Built now — `n66ap-20H392nk` / `n66map-20H392nk` "iOS 16.7.16 Kernel test, no KPP"** (app → Research): our
   16.7.16 kernel with only the 0xC000 monitor trailer removed (`kernel_nokpp.strip_monitor`). Verified on the real
   built kernel: exactly the recorded monitor (49,152 B) removed, decoded kernel byte-identical. Boots RAM-only via the
   hardware-verified kernel-test path. **If the phone runs normally on it, KPP can be dropped for 16.x**, which frees
   read-only space for the transplant and removes KPP as a risk for every future kernel patch.
2. **Pooled transplant** (engine feature, next): evict a set of unneeded kexts and place the four baseband drivers
   across the freed space (currently the engine does one driver per slot). Bindings: seed from the 167/167 map.
3. **Userland** (from the same reference approach, to be built with our own code): make the system treat the 6s Plus as
   a J128-class baseband device (yigitzra1n patches the dyld shared cache for this), the baseband updater, carrier
   bundles, and the phone's `/usr/lib/bbmasks/N66_*.dmc` (13 files, in the 15.8.8 IPSW).
4. **Baseband firmware**: the modem already runs 15.8.8 firmware from the last restore; whether iOS 16's CommCenter
   accepts it or insists on flashing the iPad Pro's is the open question (yigitzra1n flashes during its restore).
   Flashing is the riskiest step and needs explicit approval.

Cost/risk: step 1 is a single RAM-only boot. Steps 2–3 are substantial engine and userland work but every unknown so
far (driver availability, devicetree, bindings) has resolved favourably. Expect data before calls/SMS, as yigitzra1n
reports.
