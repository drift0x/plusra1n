# 77 S1: first SEP-stage storage boot (2026-12-11) — SEP not started, volume-name bug found and fixed

> **EXPERIMENTAL (iOS 17).** One ramdisk DFU (install), one storage DFU (S1). Raw logs stay local in `~/f2log/77-s1/`.
> Times are US Eastern.

## What was done (77-HANDOFF.md steps A-E)

| Step | Result |
|---|---|
| A. Hold-backs (owner) | cryptexd, DumpPanic, **com.apple.mobile.obliteration**, **com.apple.SepUpdateTimer** held back; bluetoothd runs (`b3567d3`). |
| B. Engine sync | All 755 tracked files sha256-identical to the repo; 981 tests, only the known `STORAGE_TOUCH` failure. |
| C. S1 build (Mac) | `STORAGE_SEP = 'sep'`. Kernel raw `03ca11fa…`: **`e3 H6R: 2 sites, 44 pins` on the real e3 storage kernel (first time)**. The bundle step then refused until disk1s8 had plusra1n-sep/keybag (`boot17.py` guard, by design), so the bundle checks moved after D. |
| D. Install (ramdisk DFU 6:29 AM) | Battery 100 % (on charger). `install17 check` OK before and after. Owner approved the write; `install17 patches` 6:31 AM: new launchd, 7 boot programs, sepOS `354e1723…` + `EAC0D29E….gl` `de81b1a5…` (0600 in a 0700 root folder), launchd cache with the 4 hold-backs. "SEP boot files in place (2, hashes match)". |
| D.5 Rebuild | Bundle: `sep_stage 'sep'`, `h6r: true`, no NOSEP-1, boot-args keep `aks-endpoint=0` and end with `plusra1n-sep=1`; all 9 installed cdhashes in the trust cache. |
| E. S1 boot (6:45 AM) | USB +24 s as `plusra1n-ios17`, SSH OK. Screen: the Setup **Hello** screen (as on SEP-less boots 60 and 72). |

Found while proving step E before the DFU: the kernel-log helper `sep-check` pushes (`plusra1n-dmesg`, cdhash
`93435078…`) had never been in the storage-boot trust cache. It ran over port 22 (boot-task dropbear) but sep-check uses
the launchd SSH on 2223, where test programs are pinned (same entitlements as mkbstate). Pinned in both board profiles
(`ffe060b`); trust cache 2599 entries.

Also found before the DFU: an earlier session had left the iOS 17 `root.dmg` attached read-only on the Mac, which made
`install17 patches`'s own attach fail ("Resource busy"). Detached with the owner's OK. A Mac-side dry run of the
patches build now runs before any install DFU.

## sep-check (read-only, +35 s)

```
plusra1n-sep: gates passed (boot-arg, once-marker, SEP node + xART child, /private/xarts free, Preboot unmounted,
              sep-booted No, no disk image, UUID, sepOS and gigalocker hashes)
              RAM disk disk4: 33554432 bytes, writable, under IOHDIXController, no NVMe/PCI ancestor
              REFUSED: no volume on the RAM disk. The boot goes on without the SEP; nothing was written outside RAM.
AppleSEPManager sep-booted = No; MKBGetDeviceLockState = -13 (aks-endpoint=0, no SEP)
SpringBoard, keybagd, backboardd, containermanagerd(_system), usermanagerd running; no watched service exited.
STOP-RULE ALARMS: /private/xarts: 0 mounts; disk1 checkpoint xid 3465 is above the baseline 3461
```

- **xid alarm: not caused by this boot.** The kernel at mount (+40.3 s): `disk1 reloading after unclean unmount,
  checkpoint xid 3465, superblock xid 3461`, i.e. 3465 was on disk before this boot (hibernate-lock read-only on disk1).
  It comes from this morning's ramdisk session (two `install17 check` mounts and the approved `patches` write, then the
  DFU with the container still attached). The baseline 3461 predates that write. Update the baseline after each
  approved install.
- **`/private/xarts` alarm:** a direct consequence of the refusal.

## Root cause (PROVEN): the volume-name rule refused every volume

