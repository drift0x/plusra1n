# iOS 17.7.11 (iPad7,5 21H461) on-storage install plan for the iPhone 6s Plus (N66AP)

Date: 2026-12-06, revised 2026-12-06 with the owner decisions logged in REHOST.md ("iOS 17 install: owner decisions and status").
Status: PLAN ONLY. Nothing here has been run on the phone. No repo file was edited by this plan.
Inputs: three investigator reports (media-space, storage-writes, boot-to-ui) plus the spot checks listed in section 0, the
review points logged in REHOST.md, and the owner decisions of 2026-12-06.

Owner decisions folded in (2026-12-06):
- (a) **No device-identity changes.** Same as the installed iOS 16 (also an iPad rootfs with iPhone drivers). The phone reports
  iPhone8,2 and iOS 16 shows the normal iPhone layout, so iOS 17 is expected to as well. Earlier "present as iPad" wording in this
  plan only ever meant "no identity changes".
- (b) **Secure Enclave via the iOS 16 method:** the phone's own 15.8.8 sepOS loaded with `seputil --load`, xART mounted read-write
  when the time comes.
- (c) ~~A RAM-only SEP test with the iOS 17 kernel comes before any install write~~ **superseded by (e).**
- (d) **Mac space is done** (see M0).
- (e) **SEP-less first (2026-12-06):** the SEP test no longer gates the install. iOS 17 is installed and booted without the
  Secure Enclave: F0 console boot from storage (already SEP-free), then a UI attempt **F3-noSEP** with /var on a RAM tmpfs (the
  iOS 16 Data volume is SEP-encrypted and stays unmounted and untouched, so nothing is saved between boots; no passcode,
  Keychain or Touch ID). The SEP returns at F1 after T2 passes. The app lists the target as "iOS 17.7.11 full system (SEP-less)".
- (f) **H6 alone (2026-12-06):** no paper trace of the APFS attach path before E3. Instead: P0 read-only capture, then E3 on the
  e3 kernel (H6 on, nothing mounted) watched for any checkpoint / TRIM / destroy / upgrade line (stop on the first), then a
  container comparison from the iOS 16 ramdisk. Worst case accepted by the owner: the iOS 16 ramdisk refuses the container
  and a DFU restore (erasing Data) is needed.

Related repo documents (committed 2026-12-06):
- `docs/research/ios17/SEP_TEST_PLAN.md`: exact steps for the T2 SEP test (RAM-only: E1 kernel, xART copy in a RAM disk image).
- `docs/research/ios17/STORAGE_HOLD.md`: the storage-hold design (which writes stay blocked, and why).
- Trust-cache v2 support: `src/plusra1n/trustcache.py` (parse/augment/merge v0/v1/v2; `augment_trustcache` re-exported by
  `sshrd.py`) plus `tests/test_trustcache_v2.py`. Not yet wired into an install/full-boot builder.
- This plan's repo copy: `docs/research/ios17/INSTALL_PLAN.md`.

---

## Plain-language summary for the owner

