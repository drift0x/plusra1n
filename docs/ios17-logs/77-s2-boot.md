# 77 S2 — keybag stage on the iOS 17 storage boot (2026-12-11)

> **EXPERIMENTAL (iOS 17).** Owner-approved at every phone step. Times ET.

## Install (9:53–9:55 AM)

Ramdisk DFU 9:53 AM (battery 100 %, charging), `install17 check` OK, owner-approved `install17 patches` 9:54 AM:
plusra1n-sep (cdhash `bcf822c8…`, sha `b1184a72…`) and plusra1n-keybag (cdhash `21c7cac1…`, sha `7e830ebd…`,
entitlements = base + `com.apple.keystore.device`) verified on disk1s8 byte for byte; every other program unchanged.
NVMe container after the install: block 0 xid 3471, newest checkpoint **3474** (two reads); baseline set to 3474 with
the owner's OK (`00f9642`). S2 bundle: `sep_stage: 'keybag'`, H6R, NOEFF-1 on, NOSEP-1 off, boot-args without
`aks-endpoint=0`, with `plusra1n-sep=1 plusra1n-keybag=1`; trust cache pins both programs.

## Boot (9:58 AM): SEP + no-passcode system keybag; Hello -> Setup

USB +24 s, SSH OK. sep-check (9:59 AM, uptime 38 s), verbatim:
```
SEP UP: sep-booted, AppleKeyStore, sep-endpoint,sks and AKS negotiated, 1.5 s after the load
plusra1n-keybag: gates passed: root, RAM /private/var, no aks-endpoint=0, /defaults no-effaceable-storage, no e-apfs,
  no Effaceable, AKS negotiated with the SEP, no keybag yet
note: tmpfs F_FULLFSYNC accepted (errno 0)
creating the no-passcode system keybag: MKBKeyBagCreateSystem(NULL, "/private/var")
MKBKeyBagCreateSystem returned 0
aks_get_system after: 0x00000000 handle 0
keybags: systembag.kb 96 0644 uid 0
MKBGetDeviceLockState=3: no passcode (expected)
MKBDeviceUnlockedSinceBoot=1
aks_get_lock_state(0)=0x00000000 state 0x00410006
Kernel: SEP/OS alive yes; gigalocker bypass [('disk5s1', '16', 'xART', 'disk5')]; xART served lines 58; AKS negotiated yes; e00002d8 lines 0
APFS: hibernate-lock (read-only) on ['disk1']; checkpoint xids {'disk1': 3474, ...} (NVMe baseline 3474)
mkbstate: MKBGetDeviceLockState=3, MKBDeviceUnlockedSinceBoot=1, LockStateInfo ls=3 fa=0 countdown=0
STOP-RULE ALARMS: none
```
- No stop line (no UMD fatal, no Effaceable/BAG1 line), NVRAM watch quiet, live `/defaults` has NOEFF on this keybag
  boot, xid unchanged during the boot. The SEP serves xART from the RAM volume only.
- The "Kernel panic/REQUIRE lines" entry is the Boot args line again (mobilerepaird sandbox line run-on), not a panic.
- `ios17-test system` (+232 s): SpringBoard, keybagd, usermanagerd, containermanagerd, lsd, pkd running, no exits;
  `e00002d8` none; crash reports apsd 1, SiriSearchFeedback 1; `mobile/Containers/Data/System` still missing.
- **Screen (owner): Hello, then Setup.** First time past Hello on iOS 17: SpringBoard now sees a no-passcode,
  unlocked-since-boot device and moves on to Setup Assistant.

Notes: everything S2 wrote is in RAM (`/private/var` tmpfs: systembag.kb; RAM xART). At the next reboot it is rebuilt
fresh, so any choice made in Setup on this boot is lost. No passcode and no Touch ID may be set (owner rule).

## Wi-Fi: why Setup lists no networks, and the fix (Mac, ~10:20-10:45 AM)

