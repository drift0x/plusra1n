# HANDOFF — adding the Secure Enclave to the iOS 17 storage boot (read this first)

> **EXPERIMENTAL (iOS 17).** Written 2026-12-11 for the next AI (or person) taking over. Updated 2026-12-12 evening.
> **The phone reaches the iOS 17 SpringBoard HOME SCREEN** via the hactivation hotfix; SEP (RAM keybag), touch, GPU,
> Wi-Fi and the modem's real IMEI/MEID all work (progress log, 78 sections 27-44). REAL activation fails at FairPlay
> sign -42052 because the iOS 17 boot fakes Data Protection (RAM keybag, placeholder-key effaceable, non-persistent
> /var); iOS 16 activates because it is a persistent install with real Data Protection (78 sections 45-48). So real
> activation is a Data-Protection bring-up, not a FairPlay/A9 wall; the "no FairPlay RNG" warning is likely a red
> herring. **Route 2 (give iOS 17 its own persistent APFS container) was researched read-only on 2026-12-12 evening
> (78 section 49):** proven in the kernel that read-write is a per-CONTAINER decision (no per-volume lever), and the
> internal flash has one big namespace NS_01 with one container holding iOS 17 + iOS 16 + xART, so "own container"
> means repartitioning NS_01 — a destructive GPT + stock-container write, forbidden by the brief until the owner lifts
> those rules. Nothing is applied; the real-activation decision is the owner's. **Read section 3a first, newest bullets
> at its end.** Re-check any state marked "last known" before acting on it.

## 0. Project statement (the owner's words; give it to every sub-agent too)

plusra1n (github.com/drift0x/plusra1n) is the owner's own open-source tool porting iOS 17.7.11 (21H461) to their own spare
iPhone 6s Plus (A1634, iPhone8,2, N66AP), a phone Apple never shipped iOS 17 for. This is hardware bring-up on a test
device (no user data, no accounts): the phone's own Secure Enclave is now running under the ported OS, and the goal is
normal iOS behavior on top of it. Nothing here bypasses anyone's security.

**Goal of this work:** from the lock screen to the iOS 17 **home screen** with the SEP running and **no passcode set**.

## 1. Read in this order

1. This file.
2. [`77-sep-storage-plan.md`](77-sep-storage-plan.md): the design, what is built, and every research verdict (raw
   results in [`77-research/`](77-research/)).
3. [`76-sep-xart-plan.md`](76-sep-xart-plan.md): how the SEP was first brought up from a RAM xART (E1, step 3c), and the
   stop rules. Section 6 = stop lines; section 9 = the 3c success.
4. [`75-passcode-screen-plan.md`](75-passcode-screen-plan.md): the SEP-less lock-state approach, paused. Do **not**
   resume it unless the SEP path cannot unlock, and explain why to the owner first.
5. [`../ios17-progress-log.md`](../ios17-progress-log.md) (newest entries at the top),
   [`../STATUS.md`](../STATUS.md), [`../WORKFLOW.md`](../WORKFLOW.md).

## 2. Owner's rules (non-negotiable; ask, never assume)

- **Ask before every DFU.** Only the owner puts the phone in DFU.
- **Before each boot, check the battery and tell the owner if it is under 40%.** The phone does not charge on the iOS 17
  boot. Take extra care with PMU, charger and battery.
- **Nothing is written to disk1s8, xART or Preboot without the owner's typed approval for that exact write.** The real
  xART is shared with the iOS 16 install and is **never** written.
- **No passcode and no Touch ID enrollment in this task.** xART is rebuilt from the Dec 6 backup on every boot, so SEP
  state a passcode creates would be lost while the keybag kept it, which could lock the Data volume out for good. This
  waits until xART persistence is solved and the owner approves it separately.
- **Never change device identity.** No restore, no `clean --all`.
- **Keep the peripheral firmware updaters blocked.** Don't run yigitzra1n scripts.
- **The cryptexd/DumpPanic hold-back waits for the owner's approval at the next `install17 patches`** (section 4, step A).
- **Wait for an explicit OK before starting new work.** Questions or frustration are not a go; only an unambiguous yes
  counts.
- **Prove a test can run in that exact boot before asking for a DFU.** On iOS 17, use the launchd SSH on phone port
  **2223**.
- **Commits** end with only `Co-Authored-By: Claude <noreply@anthropic.com>` (no session link). Push to main. Keep
  "iOS 17 EXPERIMENTAL" in commit titles. No tags or releases unless asked.
- **The repo's local pre-commit hook** blocks any staged line with the owner's name, a username or a local path
  (home-folder or temp-folder paths). Redact those; never bypass the hook.
- **Communication.** Times go to the owner in Eastern Time, 12-hour (the phone clock is PST). Give a short status after
  each step. Don't go silent and don't suggest stopping.
- **Files.** Phone photos and videos stay local in `plusra1n-research`, never in git. `work/build/stock-sshrd-chain-*`
  holds the decrypted iBEC: don't delete it.

## 3a. Progress on 2026-12-11 morning (details: [`77-s1-boot.md`](77-s1-boot.md))

- **A done:** owner held back cryptexd, DumpPanic, mobile.obliteration, SepUpdateTimer (`b3567d3`).
- **B done:** engine copy synced, all tracked files identical (re-sync after every commit: copy each tracked file that
  differs, then compare sha256 of all of them).
- **C done:** `STORAGE_SEP = 'sep'` (`ffe060b`). H6R passed on the real e3 storage kernel (`03ca11fa…`). The bundle step
  refuses until disk1s8 has plusra1n-sep/keybag (guard in `build_ios17_storage`), so the bundle checks belong after D.
- **D done once:** ramdisk DFU, battery 100 %, `install17 patches` approved and written 6:31 AM ET, checks OK, rebuild OK.
- **E done once: SEP NOT STARTED.** plusra1n-sep refused "no volume on the RAM disk" (fail-safe held, Hello screen).
  Cause: `volume_refusal` split `disk5s1` at the s in "disk". **Fixed on the Mac in `0ad19f1`, NOT yet on the phone:**
  disk1s8 still has the broken plusra1n-sep. Next = D again (ramdisk DFU, typed approval, `install17 patches`,
  `install17 check`, rebuild) then E again.
