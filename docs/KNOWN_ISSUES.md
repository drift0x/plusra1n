# Known issues and validation limits

This describes the current experimental plusra1n port of **iOS 16.1 / 20B82**
and **iOS 16.7.16 / 20H392** to the **iPhone 6s Plus** (`iPhone8,2`, `N66AP` /
`N66mAP`). It is not a
device certification or a guarantee that every application works. Use the
device only for personal research, keep sensitive personal information off
it, and do not use it as a daily driver.

A computer-assisted DFU boot (`./run.sh --target n66ap-20B82 boot ios16 --panic-hold`)
is required after every restart or power loss. The Data volume is shared with
stock iOS 15; after migration, return to stock with a fresh restore rather
than booting iOS 15 again.

## iOS 16.7.16 (`20H392`) status and limits

- **Samsung A9 (`n66ap-20H392`) only so far:** TSMC A9 (`n66map-20H392`) is
  not ported yet; TSMC boards currently use `n66map-20B82` (iOS 16.1).
- **Peripheral verification in progress:** Clean tethered boot, SEP, and
  passcode are verified on `n66ap-20H392` with the 626-file rootfs and
  `dyld_shared_cache` patch set (`NR1`, `TH1`, `SC3`, `WL1`, `WL2`, `CM1`,
  `backboardd`, `VirtualAudio`). The 627-file set adds `CL1` (`locationd`,
  no-baseband GPS/QMI crash fix), pending hardware confirmation. Touch ID, Wi-Fi, camera, and Extras are still
  undergoing hardware validation.
- **`WL3` (`AppleBCMWLAN` dext):** The `WL3` DriverKit binary patch from
  `20B82` has not been ported to `20H392` yet (`WL1` firmware and `WL2`
  `pinotnoir-PlatformConfig.plist` are included).

## SEP, passcode, Data Protection and Touch ID

The port uses the phone's captured stock SEP firmware with a ported iOS 16
kernel. The earlier "SEP hang" on a blank, backlit screen was caused by
xART being unmounted or read-only: the kernel could not open the SEP
`MANIFEST` / `gigalocker` store for writing and panicked. With xART mounted
read-write, the SEP stays up, Data Protection / the keybag work, and a
passcode has been observed to persist across a full reboot.

Touch ID drivers start with the SEP, and fingerprint enrollment has been
observed. Treat this as development-device evidence, not a complete audit
of every secure operation (Apple Pay, third-party biometric APIs, and
similar paths are not qualified).

### VPN configuration approval

The system's VPN confirmation can appear and the user can select Allow, but
Settings then returns without saving the configuration. The observed chain is:

```text
nehelper → coreauthd → AppleCredentialManager → SEP
SEP command 36 returns acmErr=-3
ACMContextCreate returns -536870199 / 0xe00002c9
LocalAuthentication reports error -1000
Settings reports 0 VPN configurations
```

This is a local-authentication failure before tunnel startup. The exact SEP
command/protocol incompatibility has not been decoded. Research is currently
deferred; no VPN-specific workaround is included.

## Camera preview, photos and video are different paths

Camera, flash and QR/barcode paths were explored on the earlier iPhone 7
work; they are not fully qualified on the 6s Plus port. Still-photo and
video encoding should be tested independently. The normal full-iOS boot
sequence deliberately omits AVE, and video recording was not working on
the earlier port.

## Microphone, Voice Memos, Siri and dictation

Microphone input and Voice Memos recording were observed on the earlier
port. Siri and keyboard dictation use additional software and service
paths, so recording audio successfully does not imply that those features
work.

## Physical Home button and haptics

On the 6s Plus, sound and the ring/silent switch work. Taptic Engine /
haptics are only partially addressed by `install virtualaudio-haptics-patch`;
vibration still needs work. If the physical Home button is unreliable, use
`./run.sh --target n66ap-20B82 assistive-touch` after booting full iOS to
enable the floating Home button over USB.

## Cellular / baseband — unresearched

Baseband support has not been investigated or validated on this port.
Calls, SMS and cellular data should not be assumed to work. The installer
accepts iPhone 6s Plus (`iPhone8,2`) boards `N66AP` and `N66mAP` only.

## Bluetooth

Bluetooth firmware for this platform is missing from the iPad 16.1 rootfs.
`bluetoothd` cannot match the service in the device tree and does not come
up. This is a known gap, not a configuration error.

## Standby, power and battery diagnostics

Battery percentage and charging information have been observed working, but
power management is not qualified for daily use. Severe overnight battery
depletion was observed on the earlier port while the display was off.
Display-off time alone is not proof of system sleep. USB OTG and storage
accessories are unqualified.

## Apps and intentionally disabled services

Third-party App Store download, installation and launch have been observed
working. Removable Apple apps left over from iOS 15 on the shared Data
volume can crash on 16.1; repair them from the 16.1 SSH ramdisk with
`install replace-apple-apps` (originals kept under
`/private/var/root/plusra1n-app-backups`), or delete and redownload them
from the App Store.

The current compatibility patch set retains disabled healthd and mobiletimerd
jobs from earlier thermal mitigation. Health, Sleep-related behavior, alarms
and timers must not be advertised as validated.

## Scope of positive results

Tethered boot to the home screen, display/touch, Wi-Fi, SEP, Data Protection,
a reboot-persistent passcode, Touch ID enrollment, charging, sound and
TrollStore have positive development-device observations on N66AP. These
are limited observations on one supported configuration, not endurance
testing or certification.

Kernel trust/enforcement behavior is modified. This port is for personal
research, not daily use.
