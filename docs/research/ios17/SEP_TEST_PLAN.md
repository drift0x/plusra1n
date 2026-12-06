# iOS 17 Secure Enclave test plan (RAM-only, plan only)

Status: **plan only, nothing run.** Written 2026-12-06 off the phone. Every phone step below waits for the owner's go.
Target: the re-hosted iPad 17.7.11 (`21H461`) kernel on the iPhone 6s Plus (N66AP), booted from the Mac as before.

## 1. Purpose and owner decisions

Question: does the phone's own 15.8.8 sepOS start and stay up under the iOS 17 kernel, the same way it does under
iOS 16? If yes, the iOS 16 method can be used for the install later. If no, we learn where it breaks (anti-replay,
keystore protocol, a new iOS 17 message) before anything is installed.

Owner decisions this plan follows (REHOST.md, "iOS 17 install: owner decisions and status (2026-12-06)"):
- (a) No device-identity changes. Nothing in this test touches identity.
- (b) Secure Enclave via the iOS 16 method: the phone's own 15.8.8 sepOS, `seputil --gigalocker-init`, then
  `seputil --load`, with the xART files on a writable volume.
- (c) The first SEP test with the iOS 17 kernel is **RAM-only**: nothing is written to the phone's storage.

### The conflict and how this plan resolves it

On iOS 16 the SEP only stays up when the xART volume is **writable** (docs/sep-research.md section 7): with xART
read-only, the kernel cannot open the gigalocker file for writing (gigalocker.cpp line 294), the SEP fails its first
anti-replay step (MANIFEST) and AppleSEPManager panics. Decision (c) forbids writing xART on storage.

**Design chosen: a RAM copy of xART on an APFS disk image, on a kernel that cannot reach the storage at all.**
1. Boot A (iOS 16.1 SSH ramdisk, read-only): copy the xART files to the Mac.
2. Mac: put the copy into a small APFS disk image.
3. Boot B (iOS 17 kernel, E1 build: the NVMe driver is held, so no storage is visible): copy the image into RAM
   (tmpfs), attach it with `hdik`, mount it read-write on `/mnt7`, then `--gigalocker-init` and `--load`.
   Every write the SEP asks for lands in that RAM image and is gone at the next reset.
4. Boot C (iOS 16.1 SSH ramdisk, read-only): check that xART and NVRAM on the phone are unchanged.

Why not a plain tmpfs at `/mnt7`: **verified in the iOS 17 kernel (k17.raw, AppleSEPManager `gl_open`)** that the
gigalocker needs APFS. In order, it (1) opens the file with FWRITE|O_NOFOLLOW (line 294 on failure), (2) asks the file system
for its raw device with an APFS ioctl, `VNOP_IOCTL(vp, 0x40044a37)` (line 298 on failure), (3) opens
`/dev/apfs-raw-device.<major>.<minor>` read-write (line 313), and (4) checks the file attributes and that the size is
4 KiB-aligned (lines 322, 323), then sets up the bypass (line 328). A tmpfs fails at step 2. The iOS 16 log shows the same
thing ("apfs_rawdev_create: disk1s3 Enable bypass mode on inode 16 on xART"). So we need a RAM-backed APFS volume, not tmpfs.

Why not the ramdisk root: the kernel-swap bundle's ramdisk is rebuilt as an **HFS+** image (`build_ramdisk` in
src/plusra1n/sshrd.py, `hdiutil create -fs HFS+`, shrunk to minimum size), so it is not APFS and has no free space.

Why the E1 kernel and not a later one: in E2 and in every later build (GPU, display), holds **H4a-d** rename the APFS
container classes. Then no APFS container can attach at all, the RAM image included. E1 leaves APFS alone and holds
**H1** (the NVMe controller cannot attach). So the internal storage, Effaceable, xART, the NVRAM backing store and the
panic-log area are all out of reach. This is the strongest storage isolation we have, and the E1 boot already passed
(REHOST.md "E1 PASSED", 2026-12-04, 10-minute watch, no storage objects).

## 2. Safety argument: can a RAM-only SEP run put the phone's anti-replay state out of step?

The worry: the SEP advances an anti-replay counter during the test. The RAM copy moves forward, the on-storage xART does not,
and the next iOS 16 boot's SEP rejects the older on-storage state. That would lose Keychain/Data access until a restore.

**Verified (read in code, binaries or logs):**
- On this phone the gigalocker is one file, `/mnt7/<host-uuid>.gl` (6 MiB). The iOS 17 seputil
  (`/usr/libexec/seputil` in the 17.7.11 restore ramdisk) builds the path as `<dir>/<gethostuuid()>.gl`. `<dir>` is
  `/mnt7` for `--gigalocker-init` (and `/private/xarts` otherwise). The iOS 16 run used `/mnt7/<host-uuid>.gl`
  (docs/diagnostics/h8-161-sep-load-xart-rw-20261130.log). The kernel gets the absolute path from seputil
  (`AppleSEPManager::_setGigalockerAvailable(const char *)`) and opens that path. It does not look up the xART volume by itself.
