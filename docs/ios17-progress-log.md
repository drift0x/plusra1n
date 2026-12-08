# iOS 17.7.11 (21H461) storage boot on iPhone 6s Plus (n66ap, A9): progress log and handoff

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

0. **(2026-12-08) Confirm the persona table on the phone (read-only) — do this first.** The system check now dumps the
   persona IDs the kernel/usermanagerd created, watches usermanagerd, and reports persona-resolve errors (see section 7).
   One storage boot, no phone changes. Expected: persona id 100 (personal) is ABSENT. If so, the fix is persona injection,
   not container directories and not the lock-state patch.

1. **Container directories in earlyboot (read-only investigation first).** Confirm which container classes pkd and lsd need
   (PluginKitPlugin, InternalDaemon, ...) and whether containermanagerd is supposed to create them on a RAM `/var`.
   If confirmed, have plusra1n-earlyboot create them after the skeleton copy, the same small pattern as the keybags fix.
   Needs the owner's approval before any change to the phone, and the full sequence in section 3.
2. **AGXMetalA9 userland from iOS 16.7.16.** Copy the 16.7.16 AGXMetalA9 (and its in-process compiler, as in the RAM-only
   metaltest 30/0) onto the iOS 17 disk and add its cdhashes to the storage trust cache. This changes the phone's disk, so it
   needs separate owner approval.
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

## 7. Findings 2026-12-08: the persona table is the real container blocker (lock-state was a red herring)

Research session, no phone boot. Summary: the F4 wall (pkd/lsd abort, `mobile/Containers/Data/System` never
provisioned, SpringBoard hung) is **not** a device-lock-state gate. It is the missing **personal persona (id 100)**.

### What we proved does NOT work
- `kernel_lockstate_17` forces ACM `_currentDeviceStateFromKeybag` to report Unlocked(0). The 2026-12-07 22:42 boot
  confirmed the patch is live on the phone (stamp: `sep-unlock 2 sites`; lockstate bytes check: PATCHED; kernel raw
  `9e01a420`). Crash counts were byte-identical to the unpatched boots. Forcing Unlocked changed nothing because lock
  state was never the gate. The patch is harmless; keep it available but it is not the lever. Consider defaulting it off.

### Root cause (matches our own F3-FINDINGS chain)
A SEP-less boot never runs Setup, so usermanagerd's persona table has no **personal persona (id 100)**. Clients that
resolve their data container against the personal persona (pkd via `-[PKDAnnotationStore containerURL]`, lsd on the
launchservices.defaults queue, installd via `-[MIAppIdentity resolvePersonaWithError:]`) cannot resolve it and abort.
containermanagerd creates the root System container (`/var/containers/Data/System`) but not the mobile user's
(`/var/mobile/Containers/Data/System`), because there is no personal persona to own it. A healthy phone's
`persona.kb` lists 99 (System), 100 (personal), 199, 200, 1000. Our earlyboot keybags fix lets usermanagerd *write*
persona.kb, but the table is almost certainly missing id 100.

### Prior art (other SEP-less / wrong-SEP boot projects hit this exact wall)
- **Liter8** (`github.com/Xplo8E/Liter8`, PRs #6/#14/#15, release v0.1.0): SEP-less full boot on modern iOS. Error
  observed: `installcoordinationd: no personal persona` / "Client provided invalid persona". Fix = **l8persona**, a
  dylib that hooks the persona-resolve method (in installd / MobileInstallation) so a persona-less client resolves to a
  usable personal persona. Dormant unless a root-owned marker file exists. This is the modern, targeted fix for our error.
  Later (`v0.3.1`) they also added keychain-without-SEP: securityd loads a shim that wraps items with a software key.
- **pwnerblu/containermanagerdpatcher**: older/simpler (iPhone 5S, iOS 8 on 10.3.3 SEP). Patches one method,
  `-[MCMFileManager createDirectoryAtURL:withIntermediateDirectories:mode:class:error:]`, so the
  `fcntl(F_SETPROTECTIONCLASS)` call is skipped — container dirs are created with no data-protection class. Gets
  containers made without a real SEP key. Side effect: no protection class on those dirs.
- **Scion-Project/xnu PR #45** (`persona_lax`): kernel patch waiving the "non-root may not request uid/gid 0" rule for
  an entitled uid-0 caller of an existing persona. Relevant only once the personas exist; not a table-population fix.

### Solution families for next session (all need owner approval + a boot; the diagnostic in step 0 comes first)
1. **Persona injection (preferred, modern).** Provide a personal persona (id 100) so pkd/lsd/installd resolve. Either a
   small dylib hooking the resolve method (l8persona shape) or seeding a valid persona.kb/usersession.kb at earlyboot.
2. **containermanagerd protection-class bypass.** Patch the MCMFileManager create-directory method to skip
   `F_SETPROTECTIONCLASS`. Simpler, but leaves containers unprotected and may not satisfy the persona-resolve clients.
3. **Kernel persona_lax + keychain software-key shim.** Deepest; only after the table is populated.

### Diagnostics added this session (read-only, already in `ios17-test system`)
- usermanagerd added to the watched services and to the detailed crash capture.
- `persona_forensics`: keybag file sizes, the persona IDs the kernel/usermanagerd actually created (flags id 100
  absent), the persona-manifest log line, and downstream persona-resolve errors.
