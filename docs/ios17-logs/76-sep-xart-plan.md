# 76: Secure Enclave on iOS 17: what xART has to look like, and the plan (iOS 17 EXPERIMENTAL)

Date: 2026-12-10. Mac only and read-only: nothing was built, installed or booted, and the phone was not touched. Plan
75 (kernel lock-state) is paused while this runs. Five read-only investigations (kernel, seputil and launchd, mounts,
AKS/keybag, backup), each re-checked by an independent skeptic: 97 of 107 claims reproduced, 2 refuted (corrected below),
the rest not checkable off the phone. Marks: PROVEN (read in a binary, log or file, address given), SUPPORTED, GUESS.
Addresses are k17 (`plusra1n-research/ios17/k17.raw`, stock 17.7.11 iPad kernel) unless noted.

## The answer in short

- **What the iOS 17 kernel needs** (PROVEN): before the SEP comes up, `seputil` must hand the kernel the path of the
  gigalocker file (AppleSEPUserClient selector 44). That file must be a regular, non-cloned, fully written file of at
  least 6 MiB, in 4 KiB units, on an **APFS volume mounted read-write**. The kernel opens it for writing and asks APFS
  for a raw-device "bypass", so tmpfs or HFS cannot work. There is no check on the volume role, the folder or the file
  name. Doc 65 ran `--load` with no gigalocker at all, which is why it hit the REQUIRE at line 227.
- **The existing xART file is compatible** (PROVEN): the gigalocker code is the same in the 15.8.8, 16.7.16 and 17.7.11
  kernels, and 17's seputil matches 16.7.16's for everything that touches xART. The phone's file (`EAC0D29E-….gl`)
  parses cleanly with 17's layout: 5 records, all CRC-correct. Under the 17 kernel the host UUID is the same, so 17's
  seputil looks for the same file. iOS 17 does not expect anything that iOS 16 did not create.
- **Why it cannot work on today's storage boot** (PROVEN): the H6 hold makes every APFS container read-only, including a
  RAM disk image. The NOSEP-1 devicetree rename makes seputil quit ("No SEP present"). And `/mnt7`, the folder
  `--gigalocker-init` uses, does not exist on the sealed iOS 17 system.
- **RAM-only route that should work:** a RAM disk (`hdik ram://`, no backing file) formatted APFS and holding a byte copy
  of the phone's `.gl`, mounted read-write at `/private/xarts`. On the storage boot this needs one new, small kernel
  stage that keeps H6 for the phone's NVMe storage and lets a RAM disk mount read-write (H6R below). The real xART is
  never mounted.
- **After the SEP is up, AKS needs more than the SEP** (PROVEN): with `aks-endpoint=0` removed, the first AKS request
  would wait forever for the Effaceable driver, which H3 keeps away on purpose. And stock `keybagd --init` reboots the
  phone when there is no system keybag. Both have RAM-only answers (devicetree property `no-effaceable-storage` and a
  RAM keybag step), but they are a separate phase.
- **Correction to the task's premise:** no iOS 16 system is installed any more. iOS 17.7.11 replaced iOS 16.7.16 on
  disk1s8 on 2026-12-06 (`a47e5d1`). xART still matters for iOS 16 because the **iOS 16 Data volume (disk1s2) is
  untouched**: if 16.7.16 is reinstalled from the install media still on the Mac, its keybag needs xART (and Effaceable)
  exactly as they were. The iOS 16.1 SSH ramdisk's SEP tests also use it.

## 1. What AppleSEPXART does at the doc-65 point (kernel, PROVEN)

- The panic is opcode 0 (**FETCH xART**) of `AppleSEPXART::_handle_sep_driven_msg` (0xfffffff00645a3a0). It tests the
  global `_gigalocker_state.available` (0xfffffff007b4c6c0) and panics at line 227 if it is 0. Panic caller 0x…474c58 is
  the return address in that REQUIRE stub; the only branch to it is at 0x45aaa4 (op 0).
- SEP-driven opcodes: 0 FETCH xART, 1 SAVE xART, 5 FETCH locker, 6 SAVE locker, 7 locker lookup/delete, 14 boot flags
  (reads `/chosen` `protected-data-access` and `sepfw-load-at-boot` only). Ops 2-4 and 8-13 are answered "unknown".
