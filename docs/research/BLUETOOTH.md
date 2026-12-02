# Bluetooth on the iPhone 6s Plus port (16.1 / 16.7.16) — off-device analysis

**Date:** 2026-12-02. Static analysis only (phone offline). Inputs: the iPad 5 16.7.16 system image and cryptex
(`087-86634-044.dmg`, `087-86624-047.dmg`), the phone's 15.8.8 and the iPad's 16.7.16 DeviceTrees, the 16.7.16 kernel,
and the saved 16.1 first-boot logs in `docs/diagnostics/fullboot-16.1-first-run/`.

## Summary
The firmware is **not** missing. The iPad 5's 16.7.16 `BlueTool` has the 6s Plus Bluetooth firmware built in:
`BCM4350C5_19.1.235.4922_Pinotnoir_OS_MUR_BM_MCC_20210628.hcd` (Murata) and `…4923_Pinotnoir_OS_USI_…` (USI).
"Pinotnoir" is the 6s Plus radio module, the same name its Wi-Fi firmware uses. Bluetooth failed because BlueTool
could not tell **which** of those two to load: it picks Murata vs USI from the Wi-Fi vendor, and in the only
Bluetooth log we have, the Wi-Fi chip had not started.

## Evidence
- 16.1 first boot (before the Wi-Fi boot-arg fix): `BlueTool: MGCopyAnswer kMGQWifiVendor` →
  `libMobileGestalt: failed to fetch wifi vendor (no vendor-id)` → `Manufacturer is -1` → `No WiFi - Iteration 0..9` →
  `Error - no firmware for this platform.  Looking for <private> (null) ALL` → `chip = (null)`.
  Then `bluetoothd: marconi-bt: Unable to match bluetooth service in device tree` (no controller came up).
- MobileGestalt 16.7.16 (`dyld_shared_cache_arm64.09`): the vendor comes from the **`AppleOLYHAL`** IOService's
  `vendor-id` (the two error strings are `no AppleOLYHAL node` / `no vendor-id`). In our log the node existed but had
  no `vendor-id`.
- `AppleOLYHAL` (16.7.16 kernel) tracks whether the radio started (`Marking the endpoint as missing because chip
  failed to start`, BT/Wi-Fi FLR handling). In that run Wi-Fi had `FirmwareLoaded = No` (image verification), so the
  chip never started.
- The radio vendor itself is known to the system: the Wi-Fi bus driver publishes `"vendor-id" = "USI"` on 16.1 (under
  the PCIe `wlan@0`; on stock 15.8.8 it sat next to `AppleOLYHAL` under `uart4/wlan`). The Wi-Fi driver log decodes the
  module as `s=C5 M=BLMA m=5.3 V=u` (USI).
- Device tree: both trees have the same Bluetooth chip node (`compatible bluetooth,n88`, vendor `0x5ac`, product
  `0xa012`, H4 transport at 3 Mbaud). The phone wires it to **uart1**, the iPad to **uart3**; both UARTs are
  `uart-1,samsung`. The iPad adds `bluetooth-taurus-calibration`. Nothing here is a blocker by itself.

## Hypothesis and the decisive on-device check
**H-BT1:** with Wi-Fi now loading firmware (`ioimageloader.debug.csr-access=1`, verified `FirmwareLoaded = Yes` on
16.7.16), `AppleOLYHAL` gets its `vendor-id`, BlueTool picks the Pinotnoir USI firmware, and Bluetooth may already
work. Nobody has checked Bluetooth since the Wi-Fi fix.

On the booted full system (SSH):
```sh
ioreg -l -w0 -c AppleOLYHAL | grep -E 'vendor|module'      # is vendor-id set now?
ioreg -l -w0 | grep -E '"vendor-id" = "(USI|Murata)"'       # where the Wi-Fi vendor is published
```
and in the phone's syslog (Mac: `idevicesyslog | grep -E 'BlueTool|bluetoothd|marconi'`) after unlocking once:
`chip = … from …` and whether `Looking for … (null)` is gone. Then Settings → Bluetooth.

If `vendor-id` is still missing on `AppleOLYHAL` while the bus driver shows `"USI"`, the next step is to find where
the 16.x Wi-Fi stack hands the vendor to `AppleOLYHAL` (DriverKit `AppleBCMWLANCore` → OLY HAL) and why it doesn't on
this board; a stop-gap would be a one-property devicetree or launch-time fix, which needs that evidence first.

## Update (2026-12-02, later): supporting evidence, nothing to copy
- The phone's own 15.8.8 `BlueTool` embeds the same `Pinotnoir` BCM4350C5 firmware, and 15.8.8 has no
  `/etc/bluetool` and no Bluetooth files in `/usr/share/firmware` (that folder holds only Wi-Fi and multitouch, which
  the port already ships). So there is no missing Bluetooth file to add.
- yigitzra1n v2.2 (iPhone 6s, same iPad 16.7.16 rootfs, MIT, read only) reports working Bluetooth with **no
  Bluetooth-specific code at all**; its Wi-Fi works. That is strong support for H-BT1: once Wi-Fi is up, the stock
  iPad BlueTool finds the chip. The on-device check above is still the next step.
