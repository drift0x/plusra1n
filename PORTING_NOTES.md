# Plusra1n fork: porting notes

## Current focus: iPhone 6s Plus → iOS 16.1 (iPhone 7 dropped)

The development iPhone 7 has hardware problems, so the iPhone 7 work (16.1
baseline, the 21A329 iOS 17 research target) is kept but paused. The active
device is an **iPhone 6s Plus, A1634 (iPhone8,2)**.

**Why iOS 16 is the ceiling.** The donor has to be an iPad with the same chip.
The A9 iPad 5 (iPad6,11) got iPadOS 16 and stopped, so no A9 system newer than
16 exists.

**Donor firmware.** The iPad 5's iPadOS 16.1 (20B82) is the *same IPSW file* the
iPhone 7 port already pins: `iPad_64bit_TouchID_ASTC_16.1_20B82_Restore.ipsw`
covers iPad 5 (J71sAP / J71tAP) and iPad 6.

**A9 has two chip makers, so there are two targets.** The board, CPID and the
matching iPad 5 variant all have to agree:

| Target | Phone board | CPID | iPad 5 donor board |
| --- | --- | --- | --- |
| `n66ap-20B82` | N66AP (Samsung S8000) | 0x8000 | J71sAP |
| `n66map-20B82` | N66mAP (TSMC S8003) | 0x8003 | J71tAP |

To find out which one you have: `ideviceinfo -k HardwareModel`.

**Firmware.** The phone's stock and bootstrap firmware is iPhone8,2 iOS 15.8.8
(19H422), `iPhone_5.5_15.8.8_19H422_Restore.ipsw`, pinned with MD5/SHA1/SHA256
from ipsw.me. It's still signed. The iPhone 8 16.1 donor stays for phone-only
userland pieces.

**What's different from the iPhone 7**
- The Home button is mechanical, like the iPad 5's, so the iPhone 7's
  Home-button problem most likely doesn't exist here.
- RAM matches: both have 2GB.
- None of the 28 iPhone 7 kernel stages apply. The A9 needs its own recipe. Start
  from `survey`, which compares the 6s Plus 15.8.8 kernel to the iPad 5 16.1
  kernel and lists the **phone-only kexts** (transplant candidates) and the
  **iPad-only kexts** (possible slots).
- No bundled bootstrap ticket exists for CPID 0x8000/0x8003. Run `capture` on
  the phone first so its own IM4M is used.
- `stock-resources.json` (the D10 hardware-file list) doesn't apply. The 6s Plus
  needs its own N66 list (multitouch, audio tunings, camera, wireless), built
  from the 15.8.8 IPSW plus a capture.
- Engine role names are inherited: `iphone7_bootstrap` / `iphone7_restore` mean
  "this phone's own stock firmware" on the n66 targets.

**6s Plus roadmap**
1. `ideviceinfo -k HardwareModel` to pick the target.
2. Fresh restore to 15.8.8, activate, no passcode. This wipes the phone's current
   setup, so back up anything wanted first.
3. `./run.sh --target <n66…>-20B82 prepare`, then `survey`. Record the driver diff
   here.
4. Design `kernel-stages.json`: base patches first, then one transplant stage per
   needed phone-only driver (PMU, display, touch, audio, Touch ID, battery,
   baseband-related, …).
5. Build the N66 stock-resources list, then capture.
6. First milestone: the 16.1 SSHRD boots on the 6s Plus with SSH.

### Survey: n66ap-20B82 (2026-11-29)

The phone is **N66AP** (Samsung S8000, CPID 0x8000), so the target is `n66ap-20B82`.

| Kernel | Format | XNU | Kexts |
| --- | --- | --- | --- |
| iPad 5 16.1 (`kernelcache.release.ipad6f`) | legacy prelinked | xnu-8792.42.7, RELEASE_ARM64_S8000 | 221 |
| 6s Plus 15.8.8 (`kernelcache.release.n66`) | legacy prelinked | xnu-8020.241.44, RELEASE_ARM64_S8000 | 219 |
| iPhone 8 16.1 | legacy prelinked | xnu-8792.42.7, RELEASE_ARM64_T8015 | 241 |

All three are legacy prelinked, so the existing `kc.KC` and transplant engine can read
them with no fileset reader. The iPad kernel is built for the same S8000 die.
The donor gap is 15 → 16, the same kind of jump as the iPhone 7 port (15.6 → 16.1).

Driver diff: 15 phone-only, 17 iPad-only, 204 shared. SEP, Touch ID and the
mechanical Home button are not in the diff (they're shared).

| Hardware | Phone-only kexts (6s Plus) | Likely iPad slot(s) |
| --- | --- | --- |
| PMU (safety-critical) | AppleD2255PMU | AppleD2365PMU (same move as DS2) |
| Charger / battery (safety-critical) | AppleSN2400Charger, AppleC26Charger | (BT1 already moved SN2400 for the iPhone 7) |
| Display | ApplePinotLCD, AppleChestnutDisplayPMU | AppleDPDisplay, AppleANXDPTX, IODisplayPortFamily |
| Touch | AppleMultitouchSPIN66 | AppleMultitouchSPIC1F15 |
| Audio | AppleCS42L71Audio (codec, done for iPhone 7 as MC1), AppleCS35L19Amp (speaker), IOBorealisOwl | AppleCS42L81Audio, AppleOrion |
| Wi-Fi | AppleBCMWLANFirmware.Hashstore | BCMWLANFirmware4355.Hashstore (the iPad 5 has a different Wi-Fi chip) |
| Cellular | AppleBasebandN71, AppleBasebandPCI, AppleBasebandPCIMAVControl, AppleBasebandPCIMAVPDP, ProvInfoIOKit | AppleBasebandN61, usb.hsic.cellular |

The other iPad-only kexts can become slots if nothing needs them: AppleALSColorSensor,
AppleEmbeddedBluetoothMultitouch, usb.serial, usb.cdc.acm, driverkit.serial, IONetworkFamily (check
for dependents first), kec.Compression.

### n66ap kernel recipe draft (2026-11-29)

Tools (read-only): `tools/slot_fit.py` (does each donor segment fit the slot segment,
does anything depend on the slot) and `tools/dt_match.py` (which drivers match nodes in
the N66 DeviceTree). Raw kernels and the DT are in `work/targets/n66ap-20B82/research/`.

**The real gap.** These N66 DeviceTree nodes match no driver in the iPad 5 kernel:
`i2c0/pmu` (D2255), `i2c0/display-pmu` (Chestnut), `mipi-dsim/lcd` (Pinot),
`i2c1/tigris` (SN2400), `spi1/audio-codec` (CS42L71), `i2c1/audio-speaker` and
`i2c1/audio-actuator` (CS35L19: speaker and Taptic), and `baseband-pcie`. Touch
only matches the generic SPU, and the iPad's BasebandN61 would bind to the phone's
`/device-tree/baseband`.

**Not needed:** IOBorealisOwl has no N66 node. Wi-Fi is a BCM4350, which the iPad's
generic `AppleBCMWLANBusInterfacePCIe` matches, so the 4350 firmware is a rootfs task.
C26Charger is the Lightning accessory protocol, not a charger IC.

**Touch is codeless.** AppleMultitouchSPIN66 has no executable. It's only the
`C1,N66,2` personality for the shared AppleMultitouchSPI, so it's a prelink XML edit.

**Slots.** None of the chosen slots match an N66 node or have dependents. The PMU fits
D2365 with zero bytes to spare in `__DATA` (1160/1160).

| Stage | Donor (source) | Slot |
| --- | --- | --- |
| NB1–NB7 | base: upstream D, E, F, G, H, O, I (see "Base stages on A9") | in place |
| NT1 ⚠️ | D2255PMU (15.8.8) | D2365PMU |
| NT2 | ChestnutDisplayPMU (iPhone 8 16.1, the CH1 donor) | BasebandN61 (also stops the wrong baseband bind) |
| NT3 | PinotLCD (iPhone 8 16.1) | usb.cdc.acm |
| NT4 | MultitouchSPIN66 personality | XML only |
| NT5 ⚠️ | SN2400Charger (15.8.8) | Orion |
| NT6 | CS42L71Audio (15.8.8) | DPDisplay |
| NT7 | CS35L19Amp (15.8.8) | CS42L81Audio |

Deferred: cellular (N71; BasebandPCI fits no slot and needs an appended allocation
like CH1), C26Charger, ProvInfoIOKit. AppleANXDPTX (the largest slot) and
ALSColorSensor are still free.

Every stage is `ported: false` with a new id, so `kernel-build` refuses all of them,
even with `--attempt-unported`. That was tested. `survey` now classifies the drafted
recipe: all 7 transplants are PORTABLE. KPlooshFinder runs cleanly on the A9 iPad kernel
(the research input hash is recorded, unpinned). `n66map-20B82` (TSMC) needs its own
pass against its own iPad kernel.

### Base stages on A9 (2026-11-29)

`tools/port_sites.py` masks the parts of each instruction that move between builds
(branch, page and literal offsets) and looks for a unique match in the same kext.
`tools/derive_base_sites.py` uses it to re-derive all 33 constants in `kernel_base.py`
against the A9 iPad 16.1 kernel and writes `profiles/targets/n66ap-20B82/base-sites.json`:

- 26 code sites: unique matches with byte-identical instructions
- `_printf` / `_IOLog`: read from the A9 symbol table
- the interrupt-state stub: the one OTG stub whose GOT holds `_ml_get_interrupts_enabled`
- 2 strings: unique content matches
- the unexported ARM function resolver: found from the button BL through its stub and GOT,
  then confirmed by its code (25 byte-identical instructions)

Cross-check: the derived AppleFirmwareUpdate site (file offset 0x121d9b4) is exactly
where Kernel64Patcher3 `-f` patches it; Kernel64Patcher3 finds it independently by
string xref.

`kernel_base` passes every constant through `A()` / `OFFSET()`. With no map (20B82,
21A329) the constants are used as written. **Regression:** D, E, F, G, H, I, O on the
A10 input reproduce all 7 pinned upstream output hashes. n66 stages carry `"base"`,
which `kernel_chain` only routes to `kernel_base`.

**Built:** `kernel-build --through NB6` on n66ap gives the same edit counts as A10
(3, 12, 18, 12, 6, 1), no prelink change. The output is unverified: it hasn't been
boot-tested and no hashes are pinned.

**Wake buttons need stage O here too.** N66 `function-wake_button_menu` and `_hold`
resolve through phandle 0x4d = `i2c0/pmu` (D2255), which has no driver before NT1.

**Stage I is not a firmware block (correction).** Kernel64Patcher3 `-f` disables img4
signature validation in AppleFirmwareUpdateKext. AppleInputDeviceSupport (touch), AppleSPU
and AppleEmbeddedAudioLibs depend on it. Upstream calls it "firmware-update compatibility"
in docs/KERNEL.md. It lets the borrowed system's firmware load; it doesn't stop anything
from being pushed. There is also a `skipFWValidation` boot-arg. Any real updater block is
a userland/rootfs job (fud, the firmware files shipped). NB7 is held (`ported: false`)
until the user decides.

**Packaging and KPP.** The stock N66 kernel and the iPad 5 kernel are both
`complzss` (LZSS) IM4Ps with 4 fields, and each has exactly 0xC000 bytes after the
compressed stream. That's the KPP monitor A7–A9 use (the A10 has KTRR, and its IM4P is
LZFSE with no trailer). KPP checks kernel text, so patched text may panic later in a long
boot; see "KPP plan" below.

### A9 kernel packaging (2026-11-29, done, NOT boot-tested)

Container, measured on both IPSW kernels: field 3 is a `complzss` header (magic, adler32 of
the raw kernel, raw size, LZSS stream size, a word that is **1** on both Apple kernels, zero
padding to 0x180), the LZSS stream, then the 0xC000-byte trailer, which starts with
`cffaedfe0c000001` (an arm64 Mach-O: the monitor).

`kernel_image.package` now detects this container and takes the SSHRD_Script route: the
pinned `img4` decodes the iPad IPSW IM4P, applies a bpatch (kerneldiff's format, written in
Python: one line per changed byte) and re-encodes LZSS, keeping the trailer as its "extra".
`img4 -R` is not usable: it stores the payload uncompressed and drops the trailer. The
bpatch route needs the rebuilt kernel to keep the IPSW kernel's size; NT6 does
(44,531,712 bytes, 2,940,821 changed bytes vs the pristine payload).

Checks on every repack: 4 fields; fields 0 and 2 byte-identical to the IPSW kernel; type
`rkrn` (as upstream); header adler32/size describe the rebuilt kernel; header word 1 and zero
padding; header + stream + 0xC000 = field length; **trailer byte-identical to the iPad 16.1
trailer** (`b2fe95b4…`), so the monitor matches the kernel build it shipped with;
`img4` and `img4tool` both decode to the rebuilt raw. img4's LZSS output is deterministic
(two runs, same bytes).

`kernel-build --through NT6 --package` (research targets only) gives IM4P `39b9438f…`
(21,432,453 bytes, LZSS stream 21,382,854) in `work/.../kernel-source/im4p-<sha>/`. There is no
IMG4 yet: n66 has no ticket until `capture`, and `package` wraps it once a capture exists.
Tests: `tests/test_kernel_lzss.py` (container rules, bpatch format).

### KPP plan for a full system boot (2026-11-29, research; no boot yet)

**What KPP is.** On A7–A9, Kernel Patch Protection (a.k.a. WatchTower) is a Secure-Monitor
binary that runs at EL3 — the 0xC000 Mach-O trailer this project carries byte-for-byte on the
kernelcache IM4P (A10 uses hardware KTRR instead and ships no trailer). iBoot loads it and
installs it before XNU. It then re-checks **`__TEXT` and `__DATA.__const`** periodically and
panics if they change. The checks fire on an FPU trap ("tick") and an IRQ ("tock") — xerub,
*Tick Tock*; ranges confirmed by kpwn/iOSRE's KPP note.

**The key fact for this port: KPP guards against *runtime* change, not boot-time patches.**
KPP has no copy of Apple's signed hashes; it snapshots the kernel's RO regions *as loaded*
and then enforces that they stay constant. Every edit Plusra1n makes is a **static** kernelcache
patch baked into the HC3 image (the engine reproduces a byte-identical raw kernel + IM4P):
base `__TEXT` patches NB1–NB6, whole-kext slot transplants and vtables in `__PRELINK`/`__const`,
the NT4 prelink-XML personality. All of it is in memory *before* KPP initializes, so it becomes
KPP's baseline. This is categorically unlike a runtime jailbreak (tfp0, live `__TEXT` patching
to disable codesigning) — which is exactly what trips KPP and why checkra1n/pongoOS own EL3 to
skip the monitor. **Static patches alone should not trip KPP, on a short SSHRD boot or a full
one.** (This refines the earlier conservative "long boot may panic" note.)

**Update (session 3): yigitzra1n's "KPP extra" is NOT counter-evidence.** Read from source
(see "yigitzra1n reference read" below): its `03_build_kernel_v6.py` takes the iPad kernel IM4P's
49,152-byte (0xC000) payload `extra`, asserts its size, writes it back **unchanged** after static
patches, and asserts it survives the LZSS round trip. That is exactly what `kernel_image.package`
does. It boots through PongoOS (`kpf-tethered`, `bootux`), which on A8/A9 keeps EL3 and never
launches the monitor, so its boots say nothing either way about whether the monitor tolerates
static patches. The snapshot model is still a hypothesis, now with no evidence against it.

**Original caveat (2026-11-29):** this is a hypothesis, not a result. yigitzra1n, the
closest real A9 iOS 16 port (see prior-art notes), ships a **"KPP extra"** and boots through
PongoOS. That suggests KPP did need handling there: either the snapshot model above is wrong for
iOS 16 (for example, the monitor verifying against hashes iBoot hands it), or their patches write
at runtime. Next step before any full boot: read yigitzra1n's KPP extra and see what it changes in
the 0xC000 trailer. Its README also says it blocks the Samsung 6s (N71AP) by default "to avoid boot
loops", and our phone is Samsung (N66AP). Find out why before the first full boot.

**So the real failure mode to watch for** is a *runtime* divergence in `__TEXT`/`__DATA.__const`
after KPP's snapshot:
- a transplanted driver (Apple's own 15.x/16.1 code) that writes to its own `__const` at
  runtime. The engine already proves no byte changed outside each slot/prelink/marker and checks
  vtables slot-by-slot, so this is unlikely but unproven on hardware.
- kernel-slide relocation rewriting prelink pointers *after* the snapshot. Stock XNU slides
  before KPP installs, so this is a non-issue unless a transplant moved a pointer KPP's range
  covers — to be confirmed by the boot.
- the NB5 rootful / codesign relaxation: it is a static `__TEXT` check-patch (baked in), so KPP
  snapshots it already patched. Fine *unless* any part turns out to patch live — it does not today.

**Plan for the first full boot.**
1. Boot with the KPP monitor left in place (no bypass). Grounded expectation: no KPP panic,
   because the patches are static. The retained panic renderer + `panic-wait-forever=1 -v` in
   `system_boot_args` capture anything.
2. Identify a KPP panic by its signature if one occurs: a Secure-Monitor/`WatchTower` panic
   (the fault is reported from EL3, not a normal XNU backtrace), typically right after an FPU
   or timer event rather than at the patch site. Capture the panic log; do not retry blindly.
3. If — and only if — KPP panics, it means something diverges at runtime. Diagnose which region
   from the panic, then take the **minimal** route:
   - **C (Pangu9 route), preferred:** move that one patch out of `__TEXT`/`__const` into a
     data-structure patch (Pangu9 relocated AMFI MAC-policy hooks this way). Smallest change.
   - **B (kok3shi9 route):** neutralize the KPP monitor itself. We already own the 0xC000 trailer
     as a Mach-O and keep it verified byte-identical; patching its verify path to a no-op (or
     stopping iBEC from launching it) fits the existing `bootx` boot. iBoot64Patcher has no such
     patch today, so this is new work; keep the unpatched trailer pinned for comparison.
   - **A (checkra1n route), heaviest:** boot through a pongoOS-style environment that keeps EL3
     (A8/A9 can stay in EL3 after checkm8; pongoOS sets `vbar_el3`/`scr_el3` and boots XNU at EL1
     itself, never launching the monitor). This replaces the `gaster pwn` + patched-iBEC +
     `irecovery bootx` path, so it is the biggest change; reserve it for if B/C can't hold.

**Where the current boot stands.** `sshrd.boot()` does `gaster pwn` + `gaster reset` + patched
iBSS/iBEC + `irecovery bootx`. gaster only exploits checkm8 (`pwn`/`reset`/`decrypt`); it does
**not** own EL3 for XNU, so whether the monitor launches is up to iBEC. Either way the analysis
holds: if the monitor launches it snapshots our static patches; if it doesn't, there is nothing
to trip. No KPP-specific code exists in `src/`, iBoot64Patcher or gaster today, and none is
needed unless step 3 says so.

### N66 stock resources (2026-11-29)

`tools/build_stock_resources.py` builds `stock-resources.json` from the mounted 15.8.8
N66 system (`098-68819-067.dmg`, shared by both boards) in the same format as the D10
list. The engine's own `verify_stock` passes against that image for both targets.
There are 214 files per board:

| Resource | Path | Note |
| --- | --- | --- |
| Touch | `usr/share/firmware/multitouch/N66.mtprops` | |
| Audio tunings | `Library/Audio/Tunings/N66` | |
| Wi-Fi firmware | `usr/share/firmware/wifi/C-4350__s-C2`, `C-4350__s-C5` | Two chip revisions; the phone's is unknown until capture |
| Camera tuning | `CMCapture.framework/N66` (n66ap) or `N66m` (n66map) | Differs per board |
| **Thermal** | `ThermalMonitor/N66AP-Info.plist` (or `N66mAP`) | **New vs D10** |
| Jetsam | `LaunchDaemons/com.apple.jetsamproperties.N66.plist` (or `N66m`) | New vs D10 |

**Thermal and jetsam are a gap the iPhone 7 port also had.** The iPad 16.1 system
ships ThermalMonitor and jetsam plists only for J71/J72 boards, and the iPhone 7
recipe never added D10 ones. The N66 versions are in the list now. The rootfs
recipe still has to place them.

*Thermal format check (done).* The N66AP 15.8.8 and J71sAP 16.1 plists share their
top-level keys. N66 also has `contextualClampParams`, `lowTempMitigationLimits` and
`powerSaveParams`, and the 16.1 `thermalmonitord` knows all three strings. The only
structural difference is `cpuComponentControl`: J71s 16.1 uses the newer
`controllerVersion = 2` form (`dvdFactor1Limits`, `maxLoadIndexLimits`), while N66 has the
older form (`minReachableLoadIndex`). **The iPhone 8's own 16.1 D20AP plist uses that same
older form**, so 16.1 supports it on a shipping phone. Decision: use N66AP-Info.plist
(N66mAP for TSMC) unchanged; its limits are tuned to the 6s Plus chassis. The thermal
inputs come from PMU and gauge sensors, so mitigation can't work before NT1 (PMU);
keep pre-NT1 boots short and watch the temperature.

*Jetsam decision.* All three files are `Version4`. The N66 15.8.8 file is missing
iOS 16 entries (39 daemon overrides such as ClarityBoard, audiomxd and avconferenced,
plus the `Angel` section). Use the **iPhone 8 (D20) 16.1 file**, installed as
`com.apple.jetsamproperties.N66.plist`: same 2 GB RAM, right iOS version. The N66
15.8.8 copy stays in the stock list for reference.

**Wi-Fi.** The iOS 16 `AppleBCMWLAN.dext` still has `AppleBCMWLANChipManagerPCIe4350`,
but it only ships 4355 firmware. The iPhone 7 needed three things: its firmware copied
into `dext/Firmware/C-4355__s-C0/`, a `kristoff-PlatformConfig.plist` copied from
`figaroa` (the whole file is `wlan.lowlatency.enable = true`), and a binary delta
on the dext plus a rebuilt CodeResources. N66's module is `pinotnoir` (DT
`uart4/wlan` module-instance), so it needs `pinotnoir-PlatformConfig.plist` and the
4350 firmware in the dext.

**What the iPhone 7 dext delta did (decoded):** 13 writes. Three are header fields
(`__LINKEDIT` size, LC_CODE_SIGNATURE size), plus a new ad-hoc code signature in
`__LINKEDIT` that carries the new CodeResources hash (`3c727b0f…` → `af8c1063…`). The
other **four 20-byte writes in `__TEXT` are firmware SHA-1s.** The dext keeps
**allowlists of firmware SHA-1s** (32-byte slots, a 20-byte SHA-1 then 12 zero bytes;
the main list is 9,988 slots at file offset 2055096, and a second list of 154 slots is
at 2381336). The iPhone 7 overwrote four unused slots with its kristoff hashes.

**N66 is mostly already allowed** (`tools/wifi_allowlist.py`):
- `C-4350__s-C2`: **15 of 15 allowed.** On a C2 chip, Wi-Fi needs no dext code patch.
- `C-4350__s-C5`: 15 of 18 allowed. Only `pinotnoir.trx`, `.txcb` and `.clmb` are
  missing, since 15.8.8 ships newer C5 images than the 16.1 dext knows. Options: overwrite
  3 unused slots (the iPhone 7 method) or find older C5 images that are allowlisted.

The phone's revision is read at runtime, so capture decides C2 or C5. Either way, the
copied files change the bundle, so CodeResources and the dext's ad-hoc signature must be
regenerated. The engine pins no signing tool; the iPhone 7 shipped that as a
precomputed delta.

Not included: `usr/lib/bbmasks/N66_*.dmc` (baseband diagnostics; cellular is deferred).

### First SSHRD boot prep (2026-11-29, no phone touched)

Everything that can be readied for the first boot without the phone is ready and verified:

- **Ported kernel:** NT6 built and packaged (A9 LZSS IM4P `39b9438f…`, KPP trailer kept).
- **n66 boot ticket, no phone needed.** SSHRD_Script ships generic per-CPID blobs including
  `0x8000.shsh` (Samsung) and `0x8003.shsh` (TSMC) — our two boards. Pinned both as
  runtime-download deps (same revision as `0x8010`) and registered them in `assets.py`. In
  pwned DFU the IM4M signature isn't checked, so these boot checkm8 images the same way the
  iPhone 7 used `0x8010`. `bootstrap_ticket` now resolves for n66ap/n66map (valid IM4M, 6105/6123 B).
- **Inputs present (verified via the engine):** iPad 16.1 `iBSS/iBEC/DeviceTree/KernelCache/
  RestoreRamDisk/RestoreTrustCache`, and the phone's own 15.8.8 `iBSS/iBEC/DeviceTree/
  KernelCache/RestoreRamDisk/RestoreTrustCache`. SSH payload (`ssh.tar.gz`) present. `doctor` green.

**Two engine gaps block a capture-free first boot (design decision, not yet coded):**
1. **No SEP extracted.** `sep-firmware.n66.RELEASE.im4p` is referenced in the phone's 15.8.8
   BuildManifest but `prepare` extracts only the 6 boot components, so no SEP resource exists.
   A ramdisk boot that loads SEP (`rsepfirmware`) needs it; a bootstrap-style boot (iPhone 7's
   `bootstrap` stage) skips SEP entirely.
2. **The capture/build flow is iPhone-7-shaped.** `build ios16-sshrd` requires a device
   `capture` (stock SEP + device IM4M) and the D10 `bootstrap` folder; `capture` requires a
   booted `boot-bootstrap`. n66 has no 15.6 D10 bootstrap. So there is no capture-free n66 SSHRD
   builder today; adding one is the next step, and its shape is the decision below.

**First-boot options (all boot the SSHRD only, short session, under the NT1 checklist):**
- **(A) Stock-kernel SSHRD first (safest validation).** Phone's 15.8.8 iBSS/iBEC/DeviceTree +
  15.8.8 ramdisk + SSH + generic `0x8000` ticket + the phone's own KPlooshFinder-patched 15.8.8
  kernel (no SEP, like the iPhone 7 `bootstrap` stage). Proves checkm8 + the SSHRD pipeline + USB
  SSH on *this* phone before any ported code runs. Does not test NT1.
- **(B) Ported-kernel SSHRD (tests NT1 directly).** iPad 16.1 ramdisk + phone's 15.8.8 boot
  chain + the ported NT-kernel + generic ticket (+ SEP if the 16.1 ramdisk needs it). This is the
  boot the NT1 checklist is written for (expect `NT1 D2255 provider=…`, `ioreg` AppleD2255PMU on
  i2c0/pmu). Higher risk: first contact for the PMU transplant.
- **Through-stage:** NT6 (full audio/display/touch/charger stack) or stop earlier (e.g. NB6
  base-only, or NT1 PMU-only) to narrow what a first panic could be blamed on.

**Runbook once a build path and the phone are approved (nothing here is run yet):**
1. Build the chosen SSHRD bundle (no phone): wrap each image with the generic ticket.
2. Phone to pwned DFU: `gaster pwn` (checkm8; bootrom-safe, reversible by DFU restore).
3. `irecovery` the chain: iBSS → iBEC (`go`) → ramdisk (`ramdisk`) → devicetree → [sep
   `rsepfirmware`] → trustcache (`firmware`) → kernelcache (`bootx`). Keep the session short;
   hand on the phone for heat (no charger driver until NT5; don't leave it charging).
4. Verify USB SSH, read the verbose log for the NT1 markers, `ioreg` for AppleD2255PMU + PMURTC.
5. On any panic: capture the log (panic-wait-forever + -v are set), don't retry blindly.

### N66 rootfs recipe (2026-11-29)

**All iPad 5 and iPad 6 variants (J71b/s/t, J72b/s/t) use the same 16.1 system image and
Cryptexes** (`078-65701-105`, `078-64804-105`, `078-64825-107`). So every iPad-side delta
in the iPhone 7 recipe applies to the same source bytes. A scan of all 17 deltas found
no D10-specific content except the Wi-Fi pair (`kristoff`) and the D10
`AVCaptureSession.plist` rewrite. The `D20` in the launchd.plist delta is one daemon's
device allowlist copied from the iPhone 8.

`tools/derive_n66_rootfs.py` derives `rootfs-recipes.json` and `rootfs-reference.json` for
both boards (631 files):
- **Dropped:** the 248 stock-d10 rows, plus the kristoff dext binary and CodeResources
  deltas (component WL3_DRIVER).
- **Added:** this board's stock files (audio 176, Wi-Fi C2+C5 into the dext, touch, camera
  ×2, thermal); `jetsamproperties.<N66|N66m>.plist` from the iPhone 8 16.1 D20 file;
  `pinotnoir-PlatformConfig.plist` (a copy of figaroa). New components: TM1_THERMAL,
  TM2_JETSAM.
- **Unchanged:** the 386 iPhone 8 files, all iPad deltas, SSH, and project files. Origin
  `stock-d10` is kept as the engine's name for "this phone's captured stock files".

**End-to-end check (n66ap):** the engine's own `reconstruct` rebuilt all 631 files and
every hash matched the reference. The stock-files folder came from the 15.8.8 image
instead of a phone capture; `verify_stock` checked it the same way. Then
`import_patches` + `verify_patches` built and verified both variants (613 files without
SSH, 631 with; launchd cache re-signed, service counts correct). n66map was not run
end to end, to save disk (its recipe differs in 4 files whose stock hashes are verified).

**Engine fixes found by this run:**
- `rootfs_patches` wrote to `project.root / 'work/install-patches'`, which is the iPhone 7
  workspace, for every target. It now writes to `project.work / 'install-patches'`; the
  iPhone 7 path is the same as before.
- The launchd job check treated every file in `LaunchDaemons/` as a job. Jetsam
  properties live there but are data, so `launchd_job()` exempts them.

**Still open in the rootfs:** the Wi-Fi dext seal (done, see below), the camera
`AVCaptureSession.plist` tweak (done, see below), and @3x/5.5" UI
assets (the iPhone 8 donor is 4.7" @2x).

**Camera (done).** The D10 delta, decoded against the iPhone 7 15.8.8 IPSW (both
hashes match), adds only `stillImageNoiseReductionAndFusionScheme = 2` to both cameras;
the 15.8.8 plists predate the iOS 16 key. In 16.1 the A10/A11 devices (J71b, D20) use 2
on both cameras, but **the A9 iPad 5 (J71s) uses 1 on the back camera and leaves the
front without the key**. N66/N66m get the A9 values (`tools/n66_camera_delta.py`; one
delta, since the two boards' files are identical). The rebuild + import + verify ran
clean again.

**Wi-Fi dext (done).** Method confirmed on the iPhone 7: rebuilding its dext from the
iPad dext + the D10 kristoff files + kristoff-PlatformConfig and running
`codesign --force --sign - --preserve-metadata=entitlements,identifier,flags` reproduces
its **CodeResources byte for byte**. Three of its four allowlist writes are the SHA-1s
of kristoff.txcb/.trx/.clmb. The fourth (in the 154-slot list) matches no raw file hash
and is unexplained; N66 doesn't need that list. Its binary differs only in the
signature block (about 18 KB bigger, a different signer version). Both are valid ad-hoc
signatures.

`tools/n66_wifi_dext.py` builds the N66 dext: C2 + C5 firmware + pinotnoir
PlatformConfig; the C5 trx/txcb/clmb SHA-1s go into the same three slots (their old values
match no firmware the iPad ships); ad-hoc re-sign. **All 33 firmware files across both
revisions are allowlisted**, so Wi-Fi no longer depends on knowing the chip revision.
`codesign --verify --strict` passes, and so does the installed layout (the tree's dext
files overlaid on the iPad dext). Two deltas (binary, CodeResources) are back in the
recipe as WL3_DRIVER, giving 633 files. The rebuild + import + verify ran clean (615/633).

Open: the re-signed dext has a new cdhash that isn't in Apple's trust cache. The
iPhone 7 port has the same situation and boots with Wi-Fi, so it should behave the same;
confirm on device.

### NT1: D2255 PMU (2026-11-29, built, NOT boot-tested)

**Key fact:** D2255 (N66 15.8.8) and D2333 (D10 15.6) are sibling Dialog PMU drivers.
All 906 relocated pointers sit at identical segment offsets, and both have 619 exported,
200 internal and 87 private pointers to **68 private targets** with the same owner
breakdown. `tools/transplant_imports.py` shows this.

**Bindings (`tools/derive_d2255_bindings.py` → `d2255-bindings.json`), every hop proven:**
1. N66 → D10: pair by slot. Each pair is proven independently: code = the first 16
   masked instructions are identical (46); data = same owner segment, same offset (22).
2. D10 → A10 16.1: DS2's reviewed `d2333-bindings.json`, which covers all 68.
3. A10 16.1 → A9 16.1: a unique masked match in the same kext (58). Each kext moved
   rigidly (AppleDialogPMU +0x89000, AppleARMPlatform +0x21c000, AppleARMPMU and
   AppleEmbeddedTempSensor +0x2f5000), and each of the 10 ambiguous short functions
   sits exactly at its predicted address among the candidates.
- 47 private virtual targets: the same three base vtables (177/204/17 slots) checked
  slot by slot (same exported symbol, or same code body).
- The PowerSource callback is byte-identical between donor and A9 target (DS2's guarantee).
- Start-log call: the BL to `_kprintf` in D2255 (same masked window as in D2333),
  redirected to `_printf` like DS2.

**Engine:** DS2's code is now the generic `kernel_pmu`; `kernel_d2333` holds DS2's
original constants and `kernel_d2255` holds N66's. Regression: **DS2 reproduces its
pinned output hash**, and BT1's `bind_private`/`prepare` output is identical before and
after. NT1 uses the pristine 15.8.8 N66 kernel as donor (`input_recipes.iphone7_bootstrap.mode
= pristine`); the iPhone 7 path still uses its SSHRD donor.

**Result:** `kernel-build --through NT1` passes every DS2-grade check: D2365 removed,
D2255 entry present, 221 kexts, 943 slot relocations out, 906 in, 348,841 slide offsets,
ADRP 9/507/192/9 (717 total = D2255's), 108 veneer bytes, no byte changed outside the
slot/prelink/marker, IOService ABI 171 slots OK. Its `PMU` personality matches
`/device-tree/arm-io/i2c0/pmu` (`pmu,d2255`); all 10 libraries are present. NB7 moved to
the end of the recipe so the held stage doesn't block NT1.

**AG1 equivalent (candidate NT1G).** On the iPhone 7, DS2 was followed by AG1: a
compiled guard for a NULL first PMU sample in AppleARMPMU before native access (a panic
guard, not a hardware write). The same AppleARMPMU code is in the A9 kernel. Port it
only if a boot shows that path panicking.

**NT1 boot checklist (before running on the phone):**
- Boot the SSHRD only, keep the session short, and keep a hand on the phone for heat.
- Verbose log must show `NT1 D2255 provider=… I2C=…`; check `ioreg` for AppleD2255PMU
  on `i2c0/pmu` and the PMURTC child.
- No charger driver yet (NT5/SN2400). Don't leave it charging unattended on a ported
  boot; the charger IC runs on its hardware defaults until NT5.
- On any panic, read the panic log; don't retry blindly.

### NT2 Chestnut + NT3 Pinot (2026-11-29, built, NOT boot-tested)

Both come from the iPhone 8 16.1 kernel (same XNU as the target). Their only private
dependencies (8 and 5) are in AppleARMPlatform, which has the **same image UUID and
layout in the iPhone 8, A10 iPad and A9 iPad kernels** (b7ab3e2b…). So they bind by exact
offset (upstream's CH1 argument). The IOService vtable is identical between iPhone 8 16.1
and A9 16.1 (0 of 171 slots differ). Built with upstream's slot engine
(`kernel_transplant.apply`, as AU3/BT1/MC1) through a data-driven stage
(`engine: slot-transplant`), allowlisted in code by `SLOT_TRANSPLANTS = {'NT2', 'NT3'}`.

- NT2: Chestnut → BasebandN61 slot, 441 pointers (= 386+46+9; upstream CH1 pinned 441 too).
  The iPad baseband driver no longer binds to the phone's `/device-tree/baseband`.
- NT3: Pinot → usb.cdc.acm slot, 220 pointers (= 194+21+5).
- After NT3: 221 kexts; D2255 → `i2c0/pmu`, Chestnut → `i2c0/display-pmu`,
  Pinot → `mipi-dsim/lcd`; no missing libraries; the engine audited 408k direct branches in
  other drivers and none reach the reclaimed slots.

### NT4 multitouch personality (2026-11-29, built, NOT boot-tested)

AppleMultitouchSPIN66 is codeless: personalities for the shared AppleMultitouchSPI
(`AppleMultitouchN1SPI` on `AppleARMSPIDevice`). Same schema as the iPad's J72 one. The
16.1 kernel driver (6110.6) still reads the N66 hardware keys `inter-packet-delay-us`,
`ref-clk-div-val`, `Z2Compliant` and `mt-merge-personality`. The 3D Touch pressure keys
and `touch-size-id` aren't kernel strings; they're published for userland via IOReg (iOS 16
userland still serves the 3D Touch iPhone 8). `kernel_personality.py` swaps the iPad's
codeless `AppleMultitouchSPIC1F15` (J72; no N66 node) for the N66 entry: prelink XML and
the marker only, everything else byte-identical. The `C1,N66,2` personality matches
`/device-tree/arm-io/spi2/multi-touch`. Touch firmware is `N66.mtprops` in the rootfs
recipe.

### NT5 SN2400 charger (2026-11-29, built, NOT boot-tested) ⚠️

The N66 15.8.8 and D10 15.6 SN2400 drivers are the same build (1.0.1): identical sizes,
identical relocation layout, the same 20 private targets. `tools/derive_sn2400_bindings.py`
runs upstream's own `kernel_battery.prepare` on BT1's real input (AK2 output) to get the
D10 → A10 map, then chains N66 → D10 (code bodies / data offsets, with rigid 15.x kext
shifts) and A10 → A9 (masked match / rigid 16.1 shifts). **Every BT1 check is re-proven on
the N66/A9 side:** both charger-event dispatchers are byte-identical donor vs target; the
charger base allocation size (`mov w3, #0x40`) matches; the complete charger base vtable
(46 slots) is checked slot by slot (export name, or the chained image of the D10/A10 slot
that BT1 accepted, with identical code); and the shared AppleARMPMU cell is zero on both
sides, with AppleSMC's native relocation still pointing at the A9 cell.