- Today iOS 17 runs only from memory: the phone starts it from the Mac, and nothing is saved on the phone.
- To get to the home screen, iOS 17 has to live on the phone's own storage. There is only room for one system, so **iOS 17 would replace iOS 16**. Your photos, settings and other data area stays where it is and is not touched in the first steps.
- We put iOS 17 on the phone with the same small helper system that already put iOS 16 on it twice. It is proven and does exactly the steps we choose. iOS 17 itself is **not** allowed to write to storage until much later, one careful step at a time.
- **No identity changes.** The phone keeps reporting itself as an iPhone 6s Plus (iPhone8,2), exactly like iOS 16 does today, and iOS 16 already shows the normal iPhone layout. iOS 17 is expected to look the same. If it does not, that is a new finding we bring to you, not a choice made in advance.
- **Secure Enclave first, from memory.** Before iOS 17 is put on storage, we test the Secure Enclave with the iOS 17 kernel from memory, the same way it works on iOS 16 (the phone's own 15.8.8 Secure Enclave software). It writes **nothing** to the phone's storage: the iOS 17 kernel used for it cannot see the storage at all, and the Secure Enclave is given a copy of its security file (xART) held in the phone's memory, copied read-only from the phone beforehand. Afterwards we check from iOS 16's helper that the real security file is byte-for-byte unchanged. If the test does not work, you decide what to do next before iOS 17 is written.
- Before the Secure Enclave test, and again right before the install, we copy the important parts of the phone (security area, settings memory, list of volumes) to the Mac. Those copy steps only read.
- There is **one moment** where you approve the install write: you type `DELETE disk1s8` after you see what will be removed. Nothing is written before that. Separately, iBoot itself updates its settings memory (NVRAM) on every boot, as it always has.
- The first iOS 17 start from storage will be text-only (a remote command line), not the home screen. The home screen needs several more steps after that. Each one gets your approval.
- **The way back is always a DFU restore** (factory restore through the Mac). It works whatever happens to the stored system. Things a restore cannot fix (storage-chip firmware, battery/charger chips) stay blocked in every step.
- **Mac space is done.** With your approval the iOS 16.7.16 IPSWs (11.6 GB) and the unpacked 20H392 IPSW tree (13.7 GB) were deleted; both can be fetched again from the pinned sources. The Mac has about 22 GB free, enough to prepare iOS 17 (about 15 GB). The ready-made iOS 16.7.16 install files (about 5.7 GB) are still on the Mac, so the no-data-loss way back to iOS 16 is still there (checked 2026-12-06, see section 0).

---

## 0. What I verified myself (read-only, off the phone)

| Claim | Result |
|---|---|
| `install rootfs` deletes every volume at index 8 and above behind a typed `DELETE disk1sN` token, then `newfs_apfs -A -D -o role=r -v Xystem` and `apfs_invert -d /dev/disk0s1 -s 8 -n root.dmg` | Confirmed in `src/plusra1n/install.py` (`deletion_plan`, rootfs install). New volume must come out as index 8, role 4, name Xystem. |
| The free-space check is **skipped** when old volumes are deleted | Confirmed (`if not old: require_install_space(...)`). Must be moved to after the deletion for 17. |
| The post-invert version check compares `sw_vers` with the profile's target version/build | Confirmed. A 21H461 install profile is needed (the existing `n66ap-21H461` target is for kernel work). |
| H6 (hibernate-unlock code hold) exists | **Not yet** (as of the first draft). `kernel_pcie_17.py` VARIANTS had only `e1` and `e2` (H2, H3, H4a-d, H5a-c). H6 has to be added; the design is in `docs/research/ios17/STORAGE_HOLD.md`. |
| `augment_trustcache` handles iOS 17 trust caches | **No** (as of the first draft): `sshrd.py` refused any version other than 1, and the 17 OS caches are v2. v2 support is now **done** (`src/plusra1n/trustcache.py`, tests); the merged-cache build is not wired yet. |
| `rd=disk1s8` guards exist in the full-system bundle builders | Confirmed. The builders and messages are 16.1/16.7.16-specific; a 17 full-boot stage is new work. |
| Mac free space | First draft: about 7.9 GiB free. **Revised 2026-12-06:** about 22 GB free (`df`) after the owner-approved deletion of the 16.7.16 IPSWs and the unpacked 20H392 IPSW tree. |
| 20H392 (16.7.16) install media still on the Mac | **Checked 2026-12-06 (ls/du, read-only):** `~/plusra1n/work/targets/n66ap-20H392/install-media` is present, 5.7 GB: `root.dmg` (5.08 GB), `cryptex-system.tar.gz` (1.06 GB), `cryptex-app.tar.gz`, `media.json`; `install-patches` (338 MB) is also present. No unpacked `extracted/` tree remains anywhere under `~/plusra1n` or `~/Developer/plusra1n-research`. Not checked: that these files still match `media.json` (do that in M0b). |
| 17 boot task `finish-obliteration` runs `mobile_obliterator` with RequireSuccess and RebootOnExitCode 89 | Confirmed in the extracted ramdisk launchd `__config`. |
| 17 OS image has 526 LaunchDaemons | Confirmed (daemons17.txt). |
| Phone free-space history (14.50 GB after deleting 16.1; 5.34 GB with 16.7.16) | **Not re-verified** (the numbers were not found in the repo logs I searched). Treat them as estimates. Step P1 measures the real value, so the plan does not depend on them. |

Where the investigators differed, I chose:
- **Space:** use the measured media numbers (about 10.6 GB steady state, about 11.5 GB peak, 12.4 GB with the installer's margin). The lower "about 7.9 GiB" estimate did not include the unpacked cryptex at full size.
- **Preboot:** no Preboot writes at all for 17. The existing `/Cryptexes/{OS,App}` links from the 16 install are checked read-only. The `install preboot` step becomes verify-only.
- **First storage boot:** container read-only (H6 on), with the mount, data-protection, keybag, fsck and obliterator boot tasks disabled. This is a console boot, not a UI boot.

Review points already logged in REHOST.md and folded into this revision:
- P1 must be strictly read-only: no read-write mount of xART or Preboot, no `seputil --gigalocker-init`, no `seputil --load`.
- Every 16.1 SSHRD boot checkpoints the APFS container, so the before/after container comparisons are coarse (they catch big changes such as volumes, roles, sizes and flags, not "nothing at all was written").
- The 17 APFS attach tests (E3/E4) come **after** the P1 baseline and need their own approval.
- iBoot writes NVRAM on every boot, so the NVRAM generation count moves by iBoot's +1 per boot; only changes beyond that are a finding.

---

## 1. Approach recommendation

**Approach A: install from the proven iOS 16.1 SSH ramdisk, boot iOS 17 only after that.**

- The 16.1 SSHRD already ran the whole write sequence on this phone twice (16.1, then 16.7.16). The 17 kernel needs no new writer.
- Doing the install from the 17 ramdisk (approach B) would need the 17 APFS driver writing a container made by 16-era tools. That driver can delete volumes it considers half-restored (`nx_destroy_incompletely_restored_volumes`), upgrade the space manager, TRIM free space and set feature flags the 16.1 ramdisk may then refuse. That could take away the only proven writer, leaving a DFU restore as the only fix. B gains nothing.
- The iOS 17 system takes over **disk1s8** (same slot, same `rd=disk1s8` guards). The `Plusra1nSystem` placeholder at disk1s1, plus Data, xART, Baseband, Hardware, Preboot and Update, all stay.
- No device-identity changes: same as the installed iOS 16 (an iPad rootfs with iPhone drivers, reporting iPhone8,2).
- The iOS 17 kernel releases storage holds one at a time over later attended boots. These stay held for good: H2 (baseband), H5c (raw-namespace writer), and new refusal holds for NVMe format, namespace creation, firmware commit and the update user client. The full hold design is in `docs/research/ios17/STORAGE_HOLD.md`.

---

## 2. Prerequisites, in order (off-phone, RAM-only or read-only; nothing written to storage by our steps; routine 16.1 SSHRD boots checkpoint APFS and sync NVRAM, and iBoot writes NVRAM on every boot)

### Mac side (no phone)

1. **M0: free Mac space. DONE (owner decision, 2026-12-06).**
   - Deleted with the owner's approval: the 16.7.16 IPSWs (11.6 GB) and the unpacked 20H392 IPSW tree (13.7 GB). Both can be re-fetched from the pinned sources. The decoded donor kernels used by the display stages were kept. About 22 GB free, above the 15 GB target.
   - The 20H392 `install-media` (5.7 GB: root.dmg, both cryptex archives, media.json) and `install-patches` were **not** deleted and are still on the Mac (checked 2026-12-06). They are the no-data-loss way back to iOS 16 (reinstall 16.7.16 from the 16.1 SSHRD). Keep them until iOS 17 has booted from storage.
   - **M0b (prerequisite before the write, new):** right before the `DELETE disk1s8` prompt, confirm the 20H392 install media is still present and matches its `media.json`: `shasum -a 256` of `root.dmg`, `cryptex-system.tar.gz` and `cryptex-app.tar.gz` must equal the three `artifacts.*.sha256` values (and the sizes the `size` values). If it is missing or does not match, rebuild it first by re-fetching from the pinned sources (the unpacked tree is gone, so this means a fresh download and prepare, which needs Mac space again).
   - **Space note:** a 20H392 rebuild (IPSW download plus prepare) and the 21H461 media from M1/M2 (about 15 GB) will not fit in about 22 GB free together. So if the 20H392 media is ever missing or damaged, rebuild it **before** M1/M2, or free space first. Running the sha256 check early (before M1) as well as at M0b avoids finding this out at the last moment. Without it, the only way back to iOS 16 after the write is a DFU restore plus a full reinstall, which erases Data.
2. **M1: 21H461 OS media without `hdiutil convert`.** Range-fetch the OS member (044-75473-038.dmg) from the pinned IPSW URL. Decode UDIF/LZFSE in-process to a raw container (the media-space scripts show this). Check:
   - zip CRC and BuildManifest SHA-384 (confirm the plain-file hash equals the manifest digest for this member, as it did for the ramdisk);
   - NXSB at byte 32, container 6,169,821,184 B, volume incompat 0x8 with no 0x10 and no 0x20, fs_alloc 5,672,628,224.
3. **M2: cryptexes.** Stream-inflate SystemOS (044-75414-038, 1.32 GB to 3.30 GB) and AppOS (044-75188-038). Mount read-only and archive as today, **leaving out `dyld_shared_cache_arm64.symbols`** (about 0.6 GB). Record real sizes in the media record so `install_space_needed` is exact. Measure root `/Applications` and other trim candidates.
4. **M3: trust cache.** Add v2 support (or v2-to-v1 conversion) to trust-cache augmentation. **Status: v2 support done** (`src/plusra1n/trustcache.py`: parse/augment/merge v0/v1/v2, `merge_trustcaches`; tests in `tests/test_trustcache_v2.py`; the real 21H461 OS static/SystemOS/AppOS caches are v2 with 2477/76/30 entries and merge with no conflicts to 2583 entries, 62,016 bytes). Still to do: wire the merge into the 17 install/full-boot builder, pick the IM4P tag, and check iBoot accepts the size (T1). Then build one merged cache: OS static + SystemOS + AppOS + dropbear + every patched/added binary (A9 GPU user driver, agxshim, any patched daemon). Record its size and entry count.
5. **M4: reverse engineering against the 21H461 root image (read-only).**
   - launchd: confirm the OS launchd `__config` equals the ramdisk copy; decide how to disable mount-phase-1/2, data-protection, keybag, fsck, finish-obliteration, auearlyboot, MSUEarlyBootTask for F0 (edited `__config` + re-sign + trust cache, or stub binaries in the trust cache).
   - `launchd_cache_loader`: how it checks `/System/Library/xpc/launchd.plist`. First boot keeps the stock cache if possible.
   - libignition / cryptexd behaviour with unpacked, unpersonalized cryptexes and the Preboot compatibility links.
6. **M5: kernel work (repo changes by the owner).** Hold design: `docs/research/ios17/STORAGE_HOLD.md` (it covers the hold names below, plus the proposed H8a-e refusal holds and the H9 Effaceable write filter).
   - Add **H6** (hibernate-unlock predicate at 0x66e34c0, old-word gate `a9bd57f6 a9014ff4` -> `52800020 d65f03c0`) to `kernel_pcie_17.py`.
   - Trace the APFS attach path (0x67a5104, 0x679fc7c, 0x67a861c, 0x67bb674, 0x67b2c40, 0x66c6934, container start from 0x66cd074 and 0x66ce4b8) and prove it does not write with H6 on.
   - Trace the root-mount auth path for an unsealed, snapshot-less role-r root ("authenticated mount requested but volume is not sealed", seal-broken, root-hash). Decide whether a patch is needed.
   - Locate and add refusal holds: NVMe doFormatMedia, CreateNamespaces, firmware commit (`fw-write-done`), AppleNVMeUpdateUC, EAN creation; H7 reportWriteProtection backstop.
   - Audit every kernel waiter on resource `IONVRAM` (AppleARMBacklight already patched).
   - Holds in place today (`src/plusra1n/kernel_pcie_17.py`): H1 NVMe match, H2 baseband PCI, H3 Effaceable provider rename, H4a-d APFS container classes renamed, H5a no NVRAM controller registration, H5b NVRAM sync returns success without writing, H5c raw namespace. New: H6, H7 and the NVMe format/namespace/firmware/UpdateUC refusals.
7. **M6: build the 17 install profile and boot stage.** A 21H461 install mode (version check 17.7.11/21H461, no staged-apps step, verify-only Preboot and finalize, minimal 17 patch set), and a 17 full-boot bundle: re-hosted kernel, merged trust cache, `rd=disk1s8`, holds H2, H3, H4a-d released only with H6 on, H5a-c, H7, and the NVMe format/namespace/firmware/UpdateUC refusals (the same list as the F0 rung in section 5), plus `-v cpus=1 wdt=-1 launchd_disable_all_timeouts=1`. `debug=` keeps 0x20000 set and 0x400 clear. Never `-restore`, `nand-enable-reformat`, `nvme-*`, `burnin-size`, or `iomfb_RuntimeProperty_registerTraceEnable`. No device-identity changes in the profile.
8. **M7: mutual exclusion.** Make a 16.x `install rootfs` refuse when disk1s8 holds 17 (and the other way round) unless the owner names the swap explicitly.

### RAM-only on the phone (each boot needs the owner's OK; nothing installed or written)

9. **T1:** 17 SSHRD with the merged trust cache. Check iBoot accepts the size, exec root-image binaries from tmpfs, check platform status. Stop on any AMFI/launchd panic.
10. **P0: pre-SEP capture from the 16.1 SSHRD (new; strictly read-only; own approval).** Take the untouched baseline before the SEP test: same rules as P1 (no read-write mount of xART or Preboot, no `seputil --gigalocker-init`, no `seputil --load`; read-only mounts only). Copy to the Mac: the xART files, Preboot (SEP firmware dir, `/Cryptexes` links, kernelcache.bak), `nvram -p`, the NVRAM generation count, the volume list with sizes, and container state (feature flags, clean-unmount flag, incomplete-restore marks). Coarse, like every 16.1 SSHRD before/after check (the SSHRD boot checkpoints the container).
11. **T2 SEP (new; prerequisite before any install write):** RAM-only Secure Enclave test with the iOS 17 kernel, using the iOS 16 method (the phone's own 15.8.8 sepOS via `seputil --gigalocker-init` + `seputil --load`, against a read-write xART). Exact steps, success and failure signs, and what is captured: `docs/research/ios17/SEP_TEST_PLAN.md`. **It writes nothing to storage:** it runs on the `e1` kernel (H1: no NVMe driver, so NAND, xART, Effaceable and the NVRAM backing store are unreachable), and xART is a **copy** (taken read-only in its Boot A, which covers the xART/Preboot-sepOS/NVRAM part of P0) inside a small APFS disk image in RAM, mounted read-write there. Boot C re-checks the real xART file byte for byte and `nvram -p` from the 16.1 SSHRD. Residual, unprovable off-phone: that the 15.8.8 sepOS keeps no state outside xART (no evidence of any; worst case a DFU restore). Needs the owner's go like any RAM-only boot.
    - **No longer gates the write (owner decision (e), 2026-12-06).** Run 1 stopped before the SEP step (the RAM xART image mounts read-only only). The install goes ahead SEP-less; T2 is retried later, before F1.
12. **T3: MobileGestalt check (not a decision).** Probe DeviceClass, ProductType, main-screen-*, ArtworkTraits. Expected: the same as iOS 16 today (no identity changes; the phone reports iPhone8,2 and iOS 16 shows the normal iPhone layout, so iOS 17 should too). If iOS 17 reports or lays out differently, that is a new finding to bring to the owner; no choice is made in advance.
13. **GPU/display/HID ladder (can run in parallel with the install work):** T4 Metal render into IOSurface through IOMFB with a 10-minute 60 Hz soak; T7 DT canvas-width/height; T5 MTLCompilerService as an XPC service; T6 CARenderer offscreen; T8 button HID events. Touch (T9) stays separate and owner-gated (LDO 0x19 / Chestnut LDO2).

### Read-only on the phone, right before the write

14. **P1: baseline and backups from the 16.1 SSHRD (strictly read-only).** This is the last capture right before the write; compare its xART files with P0 to see what T2 changed.
    - Strictly read-only: **no** read-write mount of xART or Preboot, **no** `seputil --gigalocker-init`, **no** `seputil --load`. Mount only read-only.
    - Note: every 16.1 SSHRD boot checkpoints the APFS container, so this baseline (and every later before/after comparison) is coarse.
    - `inspect` the layout: s1 Plusra1nSystem (role 1), s2 Data, s3 xART, s4 Baseband, s5 Hardware, s6 Preboot, s7 Update, s8 Xystem (16.7.16, role 4).
    - Container state: feature flags, clean-unmount flag, incomplete-restore marks on every volume.
    - Real free bytes (statfs via the read-only Preboot mount) and s8's size. **Stop if free + s8 size < 12.4 GB** (or apply the trims in section 4).
    - Copy to the Mac: xART files, Preboot (SEP firmware dir, `/Cryptexes` links, kernelcache.bak), `nvram -p`, the NVRAM generation count, the volume list with sizes, and activation/lockdown pairing records.
    - Check on the day that 15.8.8 is still signed for iPhone8,2 and that Activation Lock is off or the owner has the Apple ID.
15. **E3 (after P1, own approval):** 17 ramdisk kernel with H4a-d released and **H6 on**. Expect AppleAPFSContainer with 8 volumes, a read-only mount line in dmesg, no mounts. **Stop on any checkpoint, TRIM, destroy or upgrade line.** Then boot the 16.1 SSHRD and compare container state against the P1 list (coarse, see above).
16. **E4 (after E3, own approval):** from the 17 ramdisk with H6 on, mount the existing 16.7.16 Xystem read-only; chroot dyld/launchd smoke test. This is the closest test of an unsealed root before the install.

---

## 3. The approval point

**The owner approves the storage write at exactly one prompt: the `DELETE disk1s8` token in `install rootfs`, run from the 16.1 SSHRD.**

(No earlier step writes storage; T2 SEP is RAM-only. The routine 16.1 SSHRD boots checkpoint the APFS container and sync NVRAM, and iBoot writes NVRAM on every boot, as on every boot so far.)

Before typing it, the owner sees and agrees to:
1. iOS 16.7.16 on disk1s8 will be removed; iOS 16 will no longer boot.
2. Data (disk1s2), xART, Baseband, Hardware, Preboot, Update and the GPT are not written by the install. NVRAM is not written by the install, but iBoot writes it on every boot.
3. The way back: reinstall 16.7.16 from the 16.1 SSHRD with the 20H392 install media (present on the Mac as of 2026-12-06; re-checked in M0b), or a DFU restore to 15.8.8 (erases everything).
4. The steps the write actually needs have passed: M0b, M1-M7, T1, P0, T3 run and its result recorded, P1 (backups on the Mac, space check passed), E3 and E4. The GPU/display/HID ladder and touch (T9) are **not** prerequisites for the write.
5. The owner accepts a SEP-less iOS 17 first (decision (e)): no data area, passcode, Keychain or Touch ID until the SEP works.

The later write steps (cryptex, patches) are separate approvals in the same session. Every later hold release (section 5: S3, S4, F1, F2, F3) is its own approval.

---

## 4. Write steps (16.1 SSHRD, 16 kernel; the 17 kernel never runs during the install)

| Step | What | Checks after (read-only) |
|---|---|---|
| W1 install rootfs | Delete disk1s8 (token). **Then** run the free-space check (moved after the delete). `newfs_apfs -A -D -o role=r -v Xystem` gives index 8. Upload root.dmg (6.17 GB). `apfs_invert -s 8`. | Layout is s1-s8, s8 role 4 name Xystem; `sw_vers` = 17.7.11 / 21H461; **s8 volume superblock incompat = 0x8, no 0x10**; root.dmg gone; statfs. If invert fails, stop: s8 is half-written and must be redone (16.1 SSHRD) before any 17 boot. |
| W2 install cryptex | Stream the SystemOS and AppOS archive over ssh straight into `tar -x` on /mnt8 (no archive copy on the phone), using the existing link-preserving extract; chown as today. | File counts and sizes match the media record; statfs. |
| W3 install patches (17 set) | Into /mnt8 only: merged trust cache material, dropbear on :22, /private/var on tmpfs, the F0 boot-task disables/stubs (mount-phase-1/2, data-protection, keybag, fsck, finish-obliteration stub that exits 0, auearlyboot, MSUEarlyBootTask, SepUpdateTimer), and jobs held off: accessoryupdaterd, softwareupdated, watchdogd, MSU. | Checksums against the built patch set. |
| W4 preboot (verify only) | No write. Check `/Cryptexes/{OS,App}` links and kernelcache.bak exist as the 16 install left them. | Read-only mount of Preboot. |
| W5 finalize (verify only) | No write. Install record names 21H461. | — |

Trims, safest first, if P1 shows too little space: leave out `.symbols` (done by default), stream the cryptex (done by default), drop the 2 GiB margin only with the owner's OK, then remove measured, unneeded bundles from Xystem only. **Never** trim Preboot, xART, Hardware, Baseband or Update.

---

## 5. First boots: expectations and the blocker ladder

Each rung is a separate attended boot with the owner's approval. After every rung: boot the 16.1 SSHRD and compare `nvram -p`, the NVRAM generation count (only iBoot's +1 per boot is expected), the volume list and sizes, and the container flags against P1. These comparisons are coarse, because every 16.1 SSHRD boot checkpoints the container itself.

Hold names follow `src/plusra1n/kernel_pcie_17.py` and `docs/research/ios17/STORAGE_HOLD.md` (H2, H3, H4a-d, H5a-c, H6, H7, and the NVMe format/namespace/firmware/UpdateUC refusals).

| Rung | Holds | Goal | Expected / stop conditions |
|---|---|---|---|
| **F0 console boot** | H2, H3, H4a-d released only with H6 on, H5a-c, H7, and the NVMe format/namespace/firmware/UpdateUC refusals (same list as M6) | Root disk1s8 read-only, /var tmpfs, SSH from storage. | Blockers in order: B1 trust cache/AMFI (non-platform exec panic), B2 unsealed root mount, B3 launchd cache loader, B4 libignition finding the role-1 placeholder and the cryptex links. Stop on any APFS write line in dmesg. |
| **S3 NVRAM reads** | release H5a only | IONVRAM published, real NVRAM readable; writes still dropped (H5b). | Generation count changes only by iBoot's +1. |
| **S4 writable APFS** | drop H6 | Needed for `mount -P 1` (xART rw), persistent /var, Data. Only after the rw-attach paths are traced and flags recorded. | Afterwards the 16.1 SSHRD must still mount the container read-write. If not, stop and plan a restore. |
| **F3-noSEP UI without the SEP** (owner decision (e)) | as F0 (H3 held, H5b held); H6 off only if a writable root is needed | backboardd + SpringBoard on the GPU/display stack with /var on a RAM tmpfs; Data (disk1s2) never mounted, so the iOS 16 data stays intact; data-protection/keybag boot tasks disabled. | Unknown whether the UI starts without AKS/keybag; daemons that require a keybag may crash-loop (B7). Nothing persists between boots. |
| **F1 SEP from storage** | release H3 behind an Effaceable write filter (reads of BAG1/Dkey/EMF allowed, wipe refused) | The iOS 16 method, now from storage: mount xART rw, `seputil --gigalocker-init`, `--load` the phone's 15.8.8 sepOS; check sep-booted, securitymode, an AKS keybag query. | T2 SEP (RAM-only, before the install) has already answered the biggest unknown: whether the 17 SEP drivers speak to the 15.8.8 sepOS (there is no A9 sepOS for 17). F1 repeats that on the installed system. A hang needs a force reset. If the owner chose path B after T2: SEP-less, new unprotected Data, kernel AKS stubs (loses Keychain, passcode, Touch ID, activation records). |
| **F2 full boot tasks** | as F1, H5b still on, sleep prevented | Kept iOS 16 Data volume, 16 -> 17 migration, keybag, mount -P 2, fsck. | Migration is one-way: from here iOS 16's Data cannot go back without a restore. Obliterator stays stubbed. Watch battery temperature (iPad thermal config on phone sensors). |
| **F3 UI** | as F2, watchdogd off | backboardd + SpringBoard with Metal (MTLCompilerService XPC), home screen. | No identity changes; expected normal iPhone layout as on iOS 16 (T3 checks this; a different layout is a new finding for the owner). Needs B11 GPU/display (render pipelines, canvas size). No touch yet: Home button only. Setup via SSH pre-seed or USB activation. |

Hard blockers for the home screen: B1, B2, B4, B5 (APFS rw), B6 (SEP, or the SEP-less rework), B7 (keybag/Data), B11 GPU/display. Hard with a known fix: B3, B8 (obliterator). B10 (presentation) is no longer a decision: no identity changes; it only becomes a blocker if T3/F3 shows iOS 17 does not lay out correctly. Not blocking the home screen display: touch, baseband, Wi-Fi, Bluetooth, audio, Touch ID.

Kept held for good: H2, H5c, the NVMe format/namespace/firmware/UpdateUC refusals; H5b until the 17 NVRAM image format is proven to round-trip with iBoot's. See `docs/research/ios17/STORAGE_HOLD.md` for the reasons per hold.

---

## 6. Rollback

**Primary: DFU restore.** DFU comes from the boot ROM; tethered boots never write LLB or iBoot, so Side+Home 8 s then Home 8 s always works. `idevicerestore -e` to signed 15.8.8 recreates the GPT, the APFS container with all volumes, the Effaceable lockers and NVRAM. The A9 keeps SEP anti-replay state in xART on NAND, so an erase restore resets it.

**Secondary (no data loss):** while Data is still untouched (before S4/F1/F2), boot the 16.1 SSHRD and reinstall 16.7.16 into disk1s8 with the kept 20H392 install media. As of 2026-12-06 that media is still on the Mac (5.7 GB, plus install-patches). M0b re-checks it right before the write; if it is gone or damaged, it must be re-fetched from the pinned sources and rebuilt **before** the write, otherwise this route does not exist.

**What could make rollback harder:**
- 15.8.8 no longer signed for iPhone8,2 on the day (check before every write).
- Activation Lock after a restore without the Apple ID.
- Mac without the 20H392 install media, so the no-loss way back is gone (present today; the unpacked IPSW tree and the IPSWs are already deleted, so a rebuild means a fresh download).
- 17 APFS setting container flags the 16.1 SSHRD refuses (after S4): only a restore helps.
- 16 -> 17 Data migration (F2) or a wrong Effaceable write (H3): Data lost; restore fixes the phone but not the data.
- **Beyond any restore (held in every step):** NVMe/S3E firmware commit, NAND reformat or namespace changes, writes to the firmware namespace or SysCfg, battery-gauge configuration or PMU OTP writes, physical damage from wrong charger or thermal limits.

---

## 7. Top risks

1. Phone free space is unmeasured; Data may have grown. P1 decides.
2. An interrupted `apfs_invert` leaves s8 half-restored (incompat 0x10); the 17 APFS could later delete it. Check the superblock before every 17 boot.
3. 16.1 `apfs_invert` on a 17-built image is untested (flags match 16.7.16 exactly). Fallback: mount the image read-only on the Mac and tar it in.
4. The SEP (B6) may block the UI completely; path B is a large rework. T2 SEP (RAM-only) now answers this before any write.
5. `mobile_obliterator` can wipe Data and Effaceable: stubbed until the SEP rung.
6. Sleep/wake on the re-hosted PMGR and thermalmonitord with iPad data are untested: hold sleep, watch temperature.
7. ~~The Mac has 8 GB free~~ Resolved 2026-12-06 (about 22 GB free). Remaining: keep the 20H392 install media until 17 boots from storage (M0b).

---

## 8. Open owner decisions

Decided (2026-12-06, logged in REHOST.md): Mac space (done); presentation (no device-identity changes); Secure Enclave method (iOS 16 method); RAM-only SEP test before any install.

Still open:
1. **Accept the replacement of iOS 16** at the `DELETE disk1s8` prompt (section 3). iOS 16 will no longer boot from storage after it.
2. ~~The SEP outcome choice before the write~~: decided (e), SEP-less first; the SEP comes back at F1 once T2 passes.
3. **Go for each RAM-only and read-only phone step** (T1, P0, T2 SEP, T3, the GPU/display ladder, P1, E3, E4), each its own approval. T2 SEP's exact phone steps are in SEP_TEST_PLAN.md section 5.
4. **Each later hold release** (S3, S4, F1, F2, F3), each its own approval.
5. **Dropping the 2 GiB install margin**, only if P1 shows too little space.
6. **Only if T3/F3 shows iOS 17 does not lay out like iOS 16:** how to handle that new finding (no choice is made in advance).
