# Touch Stage 4 (t4f, firmware load): plan, rules and approvals (iOS 17 EXPERIMENTAL)

Date: 2026-12-10 (times ET). Follows 66-touch-stage3-t3f.md (t3f passed). Mac-only preparation: nothing here touched
the phone or disk1s8.

Method: four independent offline traces, each checked by an adversarial verifier that re-read the code:
- touch power;
- the firmware load;
- the backboardd proximity patch;
- touch observation.

Sources: the pinned d5d kernel (raw `f87d94ec…a30a`), the 21H461 `backboardd` from root.dmg (mounted read-only), and the
21H461 shared cache. Results: 70 claims; 63 confirmed, 4 unclear (estimates), 3 refuted. Their corrections are below.
Scratch work: kept privately on the Mac, not in git.

## In plain words

- t4f is t3f without `PowerOnly`. The driver will download the stock N66 touch firmware, which is already in its
  personality, into the touch controller. Nothing goes on disk1s8, and no `N66.dycal` is needed.
- Touch power follows the display, under backboardd's control. It worked the same way in t3f, and the Chestnut side is
  proven safe with options 0: only bit 0x10 ever changes, and a repeat on or off writes nothing.
- New in t4f, the firmware is downloaded again at:
  - start;
  - mtmergeprops' request;
  - every display wake.
  Each download is about 85 KB over SPI, and it is the first time the SPI **DMA** path runs on this port.
- The worst case is an endless reset-and-reload loop. It can only start after a first download that looked
  successful. Before any success, the driver gives up after 15 rounds and powers the chip off, which is safe. The stop
  rule is therefore **any** `ResetCount` above 0 or **any** "Killing device" line.
- Once the firmware runs, backboardd will very likely hit the iOS 16 proximity crash. The 21H461 backboardd has the
  same two branches, and MultitouchHID publishes the proximity usage. The patch ports one to one, but on iOS 17 it also
  needs a storage-boot trust-cache entry. The repo's `trustcache-extra.json` does not reach the storage boot.

## Corrections to earlier docs

- **Doc 66:** touch power came back on at the Home wake (606.2 s). Three touch-on lines were glued to other kernel
  messages. Doc 66 is corrected.
- **Doc 64, IOCommandGate argument order (open item):** settled. Gated calls arrive as `setPowerEnabled(this, on,
  schedBootload)` and `resetDevice(this, w1)`. `[+0x98]` is the IOWorkLoop, and its slot 0x100 is `runAction`.
- **`PowerStates`** counts time with firmware ready (`[+0xcc]`), not power. `DeviceOn = 0` was expected in t3f.
- **"Killing device"** prints only after a first successful load, and then only for kills #1-49 and every 1000th.
  `ResetCount` stops updating above 100. A runaway loop therefore goes quiet within seconds.
- **`Interface Version` and `Max Packet Size`** are set even when the device-info read fails. On their own they do not
  prove a healthy chip.
- **`Critical Errors`** is removed when the chip becomes ready. The 16.1 full boot read 131072, so only a change after
  the first reading matters.
- **The "now touching" backboardd line** belongs to the mouse and trackpad path. It is not a touchscreen proof.
- **The 16.1 touch SPI baseline** is spi2 294 → 634 (374 was spi3).

## Touch power (trace "power", 17/17 confirmed)

- **One entry point.** Every switch goes through `setPowerEnabled` 0x605c844. Its callers inside the kext:
  - start (off);
  - finishStarting (on; off when the probe fails);
  - Z2 resetDevice (on, only if the chip is off);
  - killDevice (off, only at the 15-kill terminate);
  - systemWillShutdown;
  - the power-management setPowerState path;
  - user-client selector 4, request 4 (set power: 0 or 1 = off, 2 = on) and request 5 (power cycle).
- **No idle timer.** The driver never asks power management for a state change, and system sleep never happened.
- **backboardd drives the switching** through the user client. It is the only client, and the order is fixed:
  - **off:** backlight, then touch, then panel;
  - **on:** panel, then touch 25 ms later, then backlight.
- **Repeat calls are harmless.** `setPowerEnabled` calls the power functions on every request, even a repeat. Pre-on
  and post-on run only on a real change. Post-on is: enable_cs, TCLK, 15 ms, the N1 `REQ_WAKEUP` 2-byte SPI command, and
  reset release.
- **Off-time floor.** A switch back on waits at least 200 ms after the last off.
- **Chestnut is safe with options 0.**
  - `setLDO` 0x5e39990 changes only bit `4<<select` = 0x10.
  - It writes only if the bit changes.
  - The shared bits 0x03/0x04 and their counters are touched only under options bits 0/1.
  - The touch driver always passes the devicetree options; no path passes anything else.
