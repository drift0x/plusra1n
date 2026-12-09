# iOS 17 progress log (EXPERIMENTAL)

iOS 17.7.11 (`21H461`) installed on `disk1s8` of the owner's iPhone 6s Plus (N66AP, A9 Samsung), booted tethered from
storage without the Secure Enclave. Storage read-only, `/private/var` is a RAM tmpfs. Raw evidence for each boot lives
outside the repo (`~/f2log/` for 26–28, `work/targets/n66ap-20B82/ios17-tests/runs/system-check-*.txt` for the app's
system checks). Times are US Eastern.

## 2026-12-07 — three hold-back fixes boot-tested (26 → 27 → 28)

Starting point: `/private/var` tmpfs (128 MB) filled to 100 % because logd wrote ~121 MB to
`/private/var/db/uuidtext/dsc`; backboardd, lockdown and cfprefsd sat in `xpcproxy`; SSH died after about a minute.

### 26-var512 (tmpfs 512 MB, cfprefsd no longer held back, backboardd still held back) — DFU 13:18
- `/var`: 1 % → 25 % at +19 s (uuidtext 129 MB) → peak 52 % (269 MB) at +163 s → settles 44–45 % (~230 MB). **Never full.**
- cfprefsd (system + user) running after 23 s and stayed up; 0 failed cfprefsd lookups.
- SSH: alive to +32 s, gone +40..+92 s, then alive to the end (+421 s).
- SpringBoard: 17 SIGTRAP exits, each after failed lookups of `com.apple.backboard.system-app-server` and
  `com.apple.CARenderServer` (expected: backboardd held back).
- **Result: the /var fix works.** No need to move logd's uuidtext off tmpfs.

### 27-bbd (stock launchd cache, 512 MB /var, cfprefsd + backboardd on) — DFU 13:36
- `/var` peaks 43 %, never full.
- **backboardd starts** (xpcproxy → running in 29 s) and never exits. CARenderServer / system-app-server lookups stop failing.
- But no display: `disp0` (adbe0,s8000), `sgx` (gpu,s8000) and the backlight have **no driver attached** — the storage
  kernel's H9P/AGX personalities only match t8010. backboardd has CA render-server + wireless0-4 display threads, no local one.
- SpringBoard: SIGABRT loop (16+). Other loops: cryptexd SIGSEGV (libimage4 chip select), lsd SIGABRT, bluetoothd exit 1,
  iomfb_fdr_loader exit 1.
- Screen (owner, ~13:40): verbose text with red/white bands, unchanged.

### 28-gpudisp (storage kernel rebuilt with --gpu --gpu-shims --display d5b, kernel 45bcf581) — DFU 14:27
- `/var` peaks 42 %, never full. SSH gap +40..+64 s, then alive to the end.
- Drivers attached: `disp0` → AppleMobileADBE0, `sgx` → AGXAcceleratorG5P_C0 (+ firmware), backlight → AppleARMBacklight,
  lcd → ApplePinotLCD, display-pmu → Chestnut.
- **backboardd (pid 67) owns the display:** 3× IOMobileFramebufferUserClient, AGXDeviceUserClient,
  IOSurfaceRootUserClient; new `coreanimation.display.primary` + `frameinfo.primary` threads. Never exited.
- SpringBoard: first pid SIGKILLed by backboardd after 50 s (watchdog), the next one stays alive (0.34 s CPU), **stuck**.
- AGX userland gap: the kernel personality names `AGXMetalA9` / `AGXA9Device`; the disk only has `AGXMetalA10.bundle`.
- Screen: not recorded.

### 28 read-only probe (no DFU, no write) — why SpringBoard is stuck
Chain, proven from the stackshot and this boot's unified log (`~/f2log/28-gpudisp-3x-probe-NOTES.md`):
SpringBoard (ControlCenter / FrontBoard) → **lsd** (`_LSCopyServerStore`) → **containermanagerd**
(`-[_LSDefaults userContainerURL]`) → stuck in `-[MCMUserIdentityCache _lock_resync]` → **usermanagerd** answers every
persona query with "No persona array" (813×) → ENOENT.
`persona.kb` (written each boot into RAM `/var`) holds only the `FFFFFFFF-…` key (System id 99 + Default id 199); the
clients run with kernel persona 200 (SYSTEM_PROXY), which is not in it. pkd's nil `containerURL` and missing
InternalDaemon folders are consequences. Seeding folders early was rejected.

