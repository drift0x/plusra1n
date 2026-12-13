# 78 — Cellular modem (baseband) on the iOS 17 storage boot: research and plan

> **EXPERIMENTAL (iOS 17).** Mac only so far: no DFU, no phone write, nothing booted for this plan. Written 2026-12-11,
> about 11:00–11:20 AM ET, after the S2 boot reached Setup with Wi-Fi and a working keyboard.

## Why

Setup's activation fails on the phone before any request is sent (77-s2-boot.md, "Activation"): `BBNotAnswering`, "No
IMEI in CT mobile equipment info dictionary", MobileActivation "Failed to copy ingest data". The activation request
needs the phone's IMEI, which only the cellular modem provides, and the modem is held off on every iOS 17 boot. Goal:
bring the modem up so the phone's own IMEI is available and Apple's servers can activate it normally. **Never flash the
modem** (owner rule: peripheral firmware updaters stay blocked).

Labels: **PROVEN** = read in the binaries / images / logs; **SUPPORTED** = strong static evidence; **GUESS**.

## 1. What is already there (findings, 2026-12-11)

- **Kernel drivers: present, no transplant needed (PROVEN).** The iOS 17 kernel we boot (k17, iPad 7 `ipad7b`) carries
  `com.apple.driver.AppleBasebandN71`, `AppleBasebandPCI`, `AppleBasebandPCIMAVControl`, `AppleBasebandPCIMAVPDP`, the
  same four the iOS 16 plan (docs/research/CELLULAR.md) had to transplant from the iPad Pro 9.7". Match strings
  `baseband,n41` and `baseband-pcie` are in k17; the phone's devicetree has `/device-tree/baseband` (`baseband,n41`) and
  `/arm-io/apcie/pci-bridge2/baseband-pcie`.
- **Two holds keep it off (PROVEN):**
  - devicetree `P1-hold-baseband` (`baseband,n41` -> `baseband,h41`; enabled, `requires_pmu`): a staged PMU hold
    ("Re-enable one per later step"; Lightning and the gauge were released this way). AppleBasebandN71 would drive PMU
    GPIOs `pmu_exton`, `bb_ldo`, `bb_on` (modem power) and enable PMU IRQ 0x31.
  - kernel `kernel_pcie_17` hold **H2** (`AppleBasebandPCI` IONameMatch `baseband-pcie` -> `baseband-hold`). The PCIe
    re-host already rebinds AppleBasebandN71's port-control import (+0x1f8), so the kernel side was prepared for this.
- **PCIe today (PROVEN, S2 kernel log):** only port 0 (NVMe, `pci-bridge0/s3e`) and port 1 (Wi-Fi, `dart-apcie1`)
  come up; nothing on `pci-bridge2`.
- **Userland: full cellular stack in the iPad image (PROVEN, 21H461 root.dmg):** CommCenter (26 MB), `abm-helper`,
  AppleBasebandManager / AppleBasebandServices / ABMHelper frameworks, WirelessRadioManager, DumpBasebandCrash.
  launchd cache: `com.apple.CommCenter` (cellular) loads with `_LimitLoadToDeviceTree: baseband`, the non-cellular one
  with `_LimitLoadFromDeviceTree: baseband`. Our hold renames only the compatible, not the node, so the cellular
  CommCenter already runs on our boots and sees no modem (SUPPORTED; check its process on the next boot).
- **Modem firmware IS on disk1s8 (PROVEN): `/usr/standalone/update/Mav13.Release.bbfw`.** The 21H461 manifest
  (`iPad7,5`) names `Mav13-11.00.01.Release.bbfw`; the iOS 16 iPad Pro 9.7" (same modem family as the 6s, whose kernel
  driver is called AppleBasebandN71) used `Mav13-10.00.00`. So **Mav13 is this phone's modem family** and the file on
  disk1s8 is newer than what the modem has run since its iOS 15.8.8 restore (exact current version: open, M2). This is
  the main risk below.
- bbmasks: only `J72b_*.dmc` (iPad 6) in the image; the phone's `N66_*.dmc` are in the 15.8.8 IPSW (diagnostic log
  masks only; optional).
- **Baseband Data volume:** `/dev/disk1s4  Baseband Data` exists in the phone's container (sep-check volume roles).
  On a normal iPhone it is mounted at `/private/var/wireless/baseband_data`. Under H6 every NVMe volume stays read-only;
  nothing mounts it on our boots today.

## 2. Risks, worst first

| # | Risk | Why | Guard (before any boot) |
|---|---|---|---|
| R1 | **Modem flashed** with Mav13-11.00.01 (irreversible; a failed flash could lose the IMEI/calibration for good) | AppleBasebandManager may update a modem whose version differs from `/usr/standalone/update/Mav13.Release.bbfw` | M1: read ABM's update decision; then a hard block (e.g. the firmware file not visible to it, and/or ABM's update entry held) plus stop lines on any update/flash log line. Owner decides the exact block. |
| R2 | PMU rails | AppleBasebandN71 switches modem power GPIOs on the D2255 | Normal iPhone behaviour; PMU driver proven since P1/P5. Watch PMU faults; stop on any. |
| R3 | NVMe writes via Baseband Data | ABM/CommCenter may want `baseband_data` writable | H6 keeps NVMe read-only; never mount disk1s4 rw. M4: what ABM needs there. |
| R4 | PCIe port 2 bring-up on the re-hosted S8000PCIe | first time the modem port links under iOS 17 | RAM-only effects; a stuck link is a hang, force reset. Watch link/AER lines. |
| R5 | Apple's activation server refuses iOS 17.7.11 on `iPhone8,2` | not a shipped combination | Unknown until tried; not fixable from the phone side. |

## 3. Mac-only research before any phone step ("M" = Mac-only item, not "modem")

- **M1 AppleBasebandManager update path (blocks everything else).** In the 21H461 shared cache: when ABM decides to
  update the modem at boot, which file it reads (`/usr/standalone/update/*.bbfw`?), which version checks it makes, and
  every log string on that path (for stop lines). Outcome: the exact block to propose.
- **M2 The modem's current firmware version.** From the iPhone8,2 15.8.8 BuildManifest (a manifest-only fetch) or the
  phone's own records; compare with Mav13-11.00.01.
- **M3 Kernel bring-up.** AppleBasebandN71's PMU GPIO functions on this devicetree (`function-*` on the baseband node),
  the PCIe port-2 enable path through the re-hosted AppleS8000PCIe, and AppleBasebandPCI/MAV attach order.
- **M4 Baseband Data.** What CommCenter/ABM read or write under `/private/var/wireless/baseband_data`, and whether IMEI
  is available without it (QMI DMS from the modem itself is expected).
- **M5 Activation ingest data.** Read `createTunnel1SessionInfo` / "Failed to copy ingest data" in mobileactivationd to
  list everything it needs besides the IMEI.

## 4. Steps after the research (each needs the owner's OK; same cycle as S2)

1. Build: release devicetree `P1-hold-baseband` and kernel hold H2 for a new stage, with the R1 block and new stop
   lines in sep-check; disk1s8 changes (if the block needs any) only with typed approval.
2. One storage boot (S2 + modem): read-only checks — kernel attach lines, CommCenter's modem state and IMEI (logs),
   no ABM update line, NVMe xid unchanged, NVRAM unchanged.
3. If the IMEI is present: Setup's activation, on Wi-Fi, with the owner at the phone.

## 5. Status

### M1 result (2026-12-11, ~11:00-11:15 AM ET; 21H461 binaries, Mac only)

Sources: AppleBasebandManager, ABMHelper, AppleBasebandServices and libBBUpdaterDynamic extracted from the 21H461
shared cache (an earlier session's extraction, checked file-for-file against our cryptex's cache), and CommCenter from
root.dmg (read-only).
- **The flash and erase commands live only in `libBBUpdaterDynamic`** (PROVEN): its command names include `UpdateMain`,
  `UpdateGold`, `EraseEFS`, `SyncCalibration`/`SyncStatic`/`SyncDynamic…`, `ProvisionQuery`, `CopyIdentifier`,
  `GetNonce`, `BootMode`. Its log text is restore-oriented ("proceeding with restore", "Found the APTicket key in
  updater options"): a flash needs a personalized ticket that only the restore flow obtains (SUPPORTED).
- **On a normal boot nothing calls those commands** (SUPPORTED): no binary in /usr/sbin, /usr/libexec or /usr/local
  links the library; ABMHelper uses BBUpdater only for crash-dump options ("Failed: Setting CoreDump options for
  BBUpdater"); CommCenter has no BBUpdater command strings. `/usr/standalone/update/Mav13.Release.bbfw` is the update
  payload the restore/update flow uses.
- **Reachable on demand:** CommCenter's settings key `kCTBasebandSettingsEraseEFS` (a client request, e.g. a reset in
  Settings) and its `handleBasebandFirmwareDead_sync` path. So: **no Settings resets on modem boots**, and a stop line on
  any EraseEFS / Update* / Sync* updater log line.
- Proposed hard block anyway (belt and braces; owner decides): move `Mav13.Release.bbfw` aside on disk1s8 before the
  first modem boot (reversible, typed approval), so no path on the phone has a firmware image to write.

### M2 result: the modem runs Mav13-12.00.00 (PROVEN)

The phone's own `iPhone_5.5_15.8.8_19H422_Restore.ipsw` (inputs/ipsw, `iPhone8,2`) carries
`Firmware/Mav13-12.00.00.Release.bbfw`, the firmware its last restore put on the modem. The file on disk1s8 is
`Mav13-11.00.01` (21H461, iPad7,5): **older**, so any update attempt would be a downgrade. Same family (Mav13).

### M3 result: the devicetree side is complete (PROVEN, phone dtb n66ap-20B82)

`/device-tree/baseband` (`baseband,n41`, `device_type baseband`) has PMU GPIO functions on the D2255
(`/arm-io/i2c0/pmu`, `pmu,d2255`): `pmu_exton` GPIO 1 (+ `pmu_exton_config`), `bb_on` GPIO 2, `bb_ldo` GPIO 0xe; SoC GPIOs
(`/arm-io/gpio`, `gpio,s8000`): `bb_rst` 0x48, `radio_on` 0x8c, `coredump` 0x93, `reset_det` 0x79, `bb_ap_time_sync`
0x77; interrupts SoC GPIO 0x79 and PMU IRQ 0x31; `function-pcie_port_control` -> `/arm-io/apcie` ('CtrP') for
`pci-bridge2`. `pci-bridge2`: `apcie-port 2`, `manual-enable`, `maximum-link-speed 1` (Gen1), `perst` GPIO 0xa2,
`clkreq` 0xa6; child `baseband-pcie` with its own mapper (`dart-apcie2`). This is the stock iPhone 6s layout the
re-hosted 16.7.16 AppleS8000PCIe was written for; its port-control import is already rebound for AppleBasebandN71
(kernel_pcie_17 PC1). Still to see on the phone: the port-2 link coming up.

### M5 result: what activation needs (PROVEN, 21H461 mobileactivationd)

`-[MACollectionInterface copyIngestData:]` (0x10000df44) builds the request body from MobileGestalt answers:
`InternationalMobileEquipmentIdentity` and `MobileEquipmentIdentifier` (only when `is_product_cellular`; a nil IMEI
gives "Failed to retrieve IMEI." — today's failure), an obfuscated key `xRyzf9zFE/ycr/wJPweZvQ`, `SerialNumber`,
`ProductType`, `ProductVersion`, `UniqueDeviceID`, `BuildVersion`, then `collectSIK:` (a signing identity key,
SUPPORTED: SEP-backed, the SEP now runs) and a collection library. Ingest URL `https://tbsc.apple.com/ingest/register`.
So the modem (IMEI, MEID) is the missing input. Whether Apple's server then accepts iPhone8,2 + 17.7.11 stays R5.

### M4 result: the modem's file system lives on the Baseband Data volume (SUPPORTED)

- The 21H461 shared cache (streamed, not unpacked) uses `/private/var/wireless/baseband_data`, a "bbfs" folder
  ("failed changing owner of bbfs directory", "bbfs backup directory", "Failed to prepare bbfs path") and the restore
  path `/mnt3/bbfs/`; nothing on root.dmg itself names it. AppleBasebandManager has `commCenterNVMSync` and
  `RemoteFSSyncError`; libBBUpdaterDynamic has NVM backup/restore of the modem's NV items (restore flow).
- So the modem's file system (bbfs) is served from the phone's `Baseband Data` APFS volume (`disk1s4`, seen in the
  volume roles), normally mounted at `/private/var/wireless/baseband_data`. On our boots nothing mounts it and H6 keeps
  every NVMe volume read-only. Unknowns: whether the modem reports its IMEI without bbfs, and what ABM does with an
  empty or read-only bbfs (create a fresh one? sync writes?).
- Design candidate (same idea as the RAM xART): read disk1s4 read-only on the iOS 16 ramdisk, keep a verified copy on
  the Mac, and on the modem boot serve a **RAM copy** at `/private/var/wireless/baseband_data`, so the modem sees its
  own data and every write it makes stays in RAM. The real volume is never mounted read-write.

## 6. Next steps (each with the owner's OK)

1. **Read-only look at Baseband Data** on the next iOS 16 ramdisk boot: mount disk1s4 read-only, list files, sizes and
   hashes, copy them to the Mac (like the xART backup). No write.
2. Mac: design and test the RAM bbfs copy (boot program, gates, stop lines), the firmware-file block (move
   `Mav13.Release.bbfw` aside), the kernel H2 release and the devicetree `P1-hold-baseband` release for a new stage.
3. Owner-approved disk1s8 writes and one modem boot; read-only checks (port-2 link, ABM state, IMEI in the logs, no
   updater command lines, NVMe xid and NVRAM unchanged).
4. If the IMEI is present: activation in Setup.

### Step 1 done: Baseband Data read (2026-12-11, 11:17-11:22 AM ET, owner OK)

iOS 16 ramdisk (battery 100 %, charging). Volume roles confirm `disk1s4 = Baseband Data`. `mount_apfs -o ro` on `/mnt4`
(mount line `read-only`), listing, two reads, `umount`. NVMe xids before and after: block 0 3475, newest 3476
(unchanged). Contents: `bbfs/` (`_wireless`, 0710), `bbfs/backup/` (empty), **`bbfs/efs1.bin`** (1 MiB, `_wireless`
0600, Dec 2 22:10 = the 15.8.8 restore). `efs1.bin` = an `IMGEFS1` header plus an encrypted body (entropy 8.0, every
4 KiB block used): the modem's own file system, kept by the AP. Copy (sha256 `f91c4959…`, both reads identical) in
plusra1n-research `ios17/2026-12-11-baseband-data/` (local only).

So the RAM-copy design holds: on the modem boot, serve `bbfs/efs1.bin` (and an empty `backup/`) from RAM at
`/private/var/wireless/baseband_data`, with the owner and mode the phone had; the real volume is never mounted
read-write, so whatever the modem writes stays in RAM and is gone at the next boot.

No code changed for this plan yet.

## 7. Modem stage built on the Mac (2026-12-11, ~11:25-11:50 AM ET; owner OK; nothing on the phone)

- **Kernel:** `build_ios17_kernel(modem=True)` (only with `--pcie e3 --h6r`) passes `release_modem` to the PCIe stage,
  whose `variant_holds('e3', True)` drops **H2 only**; the kernel receipt records `'modem': True`.
- **Devicetree:** `P1-hold-baseband` carries `"modem_off_only": true` (both boards); `swap_patches(..., modem=)` reads the
  kernel receipt's `modem`, so kernel and devicetree cannot disagree. `boot17.require_modem_stage` checks both.
- **Boot:** `boot17.STORAGE_MODEM` (default **None**) — `'modem'` only with `STORAGE_SEP = 'keybag'`; boot-arg
  `plusra1n-modem=1`; bundle receipt `'modem'`; typed confirmation **`START MODEM`** (no Settings resets); the build and
  the boot refuse unless disk1s8 holds the pinned modem file-system copy and the firmware is held aside.
- **`plusra1n-bbfs`** (`tools/ios17-boot/plusra1n-bbfs.c`), launchd boot task `finish-obliteration` (stock:
  mobile_obliterator; the task keeps `RequireSuccess` and `RebootOnExitCode 89`, and the program always exits 0). Without
  the boot-arg it does nothing. Gates, before any write: RAM tmpfs `/private/var`; nothing mounted on `baseband_data`;
  `baseband_data` is the skeleton's empty `_wireless` (25) folder in the tmpfs; `/usr/standalone/update/Mav13.Release.bbfw`
  absent and the held copy hashing to the pin; the source copy hashing to the pin. Then it makes `bbfs/` (0710),
  `bbfs/backup/` (0700) and `bbfs/efs1.bin` (0600, `O_EXCL`), all `_wireless`, and reads the copy back by sha256.
- **Install:** `install17 patches` adds `/usr/local/share/plusra1n/bbfs/efs1.bin` (root 0600, pinned
  `bbfs-baseline.json`, source = the research backup) and records `bbfs_files`; `install17 check` verifies it.
  **`install17 modem-block` / `modem-unblock`** (`src/plusra1n/modem17.py`): rename `Mav13.Release.bbfw` <->
  `Mav13.Release.bbfw.plusra1n-held` in the same folder, only when it is iOS 17's own file (sha256 `3c07e6f8…`),
  typed tokens `HOLD MODEM FIRMWARE` / `RESTORE MODEM FIRMWARE`; `install17 check` verifies the recorded state.
- **sep-check:** `plusra1n-bbfs.log`, the modem manager's own logs (`/private/var/wireless/Library/Logs/AppleBasebandManager`)
  and `/usr/standalone/update` are read; stops on any updater flash/erase/sync command line (`EraseEFS`, `UpdateMain`,
  `UpdateGold`, `Sync*`, `ProvisionQuery`, "Baseband Update is complete", …), on the firmware at its update path on a
  modem boot, and on bbfs not served (or running without the boot-arg); modem kernel lines and CommCenter/abm-helper
  processes are reported.
- **Dry run of the install build:** only `launchd` (`76c6de8a…`, new boot-task slot) and `plusra1n-bbfs` (`89d333a3…`)
  are new; every other program is byte-identical; the payload carries the bbfs copy. Tests: 1052 run, only the known
  STORAGE_TOUCH failure; mutation checks on plusra1n-bbfs's gates all caught.

### Next phone steps (each with the owner's OK)

1. Ramdisk DFU, battery. Typed `INSTALL IOS17 BOOT PROGRAMS` (`install17 patches`: new launchd, plusra1n-bbfs, the bbfs
   copy) and typed `HOLD MODEM FIRMWARE` (`install17 modem-block`). `install17 check`; xid re-read and baseline.
2. Mac: `STORAGE_MODEM = 'modem'`, `build ios17 --replace` (kernel without H2, devicetree without P1-hold-baseband), plan.
3. DFU for the S2 + modem boot (tokens `BOOT IOS17`, `SEP KEYBAG`, `START MODEM`, `TOUCH T4F`, `CPU 912`); sep-check
   (modem section, no updater lines), then Setup's activation with the owner at the phone.

### Step 1 and step 2 done (2026-12-11, owner OK at each)

- **11:35 AM ET, on the still-running iOS 16 ramdisk (battery 82 %, charging):** typed `install17 patches` (new
  launchd `76c6de8a…` with plusra1n-bbfs in finish-obliteration; plusra1n-bbfs sha `4d70c6c3…` verified on disk1s8; the
  bbfs copy) and typed `install17 modem-block` (Mav13.Release.bbfw held aside, by sha256). `install17 check`: modem
  file-system copy in place, firmware held, Wi-Fi and keyboard files in place. NVMe xid 3476 -> 3480 (two reads);
  baseline 3480 with the owner's OK.
- **Build:** `STORAGE_MODEM = 'modem'`. First try refused at the display-graft input gate (releasing H2 inside the PCIe
  stage changed the bytes that gate pins). Fixed the H6R way: the PCIe stage keeps H2 and `release_modem_hold_17` reverses
  only H2 as the **last** kernel stage, after H6R (hold_personality: exactly that one value changes). Bundle: kernel
  `916f7723…`, kernel receipt `modem = {released: H2, AppleBasebandPCI IONameMatch baseband-pcie}`, devicetree without
  `P1-hold-baseband` (NOEFF on, NOSEP off), boot-args `… plusra1n-sep=1 plusra1n-keybag=1 plusra1n-modem=1` (no
  `aks-endpoint=0`), trust cache with plusra1n-bbfs and the new launchd; `--plan` OK. Tests: 1052, only the known failure.
- **Next:** DFU for the S2 + modem boot (tokens `BOOT IOS17`, `SEP KEYBAG`, `START MODEM`, `TOUCH T4F`, `CPU 912`).

## 8. First modem boot (2026-12-11, 12:02 PM ET; owner OK, tokens incl. START MODEM)

USB +24 s, SSH OK. sep-check (twice, +36 s and +277 s): **STOP-RULE ALARMS none**; plusra1n-bbfs passed every gate and
served `efs1.bin` from RAM (hash = backup); SEP up, keybag created, lock state 3; NVMe xid 3480 = baseline; no updater
line; `ios17-test system`: no crash loops (bluetoothd stable), crash reports imagent 1, SiriSearchFeedback 1.
Screen (owner photo, local only): Setup "Unable to Activate", status bar **"Searching"** (cellular indicator).

Owner-approved read-only reads:
- **Registry: the modem is on PCIe.** `pci-bridge2@2` link status `4113` (Gen1 x1, active) -> `IOPP` ->
  `baseband-pcie@0` (IOPCIDevice) -> **`AppleBasebandPCI` attached**. `AppleBasebandN71` (matched `baseband,n41`) ->
  `AppleBasebandPCIMAVControl` (`chipsetDeviceMap mav13 = MHIDeviceLegacy`, `dart_limits mav13`), **`bootstage = 1`**.
  Kernel: `AppleBasebandN71::enablePCIPort: enable: 1, ret: 0x00000000` at +57.5 s.
- **Logs (copied read-only, plusra1n-research `2026-12-11-s2-modem/`):** CommCenter `Node baseband found`, then
  `No CommandDriver dylib was loaded! Returning null-factory.`, `Initializing NoBBRadioModule`, `Baseband mode set to:
  kNoBaseband`, "Baseband not booted in correct state for kOnline; waiting"; the modem manager wrote no log files.
- The 21H461 shared cache has the drivers: `libCommCenterMCommandDrivers.dylib` (M = mav/Qualcomm),
  `libCommCenterKCommandDrivers.dylib`, `libBasebandCommandDriversQMI.dylib`, `libBasebandCommandDrivers.dylib`,
  `libQMIParserDynamic.dylib`, `libBasebandManagerICE.dylib`.

**Next blocker:** CommCenter chooses no CommandDriver library, so nothing boots the modem past stage 1. Next Mac research
(M6): what CommCenter keys that choice on (MobileGestalt answer such as the baseband chipset, or a devicetree / IOKit
property), and what this phone's node or the iPad build lacks.

### M6 (Mac only, 2026-12-11 ~12:15-12:45 PM ET): why CommCenter loads no modem driver

Cellular libraries extracted from the 21H461 shared cache (dsc_extractor; the unpacked cache deleted after each use).
- `libCommCenterCommandDrivers.dylib`: a once-initializer calls **`TelephonyRadiosGetRadioVendor()`**; vendor 1 -> dlopen
  `libCommCenterMCommandDrivers.dylib` (Qualcomm "M"), 2 or 3 -> `libCommCenterKCommandDrivers.dylib`, anything else ->
  no library; `CommandDriversFactory::create` then logs "No CommandDriver dylib was loaded! Returning null-factory."
  (PROVEN, 0x203c5baf4 / 0x203c5b5b0).
- `TelephonyRadiosGetRadioVendor` (`libTelephonyUtilDynamic.dylib`, 0x1960faa38) returns a value cached by a
  dispatch_once block (0x1961160d8, ~10 KB) that builds a product table and, per product, stores a model code (+0x628),
  a chipset (+0x62c) and a vendor (+0x630); seen paths store chipset 1 with vendor 1; **an unknown product stores 0 in
  all three** (0x1961187ac / 0x1961187cc). So on this phone the vendor is 0 (SUPPORTED: matches "No CommandDriver" and
  `kNoBaseband`). The iPad 6 (iPad7,5, J72b; this build's own device) uses the same Mav13 modem and is in the table.
- **Fix candidate (not built):** a one-page dyld-shared-cache patch so the unknown-product path stores the iPad 6's
  Mav13 values (vendor/chipset/model) instead of zeros. It changes only which modem driver CommCenter loads; ProductType,
  serial and IMEI stay the phone's own (owner rule: never change device identity; spoofing the product is ruled out).
  Needs: the J72b entry's exact values, the table key, other readers of +0x628/+0x62c, and the 21H461 cache code-signature
  page-hash layout (as the iOS 16 NR1/TH1/SC3 cache patches did). The cache is on disk1s8
  (`/System/Library/Caches/com.apple.dyld/`), so installing it is an owner-approved disk1s8 write.

### M6 continued (Mac only, ~12:45-1:30 PM ET): the product table decoded, the patch specified

- **Key:** `TelephonyRadiosGetRadioVendor` -> once-block 0x196118eb0 -> device record from MobileGestalt
  (`IsVirtualDevice`, `HasBaseband`, **`HWModelStr`**, `DeviceName`) via `TelephonyUtilParseHardwareModel` (number by
  strtoul in bytes 0-3, letter prefix in byte 4, variant/suffix after) -> table function 0x1961160d8.
- **Table decoded** by a small emulator over the otool text (scratch `emu_table.py`, output `table-21H461.txt`, both in
  plusra1n-research `2026-12-11-s2-modem/`): 97 entries. **No N66 (6s Plus) and no N71 (6s).** Every Mav13-family
  model is `radio 1, vendor 1`: `J72` (iPad 6, this build's own device) product 57 (also 68), `J128` (iPad Pro 9.7"
  cellular, the iOS 16 donor) product 38, `J99` product 33. Unknown models fall to 0x1961187ac (no match after the last
  compare) and store product 0, radio 0, vendor 0 -> no CommandDriver library.
- **Patch (proposed, not built):** in subcache `dyld_shared_cache_arm64.07` (21H461; code mapping at 0x1948b4000, file
  offset 0), the unknown-model path 0x1961187ac-0x1961187c8 becomes
  `adrp x9 (kept); mov w10,#57; str w10,[x9,#0x628]; mov w10,#1; str w10,[x9,#0x62c]; str w10,[x9,#0x630];
  str wzr,[x8,#0x748] (kept); b 0x1961189b8 (kept)` — words at 0x1961187b0..0x1961187c0: `5280072a b906292a 5280002a
  b9062d2a b906312a` (were `b906293f 90000c09(adrp) b9062d3f 90000c09(adrp) b906313f`; to be re-read before building).
  Only models missing from the table take this path; ProductType, serial and IMEI are the phone's own.
- **Signature:** `.07`'s blob = one SHA-256 CodeDirectory (`com.apple.dyld.cache.arm64.universal`, 16 KiB pages, 4619
  code pages) + CMS. The patched code is in page 1561 (file 0x1864000; stored hash verified = computed). The patch
  rewrites that page hash, so `.07`'s cdhash (now `ca5fbff4…`) changes and the new one must go into the storage-boot
  trust cache, as the iOS 16 cache patches (NR1/TH1/SC3) and our boot programs are handled.
- Open: whether dyld or the kernel also checks `.07` against the main cache header's subcache UUID/cdhash list (it did
  not block the iOS 16 patches); to be read before building.

### M6 built on the Mac (2026-12-11 ~1:30-2:00 PM ET; owner OK; nothing on the phone)

- **Last check:** the main cache lists `.07` only by its header UUID (`5d3c810b…`, unchanged by the patch; subcache
  array entry 6); `.07`'s original cdhash `ca5fbff4…` is in the system cryptex trust cache (`trustcache-system`), so
  `.07` is trusted by cdhash and the patched one needs its new cdhash in our storage-boot trust cache (added by
  build ios17 from `system_patches.installed_cdhashes`, as for the backboardd patch).
- **`system_patches` `telephony-modem-vendor`** (kind `dyld-cache`, source `cryptex-system`, original sha256
  `f76a51ec…`): 5 words at file 0x18647b0..0x18647c0 (clang-assembled: `5280072a b906292a 5280002a b9062d2a b906312a`,
  replacing `b906293f f02f4ea9 b9062d3f f02f4ea9 b906313f`). `rehash_cache` rewrites only edited pages' SHA-256 hashes in
  the one CodeDirectory (refuses any other changed page) and re-verifies all 4619 pages. Build: patched sha256
  `0a0d6cbb…`, **cdhash `d88e2233…`**; byte diff vs the original = 17 code bytes + 32 hash bytes (page 1561), nothing else;
  the patched words disassemble to `mov w10,#57; str …0x628; mov w10,#1; str …0x62c; str …0x630`.
- **install17 `modem-vendor-build` / `modem-vendor` / `modem-vendor-restore`** (system_patches.install: original kept as
  `dyld_shared_cache_arm64.07.plusra1n-orig`, staged upload checked by sha256, fail-closed state, typed token
  `PATCH TELEPHONY-MODEM-VENDOR`); `install17 check` verifies the recorded state by sha256. Tests: 1056, only the known
  STORAGE_TOUCH failure.
- **Next (each with the owner's OK):** ramdisk DFU, typed `install17 modem-vendor` (one 75 MB file on disk1s8, original
  kept beside it), check, xid baseline, `build ios17 --replace` (trust cache gains `d88e2233…`), the modem boot, then
  sep-check (CommCenter should load `libCommCenterMCommandDrivers`) and Setup's activation.

## 9. Second modem boot with the modem-vendor patch (2026-12-11, owner OK at each step)

- **12:38-12:40 PM ET:** ramdisk DFU (battery 100 %, charging); `.07` on the phone = original `f76a51ec…`; typed
  `install17 modem-vendor` (original kept as `.07.plusra1n-orig`); `install17 check`: "Modem-vendor cache patch:
  installed". NVMe xid 3480 -> 3483 (two reads), baseline 3483 (`f22e78f`). `build ios17 --replace`: trust cache 2601
  entries incl. the patched `.07` cdhash `d88e2233…`; plan OK.
- **12:43 PM boot:** SSH OK, sep-check STOP-RULE ALARMS none (bbfs served, SEP + keybag, xid 3483, no updater line).
- **CommCenter now takes the modem path** (decoded logs, plusra1n-research `2026-12-11-s2-modem2/`):
  `QMIAttachApnCommandDriver created`, `[reg.qmi] Initializing command driver`, `Starting C2KRadioModule`,
  `QMIDormancyCommandDriver`, `[pp.qmi] Initializing Mav13 command driver` — the patch did what it was built to do.
- **But it crash-loops:** every run (10+ PIDs, ~2 s each, launchd "crashed 4 times in a row", throttled respawn) dies
  right after `[sig] Bootstrapping` (SignalStrengthController). Crash reports (copied read-only): `EXC_BAD_ACCESS
  KERN_INVALID_ADDRESS at 0x0`, thread `SignalStrengthController`, CommCenter (UUID F1D178CF…) offset 0x993398:
  `ldr x19,[x8,#0x180]; …; ldr x8,[x19]` with x19 = NULL — a virtual call on a missing member object.
- The base `CommandDriversFactory::createSignalStrengthCommandDriver` returns null (0x203c5b9fc), and the Qualcomm "M"
  factory exports only `MCommandDriversFactory::create`, so on this product the signal-strength driver is likely never
  created and CommCenter does not expect that. Open (M7): which product value gives a radio module whose drivers are all
  present (J72a 57 starts `C2KRadioModule`; candidates J72t 68/73, J128 38, J99 33), or which member at +0x180 is null.
- Nothing written outside RAM on this boot; the crash loop is CommCenter only (SpringBoard etc. running).

### M7 (Mac only, 2026-12-11 ~12:50-1:15 PM ET): why the signal-strength driver is missing

- The Qualcomm factory's slot `createSignalStrengthCommandDriver` (MCommandDriversFactory vtable 0x229b6dcd0 +0x20 ->
  0x201aec564) asks `libTelephonyCapabilities` 0x228b4cf1c for a driver type and builds `QMISignalStrengthCommandDriver`
  for 1, `Mav20SignalStrengthCommandDriver` for 2, **nothing for anything else**.