- **In t4f, every power-off clears the ready flag.** Every off-to-on through request 4 then schedules a full bootload
  15 ms later, so every display wake re-downloads the firmware.
- **PowerOnly** is read only at 0x6059b50. It changes no power path.
- **Not traced: D2255 rail 0x19 on repeat calls.** That function is called on every on and off, repeats included. It
  ran through about 6 switches in t3f with `result=0x0` and no sign of trouble. The evidence is empirical; the code was
  not traced.
- **Error edge case.** `setPowerEnabled` returns early on a D2255 error, so the driver would keep believing the chip
  is on. Watch for any `result=` other than 0x0.

## The firmware load (trace "bootload", 19/20 confirmed, 1 estimate)

**The sequence:**
1. finishStarting powers the chip on and probes it, printing the IOLog line `detected HBPP. driver will be kept alive`.
2. The base finishStarting (0x6058ab8) sees firmware and calls resetDevice. That clears ready, pulses reset (about
   1 ms, then 15 ms) and arms a 1 ms timer.
3. The timer handler (0x6059b38) makes up to 3 attempts. Each attempt is one HBPP probe, then
   `MTSPIBootloader_Z2::bootloadDevice` 0x6068724 through the N1 bootloader's overrides.

**What the download sends:**
- prox calibration (72 B) and calibration (1024 B), from the devicetree;
- the two firmware images (65376 B and 18572 B), each as one **DMA** transfer plus a 2-byte acknowledgement, with up to
  5 tries each;
- an on-chip clock and calibration register sequence (65 ms), then EXECUTE (40 ms).

That is about 85 KB in roughly 30 transfers (an estimate).

**The download touches no host GPIO, clock, PMU or Chestnut.** `function-enable_download` is absent from the
devicetree.

**The chip is always powered during a load:**
- every place that schedules a load powers the chip first;
- a power-off cancels a pending load;
- the download holds the command gate.

**Visible lines, once per boot** (later reloads are silent):
- `downloaded 72 bytes of prox calibration data ("built-in")`;
- `downloaded 1024 bytes of calibration data ("built-in")`;
- `downloaded firmware ("0x0670.mihu") in N ms`.

These come in the start window, which may fall before the early capture at about 61 s.

**After success:**
- `Driver is Ready` is removed, and never comes back.
- These keys appear: Family ID, Sensor Rows/Columns, Interface Version, Max Packet Size, Multitouch ID and Sensor
  Region Descriptor.
- `Critical Errors` is removed.
- The 5-day `ResetInterval` watchdog is armed (432000 s), so it cannot fire in a test boot.
- Interrupts were enabled at start. They are edge-triggered and ignored until ready, and from then on they read frames.

**Failure before any success (capped, safe):**
- 3 attempts × 15 rounds = 45 attempts.
- Each failed probe prints `Could not detect HBPP`.
- At the end: `Couldn't bootload device after 15 tries. Terminating...`. The chip is powered off and the driver
  terminates.

**Failure after a first success (uncapped):**
- `[+0x9f7]` is set as soon as the download's acknowledgements pass, even if the firmware never starts.
- Every later kill then resets and reloads with no limit, at about 5-8 rounds a second (or about 50 a second if the
  probe fails).
- Triggers:
  - "Caching device properties failed" (most likely: the image loads but does not run);
  - frame-read errors;
  - control read and write errors.
- None of these loops touches the LDOs or Chestnut. It is SPI and reset-GPIO traffic only.

**mtmergeprops request 1** is an unconditional reset. The schedule check never asks whether the chip is already
loaded, so a running chip is reset and fully reloaded. Request 10 is the conditional variant. Holding mtmergeprops back
is not needed for safety; it would only make it easier to tell which reload did what.

**DMA fallback.** If the DMA path fails (`status: 0x%08X sending DATA packet.`), the personality key
`DisableFDLDMA = true` switches to PIO. That needs a new kernel variant and the owner's approval. The boot-arg
`mt-disable-fdldma` needs the debugger gate, so it will not work.

## Proximity (trace "proximity", 15 confirmed, 1 refuted, 1 unclear)

**The 21H461 block is instruction-for-instruction the same as 20H392's:**

| | 20H392 | 21H461 |
|---|---|---|
| block start | 0x100047134 | 0x10005972c |
| cbz (Placement missing) | file 0x47178 | file 0x59770 |
| b.ne (Placement != 1) | file 0x47188 | file 0x59780 |
| words | `0xb40007a0` / `0x54000721` | `0xb40007a0` / `0x54000721` |
| nil tail | same | same |
| fall-through | top placement | top placement |

**What iOS 17 adds:**
- `updateCharacteristics:` goes to every wrapper. An NSNull crashes there too.
- With the patch, the Discrete wrapper sets `hasDiscreteProximitySensor = YES`.
- Nothing else changed: no Swift and no other `Placement` read.

