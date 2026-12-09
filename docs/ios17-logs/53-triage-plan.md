# plusra1n iOS 17 storage boot: plan after boots 51-53

**Scope.** Everything below was read-only. I added one check of my own: the stock `sleep-disabled` devicetree read in the booted kernel, part (c) of section 1.1. 

**Safety comes first.** By the project's own rule, every storage boot since 51 has probably gone through a forbidden step: system sleep. That rule is REHOST.md:1052-1053: "no sleep", because the D2255 Quiesce writes PMU 0x400 and calls PMGR S2RT. Until sleep is blocked:
- Keep each boot short, or keep the user active.
- Never press Power on its own.
- Force-reset (hold Home + Power) as soon as the alert below fires, or when the phone drops.

---

## 1. What we know

### 1.1 The phone leaves USB 7-9 minutes into every storage boot

**Best-supported explanation (high confidence for the start of it):** the phone enters system idle sleep and never comes back.

- **Boot 53 shows the sleep starting.** poll53.txt line 22, at 16:37:52, shows these IOPMrootDomain values:
  - `"Last Sleep Reason"="Idle Sleep"`
  - a new SleepWakeUUID
  - DesiredPowerState=2 (sleep)
  - MachineState=21

  The next poll, at 16:38:02, and every poll after it are LOST.
- **The sleep request came earlier.** DriverPowerState was already 2 at 16:36:42 (lines 18-21). The boot started at about 16:29:50 (sd53a.txt:1,21), so sleep began at about +8 min.
- **Polling did not stop at 16:35.** 53-agx-watch-SUMMARY.md says it did, but that is wrong: polling resumed at 16:36:42.
- **The kernel can't resume, as far as we can tell.** The booted kernel (sha a1390434…) goes ml_arm_sleep → arm64_prepare_for_sleep (0xfffffff0071d4d54). In that routine, a10-cpu.json has NOPed the A10 deep-sleep write at 0xfffffff0071d4d88. Nothing replaces it with the A9 bit-24 deep-sleep enable that the iOS 16 kernel writes (k16port.raw file 0x187bac).
  - Correction: the kernel does write S3_5_C15_C4_0 elsewhere, in a grafted errata block that sets bit 30 (file 0x8b0318). It never sets bit 24.
- **A panic, PMU cut-off or overheating is unlikely (supported):**
  - The battery was at 31 %, 3725 mV and 28.6 C (ioreg52).
  - The root domain asked for sleep, not off or restart.
  - DumpPanic reports appear routinely on boots that did not drop (system-check-20261209-134910.txt:3060-3100).
- **Plausible, not proven:** userland triggers the sleep once the UI is up (display off, then idle sleep). Two things weaken this:
  - The "control" uptimes of 2070-6517 s are a single boot (30-seed). That boot had iOS 17 UI and a backlight-off moment, yet stayed up at least 20 more minutes.
  - The independent pre-ACM-NOWAIT controls ran only 878 s and 656 s.

**Unknown:**
- What actually stops the phone after sleep starts: the CPU parked in WFI, a driver hanging while powering down, or a real power-down after Quiesce followed by a failed wake. All three end the same way.
- Whether powerd or the kernel's idle timer fired the sleep.
- The auto-lock interval.
- How much current a stranded phone draws.
- Why 30-seed did not sleep.

**(c) New check, read-only: a stock way to block sleep exists.** I confirmed the reviewer's lead in the booted kernel (built.raw, sha a1390434…).
- At 0xfffffff007869014-0x…9028 the kernel calls 0xfffffff007880154. That routine looks up the node `"/defaults"` (string at 0xfffffff00709f9de) and reads the 4-byte property `"sleep-disabled"` (0xfffffff00709e618) into gSleepDisabledFlag (0xfffffff0079749b4). It then logs "PMRD: Setting gSleepDisabledFlag to %u from device tree".
- Only one other routine reads that flag: 0xfffffff0078654e4. It tests the flag first and references the reason names `kPMConfigPreventSystemSleep` and `kPMSystemRestartBootingInProgress`. That fits xnu's checkSystemSleepAllowed, but I did not trace it fully.
- The read sits inside a "PMRD: power event %u" handler, behind a one-time flag ([x19+0x1dc] bit 0). Which power event triggers it is unverified.
- `/defaults` exists in the devicetree (ioreg52.txt:10932) and has no `sleep-disabled` today.
- devicetree-patches.json only supports `append-compatible`, `replace-string-entry` and `rename-node`. There is no add-property kind yet.

