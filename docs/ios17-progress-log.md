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

## Where it stands (2026-12-09)
- Solved: /var fill (512 MB tmpfs), cfprefsd, backboardd start, display + GPU drivers on the storage kernel.
- Blocker for first pixels: the persona chain above (usermanagerd ↔ containermanagerd). Next: find which key
  usermanagerd computes for persona 200 and make the manifest contain it (static analysis of usermanagerd first, no boot).
- Then: AGXMetalA9 userland (only A10 present), cryptexd libimage4 SIGSEGV.
- Record the screen on the next boot.