- 0x228b4cf1c returns `table[TelephonyRadiosGetRadio() - 2]` for radio 2..13 (table at 0x228b5fb04:
  `1,1,3,0,3,3,3,2,2,2,2,2`), else 0 (stub 0x229104de4 -> 0x1960f9a6c `TelephonyRadiosGetRadio`, reads +0x62c; resolved
  through subcaches .38/.47/.48). **Radio 1** (the Mav13-era iPads J72a/J72t-68/J99/J128, all dropped from iOS 17) is
  below the table, so the factory returns null and SignalStrengthController dereferences it (the crash). The safe-reset
  table (`TelephonyCapabilitiesRadioGetSafeResetTime`) also starts at radio 2: iOS 17 no longer supports radio 1.
- **Revised patch (proposed, not built):** one word instead of five. The table's own J72 entry for product 73 (handler
  0x1961188e0) stores product 73, **radio 2**, vendor 1 and exits; radio 2 -> type 1 -> `QMISignalStrengthCommandDriver`.
  Replace the first instruction of the no-match path, `adrp x9` at 0x1961187ac (file 0x18647ac, `f02f4ea9`), with
  `b 0x1961188e0` (`1400004d`); the old five-word edit is dropped. Unmatched models then behave exactly like that table
  entry (as matched models do, +0x748 keeps the parsed model type). Radio 2 is the oldest Qualcomm radio iOS 17 still
  supports; other code that keys on radio 2 (ABM, CommCenter) is not yet mapped — the same stop lines apply.
- **Built on the Mac (owner OK, ~1:20 PM ET):** `telephony-modem-vendor` is now the single edit `f02f4ea9 -> 1400004d` at
  file 0x18647ac (`b 0x1961188e0`); patched `.07` sha256 `4108293e…`, **cdhash `dd9e5581…`**; diff vs the original =
  4 code bytes + page 1561's hash, nothing else. Not on the phone: disk1s8 still has the first (five-word, `0a0d6cbb…`)
  build; `install17 modem-vendor` replaces it (original stays backed up), then `build ios17 --replace`.

## 10. Modem boot with patch v2 (2026-12-11, owner OK at each step)

- **12:59-1:02 PM ET:** ramdisk DFU (100 %, charging); typed `install17 modem-vendor` v2 (replaced the v1 `.07`;
  original backup unchanged); check OK; xid 3483 -> 3484, baseline 3484 (`6569ce7`); rebuild: trust cache has v2
  `dd9e5581…`, not v1.
- **1:04 PM boot:** sep-check twice (+56 s, +88 s): STOP-RULE ALARMS none, bbfs served, keybag lock 3, xid 3484.
  **CommCenter no longer crashes** (pid 112 up 1 min+, launchd 0 exits, 0 crash reports); **`abm-helper` starts** (first
  time); kernel: `AppleBasebandN71::setManagerState: Manager state changing: stopped -> starting` (+77.8 s),
  `chargerDesenseGated: Error: 0xe00002c7` (+107.9 s).
- **The modem manager now tries to boot the modem and stops on our own safety block:**
  `/private/var/wireless/Library/Logs/log-bb-live-stats.txt` (read-only):
  `AP=21H461;BB=;Machine=iPhone8,2` / `[rm] reset: reason=modem boot up failure [Baseband Firmware Path Not Found]`.
  The firmware it wants is `/usr/standalone/update/Mav13.Release.bbfw`, held aside by `install17 modem-block`.
- **Decision point (owner):** unblocking would let the modem manager use iOS 17's older Mav13-11.00.01 image (the modem
  runs 12.00.00). Whether its boot path only loads the image into the modem's RAM or can write the modem's flash
  (an irreversible downgrade that could lose the IMEI) is not yet known. Next research (Mac only, M8): ABM's boot path
  for this radio (what "Baseband Firmware Path" feeds, BBUpdater boot vs update commands, version check), and whether
  the phone's own `Mav13-12.00.00.Release.bbfw` (15.8.8 IPSW, same version as the modem) could be served instead.

### M8 (Mac only, 2026-12-11 ~1:10-1:45 PM ET): how the modem manager boots this modem

- `BootControllerLegacy::prepare` (libBasebandManager) `stat`s the firmware folder ("Baseband Firmware Path Not Found"
  if missing), logs "Booting modem", creates a BBUpdaterExtreme and runs **`performBootup`** with
  `-l 0xffffffdf -v 0 -N` — a boot command, not an update.
- The folder comes from `libTelephonyCapabilities` (0x228b57188): `table[TelephonyRadiosGetRadio() - 2]` (radio 2..13),
  table at 0x22bb012e0 = Mav13, Mav16, IBIS18, Mav16, Mav16, ICE18, ICE19, Mav20, Mav21, Mav30, Mav22, Mav23 ->
  **radio 2 = `/usr/local/standalone/firmware/Baseband/Mav13`**. So patch v2's radio 2 is exactly this modem family.
- The modem is **flashless**: both `.bbfw` files hold only RAM-boot images (sbl1, tz, rpm, mba, qdsp6sw, apps, dsp3,
  acdb, bbcfg, wdt, restoresbl1; Info.plist ChipId 0x009210E1); its EFS is the AP-served `bbfs/efs1.bin`. performBootup
  loads images into the modem's RAM each boot (Sahara/Eureka loader); nothing in those files is a flash image.
- **The phone's own personalized firmware is on its Preboot volume** (saved listing, plusra1n-research
  `2026-12-06-e3/P0/preboot-ls.txt`): `DC69CDE1…/usr/local/standalone/firmware/Baseband/Mav13/` with `bbticket.der`
  (1399 B) and the 11 images at the **12.00.00** sizes (qdsp6sw 55,668,232), written by the Dec 2 15.8.8 restore. That is
  what iOS loads at every boot. Our boots never mount Preboot, hence the missing path. iOS 17's held `Mav13.Release.bbfw`
  (11.00.01) is the update payload and is not needed to boot; it stays held.
- **Next (proposed):** (1) iOS 16 ramdisk, owner OK: mount Preboot (disk1s6) **read-only**, copy that `Mav13` folder to
  the Mac, hash everything (no write). (2) Mac: `install17` step that adds those exact files (pinned) at
  `/usr/local/standalone/firmware/Baseband/Mav13` on disk1s8 (data files, no rebuild), plus a sep-check check. (3) Modem
  boot: performBootup loads the same 12.00.00 personalized images the modem ran under 15.8.8.

### Step 1 done: personalized Mav13 firmware copied read-only (2026-12-11 ~1:47-1:52 PM ET, owner OK)

iOS 16 ramdisk (100 %, charging). `apfs.util -p disk1s6` = Preboot; `mount_apfs -o ro` on `/mnt6` (mount line read-only);
`DC69CDE1…/usr/local/standalone/firmware/Baseband/Mav13/` = 11 files (acdb, apps, bbcfg, bbticket.der, dsp3, mba,
qdsp6sw, rpm, sbl1, tz, wdt; root 0644, Dec 2 22:07); two reads identical; `umount` (mount table clean). NVMe xids
before/after: block 0 3483, newest 3484. Copy + SHA256SUMS + README in plusra1n-research
`ios17/2026-12-11-baseband-fw/` (local only). Against the 15.8.8 `Mav13-12.00.00.Release.bbfw`: 9 of 10 images
identical, only `sbl1.mbn` differs (personalized at restore); against iOS 17's 11.00.01: 5 differ. So this is the modem's
own 12.00.00 firmware, personalized (bbticket sha `3591c549…`).
- **Built on the Mac (owner OK, ~1:55-2:10 PM ET):** `install17 baseband-fw-build` / `baseband-fw` / `baseband-fw-remove`
  (`src/plusra1n/basebandfw17.py`, pins `profiles/targets/*-21H461/baseband-fw.json`, source = the research copy): adds
  exactly the 11 pinned files at `/usr/local/standalone/firmware/Baseband/Mav13` on disk1s8 (root 0644, folders 0755),
  only absent names, refuses any non-pinned file there; `install17 check` verifies every sha256; tar `a48fb77a…`.
  sep-check on a modem boot reads that folder and `log-bb-live-stats.txt`, alarm if `bbticket.der` is missing. Tests: 1063,
  only the known STORAGE_TOUCH failure. Not on the phone yet (typed token `INSTALL MODEM FIRMWARE`).

## 11. Modem boot with the firmware installed (2026-12-11, owner OK at each step)

