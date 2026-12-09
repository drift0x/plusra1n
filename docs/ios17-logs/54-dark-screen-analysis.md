# 54 — dark display after a Home press: offline analysis (2026-12-09)

Multi-agent read-only analysis of the boot-54 captures (private, `plusra1n-research/ios17/2026-12-09-boot54/`), the boot 52/53
captures and the booted kernel (raw a1390434). Three lenses (input, display/backlight, render), each checked by an adversarial
verifier; the synthesis below uses only claims that held. Line numbers refer to the private registry dumps.

**Correction to the probe plan below (owner's phone, verified on earlier boots):** the iOS 17 storage boot has no `sysctl`,
`log`, `dmesg` or `sleep`; it has `sh`, `ls`, `ps`, `cat`, `ioreg`, `nvram`, `spindump`. Sampling must be paced from the Mac
(commands fed over one SSH login), and kernel log messages are not readable this way.

## Dark display after a Home press (boot 54): synthesis using only claims that held

### What is established (verified, held)
- **The input path works.** The Home (menu) GPIO interrupt fired 29.79 s before the dump (ioreg54-idle.txt:10618). backboardd's (pid 104) IOHIDEventServiceUserClient on AppleM68Buttons enqueued 4 keyboard events and drained its queue (head = tail = 256) (:10653). The kernel serializer at 0xfffffff005d635cc-0xfffffff005d635fc confirms LastEventTime means "ns since the last event". The GPIO path (phandle 0x1e) is not held. mesa only consumes the buttons node.
- **The dark screen is the backlight being off, not a render failure.**
  - AppleARMBacklight is at power 0/0 with CurrentNits 6, brightness 0, rawBrightness 457 (:10804, :10814).
  - AppleMobileADBE0 is at power 1/1, with DisplayIsIdle=1 and IOMFBBrightnessLevel=0 (:5981, :5977, :5949). Neither key exists in ioreg52.
  - backboardd holds all 3 IOMFB user clients (:5995-6007). backboardd and SpringBoard never restarted (ps54a/b/end).
- **The last backlight write was a normal brightness=0 set.** It was not the zeroing done by the display-off message: rawBrightness 457 ≠ 0, and the off branch at 0x5a7170c → helper 0x5a6fc48 would have written 0 (inferred, held).
- **Kernel turn-on paths (code verified):**
  - ADBE sends 0xe0014001(1), but only through enableBacklight_gated 0x5d0b32c. That function has three gates:
    - a dark-boot gate (0x5cf88e8: ADBE +0x1cc4 or kern.darkboot). When it is set, "on" is never sent.
    - an early return when +0x1788 is set.
    - a vtable+0xbb8 "has surface" check. If it fails, the turn-on stays pending (+0xace0) and is retried only in swap_begin_gated. Swaps are dropped while '!fControllerPowerState'.
  - AppleARMBacklight setProperties paths:
    - EnableBacklight=false sets a sticky forced-off flag (+0x35c). After that, every framebufferState "on" is refused ("Backlight is forced to be off", 0x5a738f4-0x5a73934) until EnableBacklight=true.
    - DarkBootButtonPush (0x5a72354, "Dark boot button press - enabling backlight").
    - ramp/toggle callers 0x5a73ef4 and 0x5a74384.
  - handleMessageGated drops a framebufferState equal to the previous one (+0x164).
- **The registry dump came about 29.8 s after the press** (CurrentTS vs ButtonInterruptTS). A short wake that went idle again cannot be excluded from the registry alone. Only the owner's "nothing on screen" argues against it.
- **The single-press wake failure is older than the GPU driver.** On boot 51 (no AGXMetalA9), one Power press after display-off did not wake the screen (51-acm-nowait-SUMMARY.md:33-36). But repeated Power presses did bring up the lit "slide to power off" screen. So on this kernel, SpringBoard can turn the backlight back on.
- **Other verified facts:**
  - Setup.app and budd are running on boots 52-54 (ps54b.txt:173/:127).
  - The root domain has sat at DriverPowerState 2 since 18:17:37, with IOPMUserIsActive=Yes (poll54.txt).
  - backboardd has its own MTLCompilerService (sd52a.txt:10578, sd53a.txt:9730).

**My own offline additions (verified):**
- The NVRAM capture from boot 53 (nvram53.txt) has no `darkboot` variable.
- built.raw contains `kern.darkboot`, `AppleARMBacklight::isDarkBoot()`, `handleDarkBootFlagGated` and `iomfb_RuntimeProperty_darkBoot`. So dark-boot state can be set at runtime through an IOMFB property, not only from NVRAM or boot-args.

### Likely causes, ranked
1. **Userland never asks for display-on after the press.** backboardd has the event, but SpringBoard, Setup/Buddy or powerd do not treat it as a wake. Support: delivery is proven; boot 51 failed the same way without the GPU driver; SpringBoard can light the backlight when it decides to (the slider). Possible reasons, none tested: wake policy on a SEP-less, "locked" boot with Setup in front; mesa (Touch ID) held; a state stuck in powerd. The theory that the pending root-domain sleep blocks the wake is unconfirmed, and boot 51 weakens it (that wake also failed with no idle-sleep request recorded).
2. **A wake was requested but blocked in the kernel.** The code supports each of these; nothing shows that any of them fired:
   - (a) The display was turned off with EnableBacklight=false, so the sticky +0x35c flag refuses the later "on". The fact that the last write was a userland-style brightness set fits a properties-driven path.
   - (b) ADBE left the turn-on pending, waiting for a swap or a surface that never came, or swaps were dropped because the controller was off.
   - (c) A dark-boot gate is set (+0x1cc4 or the runtime darkBoot property). Partly weakened: the backlight came on at startup on boot 52 (ioreg52.txt:10858/10869), and NVRAM has no darkboot.
3. **A brief wake happened and timed out unseen.** It cannot be excluded from the registry, but it is unlikely given what the owner saw.

**Ruled out:** the input or HID path, and rendering or the GPU as the cause of darkness (the backlight being off is enough to explain it).

### Still unknown
- Whether backboardd or SpringBoard issued any display-on or backlight request after the press.
- Which path turned the backlight off: framebufferState off, EnableBacklight=false, or a brightness ramp.
- Whether +0x35c, +0x1788 or +0x1cc4 is set, and the live value of kern.darkboot.
- What is frontmost (Setup or the lock screen).
- How the 4 events break down.
- Whether a pending powerd sleep affects display wake.
- Whether the GPU AppUsage counters work at all.

### (1) Offline checks on the Mac
- **Find out whether the AppleARMBacklight and ADBE log strings go out through IOLog (visible in `dmesg`) or os_log.** Check "framebufferState -> %d", "Backlight is forced to be off", "Dark boot button press" and "Where is my backlight?". If they use IOLog, one `dmesg` after the press answers cause 2 cheaply.
- **In built.raw, find the writers of:**
  - ADBE +0x1cc4, including the iomfb_RuntimeProperty_darkBoot setter;
  - ADBE +0x1788;
  - AppleARMBacklight's handleDarkBootFlagGated and isDarkBoot.
  Also find who reaches 0x5a72354, 0x5a73ef4 and 0x5a74384, and symbolize 0xfffffff0077e0518.
- **If a 21H461 dyld shared cache can be extracted** (53-triage-plan step 1): grep backboardd, BackBoardServices and SpringBoard for `EnableBacklight`, `DarkBootButtonPush` and darkBoot, and trace the Home-press-while-display-off handler. Does it call powerd, BiometricKit or lock-state code before turning the backlight on?

### (2) Smallest read-only checks for the next storage boot
Use the same bundle as boot 54, with no disk or kernel change. Keep it to about 10 min. Home only, never Power.
1. Early, in one SSH call: `sysctl kern.darkboot` (it may be absent) and `sysctl kern.bootargs`.
2. After the screen idles dark:
   - Start a single on-phone loop, every 2 s for about 40 s, over one SSH login. Each sample records:
     - AppleARMBacklight: IOPowerManagement and IODisplayParameters;
     - ADBE: IOMFBBrightnessLevel, DisplayIsIdle and IdleState;
     - AppleM68Buttons DebugState: CurrentTS and ButtonInterruptTS;
     - backboardd's HID user client EnqueueEventCount;
     - root domain DriverPowerState.
   - Also start a 40 s narrow `log stream` (kernel messages containing "acklight" or "framebufferState", plus backboardd, SpringBoard and powerd lines about backlight, display or wake).
   - The owner presses Home once at a noted Mac time, and once more about 10 s later.
3. Right after: `dmesg | tail -200`. A 5 s spindump of backboardd, SpringBoard and powerd only if the CPU allows (the log stream is the lighter choice).

How to read the result:
- The count rises, but ADBE and the backlight never change and no kernel backlight message appears → cause 1 (userland).
- ADBE wakes (IOMFBBrightnessLevel ≠ 0 or DisplayIsIdle → 0) while the backlight stays at 0 → cause 2. "forced to be off" points to (a); no message points to (b) or (c).
- The backlight goes to 1 briefly → cause 3.

Do not use the "hold Power" discriminator one verifier suggested: it breaks the never-press-Power-alone rule.

### (3) Candidate fixes (none justified until the probe picks a cause)
- **Session-only probe/workaround, from SSH, no disk or kernel change** (this writes to the device, so it needs the owner's explicit OK): a tiny tool that sets AppleARMBacklight `EnableBacklight=true` through IORegistryEntrySetCFProperty. That clears +0x35c and turns the backlight on through the verified kernel path. If the screen lights, the kernel/backlight side is fine. Risk is low, though it may need an entitlement and may conflict with backboardd's state.
- **Boot bundle or session only, for cause 1:**
  - Option A: keep the display from idling at all with a display-sleep-preventing power assertion, which avoids the failing wake.
  - Option B: an auto-lock preference change. Because /var is RAM, this does not change the phone's disk.
  It works around the problem without fixing it. Risk is low, but battery drain goes up (the battery does not charge on these boots).
- **Kernel patch, only if the probe shows cause 2(a) or 2(c):** stop the +0x35c flag or the dark-boot gate (0x5cf88e8) from blocking "on". This changes the kernel and the boot bundle, not the disk. Medium risk, with recovery through DFU as before.

Nothing was modified, and nothing was sent to the phone.