**Patch spec** (the same shape as 20H392):
`'21H461': {'backboardd-proximity': {'path': 'usr/libexec/backboardd', 'identifier': 'com.apple.backboardd',
'original_sha256': '6e362a46a2b46eb2741ecc6fcb50ffecb2fbc299641159045475361e62b34634', 'edits': [(0x59770, 0xb40007a0,
NOP), (0x59780, 0x54000721, NOP)], 'restart': 'backboardd'}}`

A Mac dry run with the repo's signing recipe gave:
- patched sha256 `21b2bc43…d1df`;
- cdhash `10e67a8b3e5026c9fb338bb87fc5d3ab83757c93`;
- the same 90 entitlements.

Pin the values from the real build, not from this run.

**When the crash can happen.** The proximity matcher is installed only when MobileGestalt `DeviceClassNumber` is 1 or 2
(deviceClass 0). MultitouchHID adds 0xFF00/8 only when the firmware reports a type-3 sensor region. t3f had no firmware,
so it had no prox pair and no crash.

The refuted claim: the family-ID gate does not guard the prox query, so the conclusion does not depend on family 92.
Still inferred: whether the sensor-region table is filled only after the firmware load.

**The iOS 17 install needs more than the iOS 16 one.**
- An unsigned or untrusted backboardd would panic launchd ("unexpected exec of non-platform binary") or never start.
- `build_storage17` does **not** read `trustcache-extra.json`.

The port therefore needs:
- an install record like `install17-gpu`, recording the cdhash of the exact file uploaded;
- `build_storage17` adding that cdhash;
- a boot-time check that blocks `boot ios17` until the bundle carries it (like `agx_userland`);
- `install17.verify_target17` and `/mnt8` from the iOS 16 SSH ramdisk, keeping `backboardd.plusra1n-orig`, with a
  restore that also drops the cdhash.

Restoring is safe in either order. Installing the patched file before rebuilding the bundle is not.

**With the patch, there is new hardware traffic.** The Discrete wrapper sends properties to the touch HID service
(DetectionMode, pocket, ScreenUnlocked, ReceiverProximityReset), which MultitouchHID probably turns into proximity-mode
SPI commands. That counts as its own approval.

## Observation (trace "observe", 12 confirmed, 2 refuted, 2 unclear)

**Tools.** Apple's `ioreg` and `hidutil` are on the iOS 17 root. `tar`, `grep` and `sh` come from the storage-boot SSH
payload. Usage limits:
- `ioreg` only with `-r -n/-c`, and never CoreAnalyticsHub;
- `hidutil` only with matching (`list --matching '{"PrimaryUsagePage":13}'`), `dump` at most once, and never
  `property --set`.

**(a) Digitizer found.** backboardd takes a service as the main-display digitizer only when it is built in and has
primary usage 0x0D/0x04. It then logs `*** acquired main display digitizer (after %gs)` at default level. That line can
be pulled read-only:
1. `tar` `/private/var/db/diagnostics` over SSH;
2. LZ4-decode the tracev3 chunks on the Mac;
3. match backboardd's format-string offsets.

Tested on the boot 56/57 pulls, which show the baseline `still waiting for a main screen digitizer`. Cross-check with
`hidutil list`: UsagePage 13, Usage 4, Built-In 1, SPI, and the N1SPI registry id.

**(b) Touches register.**
- the touch SPI `xfer_hist_count` and `poll_hist_count` rise while a finger moves, compared with idle (inferred);
- `hidutil dump` EventTypeCounts, untested on iOS;
- optionally, a small HID event-monitor logger (below).

**(c) The swipe.** The owner's video, with the SPI rise in the same window.

**Timing.** The screen idle-sleeps about 112 s after the UI appears. Touch powers again on a Home wake, but each wake
in t4f is a full reload. So:
1. do only the firmware check and the first SPI read;
2. then the touch session;
3. then the log pulls and `hidutil`.

**Optional logger `hidwatch`.**
- About 100 lines of C: an `IOHIDEventSystemClient` of the monitor type, matching PrimaryUsagePage 13, printing
  digitizer events.
- Entitlements: `com.apple.private.hid.client.event-monitor` and `…service-protected`, as thermalmonitord has.
- Built like colourbars and kept in the RAM `/var` only.
- Its cdhash must be in `storage-test-cdhashes.json` before a bundle build, so it can only join at a rebuild.

## Recommended order

**Stage t4f (no disk write):**
1. Set `STORAGE_TOUCH = 't4f'` and run `build ios17 --replace` (Mac password). Check:
   - kernel raw `1776fba0…`;
   - receipt touch = t4f;
   - the devicetree equal to t3f's (TOUCH-CHESTNUT-A);
   - the trust cache unchanged.
