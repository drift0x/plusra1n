# 58: Secure Enclave (SEP) bring-up test system (written overnight, not run yet)

Status: code and tests only. Nothing has been booted or built, and no phone was touched. The SEP is not broken: iOS 17
boots never start it (see `docs/ios17-sep-investigation.md`). This note covers what was built, the morning runbook, and
a design-only section for the normal storage boot.

## What was built tonight

**1. `ios17-test sep-handshake` (new, the morning test).** On the E1 "storage-link" iOS 17 boot, it loads the phone's
own sepOS with `seputil --load` and nothing else. No xART image, no mount, no gigalocker-init. It answers one question:
does the 15.8.8 sepOS boot at all under the iOS 17.7.11 iPad kernel?

- **Mac checks before any phone command:** the kernel-swap bundle's kernel raw hash starts with `70dde81a7d25` (E1 link
  kernel; SEP_TEST_PLAN.md's `6d3a52ce` is stale). Its `kernelcache.img4` must match the receipt, and its boot-args
  must keep `rd=md0 wdt=-1 panic-wait-forever=1`. The last recorded boot must have used this bundle, after it was built.
- **Phone checks (B0, read-only):** Darwin 23 with the E1 boot-args. There must be no NVMe controller, no `/dev/disk*`
  (the explicit "No such file" answer is required) and no storage mounts. There must also be no Effaceable class, no
  `"IONVRAM"` resource, `sep-booted = No` exactly, and exactly one xART devicetree node.
- **sepOS:** the Preboot copy whose sha256 equals the one recorded at install capture (`354e1723…`). It comes from the
  latest `sep-capture` if there is one, otherwise from the stock copy captured at install. The bundle's own `sep.img4`
  (`93982df5…`) is never used. The copy is pushed to tmpfs `/mnt9` and re-hashed on the phone.
- **Command screen:** every command is checked before it is sent. It refuses any seputil option other than
  `--load /mnt9/sep.img4`, anything gigalocker, `nvram`, hdik, mount (except tmpfs), umount, newfs, fsck, asr, keybagd,
  dd, rm, mv, kill/pkill, the ramdisk firmware tools, a full `ioreg -l`, and writes outside `/mnt1` and `/mnt9`.
- **Live kernel log:** a bounded `plusra1n-dmesg` loop streams into a Mac file and starts before the load. The run
  goes on only once lines arrive. The loop stops itself (stop file or about 15 min) and only our own ssh is signalled.
- **During the run:** after the owner types `LOAD SEP`, storage, Effaceable and IONVRAM are checked again. Then the
  load runs while the stream is watched. SSH loss prints `SSH LOST` at once. An alarm line (oblit-inprogress, NVMe,
  NAND, Effaceable, newfs/fsck) or a no-go line prints `STOP`, and nothing more is sent.
- **Result:** `work/targets/n66ap-20B82/ios17-tests/sep/handshake-<stamp>/summary.json`, plus the raw and de-duplicated
  log. The verdict is `go`, `partial`, `no-go` or `inconclusive` (see below). No UUID, ECID or locker bytes are saved.

**2. The RAM-xART "fix" (for the full `sep-run`): not fixed.** The planned fix was attaching the RAM image with
`hdik -shadow`. The ramdisk's hdik rejects `-shadow` ("option not supported"), and it already asks for a writable
backing store on every attach. The Mac side was ruled out: the image is raw read/write (UDRW), unsealed and role 0, and
it mounts read-write on macOS. So the cause of the T2 run 1 EACCES is on the phone and still unknown. `sep-run` keeps
`hdik -nomount`, checks that hdik really attached, and still stops at the read-write mount gate before any SEP step.
Do not plan on `sep-run` tomorrow.

**3. RAM-device guard (in `sep-run`, before anything that can write).** The literal rule "abort if `/dev/disk0`
exists" cannot work after the attach, because on E1 the RAM image itself becomes `disk0`. So the guard is:

- no `/dev/disk*` before the only attach;
- afterwards, every disk node is under the disk-image driver (IOHDIXController) and no NVMe controller exists;
- `/mnt7` is that checked device, mounted read-write, and a write probe on it passes;
- `/mnt9` is still tmpfs;
- just before `--gigalocker-init`, all of this is re-read, Effaceable and IONVRAM are re-checked, and the live log is
  checked for alarm lines.

Any failure stops the run. The handshake attaches nothing, so its guard is "no storage reachable at all" (owner
decision B below).

**Also changed:**
- `sshrd.forward()` has a `clear_leftover` flag. All SEP actions pass `False`, so a busy port is refused and no other
  iproxy is killed.