Read-only reads on the same boot (owner OK), then a Mac reproduction:
- The volume existed during plusra1n-sep's poll: `xART@1` (AppleAPFSVolume, `disk5s1`, Writable, 33554432 bytes) under
  AppleAPFSContainer → `disk5` → AppleAPFSContainerScheme → `disk4` → IOHDIXController. Registry ids `0x44f` (disk4) to
  `0x467` (volume) are one burst, created at newfs time (+42.06 s); plusra1n-sep's log was last written about 7 s after
  its start. So not a timing problem.
- `volume_refusal` (`tools/xart/ramdisk-iokit.h`) found the slice with `strchr(bsd, 's')`, which hits the **s in
  "disk"**: `disk5s1`, `disk1s1`, `disk12s3` all returned "not a volume BSD name". The header said the rule was
  unit-tested, but no test called it; in E1 (plan 76 step 3c) these steps ran by hand, so this code had never run.
- Fix `0ad19f1`: search for the slice after the `disk` prefix; the Mac test build now checks real volume names and
  bad ones (fails on the old rule at `disk5s1`). 981 tests, only the known failure. plusra1n-sep compiles for iOS.

The fail-safe worked as designed: plusra1n-sep refused, nothing was written outside RAM, the boot went on SEP-less.

## Next (each phone step with the owner's OK)

1. DFU to the iOS 16 ramdisk, battery check, `install17 check`.
2. Typed approval, then `install17 patches` (puts the fixed plusra1n-sep on disk1s8), `install17 check`.
3. `build ios17 --replace`, bundle checks, `--plan`.
4. DFU for S1 again, `sep-check` (expect `/private/xarts` mounted on the RAM volume, `SEP/OS is alive`, the bypass line
   on `xART@<RAM disk>`). Before it, set the xid baseline to the value after step 2.

## Boot 2 (7:05 AM ET): RAM xART mounted read-write; refused at init_data_protection's message

Ramdisk DFU 7:00 AM (battery 100 %), owner-approved `install17 patches` 7:01 AM (fixed plusra1n-sep, sha `4623cac9…`
verified on disk1s8). NVMe container after the install: block 0 xid 3465, newest checkpoint **3468** (read on the
ramdisk, stable); `NVME_XID_BASELINE` set to 3468 with the owner's OK (`4431b4d`). disk1s8 stays mounted on `/mnt8` on the
ramdisk after `install17`, which is the "unclean unmount" the next storage boot reports.

sep-check (+30 s):
```
APFS volume disk5s1 on the RAM disk
/dev/disk5s1 mounted read-write on /private/xarts                      <- first read-write mount H6R allows, on the phone
gigalocker copied: …EAC0D29E….gl, 6291456 bytes, 12288 blocks, sha256 de81b1a5a21e…
init_data_protection: Gigalocker file (/private/xarts/EAC0D29E-….gl) exists
init_data_protection: Gigalocker initialization completed
init_data_protection: can't open '/private/preboot/D21E5FAD…/usr/standalone/firmware/sep-firmware.img4', errno: No such file or directory(2)
init_data_protection exit 5
REFUSED: init_data_protection did not report the expected Preboot-lookup failure; seputil --load not run.
sep-booted = No. STOP-RULE ALARMS: no "hibernate-lock mount, mount r/o" line: H6 on the NVMe container not seen
```
- **Refusal:** the static research predicted "while retrieving path for personalized data"; on the phone
  init_data_protection built the Preboot path and failed to *open* the sepOS (ENOENT, Preboot not mounted). Same
  meaning (it loaded nothing itself), different text. Fail-safe held.
- **H6 alarm:** the live kernel log at sep-check time started at +42.28 s; disk1's mount lines (about +40.3 s) had
  scrolled out, and the early capture (129 lines) missed them too. Same kernel as boot 1 (`03ca11fa…`), which logged
  the H6 line; `/` read-only. Not provable from this boot's logs, so no further phone commands; force reset.
- **Fix `0014863`:** `tools/ios17-boot/sep-init-rule.h` accepts exit 5 + both RAM gigalocker lines + either known
  Preboot failure (the ENOENT line only in its exact shape) and refuses on any other-state line; plusra1n-sep now also
  requires sep-booted = No before `--load`; it copies the kernel log to `/private/var/log/plusra1n-sep-dmesg.txt` first
  and raises `kern.msgbuf`, and sep-check reads that copy with the live log. Mac tests run the rule on the phone's
  verbatim output and 16 altered variants. 987 tests, only the known failure. New plusra1n-sep cdhash `40fef8b5…`.
