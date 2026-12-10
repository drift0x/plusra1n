# Touch Stage 0: offline results on the d5d kernel (iOS 17 EXPERIMENTAL)

Date: 2026-12-10. Plan: `docs/ios17-logs/56-touch-plan.md`. Nothing in this stage touched the phone. Nothing was written
to disk1s8, nothing was committed, and no build needed the Mac's administrator password.

## In plain words

- **What was built.** The project can now build five touch kernels (t1, t2, t3, t4, t4f). They sit on top of the d5d
  display kernel that boots cleanly today (with the GPU fix from boot 60). Each one changes only the kernel's list of
  driver "personalities" in RAM: it adds the iPhone 6s Plus touch entry, copied from the phone's own iOS 16 kernel. No
  kernel code bytes change. None of the five has been booted.
- **Normal boots are unchanged.** `STORAGE_TOUCH` is `None`, so `build ios17` and `boot ios17` still make and send the
  plain d5d kernel. New guards stop a touch kernel from reaching the phone unless the build was asked for it, and a touch
  boot asks a second, stage-named question (for example `TOUCH T1`) before the DFU.
- **Every Stage 0 question has an answer.** No Stage 0 stop condition was hit. The touch driver code in d5d is
  byte-identical to d5c, so every address in the plan still holds.
- **Stage 1 (t1, matches nothing) is ready.** It needs only your OK for the two DFUs.
- **Stage 2 (t2) is ready offline.** It needs your OK for one PMU register write and for the first contact with the touch
  controller (clock, reset and chip-select lines, and 3 short SPI transfers to a chip that is probably unpowered). It does
  not touch the display PMU (Chestnut).
- **The plan needs four changes before Stages 3 and 4** (details in "Plan changes"):
  1. t3 as written cannot keep the touch chip powered without firmware.
  2. Turning the touch power off through Chestnut can also cut the panel's shared supply bits if iBoot left LDO2 on.
  3. mtmergeprops reads only `*.dycal` files from the `/var` folder, so the firmware file must be renamed.
  4. The boot-time mtmergeprops job fires on its own once the driver is waiting for firmware.

## What was built (Stage 0a)

Code (uncommitted):
- `src/plusra1n/kernel_touch_17.py` (new): the personality writer (no `ID`/`IDREF`, integers `size="64"`, like the donor),
  the donor pin, the variant maps, input and output gates, the name scan, the devicetree check, the boot guards
  (`recorded_touch`, `require_touch_allowed`, `touch_confirmation`).
- `profiles/targets/n66ap-21H461/touch-17.json` (new): input, donor, firmware, segment, xref, name-match, power and
  devicetree pins, and the output sha256 of each variant.
- `tests/test_kernel_touch_17.py` (new, 34 tests).
- `kernel_ios17.py` (`touch=` applied last, after display and the other e3 patches, before LZSS), `cli.py`
  (`ios17-kernel --touch`), `boot17.py` (`STORAGE_TOUCH`, build and boot guards, the second confirmation), `sshrd.py`
  (the kernel-swap builder refuses a touch kernel unless the storage build allows that variant; `boot ios16-sshrd
  --kernel-from` refuses every touch kernel), `tools/derive_tsmc_target.py` (the other board never gets the touch profile).

Base: the booted d5d raw kernel, sha256 `f87d94ecfb5ceab940343c8fb5bb7dd80959c6d1e597bed3603d14341bb5a30a`. The pipeline's
own recorded d5d kernel stage has the same raw sha256, so the pipeline output and the booted kernel are the same file.
The old d5c pin (`f8663e0f…`) is no longer accepted.