- The phone does **not** use NVRAM anti-replay (ART). The NVRAM dumps from stock 15.8.8 and 16.x
  (docs/diagnostics/h2-nvram-stock-15.8.8-20261130.txt and plusra1n-research O6 `nvram-16.txt`) have no
  `com.apple.System.sep.art` variable, which is the key AppleSEPARTService writes (k17 string at 0xfffffff005614a8d).
  The 15.8.8 seputil reported "Cannot perform boot check on non-ART platform" (PORTING_NOTES, 2026-11-30 session 4).
- NVRAM has no `oblit-inprogress` (it has `oblit-begins` / `obliteration` from the 15.8.8 restore), so the SEP manager
  should log "Didn't find oblit-inprogress in NVRAM", as on iOS 16.
- In both iOS 16 runs where the SEP came up (15.8.8 and 16.1 kernels, xART read-write), the kernel logged only
  **"Fetched …"** xART lines and **no "Saving … xART"** lines, and the SEP-xART Locker CRC was the same in both runs
  (docs/diagnostics/h8-*). So during a bare load plus about 2 minutes idle, the SEP read its lockers and did not rewrite them.
- Under the E1 kernel no NVMe driver attaches (H1). That leaves no path from the kernel or the SEP to NAND, the Effaceable area,
  the on-storage xART or the NVRAM backing store. IODTNVRAM has no controller, so NVRAM changes stay in RAM. The E1/E2 runs
  showed only iBoot's own +1 NVRAM generation per boot (REHOST.md "E2 PASSED").
- The iOS 17 `_ensure_nvram_writable()` (0xfffffff006464168) waits for the `IONVRAM` resource with no timeout. Its only
  caller (0xfffffff006464328) then sets `com.apple.System.sep.art` and forces an NVRAM sync. On E1 IONVRAM is never
  published, so if this path ran it would hang, not write. On this non-ART platform it is not expected to run.

**Inferred, not proven here:**
- The A9 SEP has no persistent memory of its own. Public Apple documentation puts the Secure Storage Component on A12/S4 and
  later, but this repo has not checked that. If that holds, the SEP's anti-replay anchor can only be in storage the AP
  provides (xART, Effaceable, NVRAM), and E1 reaches none of them. Then whatever the SEP does in the RAM copy disappears at
  reset. The next iOS 16 boot sees exactly the state it left, which agrees with itself.
- A forced reset also resets the SEP, and the next `seputil --load` boots it fresh from the sepOS image. Nothing from the
  test's TZ0 memory is trusted again.

**Not provable off-phone:** that the 15.8.8 sepOS keeps no hidden persistent counter. If it did (we know of no such
storage on A9), the worst case is that iOS 16's SEP rejects the on-storage xART after the test. Recovery would then be a
DFU restore (Data lost).

**Conservative order (built into the steps):**
1. Boot A copies xART read-only and records hashes. It doubles as part of the install plan's P1 backup.
2. Boot B phase B0 checks everything **without** loading the SEP: storage invisible, image mounted read-write, host UUID
   matches the file name, hashes match. There is a go/no-go stop before `--load`.
3. A load without the anti-replay exchange is **not possible**: AppleSEPARTStorage::handle_first_connected sends MANIFEST
   automatically as soon as the SEP's ART endpoint connects (docs/sep-research.md static RE; the same function and strings
   are in k17). The RAM image is what makes the exchange storage-free.
