# plusra1n — current status

Consolidated snapshot for the iPhone 6s Plus (`iPhone8,2`) tethered iOS 16 port
covering **iOS 16.1 (`20B82`)** and **iOS 16.7.16 (`20H392`)**. Chronological
detail lives in `PORTING_NOTES.md` and release changes in
[CHANGELOG.md](../CHANGELOG.md). The iPhone 7 (`D10AP`) work that this engine
grew out of is paused in-tree.

## Target matrix

| Target | iOS / Build | Board / SoC | Status |
| --- | --- | --- | --- |
| `n66ap-20B82` | iOS 16.1 (`20B82`) | N66AP (Samsung A9, `0x8000`) | Active; full boot, Wi-Fi, SEP, passcode, Touch ID enrollment, TrollStore verified |
| `n66map-20B82` | iOS 16.1 (`20B82`) | N66mAP (TSMC A9, `0x8003`) | Supported in-tree |
| `n66ap-20H392` | iOS 16.7.16 (`20H392`) | N66AP (Samsung A9, `0x8000`) | Active; clean tethered boot, SEP & passcode verified (626/626 rootfs + dyld patches; 627th file `CL1` `locationd` pending confirmation); peripheral validation in progress |
| `n66map-20H392` | iOS 16.7.16 (`20H392`) | N66mAP (TSMC A9, `0x8003`) | Supported in-tree (generated from `n66ap-20H392` by `tools/derive_tsmc_target.py`; not yet run on a TSMC phone) |

## What is verified on iOS 16.7.16 (`n66ap-20H392`)

- Full-system tethered boot to the home screen (clean Apple logo by default;
  optional **Verbose boot** toggle for `-v`).
- SEP, Data Protection, keybag, and passcode work.
- Full 627-file rootfs and `dyld_shared_cache` patch set rebuilt automatically
  from pinned firmware and captured stock resources:
  - `dyld_shared_cache` patches with verified 16 KiB CodeDirectory SHA-256 page
    hashes: `NR1` (`.09`), `TH1` (`.11`), and `SC3` (`.27.dylddata`).
  - 33× BCM4350 Wi-Fi firmware files (`WL1`), `pinotnoir-PlatformConfig.plist`
    (`WL2`), `com.apple.locationd.plist` (`CM1`), `backboardd` proximity patch,
    and `VirtualAudio` haptics patch.
  - `CL1` `locationd` patch: masks the GPS-hardware capability bit so
    `locationd` no longer crash-loops in `qmi::Client::create` without a
    baseband (pending hardware confirmation).
- In-place upgrade over an existing `Plusra1nSystem` + `Xystem` layout,
  automatic `stock-resources` recovery, automatic stale rootfs cache
  invalidation after profile updates, and quiet retry of transient SSHRD `scp`
  auth rejections.

## What is verified on iOS 16.1 (`n66ap-20B82`)

- Stock 15.8.8 SSH ramdisk boots (SSH over USB).
- Ported iOS 16.1 SSH ramdisk boots (NT6/NT7 kernels, NT1–NT7 drivers).
- Charging works on the port.
- iOS 16.1 installs to `disk1s8` and boots tethered to the home screen
  (`boot ios16 --panic-hold`).
- Wi-Fi works (`ioimageloader.debug.csr-access=1` in `system_boot_args`).
- SEP stays up when xART is mounted read-write (fixes the earlier `MANIFEST` /
  `gigalocker` kernel panic).
- Data Protection / keybag work; passcode persists across a full reboot.
- Touch ID drivers start with the SEP; fingerprint enrollment observed.
- Display and touch work (`install backboardd-proximity-patch`).
- Sound and the ring/silent switch work; haptics are partial
  (`install virtualaudio-haptics-patch`).
- TrollStore helper works (installed from the 16.1 SSH ramdisk). Removable
  Apple apps leftover from iOS 15 can be repaired with
  `install replace-apple-apps`.

## Still open