| Variant | Change to the donor `AppleMultitouchSPI - C1,N66` | Output raw sha256 | XML growth | Free after |
|---|---|---|---|---|
| t1 | IONameMatch -> `['multi-touch,n66-dry']` | `4aa26589dcf9730960afedfadd5d592aaba15afa366320ad5c03f9f1e33d764e` | 1590 | 147016 |
| t2 | + `SurrenderPowerControl = true` | `568734b2555c6e7ac4bc71575a411656acb4fb538421ae3f802ff457828e2dc0` | 1625 | 146981 |
| t3 | + `PowerOnly = true` | `0685f46ab0b98ba009ae6e1ab70c0ea66927916defa4d450ac1c94ab03f90952` | 1613 | 146993 |
| t4 | none (donor verbatim) | `2b091364337e2d5fc78ced12ea8fa75568beb4e742a292260907da7c7ea85b3a` | 1586 | 147020 |
| t4f | + the 5 `C1F5C,1` keys of the stock N66.mtprops | `1776fba087cd6d063b6c038bbbdaa1871dc662cd4ddd340c2e8349d86b0f83e4` | 114929 | 33677 |

All five are 45432832 bytes, the same as the base. They were rebuilt after the review fixes and match the pins.

Input gates (all pass on d5d):
- AMSPI 7150.1 with `IOKitPersonalities = {}`. Segment digests unchanged from the plan: `__TEXT` 0xfffffff0054f61c0
  `e303500f…`, `__TEXT_EXEC` 0xfffffff006058000 `512cc106…`, `__DATA_CONST` 0xfffffff006e27740 `ae899ad9…`.
- String xrefs: SurrenderPowerControl at 0x605c524, 0x60646f0, 0x6064728; PowerOnly 0x6058744; mt-merge-personality
  0x605fc10; function-power_ldo 0x605c47c, function-power_ana 0x605c490, function-clock_enable 0x60654e8 (all
  0xfffffff0…).
- `mtouch-hold` once and `multi-touch` zero times in the prelink XML. Name scan of the base: `multi-touch,n66`, `2`,
  `multi-touch,n66,2` and `multi-touch` match nothing; `mtouch-hold` matches only AppleSPUControl.
- The AppleARMSPIDevice personality list is the pinned five. AMSPI is the only kext naming the three power functions.
- D2255 rail row 0x19 at 0xfffffff00599ebce + 0x19*12 = `000000000000000019030100`.
- `__PRELINK_INFO` free space on d5d: 148606 bytes (149055 on d5c; MAXSRC made it smaller). The `__info` section spans the
  whole segment (0x30c000 bytes).
- Donor: SPIN66 5100.27 from the iOS 16 iPhone 7 bootstrap kernel (same file pin as `kernel_d2255_17`); canonical dict
  sha256 `f108be72…ae00`; no `Placement`, `PowerOnly` or `SurrenderPowerControl`.

Output gates (all pass for every variant): size unchanged; changed bytes only inside `__PRELINK_INFO` (from file offset
0x287e12f to the end of the new XML, which ends inside `__info`); ID/IDREF counts unchanged (836 / 11746); ElementTree,
`kc.plist` and `plistlib` parse it; prelink entry count unchanged; the plist differs only in
AMSPI.IOKitPersonalities = donor + variant map; the SPI-device personality list is the pinned five plus AMSPI `C1,N66`.
Name scan: t1 matches only `multi-touch,n66-dry`, which no devicetree node offers; t2-t4f match only through
`multi-touch,n66`. Both phone devicetrees (the iOS 16.1 one the storage boot ships, and 16.7) have exactly one node,
`/device-tree/arm-io/spi2/multi-touch`, offering any touch name, and none offers the dry name. The build refuses its own
outputs and any other base.

Tests: the touch module ran 34 tests, all OK. The full suite ran 841 tests, OK (skipped=2; both skips predate this work
and need the 15.8.8 DeviceTree extracted).

## Stage 0 answers

