# 54-nosleep — NOSLEEP-1 probe (2026-12-09)

**Result: PASS.** With `/defaults sleep-disabled = <01000000>` the storage boot no longer goes to system sleep.

## Bundle

- Same as boots 52/53 except the devicetree: iBSS, iBEC (5f24ce20), SEP, kernelcache (1d6d6403, raw a1390434), trust cache
  (5ccf190e, with AGXMetalA9 + libagxshim) and boot args are byte-identical.
- The devicetree differs by one added property, `/device-tree/defaults` `sleep-disabled = <01000000>` (201 nodes, no other change).
- DFU 1: iOS 16 SSH ramdisk, `install17 check` → "iOS 17 install 88fc0bcd verified read-only", A9 Metal driver in place (48 files).
  No disk write.
- DFU 2: `boot ios17` at about 18:10:17 Mac time (15:10 phone time). iOS on USB at +25 s, SSH at about +40 s.

## Timeline (Mac time; boot about 18:10:40)

| Time | Root domain (Current / Driver) | Notes |
|---|---|---|
| 18:11:36 | - | NVRAM: no panic record. CrashReporter: only an empty DiagnosticLogs folder. |
| 18:12:10 to 18:14:52 | 4 / 4 | Fully awake. Live devicetree shows `sleep-disabled = <01000000>` under `/defaults`. |
| 18:15:25 to 18:16:15 | no answer | SSH connects but sends no banner, still on USB. About 30 services started together at about 18:15:35 (installd, MTLCompilerService, PosterBoard, Setup.app, suggestd, DumpPanic, pkd, ...). With `cpus=1` at 396 MHz, dropbear got no CPU. SpringBoard, backboardd and powerd did not restart. |
| 18:17:05 | 4 / 4 | Answers again. |
| 18:17:37 | 4 / **2** | Root domain requests idle sleep; the owner sees the screen go black. Boot 53: the same request at 16:36:42 ended in sleep ("Idle Sleep") about 70 s later and the phone left USB. |
| 18:17:37 to 18:24:16 | 4 / 2 | **Sleep refused for 6+ min.** No "Last Sleep Reason" in any of 23 polls, on USB throughout, SSH answers. |
| 18:23:24 | 4 / 2 | Pass mark (+12.5 min). SpringBoard and backboardd running for 12:21 without a restart. |
| about 18:24 | 4 / 2 | Owner presses Home: nothing on screen. AppleARMBacklight CurrentPowerState 0 (backlight off), AppleMobileADBE0 1/1 (on). Root domain still requests 2 after the press. |

## Findings

1. **NOSLEEP-1 works.** checkSystemSleepAllowed refuses the idle sleep, the request stays pending (DriverPowerState 2) and the
   system stays fully on. No PMU Quiesce or PMGR S2RT happens.
2. **The "blank" of boot 53 is backlight off at display idle.** The sleep block does not cover display sleep, by design.
   On boot 53 the screen was also black from about this point; the system sleep came after.
3. **The display does not come back on after a Home press.** Either the press does not reach backboardd as user activity
   (the root domain's request stayed at 2 after it), or the display wake path fails. AppleM68Buttons is loaded.
   Open: next item for the blank-screen work.
4. **Battery:** 13-15 %, discharging about 220-255 mA, 26.9-27.1 °C. `ExternalConnected = No` although the phone is on the
   Mac's USB port: no charging during storage boots. Sessions must stay short; charge in stock iOS 15.8.8 between tests.
5. **CPU starvation pause:** the 1.5-min SSH gap at about +5 min coincides with the burst of services. It fits `cpus=1` at
   396 MHz (no CLPC) and is not a hang.

## Captures

Private (device identifiers, not in git): `plusra1n-research/ios17/2026-12-09-boot54/` (poll54.txt, rootdomain54-start/idle,
ioreg54-idle.txt full registry, ps54a/b, ps54-end, boot logs).

Ended with a force-reset (Home + Power). No disk write in this session.
