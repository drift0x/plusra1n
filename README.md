# plusra1n

A tethered port of **iOS 16.1 (20B82)** and **iOS 16.7.16 (20H392)** to the
**iPhone 6s Plus** (`iPhone8,2` / `N66AP`, Samsung A9, CPID `0x8000`). It
rebuilds a ported kernel, deploys an iPad 5 (`iPad6,11` / `J71sAP`) root
filesystem with compatibility patches, and boots the phone through checkm8
after every restart.

A SwiftUI Mac app in [`app/`](app/) drives the same engine as `./run.sh`:
restore-to-boot setup, target selection (`16.1` or `16.7.16`), in-place upgrades
over an existing install, a DFU guide, an optional **Verbose boot** toggle (off
by default for a clean Apple logo), a live console, one-click in-app updates
from GitHub Releases, and optional Extras (TrollStore; a checkm8 jailbreak with
Sileo is listed but not yet available).

**macOS 14 or later**, Apple Silicon or Intel. **Using the app needs nothing installed beforehand:** no Xcode,
no Command Line Tools, no Homebrew, no Terminal. Plusra1n.app is universal and carries its own Python and tools,
downloads the firmware it needs, and (on Apple Silicon without Rosetta) offers a one-click Rosetta install. Tested
on Apple Silicon; Intel support uses the same bundled tools (their Intel slices).

> **Highly experimental. For personal research only, not daily use.**
> Do not store sensitive personal information, important accounts or
> irreplaceable files on the device. You should already be comfortable with
> DFU, SSH ramdisks, APFS, firmware restores and command-line
> troubleshooting.
>
> A **computer-assisted DFU boot is required after every restart or power
> loss.** The bootrom is not permanently modified; returning to stock is a
> fresh restore to signed iOS 15.8.8.
>
> The iOS 16 system volume is **disk1s8**. The Data volume is shared with the
> original iOS 15 installation. This is **not an isolated dual-boot**. After
> iOS 16 has migrated Data, do not boot iOS 15 again; go back with a fresh
> restore.

## What works

Observed on a development iPhone 6s Plus (N66AP) after a clean 15.8.8 restore
and the install pipeline below. Full-system boots use
`./run.sh --target n66ap-20B82 boot ios16 --panic-hold`.

| Area | Status |
| --- | --- |
| Tethered boot to the home screen | Working |
| Wi-Fi | Working (the Wi-Fi DriverKit image-verification skip is in `system_boot_args`) |
| SEP, Data Protection, keybag | Working, once xART is mounted read-write |
| Passcode across reboot | Working: the xART read-write fix lets the SEP open its `MANIFEST` / `gigalocker` store (a read-only or unmounted xART panicked the kernel) |
| Touch ID | Drivers start with the SEP; fingerprint enrollment has been observed |
| Display and touch | Working (`install backboardd-proximity-patch` is required for the 6s Plus proximity sensor) |
| Charging | Working |
| Sound and the ring/silent switch | Working; Taptic Engine / haptics are only partially addressed (`install virtualaudio-haptics-patch`) |
| TrollStore persistence helper | Working (Extras, installed from the 16.1 SSH ramdisk) |
| Bluetooth | Not working (no firmware for this platform in the iPad 16.1 rootfs) |
| Cellular / baseband | Not researched or validated |
| Jailbreak + Sileo | Not available yet (Extras lists a checkm8 / Procursus / Sileo / ElleKit option, currently disabled) |

The iPhone 7 (`D10AP`) work that this engine grew out of is paused in-tree.
A TSMC A9 6s Plus uses `n66map-20B82` for iOS 16.1; `n66map` support for
iOS 16.7.16 (`20H392`) is not ported yet.

On **iOS 16.7.16 (`n66ap-20H392`)**, clean tethered boot to the home screen
with working SEP and passcode has been observed with the 626-file rootfs and
`dyld_shared_cache` patch set (`NR1`, `TH1`, `SC3`, BCM4350 Wi-Fi firmware,
`pinotnoir-PlatformConfig.plist`, `com.apple.locationd.plist`, `backboardd`,
and `VirtualAudio`). The current 627-file set adds the `CL1` `locationd`
patch (stops the no-baseband GPS/QMI crash loop); its hardware confirmation is
pending. Touch ID and full peripheral verification on `16.7.16` are
still in progress.

See [CHANGELOG.md](CHANGELOG.md), [KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md),
[STATUS.md](docs/STATUS.md) and [PORTING_NOTES.md](PORTING_NOTES.md) for recent
changes, open items and chronological detail.
Some of those docs still contain earlier “do not set a passcode” or “SEP hang”
notes that later work superseded.

## Contents