**One reviewer point corrected.** Extra boot-args do not go through the IB17-2 same-length rewrite. They are appended through `ios17_storage_extra_boot_args`; that is how `aks-endpoint=0` got in (receipt boot_args, now 147 characters). So the real limit is the unverified iBEC boot-args buffer size.

### 1.2 CPU stuck at 0.40 GHz

**Supported (high confidence):**
- The CPU really runs at about 396 MHz: sd52a.txt:25 gives 1892.2M cycles / 4.779 s, and sd53a.txt:25 matches.
- The speed table is intact and Apple's own.
  - The 2-state domain is **SOC**. The **CPU** domain has 7 states: 396/600/912/1200/1512/1800/1848 MHz at 606-1125 mV (ioreg52.txt:615, 641, 663). So "PerformanceStateCount=2" was a misread.
- No CLPC driver is loaded. clpc@2010000 has no child (ioreg52.txt:707) and there are no AppleCLPC* classes. The iOS 16 SSHRD had AppleS8000CLPC with DynamicCPUControl=1 (ioreg-ios16-sshrd-NT6-20261129.txt:632).
- The transplanted ApplePMGR does contain a speed pin, the `ApplePMGR<domain>FixedFreq` boot-arg (0xfffffff005abed14 → 0xaaf91c → 0xac0da0).

**Plausible:**
- Nothing raises the speed because CLPC is missing. This is inferred: no iOS 16 speed was ever measured on this phone.
- cpus=1, wfi=0 and the missing EL3 monitor are not the cause: the speed driver code has no SMC or HVC instructions.

**Unknown:**
- Whether a pin would actually be applied. The CPU domain's controller pointer (domain+0xe0) is set at 0xab41b4 behind a topology check (ml_get_topology_info, 0xab4120) that cpus=1 may affect.
  - The published FixedFreq property does not prove the pin took effect.
- Whether a pin is safe while it bypasses Thermal/UPO (under-voltage) limiting. With wfi=0, 912 MHz is roughly 3.5x the continuous CPU power (an estimate).
- Nothing links the slow clock to the USB drop or the blank screen. It does make everything slow: lsd, shader compiles, SSH banner timeouts.

### 1.3 Blank screen once AGXMetalA9 is installed

**Supported:**
- backboardd creates a Metal device (ioreg52.txt:6525: AGXDeviceUserClient, CommandQueueCount=1).
- At 544 s into boot 52 (sd52a), backboardd's display thread is still swapping frames through IOMobileFramebuffer. Yet no process has a single Metal, AGXMetalA9, AGXCompiler, IOGPU or libagxshim frame.
- Setup, PosterBoard and every MTLCompilerService are idle at that point. This argues against "slow shader compiles" as the cause.

**Plausible, untested rather than indicated:**
- The Metal render path itself is broken. Render pipelines, IOSurface-backed targets and the XPC compiler were never tested (REHOST.md:2135).
- Or CoreAnimation never uses Metal at all. These two cannot be told apart until the QuartzCore frames are symbolized.

**Not shown:**
- That the screen showed lit black frames. The only GPU-counter readings after handover come after the sleep request (poll53:18 onward), and they would read 0 under every hypothesis.
- The 16:35:02-16:36:42 window was never sampled.
- The "blank" may simply be the backlight off, which is the first step of the USB-drop sequence.

**Unknown:**
- Lit-black or backlight off.
- Whether Setup.app (started about 16:34:55) also runs without the driver. The older no-driver boots predate ACM-NOWAIT, so they cannot answer this.
- Whether the AGX counters ever read non-zero on the re-hosted kernel.
- Why /var, a 512 MB tmpfs, had only 87.75 MB free at 544 s in boot 52 (sd52a header).

