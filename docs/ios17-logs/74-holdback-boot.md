# Boot 73: daemons held back: bluetoothd's hold-back backfires (iOS 17 EXPERIMENTAL)

Date: 2026-12-10 (times ET; the phone clock is PST, about 30 s ahead of the Mac). Plan: 73-holdback-plan.md. The owner
approved DFU 1, the disk1s8 write (typed "yes, write") and DFU 2.

**Disk change (DFU 1, iOS 16 SSH ramdisk):**
- Battery 100 %, charging on the ramdisk. `install17 check` passed ("iOS 17 install 88fc0bcd verified read-only",
  launchd cache, A9 Metal driver and backboardd as recorded).
- `install17 patches` (`INSTALL IOS17 BOOT PROGRAMS`): the same SSH payload, boot programs and boot-task launchd, and
  the launchd service cache rebuilt from `launchd.plist.orig` with bluetoothd, cryptexd and DumpPanic `Disabled`
  (887274 bytes, cdhash `d0d79e82fed09c23a6cd633c599d767939cfb830`). `install17 check` passed again.
- `build ios17 --replace`: only the trust cache changed (`064f354c`, holds the new cache cdhash); 912 MHz pin kept.

**Boot (about 9:40 PM):** `BOOT IOS17`, `TOUCH T4F`, `CPU 912`. USB iOS at +24 s, SSH OK, port 2223 (the cache's
dropbear job) OK. Pin 912. Owner force-restarted after about 6 minutes.

## Observed

- **The hold-back works:** no bluetoothd, cryptexd or DumpPanic process, PID line, corpse or crash report all boot
  (boot 72: 36 bluetoothd stackshots, 14 cryptexd, 3 DumpPanic). `/private/var` 166 of 512 MB used at about 80 s.
- **Nothing crash-loops:** backboardd, SpringBoard, CommCenter, assistantd, corespeechd, UserEventAgent, audiomxd,
  seserviced and mDNSResponder each kept their first PID (4 minutes and more). No panic, touch ResetCount 0.
- **But the CPU got worse.** Spindumps (5 s each, 0.91 GHz):

| awake | launchd | audiomxd | next |
|---|---|---|---|
| 162 s | 2.40 s (49 %) | 1.29 s (26 %) | lockdownd 0.16 s |
| 229 s | 2.46 s (50 %) | 1.32 s (27 %) | analyticsd 0.45 s |

  audiomxd's busy thread is the `com.apple.BTAudioHALPlugin` dispatch queue, in all 50 samples of both spindumps
  (`BTAudioHALPlugin + 221032`): the Bluetooth audio plugin spins on the missing Bluetooth service. launchd's load is
  most likely the lookups it answers (SUPPORTED; launchd's own log was not read). In boot 72 at 119 s the top users
  were lsd and containermanagerd (start-up work), and bluetoothd's own loop cost about 2-10 %.
- Touch: `hidwatch 60` ran 9:43:52-9:44:53 PM and recorded nothing; the SPI counter (126) shows no touch reached the
  controller in that minute (the owner was not touching; my "recording now" came about 30 s early). Not repeated: the
  owner chose not to spend more time on the hold-back.
- Battery: 95 % → 94 %, −460 to −469 mA, 29.8 °C, 4.05-4.07 V; every reading ok.

## Result

**bluetoothd must not be held back.** Holding it back trades a crash loop for a busy loop in audiomxd plus launchd load
(about 77 % of the CPU together). cryptexd and DumpPanic held back caused no problem.

**Change (code only, `HOLDBACK_SERVICES`):** cryptexd and DumpPanic only. **Not yet on the phone:** disk1s8 still has
the cache with bluetoothd held back, so iOS 17 boots are slower than boot 72 until `install17 patches` runs again
from the iOS 16 SSH ramdisk (owner's typed "yes, write") and the storage boot is rebuilt. Planned for the next ramdisk
visit, so it costs no extra DFU.

Lesson: announce a `hidwatch` run from the phone's own start line, not before the copy.

Captures (private, not in git): `plusra1n-research/ios17/2026-12-10-holdback/` (DFU transcripts, install log, checks,
build log, first look, spindumps sd73a/sd73b and decodes, battery log, final kernel log).
