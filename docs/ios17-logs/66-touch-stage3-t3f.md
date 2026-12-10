# Boot 66: touch Stage 3 (t3f, powered, PowerOnly) passes (iOS 17 EXPERIMENTAL)

Date: 2026-12-10 (times ET; the phone clock is PST). Plan: 56-touch-plan.md; prep and rules: 64-touch-powered-prep.md;
Stage 2: 63-touch-stage2.md. RAM-only kernel and devicetree change; nothing written to disk1s8. The owner approved the
full t3f sequence (sync, `STORAGE_TOUCH = 't3f'`, rebuild, both DFUs, the powered boot) and asked at each DFU.

**Bundle:** `STORAGE_TOUCH = 't3f'`.
- **Kernel:** raw `de72646a…`, equal to the t3f pin.
- **Devicetree:** the 6 usual patches plus TOUCH-CHESTNUT-A. It differs from boot 62's in exactly one byte: offset
  0xf829, `function-power_ana` options 03 → 00.
- **iBEC, iBSS, SEP and trust cache:** unchanged from boot 62.
- **Tests:** 861 run, only the known `STORAGE_TOUCH` failure.

**Sequence:**
- 2:30 PM: DFU 1 into the iOS 16 SSH ramdisk.
  - Battery 88 % on the Mac charger, not charging.
  - `install17 check`: "iOS 17 install 88fc0bcd verified read-only".
- 2:38 PM: DFU 2 and `boot ios17`, answering `BOOT IOS17` and `TOUCH T3F`.
  - USB timeline: Recovery at +0 s, iOS 17 on USB at +26 s. SSH OK.
  - The early kernel log capture started at kernel time 61 s.

## Observed

Kernel times map to about 2:38:38 PM ET + t (from the polls around the 428 s and 606 s lines).

**Touch LDO** (`AppleDisplayPMUFunctionLDOEnable`, select 0x2): **options 0x0 on every line**, and no options 0x3 line
for touch. The panel's own LDO is select 0x1 with options 0x3.

| kernel time | about (ET) | line | what the owner saw |
|---|---|---|---|
| 78.6 s | 2:39:57 PM | touch on | verbose text |
| 114.9 s | 2:40:33 PM | touch off | verbose text, screen lit |
| 304.5 s, 305.1 s | 2:43:42 PM | touch on, then a repeat on | UI starting |
| 316.1 s | 2:43:54 PM | touch on (repeat) | Enter Passcode page appears |
| 428.3 s / 428.8 s | 2:45:46 PM | touch off, then panel off | screen sleeps (idle timeout) |
| 606.18 s / 606.21 s | 2:48:44 PM | panel on, then touch on 25 ms later | the owner pressed Home: Hello screen |
| 637.1 s / 637.3 s | 2:49:15 PM | touch off, then panel off | Hello screen sleeps (about 30 s) |

**Correction (same day, offline re-read):** three touch-on lines (304.5, 305.1 and 606.2 s) were glued onto other
kernel messages, and a line-based grep missed them. Search with `grep -o`. Touch power **did** come back on at the
Home wake. All touch lines are select 0x2, options 0x0, result 0x0. The touch SPI count rose by 2 only after a real
off-to-on switch: 5, then 7 after 304.5 s, then 9 after 606.2 s. Touch power follows the display in a fixed order:
touch goes off before the panel, and comes on after it. The driver has no idle timer and system sleep never happened,
so backboardd drives this through the user client (67-touch-t4f-plan.md).

**The chip powered and answered its probe.**
- `AppleMultitouchN1SPI` is attached under `multi-touch@0`, registered, with `IONameMatched = multi-touch,n66`,
  `PowerOnly = Yes` and `HID Bootloadable = Yes`.
- backboardd (PID 80) opened `AppleMultitouchSPIUserClient`.
- `registerService` (0x6058a00) runs only after a successful HBPP probe (61-touch-stage0.md 0b).
- Boot 62 (t2, unpowered chip) left no driver object at all.
- The `detected HBPP` line itself is not in the log. The driver starts long before 61 s, so the line scrolled out
  before the early capture began.

**No firmware load:**
- `Driver is Ready = No` at every reading;
- no `Family ID`, `Sensor Rows` or `Interface Version`;
- `ResetCount = 0` throughout;
- no `Killing device`, `Couldn't bootload` or `bootload` line.

mtmergeprops ran and exited (no process at +2 min).

**Touch SPI** (AppleSamsungSPIController 0x10000025d):

| time (ET) | transfers |
|---|---|
| 2:42 PM | 5 |
| 2:44 PM | 7 |
| 2:48 PM | 9 |
| 2:49 PM | 9 |

The count rises in steps of 2 around power events. It is not a steady climb, and intrTimeouts and pollTimeouts stay
at 0.

**Power:**

| | boot 62 (t2) | boot 66 (t3f) |
|---|---|---|
| battery | 86 % | 87 % → 85 % over 10 min |
| InstantAmperage | −396 mA | −378 mA (screen on, 2 min); about −215 mA (screen off); −436 mA right after the Home wake at about 163 nits |
| temperature | 27.8 °C | 27.4 °C → 27.3 °C |

Also:
- no panic;
- backboardd and SpringBoard kept PIDs 80 and 48 for the whole run;
- ExternalConnected = No on iOS 17, as before (no charging on this boot).

**Screen:** the Enter Passcode page, the same as boot 62. It stayed lit through touch's first switch-off at 114.9 s
(options 0 clears only bit 0x10). Both sleeps were normal idle sleeps: the backlight driver went to power state 0 with
brightness 0, and the Home press woke the panel cleanly.

## Result

**PASS.**
- The touch controller has power with options 0 (Chestnut LDO2 bit 0x10 only).
- The chip answers its probe, and the driver keeps it registered.
- No firmware was loaded, as traced.
- The display was not affected.

The supply-dependency worry in 64 ("no HBPP with a lit screen") did not arise: with the panel lit, bit 0x10 alone was
enough.

**One stop rule fired, and it was a false alarm.** Doc 64's "any LDO select other than 0x2" stop matched the panel's
own select 0x1 off line at 428.8 s. That line is the normal display sleep: backlight power state 0, and the owner saw
an idle-timed-out dark screen. With the owner, one Home press was then used to watch a clean wake and sleep. Doc 64's
rule is corrected: the panel's own select-0x1 options-0x3 lines that come with a display sleep or wake are expected.
Touch lines must stay select 0x2 and options 0.

## Still open

- The touch-LDO off at 114.9 s came with no panel line and before the UI. What drove it (backboardd or the driver's
  own power state) is not known.
- Settled offline: the Home wake did switch touch on (see the correction above).
- Settled offline: `PowerStates` counts time with firmware ready, not power, so `DeviceOn = 0` is expected without
  firmware.
- The driver's start lines are still lost before the early capture. A pre-61 s capture would show `detected HBPP`
  directly.

Captures (private, not in git): `plusra1n-research/ios17/2026-12-10-touch-t3f/`. They hold:
- the kernel logs `dmesg-a`, `-final` and `-wake`, and the early capture;
- the full IORegistry at the end;
- the timed checks and the SPI poll;
- the DFU 1 and DFU 2 transcripts and the battery reading.