Built with the slot engine into the Orion slot, with the bindings profile and a
`NT5-PortSource` personality tag (like BT1's). 300 pointers (= 228+51+21). The `Tigris`
personality matches `/device-tree/arm-io/i2c1/tigris`. **Charger safety:** the driver is
Apple's own N66 SN2400 code, so its limits come from this board's driver and DeviceTree;
the risk is ABI, which the chain above checks. First charge on a ported boot: attended,
watch the temperature, unplug on anything odd.

### NT6 CS42L71 codec (2026-11-29, built, NOT boot-tested)

The N66 15.8.8 CS42L71 is the same build as MC1's donor (550.3, **masked-identical code,
all 17,223 instructions**). Every 15.x audio family is the same build in D10 15.6 and
N66 15.8.8 except IOHIDFamily (size changed), and every 16.1 audio family is identical
between the A10 and A9 iPad kernels.

`tools/chain_map.py` translates addresses with a proof per address (name, identical kext,
unique masked match, anchored by proven neighbours, data offset). `tools/derive_cs42l71_profile.py`
turns `microphone-abi.json` into `cs42l71-abi.json`: 735 bindings, 23+15 classes and 1,009
instruction fields (each N66 word masked-equal to D10's with the same old field value;
the hash is recomputed). IOHIDDevice (IOHIDFamily changed): its vtable is the one
position whose 205 slots carry D10's method names; its metaclass is derived from the x0
load before its constructor call (the rule reproduces D10 first). Four classes16 entries
(`AppleCSCodecMikeyBus*`) are dropped: the iPad 6 compiles them natively into
AppleCS46L10Audio, which the iPad 5 lacks. In 15.x they belong to the CS42L71 kext itself
and are transplanted with it, and prepare only reads classes16 for the root parents (all
present on A9).

`kernel_microphone` now takes `MC1_CONFIG` (the D10/A10 constants); **MC1 still reproduces
its pinned hash**. N66's config is translated through the same chains (the extra private
target's bytes, the 398-instruction legacy decoder and the Libm literal are all checked).
NT6 uses MC1's slot (ANXDPTX; DPDisplay is too small for MC1's decoder/trace/marker
layout) and is **structurally identical to MC1**: 2,194 pointers, equal class
tables/overrides, typed signatures, 1,009 ABI patches and veneer bytes. It matches
`/device-tree/arm-io/spi1/audio-codec`. It carries MC1's "DRAFT" review status and 156
unresolved foreign dispatches, the same as the working iPhone 7.

### NT7 CS35L19 amp + Taptic: scoped, deferred (2026-11-29)

No upstream precedent (the iPhone 7 used CS35L26 from the iPhone 8), and no 16.x kernel
ships CS35L19. 188 private targets. A direct 15.8.8 → 16.1 `chain_map` pass places 160
(151 unique, 8 anchored, 1 data); **28 have no 16.1 counterpart** (27 AppleEmbeddedAudio,
1 AppleIISController). None of its parent families is the same build across 15.8.8 and
16.1, so there's no identical-kext proof. Like MC1, its classes sit on AppleEmbeddedAudio
parents whose vtables and object layouts changed in 16, so it needs real ABI research
(class-table rebuild plus field-offset rewrites), not a translation. The boot doesn't
depend on it; without it, the loudspeaker and Taptic Engine don't work (the codec, NT6,
covers mic and receiver paths). Plan: derive the CS35L19 class graph, diff the
AppleEmbeddedAudio parent vtables 15.8.8 vs 16.1 (MC1's `slot()` remap is the starting
hypothesis), then resolve the 28 by reading call sites.

*Research so far.* The driver is stripped and has one class. Its lineage comes from the
OSMetaClass constructor calls: `AppleCS35L19Amp` (632 B) → `AppleCSI2CMultipleAudio` →
`AppleI2CMultipleAudio` → `AppleEmbeddedAudio`, all in the AppleEmbeddedAudio kext.
Class sizes 15.8.8 → 16.1: AppleEmbeddedAudio 440 → 448, AppleI2CMultipleAudio and
AppleCSI2CMultipleAudio 472 → 480, AppleCSSPIAudio 456 → 464, AppleCSSPIv2Audio
824 → 832. No class was added or removed. **The whole layout delta is a single +8
insertion in the AppleEmbeddedAudio root**, the same +8 MC1 accounts for on the codec.
So NT7's ABI work should be (1) +8 on field offsets past the root's insertion point and
(2) the root's vtable remap (MC1's `slot()`: +3 at 180, removed at 331–332). Next: pin the
insertion offset from MC1's field patches, confirm the slot remap on the I2C vtables, then
find every `this`-relative field access and virtual call in CS35L19 with real data-flow
analysis (no pattern guessing) and review each one.

*Root field check.* AppleEmbeddedAudio's own virtuals were paired 15 ↔ 16 through its
vtable (D10/A10 families are proven identical to N66/A9) with the `slot()` remap: 173
compared, 165 the same length, 160 masked-identical, and **no field-offset change in
any of them**. So iOS 16 moved none of the root's own fields; the 8 bytes come after
them. MC1's patches move subclass offsets from 448 up (+8) and virtual offsets by +24
(main class: +3 slots) or +16 (Mikey: +2 slots), while some accesses at 440 and 444 stay
put. That's consistent with subclass fields packed into the base's tail padding
(Itanium ABI), so each subclass's start offset has to be measured, not assumed.