4. Boot C proves byte-level that the on-storage `.gl` file and `nvram -p` did not change.
5. Optional Boot D (owner's choice): a normal iOS 16 boot to confirm the SEP and passcode still work. That boot writes xART
   like every iOS 16 boot does. It is a routine boot, not part of the RAM-only test.
6. A real xART write by the iOS 17 kernel stays a **separate, typed-approval step** (install plan rung F1, with P1 backups).
   It is not part of this test.

## 3. Build choices

| Item | Choice | Why |
|---|---|---|
| Kernel | E1: `ios17-kernel --trailer monitor16 --fb-ladder --userland 17 --pmu --sn2400 --charging --pcie e1`, expected raw **6d3a52ce…** | Booted and passed 2026-12-04. The NVMe controller is held (H1), baseband held (H2), APFS live for the RAM image. PMU, charger and gauge are the P5-proven set, so nothing new runs on the power side. |
| Ramdisk / userland | iOS 17.7.11 restore ramdisk + SSH payload (the kernel-swap bundle with `--userland 17`) | It has iOS 17's own `seputil` (Apple ad-hoc binary in the ramdisk's static trust cache, entitlements `com.apple.private.applesepmanager.allow` and `iokit-user-client-class AppleSEPUserClient`), plus `hdik`, `mount_apfs`, `mount_tmpfs` and `apfs.util`. No new trust-cache entries are needed, so this test does **not** depend on trust-cache v2. The iOS 16 seputil is not used. |
| Disk-image support | Kernel DiskImages kexts (`com.apple.driver.DiskImages`, `.FileBackingStore`, `.ReadWriteDiskImage`, `.UDIFDiskImage`, `.RAMBackingStore`) and `hdik` (IOHDIXController, `-nomount`) | Verified present in k17.raw and the ramdisk. Not yet run on the phone; phase B0 probes it. |
| sepOS | The phone's own Preboot `sep-firmware.img4`, read out read-only in Boot A (step 7) and checked against the capture (`work/targets/n66ap-20H392/state.json`, `stages.capture.sep`, `sep_hashes.sha256` 354e1723…), pushed to `/mnt9/sep.img4` (tmpfs) | Preboot cannot be mounted on E1 (no storage). Same bytes that tools/research/h1_sep_load.sh loaded from `/mnt6/<preboot_hash>/usr/standalone/firmware/sep-firmware.img4` on iOS 16. **Not** the bundle's `sep.img4`: the n66ap-20B82 bundles' iBoot-sent copy is a different file (sha256 93982df5…, checked on the Mac 2026-12-06) and is not used for `--load`. |
| rsepfirmware | Sent, unchanged (the kernel-swap bundle sends `sep.img4` + `rsepfirmware`, like the 16.1 SSHRD) | H1 (sep-research.md section 6) showed it makes no difference. The proven 16.1 run also sent it. One variable only: the kernel. |
| Mesa / Touch ID | Held in this bundle | Not part of this test. AppleMesaSEPDriver is not expected. |

## 4. Prerequisites (off-phone)

Run these in the runtime checkout `~/plusra1n` unless stated. `R=~/Developer/plusra1n-research/ios17`, and
`C=$R/<date>-sep17` is the capture folder (private research folder, never committed: it will hold device data).

1. **Kernel (exists):**
   `./run.sh --target n66ap-21H461 ios17-kernel --trailer monitor16 --fb-ladder --userland 17 --pmu --sn2400 --charging --pcie e1`
   Check the printed raw hash = `6d3a52ce…`. If it differs, stop and find out why before any boot. This replaces the
   current kernel stage (the display kernels are rebuilt later from their own flags).
2. **Bundle (exists):** `./run.sh --target n66ap-20B82 build ios16-sshrd --kernel-from n66ap-21H461 --replace`
   (macOS asks for an admin password for the root-owned ramdisk). Receipt: `kernel_raw_sha256` 6d3a52ce…, `userland` 17.
3. **Dry run (exists, no USB):** `./run.sh --target n66ap-20B82 boot ios16-sshrd --kernel-from n66ap-21H461 --plan`.
   Expect the usual list: iBSS, iBEC, ramdisk, devicetree, sep.img4 + rsepfirmware, trustcache, kernelcache + bootx.
4. **SSH helpers (exist):** iOS 17: `SSH17=$R/2026-12-04-usb-ssh/ssh17.sh` (iproxy 2299 → 22, password alpine).
   iOS 16.1 SSHRD (port 2222, as in tools/research/h1_sep_load.sh):
   ```sh
   ssh16() { SSHPASS=alpine ~/plusra1n/Darwin/sshpass -e ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
     -o LogLevel=ERROR -o ConnectTimeout=8 -o ServerAliveInterval=5 -o ServerAliveCountMax=3 -p 2222 root@127.0.0.1 \
     "export PATH=/usr/bin:/bin:/usr/sbin:/sbin; $1"; }
   pgrep -qf "iproxy 2222 22" || { iproxy 2222 22 >/dev/null 2>&1 & sleep 2; }
   ```
5. **Captured SEP path and hash (exists):**
   `python3 -I -c "import json;s=json.load(open('work/targets/n66ap-20H392/state.json'))['stages']['capture'];print(s['sep']);print(s['sep_hashes']['sha256']);print(s['preboot_hash'])"`
   The capture lives under the n66ap-20H392 target (the n66ap-20B82 state has only `at` and `ticket`). `sep_hashes` is a
   dict (md5, sha1, sha256); the sha256 is the one used below (354e1723…). Keep the printed path out of the notes (it
   contains the ECID).