## 2026-12-07 evening – 2026-12-08 — repeat storage boots from the app (9 system checks)
16:47 – 22:42 on Dec 7, then 08:53 and 11:07 on Dec 8; each ~190 s uptime. Same picture every time: backboardd no
exits, SpringBoard alive after one watchdog kill, lsd SIGABRT every 20–60 s, pkd SIGABRT in `PKDAnnotationStore
containerURL`, cryptexd SIGSEGV loop. Container folders InternalDaemon/PluginKitPlugin appear from 17:22 on;
`mobile/Containers/Data/System` still missing. Dec 8 kernel adds the sep-unlock lockstate patch (`aks-endpoint=0`):
patch confirmed in the booted kernel, no change to the wall; AppleSEPKeyStore `sep_endpoint()` fails as expected without
a SEP. "Persona IDs the kernel/usermanagerd created: NONE".

## 2026-12-09 — persona blocker, static analysis (no phone)
usermanagerd (`~/f2log/29-persona/NOTES.md`): the boot's `usersession.kb` has user 501 with session UUID
`88EE2608-…`, but `persona.kb` holds only the system-session key `FFFFFFFF-…`. The per-user persona set is created at
the end of the early-boot "load foreground user" step (`sub_100040bf8` → `sub_1000610f8`: "No personas for user …
creating new set of default personas" → "setup kernel personas"), after AKS volume-map and exclaves-registration
steps. Persona 200 is the next free id after 199, so it is likely 501's own System persona, created but never saved
under the session key. Three candidate causes (save failed / key mismatch / early return); the boot's usermanagerd
log decides which. macOS `log show` cannot read the pulled archive; a unified-log parser is needed.

## 2026-12-09 — 30-seed: persona fix verified in RAM (one boot, nothing written to storage)
Same Dec 8 storage-boot bundle. DFU 09:38, SSH OK at boot rc=0, usual SSH gap +40..~+110 s. Evidence: `~/f2log/30-seed/`.
- Baseline (+117 s): `/var` 181 MB / 512 MB (36 %), uuidtext ~147 MB, stable. backboardd, containermanagerd,
  **lockdownd** (first time running), usermanagerd, both cfprefsd up. SpringBoard alive after 3 early exits.
  lsd/pkd SIGABRT loop as before. Screen (owner): verbose text.
- Test: pulled `usersession.kb` (this boot's 501 session `8FEE7F81-…`) and `persona.kb`; added a key for that
  session = copy of the system-session set (System 99 + Default 199); pushed back into RAM `/var/keybags` (verified).
  `launchctl kickstart -k` refused ("Reentrancy avoided"), plain `kill` ignored; `kill -9` (owner OK) -> launchd
  respawned usermanagerd cleanly, phone stayed up.
- **Result: the persona wall is gone.** Unified log (pulled read-only, parsed with macos-UnifiedLogs) before ->
  after the restart: "Failed to fetch persona list" 424 -> 0, listAllPersonaAttributes ENOENT 321 -> 0, empty
  attribute retries 322 -> 0, "Could not compute user identity" 14 -> 0. containermanagerd now sets up directories
  for uid 501 (DP class 4).
- Next wall: lsd/pkd still abort about once a minute — container lookup returns "Found (null)", pkd:
  "unable to locate user container: error 53" in `-[PKDAnnotationStore containerURL]`; lsd aborts in CoreServices.
  `/private/var/mobile/Containers/Data` holds no per-app/system containers yet.
- Next: (1) meaning of container error 53 (code lives in the dyld shared cache, offline); (2) make the persona key
  permanent: earlyboot seeds `usersession.kb` (fixed session UUID) + matching `persona.kb` into RAM `/var` before
  usermanagerd's boot task — needs a disk1s8 write (owner "yes, write").

## 2026-12-09 — 30-seed continued: the user persona set must match the kernel personas (same boot, RAM only)
Same running boot; every change in RAM `/var` only, daemons restarted with `kill -9` (launchd respawns them).
- v2 set: four personas for session `8FEE7F81-…` modelled on the iOS 16.1 boot (System, Default, Universal 4,
  Personal 0 id 1000, `UserPersonaUserODUUID` = session). containermanagerd now finds a personal persona and builds
  uid 501's identity. lsd still aborts, now after 60–120 ms instead of ~20 s.
- lsd's abort, read from the iOS 17 dyld cache (CoreServices +0xcf6cc, cold path at +0x15a0b4):
  **"Could not get user container URL! Must abort."** SpringBoard (restarted) gets through Control Center module
  loading, then blocks in a synchronous LaunchServices call (stackshot: turnstile on lsd). Screen (owner): verbose text.
- Debug logging, RAM only: `DEFAULT-OPTIONS` Level Debug + private data in
  `/private/var/preferences/Logging/Subsystems/{com.apple.containermanager,com.apple.launchservices,com.apple.usermanagerd}.plist`,
  then restart logd. containermanagerd's buffered lines only reach disk when it exits: `kill -9` it before pulling.
- Cause: lsd, pkd and syncdefaultsd run as kernel persona **200, type SYSTEM_PROXY, name `494CC8EE-…`**; their
  (primary-persona) lookups also involve kernel persona **1000, type DEFAULT, name `0F4E83F3-…`**. usermanagerd made
  both in the kernel at boot (uid 501) and then failed to save them. containermanagerd maps kernel name -> user
  identity through usermanagerd's list: random names gave "Found (null) for <name>".
- Fix verified: user set System(3) = id 200 + name `494CC8EE-…`, Personal(0) = id 1000 + name `0F4E83F3-…`. After
  restarting usermanagerd + containermanagerd: "Found <501/501/501/0/1000>" and "Found <501/501/501/2/1000>", the
  **first data container of an iOS 17 boot** (syncdefaultsd, `Containers/Data/InternalDaemon/…`), and pkd stays up
  (85 s+, was ~20 s). lsd is held by launchd's 1200 s crash throttle; `launchctl kickstart` refuses user/501 targets
  over SSH, so test with syncdefaultsd/pkd instead of waiting for lsd.
- Permanent fix (code, not installed): `tools/ios17-boot/plusra1n-persona.c`, started last by plusra1n-earlyboot.
  Waits for the keybags and for uid 501's SYSTEM_PROXY + DEFAULT kernel personas (`kpersona_info` v2: id +4, type +8,
  name +0x58, uid +0x158, as usermanagerd 21H461 reads it), adds the matching set once, restarts usermanagerd, re-adds
  if usermanagerd overwrites it (60 s, max 3). Console shows the persona ids it used. Unit tests build it for the Mac.
  An ad-hoc-signed probe is killed on the phone (not in the boot trust cache), so the kernel read is first tested on
  the next boot. Installing needs owner "yes, write" (disk1s8).

## 2026-12-09 — 30-seed: FIRST iOS 17 UI ON SCREEN (same boot, RAM only)
- 11:03:38 (Mac time) lsd starts with the kernel-matched persona set and **stays up** (first time on iOS 17): gets
  its container, finds no LaunchServices store (first boot), rebuilds it (~48k log lines, ~80 s), posts
  `com.apple.LaunchServices.database`. pkd up 16 min+, no new crash reports.
- The SpringBoard that had been blocked on the dead lsd for 50 min never recovered; 11:07:50 `kill -9` SpringBoard
  -> new SpringBoard (no exits). Owner: screen went from verbose text to **black, backlight apparently off**; after
  one Home press: **white screen, "Press Home to Upgrade"** — the iOS 17 post-update welcome UI, drawn by
  SpringBoard through backboardd. First pixels of iOS 17 UI on the iPhone 6s Plus.
- Owner pressed Home: SpringBoard moved on to the upgrade **"Enter Passcode"** prompt (text field + cursor, no
  on-screen keyboard; no `kbd` process running). So HID buttons reach backboardd -> SpringBoard. budd (Setup
  Assistant daemon) running. Nothing typed: without the SEP the passcode cannot be checked. bluetoothd exit(1) loop
  every ~10 s. Photos: `diagnostics/ios17-first-ui/01-press-home-to-upgrade.jpg`, `02-enter-passcode.jpg`.
- Everything still RAM-only on this boot: persona set pushed by hand, daemons restarted with `kill -9`. Nothing on
  disk1s8 changed. Home not pressed again yet (upgrade/setup flow needs activation + SEP).

## 2026-12-09 — 35-autoboot: persona + migration fixes installed, first boot with no hand steps
Owner "yes, write": `install17 patches` (rebuilt plusra1n-earlyboot with the migration marker, new plusra1n-persona)
from the iOS 16 SSH ramdisk; `install17 check` OK ("install 88fc0bcd verified read-only"); `build ios17 --replace`
(trust cache 2589 entries, both new cdhashes present); boot ios17 rc=0, SSH OK, USB +26 s.
- plusra1n-persona read uid 501's kernel personas on the phone and wrote the set (System 200 / Personal 1000 with this
  boot's kernel names). lsd, pkd, SpringBoard: **0 exits**. Migrator: previousBuildVersion 21H461, PreBoard not run.
- Screen stays verbose. Correction to the entry above: the white screens were **PreBoard**, not SpringBoard; nothing
  has dismissed the boot console since. backboardd: "*** still waiting for a main screen digitizer ***" (touch: the iPad
  kernel has AppleMultitouchN1SPI but no `multi-touch,n66` personality) and SpringBoard: "BYSetupAssistantNeedsToRun is
  YES because !setupDone". SpringBoard loops on "CTServerConnection returned error: (1, 45)" (CoreTelephony, iPad
  Wi-Fi media); nanoregistryd absent (iPad media) and donotdisturbd waits on NanoRegistry; bluetoothd exit(1) loop.
