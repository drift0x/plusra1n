# 55 — why the backlight stays off after Home: offline analysis (2026-12-09)

Multi-agent, read-only analysis of the boot-55 stackshot (frames named from the 21H461 shared cache, UUID ae9c9792…,
extracted temporarily from the install media's system cryptex and deleted afterwards; the cache's local-symbols file is not
in the media, so static QuartzCore/CoreFoundation functions stay unnamed), the boot 52/54/55 registry dumps and the booted
kernel (raw a1390434). A symbolizer and a kernel analyst, then two userland lenses (render/swap, wake decision); every
analysis was checked by an adversarial verifier and the synthesis uses only claims that held. Kernel VAs are sometimes given
as 0x...XXXXXXX (prefix 0xfffffff00 omitted). The phone's clock runs about 30 s ahead of the Mac.

## Boot 55: why the backlight stays off after Home (synthesis from claims that held)

This was checked offline and read-only. I extracted 0 bytes of cache files and did not contact the phone. My only new file is a scratch file (not kept), a disassembly of IOMGF swap_queue from built.raw.

### Corrections to the brief (verified)
- **The press is inside the stackshot.** The phone's clock runs about 30 s ahead of the Mac. probe55 maps CurrentTS to Mac time, which puts boot at about 18:45:52, and the stackshot says "Time Since Boot 592 s". So the window is about 18:55:44-18:56:10 Mac time, and sample 91 (about 18:55:53) is one of the ~18:55:55 presses. It is not "16-41 s after the last press".
- **DisplayIsIdle does not "stay 1".** The key is absent in probe55 lines 1-36. It first appears, as 1, at 18:54:35 (probe55.txt:37), in the same sample as brightness 32767, IOMFBBrightnessLevel 10717338 and EnqueueEventCount=2. It is only published when its state changes.
- **The second press delivered both HID events, the first delivered none.** LastEventTime is the age of the last event, not a timestamp (IOHIDFamily 0x...5d635cc). That puts the last event at about 520.34 s, 14 ms after the second press's interrupt. The first press (interrupt at 505.0 s) delivered nothing.

### 1) Most likely cause, ranked

**1. Most likely: after the idle power-off, no frame is accepted by the display pipe, so the backlight turn-on stays pending.**

Verified pieces:
- **Userland does the full wake.** SpringBoard main thread 0x310, sample 91: sendEvent → SBHomeHardwareButton initialButtonDown → turnOnScreenFullyWithBacklightSource → BLSHBacklightStateMachine. Sample 92: deferred ramp. Sample 100: wake animation completes.
- **backboardd sets the brightness factor.** Sample 95: MIG handler 0x1000905f4 → 0x10003d1dc, on the "set" branch, with return address 0x10003d378.
- **The kernel powers the panel on.** Thread "AppleMobileADBE0", samples 91-92: 0x...5cca184 → 0x5ccd948 → 0x5cd91d4 → 0x5d095bc (bl 0x5d090a0 with w1=1, the panel-on branch of do_power_state_change_gated) → ApplePinotLCD 0x...6b6d5b0.
- **The backlight can only come on through enableBacklight_gated 0x...5d0b32c.** It sends 0xe0014001(1) only if the has-surface check (vt+0xbb8 = 0x...5d017f0) passes. Otherwise +0xace0 stays pending and is retried only in swap_begin_gated (0x...5d08384).
- **Brightness writes are parked.** While AppleARMBacklight framebufferState is 0 (0x...5a73184), they are stored, not applied. That is why the registry shows brightness 32767 at power 0 and 6 nits.
- **Boot 55's display thread never reaches IOMFB.** backboardd display.primary used about 6% CPU from sample 91 to 250, but none of the 250 samples shows it in IOMFB, Metal or AGX code, or in any GPU kext.
- **In boot 52 (also with AGXMetalA9), swaps were rejected.** The same thread was caught 3 times submitting through IOMFB swap_submit 0x...5cd1224 → swap_queue and failing ADBE verify_swap (vt+0x940 = 0x...5d022d0): log "verify_swap failed for swap id" at 0x...5cd2f18, error 0xe00002c2 at 0x...5cd2f20.
- **My check:** verify is called at 0x...5cd2ecc. On failure it logs and returns at 0x...5cd2f1c/20. Only on success does it continue to vt+0x948 at 0x...5cd2f3c.

Inferred, not shown:
- The has-surface check fails at wake time.
- A swap that fails verify never reaches swap_begin_gated. I did not trace the swap_begin_gated call site.
- AGXMetalA9 is the trigger. This fits boot 51 (no driver) showing the lock screen, and boot 53 going "verbose text, then blank".