- **iOS 16.7.16 (`n66ap-20H392`)**: remaining hardware validation — camera and TrollStore (untested on this build), and
  on-network Wi-Fi use (the Wi-Fi **firmware loads**: `AppleBCMWLANCore FirmwareLoaded = Yes` in the 2026-12-02 smoke
  test, so only associating to a network is unconfirmed). Touch ID is covered by its own item below. The TSMC
  (`n66map-20H392`) target exists but has not been run on a TSMC phone.
  `WL3` (the 16.1 Wi-Fi dext allowlist edit) is **not needed** on 16.7.16: the image check it works around is skipped
  by `ioimageloader.debug.csr-access=1`, and 16.7.16 already loads Wi-Fi firmware without it.
- Touch ID: enrolls and matches, but the template never **persists or updates** — root-caused. The phone's 15.8.8 SEP
  rejects iOS 16's catacomb template-store commands `0x6b`/`0x6c` (reply `0xff` → `transact -> 22`) while accepting
  every other command; so each post-match template update fails, which loses the print after a reboot **and** stops
  recognition after one or two unlocks (one bug, both symptoms). Next step is a stock-15.8.8 comparison capture
  (on-device, owner-gated); the likely fix is an AP-userland save-flow shim, not a kernel-driver swap. Full analysis:
  [research/TOUCHID.md](research/TOUCHID.md).
- Bluetooth: the firmware **is** present (built into the iPad's `BlueTool` as the 6s Plus "Pinotnoir" BCM4350C5
  images). The one failure we logged predates the Wi-Fi fix: BlueTool couldn't read the Wi-Fi vendor, so it couldn't
  choose Murata vs USI. Re-check on device; see [research/BLUETOOTH.md](research/BLUETOOTH.md).
- Cellular / baseband: donor drivers found (iPad Pro 9.7" 16.7.16), devicetree nodes present, 167/167 bindings map;
  blocked on space while KPP runs. First step built: the 16.7.16 "Kernel test, no KPP" boot. See
  [research/CELLULAR.md](research/CELLULAR.md).
- Completing Taptic Engine / haptics: the VirtualAudio plug-in is identical on iPhone and iPad; the port lacks the
  iPhone-only actuator data files (see [research/HAPTICS.md](research/HAPTICS.md)). A candidate experiment awaits approval.
- **iOS 17 — EXPERIMENTAL. Latest (2026-12-11): the phone's own Secure Enclave runs under iOS 17** (plan 76 step 3c,
  RAM only: xART served from a RAM copy of the backup). Bringing it into the normal storage boot is designed, researched,
  adversarially verified and written on the Mac, not yet built for or installed on the phone. **Taking over? Start at
  [ios17-logs/77-HANDOFF.md](ios17-logs/77-HANDOFF.md).** Earlier state follows.
- **iOS 17 — 2026-12-09: first iOS 17 UI on screen.** iOS 17.7.11 is installed on `disk1s8`
  (owner-approved) and boots from storage without the SEP (storage read-only, `/var` = 512 MB RAM tmpfs, SSH over USB).
  On 2026-12-09 the phone showed the iOS 17 **"Press Home to Upgrade"** screen (white, drawn by SpringBoard through
  backboardd) — reached by hand on a running boot: the user persona set was added in RAM with the ids and names of the
  kernel personas usermanagerd creates but cannot save without the SEP (SYSTEM_PROXY 200, DEFAULT 1000), then
  usermanagerd, containermanagerd and SpringBoard were restarted. lsd then gets its container and rebuilds the
  LaunchServices database. The boot-time version of that fix (`plusra1n-persona`) is written and tested on the Mac,
  not installed yet. Not working: setup/activation (needs the SEP), the A9 Metal plug-in (`AGXMetalA9`; the disk has
  only A10), cryptexd crash loop. Per-boot detail: [ios17-progress-log.md](ios17-progress-log.md). The history below
  predates the install.