- [Supported configuration](#supported-configuration)
- [Host requirements](#host-requirements)
- [Firmware inputs](#firmware-inputs)
- [The Mac app](#the-mac-app)
- [Installing iOS 16.1](#installing-ios-161)
- [Everyday commands](#everyday-commands)
- [Extras](#extras)
- [Troubleshooting and recovery](#troubleshooting-and-recovery)
- [Project layout](#project-layout)
- [Development and tests](#development-and-tests)
- [Credits and licensing](#credits-and-licensing)

## Supported configuration

| Component | Required configuration |
| --- | --- |
| Device | iPhone 6s Plus — **iPhone8,2**. Samsung A9 (`N66AP` / `n66ap-20B82`) or TSMC A9 (`N66mAP` / `n66map-20B82`) |
| Stock starting system | Freshly restored **iOS 15.8.8 / 19H422**, activated |
| Target system | **iOS 16.1 / 20B82**, using pinned iPad 5 (`iPad6,11` / `J71sAP`) rootfs resources |
| Additional donor | Pinned iPhone 8 iOS 16.1 / 20B82 resources |
| Stock SSH ramdisk | Built from the phone’s own 15.8.8 components (`prepare-stock-sshrd` / `boot-stock-sshrd`) |
| Connection | Reliable **USB-A-to-Lightning** for every `pwn` / DFU boot (a USB-C hub with a USB-A port is fine). Do not use a direct USB-C-to-Lightning cable for those steps. |

The CLI default target is still the legacy iPhone 7 profile `20B82`. For a
6s Plus, pass `--target n66ap-20B82` or `--target n66map-20B82` on every
command, or set `PLUSRA1N_TARGET`. The Mac app selects the target from the
connected board automatically.

## Host requirements

**App users:** macOS 14+ (Apple Silicon or Intel), an internet connection for the firmware downloads, and tens of
gigabytes of free space. Nothing else: the app bundles a standalone Python (`tools/python-runtime.json`), the
`Darwin/` tools (Intel or universal builds; Apple Silicon runs the Intel-only ones through Rosetta, which the app can
install), prebuilt on-device helpers (`resources/prebuilt/ramdisk`), and downloads the remaining pinned tools on first
use. 16 GB phones get a "Make room" step in the app.

**Developers running `./run.sh` from a checkout:** Python 3.10+ (the system one is fine). Xcode with the iPhoneOS SDK
and `ldid` are only needed when you change a compiled helper (`tools/statfs/*.c` or the kernel helpers used by
research stages after NT7); the rebuilt output is cached under `resources/prebuilt/` for committing. The
AssistiveTouch libraries under `Darwin/lib/lockdown/` are Apple Silicon only, so that extra is unavailable on Intel.

From the project directory:

```sh
./run.sh doctor
```

`doctor` checks tools, fetches pinned upstream-only inputs on first use, and
loads the AssistiveTouch libraries. It does not touch the phone. See
[resources/README.md](resources/README.md) and [Darwin/README.md](Darwin/README.md)
if those files are present in this tree.

## Firmware inputs

Copy these archives into `inputs/ipsw/` (they are gitignored and must not be
committed). Names, sizes and hashes must match
[`profiles/targets/n66ap-20B82/sources.lock.json`](profiles/targets/n66ap-20B82/sources.lock.json)
(or the `n66map-20B82` lock for a TSMC board):

```text
iPhone_5.5_15.8.8_19H422_Restore.ipsw          # stock 6s Plus, 15.8.8
iPad_64bit_TouchID_ASTC_16.1_20B82_Restore.ipsw  # iPad 5 / 16.1 rootfs donor
iPhone_4.7_P3_16.1_20B82_Restore.ipsw          # iPhone 8 / 16.1 resources
```

`./run.sh --target n66ap-20B82 prepare` verifies and extracts them. Captured
SEP, IM4M tickets and phone-specific hardware resources stay under ignored
`work/` and must not be published.

## The Mac app

The SwiftUI front end in [`app/`](app/) talks to the real engine
(`RunShBackend`) when it finds a plusra1n checkout (`$PLUSRA1N_ROOT`, a parent
of the app bundle, or `~/Plusra1n`). Set `PLUSRA1N_MOCK=1` for a UI preview
that never touches USB.

```sh
cd app
swift run              # development run
./make-app.sh          # builds app/build/Plusra1n.app (ad-hoc signed)
```

Requires macOS 14+ and Xcode or the Swift 5.9+ toolchain. You can also open
`app/Package.swift` in Xcode. The bundle identifier is `com.plusra1n.app`.

| Screen | Role |
| --- | --- |
| Install | The setup pipeline (firmware, kernel, ramdisks, capture, install, system fixes, first boot), including “Start over” after a restore |
| Boot | Device status and one-click tethered boot (`boot ios16 --panic-hold`) |
| DFU guide | iPhone 6s Plus timing (from normal iOS: Side+Home 8 s, then Home 8 s; from Recovery: 10 s then 15 s) |
| Extras | Optional, reversible add-ons (see below) |
| Research | Kernel stage progress, transplant survey, and installed system fixes |
| Console | Live kernel log over USB SSH |
| Log | Every engine command and its output |

Product rules the app follows: as few presses as possible (Boot and “Continue
setup” wait for DFU and continue on their own), no typing (engine confirmations
become buttons), and steps that write to or delete from the phone ask first.

Details: [app/README.md](app/README.md).

## Installing iOS 16.1

The Mac app’s Install screen is the guided path. The same steps can be run
from the project directory with `./run.sh --target n66ap-20B82 …` (use
`n66map-20B82` for a TSMC board). Do not paste the whole sequence blindly;
if a command fails, stop and inspect the error. Longer install notes remain
in [INSTALL.md](docs/INSTALL.md) and [WORKFLOW.md](docs/WORKFLOW.md)
(some passages still describe the older iPhone 7 flow).

Typical order, matching the app pipeline:

```sh
# Host-only
./run.sh --target n66ap-20B82 prepare
./run.sh --target n66ap-20B82 kernel-build --through NT7 --package
./run.sh --target n66ap-20B82 prepare-stock-sshrd
./run.sh --target n66ap-20B82 build ios16-sshrd --replace
./run.sh --target n66ap-20B82 build ios16 --replace
./run.sh --target n66ap-20B82 confirm     # typed confirmations, valid 24 h

# Phone in DFU: stock 15.8.8 SSH ramdisk, then capture SEP / ticket / N66 files
./run.sh --target n66ap-20B82 boot-stock-sshrd
./run.sh --target n66ap-20B82 capture

# Phone in DFU: 16.1 installer ramdisk, then write the new system
./run.sh --target n66ap-20B82 boot ios16-sshrd
./run.sh --target n66ap-20B82 install reclaim-stock-system   # 16 GB phones; no-op if not needed
./run.sh --target n66ap-20B82 install all
./run.sh --target n66ap-20B82 install finalize
./run.sh --target n66ap-20B82 install system-role-placeholder
./run.sh --target n66ap-20B82 install backboardd-proximity-patch
./run.sh --target n66ap-20B82 install virtualaudio-haptics-patch

# Phone in DFU: first full-system boot (complete Setup Assistant)
./run.sh --target n66ap-20B82 boot ios16 --panic-hold
```

`prepare-install` (run as part of `install` preparation) builds `root.dmg`,
the Cryptex archives and rootfs compatibility files on the Mac.
`install all` writes the system to disk1s8, installs Cryptexes and patches,
builds Preboot from the captured ticket, and stages the 16.1 removable Apple
apps so the first-boot migrator can install them.

On a phone that already finished first boot with leftover iOS 15 builds of
Tips, Stocks, Calendar and similar, use `install replace-apple-apps` from the
16.1 SSH ramdisk; originals are kept under `/private/var/root/plusra1n-app-backups`.

`reset-phone-steps` (Install → “Start over (after a restore)”) clears
phone-specific progress after you erase-restore back to 15.8.8, and keeps
Mac-only firmware and kernel work.

## Everyday commands

```sh
./run.sh --target n66ap-20B82 boot ios16 --panic-hold   # after every restart; phone in DFU
./run.sh --target n66ap-20B82 assistive-touch           # floating Home, full iOS over USB
./run.sh --target n66ap-20B82 ssh                       # root shell over USB (port 2222)
./run.sh --target n66ap-20B82 console                   # live kernel log
./run.sh --target n66ap-20B82 status                    # local completed-stage timestamps
```

The SSH client first tries `root` / `alpine`. On rejection it prompts for a
password for that invocation only; nothing is written to configuration or
logs. Connections go to USB-forwarded `127.0.0.1` and accept changing host
keys across ramdisk and full-iOS boots.

## Extras

Optional, reversible add-ons, from the app’s Extras screen or `./run.sh`:

- **AssistiveTouch** — `./run.sh --target n66ap-20B82 assistive-touch`
- **TrollStore helper** — boot the **16.1 SSH ramdisk**, then
  `./run.sh --target n66ap-20B82 install trollstore`
  (optional `--host-app Tips|Stocks|Weather|Measure|Compass|Voice Memos`;
  default Tips). The original executable is kept as a `.bak`. Open that app
  in full iOS to install TrollStore. This does not make the port untethered.
- **Full-system SSH** — installed with the system unless you pass
  `--without-ssh`.
- **Jailbreak (checkm8) + Sileo** — planned (rootful Procursus, Sileo,
  ElleKit). Not available yet.

The engine starts the SEP and mounts Data itself for TrollStore and Apple-app
repair, including on passcode-protected phones.

## Troubleshooting and recovery

| Situation | Action |
| --- | --- |
| Missing tools or libraries | `./run.sh doctor`; review `Darwin/` and Homebrew notes above |
| Port 2222 already in use | `--existing-forward`, or `--port 2223` |
| Wrong SSH password | Enter the current password at the hidden prompt; ramdisk and full iOS may differ |
| Install fails after rootfs creation | Fix the error and rerun the unfinished phase; `install all` resumes recorded steps |
| Patches step drops mid-run (SSH lost) | Rerun `install all` or the patches step. The leftover temp folder is cleared; existing `.bak` originals are kept and missing links/keys are redone |
| 16 GB phone, not enough space | `install reclaim-stock-system` (asks before deleting the stock system volume) |
| Black screen, hang or power loss | Re-enter DFU and `boot ios16 --panic-hold`; restore 15.8.8 if you need a clean slate |
| Built-in removable app crashes | Repair from the 16.1 ramdisk with `install replace-apple-apps`, or delete and redownload from the App Store |
| Capture refuses to overwrite tickets | Expected after a restore; the engine renames the old stock folder and captures again |

Preserve `logs/last-command.json` and the relevant stage receipt when reporting
an error. Redact device identifiers, tickets, account information and private
network configuration. Do not post complete diagnostic archives publicly.

OTA updates are not a supported upgrade path. Returning to stock is a
**fresh restore** (DFU + `idevicerestore -e` to signed 15.8.8), not booting
the old system volume.

## Project layout

```sh
./run.sh --target n66ap-20B82 clean            # disposable install files, logs, caches
./run.sh --target n66ap-20B82 clean --install  # installation media only
./run.sh --target n66ap-20B82 clean --all      # ALSO DELETES boot bundles, state and IPSW archives
```

Default `clean` keeps `output/`, boot/build resources, captured SEP/IM4M and
device files, IPSWs and installation state.

```text
inputs/ipsw/       User-provided firmware archives
profiles/          Pinned firmware, ABI metadata, per-target locks and recipes
Darwin/            Bundled macOS tools, libraries and third-party notices
src/plusra1n/  Python CLI and transformation code
app/               SwiftUI Mac app (Plusra1n)
resources/         Helpers, fixed SSHRD inputs and compact rootfs deltas
tools/             Host-side utilities, including tools/statfs/plusra1n-*.c
docs/              Installation, status, known issues and diagnostics
tests/             Host regression tests
work/              Private inputs, tickets, state, caches (gitignored)
output/            Generated device-specific boot bundles (gitignored)
logs/              Private command logs (gitignored)
```

Keep `work/`, `output/` and `logs/` private. Do not publish IPSWs, Apple
firmware, SEP images, IM4M tickets, pairing records or device identifiers.

## Development and tests

```sh
PYTHONPATH=src python3 -m unittest discover -s tests -v
# Host-only exact-kernel rebuild acceptance (needs prepared firmware):
PYTHONPATH=src python3 tests/accept_kernel_rebuild.py
# Relocated rootfs rebuild acceptance after capture and prepare:
python3 tests/accept_rootfs_rebuild.py
```

Host tests do not replace a fresh phone installation. See
[RELEASING.md](docs/RELEASING.md), [WORKFLOW.md](docs/WORKFLOW.md),
[INSTALL.md](docs/INSTALL.md), [KERNEL.md](docs/KERNEL.md) and
[VALIDATION.md](docs/VALIDATION.md).

## Credits and licensing

- [verygenericname/SSHRD_Script](https://github.com/verygenericname/SSHRD_Script)
  for the SSHRD workflow this orchestration is based on.
- [palera1n/PongoOS](https://github.com/palera1n/PongoOS) for related
  rootful / KPF work.
- [libimobiledevice](https://github.com/libimobiledevice/libimobiledevice),
  libplist and libusbmuxd for host/device communication.
- [opa334/TrollStore](https://github.com/opa334/TrollStore) for the optional
  embedded persistence helper.
- The authors of gaster, img4/img4tool, iBoot64Patcher, KPlooshFinder,
  Kernel64Patcher3, kerneldiff, Dropbear, GNU tar and LLVM/LLD.

The upstream SSHRD_Script BSD-3-Clause notice is preserved in
[LICENSE](LICENSE). Dependencies keep their own licenses; this project
license does not relicense them. See [THIRD_PARTY.md](THIRD_PARTY.md).
Apple firmware is user-supplied and is not licensed for redistribution
by this repository.
