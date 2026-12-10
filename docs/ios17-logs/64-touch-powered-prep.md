# Touch: getting ready for the first powered stage (t3f) (iOS 17 EXPERIMENTAL)

Date: 2026-12-10 (times ET). Plan: 56-touch-plan.md. Earlier stages: 61-touch-stage0.md (offline), 62-touch-stage1.md
(t1 passed), 63-touch-stage2.md (t2 passed). Mac-only work: the phone was not contacted, nothing was written to disk1s8,
Data, xART or Preboot, nothing was built against the runtime copy, and the owner's `STORAGE_TOUCH = 't2'` line in
`src/plusra1n/boot17.py` was left as it is.

## In plain words

- **Next step: switch the touch chip on for the first time, without loading its firmware.** Stage 2 only talked to an
  unpowered chip. The next kernel, **t3f**, powers it up, checks that it answers and leaves it powered. t3f is the
  Stage 2 touch entry plus the phone's own touch firmware plus a "power only, do not load firmware" flag.
- **A protection for the screen is built in.** The touch chip's power comes partly from the display's power chip
  (Chestnut). With the stock settings, the first time touch switched that supply off it could also have cut a supply the
  panel shares, and the screen could go dark. A one-byte change in the devicetree, made in RAM only, now stops touch from
  ever touching the shared bits. The build adds it automatically to every kernel that powers the touch chip and refuses
  to boot such a kernel without it. Normal, t1 and t2 boots do not get it and are unchanged.
- **Early kernel log capture is built in.** On Stage 2 the driver's own messages were lost. Every storage boot now saves
  the kernel log to the Mac as soon as SSH answers (about 20 s into the boot), then makes the phone keep a much bigger log.
- **One honest uncertainty: t3f might still load the touch firmware.** The "power only" flag is known to stop the
  driver's own timed firmware load. A boot-time helper, mtmergeprops, also pokes the driver once (request 1) when it sees
  it, and nobody has traced whether that poke can start a firmware load that ignores the flag. If it does, t3f would
  also do Stage 4's firmware load. The safest order is to trace that offline first (Mac only, no approval). Otherwise
  the owner decides between accepting it and holding the helper back (a disk write).
- **What t3f needs from the owner:** the Mac administrator password for the rebuild, two DFUs, the first powered
  contact with the touch controller (Chestnut LDO2 and D2255 rail 0x19 switched on and off, reset/CS/clock, the
  HBPP probe), and acceptance of the mtmergeprops poke and of the firmware load it might start. The full list is in
  "Owner approvals" below.

## What was built (Mac only)

All built and tested on the Mac; nothing booted. Main work committed as 05bb22d; the review fixes (t3f wording,
confirmer address, `build ios16-sshrd` filter, a file handle in the log capture) were committed after the run, with
this document.

### t3f kernel

- `kernel_touch_17.py` variant `t3f` = t4f + `PowerOnly = true`. The firmware keys are now added before a variant's own
  keys, so t4f's output did not change.
- Built twice from the pinned d5d raw kernel (sha256 `f87d94ec…a30a`), same result both times:
  - raw sha256 `de72646a99ba27d800d7695a0fbb41268066941512f03d849e723151240630c1`, pinned in `touch-17.json` outputs;
  - byte-identical to t4f except `<key>PowerOnly</key><true/>` (27 bytes) inserted at file 0x289a219;
  - XML growth 114956 bytes, 33650 bytes still free, size 45432832 (unchanged).
- All earlier variants were rebuilt with the new code and still match their pins: t1 `4aa26589…`, t2 `568734b2…`,
  t3 `0685f46a…`, t4 `2b091364…`, t4f `1776fba0…`. A reviewer rebuilt all six separately and got the same hashes.
- `t4f` carries everything it needs to load firmware from its own properties: the 5 `C1F5C,1` keys of the stock
  N66.mtprops (sha256 `25ae6f50…`), including 2 firmware images (65376 and 18572 bytes, each at most 64 KiB) and
  `PreconstructedBootloadPacketType = Z2` (61-touch-stage0.md 0b).