- init_data_protection ran once on this boot (selector 44, gigalocker path); per plan 76, never a second run or a
  by-hand `--load` on the same boot.

Next: the same cycle (ramdisk DFU, approved `install17 patches`, re-read the xid baseline, rebuild, S1 DFU, sep-check).

## Boot 3 (8:51 AM ET): SEP UP inside the normal storage boot (S1 done)

Ramdisk DFU 8:45 AM (battery 100 %, charging), `install17 check` OK, owner-approved `install17 patches` 8:46 AM
(plusra1n-sep sha `aa501cb8…`, cdhash `40fef8b5…`, verified on disk1s8 with the engine's remote sha256), check OK.
NVMe container after the install: block 0 xid 3468, newest checkpoint **3471** (two reads a minute apart);
`NVME_XID_BASELINE` set to 3471 with the owner's OK (`c78369d`). Rebuild: only `trustcache.img4` changed (pins the new
plusra1n-sep and plusra1n-dmesg); receipt `sep_stage: 'sep'`, `h6r: true`, boot-args end `aks-endpoint=0
ApplePMGRCPUFixedFreq=912 plusra1n-sep=1`; `--plan` identical to boot 1's.

S1 boot 8:51 AM: USB +24 s, SSH OK. sep-check (8:53 AM, uptime 63 s):
```
kernel log kept: 16385 bytes in /private/var/log/plusra1n-sep-dmesg.txt; kern.msgbuf 1048576 -> set
gates passed: boot-arg, once-marker, SEP node + xART child, /private/xarts free, Preboot unmounted, sep-booted No, …
RAM disk disk4: 33554432 bytes, writable, under IOHDIXController, no NVMe/PCI ancestor
/dev/disk5s1 mounted read-write on /private/xarts
init_data_protection: … Gigalocker initialization completed
init_data_protection: can't open '/private/preboot/D21E5FAD…/sep-firmware.img4', errno: No such file or directory(2)
init_data_protection exit 5 (5 expected …)
seputil --load exit 0
sep-endpoint,sks with AppleSEPKeyStore did not appear within 30 s of the load
AppleSEPManager: "sep-booted" = Yes
Kernel: SEP/OS alive yes; gigalocker bypass [('disk5s1', '16', 'xART', 'disk5')]; AKS negotiated no; e00002d8 lines 268
APFS: hibernate-lock (read-only) on ['disk1']; checkpoint xids {'disk1': 3471, 'disk4': 1, 'disk5': 2} (NVMe baseline 3471)
STOP-RULE ALARMS: none
```
Kernel order: `+50.94 s` xART mounted on disk5s1 (parent plusra1n-sep) → `+51.15` sepOS copied in →
`+52.29 AppleSEPManager::_notifyOSActiveGated(): SEP/OS is alive` → `+52.31 apfs_rawdev_create: disk5s1 Enable bypass
mode on inode 16 on xART@disk5` → `+53.12 updateDeviceTree Success`.

- **S1 is proven:** the SEP starts inside the normal storage boot from a RAM xART, the real xART is never opened, the
  NVMe container stays hibernate-locked and its xid does not move during the boot.
- **"did not appear" is expected for S1, not a failure:** `aks-endpoint=0` keeps AppleSEPKeyStore off the SEP
  (`SEP is not booted. AKS request is not processed` / `no sks endpoint` / `e00002d8`, from +91 s), so plusra1n-sep's
  last wait (sks endpoint *with* AppleSEPKeyStore) cannot pass until S2. plusra1n-sep returns 0 there; no marker
  written.
- `ios17-test system` (+269 s): SpringBoard, backboardd, usermanagerd, containermanagerd, lsd, pkd running, no exits;
  one crash report (SiriSearchFeedback). `mobile/Containers/Data/System` still missing (lock-state wall, as before).
- The sep-check "Kernel panic/REQUIRE lines" entry is the Boot args line (`panic-wait-forever`), same on every boot.
- Screen (owner): Hello screen, as on the SEP-less boots (expected: the lock state is unchanged in S1).

Next: plan 77 step F (S2 prerequisites, Mac/read-only work first, each with the owner's OK).
