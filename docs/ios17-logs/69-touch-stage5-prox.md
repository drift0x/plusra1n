# Boot 69: touch Stage 5: the proximity patch keeps backboardd up and touch works (iOS 17 EXPERIMENTAL)

Date: 2026-12-10 (times ET; the phone clock is PST). Plan: 67-touch-t4f-plan.md (Proximity, Stage 5). Previous boot:
68-touch-stage4-t4f.md. The owner approved the Mac-only code, DFU 1, the disk1s8 write (typed "yes, write") and DFU 2,
each separately.

**What changed since boot 68:** one file on disk1s8.
- `/usr/libexec/backboardd` is replaced by the 21H461 proximity patch: NOP at file 0x59770 (`cbz`) and 0x59780 (`b.ne`).
  These are the same two instruction words as the iOS 16 (20H392) patch.
  - Original sha256 `6e362a46…4634`, kept beside it as `backboardd.plusra1n-orig`.
  - Patched sha256 `21b2bc43…1df`, ad hoc cdhash `10e67a8b3e5026c9fb338bb87fc5d3ab83757c93`.
  - Only the 8 instruction bytes and the signature size fields differ; the 90 entitlements are identical.
- The storage-boot RAM trust cache carries that cdhash and `hidwatch`'s (`6d86ee3d…`): 2595 entries.
- Kernel, devicetree and everything else are the boot-68 t4f bundle:
  - kernel raw `1776fba0`, kernelcache img4 `5f21c0e9`;
  - devicetree `a923d22f`;
  - trust cache img4 `aefba20b` (new: the two cdhashes above).
- Code: commit `f6a5d6d` (`install17 prox-build / prox / prox-restore`, trust-cache wiring, `hidwatch`). It was
  reviewed adversarially before any phone step; the review's one real defect (an unrecorded window between the file
  swap and the record) was fixed so the install now fails closed.

**Sequence:**
- About 4:30 PM: DFU 1 into the iOS 16 SSH ramdisk.
  - Battery 100 %, on USB, not charging.
  - `install17 check`: "iOS 17 install 88fc0bcd verified read-only", backboardd stock.
  - `install17 prox` (`PATCH BACKBOARDD-PROXIMITY`): backup made and verified, patched file uploaded and checked by
    sha256, recorded as installing, swapped in, verified, recorded as installed.
  - `install17 check` again: "backboardd: installed (matches the record)".
- `build ios17 --replace`; `boot ios17 --plan` passed the new system-patch check.
- The owner was away; the phone waited on the ramdisk.
- 7:44:44 PM: DFU 2 and `boot ios17` (`BOOT IOS17`, `TOUCH T4F`). USB: Recovery at +0 s, iOS 17 at +26 s. SSH OK.
- 7:48:47 PM: first look. 7:51:58 to 7:54:00 PM: `hidwatch` for 120 s while the owner touched the screen.
- After 7:56 PM: logs saved; the owner may force-restart.

## Observed

**backboardd is stable.** It stayed on PID 80 (started with SpringBoard, PID 49) for the whole boot: 2:44 at the first
look, 8:10 at the last process check, about 10 minutes when the logs were saved. In boot 68 the same bundle without the patch
crashed 35 s after touch-on and every 10 s after that.

**backboardd found the digitizer.** Touch registry, first read at 7:49:12 PM:

| key | value |
|---|---|
| `AppleMultitouchSPIUserClient` | open, `IOUserClientCreator = "pid 80, backboardd"` |
| HID Bootloadable | Yes |
| Family ID | 92 |
| Sensor Rows / Columns | 45 / 15 |
| Interface Version | 1 |
| Multitouch ID | present |
| ResetCount | 0 (also 0 at 7:54 PM) |
| Critical Errors | 131072 (as on 16.1) |

**Touches register.** `hidwatch` (receive-only `IOHIDEventSystemClient` monitor, matching digitizer usage page 13) ran
from RAM `/private/var/tmp` for 120 s:
- 1543 HID events, 1530 digitizer events (type 11), 1484 of them with a finger touching.
- All from one sender, `0x100000326`: the `AppleMultitouchN1SPI` service.
- 44 separate strokes: taps and long drags, up to 2 fingers. Positions cover the screen (x 0.21 to 0.95, y 0.04 to
  0.98, normalized). The long drags run left and right across y ≈ 0.24.

**On screen (the owner's report):** the same passcode screen as earlier boots, with no keypad. Dragging moved the
selection on it, so touches reach SpringBoard's UI. Input felt laggy.

**Lag in the log:** events arrive in bursts. For example, nothing is logged from 64.1 s to 89.0 s of the session, then
several strokes arrive with the same timestamp. The phone is busy: bluetoothd stackshots every ~10 s, cryptexd crashing
repeatedly, and `cpus=1`. That is the likely cause; it is not measured.

**Touch power now follows the display** (`final.txt`, parsed per record):
- Display sleep: touch LDO (`sel 0x2 opt 0x0`) off first, then the panel (`sel 0x1 opt 0x3`) 0.13 to 0.57 s later.
- Wake: the panel on, then touch on 0.15 to 0.4 s later, then one `Multitouch Status 0x00020000` line.
- Six sleep/wake cycles from 346 s to 659 s, every one `result=0x0`. The Home presses show as `button: menu` lines.
- None of: "Killing device", "Couldn't bootload", DMA or frame errors, kernel panic. In boot 68 touch never switched
  off, because backboardd kept restarting.

**Crash reports** (RAM CrashReporter, saved this time; none from backboardd or SpringBoard):
- cryptexd: SIGSEGV (`EXC_BAD_ACCESS`, address 0x8), 15 reports.
- DumpPanic: SIGTRAP (`EXC_BREAKPOINT`), 3 reports.
- bluetoothd stackshots every ~10 s, one SiriSearchFeedback.
- These look like the no-SEP / no-Data conditions of this boot; they were not looked into further.

**Battery:** 93 % at 7:49 PM, 91 % at 7:54 PM, about −380 mA, 27.3 to 27.9 °C. It does not charge on this boot.

**Not checked:** backboardd's "discrete prox service … top placement" line. It goes to the unified log, not the
kernel log, and was not read. The patch is confirmed by the stable backboardd and the open touch user client.

## Result

**PASS: touch works on iOS 17.**
- backboardd finds the main-screen digitizer and stays up.
- Touches register: 1530 digitizer events from the touch driver, and the passcode screen's selection follows the finger.
- Touch power follows the display, with no resets and no display power trouble.
- No video was taken (the owner chose not to; the event log is the record).

**Open:**
- The passcode screen shows no keypad (UI, no SEP); not a touch problem.
- Input is laggy; likely system load.
- cryptexd and DumpPanic crash on every boot of this kind.

Captures (private, not in git): `plusra1n-research/ios17/2026-12-10-prox/` (install and check logs, build log, DFU
transcripts, first look, check-1/2, dmesg-1, final, hidwatch log, crash reports, battery).