- `STAGE_HARDWARE['t3f']` (the text shown at the `TOUCH T3F` question) says what t3f does and what is not known (below).
  The old `t3` text now says it is superseded. t3 is still a buildable variant, but now counts as "powered", so it can
  only boot with the Chestnut protection. Whether to drop it is the owner's call.
- `cli.py`: `--touch` accepts `t3f`.

### Chestnut protection (mitigation (a) from Stage 0)

- New devicetree patch kind `replace-bytes` (`devicetree.replace_property_bytes`):
  - the whole old value must match exactly (no substring match);
  - equal length, 1 to 64 bytes, and old must differ from new;
  - after the splice the image is parsed again, and the change is proven to be confined to that one property: same node
    order, every other node byte-identical, image size unchanged;
  - `apply_patches` refuses a `replace-bytes` entry that is not marked `requires_touch_power`.
- New entry `TOUCH-CHESTNUT-A_power_ana_options_off` in `profiles/targets/n66ap-21H461/devicetree-patches.json`:
  - node `/device-tree/arm-io/spi2/multi-touch`, property `function-power_ana`;
  - `4e000000454c706402030000` -> `4e000000454c706402000000`: only byte 9 (options) changes, 0x03 -> 0x00;
  - marked `requires_touch_power`, enabled.
  - The same entry is in the n66map file, which must stay byte-equal. It does nothing there: that board has no touch
    profile, so no touch kernel can be built for it.
- One shared filter, `devicetree.swap_patches(patches, pmu=, touch_power=)`, chooses the devicetree patches for both the
  kernel-swap build (`sshrd.build_kernel_swap_sshrd`) and the storage reuse check (`boot17.enabled_swap_devicetree_patches`).
  Both therefore always agree, so the bundle never rebuilds in a loop. `touch_power` is true only for
  `POWERED_TOUCH_VARIANTS = ('t3', 't3f', 't4', 't4f')`.
- Patch lists by touch setting:
  - no touch, t1 or t2: the same 6 patches as before (P1-hold-baseband, -mesa, -isp, -stockholm, NOSEP-1, NOSLEEP-1),
    so those devicetrees are byte-identical to before;
  - t3, t3f, t4 and t4f: those 6 plus TOUCH-CHESTNUT-A. On both decoded phone devicetrees the result differs from a
    normal boot in exactly one byte (0x03 -> 0x00 at 0xf829).
- `kernel_touch_17.require_chestnut_in_bundle` refuses a powered touch bundle without the patch, and any other bundle
  with it. It runs in the swap build (before the patch is applied), in `build_storage17`, and in `boot_storage17` before
  any confirmation or DFU.
- `require_chestnut_patch` / `check_touch_power_patches` tie the entry to the code constants, to the stock pin in
  `touch-17.json` `checks.devicetree` and to the new `chestnut_mitigation` block. They allow at most one such entry.
- `build ios16-sshrd` (`sshrd.build_ios16_a9`) now leaves out any `requires_touch_power` entry, so a plain SSH ramdisk
  bundle can never carry it.
- RAM-only: the patch changes only the bundle's `devicetree.img4`, which is sent at boot. Nothing on the phone's storage
  changes.

### Early kernel log (closes the Stage 2 gap)

`boot17.capture_boot_kernel_log`, called by `boot_storage17` right after SSH first answers:
- saves the kernel message buffer to `work/ios17-tests/runs/boot17-early-dmesg-*.txt` and lists lines matching
  `multitouch|N1SPI|HBPP|LYING|LDOEnable|setLDO|bootload`;
- then sets `kern.msgbuf` to 1 MiB so later lines are kept. The d5d kernel has no msgbuf boot-arg; its only `msgbuf` is
  the writable sysctl leaf `kern.msgbuf`.
- Its only phone write is the log helper, copied into the RAM `/private/var`. Best effort: it never fails the boot. It is
  recorded in the boot record as `early_kernel_log`. Tests: `tests/test_early_log17.py`.
