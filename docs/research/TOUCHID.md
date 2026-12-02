# Touch ID: "works once or twice, then stops recognizing the finger" — off-device analysis

**Date:** 2026-12-02. Reported by the owner on the 16.x port; analysed without the phone. Inputs: the phone's 15.8.8 and
the iPad 5's 16.7.16 DeviceTrees, both kernels, and the saved ioreg dumps in `docs/diagnostics/`.

## What is healthy
- At boot the stack matches stock 15.8.8: `AppleMesa` `MesaSelfTest = "OK"`, `mesaType = 2` (the 6s Plus's
  2nd-gen sensor), `AppleMesaSEPDriver` and `AppleBiometricServices` active, SEP endpoint `sbio` up, enrollment works.
- The 16.x Touch ID kexts understand every property of the phone's sensor node: `mesaType`, `function-bb_gpio`,
  `function-mesa_pwr` / `function-mesa_pwr1v8`, `time-between-scans`, `scan-timer-reset-time` (same strings in the
  15.8.8 and 16.7.16 `AppleBiometricSensor` / `AppleMesaSEPDriver`).
- "Old-generation Touch ID" is not a cause by itself: the same sensor works reliably on stock 15.8.8.

## What is unusual about this port
1. **Version mix.** Matching runs in the SEP, which boots the phone's own **15.8.8 sepOS** (the only SEP firmware
   the phone accepts; the iPad's 16.x SEP is signed for another board, so it cannot be swapped in). Everything above it
   (kernel driver, `biometrickitd`, BiometricKit) is **iOS 16**. Enrollment and matching talk to the SEP's `sbio` app
   across that version gap.
2. **Sensor power path.** The sensor's two rails are switched through the PMU (`function-mesa_pwr` → D2255 rail 0x0c,
   `function-mesa_pwr1v8` → rail 0x0e). On the port, the phone's D2255 PMU driver code runs transplanted inside the
   iPad's D2365 driver slot (`d2255-bindings.json`). The iPad's own node also has `power-off-delay` (1000 ms); the
   phone's doesn't. At boot iBoot leaves the rails on, so the first power-off/on cycle is the first real test of
   that path.

## Hypotheses
- **H-TID1: the sensor doesn't come back after it's powered down** (idle, screen lock, sleep). It works while still
  powered from boot, then dies until reboot. Fits "once or twice, then stops", especially if it fails after the
  screen has been off.
- **H-TID2: template update across the 15/16 version gap.** After each successful unlock iOS refines the stored
  template. If iOS 16 userland and the 15.8.8 `sbio` disagree on that step, the template could drift or corrupt, so
  later touches stop matching even though the sensor reads fine.
- **H-TID3: normal iOS policy, not a bug.** Touch ID turns off after 5 failed tries, after a restart, and after 48 h
  without the passcode. The lock screen then asks for the passcode.

## The test that separates them (2 minutes, on the phone)
When it stops working:
1. **Does the lock screen still react** to a touch (the "try again" shake / attempt counted)?
   - No reaction at all → the sensor isn't scanning → **H-TID1**.
   - It shakes / says try again → the sensor reads but doesn't match → **H-TID2** (or H-TID3 if it asks for the passcode).
2. **What brings it back?** Reboot only → H-TID1. Deleting and re-adding the fingerprint (works again for 1–2 unlocks,
   then fails) → H-TID2. Entering the passcode → H-TID3.
3. Over SSH, right after it stops: `ioreg -l -w0 -c AppleMesa | grep -E 'mesa-state|MesaSelfTest|Power'`, and the
   syslog (`idevicesyslog | grep -iE 'biometrickit|mesa|sbio|template'`) while touching the sensor.

## Likely fixes, per outcome
- H-TID1: trace `AppleBiometricSensor` power-off/on through the transplanted D2255 `Lump` rail function; the
  candidates are a missing binding in that path or the missing power-off delay. Fixable in the kernel profile.
- H-TID2: find which `sbio` command fails (the syslog above); a userland or kernel shim to skip template updates
  is likely possible, since the SEP firmware itself can't be replaced.
- H-TID3: nothing to fix.

## New symptom (2026-12-02, 16.7.16): the enrolled fingerprint is gone after a restart
After a reboot Touch ID "doesn't even try" (no attempt, as if nothing were enrolled), so enrollment itself does not
persist across our tethered boot. That points away from H-TID1/2 (which assume a template exists) toward:

- **H-TID4: the SEP can't commit the template's anti-replay record.** Biometric templates are SEP-encrypted and kept
  with an anti-replay counter in the xART volume. In the ramdisk we mount xART read-write before starting the SEP; if
  the booted full system doesn't have xART mounted writable, a new enrollment's record isn't saved, and at the next
  boot the SEP discards the template. Telling check: **does the passcode survive the same restart?** (It did on 16.1.)
  If the passcode survives but the fingerprint doesn't, the template store specifically is not persisting.

