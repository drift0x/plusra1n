# 77 — Secure Enclave on the normal iOS 17 storage boot (plan, research and verdicts)

> **EXPERIMENTAL (iOS 17).** Mac only so far. Nothing in this plan has been built into a storage bundle, installed on
> disk1s8 or booted. No DFU, no write to the phone. Written 2026-12-11, about 5:00–6:30 AM ET.

Goal (owner's task): from the lock screen to the iOS 17 home screen with the phone's own SEP running and **no passcode
set**. Step 1 is the subject of this plan: make the E1 RAM-xART SEP path from plan 76 step 3c part of a normal iOS 17
storage boot (same guards, same stop rules, RAM only, nothing written to the real xART or disk1s8), so the SEP is up
before SpringBoard needs the keybag.

Passcode and Touch ID stay out of scope. xART is rebuilt from the Dec 6 backup on every boot, so any SEP state a passcode
creates would be lost at the next boot while the keybag on the Data volume kept it. The real xART is shared with the
iOS 16 install and is never written.

Labels: **PROVEN** = read byte-for-byte or observed on the phone. **SUPPORTED** = strong static evidence, not observed.
**GUESS** = reasoned only.

## 1. Design in one page

**Where the SEP starts: the `data-protection` boot task.** launchd 17 runs its boot tasks from a hard-coded list
(launchd17 0x100040e68, **PROVEN** by the seputil lane and again by the keybag skeptic):

```
exclaves-boot, fsck (if / is read-only), mount-phase-1 (plusra1n-earlyboot: RAM /private/var, SSH),
data-protection (plusra1n-sep), finish-obliteration (noop), detect-installed-roots, commit-boot-mode,
restore-datapartition, mount-phase-2, init-with-data-volume, fixup-mobile-tmp, MSUEarlyBootTask, fips,
darwinos-boot-task, keybag (plusra1n-keybag), usermanagerd --init, dirs_cleaner, ..., launchd_cache_loader
```

No task in the list is Async, and launchd waits for each one. LaunchDaemon definitions (SpringBoard, keybagd,
containermanagerd, mobile_obliterator) are loaded only by `launchd_cache_loader`, which runs after every task above.
So a SEP started in `data-protection` is up before `keybag`, `usermanagerd --init` and any daemon, and that is the
ordering answer to "keybag/AKS before SpringBoard": the boot-task list enforces it.

**Two boots, one install.** The disk1s8 install carries both programs. Each does nothing without its boot-arg, so one
install serves all stages. `boot17.STORAGE_SEP` picks the stage, and the guards refuse any mismatch between kernel,
devicetree, boot-args and install.

| Stage | `STORAGE_SEP` | Kernel | Devicetree | Boot-args | Boot tasks |
|---|---|---|---|---|---|
| SEP-less (today) | `None` | e3 | NOSEP-1 on | `aks-endpoint=0` | both programs exit at once |
| **S1** | `'sep'` | e3 + **H6R** | NOSEP-1 off | `aks-endpoint=0` kept, `plusra1n-sep=1` | plusra1n-sep starts the SEP; keybag does nothing |
| **S2** | `'keybag'` | e3 + H6R | NOSEP-1 off, **NOEFF-1 on** | `aks-endpoint=0` removed, `plusra1n-sep=1 plusra1n-keybag=1` | SEP, then the no-passcode RAM system keybag |

S1 isolates the SEP bring-up. With `aks-endpoint=0` still set, AKS fast-fails exactly as it does today, so the
AKS-gate deadlock the hang skeptic describes (section 4.3) cannot occur on S1. S2 is the first boot where AKS talks to
the SEP. The skeptic proposed exactly this order ("keep aks-endpoint=0 until the SEP is up").

**Kernel: H6R.** Today's e3 kernel forces every APFS container read-only (H6). The SEP needs a writable gigalocker, so H6R
lets exactly one RAM container (external, exactly 32 MiB) mount read-write. Every NVMe container stays read-only (section
2).

## 2. H6R (kernel, APFS) — what is in the code now

- **Site A (cave).** 18 words at 0xfffffff0066e34c8, in H6's predicate body, which is dead code once H6 is on.
- **Site B (call).** 0xfffffff00679c8a4 changes `bl 0x66e34c0` (97fd1b07) to `bl 0x66e34c8` (97fd1b09). Only
  `nx_mount` is redirected. `nx_rw_update` (0x66d3538) keeps calling H6's constant 1, so NVMe read-write upgrades still
  fail with EROFS.
- **What the cave does.** It returns 0 (no read-only mark) only when all of these hold: dev ≠ NULL; external flag
  (dev+0x500) set; 0 < block count (dev+0x510) ≤ 65536; block size (dev+0x4f4) ≠ 0; and **count × size == 0x2000000
  exactly**. Every other path returns 1, exactly as H6. It is a leaf function that touches only x0, x8, x9 and x10, all
  caller-saved across the BL it replaces.
- **Placement.** `kernel_pcie_17.apply_h6r_17` runs as the **last** code stage of `build_ios17_kernel(h6r=True)`, after
  rootful, GPU, display, lockstate, ACM-NOWAIT, fb-ladder and touch. That way the d5d display-graft and t4f touch
  input-sha gates still see the bytes they pin. Rootful's two APFS words (0x6728800, 0x67338f8) are no H6R site or pin.
- **Gates (refuse on any mismatch, checked in the bytes being patched).** H6's words must be present first, because
  without H6 the cave would overwrite live code. The 18 + 1 old words must match. **37 word pins and 7 qword pins** must
  hold:
  - `nx_mount` (x28 = nx on every path, including the reload and three back-edges);
  - the dev struct stores and ioctls;
  - the external-flag chain on both the default and the scheme-probe ops;
  - dev_init's zero-init;
  - `nx_rw_update` still calling H6.

  A second application refuses.

### Checked by me directly (independent of the agents)

- **Old words in both kernels.** On `k17.raw` (stock) and `e3.raw` (storage kernel 1776fba0): the H6 site, the 18 cave
  words, call B (97fd1b07) and nx_rw_update (94003fe2). In e3 the H6 site holds H6's words and the cave still holds the
  dead stock body.
- **Pins.** All 37 word pins and 7 qword pins match in both kernels. The three back-edges decode as branches to
  0x679c870.
- **Encoding.** The cave was assembled from labels with `xcrun clang` and disassembled with `llvm-objdump`: every branch
  goes to the read-only exit at +0x40. `97fd1b09` encodes `bl 0x66e34c8`, recomputed from imm26.
- **Size data.** The E1 run's `hdix-media.txt` reports the raw RAM disk (disk0), the APFS container media (disk1) and the
  volume all at **Size = 33554432**, so the exact-32 MiB test passes both nx objects the cave can see.

### Tests

`tests/test_kernel_h6r.py`: 10 tests, passing.

- **Decision table on the real bytes.** A small AArch64 interpreter, covering only the instructions the cave uses, runs
  the 18 real words. Cases: dev NULL; NVMe internal; NVMe misread as external; RAM 32 MiB; NS_02 8 MiB external and
  internal; 16 MiB; one block short or over; 64 MiB; count ceiling; and a count that would wrap the multiply to 32 MiB.
- **On k17:** exactly 19 words change; refuses without H6; refuses the redirect without the cave; refuses a moved pin;
  refuses a second application; and the stage runs after touch and display.

## 3. plusra1n-sep (boot program, `data-protection` slot)

`tools/ios17-boot/plusra1n-sep.c`. It always exits 0 (RequireSuccess). Everything it writes is in RAM.

0. **Gates:**
   - boot-arg `plusra1n-sep=1`;
   - a once-per-boot `O_EXCL` marker in `/private/var/db/plusra1n`;
   - `/arm-io/sep` and `iop-sep-nub/xART` present (NOSEP-1 off);
   - nothing mounted on `/private/xarts`;
   - **Preboot not mounted** (else `init_data_protection` loads its own sepOS);
   - **AppleSEPManager `sep-booted` = No**;
   - no disk image attached;
   - IOPlatformUUID names the pinned gigalocker;
   - the sepOS and gigalocker copies on disk1s8 hash to the build-time pins.
1. `hdik -nomount ram://65536` creates the 32 MiB RAM disk.
2. The disk is found through IOKit (`tools/xart/ramdisk-iokit.h`: exactly one, writable, exactly 32 MiB, under
   IOHDIXController, no NVMe/PCI ancestor). A disk number is never typed.
3. `newfs_apfs -v xART`, then the one new volume is found the same way.
4. `mount_apfs -o nosuid,nodev` on `/private/xarts`, read-write. This is the container's first and only open (see 4.1,
   defect 2). It refuses if the mount came out read-only.
