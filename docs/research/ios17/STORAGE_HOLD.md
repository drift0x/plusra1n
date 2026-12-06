# iOS 17 install: storage-hold design

Date: 2026-12-06. Status: **DESIGN**. No kernel code was changed and nothing was run on the phone. The byte checks below
were read-only reads of kernel images on the Mac.

Inputs: `src/plusra1n/kernel_pcie_17.py` (H1-H5c, `VARIANTS`), REHOST.md (Storage study, E1, O7, E2, "Full iOS 17 system: gap
survey and E3 (APFS) study", the 2026-12-06 owner decisions and install plan), `src/plusra1n/install.py`, docs/sep-research.md
section 7, and research under `~/Developer/plusra1n-research/ios17/` (`2026-12-05-o7/e2-plan.md`, `2026-12-05-gaps/summary.md`,
`2026-12-06-install-plan/plan.md`).

How to read the marks:
- **VERIFIED**: read in the kernel image bytes or in repo code for this document.
- **VERIFIED (E2)**: confirmed on the phone in the E2 run (REHOST.md "E2 PASSED").
- **FROM RESEARCH**: stated in an earlier research report and not re-checked here.
- **TO LOCATE**: the site is not known yet. Nothing may be built or released until it is.
- **DESIGN**: a proposal in this document.

Short VAs drop `0xfffffff0`. Kernel images: `k17.raw` (stock 21H461 iPad kernel, sha256 5c0822a7...) and the latest re-hosted
build `2026-12-05-display/route2/k32ff35b2.raw`.

---

## Plain-language summary for the owner

- iOS 17 runs today with its storage driver "on a leash". It can see the storage chip and read it. It cannot change the
  settings memory (NVRAM), the security area (Effaceable), the system volumes, or the chip itself.
- During the install, **iOS 17 never runs**. The proven iOS 16.1 helper system does the writing, and it writes only the new
  system volume (disk1s8).
- After the install, the leash comes off **one piece at a time**, each piece in its own attended boot with your OK, with a
  read-only check from the iOS 16.1 helper afterwards.
- Some pieces **stay on for good**, because a factory restore could not undo the damage: the storage chip's own firmware,
  formatting the chip or changing its sections, the firmware/SysCfg section, and the cellular modem.
- **The early SEP test writes nothing to storage.** The iOS 16 way of starting the Secure Enclave needs xART mounted
  read-write, but the SEP test (T2, `SEP_TEST_PLAN.md`) runs on the E1 kernel, where the storage driver cannot attach at all
  (H1), and gives the SEP a **copy of xART in a RAM disk image** instead. iOS 17's storage code writes the phone's real
  storage for the first time only after the install (S4/F1), as the plan already had it. The plan's order stays as it is.
- **Second finding:** the GPU/display/HID test boots run today with the storage driver on and nothing yet blocking its
  dangerous functions. This design asks for those boots to use a kernel with the storage driver switched off (`e2n`).

---

## 1. Principles

1. **One variable per boot.** Each attended boot changes one hold (or one procedure step) against the previous passing boot.
   A new hold is first tried in a boot where it should change nothing visible (for example H7 before E3).
2. **Held for good = what a restore cannot fix.** A DFU restore to 15.8.8 recreates the GPT, the APFS container and volumes,
   the Effaceable lockers and NVRAM. It does not repair: the storage controller (S3E) firmware after a bad commit, NAND
   formatting or namespace changes that leave a drive the restore cannot use, the firmware namespace / SysCfg (serial numbers,
   calibration, MAC addresses), or the cellular modem's own calibration data. The storage and modem holds that guard these
   are never released in this project.
   PMU, charger and battery-gauge configuration is also beyond a restore, but it is **out of scope for this document**: no
   hold here guards it. It is guarded in REHOST.md ("PMU (D2255) under iOS 17 — off-phone study" with its P1-P4 holds and
   PMU caller audit, and "P5: charging under iOS 17 — off-phone study" with the HDQ gas-gauge hold and the selector-8-only
   helper). Gas-gauge / accessory firmware updates are held off by procedure in W3 (`accessoryupdaterd` stays disabled).
3. **Release only with the owner's approval**, typed, per release, after the off-phone tracing for that release is done.
4. **Before/after read-only checks** from the iOS 16.1 SSH ramdisk (16.1 SSHRD) around every boot that releases a hold:
   `nvram -p`, IODTNVRAMDiags Generation, the volume list (names, roles, sizes, UUIDs), container feature/flag fields and
   incomplete-restore marks, `ioreg` storage tree, NANDStatus. The P0/P1 baseline is captured **before** E3.
5. **Limit of those checks (important).** The 16.1 SSHRD attaches the APFS container read-write and checkpoints it on every
   boot (FROM RESEARCH, gaps summary; consistent with the +3 NVRAM generations per 16.x boot seen in E2). So a 16.1 before/after
   can show that layout, sizes, flags and NVRAM are unchanged, but it **cannot prove** that iOS 17 wrote nothing at the APFS
   level: the 16.1 kernel itself changes the checkpoint area on attach. Stronger proof needs a "read-only inspector" boot
   (DESIGN, section 7, item O6): the 16.1 SSHRD with its own APFS container classes held, so it reads raw container blocks
   (superblock, checkpoint descriptor area) without attaching, and hashes them before and after.
6. **Stop signs mean force-reset**, never `reboot` or `shutdown` from the shell (a clean shutdown asks the drive to flush and,
   once NVRAM is live, syncs NVRAM).
7. **Never** add `-restore`, `nand-enable-reformat`, `nvme-*`, `burnin-size` or `iomfb_RuntimeProperty_registerTraceEnable` to
   boot-args. Keep `debug=` with 0x20000 set and 0x400 clear (keeps the polled kernel core dump off NAND; FROM RESEARCH, O7).

---

## 2. Hold table

Mechanisms: **rename** = equal-length IOKit personality string change (driver never matches), **code** = instruction words
replaced with an old-word gate (the build refuses if the old words differ), **refusal** = code change that makes one request
return an error, **procedure** = enforced only by what we run.

### 2a. Holds that exist today (`kernel_pcie_17.py`)

| Id | What it blocks | Mechanism / words | Why held, and is it restorable | Release stage | Verify after release | Stop sign |
|---|---|---|---|---|---|---|
| H1 | AppleEmbeddedNVMeController (IONVMeFamily) cannot attach: no NVMe at all | rename IOPCIMatch `0x2002106b` -> `0xdead106b` (VERIFIED in repo gate; VERIFIED (E1)) | First-contact safety for E1. Restorable. While H1 is off and H8a-e do not exist yet, the irreversible NVMe paths (H8a-e below) are reachable from a root userland. | **Released at E2** (done, passed) for the storage track only. **Re-applied (DESIGN) for every boot that does not need storage** until `e2r` exists: T1, T3, the GPU/display/HID ladder T4-T9 (see section 4). After that, storage-track boots use `e2r` or later. | E2 before/after: `nvram -p` identical, storage tree identical (VERIFIED (E2)) | NANDStatus Error, NVMe timeouts, firmware refusal lines |
| H2 | AppleBasebandPCI never matches the phone's modem PCIe port | rename IONameMatch `baseband-pcie` -> `baseband-hold` (VERIFIED in repo gate) | iOS 17 is an iPad (Wi-Fi model) build; its baseband stack talking to the phone's modem could start modem firmware updates. Modem calibration/EFS data is **not** restorable (inferred). Baseband volume is never touched by this project. | **Never** in the install track. Only inside the separate cellular track (docs/research/CELLULAR.md), with its own plan. | n/a | any baseband/BBUpdater line |
| H3 | AppleEffaceableBlockDevice-NVMe never attaches to NS_06: no AppleEffaceableStorage, so no locker reads, writes or wipes | rename IOProviderClass `IONVMeEffaceableDevice` -> `IONVMeEffaceableDevicX` (VERIFIED in repo gate; VERIFIED (E2): NS_06 shows raw "Apple Effaceable Media") | Effaceable holds the keys that unlock Data (BAG1, Dkey, EMF lockers). A wipe is a cryptographic erase of Data: the phone is recoverable by restore, **the data is not**. | **F1**, only together with H9 (Effaceable write filter, below). | Lockers listed read-only from 16.1 SSHRD and compared by size/hash where readable; Data still mounts under 16.1 | any efface/wipe/"locker set" line; Data not mountable |
| H4a | apfs AppleAPFSContainerSchemeWholeDisk never matches | rename IOClass `AppleAPFSContainerScheme` -> `AppleAPFSContainerSchemX` (VERIFIED in repo gate) | Without H6, a read-write attach by the 17 APFS driver can delete half-restored volumes, write superblocks/checkpoints, upgrade the space manager and TRIM (FROM RESEARCH, gaps summary). Mostly restorable, but it could make the 16.1 SSHRD refuse the container (no installer left). | **E3**, and only with H6 on. | volume list, sizes, flags vs P0 | any APFS object before E3; see E3 stop list |
| H4b | apfs AppleAPFSContainerScheme | same rename (VERIFIED in repo gate) | as H4a | E3 with H6 | as H4a | as H4a |
| H4c | apfs AppleAPFSRecovery | same rename (VERIFIED in repo gate) | as H4a | E3 with H6 | as H4a | as H4a |
| H4d | apfs AppleAPFSContainer | rename IOClass `AppleAPFSContainer` -> `AppleAPFSContaineX` (VERIFIED in repo gate; VERIFIED (E2): "Couldn't alloc class" x4) | as H4a | E3 with H6 | as H4a | as H4a |
| H5a | IONVMeFamily never registers AppleEmbeddedNVMeNVRAM as IODTNVRAM's controller: NVRAM stays RAM-only, IONVRAM resource never published | code 0x6a9b920 `d63f0100` (blr x8) -> `d503201f` (nop) (**VERIFIED** bytes: old in k17, new in k32ff35b2; VERIFIED (E2): NVRAM "!registered") | Keeps the 17 kernel from reading NVRAM into its own format and from any sync path. Restorable. Side effect: anything waiting on IONVRAM stalls (AppleARMBacklight was patched for this; others to audit, plan M5). | **S3** (NVRAM reads). | Generation changes only by iBoot's +1 for the 17 boot; `nvram -p` byte-identical | IONVRAM-related panic, Generation > +1 |
| H5b | AppleEmbeddedNVMeNVRAM::sync returns success without writing; this is the only NVRAM caller of the NVMe WRITE builder 0x6ab9c58 (FROM RESEARCH, O7 verified) | code 0x6a9bdf8 `d10103ff a90157f6` -> `52800000 d65f03c0` (mov w0,#0; ret) (**VERIFIED** bytes) | iBoot writes NVRAM on every boot anyway (VERIFIED (E2): +1 per 17 boot even with no NVMe driver), so NVRAM itself is not fragile. What H5b protects is **iBoot's view of NVRAM**: the 17 kernel would write NVRAM in its own (iOS 17 IODTNVRAM) image format and with whatever variables 17 userland sets (boot-args, auto-boot, obliteration flags). If iBoot cannot parse it or acts on a variable, the tethered boot chain changes. Restorable by restore (which rewrites NVRAM), but it could stop tethered boots until then. | **Stays held** through F3. Released only after an off-phone proof that the 17 image format round-trips with iBoot's, plus owner approval. | `nvram -p` and Generation from 16.1 SSHRD | Generation > +1 per 17 boot; any variable change |
| H5c | AppleNVMeNamespaceDevice (NS_07) is never registered, so no user client can open the raw namespace and write it | code 0x6aa361c `d63f0100` -> `d503201f` (**VERIFIED** bytes at 0x6aa361c) | No userland need. Raw namespace writes are outside every filesystem check. Restorability unclear (namespace contents are written by iBoot/firmware, e.g. panic data). | **Never.** | n/a | NS_07 registered |

### 2b. Planned holds (DESIGN; must be built and gated before the stage that needs them)

| Id | What it blocks | Mechanism / words | Why held, restorable? | Stage on / release | Verify | Stop sign |
|---|---|---|---|---|---|---|
| **H6** | Every APFS container mount (nx_mount) is marked read-only, and any later switch to read-write (nx_rw_update) fails with EROFS | code at **0x66e34c0** (apfs `__TEXT_EXEC`, VERIFIED in range) old `a9bd57f6 a9014ff4` -> new `52800020 d65f03c0` (mov w0,#1; ret). **Old words VERIFIED** in k17 and in the latest re-hosted build (file offset 0x1dcf4c0). Details in section 3. | **Intended** to let the 17 APFS driver attach, list volumes and mount read-only with no superblock, checkpoint, spaceman-upgrade, TRIM or "destroy incompletely restored volume" write, **once the M5 trace shows that nothing on the attach path writes before nx_mount sets nx+0x12b (0x679c8d8)**. VERIFIED: the flag is set and later r/w updates fail; NOT yet proven: that earlier steps in nx_mount do not write. Restorable either way, but a write here could cost the 16.1 installer. | **On from E3**. Off for the first time at **S4**. | P0 vs after: flags, incomplete-restore marks, volume list; 16.1 SSHRD still mounts the container read-write | **neither** r/o line present ("hibernate-lock mount, mount r/o" or the "nx_readonly_compatible_features ... mount r/o" line, see section 3); any checkpoint/TRIM/destroy/upgrade line |
| **H7** | NVMe block devices report write-protected, so IOMedia is not writable: raw `/dev/disk*` opens for writing fail and filesystems mount read-only | refusal in IOEmbeddedNVMeBlockDevice::reportWriteProtection (return "protected"). **TO LOCATE** (no symbol string; find via the IOBlockStorageDevice vtable slot). | Backstop for H6: H6 only covers APFS. With a full userland (F0 onward) any root process could write `/dev/disk0`, `/dev/disk0s1`, the NS_02 media or the NS_06 raw media directly, below APFS. Today that is blocked only by procedure. The firmware namespace (NS_02) is not restorable content. Per-namespace form preferred: NS_01 protected until S4, NS_02 and NS_06 protected for good (NS_06 is reached by Effaceable through its own path, not IOMedia). | New, tried alone first (**e2w**), then on from e2r/E3. NS_01 part off at **S4**; NS_02/NS_06 part **never**. | ioreg: IOMedia Writable = No on each held namespace | APFS write error or panic on a protected device (the research notes a read-only device does not set nx+0x12b, so APFS may still try to write: this is why H7 is a backstop, not a replacement for H6) |
| **H8a** | IOEmbeddedNVMeBlockDevice::doFormatMedia (NAND format) | refusal: return an error at entry. String xrefs inside the function at 0x6a96268, 0x6a962b8, 0x6a962fc, 0x6a96354, 0x6a96408 (**VERIFIED** xrefs); function entry **TO LOCATE**. | Format is a userland/restore request (FROM RESEARCH, O7). A failed or wrong format can leave a drive a restore cannot use: **treat as not restorable.** | On from **e2r** (tried alone), then in every storage-track variant from E3 on. **Never released.** | n/a | any format line |
| **H8b** | AppleEmbeddedNVMeController::CreateNamespaces | refusal. Xrefs at 0x6a85cc8 (function-name string) and 0x6a86138/0x6a861c0/0x6a86204 (**VERIFIED**); entry **TO LOCATE**. | Changes the drive's namespace layout. Not restorable (as H8a). | On from **e2r** (tried alone), then in every storage-track variant from E3 on; **never released** | n/a | "CreateNamespaces" line other than "Skipping" |
| **H8c** | Firmware commit: AppleEmbeddedNVMeController::setProperties handling of `fw-write-done` ("Committing FW shadow to NAND") | refusal. Candidate site: 0x6a83a4c `cbz x0, 0x6a83b0c` (old word `b4000600`, **VERIFIED** in k17 and k32ff35b2) just after the `fw-write-done` dictionary lookup at 0x6a83a44; changing it to an unconditional branch would skip the commit. **Return-value path at 0x6a83b0c untraced**: it returns w20, and on the fall-through path w20 is set to 0 at 0x6a83b08, so a plain unconditional branch could return an uninitialised value or success. Do not build until traced. Other setProperties keys are not yet enumerated (open item 3). | S3E controller firmware. A bad commit can leave the storage unusable, which also stops a restore. **Not restorable.** | On from **e2r** (tried alone), then in every storage-track variant from E3 on; **never released** | n/a | "Committing FW" line |
| **H8d** | AppleNVMeUpdateUC user client (FirmwareDownload / FirmwareActivate, and UpdateMspBfhParams: string present in k17, VERIFIED; xrefs not traced) | refusal: the controller's newUserClient refuses this type, or rename its IOUserClientClass string. Xrefs: FirmwareActivate strings from 0x6a982c0 (likely entry 0x6a98228, prologue `d10203ff a9026ffc`, unconfirmed), FirmwareDownload from 0x6a988cc (**VERIFIED** xrefs); creation site **TO LOCATE**. | Same as H8c. **Not restorable.** | On from **e2r** (tried alone), then in every storage-track variant from E3 on; **never released** | ioreg: no AppleNVMeUpdateUC object | any UpdateUC object or FW download line |
| **H8e** | NVMe EAN storage device creation ("Allocate the NVMe EAN storage device") and the EAN user client AppleNVMeEANUC (eanErase / eanFormat; strings present in k17, VERIFIED; xrefs not traced) | refusal at the allocation path and at the user client's creation. Xrefs 0x6a8492c, 0x6a84c20 (**VERIFIED**); entry **TO LOCATE**. E2 showed no type-13 namespace, so this path is not reached today (VERIFIED (E2)). | EAN format writes NAND areas outside the GPT. Not restorable (as H8a). | On from **e2r** (tried alone), then in every storage-track variant from E3 on; **never released** | ioreg: no EAN device | any EAN/eanFormat line |
| **H9** | Effaceable write filter: AppleEffaceableStorage allows locker **reads** (BAG1, Dkey, EMF, ...) and refuses set/efface/wipe/format | refusal in the AppleEffaceableStorage method table (in-kernel and user-client). **TO LOCATE** (method table, every in-kernel caller of the write paths, and whether the first AKS unlock or nonce generation writes a locker). | Same as H3: a wipe loses Data for good (phone restorable, data not). `mobile_obliterator` uses this path. | Replaces H3 at **F1**. Write part stays held through F3. Released only if a later step truly needs a locker write (for example a new keybag), with its own approval. | locker sizes/hashes vs P1 backup | any wipe/efface/set line, any "obliteration" line |

---

## 3. H6 in detail (what the predicate is, and why it makes the attach read-only)

All of this section is **VERIFIED** by disassembly of `k17.raw` (read-only, Mac), unless marked otherwise.

- **The predicate at 0x66e34c0** looks up `/chosen` in the device tree, reads the property `hibernate-unlock`, casts it to
  data, and returns 1 when the property exists and its first byte is non-zero; otherwise 0. (The `/chosen` and
  `hibernate-unlock` strings are loaded at 0x66e34e0 and 0x66e3508; the byte test is at 0x66e353c-0x66e3544.) On a normal boot
  the property is absent, so it returns 0.
- `hibernate-unlock` appears **once** in the whole kernel image (APFS's own string), so nothing else in the kernel reads it.
- The predicate has exactly **two callers** (BL scan of apfs `__TEXT_EXEC`; an independent check scanned every kext's
  `__TEXT_EXEC` and found no ADRP+ADD address loads of it either):
  1. **nx_mount, 0x679c8a4**: if the predicate returns 1, it logs `"%s:%d: %s hibernate-lock mount, mount r/o"` and stores 1 to
     `nx+0x12b` at 0x679c8d8 (the container's read-only flag). The same store is reached a few instructions earlier when the
     container has unsupported `nx_readonly_compatible_features` ("mount r/o"), which confirms `nx+0x12b` is the read-only flag.
     On that path the predicate is not called, so the "hibernate-lock" line does not appear; either r/o line means the
     container is read-only.
     The store happens **partway through** nx_mount: earlier calls (for example `bl 0x67a26d0` at 0x679c868) run before it.
  2. **nx_rw_update, 0x66d3538**: if the predicate returns 1, it returns 30 (**EROFS**) at 0x66d3594 and logs one of two
     messages, chosen by a device field (nx+0xc8 -> +0x4fc): `"hibernate unlock mode: r/w update not allowed"` or
     `"non writable nx dev: r/w update not allowed"`. Both mean the same here.
- **H6** replaces the first two words with `mov w0,#1; ret`: the predicate always says "hibernate unlock", so every container
  the 17 APFS driver mounts is read-only **from the point in nx_mount where nx+0x12b is set** and cannot be switched to
  read-write later. Whether anything before that point writes is the open M5 trace (last bullet). That covers all three
  loaders that reach nx_mount (call sites 0x66cd064, 0x66d2e74, 0x66e8868: FROM RESEARCH, not re-checked here).
- H6 is **global**: it applies to every APFS container the 17 kernel mounts, including a ramdisk or RAM-backed one.
- Alternative without code change: set `/chosen/hibernate-unlock = 01` in the device tree we send. Same effect through the same
  predicate. The code hold is preferred because it cannot be lost if the device tree is rebuilt.
- **Old words VERIFIED** at 0x66e34c0 = `a9bd57f6 a9014ff4` in k17 and in k32ff35b2 (the latest re-hosted build); APFS is
  untouched by the re-host stages, as expected.
- **Not yet proven** (plan M5, FROM RESEARCH): that nothing on the attach path writes before or regardless of `nx+0x12b`.
  Untraced: 0x67a5104, 0x679fc7c (tx init), 0x67a861c, 0x67bb674 (spaceman demo mode), 0x67b2c40, 0x66c6934, container start
  from 0x66cd074 (incl. 0x66ce4b8), and the Scheme/Recovery probes. E3 waits for this trace.

---

## 4. Holds by stage

**Order (DESIGN; same order as plan.md, with the new hold-only steps e2w/e2r before E3):**
T1 -> P0 -> T2 -> T3 -> e2w -> e2r -> E3 -> E4 -> P1 -> install W1-W3 -> F0 -> S3 -> S4 -> F1 -> F2 -> F3.
The GPU/display/HID ladder (T4-T8) and touch (T9) can run at any point, always on a no-storage kernel (H1 held).

**The SEP test (T2) needs no hold release.** An earlier draft of this design assumed the SEP test had to mount the
phone's real xART read-write, which would have needed H4 and H6 off and moved the first 17 APFS write before the install.
`SEP_TEST_PLAN.md` avoids that: T2 runs on `e1` (H1 held: no NVMe driver, so NAND, xART, Effaceable and the NVRAM backing
store are out of reach), and the SEP's gigalocker uses a **copy** of the xART file in an APFS disk image held in RAM
(the kernel opens whatever path seputil gives it, and needs an APFS volume, not tmpfs). `e1` does not rename the APFS
classes, so the RAM image can attach. All SEP writes land in RAM and are gone at reset.

**No-storage boots (plain words).** Every iOS 17 boot that does not need storage should run with the storage driver
switched off (H1 held), until the refusal holds (H8a-e) exist. Today every GPU/display/HID ladder boot must be built with
`--pcie e2` (`kernel_ios17.py` refuses `--gpu` otherwise), and in e2 the NVMe driver runs with nothing blocking a format,
a namespace change, a firmware commit or the firmware/EAN user clients. Nothing in these ramdisks is known to call those
paths, so the risk is low, but they are exactly the things a restore cannot fix. Proposed variant `e2n` = e2 + H1
(section 6). Compatibility with the GPU stage (partly VERIFIED): the GPU gates in `gpu-rehost.json` hash only AGXG9P,
AGXFirmwareKextG9PRTBuddy, AppleARMPlatform, AMFI, CoreAnalyticsFamily, IOGPUFamily, IOSurface and Libm, not IONVMeFamily,
and H1 is an equal-length prelink-XML string change, so the gates should still pass (inferred, not built). Code change
needed: `kernel_ios17.py` line ~219 must also accept `e2n` (and later `e2r`). Once `e2r` exists, no-storage boots may use
`e2r` instead.

Legend: **on** = held, **off** = released, **proc** = blocked by procedure only. Refusal holds H8a-e are "on" from `e2r`
and stay on.

| Stage | Who writes storage | H1 | H2 | H3/H9 | H4 | H5a | H5b | H5c | H6 | H7 (NS_01 / NS_02+06) | H8a-e | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| T1 17 SSHRD + merged trust cache | nobody | **on** (`e2n`) | on | H3 on | on | on | on | on | - | - | - | no storage needed |
| P0 baseline (16.1 SSHRD) | 16.1 kernel only (its normal checkpoint and NVRAM sync) | - | - | - | - | - | - | - | - | - | - | strictly read-only commands; no xART/Preboot rw mount, no gigalocker-init |
| e2w (new) | nobody | off | on | H3 on | on | on | on | on | - | on / on | - | H7 alone: media Writable = No, nothing else changes |
| e2r (new) | nobody | off | on | H3 on | on | on | on | on | - | on / on | on | H8a-e alone: nothing visible changes |
| **E3** APFS attach | nobody (goal; see section 3 last bullet) | off | on | H3 on | **off** | on | on | on | **on** | on / on | on | 8 volumes listed, nothing mounted |
| **E4** mount 16.7.16 Xystem ro | nobody | off | on | H3 on | off | on | on | on | on | on / on | on | chroot smoke test, ro |
| **T2** SEP, RAM copy of xART (`SEP_TEST_PLAN.md`) | nobody (SEP writes go to a RAM disk image) | **on** (`e1`) | on | - (unreachable) | - (RAM image only) | - | - | - | - | - | - | real storage invisible; capture of xART before (Boot A) and byte check after (Boot C) from the 16.1 SSHRD |
| T3 MobileGestalt | nobody | **on** (`e2n`/`e2r`) | on | H3 on | on | on | on | on | - | (e2r: on / on) | (e2r: on) | no storage needed |
| P1 baseline (16.1 SSHRD) | 16.1 kernel only | - | - | - | - | - | - | - | - | - | - | strictly read-only; compare xART with P0 |
| Install W1-W3 (16.1 SSHRD) | 16.1 kernel: disk1s8 only | - | - | - | - | - | - | - | - | - | - | 17 kernel never runs; section 5 |
| **F0** console boot | nobody (root ro, /var tmpfs) | off | on | H3 on | off | on | on | on | **on** | on / on | on | H6 back on: F0 is a read-only boot |
| **S3** NVRAM reads | nobody | off | on | H3 on | off | **off** | on | on | on | on / on | on | real NVRAM visible, writes dropped |
| **S4** writable APFS | 17 APFS (whole container) | off | on | H3 on | off | off | on | on | **off** | **off** / on | on | first boot from storage with rw APFS |
| **F1** SEP by hand | + xART, + Effaceable reads | off | on | **H9** | off | off | on | on | off | off / on | on | H3 -> H9 |
| **F2** full boot tasks | + Data (one-way 16 -> 17 migration) | off | on | H9 | off | off | on | on | off | off / on | on | obliterator stays stubbed |
| **F3** UI | as F2 | off | on | H9 | off | off | on | on | off | off / on | on | |
| T4-T8 GPU/display/HID ladder, T9 touch | nobody | **on** (`e2n`, later `e2r`) | on | H3 on | on | on | on | on | - | (e2r: on / on) | (e2r: on) | any time; never needs storage. With `e2r` instead of `e2n`, H1 is off but H7/H8 are on and H4 stays on, so no APFS attach |

Notes on the stages:

- **T2 (SEP, RAM-only).** See the paragraph above the table and `SEP_TEST_PLAN.md`. Open point it carries: whether the
  15.8.8 sepOS keeps any state outside xART that a RAM-only run could leave out of step with the untouched real xART (no
  evidence of one; Boot C compares the real xART byte for byte and NVRAM, and a DFU restore is the worst case).
- **F0** keeps H6 on: the first boot from storage changes many things at once (root on NAND, full launchd), so the
  container stays read-only for it.
- **H3 stays on until F1**: if AppleSEPKeyStore stalls waiting for Effaceable (in T2, Effaceable is simply absent), that is
  a finding for H9, not a reason to release H3 early.
- **S3** comes after F0 and before S4, as in the plan. Before S3, audit every kernel waiter on resource `IONVRAM` (plan M5).

---

## 5. Install-time side (iOS 16.1 SSHRD; the 17 kernel never runs)

During the install the only writer is the 16.1 SSHRD (16.1 port kernel, no storage holds). What protects the other volumes
is the installer code and the procedure, not a kernel hold.

**Writes the install performs** (plan section 4):

| Step | Writes | Enforced by |
|---|---|---|
| W1 install rootfs | delete disk1s8 (typed `DELETE disk1s8`), `newfs_apfs -A -D -o role=r -v Xystem` (container metadata + new volume, must come out as index 8, role 4), upload `root.dmg` into `/mnt8`, `apfs_invert -d /dev/disk0s1 -s 8 -n root.dmg`, the install marker file | `install_rootfs` (VERIFIED in `install.py`): deletes only volumes at index >= 8 behind the typed token, re-inspects after every deletion, requires exactly the stock slots plus 8, uploads only under `/mnt8/`, refuses to run if the SEP was started in this ramdisk session (so xART is never mounted rw during the install). To change for 17 (plan): free-space check after the delete. |
| W2 install cryptex | SystemOS + AppOS trees extracted into `/mnt8`, `chown` under `/mnt8/System` and `/mnt8/usr` | extract target `/mnt8` (VERIFIED in `install.py`) |
| W3 install patches | trust-cache material, dropbear, boot-task stubs, held-off jobs, all into `/mnt8` only | 17 patch set (to build, M6) |
| Implicit | the 16.1 kernel's own container checkpoint on attach; its NVRAM syncs (+3 Generation per 16.x boot, VERIFIED (E2)); iBoot's +1 per boot | same as every 16.x boot so far |

**Refused during the install** (not written):

| Area | How it is kept unwritten |
|---|---|
| Preboot (disk1s6) | 17 profile makes `install preboot` verify-only (today's 16.x step remounts Preboot rw and writes firmware there: must not run). The space probe mounts Preboot `-o ro` (VERIFIED). |
| xART (disk1s3) | not mounted; no `seputil`; `install_rootfs` refuses after a SEP start (VERIFIED) |
| Data (disk1s2) | never mounted; the 17 profile has no staged-apps step |
| Hardware, Baseband, Update | never mounted; never trimmed |
| GPT | no partition tool is run |
| NVRAM | no `nvram` command; only the kernel's and iBoot's usual writes above |
| Plusra1nSystem placeholder (disk1s1) | not touched (index < 8) |

P1 (the read-only baseline before the write) must also be strictly read-only: no xART/Preboot rw mount and no
`gigalocker-init` (review finding in REHOST.md).

---

## 6. Proposed `VARIANTS` layout for `kernel_pcie_17.py` (names only, DESIGN)

| Variant | Holds | Used by |
|---|---|---|
| `e1` | H1, H2 | exists; also T2 (SEP, RAM-only) |
| `e2n` | e2 + H1 | no-storage boots until `e2r` exists: T1, T3, GPU/display/HID ladder T4-T9 (needs `--gpu` to accept it) |
| `e2` | H2, H3, H4a-d, H5a-c | exists |
| `e2w` | e2 + H7 | H7 alone |
| `e2r` | e2 + H7 + H8a-e | refusal holds alone |
| `e3` | e2r - H4a-d + H6 | E3, E4, F0 |
| `s3` | e3 - H5a | S3 |
| `s4` | s3 - H6 - H7(NS_01) | S4 |
| `f1` | s4 - H3 + H9 | F1, F2, F3 |

Always on in every variant after `e1`: H2, H5b, H5c, and (from `e2r`) H8a-e and the NS_02/NS_06 part of H7. H7 would need
a per-namespace form (or two ids, e.g. H7a NS_01 and H7b NS_02+NS_06) to express the partial release.

---

## 7. Open items

1. **H6 attach-path trace** (M5): the untraced functions in section 3, and what a **read-write** attach by the 17 APFS driver
   changes on a 16-era container (space-manager upgrade, feature flags, `nx_destroy_incompletely_restored_volumes` at
   0x679a71c). Blocks E3 (read-only part) and S4 (read-write part).
2. **H7 site**: IOEmbeddedNVMeBlockDevice::reportWriteProtection via the IOBlockStorageDevice vtable; and how APFS 17
   behaves on a write-protected device (error vs panic).
3. **H8a-e entries**: function entries for doFormatMedia, CreateNamespaces, the EAN allocation, the AppleNVMeUpdateUC and
   AppleNVMeEANUC creation sites (incl. UpdateMspBfhParams, eanErase, eanFormat); trace the H8c candidate (0x6a83a4c) return
   path. Enumerate **all** AppleEmbeddedNVMeController::setProperties keys, not just `fw-write-done`. Not yet assessed:
   AppleNVMeSMARTUserClient (string present in k17) and any other NVMe user client.
4. **H9**: AppleEffaceableStorage method table and in-kernel write callers; whether AKS first unlock or nonce generation
   writes a locker.
5. **H5b release proof**: compare the iOS 17 IODTNVRAM image format with what the phone's iBoot writes.
6. **Read-only inspector boot**: 16.1 SSHRD kernel with its own APFS container classes held, reading and hashing raw container
   blocks (superblock, checkpoint area) before and after a 17 boot. The only way to show "17 wrote nothing" at APFS level.
7. ~~xART copy in RAM~~: designed in `SEP_TEST_PLAN.md` (APFS RAM image on `e1`).
8. P0 values still unread: container clean-unmount flag, feature fields, incomplete-restore marks per volume.
9. **`e2n` build check**: allow `--gpu` on `e2n`, build it, and confirm the gpu-rehost.json gates pass with H1 held.
10. ~~plan.md order update~~: not needed; T2 stays where the plan has it.
11. Not closable by a kernel hold (as on every 16.x boot): S3E firmware background writes, iBoot's NVRAM write and panic-buffer
   copy, a userland daemon opening `/dev/disk*` while H7 is off.
