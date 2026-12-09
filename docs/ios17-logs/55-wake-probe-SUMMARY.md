# 55-wake-probe — what happens after Home on the dark display (2026-12-09)

Same bundle as boot 54 (NOSLEEP-1, AGXMetalA9 + libagxshim). No disk write. Times are Mac clock, ET.

- DFU 1 (6:43 PM): iOS 16 SSH ramdisk, `install17 check` → "iOS 17 install 88fc0bcd verified read-only", A9 Metal driver in
  place (48 files). The 16.7 ramdisk has no battery driver loaded, so the battery was read on iOS 17.
- DFU 2 (6:46 PM): `boot ios17`, iOS on USB at +25 s, SSH OK. Battery 13 % at start (floor 10 %), about 400 mA during startup,
  28.1 °C; no panic record. 14 % / about 310 mA / 27.7 °C at the end. No sleep, on USB throughout (NOSLEEP-1 again refused the
  idle-sleep request from 6:53:38 PM).
- SSH stalled 6:51-6:52 PM (the startup burst of services at +5 min, as on boot 54).

## Probe (2 s samples, Mac-paced over one SSH login; read-only `ioreg`)

| Time (ET) | Event | AppleARMBacklight | ADBE0 | HID events to backboardd |
|---|---|---|---|---|
| 6:48:40 | lit, before idle | power 1, 162 nits, brightness 32682 | IdleState 5 | none yet |
| 6:53:34 | dark (display idle) | power 0, 6 nits, brightness 0 | IOMFBBrightnessLevel 0 | none |
| ~6:54:20 | Home press 1 | unchanged | unchanged | **none**: GPIO interrupt logged, no HID events delivered |
| ~6:54:32 | Home press 2 | **brightness 0 → 32767**, but **power stays 0**, 6 nits | **IOMFBBrightnessLevel 0 → 10717338**, **DisplayIsIdle stays 1** | 2 |
| 6:55:17 | about 40 s later | brightness back to 0 | IOMFBBrightnessLevel 0, DisplayIsIdle 1 | 2 |
| ~6:55:55-6:56:05 | 2 more presses | power 0 | idle | 6 |

Reading: userland does attempt a wake (brightness restored on the backlight and in IOMFB), but the backlight never powers on
and the display pipe never leaves idle; after about 40 s userland gives up. The kernel turns the backlight on only when a frame
reaches the display (54-dark-screen-analysis.md: enableBacklight_gated waits for a surface/swap). Working hypothesis: no new
frame reaches the display after wake with the A9 Metal driver installed (boot 51 without it showed the lock screen). The first
press after dark is swallowed before backboardd.

## Captures (private, not in git: `plusra1n-research/ios17/2026-12-09-boot55/`)

probe55.txt, poll55.txt, ioreg55-afterpress.txt (full registry), plusra1n-55.spindump + sd55.txt (25 s stackshot of all
processes, 6:56:13-6:56:38 PM, 16-41 s after the last press, inside the wake attempt), boot logs.

Ended with a force-reset (Home + Power) into Recovery.