5. Byte copy of `<UUID>.gl`: 0600 root, fsync, fully allocated, re-hashed.
6. `init_data_protection` (argv[0] selects the mode). The run is accepted **only** if all of these hold: exit **5**; the
   line "while retrieving path for personalized data"; "Gigalocker file (/private/xarts/<UUID>.gl) exists"; and
   "Gigalocker initialization completed". Then `seputil --load <pinned sepOS>`, which must exit 0.
7. It waits up to 30 s for `sep-endpoint,sks` **with AppleSEPKeyStore attached**, then writes the `plusra1n-sep.up`
   marker.

It never runs another seputil option, a second gigalocker-init, an unmount, NVRAM, Effaceable, the real xART (disk1s3) or
Preboot. Source tests in `tests/test_sep_storage17.py` pin the programs it may spawn, the seputil options and the gate
order.

## 4. Research lanes and verdicts (workflow wf_3ce2aa4a-46b, 10 agents, 0 errors, ~35 min)

Four read-only research lanes ran on the Mac, each checked by independent skeptics. The full results are in
`docs/ios17-logs/77-research/` (`research-*.json`, `verify-*.json`). Nothing touched the phone.

### 4.1 H6R — lane + 2 skeptics

**Lane.** H6R can be built fail-closed in 19 words. The H6 predicate has exactly two callers. x28 is the nx at the
decision site, and its dead body is a safe cave. The dev struct fields and the external-flag logic are traced (PROVEN).
That a ram:// disk reads "external" is only SUPPORTED: KDIRAMBackingStore sets the location "RAM", but a dev_init line
for a ram:// disk was never captured.