- **E done twice (boot 2, 7:05 AM ET):** volume fix worked (RAM xART mounted read-write, gigalocker registered), then
  plusra1n-sep refused on init_data_protection's real Preboot message (ENOENT open, not the predicted lookup line).
  **Fixed on the Mac in `0014863` (rule in `sep-init-rule.h`, sep-booted check, early kernel-log copy), NOT yet on the
  phone.** Baseline set to 3468 (`4431b4d`); re-read it after every approved install. Details: 77-s1-boot.md, boot 2.
- **E done, boot 3 (8:51 AM ET): S1 PROVEN.** `0014863` installed 8:46 AM (owner OK), baseline 3471 (`c78369d`).
  `SEP/OS is alive` +52.3 s, bypass on `xART@disk5` (RAM), sep-booted Yes, STOP-RULE ALARMS none, NVMe xid unchanged.
  plusra1n-sep's sks-endpoint wait did not pass: expected while `aks-endpoint=0` keeps AppleSEPKeyStore off the SEP.
  Screen: Hello. **Phone last known: on this S1 boot, not charging (started at 100 %); a force reset clears it.**
  **Next: step F (S2 prerequisites), Mac/read-only work first, only with the owner's OK.** Re-read the xid after any
  later approved install.
- **F, Mac work done (~9:00-9:40 AM ET, owner OK "Yes"; plan 77 section 8):** fixed the never-passing key-store check
  (the class is `AppleKeyStore`, not `AppleSEPKeyStore`; new `aks-ready.h`), AppleSEPManager-matched gate and hang
  stackshot in plusra1n-sep, NOEFF-1 in both profiles, the plusra1n-keybag create step + `keybag-entitlements.plist`,
  usermanagerd read, sep-check stop lines + NVRAM watch + stage checks. **F hand-checks done** (plan section 9): the
  create path never unlocks, NOEFF-1 stops both Effaceable writers, and selector 5 needs only root +
  com.apple.keystore.device, all re-verified in the 21H461 MobileKeyBag and k17.raw. **Owner's decision:** keep
  `kernel_lockstate_17` on the first S2 boot (harmless with a no-passcode bag; it is on the ACM path, not what mkbstate
  reads). **F is complete.** Next is the S2 build/install/boot, each with the owner's OK.
- **DO NOT run `build ios17 --replace` until the next approved `install17 patches`:** plusra1n-sep and plusra1n-keybag
  changed on main, so a rebuilt trust cache would not match disk1s8 (which has plusra1n-sep `40fef8b5…`). The current
  S1 bundle in `output/` still matches disk1s8 and can be booted again as is.