---

## 2. NEXT BOOT checklist (same bundle, no disk change, owner present)

**Before the boot:**
- Have a camera filming the screen from power-on.
- Battery at 25 % or more. The storage boot does not charge: ExternalConnected=No.
- Open two Terminal tabs on the Mac. Times below count from "SSH OK".

**Setup on the Mac (works in zsh or bash):**
```sh
export SSHPASS='<root password>'                    # the one the boot step uses
SP=~/Developer/plusra1n/Darwin/sshpass
O=(-F /dev/null -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR \
   -o PubkeyAuthentication=no -o PreferredAuthentications=password -o NumberOfPasswordPrompts=1 -o ConnectTimeout=20)
P() { "$SP" -e ssh "${O[@]}" -p 2222 root@127.0.0.1 "$1"; }
G() { "$SP" -e scp -O -r "${O[@]}" -P 2222 "root@127.0.0.1:$1" "$2"; }
D=~/Developer/plusra1n-research/ios17/2026-12-XX-boot54; mkdir -p "$D"   # identifiers inside: keep out of git
CR=/private/var/mobile/Library/Logs/CrashReporter
SD='/usr/sbin/spindump -noIPC -notarget 5 50 -stackshotsOnly -noProcessingWhileSampling -noSymbolicate -noBulkSymbolication -noText -o'
```
The phone has no `grep`, `mkdir` or `rm`, so all filtering happens on the Mac.

**Step A, +0:30. NVRAM and file listing (one small call).**
```sh
P "/usr/sbin/nvram -p; echo @LS; ls -l $CR $CR/Retired /private/var/log/com.apple.xpc.launchd/; echo @PS; /bin/ps -A -o pid,pri,stat,time,etime,comm" > "$D/a-start.txt"
```
- `aapl,panic-info` present: something panicked and the record survived.
- Note the launchd.log size. Copy it in steps C and E only if it is under about 50 MB.

**Step B, +0:45. Start the poll loop in tab 2 (every 15 s, one SSH login per poll, with a loud alert).**
```sh
while :; do t=$(date +%H:%M:%S)
 out=$(P 'echo @RD; /usr/sbin/ioreg -r -n IOPMrootDomain -d1 -w0; echo @BL; /usr/sbin/ioreg -r -c AppleARMBacklight -d1 -w0; echo @ADBE; /usr/sbin/ioreg -r -c AppleMobileADBE0 -d1 -w0; echo @AGX; /usr/sbin/ioreg -r -c AGXAcceleratorG5P_C0 -d1 -w0; echo @UC; /usr/sbin/ioreg -r -c AGXDeviceUserClient -d1 -w0; echo @BAT; /usr/sbin/ioreg -r -c AppleARMPMUCharger -d1 -w0' 2>/dev/null)
 if [ -z "$out" ]; then echo "$t LOST" | tee -a "$D/poll.txt"; else
  printf '%s\n' "$out" > "$D/poll-$t.txt"
  echo "$t $(printf '%s\n' "$out" | grep -E '^@|"IOPowerManagement"|Last Sleep Reason|"IODisplayParameters"|"IdleState"|"SystemConsoleMode"|"PerformanceStatistics"|IOUserClientCreator|AppUsage|CommandQueueCount|"CurrentCapacity"|"InstantAmperage"|"Temperature"|"ExternalConnected"' | tr -s ' ' | tr '\n' ' ')" >> "$D/poll.txt"
  printf '%s\n' "$out" | sed -n '/^@RD/,/^@BL/p' | grep -q -E '"DriverPowerState"=2|Last Sleep Reason' && { printf '\a'; say "reset now"; echo "$t RESET NOW" | tee -a "$D/poll.txt"; }
 fi; sleep 15; done
```