- **2:00 PM ET:** typed `install17 baseband-fw` (11 files at `/usr/local/standalone/firmware/Baseband/Mav13`, root
  0644/0755); check OK; xid 3484 -> 3485, baseline 3485 (`0dd0739`). First boot attempt 2:02 PM refused at the device
  check (phone in Recovery, not DFU; my watcher matched the ECID only): nothing sent. Watcher now requires `MODE: DFU`.
- **2:03 PM boot:** sep-check STOP-RULE ALARMS none, xid 3485; CommCenter stable (0 crash reports), abm-helper running,
  the firmware folder present and readable. Still `modem boot up failure [Baseband Firmware Path Not Found]`.
- Logs (copied read-only, plusra1n-research `2026-12-11-s2-modem3/`), verbatim:
  `[abm:boot.mod] #I boot state changing Not Booted -> Booting`
  `(libTelephonyCapabilities) FW path "/private/preboot/D21E5FAD36B11763981856231181B83AA78D863E/usr/local/standalone/firmware/Baseband/Mav13" does not exist (did you remember to enable update baseband?)`
  `(libBasebandManager) Failed to find the firmware in "<private>"` / `Failed on preparation for booting!`
- So `capabilities::radio::firmwarePrefix()` prepends `/private/preboot/<iOS 17 boot-manifest hash>` (the same hash
  plusra1n-sep's init_data_protection uses). Preboot is never mounted on our boots, so `/private/preboot` is the
  system volume's own empty mount-point folder.
- **Fix (proposed, not built):** put the same 11 pinned files at that exact path on disk1s8, inside the unmounted
  `/private/preboot` folder (`D21E5FAD…/usr/local/standalone/firmware/Baseband/Mav13`), and take them away from
  `/usr/local/standalone` (nothing there uses it). Real Preboot (disk1s6) is never written; `usr/standalone` (sep's
  path) is not created there.
- **Built on the Mac (owner OK, ~2:15-2:35 PM ET):** `basebandfw17` now targets
  `/private/preboot/D21E5FAD…/usr/local/standalone/firmware/Baseband/Mav13` on disk1s8 (tar paths from the volume root,
  `c14fa453…`). Guards: refuses if any volume is mounted on `/mnt8/private/preboot` or it holds anything but the hash
  folder; removes the earlier pinned copy under `/usr/local/standalone` (pinned files only, empty parents up to
  `/usr/local/standalone`); remove step deletes at most up to the hash folder, never `/private/preboot`; the record now
  stores its folder (older records = the old place). sep-check lists `/private/preboot/*/…/Mav13`. Tests: 1068, only
  the known failure. Not on the phone yet.
- **4:19 PM ET:** ramdisk DFU (owner OK), battery 100% charging. **4:21 PM** typed `install17 baseband-fw` (owner OK)
  refused at extraction: the ramdisk's GNU tar 1.17 answered `Not found in archive` for all 11 members. Their names
  (110 characters, `private/preboot/<hash>/usr/local/...`) were stored in pax `path` records, which tar 1.17 lists but
  cannot match. `set -eu` stopped the script there: `/private/preboot` on disk1s8 still empty, the legacy copy intact;
  only the uploaded tar sits at `/mnt8/plusra1n-basebandfw.tar` (the next upload replaces it).
- **Fix (owner OK):** the tar is rooted at `/private/preboot/<hash>`, so member names are
  `usr/local/standalone/firmware/Baseband/Mav13/<file>` (51-57 characters, no pax path records). The install checks
  `/mnt8/private/preboot` and `/mnt8/private/preboot/<hash>` are not symlinks, creates the hash folder `mkdir -m 755` if
  absent, then extracts with `-C` into it. Tests require every member name to be at most 100 characters. Proven on the
  phone: a probe tar with the same names, piped on stdin (nothing written), list-matched by tar 1.17 with rc 0.
- **4:30 PM ET:** corrected `install17 baseband-fw` (owner OK, typed): 11 files at `/private/preboot/<hash>/usr/local/
  standalone/firmware/Baseband/Mav13` on disk1s8 (root, 0644 in 0755 folders), the legacy copy and the uploaded tar
  removed; `install17 check` OK (firmware, modem-vendor, held .bbfw, Wi-Fi, keyboard). xid read twice: block 0 3485,
  newest 3489; baseline 3489 (owner OK).
- **4:33 PM ET modem boot** (owner OK; watcher required `MODE: DFU`): sep-check STOP-RULE ALARMS none, xid 3489, SEP up,
  lock state 3. Logs copied read-only (plusra1n-research `2026-12-11-s2-modem4/`; the copy was taken while logd was
  still writing the shared-cache string file, so the decode borrowed the complete tables from `2026-12-11-s2-modem3/`,
  same system and cache). Verbatim, phone clock PST (ET = +3 h):
  `13:34:58 kernel AppleBasebandN71::setManagerState: Manager state changing: stopped -> starting`
  `13:34:58 CommCenter [abm:boot.mod] boot state changing Not Booted -> Booting`
  `13:35:06 kernel AppleBasebandN71::stateChangedGated: radio alive`
  `13:35:06 CommCenter [abm:boot.mod] Baseband bootup succeeded` / `Booting -> Booted` / `Booted -> IsReady`
  `13:35:06 kernel AppleBasebandN71::setManagerState: Manager state changing: starting -> started`
  `13:35:07 CommCenter [subscr.dms.qmi] updating imei <private> for slot kOne`
  `13:35:08 CommCenter [subscr.sim.1] updated sim tray state (kInsertedNoSim)`; registration `kNotRegistered`.
  No BBUpdater flash, erase or provisioning line. **M8 done: the modem boots from the AP-served firmware.**

## 12. Activation after the modem boots: SEP credential manager refuses the activation key (2026-12-11)

- Owner retried Setup activation; same screen (photo, plusra1n-research `2026-12-11-s2-activation2/`): "Unable to
  Activate … without an internet connection" (identical text to the 10:48 AM and 12:13 PM photos, before the modem).
- Logs copied read-only (`2026-12-11-s2-activation2/`). Both retries (13:37:34 and 13:42:01 PST = 4:37 and 4:42 PM ET)
  fail on the phone before any request, verbatim:
  `Setup [purplebuddy] BEGIN ActivationCreateSessionRequest`
  `mobileactivationd MA: -[MobileActivationDaemon createTunnel1SessionInfoWithCompletionBlock:]: Session creation requested by Setup`
  `mobileactivationd (CryptoTokenKit) SEPClientObject: createKey`
  `kernel (AppleSEPCredentialManager) AppleCredentialManager: handleSEPMessage: SEP returned error, request = 4, info = -3, length = 8.`
  `kernel AppleCredentialManager: sendSEPCommand: SEP cmd(36)~11 on CS[0] (perm=0x0000000000000000 SUID=501) took 0(0) ms -> ioErr=0x0 acmErr=-3.`
  `kernel AppleCredentialManager: sendSEPCommand: returning, err = -536870199` (0xE00002C9)
  `mobileactivationd LAContext failed to initialize: ... "ACMContextCreate failed: -536870199"`
  `Setup (MobileActivation) Error ... Code=-1 "Failed to copy ingest data." ... SourceLine=852`
  `Setup [purplebuddy] Activation: Failed to create session url request` -> `BuddyActivationFailureController`
- In the same attempt, before the key step: `libMobileGestalt No IMEI in CT mobile equipment info dictionary` (the
  equipment-info query at 13:42:01.695 still came back empty although CommCenter published the IMEI at 13:35:07; to check).
- Reading: the "internet connection" text is Setup's generic failure screen. Activation needs a SEP-backed key
  (access control `dku;ock;odel;osgn;oa`) from the SEP's Apple Credential Manager, and on our boot (no-passcode keybag,
  lock state 3) the ACM refuses command 36 with acmErr -3. The same "Failed to copy ingest data" was logged at 10:5x AM
  before the modem (progress log), then put down to the missing IMEI.
- Next (each only with the owner's OK): (1) check the earlier boots' logs for the same ACM `-536870199`, to confirm it
  predates the modem stage; (2) check why MobileGestalt still reads no IMEI from CommCenter; (3) research the ACM state
  that activation's key creation needs.

- **Check (1) done, owner OK:** the same ACM refusal is in every earlier S2 boot's logs (read on the Mac from the
  existing copies): `2026-12-11-s2-activation/` (boot 10:45 AM ET), `2026-12-11-s2-modem/` (12:04 PM), `-s2-modem3/`
  (2:04 PM). Each shows `AppleCredentialManager: handleSEPMessage: SEP returned error, request = 4, info = -3` and
  `ACMContextCreate failed: -536870199` for identityservicesd (`SEPClientObject: createKey`), coreauthd, SpringBoard and
  FindMyDeviceIdentityXPCService, within about 20 s of boot. So it predates the modem stage and is not activation-only:
  **every ACM context creation fails on S2 boots.**

## 13. Why every ACM command fails on S2: the SEP init is lost at boot (2026-12-11, Mac only, owner OK at each step)

Read-only work ~4:50-5:05 PM ET (S2 and 3c logs, 21H461 and 20H392 kernels), then the fix built on the Mac ~5:05-5:25 PM.

**Findings (PROVEN from the logs and the code):**
- On S2 every ACM command that reaches the SEP is refused with acmErr -3 and an 8-byte header-only reply (`responseDataLength >=
  sizeof(SCRDResponsePayload_v1)` assert): commands 25 (get environment variable), 36 (context create, activation's key) and
  51. On the 3c RAM-SEP boot, `SEP cmd(10) ... acmErr=0` succeeded; cmd 25 still got -3 there (likely unrelated: the
  developer-mode / lockdown variables; it fails on every boot and AMFI treats it as off).
- `cmd(N)` in the log is byte 4 of the outgoing buffer (`ldrb w23, [x26, #0x4]` in sendSEPCommand 0xfffffff0068eddf0).
  **`cmd(10)` is the SCRD init**: `AppleCredentialManager::performSCRDInitialization` (0xfffffff0068edc20), called by
  `_performCommand` before every command, sends req=1, 8 bytes: magic 'SCRD' (0x53435244) + 0x0a + byte [this+0x170].
- Its done flag is byte [this+0x171]. On failure the code logs the assert at `AppleCredentialManager.cpp:1344` and then
  branches back to the flag store (0xfffffff0068eddec: `b 0x...edcd8`, `strb w22, [x19, #0x171]`), so the flag is set even
  when the init never reached the SEP. Nothing clears it. iOS 16.7 (20H392 S8000 kernel) latches the same way
  ([this+0x179], line 1368), so this is stock behaviour, not an iOS 17 change.
- A stock kernel never hits it: `getSEPEndpoint` waits forever, so the first command blocks until the SEP is up. **ACM-NOWAIT
  (51) makes it check once.** On S2 the first ACM command (AMFI's developer-mode query) runs about 0.1 s after the kext
  starts, ~50 s before plusra1n-sep boots the SEP: every S2 boot logs `sendSEPCommand: returning, err = -536870181, req=1
  info=0 inLen=8` (0xe00002db, not ready) followed by the line-1344 assert, then `SEPEndpoint enabled` seconds later and no
  `cmd(10)` ever (checked: 10:45 AM and 4:33 PM boots). On 3c the SEP was already up at the first command, so the init
  went through.
- Ruled out: `apple-coprocessor-version` (new in 17) is read from `/efi/platform` for T2 Macs only; `kernel_lockstate_17`
  patches only the kernel's lock-state report, not the SEP command path. Byte [this+0x170] is set to 0x28 at object
  setup (as iOS 16.7's [this+0x178]; see section 17) and has no later writer, so a later init sends the same bytes.

**Fix built (ACM-SCRD-RETRY, `kernel_acmscrd_17.py`, pin `acm-scrd-retry-17.json` in both boards):** one word,
0xfffffff0068eddec `0x17ffffbb` -> `0x17ffffbc` (`b <flag store + 4>`): a failed init leaves the flag clear and the next
command sends it again. Before the SEP is up each retry fails fast as now; the first command after it is up delivers the
init. Applied with ACM-NOWAIT on the e3 kernel, as the last code stage (after touch's input-sha gate, H6R and the modem
release). The finder re-derives the site from the code shape (flag check, 'SCRD' message, send, `cbnz w0`, flag store,
`b` back); apply checks the original word and two guards. Boot guard + stale-kernel check added. Tests: 12 new, full suite
1082 with only the known STORAGE_TOUCH failure; engine copy synced (782 files identical).

**Build (owner OK, ~5:25 PM ET):** `build ios17 --replace`: kernel raw `a474a3a3440c…` differs from the previous modem build
`916f7723…` by exactly that one word (file offset 0x1fd9dec); the bundle's kernel is byte-identical. Bundle: sep_stage
keybag, h6r, modem, NOEFF-1, no baseband hold, trust cache 2601 entries; `boot ios17 --plan` passes. **No disk1s8 write
needed** (the install from 4:30 PM is unchanged).

**Not yet known:** whether command 36 (context create) succeeds once the init is delivered (an iOS 16.7 sepOS with the iOS
17 kext). The next boot answers it.

**Next (each with the owner's OK):** owner DFU + battery check, boot S2 + modem; over port 2223 read the kernel log for
`SEP cmd(10)~… acmErr=0` after `SEP/OS is alive`, then what cmd 36 returns; then the owner retries activation in Setup.

## 14. Boot with ACM-SCRD-RETRY: the init is delivered, the other ACM commands are still refused (2026-12-11)

- **Before:** the phone was still on the 4:33 PM S2 + modem boot (Setup back at Hello). Read-only over port 2223 (owner
  OK, 5:49 PM ET; `uname` and `ioreg` only, nothing copied): Darwin 23.6.0, battery 68 %, **charging** (+723 mA, 4.11 V,
  28.7 °C), so charging works on this boot.
- **Boot (owner DFU 5:53 PM ET, owner OK):** `boot ios17` with the bundle of section 13 (kernel `a474a3a3440c…`), tokens
  `BOOT IOS17`, `SEP KEYBAG`, `START MODEM`, `TOUCH T4F`, `CPU 912`; Recovery +0 s, iOS +24 s, SSH OK.
- **sep-check (5:55 PM, uptime 93 s): STOP-RULE ALARMS none.** SEP UP, RAM xART on disk5s1, no-passcode system keybag
  (lock state 3, unlocked since boot), NVMe xid 3489 unchanged, modem `radio alive`.
- **ACM (kernel log in the sep-check run file):** `SEP/OS is alive` +78.7 s, `SEPEndpoint enabled` +79.5 s, then
  **`SEP cmd(10)~0 … acmErr=0` (+79.5 s): the init is now delivered** (lost on every earlier S2 boot). But every other ACM
  command is still refused: cmd 25 (+79.6, +90.6, +119.8 s), **cmd 36 (+111.3 s)** and cmd 51 (+120.1 s), all `acmErr=-3`.
  Same pattern as the 3c RAM boot (init accepted, cmd 25 refused).
- **Reading:** the lost init was real (and the fix stays: any later fix needs the init delivered), but it is not what
  blocks activation. Leading hypothesis now: the iOS 16.7 sepOS does not accept these requests in the form the iOS 17
  kext / libACM sends them (request header or payload layout). Activation not retried (it would fail the same way).
- **Next (owner OK, Mac only):** compare how the 20H392 and 21H461 kexts build req=4 commands (header, version fields,
  per-command payloads for 25 / 36 / 51) and whether the difference sits in the kernel or in iOS 17's userland.

## 15. The refusal is not in the kernel's requests; ACM probe built (2026-12-11, Mac only, owner OK)

Read-only comparison of AppleSEPCredentialManager in 20H392 (iOS 16.7, S8000 kernel: built with the sepOS the phone
runs) and 21H461 (~5:58-6:15 PM ET):
- **-3 = `kACMErrorBadParameter`** (`cmn w0, #3` before the `err != kACMErrorBadParameter` assert).
- **Command numbers unchanged:** every LibCall command both kexts share has the same ID (ContextCreate 36,
  GetEnvironmentVariable 25, KernelControl 26, ContextCreateWithExternalForm 37, ...). iOS 17's new commands (14, 50,
  1024) take new numbers; nothing is shifted.
- **Requests built identically:** the 28-byte request header and its send (`_performCommand`: `0x001c0001`, sequence
  counter, `req=4`), command 25's payload (AMFI asks for variable 37 in both), `LibCall_ACMContextCreate` (identical
  apart from addresses: cmd 36, `ACMHandleWithPayload` 20/50, 21-byte reply; LibCall.c is shared with userland), and
  the two 16 KB shared buffers set up in `getSEPEndpoint`. sendSEPCommand differs mostly by register allocation (not
  read word by word).
- **Reading:** the iOS 16.7 sepOS calls requests "bad" that are built as on iOS 16.7, so the cause is more likely the
  SEP side's state on our boot or how the request bytes reach it. A pattern that fits (not proven): the only command that
  works is the 8-byte init, which can ride inside the mailbox message; everything that goes through the shared buffer
  fails. Command 25's -3 may also be normal when the variable was never set.

**ACM probe (built, pinned, not run; owner OK):** `tools/ios17-tests/acmprobe` (cdhash `40c0cfb3…`, links libSystem
only; entitlements: platform-application, container-required false, `com.apple.private.applecredentialmanager.allow`).
Through iOS 17's own LocalAuthentication (dlopen; signatures read from the macOS exports of the same code; all four
names present in the iOS 17 shared cache, checked by streaming the cryptex): `ACMPing()` (cmd 29),
`ACMGetEnvironmentVariable` for 0..47 (reads), one `ACMContextCreate` (cmd 36) deleted at once with
`ACMContextDelete(ctx, true)`. Never set, control, TRM, SEP-control or credential commands. Run by
`ios17-test acm-probe` (launchd SSH port 2223, copied into the RAM /private/var, hash-checked, kernel ACM lines saved).
Pinned in `storage-test-cdhashes.json` (both boards); bundle rebuilt: kernel still `a474a3a3440c…`, trust cache
2601 -> 2602. No disk1s8 write.

**How to read it:** ping -3 -> every normal command is refused whatever it says (path or SEP state, e.g. the shared
buffer); ping OK but create -3 -> specific to context create; some variables OK -> -3 is per parameter; create OK ->
retry activation.

**Next (each with the owner's OK):** battery over port 2223, owner DFU, boot (same five tokens), sep-check, acm-probe.

## 16. Probe boot: the probe was not allowed to open the credential manager (2026-12-11, owner OK at each step)

- **6:16 PM ET:** battery over port 2223 (`uname`, `ioreg` only): 67 %, **not charging** at that moment (no external
  power reported, ~333 mA draw). Owner DFU 6:20 PM; `boot ios17` with the section 15 bundle (kernel `a474a3a3440c…`,
  trust cache 2602), same five tokens; iOS +24 s, SSH OK.
- **sep-check (6:22 PM, uptime 88 s): STOP-RULE ALARMS none**, SEP UP, lock state 3, xid 3489, `radio alive`.
- **The system's own ACM traffic repeats the 5:54 PM boot exactly:** `cmd(10) acmErr=0` at +56.3 s (init delivered),
  then cmd 25 (+56.4, +78.8, +91.6 s), cmd 36 (+83.8 s) and cmd 51 (+92.0 s) all `acmErr=-3`. The refusal reproduces.
- **acm-probe (6:23 PM): no answer from the SEP.** All four LocalAuthentication symbols were found, but every call
  (`ACMPing`, the 48 variable reads, `ACMContextCreate`) returned 0xE00002E2 (not permitted) before any command was sent:
  the kernel logged `IOUC AppleCredentialManagerUserClient failed MACF in process ... plusra1n-acmprob` 70 times. A MAC
  policy refused the user-client open; `com.apple.private.applecredentialmanager.allow` alone is not enough for an
  unsandboxed process started over SSH. Only RAM writes (the probe and the log reader in /private/var).
- **Next (owner OK, Mac only):** read the entitlements of the system's own ACM clients (mobileactivationd, coreauthd)
  from the iOS 17 system image, attached read-only and detached afterwards; re-sign the probe with what lets them open
  the user client; rebuild the trust cache. Another boot only with the owner's OK.

**Entitlement check and re-sign (~6:27-6:35 PM ET, Mac only, owner OK):** iOS 17 root image attached read-only, then
detached. coreauthd (sandboxed) carries `com.apple.security.exception.iokit-user-client-class = [AppleCredentialManagerUserClient,
AppleKeyStoreUserClient]` next to `applecredentialmanager.allow`; unsandboxed daemons (keybagd) use the plain
`com.apple.security.iokit-user-client-class` list; mobileactivationd has no ACM entitlement of its own. The probe now
also carries `com.apple.security.iokit-user-client-class = [AppleCredentialManagerUserClient]` (nothing else changed):
cdhash `6359cf3d…` (was `40c0cfb3…`), pin updated in both boards, bundle rebuilt (kernel `a474a3a3440c…` unchanged,
trust cache 2602 with the new cdhash, the old one gone). Not run yet.

## 17. Second probe boot: the SEP refuses every ACM command, even ping (2026-12-11, owner OK at each step)

- **6:35 PM ET:** battery over port 2223: 62 %, not charging (-5 points in ~20 min on battery). Owner DFU 6:37 PM; boot
  6:38 PM with the section 16 bundle (probe `6359cf3d…`), same five tokens; iOS +24 s, SSH OK.
- **sep-check (6:40 PM, uptime 87 s): STOP-RULE ALARMS none**, SEP UP, lock state 3, xid 3489.
- **acm-probe (6:40 PM): the probe now reaches the SEP** (no MACF refusals; the user-client entitlement works).
  `ACMPing` -> **cmd 29 sent (inLen 36 = 28 header + 8), SEP answer -3**. 46 of 48 variable reads reached the SEP
  (cmd 25), all -3; variables 32 and 39 were refused inside the library (-7, -1) and never sent. `ACMContextCreate` ->
  cmd 36, -3. **48 of 48 commands that reached the SEP were refused with kACMErrorBadParameter.** The system's own
  traffic shows the same (init `cmd(10)` accepted, everything after it -3).
- **Reading:** the requests are not the problem (section 15), and a ping has nothing to get wrong: the SEP's credential
  manager accepts the init and then refuses every req=4 command. The init goes through the same shared buffer
  (`writeToSEPBuffer`), so the transport works. Something the session needs between the init and the first command is
  missing on our boot.
- **Init bytes identical to iOS 16.7:** byte 5 is 0x28 in both (iOS 16.7: `mov w8, #0x28; strh w8, [x19, #0x178]`;
  iOS 17: `mov w8, #0x28; strh w8, [x19, #0x170]` at 0xfffffff0068eb71c, object setup). Section 13 corrected.
- **Lead (unproven):** right after the init, `performSCRDInitialization` runs EDU-mode detection, which fails on every
  SEP boot with `_COMM_PAGE_MULTIUSER_CONFIG not available yet` (err -14). That commpage value is normally set during
  boot (usermanagerd); with a RAM /var and no Data volume it may never be. **Next (owner OK, Mac only):** read what the
  kernel does after EDU detection in 20H392 and 21H461, whether it sends the SEP anything the session needs, and what
  sets the multiuser commpage value in a normal boot. Reading the value on the phone is a separate step (owner OK).

## 18. Every kernel layer matches iOS 16.7; raw ACM probe built (2026-12-11 ~6:45-7:00 PM ET, Mac only, standing owner OK)

The owner asked (~6:45 PM) to continue without asking at each step, stopping only for a DFU or a Mac prompt.

**Ruled out (20H392 vs 21H461, read-only):**
- **EDU-mode lead:** iOS 16.7's kext has no EDU detection and never sends `kACMEnvironmentVariableEDUModeEnabled` (var
  40); its SEP works without it. iOS 17 sends it only after `_detectEDUMode` succeeds (our -14 just skips it).
- **The 8-byte command header** (`LibCall_BuildCommand`: `'SCRD' <cmd> <b5> <b6>` + payload): same builder, and its
  only caller passes `b5 = b6 = 0` for every command in both. The init is `SCRD 0a 28` in both.
- **sendSEPCommand / writeToSEPBuffer / the mailbox post (`sendSEPMessage`):** same request code, info, 16-bit length,
  5/10 s timeouts and wait; the post helper is identical except a log-level global. The message is
  `{0, req, len16, info32}` handed to the endpoint's `sendMessage` (vtable 0xe8).
- **AppleSEPManager (the shared iOS 17 driver):** `AppleSEPEndpoint::sendMessage`, `setSendOOLBuffer` and
  `setReceiveOOLBuffer` are identical to 20H392 apart from assert line numbers; getSEPEndpoint registers the two
  16 KB buffers the same way (vtable 0x558 alloc, 0x100 / 0x108 register). iOS 17's new SEP "MPM" DART allocator is
  not used on our boots (no "custom allocator" line; the SEP shmbuf is at physical 0x807a8c000).
- **performCommandGated -> _performCommand:** iOS 17 dropped one constant flag argument; header field 12 comes from the
  same caller context word in both (context fields +4..+0x18 read the same in both).
- **No other one-shot start-up command was lost:** only the init and one early cmd 25 failed "not ready" at boot.
- **The sepOS is encrypted** (IM4P has a KBAG element; payload is ciphertext), so the SEP side cannot be read here.
  It is the phone's own Preboot sepOS (hash-checked against the capture), so the version matches the xART's writer.

**Reading:** everything the kernel sends is built as on iOS 16.7, yet the iOS 16.7 SEP's credential manager accepts
the init and refuses every command after it, ping included. The cause is SEP-side state on our boot.

**Raw probe (built, pinned, not run):** `acmprobe raw` opens the user client directly (selector 0 = extPerformCommand,
struct in / out, per the kext's dispatch table at 0xfffffff006f6d6a0) and sends hand-built `SCRD` commands: ping with
byte 5 swept 0..255, ping with byte 6 swept 0..255 (each stops at the first success), then controls: plain ping, ping
with a 4-byte payload, and one unknown command number (240). Only ping and that one unknown number are ever sent.
`ios17-test acm-probe` now runs the default mode, then raw. cdhash `58854bb3…`; pin updated; bundle rebuilt (kernel
`a474a3a3440c…` unchanged, trust cache 2602). Tests: 6 probe tests.

**How to read it:** any byte-5/6 value accepted -> a version-byte mismatch; the unknown command answered with something
other than -3 -> the SEP parses requests and refuses per command; everything -3 -> refused before parsing (session
state), and the next step is a baseline from stock iOS 16.7 on this phone.

## 19. Raw probe boot: the SEP refuses every request before reading it (2026-12-11, standing owner OK)

- **7:00 PM ET:** only the iPhone on USB; battery over port 2223: 56 %, charging. Owner DFU 7:03 PM (the boot verified
  `iPhone8,2 / n66ap / DFU`); boot 7:03 PM with the section 18 bundle, same five tokens; iOS +24 s, SSH OK.
- **sep-check (uptime 88 s): STOP-RULE ALARMS none**, SEP UP, xid 3489.
- **acm-probe raw (7:05 PM):** `IOServiceOpen` OK. Ping with byte 5 = 0..255: 256 x 0xE00002C9; byte 6 = 0..255:
  256 x 0xE00002C9; plain ping, ping + 4-byte payload: 0xE00002C9. **Unknown command 240 reached the SEP
  (`SEP cmd(240) ... acmErr=-3`) and got the same -3 as ping.** Kernel tally for the run: cmd 29 x514, cmd 25 x27,
  cmd 36 x1, cmd 240 x1, every one `acmErr=-3`.
- **Reading:** the SEP's credential manager answers a command that does not exist exactly like a ping, so it refuses
  every request before looking at the command or its bytes. It is not our request format, a version byte or a
  particular command: after accepting the init it is in a state that refuses all work.
- **Correction to sections 15-18:** this phone's SEP runs the **iOS 15.8.8 sepOS** (the phone's own official build;
  plan 76), not a 16.7 one. The iOS 16.1 and 16.7.16 ports run on the same 15.8.8 SEP with "SEP & passcode verified"
  (STATUS.md), so the 16.7 comparison was still the useful reference. The 15.8.8 kernel's driver (k15-iphone.raw,
  Darwin 21.6, S8000) builds the same init (`SCRD 0a 28`) and the same command header: the protocol is the same in
  15.8.8, 16.7 and 17. Precedent: the 15.8.8 SEP already rejects iOS 16's newer Touch ID template commands
  (STATUS.md).