From this boot's saved kernel log (no phone command): iOS 17's AppleBCMWLAN dext still has
`AppleBCMWLANChipManagerPCIe4350`; it found the chip (`productID 0x43a3`) and read the Wi-Fi MAC address, then:
```
Failed to open .../com.apple.DriverKit-AppleBCMWLAN.dext/PlatformConfig/iOS/pinotnoir-PlatformConfig.plist: No such file or directory
Failed to open .../com.apple.DriverKit-AppleBCMWLAN.dext/Firmware/C-4350__s-C5/pinotnoir.trx: No such file or directory
wlan0:Invalid FW resource: 'Firmware/C-4350__s-C5/pinotnoir.trx'
driverKitChipBoot@5357:Failed to prepare the ChipImage, iorc[0xe00002bd]
```
The iPad 21H461 dext ships only `Firmware/C-4355__s-C1` and the `figaroa/figarob` board configs (root.dmg, read-only).
Same gap as iOS 16 (WL1 firmware + WL2 board config). New `install17 wifi` (`src/plusra1n/wifi17.py`, pins
`profiles/targets/*-21H461/wifi-files.json`): adds exactly the iOS 16 port's 34 files (33 BCM4350 C2/C5 firmware files
from the phone's own stock 15.8.8 resources, re-verified against stock; the one-key board config from
`resources/rootfs`), root-owned 0644, into the dext folder on disk1s8. Only new files; refuses if any target path
holds a non-pinned file; extracts only absent names; `install17 check` verifies every sha256; `wifi-remove` takes
exactly these away again. Data files only, so the S2 bundle needs no rebuild. WL3 (the 16.1 firmware allowlist edit)
is not applied: `ioimageloader.debug.csr-access=1` is in the storage boot-args, as on 16.7.16 where WL3 was not needed.
Not yet on the phone; the next step is a ramdisk DFU and the owner's typed approval (`INSTALL WIFI FILES`).

## Wi-Fi installed and working (10:19-10:30 AM)

Ramdisk DFU 10:19 AM (battery 100 %, charging), `install17 check` OK, owner-approved `install17 wifi` 10:20 AM: 34
files added, all hashes match; `install17 check` "Wi-Fi files in place (34, hashes match)". NVMe xid 3474 -> 3475
(two reads); baseline 3475 with the owner's OK (`77916fe`). S2 boot again 10:22 AM (same bundle, no rebuild).

- sep-check's first run refused ("/private/var is not the RAM tmpfs"): it connected seconds before the earlyboot
  tmpfs showed in `mount`; a read-only `mount` right after showed `tmpfs on /private/var`. It copied nothing. Re-run:
  STOP-RULE ALARMS none, SEP up 1.0 s after the load, keybag created, lock state 3, xid 3475.
- Kernel log: `FW resource … C-4350__s-C5/pinotnoir.trx`, `TX cap … .txcb`, `Regulatory … .clmb`, `NVRAM …
  P-pinotnoir_M-BLMA_V-u__m-5.3.txt`, board config loaded. `IOFileValidationRequestImageVerify … 'Failed'` x7 (the
  allowlist WL3 patched on 16.1), but the driver goes on (debug boot-arg), loads the image and the chip boots:
  `Firmware Version: wl0: Jul  6 2021 17:44:00 version 7.64.133.15`, IPC V6 (host V7) OK, boot checkpoints up to
  `kBootCheckPointPostDriverAvailable`; `en0` enabled, IPv6 link-local DAD complete.
- **Owner: Setup's Wi-Fi screen now lists networks.** No on-screen keyboard to type a password (next item).

## Keyboard: why the Wi-Fi password field shows no keyboard, and the fix (10:25-10:45 AM)