- `sep-run` now reports SSH loss and live stops like the handshake, and always writes `summary.json`.
- `sep-capture` refuses to run when no sepOS hash is recorded.
- Tests: 58 in `tests/test_sep_handshake17.py`; the full suite gave 778 OK, 2 skipped.

## Owner decisions before the morning run

- **A. NOSEP-1 in the E1 bundle.** `build ios16-sshrd --kernel-from` applies the enabled devicetree patches, so the
  bundle renames `/arm-io/sep` (NOSEP-1). That is a second variable besides the kernel, and T2 run 1 did not have it.
  The code warns and records it but does not stop. Keep it, or turn it off in the 21H461 devicetree-patch list for
  this one build? The storage boot depends on it, so it would have to be turned back on afterwards.
- **B. RAM rule for the handshake.** No image is attached and there is no gigalocker write at all. Is "no `/dev/disk*`,
  no NVMe, no Effaceable, no IONVRAM" accepted as meeting the "RAM device only" rule for this run?
- **C. The two builds** below need the admin password.

## Morning runbook

`[OWNER]` marks a step that needs the owner's approval or hands.

1. Main session: sync the repo into the working copy (`ios17_tests.py`, `sshrd.py`, `cli.py`, the new test file) and
   run the test suite.
2. Build the E1 kernel (Mac only, no phone):
   `./run.sh --target n66ap-21H461 ios17-kernel --trailer monitor16 --fb-ladder --userland 17 --pmu --sn2400 --charging --pcie e1`
   - **Go:** the printed raw hash starts with `70dde81a7d25`. Put the full 64-hex hash into `E1_LINK_RAW`.
   - **No-go:** any other hash. Stop and find out why (both SEP actions refuse anyway).
3. `[OWNER: admin password]` Build the kernel-swap bundle:
   `./run.sh --target n66ap-20B82 build ios16-sshrd --kernel-from n66ap-21H461 --replace` (about 262 MB).
4. Dry run, no USB: `./run.sh --target n66ap-20B82 boot ios16-sshrd --kernel-from n66ap-21H461 --plan`. Go: no errors.
5. *(Optional; only if a byte-level before/after proof of the real xART and NVRAM is wanted.)* `[OWNER: DFU]` Boot A:
   `boot ios16-sshrd`, then `ios17-test sep-capture` (read-only mounts), then force reset. The handshake does not need
   this.
6. `[OWNER: DFU, stays with the phone]` Before DFU, note the battery level and make sure the phone is cool. Boot B:
   `./run.sh --target n66ap-20B82 boot ios16-sshrd --kernel-from n66ap-21H461` (type `BOOT IOS16 RAMDISK`).
   Go: SSH comes up.
7. `./run.sh --target n66ap-20B82 ios17-test sep-handshake`
   - If any check fails before the `LOAD SEP` prompt, the SEP was not touched. Record the message, force reset, stop.
   - `[OWNER: types LOAD SEP]` only after reading the printed rules.
8. After the run: photograph the screen if it shows a panic, then force reset (Side + Home about 10 s).
9. *(Optional, only if step 5 was done.)* `[OWNER: DFU]` Boot C: `boot ios16-sshrd`, then `ios17-test sep-verify`.
   Go: gigalocker and NVRAM variables unchanged.

Not tomorrow: `ios17-test sep-run`. It stops at the read-write mount gate (section 2).

## What to watch during the run (owner)

- The boot uses `wdt=-1` and the battery helper is killed, so **a hung phone will not reset itself**.
- `SSH LOST` or `STOP: …` on the Mac: photograph the screen, then force reset at once (within about 60 s).
- Panic screen: **green** with text = kernel panic; photograph the whole text (this photo is the main result).
  **Yellow** = a process exit reason; photograph it. Backlit blank screen with no SSH: wait 60 s, then force reset.
- Heat: touch-check the back. If it is warm, at 40 °C or more, or rising fast, unplug at the phone and force reset.
- No DFU, no second boot and no other command until asked.

## Go / no-go and what each outcome means

The verdict comes from the streamed kernel log. The panic photo can override it, because `SEP Boot Failure: …` texts
are panic strings that show only on the screen.