*Analyzer, attempt 1 (`tools/this_access.py`), failed validation.* A linear `this`
tracker over the driver's vtable methods covers only **130 of MC1's 990** reviewed
field/virtual patches. It also reports `this`-relative offsets MC1 deliberately left
unpatched (440, 444, 984–1016…): the methods belong to 8 classes with different parents
(MikeyBus classes sit on the unchanged IOMikeyBusController), so no single rule applies.
Not used for CS35L19. Requirements for attempt 2: per-class attribution (vtable →
class → parent chain → that class's rule), a CFG walk into BL-reached helpers and
branches, and the same bar: reproduce MC1's 990 patches with no extras before touching
CS35L19.

### n66map (TSMC) kernel (2026-11-29)

Both iPad 5 boards (J71s/J71t) use `kernelcache.release.ipad6f` and both 6s Plus boards
use `kernelcache.release.n66`; only the DeviceTree and iBSS differ. So every kernel stage
and binding is identical for n66map. The N66m DeviceTree (decoded from the IPSW) matches
the same six driver nodes, with the same PMU phandle (0x4d) and PMU-routed wake-button
function. n66map now carries byte-identical copies of the kernel profiles, and a test
keeps them in sync. Not run: an n66map `prepare` (another 6.3 GB extraction); its build
outputs would be byte-identical to n66ap's.

---

# iPhone 7 notes (paused): iOS 17 on iPhone 7 Global

The lab notebook for this plusra1n port. Every change, boot attempt,
panic and next idea goes here, newest entries at the bottom of the log.

## How Plusra1n gets iOS 16.1 onto an iPhone 7

Plusra1n doesn't patch an iPhone 7 IPSW. It boots the **iPad 6 (iPad7,5 / J71b)
iPadOS 16.1 system** on the phone. The iPad 6 uses the same A10 (T8010) chip.
The iPhone-only hardware comes from other kernels:

| Piece | Source |
| --- | --- |
| iBSS / iBEC / DeviceTree | iPhone 7 15.6 (D10), so the boot chain matches the real board |
| SEP firmware + IM4M ticket | Captured from the user's own activated 15.8.8 install |
| Kernel base | iPad 16.1 kernel after KPlooshFinder |
| iPhone drivers | Transplanted kext by kext from the iPhone 7 15.6 kernel and the iPhone 8 16.1 kernel |
| Root filesystem + Cryptexes | iPad 16.1, plus 667 compatibility files rebuilt from IPSWs and captured stock resources |

### The kernel: 28 stages, 10 driver transplants

A transplant puts a donor driver into the space of an iPad kext the phone
doesn't need (the "slot"). Then it rebinds the driver's symbols, vtables,
class sizes and typed allocations to the iPad kernel's ABI.

| Stage | Donor driver | From | Slot replaced in iPad kernel |
| --- | --- | --- | --- |
| CH1 | AppleChestnutDisplayPMU | iPhone 8 16.1 | (appended) |
| DS2 | AppleD2333PMU (iPhone 7 PMU) | iPhone 7 15.6 | AppleD2365PMU |
| AU3 | AppleCS35L26Amp | iPhone 8 16.1 | AppleOrion |
| AU4 | AppleVirtualMCA | iPhone 7 15.6 | AppleDPDisplay |
| AU6 | AppleAD81006 | iPhone 8 16.1 | AppleCS42L83Audio |
| MG1 | AppleMaggieARCAudio | iPhone 7 15.6 | IOgPTPPlugin |
| BT1 | AppleSN2400Charger (battery) | iPhone 7 15.6 | AppleUSBCardReader |
| MC1 | AppleCS42L71Audio (codec/mic) | iPhone 7 15.6 | AppleANXDPTX |
| HU9-HU12 | AppleHIDTransportUART (Home button) | iPhone 7 15.6 | IODisplayPortFamily |
| HC1, HC3 | AppleHomerDriver | iPhone 7 15.6 | AppleALSColorSensor |

The other stages are in-place patches: D-O (watchdog, USB logging, rootful
mounts, firmware update, buttons), CH2, AG1, AU5, AK1/AK2 (legacy SEP request
compatibility), MC1D/MC2D (panic capture).

### Why iOS 17 isn't "change the version number"

Everything is pinned to one exact iPad 16.1 kernel:

- each of the 28 stages checks a full SHA256 of its input and output
- `src/` has **211** absolute kernel addresses
- the ABI profiles have about **5,000** more, mostly `microphone-abi.json`
  (2,645), `homer-uart-abi.json` (863) and `virtualmca-bindings.json` (830)
- `rootfs-recipes.json` maps 667 files for build 20B82

A different iPad kernel moves all of those addresses. The safety checks are
the good news: base patches verify the original bytes before writing
(`Unexpected original bytes at 0x...`), and transplants check bounds and
hashes. A 16.1 recipe run against a 17.0 kernel fails loudly at the first
wrong address. It doesn't quietly produce a broken kernel, and every failure
points to the next thing to port.

## Strategy for iOS 17

- **Target: iPad7,5 iPadOS 17.0 (21A329).** It's the same J71b donor family
  and the earliest 17 build, which keeps the gap from 16.1 as small as
  possible.
- **Keep the iPhone 8 16.1 donor.** The iPhone 8 never got iOS 17. Its three
  drivers (Chestnut, CS35L26, AD81006) are transplanted across a version gap
  anyway: Plusra1n already moves iPhone 7 15.6 drivers into a 16.1 kernel. A
  16.1 → 17.0 jump is the same kind of move. Try an iPhone XR/XS 17.0 donor
  only if a 16.1 driver can't be bound to the 17 kernel.
- **Keep the iPhone 7 15.6 donor and boot chain**, unchanged.
- **Port one stage at a time** and boot-test before pinning its hash.

### Biggest unknown: the kernel format

`kc.KC` and the transplant engine only read **legacy prelinked**
kernelcaches (`__PRELINK_INFO` XML). The 16.1 A10 kernel is in that format.
If the iPad 17.0 kernel is an `MH_FILESET` kernelcache instead, a fileset
reader has to be written before anything else. `survey` checks this first.

## What this branch adds (tooling)

- **Targets.** `./run.sh --target 21A329 ...` or `PLUSRA1N_TARGET=21A329`.
  The default is still 20B82, with byte-identical behavior. Target files are
  in `profiles/targets/<build>/`.
  - Build-specific profiles **never fall back** to the 16.1 copies. A missing
    one stops with "has not been ported to 21A329".
  - Only `stock-resources.json`, `dependencies.lock.json` and
    `toolchain-reference.json` are shared.
  - State is isolated in `work/targets/<build>/` and `output/targets/<build>/`.
  - `clean --all` on a research target leaves the shared IPSWs, logs and the
    16.1 workspace alone.
- **Research mode** (`"research": true` in `target.json`). A null hash means
  "not pinned yet": the build is recorded in
  `work/targets/21A329/research-observed.json` instead of failing. Pinned
  hashes are still enforced exactly.
- **Stage gating.** Stages marked `"ported": false` refuse to run.
  `kernel-build --attempt-unported` runs the 16.1 recipe anyway to find the
  first mismatching address.
- **`survey`** (no phone). It decodes the target and donor kernels and reports
  the format, XNU version, kext count, and a verdict for every transplant:
  `PORTABLE`, `NATIVE` (the iPad 17 kernel already has the driver),
  `NEW SLOT NEEDED` (the replaced kext is gone) or `BLOCKED` (the donor is
  missing). The report is saved to `work/targets/21A329/survey.json`.
- Install, SSHRD and rootfs version checks now read the build/version from the
  target profile instead of literal `16.1` / `20B82`.
- `tests/test_targets.py`.

## Roadmap

1. **Finish the 16.1 install first.** It's the known-good baseline for every
   comparison.
2. **Pin the 17.0 IPSW.** Resolve the exact byte size and URL
   (`api.ipsw.me/v4/ipsw/iPad7,5/21A329`) into
   `profiles/targets/21A329/sources.lock.json`. MD5/SHA1/SHA256 are already
   pinned from ipsw.me.
3. `./run.sh --target 21A329 prepare` → `./run.sh --target 21A329 survey`.
   Record the results below.
4. Pin `ipad_target` hashes in `kernel-reference.json` after the first
   successful `kernel-input ipad_target`.
5. **Base stages D-O.** Find each patch site in the 17.0 kernel by pattern,
   not by address. Mark a stage `ported: true` only after review.
6. **Minimal boot milestone:** a 17.0 SSHRD with only the base stages
   (verbose boot, no PMU) → kernel reaches launchd → SSH over USB.
7. Transplants, in order of what the boot needs: DS2 (PMU) → CH1
   (display) → BT1 (battery) → HU9-HC3 (Home) → audio (AU3-AU6, MG1, MC1).
   Re-derive each ABI profile against 21A329 under
   `profiles/targets/21A329/`.
8. Rootfs: regenerate `rootfs-recipes.json` / `rootfs-reference.json` for
   21A329 and diff the 667 compatibility files against 16.1.
9. Full iOS 17 boot → Setup Assistant (no passcode) → hardware bring-up table.

## Optional extras (planned)

Every extra is off by default, backs up what it changes, and has an uninstall.
Each is tested on 16.1 first and then carried to 17.

- **Jailbreak (checkm8).** Bootrom-based like palera1n, but its own stack. palera1n's own boot chain can't boot the port,
  but the kernel already has rootful patches (stage `H_G_palera_rootful`) and
  relaxed code signing. What's missing is userland: install the rootful
  Procursus bootstrap, Sileo and ElleKit onto disk1s8. Biggest unknown: whether
  ElleKit tweak injection works on the transplanted kernel.
- **Home button fix.** Check whether presses reach the kernel (ioreg, hidutil,
  log stream). If they arrive but are ignored, the fix is in userland (the
  device config inherited from the iPad's mechanical button, or backboardd);
  if they don't arrive, it's the HU9-HC3 transplant.

## Hardware status (iOS 17)

| Feature | Status |
| --- | --- |
| Boots | not attempted |

## Log

- 2026-11-29: Forked Plusra1n at `2da372c` (Intel host support merge). Read the
  full kernel chain and mapped the transplant table above. Added target
  selection, research mode, stage gating, `survey`, and the 21A329 target
  scaffold. Upstream tests: 118 pass; 3 macOS-only tool tests fail on Linux
  (same as unmodified upstream). Next: survey on the development Mac once the 17.0
  IPSW is downloaded.
- 2026-11-29: iPhone 7 dropped (hardware fault). The active device is now the
  iPhone 6s Plus A1634. Removed iPhone 7 assumptions from the engine (device
  checks, confirmations, per-CPID bootstrap ticket, per-target stock-resources),
  added the `n66ap-20B82` / `n66map-20B82` research targets and the survey
  driver diff, and switched the app to the 6s Plus (Home + Side DFU timing).
- 2026-11-29: development Mac. Phone is N66AP, so the target is `n66ap-20B82`. Pinned the 15.8.8
  IPSW size and URL from ipsw.me in both n66 locks. `prepare` verified all four sources.
  `survey`: all three kernels are legacy prelinked, and there are 15 phone-only kexts (table in
  "Survey: n66ap-20B82" above). Next: check slot sizes and design `kernel-stages.json`.
- 2026-11-29: Slot-fit and DeviceTree pass. Added `tools/slot_fit.py` and `tools/dt_match.py`,
  drafted the n66ap recipe (NB1–NB4 base, NT1–NT7 transplants, all unported), and made `survey`
  classify a drafted recipe. 126 tests pass on macOS. Next: port NB1–NB4 by pattern for the
  first SSHRD boot.
- 2026-11-29: Ported base stages D, E, F, G, H, O to A9 by pattern (NB1–NB6 built,
  unverified). Upstream D–O hashes unchanged. Found stage I is validation-off, not a
  block (NB7 held), and that A9 kernels carry KPP (0xC000 trailer); packaging is LZSS
  work still to do. 129 tests pass.
- 2026-11-29: N66 stock-resource lists for both boards (214 files each), verified with
  the engine's verifier against the stock 15.8.8 system. Found the thermal and jetsam
  gap (also present on the iPhone 7) and mapped the Wi-Fi pieces. 129 tests pass.
  First app build is clean.
- 2026-11-29: Decoded the iPhone 7 Wi-Fi dext delta: firmware SHA-1 allowlist slots
  plus an ad-hoc re-sign. The 16.1 dext already allows all of the N66 C2 firmware and 15
  of 18 C5 files. Added `tools/wifi_allowlist.py`.
- 2026-11-29: Thermal and jetsam checks. The 16.1 thermalmonitord supports N66's
  plist format (the iPhone 8 16.1 uses the same CPU-controller form), so use it
  unchanged. Use the iPhone 8 16.1 jetsam file for N66 (same RAM, has the iOS 16 daemons).
- 2026-11-29: N66 rootfs recipe for both boards (631 files). On n66ap the engine's
  reconstruct + import + verify ran clean end to end. Fixed rootfs_patches writing into the
  iPhone 7 workspace, and exempted jetsam from the launchd job check.
- 2026-11-29: Camera: decoded the iPhone 7 AVCaptureSession change (fusion scheme 2)
  and applied the A9 iPad 5 values to N66 (back camera 1, front without the key).
- 2026-11-29: Wi-Fi dext for N66: the method reproduces the iPhone 7 CodeResources
  exactly; C2+C5 firmware sealed, C5 images allowlisted, ad-hoc re-signed. Rootfs is 633
  files and the rebuild + verify ran clean.
- 2026-11-29: NT1 (D2255 PMU) built and checked structurally; not boot-tested. Bindings
  are derived by a proven chain via DS2. DS2 refactored into the generic kernel_pmu; DS2
  hash and BT1 binding unchanged. 137 tests pass.
- 2026-11-29: NT2 (Chestnut) and NT3 (Pinot) built through the slot engine; both bind to their N66 DT nodes.
- 2026-11-29: NT4 touch personality swap built; it matches spi2/multi-touch.
- 2026-11-29: NT5 (SN2400 charger) built with every BT1 check re-proven on N66/A9; it matches i2c1/tigris.
- 2026-11-29: NT6 (CS42L71 codec) built via MC1's engine and a proven translated profile; structurally identical to MC1.
- 2026-11-29 (new session): Reproduction check on the development Mac (Python 3.15.2; pytest in a
  gitignored `.venv`, since the engine is stdlib-only). 139 tests pass, 0 fail, 0 skipped
  (an earlier note said "140+"; 139 is the real count at `66b35b0`). `kernel-build --fresh --through
  NT6` rebuilt all 12 stages from the extracted IPSWs in an empty workspace in 17 s, and every
  output is byte-identical to the cached chain and to `research-observed.json` (NB6
  `9dfb9a88…`, NT6 `f920be44…`).
- 2026-11-29: A9 kernel packaging: LZSS repack through pinned `img4 -P`, KPP trailer kept byte
  for byte, all container fields checked, two decoders agree. NT6 IM4P `39b9438f…`. New
  `kernel-build --package` for research checkpoints. 144 tests pass.
- 2026-11-29: KPP plan for a full boot written up. Mechanism confirmed from primary sources
  (pongoOS entry.S/stage3.c EL3 ownership; SSHRD_Script's `img4 -P` + kept trailer; xerub Tick
  Tock; kpwn/iOSRE KPP ranges). Key finding: Plusra1n's edits are all static kernelcache patches,
  so they become KPP's boot-time snapshot and should not trip it; the risk is runtime
  `__TEXT`/`__const` divergence. Decision tree (Pangu9 data-patch / kok3shi9 monitor-patch /
  checkra1n EL3) recorded for if a KPP panic appears on the first full boot.
- 2026-11-29: First-boot prep (no phone). Pinned the n66 generic boot tickets 0x8000/0x8003 from
  SSHRD_Script (no capture needed to get a valid-format IM4M); bootstrap_ticket now resolves for
  both boards. Verified all iPad and phone SSHRD inputs are extracted and the NT6 kernel is
  packaged. Found two gaps for a capture-free first boot (SEP not extracted; the capture/build
  flow is still iPhone-7-shaped) and wrote up the first-boot options + runbook. STOP: waiting on
  the user for the first-boot strategy before anything touches the phone.
- 2026-11-29: Prior-art search (planning chat). yigitzra1n ports 16.7.16 to the iPhone 6s
  N71mAP (unverified, one commit; it has a KPP extra and amp/codec relinks, so it's a
  reference for KPP and NT7). Peter Dobby booted 16.0 beta on a 6s. No 6s Plus (N66) iOS 16
  port was found. Details are in the prior-art notes.
- 2026-11-29: `prepare-stock-sshrd` (phone-free half of the first boot; user chose stock 15.8.8
  first). Built without the phone and ticket-checked: stock kernelcache + KPlooshFinder
  (`img4 -P` roundtrip equals the patcher output), devicetree, trustcache, all on the generic
  `0x8000` ticket. iBSS/iBEC are GID-encrypted, so they still need the phone (`gaster decrypt`).
  **Ramdisk step:** `hdiutil create ... -copyuid root` raises a macOS admin-password dialog
  (SecurityAgent). Run from an agent's background shell, it waits forever; that was the "600 s
  timeout", not a slow disk (the source ramdisk is only 75 MB). Root ownership is required, so
  the flag stays; the step now warns first. Run `prepare-stock-sshrd` interactively and approve
  the dialog. Also found: `bootstrap-donor` on n66 fails with KeyError 'files' because
  `prepare_bootstrap_donor` shares `kernel-inputs/iphone7_bootstrap` with NT1's pristine input;
  the new builder uses its own path, and the shared-path collision is still open.
- 2026-11-29: `prepare-stock-sshrd` completed (the user ran it and approved the admin-password
  dialog). Bundle: `output/targets/n66ap-20B82/stock-sshrd/` (kernelcache 20M, ramdisk 182M,
  devicetree, trustcache, generic 0x8000 ticket, no SEP). Checked with ownership on: the base
  ramdisk is root:wheel (e.g. `sbin/launchd`), but the SSH payload that gtar extracts as the user
  (`usr/local/bin/dropbear`, `usr/bin/mount_filesystems`) is owned by the user, although the tarball
  records root/wheel. The payload ships no launchd plists. The iPhone 7's working SSHRD came from
  the same `build_ramdisk` code, so this isn't expected to block SSH. If SSH doesn't come up, check
  it first. **The on-phone boot step for this bundle is not written** (the engine's `boot` only
  knows the iPhone 7 stages). Plan: the user runs the stock-15.8.8 boot test with SSHRD_Script
  directly; Plusra1n's own boot path is still to do. Nothing has touched the phone.

- 2026-11-29 (session 3): 144 tests pass on start. Wrote the on-phone step for the stock bundle:
  `./run.sh --target n66ap-20B82 boot-stock-sshrd [--plan] [--port 2222] [--no-ssh-wait]`
  (`sshrd.boot_stock_sshrd`). It follows the pinned SSHRD_Script (d99ec4a) `boot`: `gaster pwn`,
  `gaster decrypt` iBSS/iBEC on the first run only, iBoot64Patcher (iBEC `-b ramdisk_boot_args -n`),
  `img4 -A` with the generic 0x8000 ticket, `gaster reset`, then iBSS → iBEC → ramdisk →
  devicetree → trustcache (`firmware`) → kernelcache (`bootx`), then iproxy + SSH until
  `PLUSRA1N_SSH_OK`. **A9 sends no `irecovery -c go`** (SSHRD_Script sends it only on
  0x8010/8011/8012/8015; A9 iBSS jumps to iBEC on receipt). The iPhone 7 `boot()` sends `go`
  unconditionally, so it is not reused. Instead of SSHRD_Script's fixed `sleep 2`, the step also waits
  for the phone to show up in Recovery mode after iBSS and after iBEC (30 s timeout, error says
  how to get out). Decrypted and patched iBSS/iBEC are kept, hash-checked, in
  `output/.../stock-sshrd-chain/` (no second decrypt on later boots). It doesn't use
  `require_confirmed` (that is the 24 h "freshly restored" install attestation; this boot writes
  nothing). It uses a typed `BOOT STOCK RAMDISK` confirmation and an `irecovery -q` check of
  iPhone8,2 / n66ap / 0x8000 / DFU instead. Checked without the phone: `--plan` against the real
  bundle verifies all four image digests, the ticket, the boot args, the IM4P types of the stock
  iBSS/iBEC (both carry a KBAG, so the on-phone decrypt is needed) and every tool, and sends
  nothing. `tests/test_stock_sshrd_boot.py` (8 tests: order, no `go` on A9, tamper refusal,
  chain reuse, SSH retry). 152 pass. **Not run on the phone.**

### yigitzra1n reference read (2026-11-29, session 3; read only, nothing run)

Source: github.com/yigitocak0-sys/yigitzra1n, MIT, (c) 2026 Yigit Ocak, at `c590520` (v1.25), cloned
into a scratch folder and only read. **None of its scripts were run**: `scripts/telemetry.sh` sends
events on first launch and on every success/failure/guard unless `YIGITZRA1N_NO_TELEMETRY=1`.
No code was copied. Credit it if any idea below is reused.

**KPP extra.** It's the stock iPad 16.7.16 monitor trailer (49,152 B), extracted with pyimg4 as
`payload.extra` and re-attached unchanged after 23 static base patches + CS35L19/CS42L71 relinks +
AppleARMPMU sites. No byte of the monitor is patched. Same as our packaging. Their boot goes through
turdus_m3rula + PongoOS: `sep xargsadd <args>`, a KPF module, `tethered_flags 1`, `kpf-tethered`,
`xfb`, `bootux`. PongoOS owns EL3 on A9, so the monitor never runs there. That's our KPP plan's route A.
So: our first full boot (iBEC `bootx`, monitor launched) will be the first real test of static
patches under KPP. The decision tree in "KPP plan" stands.

**Samsung "boot loop" note.** The README still says Samsung N71AP (0x8000) "is blocked by default to
avoid boot loops", but in v1.25 the code no longer blocks it: `00_check_env.sh check_device_cpid` and
`pongo_wifi_boot.py` only warn ("EXPERIMENTAL (primary verified target: TSMC s8003)") and continue.
No technical cause is given anywhere in the repo (README, tutorial, scripts, commit). Best reading:
the author's only verified device is TSMC, and Samsung was untested, not shown to be broken. One
board-specific thing it does per chip is the **hybrid DeviceTree** below (J71s for Samsung, J71t for
TSMC). A mismatched DT/chip pair is a plausible boot-loop source, and our targets already pair N66AP
with J71sAP. It also blocks the 6s Plus (BDID 0x06) outright: "N71 images onto a 6s Plus fails
BuildManifest/panel/touch compatibility". That applies to *their* N71 images, not to an N66 build.

**Ideas worth knowing for later (not for the stock SSHRD boot):**
- Hybrid DeviceTree (`04_build_dtree_v5.py`): phone 15.8.8 DT as base, iPad 16 DT props merged in
  where the phone node lacks them, except `i2c0/pmu`, `spi1/audio-codec`, `uart1`.
  `target-type` set to `J71s`/`J71t`, `target-sub-type` kept as the phone. The `baseband-vol` fstab
  entry is dropped. The `mipi-dsim` node is set to `compatible = mipi-dsim-1,disabled`, and
  `disp0 display-timing-info` is set to 750x1334. We boot the phone's own DT unchanged; if the 16.1
  userland needs iPad-only DT props, this is the reference.
- Kernel: gas-gauge (AppleHDQGasGaugeControl) and AppleARMPMU charging-state patches; an IOWatchdog
  disable; AMFI/AppleKeyStore "SEP-less" patches; an `AppleSEPManager` sleep power-gate bypass.
  Address-pinned to the 16.7.16 kernel, so not portable as written; they're hints for 16.1 issues.
- `relink_cs35l19.py`: an in-place CS35L19 15.8.8 → 16.7.16 relink, the closest reference for NT7.

### bootstrap-donor / NT1 path clash (2026-11-29, session 3, fixed)

n66 declares the phone's stock kernel as a **pristine** NT1 donor, which `prepare_research_input`
stores in `kernel-inputs/iphone7_bootstrap/` (receipt `{role, mode, raw_sha256}`).
`prepare_bootstrap_donor` (the `bootstrap-donor` command, and DS2/BT1/... on the iPhone 7) used the
same folder for the SSHRD-patched donor and read `receipt['files']` → `KeyError 'files'`
(reproduced). Fix: `kernel.bootstrap_donor_folder()`. When the target's `iphone7_bootstrap` recipe is
`pristine`, the patched donor lives in `kernel-inputs/iphone7_bootstrap-sshrd/` and is recorded under
its own research key (`kernel-input/iphone7_bootstrap-sshrd/raw_sha256`, optional pin
`sshrd_donor_raw_sha256`), because on n66 `research_input_raw_sha256.iphone7_bootstrap` means the
pristine input. A wrong receipt in the donor folder now gives a clear error. The iPhone 7 path and
pins are unchanged (test). All 9 `kernel.sshrd.raw` references in `kernel_chain` and the one in
`build_bootstrap` go through the helper.
Checks: `bootstrap-donor` on n66 builds `407e192b…`, **byte-identical to the kernel inside the stock
SSHRD bundle** (same KPlooshFinder on the same 15.8.8 kernel). A second run hits the cache. NT1's
pristine input files are unchanged (sha256 before/after). `kernel-build --fresh --through NT6`
reproduces NB6 `9dfb9a88…` and NT6 `f920be44…`. Not re-run: an iPhone 7 (20B82) kernel build, since
its path is literally unchanged and the 20B82 inputs aren't the focus. 155 tests pass.
- 2026-11-29 (session 3): Read yigitzra1n (MIT, read only, telemetry script never run). Its KPP extra
  is the unchanged 0xC000 monitor trailer, the same as ours, and it boots via PongoOS (monitor skipped),
  so it isn't counter-evidence. Its Samsung block is now only a warning, with no technical cause given.
  Fixed the bootstrap-donor / NT1 path clash (own folder + own research key); donor equals the stock
  SSHRD kernel; NT6 reproduces. 155 tests pass.
- 2026-11-29 (session 3): **First on-phone run of `boot-stock-sshrd` (user approved, phone in DFU).**
  `irecovery -q` matched iPhone8,2 / n66ap / 0x8000 (BDID 0x06). `gaster pwn` succeeded ("Now you can
  boot untrusted images"). Both `gaster decrypt` runs succeeded, and iBoot64Patcher recognized the
  plaintext as an iOS 15 iBoot (iBSS: sigcheck patches; iBEC: boot args written). The chain was wrapped
  and kept in `output/targets/n66ap-20B82/stock-sshrd-chain/`. `gaster reset` was fine and the iBSS upload
  reached 100%, but **the phone stayed in DFU**: every Recovery-mode poll for 30 s still reported
  `MODE: DFU`, so the step stopped with its timeout error. Nothing booted and nothing was written to the
  phone. Cause not diagnosed (the session ended before that). Per-command logs: `logs/command-*.json`
  around 21:47 UTC. Before the next attempt, consider moving `stock-sshrd-chain/` aside so iBSS/iBEC
  are decrypted fresh.

### Session 4 (2026-11-29): diagnosed the stock-SSHRD DFU stall — post-iBSS Recovery wait was wrong

Diagnosis of the session-3 stall (iBSS to 100%, then timeout), done phone-free from the logs and the
pinned SSHRD_Script (d99ec4a). **Root cause: `stock_boot_sequence` waited for Recovery mode *after
iBSS*, before sending iBEC. On checkm8 there is no Recovery at that point, so the wait always times
out and iBEC is never sent — the phone just idles in pwned DFU.** Not an image, ticket, pwn or
Recovery-detection fault.

Evidence:
- **SSHRD_Script d99ec4a `boot` (ground truth, read from a local clone):** `gaster pwn; gaster reset;
  irecovery -f iBSS; sleep 2; irecovery -f iBEC; [irecovery -c go ONLY if CPID 0x8010/8011/8012/8015];
  sleep 2; -f ramdisk; -c ramdisk; ...`. It **never polls for Recovery between iBSS and iBEC** — it
  blind-sends iBEC with only a 2 s settle. The pwned bootrom jumps to iBSS, which re-presents a
  DFU/upload interface and accepts iBEC over `-f`. Recovery mode appears only once iBEC runs.
- **Our deviation:** session 3 added `('wait','Recovery')` right after iBSS (and after iBEC). The
  post-iBEC one is fine (Recovery does appear there); the **post-iBSS one can never be satisfied on
  A9** and is what stalled the boot.
- **Serial readings corrected the premise.** First attempt (logs ~16:47 local / 21:47 UTC): pre-pwn
  `irecovery -q` = IBFL 0x1c, SRTG `iBoot-2234.0.0.3.3`, NONC `9cdbdbb2…`. After `-f iBSS` and through
  the 30 s wait = IBFL 0x1d, **SRTG `N/A`, NONC `9cdbdbb2…` unchanged**. SRTG N/A + stable nonce = pwn
  intact, device sitting in pwned DFU waiting for the next image — not a wiped pwn (that would show the
  SecureROM `iBoot-2234` SRTG) and not a crash. iBSS was accepted; iBEC was simply never offered. So
  "iBSS never started" was the misread: it was idling where SSHRD_Script would have fed it iBEC.
- **Image wrapping verified correct:** our `img4 -i iBSS.patched -o iBSS.img4 -M <IM4M> -A -T ibss`
  (and `-T ibec`) matches SSHRD_Script's flags exactly. iBoot64Patcher applied the standard iOS-15
  sigcheck patches to iBSS and wrote the boot args into iBEC. `gaster reset` placement is fine.

Fix (one variable): removed the post-iBSS `('wait','Recovery')` in `stock_boot_sequence`; iBEC is now
sent after the `sleep 2` settle, matching SSHRD_Script. The single post-iBEC Recovery wait stays.
Pinned by `test_stock_sshrd_boot.py` (no `wait` step may precede the iBEC send; exactly one Recovery
wait, after iBEC). 155 tests pass. Not yet re-run on the phone — next step is another `boot-stock-sshrd`
attempt (ask the user first; move `stock-sshrd-chain/` aside only if a fresh decrypt is wanted — the
retained chain is valid and reusable).

- 2026-11-29 (session 4): **First successful stock-15.8.8 SSHRD boot on the 6s Plus — SSH over USB works.**
  Re-ran `boot-stock-sshrd` with the post-iBSS Recovery wait removed. Full chain ran clean: `gaster pwn`
  → `gaster reset` → `-f iBSS` → `-f iBEC` → **Recovery mode appeared after a single poll** (confirming
  Recovery follows iBEC, not iBSS) → ramdisk → devicetree → trustcache (firmware) → kernelcache → bootx
  → SSH answered on the 3rd attempt. Banner: `PLUSRA1N_SSH_OK / Darwin localhost 21.6.0 ... xnu-8020.241.44~1/
  RELEASE_ARM64_S8000 iPhone8,2` — stock iOS 15.8.8 kernel on the Samsung A9 (S8000), root shell over USB.
  State `boot-stock-sshrd`: `ssh_verified: true` at 22:15:01 UTC. Reused the retained `stock-sshrd-chain/`
  (generic 0x8000 ticket; no re-decrypt). RAM-only: nothing mounted or written. The diagnosis in the
  session-4 block above is confirmed by this boot — the only bug was the post-iBSS Recovery gate.
  (The user power-cycled the phone back to DFU shortly after, during the lingering run wrapper; harmless,
  the SSH verification had already completed.) **Milestone reached: stock SSHRD boots with SSH.** Next:
  the ported 16.1 SSHRD boot (SEP extraction), then the NT1-NT6 kernel boot test.

- 2026-11-29 (session 4): **Ported the SEP/IM4M capture path to n66** (phone-free; toward the 16.1 SSHRD).
  `device.collect()` was pinned to the iPhone 7 flow: it required the `boot-bootstrap` stage and hard-checked
  `sw_vers == "15.6"`. n66 boots via `boot-stock-sshrd` (stock 15.8.8 line), so capture could never start.
  Fix: `collect()` now picks the bootstrap stage by what was actually booted — `boot-stock-sshrd` on the n66
  research targets (where only that stage is recorded), `boot-bootstrap` otherwise (iPhone 7 unchanged). On the
  stock-SSHRD path it (a) uses one typed `CAPTURE STOCK SEP` confirmation covering the whole RAM-only capture
  instead of the 24 h install attestation (mirrors `boot-stock-sshrd`; user chose this), (b) skips the separate
  `MOUNT FILESYSTEMS` prompt since the capture token already authorises the mount, and (c) relaxes the SSHRD
  `sw_vers` guard to "must not be the full-iOS target version" (16.1) — the exact restore-ramdisk version string
  is not pinned for n66, and the authoritative guarantee is the mounted `/mnt6` build == 15.8.8/19H422 check,
  which is unchanged. The SEP find/select_sep/ECID+CPID(img4tool)/ticket-hash logic is already target-agnostic
  and reused as-is. `capture_stock` already has a real 214-file N66 `stock-resources.json`, so one `capture`
  run collects SEP + IM4M + the N66 hardware resources together. Tests: `tests/test_capture_n66.py` (typed token
  not attestation; any 15.x ramdisk string accepted; full-iOS 16.1 refused before any mount). iPhone 7 collect
  tests unchanged. 158 pass. **Unverified until the phone:** the exact `sw_vers` string the n66 stock SSHRD
  reports (the relaxed guard tolerates any 15.x and leans on the /mnt6 check, so a mismatch won't waste the run).
  Next phone step (ask first): boot the stock SSHRD, then `./run.sh --target n66ap-20B82 capture` to get SEP+IM4M.
  Then (phone-free) generalise `build_ios16` into the n66 16.1 SSHRD builder (iPad 5 J71s resources + NT6 kernel
  + captured SEP).

- 2026-11-29 (session 4): **Stock SSHRD boot reproduced (2nd clean boot), then first `capture` attempt stopped
  safely at SEP selection: A9 Preboot naming differs from A10.** Fresh DFU read first: IBFL 0x1c, SRTG
  `iBoot-2234.0.0.3.3`, new nonce (confirms clean bootrom = 0x1c + SRTG, pwned = 0x1d + `N/A`). Boot as before,
  SSH up, xnu-8020 S8000. Fixed first: the cli `capture` handler still had its own D10 gates
  (`require_confirmed` + `boot-bootstrap`) ahead of `collect()`; removed (collect owns them now).
  Capture: `CAPTURE STOCK SEP` accepted; the SSHRD's `sw_vers` is **15.8.8** (that unknown is now settled);
  `mount_filesystems` OK; mounts `/mnt1` (disk0s1s1, sealed), `/mnt2`, `/mnt6` (disk0s1s6, Preboot), `/mnt7`;
  mounted stock = 15.8.8/19H422. Then `select_sep` refused ("cannot uniquely identify"), by design.
  **Cause:** exactly one SEP exists, at `/mnt6/1234567890ABCDEF1234567890ABCDEF12345678/usr/standalone/firmware/
  sep-firmware.img4` (`/mnt6/active` = same value), but the name is **40 hex (SHA-1)**; the engine hard-coded the
  iPhone 7's 96-hex SHA-384 in five places. Investigated read-only (pulled SEP + apticket to the scratchpad):
  SHA-1 of the SEP's embedded IM4M is NOT the name, nor is any of 588 DER sub-structures × SHA-1/256/384.
  **SHA-1 of `/mnt6/<dir>/System/Library/Caches/apticket.der` IS the name** (exact). On A9 the SEP image embeds
  a *second* TSS signature of the same personalization: `img4tool -a` on both gives the same ECID
  (20015998341291 = this phone), CHIP 32768 (0x8000), BORD 6, BNCH, snon and all image DGSTs (131 fields
  equal); only `srvn` (TSS server nonce) differs. On the iPhone 7 both were one ticket, hence the old rule.
  Fix: `img4.ticket_hash(ticket, length)` (40 → SHA-1, 96 → SHA-384, default 96), `PREBOOT_HASH_RE` accepts
  both; `collect()` keeps the A10 rule for 96-hex dirs and, for 40-hex dirs, downloads `apticket.der`, requires
  SHA-1 == directory, and requires both tickets' signed fields minus `srvn` to be identical
  (`ticket_personalization`). The device ticket stays the SEP's own IM4M (build_ios16 ships the SEP unchanged).
  Captures now record `ticket_sha256`; the "Captured device IM4M changed" checks in kernel_image use it (legacy
  iPhone 7 captures fall back to SHA-384 == preboot_hash). install.py's Preboot-hash checks accept 40 or 96.
  Tests +3 (hash lengths, 40-hex select_sep incl. ambiguity, personalization ignores only srvn). 161 pass.
- 2026-11-29 (session 4): **First n66 `capture` succeeded** (phone still in the stock SSHRD, `--already-mounted`).
  2nd attempt got further and stopped at `SSH.download`'s allow-list ("Unexpected SSHRD collection source path"):
  only SystemVersion.plist and SEP paths could be pulled. Added exactly one pattern,
  `/mnt6/<40-hex>/System/Library/Caches/apticket.der` (A9 only; test: 96-hex dirs, `..` traversal and other
  files stay refused). 3rd attempt: SEP reused and re-verified, apticket SHA-1 == directory, the two tickets
  identical minus `srvn`, then all **214 N66 hardware resources** pulled and verified (size + SHA-256 vs
  `stock-resources.json`). Recorded `capture` at 22:35:28 UTC: ecid 0x1234567890ab, preboot_hash `12345678…5678`
  (SHA-1), SEP `sepi` 3,221,734 B, device.im4m (= the SEP's ticket) sha256 `bbbbbbbb…`, preboot-apticket.der
  sha256 `face141d…`, stock 19H422; `stock-rootfs-resources` 214 files. Private artifacts stay in
  `work/targets/n66ap-20B82/devices/` (git-ignored, checked). Reboot declined, phone left in SSHRD. Cosmetic:
  capture_stock's messages still say "D10" (it collects N66 files). 162 tests pass.
  **Next (phone-free):** generalise `build_ios16` for n66: iPad 5 (J71s) 16.1 RestoreRamDisk/RestoreTrustCache,
  the NT6 kernel, the phone's own 15.8.8 iBSS/iBEC/devicetree (from stock-sshrd-chain + bundle), the captured
  SEP unchanged, every other image re-ticketed with device.im4m.

- 2026-11-29 (session 4): **n66 iOS 16.1 SSHRD built (phone-free) and its A9 boot step written; not booted yet.**
  Kernel: re-ran `kernel-build --through NT6 --package`; all 12 checkpoints cached+verified, and because a
  `capture` now exists the A9 packager wrapped the same IM4P `39b9438f…` (raw NT6 `f920be44…`) with the captured
  device ticket (`ticket_kind: captured-device`). The A9 LZSS record lacked `clean_rebuild_complete`, which
  `reference()` requires; added (same meaning as the A10 `package()`).
  Builder: `build ios16-sshrd` dispatches to `build_ios16_a9` on 0x8000/0x8003 research targets: the phone's
  15.8.8 iBSS/iBEC (verified `stock-sshrd-chain`) + 15.8.8 devicetree (verified stock bundle), the iPad 5 J71s
  16.1 RestoreRamDisk + SSH payload and RestoreTrustCache, the NT6 kernel, the captured SEP byte-for-byte;
  everything but the SEP re-ticketed with device.im4m; kernel IM4P sha256 and decoded raw sha256 re-checked
  after wrapping. No 24 h attestation (phone-free). Built `output/targets/n66ap-20B82/ios16-sshrd/` (ramdisk
  203 MB, kernelcache 21.4 MB, SEP 3.2 MB, devicetree 32 KB); user approved the admin dialog; `check_images`
  passes on the real bundle.
  Boot: the D10 `boot()` sends `-c go` after iBEC unconditionally (wrong for A9, see session 3/4) and needs the
  attestation, so `boot ios16-sshrd` on A9 goes to `boot_ios16_sshrd_a9`: the proven stock-SSHRD sequence
  (now `a9_boot_sequence`, shared) plus `sep.img4` + `rsepfirmware` after the devicetree (D10 order), typed
  `BOOT IOS16 RAMDISK`, ECID must match the bundle, then iproxy + SSH wait. `--plan`/`--port`/`--no-ssh-wait`
  added to `boot`. `--plan` on the real bundle printed all 20 steps, sent nothing. Tests +5. 167 pass.
  **Open question for the first ported boot:** whether 15.8.8 iBEC's `rsepfirmware` with the 15.8.8 SEP is fine
  under the 16.1 kernel on A9 (the iPhone 7 path did the equivalent). If the kernel panics in SEP code, retry
  without the SEP step (`sep=False`) as the one-variable fallback.

- 2026-11-29 (session 4): **MILESTONE: first boot of the ported kernel. iOS 16.1 SSHRD with NT6 boots on the
  6s Plus (N66AP, Samsung A9) and SSH works.** Fresh DFU (IBFL 0x1c, SRTG iBoot-2234.0.0.3.3), ECID matched.
  `boot ios16-sshrd`: pwn/reset, iBSS, iBEC, Recovery, ramdisk (iPad 5 16.1 + SSH), devicetree (phone 15.8.8),
  **SEP + rsepfirmware**, trustcache, kernelcache (NT6), bootx. SSH on the 4th try. Banner:
  `Darwin localhost 22.1.0 ... root:xnu-8792.42.7~1/RELEASE_ARM64_S8000 iPhone8,2`; `sw_vers` iPhone OS 16.1
  (20B82); `hw.machine` iPhone8,2, `hw.model` N66AP, 2 CPUs, 2 GB. `kern.boottime` 22:45:14 UTC, SSH verified
  22:45:20 (6 s later). **Stable: 15 SSH polls over a 5-min soak (about 6 min up in total), boottime constant, no
  panic.** So the static NB/NT patches survive KPP with the monitor running for at least 6 min in the ramdisk
  (first real data point for the KPP plan; a longer full-system run is still the real test).
  Read-only ioreg (copy kept at `work/targets/n66ap-20B82/diagnostics/ioreg-ios16-sshrd-NT6-20261129.txt`,
  git-ignored): **every transplanted driver attached**: AppleD2255PMU + PMURTC (NT1), AppleChestnutDisplayPMU (NT2),
  ApplePinotLCD (NT3), AppleMultitouchN (NT4), AppleSN2400Charger (NT5), AppleCS42L71Audio/Mikey/MikeyBus (NT6),
  plus AppleHDQGasGaugeControl, AppleARMPMUCharger, AppleARMPMUAccessoryPS, 60 AppleARMPMUPowerSensor,
  18 AppleARMPMUTempSensor, AppleSEPManager + AppleSEPARTService.
  **Watch:** battery shows CurrentCapacity/MaxCapacity 100/100, CycleCount 0, ExternalConnected No and
  IsCharging No while on USB (AppleRawCurrentCapacity 95). That looks like placeholder or uninitialised gauge/charger
  state in the ramdisk (no powerd/thermalmonitord). Not charging is the safe direction, but compare with a stock
  15.8.8 SSHRD ioreg before trusting charger behaviour. No live temperatures exposed in the ramdisk; ask the user
  to touch-check the phone during long runs.

- 2026-11-29 (session 4): **Battery/charger comparison, stock 15.8.8 SSHRD vs ported NT6 SSHRD: ported kernel
  does not charge; root cause is the USB device controller driver (missing OTG3).** Booted the stock SSHRD again
  (3rd clean boot, fresh DFU) and took the same read-only `ioreg -l -w0` (copy in `work/.../diagnostics/`).
  - 100/100 capacity and CycleCount 0 are the same on stock, so they're ramdisk placeholders, not a port bug.
  - **AppleARMPMUCharger differs:** stock AdapterDetails = "usb host", FamilyCode 0xE0004000 (USB host), Current
    2100 mA, 10 W, PMUConfiguration 2000, ChargerConfiguration 1400, ExternalConnected/ExternalChargeCapable/
    IsCharging = Yes. NT6 = "usb", FamilyCode 0xE0024000 (PMU generic external), AdapterVoltage 5000 but
    Current 0, 0 W, PMUConfiguration 0, ChargerConfiguration 0, all three = No. AppleRawCurrentCapacity 100 vs 95
    (it drained while the port ran). AppleARMPMUAccessoryPS IOAccessoryTransportType 16 (stock) vs 19 (NT6).
    AppleD2255PMU IOPMUBootErrorStage 48 vs 255 (meaning unknown, note only). AppleSN2400Charger otherwise identical
    (only our NT5-PortSource marker differs).
  - Accessory layer identical in both (AppleTriStarBuiltIn, IOAccessoryUSBPowerSourceDetect, IOAccessoryUSBConnectShim,
    IOAccessoryTRM, AppleS5L8960XUSBArbitrator/USBPhy, AppleUSBDeviceMux). **Only difference on the path: the USB
    device controller.** Stock: AppleNubSynopsysOTG3Device. NT6: AppleNubSynopsysOTGDevice.
  - Raw kernels: the iPad 16.1 base (NT6) has **0** hits for AppleNubSynopsysOTG3Device / AppleSynopsysOTG3Device;
    the phone 15.8.8 kernel has both. So the iPad kernel has no OTG3 driver; NT6 falls back to the older OTG driver,
    which enumerates USB (usbmux/SSH work) but does not report the USB host type/current budget, so the PMU charger
    stays at 0 mA. Fits onejailbreak's "USB problems remaining" on another 6s 16.7.16 kernel boot.
  - **Safety:** not charging is benign, but the port drains the battery. Keep port sessions short until fixed and
    watch the level (AppleRawCurrentCapacity).
  - **Fix options (decide later):** (A) transplant the 15.8.8 AppleSynopsysOTG3 device driver as a new NT stage, the
    same way as NT1-NT6 (run `survey` driver diff first); (B) find how the iPad 5 charges with the OTG driver (its
    devicetree/charger props) and give the phone's DT/charger the same path. A is closer to what has worked.

- 2026-11-29 (session 4): **Correction + root-cause narrowing for "ported kernel does not charge".**
  **Correction:** the earlier note "the iPad 16.1 kernel lacks the OTG3 USB driver" is wrong. Both kernels ship
  `com.apple.driver.AppleSynopsysOTGDevice`; 15.8.8 has two classes (AppleNubSynopsysOTG3Device on
  `usb-device,t7000` probe 10000, plus a legacy OTG2 class on `usb-device,s5l8900x`), and 16.1 has one,
  AppleNubSynopsysOTGDevice, on the **same `usb-device,t7000`, probe 10000**: the OTG3 class was renamed, not
  removed (the string search only looked for the old name). The controller nub state is identical (DeviceState 4
  configured, high speed, configuration 1). Transplanting the 15.8.8 OTG driver (option A as first stated) is
  therefore not the fix and is dropped.
  **Where it actually breaks:** on the power-source path. AppleTriStarBuiltIn `IOAccessoryUSBCurrentLimit` 2100
  (stock) vs 0 (NT6). AppleARMPMUAccessoryPS "Power Source Items": stock has 6 contributors, NT6 has 5; the missing
  one is `IOAccessoryPowerSourceItemUSBHost` (owner IOAccessoryUSBConnectShim, "usb host", 2100 mA, family
  0xE0004000). On NT6 the USB2 port transport (IOPortTransportStateUSB2) reports DriverStatus "Not Ready" (stock:
  "Not Monitored"), and the 16.1 accessory stack adds UserAuthorizationStatus/AuthorizationRequired/ConnectionUUID
  (authorization "Not Required", so that is not the block). All the strings and classes involved (setDriverStatus,
  IOAccessoryPowerSourceItemUSBHost, IOPortTransportStateUSB2) exist in both kernels.
  **Devicetree diff (phone 15.8.8 vs iPad 5 16.1, decoded with a scratch parser):** `usb-device` is identical apart
  from IDs/strings, plus the iPad's `ncm-interrupt-ep-disabled`. The `tristar` node: the iPad has
  `function-power_supply_change` = <phandle 0x85 = /device-tree/charger (charger,k48), 'pmuI', 0>; **the phone has
  none** (its charger node is /device-tree/charger, charger,n88, phandle 0x96). The phone instead carries the
  acc-ld-thres-* liquid-detection thresholds (irrelevant here). Both kernels reference "power_supply_change".
  **Hypothesis H-PSC:** 16.1's accessory stack needs the TriStar→charger power-supply-change hook to finish the
  USB-host evaluation. One-variable test: phone DT + exactly `tristar/function-power_supply_change =
  <0x96, 'pmuI', 0>`, everything else unchanged. Consistent with yigitzra1n's hybrid DT (iPad props merged where
  the phone lacks them), whose charging claim is unverified. Safety: it only notifies the charger; current limits
  stay with the same drivers. Ramdisk caveat: no accessoryd/powerd run in the SSHRD, so a userland dependency
  can't be ruled out yet.

- 2026-11-29 (session 4): **DT1 boot test: negative. Static trace of the 16.1 USB-host power item (in progress).**
  DT1 bundle (only devicetree.img4 differs from the NT6 bundle; built tree byte-identical to the verified
  patched tree) booted clean on a fresh DFU, SSH up, xnu-8792. Charging unchanged: 5 power-source items, no
  `IOAccessoryPowerSourceItemUSBHost`, USB2 transport "Not Ready", IOAccessoryUSBCurrentLimit 0, IsCharging No.
  H-PSC alone is falsified; DT1 is kept in devicetree-patches.json with `enabled: false` and its result.
  The builder gained `--replace` (old bundle renamed `ios16-sshrd.prev-N`, never deleted) and reuses that bundle's
  verified ramdisk when the ticket matches (no second admin dialog). The NT6 baseline is `ios16-sshrd.prev-1`.
  Also ruled out: `/device-tree/dock` (phone 0x95 vs iPad 0x84) matches apart from PMU phandles/pin args; the
  phone even has an extra `function-vbus_voltage`.
  **Static trace (NT6 raw, capstone + repo KC parser; Hopper via REA timed out on the 60 MB kernel):**
  - All strings involved belong to com.apple.iokit.IOAccessoryManager in both kernels.
  - `IOPortTransportState::setDriverStatus` (0xfffffff005e8014c) logs via a table: 0 Not Monitored, 1 Not
    Ready, 2 Ready. Only 3 direct callers, all `start()` methods passing 1; no stored pointers, no
    register-materialised refs; the only writer of the field (+0xdc) is setDriverStatus. So nothing in the
    kernel sets "Ready", and "Not Ready" is probably not the gate (on 16.1 it may always read Not Ready without
    userland).
  - The USB-host item is created via the factory at 0xfffffff005e677ac, called from 3 places:
    0xfffffff005e77b64 (charge-through remap), 0xfffffff005ebb1b0 (the shim's connect/event handler starting
    0xfffffff005ebafa8) and 0xfffffff005ebb8c8 (publishResourcesGated). In the handler the item is only made if
    (a) helper 0xfffffff005ed9a30 finds the port's "type 0x13 (19)" object and casts it to class 0xaad4b8, and
    (b) helper 0xfffffff005ed9a8c reads a non-zero byte at +0x90 and a current at +0x98 from it (action
    0xfffffff005ed9b08). Those fields are written by `setPowerStatusGated` (0xfffffff005ed9db0), reached via
    runAction from public setters 0xfffffff005ed9bc4/c24/c94/d40; pointers to them sit in AppleARMPMU and
    AppleSMC __DATA_CONST. Type 19 matches AppleARMPMUAccessoryPS's IOAccessoryTransportType on NT6, so the
    object is the PMU accessory power source, not the USB transport, and NT6's AccessoryPS already shows
    "power status"=Yes. **So the gate isn't settled yet**; the event type argument (w24) and the earlier
    provider-type check at 0xfffffff005ebafcc are the next things to resolve.
  - Helpers committed under `tools/research/` (read-only). Caveat: the ADRP scanner's register tracking is
    naive and gives false positives for LDR-based refs.

- 2026-11-29 (session 4): **Full-system prep, phone-free part done (user chose to park charging).** Nothing written
  to the phone.
  - Fixed: install media was written/read at root `work/install-media` for every target while clean.py used the
    per-target folder; now `media_folder(project)` = `project.work/install-media` everywhere (same path for the
    default iPhone 7 target). 172 tests pass.
  - Disk: the Mac had 9.1 GiB free (needs >= 8 GiB plus outputs). With the user's OK, deleted two regenerable folders
    from the paused iPhone 7 clone `~/Developer/Plusra1n` (upstream main, clean): `work/extracted` (13.05 GiB) and
    `work/install-media` (5.42 GiB), after checking they held no SHSH blobs/tickets (none found) and nothing was
    mounted. Kept its `work/devices` (captured iPhone 7 tickets), `inputs/ipsw`, `state.json`. Note: that clone's
    state still records `install-media`; re-run `prepare-install` there if the iPhone 7 work resumes.
  - `prepare-install` for n66: rootfs patches already current (verify_patches: build 20B82, firmware-derived,
    23 components, 2 variants); built `work/targets/n66ap-20B82/install-media/`: root.dmg 4.48 GiB
    (sha256 c19270ae…), cryptex-system.tar.gz 0.94 GiB (b7c598a5…), cryptex-app.tar.gz (76e7d900…), all from the
    iPad 5 J71s 16.1 20B82 IPSW; verify_media passes.
  - **Not done (writes storage, needs explicit user OK):** `install` (rootfs, Cryptex, patches, Preboot) from the
    16.1 SSHRD. **Before that, audit install.py for iPhone 7 assumptions** (volume names/numbers such as
    `rd=disk1s8` in n66 `system_boot_args`, copied from D10, vs. the A9 15.8.8 layout seen today: disk0s1s1 System,
    s2 Data, s3, s6 Preboot; hw.machine check; Preboot layout with the 40-hex SHA-1 boot directory), then the A9
    full-system boot bundle (`build ios16` is still D10-only).

- 2026-11-29 (session 4): **install.py audit for n66 + free-space preflight. Result: 16.1 does not fit yet (5.46 GiB
  free, about 9.4 GiB needed).** Nothing written to the phone's storage.
  - Layout: install.py hard-codes the iPhone 7 container (disk0s1 shown as disk1, exactly seven volumes
    disk1s1-s7 with roles [1,64,256,128,320,16,192]; creates disk1s8; `apfs_invert -s 8`). Read from the NT6 16.1
    ramdisk ioreg: **the 6s Plus under the 16.1 kernel has exactly that layout** (System, Data, xART, Baseband Data,
    Hardware, Preboot, Update; same roles). Under the stock 15.8.8 kernel the same volumes are named disk0s1s1-s7.
    So the guard passes legitimately and `rd=disk1s8` in the n66 profile is correct. The phone is **16 GB**
    (disk0 16,000,000,000 B; container 15,999,954,944 B).
  - **Gap fixed:** install never checked free space. The rootfs step uploads root.dmg (4.48 GiB) into the new
    volume, inverts it, then unpacks the SystemOS Cryptex (2.94 GiB). Added `require_install_space` before any
    confirmation: need = root.dmg + unpacked Cryptex files + 2 GiB margin (about 9.43 GiB here); refuses with
    nothing changed if short. (Skipped only when old extra volumes are deleted first, since their space is then
    reclaimed.) Measures the container via a mounted container volume, or mounts Preboot read-only at /mnt6,
    measures, unmounts.
  - The 16.1 SSHRD has **no df** (also no sort/uniq/tr/uptime; its `stat` is BSD and has no filesystem mode). Added
    `tools/statfs/plusra1n-statfs.c` (statfs(2), prints available bytes); `build_ramdisk` now compiles it with the
    iOS SDK (`xcrun --sdk iphoneos clang -arch arm64`), signs it with `ldid -S` (host needs Homebrew ldid), and
    installs it at /usr/local/bin/plusra1n-statfs. The preflight prefers it, else df, else refuses. Existing bundles
    predate it, so the next ramdisk rebuild picks it up.
  - **Measured on the phone** (DT1 16.1 SSHRD still up; RAM tmpfs at /mnt9 for the helper, Preboot mounted
    `-o ro`, then both unmounted; mount table back to `/` + devfs): helper self-test on `/` OK; **container
    available 5,867,249,664 B = 5.46 GiB**, 3,898,559 x 4 KiB blocks.
  - **So the install can't proceed as is: about 4 GiB short.** Options for the user: free about 4+ GiB on stock
    15.8.8 (delete apps/media), or erase the stock data (restore; wipes the current setup). 174 tests pass.

- 2026-11-29 (session 4): **Charging: kernel log captured on the 16.1 kernel (unplug/replug).** The user resumed
  charging before the erase-restore. Built `tools/statfs/plusra1n-dmesg.c` (`proc_kmsgbuf()`, declared by hand since
  the iOS SDK headers lack it; plain `kern.msgbuf` sysctl only returns the size 16384). Ran it from a RAM tmpfs on
  the DT1 16.1 SSHRD. The 16 KiB ring was full of CoreAnalyticsHub nag spam (2/s), so the boot messages were gone;
  the user unplugged and replugged the cable and a watcher grabbed the log 8 s after reconnect (saved in
  `work/.../diagnostics/msgbuf-replug-16.1-DT1-20261129.txt`). Both helpers are now built into every SSH ramdisk.
  The 16.1 stack narrates the whole decision:
  - `IOAccessoryUSBConnectShim: AppleUSBCableType USBHost`; `publishResourcesGated(): _restrictedMode: NO`.
  - `IOAccessoryTRM::_isSupervisedAccessoryAttached(): usbConnectType: 2, usbPower: YES` → `[Unrestricted] -
    Allowing All Accessories`; USB Restricted Mode NO; transport auth not required.
  - `Port-Lightning::getVBUSDetect: VBUS=5099mV`, later `VBUS=2125mV` (during the power handshake: "Set
    InflowDisable for Power Handshake" ... "Clear InflowDisable, Power Handshake completed").
  - `IOAccessoryDock9Pin::handleIDBusCommandForMagicPullDown: !supportsHvc`;
    `runVoltageDetectStateMachineGated: tristar: ~~~ disabled, _voltageDetectionEnabled 0`.
  - `IOAccessoryPowerSource::setPowerStatusGated(): id:0x100000387, newPowerStatus 1 ...` then **`Debouncing power
    status.`** After that, no USB-host item appears (power sources stay at 5, current 0).
  So the shim knows it's on a USB host and the power source gets power status 1, but it takes the debounce path
  (value parked at +0xd0/+0xc8, applied later by the timer at 0xfffffff005ed9768). Next: the same replug capture on
  the stock 15.8.8 SSHRD (which charges), diffed line by line, to find the first divergence.

- 2026-11-29 (session 4): **Charging root cause found: our own NB4 patch disconnected the USB charger-current hook.
  Fix built (4 bytes), not yet boot-tested.**
  - Stock 15.8.8 replug log (same unplug/replug capture on the stock SSHRD, saved in diagnostics/) vs the 16.1 one:
    both debounce the power status (so that was not it). Lines **only on stock**: `IOAccessoryUSBConnectShim:
    chargerFunction: ilim=100mA type=0` and later `ilim=2100mA`. Stock also logs `AppleUSBCableDetect 1` / `USB Power
    (VBUS) Present: 1, CON_DET: 1`, but that is just the shim re-publishing a value that flipped on replug; on 16.1
    the port already shows IOAccessoryUSBPower=Yes and IOAccessoryDetect=Yes (publishResourcesGated skips unchanged
    values), so it is not the gap. (Side trail: AppleD2255PMU imports AppleUSBCableDetect too, but only reads it in
    _shutdownGated; the shim is the producer.)
  - `function-usb_500_100` (the usb-device devicetree hook -> /device-tree/dock 'CHRG', present in BOTH the N66 15.8.8
    and the iPad 5 16.1 trees) is used by AppleSynopsysOTGDevice at start (16.1: 0xfffffff0064442c8). There the NT6
    kernel has `mov x0, x20 ; mov x0, #0 ; str x0, [x19,#0x420] ; cbz x0, skip`: the function lookup is replaced by
    NULL, so the OTG driver never gets the charger-current function and the shim's chargerFunction never runs (no
    ilim, IOAccessoryUSBCurrentLimit 0, 0 mA). Apple's iPad 16.1 kernel and NB1-NB3 have `bl 0xfffffff0064560d8`;
    **NB4 (upstream G, "dock_bypass_red") introduces it.** Its stated premise, "N66 usb-device has no CHRG function
    either", is wrong: N66 has it. The iPhone 7 needed the absent path; the 6s Plus does not.
  - Fix: base stages accept `options`; stage G `keep_chrg_lookup` keeps the context check but skips that one edit
    (red log labels unchanged). n66ap NB4 (and n66map, which must share the recipe byte-for-byte; confirm against its
    own devicetree in the n66map pass) set it. iPhone 7 recipe has no options and is unchanged.
  - **Cache bug fixed:** research kernel checkpoints were keyed on the stage input only, so the first rebuild silently
    reused the old NB4. Now a research checkpoint is reused only if its input AND its build recipe (`recipe_of`:
    id/name/role/base/engine/options/donor/slot/markers/bindings/...; doc fields like purpose ignored) match;
    otherwise it is renamed `<stage>.stale-N` (never deleted) and rebuilt, and later stages rebuild because their
    input changed. Pinned stages keep strict checks.
  - Rebuilt: NB4 13c955c3..., NB5 288aae6d..., NB6 f61ce80d..., NT1 274dd472..., NT2 28df495a..., NT3 75cf98c6...,
    NT4 1f04ad77..., NT5 3541c4c6..., **NT6 73ae36b6...** (was f920be44...); IM4P ff3438c7..., captured ticket.
    Byte check: new vs old NB4 and new vs old NT6 differ in exactly 4 bytes (file offset 28017364), now
    `bl 0xfffffff0064560d8`; all 12 red strings intact.
  - Bundle: `build ios16-sshrd --replace` (DT1 disabled, ramdisk reused): `output/.../ios16-sshrd` differs from the NT6
    bundle that booted (`ios16-sshrd.prev-1`) **only in kernelcache.img4**. DT1 bundle kept as `ios16-sshrd.prev-2`.
  - **Next (phone):** boot it, check SSH and stability, then `IOAccessoryUSBCurrentLimit`, the USB-host power item,
    `chargerFunction` in the log (plusra1n-dmesg via tmpfs), IsCharging, and temperature. Risk to watch: if the dock
    CHRG provider never registers, the lookup might wait during boot; this is RAM-only, so a hang is recoverable.
    177 tests pass.

- 2026-11-30 (session 4): **CHARGING WORKS on the ported 16.1 kernel (NB4 keep_chrg_lookup), boot-tested.** Fresh
  DFU, `boot ios16-sshrd` (bundle differs from the NT6 one only in the 4-byte kernel fix): booted, no stall, SSH up
  (xnu-8792 S8000). Boot log (plusra1n-dmesg via tmpfs): `IOAccessoryUSBConnectShim: chargerFunction: ilim=0mA` →
  `100mA` → `2100mA`, the same sequence as stock. ioreg: IsCharging Yes, ExternalConnected Yes, ExternalChargeCapable
  Yes, IOAccessoryUSBCurrentLimit 2100, AdapterDetails "usb host" 2100 mA 10 W (FamilyCode 0xE0004000),
  Power Source Items 6 incl. IOAccessoryPowerSourceItemUSBHost, identical to stock. ChargerConfiguration read 1420
  (stock snapshot 1400) for the first ~2 min, then 0, while IsCharging stayed Yes and the raw capacity went
  98 → 99 → 100 over the next 10 min, so it keeps charging; ChargerConfiguration is a PMU setting, not an on/off flag
  (not interpreted further). Stable about 15 min on one boot (kern.boottime constant across ~25 polls), so KPP is
  still quiet with the 4-byte change. Temperature not checked by touch this time (user away); no thermal readout in
  the ramdisk. Copies in diagnostics/. **The charging gap is closed**; NB4's premise for N66 is corrected.

- 2026-11-30 (session 4): **Finding: a software `reboot` from the 16.1 SSHRD does not come back.** To start the
  approved erase-restore hands-free, scheduled `/sbin/reboot` over SSH from the NT6+charging-fix 16.1 ramdisk
  (after unmounting the tmpfs; nothing else mounted). The ramdisk's usbmux identity disappeared within seconds, then
  for 6+ minutes **no Apple USB device at all** (no usbmux/lockdown, no irecovery Recovery/DFU, nothing in
  `ioreg -p IOUSB`). So the ported kernel's restart path either powered the phone off or hung it, rather than
  restarting into stock 15.8.8. Until now every exit from a ported ramdisk was the user's Side+Home force restart, so
  this path was untested. Likely suspects (unverified): the restart goes through the PMU (our NT1 AppleD2255PMU
  transplant and/or the iPad AppleARMPMU) and a 15.8.8 vs 16.1 difference in the restart/shutdown request; compare
  with a stock-SSHRD software reboot. Recovery: Side+Home force restart (user away; waiting). Restore not started.
  Until fixed, leave ported ramdisks with a force restart, not `reboot`; the install flow's `offer_reboot` must not
  be relied on for n66.

- 2026-11-30 (session 4): **A9 full-system boot path written (phone-free); install audit finished.**
  - Install audit beyond rootfs: `verify_ramdisk` (shared gate) checks sw_vers 16.1/20B82 (the 16.1 SSHRD), a
    ramdisk root, the ECID from IODeviceTree `chosen`, and hw.machine iPhone8,2, all fine for n66; it keeps the
    24 h install attestation (right for steps that write storage). Cryptex extract is to /mnt8; Preboot step uses
    disk1s6 and the ticket-matched firmware dir (40-hex SHA-1 name now accepted); `finalize` mounts the stock System
    (disk1s1) rw and renames the stock iOS 15 kernelcache in System and Preboot to .bak, deliberately so stock iOS 15
    can't boot against migrated Data (System is sealed; breaking it is intended). No further D10 assumption found.
  - `build ios16` on A9 → `build_system_a9`: the verified 16.1 SSHRD bundle without the ramdisk; iBEC re-patched with
    `system_boot_args` (rd=disk1s8). The decrypted 15.8.8 iBEC is located by the plaintext hash in the
    stock-sshrd-chain receipt (`retained_stock_ibec`), and must first reproduce the SSHRD iBEC byte-for-byte with the
    ramdisk args. `--replace` keeps an old bundle as `ios16.prev-N`. Built `output/.../ios16`: identical to the
    charging-fix SSHRD bundle except iBEC (iBSS, devicetree, trustcache, SEP, kernelcache byte-identical).
  - `boot ios16` on A9 → `boot_ios16_a9`: proven A9 sequence without the ramdisk, iPhone 7 ios16 order (devicetree,
    trustcache firmware, SEP rsepfirmware, kernel bootx), typed `BOOT IOS16`, requires install-finalize for the
    current installation, ECID check. `--plan` on the real bundle lists 16 steps, sends nothing. Tests +3; 180 pass.
  - These bundles use today's captured ticket; after the planned erase-restore they must be rebuilt after a new
    `capture` (new ApTicket and Preboot hash).

- 2026-11-30 (session 4): **n66map CHRG check + reboot-failure analysis (phone-free).**
  - n66map: decoded DeviceTree.n66map from the 15.8.8 IPSW: usb-device `function-usb_500_100` =
    <0x95 /device-tree/dock, 'CHRG'>, identical to n66ap (only `phy-interface` differs). Mirroring NB4
    `keep_chrg_lookup` to n66map is correct; that open item is closed.
  - Reboot suspect: NB1 (upstream D) edit at 0xfffffff006c5a8a8 in AppleARMWatchdogTimer. The original code is
    `getProperty("no-pmu") ? skip : waitForMatching("IOPMU") → store at +0x130, read "info-has_phra" → +0x138`; NB1
    forces the skip (the iPhone 7 port had no bound PMU then). On n66 a PMU is bound (NT1 AppleD2255PMU, `pmu,d2255`),
    so the watchdog never learns about it. Plausible cause for "software reboot leaves the phone off USB" (restart
    or reset may depend on the PMU link), **not proven**. NB1's second watchdog edit forces the `wdt=-1` path, which
    our boot args request anyway. The DT restart core (/arm-io/wdt functions, /defaults panic-reset-type) is the same
    on phone and iPad.
  - Prepared, **not enabled**: stage D option `keep_pmu_lookup` (skips only that edit, keeps a context check). Next
    with the phone: (1) baseline: software `reboot` from the *stock* 15.8.8 SSHRD; (2) if that returns to iOS, build
    a one-variable kernel with NB1 `keep_pmu_lookup` and test boot + reboot. Risk: waitForMatching("IOPMU") could
    stall boot if the transplanted D2255 doesn't match as IOPMU; RAM-only, so recoverable. 181 tests pass.

### NT7 analyzer #3 and the real AppleEmbeddedAudio layout change (2026-11-30, session 4)

`tools/research/nt7_access.py` (Capstone dataflow; read-only). Per path it tracks registers holding `this`
and `this`'s vtable; any instruction that writes a register clears it (regs_access); follows branches, BL into
the kext when `this` is in x0, address-taken kext functions (actions; owner in x0), `this + reg`, `madd` with
`this` as addend, and qualified super-calls (`ldr xN, [GOT]` → a known parent vtable, then `ldr [xN, #slot]`).
It discovers every vtable-shaped table in the kext's __DATA_CONST (two zero words + code pointers), which adds
the metaclass vtables (14 slots) and classes the profile lacks. Bugs found on the way: Capstone 5 reports branch
targets as **signed** 64-bit values (every kernel-address comparison failed until masked); and a GOT super-call
marker was dropped in the same instruction that set it.
**Validation against the 1007 reviewed CS42L71 immediates (cs42l71-abi.json):** 124 → 663 → 698 → 812 →
**841 covered**. Remaining: 15 class-size constants (`mov w3, #size` before the OSMetaClass ctor; separate rule),
and code reached only as methods of *other* classes called on member objects (`ldr x0, [this, #0x4e8]; bl
fn`), plus member-object virtual calls (`ldr x0, [this, #0xc08]; ldr x8, [x0]; ldr x8, [x8, #off]`). Those need
member types, which the 7-class codec has and the **one-class** CS35L19 driver doesn't.
**Rules from the codec's main class (AppleCS42L71Audio, AppleEmbeddedAudio family), 410 field + 375 virtual
accesses, no conflicts:** fields ≥ 408 → +8 (144 unchanged); vtable slots ≤ 175 unchanged, 188–279 → +3,
346–360 → +1, i.e. MC1's slot map (s<180 same; 180–330 +3; 331–332 removed; ≥333 +1).
**AppleEmbeddedAudio root, 15.8.8 vs 16.1, 72 shape-identical method pairs (slot-mapped), no conflicts:**
offsets ≤ 168 unchanged; **176 never seen (an 8-byte field removed in 16.1)**; **184–344 → −8**; 352–432 → +8.
Net −8 + 16 = +8 (440 → 448). **This corrects the earlier note above** ("no field-offset change in the root ...
the 8 bytes come after them"): the root's tail did move, down by 8, and 16 new bytes sit between 344 and 352.
So the family field map is: `<176 same; 176 removed; 184..344 −8; ≥352 +8` (subclass fields included).

### NT7 (CS35L19) first full pass: 303 ABI rewrites + 181/188 bindings, cross-validated (2026-11-30, session 4)

**Accesses** (`tools/research/nt7_access.py` on com.apple.driver.AppleCS35L19Amp, 15.8.8 N66 donor): one class
vtable (360 slots) + its metaclass vtable (14); 52 methods from the vtable, plus 6 reviewed extra `this` entry
points (`NT7_EXTRA_THIS_SEEDS`: C++ constructors 0x…e8038/e8078/e81c8/e822c and two unreferenced methods
0x…e90b0/e9514). Constructors are recognised by `str <own vtable+16>, [xN]` (Apple ARM64 ctors return `this`).
332 accesses: 177 field + 5 field-pair (ctor `stp`) + 150 virtual (8 GOT super-calls).
- Every AppleEmbeddedAudio-family vtable in the parent kext grows by exactly +1 slot 15.8.8 → 16.1, others are
  unchanged, so the root slot map applies to the I2C parents too.
- Applying `fields: <176 same, 176 removed, 184..344 −8, ≥352 +8` and `slots: <180 same, 180..330 +3, 331–332
  removed, ≥333 +1`: fields 170 +8 / 2 same; virtuals 89 +1 / 37 +3 / 15 same; super-calls 2 +1 / 5 +3 / 1 same
  (pre-ctor-seed count: **303 rewrites**), **0 hits on the removed field or slots**. Plus the class size constant
  `mov w3, #0x278` (632) in both metaclass ctors (0x…e8000, 0x…e8110) → 640.
- Bounding misses: field-looking accesses ≥ 352 not recorded went 190 → 17 (address arithmetic excluded) → 6, all
  explained: 4 are `[xN, #0x240]` loads of a CS35L19 __DATA global (not fields), 1 is slot 169 on another object
  (unchanged band), and **1 needs a type check**: `ldr x8, [x8, #0x5e8]` (slot 189) at 0x…e964c on the object
  returned by AppleEmbeddedAudio 0x…60a8e1c = `OSDynamicCast(AppleSecondaryAudioFunction, this->[0xe8]->getObject(sym))`.
  AppleSecondaryAudioFunction is outside the EA family; every non-family vtable in that kext has the same slot
  count in 16.1, so slot 189 is presumably unchanged. **Verify by hand.**
**Bindings** (188 distinct private targets, 180 in AppleEmbeddedAudio code): resolved **181**: 139 where the
vtable-slot route (15.8.8 EA vtable entry at slot s → 16.1 entry at slot_map(s)) and `tools/chain_map.py` agree
(**0 disagreements**), 23 by the vtable route only (most of the old "28 with no counterpart"), 19 by chain_map only.
Independent check: **130 resolved targets also appear in the codec's reviewed bindings, all 130 identical.**
**7 unresolved:** 0x…60b6f10 (= the codec profile's `decoder`; reviewed 16.1 binding 0x…5e3b498, special
handling in kernel_microphone), 0x…6e5a568 (EA __DATA_CONST), and 5 code targets with no counterpart:
0x…60aded4, 0x…60b7cbc, 0x…60adeb4, 0x…60a8424 (AppleEmbeddedAudio), 0x…5def5c8 (AppleIISController).
Working files: `work/targets/n66ap-20B82/research-nt7/`.

### NT7 bindings complete (188/188 designed) and the build design (2026-11-30, session 4)

The 7 bindings left by the automatic pass, each with its proof:
- 0x…60aded4 → **IOService::~IOService (`__ZN9IOServiceD2Ev`, 16.1 0xfffffff00779b254)**: a chain of empty
  destructor thunks `b → b → b → stub → IOService D2`; binding to the terminal export is exactly equivalent.
- 0x…60adeb4 → **0xfffffff005e32440**: the AppleCSI2CMultipleAudio base constructor, identified by the vtable it
  installs (15.8.8 0x…6e5a568+16 ↔ 16.1 0x…6dd8870+16; tables matched by order, 50 per kernel).
- 0x…6e5a568 (data) → **0xfffffff006dd8870**: that class vtable (359 → 360 slots), by table order.
- 0x…60b7cbc → **0xfffffff005e3c27c**: the only 16.1 match of its 4-instruction body (`[x0,#8] != 0`).
- 0x…5def5c8 (AppleIISController) → **0xfffffff005ced5c8**: same shape, loads the mapped metaclass
  (0x…79cc3b8 → 0x…7a7dcb8), same in-kext offset 0x35c8 (its sibling at 0x3618 pairs with 0x3618).
- 0x…60b6f10 (the CS codec config decoder, the same function MC1/NT6 clones): **clone the 15.8.8 decoder** into
  the slot (kernel_microphone's routine: 1592 B, strings into a pool via `adr`, calls rebound by export name or
  decoder_private 0x…5e04468 → 0x…5d02468), because 16.1's decoder dropped cases.
- 0x…60a8424 (pure clamp-and-divide helper, 14 instructions, no PC-relative code): **no copy anywhere in the 16.1
  kernel** → clone its bytes into the slot.
Shape-matcher lesson: mask the `add`/`ldr` page offset paired with an `adrp`, not only the `adrp`.
**Super-calls**: all 8 target the direct parent vtable 0x…6e5a568 (EA family, 359 → 360), so the slot map holds.
**Precision on the codec main class**: 736 predicted rewrites match the reviewed value; the only discrepancies were
cross-family super-calls (IOMikeyBusController/HID, which don't take the EA slot map), so rules are per family.
**Build design for NT7** (engine to write; mirrors kernel_microphone): slot AppleCS42L81Audio (no dependents;
capacity TEXT 5176 / TEXT_EXEC 37304 / DATA 504 / DATA_CONST 19824 vs donor 2368 / 16900+clones / 272 / 3592).
(1) kernel_transplant.apply with the 188 private bindings; (2) `donor_word_patches` for every field/virtual
immediate (ldr/str/add imm12, stp imm7 in ctors) and `mov w3, #0x278 → #0x280` in both metaclass ctors;
(3) rebuild the class vtable from the 16.1 parent table (0x…6dd8870, 360) with the donor's overrides at
slot_map(i): 361 slots, grown **in place** (the word after the 360-slot table is zero padding before the
metaclass header); (4) rebuild the `__kalloc_type` signature `site.AppleCS35L19Amp` (79 words today) as the 16.1
parent's 60-word prefix + the 20-word own suffix = 80; (5) clones (decoder, math) at the end of the slot's
TEXT_EXEC with their bindings pointing at them; (6) review the one slot-189 call on AppleSecondaryAudioFunction.
Not built yet; nothing about NT7 has run on the phone.
- 2026-11-30 (session 4): **NT7 (CS35L19 speaker amp + Taptic) built and verified phone-free.** New engine
  `src/plusra1n/kernel_amp.py` (stage engine `cs35l19-amp`; NT7 marked ported for both boards, shared recipe).
  `kernel-build --through NT7`: all kernel_transplant checks pass (changes only inside the slot allocation and
  prelink; other drivers untouched; KASLR offsets consistent; each patch applied over its exact old word); output
  raw **59cc575b13902940...**, deterministic across rebuilds. Two build fixes on the way: the decoder-clone size
  probe needs a realistic address (BL range), and NT7 had to be added to the chain's prelink-change whitelist.
  Independent check of the built kernel: AppleCS35L19Amp in prelink (personality `audio-control,cs35l19`),
  AppleCS42L81Audio gone; 315/315 patches present; vtable 361 slots, 0 empty, 312 equal to the native 16.1 parent,
  49 into CS35L19 code (48 overrides at mapped slots + its own slot 360), slots 180–182 from the parent;
  kalloc_type element size 640 with an 80-word signature in the slot's __TEXT; both clones decode (decoder
  prologue; math helper byte-identical). The phone DT has two matching nodes: i2c1/audio-speaker (0x40) and
  i2c1/audio-actuator (0x41), both `compatible = audio-control,cs35l19`. `tests/test_nt7_amp.py` (+5). 187 pass.
  **Not boot-tested.** Next with the phone: boot a 16.1 SSHRD with NT7 (one variable vs the charging-fix NT6
  kernel), check AppleCS35L19Amp attaches to both nodes and the kernel stays up; audio playback needs the full
  system (ramdisk has no audio stack). Open review item: the slot-189 call on AppleSecondaryAudioFunction.
- 2026-11-30 (session 4): **NT7 test bundles prepared.** `kernel-build --through NT7 --package` (IM4P
  99e2cceba1d09b79..., captured ticket); `build ios16-sshrd --replace` and `build ios16 --replace`. Bundle map
  (output/targets/n66ap-20B82/): `ios16-sshrd` = **NT7** (raw 59cc575b..., untested); `ios16-sshrd.prev-3` =
  **charging-fix NT6 (raw 73ae36b6..., the known-good one: boots, charges)**; `ios16-sshrd.prev-2` = DT1 test;
  `ios16-sshrd.prev-1` = original NT6 (no charging). `ios16` = full-system NT7; `ios16.prev-1` = full-system
  charging-fix NT6. The NT7 SSHRD differs from prev-3 only in kernelcache.img4. To fall back: rename prev-3 back
  and re-record the stage, or rebuild through NT6. Builder messages now print the kernel hash instead of "NT6".
- 2026-11-30 (session 4): **NT7 review item resolved; checkpoint cache keyed on bindings content.**
  The slot-189 call (0x…e964c) and the slot-169 call (0x…e966c) are made on the object returned by the
  AppleEmbeddedAudio secondary-function helper (0x…60a8e1c: `OSDynamicCast(AppleSecondaryAudioFunction,
  [this+0xe8]->getObject(sym))`, then tail-call 0x…60be504 = `[[obj+0x48]+0x238]`). My earlier reasoning was wrong
  (AppleSecondaryAudioFunction has only 17 slots; the callee is the object it points to; the 16.1 getter reads
  `+0x240`, so `[obj+0x48]` is an EA-family device, and its member at 568 is not CS35L19's own timer). **Proof
  that the calls stay at slots 189/169:** Apple's native 16.1 AppleCS35L26Amp (iPhone 8 16.1 kernel) calls the
  same helper's result with `ldr x8, [x8, #0x5e8]` (189) and `#0x548` (169), even followed by the same
  `lsr w8, w0, #3`. The profile leaves both unpatched, which is correct. Derivation tool and profile updated
  (review text only; patches/bindings byte-identical).
  Cache: a stage's recipe named its bindings profile only by filename, so editing e.g. cs35l19-abi.json could
  reuse a stale checkpoint. Receipts now record `bindings_sha256` (annotated names like "d2255-bindings.json
  (tools/…)" use the first word) and a mismatch rebuilds. First run rebuilt NT1/NT5/NT6/NT7; all four outputs
  byte-identical (NT1 274dd472…, NT5 3541c4c6…, NT6 73ae36b6…, NT7 59cc575b…). Note: rebuilt-aside checkpoints
  accumulate as `<stage>.stale-N` folders (~60 MB each); safe to delete when space matters.
- 2026-11-30 (session 4): **Reboot baseline: a software reboot from the *stock* 15.8.8 SSHRD also leaves the phone
  off USB.** Fresh DFU, `boot-stock-sshrd` (xnu-8020, SSH up), then the same scheduled `/sbin/reboot`: no Apple USB
  device in any mode for 8+ minutes. So the failure is **not** the ported kernel and not NB1's no-PMU watchdog edit
  (the `keep_pmu_lookup` experiment is no longer the lead). Common factor: both ramdisks boot with `wdt=-1` (watchdog
  disabled), and a software restart on Apple SoCs is usually carried out by the watchdog; also both are checkm8 boots
  with `panic-wait-forever=1`. Next test (one variable): stock SSHRD with `wdt=-1` removed from the boot args, then
  reboot. Until then: leave every ramdisk with a force restart.
- 2026-11-30 (session 4): **Reboot experiment prepared (one variable: watchdog on).** `boot-stock-sshrd --keep-watchdog`
  boots the same stock SSHRD with an iBEC re-patched from the retained 15.8.8 plaintext with `wdt=-1` removed (boot
  args otherwise identical; iBSS byte-identical). Kept in `output/.../stock-sshrd-chain-watchdog/`, the normal chain is
  untouched. Test: boot it, then the same scheduled `/sbin/reboot`, and watch USB for normal iOS.
- 2026-11-30 (session 4): **Reboot experiment result: the watchdog is not the cause.** Fresh DFU, `boot-stock-sshrd
  --keep-watchdog` (no `wdt=-1`; SSH up, xnu-8020), scheduled `/sbin/reboot` at 20:42:41: no Apple USB device in any
  mode after 5+ min, same as with `wdt=-1`. Remaining common factors: checkm8 boot itself, `panic-wait-forever=1`
  (a panic during shutdown would sit on screen forever), and what the screen shows after the reboot (asked the user).
- 2026-11-30 (session 4): **CORRECTION: the software reboot works. The "off USB" result was wrong.** After the
  `--keep-watchdog` reboot the screen was black; one Home press showed **stock iOS 15.8.8 at the lock screen**. The Mac
  saw nothing because iOS keeps Lightning charge-only after a restart until the first unlock (USB Restricted Mode).
  After unlocking: `idevice_id` lists it, ProductVersion 15.8.8, ECID 0x1234567890ab, battery 84 %. So the three
  earlier "reboot left the phone off USB" entries (ported 16.1 SSHRD, stock SSHRD, stock with watchdog) were most
  likely all successful reboots into a locked, asleep phone, and NB1's watchdog edit and `wdt=-1` are **cleared**.
  Still unproven for the ported kernel specifically (that run wasn't checked with an unlock). Lesson: after a
  reboot, press Home and unlock before deciding the phone is gone. `--keep-watchdog` stays as a diagnostic.
- 2026-11-30 (session 4): **NT7 BOOTS: speaker amp and Taptic driver attach on the ported 16.1 kernel.** Fresh DFU,
  `boot ios16-sshrd` (NT7 kernel raw 59cc575b..., otherwise identical to the charging-fix bundle): SSH up,
  xnu-8792.42.7 S8000 iPhone8,2. ioreg: **2 AppleCS35L19Amp instances**, `registered, matched, active`, one on
  i2c1 `audio-speaker@40`, one on `audio-actuator@41`; both `CurrentPowerState = 1` (= MaxPowerState), so start()
  and power-on completed. AppleCS42L71Audio (NT6 codec) still attached with its MikeyBus/Mikey children. Stable
  across 4 polls 20:56–20:58, both amps still present. (No dmesg: the reused ramdisk predates the helper.) Actual
  sound/haptics need the full system (no audio stack in the ramdisk). Then a software reboot was sent from the
  ported ramdisk (result next entry).
- 2026-11-30 (session 4): **TSMC board (n66map) deferred:** `prepare` would extract ~13 GB and the Mac has 13 GB free;
  it is also only for a TSMC phone (this one is Samsung).
- 2026-11-30 (session 4): **Goal 2 started: iOS 16.7.16 (20H392) kernel-only research target `n66ap-20H392`.**
  `tools/research/ipsw_partial.py` fetches single IPSW members by HTTP range request (no 5 GB downloads): iPad
  6,11 16.7.16 `kernelcache.release.ipad6f` (sha256 47f65612...) + BuildManifest, iPhone 8 16.7.16
  `kernelcache.release.iphone10` (a2088b9d...); stored in `inputs/partial/20H392/` (gitignored), hard-linked into
  `work/targets/n66ap-20H392/extracted/<role>/` with minimal resources.json (kernel only). Profiles copied from
  20B82; every address-bearing profile must be re-derived.
  **Kernel diff 16.1 → 16.7.16 (iPad 5):** xnu-8792.42.7 → xnu-8796.142.1.703.8; 221 → 220 kexts (only
  LSKDIOKit removed, none added). Every slot kext our stages use still exists, same versions (D2365PMU, BasebandN61,
  cdc.acm, Orion, ANXDPTX) except AppleMultitouchSPIC1F15 6110.6 → 6140.3 (NT4) and AppleCS42L81Audio /
  AppleEmbeddedAudio 600.99 → 640.8 (NT6/NT7: audio ABI must be re-measured).
  **Base sites:** the A10 reference kernel is no longer on this Mac, so `tools/derive_base_sites_chained.py` chains
  through the verified A9 16.1 map with the same rules. Of 26 code sites: 20 byte-identical; 3 same shape with
  only branch/page immediates moved (OTG 0x…27c2d4, both M68Buttons sites; the patches rewrite these BLs, so they
  need an "equivalent BL" rule, not new logic); **6 not found: apfs ×4 (0x…402120/124, 0x…4023a4/3a8) and XNU ×2
  (0x…5f196c/970)**, i.e. Apple changed that code; these need porting by hand. Next: identify those patches.
- 2026-11-30 (session 4): **16.7.16: all base stages NB1–NB6 build.** The 6 "not found" sites were all stage H
  (rootful) and are the same three patches in changed code:
  * APFS `not allowed to mount as root`: `cmp x0, x8; b.eq` identical (b.eq distance moved);
  * APFS `Updating mount to read/write mode is not allowed`: `tbnz w0, #14` into the error, then the same
    `ldr/and/str` with the stack slot moved `[sp,#0xb0]` → `[sp,#0xa0]`;
  * XNU bsd_init `rootvp not authenticated after mounting`: 16.1 dispatches VNOP_IOCTL inline (`blr x8`, command
    `0x80046833` = APFSIOC root auth); 16.7.16 calls `_VNOP_IOCTL` directly with `w1 = 0x80046833`. Same patch:
    the call becomes `mov x0, #0`.
  Engine: `kernel_base.ORIG()` lets a target's base-sites.json record equivalent original bytes; guards and
  `put()` olds use it, defaults are the reference bytes (20B82 records none; NB1–NB6 re-applied to their
  recorded inputs are byte-identical). `derive_base_sites_chained.py` anchors the rootful sites on their unique
  error strings (the same anchors reproduce the verified 16.1 sites exactly), proves every differing word
  (BL to stubs of the same symbol or the same derived function, e.g. the ARM function resolver
  0x…5a52224 → 0x…59b7238; anchored branches; one consistent sp-offset shift; the VNOP_IOCTL call with its
  command) and records the proof per key. Self-check: 16.1 → 16.1 reproduces the verified map exactly with no
  recorded bytes. 16.7.16 NB1–NB6 built UNVERIFIED (NB6 cc2e5970...), same edit counts per stage as 16.1.
  AppleFirmwareUpdate site at file offset 0x11f99b4. 191 tests pass. Next: NT1–NT7 bindings for 20H392.
- 2026-11-30 (session 4): **16.7.16: the whole kernel chain builds — NB1–NB6 and NT1–NT7 (NT7 a3c9874d...).**
  UNVERIFIED, never booted. Driver layout: all 27 AppleEmbeddedAudio classes keep their instance sizes and all
  50 EA vtables keep their slot counts 16.1 → 16.7.16, so the 15.8.8 → 16.1 ABI translation (NT6/NT7 field and
  slot patches) applies unchanged; only target addresses moved. AppleARMPlatform changed (SPICommand 168 → 192,
  MemCacheController 712 → 904, new QuadSPI classes); neither CS driver imports anything SPI.
  `tools/rechain_bindings.py` carries a profile's target side to a new build, strongest rule first: exact symbol;
  unique masked match (17/33/9 instructions); data at the same offset only in an equal-size segment; agreement of
  all re-found code references; structure anchor + identical word kinds (vtable slots, data members); pointer
  slots; references-agree candidate; runs of identical helpers by order; first function of a kext; a run of
  adjacent stubs as one block between mapped neighbours; function order between mapped neighbours. Self-run
  16.1 → 16.1 is the exact identity; every mapped code target keeps its 4-instruction masked prologue.
  Results: NT1 d2255 100/100, NT5 sn2400 20/20, NT6 cs42l71 759/759, NT7 cs35l19 187/187. **Review list
  (`rechain_review` in each profile): 9 (NT6) + 3 (NT7) methods Apple recompiled; they are bound to the method in
  the same structure-verified vtable slot (what a native caller dispatches to).**
  NT1 config is now per target (`config` in d2255-bindings.json, whitelisted keys; 20B82 config unchanged):
  callback target 0x…5f905a0 → 0x…5f14538 (the engine still requires the 7-instruction callback to be
  byte-identical to the donor's: it is); D2365 fixups 944, slide offsets 351741, kexts 220, from the formula that
  reproduces the 16.1 values (943 / 348841 / 221). NT1–NT7 all pass their engines' own checks.
  **My mistake, caught by the engine:** NT6's `config.audio_vtable` is a *donor* address (prepare() applies it to
  classes15); I first rechained it as target-side, which produced a bogus vtable-slot failure. Classified every
  config value by owning kext: target-side = extra_private[1], decoder_private[1], the Libm literal (unique byte
  match 0x…5c76bf8); donor-side unchanged. Tests guard this now. 193 tests pass.
  NT7 independent check on 16.7.16: 315/315 patches, vtable 312/360 equal to the native parent, 49 into the driver,
  0 empty, kalloc size 640 / 80 words — identical to the 16.1 result.
  Still missing for a 16.7.16 boot: the full IPSW (iBSS/iBEC/DT/ramdisk/trustcache/rootfs: ~5.3 GB, Mac has 12 GB
  free), packaging, an SSHRD bundle, SEP compatibility check, and the rootfs recipe for 20H392.
- 2026-11-30 (session 4): **16.7.16 packaging and ramdisk inputs.** `kernel-build --through NT7 --package` for
  20H392: LZSS + KPP trailer kept, IM4P 9787fb4b...; no IMG4 yet (this target has no captured IM4M; it is the same
  phone and ticket as 20B82). Fetched by range request: the j71sap Customer Erase RestoreRamDisk `087-86719-047.dmg`
  (106954779 bytes) and `Firmware/087-86719-047.dmg.trustcache`; wired into `extracted/ipad_target`. The phone's 15.8.8
  bootchain (iBSS, iBEC, DeviceTree, ramdisk, trustcache, kernel) is hard-linked from the 20B82 extraction. Next for a
  16.7.16 SSHRD: carry this phone's `device`/`capture` stages to 20H392 (after the planned re-capture), run
  `build ios16-sshrd` (admin dialog for the ramdisk), then boot when the phone is available.
- 2026-11-30 (session 4): **Erase-restore + re-capture done; install blocked by space → stock System reclaim.**
  idevicerestore -e to 15.8.8 (Restore Finished); setup without passcode; new ticket captured (ticket/apticket
  sha256 aaaaaaaa..., Preboot hash 1111111111111111111111111111111111111111); the pre-restore capture was moved, not
  deleted, to `devices/0x1234567890ab/stock.pre-restore-2026-11-30/`. Kernel IMG4, 16.1 SSHRD (ramdisk rebuilt, now
  with plusra1n-statfs/dmesg) and full-system bundle rebuilt on the new ticket; the 16.1 SSHRD boots on it.
  `install all` preflight: **6.98 GiB free on the freshly erased container, 9.42 GiB needed** (root.dmg 4.48 +
  system Cryptex 2.94 + app 0.01 + 2 margin). Even with no margin and without the 0.53 GiB dyld .symbols file it
  would not fit. The user chose to remove the stock 15.8.8 System volume (~4.8 GiB): stock 15 must never boot after
  16.1 migrates Data anyway; the way back is a restore. New `install reclaim-stock-system`: only when the install
  does not fit; typed `DELETE STOCK SYSTEM DISK1S1`; deletes disk1s1 only, then creates an empty role-less volume
  `Plusra1nReclaimed`, which must land in slot 1 so the 16.1 volume still becomes disk1s8 (APFS fills the lowest
  free slot); disk1s2–disk1s7 must be unchanged. `inventory()` accepts slot 1 = that placeholder (by name and no
  role). finalize already tolerates a missing System kernelcache (the Preboot copy is renamed).
- 2026-11-30 (session 4): **Reclaim, first attempt: my APFS slot assumption was wrong (caught by the check).**
  `apfs_deletefs /dev/disk1s1` succeeded (stock System, UUID 61706673-7575-6964-0001-766F6C756E00). The empty
  placeholder then landed in **disk1s8**, not the free slot 1: on this container APFS appends new volumes rather
  than filling holes. The check stopped before anything else; layout was disk1s2–s7 stock (unchanged) + disk1s8
  `Plusra1nReclaimed` (empty, role 0). Redesign: no placeholder. Slot 1 stays empty; `inventory()` accepts a missing
  slot 1 (stock roles 2–7 still exact), and `verify_ramdisk()` accepts it only when `reclaim-stock-system` is recorded
  for this container UUID. The reclaim step resumes an interrupted attempt by deleting only that exact empty
  placeholder (name + role 0, only volume ≥ 8). install_rootfs checks use `stock_slots()`; finalize renames only the
  Preboot kernelcache when reclaimed. Upstream already relies on delete-disk1s8-then-recreate giving disk1s8 again.
- 2026-11-30 (session 4): **iOS 16.1 INSTALLED on the 6s Plus (disk1s8).** Reclaim resume removed the empty
  placeholder; free 13.48 GiB. `install all`: disk1s8 `Xystem` created, root.dmg uploaded (~25 MB/s) and inverted,
  system/app Cryptexes extracted, rootfs patches + full-system SSH (host key generated on-device), Preboot Cryptex
  paths. `install finalize`: the Preboot stock kernelcache renamed to .bak (no System copy: reclaimed). Next: DFU
  and `boot ios16` (NT7 kernel raw 59cc575b..., captured SEP). First boot migrates Data.
- 2026-11-30 (session 4): **First full iOS 16.1 boots (disk1s8, NT7 kernel).** Boot 1 (23:28): screen backlit
  blank, nothing on USB for 7 min; no panic in NVRAM (only boot-breadcrumbs and the obliteration keys). From the
  16.1 SSHRD: disk1s8 mounts read-only and looks complete (Applications, launchd, dyld, the dyld cache unpacked,
  install marker matches); a read-only `mount_apfs /dev/disk1s2` (Data) hangs from the ramdisk (needs SEP). The
  user confirmed the SSHRD shows verbose text. Boot 2 (23:43:56), USB logged per second: DFU → Recovery at +9 s
  (iBEC) → off USB at +13 s (kernel); **the user saw verbose text flash, then the screen went blank (backlit)**.
  So the kernel runs and the display handoff happens (most likely userland, i.e. backboardd taking the display);
  nothing on USB after 8 min. Next: from the SSHRD, look for writes since the install on disk1s8, then a boot
  that keeps a verbose log on disk.
- 2026-11-30 (session 4, overnight): **16.7.16 kernel test bundle (one variable).** `build ios16-sshrd --kernel-from
  n66ap-20H392` (target n66ap-20B82) copies the verified 16.1 SSHRD (15.8.8 bootchain/DT, captured SEP, 16.1 ramdisk +
  trustcache, current ticket) and replaces only kernelcache.img4 with the 20H392 IM4P (raw a3c9874d..., same `rkrn`
  tag) wrapped with the captured ticket; the wrapped kernel is decoded back and must equal the recorded raw kernel.
  Output `output/.../ios16-sshrd-kernel-n66ap-20H392/`, differs from `ios16-sshrd` only in the kernel. Boot with
  `boot ios16-sshrd --kernel-from n66ap-20H392` (plan verified). No admin dialog: the 16.1 ramdisk only provides
  SSH; a 16.7.16 kernel with a 16.1 userland ramdisk is a kernel test, not the final 16.7.16 SSHRD.
- 2026-11-30 (session 4, overnight): **Boot logger for the hung full boot (phone-free, not yet installed).**
  Upstream says a first full boot shows migration status text (PM1) and brings up USB/SSH; we got a blank backlit
  screen and no USB, so userland stops between the display handoff and USB. The installed with-ssh variant already
  has launchd job `com.plusra1n.ssh1.capture` running `/bin/sh /usr/local/libexec/ssh1/capture.sh` (ioreg/ps to
  /private/var/log at 20 s and 60 s), so its logs may already exist on Data (read-only Data mount from the 16.1
  SSHRD hung; try again with a longer wait, or mount_filesystems). New `bootlog install|remove|fetch`: replaces only
  that shell script (original kept as capture.sh.bak; its hash must match the with-ssh manifest) with `exec
  /usr/local/bin/plusra1n-bootlog`, a C logger (tools/statfs/plusra1n-bootlog.c, ad-hoc signed like the other helpers;
  the iPad rootfs lacks mkdir/date/sync) that remounts Preboot rw and writes dmesg/ps/mount snapshots at
  2…600 s (+ ioreg at 20/60 s) to `/private/preboot/plusra1n-bootlog/` and /private/var/log. The signed launchd
  cache is untouched. `fetch` mounts Preboot read-only from the SSHRD and copies the folder to diagnostics/.
  Caveat: it only helps if launchd gets as far as starting LaunchDaemons (backboardd taking the screen suggests so).
- 2026-11-30 (session 4, overnight): **Leading hypothesis for the 16.1 full-boot hang: SEP/Data.** The Data volume
  (mounted by launchd from the DT fstab, role 64, `/private/var`) is exactly what hangs from the 16.1 SSHRD, while the
  same mount worked from the stock 15.8.8 SSHRD. The yigitzra1n README (A9, same 15.8.8 bootchain/SEP baseline,
  iPad iOS 16 kernel) states the 15.8.8 SEP is incompatible with the iOS 16 kernel and runs without SEP and with an
  unencrypted Data volume. If that holds here, launchd blocks at the Data mount and no daemon (USB, SSH, logger)
  starts. Not yet acted on: changing the SEP/Data design is a big decision for the user. Morning tests (phone):
  1. 16.1 SSHRD: start a read-only Data mount in the background and read `plusra1n-dmesg` while it waits (SEP /
     keystore messages?). 2. `bootlog install`, boot full, `bootlog fetch` (works only if launchd gets past mounts).
  Also noted: the reclaim left no role-1 (System) volume; upstream always had one, so check whether launchd's fstab
  phase cares (the DT system-vol entry names role 1).
- 2026-11-30 (session 4): **User decision: try to keep the SEP before going SEP-less.** SEP kexts (bundle versions
  identical, code sizes 15.8.8 N66 → 16.1 iPad 5 __TEXT_EXEC): SEPManager 212656 → 219152 (+6496), SEPKeyStore
  204556 → 210200 (+5644), SEPCredentialManager 209192 → 244580 (+35388), MesaSEPDriver +912, SEPGenericTransfer
  equal, SSE +3104. The iPhone 7 port runs an older SEP with the same 16.1 kernel family and works, so first
  find where it fails. Plan: (1) 16.1 SSHRD: SEP boot messages in `plusra1n-dmesg`, then a background Data mount
  while reading the log; (2) if the SEP never boots: loading order / DT flags; (3) if it boots but keystore traffic
  fails: transplant the N66 15.8.8 SEP kexts (SEPManager, SEPKeyStore, ...) into the 16.1 kernel like NT1–NT7;
  (4) only then SEP-less (loses passcode/Touch ID/Apple Pay/Data encryption; see the yigitzra1n notes).
- 2026-11-30 (session 4): **SEP diagnosis on the 16.1 SSHRD (RAM only).** After a normal `boot ios16-sshrd`:
  AppleSEPManager attached with only AppleSEPARTService (+ an unregistered NVMeSEPNotifier) under it, no keystore /
  Mesa / credential drivers; `"sep-booted" = No`; `seputil --ping` fails, `--securitymode` e00002d8, mailbox raw log
  empty (no kernel↔SEP traffic at all); kernel: `attempt to send message to SEP in non-receptive state 2`. The live
  DT memory-map has `SEPFW` and the nub gained `rsepfirmware = 0` (absent in the stock DT): iBEC did hand the image
  over. The kernel does not boot SEP by itself; userland does (`seputil --load`). Loading
  `/mnt6/<preboot hash>/usr/standalone/firmware/sep-firmware.img4` (Preboot mounted read-only) from the SSHRD:
  `SEP accepted Tz0` → `SEP booting` → `SEP accepted IMG4` → `sep-booted = Yes`. **The 16.1 kernel accepts and boots
  the 15.8.8 sepOS.** Seconds later the phone hung: SSH reset, off USB, screen backlit blank, no panic text: the
  same symptom as the full 16.1 boot. Conclusion: the full-boot hang is most likely this, iOS loading the SEP early
  in boot and the system locking up right after the SEP starts. Next: repeat with the kernel log streamed live to
  the Mac during `seputil --load`, to capture the last lines before the hang. (Ramdisk root and /var/tmp are
  read-only and there is no /dev/stdin; load from Preboot.)
- 2026-11-30 (session 4): DFU entry from Recovery needs longer holds (8 s + 5 s failed repeatedly; 10 s + 15 s
  worked); from normal iOS 8 s + 8 s works. The app's `DFUTiming` holds both.
- 2026-11-30 (session 4): **Where the SEP boot hangs (kernel log streamed live to the Mac).** `seputil --load` from
  read-only Preboot on the 16.1 SSHRD: `SEP accepted Tz0` → `SEP booting` → `SEP accepted IMG4` → `AppleSEPManager
  starting trace boot timer` → **`SEP/OS is alive`** → NVRAM read → `AppleSEPARTStorage::handle_first_connected():
  Sending MANIFEST with timeout` → silence; the phone hung (off USB, backlit blank). The 15.8.8 sepOS runs under the
  16.1 kernel; the hang is at the SEP's first anti-replay (xART) exchange. In this test the xART volume (disk1s3)
  was not mounted and no gigalocker init ran (Apple's `mount_filesystems` mounts xART and initializes it before
  `seputil --load`; the stock-SSHRD capture earlier logged "Gigalocker initialization failed: 5"). Log saved:
  work/targets/n66ap-20B82/diagnostics/sep-load-hang-20261130.log. Next: mount xART read-only, gigalocker init,
  then load (one variable).
- 2026-11-30 (session 4): **SEP load with xART initialized still hangs, earlier.** Apple's order from the SSHRD's
  `mount_filesystems`: mount xART (disk1s3) on /mnt7, `seputil --gigalocker-init`, `--load`. xART mounted read-only;
  gigalocker-init: "file exists … initialization completed" (EAC0D29E-….gl, 6 MiB, from the 15.8.8 restore);
  `--boot-check`: "Cannot perform boot check on non-ART platform. Assuming OK". Load: Tz0 accepted, booting, IMG4
  accepted, trace boot timer, then hang ~0.2 s later (before `SEP/OS is alive` this time). So the hang follows sepOS
  starting, not the ART manifest. Log: diagnostics/sep-load-hang-xart-20261130.log. Next (one variable): the stock
  15.8.8 kernel SSHRD with the captured SEP sent via rsepfirmware, then the same load. Hang there too = tethered
  SEP setup (iBEC/TZ0), not the 16.1 port; survives = 16.1-kernel-specific, diff the logs.
- 2026-11-30 (session 4): **DECISIVE: the stock 15.8.8 kernel hangs the same way.** `boot-stock-sshrd --with-sep`
  (new: stock SSHRD plus the captured SEP via rsepfirmware, same step order as the 16.1 SSHRD; xnu-8020, SSH up,
  `sep-booted = No`). Then (stock names disk0s1s6 / disk0s1s3, both read-only) `seputil --gigalocker-init`
  ("exists … completed") and `--load` from Preboot: seputil printed sepi/rsep digests and nonce, then within
  20 s the phone was off USB and hung. **So the SEP hang is not the 16.1 port**: starting the SEP inside our checkm8
  tethered boot (gaster pwn + patched iBSS/iBEC + rsepfirmware) hangs the AP on this A9 with Apple's matching
  kernel too. This is likely what the yigitzra1n README calls "15.8.8 SEP incompatible", and why A9 tethered setups
  use turdus_m3rula's SEP handling or go SEP-less. Options for the user: research turdus_m3rula's tethered SEP
  bring-up (closed-source third-party tool), or SEP-less. The full-boot hang = iOS loading the SEP from Preboot.
- 2026-11-30 (session 6): **H2 (TZ0 size) read-only check: TZ0 matches 0xC00000, H2 ruled out (by size/position).**
  Plain `boot-stock-sshrd` (no `--with-sep`, no rsepfirmware; xnu-8020, SSH up). `tools/research/h2_tz0_dump.sh`
  saved the IODeviceTree plane, `nvram -p` and the kernel log (`docs/diagnostics/h2-*-20261130.txt`).
  - NVRAM `com.apple.System.tz0-size = 0xC00000`.
  - iBEC fills `/chosen/carveout-memory-map` (empty in the static `rdtr` DT). `region-id-2` = base 0x87F400000,
    size **0xC00000**, ending exactly at the top of the 2 GiB DRAM (0x880000000), where TZ0 lives. The uploaded iBEC
    sizes TZ0 from NVRAM as NAND iBoot would. `sepos_avail_size 0x670000` fits inside it. Caveat: region ids are not
    labelled in the DT and the AMCC TZ0 lock registers are not readable from userland, so this is by size + position.
  - Correction to docs/sep-research.md: the memory-map has a `SEPFW` entry **without** rsepfirmware too (the static
    DT has only `MemoryMapReserved-*`; `/chosen/sepfw-load-at-boot = 1`), so iBEC creates it regardless. iBEC also
    adds `aot-power = 1` to `sep@DA00000`. Nub has no `rsepfirmware`; `sep-booted = No`.
  - **Side finding: a full `ioreg -l` (IOService plane) hangs the stock 15.8.8 SSHRD.** The dump stopped at
    1,523,561 bytes (in `IOReportHub`, IOResources) and the phone went off USB, screen backlit blank: the same
    symptom as the SEP hang, with **no SEP sent or loaded**. The 2026-11-29 stock dump
    (`ioreg-stock-sshrd-15.8.8-20261129.txt`) stopped at 1,523,511 bytes, same place, with the same "closed by remote
    host": reproducible 2/2. The 16.1 kernel's full dumps finish (next entries there: CoreAnalyticsHub, AUC,
    AppleIPAppender, AppleMesaResources). The culprit entry is within one stdout buffer after the cut, not yet
    identified. The "decisive" stock `--with-sep` test is NOT confounded by this: it only ran
    `ioreg -r -c AppleSEPManager`, which returned before `seputil --load` (checked in that session's transcript).
    Rule from now on: no full `ioreg -l` on the stock kernel; use `-r -c <class>` or the IODeviceTree plane.
- 2026-11-30 (session 6): **H1 (rsepfirmware + second userland load): RULED OUT. The hang reproduces with no
  rsepfirmware at all.** Plain `boot-stock-sshrd` (stock 15.8.8 kernel, nothing sent to `rsepfirmware`; nub has no
  `rsepfirmware`, `sep-booted = No`), then `tools/research/h1_sep_load.sh`: Preboot (disk0s1s6) + xART (disk0s1s3)
  mounted read-only, kernel log streamed 4x/s, `seputil --load` of the captured Preboot sep-firmware.img4.
  First kernel log of the hang on the **stock** kernel (`docs/diagnostics/h1-sep-load-stock-nors-20261130.log`):
  `_copyInFirmware sepos_avail_size 0xf00000` → `Platform doesn't support SEPROM iBIC retrieval` → `SEP accepted
  Tz0` → `SEP booting` (shmbuf slave 0x81a2f0000 size 0x5a000) → `SEP accepted IMG4` (+1.0 s) → trace boot timer →
  **`SEP/OS is alive`** → NVRAM → **`AppleSEPARTStorage::handle_first_connected(): Sending MANIFEST with timeout`** →
  silence; off USB within 5 s, backlit blank. Same last line as the 16.1 no-xART run, so the hang is identical on
  both kernels. Deviation: `--gigalocker-init` did not run (the script called `seputil` without /usr/libexec; fixed
  in the script). It does not change the verdict: the decisive run had rsepfirmware + gigalocker and hung, this one
  had neither and hung, and the 16.1 runs hung both with and without gigalocker. (Note: stock `_copyInFirmware`
  reports 0xf00000 where 16.1 `_copyInData` reported 0x670000; different functions, not comparable as TZ0 sizes.)
- 2026-11-30 (session 6): **H4 (watchdog on): no reset in ~7 min. Inconclusive until the watchdog is shown to work.**
  `boot-stock-sshrd --keep-watchdog` (`kern.bootargs` confirmed: `rd=md0 debug=0x2014e cs_enforcement_disable=1
  panic-wait-forever=1 -v keepsyms=1 panic=0`, no `wdt=-1`), no rsepfirmware, then `h1_sep_load.sh` (gigalocker-init
  ran this time: "exists … completed"). Log (`docs/diagnostics/h1-sep-load-stock-nors-20261130-h4-wdt.log`): `SEP
  accepted Tz0` → `SEP booting` → `SEP accepted IMG4` → `trace boot timer` → hang (before "alive" this run, like the
  16.1 xART run). Off USB within 5 s; no Apple USB device in any mode for 08:42:34–08:49:47; the user saw a backlit
  blank screen at the end (a reset would show Recovery: no stock System, Preboot kernelcache renamed). Caveat: this
  chain has **never** shown the watchdog resetting a hung phone (`--keep-watchdog` was only used for the reboot
  experiment), and `debug=0x2014e` may keep the kernel from arming it. So either the watchdog is not armed, or
  something still services it while display/USB are dead. Next (no code): narrow read of AppleARMWatchDogTimer, then a
  positive control with the known no-SEP hang (full `ioreg -l` on the stock kernel) under the same chain.
- 2026-11-30 (session 6): **Watchdog positive control: a non-SEP hang does not reset the phone either → the watchdog
  is not effective in this chain, so H4 cannot be tested by "reset or not".** `boot-stock-sshrd --keep-watchdog`
  (bootargs confirmed without `wdt=-1`). `AppleARMWatchdogTimer` is attached under `wdt@102B0000`
  (`PanicWatchdogEnabled = No`). Then the known no-SEP hang, a full `ioreg -l` (1,753,136 bytes reached the Mac this
  time): off USB, no Apple USB device for 5 min (08:53:54–08:58:57), user saw backlit blank. So the H4 "no reset"
  result carries no information. It does show the SEP hang and the ioreg hang look identical from outside (backlit
  blank, off USB, no watchdog reset), i.e. probably the same class: an AP access that never completes.
  Log: `docs/diagnostics/wdt-control-stock-20261130.log`.
- 2026-11-30 (session 6): **H3 prep (phone-free, user approved the boot-code change): `boot-stock-sshrd --with-rsep`.**
  The 15.8.8 IPSW's `sep-firmware.n66.RELEASE.im4p` (range-fetched to `work/.../research/rsep/`) is type `sepi`;
  its SHA-1 233d327c… is the BuildManifest `SEP` digest, and the captured Preboot sep-firmware.img4 has the
  byte-identical payload. Apple's `RestoreSEP` is the same file tagged `rsep`: retagged, its SHA-1 is 03500e05…, the
  BuildManifest `RestoreSEP` digest and the `rsep digest` seputil prints from this phone's ticket. So the phone's
  ticket signs it. New `img4.retag()` (type only, length and other bytes unchanged) and `restore_sep_image()`
  (captured image → rsep, fails closed unless the digest matches the BuildManifest RestoreSEP for n66ap, wrapped with
  the same IM4M → `work/.../research/rsep/rsep.img4`). `--with-rsep` sends it via `rsepfirmware` at the same step as
  `--with-sep` (mutually exclusive). The stock plan now prints the SEP send step when one is sent (it was silently
  missing for `--with-sep`). `h1_sep_load.sh` takes `SEPMODE` (seputil command) and `PUSH` (image to load from a
  RAM tmpfs). 204 tests pass.
- 2026-11-30 (session 6): **H3 (RestoreSEP in restore mode): RULED OUT. `rsep` hangs the same way.**
  `boot-stock-sshrd --with-rsep` (stock kernel; nub shows `rsepfirmware = 0`, `sep-booted = No`, no SEP lines in the
  kernel log after boot: nothing starts the SEP by itself with an rsep image in SEPFW either). Then
  `h1_sep_load.sh` with `SEPMODE=--restore PUSH=rsep.img4` (Preboot + xART read-only, gigalocker-init "completed"):
  `_copyInFirmware sepos_avail_size 0x670000` → `SEP accepted Tz0` → `SEP booting` (shmbuf slave 0x81a084000) →
  hang before `SEP accepted IMG4`; SSH dropped during `seputil --restore`, off USB within 5 s
  (`docs/diagnostics/h3-rsep-restore-stock-20261130.log`). The hang point varies run to run (after Shmbuf, after
  trace boot timer, after Sending MANIFEST), so it is not tied to one IPC step, and the restore-profile image/mode does
  not avoid it. Side note: `sepos_avail_size` is 0x670000 whenever rsepfirmware was sent (16.1 runs, this run) and
  0xf00000 without it (H1, H4): the kernel copies into the iBEC SEPFW region when one is handed over.
- 2026-11-30 (session 6): **H5 (PongoOS boot) is blocked under the RAM-only rule on this phone as it is now.**
  palera1n v2.4 is already installed (`~/.local/bin/palera1n`, arm64, sha256 950c357b…, installed 2026-10-13); it
  bundles closed-source checkra1n (help: "path the built-in checkra1n will be extracted to"). PongoOS source
  (palera1n fork e98323f, read only): Pongo does not replace iBoot. `patch_bootloader()` (src/boot/stage3.c) patches
  the phone's own NAND iBoot so its final trampoline jump lands in Pongo; `bootx`/`bootux` then boot the kernel
  **iBoot already loaded from Preboot** (the uploaded-kernel command `loadx` is commented out, xnu.c:1137). Here
  `install finalize` renamed the Preboot stock kernelcache to `kernelcache.bak` (on purpose: stock iOS 15 must not
  boot after Data migration) and the stock System volume is gone, so NAND iBoot has no kernel to load and stops in
  Recovery before the trampoline. Ways forward all need a decision: (a) temporarily rename `kernelcache.bak` back on
  Preboot for the test (a storage write); (b) build PongoOS ourselves with `loadx` (still needs iBoot to reach the
  trampoline); (c) skip H5 for now. Nothing was run on the phone.
- 2026-11-30 (session 6): **ioreg bisect: even a names-only `ioreg -w0` (no properties) killed the stock SSHRD,
  ~1 s into the walk** (65,536 bytes / 449 entries reached the Mac: a buffer boundary, not an entry). So the "one
  registry entry stalls" idea is doubtful. **New competing explanation: timing.** Every hang lands ~1–1.5 min after
  kernel start: H1 last log line 57.2 s, H3 67.0 s, H4 72.8 s, 16.1 SEP loads 75.5 s / 91.9 s; the ioreg runs were
  also ~1–1.5 min after boot (not timestamped). Each time the heavy step simply happened then, because setup takes
  that long. The 16.1 SSHRD was stable ≥6 min without a SEP load, but no record shows the **stock** SSHRD watched
  that long while idle. Next (one variable, no ioreg, no SEP): plain stock SSHRD, only a light `uptime` over SSH every
  5 s for 10 min. Dies at ~1–1.5 min by itself → the stock-SSHRD hangs are not caused by the SEP or ioreg (re-read
  H1/H3/H4 and the "decisive" test); survives → the SEP load / ioreg really trigger it.
  Files: `docs/diagnostics/ioreg-bisect-stock-20261130.log`, `ioreg-tree-noprops-stock-20261130.txt`;
  script `tools/research/ioreg_bisect.sh`.
- 2026-11-30 (session 6): **Idle control: the plain stock SSHRD stays up ≥10 min doing nothing → timing ruled out.**
  `boot-stock-sshrd` (09:21), then only `echo; uptime/sysctl kern.boottime` over SSH every 5 s
  (`tools/research/idle_watch.sh`): 114 answers, 09:21:15–09:31:04, still answering at 09:31:05, same boot
  (boottime unchanged). So the stock-SSHRD hangs at ~1–1.5 min were **triggered** by what ran then: the SEP load
  (H1/H3/H4 and the decisive test stand) and the ioreg IOService walk (even names-only). Both triggers give the same
  symptom; what they share is still open. Log: `docs/diagnostics/idle-watch-stock-20261130.log`.
- 2026-11-30 (session 6): Idle control, extended: the same stock SSHRD boot (kern.boottime 14:21:10 UTC) still answered
  SSH at 13:03 local, ~3 h 40 min up while idle; the screen showed the live verbose console (repeated launchd
  "Failed lookup … com.apple.…" lines, normal on a bare SSHRD). Contrast with every triggered hang: backlit blank,
  console gone, so the display pipe stops too.
- 2026-11-30 (session 6): **The ioreg trigger is one entry: listing `CoreAnalyticsHub` freezes the stock SSHRD.**
  Same idle boot (up since 09:21). `tools/research/ioreg_probe.sh` lists entries one at a time, names only
  (`ioreg -w0 -d1 -r -n NAME`), logging the name first. IOResources, FairPlayIOKit, KeyDeliveryIOKit, IOReportHub
  listed fine; **`CoreAnalyticsHub` killed SSH at once** (13:04:48), off USB. Matches both earlier full dumps, which
  cut off right after IOReportHub (the entry before it). Whole-tree searches (`ioreg -r -c X`) were always fine, so
  the stall is in fetching that entry's own listing data (state / busy time / retain count), not in iterating.
  Caveats: 1 direct observation (+2 consistent dumps); the 16.1 kernel lists CoreAnalyticsHub fine (its full dumps
  complete; on 16.1 it nags 2/s "messageClients of 1 available events"), while the SEP hang happens on both kernels,
  so a CoreAnalyticsHub ↔ SEP link is a hypothesis only (e.g. the SEP boot-time analytics report). Next: fresh boot,
  list every other IOResources entry first, CoreAnalyticsHub last (confirm 2/2 and clear the others).
  Log: `docs/diagnostics/ioreg-probe-ioresources-20261130.log`; list `tools/research/ioresources-entries.txt`.
- 2026-11-30 (session 6): **CoreAnalyticsHub confirmed 2/2; AppleKeyStore blocks but does not freeze. ioreg opens a
  user client on every entry it lists.** Fresh plain `boot-stock-sshrd`, every IOResources entry listed one at a time
  (names only), CoreAnalyticsHub last. All listed cleanly, including AppleCredentialManager, AppleSSE,
  AppleMesaResources, except: **AppleKeyStore**: the ioreg asking about it never returned (8+ min), yet the phone stayed
  alive (new SSH sessions fine, on USB); **CoreAnalyticsHub**: froze the phone instantly (13:18:43), as before.
  The kernel log explains the mechanism (`docs/diagnostics/msgbuf-keystore-block-stock-20261130.txt`): this ioreg
  calls `IOServiceOpen` on each listed entry ("System Policy: ioreg deny iokit-open-user-client IOReportUserClient /
  AUCUserClient / IOUSBMassStorageResourceUserClient", AppleSSEUserClient entitlement assert, "IOUserEthernet: ioreg is
  not entitled"). So "listing" = asking the driver for a user client: CoreAnalyticsHub's open path freezes the SoC;
  AppleKeyStore's waits (plausibly on the SEP, which never started on this ramdisk). Still open: whether SEP start
  freezes through the same CoreAnalyticsHub path (16.1 lists CoreAnalyticsHub fine yet still hangs on SEP start).
  Logs: `ioreg-probe-ioresources-confirm*-20261130.log`. `ioreg_probe.sh` now times out per entry (BLOCKED vs STALL).
- 2026-11-30 (session 6): **Static RE: the CoreAnalyticsHub freeze is most likely a kernel panic, not a hardware
  stall.** Stock 15.8.8 kernelcache (`kernel-inputs/iphone7_bootstrap/kernel.source.raw`), CoreAnalyticsFamily
  __TEXT_EXEC 0xfffffff005bfe000+0x4a2c, disassembled with Xcode `llvm-objdump -D --section=__text` and located via
  its `__PRETTY_FUNCTION__` strings. `CoreAnalyticsHub::__newUserClientGated` (0xfffffff005c01d4c): type != 0 →
  "Invalid type"; already open → "Already open" (kIOReturnExclusiveAccess); else allocates a 0x110-byte
  CoreAnalyticsUserClient, calls `setupNewUserClient` (0xfffffff005c01eec: vtable +0x550 initWithTask, +0x360
  attach, +0x2b0 start) and **ignores its return value** (w0 dropped after the bl at 0xfffffff005c01e04), then
  `setClientGated` registers the client anyway and returns success. For an unentitled caller (ioreg) initWithTask
  fails in checkEntitlement ("is not entitled"), so the hub keeps a half-initialised client (no _dataQueue, no
  _lock) that the 0.5 s nag timer and the immediate close then use → a NULL dereference panic is the natural result.
  No hardware access on this path. The 16.1 kernel lists CoreAnalyticsHub fine (presumably fixed).
  **Consequence for the SEP work:** our boot args (`debug=0x2014e panic-wait-forever=1 wdt=-1`) make a panic wait
  in the debugger instead of rebooting, and the panic text evidently does not reach the screen. So every "backlit
  blank" freeze, including the SEP hangs, may be a hidden panic. This also explains the H4 control (no reset: a
  waiting panic never reboots). Proposed test: an iBEC variant without `debug=`, `panic-wait-forever=1` and
  `wdt=-1`, so a panic reboots; NAND iBoot then lands in Recovery, and the panic string should be readable from
  NVRAM on the next stock SSHRD boot. Trigger 1: CoreAnalyticsHub (known); trigger 2: the SEP load.
- 2026-11-30 (session 6): **`boot-stock-sshrd --panic-reboot` (H7, user approved).** Same retained stock iBEC
  plaintext re-patched with `panic_reboot_boot_args()`: `debug=0x2014e`, `panic-wait-forever=1` and `wdt=-1` removed →
  `rd=md0 cs_enforcement_disable=1 -v keepsyms=1 panic=0`; iBSS byte-identical; kept in
  `output/.../stock-sshrd-chain-panic-reboot/`. The watchdog variant now shares `build_variant_chain()` (same output
  folder and receipt as before). Mutually exclusive with `--keep-watchdog`. 206 tests pass; plans verified.
- 2026-11-30 (session 6): **Live phone console (user's idea), in the engine and the Mac app.** New
  `./run.sh --target <t> console` (`src/plusra1n/phone_console.py`): streams the kernel log (plusra1n-dmesg, from
  the ramdisk or pushed into a RAM tmpfs) 4x/s, prints only new lines, saves `work/.../diagnostics/console-*.log`,
  reports when the phone stops answering with the last line (even a half-written one), then waits for SSH again;
  exits by itself when its parent goes away. App: Console screen + live card on Boot, auto-start after a boot, port
  2223 (no clash with 2222). Tests: `tests/test_phone_console.py` (diff logic + a simulated session whose fake phone
  dies mid-snapshot). 217 pass; app builds with no warnings. Verified without the phone only (preview screenshots;
  the real engine waits and cleans up). Same limit as before: anything printed after USB dies can't arrive this way.
- 2026-11-30 (session 6): **H7 CONFIRMED for CoreAnalyticsHub: the "freeze" is a kernel panic.**
  `boot-stock-sshrd --panic-reboot` (`kern.bootargs` = `rd=md0 cs_enforcement_disable=1 -v keepsyms=1 panic=0`),
  live console running (first real-phone run: helper copied to /mnt9, streaming fine). One-entry probe of
  CoreAnalyticsHub at 13:52:28 → SSH dropped at once → **the phone came back by itself in Recovery mode at 13:52:35**
  (~6 s), instead of the backlit-blank freeze seen with `debug=0x2014e panic-wait-forever=1 wdt=-1`. So these freezes
  are panics that our usual boot args hold silently. The console got nothing after 13:52:15 (the panic printed
  nothing over USB first), as expected. Recovery iBoot (iBoot-7459.140.15 RELEASE) does not answer `printenv` over
  the irecovery shell, so the panic string has to come from `nvram -p` on the next stock SSHRD boot (not yet read).
  Console fix: blank kernel lines no longer replace the reported last line. Log:
  `docs/diagnostics/console-h7-coreanalyticshub-20261130.log`.
- 2026-11-30 (session 6): App Console now **follows console sessions started anywhere** (user asked after not seeing
  the terminal-run console in the app): while the app runs none itself, it loads the newest
  `diagnostics/console-*.log` and tails it every 0.5 s, with a note naming the file. Checked against the real H7 session
  file (history, loss banner, correct last line) and a test file grown while the app watched; then removed it.
- 2026-11-30 (session 6): **THE SEP HANG IS A KERNEL PANIC.** `boot-stock-sshrd --panic-reboot` (stock 15.8.8
  kernel, no rsepfirmware), Preboot + xART read-only, gigalocker-init "completed", then `seputil --load` of the
  captured SEP at 14:02:26. Kernel log (`docs/diagnostics/h7-sep-load-panicreboot-20261130.log`): `SEP accepted Tz0` →
  `SEP booting` → `SEP accepted IMG4` (159.43 s) → `AppleSEPManager starting trace boot timer` (159.44 s) → SSH
  dropped → **the phone came back by itself in Recovery at 14:02:35** (~9 s), exactly like the CoreAnalyticsHub panic,
  instead of the backlit-blank freeze. So every "SEP hang" so far (stock and 16.1) was most likely a panic held
  silently by `debug=0x2014e panic-wait-forever=1 wdt=-1`, not a hardware/fabric stall. The panic string is the next
  goal: NVRAM after the CoreAnalyticsHub panic had **no** panic entry (`h7-nvram-after-coreanalyticshub-panic-
  20261130.txt`; /chosen shows `debug-enabled = 1`, `embedded-panic-log-size = 0x800`), so the reboot path (Recovery →
  DFU → pwned boot) does not carry it; the user filmed the screen during this run to catch the panic text.
  Tooling bug found: the separate live console went quiet at 14:00:46 because the load script re-copied the dmesg
  helper over the same /mnt9 path the console was running (fix: the console uses its own copy).
- 2026-11-30 (session 6): **Screen video of the SEP panic (user filmed it): the real sequence before the panic.**
  Frames + enlarged crops in `docs/diagnostics/h7-video-frames/`. The phone's own screen got further than the Mac's
  log (USB died first): `SEP accepted IMG4` → `trace boot timer` → `AppleSEPManager::_notifyOSActiveGated(): SEP/OS is
  alive` → **`AssertMacros: … /Library/Caches/com.apple.xbs/Sources/AppleSEPManager/xART/gigalocker/gigalocker.cpp,
  line: 294` (twice)** → `getReadableNvram(): Waiting for IODTNVRAM` / `Got IODTNVRAM OK` →
  **`AppleSEPARTStorage::handle_first_connected(): Sending MANIFEST with timeout`** → `IOPlatformPanicAction -> Apple…`
  (the kernel's panic routine; the rest is unreadable). No `panic(cpu …)` string visible in either frame. So every run
  most likely reached MANIFEST (the Mac's stream just lags). The stock AppleSEPManager has exactly these panics at that
  step: `"Timeout on MANIFEST"`, `"Error return on MANIFEST (%x)"`, and the SEP-crash reports `"SEP Panic: %s"` /
  `"AppleSEPManager panic for %s: %s"` (strings at 0xfffffff00579cf59, …cf76, …ba52, …ba63). → **The SEP rejects or
  crashes on the MANIFEST message.**
  Checked and set aside: (a) `/chosen/boot-manifest-hash` on the stock SSHRD is the SHA-1 of the **generic** ticket
  (0c32963d…, the stock iBSS/iBEC) while the SEP image carries the phone's ticket (4e906349…) — a real mismatch, but
  the 16.1 bundles sign everything with the phone's ticket (4e906349…) and hang at the same step, so it is not the whole
  cause; (b) `ap-manifest` and `/chosen/boot-object-manifests` are empty, but the stock iBEC never references them, so
  empty is normal for iOS 15 iBoot on A9.
- 2026-11-30 (session 6): `boot-stock-sshrd --panic-hold` (user OK'd): iBEC boot args with only `debug=` removed →
  `rd=md0 cs_enforcement_disable=1 panic-wait-forever=1 -v keepsyms=1 panic=0 wdt=-1`, so a panic should stay on screen
  with its text (with debug=0x2014e the screen went blank). Output `stock-sshrd-chain-panic-hold/`. 219 tests pass.
- 2026-11-30 (session 6): **`--panic-hold` does not hold: the phone rebooted into Recovery anyway.** Boot args
  `rd=md0 cs_enforcement_disable=1 panic-wait-forever=1 -v keepsyms=1 panic=0 wdt=-1` (confirmed). SEP load 14:12:13
  → SSH gone 14:12:20 → Recovery 14:12:22. So `panic-wait-forever=1` only holds a panic while debugger flags are set,
  and those flags are what blank the screen. Nothing was filmed (I had told the user it would freeze; it didn't).
  Next: phone-free RE of AppleSEPARTStorage::handle_first_connected and the SEP reply/panic paths.
- 2026-11-30 (session 6): **Static RE of the MANIFEST step and the gigalocker assert → leading cause: xART not
  writable.** Stock AppleSEPManager (__TEXT_EXEC 0xfffffff00647a000..0xfffffff0064adeb0, `llvm-objdump -D`).
  `AppleSEPARTStorage::handle_first_connected` (~0xfffffff006498238): logs "Sending MANIFEST with timeout", calls
  `_msgSend(opcode 3, &timeout)` (0xfffffff0064982e4); result 0xe00002d6 (timeout) → cold panic "Timeout on MANIFEST";
  any other error → panic "Error return on MANIFEST (%x)" (0xfffffff0064984e4, line 537). Timeout =
  `boot-timeout-ms` property (looked up on the provider chain, 0xfffffff00648a878) else **60000 ms**; our DT has no
  such property and the panics come 2–9 s after MANIFEST, so it is **not the timeout**: the SEP replied with an error
  or crashed ("SEP Panic: %s", async). The `gigalocker.cpp` line 294 assert seen twice on screen just before is at
  0xfffffff00648c264: the failure branch of `vnode_open(<gigalocker path>, 0x102 = FWRITE|O_NOFOLLOW, …)`
  (0xfffffff00648c0ac), i.e. **the kernel could not open the gigalocker file on xART for writing**. Every SEP test so far
  had xART unmounted (first 16.1 run) or mounted read-only (all others, RAM-only rule), so the SEP's anti-replay storage
  was never usable. Next test (needs the user's OK: writes the xART volume, as every normal iOS boot does): mount xART
  read-write, gigalocker-init, then `seputil --load`, with the screen filmed.
- 2026-11-30 (session 6): **🎉 THE SEP STAYS UP: xART mounted READ-WRITE was the missing piece.** User approved the
  xART write. `boot-stock-sshrd --panic-reboot` (stock 15.8.8 kernel, no rsepfirmware), Preboot read-only, **xART
  (disk0s1s3) read-write**, `seputil --gigalocker-init`, `seputil --load` of the captured Preboot SEP at 14:18:08.
  Result (`docs/diagnostics/h8-sep-load-xart-rw-20261130.log`, `h8-msgbuf-sep-up-xart-rw-20261130.txt`):
  `sep-booted = Yes` every 5 s for 100+ s and still Yes at 14:20:37; no panic, no reboot, SSH/USB fine.
  Kernel: `AppleSEPXART … Fetched SEP-xART Locker with CRC: 0x8bb7` / `Replied to xART app` (the gigalocker works),
  **`AppleSEPKeyStore`: SEP EP 18 enabled, IPC negotiated v2, PRNG re-seeded**; `AppleSEPTraceBuffer finished boot timer`;
  `seputil --securitymode`: Production Status 1, Security Mode 1; AppleMesaSEPDriver + AppleBiometricServices active.
  **Root cause of every SEP "hang" today:** with xART unmounted or read-only, the kernel's gigalocker cannot open its
  file for writing (gigalocker.cpp:294, `vnode_open(…, FWRITE|O_NOFOLLOW)`), the SEP's anti-replay storage is
  unusable, the SEP fails the first anti-replay step (MANIFEST), and AppleSEPManager panics; our debug boot args hid
  the panic as a backlit-blank freeze. Not TZ0 (H2), not the rsepfirmware handoff (H1), not the sepi/rsep image (H3),
  not the checkm8 environment as such. Fix direction for the full 16.1 boot: make sure xART is mounted read-write and
  the gigalocker is initialised before the SEP is loaded (find why that doesn't happen on the installed 16.1 system).
  Next: confirm on the 16.1 kernel (16.1 SSHRD + xART rw), then the full-boot path.
  Console bug found: it only shows lines present at each (re)connect; plusra1n-dmesg's ring order is not strictly
  chronological, so "new lines after the last ones seen" misses lines. Fix: track seen lines instead.
- 2026-11-30 (session 6): **CONFIRMED ON THE iOS 16.1 KERNEL: the SEP stays up with xART read-write.** `boot
  ios16-sshrd` (NT7 kernel, xnu-8792.42.7; this bundle also sends the captured SEP via rsepfirmware), volume names
  checked (disk1s3 xART, disk1s6 Preboot), Preboot read-only, xART read-write, gigalocker-init "completed",
  `seputil --load` at 14:27:06 → `sep-booted = Yes` for 110+ s, phone alive. Kernel
  (`docs/diagnostics/h8-161-msgbuf-sep-up-xart-rw-20261130.txt`): SEP-xART locker fetched (CRC 0x8bb7, same as on
  15.8.8), **AppleSEPKeyStore: EP 18 enabled, IPC negotiated v2, PRNG re-seeded**, **AppleBiometricServices::start
  -> result:1** (IOSEPBiometricService powerOn err 0x0); SEP endpoints arts, cntl, sbio, scrd, sks, sse, xarm, xars;
  AppleMesaSEPDriver attached; securitymode Production 1 / Security 1. So the 15.8.8 sepOS works with the iPad 16.1
  kernel — no SEP-less route needed. Remaining: the full 16.1 boot must mount xART read-write (and init the
  gigalocker) before the SEP is loaded; find why it doesn't on the installed system.
- 2026-11-30 (session 6): **Full-boot hypothesis (H9): no role-1 System volume → `mount -P 1` never mounts xART rw.**
  Read-only from the 16.1 SSHRD. DT `/filesystems/fstab` (phone 15.8.8 DT, also used by `boot ios16`): system-vol role
  1 → `/` (ro, mntorder 0, pass 1); preboot-vol role 0x10 (ro, 1, pass 1); **xart-vol role 0x100 → /private/xarts
  (rw, mntorder 2, pass 1)**; data-vol role 0x40 (rw, 3, pass 2); baseband 0x80 (rw, 4, pass 2); update-vol ….
  Installed 16.1 launchd (disk1s8 `/sbin/launchd`) boot tasks include `mount-phase-1` (`/sbin/mount -P 1`),
  `data-protection` (`/usr/libexec/init_data_protection`, CSIdentityOverride com.apple.seputil, RequireSuccess: this
  loads the SEP), `keybag` (`keybagd --init`), `mount-phase-2` (`/sbin/mount -P 2`). `/sbin/mount` reads
  `IODeviceTree:/filesystems/fstab` and finds volumes by APFS role. The installer creates the 16.1 volume as `Xystem`
  with **role 4 (Recovery)** (`newfs_apfs -o role=r`, upstream design) and on this phone the stock **role-1 System
  volume was deleted** (`install reclaim-stock-system`); upstream's iPhone 7 kept it. So phase 1 has no role-1 match at
  its first entry; if `mount -P 1` stops there, xART is never mounted rw and the SEP load panics exactly as in the
  ramdisk tests. Not yet verified. Candidate fixes (both RAM-side, no storage write): patch the DT we upload for the
  full boot so system-vol's `vol.fs_role` = 4 (matches Xystem; no other role-4 volume exists), or similar.
  Verification idea: `/mnt1/sbin/mount -d -v -P 1` (dry run) from the 16.1 SSHRD.
- 2026-11-30 (session 6): **H9 dry run: inconclusive, and H9 now unlikely.** `/mnt1/sbin/mount -d -v -P 1` (the
  installed 16.1 mount, dry run) from the 16.1 SSHRD (`docs/diagnostics/h9-mount-P1-dryrun-161sshrd-20261130.txt`):
  "failed to get boot device" (root is md0, so Preboot/xART entries are skipped: no information about the real boot),
  then for the `/` entry it did `mount_hfs -o rw -o update /dev/md0 /`, i.e. **the root entry re-mounts whatever is
  already root, not a role-1 lookup**. In the full boot root is disk1s8 (rd=disk1s8), so the missing role-1 volume
  probably does not stop phase 1. Nothing was mounted (mounts unchanged). Open: what the full 16.1 boot actually
  panics on: every full-boot freeze so far had the debug boot args that hide panics. Next: a full boot with
  panic-reboot boot args, filmed (USB/SSH is not up that early).
- 2026-11-30 (session 6): `boot ios16 --panic-reboot` (user OK'd): `build_system_panic_reboot()` copies the verified
  full-system bundle (iBSS, DT, trustcache, SEP, kernel byte-identical) and re-patches only the iBEC with
  `rd=disk1s8 cs_enforcement_disable=1 -v keepsyms=1 panic=0` → `output/.../ios16-panic-reboot/`. 221 tests pass;
  plan verified. Purpose: see what the full 16.1 boot actually dies on (filmed; USB isn't up that early).
- 2026-11-30 (session 6): **`boot ios16 --panic-reboot` run: the watchdog reset the phone at the root mount (my
  confound, not a new blocker).** User filmed it (29 s video; frames pulled with `tools/research/video/frames.swift`
  (AVFoundation, no ffmpeg) + `montage.swift`; evidence in `docs/diagnostics/h7-fullboot-video/`). Timeline: verbose
  text 18–21.9 s only (~3–4 s), black at 22.0, Recovery screen at 28 s. Last lines (21.9 s): apfs `best xid 1152 @ 15`
  → `default root snapshot xid: No such file or directory (2)` → **`boot post enabling long period watchdog (cleared
  SoC watchdog if enabled prior)`** → `disk1s8 failed to retrieve default root snapshot xid … (2)` → reset, no panic
  text. Removing `wdt=-1` armed the watchdog, which NB1's AppleARMWatchdogTimer edit (written for wdt=-1) doesn't
  service on the ported kernel. New `boot ios16 --panic-hold`: only `debug=` removed (`rd=disk1s8
  cs_enforcement_disable=1 panic-wait-forever=1 -v keepsyms=1 panic=0 wdt=-1`); on the stock kernel those args made a
  panic reboot. Other images byte-identical to `ios16`. 221 tests pass.
- 2026-11-30 (session 6): **FULL 16.1 BOOT BLOCKER (filmed, `boot ios16 --panic-hold`): launchd's first boot task
  `mount -P 1` fails with "failed to get boot container", after libignition failed (2). The SEP is never reached.**
  Video (portrait, readable; `docs/diagnostics/h9-fullboot-panichold-video/`): verbose 14–18.6 s, black at 18.7, Recovery
  at 25 s (Mac saw Recovery at 14:53:13). Last lines (18.6 s): AppleCBTL1610 usbDataMonitor…, Port-Lightning
  registered, `Setting USB Restricted Mode: YES`, `libignition: 1: … preboot … /dev/disk1s6`, `… container
  AppleAPFSContainer`, `libignition: … preboot mount point: 2`, `ignition failed: 2`, **`libignition boot failed: 2`**,
  launchd `Hello`, `Darwin Bootstrapper Version 7.0.0: Fri Sep 30 … 2022`, `boot-args = rd=disk1s8
  cs_enforcement_disable=1 panic-wait-forever=1 -v keepsyms=1 panic=0 wdt=-1`, `entering … mode`, `Doing boot task`,
  **`mount: failed to get boot container`** → reboot (launchd boot task RequireSuccess). So the full boot dies before
  `init_data_protection` (SEP load); `mount -P 1` would also have mounted xART rw. Leading suspect: no role-1 System
  volume (deleted by `install reclaim-stock-system`; upstream iPhone 7 kept it), matching the dry run's "failed to get
  boot device". Next: RE how /sbin/mount and libignition find the boot container (phone-free, binaries pulled).
- 2026-11-30 (session 6): **ROOT CAUSE of the full-boot blocker (static RE, iPad 16.1 kernel apfs.kext): the boot
  container is "the container with a role-1 System volume", and this phone has none.** apfs __TEXT_EXEC
  0xfffffff006579000..0xfffffff006674730 (`llvm-objdump -D`). In `getBootContainer` (strings "getBootContainer",
  "failed to find system volume in container %s (%p)" at 0xfffffff0056f299d): it walks the container list calling
  0xfffffff00659ec5c(container, **role 1**) (0xfffffff00660f958); none found → waits for a container service with a
  5 s / 10 s timeout (x9 = 0x12a05f200 ns or 0x2540be400 ns), asks again for role 1 (0xfffffff00660f9b8), then logs
  "failed to find system volume" and fails. Userland `APFSContainerGetBootDevice` (used by /sbin/mount: "%sfailed to
  get boot device - %s" / "mount: found boot container: %s, data volume: %s env: %u") and libignition depend on it →
  "libignition boot failed: 2", "mount: failed to get boot container", launchd reboots. Upstream (iPhone 7) works
  because the stock iOS System volume (role 1) stays in the container while root is the role-r `Xystem`; here
  `install reclaim-stock-system` deleted it. **Fix candidates (storage writes, need the user's OK):** (B, preferred)
  create an empty placeholder volume with role S (System) in the container: same situation as upstream (a role-1
  volume exists, root stays on Xystem); lands in slot disk1s9 (APFS appends), engine inventory checks need updating.
  (A, riskier) change Xystem's role to System: the kernel then treats the root as a sealed-system-volume (ROSV/SSV
  paths, "system-volume-auth-blob"), likely to break the root mount.
- 2026-11-30 (session 6): **`install system-role-placeholder` (option B, user approved the design).** Run from the
  16.1 SSHRD. Creates one empty APFS volume `Plusra1nSystem` with role S (System, 1) via
  `newfs_apfs -A -o role=S -v Plusra1nSystem /dev/disk0s1`, so `getBootContainer` finds a role-1 volume as on upstream's
  iPhone 7 (root stays on Xystem disk1s8). Guards: identity/sw_vers/ramdisk root (verify_ramdisk), recorded reclaim for
  this container, disk1s8 must be the recorded Xystem (role 4), no unknown extra volumes, typed confirmation
  `CREATE SYSTEM PLACEHOLDER`, layout re-inspected after confirmation; after creation exactly one new volume, every
  existing volume unchanged. newfs_apfs has per-index role rules ("Volume role %d is not allowed at fs index %d"), so the
  volume may land in the free stock slot disk1s1 or be appended as disk1s9: both are accepted and recorded. If it comes
  out with the wrong name/role or slot, the step deletes that new empty volume again and stops. Idempotent ('present').
  A later rootfs reinstall deletes volumes >= disk1s8 (so a disk1s9 placeholder too); run the step again afterwards.
  228 tests pass. Not yet run on the phone.
- 2026-11-30 (session 6): First `install system-role-placeholder` run: **newfs_apfs refused, nothing changed** (layout
  re-read, identical). Kernel: "apfs_is_volume_role_allowed: Volume role 0x1c0 is not supported in container",
  "apfs_newfs failed with error 45". `role=S` is not System in this newfs_apfs. Decoded its role-letter parser
  (16.1 /sbin/newfs_apfs, jump table at 0x10004d560): lowercase letters: **s=0x1 System**, u=0x2, r=0x4 (Recovery;
  explains Xystem's role 4), v=0x8, b=0x10 Preboot, i=0x20, d=0x40 Data, a=0x80 Baseband, p=0xc0 Update, x=0x100 xART,
  h=0x140 Hardware, k=0x180, S=0x1c0, n=0x200, e=0x240, y=0x300, L=0x2c0, D/0 special. Fixed to `role=s`
  (SYSTEM_ROLE_LETTER, pinned by a test).
- 2026-11-30 (session 6): **System-role placeholder CREATED** (user approved): `/dev/disk1s1` `Plusra1nSystem`, role 1,
  UUID 61706673-7575-6964-0001-766F6C756D00 (APFS's fixed System-role UUID pattern, like the deleted stock System's
  …-766F6C756E00). APFS put it in the free stock System slot (fs index 0), so the container is back to the normal iOS
  shape: disk1s1 System(placeholder, empty), disk1s2 Data, s3 xART, s4 Baseband, s5 Hardware, s6 Preboot, s7 Update,
  s8 Xystem (16.1 root). All existing volumes verified unchanged by the step. Next: full boot (`boot ios16
  --panic-hold`), filmed.
- 2026-11-30 (session 6): **🎉 iOS 16.1 BOOTS ON THE iPHONE 6s PLUS WITH THE SEP WORKING.** After the System-role
  placeholder, `boot ios16 --panic-hold` (15:10:51): the user saw verbose text, then **first-boot migration text**,
  then a blank screen. The Mac saw a normal-mode iPhone on USB from 15:11:14; lockdown (`ideviceinfo`) reports
  **iPhone8,2 / N66AP / ProductVersion 16.1 / Build 20B82**; **full-system SSH works** (device port 22). Live state
  (`docs/diagnostics/fullboot-16.1-first-run/`): root `/dev/disk1s8` ro; Preboot; **xART on /private/xarts read-write**;
  firmware bindfs; **Data on /private/var (protect)**; Baseband, Update, Hardware; **`sep-booted = Yes`**, securitymode
  1/1; running: launchd, logd, UserEventAgent, runningboardd, **SpringBoard**, mediaserverd, **keybagd**, locationd,
  lockdownd, CommCenter, **biometrickitd**, budd, mobileactivationd, DataMigration plugin. So the SEP fix chain holds in
  the real boot: role-1 placeholder → boot container found → `mount -P 1` mounts xART rw → SEP loads → keybag/Data.
  **Next blocker: blank screen = backboardd crash loop** (a crash report every ~11 s). EXC_CRASH SIGABRT, uncaught
  ObjC exception via `___forwarding___` (unrecognized selector) in backboardd 0x5bd00/0x5beb8 called from
  `BackBoardHIDEventFoundation -[BKIOHIDServiceMatcher _lock_servicesAdded:]_block_invoke`: backboardd chokes on a
  newly matched HID service, most likely a property type from one of the transplanted iPhone drivers that the iPad
  backboardd doesn't expect. No `log` tool on the system to read the reason. Next: RE backboardd at those offsets +
  compare the live HID services' properties (ioreg on the full system).
- 2026-11-30 (session 6): **backboardd crash loop, investigation (read-only, phone booted in full 16.1).** Live logs work:
  the Mac's lockdown pairing survived on Data, so `idevicesyslog` streams (`docs/diagnostics/fullboot-16.1-first-run/
  syslog-backboardd-25s.txt`; the iOS 16 system has no `log` tool and a hand-built .logarchive is unreadable by `log
  show`). backboardd (16.1 iPad build, pulled to the Mac) RE with `otool`/`llvm-objdump` + own decoding of objc stubs
  (`__objc_stubs`) and chained-fixup cfstrings: the crashing frames are `-[… _applyUIMode:toWrappers:]` (0x10005bc58…),
  which sends **`applyUIMode:`** to every "wrapper" built by a `bs_map:` block (0x10005c14c) for newly matched
  **UI-sensor** services (log "instantiated %@ for service:%@", BKLogUISensor); wrapper classes in the binary:
  BKHIDUIDiscreteProximityServiceWrapper, BKHIDUIHostStateProximityServiceWrapper,
  BKHIDUIHostStateDigitizerServiceWrapper. One wrapper doesn't implement `applyUIMode:` → unrecognized selector → abort.
  Trigger timing: right after "System shell connected: … com.apple.springboard" (SpringBoard sets the UI mode).
  The suspect service is the phone's touch controller `AppleMultitouchN1SPI` (id 0x10000025a, personality
  `com.apple.driver.AppleMultitouchSPIN66`, Family 92, HIDServiceSupport, userland MultitouchHID.plugin), which on the
  6s Plus also carries the **proximity sensor** ("Prox Calibration Data", "ProximityBaseline") and 3D Touch ("orb-*",
  ForceSupported); CoreBrightness logs "Incoming proximity sensor service". The iPad 5 has no proximity sensor, so the
  iPad backboardd/plugin pairing likely builds a wrapper path it never exercises. Not yet pinned: which wrapper class
  lacks `applyUIMode:` and which property makes the matcher pick it.
- 2026-11-30 (session 6): **backboardd crash ROOT CAUSE: the touch service claims proximity but has no `Placement`.**
  backboardd RE (16.1 iPad build; objc class/method lists parsed by `tools`-style scripts, constant NSNumbers decoded):
  `+[BKHIDUISensorConfiguratorFactory sensorConfiguratorForCurrentPlatform]` (0x1000432a4) installs, on a device whose
  deviceClass is iPhone, a proximity matching wrapper (`+_proximityServiceWrapper`, 0x100043458: matching
  DeviceUsagePage **0xFF00** / DeviceUsage **8**) plus the digitizer one (`+_digitizerServiceWrapper`: page 0x0D,
  Built-In). The proximity instantiate block (0x100043680) reads the service's **`Placement`**; unless it is 1 ("top
  placement") it logs "ignoring discrete prox service %llX not top placement" and returns **nil**; otherwise it reads
  `NeedsHostState` → BKHIDUIHostStateProximityServiceWrapper / BKHIDUIDiscreteProximityServiceWrapper. All real wrapper
  classes implement `applyUIMode:` (checked in the class metadata), so the crash is the nil slot from `bs_map:` (a null
  placeholder) receiving `applyUIMode:`. Live (`hidutil property` over SSH): touch service 0x10000025a (AppleMultitouchN1SPI,
  personality `AppleMultitouchSPI - C1,N66`) has DeviceUsagePairs {0x0D/0x0C, 0x0D/4, **0xFF00/8**}, **Placement (null)**,
  NeedsHostState (null), Built-In 1. On the 6s Plus the prox sensor is part of the touch controller and never published
  Placement; iOS 16 iPhones have discrete prox sensors that do. **Proposed fix (needs OK, kernel stage change):** NT4
  adds `"Placement" = 1` to the N66 multitouch personalities (personality keys land on the service's registry entry,
  e.g. mt-merge-personality; registry properties are visible to backboardd, e.g. Transport=SPI), so a proximity wrapper
  is built (Discrete, NeedsHostState unset). Rebuild NT4–NT7 + package, rebuild the ios16 bundles, full boot filmed.
- 2026-11-30 (session 6): **NT4 fix built (user approved): `"Placement" = 1` on the N66 multitouch personalities.**
  `kernel_personality.with_overrides()` adds keys to every personality of the donor kext (only new keys; int/bool/str),
  driven by the stage profile's `personality_overrides` (NT4: {"Placement": 1}; same in n66map-20B82, which must share
  the recipe). `personality_overrides` added to the build cache's RECIPE_FIELDS (otherwise a cached NT4 would have been
  reused). Fresh private rebuild and main-workspace rebuild agree byte for byte: NT4 63a220742afd9a12…, NT5
  e5405bcbf872e748…, NT6 76adbb019024f96c…, NT7 **d0f01ea448718666…**, IM4P 49f8a4d6cab2a222…; both N66 personalities
  carry Placement 1 in the final kernel. Bundles rebuilt: `ios16-sshrd` (ramdisk reused, no admin dialog; old kept as
  ios16-sshrd.prev-5), `ios16`, and `ios16-panic-hold` (rebuilt from the new ios16). 235 tests pass.
- 2026-11-30 (session 6): **Full boot with the NT4 `Placement` kernel change: still blank, and why.** Boot 15:34:38,
  on USB as 16.1 by 15:35:05; backboardd still restarts (4 PIDs in 40 s). Live log: **`backboardd: ignoring discrete prox
  service 10000027A not top placement`** (exactly the predicted path). Kernel side is right (`ioreg`: AppleMultitouchN1SPI
  has `"Placement" = 1`), but at the HID layer (`hidutil property`) Placement is still (null): the touch service is
  plugin-backed (MultitouchHID.plugin, code in the shared cache) and exposes only its own property set; of the kernel
  keys tried only `Transport` passes (mt-merge-personality, Family ID, ForceSupported, MT Built-In, IOClass, Placement
  all null). `N66.mtprops` (rootfs) holds firmware/calibration config only. So no kernel or data-file property can
  reach backboardd; the NT4 override is harmless but ineffective (kept for now). Control flow of the proximity block
  (0x100043680): `Placement` nil → cbz at 0x1000436c4, or intValue ≠ 1 → b.ne at 0x1000436d4 → log "ignoring …" → `b
  0x1000438b8` → return nil; else NeedsHostState → Discrete/HostState proximity wrapper → initWithIOHIDService:.
  Live log saved: `docs/diagnostics/fullboot-16.1-first-run/syslog-boot2-nt4placement.txt`.
- 2026-11-30 (session 6): **`install backboardd-proximity-patch` built (user approved; not yet on the phone).**
  `src/plusra1n/system_patches.py`: original `usr/libexec/backboardd` from the install image (root.dmg, read-only;
  sha256 636a605a… = the phone's copy), NOP at 0x436c4 (cbz x0, "Placement" missing) and 0x436d4 (b.ne, Placement ≠ 1),
  both original words checked; re-signed on the Mac with `codesign -f -s - -i com.apple.backboardd --entitlements <original>
  --generate-entitlement-der --pagesize 4096` → same signature shape as Apple's (CodeDirectory v20400, size 9165, adhoc,
  276+7 hashes), entitlements identical (72 keys), `codesign --verify` OK. Patched sha256 3d52c230…; besides the 8 bytes
  only the __LINKEDIT/LC_CODE_SIGNATURE size fields differ (signature blob ~18 KB smaller). Install (from the 16.1 SSHRD,
  verify_target): file must be the original or already this patch; original kept as `backboardd.plusra1n-orig`; staged
  upload + chmod 755/chown 0:0 + mv; installed hash verified; typed `PATCH BACKBOARDD-PROXIMITY`.
  `install backboardd-proximity-restore` puts the original back. 239 tests pass.
- 2026-11-30 (session 6): backboardd-proximity patch **installed** on the phone (16.1 SSHRD): installed hash = patched
  3d52c230… (re-sign is deterministic), original kept as /usr/libexec/backboardd.plusra1n-orig. Next: full boot, filmed.
- 2026-11-30 (session 6): **🎉 iOS 16.1 REACHES THE "HELLO" SETUP SCREEN ON THE iPHONE 6s PLUS.** Full boot
  (`boot ios16 --panic-hold`, 15:51:23) with the backboardd-proximity patch: the user sees the iOS "Hello" screen.
  Live log (`docs/diagnostics/fullboot-16.1-first-run/syslog-boot3-hello-screen.txt`): a single backboardd PID (62)
  for the whole capture (no crash loop), SpringBoard CoverSheet showing `SBDashBoardSetupViewController`, Setup
  (purplebuddy) running, wifid serving Setup. Chain that got here: System-role placeholder (boot container) → xART rw
  → SEP + keybag → Data → SpringBoard; backboardd patched to accept the touch-integrated prox sensor without
  `Placement`. Not yet tested: touch input, Home button, setup flow (Safety rule: never set a passcode on a ported
  system), activation, sound, Touch ID.
- 2026-11-30 (session 6): **Setup flow: touch works; Wi-Fi list empty; Bluetooth firmware missing.** The user tapped
  through Hello → language/region → "Choose a Wi-Fi Network" (status bar: time, charging battery, cellular
  "Searching"). So touch input (NT4 personality + MultitouchHID) works on 16.1. Wi-Fi: the DriverKit driver
  (com.apple.bcmwlan, AppleBCMWLANCore) is running and identifies the chip, but **`FirmwareLoaded = No`**;
  RequestedFiles = C-4350__s-C5/{pinotnoir.trx, pinotnoir.txcb, pinotnoir.clmb, P-pinotnoir_M-BLMA_V-u__m-5.3.txt},
  and **all four exist** in /System/Library/DriverExtensions/com.apple.DriverKit-AppleBCMWLAN.dext/Firmware/C-4350__s-C5/
  (our WL3 dext). wifid: "getifaddrs nInterfaces[20], count[0]" (no 802.11 interface usable). Cause not yet known
  (allowlist hash, file access from the dext sandbox, or PCIe/chip bring-up); the dext logs via CoreCapture, not
  syslog (`ioreg-bcmwlan.txt`, `syslog-wifi-bt-setup.txt` in docs/diagnostics/fullboot-16.1-first-run/). Bluetooth:
  `bluetoothd: marconi-bt: Unable to match bluetooth service in device tree`, `BlueTool: chip = (null) … Error - no
  firmware for this platform`; bluetoothd restarts. The iPad 16.1 rootfs lacks chmod/rm/mkdir (only cat df ls ps sh
  sleep in /bin); an ldid-signed helper copied to /private/var/tmp via tar was killed (SIGKILL, signature), while the
  codesign-signed backboardd runs, so helpers for the full system should be signed like system_patches does.
- 2026-11-30 (session 6): **Wi-Fi firmware not loading: ROOT CAUSE = DriverKit image verification; skippable by a
  boot-arg.** CoreCapture saved "BCMWLAN Core DK FW Loading Failed~pinotnoir" captures on Data
  (/private/var/logs/CrashReporter/CoreCapture/WiFi, copied to docs/diagnostics/fullboot-16.1-first-run/corecapture-wifi/).
  Driver log: chip/module identified correctly (s=C5, M=BLMA m=5.3 V=u; PCIe 14e4:43a3 rev 8 enumerated on
  pci-bridge1, link up), requested files exist, then `canSkipVerification: internal:1, sip:0, embedded:0,
  wlan.factory[0x0], allow:0, skipVerification:0` → `driverKitProcessPlatformConfig: Image verification, rv:-536870165
  (0xE00002EB kIOReturnAborted)` → "PlatformConfig.plist validation failed"; the firmware image map fails the same way
  (`prepareImageMap … rv:-536870165`). So our re-sealed/added files (WL3 dext: pinotnoir PlatformConfig copied from
  figaroa, C5 allowlist edits) don't pass image verification. Dext RE (`AppleBCMWLANCore::canSkipVerification`,
  0x1000cb238): if `AppleBCMWLAN_isDevFusedOrCSRInternal()` (true here: "internal:1"), skip = boot-arg
  `ioimageloader.debug.csr-access` (1 byte) OR (`wlan.factory` & 1). Proposed fix (needs OK): add
  `ioimageloader.debug.csr-access=1` to `system_boot_args` (full system; the panic-hold variant derives from it).
- 2026-11-30 (session 6): Wi-Fi boot-arg added (user approved): `system_boot_args` (n66ap + n66map) += 
  `ioimageloader.debug.csr-access=1`. `ios16` and `ios16-panic-hold` rebuilt (panic-hold iBEC: `rd=disk1s8
  cs_enforcement_disable=1 panic-wait-forever=1 -v keepsyms=1 panic=0 wdt=-1 ioimageloader.debug.csr-access=1`).
  240 tests pass. Next: full boot, check the setup Wi-Fi list / FirmwareLoaded.
- 2026-11-30 (session 6): **Wi-Fi firmware LOADS with `ioimageloader.debug.csr-access=1`.** Full boot 16:04:48 (kern.bootargs
  confirmed): AppleBCMWLANCore `FirmwareLoaded = Yes`, `FirmwareVersion = "wl0: Jul  6 2021 17:44:00 version
  7.64.133.15 (r936348) FWID 01-b2abcc1"`; no new "FW Loading Failed" CoreCapture.
- 2026-11-30 (session 6): **Wi-Fi WORKS on 16.1:** the user sees Wi-Fi networks listed in setup ("Choose a Wi-Fi
  Network") after the image-verification skip boot-arg. Next: join a network / activation, then Bluetooth firmware.
- 2026-11-30 (session 6): **🎉🎉 iOS 16.1 HOME SCREEN ON THE iPHONE 6s PLUS.** The user completed setup (Wi-Fi joined,
  Apple ID skipped) and reached the home screen. Working: boot (tethered, `boot ios16 --panic-hold`), SEP + keybag +
  Data protection, display/backboardd (proximity patch), touch, Wi-Fi (image-verification skip boot-arg), charging.
  Open: Bluetooth (firmware missing for this platform), then audio, Touch ID, cellular, camera, sensors. Passcode
  status: ask the user (project rule says never set one; user was weighing testing it).
- 2026-11-30 (session 6): **App wired to today's state.** Full-system target = Working, boots `boot ios16 --panic-hold`;
  Install pipeline gains "System placeholder volume" (`install system-role-placeholder`) and "Display fix"
  (`install backboardd-proximity-patch`), First boot uses `--panic-hold`; button dialogs for CREATE SYSTEM PLACEHOLDER /
  PATCH / RESTORE BACKBOARDD-PROXIMITY; Research → "Installed system fixes" (re-apply/restore display fix, check/create
  placeholder) via `AppModel.runMaintenance`. Engine: the placeholder step is a clean 'not-needed' when the stock System
  volume still exists (so "Continue setup" works on phones that never reclaimed it). Checked against the real engine
  state: Install shows 10/10 done (both new steps recognised), Boot shows the phone running iOS 16.1. project notes
  "Immediate next step" and app/README updated. 240 tests pass; app builds with no warnings.
- 2026-11-30 (session 6): **Taptic Engine (no haptics) ROOT CAUSE + fix built.** Sound and the ring/silent switch
  work (banner shows), but nothing vibrates. Kernel side is fine (both AppleCS35L19Amp, `Actuator`
  AppleEmbeddedAudioDevice). Every flip: mediaserverd `SSServerImp.cpp:1138 Device will not vibe as vibrator is not
  initialized` (docs/diagnostics/fullboot-16.1-first-run/haptics-ringer-flips-excerpt.txt). Restarting mediaserverd
  (`kill -9`; launchd relaunches it) shows why: `ActuatorSettingsFactory_Aspen.cpp:227 EXCEPTION (std::logic_error):
  "Invalid Product Type"` → `Could not add PhysicalDevice … Actuator` (haptics-mediaserverd-actuator-excerpt.txt).
  RE of /Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin/VirtualAudio (sha de3455fa…; not in the dyld cache):
  MGGetProductType → product enum (fn 0x68ab0) → jump table 0x4f429c. This phone's MG product = **0x0f16befd** (its
  MG cache fingerprint f2281db3…5cac is libMobileGestalt's record digest for 0x0f16befd) → enum 104, whose entry goes
  to the throw block. iOS 15.8.8's VirtualAudio (6s Plus IPSW) maps the same product (enum 94 there) to an actuator
  case shared with another product pair (15.8.8 enum 96); in 16.1 that pair (enum 106) still has the identical case
  at 0x33fec4. Fix: `system_patches` 'virtualaudio-haptics' = jump-table entry 104 → 0x33fec4 (1 byte; word 0x4f436c
  0x01960196→0x0196015f), re-signed ad hoc like Apple's (no entitlements, 4K pages); patched sha 47fa6dfd….
  Install from the 16.1 SSHRD: `install virtualaudio-haptics-patch` (`-restore` undoes; original kept beside it).
  system_patches: entitlements optional; CLI generic `<name>-patch/-restore`. App: Install step "Haptics fix",
  Research → Installed system fixes row, dialogs. 242 tests pass.
- 2026-11-30 (session 6): **Haptics, part 2: plug-in patch installed and works, but still no vibration.**
  `install virtualaudio-haptics-patch` applied from the 16.1 SSHRD (phone file sha 47fa6dfd… verified, original kept as
  VirtualAudio.plusra1n-orig). After a full boot + mediaserverd restart: no more "Invalid Product Type"; the Actuator HAL
  device is added and MediaExperience lists port 'Actuator' (tcap). Ring-switch flips still log `Could not start vibe
  … error -16490` / `vibrator is not initialized`. Traced: AudioToolbox SystemSoundServerPlayActionID →
  PerformExtraPlayActions → MediaExperience FigVibratorPlayVibrationWithDictionary returns -16490 because the
  FigVibrator global is NULL. cmsmInitializeCMSessionManager creates it only if FigVibratorIsVibratorAvailable: either
  libVibeSynthEngine `VibeSynthEngineHasHardwareSupport` (true only if a HAL device with UID
  **`VirtualAudioDevice_Actuator`** exists; result cached once) or an IOKit service named "vibrator" (none in the N66
  device tree; the 6s Plus Taptic is audio-driven). The VirtualAudio plug-in creates VirtualAudioDevice_Default but
  never VirtualAudioDevice_Actuator; right after the Default VAD it logs `StandardUtilities.h:324 … Precondition
  failure. (:73)`, and the routing database lacks the phone categories ('crng' ringtone, 'cspr', 'cvcl'). Likely cause:
  this is the iPad build of VirtualAudio, whose routing/VAD configuration has no actuator (haptic) device. Next idea:
  compare with the iPhone 16.1 (iPhone_4.7_P3, iPhone 8) VirtualAudio plug-in, which should carry the phone routing
  database and the actuator VAD; apply the same entry-104 redirect to it if its table matches.
  Passcode: the phone reported "passcode protected" over USB, so the user set a passcode in setup (deliberately); the
  SEP unlocked Data after a full reboot.
- 2026-11-30 (session 6): TrollStore toggle in the app failed with "Command returned 127: ssh: /usr/bin/sw_vers": it was
  run while the phone was in normal iOS (full-system SSH answered; it has no sw_vers). Nothing changed on the phone.
  `verify_ramdisk` now turns that into a plain "running normal iOS, boot the iOS 16.1 SSH ramdisk first" message
  (test added); the app's TrollStore description says so. Tips is present at
  /private/var/containers/Bundle/Application/<uuid>/Tips.app, where `install trollstore` looks. Not yet run from the
  ramdisk (open question: Data access with the user's passcode set).
- 2026-11-30 (session 6): TrollStore helper host is now selectable (user request). Engine:
  `install trollstore --host-app <Tips|Stocks|Weather|Measure|Compass|Voice Memos>` (default Tips); the search and
  path checks are per app (bundle + executable), the original executable is kept as `<exe>.bak`, the chosen app is
  recorded in state. Unknown apps are refused before any device command. App: Extras → TrollStore helper has a
  "Host app" picker (locked once installed). 246 tests pass.
- 2026-11-30 (session 6): **Removable Apple apps crash at launch** (user: "system apps won't open"). Crash reports
  (summary: docs/diagnostics/fullboot-16.1-first-run/app-crashes/summary.txt; raw .ips kept off the repo, they carry
  device identifiers): DYLD "Symbol missing", e.g. Tips → `_TPSTipURLSchemeKey` (TipsCore), Stocks + StocksWidget →
  StocksCore Swift symbol, Calendar (MobileCal) → `_CalendarModelSelectedOccurrenceChangedNotification` (EventKitUI).
  All from `/private/var/containers/Bundle/Application/*` (Data). Cause: these are iOS 15.8.8 builds of the removable
  apps left on the preserved Data volume, now linked against iOS 16.1 frameworks. Fix in progress: install the 16.1
  builds of the removable apps.
- 2026-11-30 (session 6): Removable-apps cause confirmed + fix built (not yet run). On the phone:
  /private/var/staged_system_apps is EMPTY; com.apple.migration.plist (mobile prefs) says LastSystemVersion 20B82,
  DMUserDataDisposition previousBuildVersion 19H422 (the 15.8.8 → 16.1 migration already ran, with nothing staged), and
  /private/var/containers/Bundle/Application holds the 15.8.8 builds of 29 apps. The 16.1 image (root.dmg) carries 27
  staged apps in private/var/staged_system_apps (173 MB, owner 501:20). The SystemAppMigrator data-class migrator
  installs whatever is staged when the data migration runs. New engine command `system-apps` (src/plusra1n/
  system_apps.py), run with iOS 16.1 booted and unlocked over full-system SSH (Data open despite the passcode): checks
  root is disk1s8 / build 20B82, streams the staged apps (GNU tar, image owners/modes) into
  /private/var/staged_system_apps, backs up com.apple.migration.plist (.plusra1n-bak) and sets LastSystemVersion back
  to 19H422 so the next boot re-runs the update migration. Then a tethered reboot. Apps not in the iPad set
  (Calculator, Compass, Bridge) stay on their iOS 15 builds for now. App: Research → "Update Apple's apps". Tests 251.
- 2026-11-30 (session 6): **`system-apps` run: migration ran but the app installs failed (passcode).** Staged 27 apps
  + LastSystemVersion→19H422, rebooted 18:28. datamigrator re-ran; SystemAppMigrator "completed with success" (25.9 s)
  and emptied staged_system_apps, but every coordinated install failed: installd `MIInstallerErrorDomain 107 Failed to
  stage …` ← `setattrlist failed … EIO`; kernel `apfs_rewrap_key: AKS rewrap_key failed for class = 2/3, error =
  e007c00d` / `icp_chclass … changing protection class from 4 to 2 failed (5)`. The migration runs at boot BEFORE the
  first unlock; with the user's passcode the class A/B/C keys aren't available, so installd can't re-key the staged
  files (a real OTA gets an unlock-for-update from the passcode prompt). Result: apps unchanged (still 15.8.8 builds),
  LastSystemVersion back to 20B82, nothing broken further.
  Tried while unlocked: `ideviceinstaller install Tips.ipa` (16.1 Tips) → "ApplicationVerificationFailed: Attempted to
  install a deletable system app with incorrect install type" (only SystemAppMigrator-type installs allowed). Replacing
  the bundle in place from full-system root SSH (tar --recursive-unlink) → EPERM on every file (app bundle containers
  are protected on the running system); Tips verified unchanged. Backup of old Tips bundle left at
  /private/var/root/plusra1n-backup-Tips.app-15.8.8.tar. Installed `ideviceinstaller` (Homebrew) on the Mac.
  Next options: (a) replace bundles in place from the 16.1 SSHRD (no sandbox; bundle files are likely class D so
  writable before unlock), keeping container UUIDs, then reboot; (b) arm the migration and find a way for it to run
  after the first unlock.
- 2026-11-30 (session 6): **Apple apps: fixed in the installer for everyone + one-time ramdisk repair.**
  `install all` now runs `stage_system_apps` after the Cryptexes: mounts Data (disk1s2 → /mnt2) in the SSHRD and copies
  the 16.1 rootfs's private/var/staged_system_apps/*.app into Data's staged_system_apps (owner 501:20). The first 16.1
  boot's update migration (Data still says LastSystemVersion 19H422, and the installer requires no passcode) then
  installs them, as a real update does, so a standard user has no extra step. Also runnable alone:
  `install staged-apps`. Repair for phones already past their first boot (this one, passcode set):
  `install replace-apple-apps` from the 16.1 SSHRD replaces each installed bundle in place (same container, app data
  kept; owner 33:33), original moved to /mnt2/root/plusra1n-app-backups, restored automatically if the copy fails.
  `system-apps` stays as the no-passcode alternative. App: Research row "Repair Apple's apps" (ramdisk) / "Via update";
  Install step text. Tests 253.
- 2026-11-30 (session 6): App Research stat now separates held stages: "13 of 13 needed" + "+1 optional, held" (NB7,
  `ported: false` with "Held" in its purpose) instead of "13/14", which read as unfinished.
- 2026-11-30 (session 6): App: Research has its own "Apple apps" card (status pill Needs repair / Handled by install /
  Repaired from state.json `install-replaced-apps` / `install-staged-apps`; three numbered steps with Boot ramdisk →
  Repair Apple apps → Boot iOS 16.1 buttons; what success looks like; apps that can't be fixed yet; the no-passcode
  update method tucked in a disclosure; after a repair, the replaced apps as chips with date). The old row in
  "Installed system fixes" was removed. Backend gains `appRepair(target:)`; AppModel `bootTarget(id:)` and a refresh
  after maintenance commands.
- 2026-11-30 (session 6): `install replace-apple-apps` first run (from the app): the Data mount (`mount_apfs
  /dev/disk1s2 /mnt2`) hung until the 180 s timeout. Cause: the 16.1 SSHRD boot doesn't start the SEP (no
  AppleSEPManager in ioreg), and the encrypted Data volume can't mount without it. The hung mount then held the
  container: even `apfs.util -p /dev/disk1s6` blocked (ssh dropped), so that ramdisk session was unusable; nothing on
  the phone changed. Fix: `start_sep()` (install.py) runs before any Data mount: Preboot ro on /mnt6, xART READ-WRITE
  on /mnt7, `seputil --gigalocker-init`, `seputil --load /mnt6/<capture preboot_hash>/usr/standalone/firmware/
  sep-firmware.img4`, then waits for sep-booted (the recipe from docs/sep-research.md §7). Next: fresh DFU → ramdisk →
  Repair.
- 2026-11-30 (session 6): "Repair ready" check. New read-only engine command `ramdisk-status` (own forward on port
  2225, closed afterwards) prints one JSON line: ready | no-phone | not-ramdisk | stuck | busy. "stuck" = a quick
  `apfs.util -p /dev/disk1s6` fails (what the hung Data mount caused). App: the Apple apps card polls it every 5 s
  (skipped while a command runs) and shows a banner (green "Repair ready", or what's missing); the Repair button is
  disabled until ready. Verified: the stuck ramdisk read "stuck", DFU reads "no-phone".
- 2026-11-30 (session 6): Correction: `apfs.util -p` prints the volume name and ALWAYS exits 255. That made
  `ramdisk-status` report "stuck" on a fresh ramdisk, and it is also why the second repair attempt failed in
  start_sep (its probe script stopped at the first 255), not a stuck container as I said then. Both now ignore the
  status and check the printed names; only a timeout counts as stuck. Fresh ramdisk now reads ready (sep false).
- 2026-11-30 (session 6): Repair attempt 3 (SEP started, Data mounted fine) stopped at the first app with exit 42,
  original restored, nothing changed. Cause: before the first unlock (passcode), NEW files created inside
  /mnt2/containers/Bundle/Application get a passcode-locked protection class → `cp: … Operation not permitted` on many
  files; copying into /mnt2/root works. A rename on the same volume keeps a file's class. Fix: replace_apps_script copies
  each 16.1 bundle to /mnt2/root/plusra1n-app-staging, chowns 33:33, moves the old bundle to the backups, then MOVES the
  new one into the container (old one restored if the move fails). Tested by hand with Tips into a test name inside its
  container (cp/chown/mv all 0, files present), then removed.
- 2026-11-30 (session 6): TrollStore switch kept flipping off: `install trollstore` returned exit 0 when it installed
  nothing ("Data is not mounted" / app not found / not the ramdisk), so the app re-read state, saw no
  install-trollstore and reset the switch with no error. Fixes: exit 3 when nothing was installed (the app shows the
  reason); it now starts the SEP and mounts Data itself (mount_data); the helper is uploaded to
  /mnt2/root/plusra1n-app-staging and moved into the bundle (passcode-locked containers, as with the app repair). The
  Apple-app repair skips the app hosting the TrollStore helper. Tests 253.
- 2026-11-30 (session 6): **TrollStore works on the 16.1 port.** After `install replace-apple-apps` (26 apps replaced,
  01:27Z) and the fixed `install trollstore` helper, the user installed TrollStore and then **Dopamine** (iOS 15.0–18.7.1
  arm64), which opens on the phone (screenshot 20:40). Dopamine's "Restart SpringBoard"/"Reboot Userspace" are greyed
  until it has jailbroken. Jailbreak not yet attempted (unknown on this hybrid kernel; a failure most likely panics,
  recover with DFU + boot).
- 2026-11-30 (session 6): **Apple-app repair confirmed:** after the ramdisk repair and a full boot, Stocks and Calendar
  open (user). Dopamine: tapping Jailbreak does nothing visible (no error, no progress); not investigated yet.
- 2026-11-30 (session 6): Dopamine's Jailbreak button is inactive (user: no reaction at all). Most likely Dopamine treats
  this device/build as unsupported (iPhone8,2 reporting an iPad 16.1 build, a pairing Apple never shipped). Not pursued;
  TrollStore itself works. A jailbreak for the port remains the separate "Jailbreak (checkm8)" extra.
- 2026-11-30 (session 6): **Clean-transition test started.** User erase-restored the 6s Plus to stock iOS 15.8.8
  (idevicerestore -e from DFU, ~/Developer/idevicerestore-src build, "Restore Finished") to test the app's full
  15.8.8 → 16.1 path as a new user. Engine state backed up to work/targets/n66ap-20B82/state.before-15.8.8-restore.json;
  23 phone-specific stages cleared (device, capture, confirmation, reclaim, install-*, system patches, apps, boots,
  build-ios16*). Kept the Mac-only, device-independent ones (resources, kernel inputs/chain/kernel, install-media,
  prepare-stock-sshrd, bootstrap-donor).
- 2026-11-30 (session 6): App: Install is first in the sidebar, and the app opens on Install until every setup step is
  done (then on Boot); PLUSRA1N_SECTION still overrides. (User feedback during the clean test.)
- 2026-11-30 (session 6): Clean test, step "Capture device files" failed: "Refusing to overwrite collected file
  …/devices/0x1234567890ab/stock/preboot-apticket.der" (left from the pre-restore capture; a restore gives new tickets).
  Fix (device.collect): if a stock capture folder exists but no `capture` stage is recorded, rename it to
  `stock.previous-<timestamp>` and capture fresh; re-running a recorded capture still reuses as before.
- 2026-12-01 (session 6): Clean test, capture retry failed: `mount_filesystems` exit 75 ("Resource busy"; SEP
  gigalocker already present) because the first, interrupted capture had already mounted the stock volumes in that
  ramdisk session. collect() now checks /sbin/mount first and reuses existing mounts (skips mount_filesystems).
- 2026-12-01 (session 6): Capture run with the phone in DFU (it had left the stock ramdisk overnight) failed as
  "Command returned 255: ssh: /usr/bin/sw_vers". collect() now says to run "Boot stock ramdisk" first.
- 2026-12-01 (session 6): App boots the needed ramdisk automatically (user request). Steps declare `ramdisk`
  ("stock" for Capture; "target" for Install, Finalize, placeholder, display and haptics fixes). Before running one,
  the app asks `ramdisk-status --expect stock|target` (new flag; stock = any non-target version on a ramdisk root);
  if it isn't up, it waits for DFU (DFU steps on screen), runs the boot step, waits for SSH, then runs the step.
  "busy" (the Apple-apps card's poll holding port 2225) is retried, not treated as down.
- 2026-12-01 (session 6): Clean test: Capture OK. "Build installer ramdisk" from the app failed: `ldid -S …
  plusra1n-statfs` FileNotFoundError: the engine calls ldid by name and an app started from Finder has a minimal PATH
  without /opt/homebrew/bin. run.sh now appends /opt/homebrew/bin and /usr/local/bin to PATH (appended, so python3
  still resolves as before).
- 2026-12-01 (session 6): Clean test: "Install" stopped on space (7.01 GiB free, ~9.42 GiB needed; 16 GB phone), as
  expected. The app's step list now has "Make room (16 GB phones)" = `install reclaim-stock-system` before Install
  (runs on the 16.1 ramdisk, asks with DELETE STOCK SYSTEM DISK1S1). On phones where the install already fits it records
  `state: not-needed` and moves on instead of erroring. The System placeholder step after Finalize already handles
  both cases.
- 2026-12-01 (session 6): Clean test, Install: root.dmg upload + apfs_invert finished (14:46Z), then one ssh login was
  refused ("Permission denied (publickey,password)") and the engine sat at its getpass prompt, which the app can't
  answer (looked like a hang). Logins worked again seconds later. Stopped that run (rootfs inverted, marker/record not
  written). SSH.execute now retries a refused login 3 times quietly (3 s apart) before asking for a password. Re-running
  Install offers to delete the half-finished disk1s8 and redo it.
- 2026-12-01 (session 6): Re-run hit "Port 2222 is already in use": the stopped run's `iproxy 2222 22` was left behind.
  forward() now clears a leftover `iproxy <port> 22` of our own (pgrep exact) before refusing; anything else on the
  port is still left alone.
- 2026-12-01 (session 6): Clean test, Install stopped after the Cryptexes with "engine stopped (exit 1)": UnboundLocalError
  in cli.main: the `system-apps` branch did `from .system_apps import stage_system_apps`, which made the name local to
  main() and broke install's own call. Renamed (stage_apps_for_update); regression test added. `install all` now
  resumes: skips the system image (after verify_target), Cryptexes, patches and Preboot when already recorded for the
  current installation; app staging is idempotent. Tests 254.
- 2026-12-01 (session 6): Clean test, Install → staging apps: `cp` into /mnt2/staged_system_apps failed with
  "Operation not permitted" even with NO passcode (the ramdisk never unlocks the keybag, so new files in that folder
  get a locked class). stage_apps_script now copies each app to /mnt2/root/plusra1n-staged-apps, chowns 501:20, and
  moves it into staged_system_apps, replacing any half-copied entry.
- 2026-12-01 (session 6): Clean test, Install → Preboot: "mkdir: /mnt6/Cryptexes: Read-only file system": start_sep had
  mounted Preboot read-only on /mnt6, and install_preboot reused that mount. start_sep now mounts it read-write (the
  normal /mnt6 use); install_preboot unmounts and remounts if it finds /mnt6 read-only. Apps staged fine this run.
- 2026-12-01 (session 6): Clean test: Install and Finalize done. System placeholder failed at `umount /mnt7` (xART is held
  by the SEP started earlier in this ramdisk session for the Data steps). unmount_container gains `keep`; the
  placeholder step keeps /mnt7 mounted when the SEP is booted (adding a volume works on a live container).
- 2026-12-01 (session 6): "Start over" for repeat clean tests: engine `reset-phone-steps` (src/plusra1n/reset.py)
  saves state.json as state.before-reset-<time>.json and clears the phone stages (capture, confirmation, install,
  fixes, boots, phone-specific builds), keeping Mac-only work. App: Install → "Start over (after a restore)…" with a
  confirmation. Restore command: `~/Developer/idevicerestore-src/install/bin/idevicerestore -e -y
  ~/Plusra1n/inputs/ipsw/iPhone_5.5_15.8.8_19H422_Restore.ipsw` (phone in DFU). Tests 255.
- 2026-12-01 (session 6): Second clean run (after a restore + Start over): rootfs, Cryptexes and apps staged fine. The
  patches step lost its SSH connection while installing the 633 files (17:01:48Z, exit 255; ramdisk then reset
  connections and was re-booted by the app). Retries then failed on `mkdir /mnt8/.plusra1n-patches: File
  exists`. The patch step is now resumable: the leftover temp folder is removed first; per file, an existing .bak
  (the real original, moved by the crashed attempt) is kept and the patched file copied again; fairplayd.A2 link and
  the dropbear host key are redone only if missing. Test runs the script twice. Cause of the drop not known yet.
- 2026-12-02: Remote smoke test of the stabilised engine (phone left in DFU, user away). `boot ios16 --panic-hold`
  for n66ap-20H392 with the new engine (checkout code, ~/plusra1n data) sent the chain in 11 s; iOS 16.7.16 (20H392)
  appeared on USB ~25 s later. Over USB SSH (read-only): root /dev/disk1s8, SpringBoard/backboardd/mediaserverd/wifid
  running, AppleBCMWLANCore FirmwareLoaded = Yes (Wi-Fi works on 20H392 with the csr-access boot arg even though
  WL3_DRIVER isn't ported), no crash reports since boot. Haptics not checked: the phone has a passcode, so the
  syslog relay refuses until it's unlocked once. Not yet run on hardware: the install-path fixes, the corrected
  20H392 haptics patch, Rosetta install, Intel.
- 2026-12-02 (session wrap): **Stabilisation + end-user-ready + v0.1.1 released + iOS 17 off-phone research.**
  * Stabilisation sweep (3-agent review, verified): ~17 fixes across engine and app -- Stop button + clean Ctrl-C/
    SIGTERM stops; never block on a password prompt under the app; 20H392 haptics patch targeted the WRONG table entry
    (6s Plus is enum 108 on 20H392, not 104) -- now entry 108 -> sibling case (verified vs the real plug-in); Apple-apps
    card/health-check follow the selected iOS; system-apps crash fixed; resumable rootfs reinstall + Cryptex upload;
    capture re-run; install continues past app-staging; Finalize handles no-reclaim phones; 24 h confirm expiry; no
    reboot on a busy readiness check; timeouts/empty-mounts give messages not tracebacks; TSMC+20H392 clear message;
    boot refused during update; texts name the selected iOS.
  * End-user-ready: app bundles a pinned, checksum-verified CPython 3.12 + prebuilt signed on-device helpers (no Xcode/
    CLT/Homebrew); universal (arm64+x86_64); Apple Silicon runs Intel-only bundled tools via Rosetta with a one-click
    installer. Verified the packaged engine runs from an empty folder with PATH=/usr/bin:/bin (20 doctor OKs).
  * Release: v0.1.1 (Beta, prerelease) published at github.com/drift0x/plusra1n/releases/tag/v0.1.1 (built locally
    since GitHub had no mac runner; DMG verified 0.1.1/universal/signed). Removed ECID-bearing restore_*.log; repo
    identity cleaned to drift0x (rewrote 14 commits + tag).
  * **iOS 17 (A9) off-phone research** (docs/research/ios17/, src/plusra1n/kernel_ctrr.py): no LSE-atomic wall
    (measured); CTRR-disable patch written + tested vs the real ipad7b 17.7.11 kernel (16 sites); **milestone #1 solved
    on paper** -- RE of iBoot-7459.140.15 shows the monitor dispatcher does `cbz x0, skip` so a monitor-less kernelcache
    boots with NO iBoot patch; the task is a trailer-less (likely uncompressed rkrn) package of the CTRR-disabled 17
    kernel. Remaining = that one-boot packaging experiment, then ~270 anonymous SoC-driver bindings (boot-gated).
  * Not yet hardware-verified: the install-path fixes, 20H392 haptics correction, Intel, Rosetta, and any iOS 17 boot.
    Phone left running 16.7.16 (locked) after the earlier smoke test, then dropped off USB (tethered reboot while
    unattended); needs physical DFU to recover.
- 2026-12-02 (off-phone, "perfect 16.1/16.7.16"): **TSMC 16.7.16 target, WL3 not needed, Bluetooth and haptics
  re-analysed.** (1) `n66map-20H392` generated by `tools/derive_tsmc_target.py` (mapping proven byte-exact on the 16.1
  pair; J71s/J71t share kernel/ramdisk/OS/trust caches on 20H392; drift test added). (2) `WL3_DRIVER` is the only 16.1
  component 16.7.16 lacks, and it is redundant with `ioimageloader.debug.csr-access=1`. (3) Bluetooth: firmware is
  built into the iPad `BlueTool` ("Pinotnoir" BCM4350C5, MUR+USI); the logged failure was BlueTool not getting the
  Wi-Fi vendor from `AppleOLYHAL` while Wi-Fi firmware wasn't loading -- re-check on device
  (docs/research/BLUETOOTH.md). (4) Haptics: VirtualAudio is byte-identical on iPhone 8 and iPad 16.7.16, so part 2's
  "iPad build" theory is wrong; the port lacks the iPhone-only actuator data (`<board>_actuator_general.austrip`,
  `Haptics/`, `ButtonHaptics/`). Candidate experiment documented, not built (iPhone 8 actuator protection tuning on the
  6s Plus Taptic needs approval) -- docs/research/HAPTICS.md.
- 2026-12-02 (iOS 17, off-phone, continued): **First iOS 17 boot is built and one click away; three walls found and
  handled statically.** (1) `ios17-kernel` (targets n66ap-/n66map-21H461) builds a monitor-less, CTRR-disabled A9-format
  kernel from Apple's IPSW (partial download, byte-for-byte verified). (2) **A10-only CPU instructions**: 1010
  `msr pan,#imm` (UNDEFINED on the v8.0 A9, in exception entry -> silent death), PMC8/9, A10 HID bits etc.: 1053 sites
  neutralised (`kernel_a10cpu`, tools/derive_a10_cpu_sites.py); no LOR/VHE. (3) **Platform init**: only 18 phone DT
  nodes lose their driver, `arm-io` blocks the rest; DT17-1/2 alias arm-io -> AppleT801xIO and pmgr -> generic
  AppleBringUpPMGR, applied only to the kernel-swap bundle. (4) **Re-hosting** fallback: structural mapping re-finds
  90% (core) / 97% (PCIe) of the A9 drivers' private bindings in iOS 17 (FEASIBILITY §4's "0% by name" superseded);
  slot plan: S8000 -> AGXG9P, S8000PMGR -> T8010PMGR, TwisterErrorHandler -> HurricaneErrorHandler. App: Research target
  "iOS 17.7.11 Kernel test". Docs: docs/research/ios17/{A10_CPU,PLATFORM_INIT,REHOST}.md. Never booted.
- 2026-12-04 (iOS 17 SSH blocker, diagnosed off-phone, NO phone touched): why SSH never answers in 180 s after
  restored_external starts. Pulled the research ramdisk (`ramdisk.img4` from the `ios16-sshrd` bundle), mounted it
  read-only, disassembled restored_external and compared load commands. (1) The Mac error is 1550 lines of
  `kex_exchange_identification: read: Connection reset by peer` — a **zero-byte RST at kex**, the same signature seen
  transiently (2-3 probes) at the start of every good 16.x boot. Zero bytes before the SSH ident = a child forked then
  died **before writing anything** = a startup signal kill, same family as the launchd SIGILL / xpcproxy SIGTRAP already
  fixed. (2) restored_external = the SSHRD micro_inetd launcher; it reached "Running server" and calls
  `micro_inetd 22 /usr/local/bin/dropbear -i`: listen on device TCP 22, accept, fork, dup2 socket to 0/1/2, execv
  dropbear. The parent only reaps in SIGCHLD and logs nothing, so a dying dropbear is **silent** (that's why no console
  line). (3) execv is not failing (a failure would `perror("execl")` to the socket and ssh would see it), so dropbear
  starts and dies before output. (4) Decisive split: every binary that RAN under the iOS 17 kernel (launchd,
  diskimagesiod, syslogd, PurpleReverseProxy, restored_external) has a modern `LC_BUILD_VERSION`/platform 2; dropbear —
  the first legacy binary the chain execs — has `LC_VERSION_MIN_IPHONEOS 9.0` and NO platform (dbclient/ssh/wget same,
  7.0). restored_external is the control: an SSHRD tool exec'd by launchd that runs, because it is modern-stamped.
  Hypothesis: the iOS 17 exec/Mach-O load path kills a main binary with no `LC_BUILD_VERSION` platform; iOS 16 accepted
  `LC_VERSION_MIN_IPHONEOS`. (5) The engine's `build_kernel_swap_sshrd` copies `ramdisk.img4` verbatim, so dropbear
  stays legacy. **Proposed change #1 (DATA, RAM-only):** re-stamp dropbear to `LC_BUILD_VERSION ios 12.0 16.0` (==
  restored_external), re-sign ad-hoc keeping the `dropbear` identifier, add the new cdhash to the loaded trust cache;
  engine support to mirror `trustcache-extra.json` as a per-target `ramdisk-extra.json` applied only to the kernel-swap
  bundle. Verified off-phone the vtool+ldid flow yields a valid signed arm64 Mach-O with a new cdhash. Needs the phone
  in DFU to test → waiting for the user's go. Full write-up: docs/research/ios17/REHOST.md.
- 2026-12-04 (iOS 17, on hardware): **change #1 tested, no effect; real finding: the phone is not on USB at all.** Built
  the kernel-swap SSHRD with dropbear re-stamped (`ramdisk-extra.json` → vtool `LC_BUILD_VERSION ios 12.0/16.0`, ldid
  re-sign keeping `Identifier=dropbear`, new cdhash `8f02cd61…` auto-added to the trust cache; kernel raw 278a3f5c
  unchanged), booted RAM-only from DFU: SSH still silent for 180 s. While it ran, `ioreg -p IOUSB` on the Mac showed no
  Apple device (no vendor 0x05ac) and `irecovery` found nothing. **Correction:** the zero-byte `Connection reset by
  peer` is iproxy's no-device signature, so the earlier "dropbear forks and dies" reading was wrong; the blocker is that
  the phone never enumerates as a USB device. Engine: `apply_ramdisk_extra`/`restamp_binary`/`parse_cdhash` in
  sshrd.py (research kernel-swap bundles only), receipt field `ramdisk_restamped`, tests/test_ramdisk_extra.py; 431
  tests pass. Next: read the phone screen (`USB init done` vs `USB init FAIL` / `Unable to get USB device controller`
  / `Didn't find AppleUSBDeviceMux`), then the A9 USB device port under the iOS 17 kernel.
- 2026-12-04 (iOS 17, owner's screen photo of the same boot): the shim printed **`USB init FAIL`** with no
  "Unable to get USB device controller" and no "Didn't find AppleUSBDeviceMux". Disassembly of restored_external and the
  ramdisk's iOS 16 IOKit: `IOUSBDeviceDescriptionCreateWithType` first polls for a registered `IOUSBDeviceController`
  and returns NULL silently if none appears, so most likely **no USB device controller is registered** under the iOS 17
  kernel (fits the Mac seeing no Apple USB device). Same driver personalities and property names in both kernels
  (`AppleNubSynopsysOTGDevice` on `usb-device,t7000`), so it's a start/dependency failure of the A9 USB device port on
  the re-hosted kernel, not a renamed interface. Details: docs/research/ios17/REHOST.md.
- 2026-12-04 (iOS 17, off-phone): **root cause candidate for "no USB device controller": the NB1 USB patch was never
  ported.** The working 16.x SSHRD boots the ported 16.1 kernel, whose base D NOPs AppleEmbeddedUSB's
  `getProperty("no-pmu")` `cbz` so the arbitrator always publishes `AppleUSBCableType`. iOS 17 still has the `cbz` at
  0xfffffff0061fa1b8; the phone DT has no `no-pmu`, so nothing publishes the cable type, no `usb-device` nub, no OTG
  device driver, no controller. Change #2: a9-errata `nop_cbz` at that site (new checked kind; both boards), kernel
  raw f746db27 = booted 278a3f5c + those 4 bytes only; bundle rebuilt. Tests: errata shape pin updated; the re-host
  pin test restores the new site like the other later errata (pins unchanged). Not booted yet — needs DFU.
- 2026-12-04 (iOS 17, on hardware): **change #2 booted, no USB device.** USB watcher: DFU → Recovery during the chain,
  then nothing for ~3 min; SSH silent. The no-pmu NOP alone does not bring the A9 device port onto the bus (pending
  the screen read).
- 2026-12-04 (iOS 17): change #2 screen = `USB init FAIL` again, no panic. Built **diagnostic #3** (temporary): a
  `diag_brk` at 0xfffffff0061fb274 in AppleEmbeddedUSBArbitrator::updatePublishedNubs, on the path that runs only when
  a devicetree nub is actually created. Panic there = nubs publish, fault downstream (OTG driver/controller); same FAIL
  = no nub ever published, fault upstream. Kernel cf7674a6 = f746db27 + 4 bytes. 431 tests pass. Needs DFU.
- 2026-12-04 (overnight, off-phone): next steps prepared for both outcomes of iOS 17 diagnostic #3 (sites re-checked
  in the bytes). Panic at …fb274 → change #4: one-word rewrite at 0xfffffff0065a22d4 (`bl` lookup of
  `function-usb_500_100` → `mov x0,#0`), because AppleNubSynopsysOTGDevice::start waits forever for `/dock`, which
  AppleTriStar registers only after the D2255 PMU — and iOS 17 has no D2255 driver (16.1 has NT1). Skips the
  500/100 mA charger request (charger stays at default; no register writes). Same FAIL → diagnostic #4: `diag_brk` at
  AppleEmbeddedUSBArbitrator::registerPhy entry 0xfffffff0061fa538. Touch ID: stock 15.8.8 saves via the legacy SU
  path (cmds 6/7/28, restore 49/5) that 16.7.16 removed in both driver and libBKDM1; TOUCHID.md corrected (command
  tables differ). Next Touch ID step is a passive syslog capture for `0x2d`/`0x55`. Details: REHOST.md, TOUCHID.md.

### iOS 17 diagnostic #3 → Outcome A; change #4 built (2026-12-04)
Diagnostic #3 boot (RAM-only): held panic at the BRK, pc 0xfffffff0061fb274 (esr 0xf2001717). The arbitrator publishes
the usb-device nub, so change #2 works and the USB stall is downstream. Change #4 (diagnostic #3 removed, change #2 kept):
`AppleNubSynopsysOTGDevice::start` `function-usb_500_100` lookup → `mov x0, #0` at 0xfffffff0065a22d4 (the `/dock`
lookup waits forever because iOS 17 has no D2255 PMU driver to bring up AppleTriStar). Kernel raw 5e6a02db, 8 bytes
from the booted cf7674a6. Charger stays at its default limit; no power register writes. Awaiting boot. Details: REHOST.md.

### iOS 17 change #4 works: USB device mode up; SSH blocked by leaked log lines; change #5 built (2026-12-04)
Change #4 boot: the Mac sees `iPhone` (SSHRD serial) and usbmux reaches dropbear — first USB on the iOS 17 kernel. SSH
then fails after NEWKEYS (MAC incorrect, every algorithm). Captured with session keys: dropbear's packets are correct;
plaintext `… dropbear[pid:tid] Password auth succeeded …` lines are interleaved — iOS 16 libsystem_trace mirrors syslog to
stderr under the iOS 17 kernel and stderr is the socket. Change #5: dropbear's lazy `_syslog` import rebound to
`_getpid` (ramdisk-extra `rebind`, new `rebind_import`, tests). Kernel unchanged. Awaiting boot. Details: REHOST.md.

### iOS 17: SSH over USB works (change #5) (2026-12-04)
RAM-only boot of the re-hosted 17.7.11 kernel answered `PLUSRA1N_SSH_OK` (`Darwin 23.6.0 xnu-10063.142.1.703.8~1
RELEASE_ARM64_T8010 iPhone8,2`). Read-only check: USB arbitrator/OTG/mux and SEP manager registered; AppleTriStarBuiltIn and
AppleARMPMUCharger stuck `!registered` (no D2255 PMU driver on iOS 17), charger node busy. Details: REHOST.md.

### iOS 17: why logs mirror to stderr (2026-12-04)
The ramdisk's restored_external plist sets ACTIVITY_LOG_STDERR=1 / OS_ACTIVITY_DT_MODE=1 (inherited by micro_inetd →
dropbear); iOS 16 libtrace honours them unless `issetugid()` is true. Commpage ATM config ruled out (both kernels: +0x104,
value 0, same DT). Leading hypothesis: on iOS 16 launchd's system-persona spawn taints the job; on iOS 17 that persona is
missing (`kpersona … errno 3`), so the env applies. Artifact of iOS 16 userland on the iOS 17 kernel; the dropbear rebind
is enough. Details: REHOST.md.

### iOS 17 PMU: off-phone study — D2255 transplant is feasible (2026-12-04)
Workflow-verified: AppleD2255PMU fits the iOS 17 AppleD2365PMU slot (__TEXT_EXEC 3232 spare, __DATA 0 spare as on NT1);
every base class it inherits keeps slot count, slot meaning, object size and kalloc signature from 15.8.8 to 17.7.11; the
20H392 D2255 bindings rechain 100/100 to k17, with `_writeRegs`/`_readRegs`/`modReg` proven by string xref + D2365
vtable slot (0x5d0/0x5c8). New callback target 0xfffffff005f14498, TempSensor factory 0xfffffff005f1d1e0. Corrections
from the checkers: the DialogPMU base dispatches shutdown (0x400 |= 1, PMU off) and platform-function paths into D2255;
`_setLDO` entries 15-23 are bucks (cam0 clears 0x306 bit0 at init); iOS 17 has no SN2400 (tigris) charger driver, so
the charger IC stays on hardware defaults. Plan: off-phone O1-O6 (profile, build-failing identity gates, whole-body diff
of all 78 code pairs, close blocking open items, build P1 with TriStar/ARMPMUCharger/HDQ held back), then RAM-only
boots P1-P4 enabling one driver each, force-reset only, no sleep. Full plan: REHOST.md.

### iOS 17 userland bundle built (2026-12-04)
`ios17-kernel --userland 17` (kernel 38e3cee3: the SSH-working kernel minus the 4 iOS 16 MIG shims) + kernel-swap bundle
with the iPad 17.7.11 restore ramdisk/trust cache and the SSH payload (`userland17.json`, `fetch_userland17`). Preflight
clean. Awaiting a RAM-only boot. Details: REHOST.md.

### iOS 17.7.11 userland runs on the phone (2026-12-04)
RAM-only: re-hosted 17.7.11 kernel + iPad 17.7.11 restore ramdisk + SSH payload → SSH OK, `sw_vers` 17.7.11 (21H461),
N66AP. First iOS 17 userland on the iPhone 6s Plus. Details: REHOST.md.

### iOS 17 userland: `ioreg -l` panics in IORegistryEntry::setProperty (NULL ExpansionData) (2026-12-04)
The "dmesg hang" was the phone already panicked by the preceding `ioreg -l` (pc 0xfffffff0077ad608, NULL `[this+0x10]`
lock). An entry near IOResources is set on read without being initialised; bisect on the next boot. Details: REHOST.md.

### iOS 17: ioreg panic root-caused (2026-12-04)
Payload ioreg's uninitialised `-o` probe flag makes plain `ioreg` IOServiceOpen every entry under the iOS 17 userland;
opening CoreAnalyticsHub without its entitlement hits an Apple bug (failed initWithTask ignored → uninitialised client →
NULL deref in setProperty). Not our patches. Fix: patch the payload ioreg (one word) or use `ioreg -a`. Details: REHOST.md.

### iOS 17: ioreg fix confirmed; ramdisk helpers signed with entitlements (2026-12-04)
Patched payload ioreg: `ioreg -l` completes, no panic. Our helpers were SIGKILLed by iOS 17's Sandbox ("only launchd is
allowed to spawn untrusted binaries"); they are now signed with platform-application + container-required=false (new
prebuilts, verified on the phone). The bootlog helper for the installed 16.7.16 system gets the same entitlements.

### iOS 17 PMU P1 passed (2026-12-04)
The phone's D2255 PMU driver runs on the re-hosted iOS 17 kernel (RAM-only): AppleD2255PMU + PMURTC registered, boot stage 48,
no register read/write failures, RTC gives the real date, all held drivers stayed off, stable 10 min. Next: P2 (battery gauge).

### iOS 17: P3 passed (TriStar); SN2400 charger-driver plan (2026-12-04)
TriStar/Lightning registered on the D2255 PMU, power mode off without an accessory, stable. Off-phone SN2400 study (verified,
37/40 claims confirmed): transplant into AppleOrion like 16.x NT5 (dry run passes, 20/20 bindings rechained, walk 214/214).
The driver writes only input-side limits (regs 0x09/0x0d/0x10 via AppleARMPMUCharger slots 27/32, never with the charger
personality held), HDQ control (0x1d) and interrupt masks; never charge voltage/current/termination. Open: TempSensor factory
argument ABI (gate G7) before any boot. Steps B0-B3 in REHOST.md.

### iOS 17: SN2400 B1 passed (2026-12-04)
The phone's SN2400 charger-chip driver runs under iOS 17 (RAM-only, gated transplant into AppleOrion): registered with its 8
sensors; the PMU then registers its ~70 rail sensors; no errors; stable 10 min. Next: B2 (battery gauge).

### iOS 17: B3 passed — whole power chain runs (2026-12-04)
iOS 17's AppleARMPMUCharger registered on the phone with the transplanted D2255 PMU and SN2400 charger chip: usb adapter seen,
input suspended (Current 0, IsCharging No) as predicted with change #4 kept; no errors; stable 10 min. Charging = deferred P5.

### iOS 17: the phone charges (P5 S3, 2026-12-04)
With Apple's usb_500_100 lookup restored on top of the transplanted D2255 PMU + SN2400 and iOS 17's own charger driver, the phone
charged from the Mac for the 5-minute test: ilim 0→100→2100 mA as on 16.1, IsCharging Yes, gauge +0.5 A, 87→89 %, battery
28 °C flat, phone at room temperature. Next: explain ChargerConfiguration 1400→0, then 30/60-minute runs.

### iOS 17: 60-minute attended charging run passed (P5, 2026-12-04)
One hour from the Mac on the S3 kernel: clean constant-voltage taper at ≈ 4.28 V (gauge 4266 → 4280 mV), current 414 → 66 mA,
SoC 92 → 99 %, battery 27.2 → 28.5 °C peak (owner: felt fine the whole time), no monitor limit tripped, no resets, input limits stock (2100/2000 mA). The IC had not
yet terminated at 60 min (66 mA, FC 0). Charging under iOS 17 is considered sorted; next is the full-system plan.

### iOS 17 storage: PCIe stack re-hosted, E1 kernel built (2026-12-04, off-phone)
iOS 17 has no driver for the A9 PCIe root complex, so the NVMe storage is invisible. Study: iOS 17 also changed
AppleEmbeddedPCIE's layout, so the 16.7.16 AppleEmbeddedPCIE comes along (same-bundle replace) with AppleS800xPCIe and
AppleS8000PCIe (`ios17-kernel --pcie e1`, pcie-rehost.json, 468 bindings, gated). NVMe and baseband PCI are held so the first
boot (E1) can only enumerate the PCIe link, never touch NAND. Kernel raw 6d3a52ce. Next: E1 RAM-only boot.

### iOS 17: E1 passed, the storage link (PCIe) runs (2026-12-04, RAM-only)
AppleS8000PCIe active under iOS 17, the NVMe storage chip s3e (106b:2002) and the Wi-Fi chip (BCM4350) enumerate, AppleNVMeMMU and
the MSI controller attach; same tree as iOS 16.1. NVMe driver held, so no storage access. Stable 10 min, no errors.

### iOS 17: E2 passed, the storage is visible read-only (2026-12-04, RAM-only)
NVMe controller attached (NAND Ready), the 16 GB disk, GPT and APFS container partition visible; APFS, Effaceable, NVRAM-to-NAND
and raw-namespace writers held. iOS 16 before/after: NVRAM and storage identical.

### iOS 17 GPU: kernel stack built (2026-12-04, off-phone)
Off-phone checks: the iOS 16 GPU user-client interface is shimmable (49/50 selectors identical) and the A9 Metal driver can load
on iOS 17 with small shims (the iOS 17 compiler keeps the A9 backend). Built: R2 moved to free the GPU slot, a new
ADRP+LDR/STR fold in the engine, and `--gpu` (16.7.16 IOGPUFamily + AGXG5P + firmware). Not booted.

### iOS 17: the A9 GPU kernel driver runs (2026-12-04, RAM-only)
AGXAcceleratorG5P_C0 + AGXFirmwareKextG5P active under iOS 17, GPU powered, same properties as iOS 16.1 (AGXMetalA9 plugin,
6 cores). Stable, no heat. Next: the user-side Metal driver and a headless test.

### iOS 17 GPU userland, run 1: Metal's class data was broken by our extractor (2026-12-05, RAM-only)
The libraries now load from the /mnt1 memory disk. libobjc then aborted in Metal: the iOS 17 shared cache stores some class
method lists as a cache-only "list of lists", which our extractor mis-translated (7 classes). Extractor fixed, Metal re-extracted,
re-signed, trust cache updated. GPU not reached yet; next run needs a bundle rebuild and a RAM-only boot. Details: REHOST.md.

### iOS 17: Metal sees the A9 GPU and runs an empty job (2026-12-05, RAM-only)
With the fixed Metal, iOS 17's Metal opens the GPU ("Apple A9 GPU"), creates a command queue, completes an empty command buffer
on the GPU, and makes buffers and textures. The first copy (blit) job did not finish within 60 s; no kernel fault. Details: REHOST.md.

### iOS 17 GPU: blit with the in-process compiler crashes instead of hanging (2026-12-05, RAM-only)
Same boot, Metal.monolithic: the GPU setup steps pass again; the blit step now crashes (SIGSEGV) instead of stalling, which
points at the shader compiler path. metaltest is being given a stack-trace reporter for the next boot. Details: REHOST.md.

### iOS 17: first real GPU work on the A9 — blit passes (2026-12-05, RAM-only)
With the in-process shader compiler, a blit command buffer (buffer copies through GPU memory, a fill and a texture copy) ran on
the A9 GPU under iOS 17 and every byte came back correct (0.47 ms GPU time). The stock path waits for the compiler service,
which is not running. Compiling a shader from source still needs libGPUCompilerImplLazy.dylib. Details: REHOST.md.

### iOS 17: the A9 GPU passes the full Metal test (2026-12-05, RAM-only)
metaltest 30 pass / 0 fail: blits, compiling a shader from source and running it (4096/4096 correct), texture writes, and
GPU/CPU events. Uses the iOS 16 A9 user driver on iOS 17 Metal with the in-process compiler. Next for the GPU: the compiler
service under launchd and render pipelines once a display exists. Details: REHOST.md.

### iOS 17 display: route (c) chosen, two fixes needed before building (2026-12-05, off-phone)
Keep iOS 17's display driver (H9P) and graft the A9 parts into it; about 41 code words plus four small classes. Review found two
things to fix first: a real hold on the backlight driver (releasing the display driver could otherwise drive the backlight), and
a loader for the grafted classes. Details: REHOST.md.

### iOS 17 display B0': the backlight hold works (2026-12-05, RAM-only)
With D0 the backlight driver no longer loads (0 instances); the backlight chips' drivers, the display node and the GPU test
(30/0) are unchanged. New baseline for the display steps.

### iOS 17 display B1: the display power chip driver runs (2026-12-05, RAM-only)
Chestnut (from the iPhone 8 16.7.x kernel) attaches to the display PMU and starts; panel, touch and backlight stay held, so it
cannot write. GPU test still 30/0. Details: REHOST.md.

### iOS 17 display B2: panel driver present but held, nothing changes (2026-12-05, RAM-only)
Pinot is in the kernel but blocked from matching; it never loaded. Everything else as in B1; GPU test 30/0.

### iOS 17 display B3: the grafted display code loads without a panic (2026-12-05, RAM-only)
The four A9 display classes (in our carrier kext) and iOS 17's display driver load and register; the driver is still held off
the display hardware. Nothing else changed; GPU test 30/0. Next is B4: the display driver attaches.

### iOS 17: the display driver runs on the phone (2026-12-05, RAM-only)
After the graft fix, iOS 17's display driver (H9P with the four A9 classes) attaches to the phone's display hardware and starts:
framebuffer, parameter queues and all four A9 blocks are live; nothing panicked; GPU test 30/0. Next: B5, a colour-bar program.

### iOS 17 puts its first image on the phone's screen (2026-12-05, RAM-only)
A test program used iOS 17's framebuffer library to send colour bars through the iOS 17 display driver (with the grafted A9
blocks): the owner saw shaded green stripes, then solid green. The picture reaches the panel; the colours are wrong (green
channel only). Next: the colour stage. Details: REHOST.md "Display B5".

### iOS 17 display B5b: test bands pin the colour fault on the colour tables (2026-12-05, RAM-only)
Eight test bands appear sharp and in place; only the colours are off, and the grey ramp cycles through green, cyan, white and
red as it gets brighter. That is a colour lookup table overflowing, most likely iOS 17 writing 14-bit values into the A9's
13-bit tables. Next: confirm off-phone, then a 2-word fix.

### iOS 17 display B5c: the screen shows true colours (2026-12-06, RAM-only)
With the colour-manager fix (iOS 17 now loads all five colour tables, as iOS 16 does), black, white, red, green and blue show
correctly through iOS 17's display driver. Greys are still too bright; a 2-word precision fix is next.

### iOS 17 display B5d: correct colours on the phone's screen (2026-12-06, RAM-only)
With the 13-bit colour tables the test bands show true colours and a proper grey ramp: iOS 17 draws correctly on the iPhone 6s
Plus. Next for the display: frame-completion signals (the swap wait still times out), then panel driver, touch power, backlight.

### iOS 17 display: the frame does complete in the kernel (2026-12-06, RAM-only)
A kernel trace of one swap shows the A9 hardware signals "frame done" with the right frame number and iOS 17's display driver
accepts it within 5 ms. The missing piece is higher up: the completion never reaches the waiting program. Details: REHOST.md B5g.

### iOS 17 display B6: the panel driver runs (2026-12-06, RAM-only)
Pinot (the panel driver from the iPhone 8 16.7.x kernel) attaches to the panel and starts with no panic and no change on screen.
Next: B7 touch power, B8 backlight; the swap-completion study is in progress.

### iOS 17 display: frame completion works; the timeout was the test (2026-12-06, off-phone)
The kernel trace shows the frame completes and the waiting program is woken within ~13 ms. The test asked SwapWait to wait until
the frame was replaced by a newer one (mode 0), which never happens with a single frame; iOS 16 behaves the same. No kernel change.

### iOS 17 display B8b: the backlight driver runs (2026-12-06, RAM-only)
With one word changed (it no longer waits for the NVRAM service that stays off by design), iOS 17's AppleARMBacklight starts and
takes over the backlight at the same level iOS 16 uses (1526/2047, 163 nits). Panel, display and backlight drivers all run now.

### iOS 17 shows a splash screen, and frame completion reaches the app (2026-12-06, RAM-only)
A test program drew a plusra1n / iOS 17 splash and handed it to iOS 17's display driver; the "frame shown" confirmation came back
to the program (wait mode 1), confirming end-to-end frame completion on the A9.

### iOS 17 install planning: decisions (2026-12-06, off-phone)
Plan written (install from the proven 16.1 SSH ramdisk, iOS 17 replaces iOS 16 at disk1s8 after a typed DELETE approval; DFU restore
is the way back). Decisions: same presentation as iOS 16 (no identity changes, so the normal iPhone layout is expected), Secure
Enclave via the iOS 16 method with a RAM-only test first. Mac space freed (old 16.7.16 IPSWs and unpacked files). The next
groundwork run was stopped by an automated safety filter before doing anything; nothing changed.

### iOS 17: Secure Enclave test plan written, RAM-only (2026-12-06, off-phone)
docs/research/ios17/SEP_TEST_PLAN.md: the iOS 16 SEP method (phone's own 15.8.8 sepOS, gigalocker-init + seputil --load,
writable xART) under the iOS 17 kernel, with nothing written to storage. The SEP gets a copy of the xART file in a small APFS
disk image in RAM, on the E1 kernel (no NVMe driver, so no storage is reachable). Boot A copies xART read-only, Boot B runs
the test, Boot C checks the real xART byte for byte. Plan only; nothing run. Details: REHOST.md.

### iOS 17 install plan updated with the owner decisions (2026-12-06, off-phone)
The install plan now lives in the repo (docs/research/ios17/INSTALL_PLAN.md). Folded in: no identity changes (iOS 17 expected to
show the normal iPhone layout like iOS 16; T3 is a check, not a choice), Secure Enclave via the iOS 16 method with the RAM-only
SEP test (T2) before any write and gating it, Mac space done, a read-only P0 capture before T2, the review points (strictly
read-only P1, coarse before/after checks, E3/E4 own approvals, iBoot writes NVRAM), and links to the SEP plan, the storage-hold
design and the trust-cache v2 code. The 16.7.16 install media is still on the Mac (no-loss way back kept). Details: REHOST.md.

### iOS 17 install: storage-hold design (2026-12-06, off-phone)
docs/research/ios17/STORAGE_HOLD.md: which storage writes stay blocked at each step and why. Held for good (a restore can't
undo them): NVMe format, namespace changes, storage-chip firmware commit and its update/EAN user clients (new refusal holds
H8a-e), the firmware namespace, the raw-namespace writer (H5c), the modem (H2). Released one per attended boot: APFS read-only
attach (new H6) at E3, NVRAM reads at S3, writable APFS at S4, Effaceable reads behind a write filter (new H9) at F1. During the
install only the iOS 16.1 SSH ramdisk writes, and only disk1s8. Finding: the GPU/display test kernels use `--pcie e2`, where the
NVMe driver runs with those irreversible paths not yet blocked; proposed `e2n` (= e2 + H1) for every boot that doesn't need
storage. Design only, no kernel change. Details: REHOST.md.

### iOS 17 install: trust-cache v2 support (2026-12-06, off-phone)
The iOS 17 system's trust caches are version 2 (24-byte entries with a launch-constraint category); our tool only handled
version 1. New src/plusra1n/trustcache.py reads v0/v1/v2, adds entries and merges several caches into one (the install needs
one merged cache). Existing v1 output is unchanged. The real 21H461 OS, SystemOS and AppOS caches merge with no conflicts into
2583 entries. 600 tests pass (2 skipped). Not yet wired into an install build. Details: REHOST.md.

### iOS 17 SEP test, run 1: stopped before the load — RAM xART image only mounts read-only (2026-12-06)
Boot A (16.1 SSH ramdisk, read-only): xART copied twice (hashes match, 6 MiB), Preboot sepOS = capture (354e1723…), NVRAM saved
(old obliteration history entries only, no oblit-inprogress, no sep.art). Boot B (iOS 17, E1 kernel, now raw 70dde81a: the R2
slot move of 2026-12-04 changed the E1 hash): no NVMe, no storage; sep-booted No; host UUID matches; hdik attaches the RAM image.
But iOS 17 refuses to mount it read-write (Permission denied at /mnt7, /mnt6, /mnt2); read-only works, and System Policy denies
unmounting it. Abort rule hit before gigalocker-init / --load: the SEP was never started. Nothing on storage was reachable.
Next (off-phone): find what refuses the read-write disk-image mount on iOS 17. Details: REHOST.md.

### App: every iOS 17 experiment wired in; app reinstalled; SEP mount study blocked (2026-12-06, off-phone)
- App (Boot → Experiments): 15 iOS 17 kernel tests (iOS 16 userland, SSH, power, storage link, storage read-only, GPU kernel
  only, GPU, display steps 0-6, display all drivers) and 11 test cards (GPU Metal blit / compile, display probe, colour bands,
  splash, battery reading, charging monitor, SEP test 1 capture / 2 run / 3 check). Each card builds its kernel and boot
  bundle on the Mac, imports the private test files, waits for DFU, boots, then runs its test. N66AP only.
- Engine: new `ios17-test` command (import, status, gpu, display, battery, charge, sep-capture, sep-run, sep-verify);
  test-program sources in tools/ios17-tests (binaries stay private, pinned by cdhash). 5 new unit tests; full suite passes.
- Installed app replaced with a local build of the repo; it re-synced ~/Plusra1n from the repo (checked first that the repo
  engine was a strict superset; backups kept in the research folder).
- Kernel-build check: all 15 configurations build cleanly; every one that was booted before reproduces its hardware-tested
  build exactly (storage link 70dde81a, GPU 32ff35b2, display d3 11150e26, d4 9986fe2f, d5 51c4bf7a, all drivers 010a25b4).
  Updated app installed; its engine imported the test files (all 20 pinned programs match). Nothing booted on the phone.
- The off-phone study of why iOS 17 refuses the read-write mount of the RAM xART image was stopped by an automated safety
  filter (4 of 6 agents); the two finished ones disagree (APFS device-writability vs Sandbox policy), unverified. Not continued.
  Details: REHOST.md.

### Owner decision: iOS 17 SEP-less first (2026-12-06)
The SEP test no longer gates the iOS 17 install. iOS 17 will be installed and booted without the Secure Enclave first: the
text-only boot from storage (already SEP-free), then a home-screen attempt with a temporary data area in RAM (iOS 16's
encrypted data area stays unmounted and untouched; nothing is saved between boots; no passcode, Keychain or Touch ID). The SEP
comes back once the RAM-only SEP test passes. Plan updated (INSTALL_PLAN.md decision (e), new rung F3-noSEP). App: new top-list
entry "iOS 17.7.11 full system (SEP-less)", marked Planned until iOS 17 is installed. Next: the off-phone install prep.

### iOS 17 install media ready (M1/M2, 2026-12-06, off-phone)
New `prepare-install17`: downloads only what the install needs from Apple's iOS 17.7.11 IPSW, checks each file against
Apple's manifest, and decodes the system image straight to the raw container the installer writes (no 2x-space conversion;
decoder tested: output mounts, files identical, fsck OK). Result in ~/Plusra1n work: root.dmg 6.17 GB, SystemOS archive
1.19 GB (debug symbols left out), AppOS archive, three trust caches. Mac free space now ~13 GB. Nothing touched the phone.

### iOS 17 install: merged system trust cache (M3, 2026-12-06, off-phone)
The three iOS 17 trust caches (system, SystemOS, AppOS) merge into one: 2583 entries, 62,016 bytes, no conflicts; written with
the install media. Boot-specific extras get added when the boot-from-storage bundle is built. Full test suite: 607 OK.

### iOS 17 installer written (install prep step 2, 2026-12-06, off-phone, not run)
New `install17` command (rootfs / cryptex / check / all) installs iOS 17.7.11 into disk1s8 from the iOS 16 SSH ramdisk
that last wrote this phone. Correction to the plan: that is the 16.7.16 ramdisk (target 20H392: it made disk1s1's
placeholder and wrote 16.7.16), not the 16.1 one. One approval: the typed DELETE disk1s8 (it says iOS 16 will no longer
boot from storage). The space check runs again after the old system is deleted, before anything is created (iOS 17 needs
about 11 GB with a 1 GB margin). Afterwards: the installed version must read 17.7.11 (21H461). Preboot and finalize are
read-only checks. Not run; nothing touched the phone.

### iOS 17 first storage boot: startup changes built (W3 part 1, 2026-12-06, off-phone)
iOS 17's launchd startup list (identical to the restore ramdisk's) is patched in place: data-volume mounts, keybag, data
protection, fsck, obliteration, the NVRAM auto-boot write, accessory and software-update early boot now run a do-nothing
program; the first data mount runs our early-boot program instead (RAM /private/var with the system's 0.6 MB skeleton, then
SSH on port 22). Tested on the real launchd: same length, only those 11 tasks change, entitlements kept. iOS 17 starts its
services from a signed list, so SSH is started by the early-boot program. Nothing installed or booted yet.

### iOS 17 installer: first-boot changes step (W3 part 2, 2026-12-06, off-phone, not run)
`install17 patches` adds the SSH tools, dropbear (prepared the same way as on the iOS 17 ramdisk) and the two boot
programs to disk1s8 without overwriting anything iOS 17 already has, and swaps in the patched launchd (original kept as
launchd.orig). Built and checked on the Mac (39.7 MB payload; builds reproduce the same hashes). Not run on the phone.

### iOS 17 storage hold H6 built; e3 kernels (2026-12-06, off-phone, not booted)
New kernel variant `--pcie e3`: iOS 17's APFS may now attach the storage container, but only with hold H6, which makes every
APFS container read-only (it reports "hibernate unlock", so APFS refuses read-write). Everything else stays held as in e2.
Builds: e3 power/storage kernel 50be2978, and e3 with GPU + display (all drivers) 785f4d8b (the display graft re-derived
on the e3 input gives an identical profile, so that input was approved). Not booted. Still open before E3 on the phone:
the plan's trace that APFS writes nothing before it marks the container read-only.

### Owner decision: go ahead on H6 alone (2026-12-06)
No paper trace of iOS 17's APFS attach before the first on-phone storage test. Instead: read-only backup (P0), the RAM-only E3
boot watched for any write line (stop on the first), and a comparison from the iOS 16 ramdisk. Accepted worst case: a DFU
restore that erases the data area. INSTALL_PLAN.md decision (f).

### iOS 17 boot-from-storage bundle (M6, 2026-12-06, off-phone, never booted)
`build ios17` makes the bundle that starts iOS 17 from disk1s8: the e3 kernel (APFS read-only) with its devicetree and SEP
from the iOS 17 kernel-swap bundle, an iBEC with the full-system arguments (rd=disk1s8) plus the two iOS 17 iBEC patches, and
a trust cache of the merged system caches plus the four first-boot programs. `boot ios17` sends it (no ramdisk) and waits for
SSH. A Mac-only dry build worked end to end (2587 trust-cache entries); it used placeholder program hashes, so it was set aside
unbooted. The real bundle can only be built after the install. Also: two pin tests updated for e3; full suite OK.

### iOS 17 E3 passed: iOS 17 sees the phone's storage read-only and changes nothing (2026-12-06)
P0 (16.7.16 ramdisk, read-only): layout as expected (disk1s1-s8), 4.78 GB free, iOS 16 system ≈ 7.8 GB, so iOS 17 (≈ 11 GB with
margin) fits after replacing it. E3 (iOS 17 e3 kernel, RAM-only): APFS attached the container with H6 ("hibernate-lock mount,
mount r/o"), listed all 8 volumes, mounted none, no write/TRIM/cleanup lines. Back on the 16.7.16 ramdisk: layout, free space,
xART, Preboot, NVRAM and the container header all identical to P0. Next: the install (typed DELETE disk1s8).

### iOS 17.7.11 installed on the phone, replacing iOS 16 (2026-12-06)
With the owner's go, `install17 all` from the 16.7.16 SSH ramdisk: deleted the 16.7.16 system (disk1s8), re-checked space,
created disk1s8, wrote and verified iOS 17.7.11 (21H461), added both Cryptexes and the first-boot changes. One stop on the
way: the 16.7.16 ramdisk has no `tr`, used by a size check; fixed and the last step re-run (launchd had not been touched).
Read-only check passed (install 88fc0bcd). Storage-boot bundle built (e3 kernel 50be2978, 2587 trust-cache entries). Data,
xART, Preboot and the other volumes were not written. Next: the first iOS 17 boot from storage (text only, SSH).

### iOS 17 booted from storage, hit the planned root-seal blocker (F0, 2026-12-06)
First boot of iOS 17 from the phone's own storage (disk1s8). It started, found disk1s8, mounted it as the root system and
read it, then stopped at Apple's sealed-root check with a held panic: "rootvp not authenticated after mounting @bsd_init.c:974"
(photo F0-panic.jpg). This is blocker B2 from the plan, and reaching it means the install, the storage-boot bundle and H6 all
worked (APFS mounted root read-only, no SEP, RAM /var not reached yet). The phone is fine (force reset recovers; DFU restore
always available). Fix (next): the iOS 16 port already neutralises this same check in kernel_base.rootful(); the iOS 17 kernel
doesn't carry it yet, so add the iOS 17 equivalent to the e3 kernel and boot again.

### iOS 17 e3: sealed-root (rootvp) neutralisation added (B2/F0 fix, 2026-12-06)
Host-side only: `kernel_rootful_17` ports the three iOS 16 `kernel_base.rootful()` sites to the 21H461
kernel and applies them on `--pcie e3` (after H6). Pattern-matched finder anchors on the same unique
error strings as `tools/derive_base_sites_chained.rootful_sites`; pins live in
`profiles/targets/n66ap-21H461/rootful-17.json` (shared with n66map).

Disassembly evidence (k17.raw / kc17.raw, sha256 5c0822a78a10…):
* XNU bsd_init: string "rootvp not authenticated after mounting" at 0xfffffff007077432; panic `bl` at
  0xfffffff0075ebc30 (F0 photo). The auth call is `blr x8` at **0xfffffff0075eb9a4** (inline VNOP_IOCTL,
  w10 = 0x80046833) followed by `cbnz w0` at +4 into that panic block → patched to `mov x0, #0`.
* APFS "not allowed to mount as root": `cmp x0, x8` at **0xfffffff006728800** / `b.eq` at +4 → `cmp x0, x0`.
* APFS "Updating mount to read/write mode is not allowed": `tbnz w0, #14` at **0xfffffff0067338f8** → `mov w0, #0`.

`boot ios17` now requires the kernel stage to carry the three-site rootful record. Next on phone: rebuild
the e3 kernel (`build ios17 --pcie e3 …`), rebuild the storage-boot bundle, `boot ios17`. Expect to pass
B2 and stop at the next planned blocker (B3 launchd / B4 libignition / RAM /var), still with H6 on.

### iOS 17 F1 overnight adversarial review (2026-12-06 → 2026-12-07, host-side only)
F1 boot (e3 + rootful, no GPU/display): DFU→bootx completed, SSH timed out at 180 s, phone **blank**.
No phone writes overnight. Full write-up: `/workspace/ios17-probe/OVERNIGHT-2026-12-06.md`
(mirrored under `~/Developer/plusra1n-research/ios17/overnight/`).

**What the artifacts actually say**
* F0 kernel `50be2978…` (prev-32/34) vs F1 `26b3145bc333…`: **only the kernel** changed in the
  storage bundle (iBSS/iBEC/DT/SEP/trustcache sha256s identical).
* F0 had **36/36** fb-ladder hooks including `io_panic` and painted the held rootvp panic. F1 had
  **0/36** (`fb_marker: null`) — diagnostically blind.
* Decoded F1 *booted* `kernelcache.img4` raw: all three rootful sites **PATCHED** at the pinned VAs;
  H6 still `mov w0,#1; ret`. So "patches missing from the image that was sent" is false.
* `apfs_rw_tbnz` does **not** fight H6 (different APFS paths; confirmed by disasm).

**Hypotheses pressure-tested**
* "Blank = still at B2 / need display graft to see panics" — **disproved** as primary (F0 painted
  without GPU/display via fb-ladder; stock `-v` + `panic-wait-forever=1` should also paint if the
  same panic hit with vinfo up, which F0's full text proved).
* "F1 cleared B2 and hung later" — **survives** as leading theory; needs a visible on-phone boot.
* "Mac still Recovery after F1" — **unresolved** (not in the boot log); do not treat as fact.

**Host fixes that survived (committed)**
* e3 builds auto-enable `--fb-ladder` (panic text + checkpoint bands).
* `build ios17` refuses a kernel without `fb_marker.panic_text`.
* `boot ios17` SSH timeout soft-probes `irecovery -q` and records `post_boot_usb_mode`.

**Not done (speculative):** forcing GPU/display on the next diagnostic boot, releasing H6,
changing rootful sites, 16.7.16 Setup patches.

**Best next on-phone boot:** rebuild e3 (`--pcie e3 --pmu --sn2400 --charging --userland 17`;
ladder is automatic) → rebuild storage bundle → `boot ios17`. Interpret rootvp text (H2 dies) vs a
new panic vs bands-then-blank vs SSH.

### iOS 17 F1 visibility review, second pass (2026-12-07, host-side only): F1's kernel never ran
Corrects the first-pass entry above. **F1's `kernelcache.img4` has no KPP monitor trailer after its LZSS stream**
(F0's has the 49,152-byte patched 16.7.16 monitor). The F1 kernel was built with the CLI defaults
(`ios17-kernel --pcie e3 --pmu --sn2400 --charging --userland 17`, so `--trailer none` and no ladder). The build log
says "kernel ready (lzss, trailer none, …)". The iBoot-7459.140.15 iBEC refuses such an image and drops straight back
to Recovery with a blank screen (hardware 2026-12-02, IBEC_NO_KPP.md). Census: every one of the 28 kernel-swap bundles
since 12-04, plus F0, carries the trailer; only the 12-06 21:57/21:59 builds do not. Everything else in the img4 matches
F0 (tag `rkrn`, IM4M, adler32 valid, same decompressed size).
* "F1 cleared B2 and hung later" is **not supported**: F1 tested nothing past iBoot. B2 (rootful-17) is still untested.
* `kex_exchange_identification: read: Connection reset by peer` is produced by the Mac's own iproxy. It accepts the
  connection, finds no usbmux device or listener, and closes. Reproduced on the Mac with a throw-away iproxy while the
  phone was in DFU. All 62 F1 probes hit it, starting 0.25 s after bootx. It carries no information about the phone.
* No port mismatch: `boot ios17` uses its own `iproxy 2222 22`, and dropbear listens on 22. The 2223/2244/2299 iproxys
  are separate listeners.
* The first-pass claim that stock `-v` + `panic-wait-forever=1` would paint a panic is wrong. With `debug=0x2014e` a held
  panic is backlit-blank (2026-11-30 H7). Only the fb-ladder `io_panic` renderer paints, so the ladder is required.
* The ladder and the rootful words are byte-disjoint (F0↔F1 diff). Predicted e3+ladder+rootful raw: `2b46d857…` (unpinned).
* SSH payload on disk1s8 checked read-only: dropbear host keys, `/bin/sh`, and the alpine root hash in the 17 root, plus
  `/private/var/{run,root,tmp}`. Open: standalone `dropbear -E -p 22` from a boot task has never run on 17.

Host fixes (tests: `tests/test_f1_visibility.py`):
* `--pcie e3` (lzss) turns on `--trailer monitor16` automatically.
* `build ios17` refuses a kernel stage without monitor16, then checks the bundled image bytes.
* `boot ios17` checks the bytes it will send before DFU or `--plan` (F1's bundle is refused).
* `boot ios17` records a once-per-second `ioreg -p IOUSB` timeline from bootx (`usb_timeline`, with a verdict):
  Recovery throughout = bootx refused; off USB and never back = the kernel ran and stopped before USB (or holds a panic);
  a normal Apple device without SSH = userspace.

Next boot F2 (exact commands and the outcome table are in
`/workspace/ios17-probe/OVERNIGHT-2026-12-06-visibility.md`):
1. `ios17-kernel --trailer monitor16 --fb-ladder --userland 17 --pmu --sn2400 --charging --pcie e3`
2. `build ios17 --replace`
3. `boot ios17 --plan`
4. `boot ios17`, filming the screen.

### iOS 17 userspace review: launchd would panic on the first replaced boot task; fixed in the build (2026-12-06, host-side only)
Overnight adversarial pass over the userspace chain after the root mount (launchd F0 list, cryptex/ignition, dyld cache,
trust cache, first-boot programs). Each claim was attacked first and kept only after two independent checks. Nothing was
booted or written. Evidence and the on-phone plan: `/workspace/ios17-probe/OVERNIGHT-2026-12-06-userspace.md`.
* **Blocker found (fixed in code, not yet on disk1s8).** iOS 17 launchd spawns each boot task suspended, requires
  CS_PLATFORM_BINARY, then compares the task's code-signing identifier with `CSIdentityOverride` or else
  `com.apple.<program basename>`. A mismatch calls reboot(RB_PANIC) ("code signing identity mismatch for a boot-task").
  Our programs are signed `com.plusra1n.plusra1n-noop` / `com.plusra1n.plusra1n-earlyboot`, so all 11 replaced tasks
  mismatched. The first one to run is `fsck` (the root is read-only), so the boot would have panicked before SSH.
  Check 1: the task runner in the 17.7.11 launchd. Check 2: all 20 Apple boot-task binaries in the 17.7.11 root are signed
  exactly as the rule predicts, including the two overrides (init_data_protection = com.apple.seputil, xpcroleaccountd =
  com.apple.xpc.roleaccountd). Fix: `patch_config` sets `CSIdentityOverride` on every replaced task to the identifier
  `build_programs` signs with (`program_identifier`). The patched list now pads with spaces instead of an XML comment,
  keeps the stock `</plist>\n` ending, and fits with 628 bytes spare. Simulating the check against the real signed binaries
  gives 0 mismatches (the deployed F0 launchd has 11). Tests: `tests/test_boot17.py`.
* **To deploy** (owner go needed: it writes disk1s8 from the iOS 16 SSH ramdisk): run `install17 patches`, then
  `build ios17 --replace`. The bundle takes launchd's cdhash from the install17-patches record. The programs' cdhashes do
  not change; launchd's does.
* Survived two checks:
  * The trust cache covers dyld, launchd (stock and F0), every boot-task binary, mount_tmpfs, xpcproxy, the two programs,
    dropbear, launchd.plist.sig and all 55 dyld-cache files.
  * The dyld and launchd on disk1s8 are the very binaries (same cdhash) that ran on the A9 in the RAM userland-17 boots.
  * No reachable A10-only (CRC32, RDMA) userland code. The 17.7.11 cache scanned per image (`__text`, 3351 images)
    against the A9-proven 16.1 cache: every CRC32/RDMA/FCMLA hit is data or dead bytes after a `br`. LSE appears only in
    libSystem's runtime-selected variants, at the same counts as 16.1, and in A12+-only frameworks.
  * Cryptex/ignition failure is not fatal for pid 1. dyld halts only on EIDRM/EBADEXEC, and the cache is on the root.
  * sysstatuscheck exits 1 with an empty /var (no `sysstatuscheck_should_check`), so RebootOnSuccess does not fire.
  * libxpc's plist tokenizer skips whitespace and comments between tags.
* Open (each needs the phone):
  * fips (cc_fips_test, RequireSuccess) has never run on A9 under 17.
  * launchd_cache_loader (RequireSuccess) has never run under 17 here.
  * usermanagerd --init (synchronous) could block with no SEP. SSH would already be up by then.
  * A detached dropbear started by a boot task has not been tested.