- Also ruled out: the SEP-initiated messages seen on these boots (`AppleSEPGenericTransfer` 0xfc/0xff, a
  `handleSEPMessage: Got message from SEP` line) are Touch ID traffic, not the credential manager.
- **Biggest remaining difference from the working iOS 16 ports:** how the SEP is started. The ports let the kernel boot
  it early from iBoot's firmware; our storage boot loads it late from userland (`seputil --load` by plusra1n-sep, after
  the RAM xART exists), and iOS 17's AppleSEPBooter::bootSEP differs from 16.7's (a new "BootPatch" step in the early
  ROM exchange). The SEP boots and serves xART and AKS either way. No saved baseline log from an iOS 16 port contains
  credential-manager lines.
- **Next (needs the owner):** a baseline from the iOS 16.7.16 port on this phone (does its credential manager answer
  commands, and in what order do the SEP messages arrive?), weighed against running the 15.8.8 SEP on the real xART.

## 20. Baseline on the stock 15.8.8 kernel, storage hidden: built (2026-12-11 ~7:10-7:32 PM ET, Mac only, owner OK)

**Why:** the iOS 16 ports that worked with this 15.8.8 SEP were deleted when iOS 17 was installed (install17 replaces
disk1s8), so they cannot be the baseline. A RAM-only run on the phone's own stock 15.8.8 kernel answers the question
instead: with the SEP loaded late from userland on a RAM xART (as our iOS 17 boot does), does its credential manager
answer? Yes -> the cause is in iOS 17's kernel side; no -> it is the late-load / RAM-xART path.

**Safety design:** plan 76 allows formatting a RAM disk only where no NVMe exists. The stock ramdisk sees NVMe,
Effaceable and the real xART, and the 15.8.8 kernel has no H6 read-only hold. So the boot hides storage instead:
`stock-sshrd-nostorage` is the stock 15.8.8 SSHRD (kernel `76259fe8…`, ramdisk `f2728656…`, trust cache `98d14728…`,
byte-identical to the stock bundle) with a devicetree changed in exactly two bytes: `apcie,s8000` -> `apcie,h8000` and
`nvme-mmu,s8000` -> `nvme-mmu,h8000`. In the 15.8.8 kernel only AppleS8000PCIe matches the first and only AppleNVMeMMU
the second, so PCIe (NVMe s3e, Wi-Fi, modem) never comes up: the same storage-free environment as the E1 kernel of the
3c run. `boot-stock-sshrd --no-storage --plan` passes (retained, verified iBSS/iBEC; no SEP image sent). The stock
firmware resources were re-extracted from the pinned 15.8.8 IPSW already in `inputs/ipsw` (`fetch-bootstrap`).

**Run:** `ios17-test sep-ram-stock` = sep-ram (the 3c recipe, unchanged steps and guards) with `variant='stock15'`:
Mac-side check that the last boot was the no-storage bundle; B0 on the phone (Darwin 21, the stock ramdisk boot-args,
no disk nodes / NVMe / PCIe or NVMe-MMU driver, `apcie,h8000` live, no Effaceable, no IONVRAM resource, sep-booted
No, one xART node); then hdik ram:// 32 MiB, newfs_apfs, mount at /mnt7 (the restore seputil's xART path, as in 3c),
gigalocker byte copy, `seputil --gigalocker-init`, `seputil --load` of the phone's sepOS; once sep-booted = Yes, the
pinned `acmprobe raw` is copied into /mnt1 (hash-checked; its chmod allowed once) and run, and the kernel's ACM answers
are tallied. Typed tokens: `BOOT STOCK RAMDISK` (boot), `LOAD SEP` (before gigalocker-init).

**Probe:** rebuilt for iOS 15.0+ with an IOKit `Versions/A` fallback (the ramdisk has no shared cache): cdhash
`0bf2f5a2…`, pinned for both boards; iOS 17 bundle rebuilt (kernel `a474a3a3440c…` unchanged, trust cache 2602 with the
new cdhash). Tests: 14 new or updated (holds against the phone's devicetree and the 15.8.8 kernel, B0 refusals, wiring);
full suite 1096, only the known STORAGE_TOUCH failure.

**Next (needs the owner):** battery check over port 2223 on the current iOS 17 boot, owner DFU, `boot-stock-sshrd
--no-storage`, `ios17-test sep-ram-stock`.

## 21. Stock baseline, attempt 1: lost to a hand-run full `ioreg -l` (2026-12-11 8:50-8:52 PM ET)

- **Battery:** not read before the boot. The phone was already leaving the iOS 17 boot (SSH resets) when DFU appeared at
  ~8:50 PM; last reading 50 % at 7:33 PM, not charging. The iOS 17 boot does not charge.
- **Boot (8:51 PM):** `boot-stock-sshrd --no-storage` (receipt boot-args `rd=md0 debug=0x2014e cs_enforcement_disable=1
  panic-wait-forever=1 -v keepsyms=1 panic=0 wdt=-1`); SSH OK, `Darwin 21.6.0 ... RELEASE_ARM64_S8000 iPhone8,2`.
- **Hang (8:51:40 PM):** `ioreg -r -c AppleSmartBattery` returned nothing (no such class on iPhone; the gauge is
  `AppleHDQGasGaugeControl`). A follow-up **full `ioreg -w0 -l`**, run by hand outside the test, hung the phone: SSH
  reset, off USB by 8:51:55 PM, screen blank, no self-reset (`wdt=-1`). This is the documented stock-15.8.8 `ioreg -l`
  hang (sep-research.md, H2 notes). `sep-ram-stock`'s own command guard refuses this dump; the hand-run read bypassed it.
- **Result:** none. The SEP was not loaded, the probe did not run, and nothing was written (RAM-only boot, storage hidden).
- **Next:** forced reset, charge, owner DFU, the same two steps; battery only with a class-restricted read.

## 22. Stock baseline, attempt 2: the 15.8.8 kernel needs a GPT on the RAM xART (2026-12-11 9:34-9:45 PM ET)

- **Boot:** owner DFU 9:34 PM, `boot-stock-sshrd --no-storage` 9:35 PM, SSH OK (Darwin 21.6.0). **Battery not
  measurable on this ramdisk:** `AppleARMPMUCharger` shows placeholders (`CurrentCapacity` 100, `CapacityEstimated` Yes,
  `BootVoltage` 65535) and `AppleHDQGasGaugeControl` has no values; `ExternalConnected` Yes; the phone had ~40 min on a
  charger after the forced reset (last real reading 50 % at 7:33 PM). Only class-restricted ioreg reads were used.
- **sep-ram-stock (9:35 PM): B0 passed** (stock ramdisk, storage held, no storage / Effaceable / IONVRAM, SEP not
  started, UUID matches). It then **stopped safely**: `hdik ram://65536` gave disk0 and `newfs_apfs -v xART /dev/disk0`
  returned 0, but no volume node appeared (`Expected one xART volume on the RAM disk, found 0`). The SEP was not loaded.
- **Why (checked on that boot, RAM only, storage hidden):** the 15.8.8 APFS only probes media typed as an APFS
  partition. On iOS 17 the same newfs on the bare RAM disk gave disk1/disk1s1 (3c run); on 15.8.8 nothing, even a minute
  later. File-backed `hdik` images (in the /mnt9 tmpfs) attach **read-only** on this ramdisk (`Writable = No`): a
  Mac-made APFS image (`-layout NONE`) gets no container; a GPT one gets `disk2s1s1` but `mount_apfs` says
  `Permission denied` and `newfs_apfs` on a zeroed GPT image's partition says `Permission denied` (this likely also
  explains REHOST "T2 run 1"). **What works:** write a GPT onto the writable `ram://` disk (`dd` of LBA 0-39 and the last
  33 sectors to `/dev/rdisk0`): the kernel re-probes it on close into `disk0s1` (APFS type); `newfs_apfs -v xART
  /dev/disk0s1` gives `disk0s1s1` = xART, which mounts read-write at /mnt7 and takes a write. Repeated with the exact
  generated bytes on a second fresh RAM disk (disk4): same result. Every write went to `ram://` disks or tmpfs.
- **Change:** `ram_gpt_layout()` builds a deterministic GPT (one APFS partition, LBA 40-65495, as hdiutil GPTSPUD; fixed
  GUIDs, valid CRCs). In `sep-ram-stock` only: push both halves to /mnt9 (hash-checked), `ram_disk_check` the whole RAM
  disk again, two one-time allowed `dd` writes to `/dev/r<that disk>`, wait for exactly `<disk>`, `<disk>s1`,
  `ram_disk_check` the partition, format the partition instead of the whole disk, wait up to 10 s for the xART volume.
  `ram_disk_check` now also accepts `diskNsMs1` (the APFS volume inside the partition); `diskNsMsK` with K > 1 is still
  refused by shape. The E1 path is unchanged. Tests: 9 new; full suite 1104, only the known STORAGE_TOUCH failure.
- **Phone last known:** still on that ramdisk with test RAM disks attached, so B0 cannot pass again: the next run needs
  a fresh boot (forced reset, owner DFU).

## 23. Stock baseline result: the stock 15.8.8 kernel's credential manager is answered by the same SEP (2026-12-12 9:12-9:16 AM ET)

- **Boot:** owner DFU 9:12 AM (after a forced reset), `boot-stock-sshrd --no-storage` 9:13 AM, SSH OK (Darwin 21.6.0).
  Battery not measurable on this ramdisk (section 22); the phone was on USB power overnight.
- **sep-ram-stock (9:13-9:15 AM):** B0 passed; the section 22 GPT step worked (`disk0s1`, then `disk0s1s1` = xART,
  read-write at /mnt7, gigalocker byte copy verified); `seputil --gigalocker-init` completed; `seputil --load` of the
  phone's 15.8.8 sepOS: Tz0, IMG4, trace boot timer, **SEP/OS is alive** (+57 s boot time), `sep-booted` Yes for the
  whole 120 s watch. Verdict GO, no stop lines. Shmbuf `{ 0x816a84000, 0x5a000 }`.
- **acmprobe raw (+183 s):** `IOServiceOpen` 0; **init `cmd(10)` acmErr=0; ping `cmd(29)` acmErr=0 four times (byte-5,
  byte-6, plain, with payload); unknown `cmd(240)` -3** (the correct refusal of a nonexistent command: a working
  control). On iOS 17 the same probe got -3 for every command, ping included (section 19).
- **Answer:** with the SEP loaded late from userland on a RAM xART, exactly as on our iOS 17 boot, the 15.8.8 SEP's
  credential manager works. **The late-load / RAM-xART path is ruled out; the cause is on iOS 17's kernel side.**
- **Side note (weak lead):** 15.x kernels give the SEP a 0x5a000-byte shmbuf; the iOS 16.1 ramdisk kernel and iOS 17
  give 0x5b000. iOS 16 worked with this SEP, so the size alone is probably not the cause.
- **Also seen:** the init here is lazy (sent when the probe first opened the user client, `getSEPEndpoint: Initializing
  SEP endpoint`), right before the first command; on iOS 17 it is sent at boot +56 s by the system's own clients.
- **Next (Mac only, read-only):** diff the iOS 17 and iOS 16.7 kernel paths that a req=4 command uses after the
  credential manager (AppleSEPManager endpoint send, the 16 KB OOL buffer allocate/register/map, and the message
  format), since req=1 (init) works on iOS 17 and every req=4 fails before the SEP reads it. Phone: left on this
  ramdisk with the SEP running; force reset whenever convenient (nothing on it needs keeping).

## 24. Narrowing to the iOS 17 kernel: E1 + probe (2026-12-12 ~9:20-9:50 AM ET, Mac only)

**Read-only comparisons after section 23 (all on the Mac):**
- **The iOS 17 kernel is a T8010 (A10, iPad7b) build;** 15.8.8 and 16.7 are S8000. Its AppleSEPManager adds an SEP MPM
  DART mapper, dynamic-object mapping, `SEPApNonce`/`SEPEpoch` endpoints and `AppleSEPXART::_getApManifestHash`.
- **Buffer addressing looks the same:** `AppleSEPControl::cmsgSET_OOL_IN/OUT` is the same code in 16.7 and 17 (opcode
  4/5 with the length, then 2/3 with the address >> 12 from `IOSlaveMemory` vtable 0x80); the phone's devicetree gives
  the SEP no DART (no `iommu-parent`, no SEP mapper), so its buffers stay physical on both kernels. Weak lead only.