2. DFU 1: the iOS 16 SSH ramdisk, `install17 check` and the battery (stop if under 40 %).
3. DFU 2: `boot ios17` (`BOOT IOS17`, `TOUCH T4F`). The owner watches the screen and does not press Home until
   asked.
4. Right away: the early kernel log (grep with `-o`) and the multi-touch registry. Then poll backboardd's PID every few
   seconds.
5. If backboardd is stable and the registry shows the firmware running, do the touch session (the owner swipes, on
   video), then the log pull and `hidutil`.
6. If backboardd changes PID, stop at once and force-restart. That is the proximity crash, and the next stage is the
   patch.

**Stage t4f + proximity patch, if needed:**
- Port the patch with the iOS 17 install and trust-cache handling above, plus tests (Mac-only).
- Install it from the iOS 16 SSH ramdisk (typed "yes, write").
- Rebuild the bundle with its cdhash, and with `hidwatch` if wanted.
- Boot, with the same checks plus the proximity lines.

Booting t4f without the patch first follows the task order (patch only if the abort is seen), and it separates the
firmware load from the patch. The cost is a probable crash loop, ended at the first PID change. During it, each
backboardd restart may switch touch power and reload. The safe parts are proven: Chestnut with options 0, and the
200 ms off-floor. D2255 is empirically fine.

## Pass, stop and fail-safe rules for t4f

**Pass:**
- **Driver:** `AppleMultitouchN1SPI` registered, with no `PowerOnly`.
- **Firmware running:**
  - `Driver is Ready` **absent**;
  - Family ID 92, Sensor Rows 45 and Multitouch ID present;
  - `ResetCount = 0` at every reading.
- **Kernel log:**
  - touch LDO lines only select 0x2, options 0x0, `result=0x0`;
  - no `Killing device`, `Could not detect HBPP` (after registration), `Couldn't bootload`, `sending DATA packet`,
    `Error writing` or frame-read error lines.
- **SPI:** spi2 timeouts at 0, with counts flat when idle.
- **backboardd and display:** backboardd keeps its PID, and the screen is the same as t3f.
- **Power:**
  - current within about 50 mA of t3f at the same point;
  - temperature up no more than 1 °C a minute;
  - battery above the floor.

**Stop at once (force restart):**
- `ResetCount` above 0, or any `Killing device (#n)` line (the uncapped loop).
- `Could not detect HBPP` repeating after registration, or frame-read error lines repeating.
- Any touch LDO line with options other than 0x0, a select other than 0x2, or `result` other than 0x0. The panel's own
  select 0x1 / options 0x3 lines at a display sleep or wake are normal.
- **Screen or backlight trouble:** a dim, a flicker or a dark screen not caused by an idle sleep.
- **SPI storm:** spi2 timeouts rising, or counts climbing with no finger on the glass. Also kernel_task CPU high for
  more than a minute.
- backboardd's PID changes, or a backboardd crash report appears.
- A panic or a hang; or the current, temperature or battery past the doc 64 limits.

**Fail, but safe:** `Couldn't bootload device after 15 tries. Terminating...`. The driver powers the chip off. Record it
and stop the stage; the next step is the DMA fallback, which is an owner decision.

## Owner approvals for t4f

Each needs the owner's own yes:
1. Set `STORAGE_TOUCH = 't4f'` and run `build ios17 --replace`, including the Mac password.
2. Two DFUs: the iOS 16 SSH ramdisk check, then `boot ios17` (`TOUCH T4F`).
3. **The first firmware download into the touch controller** (coprocessor bring-up):
   - the first use of the SPI DMA path;
   - a full reload at start, at mtmergeprops' request and at every display wake.
4. Touch power switching with the display (Chestnut options 0, D2255 rail 0x19), as in t3f, now followed by reloads.
5. Running firmware on the touch controller: interrupts and frame reads.
6. Read-only observation: a `tar` of `/private/var/db/diagnostics`, `hidutil` (filtered list, at most one dump), and a
   touch session on video. The owner does not type a passcode.

Later, separately: the proximity patch (code, then the disk1s8 install with "yes, write", then a rebuild); and `hidwatch`.

## Still open

- `DeviceClassNumber` on the storage boot: the t4f log pull will show it (backboardd's `UI sensor configuration`
  line).
- Whether MultitouchHID publishes the primary usage 0x0D/0x04 for N66 (16.1's first pair was 0x0D/0x0C). If not,
  backboardd logs `unexpected digitizer usage pair`.
- Whether `hidutil` works on the storage boot, and whether it reports EventTypeCounts.
- Whether frame reads are counted in spi2 `xfer_hist_count` or `poll_hist_count`. Record both.
- The D2255 rail function on repeat calls (empirical only).
- Whether DeviceUsagePairs are recomputed after a late firmware load.