- `available` is set to 1 in one place only (0x45af30), after `gl_open(path)` succeeds inside `gl_initialize`.
- **Who supplies the path:** `seputil --gigalocker-init` → AppleSEPUserClient selector 44 (1024-byte struct, entitlement
  `com.apple.private.applesepmanager.allow`, DT child `xART` must exist under the SEP nub) →
  `AppleSEPManager::_setGigalockerAvailable` (0x461510). If the SEP's xART master endpoint (`xarm`) has not checked in yet,
  the kernel **only stores the path** and returns success. `gl_open` runs later, during `--load`, from `checkInMaster`
  (0x461660). If it fails there, the kernel panics with "Failed to initialize Gigalocker (likely a filesystem issue) - ret
  0x%x". So seputil printing "Gigalocker initialization completed" proves nothing. The proof is the kernel line
  `apfs_rawdev_create: … Enable bypass mode on inode N on …` after "SEP accepted IMG4", as in the iOS 16 run
  (`docs/diagnostics/h8-161-*`).
- **gl_open (0x455af8), in order:** `vnode_open(path, FWRITE|O_NOFOLLOW)` (fails on a read-only mount: line 294) → APFS
  ioctl `0x40044a37` = `apfs_rawdev_create` (APFS only; refuses clones and special mounts: line 298) → open
  `/dev/apfs-raw-device.M.m` read-write (313) → attribute checks and size a multiple of 4 KiB (322/323) → bypass set-up
  (328) → `gl_fixup_rev_init`, which rewrites only slots with a bad type, length or CRC (none in our file). There is no
  check on volume role, path or name, and no entitlement or process check in `apfs_rawdev_create`.
- **File format:** an array of 0x9000-byte slots. Slot header: type at +1 (1 USER-xART, 2 SEP-xART, 3/4 USER/SEP locker),
  uuid at +2, length at +0x12, CRC32 at +0x16, revision at +0x1a, data at +0x22. The payload is opaque to the kernel.
  All I/O goes to the raw device: reads uncached, writes `IO_SYNC` followed by a cache flush. **Nothing on this path
  touches Effaceable or NVRAM.**
- **Same in 15.8.8, 16.7.16 and 17.7.11:** constants, open flags, ioctl, slot layout, opcode table and REQUIRE set
  (17's source line numbers are +1). New in 17 only: `SEPEpoch` / `SEPApNonce` (`bncn_generate`, reads `/chosen`
  `boot-manifest-hash`) and the `XartApToSep` property on the `xars` endpoint. These are AP→SEP requests and are not stored
  in the file. **Open risk:** whether the 15.8.8 sepOS answers them. Their callers wait with no time limit for the `xars`
  service and REQUIRE success, so this could hang or panic.
- **Current storage kernel** (raw `1776fba0…`): AppleSEPManager, AppleSEPKeyStore and AppleEffaceableStorage are
  byte-identical to stock k17. In APFS, only H6 (0x66e34c0) and the two rootful sites differ.

### The existing xART file (PROVEN, re-checked by hand today)

Mac copy `plusra1n-research/ios17/2026-12-06-sep17/xart/EAC0D29E-4680-53DA-B52F-8B4BC16B9FB4.gl`: 6291456 bytes,
sha256 `de81b1a5a21eed07da54f0aa3d4f53c5758ba1ce16b91ad5f49673de2873b95d`. It has 170 slots, 5 used: slot 0 SEP locker
(rev 57), 1 USER-xART (rev 43), 3 SEP-xART (rev 61), 4 SEP locker (rev 60), 5 SEP locker (rev 32). All CRC32s are correct.
Its CRCs differ from the Nov-30 iOS 16 fetch lines, so the SEP rewrote it after Nov 30. Most likely that was the full
iOS 16.7.16 session on Dec 2 (Touch ID and passcode tests; on-phone mtime Dec 2 22:06, probably UTC). **That copy has no
phone-side hash** (`A-xart-sha256.txt`: `phone=n/a`).

## 2. What seputil and launchd do (17.7.11 vs 16.7.16, PROVEN)

- The two binaries behave the same for xART. Note: the "16.1 ramdisk" seputil in the kernel-swap ramdisk is the 17 binary
  (sha `3e0764c5`); the real 16.7.16 one is `16fbcd9d`.
- `gl_init(create)`: requires `IODeviceTree:/arm-io/sep/iop-sep-nub/xART`, otherwise it prints "xART is not supported"
  and **returns success**. The folder is `/mnt7` when `create=1` (`--gigalocker-init`) and `/private/xarts` when
  `create=0` (run as `init_data_protection`). The only partition check is `stat(dir)` being a directory. The file name is
  `<dir>/<UPPERCASE gethostuuid()>.gl`. With `create=1` and no file, **seputil creates a new empty 6 MiB locker**
  (O_CREAT|O_EXCL, preallocated). With `create=0` and no file it fails with ENOENT. An existing file must be at least 6 MiB.
