# Changelog

All notable changes to Plusra1n are documented in this file.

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