- `kill -9` of a SpringBoard that has been up a few minutes leaves it stuck exiting (`?Es`, zombie, one thread in the
  kernel) and launchd never starts another: do not restart SpringBoard on a running boot.
- Next (code, not installed): earlyboot also writes mobile's com.apple.purplebuddy ForceNoBuddy/SetupDone/
  SetupFinishedAllSteps ("BYSetupAssistantNeedsToRun is NO due to ForceNoBuddy"). Then touch (kernel personality).

## 2026-12-09 — 38-autoboot2: setup skipped as far as the lock screen; SetupVersion gate found
Owner "yes, write": earlyboot with the purplebuddy prefs installed (`install17 check` OK, earlyboot cdhash in the trust
cache), boot ios17 rc=0. Prefs were in place before SpringBoard; lsd/SpringBoard 0 exits. Screen still verbose.
- SpringBoard got much further: PosterBoard, CoverSheet registered, backlight state "active on", widgets, call services.
- But "BYSetupAssistantNeedsToRun is YES to show upgrade mini buddy": ForceNoBuddy is not honoured. SetupAssistant
  21H461 (+0x101f4..): iPhone path reads `SetupVersion` (com.apple.purplebuddy) and shows the upgrade mini buddy
  unless it is > 10; the later checks only fire on ShouldRun*MiniBuddy flags in com.apple.purplebuddy.notbackedup.
  earlyboot now also writes SetupVersion 11 (not yet installed).