6. **RAM xART image (to build, after Boot A, Mac only).** The command form was checked on this Mac with a dummy file:
   it gives a raw APFS container at byte 0, like Apple's own iOS 17 ramdisk.
   ```sh
   mkdir -p $C/xart-src && cp $C/xart/<host-uuid>.gl $C/xart-src/
   hdiutil create -size 32m -fs APFS -volname xART -layout NONE -format UDRW -srcfolder $C/xart-src $C/xart-ram.dmg
   hdiutil attach -readonly -nobrowse -mountpoint $C/mnt $C/xart-ram.dmg && cmp $C/xart/<host-uuid>.gl $C/mnt/<host-uuid>.gl && hdiutil detach $C/mnt
   shasum -a 256 $C/xart-ram.dmg > $C/xart-ram.sha256
   ```
   Fallback if B0 shows the kernel refuses this volume (line 298): rebuild with an xART-role volume
   (`diskutil apfs addVolume <container> APFS xART -role X`). Not tried yet.
7. **Battery helper (optional, exists):** `plusra1n-battery` built and signed as in REHOST.md "P5 S1"; step 16 copies it
   to `/mnt1` (tmpfs). Without it, use the owner's touch checks. Set `BATT=<path to the signed plusra1n-battery>` on the Mac.
8. **Capture folder:** `mkdir -p $C/xart` before Boot A.

## 5. Phone steps (each boot needs the owner's go)

What writes what: **Boot B cannot reach storage** (E1, H1). Boots A and C are the usual 16.1 SSH ramdisk boots, which
make their normal NVRAM sync and APFS container checkpoint, as in O6/E2; xART is only ever mounted read-only there.
Boot D is a normal iOS 16 boot (writes xART and Data as always) and is a **separate go**, not part of this test.

DFU entry (docs/STATUS.md): from normal iOS, Side+Home 8 s then Home 8 s; from Recovery, 10 s then 15 s.
Force reset: hold Side+Home until the screen goes off (about 10 s), then do the DFU entry for the next boot.

### Boot A: iOS 16.1 SSH ramdisk, read-only copy of xART (about 10 minutes)

1. Put the phone in DFU mode.
2. `cd ~/plusra1n && ./run.sh --target n66ap-20B82 boot ios16-sshrd`, then type `BOOT IOS16 RAMDISK`. Waits for SSH.
3. `ssh16 'for s in 3 6; do /System/Library/Filesystems/apfs.fs/apfs.util -p /dev/disk1s$s; echo; done'`
   Must print `xART` then `Preboot`. Anything else: stop, do not mount.
4. `ssh16 'mkdir -p /mnt6 /mnt7; mount_apfs -o ro /dev/disk1s3 /mnt7; mount_apfs -o ro /dev/disk1s6 /mnt6; mount | grep -E "/mnt[67]"' | tee $C/A-mount.txt`
   Both lines must say `read-only`. If either does not, stop and force reset.
5. `ssh16 'ls -laR /mnt7; ls -lan /mnt7; ls -lO /mnt7' | tee $C/A-xart-ls.txt` (expect one `<host-uuid>.gl` of 6291456 bytes;
   record any other files, and the owner uid/gid, mode and file flags of the `.gl`; step 19 copies them).
6. Copy each file in `/mnt7` twice and compare (`$C/xart` exists from prerequisite 8):
   `ssh16 'cat /mnt7/<host-uuid>.gl' > $C/xart/<host-uuid>.gl; ssh16 'cat /mnt7/<host-uuid>.gl' | shasum -a 256; shasum -a 256 $C/xart/<host-uuid>.gl | tee $C/A-xart-sha256.txt`
   The two hashes must match and the size must be 6291456. Copy any other files the same way.
7. `ssh16 'cat /mnt6/<preboot_hash>/usr/standalone/firmware/sep-firmware.img4' > $C/sep-preboot.img4; shasum -a 256 $C/sep-preboot.img4 | tee $C/A-preboot-sep-sha256.txt`
   Must equal the captured `sep_hashes['sha256']` (354e1723…, prerequisite 5). This file is what step 17 pushes. If it
   differs, stop: use neither copy until the difference is understood.
8. `ssh16 'nvram -p' > $C/A-nvram.txt; ssh16 'ioreg -r -c IODTNVRAMDiags -l -w0 | grep Generation' | tee $C/A-nvram-gen.txt`
9. Force reset. Build the RAM xART image (prerequisite 6).

### Boot B: iOS 17 kernel (E1), SEP load against the RAM xART (about 20 minutes, attended)

B0, checks without the SEP:

10. Put the phone in DFU mode.
11. `cd ~/plusra1n && ./run.sh --target n66ap-20B82 boot ios16-sshrd --kernel-from n66ap-21H461`, type
    `BOOT IOS16 RAMDISK` (the same prompt as the E1 boots). Save the terminal output as `$C/B-boot.log`.