Owner-approved read-only reads on the 10:22 boot: `kbd` running (launchd spawned it on demand at 07:25:38 PST, no
crash reports); the only HID input service is AppleM68Buttons (usage page 11, telephony), so no hardware keyboard.
Owner-approved read-only copy of `/private/var/db/{diagnostics,uuidtext}` (157 MB, plusra1n-research
`2026-12-11-s2-keyboard/`), opened on the Mac as a logarchive (Info.plist time refs from the timesync boot UUID), 239k
lines. Setup, on focusing the password field:
```
_inputViewsForResponder, useKeyboard 1 (allowsSystemInputView: 1, !inputView (null), responderRequiresKeyboard 1)
[com.apple.UIKit:Warning] Error: LayoutStar keyboardName iPhone-Portrait-QWERTY resulted in (null)
API error: <_UIKBCompatInputView …; frame = (0 0; 0 0)> returned 0 width
```
TextInputUI builds `KBLayouts_%@.dat` from the device family (strings in the 21H461 shared cache: `KBLayouts_iPhone.dat`,
`KBLayouts_iPad.dat`, …). The iPad image has only `KBLayouts_iPad.dat` and `KBLayouts_Dynamic.dat`, so on this iPhone
the keyboard comes out 0x0 (also the cause of the Dec 9 passcode prompt with no keyboard). The 21H461 `KBLayouts_iPad.dat`
(sha `8e51afcd…`) holds 922 `iPhone-*` layouts including `iPhone-Portrait-QWERTY`, in the same format as iOS 16's
`KBLayouts_iPhone.dat` (identical header). New `install17 keyboard` (`src/plusra1n/keyboard17.py`, pin
`profiles/targets/*-21H461/keyboard-files.json`): adds that file as `TextInputUI.framework/KBLayouts_iPhone.dat` on
disk1s8 (uploaded as `.plusra1n-part`, size-checked, renamed only if the target is absent), verified by `install17
check`, removable. Data file only, no rebuild. Not yet on the phone.

## Keyboard installed and working; activation needs internet (10:41-10:50 AM)

Ramdisk DFU 10:41 AM (battery 100 %), `install17 check` OK, owner-approved `install17 keyboard` 10:42 AM:
`KBLayouts_iPhone.dat` on disk1s8, hash matches; check also confirms the 34 Wi-Fi files. NVMe xid 3475 -> 3476 (two
reads); baseline 3476 with the owner's OK (`9b2260c`). S2 boot 10:44 AM (same bundle): sep-check STOP-RULE ALARMS none,
SEP up and AKS negotiated, keybag created, lock state 3, xid 3476 (reading plusra1n-sep's log once hit an SSH
"banner exchange" timeout; the kernel lines cover it).
- **Owner: the on-screen keyboard appears; the Wi-Fi password was typed and the network shows the check mark.**
- Setup then stopped at **"Unable to Activate: This iPhone cannot be activated without an internet connection"**
  (photo kept local: plusra1n-research `2026-12-11-s2-keyboard/03-unable-to-activate.jpg`). Next: read-only checks of
  the Wi-Fi association, address, DNS and reachability, with the owner's OK.

## Activation: why it fails (10:50-11:00 AM, owner-approved read-only reads)

Network is fine: DHCP on 192.168.4.0/22, default route via the router, established HTTPS connections to Apple (17.x)
and others; wifid, mDNSResponder, trustd, mobileactivationd running. Phone logs copied read-only again (plusra1n-research
`2026-12-11-s2-activation/`; the phone's tar warned "No space left on device" packing a few xattrs, so its RAM /var may
be near full). Setup and mobileactivationd, verbatim:
```
Setup: Unable to check baseband status for signs of life: 1 - 45
Setup: _CTServerConnectionCopyPostponementStatus: CommCenter error: 1:45 (Operation not supported)
Setup: Buddy Activate: _checkBasebandStatusBeforeActivation = BBNotAnswering, notReady = 0
mobileactivationd: MA: -[MobileActivationDaemon createTunnel1SessionInfoWithCompletionBlock:]: Session creation requested by Setup
mobileactivationd: MobileEquipmentInfo failed with error <private>
mobileactivationd: No IMEI in CT mobile equipment info dictionary
Setup: Error Domain=com.apple.MobileActivation.ErrorDomain Code=-1 "Failed to copy ingest data."
Setup: Activation: Failed to create session url request … Buddy Activate: Enter state Failure
```
**Activation never reaches Apple:** mobileactivationd cannot build the session request because the cellular modem
(baseband) is not running, so there is no IMEI. The baseband is held on purpose on these boots (devicetree
`P1-hold-baseband`, PMU plan) and iOS 17 has no baseband bring-up for this phone yet (STATUS.md "Cellular / baseband").
Setup's "without an internet connection" text is its generic failure message. (A separate Setup HTTPS task timed out
after 60 s, -1001; not the activation request.)