**Skeptic, correctness of addresses, words and encoding (`verify-h6r-0`).** "The patch itself checks out": every address,
old word, new word, branch target and pin reproduces. Its corrections:
- **Placement breaks hash gates.** Inside `apply_pcie_17`, H6R changes the input of the d5d display graft and the t4f
  touch stage, which pin their input sha. **Fixed:** H6R is now the last stage.
- **Wrong post-patch hash gate.** The lane's APFS hash 2687a6a4 is valid only after rootful. No APFS text hash gate is
  used; the pins and old words are the guard.
- **F9 refuted.** nx_mount re-scales the dev fields to the container block size (4096) before the decision site, so the
  512-unit worry is moot. The 512-unit test case is kept for the arithmetic only.
- **Second dev constructor.** At 0x679b638 a dev is built with ops 0x6f28740, which stores external = 0. It is
  fail-closed: that dev never reads external.

**Skeptic, fail-closed safety (`verify-h6r-1`).** "The H6R mechanics hold up". Its defects:
1. **NS_02.** An 8 MiB *writable, internal* NVMe namespace (disk2) passes a 64 MiB ceiling, so for that device only the
   external flag protected it. **Fixed:** the size test is now an exact 32 MiB product (two words changed: `d2a0400a`
   and `b.ne 54000061`), and the count ceiling is kept so the multiply cannot wrap.
2. **A read-only first open poisons the container.** `nx+0x12b` is also set from the mount arguments (0x671ece0). A
   read-only first open of the RAM container followed by a read-write one would go through nx_rw_update, get H6's 1,
   and fail with EROFS. That **fails safe** but would block the goal. **Chosen:** no second cave, which would widen the
   write surface. plusra1n-sep's mount is read-write and is the container's first and only open. sep-check now raises an
   alarm on line 2129 naming the RAM disk, which is the signature of this case.
3. **Missing pins.** Probe-path pins (ops 0x6f25530, 0x66ccdb4, 0x66d0b98/9c), dev_init's zero-init (0x66b2b2c), and the
   x28 reload plus back-edges. **Added**; I verified each in k17 and e3 first.
4. **Stop rule.** Any `dev_init … external` line for a device other than the helper's RAM disk aborts. **Added to
   sep-check.**

**First-boot checks for H6R:**
- "external" in the dev_init lines for the RAM raw media and the container media;
- no `nx_mount:1632` line and no `nx_rw_update:2129` line for them;
- `nx_mount:1632` still present for disk0s1 and disk1;
- the NVMe checkpoint xid unchanged (baseline 3461).