12. `$SSH17 'uname -a; sw_vers; sysctl kern.boottime' | tee $C/B-uname.txt`: expect 17.7.11 (21H461), xnu-10063.
13. Storage absent: `$SSH17 'ioreg -r -c AppleEmbeddedNVMeController -w0 | head -3; ls /dev/disk* 2>&1; mount' | tee $C/B-storage.txt`
    Expect no NVMe controller, no `/dev/disk*`, and only the ramdisk (and devfs) mounted. Anything else: stop.
14. SEP and devicetree state:
    `$SSH17 'ioreg -r -l -w0 -c AppleSEPManager | grep -E "sep-booted|class"; ioreg -p IODeviceTree -n iop-sep-nub -l -w0 | grep -E "rsepfirmware|sepfw"; ioreg -p IODeviceTree -n xART -w0 | head -2; ioreg -p IODeviceTree -n chosen -l -w0 | grep -E "protected-data-access|sepfw-load-at-boot"' | tee $C/B-sep-before.txt`
    Expect `sep-booted = No`, an `xART` node under the SEP nub, `protected-data-access` and `sepfw-load-at-boot` present.
15. Host UUID: `$SSH17 'ioreg -rd1 -c IOPlatformExpertDevice -w0 | grep IOPlatformUUID'`. The value must equal the
    `.gl` file name from Boot A. Write only `UUID MATCH` or `UUID DIFFERENT` in `$C/B-uuid.txt` and in the notes.
    Different: stop (seputil would make a new, empty locker).
16. Helpers into RAM (the iOS 17 sandbox only lets signed helpers run, verified from tmpfs, REHOST.md 2026-12-04):
    `$SSH17 'mount | grep -q " /mnt1 " || mount_tmpfs /mnt1; cp /usr/local/bin/plusra1n-dmesg /mnt1/; chmod 755 /mnt1/plusra1n-dmesg'`
    and, with the battery helper, `$SSH17 'cat > /mnt1/plusra1n-battery; chmod 755 /mnt1/plusra1n-battery' < $BATT`.
    Check: `$SSH17 '/mnt1/plusra1n-dmesg | tail -3'` prints kernel log lines.
    Battery: owner touch check; with the helper, `$SSH17 '/mnt1/plusra1n-battery' | tee $C/B-battery.txt` (stop at ≥ 40 °C).