On the booted system (read-only):
```sh
/sbin/mount | grep -iE 'xart|disk1s[0-9]'          # is xART mounted, and read-write?
ls -la /private/xarts 2>&1 | head                   # anti-replay store present?
find /private/var -maxdepth 6 -iname '*iometric*' 2>/dev/null | head   # where enrollment data lives
```
Then enroll a finger, check the same paths for new/changed files, reboot, and compare.

## ROOT CAUSE FOUND (2026-12-02, on device, 16.7.16): the fingerprint is never saved
Passcode survives restarts; fingerprints don't. Enrolling works (the template lives in the SEP's memory), but saving it
to disk fails, so a restart loses it. Live syslog during an enrollment:
```
AppleSEPGenericTransfer::transactToIOMD: -> 22
AppleMesaSEPDriver performSpecificCommandGated -> err:0x16
biometrickitd(libBKDM1): performGetCatacombStateCommand: -> 22
biometrickitd: readCatacombState -> 22
biometrickitd: saveTemplateListAfterTemplateUpdate -> 22
```
After it, biometrickitd's prefs report `enrolledTemplatesCount 0`; no template file appears on Data. (xART is mounted
read-write and the keybag saves fine, so H-TID4 is ruled out.)

Why: iOS 16 userland/kernel talk the iOS 16 "catacomb" (template store) protocol; the SEP runs the phone's 15.8.8 sepOS.
`AppleSEPGenericTransfer.transactToIOMD` is the same code in both kernels (only registers/strings differ), so the 22
is the SEP's answer. `AppleMesaSEPDriver` (both CFBundleVersion 100.99) knows different catacomb commands: 16.7.16 adds
`cmd_confirm_save_catacomb_in_v1_t` and drops `cmd_catacomb_for_dsid_in_v1_t`; both have prepare/complete save v1/v2.
So the iOS 16 save flow starts with a catacomb-state request (and ends with a confirm step) the 15.8.8 SEP rejects.

Fix direction (the SEP firmware is personalised/encrypted, so the AP side must adapt): make biometrickitd's save path
use only what 15.8.8 supports. First target: `readCatacombState` / `performGetCatacombStateCommand` in libBKDM1
(dyld shared cache) — find whether the save can proceed without it (prepare/complete v1|v2 exist on both), and whether
the confirm step can be skipped. Alternative: the 15.8.8 AppleMesaSEPDriver in the 16 kernel (userland 16 would still
send 16-only commands, so the userland patch is likely needed anyway).

## Narrowed further (same evening, on device + static)
Restarting biometrickitd with the log running shows the whole startup:
`loadCatacomb → readCatacombState → GetCatacombState (60) → GT command 0x6b → SEP replies request=0xff` (rejected),
then `NoCatacomb (49) → GT 0x2d → accepted`, then `GetCatacombState → 0x6b → 0xff` again. During an enrollment the
save's `PrepareSaveCatacomb (61) → GT 0x6c → 0xff` as well. So the 15.8.8 SEP rejects the **template-store command
group** (0x6b, 0x6c, …) in every state, while other GT commands (0x2d, 0x63, 0x39, 0x2b, 0x21 with 3214 bytes) work.

Ruled out:
- xART/keybag persistence (passcode persists; keybag saves).
- Userland differences on this path: libBKDM1/BiometricSupport 15.8.8 vs 16.7.16 send the same command (60), same
  buffer formula ((users+1)*8 = 168 bytes), and both have the same save methods (state, prepare, complete, confirm).
- The iOS-side command table (123 names, identical order in both kernels' AppleMesaSEPDriver).
- `AppleSEPGenericTransfer.transactToIOMD`/`transact` (same logic; 22 = kIOReturnBadArgument mapped from the SEP's
  0xff reply via gt_common.c:312).
- No table or offset difference found for the chip command numbers in AppleMesaSEPDriver (the +0x2f/+0x2e adds are
  IOReturn codes).

Still open — candidates for why the 15.8.8 SEP answers 0xff only to the store commands:
1. The **GT message header** changed between versions (AppleSEPGenericTransfer's incoming-message flags test moved
   from `& 0xfc` (15.8.8) to `& 0xfc00` (16.7.16)); if store commands carry a field the 15 SEP reads differently, it
   would see an unknown command. Next: diff `sendRawMessage` header packing in both GT kexts.
2. A SEP precondition the iOS 16 flow doesn't meet (protocol version negotiated by `GetCmdProtocolVersion (1)` at
   startup, or a per-user session); next: compare what iOS 15 sends for command 1 and its reply.
3. Fallback that sidesteps the protocol: transplant the phone's 15.8.8 AppleSEPGenericTransfer (+AppleMesaSEPDriver;
   the 15 Mesa driver fits the 16 slot: text 0x1cf8c ≤ 0x1d3ac) so the whole SEP-facing path is 15.8.8.

Artifacts (outside the repo): both kernels' disassembly of AppleSEPGenericTransfer/AppleMesaSEPDriver, libBKDM1 and
BiometricSupport from both shared caches, and the syslog excerpts, in ~/Developer/plusra1n-research/touchid/.
