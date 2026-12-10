# Changelog

All notable changes to Plusra1n are documented in this file.

## v0.1.5 (Beta) — 2026-12-10

> **Everything iOS 17 here is EXPERIMENTAL.** It runs on the iPhone 6s Plus (Samsung A9 / N66AP) from storage without the
> Secure Enclave: no touch, no passcode/Keychain/Touch ID, the setup screen shows, the screen appears about 6 minutes
> after the boot, and the battery does not charge. Not for everyday use. The iOS 16.1 full system is unchanged.

### Added
- **iOS 17 draws its real screen through the GPU:** the lock screen, the passcode page, the setup "Hello" screen and the
  power-off menu render cleanly (fixed A9 Metal driver: Metal 17 moved a texture-descriptor field; the 16.7.16 driver
  now reads it at the new place).
- **Install GPU driver / Remove GPU driver** cards (iOS 16 SSH ramdisk; typed confirmation; writes only the
  AGXMetalA9.bundle folder on disk1s8; rebuilds the iOS 17 boot files afterwards).
- **GPU render test** after the iOS 17 full-system boot (`ios17-test render`), over a second SSH on phone port 2223 that
  runs as a normal launchd service, so Metal's shader compiler works.
- **SEP test · handshake only** card (not tried on hardware yet; asks before it contacts the Secure Enclave).
- iOS 17 storage boot: display stages d5c/d5d, no idle sleep (NOSLEEP-1), setup and lock-state workarounds for running
  without the Secure Enclave, the read-only system check, and a USB timeline after every boot.

### Changed
- **Updates:** when the app is up to date on normal builds and a newer experimental test build exists, it says
  "Experimental update available" (marked experimental) instead of "up to date". Installing one asks first, with a
  warning. A newer normal build always takes priority.

## v0.1.4 (Beta) — 2026-12-06

### Added
- **iOS 17 storage boot: KPP monitor trailer guard + USB timeline (F1 second pass):** F1's kernel was refused by iBEC (built with `--trailer none`). `--pcie e3` now uses `--trailer monitor16` automatically; `build ios17` and `boot ios17` refuse a kernelcache without the monitor trailer (checked on the image bytes); `boot ios17` records a per-second USB timeline from `bootx` that tells "bootx refused" from "kernel ran" from "userspace silent".
- **iOS 17 e3 storage visibility (F1 overnight):** e3 kernels auto-enable `--fb-ladder` (panic text + checkpoint bands). `build ios17` refuses a kernel without it; `boot ios17` logs post-boot USB mode after an SSH timeout.
- **iOS 17 e3 sealed-root (rootvp) patch (B2/F0):** the storage-boot kernel now neutralises the same three rootful sites as iOS 16 (`blr x8` APFSIOC root-auth → `mov x0,#0`, plus the two APFS mount-privilege checks). Applied automatically on `--pcie e3`; `boot ios17` refuses a kernel without it.
- **iOS 17.7.11 experiments (Boot → Experiments, RAM only, Samsung A9 only).** Every iOS 17 kernel configuration that
  runs on the phone — SSH, power + charging, storage (read-only), GPU/Metal, and the display brought up one driver at a
  time — plus an **iOS 17.7.11 SSH ramdisk** in the main Boot list, each building its own kernel and boot files first.
- **iOS 17 test cards** that boot the right kernel and then run a test over SSH by themselves: the GPU Metal test
  (blit and compile), display probe / colour bands / splash screen, a battery reading, the attended charging monitor,
  and a RAM-only Secure Enclave test (capture → run → check). None of them writes the phone's storage.
- **iOS 17 on-storage install groundwork (engine):** `prepare-install17` (fetches and prepares the iOS 17 system files
  from Apple), a merged system trust cache, `install17` (installs iOS 17 into disk1s8 from the iOS 16 ramdisk, replacing
  iOS 16, behind a single typed confirmation), the storage hold H6 (every APFS container read-only), and `build ios17` /
  `boot ios17` for the first text-only boot from storage. Marked "iOS 17.7.11 full system (SEP-less)" in the app, planned.

### Changed
- **A real progress bar for "Install to disk1s8":** each part owns a weighted share, the system-image and Cryptex
  uploads show live percentages, and the bar holds its position between steps.