- **S2 step 1 done (Mac, ~10:30 AM ET, owner OK "Sure"):** `STORAGE_SEP = 'keybag'`. Tests: 1008, only the known
  STORAGE_TOUCH failure. Install dry run: only plusra1n-sep (`bcf822c8…`) and plusra1n-keybag (`21c7cac1…`, entitlements
  = base + com.apple.keystore.device) change. S2 boot-args drop `aks-endpoint=0` and add `plusra1n-keybag=1`; NOEFF-1 on,
  NOSEP-1 off. The S1 bundle in `output/` no longer matches the engine stage: an S1 re-boot needs `STORAGE_SEP = 'sep'`
  back. **Next (each with the owner's OK):** ramdisk DFU + battery, typed approval for `install17 patches`, xid
  re-read, `build ios17 --replace`, S2 DFU (token `SEP KEYBAG`), sep-check.
- **S2 DONE (owner OK at each step): install 9:54 AM, baseline 3474 (`00f9642`), S2 boot 9:58 AM.** No-passcode system
  keybag created (lock state 3, unlocked since boot), STOP-RULE ALARMS none, **screen Hello -> Setup** (77-s2-boot.md).
  Phone last known: on this S2 boot at Setup, not charging (started 100 %). Next is the owner's call: Setup -> home
  screen with no passcode and no Touch ID.
- **Wi-Fi (owner asked, 10:20 AM): Setup lists no networks** because the iPad dext lacks the BCM4350 firmware and the
  pinotnoir board config (77-s2-boot.md, Wi-Fi section). `install17 wifi` built and tested on the Mac (34 pinned files,
  add-only). Next, each with the owner's OK: ramdisk DFU, typed `INSTALL WIFI FILES`, `install17 check`, re-read the xid,
  boot S2 again (no rebuild) and look for networks in Setup.
- **Keyboard (owner OK, 10:25 AM): no on-screen keyboard** because the iPad image lacks `KBLayouts_iPhone.dat`
  (77-s2-boot.md, Keyboard section). `install17 keyboard` built and tested on the Mac (one pinned file, add-only).
  Next, each with the owner's OK: ramdisk DFU, typed `INSTALL KEYBOARD LAYOUTS`, check, xid re-read, S2 boot again.
  Note: the Mac's disk was full during this work (my 3 GB shared-cache extraction, deleted); about 3 GB free now.
- **Keyboard installed (10:42 AM, `install17 keyboard`), baseline 3476; S2 boot 10:44 AM: keyboard works, Wi-Fi
  joined.** Activation fails on the phone: modem held, no IMEI (77-s2-boot.md). **Cellular modem research (Mac only,
  owner OK): `78-baseband-plan.md`** — drivers already in k17; holds = devicetree `P1-hold-baseband` + kernel H2; modem
  runs Mav13-12.00.00, disk1s8 carries an older `Mav13.Release.bbfw` (block it before any modem boot; no Settings
  resets); activation needs IMEI/MEID; the modem's file system lives on the `Baseband Data` volume (disk1s4).
  Next with the owner's OK: a read-only look at disk1s4 on the iOS 16 ramdisk. Phone last known: on the S2 boot at
  "Unable to Activate", not charging.
- **Modem stage (78) installed and built (11:35-11:55 AM ET, owner OK):** new launchd + plusra1n-bbfs + bbfs copy on
  disk1s8, modem firmware held aside, baseline 3480, `STORAGE_MODEM = 'modem'`, bundle built (kernel `916f7723…`, H2
  released last). Next: the S2 + modem boot DFU (token `START MODEM`), sep-check's modem section, then activation. To go
  back to plain S2: `STORAGE_MODEM = None` and `build ios17 --replace` (no install needed).
- **Modem boots, activation blocked (12:02-4:45 PM ET, 78 sections 8-12, owner OK at each step):** modem-vendor patch
  v2, the phone's own Mav13 firmware (`install17 baseband-fw`, 4:30 PM, baseline 3489, `9e029f2`); boot 4:33 PM: the
  modem booted (`Baseband bootup succeeded`, IMEI published), no updater flash. Activation still fails locally:
  `SEPClientObject: createKey` -> AppleCredentialManager `SEP returned error, request = 4, info = -3` ->
  `ACMContextCreate failed: -536870199` (0xE00002C9). The same refusal is on every S2 boot, for every ACM caller.
- **Cause found and fix built (~4:50-5:30 PM ET, Mac only, owner OK; 78 section 13):** the kernel's one-time SEP init
  (`performSCRDInitialization`, logged as `SEP cmd(10)`) runs ~0.1 s after the kext starts because of ACM-NOWAIT, ~50 s
  before plusra1n-sep boots the SEP; it fails, its done flag latches anyway, and the SEP then refuses every ACM command.
  New kernel stage **ACM-SCRD-RETRY** (`kernel_acmscrd_17.py`, one word at 0xfffffff0068eddec): a failed init is sent
  again on the next command. Built: kernel `a474a3a3440c…` = the previous modem build `916f7723…` + that word; bundle in
  `output/` is S2 + modem (sep_stage keybag, h6r, modem). **No disk1s8 write is needed for it.** Tests 1082, only the
  known STORAGE_TOUCH failure; engine copy identical. **Not booted.**
- **ACM-SCRD-RETRY booted (owner DFU 5:53 PM, boot 5:54 PM ET; 78 section 14):** sep-check STOP-RULE ALARMS none, xid
  3489, keybag lock state 3, modem radio alive. `SEP cmd(10) … acmErr=0` right after the SEP came up (init delivered),
  **but cmds 25, 36 and 51 are still refused with -3** (same as the 3c RAM boot). Activation not retried. Battery was
  68 % and **charging** before the boot (read over port 2223 with `ioreg`; this boot does charge).
  **Phone last known: on this 5:54 PM boot (Setup), charging.**
- **Kernel comparison done, ACM probe built (~5:58-6:15 PM ET, Mac only, owner OK; 78 section 15):** -3 =
  kACMErrorBadParameter; command numbers, request header, cmd 25 / cmd 36 payloads and the shared-buffer setup are the
  same in the 20H392 and 21H461 kexts. New read-only probe `tools/ios17-tests/acmprobe` (ping, get-environment-variable
  0..47, one context create deleted at once, via iOS 17 LocalAuthentication) and `ios17-test acm-probe`; pinned in
  `storage-test-cdhashes.json`; bundle rebuilt: kernel `a474a3a3440c…` unchanged, trust cache 2602. Binary also kept in
  plusra1n-research `ios17/tools/acmprobe/`. Kext disassembly helper: wrap the kext's `__TEXT_EXEC` in a Mach-O for
  `xcrun llvm-objdump` and annotate adrp/add string refs (rebuild it if the scratch copy is gone).
- **Probe boot (owner DFU 6:20 PM, boot 6:21 PM ET; 78 section 16):** sep-check STOP-RULE ALARMS none; the system's ACM
  traffic repeats 5:54 PM (init OK; 25 / 36 / 51 -3). `acm-probe`: every call 0xE00002E2, kernel `IOUC
  AppleCredentialManagerUserClient failed MACF` (70x): the probe never reached the SEP.
  **Phone last known: on this 6:21 PM boot; 67 % and not charging at 6:16 PM.**
- **Entitlement fix done (~6:27-6:35 PM ET, Mac only, owner OK; 78 section 16):** the probe now also carries
  `com.apple.security.iokit-user-client-class = [AppleCredentialManagerUserClient]`; cdhash `6359cf3d…`, pin updated,
  bundle rebuilt (kernel `a474a3a3440c…` unchanged, trust cache 2602). root.dmg detached.
- **Second probe boot (owner DFU 6:37 PM, boot 6:38 PM ET; 78 section 17):** sep-check STOP-RULE ALARMS none. The
  probe reaches the SEP: ping (cmd 29), 46 variable reads and context create all -3; only the init is accepted. The init
  bytes match iOS 16.7 (`SCRD 0a 28`). **Phone last known: on this 6:38 PM boot; 62 % and not charging at 6:35 PM.**
- **Kernel comparison finished, raw probe built (~6:45-7:00 PM ET; 78 section 18):** EDU lead ruled out; command
  header, mailbox post and AppleSEPManager buffer registration match 20H392; the sepOS is encrypted. `acmprobe raw`
  (ping byte-5/6 sweeps + one unknown command 240, direct user client selector 0), cdhash `58854bb3…`, pinned, bundle
  rebuilt (kernel `a474a3a3440c…`, trust cache 2602).
- **Raw probe boot (owner DFU 7:03 PM ET; 78 section 19):** sep-check STOP-RULE ALARMS none. 514 pings (every byte-5
  and byte-6 value), ping + payload and unknown command 240 all -3 from the SEP: it refuses every request before
  reading it. The SEP runs the **15.8.8 sepOS**; the ACM protocol (init `SCRD 0a 28`, command header) is the same in
  15.8.8, 16.7 and 17. **Phone last known: on this 7:03 PM boot, 56 % and charging at 7:00 PM.**
- **The iOS 16 ports are no longer on the phone** (install17 deleted the old disk1s8), so they cannot be the baseline.
- **Stock 15.8.8 baseline built (~7:10-7:32 PM ET, Mac only; 78 section 20):** `stock-sshrd-nostorage` (stock SSHRD,
  devicetree holds `apcie,s8000` and `nvme-mmu,s8000`: no NVMe / Effaceable / real xART on that boot) and `ios17-test
  sep-ram-stock` (the 3c RAM-xART recipe with a stock-kernel B0, then `acmprobe raw`). Probe rebuilt for iOS 15.0+
  (cdhash `0bf2f5a2…`), iOS 17 bundle rebuilt (kernel unchanged).
- **Stock baseline attempt 1 (8:50-8:52 PM ET, 78 section 21): lost.** The boot worked (Darwin 21.6.0, SSH OK), then a
  hand-run full `ioreg -w0 -l` (a battery read outside the test) hung the stock ramdisk: blank, off USB, no self-reset
  (known: sep-research H2). Nothing written, SEP not loaded. **Never run a full `ioreg -l` on the stock ramdisk**; only
  `-r -c` / `-n` reads. **Phone last known: hung on that boot; needs a forced reset (hold Power + Home).**
- **Stock baseline attempt 2 (9:34-9:45 PM ET, 78 section 22):** boot OK, B0 passed, stopped before the SEP: the 15.8.8
  kernel gives no xART node for newfs on the bare RAM disk. Fixed (stock15 only): a GPT is written onto the RAM disk and
  its partition formatted; proven on the phone (RAM only). The battery cannot be read on the stock ramdisk (placeholder
  values); last real reading 50 % at 7:33 PM, then ~40 min on a charger. **Phone last known: on that ramdisk with test
  RAM disks attached (needs a forced reset; B0 cannot pass on it again).**
- **Stock baseline answered (2026-12-12 9:12-9:16 AM ET, 78 section 23):** on the stock 15.8.8 kernel, with the SEP
  loaded late on a RAM xART exactly as on iOS 17, the SEP's credential manager answers (init 0, ping 0, unknown cmd 240
  -3 as it should). **The cause of the iOS 17 -3 is on iOS 17's kernel side**, not the late load or the RAM xART.
  Phone last known: on that stock ramdisk, SEP running (force reset whenever convenient).
