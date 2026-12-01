# Workflow and remaining stages

All device commands should be run as
`./run.sh --target n66ap-20B82 …` (or `n66map-20B82` for a TSMC A9 board).
The Mac app in `app/` drives the same pipeline. See [README.md](../README.md)
and [INSTALL.md](INSTALL.md) for command details.

## Implemented preparation / install stages

1. Confirm prerequisites (6s Plus model, fresh 15.8.8 restore, activation,
   recovery readiness, and the documented limitations). Confirmations expire
   after 24 hours.
2. `prepare`: check pinned IPSW size, MD5, SHA1, product/build and identity;
   extract required components into a private workspace.
3. `kernel-build --through NT7 --package`: rebuild the ported 16.1 kernel
   stage by stage with recorded checkpoints.
4. `prepare-stock-sshrd` / `boot-stock-sshrd`: build and boot the stock
   15.8.8 SSH ramdisk (RAM only) over checkm8.
5. `capture`: with the stock ramdisk up, collect the stock SEP, device IM4M
   and N66 hardware resources. A crashed or interrupted capture can be
   retried; leftover mounts are reused and a restore gets a fresh ticket
   folder.
6. `build ios16-sshrd` and `build ios16`: build the 16.1 installer ramdisk
   and the full-system boot bundle (disk1s8), ticketed with the captured
   IM4M. The full-system boot arguments include
   `ioimageloader.debug.csr-access=1` so Wi-Fi firmware can load.
7. `boot ios16-sshrd`, then `install reclaim-stock-system` if the phone
   needs room (16 GB), then `install all`: write rootfs, Cryptexes, rootfs
   compatibility patches, Preboot, and stage the 16.1 removable Apple apps.
   The patches step is resumable if SSH drops mid-run (leftover temp folder
   cleared; existing `.bak` originals kept).
8. `install finalize`: back up the stock kernelcache as `.bak` and optionally
   offer reboot.
9. `install system-role-placeholder` if the stock System volume was removed,
   plus `install backboardd-proximity-patch` and
   `install virtualaudio-haptics-patch`.
10. Enter DFU and `boot ios16 --panic-hold`. Complete Setup Assistant.
    After every later restart, boot the same way again.
11. Optional: `assistive-touch`, `install trollstore` (from the 16.1 ramdisk),
    full-system SSH, and `install replace-apple-apps` if leftover iOS 15
    builds of Tips/Stocks/Calendar crash.

`reset-phone-steps` (Install → “Start over”) clears phone-specific progress
after an erase-restore to 15.8.8 and keeps Mac-only firmware and kernel work.

## Still open

- Bluetooth firmware for this platform.
- Cellular / baseband (unresearched).
- Completing Taptic Engine / haptics beyond the partial VirtualAudio patch.
- A checkm8 jailbreak with Sileo / Procursus (listed in Extras, not available).
- Repeat clean end-to-end installation as a formal release qualification.
- A complete source-build bootstrap and license/source inventory for every
  bundled third-party host and SSHRD executable.

Formatting/invert occurs only through the explicit install command and its
confirmation. Original-kernel rename is confined to `install finalize`. Tips
replacement is confined to `install trollstore`. No Setup flag or account
change is performed.

## Failure behavior

Do not guess a Preboot directory, accept a mismatched build, continue after a
failed mount, or overwrite an existing output bundle. Keep failed build work
for diagnosis. Expired confirmations and a different ECID stop device actions.
Every completed stage is recorded atomically. An open USB command returning
success is not considered proof of a successful ramdisk boot or firmware load.
If the patches step drops mid-run, rerun it; the leftover temp folder is
cleared and existing `.bak` originals are kept.
