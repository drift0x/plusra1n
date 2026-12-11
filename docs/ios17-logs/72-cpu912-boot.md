# Boot 72: 912 MHz CPU pin: confirmed, input "way smoother" (iOS 17 EXPERIMENTAL)

Date: 2026-12-10 (times ET; phone-clock times converted from PST, and the phone clock ran about 20-30 s ahead of the
Mac's). Plan: 70-cpu-pin-plan.md; 912 MHz stop rules: 71-cpu600-boot.md (Next). RAM-only change (the iBEC boot-args);
nothing written to disk1s8. The owner chose the 912 MHz step over the daemon hold-back ("whichever one is more
efficient") and approved the boot.

**Bundle:** boot 71's, with only the iBEC changed (`f9b84718`): boot-args end in
`aks-endpoint=0 ApplePMGRCPUFixedFreq=912`; receipt `cpu_fixed_mhz: 912`. Same kernel (`1776fba0`), devicetree,
trust cache and touch t4f. Code: commit `49f7feb`.

**Battery logger:** every 30 s, with the 912 rules evaluated after each reading (below −700 mA for over 30 s, below
−600 mA for over 1 minute, over 33 °C or +1 °C per minute, under 3.65 V, under 40 %, registry pin other than 912).
Tested on synthetic readings before the boot.

**Sequence:**
- 8:45:13 PM: `boot ios17` (`BOOT IOS17`, `TOUCH T4F`, `CPU 912`). USB: Recovery at +0 s, iOS 17 at +24 s. SSH OK.
- 8:46:58 PM: registry pin and battery; logger started.
- 8:47:28 PM: a 5 s spindump (100 ms sampling).
- The owner reported the Hello screen.
- 8:51:00-8:51:31 PM: `hidwatch 30`. It caught only one touch: I had not told the owner when it started.
- 8:51:41-8:52:41 PM: `hidwatch 60`, announced, while the owner dragged and tapped.
- 8:53 PM: final registry, kernel log and crash list; logger stopped; the owner force-restarted.

## Observed

**The pin works.** `ApplePMGRCPUFixedFreq = 912` right after SSH, in every logger reading, and at the end. Spindump at
119 s awake: "Total CPU Time 4.847s (4.4G cycles …, 0.91GHz avg)", one active CPU. lsd 3.13 s and containermanagerd
1.06 s of the 5 s (start-up work, as at 600 MHz).

**Input:**
- The owner: "Way smoother" than 600 MHz.
- `hidwatch 60`: 699 digitizer events, 36 strokes, 10 drags.

| | 396 MHz (69) | 600 MHz (71) | 912 MHz (72) |
|---|---|---|---|
| measured CPU | 0.40 GHz | 0.60 GHz | 0.91 GHz |
| median gap between deliveries in a stroke | 10 ms | 108 ms | 12 ms |
| events per delivery | 2.7 | 4.6 | 1.3 |
| gaps over 40 ms | 88 (in 120 s) | 47 (in 30 s) | 72 (in 60 s) |
| longest gap in a stroke | 16 s (with a display sleep) | 0.44 s | 1.05 s |

Gaps here are between deliveries (distinct callback times) within a stroke, so the 600 and 396 MHz counts differ from
71, which counted between events. At 912 MHz events reach the client almost one at a time. Hitches remain (longest 1.05 s). `hidwatch` logs callback time
only (71).

**Touch path:** SPI `xfer_hist_count` 301 → 471 (first run, one touch) → 3781 (second run); `intrTimeouts` and
`pollTimeouts` 0.

**Battery** (logger, Mac time ET):

| ET | charge | current | temp | voltage |
|---|---|---|---|---|
| 8:46:34 | 91 % | −494 mA | 29.1 °C | 4.015 V |
| 8:48:17 | 90 % | −496 mA | 28.9 °C | 3.994 V |
| 8:49:02 | 90 % | −328 mA | 28.8 °C | 4.023 V |
| 8:50:32 | 90 % | −499 mA | 28.8 °C | 3.991 V |
| 8:51:32 | 89 % | −505 mA | 28.9 °C | 3.987 V |
| 8:52:32 | 88 % | −531 mA | 29.5 °C | 3.971 V |

All 13 readings were "ok"; the lowest current was −531 mA during the touch session. About 0.5 %/min.

**Kernel log:** 17 display/touch LDO lines, normal; no touch errors and no panic. One pattern match was a false hit in
an AirDropUI container-path line.

**Crash reports:** cryptexd 14, DumpPanic 3, bluetoothd stackshots 36, SiriSearchFeedback 1.

## Result

**PASS: 912 MHz confirmed; input clearly smoother than at 600 MHz** ("way smoother"), all stop rules respected, touch
hardware path clean. Remaining: occasional hitches up to about 1 s; the CPU is still busy with start-up work and the
crash loops.

**The bundle stays at 912 MHz** (`49f7feb`): every `boot ios17` asks `CPU 912`. Never above 912 without CLPC.

## Next (each needs the owner's go)

- Hold back bluetoothd and cryptexd (and DumpPanic) at boot: a disk1s8 write (typed "yes, write"), one change per boot.
- `hidwatch` v2 (event timestamps, run-loop lateness) to measure the remaining hitches.
- Longer: the second core (trace PE_cpu_start first) and re-hosting AppleS8000CLPC.

Captures (private, not in git): `plusra1n-research/ios17/2026-12-10-cpu912/` (DFU transcript, build log, pin check,
battery log and alerts, spindump and decode, both `hidwatch` logs, final kernel log).