- **E1 + probe prepared (2026-12-12 ~9:20-9:50 AM ET, 78 section 24):** no send-path or addressing difference found
  statically. `sep-ram` (E1) now runs the raw probe when its bundle trusts it. **The `n66ap-21H461` kernel record is now
  the E1 kernel (`70dde81a7d25…`); rebuild the S2 kernel before any `boot ios17`.** The kernel-swap bundle build waits
  for the owner's admin dialog (NOSEP-1 off in the working copy for that build only, then back on).
- **E1 + probe result (2026-12-12 10:00-10:08 AM ET, 78 section 25):** on the iOS 17 kernel with a bare ramdisk the
  SEP's credential manager refuses every command (-3) after accepting the init, exactly as on the S2 boot. **The cause
  is in the iOS 17 (T8010) kernel**; userland and boot order are ruled out. Phone last known: on that E1 boot, SEP up.
  The kernel-swap bundle is the E1 one (probe trusted); the `n66ap-21H461` kernel record is E1: rebuild the S2 kernel
  before any `boot ios17`.
- **Cause found and patched (2026-12-12 ~10:10-10:35 AM ET, 78 section 26):** iOS 16+ kernels put a 28-byte v1
  request header in front of every req=4 credential-manager command; the phone's 15.8.8 sepOS predates it and refuses
  every command after the header-less init. **ACM-V0** (2 words in sendSEPCommand) sends commands without the header
  and accepts the 8-byte reply header. S2 storage bundle rebuilt: e3 kernel `28313411f0dd…`, trust cache 2602 (the
  `n66ap-21H461` kernel record is the S2 one again; the kernel-swap bundle now carries it, so E1 needs a rebuild to
  repeat section 25).
- **ACM-V0 works on the phone (2026-12-12 10:34-10:37 AM ET, 78 section 27):** S2 + modem boot, battery 100 %;
  ACMPing 0 through LocalAuthentication, ~23 system commands answered, no cmd 36 error. Left: cmd 25 -7/-1 for some
  variables, cmd 51 -3. **Phone last known: on this S2 boot at Setup, not charging.**
- **Activation after ACM-V0 (10:39-10:49 AM ET, 78 section 28):** two attempts, same generic screen; the real error
  (mobileactivationd's own log) is `Failed to retrieve IMEI` before any request to Apple; no ACM error any more.
  CommCenter logs `IMEI(ready=0)` although the modem booted; not a timing issue. **Remaining blocker: the IMEI.**
- **IMEI root cause narrowed (~10:58-11:29 AM ET, 78 section 30):** the modem's single DMS 0x0025 reply today carried no
  IMEI (Dec 11: `updating imei ... slot kOne`); CommCenter/MobileGestalt/mobileactivationd drop nothing. Correction: on Dec 11
  activation passed the IMEI step and failed at signing-key attestation (SourceLine 528, ACM), which ACM-V0 should fix.
  Phone last known: on the 10:34 AM S2 boot at Setup (100 % at 10:36 AM, not charging).
- **Re-query done (11:35-11:48 AM ET, 78 section 31):** CommCenter restarted (owner OK), modem power-cycled, still no
  IMEI. CommCenter prefs: MEID empty, IMEI SVN present, no IMEI. The served RAM efs1.bin was rewritten at boot (now
  `0649980e…`). The modem runs on defaults although it got the same pinned efs1 that worked on Dec 11 4:33 PM.
  **Caution: no more modem boots until understood; never mount disk1s4 writable.**
- **Second workflow (~11:50 AM-12:28 PM ET, 78 section 32):** the identity is missing at the modem's first answer (before
  any sync); iOS has no version check; leading explanation = modem-side state rejecting the replayed image (unproven).
  **New lead:** CommCenter cannot read the baseband factory data (bbcl/bbpv/bbpc) because the Hardware volume (disk1s5,
  /private/var/hardware) is not mounted on our boots. **Safety:** no untethered start of the phone; no restore.
- **Factory data + full /var (12:28-12:35 PM ET, 78 section 33):** disk1s5 mounted read-only at /private/var/hardware
  (bbcl and bbpv present, no bbpc); CommCenter restarted; still no IMEI. **But the phone's RAM /private/var (512 MiB) is
  100 % full since ~07:42 PST**, so the same-boot restart and factory-data tests are not valid. Phone last known: on the
  10:34 AM S2 boot, Hardware volume mounted read-only, /var full.
- **Fair factory-data test (12:36-12:40 PM ET, 78 section 34):** /var freed to 78 %, CommCenter restarted with the
  factory data mounted: still no IMEI, and libamsupport still fails to read the local factory data (code=4) although the
  files exist. Phone last known: on the 10:34 AM S2 boot, Hardware volume mounted read-only.
- **App + engine (2026-12-12 ~12:50-1:35 PM ET):** everything run by hand today is an engine command and an app button
  (progress log). Experimental app release 0.1.6-exp.1 in drift0x/plusra1n-experimental (owner request).