- `kill -9` of SpringBoard after ~9 min did nothing at all (still `?s`): no live test possible on this boot.
- Flushing logs without touching SpringBoard: `kill -TERM` logd, then pull.

## 2026-12-09 — 41-autoboot3: setup gate passed; SpringBoard hangs in AppleCredentialManager (ACMContextCreate)
Owner "yes, write": earlyboot with SetupVersion 11 installed (check OK, cdhash in trust cache), boot ios17 rc=0.
- No "BYSetupAssistantNeedsToRun is YES": SpringBoard ran its real startup (migration check-in, backlight state
  ActiveOn, touch stream, CoverSheet, PosterBoard, icon lists, `_completeStartupAfterMainSceneConnect` at 17:27:17Z).
- Screen still verbose. backboardd 21H461 `updateOverlay`: with "No explicit screen owner" it falls back to the system
  shell and dismisses the boot overlay only if that shell is in `shellsFinishedStartup` (or explicitly dismissed).
  SpringBoard never reported finished startup (PreBoard, on the 30-seed boot, did: "Dismissing overlay: shell launched").
- Stackshot (spindump.14): SpringBoard main thread, from FrontBoard scene connect -> SpringBoard ->
  SpringBoardFoundation +203880 -> **ACMContextCreate** (SBF +493708, AppleCredentialManager client lib LibCall.c,
  ioKitTransport) -> IOKit -> blocked in the kernel. With no SEP, the AppleCredentialManager user-client call never
  completes. This is also why `kill -9` of SpringBoard never finished (stuck in the kernel call).
- Next: kernel patch (boot bundle only, no disk write) so the ACM context call fails fast instead of waiting on the SEP.

## 2026-12-09 — 41-autoboot3 fix (code): force MobileGestalt HasSEP=false so SpringBoard skips the SEP auth model
Root cause of the ACMContextCreate hang (above): SpringBoardFoundation chooses its user-authentication model on
`MGGetBoolAnswer("HasSEP")` alone (SBF 0x190071060), not on whether a passcode is set. HasSEP=true -> it builds
SBFUserAuthenticationModelSEP, which calls ACMContextCreate into the dead SEP and blocks the main thread -> backboardd
never sees "finished startup" -> boot overlay (verbose console) is never dismissed. HasSEP=false -> it builds
SBFUserAuthenticationModelJournaledDefaults, which never touches the SEP.
- libMobileGestalt computes HasSEP from device-tree node IODeviceTree:/arm-io/sep (present on this boot) but first reads
  the per-user override /var/mobile/Library/Preferences/com.apple.MobileGestalt.plist (the only override file this build
  reads, xref 0x1a0206018). Obfuscated key for HasSEP = base64(md5("MGCopyAnswer""HasSEP"))[:22] = 7DfjbzhvH/GDkhio1dv8fA,
  verified byte-for-byte in libMobileGestalt 21H461.
