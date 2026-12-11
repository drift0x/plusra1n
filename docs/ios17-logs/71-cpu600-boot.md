# Boot 71 (the boot planned as "boot 70" in 70-cpu-pin-plan.md): 600 MHz CPU pin confirmed, input less laggy (iOS 17 EXPERIMENTAL)

Date: 2026-12-10 (times ET; the phone clock is PST). Plan and stop rules: 70-cpu-pin-plan.md. RAM-only change (the
iBEC boot-args); nothing written to disk1s8. The owner approved the Mac-only prep and the boot.

**Bundle:** boot 69's, with only the iBEC changed (`d1b1da26`). Boot-args end in
`aks-endpoint=0 ApplePMGRCPUFixedFreq=600`; receipt `cpu_fixed_mhz: 600`. Kernel raw `1776fba0`, kernelcache img4
`5f21c0e9`, devicetree `a923d22f`, trust cache `aefba20b` (backboardd proximity patch and `hidwatch`), touch t4f.
Code: commit `01a3100`.

**Sequence:**
- The phone came from Recovery; the owner put it in DFU.
- 8:34:08 PM: `boot ios17` (`BOOT IOS17`, `TOUCH T4F`, `CPU 600`). USB: Recovery at +0 s, iOS 17 at +24 s. SSH OK.
- 8:35 PM: registry pin and battery; battery logger every 30 s; touch SPI counters.
- 8:36:44 PM: a 5 s spindump (100 ms sampling).
- 8:39:52 PM: `hidwatch 30` while the owner dragged and tapped; SPI counters again.
- 8:41 PM: final registry, kernel log and crash list; the owner force-restarted.

## Observed

**The pin works.**
- `ApplePMGRCPUFixedFreq = 600` on AppleS8000PMGR right after SSH and again at the end (the MHz the kernel selected).
- Spindump at 176 s awake: "Total CPU Time 4.999s (3.0G cycles …, 0.60GHz avg)", one active CPU. Boots 52-53 measured
  0.40 GHz.

**CPU use** (spindump, 5 s, 176 s after boot): 100 % busy. lsd 3.06 s (61 %), containermanagerd 0.94 s (19 %),
osanalyticshelper 0.18 s, spindump 0.10 s, bluetoothd 0.10 s, kernel_task 0.08 s, backboardd 0.035 s. This is early
start-up work; no spindump was taken during the touch session.

**Touch path (SPI controller of multi-touch, 0x10000024d):** `xfer_hist_count` 127 before touching, 12014 after the
session; `intrTimeouts` 0, `pollTimeouts` 0. The hardware path is clean; the remaining lag is in software.

**Input:**
- The owner: "Definitely less laggy". It still freezes for about half a second at the start of a drag, then is
  relatively smooth, "still a little snappy".
- `hidwatch` (30 s): 437 digitizer events, 35 strokes. The longest gap between deliveries inside a stroke was 441 ms
  (boot 69: 16 s, including a display sleep); 16 delivery gaps over 40 ms (boot 69: 79). The one long drag ran at 128
  events/s but was delivered to `hidwatch` in 30 batches (about every 108 ms, about 12 events each). `hidwatch` logs
  callback time only, so this batching may be specific to a monitor client; it matches the "snappy" feel.

**Battery** (every 30 s; phone clock PST + 3 h = ET):

| ET | charge | current | temp | voltage |
|---|---|---|---|---|
| 8:36:14 | 94 % | −424 mA | 29.2 °C | 4.073 V |
| 8:37:14 | 93 % | −407 mA | 29.0 °C | 4.060 V |
| 8:38:35 | 93 % | −426 mA | 28.9 °C | 4.042 V |
| 8:39:24 | 92 % | −457 mA | 28.9 °C | 4.036 V |
| 8:39:51 | 92 % | **−587 mA** | 29.4 °C | 3.988 V |
| 8:40:15 | 92 % | **−587 mA** | 29.4 °C | 3.988 V |
| 8:40:46 | 92 % | −283 mA | 29.4 °C | 4.061 V |
| 8:41:16 | 92 % | −267 mA | 29.4 °C | 4.058 V |

The two −587 mA readings came while the owner was using the screen, for under 30 s (the identical pair may be one gauge
sample). The stop rule (below −500 mA for more than 1 minute) did not fire. I first reported the range as −267 to
−424 mA, which was wrong; the table is complete. Earlier phone-clock lines in the logger are on PST.

**Kernel log:** 21 display/touch LDO lines, all normal; no "Killing device", bootload, DMA or frame errors, no panic.

**Crash reports:** cryptexd 11, DumpPanic 2, bluetoothd stackshots 33, SiriSearchFeedback 1. (Corrected: a first count missed the files named `*.000.ips`.)

## Result

**PASS: 600 MHz confirmed and input clearly better**, with all stop rules respected and the touch hardware path clean.
The CPU is still the bottleneck (100 % busy) and input still arrives in batches.

## Next (each needs the owner's go)

- **912 MHz.** With screen use at 600 MHz already reaching about −590 mA, the boot-70 current rule needs restating
  before 912: plan "below −700 mA for more than 30 s, or below −600 mA for more than 1 minute" and keep the other
  limits (33 °C or +1 °C per minute, 3.65 V, 40 %, 10 minutes after SSH, the registry pin must read 912).
- **Hold back bluetoothd and cryptexd** at boot (disk1s8 write, typed "yes, write"): one change per boot.
- **`hidwatch` v2** (event timestamps and run-loop lateness) to separate HID-system batching from the monitor client.

Captures (private, not in git): `plusra1n-research/ios17/2026-12-10-cpu600/` (DFU transcript, build log, pin checks,
battery log, SPI before/after, spindump and its decode, `hidwatch` log, final kernel log).