- `gethostuuid()` = IOPlatformUUID = `EAC0D29E-4680-53DA-B52F-8B4BC16B9FB4` under the 17 kernel (doc-65 run; 12-06 "UUID
  MATCH"). It is the same file.
- `--load` never touches the gigalocker. In one invocation, `--gigalocker-init` runs before `--load`, and the state
  persists across separate seputil processes (the iOS 16 run used two).
- **Stock boot, the same on 17 and 16.7.16:** `mount-phase-1` = `mount -P 1`, which mounts xART **read-write** at
  `/private/xarts` from the devicetree fstab (`xart-vol`: role 0x100, rw, nosuid, nodev, nobrowse, passno 1).
  `data-protection` = `/usr/libexec/init_data_protection` (a symlink to seputil): `gl_init(0)`, then it loads the
  personalized sepOS from Preboot. It has RequireSuccess, so a failure panics launchd. `keybag` = `keybagd --init`, later.
  On our storage boot, plusra1n-earlyboot replaces `mount-phase-1`, so the fstab entry is never used.
- **Refuted claim (corrected):** selector 44 does *not* open the file when it runs before `--load`. In the iOS 16 log the
  bypass line comes only after "SEP/OS is alive". It only stores the path, as described in section 1.

## 3. Ways to give the SEP a writable gigalocker

| Option | What | Storage writes | Kernel change | Verdict |
|---|---|---|---|---|
| **R1-E1** | E1 kernel (no NVMe reachable, no H6), RAM ramdisk boot like doc 65: `hdik ram://65536` (32 MiB), APFS on it, byte copy of the `.gl`, mount **read-write on the first mount** at `/mnt7`, then `seputil --gigalocker-init --load <15.8.8 sepOS>` | none: no storage is reachable at all | none | **First step.** Answers whether the 15.8.8 sepOS stays up under 17 with xART served |
| **R1-e3 + H6R** | The same RAM disk on the storage boot, mounted at `/private/xarts`. A new named kernel stage **H6R** keeps H6 for NVMe-backed containers and lets the RAM disk mount read-write | none, if H6R is correct (see risks) | yes: H6R, hash-pinned, with tests | **Second step** (the goal: SEP under the real iOS 17 system) |
| R1c fresh locker | As above, but with a brand-new empty `.gl` instead of a copy | none | as above | Fallback only. Unknown whether the sepOS accepts an empty store outside a restore |
| R2 / K3 | tmpfs, or a kernel buffer, with `gl_open` rewritten | none | large, invasive | Rejected |
| **R3 real xART** | Mount disk1s3 read-write on iOS 17 | **yes**: the whole NVMe container becomes writable (checkpoints, space manager, omap shared with Data and disk1s8), plus SEP writes into the `.gl` that iOS 16's Data keybag relies on | drop H6 for disk1 | **Not planned.** Only with your typed "yes, write xART" after everything else, and see section 5: a file restore may not undo it |

**H6R, the proposed kernel stage (PROVEN words, design only, not built):** at nx_mount's read-only decision site
0xfffffff00679c8a4, replace `97fd1b07 360001a0 f9406788` with `f9406788 b9450109 35000189`
(`ldr x8,[x28,#0xc8]; ldr w9,[x8,#0x500]; cbnz w9,<skip>`). A device whose APFS dev struct says "removable/external"
(disk images, RAM disks) skips the forced read-only mark; internal NVMe still gets it, along with the
"hibernate-lock mount, mount r/o" line. `nx_rw_update` (0x66d3538) keeps H6 unchanged, so NVMe read-write upgrades
still fail. Review points that must be in the stage:
- It must **fail closed**: add a second, independent condition (for example a block-count ceiling: NVMe has 3906239
  blocks, the RAM disk 8192) so that an NVMe container wrongly read as "external" still stays read-only.
- Pin the inputs: dev-init stores 0x66b2f7c / 0x66b2c8c, ops slot 0x6f22fb0 → 0x66b0ac8, the "Internal" compare at
  0x66d0858 and the "Removable" read at 0x66d0d38. Refuse to build without H6.
- Tests: old words verified, exact new words, idempotent, refuses any mismatch, receipt carries the raw sha.
- UDIF images with `image-format-read-only` read as "internal" and stay read-only. So the RAM xART must be `ram://`
  (or raw), never UDIF.

**What went wrong on 12-06 (re-read):** the RAM image was already mounted **read-only** at `/mnt7`; every later read-write
mount then failed (EBUSY "unable to mount livefs as volume is mounted"), and unmounting was refused by the Sandbox
platform policy. A file-backed `hdik` image also silently falls back to write-protected if its read-write open is refused
(PROVEN in DiskImages). `ram://` has no backing file and is created writable (PROVEN), and the fix is to mount read-write
on the first and only mount. Never unmount.

**Tools present on the iOS 17 system** (PROVEN): `hdik`, `newfs_apfs`, `mount_apfs`, `seputil`; `/private/xarts` exists
as an empty directory (a valid mount point on the sealed root). On the storage boot `/mnt7` does not exist, so there the
order is: earlyboot (or an SSH test step first) mounts the RAM disk at `/private/xarts`, runs `seputil` under the name
`init_data_protection` (`gl_init(0)`, no create; its own Preboot load fails harmlessly because Preboot is not mounted),
then `seputil --load <pinned 15.8.8 sepOS>`. Both the folder rule and the no-create rule are taken straight from the
binary. For the first storage run this happens by hand over SSH on port 2223, not as a RequireSuccess boot task.

**Biggest risk on the storage boot (from the skeptic):** H7 (NVMe write-protect) is not implemented. On e3 any root
process holding `disk-device-access` (`newfs_apfs`, a `dd` helper) can write the raw NVMe nodes, below APFS, and on e3
`disk1s1…disk1s8` are the NVMe volumes, so a typed disk number can land on real storage. Rules:
- Format and fill the RAM disk only where no NVMe exists (E1), or build the APFS image on the Mac.
- On e3, a small helper resolves the RAM disk through IOKit (it must have an IOHDIX ancestor, a size of 32 MiB and no
  NVMe ancestor) and refuses anything else.
- Never type a disk number.

## 4. After the SEP is up: AKS and the lock screen (step 5 of the task)

PROVEN in k17 and keybagd 17:
- `aks-endpoint=0` makes AKS treat the SEP as not booted. Without it, `is_sep_booted` is true on this phone at once
  (`sepfw-load-at-boot=1`), so **every AKS request blocks until `sep-endpoint,sks` exists**. The SEP load must therefore
  finish in earlyboot, before launchd's daemons, or the boot hangs (the F3 deadlock again).
- AKS's Effaceable set-up waits **forever** for AppleEffaceableStorage unless `/defaults` has `no-effaceable-storage`
  (this phone's devicetree has none). With H3 that driver never appears, so AKS would hang holding a lock.
- When Effaceable is reachable, AKS rewrites the `Dkey` locker if a read says "not found", and keybagd rewrites `BAG1` on
  every system-keybag save. **Either one is a permanent loss of the iOS 16 data.** Today only H3 prevents this. H9 (the
  Effaceable write filter) is designed but not implemented.
- Stock `keybagd --init` only loads `/private/var/keybags/systembag.kb`. On this phone (no `e-apfs`) a missing bag is
  fatal: it writes NVRAM `auto-boot=false` and reboots to recovery. Only `mobile_obliterator` creates a system bag, and it
  also tells the SEP to obliterate the gigalockers. It must stay a noop forever.

Plan for that phase (each step only after the one before works, and each boot with your OK):
1. First SEP-up storage boots **keep `aks-endpoint=0`**, so AKS never talks to the SEP and only SEP + xART are tested.
2. Add a devicetree property patch `/defaults/no-effaceable-storage` (RAM-only, same style as NOSLEEP-1) and **keep H3**.
   AKS then takes its built-in "using fake key" path and keybagd saves never touch BAG1. Check first on a SEP-less boot
   (APFS logs "no-effaceable-storage is ON"; disk1s8 and Preboot must still mount read-only). Open: whether the 15.8.8
   sepOS accepts the fake-key request; its return code is logged but ignored, so watch it.
3. Remove `aks-endpoint=0` only on a boot where earlyboot loads the SEP before any AKS client.
4. A RAM system keybag, new each boot, with no passcode: a new plusra1n step, because stock `keybagd --init` cannot create
   one. This needs MobileKeyBag reverse engineering (not done yet). It is the step that should make "no passcode → unlock"
   work. **A passcode set later lives in RAM `/var` and is gone after the next reboot**, so "set a passcode and test it"
   can be tested within one boot only until `/var` persists.
5. Then plan 75's question answers itself: drop `kernel_lockstate_17` before any passcode test (with a real keybag it
   would report Unlocked while locked). Drop the HasSEP override (already inert). Drop ACM-NOWAIT last (harmless once the
   endpoint exists). NOSEP-1 comes off with the first SEP boot. Turning it off brings back SpringBoard's SEP auth model,
   so a SpringBoard/ACM hang is a stop rule.
6. Touch ID enrollment also needs the P1-hold-mesa devicetree hold released (it switches PMU rails): separate approval.

## 5. Backup (task step 2) and the way back

**What a "byte-for-byte copy of the xART volume" can be** (PROVEN on this Mac, same APFS rules):
- **A whole-volume image does not exist on APFS.** The volume node opens, but every read fails, and a volume is not a
  contiguous byte range.
- **The whole container cannot be copied either:** it is 14.9 GiB, and this Mac has **1.5 GiB free** (Data volume 100 %
  full). Restoring it would also roll back Data and the iOS 17 install.
- **The real backup is file-level:** the xART volume holds exactly one file, the `.gl`, plus metadata. The file carries
  its own check (CRC32 per slot).

**Proposed backup boot (one DFU, your OK first; battery checked first):**
1. Mac only, before the DFU: protect the Dec 6 copy (chmod 600, a manifest with sha256 and the slot table). A second copy
   on another disk would be better, but none is known.
2. DFU → iOS 16.1 SSH ramdisk (`boot ios16-sshrd`, the same boot as the 12-06 Boot A and P0/P1).
3. Guards: Darwin 22; nothing from disk1 mounted; `sep-booted = No`; `apfs.util -p` says disk1s3 = xART, disk1s6 =
   Preboot; the Plusra1n app and any other session or port forward closed.
4. `mount_apfs -o ro /dev/disk1s3 /mnt7`, and the mount line must say read-only and name `/dev/disk1s3`. Record
   `ls -laeO@iR`, `stat`, the snapshot list (`snaputil -l`), statfs, and the newest checkpoint xid.
5. Read the `.gl` three times: `cat`, `dd`, and `cat` after unmount + read-only remount (so it comes from storage, not
   cache). Hash on the Mac (the ramdisk has no sha tool; SSH protects the stream).
6. All three hashes must match each other, and every slot CRC must check out. **Expected hash = `de81b1a5…`**, because
   nothing since Dec 6 could write xART (storage boots hold APFS read-only and never load the SEP; E1 boots see no
   storage). A different hash means something unapproved wrote it: stop and report.
7. Unmount; the phone stays on the ramdisk until you decide.

This extends the existing `ios17-test sep-capture`, which already does read-only mounts, two reads, the sepOS hash and
NVRAM. It lacks the remount read, metadata, CRC check, the baseline comparison and a device check on the mount lines. I
would add that as a reviewed read-only engine action (`sep-backup`) with tests, not as hand-typed commands. Honest
label: **no file-content writes**. The 16.x kernel still attaches the container and may touch its checkpoint area, as
every ramdisk boot has.

**Restore path (needs your typed "yes, write xART"; only if the real xART ever changes):**
1. From the iOS 16.1 SSH ramdisk with `sep-booted = No` and seputil never run, stage the backup in a RAM tmpfs and check
   its hash.
2. Pull the *current* `.gl` to the Mac first.
3. Mount xART read-write and overwrite in place with `dd conv=notrunc`, which keeps inode 16, owner and mode.
4. `sync`, remount read-only, re-hash.

That is itself an APFS write: the container transaction moves on, and only the file's contents go back. **The catch:**
nobody can prove off the phone that the SEP accepts an older `.gl` after it has moved its state forward. The repo has
only *inferred* that the A9 keeps no anti-replay counter outside xART. If it does, restoring bytes would not restore
access to the iOS 16 Data keybag. The last resort is a DFU erase restore to 15.8.8, which loses Data and is against your
"no restore" rule, so it is your call only. Effaceable (BAG1, Dkey, EMF) is not covered by any backup we can take; it
is protected only by H3.

**Therefore the plan never lets iOS 17 write the real xART.** iOS 17 always gets its own RAM copy made from the backup.
Each boot starts again from the same copy, and the real disk1s3 file stays exactly as iOS 16 left it. Residual risk, the
same one accepted for doc 65: if the 15.8.8 sepOS kept a hidden counter anywhere, simply running it could matter. There
is no evidence of one. The iOS 16 SEP-up runs logged only "Fetched" lines, and no Effaceable activity.

### Backup result (2026-12-10, about 11:07 PM ET; owner-approved DFU)

The phone was already in DFU, so the battery could not be read before the boot. It was read first thing on the ramdisk:
100 %, charging. Then:
- Boot: plain iOS 16.1 SSH ramdisk (`output/targets/n66ap-20B82/ios16-sshrd`, unchanged since Dec 1; Darwin 22.1.0).
  `sep-booted = No`, nothing from disk1 mounted before or after.
- `ios17-test sep-backup` (commit `f22e29f`): `EAC0D29E-4680-53DA-B52F-8B4BC16B9FB4.gl`, 6291456 bytes, inode 16,
  0600 root:wheel, mtime Dec 2 22:06, no snapshots. Read three times (cat, dd, cat after a read-only remount): all equal,
  **sha256 `de81b1a5…` = the Dec 6 copy**, all 5 slot CRCs good. So xART is exactly as iOS 16 left it.
- Container xids before and after the backup: block 0 3458, newest checkpoint 3461, unchanged. For comparison, Dec 6 P0
  had 3263; the install and the ramdisk attaches since then account for the difference.
- Copies (local only, mode 600): `work/targets/n66ap-20B82/ios17-tests/sep/backup-20261210-230710-*` and
  `plusra1n-research/ios17/2026-12-10-xart-backup/`, plus the Dec 6 copies. `xart-baseline.json` records the hash every
  later backup is compared with.

## 6. Stop rules (any one → no further command, force reset, report)

Before any boot:
- Battery under 40 % → tell you and wait. The iOS 17 boot does not charge.
- The bundle devicetree still has NOSEP-1, or lacks `arm-io/sep/iop-sep-nub/xART`.
- The RAM `.gl` copy is not a plain byte copy: sha must be `de81b1a5…`, size 0x600000, blocks equal to size/512, no
  compression flag.
- On storage boots: the kernel stage record lacks H6 or H3; or (later) `aks-endpoint=0` was removed without
  `no-effaceable-storage` in the live `/defaults`.

During the boot:
- **The real xART (disk1s3) appears in `mount`, even read-only**, in any SEP boot.
- The bypass line `apfs_rawdev_create … Enable bypass mode …` names anything other than the RAM disk found via IOKit.
- NVMe containers: the "disk0s1/disk1 hibernate-lock mount, mount r/o" lines are missing; any NVMe dev_init says
  "external"; the checkpoint xid (3456 on every storage boot so far) is higher than before, on that boot or the next one;
  any checkpoint, TRIM, reaper, "destroy" or read-write mount line for disk1.
- The RAM disk is not `Writable = Yes / write-protected = No` in ioreg, or it gets a "hibernate-lock … r/o" line (H6R not
  in effect).
- Any `System Policy … deny` naming `/private/xarts`, `/dev/disk*`, mount, unmount or seputil.
- Panics or REQUIREs: line 227, "Failed to initialize Gigalocker" (decode the errno first: 0x1e read-only mount, 0x19 not
  APFS, 0x10 clone or busy, 0x16 size or type), `AppleSEPManagerARM.cpp` 3600/3607/3622/3786, `commitEpochs`,
  `bncn_generate`. Also a hang with no SEP progress for 60 s.
- seputil options other than `--gigalocker-init` (once per boot) and `--load <pinned image>`. In particular never
  `--gigalocker-shutdown`, `--xart_os_uuid`, `--erase`, `--art clear/--art-set`, `--kill-nonce`, `--new-nonce`,
  `--new-rom-nonce`, `--restore`. Never a second `--gigalocker-init` with another path (it leaves a dead context and
  panics later). Never unmount or detach the RAM xART while the SEP is up.
- Effaceable or keybag: any `[effaceable:` line, "D-key effaceable locker does not exist", "Initialize effacable d_key",
  "wipe effaceable", "effacement notification", "FATAL KEYBAG ERROR", "REBOOTING INTO RECOVERY MODE", "Saving SystemBag
  … EFFACEABLE ROLL", `storeBlastableBytes`/`effaceBlastableBytes`, anything from mobile_obliterator, `oblit-inprogress`.
  **Correction (2026-12-11, plan 77 section 6):** "Saving SystemBag with EFFACEABLE ROLL" is printed *before* the
  `no-effaceable-storage` gate, so it also appears on a correct run and is not a stop line.
- "Saving …-xART" lines are expected on a RAM copy and are a stop if the `.gl` in use is anything else.
- SpringBoard/ACM hang after NOSEP-1 comes off.

## 7. Order of work and what needs you

| # | Step | Phone | Your approval |
|---|---|---|---|
| 1 | This plan | no | — |
| 2a | Protect the Dec 6 copy, manifest; write and test the read-only `sep-backup` action | no | — |
| 2b | Backup boot (iOS 16.1 SSH ramdisk, read-only) | 1 DFU | DFU; battery check |
| 3a | R1-E1 code: RAM-xART mode for the handshake test (ram://, APFS, byte copy, first mount rw, gigalocker-init + load), tests | no | — |
| 3b | E1 kernel-swap bundle with NOSEP-1 off for that build only (as doc 65) | no | admin password |
| 3c | R1-E1 boot: does the SEP stay up with xART served? | 1 DFU | DFU, `LOAD SEP` |
| 3d | H6R kernel stage (fail-closed, hash-pinned, tests) + guarded RAM-disk helper + storage bundle variant (NOSEP-1 off, `aks-endpoint=0` kept) | no | — |
| 3e | Storage boot with SEP + RAM xART, steps by hand over SSH 2223 | 1 DFU | DFU |
| 5 | `no-effaceable-storage`, RAM keybag step, remove `aks-endpoint=0`, then lock screen, passcode and Touch ID, one at a time | several | each step |

No step writes xART, Preboot or disk1s8. If R1 fails on the phone (the sepOS rejects the served xART, or SEPEpoch/ApNonce
are not answered), the plan stops at the findings and comes back to you. It does not escalate to the real xART.

## 8. Overnight 2026-12-10/11 (Mac only, owner-approved; no phone, no DFU)

**3a/3b done.** `ios17-test sep-ram` (commits `5e30325`, `8d50bb9`) and the E1 bundle for it: kernel raw
`70dde81a7d25…` (as expected), devicetree P1 holds + NOSLEEP-1 and **no NOSEP-1** (as doc 65). NOSEP-1 was off in the
working copy for that build only and is back on (profile = git). The bundle is built and not booted. Do not rebuild the
`n66ap-21H461` kernel or the kernel-swap bundle before 3c, or `sep-ram` refuses to run.

**Independent pre-flight review of `sep-ram`** (three lenses, each finding re-checked by a separate skeptic against the
real 17.7.11 ramdisk binaries and k17). No blocker: no command can reach anything but the RAM disk and tmpfs. Confirmed
on the binaries: `hdik` takes `ram://` (KDIRAMBackingStore, size = sectors × 512); `newfs_apfs` formats a whole disk;
the media sits under IOHDIXController; payload `stat` is BSD stat; seputil uses an existing `/mnt7/<UUID>.gl` as-is
(size ≥ 6 MiB, no truncate), then selector 44; `apfs_rawdev_create` refuses only snapshots and clones, with no check on
media type or role; E1 has no H6. Six real issues were fixed in `8d50bb9`:
- every run ended with a false storage ALARM (its own `newfs` note was scanned as kernel log);
- the bypass line was never checked: verdict `xart-served` now needs `apfs_rawdev_create … Enable bypass mode … on
  xART@` naming the RAM volume, a bypass on anything else is a stop, and SSH lost after the load without it is
  `lost-after-load` (with the errno table), never GO;
- section 6 stop lines are watched live (on kernel lines newer than a pre-SEP baseline);
- the command guard now refuses `>|`, `>&file`, `xxd`, `tar`, `gzip`, `sed -i`, `img4`, … and `apfs.util` other than `-p`;
- the three RAM-disk checks keep separate log files.

**3d, part 1 done:** `tools/xart/plusra1n-ramdisk` (commit `2d0c9a2`), the guarded RAM-disk helper for the storage
boot. It never takes a disk number. It finds the one whole, writable IOMedia of the exact size with an IOHDIXController
ancestor and no PCI/NVMe ancestor, checks the opened raw node's `st_rdev` against that media's BSD major/minor and
re-runs every check before writing, then reads back. Its unit test caught a real bug before commit (the whole-disk name
check rejected every disk). On the Mac, `resolve` refuses every real disk, as it should.

**3d, part 2 (H6R kernel stage): not done.** The research agent for it was stopped by Anthropic's real-time cyber
safeguards, so this work is paused and goes back to the owner. H6R, as designed in section 3, is unchanged and
unbuilt. E1 (`sep-ram`) does not need it.

**Phase 5 research: how a system keybag is created** (MobileKeyBag / keybagd / restored / mobile_obliterator 17.7.11,
static reading; a skeptic confirmed 10 of 12 claims, and corrected the other 2 below):
- `keybagd --init` never creates a system bag. A missing or unloadable `systembag.kb` is fatal (NVRAM `auto-boot=false`,
  reboot to recovery) unless the device uses ephemeral storage. So stock keybagd must not run on a SEP boot before a
  bag exists.
- The restore ramdisk's model is one call: `MKBKeyBagCreateSystem(NULL secret = no passcode, base dir)`. That creates
  the bag in AKS (`aks_create_bag`), makes it the system bag (`aks_set_system`), and writes
  `<dir>/keybags/systembag.kb` (tag `BAG1`). It refuses if a bag file already exists. `mobile_obliterator` uses the same
  call, but its obliteration (SEP gigalocker obliterate, class-D key, volume keys) is in separate functions. A plusra1n
  RAM step would copy only the one create call, never anything else from those binaries.
- The userland Effaceable write in the save path is skipped for a non-xART bag, and is also gated by the `/defaults`
  key **`no-effaceable-storage`** (string proven). That confirms the property name planned in section 4.
  **Correction (2026-12-11, plan 77 section 4.4): the first half is wrong.** Without the property, a non-xART save
  *writes* a new key to Effaceable (`storeBlastableBytes('BAG1')`) and an xART-based save *erases* BAG1
  (`effaceBlastableBytes('BAG1')`), in MobileKeyBag and in keybagd's own copy. `no-effaceable-storage` (presence only)
  is the only userland gate, plus H3 in the kernel. Never drop it thinking a BAG1 bag is safe.
- Corrections from the skeptic: "the bag is BAG1/non-xART on this phone" is **supported, not proven** (it is decided at
  run time on the phone). The decisive risk is in the **kernel**: whether `aks_create_bag` / `aks_set_system` make the
  kernel AKS rewrite the BAG1/Dkey locker. That is not cleared by the userland reading. Keep H3 and
  `no-effaceable-storage`, and do not run any create step until the kernel side is read and you approve it.

## 9. Step 3c result (2026-12-11, about 4:51 AM ET; owner-approved DFU, E1 boot): SEP UP, xART SERVED FROM RAM

One E1 boot (kernel raw `70dde81a7d25…`, iOS 17.7.11 ramdisk, no storage reachable; battery 100% on the charger before
and after). The owner told Claude in the chat to type `BOOT IOS16 RAMDISK` and `LOAD SEP` for this run.

- First `sep-ram` (4:40 AM ET) built the RAM xART and stopped before the SEP: its copy check wanted exactly 12288 blocks,
  and APFS on the RAM disk gave the 6 MiB copy 13248 after sync (same sha `de81b1a5…`, size, inode 16, uid 0, not
  compressed). Fixed in `14123e5` (at least the full size allocated, count recorded) with `--reuse-ram-xart`: the same
  boot, no write, the RAM xART re-proven, then on to `LOAD SEP`.
- Second run (`ram-20261211-045059`), verdict **xart-served**:
  - `seputil --gigalocker-init`: "Gigalocker file (/mnt7/EAC0D29E-….gl) exists … initialization completed".
  - Kernel: `SEP accepted Tz0` → `SEP accepted IMG4` → `SEP/OS is alive`.
  - **`apfs_rawdev_create:704: disk1s1 Enable bypass mode on inode 16 on xART@disk1 as 2.0, tidemark 1820`**: the
    kernel opened the gigalocker on the RAM volume (disk1s1 is the RAM disk; nothing else existed).
  - AppleSEPXART: `Fetched SEP-xART` (CRC 0xc991), `Fetched USER-xART` (0x46dd), `Fetched SEP-xART Locker` (0xdbe6),
    replies to the xART app. The 15.8.8 sepOS reads this phone's own xART under iOS 17.
  - `AppleSEPKeyStore`: IPC negotiated v2, PRNG re-seeded. SEP endpoints 8, 10, 18 enabled. `IOSEPBiometricService`
    started and powered on.
  - `sep-booted = Yes` for the whole 120 s watch. SSH kept. No section 6 alarm, no `e00002d8`, no Effaceable, no
    obliteration line. `AppleSEPManager: Didn't find oblit-inprogress in NVRAM`.
  - Expected on a ramdisk with no keybag or user: AppleCredentialManager cmd 25 returns acmErr -3 (`e00002c9`),
    "multiuser config not available yet", "Failed to detect EDU mode"; `AppleBiometricServices::message` `e00002c7`.
  - The gigalocker cannot be read back while the kernel serves it (bypass mode): the final pull failed. That is now
    recorded as "unreadable while served", not a failed run.
- This answers the open question "does the 15.8.8 sepOS answer 17's AP→SEP requests": yes, it boots and serves xART.
- Next (each needs the owner's OK): the storage-boot variant needs a writable RAM xART there, so H6R or another way
  (paused, section 8); then phase 5 (keybag), after the kernel AKS Effaceable side is read.

## Open questions

- Does the 15.8.8 sepOS answer 17's new AP→SEP requests (SEPEpoch, SEPApNonce/bncn)? **Yes: R1-E1, section 9.**
- Does the sepOS accept AKS's "fake key" request (`no-effaceable-storage`)? Answered in phase 5.
- Is a passcode set in the iOS 16 Data keybag? The docs say a passcode persisted on 16.x; the task says the phone has
  none. **Please confirm.** It does not change the RAM-only plan, but it matters for any future iOS 16 reinstall.
- Is the iOS 16 system keybag BAG1-wrapped or xART-based (`KBisxARTBasedKeyBag`)? Treat both as critical.
- Does the E1 kernel-swap ramdisk have `newfs_apfs`? If not, the APFS image is built on the Mac and copied into the RAM
  disk on E1.
- How MobileKeyBag creates a system bag (needed for step 4 of section 4).