- earlyboot now writes that override (false, both flat and under CacheExtra) into RAM /var, next to the setup prefs.
  RAM only, reversible, no disk write. UNPROVEN: the boot test decides whether the lock screen finally draws, and whether
  a device-wide HasSEP=false disturbs anything that currently works (lsd, persona, containers all run on this boot).
- Fallbacks if the override does not take: remove/rename the /arm-io/sep node in the boot device tree (HasSEP handler
  checks node existence; boot-bundle change, risk to iBEC SEP-fw load), or a kernel patch to fail the ACM call fast.

## 2026-12-09 — 44-autoboot4: MobileGestalt per-user override ignored for HasSEP; next: rename /arm-io/sep in the boot DT
Owner "yes, write": earlyboot with the HasSEP override installed (check OK, cdhash in trust cache), boot ios17 rc=0. The
override file was in place before SpringBoard (`7DfjbzhvH/GDkhio1dv8fA` = false), lsd/SpringBoard 0 exits, but
SpringBoard still logged `model: <SBFUserAuthenticationModelSEP ...>` and stalled after `_completeStartupAfterMainSceneConnect`
("we're about to start the workspace", 18:00:26Z); screen verbose. So libMobileGestalt does not take HasSEP from
/var/mobile/Library/Preferences/com.apple.MobileGestalt.plist (flat or CacheExtra). The earlyboot override stays (harmless).
- Next (boot bundle only, no disk write, one DFU): device-tree patch NOSEP-1 (new kind `rename-node`) renames
  /device-tree/arm-io/sep -> nsp (2 bytes). HasSEP's handler probes IODeviceTree:/arm-io/sep by path; AppleA7IOPV2 matches the
  node by compatible `iop,s8000` and AppleSEPManager the child by `iop-nub,sep`, so drivers still attach. iBEC only sets
  `rsepfirmware` on arm-io/sep/iop-sep-nub (prints a `%llx:%d` trace if missing); AMFI/Lockdown Mode treat a missing
  /arm-io/sep/iop-sep-nub/xART as "no xART storage". Bundle diff vs the previous one: only devicetree.img4, 2 bytes.
- Disk: the Mac had 491 MB free; deleted four of my own parsed logs (29/35/38/41 ul.jsonl, findings recorded here).

## 2026-12-09 — 46-autoboot5: NOSEP-1 works (no-SEP auth model), SpringBoard still hangs in ACM (cmd 36)
Boot bundle with NOSEP-1 (devicetree only, 2 bytes; nothing written to disk1s8), one DFU, boot ios17 rc=0, SSH OK at 13:37.
iBEC/kernel are fine with /arm-io/sep renamed. SpringBoard 18:42:28.43Z: `UserAuthenticationController initialized ... model:
<SBFUserAuthenticationModelJournaledDefaults` (was ...ModelSEP on 44). It then got further: workspace start, application library
loaded, chrono/widgets, LaunchServices. Screen still verbose; no "Dismissing overlay". Stackshot /tmp/spindump.15.txt (707 s
after boot): main thread SpringBoard+4235200 (dispatch block) -> SpringBoardFoundation+203880 -> +493708 (ACMContextCreate) ->
IOKit -> kernel, same wait as before; log shows ACM `waiting cmd=36` at 18:42:35.5Z after a com.apple.passd.library step.
So hiding the SEP fixed one ACM caller (the auth model) but not this one; the caller is still to be named.
- SEP investigation (read-only workflow, 9 agents, 3 skeptics): docs/ios17-sep-investigation.md. The SEP is never started on
  this boot (kernel skips iBoot's copy without `sepfw-loaded`; data-protection boot task is plusra1n-noop). ACM waits for
  `sep-endpoint,scrd` with no timeout. A working SEP is possible but not easier (writable xART blocked on both routes; 15.8.8
  sepOS untested with the 17 kernel; on iOS 16 the same SEP answers cmd 36 with acmErr=-3).
- Next: name the cmd-36 caller from the stackshot (SpringBoard+4235200 / SBF+203880) and see whether it can be skipped.

## Where it stands (2026-12-09)
- Solved: /var fill (512 MB tmpfs), cfprefsd, backboardd start, display + GPU drivers on the storage kernel.
- **First iOS 17 UI reached** (white "Press Home to Upgrade" screen) after the persona fix by hand in RAM. Boot-time fix
  `plusra1n-persona` written, not installed. Next: install it (owner "yes, write") and boot with no hand steps.
- Then: AGXMetalA9 userland (only A10 present), cryptexd libimage4 SIGSEGV.
- Record the screen on the next boot.