- **Same endpoint:** the credential manager is SEP endpoint 10 on both boots (`SEP EP 10 enabled`).
- **Red herring:** the iOS 17 assert `_sepContext.responseDataLength >= sizeof(SCRDResponsePayload_v1)` follows each -3
  (cmd 25 at +58.87 s); it is a consequence of the refusal, not a separate cause. All three kernels have that check.
- **xART traffic differs but is explained by userland:** iOS 17 fetched SEP-xART 0xc991 and USER-xART 0x46dd (the same
  records as the stock boot), then saved many new USER/SEP-xART records (keybag and locker work by iOS 17's daemons).
- **Remaining split:** on the stock ramdisk almost nothing else talks to the SEP; on the S2 boot keystore, biometrics,
  Lockdown Mode and the RAM keybag do. The test that separates "iOS 17 kernel" from "iOS 17 userland" is the same raw
  probe on the **iOS 17 kernel with a bare ramdisk** (the E1 kernel-swap bundle of 3c).

**Built:**
- `sep-ram` (E1) now also runs the pinned `acmprobe raw` once the SEP is up, only when the booted bundle's own
  trustcache.img4 lists the probe's cdhash (`bundle_trusts`). The probe's cdhash `0bf2f5a2…` is added to both
  `*-21H461/trustcache-extra.json` (kernel-swap bundles only). The iOS 17 restore ramdisk has
  `IOKit.framework/Versions/A/IOKit` and `libSystem` (checked read-only on the Mac), all the probe links. Tests: 6 new;
  full suite 1109, only the known STORAGE_TOUCH failure. Commit `6e0b2d6`.
- The `n66ap-21H461` kernel is rebuilt with the E1 flags (`--trailer monitor16 --fb-ladder --userland 17 --pmu --sn2400
  --charging --pcie e1`): raw `70dde81a7d25fd4e…`, identical to 3c. **The S2 storage kernel record is therefore
  replaced; rebuild the S2 kernel before the next `boot ios17`.**
- The kernel-swap bundle build (`build ios16-sshrd --kernel-from n66ap-21H461 --replace`, NOSEP-1 off in the working
  copy for that build only) stopped at the macOS administrator dialog (`hdiutil create ... -copyuid root`): nobody was
  there to approve it. NOSEP-1 is back on (matches git); the previous bundle is untouched.

**Next (needs the owner):** approve the admin dialog during the bundle build, then force reset + DFU,
`boot ios16-sshrd --kernel-from n66ap-21H461`, `ios17-test sep-ram` (token `LOAD SEP`). Probe answers -> the iOS 17
kernel is fine and the cause is something on the S2 boot (another SEP client or the boot order); -3 -> the iOS 17
(T8010) kernel itself.

## 25. E1 + probe result: the iOS 17 kernel itself (2026-12-12 10:00-10:08 AM ET)

- **Build:** owner approved the admin dialog; kernel-swap bundle = E1 kernel `70dde81a7d25…`, devicetree P1 holds +
  NOSLEEP-1 (no NOSEP-1, as 3c), trust cache +24 including the probe (`bundle_trusts` True). NOSEP-1 back on after.
- **Boot:** owner DFU 10:00 AM, `boot ios16-sshrd --kernel-from n66ap-21H461` (token `BOOT IOS16 RAMDISK`), SSH OK on
  Darwin 23.6.0 (T8010 kernel). Battery not measured (the phone had been on USB power since the evening).
- **sep-ram (10:01-10:08 AM):** B0 passed; RAM xART on `disk1s1`, gigalocker-init, `seputil --load`: SEP/OS alive,
  verdict XART-SERVED (bypass line, as 3c), no stop lines.
- **Credential manager, bare ramdisk userland:** init `cmd(10)` acmErr 0 at +0.9 s after SEP alive; the kernel's own
  `cmd(25)` -3 at once; the raw probe: **every ping (byte 5 x256, byte 6 x256, plain, with payload) and cmd 240: -3**
  (0xE00002C9). The same refusal as the full S2 boot (section 19).
- **Answer:** with no iOS 17 daemons and no other SEP clients, the iOS 17 kernel still gets -3 for every command;
  the stock 15.8.8 kernel on the same phone, sepOS and RAM xART path gets answers (section 23). **The cause is in the
  iOS 17 (T8010) kernel.** Userland, keybag, biometrics and boot order are ruled out.
- **Phone:** left on this E1 boot with the SEP running (force reset whenever convenient). The `n66ap-21H461` kernel
  record is the E1 kernel: rebuild the S2 kernel before any `boot ios17`.
- **Next (Mac only):** compare the ACM -> SEP path of the 15.8.8 kernel (works with this SEP) against 17, below the
  credential manager: what differs between the req=1 init (accepted) and a req=4 command (refused), in AppleSEPManager
  endpoint/OOL handling and the A7IOP mailbox of the T8010 build. Also check whether the iOS 16.7 port's credential
  manager ever really worked with this sepOS (the "16.7 works" premise).

## 26. Cause found: the iOS 16+ request header; ACM-V0 kernel stage (2026-12-12 ~10:10-10:35 AM ET, Mac only)

**Cause (read by hand in the 15.8.8, 16.7 and 17.7.11 credential-manager kexts):**
- From iOS 16 on, `AppleCredentialManager::_performCommand` builds a 28-byte request header `{u32 0x001c0001 (version 1,
  size 0x1c), u32 sequence ([this+0x16c]+1), u32 0, u32 context, u64 0, u32 0}` and passes it to `sendSEPCommand`, which,
  for req=4 only, writes header + command into the SEP buffer (`cmp w20, #4; b.ne` -> `writeToSEPBuffer(header,
  0x1c, cmd, len)`; null header = error). The init (req=1) is written alone.
- **15.8.8 has no header at all:** `_performCommand` calls `sendSEPCommand(req=4, cmd, len, ...)` and
  `writeToSEPBuffer(cmd, len)` writes the 'SCRD' command at offset 0 (a ping is inLen 8, on iOS 17 inLen 36).
- The phone's 15.8.8 sepOS therefore reads the header as the command and answers kACMErrorBadParameter (-3) to every
  req=4 command, while the header-less init works: exactly sections 17, 19, 23 and 25. Our earlier "the same in 15.8.8,
  16.7 and 17" was wrong for 15.8.8 (the 16.7 vs 17 comparison was right: both add the header).
- iOS 16.7 adds the header too, which fits KNOWN_ISSUES (cmd 36 -3 on the 16.7 port): passcode, keybag and Touch ID use
  other SEP endpoints, and iOS 16 activation did not need the credential manager to answer.
- **Reply side:** both read an SCRDResponsePayload_v1 header (version byte nonzero, u16 header size at +2) and skip it by
  its own size; 15.8.8 needs >= 8 bytes, iOS 17 >= 12 (`cmp x9, #0xb`); iOS 17's requestId/responseId check only logs.

**ACM-V0 (`kernel_acmv0_17.py`, `acm-v0-17.json` for both boards), two words in sendSEPCommand (0xfffffff0068eddf0):**
- `0xfffffff0068edeb8`: `b.ne 0xfffffff0068edeec` (`0x540001a1`) -> `b` to the same target (`0x1400000d`): req=4 takes
  the header-less path that req=1 uses, as 15.8.8 does for every request.
- `0xfffffff0068ee190`: `cmp x9, #0xb` (`0xf1002d3f`) -> `cmp x9, #0x7` (`0xf1001d3f`): the 15.8.8 reply floor.
- Pinned with guards, re-derived from the code shape by `find_sites()` (exactly one of each, same function), applied on
  the e3 kernel with ACM-NOWAIT and ACM-SCRD-RETRY; the storage boot requires it. Tests: 11 new; full suite 1120, only
  the known STORAGE_TOUCH failure. Commit `ac7a0b4`.
- **Rebuilt:** `build ios17 --replace`: S2 storage bundle with e3 kernel `28313411f0dd…` (lock-state 2, ACM-NOWAIT 4,
  SCRD-RETRY 1, ACM-V0 2 sites), trust cache 2602; the kernel-swap bundle was rebuilt with it too (so the E1 bundle is
  gone; rebuild as in section 25 to repeat E1).
- **What it cannot fix by itself:** iOS 17 userland may build some command payloads (e.g. cmd 36 context create) in a
  newer layout than the 15.8.8 SEP knows. The probe's ping and the system's own traffic will show which.

**Next (needs the owner):** the S2 + modem boot (`boot ios17`, tokens as before), `ios17-test sep-check` and
`acm-probe` (port 2224): ping should answer 0 now; then read cmd 25 / 36 / 51 and try activation in Setup. Battery: not
measurable on the ramdisks (placeholder values); read it over port 2223 right after the S2 boot.

## 27. ACM-V0 on the phone: the SEP's credential manager answers iOS 17 (2026-12-12 10:34-10:37 AM ET)

- **Boot:** owner DFU 10:34 AM, `boot ios17` (S2 + modem, kernel `28313411f0dd…`, tokens BOOT IOS17, SEP KEYBAG, START
  MODEM, TOUCH T4F, CPU 912); iOS +24 s, SSH OK. **Battery 100 %** (StateOfCharge 100, 4.094 V, 27.9 °C), read over
  port 2223 with a class-restricted `ioreg -r -c AppleARMPMUCharger` (the phone charged on USB overnight).
- **sep-check (10:36 AM): STOP-RULE ALARMS none**; lock state 3; SpringBoard, keybagd, CommCenter up.
- **Credential manager:** init `cmd(10)` 0; then **about 23 commands answered with no error** (each reply parsed; the
  expected `requestId(n) != responseId(0)` log, since 15.8.8 replies carry no id). Remaining errors: `cmd(25)` -7 / -1 for
  a few environment variables, `cmd(51)` -3 (likely newer than 15.8.8), and the probe's deliberate `cmd(240)` -3.
  **No `cmd(36)` (context create) error** on this boot; before ACM-V0 it failed on every boot.
- **acm-probe (10:36 AM):** `ACMPing` through iOS 17's LocalAuthentication = **0**; raw ping (plain, with payload) = 0;
  unknown cmd 240 = -3 (correct refusal). The probe's default mode then segfaulted after the first
  ACMGetEnvironmentVariable (a probe bug: its guessed prototype now gets real answers), so it did not reach its own
  context-create step.
- **Next (owner):** try activation in Setup on this boot. Lockdown asks for pairing on the phone ("Trust"), so the
  activation state was not read over USB.

## 28. Activation after ACM-V0: stops at "Failed to retrieve IMEI" (2026-12-12 10:39-10:49 AM ET)

- Owner tried activation twice on the section 27 boot (07:39:46 and 07:49:06 PST = 10:39 and 10:49 AM ET); both times
  the same generic screen as every earlier attempt ("Unable to Activate … without an internet connection"; photos in
  plusra1n-research `2026-12-12-acmv0-activation/`). The screen text carries no information; the logs do.
- **mobileactivationd's own log** (`/private/var/mobile/Library/Logs/mobileactivationd/mobileactivationd.log.0`, read
  over SSH): both attempts `createTunnel1SessionInfo: Session creation requested by Setup` -> `Failed to copy ingest data.
  // ... Code=-1 "Failed to retrieve IMEI." ... -[MACollectionInterface copyIngestData:]` (SourceLine 428). It never
  sends a request to Apple.
- **Compared with Dec 11 (section 12):** then, the same attempt hit two problems: the SEP key step (`SEPClientObject:
  createKey` -> cmd 36 -3 -> `ACMContextCreate failed`) and MobileGestalt's `No IMEI in CT mobile equipment info
  dictionary`. Today there is no ACM error at all (identityservicesd's createKey calls at boot pass too), so the SEP
  blocker is gone and only the IMEI one remains. It is not a step further in the flow; it is the remaining blocker.
- **CommCenter** (unified log copied read-only, `var-db-logs*.tar`, opened as a logarchive with yesterday's format files
  filling the gaps): `Unable to supply dictionary; MEID(ready=1) and IMEI(ready=0)` at each query (07:38:12, 07:39:45-46).
  The modem booted normally (`Baseband bootup succeeded` 07:36:48, `radio alive`), as on Dec 11. Not a timing issue: the
  07:49 retry, 12 min after the modem booted, failed the same way.
- Dec 11 differs in one point: CommCenter then did hold the IMEI (symptomsd's CTShim equipment list showed it at 13:39),
  yet MobileGestalt still reported no IMEI. So there may be two IMEI problems: CommCenter's IMEI readiness (today) and
  how MobileGestalt reads CommCenter's equipment dictionary (Dec 11).
- **Next (Mac only):** find where CommCenter sets IMEI ready (iOS 17 iPad CommCenter on the iPhone modem; per-slot
  `subscr.sim.1`, No SIM) and what MobileGestalt's IMEI query expects.

## 29. Why CommCenter has no IMEI: first look (2026-12-12 ~10:50-10:56 AM ET, Mac only, read-only)

- CommCenter (21H461 iPad build, copied read-only from the phone to plusra1n-research `2026-12-12-commcenter/`).
- `Unable to supply dictionary; MEID(ready=%d) and IMEI(ready=%lu)` is logged from 0x1007faae8, in the per-slot
  copyMobileEquipmentInfo path (the same function logs `Invalid slot %s for copyMobileEquipmentInfo` at 0x1007faa78).
  `MEID(ready)` = byte [obj+0x200] (MEID string at +0x1e8); `IMEI(ready)` = 1 only if the std::map at [obj+0x208/0x210]
  (int key, probably the SIM slot) holds an entry for the queried slot. Today that map has no entry.
- Another component keeps IMEIs in a per-slot map at [obj+0xd8], logs `#I IMEI = %s` (0x1011b31c0), republishes
  them (0x1011b3304; slots 0-3; `Unhandled SIM slot for IMEI %s`, `#I Setting the IMEI: %s`), with a `device_imeis`
  REST property and `/cc/prefs-nb/imeis`. None of these lines are in either day's log, so that map may never be filled.
- Both days look the same up to here: modem booted, DMS client started, `Get Device Serial Numbers` (QMI DMS 0x0025)
  sent and answered (payload redacted in the log), operating mode kOnline, No SIM, `bundle type (kUnknown) is not SIM
  based`, `schedule timer for RUIM alert`. Dec 11 still showed the IMEI in symptomsd's CTShim list at 13:39 (4.5 min
  after the modem booted) yet MobileGestalt reported none; today CommCenter reports IMEI(ready=0) at 1.5-12 min.
- **Open:** where the DMS serial-number reply is turned into the IMEI entry, and why it is not stored on this boot
  (slot key, No SIM, or the iPad build's capabilities). Needs more of CommCenter read by hand (large binary).

## 30. IMEI root cause (owner-requested multi-agent workflow, 2026-12-12 ~10:58-11:29 AM ET, Mac only, read-only)

Seven agents (four investigations, a synthesis, two adversarial verifiers; neither verifier refuted it); key facts re-checked by hand.
Code: CommCenter plus the 21H461 iPad shared cache already extracted at `~/f2log/31-cache` (libCommCenterMCommandDrivers,
libCommCenterCommandDrivers, libMobileGestalt, mobileactivationd).

**Write path (PROVEN):** DMS client start -> `capabilities::ct::supportsGemini()` false -> request mask 0xff minus held bits
(fresh driver: none) -> QMI DMS 0x0025 Get Device Serial Numbers (querySerialNumbers 0x201ab5e7c). Reply handler 0x201ab7d38:
MEID TLV 0x12 -> `DMSCommandDriver::setMeid` (called with "" even when the TLV is absent, so `setting meid` / MEID(ready=1)
prove nothing); IMEI TLV 0x11 -> `DMSCommandDriver::setImei(slot, imei)` 0x203c7356c, which logs `#I updating imei %s for slot
%s` and publishes REST property `/cc/prefs-nb/imeis` only if the value differs from what it holds (empty = default = silent).
SubscriberSimController's map at +0x208 (IMEI(ready)) only observes that property; setImei is its only writer. No iPad/iPhone,
No SIM, bundle-type or slot gate sits on this path; supportsGemini() takes the same branch both days.

**The two days differ at exactly one point (re-checked):**
- Dec 11 13:35:07.435: `setting meid <private>` then `#I updating imei <private> for slot kOne`.
- Dec 12 07:36:49.083: `setting meid <private>` only. No `updating imei`, no `GetDeviceSerialNumbers returned error`.
So the modem's one 0x0025 reply on Dec 12 carried no usable IMEI (TLV 0x11 absent, empty, or failing to parse; the payload is
redacted in the log). CommCenter, CoreTelephony, MobileGestalt and mobileactivationd drop nothing.

**Corrections to sections 12, 28 and 29:**
- On Dec 11 the IMEI step **passed**: both Setup errors (13:37:35, 13:42:01) are `Failed to copy ingest data` (852) ->
  `Failed to collect signing key attestation.` (SourceLine 528) -> 154 `Invalid input`; the IMEI check (428) runs before 528.
  The Dec 11 `No IMEI in CT mobile equipment info dictionary` lines come from the optional IMEI2 (second slot) lookup, which a
  single-SIM phone never has and mobileactivationd ignores. There was no second IMEI problem.
- So Dec 11's real blocker was the SEP signing-key attestation (ACM), the one ACM-V0 targets; today activation stops earlier,
  at the IMEI, so the attestation step is untested with ACM-V0. Expect to meet SourceLine 528 again once the IMEI flows.
- The "12 minutes later, not timing" note in section 28 is wrong: CommCenter asks the modem only once, at DMS client start,
  so the 07:49 retry never asked again. Timing at boot is not ruled out.
- The `IMEI = %s` / `Setting the IMEI` component (0x1011b3170 / 0x1011b3304) only consumes the IMEI for postponement info.

**Modem-side differences (PROVEN in the logs):** image push 8374 ms (Dec 11) vs 4122 ms (Dec 12); `setPowerOnBBPMUPinGated`
delay 1433250 ns vs 9020875 ns; `GetCurrentPRLInfo returned error=0x004a` on Dec 11 only; the 0x0025 reply took ~45 ms vs ~91 ms.
The AP-served modem inputs match where checked (efs1.bin sha `f91c4959…` on Dec 11 boots and today, same Mav13 files). The
kernels differ only in the ACM stages (SCRD-RETRY, ACM-V0), which do not touch the modem. The ABM log folders on the phone
were empty today (copied read-only).