### Added (earlier)
- The Install screen warns up front when the phone is on iOS 15 with a passcode.

## v0.1.3 (Beta) — 2026-12-02

App polish, plus two opt-in experiments (RAM only, never run on a phone yet): an iOS 17 kernel test and a 16.7.16 kernel test without KPP.

### Changed
- **Boot screen:** everyday boots first; kernel tests move into a collapsible "Experiments" group (it opens by itself
  when one is selected), so the Boot button no longer scrolls off screen. iOS 16.7.16 is labelled **Testing** (works,
  still being tested) instead of Research.
- **Install:** "Continue setup" (runs every remaining step in order) is now the main button; "Only this step" is
  secondary, and a failed step's red retry leads. Step counts agree ("Step 1 of 15", "0 of 15 done"), and the engine
  command line moved into a tooltip.

### Fixed
- "Boot iOS iOS 16.1" on the Apple-apps card; the device hint named only one of the four 6s Plus model numbers.

### Added
- **iOS 17 kernel test (Research):** a one-click RAM-only boot of the iPad 6 iOS 17.7.11 kernel on the 16.1 SSH
  ramdisk. The engine downloads only the kernel (~16 MB), disables CTRR, neutralises the A10-only CPU instructions
  (1010 PAN toggles and more), packages it without a KPP monitor in Apple's A9 format, and adds two devicetree aliases
  so iOS 17's own drivers can take the A9 platform nodes. Expected to stop early; never booted yet.
- **iOS 16.7.16 kernel test without KPP (Research):** the 16.7.16 kernel with only its KPP monitor removed (kernel
  otherwise byte-identical), RAM only. First step toward cellular: if the phone runs normally on it, there's room to
  add the modem drivers. Never booted yet.

## v0.1.2 (Beta) — 2026-12-02

TSMC iPhone 6s Plus on iOS 16.7.16, and a polish pass on the app and engine.

### Added
- **TSMC iPhone 6s Plus on iOS 16.7.16** (`n66map-20H392`): generated from the Samsung profile by
  `tools/derive_tsmc_target.py`, whose mapping is proven to reproduce the reviewed 16.1 TSMC profile byte for byte.
  Same kernel, ramdisk and system image as Samsung (only J71t boot files and three board-named phone files differ).
  Not yet run on a TSMC phone.

### Fixed
- **TSMC phones could never build the installer ramdisk** (16.1 and 16.7.16): a missing optional devicetree-patch file
  was treated as "not ported".
- **A failed or stopped rebuild no longer breaks the working boot files.** The old bundle is kept in place until the new
  one is complete (it used to be moved aside first, leaving nothing to boot).
