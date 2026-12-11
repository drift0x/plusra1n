# Plan 70: input lag, and a 600 MHz CPU pin (iOS 17 EXPERIMENTAL)

Date: 2026-12-10. Follows 69-touch-stage5-prox.md (touch works, input laggy). Everything below was read-only analysis
of the code, the booted kernel and boot 69's logs, done as a review workflow: four investigations (CPU clock, second
core, userland load, HID timing), each key claim checked again by a separate verifier. Marks: PROVEN = read in code or
a log; SUPPORTED = consistent evidence, not measured; GUESS.

## Findings

**1. The likely cause is CPU starvation of the HID delivery path (about 70 %, SUPPORTED).**
- During drags the touch data comes at about 92-98 events/s, a normal rate, but in bursts with gaps of 43-631 ms and
  small steps inside each burst: captured on time, delivered late (hidwatch.txt, e.g. :1553, :2427). `hidwatch` logs
  only its callback time (hidwatch.c), so capture time is inferred.
- The owner saw the same lag in SpringBoard, so it is not only `hidwatch` (69).
- The CPU runs at 396 MHz (PROVEN: sd52a.txt:25, 1892.2M cycles in 4.779 s) on one core (`cpus=1 wfi=0`, iBEC patch
  IB17-2). The CPU domain has 7 states, 396/600/912/1200/1512/1800/1848 MHz at 606-1125 mV (ioreg52.txt:615). No CLPC
  driver is loaded, so nothing raises the speed (53-triage-plan.md:56-63).
- CPU load during a touch session has never been measured (no spindump on boot 69).

**2. Crash and stackshot churn adds to it (about 50 % that it matters, SUPPORTED/GUESS).**
- bluetoothd started 53 times, about every 10.6 s, from 79.7 s to 661.9 s (PROVEN). Each run ends in a stackshot
  report (`stacks+bluetoothd-*.ips`, written through osanalyticshelper). Correction (2026-12-10, hold-back review): it
  exits with status 1 (27-bbd, 28-gpudisp), not `abort()`; no bluetoothd crash report exists. A stackshot cost
  osanalyticshelper about 2.3 s of CPU on an earlier boot (SUPPORTED, sd56b).
- cryptexd crashes on a NULL boot chip in libimage4 (PROVEN); DumpPanic traps about every 2 minutes (PROVEN).
- Batching continued after the last cryptexd and DumpPanic reports, so they do not explain it alone.

**3. Touch firmware or SPI path: about 10 %, unmeasured.** No SPI counters were read on boots 68-69.

**Correction:** the 24.9 s gap in the `hidwatch` log (t 64.1-89.0 s) was mostly a display sleep (kernel ≈ 497 s, touch
LDO off), not lag. Phone-clock mapping: kernel time ≈ t + 425.7 s (PROVEN against the crash times).

## The pin: how it works in this kernel (PROVEN, static, booted kernel raw `1776fba0`)

- `ApplePMGRCPUFixedFreq=<MHz>` is Apple's own boot-arg. AppleS8000PMGR reads it per perf domain (0xfffffff005abed14)
  and stores the chosen state; `_handleCPUPerfRequest` (0xfffffff005ac0da0) applies it.
- `cpus=1` does not block it: one CPU in one cluster passes the topology gate (0xfffffff005ab4118). This answers item 1
  of 53-triage-plan.md.
- The write goes to `AppleS8000PMGR::setPerfState` (0xfffffff006a3d094): the state number into the CPU speed request
  register. It waits on bit 31 with no timeout. The kernel has no SMC or HVC instruction, so the missing EL3 monitor
  is not involved.