| Item | Question | Answer | Go / no-go |
|---|---|---|---|
| 0a | Build and gate t1-t4 (and t4f) on the pinned base | All built and gated on d5d (above) | GO |
| 0b | N1SPI start path | Answered below. IRQ is edge-triggered, so the plan's stop is not hit | GO for t1, t2. t3 must be redesigned |
| 0c | PMGR TCLK path vs 16.1 | Same single register as 16.1, inside the A9 PMGR block | GO for Stage 2 (clock side) |
| 0d | Chestnut setLDO | No underflow; but a disable can clear the panel's shared bits if iBoot left LDO2 on | GO for t2 (no Chestnut call). NO-GO for t3/t4 with stock options until mitigated |
| 0e | D2255 rail table and rail-function init | Identical to 16.1 and 15.8.8; init does one write to 0x319 | GO, the write needs approval |
| 0f | Shared cache, backboardd, mtmergeprops | Family 92 supported; prox patch probably still needed; two plan defects | GO, with plan changes |

### 0b: the touch driver's start path (d5d addresses, 0xfffffff0 omitted)

Base start 0x605860c, in order:
1. Sets `HID Bootloadable = true` (0x6058670); never cleared. It is visible to matching (and so to mtmergeprops) only
   after `registerService` (0x6058a00), which happens only if the HBPP probe succeeded.
2. Looks up the power functions (0x605c430): `function-power_ldo`, `function-power_ana`, `function-power_mamba`.
3. Reads `PowerOnly` (0x605873c..0x60587a4) and `BootloadOnly` from the driver's own properties (the personality;
   inferred from standard IOKit init).
4. Powers the device **off** first (0x605897c), because init assumes it is on.
5. Creates and enables the interrupt (0x60589b4). **Edge-triggered, verified**: devicetree flags 0, and
   `AppleGPIOICController::getInterruptType` 0x61f1b84 returns 0 (edge). The handler 0x60593a4 does nothing while the
   device is off, in reset, or without firmware. So no interrupt storm.
6. `finishStarting` (Z2 0x6064b6c): power on, then the HBPP probe.

Power order. Off: reset assert, 1 ms, CS off, TCLK off, then D2255 rail off (0x605c6fc), then Chestnut LDO2 off
(0x605c730). On: at least 200 ms after the last off (0x60657e0); **Chestnut LDO2 on first** (0x605c678), then the D2255
rail; then 5 ms, CS on, TCLK on, 15 ms, a 2-byte wake-up SPI write plus 10 ms (reset still asserted), a 16-byte dummy SPI
transfer, reset release plus 15 ms, another 15 ms, then **one** 16-byte HBPP probe with no retry (0x6066108). About
260 ms in total. `setPowerEnabled` calls the power functions even when the state does not change (inferred risk for
Chestnut counts; see 0d).