| Verdict / sign | Meaning | Next step |
|---|---|---|
| **go**: `SEP/OS is alive` seen, then MANIFEST lines (`Sending MANIFEST`, `Error return on MANIFEST`, SEP panic) | The 15.8.8 sepOS boots under the iOS 17 kernel. Tz0, TMM manifest, IMG4 and alive work. The MANIFEST failure is expected (no gigalocker) | Find why the RAM xART image refuses a read-write mount, then run the full `sep-run` (gigalocker-init + load) on one E1 boot. Then the storage-boot decision below |
| **partial**: Tz0 / booting / TMM / IMG4 seen, no `alive` | The SEP started but stopped before alive. The photo shows the stage (likely BootTmmManifest or IMG4) | Compare with the 16.1 sequence. If NOSEP-1 was in the bundle, consider one repeat without it |
| **no-go**: SEP ROM timeout, SEP Boot Failure, `SEP/OS failed to … at stage N`, SEP bootstrap failed, BootTmmManifest, epoch or bncn errors | This sepOS does not boot under this kernel at that stage | Record the stage. SEP on iOS 17 is then unlikely with this sepOS; go on with the SEP-less path (decode the boot-46 stackshot for the ACM cmd=36 caller; ACM-NOWAIT) |
| **inconclusive**: silent log | Not a no-go. The photo decides | If there is no usable photo, repeat once |
| `gigalocker_panic` in the summary ("Failed to initialize Gigalocker") | `--load` took the load-at-boot path and wanted a gigalocker even here | Same next step as go: the read-write RAM xART mount is the blocker |
| `Waiting for IONVRAM` / `IODTNVRAM` with no "Got" line | The ART path is waiting for NVRAM, which E1 never publishes. It is stuck, not writing | Force reset; record |
| Alarm line (oblit-inprogress, NVMe, NAND, Effaceable) | Should be impossible on E1 | Stop all SEP work and review with the owner before anything else |
| Stopped before `LOAD SEP` | A check failed, and the SEP was not touched | Read the message; fix the cause off-phone |

## DESIGN ONLY: SEP on the normal storage boot (needs the owner's decision: touches the real xART)

Not written in code. Nothing here may be built or run without the owner's explicit decision. It writes the real xART
on storage, which every rule above forbids for the RAM tests. It only makes sense after a handshake **go** and a
successful full RAM `sep-run`.

- **Where the load would go.** The storage boot has no SEP loader: data-protection and keybag are `plusra1n-noop`, and
  the kernel does not boot iBoot's SEP copy without `sepfw-loaded`. A step in `plusra1n-earlyboot` (mount-phase-1)
  would run `seputil --gigalocker-init`, then `seputil --load` of the current Preboot sepOS (`354e1723…`). It would
  never use the stale bundle/Preboot copy from the wiped install.
- **xART must be writable.** gigalocker-init needs xART mounted read-write (on 16.x a read-only xART gave
  `gl_open` failure, a MANIFEST failure and an AppleSEPManager panic). On the storage boot that needs two hold
  releases: **S4** (drop H6, writable APFS) and **F1** (release H3 behind the H9 Effaceable write filter: reads
  allowed, wipe refused). Both are owner decisions.
- **Patches to turn off with a live SEP.** ACM-NOWAIT (`--no-acm-nowait`) and the sep-unlock lockstate patch
  (`--no-sep-unlock`) were made for the SEP-less e3 boot. With a real SEP they should come off, or at least be A/B
  tested. NOSEP-1 (devicetree) is in the same group.
- **No keybag.** e3 has no Data volume and no system keybag. Every boot where the SEP worked had both. How AKS, ACM and
  SpringBoard behave with a live SEP and no keybag is unknown. A live SEP may also turn the ACM cmd=36 wait into a fast
  error, because on iOS 16 the same sepOS answers cmd 36 with acmErr=-3.
- **Anti-replay risk to the iOS 16 install.** The iOS 16 install and an iOS 17 storage boot share the same on-storage
  xART. An iOS 17 SEP run that writes it could leave the iOS 16 SEP's anti-replay state out of step, so iOS 16 could
  then fail at MANIFEST. That cannot be proven safe off-phone. The worst case is a DFU restore of the install. This
  needs the owner's typed approval. If approved, take a `sep-capture` before and a `sep-verify` after.

## Still open

- The full 64-hex E1 kernel hash (step 2).
- Why iOS 17 refuses a read-write mount of the RAM xART image.
- Not proven on the phone: that the ramdisk `/bin/sh` runs the bounded log loop, the class name IOHDIXController, and
  the IOResources format on E1. All of these fail closed, stopping the run before the load.
- `SEP_TEST_PLAN.md` still names the old E1 hash `6d3a52ce`. Not edited.
- No app card for `sep-handshake` yet. Adding one needs an app build.
