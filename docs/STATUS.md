# plusra1n — current status

Consolidated snapshot for the iPhone 6s Plus (`iPhone8,2`) port of iOS 16.1
(`20B82`). Chronological detail lives in `PORTING_NOTES.md`. The iPhone 7
(`D10AP`) work that this engine grew out of is paused in-tree.

> **Active target: `n66ap-20B82` (Samsung A9, `N66AP`, CPID `0x8000`).**
> TSMC A9 boards use `n66map-20B82`. Full-system boots use
> `./run.sh --target n66ap-20B82 boot ios16 --panic-hold`.

## What is verified

- Stock 15.8.8 SSH ramdisk boots (SSH over USB).
- Ported iOS 16.1 SSH ramdisk boots (NT6/NT7 kernels, NT1–NT7 drivers).
- Charging works on the port.
- iOS 16.1 can be installed to disk1s8 and boots tethered to the home screen
  (`boot ios16 --panic-hold`).
- Wi-Fi works (`ioimageloader.debug.csr-access=1` in `system_boot_args`).
- SEP stays up when xART is mounted read-write. That fix is what stopped the
  earlier `MANIFEST` / `gigalocker` kernel panic.
- Data Protection / keybag work. A passcode has been observed to persist
  across a full reboot.
- Touch ID drivers start with the SEP; fingerprint enrollment has been
  observed.
- Display and touch work (`install backboardd-proximity-patch` is required).
- Sound and the ring/silent switch work; haptics are only partial
  (`install virtualaudio-haptics-patch`).
- TrollStore helper works (installed from the 16.1 SSH ramdisk). Removable
  Apple apps leftover from iOS 15 can be repaired with
  `install replace-apple-apps`.

## Still open

- Bluetooth (no firmware for this platform in the iPad 16.1 rootfs).
- Cellular / baseband (not researched).
- Completing Taptic Engine / haptics.
- Camera, Siri/dictation, VPN configuration, standby power — not qualified
  on this device; see [KNOWN_ISSUES.md](KNOWN_ISSUES.md).
- Jailbreak + Sileo (Extras lists it; not available yet).

## Bundles (`output/targets/n66ap-20B82/`)

| Folder | Note |
| --- | --- |
| `ios16` | Full-system boot bundle (disk1s8), NT7 kernel |
| `ios16-sshrd` | 16.1 SSH ramdisk |
| `ios16-sshrd-kernel-n66ap-20H392` | Optional 16.7.16 kernel-swap test bundle |

## Command cheat-sheet

```sh
# DFU entry: from normal iOS, Side+Home 8 s then Home 8 s; from Recovery, 10 s then 15 s.
./run.sh --target n66ap-20B82 boot ios16-sshrd
./run.sh --target n66ap-20B82 boot-stock-sshrd
./run.sh --target n66ap-20B82 boot ios16 --panic-hold
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

Return to stock at any time: DFU + `idevicerestore -e` to signed 15.8.8
(the bootrom cannot be damaged).
