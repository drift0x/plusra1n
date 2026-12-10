# Boot 68: touch Stage 4 (t4f): firmware loads; backboardd then crash-loops (iOS 17 EXPERIMENTAL)

Date: 2026-12-10 (times ET; the phone clock is PST). Plan and rules: 67-touch-t4f-plan.md. RAM-only kernel change;
nothing written to disk1s8. The owner approved the t4f stage (rebuild, both DFUs, the first firmware download) and
asked at each DFU.

**Bundle:** `STORAGE_TOUCH = 't4f'`.
- **Kernel:** raw `1776fba0…`, equal to the t4f pin. Kernelcache img4 `5f21c0e9`.
- **Devicetree:** `a923d22f`, byte-identical to t3f's, including TOUCH-CHESTNUT-A.
- **iBEC, iBSS, SEP and trust cache:** unchanged.
- **Tests:** 861 run, only the known `STORAGE_TOUCH` failure.

**Sequence:**
- 3:46 PM: DFU 1 into the iOS 16 SSH ramdisk.
  - Battery 100 % (it charged in Recovery).
  - `install17 check`: "iOS 17 install 88fc0bcd verified read-only".
- 3:47 PM: DFU 2 and `boot ios17` (`BOOT IOS17`, `TOUCH T4F`).
  - USB: Recovery at +0 s, iOS 17 at +26 s. SSH OK.
- After the stop (about 3:51 PM): the owner force-restarted.

## Observed

**Firmware loaded.** Touch registry at 3:49:14 PM, the first read; this `ioreg` read was slow but finished:

| key | t3f (boot 66) | t4f | 16.1 full boot (working touch) |
|---|---|---|---|
| `Driver is Ready` | No | **absent** | absent |
| Family ID | — | **92** | 92 |
| Sensor Rows / Columns | — | **45 / 15** | 45 |
| Interface Version | — | 1 | 1 |
| Multitouch ID | — | present | present |
| ResetCount | 0 | **0** | 0 |
| Critical Errors | — | 131072 | 131072 |

Also from the first read:
- backboardd (PID 80) and SpringBoard (PID 49) were up 43 s.
- battery 89 %, about −401 mA, 28.5 °C.

This is the first firmware download into the touch controller on iOS 17, and the first use of the SPI DMA path on this
port. The firmware lines themselves printed before the log window began, which started about 65 s into the boot.

**Kernel log** (`dmesg-stop.txt`, parsed per record, not per line):
- Touch LDO: 10 lines, all `dpmuLDOSelect=0x2 options=0x0 enable=1 result=0x0`, at 83.1 s and then one at each
  backboardd restart. There was no touch "off", so each later one was a repeat on. In Chestnut that writes nothing
  (trace in 67), and the chip stayed ready, so there was no reload.
- None of: "Killing device", "Could not detect HBPP", "Couldn't bootload", DMA or frame-read errors, or a kernel
  panic. The one "panic" match is the boot-args line.

**backboardd crash loop:**

| kernel time | event |
|---|---|
| 82.1 s | backboardd PID 80 starts |
| 83.1 s | touch LDO on |
| 118.5 s | `backboardd[80] Corpse allowed 1 of 5`: the first crash |

After that, backboardd PIDs 172, 200, 218, 223, 230, 234, 242, 251 and 260 each died about 10 s after starting. Each
time SpringBoard restarted (PIDs 180 … 262) and one more repeat touch-on followed. From 171.9 s the log reads "Corpse
failure, too many".

**Screen:** blank with the backlight on, as on 16.1's proximity crash loop. My SSH check at 3:49:49 PM found backboardd
missing and SpringBoard 8 s old. I then took one 18 s capture and asked the owner to force-restart.

## Result

- **Firmware load: PASS.**
  - The registry matches the working 16.1 boot.
  - ResetCount 0, with no kill or retry lines.
  - Touch power used only select 0x2, options 0, result 0.
  - The display supply was not affected.
- **Stopped at backboardd's first PID change (stop rule).** The crash began 35 s after the firmware ran. backboardd had
  been stable for 10 minutes in t3f, which had no firmware.
- **Cause: inferred, not proven.** It is the expected proximity abort (67): MultitouchHID publishes 0xFF00/8 once the
  firmware reports its sensor regions, and backboardd's Placement gate returns nil.
- **Evidence lost.** The crash reports and the unified log were in the RAM `/private/var`, which the restart cleared.
  The CrashReporter listing showed only newer bluetoothd stackshots at the top.

## Lessons for the next boot

- Pull `/private/var/mobile/Library/Logs/CrashReporter/*backboardd*` and `/private/var/db/diagnostics` **first**,
  before anything else, once backboardd misbehaves. Both are RAM-only.
- Keep `ioreg` reads small and bounded in time. A registry read during the crash loop hung for over a minute.

## Next

Stage 5, the 21H461 backboardd proximity patch, as specified in 67:
1. Code the port (Mac-only): the 21H461 patch entry, the iOS 17 install record with the cdhash of the exact file,
   `build_storage17` adding it, a boot-time check, restore, and tests.
2. Install it on disk1s8 from the iOS 16 SSH ramdisk (typed "yes, write").
3. Rebuild with `--replace`, optionally including `hidwatch`.
4. Boot t4f again: confirm "discrete prox service … top placement" and a stable backboardd, then the touch session.

Captures (private, not in git): `plusra1n-research/ios17/2026-12-10-touch-t4f/` (check-1, dmesg-stop, ps-stop, the
early log, DFU transcripts, battery).