| Poll result | What it means |
|---|---|
| Root domain DriverPowerState 4→2, or "Last Sleep Reason" appears | Sleep is coming (in boot 53 the warning came at least 70 s ahead). **Force-reset now.** |
| Backlight `brightness` value 0, or backlight/ADBE power state lower, while the owner sees "blank" | The blank screen is display-off, not black frames |
| Backlight lit, the owner sees black, backboardd `AppUsage` accumulatedGPUTime 0 | Nothing is submitted to the GPU (render path broken, or CA not using Metal) |
| Same, but accumulatedGPUTime rising | The GPU is rendering. Suspect the display/IOSurface path or wrong output |
| First non-zero TiledSceneBytes or utilisation ever | The AGX counters work on the re-hosted kernel |
| Battery InstantAmperage and Temperature | Drain baseline for any later CPU pin. Stop at a 20 % floor |

**Step C, +1:00. First copy of what /var will lose.**
```sh
G $CR "$D/cr-1"; G /private/var/log/com.apple.xpc.launchd "$D/launchd-1"
```
On the Mac, run `grep -E 'purplebuddy|Setup.app' "$D"/launchd-1/*` to see when and why Setup is launched.

**Step D, +3:30. Second copy and process list.**
```sh
G $CR "$D/cr-2"; P '/bin/ps -A -o pid,pri,stat,time,etime,comm' > "$D/ps-2.txt"
```
DumpPanic recurs about every 2 min, so its content can now be read. Look at what panics (if anything), and at cryptexd and bluetoothd. ReportCrash formats from these can be read with tools/ios17_tests `crash_reason` logic or plain JSON.

**Step E, +4:30. The owner starts pressing Home** (never Power) every ~15 s and says out loud "text / UI / lit-black / off". **At the same time, take spindump 1:**
```sh
P "$SD /private/var/sd54-1.spindump" && G /private/var/sd54-1.spindump "$D/"; spindump -i "$D/sd54-1.spindump" -o "$D/sd54-1.txt"
```
The decoded header gives "Total CPU Time … GHz" and "Free disk space" (the /var fill level).

**Step F, +5:15. Handover window: copy 3, plus dmesg as a best-effort extra.**
```sh
G $CR "$D/cr-3"; P '/bin/ps -A -o pid,pri,stat,time,etime,comm' > "$D/ps-3.txt"; G /private/var/log/com.apple.xpc.launchd "$D/launchd-2"; P 'dmesg' > "$D/dmesg-3.txt"
```
SSH may time out here because the CPU is saturated. Retry once, then move on.

**Step G, +5:45. Spindump 2, during handover.** Same command as step E, with `sd54-2`. Look at:
- backboardd display.primary: Metal or AGX frames present or absent.
- MTLCompilerService CPU time.
- Setup and SpringBoard state.

**Step H, +6:15. Final copy.**
```sh
G $CR "$D/cr-4"
```

**Step I, +6:30. Stop.** Force-reset (Home + Power, about 10 s) into DFU. This is the end of the session unless the optional extension below applies.

**Optional extension (confirm by prevention, never by letting the phone sleep).** Only if all of these hold:
- the poll still shows DriverPowerState 4,
- the owner has been pressing Home since +4:30,
- the battery is above 25 %.

Then keep pressing until +10:00 and force-reset while still pressing.
- Still on USB at +10 with presses: user idle is what triggers the sleep.
- RESET NOW alert despite presses: something other than user idle (or a power-button-like path) triggers it.
- If the alert fires or the phone drops: reset at once, and never leave a stranded phone.

**Do not run:**
- the "stop pressing and wait for the drop" test,
- any FixedFreq pin,
- `find` over /var,
- `install17` anything.

---

## 3. Fix candidates (safest and most useful first)