17. RAM files: `$SSH17 'mount | grep -q " /mnt9 " || mount_tmpfs /mnt9'`, then
    `$SSH17 'cat > /mnt9/sep.img4' < $C/sep-preboot.img4` (the Boot A Preboot copy, not the bundle's sep.img4) and
    `$SSH17 'cat > /mnt9/xart-ram.dmg' < $C/xart-ram.dmg`. Check: `$SSH17 'cat /mnt9/sep.img4' | shasum -a 256` = 354e1723…
    (capture `sep_hashes['sha256']`), and `$SSH17 'cat /mnt9/xart-ram.dmg' | shasum -a 256` = `$C/xart-ram.sha256`.
18. Attach: `$SSH17 'hdik -nomount /mnt9/xart-ram.dmg; ls /dev/disk*' | tee $C/B-hdik.txt`. Expect new `/dev/disk*`
    nodes only for the image (the image, its APFS container and one volume, about 32 MiB).
19. Find the volume: `$SSH17 'for d in /dev/disk*s1; do echo $d $(/System/Library/Filesystems/apfs.fs/apfs.util -p $d); done'`.
    Expect exactly one line ending in `xART`. Then `$SSH17 'mount_apfs <that device> /mnt7; mount | grep /mnt7; ls -la /mnt7' | tee $C/B-mnt7.txt`.
    The `/mnt7` line must **not** say read-only, and `<host-uuid>.gl` must be 6291456 bytes.
    Then give the RAM copy the original's owner, mode and flags from step 5 (the Mac-made copy is owned by the Mac user):
    `$SSH17 'chown <uid>:<gid> /mnt7/<host-uuid>.gl; chmod <mode> /mnt7/<host-uuid>.gl; ls -lan /mnt7; ls -lO /mnt7' | tee $C/B-mnt7-attrs.txt`
    (add `chflags <flags>` only if step 5 showed flags). Must match step 5. This is still RAM only.
    Why: gl_open checks file attributes at gigalocker.cpp line 322 (which ones is not traced), and a failure there only
    shows after `--load`, as a MANIFEST panic. Matching the original removes that variable before the go/no-go.
20. Live kernel log on the Mac (separate terminal, keep running until step 28). `plusra1n-dmesg` is a one-shot read of the
    kernel log buffer, so it must be looped (the h1_sep_load.sh method):
    `$SSH17 'while true; do /mnt1/plusra1n-dmesg | tail -80; echo -----; sleep 0.25; done' > $C/B-dmesg-stream.raw`
    Afterwards, on the Mac, keep each line once: `awk '$0 != "-----" && !seen[$0]++' $C/B-dmesg-stream.raw > $C/B-dmesg.txt`.
21. **Go/no-go:** read steps 12-20 against the abort rules (section 7). Continue only if all pass. If not, force reset and stop.

B1-B3, the SEP:

22. `$SSH17 '/usr/libexec/seputil --gigalocker-init 2>&1' | tee $C/B-gl-init.txt`. Expect
    `Gigalocker file (/mnt7/<host-uuid>.gl) exists` and `Gigalocker initialization completed`.
    "doesn't exist", "Failed to initialize gigalocker" or any other output: stop, no load, force reset.
23. `$SSH17 '/usr/libexec/seputil --load /mnt9/sep.img4 2>&1 | head -8; echo LOAD_RETURNED' | tee $C/B-load.txt`,
    then one full snapshot: `$SSH17 '/mnt1/plusra1n-dmesg' > $C/B-dmesg-after-load.txt`
24. Watch for 120 s (Mac):
    `for i in $(seq 1 24); do sleep 5; echo "$(date +%T) +$((i*5))s usb=$(ioreg -p IOUSB -w0 | grep -ciE 'apple mobile|iphone') $($SSH17 'ioreg -r -l -w0 -c AppleSEPManager | grep sep-booted; /usr/libexec/seputil --ping 2>&1 | head -1' | tr '\n' ' ')"; done | tee $C/B-watch.txt`,
    then another snapshot: `$SSH17 '/mnt1/plusra1n-dmesg' > $C/B-dmesg-after-watch.txt`
25. If still up: `$SSH17 '/usr/libexec/seputil --securitymode 2>&1' | tee $C/B-securitymode.txt`
26. Drivers (class queries only, no full `ioreg -l` while the SEP runs):
    `$SSH17 'for c in AppleSEPManager AppleSEPKeyStore AppleSEPXART AppleSEPXARTService AppleSEPARTService AppleCredentialManager AppleMesaSEPDriver AppleBiometricServices; do echo "== $c"; ioreg -r -c $c -w0 | head -4; done' | tee $C/B-sep-after.txt`
27. Did the SEP write its lockers? `$SSH17 'ls -la /mnt7' | tee $C/B-gl-after-ls.txt`, then
    `$SSH17 'cat /mnt7/<host-uuid>.gl' > $C/B-gl-after.bin`, then on the Mac
    `{ cmp -s $C/xart/<host-uuid>.gl $C/B-gl-after.bin && echo "GL UNCHANGED" || echo "GL CHANGED"; } | tee $C/B-gl-diff.txt`.
    (If CHANGED, keep `B-gl-after.bin` private; it is never written to the phone.)
28. Battery check again (step 16). Then stop the log stream (Ctrl-C in the step 20 terminal), photograph the screen, and force reset.

### Boot C: iOS 16.1 SSH ramdisk, read-only after-check (about 10 minutes)

29. DFU, `./run.sh --target n66ap-20B82 boot ios16-sshrd`, type `BOOT IOS16 RAMDISK`.
30. Repeat steps 3-4 (names, read-only mounts).
31. `ssh16 'ls -laR /mnt7' > $C/C-xart-ls.txt; ssh16 'cat /mnt7/<host-uuid>.gl' | shasum -a 256 | tee $C/C-xart-sha256.txt`
    Must equal Boot A: same listing (names, sizes) and the same hash.
32. `ssh16 'nvram -p' > $C/C-nvram.txt; ssh16 'ioreg -r -c IODTNVRAMDiags -l -w0 | grep Generation' | tee $C/C-nvram-gen.txt`
    `diff $C/A-nvram.txt $C/C-nvram.txt` must be empty. Generation: about A + 4 is expected (+1 from iBoot for Boot B,
    +3 from Boot C's own 16.x NVRAM sync, the E2 pattern). Anything else is a finding.
33. Force reset. Stop here and report. Optional Boot D, only on a **separate go** from the owner (routine iOS 16 boot that
    writes xART and Data as usual, not part of the RAM-only test):
    `./run.sh --target n66ap-20H392 boot ios16 --panic-hold`, then unlock with the passcode.

## 6. Success signs (Boot B)

Kernel log, in roughly this order (the same lines as the iOS 16 run, docs/diagnostics/h8-161-msgbuf-sep-up-xart-rw-20261130.txt;
every string below was found in the iOS 17 AppleSEPManager / AppleSEPKeyStore):
- `AppleSEPFirmware::_copyInData … sepos_avail_size: 0x670000`
- `getReadableNvram(): Waiting for IODTNVRAM` → `Got IODTNVRAM OK`; `_loadFlagData(): Didn't find oblit-inprogress in NVRAM`
- `SEP accepted Tz0` → `SEP booting` → `SEP accepted IMG4` → `AppleSEPManager starting trace boot timer`
- `_notifyOSActiveGated(): SEP/OS is alive`
- `AppleSEPARTStorage::handle_first_connected(): Sending MANIFEST with timeout`
- `apfs_rawdev_create: … Enable bypass mode on inode … on xART@disk…` (the RAM image)
- `Replied to xART app: …`, `Fetched SEP-xART with CRC: …`, `Fetched USER-xART with CRC: …`,
  `Fetched SEP-xART Locker with CRC: …` (the CRCs should equal the iOS 16 run's, since the copy is the same data)
- `_updateDeviceTree(): … updateDeviceTree Success`
- AppleSEPKeyStore: `negotiated to ipc header theirs:v…, ours:v… -> negotiated:v…` and `re-seeded prng with … bytes`
- `AppleSEPTraceBuffer finished boot timer`

Registry and tools: `sep-booted = Yes` on every watch line for 120 s; `seputil --ping` answers; `--securitymode` prints
production status and security mode (iOS 16: `Production Status 1, Security Mode 1`); AppleSEPKeyStore, the xART and ART
services present. AppleMesaSEPDriver / AppleBiometricServices are **not** expected (mesa held in this bundle).
SSH answers throughout, USB present, `kern.boottime` unchanged.

## 7. Failure signs and abort rules

| Sign | Meaning | Action |
|---|---|---|
| Kernel raw ≠ 6d3a52ce…; any NVMe controller, `/dev/disk*` or storage mount before step 18 | Wrong kernel or storage visible | Stop before any SEP step, force reset |
| `sep-booted = Yes` before step 23, or no `xART` DT node | Unexpected SEP state / DT | Stop |
| `UUID DIFFERENT`, or hashes in step 17 differ | Wrong file name or a corrupt copy | Stop |
| `hdik` error, no `xART` volume, mount fails, or `/mnt7` read-only | The disk-image or APFS path does not work under this kernel (or the macOS-made APFS is too new) | Stop. Design question, not a SEP result |
| seputil: `doesn't exist`, `Gigalocker partition does not exist`, `Failed to initialize gigalocker: N` | Path, UUID or `/mnt7` problem | Stop before `--load` |
| Kernel: `Failed to initialize Gigalocker (likely a filesystem issue)` or `AssertMacros … gigalocker.cpp, line: 294/298/313/322/323/328` | gl_open failed: 294 write-open, 298 APFS raw-device ioctl refused (try the X-role image), 313 raw device, 322-328 file attributes or bypass | A MANIFEST panic follows. Photograph, force reset. Design result |
| `Error return on MANIFEST (…)`, `SEP Panic: …`, `AppleSEPManager panic for …` | The sepOS rejected the anti-replay exchange or crashed (the name shows which SEP app) | Photograph, force reset. **Main finding:** compare with the iOS 16 run |
| `Timeout on MANIFEST` (after 60 s) | The SEP stopped answering | Force reset |
| `SEP Boot Failure: BootTmmManifest failed`, epoch asserts (`EPOCH_COUNT == …`), `bncn` errors | A new iOS 17 SEP-manager step the 15.8.8 sepOS does not support | Photograph, force reset |
| No `negotiated to ipc header` line, or keystore errors | iOS 17 AKS protocol vs 15.8.8 sepOS | Record, end the run |
| `_ensure_nvram_writable(): Waiting for IONVRAM` with no `Got IONVRAM OK` | The ART path waits for writable NVRAM (not published on E1). Stuck, not writing | Record, force reset |
| `Detected oblit-inprogress in NVRAM` | Not in the baseline NVRAM. The SEP would mark obliteration | **Stop at once**, force reset |
| Any NVMe, NAND, Effaceable, firmware-update or format line | Should be impossible on E1 | Stop at once |
| Panic screen: **green** with text | Kernel panic: photograph the string, pc and `bt` lines (panic_text17 renderer) | Force reset |
| Panic screen: **yellow** | A process exited with an exit reason (namespace/subcode on screen) | Photograph, force reset |
| Backlit blank screen, SSH gone, no USB | A panic that did not paint, or a stall (how the iOS 16 SEP panics looked with debug boot args) | Wait 60 s (the MANIFEST timeout window), then force reset |
| Battery ≥ 40 °C, warm to the touch, or a rise > 1 °C/min | Thermal | Unplug at the phone, force reset |

**Never run** in Boot B: any other seputil option (`--art …`, `--art-set`, `--commit-hash`, `--new-nonce`, `--kill-nonce`,
`--new-rom-nonce`, `--rom`, `--sleep`, `--nap`, `--create/--put/--share`, `--pair`, `--test-*`, `--set-var`, `--l4panic`,
`--sepospanic`, `--requestpanic`, `--gigalocker-shutdown`, `--restore*`); `nvram` writes; `keybagd`; `newfs*`, `fsck*`,
`asr`, `mount` of anything but the RAM image; the ramdisk's firmware tools (`nvmefwupdater`, `orionmicroupdate`,
`TiSerialFlasher`, `usbcfwflasher`, `update_mcdp29xx`); a full `ioreg -l` while the SEP runs.

## 8. What is captured (in `$C`, private, never committed)

A: `A-mount.txt`, `A-xart-ls.txt`, `xart/<host-uuid>.gl` (device SEP data, keep private), `A-xart-sha256.txt`,
`sep-preboot.img4`, `A-preboot-sep-sha256.txt`, `A-nvram.txt`, `A-nvram-gen.txt`. Mac: `xart-ram.dmg`, `xart-ram.sha256`.
B: `B-boot.log`, `B-uname.txt`, `B-storage.txt`, `B-sep-before.txt`, `B-uuid.txt` (MATCH/DIFFERENT only), `B-battery.txt`,
`B-hdik.txt`, `B-mnt7.txt`, `B-mnt7-attrs.txt`, `B-dmesg-stream.raw` + `B-dmesg.txt`, `B-dmesg-after-load.txt`,
`B-dmesg-after-watch.txt`, `B-gl-init.txt`, `B-load.txt`, `B-watch.txt`, `B-securitymode.txt`, `B-sep-after.txt`,
`B-gl-after-ls.txt`, `B-gl-after.bin` (device SEP data, keep private), `B-gl-diff.txt`, screen photos.
C: `C-xart-ls.txt`, `C-xart-sha256.txt`, `C-nvram.txt`, `C-nvram-gen.txt`.
The notes from this test (PORTING_NOTES.md, REHOST.md) get only results, strings and pass/fail, never the UUID, the ECID
or the locker file. Note: two older committed logs (docs/diagnostics/h8-sep-load-xart-rw-20261130.log and
h8-161-sep-load-xart-rw-20261130.log) already contain the host UUID in their `Gigalocker file (/mnt7/…gl) exists` line.
Whether to redact them is the owner's decision; this test adds no new copies.

## 9. Limits of the after-check, and rollback

- Boot C is precise for the `.gl` file (byte hash) and for `nvram -p`. It is **coarse** for the APFS container: every
  16.1 SSHRD boot (A and C) checkpoints the container, as all the earlier baselines did (O6/E2). Boot B itself cannot reach
  storage (E1), so a container-level difference would come from the 16.1 ramdisk, not from the iOS 17 test.
- Rollback: Boot B writes nothing, so there is nothing to undo. Force reset, then boot as usual. If iOS 16's SEP ever
  misbehaves afterwards (not expected), Boot C's hashes show whether storage changed. The Mac copy of xART is a record,
  not something to write back. Writing it back would be a storage write, needs the owner's typed approval, and would be identical anyway.
  Last resort, as always: DFU restore to 15.8.8 (erases the phone).

## 10. Open questions (answered by the run, or still open)

1. `hdik` + DiskImages + APFS under the re-hosted kernel: not yet run on the phone (B0, steps 18-19).
2. Does iOS 17 APFS (2236.140.6) mount an APFS volume made by this Mac's hdiutil? Feature flags are not checked.
3. Does the APFS raw-device ioctl (0x40044a37) accept a disk-image volume without the xART role? Fallback: the X-role image.
4. Is IOPlatformUUID the same under the iOS 17 kernel (expected; step 15 checks it)?
5. 15.8.8 sepOS vs the iOS 17 SEP drivers: new epoch, `bncn` and TMM steps, and AKS DER messages
   (gap survey 2026-12-05). This is the main thing the run answers.
6. The iOS 17 seputil has a load-at-boot path that runs the gigalocker init in `/private/xarts` when DT
   `sepfw-load-at-boot` and `protected-data-access` are set (both are set on this phone). It is not traced whether
   `--load <file>` takes that path. If it does, expect "Failed to initialize gigalocker" and no load.
7. Whether the SEP rewrites its lockers after a load (step 27 answers it). This tells us what a real xART-rw boot of iOS 17 will write.
8. That the A9 SEP has no persistent memory of its own (public documentation, not checked here).