- **Factory data cause found (~1:35-1:46 PM ET, 78 section 35):** iOS's mount phase bind-mounts the Hardware volume's
  factory data onto /System/Library/Caches/com.apple.factorydata (bindfs, read-only); plusra1n-earlyboot replaces that
  phase and skips it. Built: fdrbind + `ios17-test fdr-bind` (test), the same bind in earlyboot on the modem stage
  (permanent, next install17 patches), `bbfs-save` / `bbfs-serve` (modem file system kept via the Mac).
- **IMEI BACK (2:00 PM ET, 78 section 35):** fdrbind needed com.apple.private.bindfs-allow (first try EPERM). With it:
  boot S2, `fdr-bind`, `commcenter-restart`, diag -> IMEI, MEID, IMEI SVN present. bbfs-save twice: `4438a129…` stable.
- **Activation now reaches FairPlay signing (2:27-2:34 PM ET, 78 section 36).** IMEI present -> Setup opened a DRM
  session and got a server reply -> building the request failed locally: "Failed to compute activation signature:
  -42052" (a FairPlay status), at create_activation_info SourceLine 2310. FairPlay context + HW-info succeed; only the
  final signing fails. Persistent over two tries. Dec 11 stopped one step earlier. Log saved in
  plusra1n-research/ios17/2026-12-12-activation-fairplay/.
- **Next (read-only, Mac-first):** what -42052 is and what the FairPlay signing reads (provisioning/sync, Data volume,
  xART/effaceable, or a cert input). Then a decision with the owner: chase FairPlay or accept the SIM-less state.
- **App (2:40-2:50 PM ET):** Get modem identity button (`ios17-test modem-identity`), run by the Full system card; Check
  phone shows the newest activation error. Experimental app release 0.1.6-exp.2 in drift0x/plusra1n-experimental.
- **IMEI fix PERMANENT (2:53-3:01 PM ET, 78 section 37):** owner-approved `install17 patches` (disk1s8 only). Every
  S2 boot now mounts the Hardware volume read-only and binds the factory data in earlyboot: IMEI/MEID present from the
  first CommCenter, no button. RAM /var 768 MB. `modem-identity` skips the restart when the IMEI is already there.