Risk if the RAM disk reads "internal": H6R keeps it read-only, plusra1n-sep refuses at step 4, and the boot continues
SEP-less. Nothing is damaged.

### 4.2 seputil and boot order — lane + 1 skeptic

**Lane (PROVEN).**
- The mode comes from basename(argv[0]); in `init_data_protection` mode, getopt never runs.
- Its order of work: root, the sep node, a 60 s wait for AppleSEPManager, gl_init(0) on `/private/xarts` (no create,
  selector 44 stores the path), then the Preboot lookup through MSUDataAccessor. Preboot is not mounted, so it exits
  **5**, prints "error … while retrieving path for personalized data", and does not retry.
- It calls no NVRAM, sysctl or sandbox API.
- The boot-task order is the list in section 1.
- Exit 5 is ambiguous: a missing xART node also exits 5. So success must be read from the output lines.

**Skeptic (`verify-seputil-order-0`).** "The lane's reading of the binaries holds up". Defects, all **fixed** in
plusra1n-sep / plusra1n-keybag:
- **Exit 0 was not rejected.** It means init_data_protection loaded a sepOS itself (Preboot mounted, or `sepfw-loaded`
  set), and our `--load` would be a second load. Now only exit 5 plus the Preboot-lookup line is accepted.
- **The sks nub alone is too early.** On E1 "EP 18 enabled" came 0.17 s before "negotiated v2". plusra1n-sep now also
  waits for AppleSEPKeyStore.
- **Markers in `/private/var/run` are wiped** by the stock `dirs_cleaner` boot task, which runs right after
  usermanagerd. They now live in `/private/var/db/plusra1n`.
- **Userspace reboot.** `keybag` has PerformAfterUserspaceReboot; `data-protection` does not. So plusra1n-keybag gates
  on the live SEP (endpoint + AppleSEPKeyStore) and only logs the marker.
- Two notes not adopted as code: the "preloaded" substring did not apply to our checks, and gl_init also depends on
  `/chosen protected-data-access` (absent or 1 on E1; a 0 would make step 6 refuse safely).
- **Also noted:** launchd kills the boot if a boot-task binary is not a platform binary or its identity does not match
  `CSIdentityOverride`. The trust cache and `patch_config` handle this, and tests check it. A hang in a boot task has no
  watchdog: the display stays where earlyboot left it, and the plusra1n-sep log is the way to tell.

### 4.3 AKS kernel — lane + 2 skeptics

**Lane.**
- **`no-effaceable-storage` (PROVEN).** It has exactly two kernel readers (AKS 0x65ff718, APFS 0x66e35a0), both
  presence-only: any value, including empty data, works. With it, AKS takes the "fake key" branch, the Effaceable
  object pointer (+0x90) stays NULL, and all 13 AKS Effaceable call sites (each `cbz` on +0x90) are skipped. The
  "Failed to read/write effaceable" panics become unreachable.
- **Selector 19.** obliterate_class_d is the only user path that sends the SEP obliterate command, so it must stay absent.
- **Lock state.** MobileKeyBag reads it through AKS selectors 35/17, 7 (bit 2) and 31, which are SEP requests, so the SEP
  reports the real state.
- **Creating the bag.** `MKBKeyBagCreateSystem` = create (sel 2) + set_system (sel 5) + save + unload, with no unlock
  call.
- **`kernel_lockstate_17`** forces ACM's lock state to Unlocked. It is harmless with a real no-passcode bag, but it masks
  a genuine Locked result. The lane recommends removing it on SEP stages for honest diagnosis.
- **ACM-NOWAIT** is safe once the SEP is up: the endpoint is not cached as NULL.

**Skeptic, Effaceable safety (`verify-aks-kernel-0`).** "The kernel half of the lane's Effaceable claims holds" (PROVEN for
AKS, SUPPORTED for APFS). Corrections:
- **"set_env failed" is not evidence of selector 19.** set_env runs in mode 4 at every SEP negotiation.
- **xART safety does not come from the Effaceable guards.** The SEP writes state to whichever gigalocker is served. Our
  safety rests on serving the RAM copy.
- **Userland Effaceable writers.** MobileKeyBag and keybagd store and erase `BAG1` directly through the
  AppleEffaceableStorage user client. They are stopped only by the same devicetree key and by H3. So H3 must stay, and the
  property must be checked before the create.
