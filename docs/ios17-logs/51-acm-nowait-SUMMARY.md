# 51-acm-nowait: first iOS 17 lock screen (SpringBoard), 2026-12-09

> **EXPERIMENTAL.** iOS 17.7.11 (21H461) on iPhone 6s Plus (n66ap, A9), tethered storage boot, no Secure Enclave.
> Nothing was written to disk1s8 for this boot; only the boot bundle (kernel) changed.

## What changed
Kernel stage **ACM-NOWAIT** (commit 05e4416): AppleSEPCredentialManager checks once for the SEP endpoint instead of
waiting forever. Four `mov x1,#-1` -> `mov x1,#0` before `waitForMatchingService` for `AppleSEPManager` /
`sep-endpoint,scrd` (wait1 helper 0xfffffff0068eae74 / 0x…eae9c, getSEPEndpoint 0x…eff7c / 0x…effdc). With no endpoint,
ACMContextCreate now fails fast with 0xe00002c9, as on iOS 16, instead of blocking SpringBoard's lock-screen bring-up.

## Sequence (all steps run)
| Step | Result |
|---|---|
| Sync verify | 465 engine files sha256-identical (repo -> Mac working copy) |
| Tests | 684 run, OK in the repo; working copy: 4 non-git-copy errors + 3 free-space checks (Mac 0.45-1.7 GB free) |
| Expected hashes | predicted kernel raw a1390434… before building |
| Build | `build ios17 --replace`: kernel raw **a139043402079a3e4d339e3910863d6491bef4fba8758bbc5373f5cea549d230** (= prediction), im4p cc33c1ea…, kernelcache.img4 1d6d6403…; iBEC 5f24ce20, iBSS dddfa3bb, devicetree 320f8361, sep 93982df5, trustcache 24b27cb7 (2589 entries) unchanged |
| Kernel diff | decoded kernelcache vs the 46-autoboot5 kernel (9e01a420…): exactly the 4 pinned words |
| Plan | `boot ios17 --plan`: 13 steps, nothing sent |
| DFU #1 | iOS 16.7.16 SSH ramdisk (RAM only), SSH OK; `install17 check`: "iOS 17 install 88fc0bcd verified read-only." |
| DFU #2 | `boot ios17` 15:11 ET, rc 0; USB +0 Recovery, +2 none, +26 iOS; SSH OK (xnu-10063.142.1, iPhone8,2) |

## Result
- **Screen (owner photo, about 6 min after boot): the iOS 17 lock screen.** "Enter Passcode — iPhone requires your passcode
  after restarting", passcode field, status bar ("Searching", lock, battery), Emergency button. The verbose boot console is
  gone, so backboardd dismissed the boot overlay: SpringBoard finished startup. First time on this phone.
- Drawn by SpringBoard: PreBoard not running; SpringBoard pid 75 and backboardd pid 106 up 7:07, 0 exits.
- System check (+398 s; `work/targets/n66ap-20B82/ios17-tests/runs/system-check-20261209-151857.txt` on the Mac): booted kernel
  = this build (a13904340207…, acm-nowait 4 sites, sep-unlock 2, rootful 3). pkd, lsd, SpringBoard, backboardd,
  containermanagerd(+_system), cfprefsd, usermanagerd: no exits. cryptexd: 15 SIGSEGV (known). No stackshot this time (SSH
  timed out at that moment).
- **Live, not a stale frame (owner, by hand):** Home press: no visible change (already on the passcode screen). Power button
  once: the screen turned off (SpringBoard display sleep); a single press did not turn it back on. Pressing the power button
  repeatedly: the **"slide to power off"** UI appeared, which only a running SpringBoard draws. Not yet known why a single
  press did not wake the screen (backlight wake path or the lock/wake gesture on this SEP-less boot).
- The passcode prompt is iOS's before-first-unlock screen. The phone has no passcode; with no SEP the device reports itself
  locked after restart. Not changed in this task.

## Known, not chased (separate issues)
- **Touch:** backboardd still waits for a main-screen digitizer (no `multi-touch,n66` personality in the iPad kernel), so the
  passcode field cannot be used. Next separate task.
- /private/var/mobile/Containers/Data/System is still missing (lsd ran without exits anyway).
- cryptexd libimage4 SIGSEGV loop; DumpPanic reports.
- Screen wake on a single power-button press (see above).
- **No blur, very slow UI (owner, photo 2):** the "slide to power off" screen had a solid red background instead of the
  blurred, dimmed backdrop, and its animation was "a slide show". The lock screen (photo 1) also shows the no-blur fallback
  look: flat grey, no wallpaper, outlined passcode field and Emergency button. Reading (not proven): no Metal device in
  backboardd, because the iOS 17 disk has AGXMetalA10.bundle only and the A9 GPU asks for AGXMetalA9, so CoreAnimation
  draws without the GPU on one never-idle CPU. A spindump from the earlier 13:49 storage boot shows backboardd's render
  threads with QuartzCore frames only (no Metal/AGX frames; only sampled code is listed). Next task: AGXMetalA9 userland on
  disk1s8. If blur returns but the red stays, look at the display colour path instead.
- **After the session the phone went black and left USB entirely** (no iOS, Recovery or DFU on the Mac). Cause not confirmed.
  Most likely a flat battery: the storage boot runs `cpus=1 wfi=0` (iBEC patch IB17-2; core idle/wake needs the EL3 monitor
  this kernel never sets up), so the one CPU never idles, with display + GPU on and only Mac USB power; the battery icon in the
  photo was already low. Also possible: the repeated power-button presses ended in a shutdown. A held panic is unlikely (the
  fb-ladder would paint panic text). Check: wall charger, look for the low-battery picture; next boot, read the gauge
  (`ios17-test battery`) at SSH-up and +10 min to measure drain.

## Media
- `51-acm-nowait/lock-screen-photo-1.jpg` (owner photo).
- `51-acm-nowait/power-off-red-photo-2.jpg` (owner photo: red power-off background, no blur). No video recorded on this boot; record one on the next boot.