- Experimental app release 0.1.6-exp.3 (permanent IMEI fix).
- **After-restore gaps closed on the Mac (78 section 38):** card runs `prepare-install17` first and
  `baseband-fw-capture --pin` (read-only Preboot copy of the phone's Mav13); the firmware folder follows the iOS 17
  boot ticket (SHA-1 of the 16.1 target's captured ticket), not the Preboot folder; card note lists Install steps 1-5
  for 16.1 and 16.7.16. Never run end to end from a restore; the old-ticket-after-restore question is open.
- Experimental app release 0.1.6-exp.4 (the after-restore path).
- **FairPlay -42052 (78 section 39):** the activation signature is FairPlay's; fairplaydeviceidentityd depends on BAA
  (Basic Attestation Authority) certs from Apple.
- **-42052 lead (78 section 40, Wi-Fi up, log captured):** the DRM session with Apple's server AND the SEP signing ops
  both succeed; the failure is local, computing the activation signature. `mobileactivationd` logs `internal_build:
  true` though the system is production: our jailbroken boot (cs_enforcement_disable, AMFI off) makes os_variant report
  "internal", and the daemon has `UseQACertificates`. Likely: internal -> QA activation certs the device lacks -> local
  -42052. **Candidate fix (RAM only, to design):** force os_variant/`kern.osvariant_status` to production before
  mobileactivationd reads it, then retry; or patch is_internal_build false.
- **Designed (78 section 41):** `kern.osvariant_status` is NOT writable (set-once), so the fix is a 4-byte patch to
  `/usr/libexec/mobileactivationd`: `-[DeviceType is_internal_build]` at file offset 0x160fc, `ldrb w0,[x0,#0x14]`
  (`00 50 40 39`) -> `movz w0,#0` (`00 00 80 52`), re-signed ad hoc, original kept. It is an EXPERIMENT (the
  internal->QA->-42052 chain is unproven). Not yet built or applied; needs a disk1s8 write (owner approval) + DFUs.
- **Older next step (superseded by section 35):** why AMFDRDataLocalCopy cannot read the phone's own bbcl/bbpv (path, name, seal verification), and
  whether BBUpdater re-provisions a defaulted modem from them. S2 boots need a larger /var. Safety: no untethered start;
  no restore; never mount disk1s4 rw; never serve the defaulted 0649 image. Never a full `ioreg -l` on a ramdisk.
- **NVMe xid baseline is now 3489** (`9e029f2`); the 3461 in the next bullet is historical.
- **Before each E (repeat each install):** sep-check's NVMe xid baseline (`NVME_XID_BASELINE` in `ios17_tests.py`, 3461) predates today's
  install, so it alarms on the xid every approved install advances. Read the post-install xid on the ramdisk (or from
  the boot's `nx_mount` line) and update the baseline with the owner's OK, or treat only a rise *during* the boot as a stop.
- **How the engine's typed tokens were given:** the owner approves in chat, then `~/f2log/77-s1/confirm-multi.exp`
  types only the listed tokens at the engine's own prompts and aborts on any other (S1 boot: `BOOT IOS17`, `START SEP`,
  `TOUCH T4F`, `CPU 912`; ramdisk: `BOOT IOS16 RAMDISK`; install: `INSTALL IOS17 BOOT PROGRAMS`).
- **Before any install DFU:** dry-run the Mac half of `install17 patches` (`build_storage_payload` + `build_launchd_cache`)
  and check `hdiutil info` has no leftover attach of the iOS 17 `root.dmg` (it blocked the attach today).
- **Battery on the iOS 16 ramdisk:** `/usr/sbin/ioreg -w0 -l | grep CurrentCapacity` (full path; it is not on PATH,
  and there is no AppleSmartBattery class on that kernel).

## 3. State at handoff (original, before 3a)

| Item | State |
|---|---|
| Repo (`~/Developer/plusra1n`, origin `drift0x/plusra1n` main) | `9d289ec` + this handoff commit. SEP stage code written and tested on the Mac. |
| **Engine copy the app and `run.sh` use** (`~/Plusra1n`) | **Not synced.** It equals main *before* `9d289ec`. The 23 files to copy are listed in step B. |
| `boot17.STORAGE_SEP` | `None` (SEP-less, unchanged behaviour). S1 = `'sep'`, S2 = `'keybag'`. |
| disk1s8 install (`install17-patches`, Dec 10, 9:27 PM ET) | Old launchd. Boot programs: earlyboot, noop, persona, usb, dropbear. **No plusra1n-sep or plusra1n-keybag, no sepOS/.gl copies.** Launchd cache holds back **bluetoothd, cryptexd, DumpPanic**. |
| Kernel recorded for `n66ap-21H461` | The **E1 test kernel** (PCIe `e1`, raw `70dde81a…`), built for the RAM SEP run. The e3 storage kernel is rebuilt by `build ios17 --replace`. |
| Phone (last known) | Left on the E1 RAM boot after plan 76 step 3c. A force reset clears it. Ask the owner; don't assume. |
| Tests | 981 run, 1 failure, which was already failing at HEAD: `test_kernel_touch_17 … test_storage_boot_is_unchanged_unless_touch_is_set` (asserts `STORAGE_TOUCH is None`, but it has been `'t4f'` since the touch boot). |

## 4. Next steps, in order (each phone step needs the owner's OK)

**A. Owner decision: launchd hold-backs** for the next `install17 patches`. The code's `boot17.HOLDBACK_SERVICES` today
is cryptexd + DumpPanic, so bluetoothd comes back. Ask about each:
- **cryptexd and DumpPanic:** keep held back? This approval is still pending.
- **`com.apple.mobile.obliteration`:** two skeptics said it is reachable on demand with a live SEP and needs a real
  block.
- **`com.apple.SepUpdateTimer`:** `seputil --daemonize-update-timer`, an hourly xpc activity.

Edit `HOLDBACK_SERVICES` to match the answer, then re-run the tests.

**B. Sync the engine copy (Mac).** Copy these files from `~/Developer/plusra1n` to the same paths in `~/Plusra1n`, then
diff to confirm:

```
profiles/targets/n66ap-21H461/{devicetree-patches,storage-test-cdhashes}.json
profiles/targets/n66map-21H461/{devicetree-patches,storage-test-cdhashes}.json
src/plusra1n/{boot17,cli,devicetree,install17,ios17_tests,kernel_ios17,kernel_pcie_17,sshrd}.py
tests/{test_boot17,test_touch_chestnut_17,test_kernel_h6r,test_sep_storage17}.py
tools/ios17-boot/{plusra1n-sep,plusra1n-keybag}.c
tools/ios17-tests/mkbstate/{mkbstate.c,build.sh,mkbstate-entitlements.plist}
tools/xart/{plusra1n-ramdisk.c,ramdisk-iokit.h}
```

Also copy any later commits. Then run the tests there.

**C. Build S1 on the Mac (no phone).**
- Set `boot17.STORAGE_SEP = 'sep'`.
- Run `./run.sh --target n66ap-20B82 build ios17 --replace`.
- Confirm:
  - the log says `e3 H6R: 2 sites, 44 pins`;
  - the kernel receipt has `h6r.sites`;
  - the bundle receipt has `sep_stage: 'sep'` and `h6r: true`;
  - the devicetree list has no `NOSEP-1`;
  - the boot-args keep `aks-endpoint=0` and end with `plusra1n-sep=1`.
- Then run `./run.sh --target n66ap-20B82 boot ios17 --plan`.
- If a guard refuses, fix the cause. Never loosen a guard.
- **H6R's gates have not yet run on the real e3 storage kernel output.** They passed on `k17.raw` (stock) and on an e3
  storage kernel (`1776fba0`) in tests and by hand, so they are expected to pass. A refusal here is the gate working:
  read which pin moved.

**D. Owner: DFU to the iOS 16 SSH ramdisk, then the disk1s8 write.**
1. Battery check first (≥ 40%).
2. Run `install17 check` (read-only).
3. Ask for the typed approval for **this exact write**: `install17 patches`, typed token `INSTALL IOS17 BOOT PROGRAMS`.
   It writes to disk1s8:
   - the new launchd (data-protection → plusra1n-sep, keybag → plusra1n-keybag);
   - all boot programs;
   - the sepOS and `<UUID>.gl` copies into `/usr/local/share/plusra1n/sep` (0700/0600, hash-checked);
   - the launchd cache with the agreed hold-backs.

   Nothing goes to xART, Preboot or Data.
4. Run `install17 check` again afterwards.
5. Rebuild: `build ios17 --replace`.

**E. Owner: DFU for the S1 storage boot.**
1. Battery check first.
2. Run `boot ios17` (typed confirmation `START SEP`).
3. Watch for:
   - `plusra1n-sep:` console lines;
   - `SEP/OS is alive`;
   - `Enable bypass mode … on xART@<RAM disk>`;
   - `SEP UP`.
4. Then run `./run.sh --target n66ap-20B82 ios17-test sep-check`. It is read-only over phone port 2223, and must report
   `STOP-RULE ALARMS: none`.
5. Then `ios17-test system`.
6. Ask the owner what the screen shows.

S1 still keeps `aks-endpoint=0`, so the lock state is the same as on today's boots. S1 proves only that the SEP comes up
inside the normal boot.

**F. Before S2 (keybag stage). Not done yet; each item needs its own read-only work first:**
- **NOEFF-1 devicetree entry** in both board profiles: `/defaults` property `no-effaceable-storage` (presence-only, any
  value), `"sep_stages": ["keybag"]`.
- **The create step in `plusra1n-keybag.c`** (it refuses there today), per the keybag lane design (77 section 4.4):
  - `MKBKeyBagCreateSystem(NULL, "/private/var")`;
  - never an unlock call, never a passcode, never stock `keybagd --init`;
  - a watchdog that treats a timeout as "outcome unknown";
  - verification reads of lock state (a negative value is a failure; 3 = no passcode), unlocked-since-boot and
    `systembag.kb` / `*.writing`.

  It also needs a `keybag-entitlements.plist`: the current ones plus **`com.apple.keystore.device`**.
- **usermanagerd.** Read its RegularBoot identity-load path (`0x10003a6d8` / `0x10003a8c8`) and its volume-crypto
  imports. Add stop lines `UMD:FATAL OTI LOAD ERROR`, `UMD:REBOOTING INTO RECOVERY MODE` and `FATAL:Entering
  RECOVERYMODE`.
- **NVRAM watchers.** Compare `auto-boot`, `usermanagerd`, `keybagd`, `mkb-reports` and `seshat-count` before and after.
- **Time limits plus a stackshot stop rule** around the RAM-xART steps, and an "AppleSEPManager matched" check. This is
  the hang skeptic's deadlock risk once `aks-endpoint=0` is removed.
- **Decide `kernel_lockstate_17` for SEP stages.** The AKS lane says remove it (it masks a real Locked result). This
  claim was **not** skeptic-checked.
- **Hand-check the claims no skeptic verified** (section 5).

**G. Owner's task steps after that** (from the original brief):
- **S2 boot checks:** AKS/keybag state (first unlock with no passcode), no `e00002d8`, SpringBoard's lock state, and
  whether swipe or Home unlocks. Ask the owner what the screen shows.
- **If it reaches the home screen:** ask the owner to record a video, and log it with photos in `docs/ios17-logs/`.
  The media stays local in `plusra1n-research`; only the write-up goes in git.
- **If it does not unlock:** take a stackshot, log what it waits on, and only then weigh plan 75.
- **Once home works**, read-only checks: Settings > General > About shows 17.7.11, and which daemons still crash-loop.
  Report them; don't fix yet.

## 5. What is verified and what is not

| Claim | Status |
|---|---|
| Boot-task order: data-protection before keybag, usermanagerd and every LaunchDaemon | PROVEN (lane plus two skeptics, from launchd code) |
| H6R words, encoding, pins, register safety | PROVEN (lane, 2 skeptics, re-checked by hand on k17 and e3; 10 tests run the real bytes) |
| A ram:// disk reads "external" to APFS | **PROVEN on the S1 boot (2026-12-11):** `dev_init:306: disk4 … features 0 external`, `disk4 probe of external device`, `disk4 storage is untrusted`. |
| The RAM container's first open is read-write (no line 2129) | **Unproven.** Fail-safe. `sep-check` alarms on it. The fix is a second cave at `nx_rw_update`, which needs owner approval. |
| init_data_protection exits 5 with the Preboot-lookup line on the storage boot | PROVEN statically (lane plus skeptic). Never run on the phone in this mode. |
| `no-effaceable-storage` keeps AKS and userland off Effaceable | PROVEN for AKS, SUPPORTED for APFS (Effaceable skeptic). Userland BAG1 writers stopped only by this property plus H3. |
| `MKBKeyBagCreateSystem(NULL, "/private/var")` = create + set_system + save, no unlock; needs `com.apple.keystore.device` | PROVEN (lane plus skeptic) |
| The SEP reports a fresh no-passcode bag as lock state 3 / unlocked-since-boot | **SUPPORTED only.** Decided inside the SEP; the first S2 boot answers it. |
| Remove `kernel_lockstate_17` on SEP stages | **Not skeptic-checked** (the hang skeptic was stopped early) |
| ACM-NOWAIT safe once the SEP is up (endpoint not cached as NULL) | **Not skeptic-checked** |
| AKS deadlock possible during RAM-xART setup without `aks-endpoint=0` | Raised by the partial hang skeptic. S1 avoids it; must be handled before S2. |

## 6. Where things are

**In git:**
- the code: `src/plusra1n/`, `tools/ios17-boot/`, `tools/xart/`, `tools/ios17-tests/mkbstate/`;
- the plans and verdicts: `docs/ios17-logs/`.

**Local only:**

| What | Where |
|---|---|
| E1 run logs: dmesg streams, `hdix-media.txt` with the 32 MiB sizes | `~/Plusra1n/work/targets/n66ap-20B82/ios17-tests/sep/ram-20261211-*` |
| The xART backup and its pin `xart-baseline.json` | under `~/Plusra1n/work/targets/n66ap-20B82/ios17-tests/sep/` |
| The pinned sepOS | `.../n66ap-20H392/devices/<ECID>/stock/sep-firmware.img4` (found by `boot17.sep_assets`) |
| Research kernels: `k17.raw` (stock 21H461; H6R tests skip without it) and others | `~/Developer/plusra1n-research/ios17/` |
| Built `mkbstate` binary (cdhash `4212481c…`, pinned in `storage-test-cdhashes.json`) | `plusra1n-research/ios17/tools/mkbstate/` |
| Raw boot logs, photos | `plusra1n-research/ios17/…`, `f2log` |

Binaries are never committed.

The e3 kernel the agents read (`e3.raw`, `1776fba0`) was in a temporary scratch folder and may be gone. Rebuild a
storage kernel with `build ios17` if one is needed.
- **Real -42052 cause (78 section 45):** the failing call is CoreFP's obfuscated `_wyjYwk(ctx,35,...)` activation-sign in
  `_create_activation_info` (mobileactivationd); its return is the -42052. Local userspace, after the server session and
  SEP ops both succeed. Log shows two port gaps FairPlay signing needs: `FairPlayIOKit: arc4random not implemented` (no
  kernel RNG) and `AppleSEPKeyStore: disabling use of effaceable storage, using fake key`. So it's a FairPlay
  device-signing failure intrinsic to the ported A9 + 15.8.8-SEP + RAM/storage boot, not network/QA/keybag. A real fix =
  working FairPlay kernel RNG + real effaceable/device-key path (deep kernel/SEP work). Hactivation stays the hotfix.
- **iOS 16 vs iOS 17 activation (78 section 46):** iOS 16.1 port activates normally because it is a finished install
  with real Data Protection (passcode persists across reboot = real effaceable + persistent keybag). iOS 17 boot has a
  RAM keybag, fake-key effaceable and no FairPlay RNG, so FairPlay signing (-42052) fails. So -42052 is NOT an A9/
  FairPlay wall; the real fix is finishing the iOS 17 Data-Protection/effaceable bring-up (persistent keybag + real
  effaceable), after which activation should work like iOS 16's. Hactivation is the stopgap meanwhile.
- **Roadmap to real activation (78 section 47):** breaking iOS 16 is NOT a blocker (restorable test phone). To match iOS
  16's real Data Protection: (1) persistent iOS 17 install (real Data vol + persistent /var), (2) un-hold H3 + drop
  NOEFF-1 so AppleEffaceableStorage returns, (3) real keybagd system keybag/BAG1 on the Data vol, (4) FairPlay kernel RNG
  if needed, (5) retry activation. Effaceable driver is held, not broken; main unknown is step 2 (never run un-held). All
  recoverable by restore. STAYS TETHERED regardless (checkm8, non-persistent BootROM); real activation only adds online
  services over the hactivation hotfix. Decision deferred to a fresh session; low battery now.
- **Vetted real-activation plan (78 section 48, workflow investigate/verify/synthesize):** QUALIFIED NO-GO as a reliable
  deliverable; viable only as an owner-approved destructive experiment. Buildable but every decisive step is unproven and
  testable only by irreversible writes; iOS 16 DP destroyed (restore mandatory); panic risk; -42052 fix hopeful not
  proven; tethered either way, only adds online services. Verifier corrections: new disk1s9 is rejected by install17
  guards (reuse disk1s2 or rewrite guards); NVMe-rw relaxation is net-new fail-OPEN (not H6R-like) and exposes the whole
  shared container; new SEP stage must fix the literal 'keybag' boot-arg checks; FairPlay RNG is likely a red herring
  (same string in the 16.7.16 kernel that activates). 13-step ordered plan in section 48; step 9 = point of no return.
  Nothing applied; decision is the owner's.
- **Kernel foundation for real activation NOT BUILT YET (2026-12-12 ~6:25 PM ET).** Step 3 (skip the H3 effaceable
  hold) is spec'd: a mechanical build flag that subtracts one hold id, touches zero kernel code bytes, keeps pcie='e3'
  (78 section 48) — but it is destructive and pointless without step 2 + dropping NOEFF-1. Step 2 (relax the APFS
  container read-only enforcement so the NVMe Data container mounts read-write) is the open research item: there is NO
  confirmed way to identify the real NVMe Data container at the nx_mount/nx_rw_update decision point (H6R's discriminator
  is RAM-disk specific), so the fail-open relaxation is not yet targetable. Real activation stays a future item; the
  hactivation hotfix remains the shipped route to the home screen.
- **Route-2 research done (2026-12-12 evening, Mac only, read-only; 78 section 49).** Owner chose route 2 (iOS 17 gets
  its own persistent APFS container so a fail-CLOSED exact-match cave works, as the RAM disk does today). Proven by
  disassembling k17.raw: the read-only mark `nx+0x12b` is set per container in `nx_mount` (0x679c8d8) gated by H6, and
  `nx_rw_update` (0x66d3538) refuses the rw upgrade (EROFS, line 2129) on the same H6 container answer — no per-volume
  branch, so one volume cannot be writable while its container is read-only. The flash has one large namespace NS_01
  (~16 GB, one container: iOS 17 disk1s8 + iOS 16 disk1s2 + xART disk1s3 + rest); NS_02 is 8 MiB, NS_06 held. No spare
  namespace, so route 2 = repartition NS_01 (shrink the stock container + new GPT entry + newfs a second container) — a
  partition-map + stock-container APFS write on a kernel that has never written NAND via APFS, forbidden by the brief.
  The route-2 discriminator itself is a small, buildable edit to the H6R cave (drop the "external" test; match internal
  + the exact byte size of the new disk0s2, fail-closed). Steady-state boots would then be fail-closed and protect iOS
  16 + xART; the danger is the one-time provisioning write (which still touches iOS 16 + xART and can take the whole
  drive). **Next, each needing the owner's OK:** read-only phone checks (stock-container free space; the real
  namespace/GPT table from the iOS 16 ramdisk), then the owner's decision whether to lift the partition-table /
  shared-xART rules for route 2, or accept the always-exposed route 1, or stay on hactivation. Nothing applied.
- **Route 1 CHOSEN and the Mac build started (2026-12-12 evening; 78 sections 50-51).** The owner chose Route 1 (make
  the whole shared internal NVMe container mount read-write — iOS 16 Data + xART exposed on such boots — for real
  activation) over route 2 and over staying on hactivation. Two Mac-only, tested, reversible steps are built, NONE
  wired to a boot (STORAGE_SEP stays 'keybag'):
  - **Step 1 (section 50):** the `realkeybag` SEP stage + guard plumbing (fixes the literal-'keybag' checks). Additive;
    None/'sep'/'keybag' behave identically. realkeybag drops NOEFF-1 (effaceable returns) and needs the Route-1 kernel.
  - **Step 2 (section 51):** the fail-open H6R cave (`H6R_R1_CAVE_NEW`: internal container read-write, same single
    nx_mount redirect) + the effaceable un-hold (`release_effaceable_hold_17`, reverses H3). nx_rw_update (0x66d3538) is
    deliberately NOT redirected (its nx is x21, not x28; unneeded unless a boot shows an rw-upgrade refusal). Built on
    STORAGE_SEP=='realkeybag' via `data_rw`; unit-tested against k17.raw. Commit on main.
  - **Step 2b (section 52):** plusra1n-keybag real-persistent mode — same one create call, new real_gates() (persistent
    cprotect apfs /var, Effaceable present, NOEFF absent) only on `plusra1n-realkeybag=1`; RAM gates byte-identical;
    a persisted bag is skipped so keybagd loads it. Built at the owner's request although untestable before step 3.
  - **Step 3 Mac side (section 53):** `install17 data-probe` (read-only) / `data` (typed CREATE DATA17, refuses until
    DATA_NEWFS_OPTIONS is chosen from the probe) / `data-remove`; boot17 `plusra1n-datavol=<slot>` on realkeybag only;
    plusra1n-earlyboot mounts it on /private/var after marker checks, else RAM fallback. Nothing run on the phone.
  **Remaining:** the phone steps, in order, each with its own DFU + battery check + owner approval: data-probe
  (read-only), choose DATA_NEWFS_OPTIONS, then `install17 data` (the first storage write of Route 1; open items in
  section 53),
  which is the FIRST destructive NVMe write and needs the owner to lift the partition-table / shared-xART rules and give
  typed approval. A realkeybag kernel/bundle is produced only when STORAGE_SEP is set to 'realkeybag', which stays off
  until the owner says so. Do NOT run `build ios17 --replace` with STORAGE_SEP='realkeybag' without that decision.