PowerOnly. Its only reader is the bootload timer handler 0x6059b50 ("not bootloading device.. PowerOnly flag is
enabled"). It does not stop any of the power-offs (0x6058b10, 0x6064c38, 0x605d050). **Without firmware the bootload timer
is never armed**, and finishStarting powers the device off right after a successful probe (0x6058b10). So the plan's t3
(PowerOnly, no firmware) gives only the ~45 ms power-on around the probe, the same as t4 before a merge. "PowerOnly flag
is enabled" cannot appear without firmware.

Retries. 3 attempts per round; each round ends in `killDevice` (ResetCount + 1) and a reset-line pulse. N1 has **no power
cycles** (its resetDevice 0x6065288 only pulses the reset GPIO). If never bootloaded, at ResetCount 15 it logs "Couldn't
bootload device after %u tries", powers off and terminates (0x605cffc..0x605d074): at most 45 attempts and 14 pulses.
Without firmware there are no attempts at all.

Waiting for firmware. With no firmware the driver powers off and waits forever: no timer, no timeout. A merge through the
user client (0x6061300..0x6061710) only loads firmware into the bootloader; something else must start the bootload
(inferred: mtmergeprops' driver request 1, or a power-management "on").

Own firmware (t4f). Yes: the bootloader reads `Constructed Firmware` from the driver's own properties when
`PreconstructedBootloadPacketType == 'Z2'` (0x606a158..0x606a24c), each image at most 64 KiB (N66: 65376 and 18572 bytes
fit). t4f already carries that key (it is one of the 5 `C1F5C,1` keys). With firmware present, a bootload follows 1 ms
after finishStarting.

SurrenderPowerControl (t2). Stored at [+0xa5e]; Z2 callPowerFunction 0x6064da4 then logs "**LYING** about setting power
state" and calls **neither** the D2255 nor the Chestnut function. Still runs: reset, CS and TCLK toggles, 3 SPI transfers,
the delays. After the expected failed probe: reset left asserted, CS off, TCLK off, the interrupt removed, start fails.

### 0c: the touch clock (TCLK)

`function-clock_enable` (`TCLK` 8, 100, 0x8000) resolves to `ApplePMGR::enableTouchClock` 0x5ac3e28: enable (1, 8 us,
divider 732), disable (0, 100 us, 0). It touches **one 32-bit register**: PMGR memory index 0 (0x20E000000, length
0x100000) + 0x78000 = 0x20E078000, which Apple's assert string names `PMGR_TOUCH_CTL`. The offset is bounds-checked
against the 1 MiB map. The whole chain is instruction-identical to the iOS 16.1 kernel after normalizing addresses (16.1
also uses 0x78000); the only differences are the audited +8 class-offset and vtable shifts of the transplanted ApplePMGR.
Caveat, same as 16.1: enable and disable spin on bit 18 with no timeout, so the failure mode is a hang, not a stray write.
Looking the function up writes nothing.

### 0d: Chestnut (display PMU) LDO2

- `LDOEnable::init` stores values only; looking up `function-power_ana` does no I2C.
- `setLDO` 0x5e39990 reads register 0x05. LDO2 is bit 0x10. Option bit0 controls shared bits 0x03 (counter [+0x9a]),
  option bit1 the shared bit 4<<[+0x98] (counter [+0x99]). [+0x98] is never written, so it is 0 and the bit is 0x04.
- No underflow: a disable with a counter already at 0 leaves the shared bits alone.
- **Correction to earlier notes:** `handleStart` 0x5e39814 seeds both counters from register 0x05 at boot. If iBoot
  left LDO2 (0x10) on, touch's enable is a no-op that adds no count, and a later touch disable clears 0x10 **and** the
  shared bits 0x03 and 0x04 in one write (0x5e39ab4, 0x5e39ae4). That could take the panel's supply (dark screen,
  inferred). Stock 15.8.8 and 16.1 ramdisk logs show the driver turning LDO2 off about 2 ms after "detected HBPP", so this
  disable really happens in t3/t4.
- Every call logs `AppleDisplayPMUFunctionLDOEnable: … dpmuLDOSelect … options … enable= result=` (format 0x5493535). This
  is the reliable observer in every stage.

### 0e: D2255 rail 0x19

The 29-entry rail table is byte-identical in d5d, 16.1 and stock 15.8.8. Rail 0x19 = register 0x319, mask 0x01. Creating
the rail function (init 0x6b83e44) with options 02 calls `_setLDO(0x19, 0, 0, off)` (0x6b83ec4): one read of 0x319 and an
**unconditional** write with bit 0 cleared. AMSPI does this lookup (0x605c484) before it reads SurrenderPowerControl, so
**t2 also makes this one write**. Rail 0x19 has no other consumer in the live devicetree. If the rail is already on from
iBoot, the write turns the touch chip off (the safe direction). Option bit7 (placeholder) would make the rail log-only
with no hardware access (inferred from code; not built). The `_setLDO` log line is gated by a flag that was not traced and
has never appeared in any captured log, so the plan's stop signal "any _setLDO index other than 0x19" may never print.

### 0f: userland

- MultitouchSupport 7150.1 explicitly supports family 92 with N66's own sensor size 6836 x 12153 (0x205440d28).
- MultitouchHID publishes the proximity usage 0xFF00/8 when the kernel's `Sensor Region Descriptor` has a type-3 region
  (0x21aa97c9c); 16.1 N66 had one. Prox calibration has nothing to do with it, and MultitouchHID has no `Placement`
  string, so there is no RAM-only userland way out (inferred: the descriptor comes from the controller firmware).
- backboardd 21H461 still drops a prox service with no top `Placement` (cbz 0x59770, b.ne 0x59780), and the dropped entry
  still becomes NSNull and crashes `_applyUIMode:toWrappers:` like 16.1. The plan's NOP patch is right, but needed only if
  the phone is treated as an iPhone class (deviceClass 0). Passive check on any base boot: the backboardd line
  `UI sensor configuration: …`.
- The touch service qualifies as the main-screen digitizer with no patch (page 13 usage 4, Built-In, DisplayIntegrated),
  given the kernel publishes `MT Built-In` as on 16.1.
- mtmergeprops: matches `HID Bootloadable = true`; merges `*.mtprops` from `/usr/share/firmware/multitouch/`, then
  overlays **only `*.dycal`** from `/var/mobile/Library/Application Support/Multitouch/` (0x1000042d0). Then it opens the
  user client, sets the dict and issues driver request 1 (selector 4). With no matching key it still sends an empty dict
  and request 1, then exits 0. With no driver in 60 s it exits 0. It is never relaunched after a 0 exit.

## Stop conditions

None of the plan's Stage 0 stops was hit: every gate passes; 0c found the same PMGR register as 16.1; 0b found an
edge-triggered interrupt, so the "level IRQ before power" stop does not apply. One gate result is a NO-GO for later
stages only: t3/t4 with the stock Chestnut options (0d).

## Plan changes (for the owner to approve)

1. **t3 redesign.** PowerOnly without firmware cannot hold power. Choose: (a) drop Stage 3 and accept t4's brief
   probe-time power-on as the first powered test, or (b) a new "t3f" = t4f + `PowerOnly` (firmware in the personality,
   bootload skipped, device left powered and out of reset; inferred from the code path, not built yet).
2. **Chestnut before any powered stage (t3/t4).** Either mitigation (a), changing touch's `function-power_ana` options
   `03` -> `00` in RAM (`4e000000454c706402030000` -> `4e000000454c706402000000`, so touch only ever toggles bit 0x10),
   which needs a new equal-length replace-bytes kind in `devicetree-patches.json` (not implemented); or learn register
   0x05 at boot (a read-only I2C read of the display PMU, which is Chestnut contact and needs its own OK). Weak evidence
   you may remember: on the stock 15.8.8 / 16.1 SSH ramdisk boots, did the screen stay lit after about 48 s?
3. **Firmware route rename.** Copy N66.mtprops into the tmpfs `/var` Multitouch folder (create it first) **as
   `N66.dycal`**, then run `/usr/libexec/mtmergeprops` by hand. Under its own name it would be ignored.
4. **Boot-time mtmergeprops.** Its RunAtLoad job sends driver request 1 on its own to any driver that publishes
   `HID Bootloadable` within 60 s. In t2 that cannot happen unless the probe unexpectedly succeeds. For t4, decide whether
   to hold the job back (a launchd cache write on disk1s8, typed "yes, write") or accept that it uses the one automatic
   merge with an empty dict.
5. Optional: a t2 with no D2255 write at all, by changing touch's `function-power_ldo` options `02` -> `82` (placeholder)
   with the same new devicetree patch kind. Not built.
6. Small follow-up: the `t3` text in `STAGE_HARDWARE` (`kernel_touch_17.py`) still describes the old t3 (rail held on);
   update it when t3 is redesigned.

## Stage 1: t1 dry name

What it is: the touch personality is present but matches no node. Expected hardware activity: none.

Owner needs to:
- Set `STORAGE_TOUCH = 't1'` in `src/plusra1n/boot17.py` and run `build ios17 --replace` (rebuilds the kernel with touch
  t1, then the bundle). No phone, no Mac password (the kernel-swap and storage builds have no admin dialog; only
  rebuilding the iOS 16 SSH ramdisk itself would ask).
- Approve **two DFUs**: the iOS 16 SSH ramdisk for `install17 check`, then `boot ios17`. The boot asks `BOOT IOS17` and
  then `TOUCH T1`.
- Battery at or above about 50 % (charge in stock 15.8.8 first); stop under about 20 %.
- No PMU, Chestnut or touch-controller approval is needed.

Before the boot: the full sequence (sync verify, tests, expected hashes, plan before boot, `install17 check`, build and
trust-cache check), and check that the packaged raw kernel equals the t1 pin `4aa26589…764e`. Read checks over the
launchd SSH (port 2223), patched `ioreg` only.

Pass: identical to a d5d base boot: `multi-touch@0` has no child and its SPI `Stats` stay zero; no AppleMultitouch kernel
lines; no `AppleDisplayPMUFunctionLDOEnable` line with `dpmuLDOSelect=0x2`; mtmergeprops logs "Driver did not appear
after 60 seconds" as on the base; the screen matches the base (passcode page or Hello screen) at the same time points.
Limit: proves "no harm", not that the personality was registered.

Stop (force restart): a panic; any AppleMultitouch line or SPI count above zero; the screen differs from the base; any
common stop signal from the plan.

## Stage 2: t2 SurrenderPowerControl

Only after Stage 1 passes. What happens (from 0b/0c/0e): the driver attaches to `multi-touch@0`; one D2255 read-modify-
write of register 0x319 (bit 0 cleared, rail 0x19 off direction) when the rail function is created; GPIO 0x4b reset and
0x2c chip-select toggles; TCLK on and off through `PMGR_TOUCH_CTL` (0x20E078000); 3 SPI transfers (wake-up, dummy, HBPP
probe) to a chip that is probably unpowered; then "Could not detect HBPP" and start fails. No Chestnut call.

Owner needs to approve:
- Setting `STORAGE_TOUCH = 't2'` and `build ios17 --replace` (no phone, no Mac password).
- **Two DFUs** (iOS 16 SSH ramdisk for `install17 check`, then `boot ios17`, which asks `BOOT IOS17` then `TOUCH T2`).
- **The D2255 register 0x319 write** (extra-care PMU; off direction; the only consumer of rail 0x19 is touch). Or, if
  you prefer zero D2255 writes, approve building option 5 first.
- **The first touch-controller contact**: GPIO reset/CS toggles, the TCLK enable, and the 3 SPI transfers (coprocessor
  go-ahead). Driving these lines into an unpowered chip can back-power it slightly through its pins (low risk, inferred).

Pass: in the kernel log, "**LYING** about setting power state" and "Could not detect HBPP. Returning false from
finishStarting()", about 260 ms apart at most; spi2 / `multi-touch@0` transfer count rises by about 3 and then stays flat;
`intrTimeouts` and `pollTimeouts` unchanged; no `AppleDisplayPMUFunctionLDOEnable` line; screen, current and temperature
as on the base; mtmergeprops times out after 60 s as on the base.

Stop (force restart at once): a panic or a hang (the TCLK spin has no timeout); "detected HBPP" (unexpected on an
unpowered chip; it would also wake the boot-time mtmergeprops); any `AppleDisplayPMUFunctionLDOEnable` line; SPI or
interrupt counts still rising; any `Bootload attempt`, `Killing device` or `ResetCount` change; InstantAmperage more than
about 50 mA from base or temperature up more than 1 C per minute; screen or backlight change; battery under about 20 %.

## Evidence

Kept privately (plusra1n-research, `ios17/2026-12-10-touch-stage0/`, and the session scratch), not in git: the built
kernels and records, the annotated AMSPI, GPIO, PMGR, Chestnut and D2255 disassembly, and the re-run scripts for 0c-0e
(`verify_0cde.py`) and 0f.