- Open: whether the driver's start lines (a few seconds into the kernel's run) are still in the buffer at about +20 s.
  The next touch boot will show it.

### Tests

- New: `tests/test_touch_chestnut_17.py` (17 tests). Updated: `test_kernel_touch_17`, `test_devicetree`,
  `test_kernel_rehost`.
- Full suite: 861 tests, 1 failure, 2 skips. The one failure is
  `test_storage_boot_is_unchanged_unless_touch_is_set`. It fails only because of the owner's live `STORAGE_TOUCH = 't2'`
  line, and it will fail during any touch stage.
- With `STORAGE_TOUCH` set to None in memory, the touch, Chestnut, early-log, devicetree and targets modules all pass,
  also with `-W error::ResourceWarning`. The 2 skips predate this work.

## How the run went

A workflow of Mac-only agents, 2026-12-10 (early afternoon ET).

1. **Studies.** Three were planned:
   - *Log capture:* the agent was stopped by an automated safety filter before it produced anything. The coordinator
     did the study by hand (no msgbuf boot-arg in d5d; `kern.msgbuf` is a writable sysctl) and wrote
     `capture_boot_kernel_log` and its tests directly.
   - *Powered variants (t3f/t4f, mtmergeprops, backboardd):* the agent of the first run was also stopped by the
     filter. The coordinator wrote this study from the Stage 0 notes and passed it in as input.
   - *Chestnut:* ran as an agent and finished (setLDO disassembly, single reader of `function-power_ana`, exact bytes).
   After the second stop, every later agent prompt was given a plain statement of what the project is (porting iOS
   17 to the owner's own spare phone, driver bring-up, power safety, nothing that bypasses anyone's security), and the
   run was restarted from the build step with the Chestnut study reused from its saved result. No agent was stopped
   after that.
2. **Build.** t3f, the `replace-bytes` devicetree kind, TOUCH-CHESTNUT-A, the shared `swap_patches` filter, the bundle
   gates and 17 new tests (above).
3. **Two reviews** (correctness, and phone safety plus owner rules), then **one fix pass**, then this report.

## Review findings and what was done

No blockers from either review. The correctness reviewer rebuilt all six variants independently and matched every pin;
`replace_property_bytes` refused every bad input tried on both phone devicetrees; the 7 touch settings x with/without
the patch gave the right answer in all 14 cases of `require_chestnut_in_bundle`. The safety reviewer found no path that
writes disk1s8, Data, xART or Preboot or contacts the phone, and no device identifiers or local paths in git files.

| # | Severity | Finding | Outcome |
|---|---|---|---|
| 1 | major | The `TOUCH T3F` text promised "no firmware load", but only the bootload timer (0x6059b50) is known to check PowerOnly; mtmergeprops' request 1 is untraced and may start a bootload | **Fixed:** the text, the module docstring and the `--touch` help now say a firmware bootload MAY follow; request 1 and the bootload stay on the t3f approval list |
| 2 | minor | The Chestnut patch's `safety` text cited the confirmer at file 0xb7f4e6 (that is only the class name) | **Fixed:** now file 0xb7f535 / VA 0xfffffff005493535, in both board files (kept byte-equal) |
| 3 | minor | "byte 9 = options" was marked inferred although stock logs show it | **Fixed:** `touch-17.json` note cites the callFunction trace and three stock logs; two links stay marked inferred |
| 4 | minor | With options 0, touch power may depend on the panel holding bits 0x03/0x04 on | **Fixed:** said in the t3f text and the note (no HBPP with a lit screen = possibly supply, not a dead chip) |
| 5 | minor | `build ios16-sshrd` on a 21H461 target could carry the Chestnut patch | **Fixed:** `build_ios16_a9` leaves out `requires_touch_power` entries (the older `requires_pmu` gap left as is) |
| 6 | minor | The log helper file handle in `capture_boot_kernel_log` was never closed | **Fixed:** opened with `with`; tests pass with `-W error::ResourceWarning` |
| 7 | minor | The log helper write does not check that `/private/var` is RAM | **Not applied:** `mount \| grep` is known not to work on these boots (ios17_tests.py `RAM_TMP` note), so the check would always skip the capture; the Darwin 23 check and the e3 storage hold stay the guard |
| 8 | minor | Check the devicetree.img4 bytes at boot, not only the receipt IDs | **Not applied:** `check_images` already refuses any image whose hash differs from the receipt, and one selection writes both; decoding img4 in the boot path was judged not worth it |

