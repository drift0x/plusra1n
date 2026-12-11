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