**Next, cheapest first (each needs the owner's OK; none changes or invents an identity):**
1. Same-boot re-query: restart CommCenter on the phone once (a fresh DMSCommandDriver asks the modem again). If `updating imei`
   then appears, the cause is a boot-time race and the fix is a one-shot re-query after the modem is ready. The restart may
   power-cycle the modem and push its images again; the firmware updater stays blocked (firmware held aside, sep-check stop lines).
2. If not: capture the 0x0025 reply's TLV IDs and lengths only (never values) and compare the AP-served modem files with Dec 11.

## 31. Re-query test: the modem itself has no identity on this boot (2026-12-12 11:35-11:48 AM ET, owner OK)

- **CommCenter restart (owner OK, 08:35-08:36 PST = 11:35 AM ET):** SIGTERM ignored; `kill -9 112`; launchd started
  CommCenter 2198; the kernel power-cycled the modem (`All CommCenter clients are gone, powering radio off` ->
  `powercycling baseband` -> `radio alive` at uptime 3663.9 s, PMU delays ~0.4 ms), no updater line. Owner retry 08:45:45
  PST: mobileactivationd again `Failed to retrieve IMEI.` So it is **not a boot race**: a freshly power-cycled modem asked
  again also returns no IMEI.
- **CommCenter's `com.apple.commcenter.device_specific_nobackup` prefs (copied read-only, only presence/lengths read):**
  `meid` = "" (empty), `imei_svns` present (one entry), **no `imeis` key**. The modem's serial-number reply carried only the
  IMEI SVN: no IMEI and no MEID (MEID(ready=1) was the empty-string publish).
- **The served modem file system was rewritten at boot:** `/private/var/wireless/baseband_data/bbfs/efs1.bin` now hashes
  `0649980e…` (served as the pinned `f91c4959…`, read back by plusra1n-bbfs). Same header layout (IMGEFS1), one 4-byte
  header field changed (offset 0x2f, looks like a checksum, not a counter), whole encrypted body different. RAM copy only;
  the real Baseband Data volume (disk1s4) is never mounted. Copy kept in plusra1n-research.
- RFS sequence identical on Dec 11 and today (`Enabling RFS Sync indication`, `Baseband requested rfs sync`, `Sync token:
  Old = 0 New = 2`, `Flush completed with success: 1`). The unified log on the phone stopped being written to disk at
  ~07:42 PST (Persist tracev3 frozen at 5150336 bytes), so later events are only in logd's memory.
- **Reading:** today the modem runs on defaults (no IMEI/MEID, a PRL where Dec 11 had none) although it was served the
  same pinned efs1.bin that gave the IMEI at the Dec 11 4:33 PM boot. **Leading hypothesis (unproven):** every modem boot
  syncs a new efs1.bin that we discard (RAM), and we serve the old one again; if the modem keeps its own version state, it
  may now reject the old image as stale and fall back to defaults.
- **Caution until understood:** no further modem boots (`START MODEM`) and never mount disk1s4 writable, so a defaulted
  image can never replace the phone's real one.

## 32. Why the modem has no identity: second workflow + the factory-data lead (2026-12-12 ~11:50 AM-12:28 PM ET)

Owner-requested workflow (7 agents, read-only; neither verifier refuted the mechanism). Key facts re-checked by hand.
- **The identity was already missing at the first DMS reply** (07:36:49.083 PST), six seconds before the modem's first
  RFS sync (07:36:54.977): the sync recorded the loss, it did not cause it. Dec 11 had the IMEI before its sync too.
- **AP side has no version check:** BBUpdater's boot loader (libBBUpdaterDynamic 0x1fdf30bac) checks efsN.bin only by size
  (header image_src + code_size + 0x28 == file size); f91c passes. The RFS sync token is in memory only (state+0xc8) and
  starts at 0 every boot; "Old = 0 New = 2" is normal. ABM's health-module EFS erase path was not started. A sync saves the
  modem's m9kefs1 record as bbfs/efs1.bin (old file moved to backup/ during the write, then deleted), so backup/ is
  normally empty and Mav13 uses only efs1.bin.
- Header correction: the changed 4 bytes are at file offset 0x33-0x36 (section 31 said 0x2f; 0x2f holds 0x01).
- **Leading explanation:** modem-side state that survives power-off (the modem's Sahara hello reports a "SPI NOR vendor";
  repair sources describe a baseband EEPROM with IMEI/calibration) rejects the replayed Dec 2 image as stale and the
  modem starts a default EFS. Dec 11 4:33 PM was the first replay (worked; its sync was lost at power-off); every later
  boot with logs failed, and the evening boots' radio timing looks like today's. Not proven (the deciding abm:bbu lines,
  e.g. "Baseband indicating EFS erase", "EFS file verify status", "Loaded EFS1", are <private>). Kernel/power timing
  differences at the 5:54 PM kernel change are an alternative candidate.
- **Factory-data lead (new, PROVEN in the logs):** on both days CommCenter (libamsupport) asked for the baseband factory
  records `bbcl`, `bbpv`, `bbpc` and got `AMFDRDataLocalCopy: Failed to read data: code=4` / `foundData is NULL: code=10`.
  The local factory-data store is `/private/var/hardware/FactoryData/System/Library/Caches/com.apple.factorydata`
  (strings in the 21H461 cache) on the **Hardware** volume, disk1s5, which a stock phone mounts at /private/var/hardware.
  On our boots /private/var/hardware is an empty tmpfs folder (checked read-only), so the modem never gets its factory
  calibration/provisioning. Whether those records exist on this phone and restore its identity is the next question.
- **Safety:** never mount disk1s4 writable; no normal (untethered) start of the phone until understood (after a dead
  battery or force reset, go straight to DFU/Recovery); no Apple restore/update without the owner's decision; never
  serve or promote the defaulted 0649 image; the f91c original stays pinned and is the only identity-bearing copy.

## 33. Factory data mounted; and the phone's RAM /var is full (2026-12-12 12:28-12:35 PM ET, owner OK)

- **Hardware volume (owner OK):** `mount_apfs -o ro,nodev,nosuid /dev/disk1s5 /private/var/hardware` on the running S2 boot
  (09:30 PST); mount confirmed read-only. FactoryData present (Dec 2): `com.apple.factorydata/` holds `bbcl-…` (baseband
  calibration, ~188 KB), `bbpv-…` (baseband provisioning, ~2.9 KB) and other records; **no `bbpc`**. (File names carry the
  phone's serial and chip ids; not recorded here.)
- CommCenter restarted (kill -9 2198 -> 3868), modem power-cycled (`radio alive` at uptime 6951 s). Owner retry 09:34:55
  PST: `Failed to copy ingest data` again. CommCenter's prefs still show no IMEI.
- **But `/private/var` (tmpfs, 512 MiB) is 100 % full** (0 bytes free; checked read-only). It filled between ~07:38 and
  ~07:42 PST (the unified log stopped persisting at ~07:42, CommCenter's nobackup prefs last written 07:38), i.e. **after**
  the first DMS reply (07:36:49, already without IMEI). Visible use ~310 MB: `db/uuidtext` 124 MB, `mobile/Library/LASD`
  86 MB, `db/analyticsd` 31 MB, `containers` 15 MB; ~200 MB more is not visible to du (likely deleted-but-open files).
  No swap file. On Dec 11 the same 512 MiB lasted (logs persisted for hours): with ACM refusing everything far fewer
  services ran; with ACM-V0 more daemons write (location, analytics).
- **Consequence:** the full /var does not explain the missing IMEI at the first reply, but it invalidates the later
  same-boot tests (CommCenter restart, factory data): CommCenter/ABM/AMFDR could not write anything after ~07:42.
  The factory-data test has to be repeated with free space in /var.
- **Infrastructure fix needed:** a larger /private/var tmpfs (or trimming what fills it) for every S2 boot from now on.

## 34. Fair factory-data test: still no IMEI; CommCenter cannot read the local factory data (2026-12-12 12:36-12:40 PM ET, owner OK)

- **Freed RAM /var (owner OK):** no `rm` on the system; the 13 files under `mobile/Library/LASD` and `db/analyticsd` were
  truncated with shell redirection (RAM tmpfs only, mount checked first): /private/var 100 % -> 78 % (~115 MB free).
- **CommCenter restarted with free space and the Hardware volume mounted read-only** (09:38:39 PST, kill -9 3868): prefs
  written again (09:38), modem booted (`Baseband image push time = 22401 millisec`, `bootup succeeded` 09:39:03), DMS reply
  09:39:15 again `setting meid` only, no `updating imei`; prefs: meid "", imei_svns, no imeis. `Unable to supply
  dictionary; MEID(ready=1) and IMEI(ready=0)` at 09:38:41.
- **Factory data still not read:** at 09:38:44 the same `AMFDRDataLocalCopy: Failed to read data: code=4` /
  `AMFDRDataCopy: bbcl|bbpv|bbpc:<id> get data failed - foundData is NULL: code=10`, although
  `/private/var/hardware/FactoryData/System/Library/Caches/com.apple.factorydata/bbcl-<id>` and `bbpv-<id>` exist and
  no sandbox denial was logged. So libamsupport looks elsewhere, wants another form, or its verification fails (each
  record has seal/trust objects). Note: on Dec 11 4:33 PM the same lookups failed and the IMEI was still there, so the
  factory data is not what normally supplies the IMEI; it may (unproven) be how a modem with a defaulted EFS is
  re-provisioned.
- **Housekeeping:** Mac free space fell to ~400 MB; my own unpacked log folders (duplicates of the kept tars) were removed
  (now ~790 MB free). The Hardware volume stays mounted read-only until the phone powers off (RAM only).
- **Where this leaves the IMEI:** the modem runs on a default EFS and the phone's replayed EFS image is not accepted;
  the factory data is present on the phone (and Apple keeps it server-side for restores), so the identity is not
  necessarily lost for good, but on our boots nothing yet delivers it to the modem.

## 35. Why iOS 17 never sees the modem's factory data: the mount phase's bind mounts (2026-12-12 ~1:35-1:46 PM ET, Mac only)

- `libamsupport` (AMFDRDataLocalCopy, 21H461 shared cache subcache .31) reads factory data only from
  `/System/Library/Caches/com.apple.factorydata` (or `/mnt1/...` in restore mode); it never names the Hardware volume.
- On the installed iOS 17 system that folder is the empty directory from the iPad image (checked read-only on the phone);
  no firmlinks file, no fstab, no bind-mount tool.
- **The iOS 17 `/sbin/mount` binary does it in its boot phase:** strings `/private/var/hardware/FactoryData`,
  `/System/Library/Caches/com.apple.factorydata`, `bindfs`; at 0x100006808 it calls
  `mount("bindfs", dest, MNT_RDONLY|MNT_NOSUID|MNT_NODEV|MNT_DONTBROWSE (0x100019), source)` (skipping a dest that is
  already bindfs), for (a) `/private/preboot/<boot>/usr/standalone/firmware` -> `/usr/standalone/firmware` and (b)
  `/private/var/hardware/FactoryData/System/Library/Caches/com.apple.factorydata` -> the factory-data folder.
  **plusra1n-earlyboot replaces that mount phase (`mount -P 1`) and does neither**, so CommCenter's bbcl/bbpv/bbpc lookups
  fail on every boot (code=4), with or without the Hardware volume mounted.
- **Built:** `tools/ios17-tests/fdrbind` (one read-only bindfs mount, only from the read-only Hardware volume; cdhash
  `1e5ffb51…`, pinned in both storage-test-cdhashes.json); `ios17-test fdr-bind` (hardware-ro, then fdrbind from the RAM
  /private/var). Permanent: plusra1n-earlyboot now mounts the Hardware volume read-only and does the same bind on the
  modem stage (`plusra1n-modem=1`); takes effect after the next `install17 patches`.
- **Modem file-system persistence (via the Mac):** `ios17-test bbfs-save` (RAM efs1.bin -> Mac, read twice, records
  whether the IMEI was present; first save = the defaulted 0649 image, IMEI missing) and `ios17-test bbfs-serve [--efs]`
  (asks; serves only an image saved with the IMEI present, never 0649; restarts CommCenter).
- **First try (boot 1:49 PM ET): `MOUNT rc=-1 errno=1` (EPERM).** Stock /sbin/mount carries
  `com.apple.private.bindfs-allow`, and the 21H461 kernel checks it (string present in the kernel). fdrbind and
  earlyboot (own `earlyboot-entitlements.plist`, base set + that one key) now carry it; new fdrbind cdhash `919e3f93…`.
  Running stock `mount -P 2` instead was rejected: after the two hardware binds it execs `apfs_boot_util 2` (data-volume
  mount, media-key migration).
- Diag on that boot (before the bind): battery 100 %, IMEI MISSING, MEID missing, IMEI SVN present; factory records on
  the Hardware volume: bbcl, bbpv present, bbpc missing.
- **Next (needs one DFU, no storage write):** rebuild the S2 boot so fdrbind is trusted, boot, then `diag`, `fdr-bind`,
  `commcenter-restart`, `diag`: does the modem get its identity back from its factory data?
- **Result (boot 1:55 PM ET, no storage write): the modem has its identity again.** fdr-bind: `MOUNT rc=0`, bindfs
  read-only, the folder now lists FSCl, NvMR, bbcl, bbpv, ccrt, hop0, mandev, scrt, seal, trustobject. Diag before the
  CommCenter restart: IMEI MISSING, MEID missing. CommCenter restarted 1:58:41 PM ET (112 -> 373); diag 2:00 PM ET:
  **IMEI present, MEID present, IMEI SVN present.** So the missing identity was iOS 17 not seeing the phone's factory
  data (our mount phase skipped Apple's bind), not a lost modem state.
- bbfs-save at 2:00 and 2:01 PM ET: both `4438a129c2da…` (IMEI present), stable; kept in plusra1n-research/ios17/efs-saves.
- RAM /var reached 508 of 512 MB about 5 minutes after the restart (files ~238 MB per du, rest held by open deleted
  files); var-trim freed 32 MB, then growth ~0.4 MB/min. plusra1n-varsize=768 takes effect only after install17 patches.


## 36. Activation reaches FairPlay signing, then -42052 (2026-12-12 2:27-2:34 PM ET, no storage write)

Boot 2:27 PM ET (fdr-bind + commcenter-restart; IMEI/MEID present; bbfs-save 5726d88b…). Owner ran activation from Setup.
It took visibly longer than before (a good sign), then failed. Persistent across two tries (2:32 and 2:34 PM ET).

- `mobileactivationd.log`: `createTunnel1SessionInfo` (Setup) -> `Generated new DRM session` -> session info returned ->
  `createTunnel1ActivationInfo` (Setup) -> **`Failed to create activation info. Error … Code=-1 "Failed to compute
  activation signature: -42052" … SourceLine=2310, FunctionName=create_activation_info`**. So it failed **locally**,
  building the request, before sending to Apple. (Dec 11 failed one step earlier, at signing-key attestation.)
- -42052 = -0xA444, a FairPlay status. In `/usr/libexec/mobileactivationd` the FairPlay path is: `create_fairplay_context`
  -> `query fairplay HW info` -> `initialize fairplay context` -> `store_fairplay_blob` -> **`compute fairplay activation
  signature`** (request keys FairPlayCertChain, FairPlayContextID, FairPlayKeyData, FairPlaySignature). The log shows no
  earlier FairPlay error, so context + HW-info succeeded and only the final signing returned -42052.
- FairPlay userspace: `fairplayd.A2` (pid up), `fairplaydeviceidentityd`, kernel `com_apple_driver_FairPlayIOKit` loaded,
  `AppleS8000AESAccelerator` present. No FairPlay crash logs.
- No FairPlay provisioning dirs on the phone: `/private/var/mobile/Library/FairPlay`, `/var/root/Library/FairPlay`,
  `/var/db/fairplay` all absent; no activation_records. Note our boot's `/private/var` is a RAM tmpfs, **not** the real
  Data volume (disk1s2); the real FairPlay/activation state (if any) is not mounted.
- Saved (private): plusra1n-research/ios17/2026-12-12-activation-fairplay/ (mobileactivationd.log.0, redacted).

**Open (read-only, Mac-first): what -42052 is and what the signing step reads.** Candidates: (a) FairPlay needs the
device's provisioning/sync (normally factory or first-activation), which a reprovisioned modem+device may lack; (b) the
signing key path wants the real Data volume or effaceable/xART state we don't expose on the RAM-var boot; (c) a FairPlay
cert-chain input is missing. Decision point for the owner: how far to chase FairPlay vs accept the current state.

## 37. IMEI fix made permanent (2026-12-12 2:53-3:01 PM ET, one owner-approved disk1s8 write)

- 2:53 PM ET DFU, iOS 16.7.16 SSH ramdisk, `install17 check` (install 88fc0bcd verified read-only).
- **`install17 patches`** (typed `INSTALL IOS17 BOOT PROGRAMS`, owner-approved): payload, launchd.plusra1n,
  launchd.plist(.sig).plusra1n onto disk1s8 only; Data, xART, Preboot, Baseband Data untouched. Installed
  /usr/local/bin/plusra1n-earlyboot = local build `2d53cef6…` (with com.apple.private.bindfs-allow; cdhash `23ea07f5…`
  in the rebuilt trust cache). `install17 check` after: verified.
- `build ios17 --replace`: boot-args include `plusra1n-varsize=768 … plusra1n-modem=1`.
- **Boot 2:58 PM ET, nothing run by hand:** `/dev/disk1s5 on /private/var/hardware (read-only)` and the factory-data
  bindfs (read-only) are mounted by earlyboot; RAM /var 768 MB (188 used); CommCenter pid 113 (the first one, no
  restart): **IMEI, MEID, IMEI SVN present.** bbfs-save `60f259ec…` (IMEI present). Battery 83 %.
- `ios17-test modem-identity` now checks first and, with the IMEI present, only saves the modem file system (no restart).

## 38. After-restore path: the modem firmware is captured, and its folder follows the boot ticket (2026-12-12, Mac only)

- **Two different hashes (checked on the Mac):** the iOS 17 storage boot signs every image with the iOS 16.1 target's
  captured ticket (`work/targets/n66ap-20B82/.../build.im4m`, SHA-1 `D21E5FAD…`); the modem manager asks for
  `/private/preboot/<that hash>/usr/local/standalone/firmware/Baseband/Mav13`. The real Preboot folder the firmware is
  read from is named after its apticket.der (`DC69CDE1…`, the 16.7.16 capture). So the install folder must follow the
  boot ticket, not Preboot.
- `basebandfw17`: no constant hash any more. `ios17_boot_hash()` = SHA-1 of the 16.1 target's captured ticket;
  `install17 baseband-fw` refuses unless the pin's folder equals it ("run baseband-fw-capture --pin"). Today both are
  `D21E5FAD…`, so nothing changes on this phone.
- **New `ios17-test baseband-fw-capture [--pin]`** (iOS 16 SSH ramdisk, read-only): finds the volume named Preboot, mounts
  it `-o ro` at /mnt6, takes the one boot-hash folder holding the Mav13 firmware, reads the 11 files twice, container
  checkpoint unchanged, umount. `--pin` (typed `NEW MODEM FIRMWARE BASELINE`) points baseband-fw.json at the copy with
  the folder named after the boot ticket and records the Preboot folder; the old pin stays under `previous`.
- App: "Install everything (after a restore)" now runs `prepare-install17` on the Mac first and
  `baseband-fw-capture --pin` after `bbfs-capture --pin`; its note lists the Install-screen prerequisites (steps 1-5 for
  both iOS 16.1 and 16.7.16, Make room on 16 GB phones; the iOS 16 install itself is not needed: install17 creates
  disk1s8 with `INSTALL DISK1S8` when there is no old system). Phone tools: "Copy modem firmware".
- **Still unproven (never run from a restore):** after a restore the iOS 17 boot keeps the 16.1 target's Dec 2 ticket
  unless that target is captured again; whether the SEP and the modem accept the old ticket with a re-personalized
  firmware is unknown. If the modem log shows `FW path … does not exist` with another hash, re-capture the 16.1 target,
  rerun baseband-fw-capture --pin and install17 baseband-fw.

## 39. The -42052 activation-signature error: FairPlay device identity (BAA); cause still open (2026-12-12 ~3:20-3:30 PM ET, read-only)

Dug into "Failed to compute activation signature: -42052" (section 36). Mac-side static trace plus reads on the live
2:58 PM boot:

- The signature is FairPlay's. `mobileactivationd` builds a dict with keys **FairPlayCertChain, FairPlaySignature,
  FairPlayKeyData, FairPlayContextID** and calls FairPlay; the message chain is create_fairplay_context -> query HW info
  -> init context -> **compute fairplay activation signature** (only the last fails; context + HW query succeed).
- **The cert chain is a BAA cert.** `/usr/libexec/fairplaydeviceidentityd` (pulled, read-only) is built around
  **BAA = Basic Attestation Authority**: strings `com.apple.fairplaydeviceidentityd.BAA`, `…baa-prefetch`,
  `Failed to obtain BAA certificates`, `BAA Certificate(s) are expired`, `BAAScheduledPrefetchAbsoluteTime`, and an
  xpc_activity prefetch (`kFPDIBAAPrefetchActivityEvent: CHECK_IN / RUN`). BAA certs are **fetched from Apple's server**;
  the device-identity signature needs one.
- **The phone had no network during Setup.** On the live boot: no `en0` inet (no `ifconfig`; the only default routes are
  over `utun`); `fairplaydeviceidentityd` is not running (on-demand, never triggered). The BCM4350 Wi-Fi DriverKit dext
  is loaded, but the phone was never joined to a Wi-Fi network (Setup was never driven to Wi-Fi; the screen-sleep bug
  makes that hard).
- **CORRECTION (3:30 PM ET, owner):** the network check above was on the 2:58 PM boot, where Setup had not reached Wi-Fi
  (Wi-Fi settings live in the RAM /var and were gone after the reboot). On the 2:27 PM boot that failed, the owner had
  joined Wi-Fi, and activation's session got a reply from Apple's server, so the phone **had** network then. "No
  network" is NOT the cause. Still true: the signature is FairPlay's and fairplaydeviceidentityd depends on BAA certs.
  Open: whether the BAA fetch ran and failed, or the failure is elsewhere in FairPlay / the SEP. Needs the unified log
  (fairplaydeviceidentityd, fairplayd, mobileactivationd) from a boot with Wi-Fi and a failed activation.

**Next test (owner-driven, no write):** boot, join Wi-Fi in Setup, try activation, then copy the unified log (phone-logs)
and read the FairPlay/BAA lines around the failure. Caveats: the port's Wi-Fi data path (association + DHCP + routing) under
iOS 17 is unproven here; the screen must be kept awake to drive the Setup Wi-Fi UI; even with a BAA cert, Apple's server
must consider the device eligible, and the SEP-held FairPlay key path could still error. Not a wall yet, but several
unknowns.

## 40. -42052: the boot is misdetected as an Apple-INTERNAL build, so activation uses QA certs (2026-12-12 ~3:35-3:50 PM ET, read-only, Wi-Fi up)

Captured the unified log of a failing activation with Wi-Fi joined (en0 default via 192.168.4.1), copied to the Mac
(work/.../ios17-tests/logs/20261212-153526/all.log; private). The sequence (phone clock PST, ET = +3h):

- 12:35:27 Setup -> `createTunnel1SessionInfo`; `Generated new DRM session`; 12:35:42 server reply handled
  (`handleSessionResponse: Session message`). So FairPlay's DRM handshake WITH Apple's server succeeds.
- 12:35:43-44 `mobileactivationd` does SEP work via CryptoTokenKit: `SEPClientObject: createKey / getKey / operation`
  (no error logged) -> the SEP signing path works.
- 12:35:50 `createTunnel1ActivationInfo … Failed to create activation info` / `Failed to compute activation signature:
  -42052` (SourceLine 2310, then 707). **The failure is LOCAL (compute), after the server handshake and the SEP ops.**
- Not the cause: no network (Wi-Fi was up), FindMyDevice (fmip "timed out" is downstream), NFC "Unresponsive hardware"
  (expected on this port). The BAA prefetch registered only AFTER the failure (12:35:59) and is a background activity.

**Root-cause lead (from `mobileactivationd`):** its startup logs **`internal_build: true`** on this boot, although the
system is production (no `/AppleInternal`, `SystemVersion` ReleaseType absent/`User`, `kern.osreleasetype = User`). The
binary has `is_internal_build`, imports `os_variant_allows_internal_security_policies`, and carries the string
**`UseQACertificates`**. On a jailbroken boot (`cs_enforcement_disable=1`, AMFI off) the kernel sets the os_variant
"allows internal security policies" bit (`kern.osvariant_status = 8070450536461281324` here), so Apple daemons switch to
internal behaviour. The likely chain: internal_build -> activation uses **QA** certificates/keys, which a production
device does not have, so computing the activation signature fails locally with -42052. (Consistent with the DRM session
and SEP ops both succeeding.)

**Candidate fix (RAM only, no storage write; to design):** make os_variant report a production variant before
mobileactivationd reads it, e.g. set `kern.osvariant_status` to a production value early (it is cached per process; the
first reader seeds the sysctl for the rest), then restart Setup/mobileactivationd and retry. Unknowns: whether the sysctl
is writable after boot, the exact production value for this device, timing before the first reader, and whether the QA
path is truly the cause (not yet traced in the obfuscated binary). Alternative: a targeted mobileactivationd patch to
force is_internal_build false (needs the function located; the error-string xrefs go through pointer tables).

## 41. Design: force is_internal_build false in mobileactivationd (the -42052 experiment) (2026-12-12 ~3:55-4:05 PM ET, Mac only)

Goal: test whether the internal-build misdetection (section 40) is what makes activation fail at -42052, and if so fix it.

**Why a binary patch (other levers ruled out):**
- `kern.osvariant_status` is **not writable** on the phone (`sysctl -w` -> "Operation not permitted"; set-once by the
  kernel). So we cannot flip os_variant from userspace. Our boot disables CSR/AMFI, so os_variant reports internal and
  there is no file to remove (`/AppleInternal` is already absent; ReleaseType is already `User`).
- `UseQACertificates` is one of a cluster of activation-request option keys (`UseReverseProxy`, `UseFactoryCertificates`,
  `UseEnhancedValidation`, …), set inside mobileactivationd from `is_internal_build`, not an external preference.

**The patch (exact, 4 bytes):** in `/usr/libexec/mobileactivationd` (standalone binary, not in the shared cache),
`-[DeviceType is_internal_build]` at VA 0x1000160fc / file offset **0x160fc** is `ldrb w0,[x0,#0x14]` (bytes
`00 50 40 39`) then `ret`. Replace the ldrb with `movz w0,#0` (bytes **`00 00 80 52`**) so the method always returns
false. `_is_internal_build` (0x1000164b4) just calls this method, so both paths return false. Re-sign ad hoc
(`ldid -S` / `codesign -s -`; our boot disables cs_enforcement, so ad-hoc is accepted). Keep the original as `.orig`,
sha256-pinned; new `install17 activation-internal-patch` / `-restore`, same pattern as backboardd / modem-vendor.
- Caveat: if the startup log still shows `internal_build: true` after the patch, the value is also read from the ivar
  (DeviceType+0x14) directly; then also patch the ivar store in `-[DeviceType init]` to 0. The startup log is the oracle.

**It is an EXPERIMENT, not a proven fix.** Proven: the DRM session with Apple and the SEP ops succeed; the failure is
local at "compute activation signature". Unproven (could not trace the obfuscated binary / not logged): that
internal_build -> QA certs -> -42052. The patch is cheap and reversible, so running it decides the question:
- If activation then gets past -42052 (new error or success): internal_build was the cause.
- If it fails identically: internal_build is not the cause; move on (restore the original).

**Steps when the owner wants to try (one disk1s8 write + reboots):** build+sign the patched binary on the Mac; DFU ->
iOS 16 ramdisk -> `install17 activation-internal-patch` (typed approval, original kept) -> no boot rebuild needed (the
binary is not in the trust-cache set the storage boot pins; but confirm: if the boot verifies its cdhash, rebuild
`build ios17 --replace`). DFU -> boot iOS 17 -> diag should show `internal_build` gone from the log; Setup -> Wi-Fi ->
activation; capture the log. Rollback: `install17 activation-internal-patch-restore`.

**Risks:** disk1s8 write (owner-approved, reversible); `is_internal_build` is read in several places in the daemon, so
forcing it false may change other mobileactivationd behaviour (acceptable for a research activation); even past -42052,
Apple's production server must accept the device (real IMEI present, so plausible, but unknown).

## 42. Result: the is_internal_build patch does NOT fix -42052 (2026-12-12 ~3:51-3:57 PM ET)

Ran the section 41 experiment. `install17 activation-internal-patch` applied the 4-byte patch to disk1s8
(mobileactivationd a70eefd3…, original kept 9eccf095…, cdhash 1c9ed157… added to the rebuilt trust cache, 2604
entries). Booted iOS 17 (3:55 PM ET).

- **The patch worked:** the daemon now logs `main: internal_build: false` (was true), same boot/pid (171) that then
  attempts activation.
- **Activation fails identically:** with Wi-Fi up, DRM session generated and server reply handled, then
  `createTunnel1ActivationInfo … Failed to compute activation signature: -42052` (SourceLine 2310), same as before.

**Conclusion: the internal-build misdetection is NOT the cause of -42052.** The QA-certificates hypothesis (sections
40-41) is refuted. The signature-compute failure is independent of is_internal_build.

**Where that leaves -42052:** the DRM session with Apple AND the SEP CryptoTokenKit ops both succeed; only the final
FairPlay signature compute fails, and not because of internal/QA. Remaining hypotheses (untested, harder): the FairPlay
device-identity/key material in the running 15.8.8 sepOS does not match what iOS 17's FairPlay expects when signing the
activation blob (a sepOS-vs-iOS-17 mismatch, like the ACM header but in FairPlay), or something in the signed activation
request itself. Next cheap step if continuing: capture the unified log filtered to fairplayd / SEP around the failure
(13:00:44-52) to see the FairPlay/SEP sub-error. 

**The patch is left installed** (harmless: internal_build false is benign on a production device; fully reversible with
`install17 activation-internal-patch-restore` from the iOS 16 ramdisk, then build ios17 --replace). Recorded as
system-patch-mobileactivationd-internal.

## 43. Read-only trace: the hactivation short-circuit (temporary-hotfix option) (2026-12-12 ~4:05-4:15 PM ET, Mac only)

Question: can a temporary hotfix get past activation to the home screen? mobileactivationd has Apple's own internal
"hactivate" (factory/engineering) path. Traced it in the pulled binary:

- `-[DeviceType should_hactivate]` (0x1000160f4): `ldrb w0,[x0,#0x13]; ret` (ivar 0x13; same one-byte pattern as
  is_internal_build at 0x14). `_use_hactivation` (0x100016588) wraps it. 8 callers; the decider is `_dealwith_activation`.
- **In `_dealwith_activation` (call at 0x10001c364):** `use_hactivation` TRUE falls through to maLog + two `data_ark_set`
  calls (writes the activation state) + success flag w28=1, then jumps to the end, **skipping
  `load_and_validate_activation_record`** (the normal path that failed "Could not find an activation record"). FALSE
  (cbz at 0x10001c370) takes the normal path. So forcing should_hactivate true makes dealwith_activation set the state
  instead of failing — this runs at startup and is what Setup reads. (The "Hactivation is enabled, short circuiting
  activation state to Activated" os_log string is on this function's log page.)
- **Candidate patch:** should_hactivate accessor 0x160f4 `ldrb w0,[x0,#0x13]` (`00 4c 40 39`) -> `movz w0,#1`
  (`20 00 80 52`); one byte beyond the is_internal_build edit, same binary (could be one combined patch).

**Unknowns / risks (why this is a bet, not a sure thing):**
- A separate string "Device is hactivated (not supported)." (0x10023e508) lives in another function (near the
  baseband-ticket handlers); its xref goes through a pointer table and I did not trace what triggers it. It could reject
  a hactivated device in some later check.
- On the stock boot the log showed internal_build:true AND should_hactivate:false, so should_hactivate is set by some
  other condition (dev-fused / .hactivateoff / a gestalt), independent of internal_build. Forcing it true is untested on
  this production-fused retail phone; the "(not supported)" guard may be exactly the production gate.
- Even if it reaches the home screen, it is a LOCAL activation bypass, not real activation: server-checked services
  (iMessage/FaceTime, push, possibly App Store) may still not work.

**To try it:** add the should_hactivate edit to the mobileactivationd patch (optionally also revert is_internal_build to
stock in case the guard wants internal), rebuild, one iOS 16 ramdisk write + reboot, see if Setup finishes to the home
screen. Reversible via the existing restore step. Not applied.

## 44. HOME SCREEN: hactivation works, iOS 17 fully booted (2026-12-12 ~4:14-4:21 PM ET)

Applied the hactivation patch and booted. **The phone reached the iOS 17 home screen.**

- Ramdisk session: `install17 activation-internal-patch-restore` (mobileactivationd -> stock 9eccf095) then
  `install17 activation-hactivate` (-> 3d12f7d7, should_hactivate forced true, is_internal_build left stock; original
  kept). `build ios17 --replace` (trust cache 2604, hactivate cdhash 1071a828 in, old 1c9ed157 out).
- Boot 4:18 PM ET. Log: `main: should_hactivate: true` ->
  `dealwith_activation: Hactivation is enabled, short circuiting activation state to Activated.` ->
  `dealwith_activation: Activation State: Activated`. No -42052; the "(not supported)" branch did NOT fire.
- **Setup.app exited; SpringBoard + backboardd are the foreground (home screen).** IMEI/MEID present, battery 63 %.
- Benign after: a background `recertifyDevice` logs "Network communication error" trying static.ips.apple.com — the
  device is already locally Activated and does not need it.
- **This is a LOCAL activation bypass** (Apple's own factory hactivation path, forced on), not real activation:
  server-checked services (iMessage/FaceTime, push, App Store) are not expected to work. It gets the device to the
  home screen for local use. Reversible: `install17 activation-hactivate-restore` + build ios17 --replace.

**Milestone: iOS 17.7.11 to the home screen on iPhone8,2 (A9, retail), with the phone's own SEP (RAM keybag), touch,
GPU, Wi-Fi, the modem's real IMEI, and activation bypassed.**

## 45. The real reason activation fails (-42052): FairPlay device-signing in the ported environment (2026-12-12 ~4:30-4:45 PM ET, read-only)

Traced -42052 to its exact source and mined the full failing-boot unified log (logs/20261212-153526/all.log).

**Exact failure site:** `_create_activation_info` (mobileactivationd), VA 0x10000a1ac: it calls an obfuscated CoreFP
primitive `_wyjYwk(ctx, 0x23, inbuf, &out, buf2, &outlen)` — the FairPlay activation **sign** (command 35). Its nonzero
return IS the -42052 (`sxtw x8,w0` -> createMobileActivationError SourceLine 2310 "Failed to compute activation
signature: %ld"). `_wyjYwk` is control-flow-flattened with opaque predicates and a computed-jump state machine (CoreFP
obfuscation): not reversible by hand.

**What is proven about the failure:** it is local, in userspace CoreFP, AFTER (a) the DRM session with Apple's server
succeeds and (b) the SEP CryptoTokenKit ops (SEPClientObject createKey/getKey/operation) succeed with no error. ctkd logs
no error. So it is NOT network, NOT the QA/internal path (section 42), NOT the SEP keybag (which works: lock state 3).

**Two port-level foundation gaps in the log that FairPlay signing depends on:**
- `kernel (FairPlayIOKit) Warning: arc4random not implemented` (x3 at driver init) — the rehosted FairPlay kernel driver
  has no RNG wired up in our ported T8010-on-A9 kernel. FairPlay signing needs entropy.
- `AppleSEPKeyStore: disabling use of effaceable storage, using fake key, 0xffffffff` and `operation failed (sel: 7 ret:
  e00002f0)` — our storage boot has no real Effaceable storage, so the device key hierarchy runs in a degraded fake-key
  mode. FairPlay device identity is rooted in real per-device hardware keys.

**Conclusion (best supported, not fully proven):** activation's -42052 is FairPlay device-identity signing failing
because the ported environment lacks the real device-key + entropy foundation FairPlay requires — the FairPlay kernel
driver's RNG is unimplemented and the SEP keystore has no real effaceable storage. This is intrinsic to running iOS 17's
FairPlay on an A9 with the 15.8.8 sepOS and our RAM/storage boot; it is a deep platform gap, not a bug with a small fix.
Proving exactly which input `_wyjYwk` rejects needs dynamic instrumentation of CoreFP / the SEP FairPlay app, which the
obfuscation is built to resist. **A real fix would mean giving FairPlay a working kernel RNG and a genuine
effaceable/device-key path under the ported kernel** — substantial kernel/SEP work. The hactivation hotfix (section 44)
remains the pragmatic route to the home screen; server-tied services stay unavailable because this signing is what backs
them.

## 46. Why iOS 16 activates and iOS 17 doesn't: Data Protection, not FairPlay-on-A9 (2026-12-12 ~4:47-4:55 PM ET)

Checked the obvious counter-question: the iOS 16.1 port is ALSO a port (the 6s Plus officially maxes at iOS 15), yet
it "completes activation and Setup Assistant normally" (INSTALL.md, RELEASING.md). So -42052 is not "FairPlay can't sign
on an A9." The difference is the boot environment:

- **iOS 16.1 port = a finished install:** Data Protection works and **the passcode persists across a full reboot**
  (STATUS.md) — only possible with REAL effaceable storage and a REAL persistent keybag. Real Data volume. So FairPlay
  has the genuine per-device key foundation and activation completes.
- **iOS 17 port = a tethered research boot:** keybag in RAM (`plusra1n-keybag=1`), effaceable in fake-key mode
  (`AppleSEPKeyStore: using fake key 0xffffffff`), root read-only, /var a RAM tmpfs, FairPlay kernel RNG unimplemented.

So section 45 is refined: -42052 is FairPlay device-signing failing because the iOS 17 boot lacks the real Data-
Protection / effaceable / device-key foundation that iOS 16 already has — NOT an intrinsic A9/FairPlay impossibility.

**Implication (hopeful, actionable): real iOS 17 activation is likely reachable by finishing the iOS 17 Data-Protection
bring-up** — a real persistent keybag and real effaceable storage, as the iOS 16 port has — rather than by cracking
CoreFP. That is the real path; hactivation stays the stopgap until then.

## 47. Roadmap to real activation, and the tethered bound (2026-12-12 ~4:55-5:05 PM ET, discussion)

Following section 46 (iOS 16 activates because it has real Data Protection; the iOS 17 boot fakes it), worked out what
matching iOS 16 would take and what it would and would not buy.

**The iOS-16 conflict is NOT a real blocker.** The real effaceable `BAG1` key and xART are shared, so giving iOS 17 a
real keybag overwrites them and invalidates iOS 16's Data Protection (76-sep-xart-plan.md: "a permanent loss of the iOS
16 data... today only H3 prevents this"). But this is a test phone with no data, and iOS 16 is fully reinstallable
(restore to 15.8.8 + "Install everything"). So "it breaks iOS 16" just means "restore afterward," not a cost that blocks
the work. This supersedes the earlier framing that treated protecting iOS 16 as a hard constraint; the standing rule
"the shared xART is never written" would be a deliberate choice to revisit for this purpose, write by write.

**The effaceable driver is HELD, not broken.** H3 keeps `AppleEffaceableStorage` absent on purpose; the hardware is the
phone's own. Un-holding it should bring a working driver back — unproven only because it has never been exercised on this
boot.

**Roadmap to real activation (each step a DFU + typed-approval write; all recoverable by restore):**
1. Make iOS 17 a PERSISTENT install: a real Data volume and persistent /var, not today's RAM /var + read-only root.
2. Un-hold H3 and drop the `NOEFF-1` devicetree key so `AppleEffaceableStorage` returns and AKS leaves the fake-key branch.
3. Let `keybagd` create a real system keybag (real `BAG1`) on that Data volume instead of the RAM keybag (plusra1n-keybag).
4. Wire up the FairPlay kernel RNG (`FairPlayIOKit: arc4random not implemented`) if the signer needs it (iOS 16 signs, so
   its kernel has entropy or FairPlay doesn't use the kernel driver's RNG — to confirm).
5. Retry activation: with a real device-key foundation it should sign for real (no -42052), like iOS 16.
Main unknown: step 2 (the effaceable driver has never run un-held on this boot). Worst case of any misstep: a restore.

**Tethered is inherent and unchanged by any of this.** checkm8 is a non-persistent BootROM exploit, so every power-on
needs the Mac to re-send the exploit + boot chain. "Persistent install" above means persistent ON-DISK STATE (keybag,
effaceable, Data, activation record all survive across boots on the NAND); it does NOT mean self-booting. An untethered
iOS 17 on the 6s Plus is not reachable by this route (would need a signed boot path Apple never issues for this device).
So real activation would make server-tied services (iMessage/FaceTime/push/App Store) work on a phone you still boot from
the Mac. The only thing it buys over the hactivation hotfix is those online services; both are tethered and both reach
the home screen. Decision deferred: do the Data-Protection push only if the online services are wanted.

## 48. Vetted plan for real activation (Data Protection bring-up) — workflow investigate/verify/synthesize (2026-12-12 ~5:10-5:25 PM ET, Mac only)

A read-only multi-agent workflow (5 investigators, each adversarially verified, then synthesized) designed the real-
activation bring-up. **Verdict: qualified NO-GO as a reliable deliverable; viable only as a scoped, owner-approved
destructive experiment if online services are genuinely wanted.** Every dimension was buildable but every decisive step
is unproven and testable only by irreversible phone writes; iOS 16 Data Protection is destroyed (restore mandatory);
real panic/bootloop risk; and even a flawless bring-up may not clear -42052 (the root cause is best-supported, not
proven). Tethered either way; the only gain over the hactivation hotfix is online services.

**Corrections the verifiers forced (investigators were over-optimistic):**
- A NEW disk1s9 Data volume is REFUSED by install17's layout-equality guards and wiped on every iOS 17 reinstall. Must
  either rewrite those guards or reuse the stock Data volume disk1s2 (shared with stock iOS 15, per 20B82
  known_limitations — not iOS 16). Real engine work, not a copy of system_role_placeholder.
- The NVMe-container read-write relaxation is NOT analogous to H6R: H6R is fail-closed and returns rw only for an
  exactly-32-MiB RAM device. This is net-new fail-OPEN kernel work; the read-only mark is at nx (container) level, so it
  exposes the WHOLE shared container (omap/checkpoints/space-manager shared with iOS 16 Data, xART, disk1s8) — not
  confinable to one volume.
- Literal-'keybag' bug: storage_boot_args removes aks-endpoint=0 only when sep_stage=='keybag', and require_sep_stage_args
  enforces the inverse. A new stage named anything else would carry aks-endpoint=0, AKS fast-fails, the keybag create
  never runs, DFU wasted. The new SEP stage must fix these literal checks.
- Un-held H3 with no H9 (effaceable write filter) or H7 (NVMe write-protect), both unbuilt, is the maximally-unprotected
  state the hold architecture was built to avoid. Accept only because iOS 16 loss is acceptable here.
- Unencrypted /var buys nothing for activation; it must be a real encrypted (MNT_CPROTECT) Data volume, which pulls in
  the effaceable+keybag work — the three must be done together (effaceable-unhold alone is destructive-with-zero-benefit).
- FairPlay RNG ('arc4random not implemented') is probably a RED HERRING: it fires only at driver init, and the identical
  string is compiled into the 16.7.16 kernelcache that activates fine. Pursue last, only if activation still fails.

**Ordered plan (each step Mac or phone:DFU+write; step 9 = point of no return for iOS 16):**
1. (Mac) Decide Data-volume strategy and rewrite the install17 layout-equality guards (reuse disk1s2, or allow disk1s9).
2. (Mac) Kernel: new fail-OPEN NVMe-container rw relaxation (new build flag, CODE_HOLDS cave + pins, relax nx_rw_update).
3. (Mac) Kernel: skip H3 via an orthogonal build flag (never a new 'pcie==e3'-gated variant name).
4. (Mac) New SEP stage ('realkeybag') in devicetree.SEP_STAGES + boot17; FIX the literal 'keybag' checks in
   storage_boot_args / require_sep_stage_args; keep SEP up, keep H6R, keep aks-endpoint=0 absent.
5. (Mac) boot17 F0_TASKS + plusra1n-earlyboot.c: on the new stage mount the persistent cprotect Data volume rw on
   /private/var instead of tmpfs; drop the varsize RAM path; skeleton copy becomes first-run seeding.
6. (Mac) plusra1n-keybag.c: invert gates for real mode (require cprotect persistent /var, NOEFF absent,
   AppleEffaceableStorage present); design the first-boot-create vs later-boot-load (stock keybagd) switch.
7. (Mac) Update check17 pins + trust-cache cdhashes; extend tests; keep obliterator/SepUpdateTimer holdbacks in force.
8. (Mac) build ios17 --replace; confirm receipt (H3 dropped, NVMe-rw present, NOEFF absent on the stage, aks-endpoint=0 absent).
9. (phone: DFU+write) From the iOS 16 ramdisk, provision+record the persistent Data volume (FIRST destructive NVMe write;
   resolve the disk via IOKit, never a typed disk number — H7 unbuilt).
10. (phone: DFU+write) First real-keybag boot: NVMe-rw mount of cprotect /var (riskiest, never-exercised), effaceable
    driver must ATTACH (only the nub was ever proven, never attach), MKBKeyBagCreateSystem writes a real BAG1 — iOS 16
    Data Protection permanently lost. Watch usermanagerd/keybagd crypto-migration panics.
11. (phone: DFU+write) Reboot: confirm the persisted systembag.kb loads and /private/var survives the power-cycle.
12. (phone) Revert hactivation, retry real activation, observe whether -42052 clears. Success hopeful, not proven.
13. (phone, CONTINGENT) Only if step 12 still fails on RNG: wire a FairPlayIOKit entropy source (likely unnecessary).

**Riskiest, least de-riskable:** step 2/10, the NVMe-container rw relaxation — net-new fail-open kernel work, exposes the
shared container, the ported e3 kernel has never written NAND via APFS, and it is provable only by a destructive DFU
write. Decision deferred to the owner; nothing applied.


## 49. Route-2 research: a per-volume read-write is impossible; "own container" means repartitioning NS_01 (2026-12-12 evening, Mac only, read-only, owner-directed)

Owner picked route 2 (give iOS 17 its own APFS container so H6R-style fail-closed discrimination comes back) and asked
for a read-only spec. This section records the kernel proof behind section 48's "exposes the WHOLE shared container"
correction and the resulting shape of route 2. Nothing built, nothing on the phone.

**Proven in the stock 21H461 kernel (k17.raw, disassembled by VA via a Mach-O wrapper; read-only):**
- The read-only decision is made PER CONTAINER, not per volume. `nx_mount` (0xfffffff00679c8a4) calls H6
  (0xfffffff0066e34c0); `tbz w0,#0` then gates `strb w8,[x28,#0x12b]` at 0xfffffff00679c8d8 — `x28` is the container
  (nx), 0x12b is the container-wide read-only mark. There is no volume pointer in this path.
- `nx_rw_update` (the read-write upgrade a `mount -uw` of any volume takes) at 0xfffffff0066d3538 calls the same H6 on
  the container (`x21` = nx), and on a nonzero (read-only) answer logs line 2129/2125 and returns error 30 (EROFS) —
  with no branch that inspects which volume was asked for. This is the "line 2129" referenced in the S1 verification
  table. So writability is a property of the container; a single volume cannot be made read-write while its container
  stays read-only.
- H6R's cave matches on the container's backing device only (nx->dev: external flag dev+0x500, block count dev+0x510,
  block size dev+0x4f4, product == 0x2000000). Those fields describe the whole container's device; none identifies a
  volume. The RAM-disk trick is safe only because the RAM disk is its own container on its own external device.

**Layout (from 76-sep-xart-plan.md + install17 + REHOST.md, not re-measured on the phone):** the internal flash exposes
one large namespace NS_01 (~16 GB) whose GPT carries one APFS container (disk0s1 -> disk1 synthesized). That one
container holds the iOS 17 system (disk1s8), the stock / iOS 16 Data volume (disk1s2), the SEP xART (disk1s3) and
Preboot/Baseband/Hardware/Update. NS_02 is 8 MiB; NS_06 is the raw Effaceable namespace (held). **There is no spare
large namespace to isolate a persistent container into.**

**Consequence for route 2.** "iOS 17 gets its own container" has no low-risk form on this hardware:
- It cannot be a spare namespace (none exists; creating one is an NVMe namespace-management write the controller plan
  (section O7 / REHOST.md) lists as off-limits — it rewrites the drive's namespace table and can wipe/brick).
- So it means carving a new partition out of NS_01's GPT: shrink the stock APFS container (disk0s1), write a new GPT
  entry (disk0s2), and newfs a second container. Shrinking disk0s1 is itself an APFS metadata write to the stock
  container (the one holding iOS 16 + xART), plus a partition-map write — both on a kernel that has never written NAND
  through APFS, and both currently forbidden by the brief ("the partition table ... are not written").

**The honest trade (both destructive; neither is the safe win route 2 seemed to promise):**
- Route 1 (fail-open the whole stock container): easy to build (one more cave that matches the internal NVMe device),
  no partitioning. But iOS 16 + xART are writable and exposed on EVERY boot, so any crash on any boot can corrupt them.
  Always-on risk.
- Route 2 (separate container via repartition): the danger is concentrated in a one-time provisioning step that writes
  the GPT and resizes the stock container (so iOS 16 + xART are still written then, and a bad write can take out the
  whole drive, not just iOS 16). IF iOS 16 survives provisioning, every STEADY-STATE boot afterward is fail-closed:
  the new container (disk0s2, a unique size) mounts read-write via an exact-size cave while the stock container stays
  read-only under H6, so iOS 16 + xART are protected on normal boots.

So the steady-state safety of route 2 is real and the discriminator is buildable (a small edit to the existing H6R
cave: drop the "external" test, match internal + the exact byte size of disk0s2 — fail-closed, same shape as today).
The cost is a one-time partition/resize write that is strictly riskier than route 1's build and is not confinable away
from iOS 16 + xART during provisioning.

**Open read-only phone checks before route 2 is more than theory (need a boot, not now):**
1. Actual free space in the stock container (a ~16 GB phone already holding stock 15.8.8 + iOS 17 on disk1s8 may not
   have multiple GB free for a second container; install17 already has a "make room" path for 16 GB phones).
2. The real namespace table and GPT on the phone (confirm NS_01 is the only large namespace and the stock container can
   be shrunk; read-only `gpt`/`diskutil`-equivalent reads from the iOS 16 ramdisk).
3. Whether the stock iOS 15.8.8 that shares disk1s2 is in scope to lose too (route 2 reusing disk1s2 vs a new disk0s2).

**Rule that must be lifted first.** Route 2 writes the partition map and resizes the stock APFS container. The brief
forbids partition-table writes and shared-xART writes. Route 2 cannot proceed without the owner explicitly lifting
those for this purpose, write by write, after the read-only checks above. Nothing is applied; the decision is the
owner's.

## 50. Route 1 build, step 1: the 'realkeybag' stage plumbing (2026-12-12 evening, Mac only, additive, tested)

Owner chose ROUTE 1 (make the whole shared internal NVMe container mount read-write, accepting that iOS 16 + xART are
exposed on every such boot) over route 2 (separate container) and over staying on hactivation. Route 1 is the
real-Data-Protection foundation of section 47-48 with the simplest container-rw lever. This section logs the first,
fully phone-safe Mac step; nothing is wired to a boot (STORAGE_SEP stays 'keybag'), nothing is built for the phone.

Fixes section 48 correction #3 (the literal 'keybag' checks would silently mis-handle any new stage). New SEP stage
`'realkeybag'` added, additively — the existing None / 'sep' / 'keybag' code paths are byte-identical, so every
current boot and every pinned bundle behaves exactly as before:
- `devicetree.SEP_STAGES` gains `'realkeybag'`. It is absent from NOSEP-1's `sep_stages` ([None]) and NOEFF-1's
  (['keybag']), so a realkeybag devicetree carries NEITHER — effaceable returns (the Route-1 difference from 'keybag').
- `boot17.SEP_STAGE_ARGS['realkeybag']` = `plusra1n-sep=1 plusra1n-keybag=1 plusra1n-realkeybag=1`; the new switch is
  what plusra1n-keybag will read to create a REAL persistent system keybag instead of the RAM bag (program change is a
  later step).
- `AKS_LIVE_STAGES = ('keybag', 'realkeybag')` centralises the "drop aks-endpoint=0 so AKS reaches the live SEP"
  behaviour that was a literal `== 'keybag'` in storage_boot_args, require_sep_stage_args and the modem-stage gate.
- `require_sep_stage_kernel` now also requires the kernel's H6R record to carry a `data_rw` flag EXACTLY on the
  realkeybag stage (and never otherwise). That flag is the Route-1 H6R extension (next step); so a realkeybag bundle
  cannot be built until that kernel stage exists — a deliberate interlock, not dead code.
- `require_sep_stage_devicetree` keeps NOEFF-1 bound to 'keybag' only (realkeybag excluded), so the guard enforces
  "effaceable returns on realkeybag". The `boot ios17 --plan` title / confirm text and typed token (`SEP REALKEYBAG`)
  gain a realkeybag case so a future realkeybag plan does not crash.

Tests: the 126 stage tests (test_boot17, test_sep_storage17, test_devicetree, test_modem17) pass; full suite re-run
after this entry. No kernel, devicetree or install change yet.

**Next Route-1 steps (Mac, in order; none wired to boot):** (1) the H6R Route-1 kernel stage — a cave variant whose
internal-device branch returns read-write, plus un-holding kernel H3 so AppleEffaceableStorage returns (done, section
51). (2) plusra1n-keybag real-persistent mode on `plusra1n-realkeybag=1`. (3) install17 Data-volume provisioning (the
destructive NVMe write; owner rule-lift + typed approval required). The order keeps every pre-phone piece reversible
and testable on the Mac; the phone is touched only at step 3.

## 51. Route 1 build, step 2: the fail-open H6R cave + effaceable un-hold (2026-12-12 evening, Mac only, tested)

The Route-1 kernel change, built and unit-tested against the real kernel; nothing wired to a boot (STORAGE_SEP stays
'keybag'), nothing built for the phone. On a realkeybag kernel only, two additions:

- **Fail-open H6R cave (`H6R_R1_CAVE_NEW`, kernel_pcie_17).** Same 18-word cave body and the same single nx_mount
  redirect (H6Rb, 0x679c8a4) as the shipped H6R, but the body returns read-write (w0=0) for ANY real block device
  (dev != NULL, nonzero block count and block size) — the internal NVMe container included — instead of only an
  external exactly-32-MiB RAM disk. So the whole shared internal container mounts read-write; iOS 16 Data + xART are
  exposed, as Route 1 accepts. `apply_h6r_17(data, kc, data_rw=True)` writes this body; `h6r_gate` takes the expected
  cave so the H6Rb pre-check accepts it. The receipt carries `h6r.data_rw`, and `require_sep_stage_kernel` ties it to
  the realkeybag stage exactly (section 50).
- **IMPORTANT correction to section 50:** only the nx_mount site is redirected. The second H6 call (nx_rw_update,
  0x66d3538) is **NOT** redirected: at that site the container pointer is in x21, but the cave reads nx->dev via x28,
  so redirecting there would make the cave read the wrong register. It is also unnecessary — the RAM xART mounted
  read-write on the shipped H6R with the nx_mount redirect alone, so a fresh internal-container mount at boot needs
  nothing more. If a future Route-1 boot shows the Data volume being refused at the rw-upgrade (EROFS / line 2129),
  that site needs an x21-based cave of its own; it is left out until a boot shows it is needed.
- **Effaceable un-hold (`release_effaceable_hold_17`, kernel_pcie_17).** Reverses hold H3 (the AppleEffaceableBlockDevice
  IOProviderClass rename), a prelink-XML change only, so AppleEffaceableStorage matches its NVMe provider again and the
  real per-device key returns. Mirror of release_modem_hold_17; runs after the modem release on a data_rw build only.
  A round-trip unit test (apply H3 forward, then release) returns the stock kernel byte-for-byte.

Tests (test_kernel_h6r): a Route-1 cave decision table on the real 18 words through the AArch64 interpreter (internal
container -> read-write; NULL dev / zero count / zero size -> read-only); the real-kernel apply (18 cave words +
1 redirect = 19 words changed, H6 entry untouched, nx_rw_update still calls H6); the effaceable round-trip; and
source-shape/ordering tests. Full suite re-run after this entry. Not built into a kernel image and not booted — a
realkeybag kernel is produced only when STORAGE_SEP is set to 'realkeybag', which stays off.

## 52. Route 1 build, step 2b: plusra1n-keybag real-persistent mode (2026-12-12 evening, Mac only, untested on phone)

The owner chose to keep building (option 2) knowing this piece cannot be exercised until step 3 provisions a persistent
Data volume. Built in tools/ios17-boot/plusra1n-keybag.c; nothing wired to a boot (STORAGE_SEP stays 'keybag').

- **No new call.** The real keybag uses the SAME single `MKBKeyBagCreateSystem(NULL, "/private/var")` as S2. What makes
  it real is the environment, not the call: with NOEFF-1 dropped, H3 un-held (AppleEffaceableStorage present) and
  /private/var a persistent MNT_CPROTECT apfs volume, MobileKeyBag's save writes a real BAG1 to Effaceable and a
  persistent systembag.kb. So the dlsym set, the watched child, the one create and the "no unlock / passcode / NVRAM /
  Effaceable call" rules are all unchanged and still pinned by the existing tests.
- **`real_gates()`**, a separate function, selected by `keybag_gates()` only when `plusra1n-realkeybag=1` is in the
  boot-args (which only the realkeybag stage sets). The RAM `gates()` is byte-for-byte unchanged, so the shipped S2
  keybag boot behaves exactly as before. real_gates requires, in order: root; /private/var is apfs (never the RAM
  tmpfs); MNT_CPROTECT set; no aks-endpoint=0; no -apfs_shared_datavolume; /defaults opens and has NO
  no-effaceable-storage; an AppleEffaceableStorage service exists; AKS negotiated with the SEP; /private/var/keybags is
  a root-owned folder (made 0700 if missing); no half-written bag.
- **First boot creates, later boots skip.** A present systembag.kb returns the REALKEYBAG_EXISTING sentinel: main logs
  it and exits 0 before spawning the child, so a persisted bag is never re-created and stock keybagd loads it. The
  e-apfs devicetree check of the RAM gates is not carried over: with a real Data volume its meaning differs and it is
  left to be validated at step 3.
- **The create is destructive on a real boot:** it writes a real BAG1 to Effaceable, replacing the one iOS 16 uses
  (Route 1 accepts iOS 16's Data becoming unreadable). It only runs when STORAGE_SEP is 'realkeybag' AND the phone has
  the provisioned Data volume; neither is true today.

Open items for step 3 (cannot be settled on the Mac): whether MobileKeyBag needs entitlements beyond
com.apple.keystore.device for the real save; whether the e-apfs node must be present or absent; how the persistent
Data volume gets mounted at /private/var before this task runs (fstab / mount task ordering). Tests
(test_sep_storage17, 5 new): switch matches the stage; real_gates reachable only through the chooser; real_gates order;
a present bag exits before the spawn; RAM gates untouched. Compiles and links for arm64 iOS 17.

## 53. Route 1 build, step 3 (Mac side): the persistent iOS 17 Data volume (2026-12-12 night, Mac only, nothing on the phone)

Owner OK to write the step-3 code Mac-only, tested and unwired. Nothing was run on the phone; STORAGE_SEP stays 'keybag'.

- **Installer (`src/plusra1n/data17.py`, `install17 data-probe | data | data-remove`).** From the iOS 16 writer ramdisk,
  through the same verify_target17 checks as every install17 step.
  - `data-probe` is read-only: it records the phone's own `newfs_apfs` and `mount_apfs` usage text (each run with no
    arguments). The content-protection option is chosen from that text, never guessed.
  - `data` refuses until that probe is recorded for this disk1s8 install AND `DATA_NEWFS_OPTIONS` (None today) is set
    and appears in the phone's usage text. It then requires: SEP not started; layout exactly slots 1-8 (so the new
    volume lands in slot 9); >= 3 GB free. Typed token `CREATE DATA17`. Then it unmounts, runs one
    `newfs_apfs -A <options> -o role=d -v Data17 /dev/disk0s1`, requires exactly slot 9, role 64, name Data17, writes
    the marker `.plusra1n-data17` ("plusra1n-data17 <id>") at the volume root, and records `install17-data`.
  - Nothing existing is deleted or rewritten. No Effaceable, NVRAM, GPT, xART or Preboot write.
  - `data-remove` (typed `DELETE disk1s9`) deletes exactly the recorded volume (checked by container and volume UUID
    and name): the undo.
- **Boot-args (`boot17`).** The realkeybag stage alone carries `plusra1n-datavol=<slot>`, taken from the
  `install17-data` record of the current disk1s8 install (`data_volume_slot`). Both `storage_boot_args` and
  `require_sep_stage_args` refuse it on any other stage, and refuse any slot outside 9-32.
- **plusra1n-earlyboot.** Only when the boot-args carry both `plusra1n-realkeybag=1` and `plusra1n-datavol=9..32`:
  `mount_apfs -o nodev,nosuid /dev/disk1s<slot> /private/var`. The volume is kept only if it is apfs, really mounted
  on /private/var, writable, and carries the marker. Anything else is unmounted and the boot falls back to the RAM
  tmpfs exactly as today. It logs whether content protection is on (if off, plusra1n-keybag's real_gates refuses).
  The skeleton copy never overwrites (O_EXCL), so on a persistent volume it only fills in what is missing.
  Every other boot is unchanged.

**Open, for the phone steps** (each needs its own DFU, battery check and approval):
- (a) Run `data-probe` and choose `DATA_NEWFS_OPTIONS` from the phone's usage text.
- (b) Whether APFS accepts a second Data-role volume in one container (iOS 16's disk1s2 has that role). If `newfs`
  refuses, nothing is written; the fallback is a role-less volume.
- (c) Whether a freshly made protected volume needs `aks_bootstrap_fs` before the keybag can protect it.
  plusra1n-keybag never calls it today.
- (d) Whether earlyboot's MobileGestalt HasSEP=false override, written once to a persistent /private/var, must be
  skipped on SEP boots.
- (e) Entitlements and the e-apfs devicetree node (section 52).

Tests: tests/test_data17.py (14).