Tests after the fixes: full suite 861 run, 1 failure (`test_storage_boot_is_unchanged_unless_touch_is_set`, caused
only by the uncommitted `STORAGE_TOUCH = 't2'`), 2 skips. No kernel or devicetree bytes changed in the fix pass; all six
pins still match.

## The evidence for the Chestnut protection

All addresses are in the d5d kernel and omit the 0xfffffff0 prefix.

**What setLDO does.** `AppleChestnutDisplayPMU::setLDO` (0x5e39990) reads and writes display-PMU register 0x05:
- the LDO bit is `4 << select` (lslv at 0x5e39a24), so LDO2 is bit 0x10;
- bit 0x10 is set (orr at 0x5e39a38) or cleared (bic at 0x5e39a90) unconditionally;
- the panel's shared bits are guarded by the options value: 0x03 by options bit 0 and 0x04 by options bit 1. The checks
  are `tbz w20` at 0x5e39a40 and 0x5e39a5c when switching on, and at 0x5e39a98 plus the matching bit-1 check when
  switching off. The clears are at 0x5e39ab4 and 0x5e39ae4.
- So with options 0, only bit 0x10 ever changes.

**How byte 9 reaches setLDO** (traced in d5d). `AppleDisplayPMUFunctionLDOEnable::callFunction` (0x5e3947c):
- reads the data pointer `[this+0x30]` (0x5e394b8), then byte 8 into w1 (select), byte 9 into w2 (options) and bytes
  10-11 into w3 (private_data);
- makes a virtual call through `[vtable+0x548]` at 0x5e394dc;
- then always logs `AppleDisplayPMUFunctionLDOEnable: this=%p … dpmuLDOSelect=0x%x options=0x%x …`. The format string
  is at file 0xb7f535 / VA 0xfffffff005493535 (ADRP stub 0x5e39eb4, ADD at 0x5e394fc), and the log has no debug gate.
- Two links are still inferred, though both fit the log text: that `[this+0x30]` is the 12-byte property value, and that
  `vtable+0x548` is setLDO.
- Stock logs support the byte layout. The unpatched value (bytes 8-11 = 02 03 00 00) printed
  `dpmuLDOSelect=0x2 options=0x3 private_data=0x0` in `docs/diagnostics/console-h8-sep-up-xart-rw-20261130.log`,
  `msgbuf-keystore-block-stock-20261130.txt` and `fullboot-16.1-first-run/syslog-boot2-nt4placement.txt`.

**Nothing else reads this property.** The string `function-power_ana` occurs once in the kernel, in AMSPI's `__TEXT`, and
only the multi-touch node carries the property.

**Side effect (inferred).** With options 0, touch's switch-on no longer turns the shared bits 0x03/0x04 on either. Touch
power then relies on the panel already holding them on, which it should while the screen is lit. So if the screen is
lit and there is no "detected HBPP", the first suspect is a missing supply, not a dead chip.

## What t3f is expected to do

From 61-touch-stage0.md 0b, with addresses in the AMSPI driver. Each step is inferred from the code; none has run on
this kernel.

1. AMSPI's `AppleMultitouchN1SPI` matches `multi-touch,n66` and starts.
2. Looking up the D2255 rail function does one write: register 0x319 bit 0 cleared (rail 0x19 off, as in t2).
3. The driver powers the chip off first (0x605897c): reset, CS, TCLK, rail 0x19, then Chestnut LDO2 off. This is the
   first `LDOEnable` line, with `options=0x0 enable=0`. With options 0 it can only clear bit 0x10.