Labels: **[none]** = no change, **[bundle]** = boot bundle or trust cache only (RAM), **[kernel]** = kernel image, **[disk]** = writes disk1s8 (needs the owner's typed approval).

### USB drop (do this first: it is a safety issue)
1. **[none]** Short or attended sessions as in section 2. Force-reset promptly.
2. **[bundle] Stock devicetree `sleep-disabled`.** The kernel read and the flag check are confirmed in 1.1(c).
   - Still needed before use, all offline:
     - which power event triggers the one-time read,
     - whether 0xfffffff0078654e4 really is checkSystemSleepAllowed,
     - adding an add-property patch kind (`/device-tree/defaults`, `sleep-disabled` = `<01000000>`).
   - No PMU or PMGR writes; it only removes the path that makes them.
   - **Done 2026-12-09 (492ea61, 2f47d4d): NOSLEEP-1.** Offline checks, booted kernel raw a1390434:
     - Trigger: power event 3 (kPowerEventSystemBootCompleted). The call site logs "PMRD: power event %u" with 3, clears
       systemBooting (bit 0 of +0x1dc, 0xfffffff007869004), then calls the /defaults reader (0xfffffff007869028).
     - 0xfffffff0078654e4 loads gSleepDisabledFlag first and returns 0 (sleep not allowed) when it is set; 19 callers.
     - Timing: sleep is refused while systemBooting is set, so boots 51-53 could only idle-sleep after that event, which
       means the read ran on them. A property present in the devicetree from boot is found.
     - `build ios17` refuses to build without it, and `boot ios17` refuses an older bundle.
   - Prove it by prevention: without Home presses the phone stays on USB past +12 min and "Last Sleep Reason" never appears. End with a force-reset.
3. **[bundle]** A RAM-only helper holding a PreventUserIdleSystemSleep assertion. It is new code, and whether powerd honours it here is unknown. It may not cover a power-button sleep.
4. **[bundle]** Boot-arg `noidle=1` via `ios17_storage_extra_boot_args`. The buffer limit is unknown, and it only blocks the kernel's idle timer, not a sleep powerd requests. Weak.
5. **[kernel]** Make checkSystemSleepAllowed always deny sleep. Medium risk. It must not fall through to halt (_shutdownGated, PMU off). Use only if option 2 fails.
6. **Do not attempt:** real sleep/wake support (A9 deep-sleep bit, monitor warm entry, PMU/PMGR S2R sequences).

### Blank screen
**Rolling back AGXMetalA9 should not come first.**
- The drop happens without the driver too.
- Removing it would erase the evidence the next boot is meant to collect.
- It writes the phone's disk.

In order:
1. **[none, offline]** Symbolize the bbd52.txt QuartzCore offsets against the 21H461 shared cache (step-B dsc17 tools; scratch output under 500 MB). This tells whether CoreAnimation takes its Metal path at all.
2. **[none]** The probe boot in section 2.
3. **[bundle]** A RAM-only metaltest render step: a render pipeline through the launchd MTLCompilerService, an IOSurface-backed 1080x1920 BGRA target, readback, then an IOMobileFramebuffer swap. Low-medium risk: a panic is possible and recoverable through DFU.
4. **[bundle]** An A/B test with the AGXMetalA9 and libagxshim cdhashes left out of the trust cache. The result may be ambiguous under cs_enforcement_disable=1; it only counts if backboardd has no AGX client.
5. **[disk]** `install17 gpu-remove`. Do this only if both hold:
   - after steps 2-3, the screen is lit black with backboardd AppUsage at 0 and the render test fails, and
   - the visible boot-51 UI is needed for other work.
6. **[disk]** Seeding a shader cache: not on current evidence (boot 52 argues against compile latency being the cause).

### CPU clock (only after sleep is blocked)
1. **[none, offline]** Trace whether the CPU domain's controller pointer (domain+0xe0) gets set under cpus=1 (topology gate at 0xfffffff005ab4120). Also check the iBEC boot-args buffer size (the string would become 173 characters).
2. **[bundle]** `ApplePMGRCPUFixedFreq=912` in `ios17_storage_extra_boot_args`. That is Apple's own 912 MHz / 750 mV table state.
   - Confirm it only with the spindump GHz reading (about 0.91) or IOReport, not with the registry property.
   - Run short sessions, sample temperature and current, and keep the 20 % battery floor.
   - It bypasses Thermal/UPO limiting, so never 1800 or 1848 MHz until current and temperature have been measured.
   - The runtime setProperties route has the same caveats; to undo it, revert with 0, not 396.
3. **[kernel]** Re-host AppleS8000CLPC from the 4242a4d2 donor: the proper fix, but a large job and medium-high risk. It also changes the IOMGF path, which waits on clpc frame_swap (REHOST.md:2276-2277).
