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
- Caller named (stackshot /tmp/spindump.15.txt, methods.py over the shared cache): the cmd-36 ACM call is
  lock-screen bring-up. Deepest SpringBoard frames: `+[SBLockScreenManager ...]` -> `-[SBLockScreenManager ...]` ->
  `-[SBLockScreenBiometricAuthenticationCoordinator ...]` (SpringBoard+0x409fc0 = +4235200) -> SpringBoardFoundation+203880
  -> +493708 (ACMContextCreate) -> IOKit -> kernel. (Class names reliable; the tool's selector strings were misaligned.)
  So this caller is on the required path to a lock screen and cannot be skipped by picking another auth model (unlike the
  44/46 passcode-model call). Clean fix is the general kernel one: make the ACM user-client request fail fast when the SEP
  is not running instead of waiting UINT64_MAX, so SpringBoard falls back (no biometrics) and finishes bring-up. This is
  also why a live SEP would not clearly help: on iOS 16 the same path gets acmErr=-3 on cmd 36 (a fast error), which is
  what the kernel patch would produce without the SEP work.
- Next: locate the kernel wait (the UINT64_MAX ACM wait) and change it to a fast failure; RAM-only boot bundle, one DFU.

## 2026-12-09 — ACM cmd-36 wait located in the 21H461 kernel (static, Mac only, nothing built, phone not used)
Read-only disassembly of the pristine iPad kernel `k17.raw` (sha256 5c0822a7…, the one re-hosted), AppleSEPCredentialManager
`__TEXT_EXEC` 0xfffffff0068b8000..0xfffffff0068fabac. Labels: **PROVEN** = I read the instructions myself; **WORKFLOW** = found by
the read-only analysis workflow (4 lanes + skeptics), not yet re-read by hand.
- **Request path (WORKFLOW, entry points checked):** ACMContextCreate -> user client `extPerformCommand` (0xfffffff0068df178) ->
  cmdContext handler (0xfffffff0068ec980; passes the command number from the request) -> `waitForSEPEndpointOutsideACMCommandGate`
  -> command gate -> `performCommandGated` (0xfffffff0068ecb2c) -> `sendSEPCommand` (0xfffffff0068eddf0).
- **Wait 1 (PROVEN):** `waitForSEPEndpointOutsideACMCommandGate(this, cmd)` at 0xfffffff0068eca48. Under lock [this+0x118]: cmd 0
  and cmd 26 return at once; 0xfffffff0068eae40 is a constant `mov w0,#1; ret`; if byte [this+0x120] ("endpoint ready") is set it
  returns. Otherwise it unlocks, logs `"%s: %s: waiting cmd=%u."` (0xfffffff0057613aa — the "waiting cmd=36" line in boots 44/46) and
  calls 0xfffffff0068eae48, which does `waitForMatchingService(AppleSEPManager, -1)` (0x…eae78) then
  `waitForMatchingService(nameMatching("sep-endpoint,scrd"), -1)` (0x…eaea0). Timeout -1 = UINT64_MAX = forever. Only then is
  [this+0x120] set to 1. AppleSEPManager attaches on this boot, so the stall is the scrd wait: that endpoint is published only by a
  running sepOS, and the SEP is never started on the storage boot (docs/ios17-sep-investigation.md).
- **Wait 2 (PROVEN):** `getSEPEndpoint` (0xfffffff0068efe0c, reached from the SEP send/receive helpers) has its own forever-waits:
  if the cached endpoint [this+0x130] is NULL it calls `waitForMatchingService(..., -1)` at 0x…eff80 and, for
  `nameMatching("sep-endpoint,scrd")` (0x…effc8), again at 0x…effe0, then stores the result at [this+0x130] (0x…f0028).
  **So a fix for wait 1 alone would most likely move the stall to wait 2.**
- **The SEP reply itself is bounded (PROVEN):** `sendSEPCommand` picks 5000 ms, or 10000 ms when the request byte is 0x26
  (0x…edfcc..edfd8: `cmp w23,#0x26; mov #0x1388; mov #0x2710; csel`), converted to ns and passed to the send.
- **Normal error returns (WORKFLOW):** all are IOReturn 0xe00002xx. On a reply timeout `sendSEPCommand` returns 0xe00002d6 unless
  `acm_panic_on_sep_response_timeout` is set (then it panics "SEP cmd(%u) timed out…"). The SEP's acmErr is stored in [this+0x148] and
  logged with `ioErr=0x%x acmErr=%d`; where iOS 17 turns acmErr into the code user space sees is **not yet found**.
- **iOS 16 comparison:** the 16.7.16 kernel that boots this phone (raw a3c9874d…, ACM 0xfffffff0066e2000..0xfffffff00671ef44) has no
  `waitForSEPEndpointOutsideACMCommandGate` at all (PROVEN: string absent). With the SEP running there, command 36 gets
  acmErr=-3 and ACMContextCreate returns 0xe00002c9 / -536870199 (KNOWN_ISSUES.md, VPN chain) — a quick error from the live SEP.
  How the iOS 16 kernel maps that, and what it does with no endpoint, is in the workflow lanes but not yet reviewed.
- **Not done:** the final merge of the workflow findings (iOS 16 path, "SEP not running" detection, SpringBoard's handling of a
  failed ACMContextCreate) and the patch design. The merge step was stopped by Anthropic's automated safeguards; it was not redone
  by hand. Raw per-lane results are in the session's workflow journal (Mac only, not in the repo).
- Next: review the lanes, then propose a narrow fix that covers **both** waits and only applies when the SEP is not running; owner
  reviews the change before any build.

## 2026-12-09 — ACM-NOWAIT kernel stage: the SEP endpoint is checked once, not waited for forever (built, not booted)
Mac only, read by hand in k17.raw (5c0822a7…) and checked again in the built kernel; nothing written to the phone. Commit 05e4416.
- **IOService::waitForMatchingService (PROVEN):** ACM stub 0xfffffff0068fa978 -> GOT 0xfffffff006f6c138 -> wrapper
  0xfffffff0077cc5b0 (`mov x2,#0; b`) -> body 0xfffffff0077c09b0. It first returns an already-registered match
  (copyExistingServices, 0x…c0a84) whatever the timeout. Only timeout == UINT64_MAX (`cmn x23,#1` at 0x…c0b64) sleeps forever;
  any other value sleeps to now + timeout, removes the notifier and returns NULL. Timeout 0 = one immediate check.
- **No third wait (PROVEN):** getSEPEndpoint's commandSleep loop (0x…efea8) runs only when [this+0x12c] is set, and that byte is
  set only at 0x…f0270, after an endpoint was found and cached. With no endpoint both lookups log, release and return NULL;
  nothing is cached, so every later call looks again. All four callers of getSEPEndpoint null-check.
- **Error code (PROVEN):** the send helper 0xfffffff0068efb1c (called from sendSEPCommand at 0x…edfbc) returns 0xe00002c9
  (kIOReturnInternalError) on a NULL endpoint; sendSEPCommand then exits through 0x…ee3a0 without its 5/10 s reply wait. That
  is the same code iOS 16's ACMContextCreate returns on this phone (KNOWN_ISSUES VPN chain). SpringBoard's own handling of
  the error was not disassembled; the boot decides.
- **Stage ACM-NOWAIT** (`kernel_acmnowait_17.py`, pinned `acm-nowait-17.json` for both boards, e3 only, after lockstate;
  `--no-acm-nowait` drops it): `mov x1,#-1` (0x92800001) -> `mov x1,#0` (0xd2800001) at the four SEP lookups, each guarded by
  the `bl waitForMatchingService` after it: wait1_sepmanager 0xfffffff0068eae74, wait1_scrd 0xfffffff0068eae9c,
  wait2_sepmanager 0xfffffff0068eff7c, wait2_scrd 0xfffffff0068effdc. Unchanged when the endpoint exists. Fail-closed (the
  request errors). `boot ios17` now requires the stage record; the stale-kernel check knows it. Tests:
  `tests/test_kernel_acmnowait_17.py` (11).
- Also seen, not changed: six more UINT64_MAX waits in this kext, for AppleKeyStore, the Mesa/Pearl biometric driver,
  CoreAnalyticsHub and AppleCredentialManager (not the SEP endpoint). If one is the next stall, the stackshot will name it.
- Sequence: sync verify 465 files identical; tests 684 run, OK in the repo (Mac working copy: the 4 known non-git-copy errors
  plus 3 free-space checks; the Mac had 0.45-1.7 GB free); predicted raw a1390434… = built raw
  **a139043402079a3e4d339e3910863d6491bef4fba8758bbc5373f5cea549d230** (im4p cc33c1ea…, kernelcache.img4 1d6d6403…);
  decoded kernelcache differs from the 46-autoboot5 kernel (9e01a420…) in exactly these 4 words; iBEC 5f24ce20, iBSS dddfa3bb,
  devicetree 320f8361, sep 93982df5, trustcache 24b27cb7 (2589 entries) unchanged; `boot ios17 --plan` OK.
- Next: DFU #1 -> iOS 16 SSH ramdisk -> `install17 check`; DFU #2 -> `boot ios17`; watch for SpringBoard finishing startup.

## 2026-12-09 — AGX-USERLAND stage: A9 Metal user driver for disk1s8 (built, not installed, not booted)
Why: boot 51 drew the UI without the GPU. The owner saw "slide to power off" as a slide show with a solid red backdrop
instead of the blur (`ios17-logs/51-acm-nowait/power-off-red-photo-2.jpg`); the lock screen also had the no-blur fallback
look. The iOS 17 disk has AGXMetalA10.bundle only; the A9 GPU kernel driver names AGXMetalA9.
- `src/plusra1n/agx_userland17.py`, profile `agx-userland-17.json` (both boards): the 16.7.16 AGXMetalA9 that passed
  metaltest 30/0 RAM-only on 2026-12-05 (input sha256 ee722624…, cdhash c5e18b61…) gets `LC_LOAD_DYLIB
  @loader_path/libagxshim.dylib`; the one import Metal 17 dropped (`_copyAndNullifyRefsInDescriptor`) is bound to the shim
  (bind opcode at 0x1bffd5 0x3e -> 0x1e, n_desc at 0x1cddc0 0x0900 -> 0x0e00). Every changed byte is checked; unsigned
  result fe572c8f…; ad hoc signature, cdhash **f92f1bad…** (same on every sign). libagxshim.dylib (684450829f…) goes inside
  the bundle as is; 46 other bundle files pinned. Tar root-owned and repeatable (b2693572…).
- On the full system the RAM-only workarounds are not needed: Metal finds `/System/Library/Extensions` itself and the
  compiler runs as MTLCompilerService under launchd (the 17 AGXCompilerCore has the G5 backend).
- `install17 gpu-build` (Mac only), `install17 gpu` (typed `INSTALL A9 METAL DRIVER`; adds the NEW folder
  /System/Library/Extensions/AGXMetalA9.bundle, refuses a folder that is not ours, checks every file size; nothing iOS 17
  ships is replaced), `install17 gpu-remove` (typed `REMOVE A9 METAL DRIVER`). Not part of `install17 all`.
- Storage-boot trust cache adds the two cdhashes only while `install17-gpu` is recorded; `boot ios17` (and `--plan`)
  refuses a bundle whose trust cache does not match.
- Tests: 14 new, 698 OK in the repo; working copy 696 + 2 Mac free-space failures (1.3 GB free). Plan and gpu-build pass.
- Untested on the phone: render pipelines and CoreAnimation with the 16 driver on 17 Metal (2026-12-05 covered compute,
  blit, textures, events). If backboardd fails with it, `install17 gpu-remove` from the iOS 16 ramdisk undoes it.

## 2026-12-09 — 51-acm-nowait: FIRST iOS 17 LOCK SCREEN (SpringBoard), no disk write
One DFU to the iOS 16 SSH ramdisk (`install17 check`: install 88fc0bcd verified read-only), one DFU to `boot ios17` with the
ACM-NOWAIT kernel (raw a1390434…; only these 4 words differ from 46-autoboot5). USB iOS at +26 s, SSH OK.
- **The phone shows the iOS 17 lock screen**: "Enter Passcode — iPhone requires your passcode after restarting", status bar
  ("Searching", lock, battery), Emergency button. Boot console dismissed = SpringBoard finished startup. PreBoard not running;
  SpringBoard pid 75 / backboardd pid 106 up 7 min, 0 exits; pkd, lsd, containermanagerd, usermanagerd 0 exits.
- Live: the power button put the display to sleep, and repeated presses brought up "slide to power off" (SpringBoard UI).
  A single press did not wake the screen (open). Home: no visible change on the passcode screen.
- So the ACM endpoint wait was the last blocker before the lock screen; failing fast with 0xe00002c9 is handled by SpringBoard.
- Open: touch (backboardd still waits for a digitizer, no `multi-touch,n66` personality), screen wake on one press, the passcode
  prompt itself (no SEP = locked after restart; the phone has no passcode), cryptexd loop. Summary + photo:
  `docs/ios17-logs/51-acm-nowait-SUMMARY.md`. No video this boot.

## 2026-12-09 to 2026-12-10 — boots 52-68 (details in the per-boot docs)
- 52-53: A9 Metal user driver on disk1s8 (`install17 gpu`); the phone left USB after 7-9 min: idle sleep it cannot
  wake from, so the storage boot now carries a no-sleep devicetree patch (53-triage-plan, 54-nosleep).
- 54-57: dark display after Home (wake-frame analysis), then compressed CoreAnimation frames rejected by the display
  controller; d5d (compression off) gave the first CoreAnimation frames on screen (57-d5d).
- 58-60: GPU rendering fixed: the first clean iOS 17 UI on the 6s Plus (60-gpu-fixed).
- 61-66: touch bring-up in stages, each owner-approved: t1 dry, t2 power-control handover, t3f powered (the chip answers,
  display unaffected) (61-64, 66).
- 65: the SEP boots on iOS 17 and then asks for xART (RAM only; SEP work is paused).
- 67-68: touch firmware loads (Family ID 92, 45x15 sensor, ResetCount 0); backboardd then crash-loops (the proximity
  "Placement" abort, as on iOS 16).

## 2026-12-10 — 69: TOUCH WORKS ON iOS 17 (backboardd proximity patch, one disk1s8 file)
- `install17 prox` (owner's typed "yes, write"): `/usr/libexec/backboardd` replaced by the 21H461 proximity patch (two
  NOPs, same words as 20H392), original kept as `backboardd.plusra1n-orig`; the storage-boot trust cache carries its
  cdhash and `boot ios17` refuses a bundle that does not match. Reviewed adversarially; the install fails closed.
- Boot 69: backboardd stable for 10 minutes and opened the touch driver; `hidwatch` (new receive-only HID monitor) logged
  1530 digitizer events; the passcode screen's selection followed the owner's finger. Touch power follows the display.
- Input was laggy: events delivered in bursts. 69-touch-stage5-prox.md.

## 2026-12-10 — 70-72: CPU speed pin, input "way smoother" (RAM-only, iBEC boot-args)
- Cause of the lag (review workflow, 70-cpu-pin-plan): one core at 396 MHz, no CLPC driver; the touch hardware path is
  clean (SPI counters, zero timeouts).
- Apple's `ApplePMGRCPUFixedFreq` boot-arg works in this kernel without the EL3 monitor. Guarded in `boot17.py`: only
  396/600/912 as exact ASCII text (a leading 0 or non-ASCII digit would run 1848 MHz), Samsung board only, read back
  from the patched iBEC, separate `CPU <MHz>` confirmation at boot.
- Boot 71 (600 MHz): 0.60 GHz measured; "definitely less laggy", still batched. Brief −587 mA screen-use peak.
- Boot 72 (912 MHz): 0.91 GHz measured; "way smoother": events delivered almost one at a time (median 12 ms), hitches up
  to about 1 s remain. −323 to −531 mA, under 29.5 °C, no stop rule fired. The bundle stays at 912 (`49f7feb`).

## 2026-12-10 — 73: daemon hold-back (disk1s8 launchd cache)
- bluetoothd, cryptexd, DumpPanic set Disabled (owner's typed "yes, write"). All three gone, nothing crash-loops, but
  audiomxd's Bluetooth audio plugin then spins (27 % CPU) and launchd serves it (50 %): worse than boot 72.
- Code now holds back cryptexd and DumpPanic only; the phone still has the bluetoothd hold-back until the next
  `install17 patches`. 74-holdback-boot.md.

## 2026-12-10 — 76: SEP + xART plan (Mac only, read-only; plan 75 paused)
- iOS 17's gigalocker needs the `.gl` on a **read-write APFS** volume, handed over with `seputil --gigalocker-init`
  *before* `--load` (doc 65 skipped it). Same code in the 15.8.8, 16.7.16 and 17.7.11 kernels; the phone's `.gl` parses
  cleanly. Blockers on the storage boot: H6 (global APFS read-only), NOSEP-1, no `/mnt7`.
- Plan: never write the real xART. Give iOS 17 a RAM copy (`hdik ram://` + APFS, mounted rw at first mount): E1 first
  (no kernel change), then the storage boot with a new fail-closed kernel stage H6R. Then AKS needs
  `no-effaceable-storage` (keep H3) and a RAM keybag step. Backup is file-level (a volume image does not exist on APFS;
  the container is 14.9 GiB). 76-sep-xart-plan.md.

## 2026-12-11 — 76 overnight (Mac only)
- Backup done read-only (Dec 10, about 11:07 PM ET): xART gigalocker unchanged since Dec 6 (sha `de81b1a5…`, 3 reads).
- `ios17-test sep-ram` written and reviewed by independent skeptics against the real binaries; 6 fixes, no blocker.
  E1 bundle for it built (kernel `70dde81a7d25…`, NOSEP-1 off for that build only, back on in the profile). Next: 3c,
  one E1 boot, owner-approved DFU + `LOAD SEP`.
- `tools/xart/plusra1n-ramdisk`: guarded RAM-disk helper for the storage boot (IOKit-resolved, never a disk number).
- H6R research stopped by Anthropic's real-time cyber safeguards: paused, back to the owner.

## 2026-12-11 — 76 step 3c: SECURE ENCLAVE UP ON iOS 17, xART SERVED FROM RAM (E1, RAM only)
- One E1 boot (owner-approved DFU). `sep-ram --reuse-ram-xart` after a too-strict copy check (`14123e5`).
- `SEP/OS is alive`; kernel opened the RAM gigalocker (`Enable bypass mode on inode 16 on xART@disk1`); AppleSEPXART
  fetched SEP-xART, USER-xART and the Locker; AppleSEPKeyStore negotiated v2. `sep-booted = Yes` for 120 s, no alarms,
  no `e00002d8`. Details: `docs/ios17-logs/76-sep-xart-plan.md` section 9.
- State after 3c: phone left on the E1 boot (RAM only; a force reset clears it). Raw run logs kept locally in
  plusra1n-research `ios17/2026-12-11-sep-3c` (not in git). Next is the owner's call: the storage boot needs a writable RAM
  xART; the H6R kernel change is paused (section 8), so the open options are a way that keeps H6 unchanged (Mac,
  read-only research) or pausing here.
- Keybag research: no-passcode system bag = one `MKBKeyBagCreateSystem(NULL, dir)` call (restore model). The kernel
  Effaceable side is still open. 76-sep-xart-plan.md section 8.

## 2026-12-11 — 77: SEP on the normal storage boot, research verified, code written (Mac only, not built for the phone)
- Plan, research and every verdict: `docs/ios17-logs/77-sep-storage-plan.md`; raw lane and skeptic results in
  `docs/ios17-logs/77-research/` (workflow wf_3ce2aa4a-46b, 4 lanes + 6 skeptics, Mac read-only).
- Order solved by launchd itself (PROVEN): the SEP starts in the `data-protection` boot task (plusra1n-sep), right after
  earlyboot and before keybag, usermanagerd and every LaunchDaemon. Stages: S1 = SEP only (`aks-endpoint=0` kept),
  S2 = plus a no-passcode RAM system keybag (`MKBKeyBagCreateSystem(NULL, "/private/var")`, needs NOEFF-1).
- H6R kernel stage written: one exactly-32 MiB external (RAM) APFS container may mount read-write, NVMe stays read-only;
  last kernel stage; 19 words, 44 pins, old words / pins / encoding checked by hand in k17 and e3. Skeptic fixes
  applied (exact size for NS_02, placement after the sha-gated stages, probe-path pins, two new stop rules).
- plusra1n-sep hardened from the seputil skeptic (exit 5 only, AppleSEPKeyStore wait, markers out of /var/run);
  plusra1n-keybag gates written, creation step not built (S2 refuses). `ios17-test sep-check` and `mkbstate` added.
- Corrections recorded in plan 76: a non-xART bag *does* write BAG1 without `no-effaceable-storage`; "EFFACEABLE ROLL"
  is not a stop line.
- Nothing built into a bundle, nothing installed, no DFU. Waiting on the owner: hold-backs (cryptexd/DumpPanic,
  mobile.obliteration, SepUpdateTimer), the ramdisk DFU + typed write for `install17 patches`, then the S1 boot.

## 2026-12-11 — 77 S1: first SEP-stage storage boot; plusra1n-sep refused, volume-name bug fixed
Details: `docs/ios17-logs/77-s1-boot.md`.
- Hold-backs (owner): cryptexd, DumpPanic, mobile.obliteration, SepUpdateTimer. Engine synced (755 files identical).
- **H6R ran on the real e3 storage kernel for the first time: `e3 H6R: 2 sites, 44 pins`** (kernel `03ca11fa…`).
- Ramdisk DFU 6:29 AM (battery 100 %), owner-approved `install17 patches` 6:31 AM (plusra1n-sep/keybag, sepOS + `.gl`
  copies, 4 hold-backs), checks OK; S1 bundle built (`sep_stage 'sep'`, `h6r`, `plusra1n-sep=1`, `aks-endpoint=0` kept).
- S1 boot 6:45 AM: USB +24 s, SSH OK, Hello screen. **plusra1n-sep made the 32 MiB RAM disk and formatted it, then
  refused "no volume on the RAM disk"; the boot went on SEP-less, nothing written outside RAM** (fail-safe held).
- Cause (PROVEN, read-only reads on the boot + Mac repro): `volume_refusal` split the BSD name at the first `s`, the
  one in "disk", so every volume (`disk5s1`) was refused. Never unit-tested, never run on the phone (E1 did it by hand).
  Fixed with tests (`0ad19f1`). sep-check's xid alarm (3465 > 3461) predates the boot: this morning's approved
  install; the baseline needs updating after each install.
- Also: `plusra1n-dmesg` (sep-check's kernel-log reader) pinned in the storage trust cache (`ffe060b`).
- Next: ramdisk DFU + approved `install17 patches` with the fixed plusra1n-sep, rebuild, S1 boot again.

## 2026-12-11 — 77 S1 boot 2: RAM xART mounted read-write; refused at init_data_protection's wording
- Fixed plusra1n-sep installed (owner OK, 7:01 AM), S1 boot 7:05 AM: **the 32 MiB RAM volume mounted read-write on
  `/private/xarts` (H6R working on the phone) and init_data_protection registered the RAM gigalocker (exit 5).**
- plusra1n-sep refused: init_data_protection's own Preboot load failed with an ENOENT *open* line, not the predicted
  *lookup* line. Same meaning, different text; fail-safe held. H6 line lost from the wrapped kernel log by sep-check time.
- Fix `0014863` (Mac-tested on the verbatim output): accept either known Preboot failure strictly, refuse other-state
  lines, require sep-booted = No before `--load`, keep an early kernel-log copy. Not installed yet. Details: 77-s1-boot.md.

## 2026-12-11 — 77 S1 boot 3: SECURE ENCLAVE UP INSIDE THE NORMAL STORAGE BOOT
- `0014863` installed (owner OK, 8:46 AM), xid baseline 3471 (`c78369d`), S1 boot 8:51 AM: plusra1n-sep passed every
  gate, init_data_protection accepted by the new rule, `seputil --load` exit 0, **`SEP/OS is alive` at +52.3 s and
  `Enable bypass mode on inode 16 on xART@disk5`** (the RAM xART). sep-booted = Yes. STOP-RULE ALARMS: none; NVMe
  hibernate-locked, xid unchanged (3471).
- AKS still fast-fails by design (`aks-endpoint=0`), so the sks-endpoint wait did not pass and the screen stays on
  Hello. That is S2's job. Details: 77-s1-boot.md, boot 3.

## 2026-12-11 — 77 step F (Mac only): S2 prerequisites built
- **Bug found:** the "key store attached" check matched a class that does not exist (`AppleSEPKeyStore`; the real one
  is `AppleKeyStore`), so S2's keybag gate could never have passed. Replaced by `aks-ready.h` (AKS's own "negotiated"
  line, as seen on E1).
- NOEFF-1 (keybag stage only), the plusra1n-keybag create step (one `MKBKeyBagCreateSystem(NULL, "/private/var")` in a
  watched child, every gate first, no unlock or passcode), usermanagerd's fatal paths read, sep-check stop lines and an
  NVRAM watch. Tests: 1008 run, only the known STORAGE_TOUCH failure. Details: 77-sep-storage-plan.md section 8.
- Not installed; the S1 bundle must not be rebuilt before the next approved install (cdhashes changed).

## 2026-12-11 — 77 S2: SEP + NO-PASSCODE SYSTEM KEYBAG; PAST HELLO TO SETUP
- Owner-approved install 9:54 AM (new plusra1n-sep + plusra1n-keybag), baseline 3474, S2 boot 9:58 AM: SEP up and AKS
  negotiated 1.5 s after the load; `MKBKeyBagCreateSystem(NULL, "/private/var")` returned 0; **lock state 3 (no
  passcode), unlocked since boot, 0 failed attempts**. STOP-RULE ALARMS none; NVMe read-only, xid unchanged; NVRAM
  unchanged. **Screen: Hello, then Setup** (first time past Hello on iOS 17). Details: 77-s2-boot.md.

## 2026-12-11 — 77 S2 + Wi-Fi: networks listed in Setup
- Owner-approved `install17 wifi` 10:20 AM (34 pinned BCM4350 files into the iOS 17 dext), baseline 3475, S2 boot
  10:22 AM: the chip boots (firmware 7.64.133.15), `en0` up. **Setup lists Wi-Fi networks.** No on-screen keyboard
  appears for the password. Details: 77-s2-boot.md.

## 2026-12-11 — 77 S2 + keyboard: Wi-Fi joined in Setup; activation needs internet
- Owner-approved `install17 keyboard` 10:42 AM (`KBLayouts_iPhone.dat`), baseline 3476, S2 boot 10:44 AM: **the
  on-screen keyboard works**; the Wi-Fi password was typed and the network joined (check mark). Setup now shows
  "Unable to Activate … without an internet connection". Details: 77-s2-boot.md.

## 2026-12-11 — 77 S2: activation blocked by the held baseband (no IMEI)
- Wi-Fi internet works (HTTPS to Apple established). Activation fails on the phone before any request is sent:
  `BBNotAnswering`, "No IMEI in CT mobile equipment info dictionary", MobileActivation "Failed to copy ingest data".
  The cellular modem is held on these boots (`P1-hold-baseband`) and not brought up under iOS 17. Details: 77-s2-boot.md.

## 2026-12-11 — 78 first modem boot: modem on PCIe, CommCenter loads no modem driver
- Owner-approved install (11:35 AM: new launchd, plusra1n-bbfs, bbfs copy, firmware held aside), baseline 3480, modem
  build (H2 released as the last kernel stage), boot 12:02 PM: STOP-RULE ALARMS none. **The modem enumerates on PCIe and
  AppleBasebandPCI attaches**; the status bar shows "Searching". But CommCenter loads no CommandDriver library
  (`kNoBaseband`), so the modem stays at boot stage 1 and activation still fails. Details: 78-baseband-plan.md section 8.

## 2026-12-11 — 78 modem boots under iOS 17; activation now blocked by the SEP credential manager
- 4:30 PM ET owner-approved `install17 baseband-fw` (fixed: tar rooted at `/private/preboot/<boot hash>`, `fc5d4d2`;
  the 4:21 PM try refused at extraction with nothing written), baseline 3489 (`9e029f2`), modem boot 4:33 PM: STOP-RULE
  ALARMS none. **The cellular modem booted**: `Baseband bootup succeeded`, `Booted -> IsReady`, `radio alive`,
  `updating imei <private> for slot kOne` (4:35 PM ET). No updater flash/erase. SIM tray empty (`kInsertedNoSim`).
- Setup retries 4:37 and 4:42 PM still show "Unable to Activate … without an internet connection". The real failure is
  local: `createTunnel1SessionInfo` -> `SEPClientObject: createKey` -> AppleCredentialManager `SEP returned error,
  request = 4, info = -3` (`err = -536870199`, 0xE00002C9) -> `ACMContextCreate failed` -> MobileActivation "Failed to
  copy ingest data". No request reaches Apple. Details: 78-baseband-plan.md section 12.

## 2026-12-11 — 78: why every ACM command fails on S2; fix built (Mac only, ~4:50-5:30 PM ET)
- Cause (read in the logs and the 21H461 / 20H392 kernels): before its first command the kernel's credential manager
  sends the SEP a one-time init (`performSCRDInitialization`, req=1 'SCRD' + 0x0a, logged as `SEP cmd(10)`) and sets its
  done flag **even when the send fails**. With ACM-NOWAIT the first command runs ~0.1 s after the kext starts, ~50 s
  before plusra1n-sep boots the SEP: the init fails (0xe00002db), the flag latches, and the SEP refuses every later ACM
  command with -3 (ACMContextCreate 0xE00002C9). Every S2 boot logs this; on the 3c RAM boot the SEP was up first and the
  init succeeded (`cmd(10) acmErr=0`).
- Fix built, owner OK: kernel stage ACM-SCRD-RETRY, one word (0xfffffff0068eddec `b <flag store>` -> `b <flag store + 4>`):
  a failed init is sent again on the next command. Kernel `a474a3a3440c…` = previous modem build `916f7723…` + that word.
  No disk1s8 write needed. Not booted yet. Details: 78-baseband-plan.md section 13.

## 2026-12-11 — 78: boot with ACM-SCRD-RETRY (5:54 PM ET): init delivered, ACM still refused
- Owner DFU 5:53 PM, S2 + modem boot with kernel `a474a3a3440c…`; sep-check STOP-RULE ALARMS none, keybag lock state 3,
  xid 3489, modem radio alive. Battery 68 % and charging before the boot.
- `SEP cmd(10) … acmErr=0` right after the SEP came up: **the init now reaches the SEP**. But commands 25, 36 (context
  create, activation's key) and 51 are still refused with -3, as on the 3c RAM boot. So the lost init was not the whole
  cause. Next (Mac only): compare how the iOS 16.7 and iOS 17 kexts build these requests. Details: 78 section 14.

## 2026-12-11 — 78: the kernel's ACM requests match iOS 16.7; ACM probe built (Mac only, ~5:58-6:15 PM ET)
- -3 is `kACMErrorBadParameter`. Command numbers, the request header, command 25's payload, context create's payload
  and the shared-buffer setup are the same in the iOS 16.7 and iOS 17 kexts, so the refusal is more likely the SEP's
  state or how the bytes reach it than the request format.
- New read-only probe `acmprobe` (ping, get-environment-variable 0..47, one context create deleted at once, via iOS 17's
  LocalAuthentication) and `ios17-test acm-probe`; pinned in the trust cache, bundle rebuilt (kernel unchanged
  `a474a3a3440c…`, trust cache 2602). Not run yet. Details: 78 section 15.

## 2026-12-11 — 78: probe boot (6:21 PM ET): the probe could not open the credential manager
- Battery 67 % (not charging at 6:16 PM), owner DFU 6:20 PM, boot with the probe bundle; sep-check STOP-RULE ALARMS
  none. The system's ACM traffic repeats the 5:54 PM boot (init accepted; 25 / 36 / 51 refused with -3).
- `acm-probe`: every call returned 0xE00002E2; the kernel refused the user-client open (`failed MACF`), so no command
  reached the SEP. Next (Mac only): the entitlements the system's own ACM clients carry. Details: 78 section 16.
- Re-signed the probe with `com.apple.security.iokit-user-client-class = [AppleCredentialManagerUserClient]` (what
  unsandboxed daemons use; coreauthd has the sandbox-exception form); cdhash `6359cf3d…`, bundle rebuilt, kernel
  unchanged. Not run yet.

## 2026-12-11 — 78: second probe boot (6:38 PM ET): the SEP refuses every ACM command, even ping
- Battery 62 % (not charging), owner DFU 6:37 PM; sep-check STOP-RULE ALARMS none. The re-signed probe reaches the SEP:
  ping (cmd 29), 46 variable reads (cmd 25) and context create (cmd 36) all get -3 (bad parameter); only the init is
  accepted. So the SEP's session is incomplete, not the requests. Lead: EDU-mode detection right after the init fails
  on every boot (`_COMM_PAGE_MULTIUSER_CONFIG not available yet`). Details: 78 section 17.

## 2026-12-11 — 78: every kernel ACM layer matches iOS 16.7; raw probe built (Mac only, ~6:45-7:00 PM ET)
- EDU lead ruled out (iOS 16.7 never sends that variable). The command header, mailbox message, shared-buffer
  registration (AppleSEPManager) and the init match 20H392 byte for byte in meaning; the sepOS is encrypted. So the
  refusal is SEP-side state. New `acmprobe raw` (direct user client: ping byte sweeps + one unknown command), pinned
  and in the bundle, not run. Details: 78 section 18.

## 2026-12-11 — 78: raw probe boot (7:03 PM ET): the SEP refuses every request before reading it
- Battery 56 % charging, owner DFU 7:03 PM; sep-check STOP-RULE ALARMS none. 514 pings with every byte-5 and byte-6
  value, a ping with payload, and an unknown command (240) all got the same -3 from the SEP: its credential manager
  refuses all work after accepting the init. The SEP runs the 15.8.8 sepOS (correction); the ACM protocol is the same
  in 15.8.8, 16.7 and 17. Next: a baseline from the iOS 16.7.16 port (needs the owner). Details: 78 section 19.

## 2026-12-11 — 78: stock 15.8.8 baseline built, storage hidden (Mac only, ~7:10-7:32 PM ET)
- The iOS 16 ports are gone (install17 replaced disk1s8), so the baseline is a RAM-only run on the phone's stock 15.8.8
  kernel: `boot-stock-sshrd --no-storage` (devicetree holds apcie and nvme-mmu: no NVMe, Effaceable or real xART) and
  `ios17-test sep-ram-stock` (the 3c recipe, then the raw ACM probe). Built and tested; not run. Details: 78 section 20.

## 2026-12-11 — 78: stock baseline attempt 1 lost to a hand-run `ioreg -l` (8:50-8:52 PM ET)
- Owner DFU ~8:50 PM (battery unread: SSH on the iOS 17 boot was already going down; last reading 50 % at 7:33 PM, not
  charging). `boot-stock-sshrd --no-storage` booted fine at 8:51 PM (Darwin 21.6.0, SSH OK). A hand-run battery read
  with a full `ioreg -w0 -l` (not part of the test) then hung the phone: blank, off USB, no self-reset. That hang is
  already documented (sep-research H2 notes). SEP not loaded, probe not run, nothing written. Details: 78 section 21.

## 2026-12-11 — 78: stock baseline attempt 2 stopped at the RAM xART; GPT fix proven on the phone (9:34-9:45 PM ET)
- Boot OK, B0 passed; the run stopped before the SEP: on 15.8.8, newfs_apfs on the bare ram:// disk leaves no volume
  node (its APFS only probes APFS-typed partitions) and file-backed hdik images attach read-only. A GPT written onto
  the RAM disk makes it re-probe into disk0s1; formatting that gives a read-write xART (proven twice, RAM only).
  sep-ram-stock now does this (stock15 only). Battery not measurable on this ramdisk. Details: 78 section 22.

## 2026-12-12 — 78: stock baseline answered: the cause is iOS 17's kernel side (9:12-9:16 AM ET)
- Stock 15.8.8 ramdisk, storage hidden, SEP loaded late on a RAM xART (as on iOS 17): SEP/OS alive, and its credential
  manager answers: init 0, ping 0 (x4), unknown command 240 -3 (correct). On iOS 17 every command got -3. The
  late-load / RAM-xART path is ruled out. Next: Mac-only diff of the iOS 17 vs 16.7 req=4 send path. Details: 78 s23.

## 2026-12-12 — 78: next split prepared: the probe on the iOS 17 kernel with a bare ramdisk (Mac only, ~9:20-9:50 AM ET)
- Static checks found no send-path or addressing difference (iOS 17 is a T8010 kernel build; same OOL control code,
  same endpoint 10, no SEP DART on this phone). sep-ram (E1) now runs the raw probe when its bundle trusts it; E1 kernel
  rebuilt (70dde81a7d25, as 3c). The bundle build waits for the owner's admin dialog. Details: 78 section 24.

## 2026-12-12 — 78: E1 + probe: the cause is in the iOS 17 kernel (10:00-10:08 AM ET)
- iOS 17 kernel with a bare ramdisk, SEP loaded on a RAM xART: init accepted, every command -3 (ping included), as on
  the full boot. With the stock 15.8.8 kernel the same SEP answers. Userland and boot order ruled out. 78 section 25.

## 2026-12-12 — 78: cause found and patched: iOS 16+ request header vs the 15.8.8 SEP (Mac only, ~10:10-10:35 AM ET)
- iOS 16/17 put a 28-byte v1 header in front of every SEP credential-manager command; the 15.8.8 kernel (and SEP)
  use none, so the SEP refuses everything after the header-less init. New kernel stage ACM-V0 (2 words in
  sendSEPCommand: no header for req=4; 8-byte reply floor). S2 bundle rebuilt (kernel 28313411f0dd). 78 section 26.

## 2026-12-12 — 78: ACM-V0 works on the phone (10:34-10:37 AM ET)
- S2 + modem boot, battery 100 %: the SEP's credential manager now answers iOS 17 (ACMPing 0 via LocalAuthentication,
  ~23 system commands answered, no cmd 36 error). Left: cmd 25 -7/-1 for some variables, cmd 51 -3. Next: activation
  in Setup. 78 section 27.

## 2026-12-12 — 78: activation now stops only at the IMEI (10:39-10:49 AM ET)
- Two attempts, same generic screen; mobileactivationd: "Failed to retrieve IMEI" before any request; no ACM error.
  CommCenter: IMEI(ready=0) although the modem booted; not timing (12 min later the same). 78 section 28.

## 2026-12-12 — 78: IMEI root cause narrowed (owner-requested workflow, ~10:58-11:29 AM ET)
- The modem's one serial-number reply today had no IMEI; on Dec 11 it did (`updating imei ... slot kOne`). iOS's code drops
  nothing. Correction: on Dec 11 activation passed the IMEI step and failed at signing-key attestation (ACM, now patched).
  Next: restart CommCenter once on the phone to re-ask the modem (owner OK). 78 section 30.

## 2026-12-12 — 78: re-query: the modem itself has no identity on this boot (11:35-11:48 AM ET)
- CommCenter restarted (owner OK), modem power-cycled, still no IMEI; MEID empty too. The served RAM efs1.bin was
  rewritten at boot. The modem runs on defaults; hypothesis: it rejects the old pinned efs1 as stale. No more modem
  boots until understood. 78 section 31.

## 2026-12-12 — 78: second workflow + factory-data lead (~11:50 AM-12:28 PM ET)
- Identity missing at the modem's first answer; iOS has no version check; modem-side state is the leading (unproven)
  explanation. New: the Hardware volume (disk1s5) with the baseband factory data is not mounted on our boots, so
  CommCenter's bbcl/bbpv/bbpc lookups fail. Next: read-only mount + one CommCenter restart (owner OK). 78 section 32.

## 2026-12-12 — 78: factory data mounted; the phone's RAM /var is full (12:28-12:35 PM ET)
- Hardware volume mounted read-only (bbcl, bbpv present); CommCenter restarted; still no IMEI. /private/var (512 MiB tmpfs)
  has been 100 % full since ~07:42 PST, which invalidates the same-boot tests. 78 section 33.

## 2026-12-12 — 78: fair factory-data test: still no IMEI (12:36-12:40 PM ET)
- /var freed (RAM caches truncated), CommCenter restarted with the factory data mounted: still no IMEI; CommCenter still
  cannot read the local factory data although it exists. Next: why (Mac only). 78 section 34.

## 2026-12-12 — everything wired into the app + engine cleanup (owner request, ~12:50-1:35 PM ET)
- New engine commands for what was run by hand: `ios17-test diag` (read-only state: battery, RAM /var, factory data, IMEI
  present or missing, activation log), `phone-logs` (unified log -> .logarchive + text on the Mac), `hardware-ro`
  (factory data read-only), `commcenter-restart`, `var-trim` (ask first; RAM only), `bbfs-capture [--pin]` (Baseband
  Data read-only on the iOS 16 ramdisk), `sep-backup --rebaseline` (after a restore only; asks); `build ios16-sshrd
  --kernel-from ... --keep-sep-node` (E1 SEP tests without hand-editing NOSEP-1).
- RAM /var size: plusra1n-earlyboot reads `plusra1n-varsize=<MB>` (256-1024, default 512); SEP-stage storage boots pass
  768 (takes effect after the next `install17 patches`). The iOS 16 full-system boot is refused while disk1s8 holds iOS 17.
  The console now tries the iOS 17 launchd SSH (2223) first: the app's live console works on iOS 17 (300 lines in 20 s).
- App: iOS 17 Full system is the first card (diag, sep-check, acm-probe after boot); Update boot programs; Install
  everything (after a restore) in one SSH-ramdisk session; SEP test 2 (E1 + probe), stock 15.8.8 baseline; iOS 17 phone
  tools card; picker grouped (iOS 17 / iOS 16 / tests / folded kernel ladder); stale notes fixed. Tests: 1153, only the
  known STORAGE_TOUCH failure.
- Experimental release (owner request): https://github.com/drift0x/plusra1n-experimental/releases/tag/v0.1.6-exp.1
  (pre-release; built from a clean export of aab2b2e; DMG sha256 7cb4de4f...; bundle scanned for personal data: none).
- **IMEI back (1:35-2:30 PM ET, 78 section 35):** iOS's mount phase bind-mounts the Hardware volume's factory data onto
  /System/Library/Caches/com.apple.factorydata (bindfs, read-only, needs com.apple.private.bindfs-allow); our earlyboot
  replaced that phase and skipped it. `fdrbind` / `ios17-test fdr-bind` + CommCenter restart: IMEI, MEID, IMEI SVN
  present (boots 1:55 and 2:27 PM ET). earlyboot does the bind itself on the modem stage after `install17 patches`.
- **Activation reaches FairPlay (2:31-2:34 PM ET, 78 section 36):** session with Apple's server opened and answered, then
  "Failed to compute activation signature: -42052" (FairPlay), locally, twice. The screen slept once and would not wake
  (known port bug: a slept screen does not wake); rebooted and kept awake by tapping.
- App: **Get modem identity** (`ios17-test modem-identity`: fdr-bind + CommCenter restart + IMEI wait + bbfs-save), run
  by the Full system card after its checks; Check phone shows the newest activation error. Experimental release (owner
  request): https://github.com/drift0x/plusra1n-experimental/releases/tag/v0.1.6-exp.2 (pre-release; clean export of
  be11c8e; DMG sha256 29eede9c...; bundle scanned for personal data: none).
- **IMEI fix permanent (2:53-3:01 PM ET, 78 section 37):** owner-approved `install17 patches` (disk1s8 only); the next
  boot had the factory data bound by earlyboot and IMEI/MEID present from the first CommCenter; RAM /var 768 MB.
- Experimental release (owner request): https://github.com/drift0x/plusra1n-experimental/releases/tag/v0.1.6-exp.3
  (pre-release; clean export of a829e9f; DMG sha256 9021af6c...; bundle scanned for personal data: none).
- **After-restore path audit (owner question, 3:10 PM ET), not complete:** (1) `prepare-install17` (iOS 17 media on the
  Mac) is not a step of "Install everything (after a restore)"; install17 refuses without it. (2) No command captures
  the phone's own personalized Mav13 modem firmware: baseband-fw.json points at a hand-read copy (2026-12-11) in the
  private research folder and at the Dec 2 restore's Preboot hash folder; a new restore changes both, so `install17
  baseband-fw` would refuse. Needs a read-only `baseband-fw-capture --pin` like bbfs-capture. (3) The card's note says
  "Install screen up to its capture step"; install17 also needs the 16.7.16 installer ramdisk built and booted, and on
  16 GB phones "Make room". Never tested end to end from a restore.
- **Gaps closed on the Mac (78 section 38):** `prepare-install17` and `baseband-fw-capture --pin` in the after-restore
  card; modem firmware folder computed from the iOS 17 boot ticket (D21E…, the 16.1 target's) instead of a constant;
  card note lists the prerequisites for both iOS 16 targets. Tests: only the known STORAGE_TOUCH failure.
- Experimental release (owner request): https://github.com/drift0x/plusra1n-experimental/releases/tag/v0.1.6-exp.4
  (pre-release; clean export of 3ca7452; DMG sha256 a4d77e94...; bundle scanned for personal data: none).
- **FairPlay -42052 (78 section 39, read-only):** the activation signature is FairPlay's; fairplaydeviceidentityd is
  built around BAA (Basic Attestation Authority) certs fetched from Apple. Correction: my "no network" check was on the
  wrong boot; the owner had joined Wi-Fi on the failing one. Cause open; next: the unified log from a failing attempt.
- **-42052 lead (78 section 40):** log of a failing activation with Wi-Fi up. The FairPlay DRM session with Apple and the
  SEP signing both succeed; the failure is local at "compute activation signature". mobileactivationd logs
  `internal_build: true` (production system, but cs_enforcement_disable/AMFI-off make os_variant report internal) and has
  `UseQACertificates`. Likely internal -> QA certs the device lacks -> -42052. Candidate fix (RAM only, to design): force
  os_variant to production before activation, then retry.
- **Experiment result (78 section 42):** built install17 activation-internal-patch, applied it (disk1s8, original kept,
  cdhash in the rebuilt trust cache), booted. The daemon logs internal_build: false now, but activation fails identically
  at -42052. So the internal-build/QA theory is REFUTED. Patch left installed (harmless, reversible). -42052 is a
  FairPlay signature-compute failure independent of internal_build; remaining leads are a 15.8.8-sepOS-vs-iOS-17 FairPlay
  identity mismatch or the request contents.

## 2026-12-11 — session close (about 10:15 AM ET)
- Phone: last command was the read-only `ios17-test system` on S1 boot 3 (8:56 AM ET); nothing sent to it since. It
  was left on S1 boot 3 (not charging there); a force reset clears it.
- disk1s8 holds plusra1n-sep `40fef8b5…` (the S1 build). Main now has newer plusra1n-sep and plusra1n-keybag, so the
  next approved `install17 patches` must carry them before any rebuild. NVMe xid baseline 3471.
- Commits today after S1: `83a75a4` (step F code), `71f42ed` + `5b1696b` (step F docs, hand-checks, owner's decision to
  keep `kernel_lockstate_17` on the first S2 boot). All pushed; engine copy identical.

## Where it stands (2026-12-11) — taking over? Start at `docs/ios17-logs/77-HANDOFF.md`
- SEP proven on the phone in RAM (76 step 3c) and **on the normal storage boot (77 S1, boot 3, 8:51 AM)**.
- **S2 booted (9:58 AM): SEP + no-passcode RAM system keybag, lock state 3; the phone reaches Setup.** Next (owner's
  choice): get from Setup to the home screen without a passcode. Exact steps and rules: 77-HANDOFF.md.
- **Afternoon (78):** Wi-Fi and keyboard work in Setup; the cellular modem boots under iOS 17 (4:33 PM). Activation is
  blocked because every ACM command fails. ACM-SCRD-RETRY (5:54 PM boot) fixed the lost SEP init, but commands 25 / 36 /
  51 are still refused with -3; the kernel builds them as on iOS 16.7. Probes (6:38 and 7:03 PM boots): the SEP (15.8.8
  sepOS) refuses every ACM request, even an unknown command, before reading it; every kernel layer matches iOS 16.7.
  Next: the stock 15.8.8 RAM-only baseline (78 section 20).

## Where it stood (2026-12-10)
- Working on iOS 17 from disk1s8 without SEP: display, GPU UI, touch (lock screen / Hello screen), USB SSH.
- CPU pinned at 912 MHz on one core; never above 912 without CLPC. The battery does not charge on this boot.
- Pending on the phone: re-run `install17 patches` (bluetoothd back) at the next ramdisk visit.
- Next: the passcode screen. Read-only investigation done (75-passcode-screen-plan.md): the "requires your passcode
  after restarting" subtitle is the Before-First-Unlock case; SpringBoard reads lock state via MobileKeyBag (not ACM,
  so the shipped kernel_lockstate_17.py has no effect here). Chosen path: Option A (kernel, RAM-only) — report
  unlocked/no-passcode for the lock-state selectors only, crypto stays failing. Decisive open question: does
  MobileKeyBag return the AKS error verbatim (A works) or map it in userland (only a disk patch could). A read-only
  locate analysis was started then stopped before reporting.
- Later: `hidwatch` v2, the second core and AppleS8000CLPC.
- Open: no passcode keypad (no SEP), the remaining input hitches, charging on iOS 17.

---

# Earlier handoff (2026-12-07, merged from GitHub main 9c38f7e)

Kept verbatim for history; the entries above are newer.

## iOS 17.7.11 (21H461) storage boot on iPhone 6s Plus (n66ap, A9): progress log and handoff

> **EXPERIMENTAL. NOT BOOTING TO A UI. NOT FOR USERS.**
> Nothing in this log is proven to reach the home screen. It records research state as of
> 2026-12-07, about 14:45 ET. The phone is a tethered experimental device.

Branch: `ios17-f3-aks-keybags`. The day's work is the 11 commits `2c6598b`..`7b8785d` on top of `e744586`.
Labels used below: **PROVEN** = observed on the phone or checked byte-for-byte. **INFERRED** = reasoned, not yet observed.

## 1. Current state (after the 28-gpudisp boot, 14:27 ET)

- **Furthest point reached (PROVEN):** The iOS 17.7.11 system installed on disk1s8 boots from storage with the A9 GPU and
  display kernel stacks. Every display/GPU node now has a driver attached:
  `disp0` -> AppleMobileADBE0, `sgx` -> AGXAcceleratorG5P_C0 (+ AGXFirmwareKextG5P), backlight -> AppleARMBacklight,
  `lcd` -> ApplePinotLCD, display-pmu -> Chestnut. backboardd (pid 67) opens 3x IOMobileFramebufferUserClient,
  AGXDeviceUserClient and IOSurfaceRootUserClient, and has a `com.apple.coreanimation.display.primary` thread
  (27-bbd had only wireless display threads). No kernel panic.
- **SpringBoard (PROVEN):** no longer crash-loops. The first SpringBoard (pid 36) was SIGKILLed by backboardd after 50 s.
  The second (pid 176) stayed running to the end of the watch. It is hung: its ControlCenter.ModuleRepository thread is
  blocked in a mach_msg receive, and `frontboard.repositorymanager.init` waits on that lock (0.34 s CPU).
- **pkd and lsd (PROVEN crash loop):** both abort about every 40 s. pkd: NSException in
  `-[PKDAnnotationStore containerURL]` <- `initWithDatabase:`. lsd: SIGABRT on the CoreServices launchservices.defaults queue.
  Container directories such as `/var/containers/Data/PluginKitPlugin`, `/var/containers/Data/InternalDaemon` and
  `/var/mobile/Containers/Data/System` do not exist on the RAM `/var`. containermanagerd and containermanagerd.system are running.
  **INFERRED:** pkd/lsd abort because their containers are missing, and the SpringBoard ControlCenter repository wait is
  downstream of these two services. containermanagerd/usermanagerd behaviour is under investigation (read-only).
- **Metal userland (PROVEN):** the GPU personality asks for `MetalPluginName = AGXMetalA9` / `AGXA9Device`. The iOS 17 disk
  has only `AGXMetalA10.bundle`. The RAM-only GPU test that passed metaltest 30/0 used the 16.7.16 AGXMetalA9 plus the
  in-process compiler, staged by hand. **INFERRED:** apps cannot draw with Metal until AGXMetalA9 is on the disk.
- **Other crashers (PROVEN):** cryptexd SIGSEGV loop (throttled; in libimage4 `img4_chip_select_personalized_ap`);
  bluetoothd exit(1) loop (stacks report "LeSecurityManager hit a keychain problem"); DumpPanic SIGTRAP
  (EXC_BREAKPOINT; this is the crash-report daemon, not a kernel panic); iomfb_fdr_loader exit(1) after about 41 s.
- **SSH and /var (PROVEN):** SSH alive +0..+29 s, dead +40..+64 s, alive again from +69 s to the end (+423 s).
  `/private/var` tmpfs (512 MB) went 1% -> 26% -> 43%; never full.
- **Screen:** verbose text; the last lines on the owner's photo come from the display path (a display-type query). Not
  yet analysed in detail.

## 2. Chronological log: fixes and rejected approaches

| # | Change (commit) | Result | Label |
|---|---|---|---|
| F2 | Storage boot reached "Early boot complete" but the Mac never saw USB | On iOS 17 the kernel only enumerates after userspace calls `IOUSBDeviceControllerSetDescription`, which only configd (after lockdownd) or the ramdisk's restored_external does | PROVEN (static, two lines) |
| USB fix (`2c6598b`) | New boot program `plusra1n-usb`, started by plusra1n-earlyboot after dropbear; sets `standardMuxOnly`, serial `plusra1n-ios17` | Phone enumerates on USB as `plusra1n-ios17` and SSH works on every later boot | PROVEN |
| F3 keybags | Deadlock chain: no `/private/var/keybags` -> usermanagerd cannot save persona.kb -> containermanagerd waits -> sandboxed daemons stuck mid-exec -> SpringBoard waits on cfprefsd | Link 1 fixed live by creating keybags (live test) | PROVEN |
| SEP wait | After keybags, containermanagerd blocked on a kernel mutex held by a kernel thread waiting forever for `sep-endpoint,sks` inside AppleSEPKeyStore | AppleSEPKeyStore reads boot-arg `aks-endpoint`; value 0 selects its "SEP not available" fast path | PROVEN (static + live stackshot) |
| aks-endpoint=0 + keybags (`0701f03`) | `aks-endpoint=0` added to the iOS 17 iBEC only (`ios17_storage_extra_boot_args`); earlyboot creates `/private/var/keybags` 0700 root:wheel | `kern.bootargs` shows `aks-endpoint=0`; keybags exists; persona.kb and usersession.kb written by usermanagerd. Screen shows the "SEP is not booted / no sks endpoint" fast-path messages | PROVEN |
| -v drop (`39b5be6`) | Removed `-v` from the iOS 17 boot args, hoping the AKS console spam starved the system | SSH still died about 1 min after boot without -v | REJECTED |
| -v revert (`1cca108`) | Reverted the -v drop; verbose text is back | iBEC back to the 5f24ce20 build | PROVEN (hashes) |
| Freeze diagnosis (23-fast, 24-stack, 25-hold) | SSH-dead windows, then a system that looked frozen | Launchd log kept writing during the SSH-dead window, so it was not a whole-kernel freeze. **Root cause (PROVEN):** the 128 MB `/private/var` tmpfs was 100% full (131072/131072 KB); logd wrote a 121,309,531 B uuidtext file (`/private/var/db/uuidtext/dsc/...`) about 9-11 s after launchd start. Everything writing to /var then hit ENOSPC. INFERRED: the SSH-dead windows are CPU starvation on `cpus=1` during the earlyboot copy + spawn storm | PROVEN / INFERRED |
| Launchd hold-back mechanism (`3c9b991`, `e41459c`, `6b038a3`) | Signed launchd service cache (`/System/Library/xpc/launchd.plist`) with chosen daemons `Disabled: true` (stock mechanism), ad hoc detached signature with 4 KiB pages, cdhash added to the storage-boot trust cache; built from the phone's installed launchd.plist(.orig) because the Cryptex install replaced root.dmg's; originals kept as `*.orig` | 25-hold boot: backboardd and both cfprefsd did not start; lockdownd, mobileactivationd, runningboardd, configd running | PROVEN (worked as a tool) |
| 26-var512 (`a6ff886`) | `/private/var` tmpfs 128m -> 512m; cfprefsd re-enabled; backboardd still held back | /var peaked at 52%, never full; both cfprefsd running. SpringBoard SIGTRAP loop: failed lookups of backboardd's services (held back) | PROVEN |
| 27-bbd (`4e22cb1`) | backboardd re-enabled; empty hold-back list = stock launchd service cache (original launchd.plist + Apple's .sig restored from `*.orig`, no extra cdhash) | backboardd running (29 s xpcproxy), never exited; no more failed lookups. SpringBoard SIGABRT loop. ioreg: `disp0` (adbe0,s8000) and `sgx` (gpu,s8000) had **no driver**; the iOS 17 kernel's display/GPU personalities match only t8010 (A10): AppleMobileDispH9P, AGXG9P | PROVEN |
| DT-compat idea (28-dtcompat) | Add `disp0,t8010` / `gpu,t8010` to the device tree so the stock A10 drivers match | REJECTED before building: the storage kernel still has the stock A10 GPU driver AGXG9P (RTKit firmware model), wrong generation for the A9; `disp0,t8010` would start AppleMobileDispH9P with its A10 profile and none of the H8 leaf classes (B4 without a correct leaf panicked, null+8) | REJECTED |
| 28-gpudisp (`165e7a1`, `7b8785d`) | Storage boot requires the GPU (+shims) and display d5b kernel; kernel rebuilt with `--pcie e3 --gpu --gpu-shims --display d5b` (same stacks that passed RAM-only: metaltest 30/0; AppleMobileADBE0 on disp0, splash swap, AppleARMBacklight). First build refused: "the stage output is not the kernel display-graft.json was derived on" (rootful changed the d1 output). `derive_display_graft.py` re-run on the new d1 output c65c04d5: identical in every section; pinned | See section 1: all drivers attached, backboardd clients, SpringBoard alive but hung | PROVEN on phone (drivers, clients); UI NOT reached |

## 3. Build and boot procedure (full sequence, do not skip steps)

Work is done on the owner's Mac working copy of this repo (not a git checkout); the box repo is the git source.
One change at a time. Every boot needs the owner to put the phone in DFU by hand.

1. **Sync verify:** sync the box tree to the Mac working copy, then compare sha256 of every file (Mac vs box). 28-gpudisp: 385 files identical.
2. **Tests:** run the unit test suite on the Mac. Known unrelated errors: 2 (missing .gitignore / docs json in the non-git working copy). 28-gpudisp: 637 run, only those 2.
3. **Expected hashes:** write down the expected hashes before building (kernel raw, kernel im4p, bundle files).
4. **Kernel (only if the kernel changes):**
   `./run.sh --target n66ap-21H461 ios17-kernel ... --pmu --sn2400 --charging --pcie e3 --gpu --gpu-shims --display d5b`
   (the storage boot refuses a kernel without GPU shims + display d5b since `165e7a1`).
5. **DFU #1 -> iOS 16 SSH ramdisk:** `./run.sh --target n66ap-20H392 boot ios16-sshrd`
6. **install17 check (read-only):** `./run.sh --target n66ap-21H461 install17 check` -> expect "iOS 17 install 88fc0bcd verified read-only."
   Run `install17 patches` only when boot programs or the launchd cache changed (it installs earlyboot/usb/dropbear and the launchd cache, originals kept as `*.orig`).
7. **Build the storage-boot bundle:** `./run.sh --target n66ap-20B82 build ios17 --replace` (old bundle kept as `ios17-storage.prev-N`).
8. **Trust-cache and bundle check:** compare sha256 of `output/targets/n66ap-20B82/ios17-storage/*` with the expected hashes; check the trust-cache entry count and that our programs' cdhashes are present.
9. **Plan before boot:** `./run.sh --target n66ap-20B82 boot ios17 --plan` (prints every device step, never touches USB).
10. **DFU #2 -> iOS 17 storage boot:** `./run.sh --target n66ap-20B82 boot ios17`, with the Mac USB timeline running from bootx.
11. **USB timeline:** expect +0 Recovery, +2 none, about +21..+25 iOS (serial `plusra1n-ios17`), then SSH over iproxy.
12. **Post-boot probes over SSH:** aliveness watcher, `df` of /private/var, launchd state, crash reports, ioreg for display/GPU nodes, stackshot (spindump). Keep probes read-only.

### Current boot args (iOS 17 iBEC, from the 28-gpudisp build log)
```
rd=disk1s8 debug=0x2014e cs_enforcement_disable=1 panic-wait-forever=1 -v keepsyms=1 panic=0 wdt=-1 ioimageloader.debug.csr-access=1 aks-endpoint=0
```

### Current expected hashes (28-gpudisp bundle, sha256)
```
kernel raw       45bcf581e96f7fbb94a9c9613c2b869fcaba52b94cda1ade290ba6b6e8c271a8
kernel im4p      feef92bcd4047a87f34886112d23d91d4a2c26130d08961f1d475b312d6d22cc
kernelcache.img4 61bdfb8a33a3d06148f4ebee3f8785cbe9c227d97fb9891f8ec3d792d380ed0d
devicetree.img4  64c29f8533df680831b21daa925e82bd60922774b5a51f28bdf380d0c2bcd37b
iBEC.img4        5f24ce20928feedc6d372345eaf3f9f6135c881f16f80a1cc53bfa1535eddbfc
iBSS.img4        dddfa3bbe5124133354cb38cc382c5f513c182a4175b9b34c3246b0d4cc0fd12
sep.img4         93982df54838362c6d4434fd31cc5ef3740697b03d2c6423829be9c9e6a08ceb
trustcache.img4  da2ff5485347b56762457da677a22237a86cbef406e111f129b06226aec2eb32
```
Kernel raw 45bcf581 = dry build 785f4d8b (e3 + GPU + display d5b) + the 3 e3 rootful sites (8 bytes).
Current phone disk: launchd service cache = stock (originals kept as `*.orig`); `/private/var` tmpfs 512 MB; keybags created by earlyboot.

## 4. Next steps (priority order)

0. **NOSLEEP-1: PASSED on boot 54** (`docs/ios17-logs/54-nosleep-SUMMARY.md`). Idle sleep is requested at +7 min and
   refused; the phone stays on USB. Next: the display stays dark after a Home press (backlight off at display idle), and
   the battery does not charge on storage boots (keep sessions short, charge in stock iOS 15.8.8 between tests).
1. **Container directories in earlyboot (read-only investigation first).** Confirm which container classes pkd and lsd need
   (PluginKitPlugin, InternalDaemon, ...) and whether containermanagerd is supposed to create them on a RAM `/var`.
   If confirmed, have plusra1n-earlyboot create them after the skeleton copy, the same small pattern as the keybags fix.
   Needs the owner's approval before any change to the phone, and the full sequence in section 3.
2. **AGXMetalA9 userland (stage built 2026-12-09, `install17 gpu`).** Install from the iOS 16 SSH ramdisk after the owner's
   typed "yes, write", rebuild the storage boot, boot, and check blur, animation speed and backboardd. Changes the phone's
   disk: separate owner approval.
3. Re-check SpringBoard's ControlCenter module-repository wait after 1.
4. Remaining crash loops: cryptexd (libimage4 personalized AP chip select), bluetoothd (keychain / SEP-less),
   iomfb_fdr_loader, DumpPanic.
5. Watch the `sep-endpoint,scrd` wait in AppleSEPCredentialManager (AMFI developer-mode path); `aks-endpoint=0` does not cover it.

## 5. Where the logs and diffs are

- In this repo: `docs/ios17-logs/` (copies of the per-boot summaries below), `docs/research/ios17/REHOST.md` (full research log).
  - `ios17-logs/F3-FINDINGS.md`, `20-f3-live-SUMMARY.md`: keybags deadlock.
  - `ios17-logs/21-aks-10-SUMMARY.md`: aks-endpoint=0 + keybags boot.
  - `ios17-logs/22-nov-SUMMARY.md`, `23-fast-SUMMARY.md`, `24-stack-SUMMARY.md`: -v drop boots, SSH deaths.
  - `ios17-logs/25-hold-SUMMARY.md`, `25-hold-40-FREEZE-FINDINGS.md`: hold-back test and the /var-full root cause.
  - `ios17-logs/26-var-SUMMARY.md`, `27-bbd-SUMMARY.md`, `28-gpudisp-SUMMARY.md`.
  - `ios17-logs/28-dtcompat-STOP.md`: why DT-compat was rejected. `28-gpudisp-NOTES.md`: display-graft re-derive.
- On the owner's Mac: the `f2log` folder holds every raw boot log, watcher output, crash reports and sync/expected-hash files.
- On the box: the `f3-probe` folder holds the diffs (`22-aks-keybags.diff`, `26-var512.diff`, `27-bbd.diff`, `28-gpudisp.diff`),
  stackshots and the containermanagerd/usermanagerd investigation.

## 6. Safety rules

- **Phone:** tethered and experimental. Only the owner puts it in DFU. Never write the Data, xART or Preboot volumes; the H6
  hold keeps APFS read-only. Never change device identity. Never run `install17` steps that write (rootfs/cryptex) without the
  owner's explicit go. No disk change (for example adding AGXMetalA9 or container dirs) without the owner's approval.
- **Full sequence every time:** sync verify, tests, expected hashes, plan before boot, install17 check, build + trust-cache
  check, USB timeline. Do not strip steps or replace a blocked thorough pass with a thin workaround.
- **Mac:** never stop, kill or restart anything on the owner's Mac without permission; only own processes by exact PID.
- **GitHub:** do not publish unproven experimental work as a release; no tags, releases or DMGs.
- **Home screen + hacktivation toggle (78 section 44):** hactivation patch works; iOS 17 reaches the SpringBoard home
  screen. App: Extras toggle 'Activation bypass (hacktivation)' = install17 activation-hactivate / -restore (21H461
  engine target, typed approval via the app's prompt sheet). Experimental release v0.1.6-exp.5 (clean export 52dc37b;
  DMG sha256 74d7c973...; bundle scanned, none). Local bypass only; -42052 bypassed, not solved.

## 2026-12-12 — state after the activation work (~7:15 PM ET)
- **Phone:** iOS 17.7.11 reaches the SpringBoard HOME SCREEN (hactivation). SEP (RAM keybag), touch, GPU, Wi-Fi, and the
  modem's real IMEI/MEID all work. Last boot was the hactivation test boot; fine to sleep or reset to DFU.
- **Permanent:** IMEI fix in earlyboot (factory-data bind on the modem stage) — IMEI present from the first CommCenter,
  no button, every boot (78 section 37).
- **Shipped (drift0x/plusra1n-experimental):** v0.1.6-exp.2..exp.5 pre-releases. exp.5 adds the Extras toggle
  "Activation bypass (hacktivation)" (install17 activation-hactivate / -restore). App also has Get modem identity,
  Save/Serve modem file system, Copy modem firmware, and the after-restore path (prepare-install17 + baseband-fw-capture).
- **Understood:** real activation fails at FairPlay sign -42052 because the iOS 17 boot fakes Data Protection (RAM
  keybag, fake-key effaceable, no persistent /var); iOS 16 activates because it is a persistent install with REAL Data
  Protection (78 sections 45-46). Not a FairPlay/A9 wall. FairPlay kernel RNG warning is likely a red herring.
- **Roadmap + vetted plan:** 78 sections 47-48 (persistent install + un-hold effaceable + real keybag + retry; 13 steps,
  all recoverable by restore; stays tethered; only adds online services over the hotfix).
- **Kernel foundation not built yet:** Step 3 (skip the H3 effaceable hold) is spec'd — a mechanical build flag that
  subtracts one hold id, zero kernel code bytes, keep pcie='e3' (78 section 48). Step 2 (relax the APFS container
  read-only enforcement so the NVMe Data container mounts read-write) is not yet targetable: no confirmed way to identify
  the real NVMe Data container at the nx_mount/nx_rw_update decision point (H6R's discriminator is RAM-disk specific).
  Nailing that discriminator is the open research item before the foundation can be built.
- **Commits today:** through 684598c on main. Research files (logs, efs saves, pulled binaries) local only in
  plusra1n-research / scratchpad, never in git.


## 2026-12-12 evening — route-2 research: per-volume read-write is impossible; "own container" = repartition NS_01 (Mac only, read-only, 78 section 49)
- Owner directed route 2 (separate persistent container so H6R-style fail-closed discrimination returns). Read-only
  kernel review of k17.raw proves the read-only decision is per CONTAINER: `nx_mount` sets the mark `nx+0x12b`
  (0x679c8d8) gated by H6, and `nx_rw_update` (0x66d3538) refuses the rw upgrade (EROFS/err 30, line 2129) on the same
  H6 container answer, with no per-volume branch. So one volume cannot be read-write while its container is read-only.
- The internal flash is one big namespace NS_01 (~16 GB) with one APFS container holding iOS 17 (disk1s8), iOS 16 Data
  (disk1s2), xART (disk1s3) and the rest. No spare large namespace (NS_02 = 8 MiB, NS_06 = held raw Effaceable). So
  "own container" means repartitioning NS_01: shrink the stock container + write a new GPT entry + newfs a second
  container — a partition-map + stock-container APFS write (forbidden by the brief), on a kernel that has never written
  NAND via APFS.
- Honest trade: route 1 (fail-open the whole stock container) is easy to build but exposes iOS 16 + xART on every boot;
  route 2 concentrates the danger in a one-time provisioning write (still touches iOS 16 + xART, can take the whole
  drive), but if iOS 16 survives it, steady-state boots are fail-closed and protect iOS 16 + xART. The route-2
  discriminator is buildable (small edit to the H6R cave: internal + exact disk0s2 size). Nothing applied; needs
  read-only phone checks (free space, namespace/GPT) and the owner lifting the partition-table / shared-xART rules
  first. 78 section 49.

- **2026-12-12 evening — Route 1 step 2b: plusra1n-keybag real-persistent mode (Mac only; 78 section 52).** Same one
  MKBKeyBagCreateSystem call; a new real_gates() (persistent cprotect apfs /private/var, Effaceable present, NOEFF-1
  absent) selected only by plusra1n-realkeybag=1; RAM gates() byte-identical. First boot creates; a persisted bag is
  detected and skipped so keybagd loads it. Untestable until step 3 provisions the Data volume. Commit on main.

- **2026-12-12 night — Route 1 step 3, Mac side: the persistent Data volume (78 section 53).** install17 data-probe
  (read-only usage capture) / data (typed CREATE DATA17; one newfs_apfs -A Data17 in slot 9, marker, record; refuses
  until the content-protection option is chosen from the probe) / data-remove (the undo). boot17 adds
  plusra1n-datavol=<slot> on realkeybag only; plusra1n-earlyboot mounts that volume on /private/var after checking
  apfs / mount point / writable / marker, else falls back to the RAM tmpfs. Nothing run on the phone; unwired.