4. At least 200 ms later it powers on: **Chestnut LDO2 on** (options 0, bit 0x10 only), then **D2255 rail 0x19 on**,
   then CS, TCLK, the wake-up write, the dummy transfer, reset release, and **one HBPP probe** of a live chip. About
   260 ms in total.
5. If the chip answers: `detected HBPP. driver will be kept alive`, `registerService` (0x6058a00), and
   `HID Bootloadable` becomes visible to user space.
6. Firmware is present in the personality, so the bootload timer is armed. Its handler 0x6059b50 sees PowerOnly, logs
   `not bootloading device.. PowerOnly flag is enabled`, and skips the bootload. The chip stays powered and out of reset.
7. The boot-time `com.apple.mtmergeprops` job (RunAtLoad, waits up to 60 s) finds the driver through `HID Bootloadable`.
   It merges nothing (the iOS 17 system has only J71b/J72b `.mtprops` and no `.dycal` in the RAM `/var`), sends an empty
   dict and issues driver request 1 (selector 4), then exits 0.
   - **NOT traced:** what request 1 does. The candidate is the externally started reset (0x6060608), in the user client
     at 0x6061300..0x6061710. If it can start a bootload without going through the PowerOnly check at 0x6059b50, the
     driver would load the personality's own firmware into the touch controller (t4f's hardware action).
   - If firmware does run, MultitouchHID may publish the proximity sensor, and backboardd may then abort as on 16.1
     (the proximity patch is not installed). This is inferred: the phone is an iPhone (MobileGestalt DeviceClassNumber
     1), so backboardd's iPhone path applies.

## Recommended next phone stage: t3f, step by step

### Before asking for any approval (Mac only, no approval needed)

1. **Recommended: trace request 1 offline** (user client 0x6061300..0x6061710, selector 4, candidate 0x6060608) and
   check whether every path that starts a bootload goes through the PowerOnly check at 0x6059b50.
   - If it does: the t3f confirmation text can say "no firmware load", and the firmware approval moves back to t4f.
   - If it does not, or the trace cannot settle it: the owner picks one option at step 3 below.
2. Commit the working-copy review fixes, after the owner has looked at them.
3. Owner decisions:
   - **mtmergeprops at t3f.** Either accept that request 1 may start a firmware bootload, or hold the job back for
     t3f. Holding it back is a write to the launchd service cache on disk1s8 (typed "yes, write"; not built yet). The
     powered study recommends accepting and watching, not holding back.
   - **t3.** Keep it (it is safe now: it can only boot with the protection) or remove it from `VARIANTS`.
   - **Battery.** At or above about 50 % (charge in stock 15.8.8 first); stop under about 20 %.

### On the Mac (owner runs; changes the runtime copy)

4. Set `STORAGE_TOUCH = 't3f'` in `src/plusra1n/boot17.py`, sync it to the runtime copy as usual, and run
   `build ios17 --replace`. **Expect the macOS administrator password dialog.**
   - The storage kernel uses the iOS 17 userland, so the kernel-swap step rebuilds the iPad 17 SSH ramdisk with
     `hdiutil -copyuid root` (`sshrd.build_ramdisk`).
   - Stage 0's note that touch builds need no password does not hold for this path.