- 600 MHz = state 1 at 640 mV; 912 MHz = state 2 at 750 mV (Apple's "nominal-performance1").
- The selection loop (0xfffffff005aaf91c) takes the smallest table state at or above the request: 397-600 gives 600,
  601-912 gives 912, 1-395 gives 396, 0 clears the pin, anything above 1848 gives 1848 MHz at 1125 mV.
- The name is matched exactly (case-sensitive). `PE_parse_boot_argn` (0xfffffff00787fad8) reads a leading `0` as octal
  and copies a value it cannot parse as a number into the 4-byte field, which then reads as millions of MHz. Boot-args
  are split only on space, tab and NUL.
- **Hazard:** a typo such as `6000`, `0912`, a non-ASCII digit or an invisible character after the value would run the
  top state with nothing managing heat.
- The driver publishes the MHz it selected (not the request) as the registry property `ApplePMGRCPUFixedFreq` on
  AppleS8000PMGR (0xfffffff005abedc8 to 0xfffffff005abedf0).
- A voltage-droop cap inside the speed change can only lower the state. Quiesce and HaltRestart clear the pin
  (0xfffffff005ac0c84).
- Not proven: that iBoot programmed the DVFM table for states 1-2 on this re-hosted boot. The spindump on the boot
  confirms the real speed.

## Code (this change)

- `boot17.py`:
  - `CPU_FIXED_MHZ = (396, 600, 912)`: the only values ever accepted, compared as the exact ASCII text (`600`, never
    `0600` or other digits). Boot-args must be printable ASCII words separated by spaces. `cpu_fixed_mhz()` also
    refuses a misspelled or repeated pin, CLPC speed args, and `cpus=`/`cpumask=`/`wfi=` (those come only from IB17-2).
  - The pin is allowed only on the Samsung board (cpid 0x8000), at build and again at boot.
  - Boot-args are capped at 560 characters (the iBEC buffer is 608 bytes and may append `backlight-level`).
  - The build reads the final string back out of the patched iBEC: it must be there once, NUL-terminated, with the
    same pin. The receipt records `cpu_fixed_mhz`.
  - `boot ios17` re-checks the pin from the receipt and, for 600 or 912, asks a separate token `CPU <MHz>` before any
    phone action. `boot ios17 --plan` prints the pin.
- `profiles/targets/n66ap-20B82/target.json`: `ios17_storage_extra_boot_args` = `aks-endpoint=0
  ApplePMGRCPUFixedFreq=600`. Effective iBEC string (found once, NUL-terminated, in a scratch iBEC patch, 173
  characters):
  `rd=disk1s8 debug=0x2014e cs_enforcement_disable=1 panic-wait-forever=1 -v cpus=1 wfi=0       wdt=-1
  ioimageloader.debug.csr-access=1 aks-endpoint=0 ApplePMGRCPUFixedFreq=600`.
- `tools/derive_tsmc_target.py`: the pin is never carried to TSMC (N66mAP, S8003) profiles, and the tool refuses to
  write a profile that still names it; only the Samsung table was traced.
- Reviewed adversarially before the build. It caught a read-back that would have refused every build, and the octal /
  non-ASCII / whitespace spellings above, which the first guard accepted.
- Tests: `tests/test_cpu_pin17.py`.

Nothing else changes: same kernel, devicetree, trust cache, disk1s8. Reverting is setting the extra args back to
`aks-endpoint=0` and rebuilding.

## Boot 70 (needs the owner's go for the DFU)

**Before:** battery at least 50 %, under 30 °C, the owner at the phone. The pin is RAM-only (bundle); nothing is written
to disk1s8.

**Measure, read-only, over SSH on port 2223:**
1. Time from bootx to the UI (about 6 minutes at 396 MHz, docs 54/60).
2. Right after SSH: `ioreg -r -c AppleS8000PMGR -d1 | grep FixedFreq`. It is the MHz the kernel selected and must be
   exactly 600. Missing means the pin was not parsed (still 396 MHz: end the run as uninformative).
3. One spindump at 100 ms sampling or slower, at least 1 minute after SSH: about "0.60GHz" is the real confirmation,
   plus per-process CPU on a touch boot for the first time.
4. Touch path: SPI controller Stats (`xfer_hist_count`, `poll_hist_count`, `intrTimeouts`, `pollTimeouts`) and
   `ps -A -o pid,pri,time,comm`; then `hidwatch 30` while the owner drags for a counted 10 s and rests 10 s; then the
   same reads again. A rise in frames with no timeouts clears the SPI path.
5. Battery (`AppleARMPMUCharger`: CurrentCapacity, Voltage, InstantAmperage, Temperature) every 30 s.

**Estimate (GUESS, f·V² model):** about +25 to +40 mA over boot 69's −380 mA, about 0.34 %/min on the worn cell
(2104 of 2725 mAh, 917 cycles), under +1 °C.

**Stop rules: force-restart at the first of:**
- InstantAmperage below −500 mA for more than 1 minute;
- Temperature above 33.0 °C (raw 3300) or rising more than 1 °C per minute;
- Voltage below 3.65 V;
- CurrentCapacity below 40 %;
- the registry pin is anything other than 600 (immediately);
- no iOS on USB by +90 s after `bootx`, no SSH by +2 minutes, or the verbose text stops before SSH answers; any panic.
  (Every recent boot reached USB iOS at +25 to +37 s. The SSH stall about 5 minutes in (doc 54) comes after SSH has
  answered: a drop then is a stop only past 3 minutes, keeping the last readings' limits);
- 10 minutes after SSH.

**Failure modes:** a hang in the bit-31 wait (no timeout, watchdog off: force-restart), or no effect.

## After boot 70

- If 600 MHz is clean and the spindump reads about 0.60 GHz: 912 MHz with the same stop rules as boot 70, except the
  current limit, set from boot 70's measured 600 MHz current minus 150 mA (never below −650 mA), and the registry pin
  must read 912. Never above 912 without CLPC.
- Hold back bluetoothd, cryptexd and DumpPanic at boot (`HOLDBACK_SERVICES` and `install17 patches`): a disk1s8 write,
  so it needs the owner's typed "yes, write". A separate boot, one change at a time.
- Longer: the second core (trace PE_cpu_start first; then `wfi=1`, then `cpus=2`), and re-hosting AppleS8000CLPC.

Review workflow notes and scratch traces: kept privately on the Mac, not in git.