Two variants, not separable from these files:
- **(1a)** Swaps are submitted and rejected by verify_swap, as seen on boot 52.
- **(1b)** CoreAnimation does not submit at all after wake. The 0-of-160 sampling, and no client commits after about sample 121, argue for 1b in boot 55.

Both end in the same place: no accepted swap.

**2. Possible: the sticky forced-off flag +0x35c (set by EnableBacklight=false) refuses the turn-on.** The code is verified. Its state is not in the registry, and CoreBrightness (inside backboardd) was not checked for EnableBacklight because the cache is gone. It is weakened because the repeated-press "slide to power off" screen lit on boot 51.

**3. Unlikely: the other gates in enableBacklight_gated.** These are dark boot (+0x1cc4 or kern.darkboot), the +0x1788 external/AppleTV flag, and the KSF bypass path. There is no AppleTV key, DarkBootPending is 0, there is no KSF_version in the device tree, and boot 52 lit at startup.

**Ruled out for the stackshot press:** "userland never asks for a wake". The SpringBoard, backboardd and kernel panel-on evidence above shows it did.

**Separate bug, not the cause of the darkness:** the first Home press after the screen goes dark is swallowed before backboardd. Boot 51, without AGXMetalA9, also failed to wake on a single press.

### 2) Still unknown
- Whether boot 55's post-wake loop submits swaps that verify_swap rejects (1a), or submits nothing (1b).
- Which verify_swap sub-check fails on boot 52, and whether it rejects AGX-produced surfaces (tiled or compressed format, plane count).
- What sets and clears has-surface (ADBE +0x1358 and +0x1360..+0x1370). For example, whether display-off clears it and whether the boot-time console surface is why boot 52 lit at startup.
- The live values of +0xace0 (pending), +0x35c (forced off) and fSoft. None of them are in the registry.
- Whether boot 52 was lit at the time of its stackshot (544 s). The only lit registry dump was taken at 248 s.
- Why the first press produces no HID event. The AppleM68Buttons dispatch from vt+0x748 at 0x...6bded0c is not traced.
- Whether the ~40 s fall back to brightness 0 is SpringBoard's normal idle turn-off. No turn-off was captured.

### 3) Smallest next steps

**A. Offline (no phone), using built.raw and dis.py:**
1. Trace from swap_queue's success path (vt+0x948) to ADBE swap_begin_gated. Confirm that a verify failure can never reach the +0xace0 retry at 0x...5d08384.
2. Find the writers and clearers of has-surface (+0x1358, +0x1360..+0x1370). Check whether the display-off path clears them.
3. Walk the AppleH7DisplayPipe verify_swap at 0x...5d022d0 and AppleDisplayPipe::verify_swap at 0x...5cf8568. List which checks would reject a tiled, compressed or multi-plane BGRA surface.
4. Look for any verify-failure counter that `ioreg` can read. The phone's storage boot has no sysctl, log or dmesg (per 54-dark-screen-analysis.md), so kernel log lines cannot be read there.

**B. Read-only probe boot (same bundle, no disk write).** The battery was 13-14% on boot 55 and does not charge on these boots, so charge it first.
- After the display goes dark, press **Home twice**, about 10 s apart (the first press is swallowed).
- Within 1-2 s of the second press, take a 10 ms spindump of backboardd (about 5 s).
- Keep the 2 s ioreg loop on ADBE (DisplayIsIdle, IdleState) and AppleARMBacklight (IOPowerManagement, IODisplayParameters, any EnableBacklight key).
- Reading the result: if display.primary shows IOMFB swap_submit, that is 1a; if it never leaves its wait, that is 1b.
- Home only, never Power alone. Keep the session short.

**C. Changes to the boot bundle or kernel only (RAM):**
- **A/B without AGXMetalA9:** a trust cache built without the AGXMetalA9 and libagxshim cdhashes (53-triage-plan step 4). It only counts if `ioreg` shows no AGXDeviceUserClient for backboardd, since cs_enforcement_disable=1 may let the driver load anyway. If the lock screen appears and Home wakes the screen, the A9 Metal path is confirmed.
- **Kernel diagnostic, medium risk:** patch enableBacklight_gated so the has-surface check always passes. If the backlight then lights on wake (lit but black or stale), that proves the gating. It is a test, not a fix.
- **Real fix, after A:** a targeted change to the failing verify_swap sub-check, or a userland change so CoreAnimation avoids the rejected surface format. The userland change would touch the disk.

**D. Touches the phone's disk (needs the owner's typed approval):** `install17 gpu-remove` (typed phrase "REMOVE A9 METAL DRIVER") is the clean A/B against boot 51: does the wake frame appear and the backlight light? It is undone with `install17 gpu`. Do it only after B, because it removes the condition that B needs to capture.