- iOS 17 experiment (re-hosted iPad 6 17.7.11 kernel `21H461` on the same phone, RAM-only kernel-swap SSHRD):
  **SSH over USB works and iOS 17.7.11's own userland runs** (2026-12-04, RAM-only: `sw_vers` 17.7.11 21H461 on
  N66AP; xnu-10063). Needed: the no-pmu NOP, skipping the OTG
  `/dock` lookup (iOS 17 has no D2255 PMU driver; charger stays at its default limit), and silencing dropbear's syslog
  (iOS 16 logging mirrors it into the socket on this kernel). TriStar and the charger driver stay unregistered without a
  PMU driver — **now fixed in research:** the phone's D2255 PMU driver runs under iOS 17 (P1 passed 2026-12-04: PMU +
  RTC registered, real date, no register failures, stable), and so do the Lightning port (TriStar), the SN2400
  charger-chip driver, the battery-gauge transport and iOS 17's own charger driver (B3), and **the phone charges under
  iOS 17** (P5, 2026-12-04: attended 60-minute run from the Mac, clean taper at ≈ 4.28 V, 92 → 99 %, battery
  peak 28.5 °C, no limit tripped). Full system: iOS 17 cannot see the internal storage (no A9 PCIe driver); the
  phone's PCIe stack now runs under iOS 17 (E1 passed 2026-12-04: storage chip and Wi-Fi chip enumerate, NVMe
  driver still held) and **iOS 17 sees the internal storage read-only** (E2 passed: NVMe Ready, disk + GPT visible, APFS/
  NVRAM/Effaceable writers held; NVRAM and storage unchanged when checked from iOS 16). Gap survey (2026-12-04): a storage-booted
  iOS 17 console/SSH system looks plausible. GPU: the phone's A9 GPU kernel driver now runs under iOS 17 (AGXAcceleratorG5P_C0,
  firmware loaded, powered; 2026-12-04, RAM-only). User-side Metal (2026-12-05, RAM-only): the full Metal test passes
  on the A9 under iOS 17 (30/0: blits, shader compile + compute, textures, events; in-process compiler). Display (2026-12-06, RAM-only): iOS 17's display driver (H9P with grafted A9 blocks)
  runs and shows userland images with correct colours; swaps complete; the panel driver (Pinot) and the backlight
  driver (AppleARMBacklight) run (2026-12-06). Touch (the N66 personality iOS 17 dropped) is next.
  **On-storage install: planned, nothing written** (2026-12-06). iOS 17 would replace iOS 16 at disk1s8, written by the
  proven iOS 16.1 SSH ramdisk after a typed `DELETE disk1s8` ([research/ios17/INSTALL_PLAN.md](research/ios17/INSTALL_PLAN.md)).
  Owner decisions: no identity changes; Secure Enclave via the iOS 16 method; a RAM-only SEP test first. Ready, not run: the
  SEP test (iOS 17 kernel that cannot see storage, xART copy in RAM; [SEP_TEST_PLAN.md](research/ios17/SEP_TEST_PLAN.md)).
  Done off-phone: trust-cache v2 support (merged OS trust cache) and the storage-hold design
  ([STORAGE_HOLD.md](research/ios17/STORAGE_HOLD.md)).
  SEP test run 1 (2026-12-06, RAM-only) stopped safely before the Secure Enclave step: iOS 17 mounts the RAM copy of xART
  only read-only (cause not yet found). The app now offers every iOS 17 kernel configuration and test (GPU Metal, display,
  splash, battery, charging, the three-step SEP test) as one-press Experiments.
  See [research/ios17/REHOST.md](research/ios17/REHOST.md).
- Camera, Siri/dictation, VPN configuration, standby power — not qualified on
  this device; see [KNOWN_ISSUES.md](KNOWN_ISSUES.md).
- Jailbreak + Sileo (Extras lists it; not available yet).

## Command cheat-sheet

```sh
# DFU entry: from normal iOS, Side+Home 8 s then Home 8 s; from Recovery, 10 s then 15 s.
./run.sh --target n66ap-20H392 boot ios16-sshrd
./run.sh --target n66ap-20H392 boot ios16 --panic-hold
./run.sh --target n66ap-20B82 boot ios16 --panic-hold
./run.sh --target n66ap-20B82 boot-stock-sshrd
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

Return to stock at any time: DFU + `idevicerestore -e` to signed 15.8.8
(the bootrom cannot be damaged).