- The app now remembers which 6s Plus board it saw, reloads progress when it sees the phone, and asks you to plug the
  phone in once before building board-specific files (TSMC phones were built as Samsung when the phone wasn't connected).
- Phones in normal iOS are detected on Intel Macs and wherever libimobiledevice is installed; Boot can be pressed with
  no phone visible (it waits for DFU).
- Declining a confirmation is a cancel, not a red "Something went wrong"; Stop also closes an open confirmation.
- Restore to stock can be stopped. Clicking while something runs (or during an app update) now says why nothing
  happened. The Problems card refreshes after each step. The "16.7.16 kernel test" builds its bundle on first use and
  uses the phone's own board.
- The phone-check could hang forever; full-system SSH (Apple-apps staging) no longer stalls for up to 30 min on a pulled
  cable; the ramdisk readiness check stays under the app's time limit.
- `state.json` is always written atomically; "Start over" also forgets kernel-test bundles from the old phone.
- Messages name the selected iOS version instead of always "16.1"; GitHub rate limits show a plain message; a
  same-version DMG uploaded a while after it was built is no longer offered as an update.

## v0.1.1 (Beta) — 2026-12-02

Stability release, plus "download the app and install, nothing beforehand" on Apple Silicon and Intel.

### Added
- **No prerequisites for app users:** the app bundles its own Python (python-build-standalone 3.12, pinned and
  checksum-verified) and pre-built, signed on-device helpers, so Xcode, the Command Line Tools and Homebrew are no
  longer needed. Firmware still downloads automatically.
- **Intel Macs:** the app is now universal; the engine uses the bundled tools' Intel builds instead of Homebrew.
- **Rosetta:** on Apple Silicon without Rosetta (needed by some bundled Intel-only tools), the app offers a one-click
  install.
- **Stop button** in the toolbar for any running step.

### Fixed
- **iOS 16.7.16 haptics patch edited the wrong table entry** (the 6s Plus is entry 108 on 20H392, not 104).
  Phones with the earlier build can re-apply it from Research.
- The app could get stuck on "Working…" (unstoppable runs; an SSH password prompt the app couldn't show).
- The Apple-apps repair card always booted the 16.1 ramdisk/system, even with 16.7.16 selected.
- `system-apps` (update method) crashed on every run.
- Interrupted rootfs reinstalls and interrupted Cryptex uploads failed on every retry; capture couldn't be re-run on
  A9; staging Apple apps could block patches/Preboot; Finalize left the stock kernel enabled on phones that didn't
  need "Make room"; confirmations didn't expire in the app after 24 h; a busy readiness check could send you back to
  DFU; timeouts showed tracebacks; leftover USB forwards blocked later steps; board without a profile (TSMC + 16.7.16)
  gave confusing errors; boot half-started during an app update.
- App texts named iOS 16.1 regardless of the selected version.

## v0.1.0 (Beta) — 2026-12-01

### Added
- **iOS 16.7.16 (`20H392`) target for iPhone 6s Plus Samsung A9 (`n66ap-20H392`):**
  - Ported kernel, bootchain, and full 627/627 rootfs + `dyld_shared_cache` patch set.
  - Ported all three `dyld_shared_cache` patches with verified 16 KiB CodeDirectory SHA-256 page hashes: `NR1` (`NanoRegistry` `.09`), `TH1` (`Sleep.framework` `.11`), and `SC3` (D10 capability table `.27.dylddata`).
  - Ported `backboardd` proximity patch, `VirtualAudio` haptics patch, 33× BCM4350 Wi-Fi firmware files (`WL1`), `pinotnoir-PlatformConfig.plist` (`WL2`), and `com.apple.locationd.plist` (`CM1`).
  - Verified clean tethered boot to the home screen with working SEP and passcode on `n66ap`.
- **One-click in-app self-updater:** Checks GitHub Releases for newer builds and updates Plusra1n from inside the Mac app.
- **Optional Verbose boot toggle:** Added on the Boot screen (off by default for a clean Apple logo; enable for `-v` verbose boot logs), using separate quiet/verbose iBEC caches.
- **In-place upgrade support:** Allows upgrading over an existing `Plusra1nSystem` + `Xystem` layout without wiping back to stock first.
- **Automatic `stock-resources` recovery:** Recovers captured 15.8.8 hardware resources from the local cache, `Xystem`, or the 15.8.8 IPSW when needed.

### Fixed
- **`locationd` crash loop on `n66ap-20H392` (`CL1`; suspected contributor to the Setup Assistant / migration hang):** Ported the `20B82` `CL1` `locationd` patch to 16.7.16. The patched CoreLocation platform-capability getter now clears bit 3 (GPS hardware), so `locationd` no longer instantiates the baseband `CLQmiPdsManager` / GPS controller and stops crashing in `qmi::Client::create` (`_xpc_api_misuse`) on phones without a working baseband (pending hardware confirmation). The original ad-hoc signature (identifier, entitlements) is kept; only two CodeDirectory page hashes change. `PM1` (`datamigrator`) and `WD1` (`watchdogd`) were inspected and are diagnostic-only, so they are intentionally not ported.
- **Automatic stale rootfs cache invalidation:** Detects when `rootfs-reference.json` or `rootfs-recipes.json` changes after a Plusra1n update and automatically rebuilds `rootfs-source` / `install-patches` instead of failing with a profile mismatch error.
- **Quiet retry on transient SSHRD `scp` auth failures:** Retries auth-shaped `scp` exit-`1` rejections alongside `ssh` (`5` / `255`), normalizes PTY CRLF output before matching, and forces password-only OpenSSH auth with a single prompt.
- **TargetPicker layout:** Switched to an adaptive grid so target cards and status pills do not wrap or clip.