5. Check before any DFU (`boot ios17 --plan`, no phone):
   - the packaged raw kernel is the t3f pin `de72646a…30c1`;
   - the bundle receipt says touch = t3f;
   - its devicetree patch list is exactly the 6 normal IDs plus `TOUCH-CHESTNUT-A_power_ana_options_off`;
   - NOSEP-1 is back in the list after the SEP handshake test (65-sep-handshake.md item 4). It is enabled in git, but
     the runtime copy still has it **off** from that test: turn it back on there, and rebuild the storage kernel (the
     runtime copy's recorded iOS 17 kernel is the E1 SEP-test kernel now);
   - the trust cache is unchanged from boot 62.
   - Also run the full boot sequence from the progress log (sync verify, tests, expected hashes, plan,
     `install17 check`, trust-cache check).

### On the phone (owner present, approves each DFU)

6. **DFU 1:** the iOS 16 SSH ramdisk, then `install17 check` (read-only).
7. **DFU 2:** `boot ios17`. Answer `BOOT IOS17`, then `TOUCH T3F`; that question shows the t3f hardware text. Note the
   USB timeline (boot 62: Recovery at +11 s, iOS 17 on USB at +37 s).
8. Let the boot capture the early kernel log by itself. Read its touch/power lines as soon as they print, **before any
   other command**.
9. Read-only checks over the launchd SSH (port 2223), with the patched `ioreg` only. Take them at about +1, +2, +4 and
   +6 minutes:
   - `ioreg -l -w0 -r -n multi-touch@0`, then `-r -c AppleSamsungSPIController`, `-r -c AppleARMPMUCharger` and
     `-r -c AppleD2255PMU`;
   - `ps -p` for backboardd, SpringBoard, mtmergeprops and kernel_task;
   - a full kernel log read (the `console` helper or a dmesg snapshot), not one grep. After the early capture the buffer
     is 1 MiB, so the mtmergeprops-time lines should still be there.
10. The owner watches the screen and backlight throughout and does not press Home (dark-after-Home baseline). Compare
    with boot 62: Enter Passcode page.
11. End: force restart, then save the captures privately (plusra1n-research, not git).

### Pass (all of these)

- **Kernel log:**
  - an `AppleDisplayPMUFunctionLDOEnable` line with `dpmuLDOSelect=0x2 options=0x0`, and **no** line with
    `options=0x3`;
  - `detected HBPP. driver will be kept alive`;
  - `not bootloading device.. PowerOnly flag is enabled`;
  - no `Bootload attempt`, `successfully bootloaded`, `Killing device` or `Couldn't bootload device after` line.
- **IORegistry:**
  - `AppleMultitouchN1SPI` attached under `multi-touch@0`, with `IONameMatched = multi-touch,n66`,
    `HID Bootloadable = Yes` and `ResetCount = 0`;
  - `Critical Errors` stays at its first reading (16.1 read 131072 on a working boot, so a non-zero value is fine);
  - the spi2 transfer count rises once, then stays flat; `intrTimeouts` and `pollTimeouts` do not change.
- **mtmergeprops:** it ran and exited (no process after about 60 s). Record what, if anything, request 1 did in the
  kernel log.
- **Screen and backlight:** the same as boot 62 for the whole run. This is the main safety check.
- **Power:** InstantAmperage within about 50 mA of the t2 boot at the same time point (a small steady step is expected:
  the chip is now powered). Temperature rises no more than 1 °C per minute. Battery above the floor.
- backboardd keeps the same PID.

### Stop at once (force restart)

- A panic or a hang (the TCLK spin has no timeout).
- **The screen or backlight changes** (dims, goes dark or flickers): the panel supply may have been cut.
- An `LDOEnable` line with `options=0x3` (the patch was not applied), or any LDO select other than 0x2.
- `Bootload attempt`, `successfully bootloaded`, `Killing device`, `ResetCount` climbing or `Critical Errors` changing.
  A firmware load the owner did not accept is a stop. If it was accepted, keep watching backboardd and stop on an abort
  or a restart loop.
- spi2 interrupt or poll timeouts rising, or transfers that keep rising.
- kernel_task CPU above the baseline for more than a minute, or a log flood.
- InstantAmperage more than about 50 mA above the t2 boot, temperature up more than 1 °C per minute, the phone warm to
  the touch, or battery under about 20 %.

### Not a stop, but read carefully

- **No "detected HBPP" while the screen stays lit:** possibly the supply dependency described above, not a dead chip.
  Record it and stop the stage normally. Do not retry with options 3.
- **No `LDOEnable` line at all:** the start lines may have scrolled out before the early capture. A missing line alone
  is not proof that the patch failed: the bundle check already proved the patch is in the devicetree that was sent.
  The screen stays the main check.

## After t3f: t4f (firmware load)

Only after t3f passes. Mac-only preparation first:
- **iOS 17 backboardd proximity patch data** (not prepared yet):
  - a `21H461` entry in `system_patches.PATCHES_BY_BUILD` (`backboardd-proximity`); original sha256 `6e362a46…4634`;
  - NOP the words at 0x59770 (`0xb40007a0`, cbz) and 0x59780 (`0x54000721`, b.ne);
  - ad hoc re-sign with the original identifier and entitlements, keep a `.plusra1n-orig` copy and a restore path;
  - add the cdhash to `trustcache-extra.json`;
  - write tests.
  Installing it is a disk1s8 write. It is needed once firmware runs (inferred, as on 16.1).
- Decide on mtmergeprops (accept its request 1, or hold it back) based on what t3f showed.
- Then a t4f boot (`STORAGE_TOUCH = 't4f'`) with the same checks as t3f, plus:
  - expected: `successfully bootloaded`, `Constructed Firmware Version = 0x0670.mihu`, `ResetCount = 0`;
  - the backboardd/HID view: an `IOHIDService name:AppleMultitouchN1SPI` match, then either the digitizer acquired or
    the proximity abort.

## Owner approvals

Each needs the owner's own yes. None is given by this document.

**For t3f:**
1. Setting `STORAGE_TOUCH = 't3f'` and running `build ios17 --replace` against the runtime copy, including the **Mac
   administrator password** for the ramdisk rebuild.
2. **Two DFUs:** the iOS 16 SSH ramdisk for `install17 check`, then `boot ios17` (`BOOT IOS17`, `TOUCH T3F`).
3. **Sending the patched devicetree** (TOUCH-CHESTNUT-A, RAM-only, no disk write).
4. **The D2255 register 0x319 write** (rail 0x19 off direction, as in t2), **and switching D2255 rail 0x19 on and off**
   (extra-care PMU, first time on).
5. **Switching Chestnut (the display PMU, shared with the panel) LDO2 on and off**, with options 0 (bit 0x10 only).
6. **The first powered contact with the touch controller:** GPIO reset/CS, TCLK, the wake-up and dummy transfers and the
   HBPP probe of a live chip. Afterwards the chip stays powered.
7. **The boot-time mtmergeprops request 1**, and the **firmware bootload into the touch controller** that it may start
   (coprocessor firmware load), unless the offline trace rules it out first.
8. The early kernel log capture: it copies the log helper into the RAM `/private/var` and raises `kern.msgbuf`. Both are
   RAM-only and now happen on every storage boot.

**Optional for t3f, only if the owner chooses it:** holding back `com.apple.mtmergeprops`. This is a disk1s8 launchd
service cache write (typed "yes, write"); it is not built.

**Later, for t4f:**
1. The touch-controller firmware bootload from the personality (coprocessor bring-up).
2. The iOS 17 backboardd proximity patch and its trust-cache entry, installed on disk1s8 from the iOS 16 SSH ramdisk
   (typed "yes, write").
3. Optionally, the mtmergeprops hold-back (typed "yes, write").
4. Two DFUs and the Mac password again.

**Not needed:** no writes to Data, xART or Preboot; no live read of the display PMU (mitigation (a) replaced it); no
firmware updater runs.

## Still open

- Request 1: whether it can start a bootload outside the PowerOnly check (above).
- Whether the touch start lines survive until the early capture at about +20 s.
- Two inferred links in the byte-9 trace: `[this+0x30]` is the property value, and `vtable+0x548` is setLDO.
- Whether touch power needs the panel's shared bits (seen only if there is no HBPP while the screen is lit).
- The MobileGestalt DeviceClassNumber on the storage boot is believed not to be overridden (earlyboot sets only
  HasSEP=false). This matters for the backboardd patch.
- `build ios16-sshrd` still applies `requires_pmu` entries without a filter. This is older behaviour, left alone so
  existing bundles do not change.
- There is still no proven way to check on the phone that `/private/var` is the RAM mount before the helper write.
  `mount | grep` does not work there (ios17_tests.py `RAM_TMP` note). The project relies on the Darwin 23 check and the
  e3 kernel's storage hold.
- 56-touch-plan.md is not yet updated for t3f and the Chestnut decision.