- **mobile_obliterator needs a real block.** Its launchd MachService is on the real disk1s8 and starts on demand.
- **If the property silently failed**, AKS setup would wait forever for AppleEffaceableStorage while every other AKS
  caller spins.
- **New note:** with the property ON, APFS switches the media-key source to the on-disk `mkey` keybag. Its set path writes
  through an APFS transaction, so H6 must stay on all NVMe containers (H6R keeps that).

**Skeptic, hang/deadlock (`verify-aks-kernel-1`).** **Partial:** the review was cut short by a safety stop, so the lane's
other points are *not* skeptic-confirmed. It confirms the four AKS waits and the presence-only reader. On its lens:
- `is_sep_booted` waits for AppleSEPManager with no time limit *before* testing aks-endpoint.
- The sks wait runs inside the AKS command gate.
- E1 never ran the RAM xART setup with the AKS gate held (AMFI was stuck in ACM there).

So on a boot **without** `aks-endpoint=0`, a gated AKS call on the RAM xART path could deadlock the very SEP load that
would free it. Response: S1 keeps `aks-endpoint=0` (the skeptic's suggested order). Before S2, add time limits and a
stackshot stop rule around the RAM xART steps, plus an "AppleSEPManager matched" check.

### 4.4 Keybag userland — lane + 1 skeptic

**Lane.**
- One call makes the fresh no-passcode system bag: `MKBKeyBagCreateSystem(NULL, "/private/var")` (PROVEN in the binary).
  It does create (2), set_system (5), save handle 0 (3) and writes `/private/var/keybags/systembag.kb`. It makes no
  unlock call and no XPC call.
- **Entitlement:** selector 5 needs root plus **`com.apple.keystore.device`**; nothing else is needed.
- **Effaceable gate:** the save skips Effaceable only when `/defaults no-effaceable-storage` is present. Without it, a
  normal bag *writes* a new BAG1 key and an xART-style bag *erases* BAG1. That is a hard precondition, and it corrects
  plan 76 section 8 (now annotated there).
- "Saving SystemBag with EFFACEABLE ROLL" is printed before the gate, so it is not a stop line.
- **SpringBoard** treats lock state 3 (no passcode) as not locked and authenticated, so Home or a swipe should reach the
  home screen. That the SEP reports 3 is SUPPORTED, not proven.
- **Risk:** tmpfs may refuse `F_FULLFSYNC`. The bag would then still be the system bag in AKS for this boot, but
  `systembag.kb` would be missing.

**Skeptic (`verify-keybag-userland-0`).** "The lane's core MobileKeyBag reading holds"; the boot-task order is now PROVEN
from launchd code. Gaps to close **before S2**:
- **usermanagerd --init.** It calls AKS directly (AKSIdentity) and has its own NVRAM `auto-boot=false` +
  reboot-to-recovery handler. Its RegularBoot path (0x10003a6d8 / 0x10003a8c8) must be read, and `UMD:FATAL OTI LOAD
  ERROR`, `UMD:REBOOTING INTO RECOVERY MODE` and `FATAL:Entering RECOVERYMODE` added as stop lines.
- **NVRAM watchers.** Compare auto-boot, `usermanagerd`, `keybagd`, `mkb-reports` and `seshat-count` before and after the
  boot.
- **Watchdog.** A timed-out child stays blocked in the kernel and may finish the create later, so later checks must
  re-read AKS state.
- **Both F_FULLFSYNC outcomes.** List `*.writing` files as well.
- **Negative lock state.** A negative `MKBGetDeviceLockState` is a failure; 0 would also reach the home screen but with
  hasPasscode = YES.
- **Gate 4** must require that the `/defaults` node opens.
- **usermanagerd's volume-crypto imports** (MigrateMediaKey, ConvertToUserCrypto) may now run against the NVMe
  container. H6 should make them fail read-only, but a failure can panic. Read these before S2.

## 5. What is built (Mac) and what is not

**In the code (this commit), with tests passing:**
- **Kernel:** H6R (`kernel_pcie_17.py`, `kernel_ios17.py h6r=`).
- **Boot programs:** `plusra1n-sep.c`, and `plusra1n-keybag.c` with the S2 gates. Its creation step is **not built**: S2
  refuses after the gates.
- **Boot pipeline:** the stage plumbing in `boot17.py` (args, devicetree filter, kernel / devicetree / args guards,
  typed confirmations `START SEP` / `SEP KEYBAG`).
- **Install:** the sepOS and `.gl` copies into `/usr/local/share/plusra1n/sep` (`install17.py`, hash-checked by
  `check17`).
- **Read-only checks:** `ios17-test sep-check` (launchd SSH 2223, all plan-76 stop rules plus the new ones), and the
  `mkbstate` probe (read-only MobileKeyBag queries, pinned in `storage-test-cdhashes.json`).

**Not done yet** (updated 2026-12-11 ~9:40 AM ET, after step F's Mac work; details in section 8):
- **The decision on `kernel_lockstate_17`** for SEP stages (owner).
- **Hand-checks** of the AKS lane claims the hang skeptic did not reach (section 4.3, "partial").
- **Building the S2 bundle, `install17 patches` and any boot** (each with the owner's OK).

## 6. Owner decisions needed (nothing proceeds without them)

1. **Hold-backs** in the disk1s8 launchd cache at the next `install17 patches`:
   - the pending cryptexd/DumpPanic;
   - now also `com.apple.mobile.obliteration` (both AKS/keybag skeptics: it is reachable on demand with a live SEP);
   - and `com.apple.SepUpdateTimer`.
2. **A DFU to the iOS 16 SSH ramdisk**, plus the typed "yes, write" for that exact `install17 patches` write. That write
   adds the new launchd with plusra1n-sep/keybag, the sepOS and `.gl` copies, and the hold-backs.
3. **The S1 storage boot (DFU).** Battery checked first; under 40% is reported.

S2 waits until S1 is understood and the S2 items in section 5 are done.

## 7. Tests

The full suite was run after these changes: 981 tests, 1 failure.
`test_kernel_touch_17.WiringTests.test_storage_boot_is_unchanged_unless_touch_is_set` already fails at HEAD:
`STORAGE_TOUCH` has been `'t4f'` since the touch-t4f commit, but the test still asserts `None`. It is not changed here.

## 8. Step F, Mac work (2026-12-11, about 9:00–9:40 AM ET; no phone command)

**Bug found and fixed: the "key store attached" check could never pass.** plusra1n-sep's step 7 and plusra1n-keybag's
gate matched `IOServiceMatching("AppleSEPKeyStore")`. No such class exists: the kext `com.apple.driver.AppleSEPKeyStore`
publishes **IOClass `AppleKeyStore`** on IOResources (k17 prelink personality, PROVEN; same on 16.1 in
`docs/diagnostics/fullboot-16.1-first-run/ioreg-full.txt`), and nothing attaches under `sep-endpoint,sks`. On S1 boot 3
this only cost the marker; on S2 plusra1n-keybag would have refused every time. New shared rule
`tools/ios17-boot/aks-ready.h`: ready = sep-booted, an `AppleKeyStore` service, the `sep-endpoint,sks` nub, and AKS's own
line `AppleSEPKeyStore:…: negotiated to ipc header … -> negotiated:v<N>` (E1 logged it 0.17 s after `SEP EP 18
enabled`, PROVEN). Mac tests compile the header and run it on E1's and S1 boot 3's verbatim lines and 6 altered ones.
plusra1n-sep step 7 now: S1 (`aks-endpoint=0`) = sep-booted only, marker `sep`; S2 = the rule, up to 30 s, marker `sks`.

**plusra1n-sep, more guards:** AppleSEPManager must be **matched** before the "sep-booted = No" gate (absent used to read
as "not booted", while AKS and seputil wait for it). Any step that hits its time limit now takes one stackshot
(`/usr/sbin/spindump`, stock, 60 s limit) to `/private/var/log/plusra1n-sep-hang.spindump`, and sep-check stops on it
(the hang skeptic's stop rule).

**NOEFF-1** in both board profiles (`/defaults no-effaceable-storage = 01000000`, `"sep_stages": ["keybag"]`). The
phone's own devicetree has neither it nor `/filesystems e-apfs` (20B82 and 20H392 captures). Applies cleanly (+40 bytes);
absent on the SEP-less and S1 stages.

**plusra1n-keybag create step written** (4.4 design plus every skeptic correction):
- gates before any AKS call: root; RAM tmpfs without MNT_CPROTECT; no `aks-endpoint=0`, no `-apfs_shared_datavolume`;
  `/defaults` opens and has NOEFF (strict); `/filesystems` opens without `e-apfs`; no AppleEffaceableStorage; the
  aks-ready rule; no `systembag.kb`, `.writing` or `userbag.kb`;
- the AKS calls run in a re-launched copy of itself (`plusra1n-keybag create`, posix_spawn: forking after CoreFoundation
  is unsafe), which re-checks every gate, requires `aks_get_system` = `0xe00002f0` (no system bag), then makes the one
  call `MKBKeyBagCreateSystem(NULL, "/private/var")`; a 30 s watchdog logs **outcome UNKNOWN** if it is still in the
  kernel, which sep-check treats as a stop;
- read-only verify: `aks_get_system`, the keybags listing (both F_FULLFSYNC outcomes), `MKBGetDeviceLockState`
  (negative = failure, 3 = expected), `MKBDeviceUnlockedSinceBoot`, `aks_get_lock_state`; written to
  `/private/var/log/plusra1n-keybag.result` (not /var/run). An F_FULLFSYNC probe on tmpfs is logged first.
- `keybag-entitlements.plist` = the base set + `com.apple.keystore.device` only. Signatures checked in rd17:
  `aks_get_system` / `aks_get_lock_state` are `(int32 handle, uint32 *out)`, selectors 14 and 7.
- Source tests pin: the gate order, every AKS call only inside the child after its gates, exactly one create with a NULL
  secret, no unlock/passcode/NVRAM/Effaceable/escrow/obliterate call, the five dlsym names, the watchdog. Mutation
  checks confirmed the tests catch an extra `dlopen`, an unlock call, a secret, a disabled or moved gate.

**usermanagerd 17 read** (`/usr/libexec/usermanagerd` from the 21H461 root.dmg, sha `33caaa27…`): the fatal handler
`0x10003703c` sets NVRAM `usermanagerd` then `auto-boot=false` and reboots; its only callers are UpdateInstall
`0x10003e340`, EraseInstall `0x10003e6c8` and **RegularBoot `0x10003e75c`** ("RegularBoot-FATAL OTI LOAD ERROR", after
"AKSLoadIdentity failed with Error"). The shared-iPad test `[x21+0x190] == 1` at `0x10003a6d8` branches away on this
phone; the loader `0x100040790` has 4 callers. Whether RegularBoot's AKSLoadIdentity runs on S2 stays **not proven**: the
answer is the stop lines and the NVRAM watch below. Volume-crypto imports confirmed: `APFSVolumeMigrateMediaKey`,
`ConvertToUserCrypto`, `EnableUserProtectionWithOptions`, `TranscribePFK`, `NeedsCryptoMigration`, `GetVEKState`,
`Delete`; with H6 they meet a read-only NVMe container, and a failure can panic ("CALLING PANIC!!").

**sep-check additions:**
- kernel stop lines, matched to the binary's exact strings: `UMD:FATAL OTI LOAD ERROR`, `UMD:REBOOTING INTO RECOVERY
  MODE`, `FATAL:Entering RECOVERYMODE`, `CALLING PANIC`, `MigrateMediaKey Faled`, `storeWipeIDInfo`,
  `loadBlastableBytes`, `Can't find EffaceableStorage kext`, `changeSystemSecret`. "Saving SystemBag with EFFACEABLE
  ROLL" is expected only when the live `/defaults` has NOEFF (keybag lane F5), an alarm otherwise;
- **NVRAM watch** (`nvram -p`, read only): `auto-boot` must stay `true`, the two old iOS 16 erase records must not change,
  and `usermanagerd`, `keybagd`, `mkb-reports`, `seshat-count`, `oblit-inprogress` must be absent. Baseline = the phone's
  own captures (Dec 9 boot 53 and the Dec 10 xART backup, identical); an unreadable NVRAM is itself an alarm;
- the live `/defaults` must carry NOEFF exactly on the keybag stage; plusra1n-sep `HANG:` / "still running after" and
  plusra1n-keybag "outcome UNKNOWN" are stops; the keybag result file is reported.

**Not changed:** `STORAGE_SEP` stays `'sep'`. **Do not run `build ios17 --replace` before the next approved install:**
plusra1n-sep's and plusra1n-keybag's cdhashes changed, so a rebuilt trust cache would no longer match the copies on
disk1s8 (the next S1 boot would lose plusra1n-sep).

## 9. Step F hand-checks (2026-12-11, ~9:40-10:10 AM ET; primary binaries, no phone command)

The hang skeptic's review (`verify-aks-kernel-1`) was cut short, so most AKS-lane claims had one reviewer. I re-checked the
three that the S2 code depends on, against the real binaries (not the earlier session's listings):

- **The create path never unlocks (Q4-nopasscode).** `MKBKeyBagCreateSystem` in the 21H461 dyld-cache MobileKeyBag
  (`bf46fd4e…`, from rd17.dmg) tail-calls `_MKBKeyBagCreateSystem`, whose complete call list is: MKBDeviceSupportsEnhancedAPFS,
  stat, snprintf, CFDataGetLength/BytePtr, **aks_create_bag, aks_set_system, KBSaveSystemBagHandle, KBMapDeviceBag,
  aks_unload_bag**, convertAKSErrorToMKB, debuglog. No `aks_unlock_bag`, no `aks_unlock_device`, no passcode call. PROVEN.
- **NOEFF-1 is the data guard (Q1-fakekey/Q2-guards, userland half).** In the same binary, `KBSaveKeyBag` (0x3b40) calls
  `_effaceBlastableBytes` (0x3c48, 'BAG1') only after `MKBDeviceTreeContainsKey(":/defaults","no-effaceable-storage")`
  returns 0 (the guard `cbnz w0, 0x3c4c` skips it when the property is present) **and** the bag is xART-based (`cbz w19`);
  `_storeBlastableBytes` (0x4080, writes a new 'BAG1') sits on the `tbz w8,#0, 0x3d48` path taken only when the property
  is absent. Both `storeBlastableBytes` and `effaceBlastableBytes` open `AppleEffaceableStorage` and call
  `IOConnectCallMethod`. So with NOEFF-1 present, neither runs: the on-NAND BAG1 the iOS 16 Data volume needs is never
  written or erased. PROVEN. (This is the userland half; the kernel half, AKS leaving the Effaceable pointer +0x90 NULL,
  is the lane's Q1/Q2 and was not re-disassembled here. H3 keeps AppleEffaceableStorage absent as the independent guard.)
- **Selector 5 needs root + com.apple.keystore.device (Q2-sel5perm).** In `k17.raw` the gate
  `ldrh w8,[x22,#0xf0]; mov w9,#9; bic w8,w9,w8; cbnz w8,<deny>` appears 10 times (the externalMethod permission sites);
  `mov w9,#9` = require bits 0 (root) and 3 (keystore.device). Apple's own `usermanagerd` (sha `33caaa27…`) holds exactly
  `com.apple.keystore.device` for its AKS identity work; `keybagd`'s extra keystore entitlements (escrow.create, stash,
  filevault, config) are for duties plusra1n-keybag never performs. So the single entitlement is correct and sufficient
  for create(2)+set_system(5)+save(3)+unload(4). PROVEN.

**usermanagerd fatal path (keybag skeptic's "missed" item).** Read directly: the fatal handler `0x10003703c` prints
"FATAL:Entering RECOVERYMODE due to: %s", sets NVRAM `usermanagerd` then `auto-boot=false`, and reboots; its three
callers are UpdateInstall, EraseInstall and **RegularBoot** ("RegularBoot-FATAL OTI LOAD ERROR", after "AKSLoadIdentity
failed"). The shared-iPad test `[x21+0x190]==1` (0x10003a6d8) branches away on this phone. Whether RegularBoot's
AKSLoadIdentity runs on S2 is still not provable statically; the answer is sep-check's UMD stop lines and the NVRAM
watch (both added in section 8).

**Decision (owner, 2026-12-11): keep `kernel_lockstate_17` on the first S2 boot.** It forces the ACM device-lock-state
store to Unlocked, which is harmless with a real no-passcode bag and is on the ACM path, not SpringBoard's MobileKeyBag
path; `mkbstate` reads the SEP's lock state through MobileKeyBag, so the patch does not hide what sep-check reports.
Fewer variables change on the first SEP+keybag boot. Remove it before any passcode work (it would mask a genuine Locked
result then). Recorded here; no code change (`kernel_lockstate_17` stays enabled).

**Still open before S2 build (owner):** nothing code-side from F remains. The S2 build/install/boot each need the owner's
OK, and before the build the next approved `install17 patches` must carry the new plusra1n-sep and plusra1n-keybag.
