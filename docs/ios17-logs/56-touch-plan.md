# iOS 17 touch plan for N66 (EXPERIMENTAL)

Status: plan only. Nothing here has run on the phone. Written 2026-12-09 for docs/ios17-logs/.
Target: iPhone 6s Plus N66AP (A9), iOS 17.7.11 (21H461), tethered storage boot with the re-hosted iPad T8010 kernel.
This version is the reviewed one. Section "Review changes" at the end lists what changed from the draft and why.

## Answer: is it productive to start planning touch now?

Yes. The kernel side is small and RAM-only: one personality added to the prelink XML, no code bytes. Most of the risk
can be cleared offline (Stage 0) while the display work goes on. Two limits:
- Touch boots must not change display at the same time. Display work is still moving: `kernel_display_17.py` already has
  a `d5d` variant (NOSETMAX + MAXSRC) beyond the booted `d5c`. Touch has to sit on top of whichever display variant last
  booted cleanly.
- Real touch needs owner approvals: a PMU rail, a shared display-PMU LDO, a touch-controller firmware load (coprocessor
  bring-up), and almost certainly a backboardd patch on disk1s8. This plan stops before each one and asks.

## What we know (evidence; "inferred" = not proven)

### Why touch is missing
1. The iOS 17 kernel has the driver code but no N66 personality. Verified in d5c
   (`k56/kernel.raw`, sha256 `f8663e0f29cb46ae298f8464c58d9503bce5521495a46771154eda8b2d35881e`):
   - Only `com.apple.driver.AppleMultitouchSPI` 7150.1 (code, `IOKitPersonalities = {}`) and
     `com.apple.driver.AppleMultitouchDriver` 7150.1 (HID services).
   - `com.apple.driver.AppleMultitouchSPIC1F15` (the NT4 slot on iOS 16) is absent. In the 16.7 iPad kernel
     (`20H392/kernel-inputs/ipad_target`) it carried `AppleMultitouchSPI - C1,J72` (`multi-touch,j72`, `C1F15,1`).
   - **New:** on iOS 17 the iPad 6 (J71b/J72b) touch moved to `com.apple.driver.AppleHIDTransportSPI` 7141.1
     (`AppleHIDTransportDeviceSPI`, IONameMatch `hid-transport,k1` / `hid-transport,spi`), which the 16.7 iPad kernel does
     not have. The 21H461 `J72b.mtprops` holds `K1F19,4` (a `Constructed Firmware` data blob, not the C1 two-image list).
     So AppleMultitouchN1SPI 7150.1 ships in the 17 kernel but no personality in it uses it (inferred: it is kept as a
     library for AppleTopCaseDriverV2). Its N1SPI path is unexercised on iOS 17 anywhere. Treat "same driver as iOS 16" as
     string-level evidence only (below), not as tested behaviour.
2. The node exists and has no driver. Live boot56 registry line 2395ff: `multi-touch@0`, class `AppleARMSPIDevice`, no
   child, `Stats` all zero (`xfer_hist_count=0`, `intrTimeouts=0`, `pollTimeouts=0`).
3. The TOUCH hold changes nothing for touch. `AppleSPUControl` (com.apple.driver.AppleSPU) has
   `IOProviderClass AppleARMIODevice` and IONameMatch `['mtouch-hold','opal']` (verified); the node is an
   `AppleARMSPIDevice`. REHOST.md (B7/B8 safety study, about line 2833) and the `kernel_display_17.py` docstring
   record the same. Live IOKitDiagnostics: `AppleSPU=0`, `AppleSPUControl=0` (verified). Keep the hold.
   `mtouch-hold` occurs once in the d5c prelink XML and the string `multi-touch` occurs zero times (verified).

### The driver
- AppleMultitouchSPI string sets: 457 unique strings in both the 17 (7150.1) and 16.7 iPad (6140.3) kexts, empty diff
  (`wf58/k17side/spi17.txt` vs `spi16_ipad.txt`, re-checked). No `flash`/`erase`/`program`/`nvm`/`otp` strings (re-checked).
- AMSPI segment digests in d5c (re-checked): `__TEXT` 0xfffffff0054f61c0 `e303500f6c27…`, `__TEXT_EXEC`
  0xfffffff006058000 `512cc1060890…`, `__DATA_CONST` 0xfffffff006e27740 `ae899ad92d21…`.
- Strings present in d5c (re-checked): `SurrenderPowerControl`, `PowerOnly`, `**LYING**`, `detected HBPP`,
  `Could not detect HBPP`, `PowerOnly flag is enabled`, `Bootload attempt`, `Couldn't bootload device after`,
  `successfully bootloaded`, `Killing device`, `HID Bootloadable`, `mt-merge-personality`, `Constructed Firmware`.

### The donor personality (re-checked)
`20H392/kernel-inputs/iphone7_bootstrap/kernel.research.raw`, codeless `com.apple.driver.AppleMultitouchSPIN66` 5100.27.
`AppleMultitouchSPI - C1,N66`: IONameMatch `['multi-touch,n66']`, `mt-merge-personality C1F5C,1`; `C1,N66,2`:
`['multi-touch,n66,2']`, `C1F5C,2`. Both: IOClass `AppleMultitouchN1SPI`, IOProviderClass `AppleARMSPIDevice`,
CFBundleIdentifier `com.apple.driver.AppleMultitouchSPI`, `IOCFPlugInTypes {0516B563-…: AppleMultitouchSPI.kext/PlugIns/MultitouchHID.plugin}`,
`fw-execute-addr` 0x10003400, `cal-dl-addr` 0x10009000, `prox-cal-addr` 0x10009600, `fll-mval` 6099, `fll-mval-addr`
0x10003060, `clk32-clock-enable-addr` 0x10003518 / `-val` 1, `ref-clk-div-val` 2, `reset-deassert-delay` 15,
`inter-packet-delay-us` 125, `touch-size-id` 2, `parser-type` 1, `Z2Compliant`, `ForceSupported`, `HIDServiceSupport`,
pressure keys 0/400/600. No `Placement`, `PowerOnly`, `SurrenderPowerControl`.
Canonical-JSON sha256 (sorted keys, data as hex) of `C1,N66`: `f108be72915908600f6d80ffa99447b4edc920322554e6fe5ac2222df983ae00`.
The donor XML uses `ID`/`IDREF` into the donor's own ID space (e.g. `parser-type <integer IDREF="9"/>`), so the raw
fragment cannot be pasted: resolve every IDREF and write plain values.
- The plugin the personality names exists on 21H461: `/System/Library/Extensions/AppleMultitouchSPI.kext/PlugIns/MultitouchHID.plugin`
  (Info.plist 7150.1, CFPlugInTypes `0516B563-B15B-11DA-96EB-0014519758EF`; the executable is in the shared cache, inferred).

### iOS 16 precedent (re-checked)
`docs/diagnostics/fullboot-16.1-first-run/ioreg-full.txt`: AppleMultitouchN1SPI at line 4476 under `multi-touch@0`;
`IOPersonalityPublisher = com.apple.driver.AppleMultitouchSPIN66` (4480), `mt-merge-personality = C1F5C,1` (4492),
`Critical Errors = 131072` (4496), `IONameMatched = multi-touch,n66` (4499), `ResetCount = 0` (4514),
`Constructed Firmware Version = 0x0670.mihu` (4543), plus `HID Bootloadable = Yes`, `PowerControlSupported = Yes`,
`PreconstructedBootloadPacketType = Z2`, `ResetInterval = 432000`.
- There is **no kernel HID child** under AppleMultitouchN1SPI on 16.1. The N1SPI object itself is the IOHIDService,
  through the MultitouchHID plugin: `syslog-backboardd-25s.txt` line 275,
  `match IOHIDService name:AppleMultitouchN1SPI … primaryUsagePage:0x0`. In `ioreg-full-hello.txt` its only child is
  `AppleMultitouchSPIUserClient` (line 4774). Touch checks on 17 must read the backboardd/HID log, not look for an ioreg child.
- `Critical Errors = 131072` (0x20000) on a working 16.1 boot: not zero, probably a bit mask (inferred). Stop on a change
  from the first reading in a boot, not on any non-zero value.
- 16.1 touch worked only with the backboardd proximity patch (`src/plusra1n/system_patches.py`, 20B82 and 20H392 entries;
  docs/STATUS.md line 50).

### How firmware reaches the controller
- `/usr/libexec/mtmergeprops` 21H461 (sha256 `32b76f74faf865897067c2a327523b6d99328681cc49117c77248b119033235f`,
  re-checked). Strings: `mtprops`, `dycal`, `/usr/share/firmware/multitouch/`,
  `/var/mobile/Library/Application Support/Multitouch/`, `mt-merge-personality`, `HID Bootloadable`, `IOPropertyMatch`,
  `Successfully merged properties. Exiting.`, `Driver did not appear after %d seconds. Exiting.` Imports
  `IOServiceAddMatchingNotification`, `IOServiceOpen`, `IOConnectSetCFProperties`, `IOConnectCallStructMethod`.
  Inferred: it matches the driver on `HID Bootloadable = true`, opens AppleMultitouchSPIUserClient and sets the merged dict.
- **Wait time verified: 60 s.** `dispatch_time(0, 0xdf8475800 ns)` at 0x100003578..0x100003588.
- Entitlements (re-checked): `com.apple.hid.multitouch.user-access`, `com.apple.security.iokit-user-client-class`
  [`AppleHIDTransportBootloaderUserClient`, `AppleMultitouchSPIUserClient`].
- Launch job (re-checked in `/System/Library/xpc/launchd.plist` and LaunchDaemons): `com.apple.mtmergeprops`, RunAtLoad,
  KeepAlive `SuccessfulExit = false`.
- 21H461 `/usr/share/firmware/multitouch/` holds only `J71b.mtprops` and `J72b.mtprops` (re-checked). No N66 file.
- N66.mtprops: `~/Plusra1n/work/targets/n66ap-20H392/rootfs-source/tree/usr/share/firmware/multitouch/N66.mtprops`,
  244424 bytes, sha256 `25ae6f50b174ecfe07eecc688c492859d68f80efc800f99ca92d191af7e9610f` (re-checked). Keys `C1F5C,1`,
  `C1F5C,2`, each with `Constructed Firmware` (array of 2 data: 65376 and 18572 bytes), `Constructed Firmware Version`
  `0x0670.mihu`, `PreconstructedBootloadPacketType` `Z2`, `Calibration Config` (array of 5), `ResetInterval` 432000.
- The firmware goes into controller RAM on every power-up (volatile, inferred from the strings). It is a coprocessor
  bring-up, not an updater.
- Calibration (`multi-touch-calibration`, `prox-calibration`, `orb-*`) is already on the live node from iBoot (key names
  seen at boot56 line 2395ff; values are device data and are not copied anywhere). We never write syscfg.
- `/private/var` is a 512 MB tmpfs: `tools/ios17-boot/plusra1n-earlyboot.c` lines 240-247 (`mount_tmpfs -s 512m`,
  then `copy_tree` of the system volume's skeleton).

### backboardd (re-checked)
21H461 `/usr/libexec/backboardd` sha256 `6e362a46a2b46eb2741ecc6fcb50ffecb2fbc299641159045475361e62b34634`: file 0x59770 =
`0xb40007a0` (cbz), 0x59780 = `0x54000721` (b.ne), the same two words the 20H392 patch NOPs at 0x47178/0x47188. The string
`ignoring discrete prox service` is present (offset 886381).

### Power facts
- Live node (boot56): `function-power_ldo = 4d000000 4c756d70 19020000` (phandle 0x4d 'pmuL', rail 0x19, options 2);
  `function-power_ana = 4e000000 454c7064 02030000` (Chestnut 'dpLE', LDO2, options 3); `function-reset` GPIO 0x4b;
  `function-enable_cs` GPIO 0x2c; `function-clock_enable` 'TCLK' 8, 100, 0x8000; interrupt 0x8e on parent 0x1e;
  `poweroff-at-shutdown` present. All re-checked.
- D2255 rail table in d5c at 0xfffffff00599ebce + 0x19*12 = `000000000000000019030100` (register 0x319, mask 0x01; the
  0x18 and 0x1a entries are 0x318 and 0x31a, so the indexing is right). Re-checked.
- Only AMSPI's `__TEXT` names `function-power_ldo`, `function-power_ana` and `function-clock_enable` (re-checked with
  `kernel_pcie_17.class_name_owners`).
- From REHOST.md and the researchers (not re-derived here): Chestnut setLDO RMW of register 0x05 (LDO2 = bit 0x10; with a
  zero refcount also bits 0x03 and 4<<[+0x98]); creating the D2255 rail function clears 0x319 bit 0 even with
  SurrenderPowerControl (REHOST.md line 2818); N1SPI finishStarting 0x6064b6c calls setPowerEnabled(1,0) at start and may
  power-cycle after a failed bootload (REHOST.md line 2836); `**LYING**` path at callPowerFunction 0x6064da4.
- Passive boot56 baseline (AppleARMPMUCharger): Temperature 2730, Voltage 3709, InstantAmperage -223 mA, IsCharging No,
  **CurrentCapacity 24 %**. Storage boots do not charge (progress log, next steps 0).

### Decisions
1. **One personality: `AppleMultitouchSPI - C1,N66`.** The phone dtb holds one string `multi-touch,n66,2` (offset
   0xf6a0), but the live node (boot56) and 16.1 both hold `multi-touch,n66` NUL `2` (re-checked). 16.1 matched
   `multi-touch,n66`. `,2` would match nothing. Why iBoot rewrites it is unknown; stable on two boots (inferred).
2. **Insert into AMSPI's own empty `IOKitPersonalities`.** Same prelink format as 16 (top keys `_PrelinkInfoDictionary`,
   `_PrelinkLinkKASLROffsets`, `_PrelinkKCID` in both). Personality edits in this XML do take effect on 17 (the NOCOMP key was
   published on boot 55). Adding a whole personality to a kext that had none has not been tried on 17 (low risk, inferred).
3. **fw-execute-addr** is 0x10003400 in the donor. Copied verbatim.
4. **Firmware route:** run mtmergeprops by hand over SSH (RAM file) as the main route; `t4f` as fallback; disk install last.
   `launchctl kickstart` is **not** usable (see Review changes).
5. **Keep the PowerOnly step** if 0b proves `PowerOnly` is read from the personality.

## Kernel change (exact, RAM-only)

Only the `__PRELINK_INFO` XML changes. No code bytes. Kernel file size unchanged.

1. **Build in the project pipeline, not from the scratch file.** Add a touch option (for example `--touch t1|t2|t3|t4|t4f`)
   applied after `apply_display_17`, in a new `kernel_touch_17.py`. Its input gate pins the sha256 of the display-stage
   output of the display variant that last booted cleanly (today `d5c`). Cross-check once that the pipeline's d5c output
   equals the booted `f8663e0f…881e`. The decoded boot-56 kernel is only a cross-check. If display moves
   to `d5d` or later, re-pin and re-run every gate. Never change a display variant and a touch variant in the same boot.
2. Helper `add_personality(kernel, kc, bundle, name, xml, value)`, styled like `add_personality_key`: in the AMSPI entry
   (`kernel_pmu.entry_range`) require exactly one `<key>IOKitPersonalities</key><dict></dict>` (or `<dict/>`); insert one
   `<key>…</key><dict>…</dict>`. Write integers as `<integer size="64">0x…</integer>`, no `ID`/`IDREF`. Grow into the zero
   padding: 149,055 bytes free in d5c (re-checked; recompute on the real base, which may be smaller after d5d's MAXSRC).
3. Donor: `KC(iphone7_bootstrap).kexts['com.apple.driver.AppleMultitouchSPIN66']['IOKitPersonalities']['AppleMultitouchSPI - C1,N66']`.
   Pin the donor file sha256 and the canonical dict sha256 `f108be72…ae00`. Require CFBundleIdentifier, IOClass and
   IOProviderClass as above. Never add `Placement`.
4. Variants (explicit replace/add maps: `kernel_personality.with_overrides` only adds keys and only bool/int/str, re-checked):

| Variant | Change to the donor dict | Hardware activity expected |
|---|---|---|
| `t1` dry | IONameMatch -> `['multi-touch,n66-dry']` | none |
| `t2` surrender | + `SurrenderPowerControl = true` | 0x319 bit 0 cleared once, GPIO 0x4b/0x2c, TCLK, SPI probe of a probably unpowered chip |
| `t3` power only | + `PowerOnly = true` | rail 0x19 on, Chestnut LDO2 on, HBPP probe of a powered chip, no firmware |
| `t4` full | donor verbatim | t3 + bootload once firmware is merged |
| `t4f` fallback | donor + `C1F5C,1` keys from N66.mtprops | as t4. Needs array-of-data support in the writer; about 112 KB |

5. Gates before the edit: input sha256 = pinned display output; AMSPI `IOKitPersonalities` empty; AMSPI segment digests
   equal the pinned three; SurrenderPowerControl xrefs at 0x605c524/0x60646f0/0x6064728 unchanged; `mtouch-hold` exactly
   once; no personality names `multi-touch,n66*`; AMSPI still the only owner of `function-power_ldo`/`-power_ana`/`-clock_enable`.
6. Gates after the edit: bytes outside `__PRELINK_INFO` identical; plist differs only in AMSPI.IOKitPersonalities, equal
   to the pinned dict plus the variant map; prelink entry count unchanged; no new ID/IDREF; fits the segment; `kc.plist` and
   ElementTree both parse. **Name scan against every name IOKit compares for this node:** compatible entries
   `multi-touch,n66` and `2`, plus `name` and `device_type` `multi-touch` (inferred from IODTCompareNubName). t1 matches
   nothing; t2-t4 match only AMSPI `C1,N66`, and only through `multi-touch,n66`; `multi-touch` and `2` match nothing;
   `mtouch-hold` matches only AppleSPUControl. The build refuses its own output as input.
7. Profile (a new `touch-17.json`, so `display-rehost.json` stays as it is for display boots):
   - for touch builds, drop AMSPI from `personality_free` (it now has a personality, started by itself);
   - keep `name_match['multi-touch'] = []` (unchanged: the new personality does not name `multi-touch`); add
     `name_match['multi-touch,n66'] = [[AMSPI, 'AppleMultitouchSPI - C1,N66']]` and `name_match['multi-touch,n66,2'] = []`
     (dry variant: both `[]`, plus `multi-touch,n66-dry`);
   - `power_consumers`: add `function-power_ldo: [AMSPI]` and `function-clock_enable: [AMSPI]` (both verified), and update the
     note: the check now covers D2255 and PMGR consumers, not only Chestnut's;
   - keep the devicetree pin `function-power_ana = 4e000000454c706402030000` (or the mitigation value, below).
8. Tests without a kernelcache: refuse non-empty IOKitPersonalities, a duplicate personality name, a wrong
   CFBundleIdentifier/IOClass/IOProviderClass, any `Placement`; round-trip int (size 64), bool, string, nested dict, array and
   data through `kc.plist`; dry name matches nothing. Kernel tests (skipped when absent): each variant builds from the pinned
   base and passes all gates.

## Firmware and userland

- Firmware source: the phone's own stock N66.mtprops (sha256 `25ae6f50…610f`). Nothing from any other device.
- **Main route (RAM-only, owner approval, no disk write):** after a t4 boot, confirm read-only (`mount`) that
  `/private/var` is the tmpfs; if Data were mounted there, stop. Then copy N66.mtprops over SSH into
  `/private/var/mobile/Library/Application Support/Multitouch/` and **run `/usr/libexec/mtmergeprops` by hand** from the SSH
  root shell. It is Apple's signed binary with its own entitlements; it waits up to 60 s for the driver, merges, exits.
  Do not use `launchctl kickstart`: there is no `/bin/launchctl` in the 21H461 root, and on these boots it returned
  "Reentrancy avoided" (progress log lines 73, 104). Running it by hand starts the firmware load at once: that is the
  coprocessor approval.
- Works only if the driver is still waiting (HID Bootloadable, not terminated) when the merge arrives. Stage 0b answers.
  Also answer in 0f: what boot-time mtmergeprops does when it finds the driver but no `C1F5C,1` dict (merge nothing and
  exit 0?), and what it does with `*.dycal` files.
- Fallbacks, each the owner's choice: `t4f` (firmware in the personality; unproven that the driver bootloads from its own
  property rather than on a set-properties call); or N66.mtprops on disk1s8 at `/usr/share/firmware/multitouch/` (plain
  data file, no trust cache entry; typed "yes, write"; installed from the iOS 16 SSH ramdisk by the install17 flow).
- backboardd: expect the 16.1 proximity abort. Fix = a `'21H461'` entry in `system_patches.PATCHES_BY_BUILD` (same
  `backboardd-proximity` shape: path `usr/libexec/backboardd`, original sha256 `6e362a46…4634`, edits 0x59770
  `0xb40007a0`->NOP and 0x59780 `0x54000721`->NOP), ad hoc re-sign with the original identifier and entitlements, keep
  `backboardd.plusra1n-orig` and the `restore` path, add the cdhash to `profiles/targets/n66ap-21H461/trustcache-extra.json`
  so `boot ios17` accepts the bundle. A disk1s8 write: typed "yes, write" only. Do not restart backboardd on a running
  boot (progress log: killed daemons can hang in the kernel); install from the ramdisk, then boot.
  Before that, 0f checks whether MultitouchHID publishes 0xFF00/8 only when prox calibration is present (a possible
  RAM-only way out, unverified).
- Firmware updaters stay blocked. No step runs an updater.

## Power and safety

- Every stage is a RAM-only kernel (and, only if mitigation (a) is chosen, a RAM-only devicetree). Each boot ends with a
  forced restart. **Ask before every DFU.** With the standard full sequence each stage is usually two DFUs: iOS 16 SSH
  ramdisk for `install17 check`, then `boot ios17`. Name both when asking.
- Full sequence every time (progress log section 6): sync verify, tests, expected hashes, plan before boot,
  `install17 check`, build + trust-cache check, USB timeline.
- Nothing on disk1s8 without a typed "yes, write". Never Data, xART, Preboot. No identity changes. Firmware updaters blocked.
- Keep every D2255, charger, gauge and P1 hold exactly as in the base. One variable per boot.
- **Battery:** storage boots do not charge, and boot56 read CurrentCapacity 24 %. Before each stage, charge in stock iOS
  15.8.8. Do not start a touch stage below about 50 %; stop at once under about 20 % (thresholds inferred, the owner sets them).
- Read heat and current only from passive `ioreg` properties of AppleARMPMUCharger. Never HID copyEvent on charger sensors
  (writes register 0x11; REHOST.md lines 1595, 1652).
- Use only the project's patched `ioreg` (`ramdisk-extra.json` id `ioreg`): the unpatched SSH-payload ioreg opened
  CoreAnalyticsHub and panicked the phone. If `ps -A` hangs (seen on earlier boots), use `ps -p <pid>`.
- Chestnut mitigation, decided offline before t3 (owner picks):
  - a) RAM-only devicetree change of the multi-touch `function-power_ana` options `03` -> `00`
    (`4e000000454c706402030000` -> `4e000000454c706402000000`). `devicetree-patches.json` has only append-compatible,
    replace-string-entry, rename-node and add-property kinds today (re-checked), so this needs a new equal-length
    replace-bytes kind. Risk: LDO2 may need the shared bits; then touch stays unpowered (safe failure, inferred). The meaning of
    the option bits has to come from the Chestnut LDOEnable code (0d) first.
  - b) Learn register 0x05 and [+0x98] first (inferred: [+0x98] from `sage-ldo` = 0, giving bit 0x04).
- Read-only check script (between stages and every 2 minutes during one): patched `ioreg -l -w0 -r -n multi-touch@0`,
  `-r -c AppleSamsungSPIController`, `-r -c AppleARMPMUCharger`, `-r -c AppleD2255PMU`; `ps -p` of backboardd, SpringBoard,
  mtmergeprops and kernel_task; log via the method that worked on boot 54 (narrow `log stream`, or a logarchive pulled
  read-only and parsed on the Mac) for AppleMultitouch, backboardd and mtmergeprops. `spindump` only on a stop signal.
- **Screen baseline:** on these boots the display goes dark after a Home press and one press does not wake it (progress log).
  Record the screen state of the base kernel at the same time points with the same button use, and compare to that. Do not
  press Home during a stage unless the stage says so.
- Common stop signals (force restart at once): a panic; spi2 `intrTimeouts`/`pollTimeouts` rising; kernel_task CPU above
  baseline for more than a minute; a log flood; Temperature up more than 1 C per minute or warm to the touch; InstantAmperage
  more than about 50 mA from baseline (inferred); battery below the floor; any `_setLDO` index other than 0x19; a screen or
  backlight change against the recorded baseline; `*** Killing device`; repeated `Bootload attempt %d of %d failed`;
  `Critical Errors` changing from its first reading in the boot; `ResetCount` climbing.

## Staged test plan

### Stage 0: offline (no phone, no approval needed)
- 0a. Build t1-t4 in the pipeline on the pinned base; run all gates and tests.
- 0b. Walk the N1SPI start path in the base: getPowerFunctions 0x605c440.., Z2 start 0x60646d0.., finishStarting
  0x6064b6c, callPowerFunction 0x6064da4, the bootload timer. Answer: are interrupts enabled before HBPP detection? Exact
  power order and delays? Does `PowerOnly` (copyProperty 0x6058744 -> [+0x9f8]) come from the personality and stop both
  bootload and power-off? How many bootload retries and power cycles before `Couldn't bootload device after %u tries`? Does
  the driver publish `HID Bootloadable` and wait for the merge, and how long? Does it bootload from its own
  `Constructed Firmware` property? What does SurrenderPowerControl leave on (GPIO, TCLK, SPI) with the rail off?
- 0c. ApplePMGR `TCLK` path (0xfffffff005aae980..0x5aaecd0) for args (8, 100, 0x8000) vs the 16.1 NT4 chain. NO-GO for Stage 2
  if it writes outside the A9 clock block or differs from 16.1.
- 0d. Chestnut setLDO disable path: counter already 0 (underflow?), bit 0x10 already set by iBoot; meaning of the option
  bits; design the `03 -> 00` patch kind if (a) is wanted.
- 0e. Re-verify the D2255 rail table and the rail-function init (0x6b83e44) in the kernel actually built.
- 0f. Shared cache: MultitouchHID 0xFF00/8 condition; MultitouchSupport 7150.1 support for family 92 / C1F5C (no 17 device
  uses this family, inferred); the backboardd main-screen-digitizer criteria; mtmergeprops no-match and `dycal` behaviour.
Stop: any gate fails; 0c finds a different PMGR register; 0b finds a level-triggered IRQ enabled before power.

### Stage 1: `t1` dry name
Changes: personality present, matches nothing. Expect no new hardware activity.
Pass: same as the base: `multi-touch@0` no child, SPI counts 0, no AppleMultitouch log lines, screen as recorded.
Limit: this proves "no harm", not that the personality was registered (the IOCatalogue is not visible from SSH).
Owner approvals: the DFUs.

### Stage 2: `t2` SurrenderPowerControl
Expected: AMSPI's N1SPI attaches (`IONameMatched = multi-touch,n66`); `**LYING** about setting power state` and
`Could not detect HBPP. Returning false from finishStarting()`; spi2 counts rise a little, then flat; no Chestnut write.
Stop: common signals; any Chestnut activity; any rail other than 0x19.
Owner approvals (flag all): the DFUs; the D2255 register 0x319 write (rail 0x19 off direction, extra-care PMU); the first
iOS 17 GPIO reset/CS toggles, TCLK enable and SPI traffic to the touch controller. That SPI probe is the first contact with
the coprocessor, so it needs the owner's coprocessor go-ahead too. Driving reset/CS/SPI into a chip whose rail is off can
back-power it through its IO pins (low risk, inferred).

### Stage 3: `t3` PowerOnly
Only after 0b confirms PowerOnly and 0c/0d pass. Uses the Chestnut mitigation if (a) was chosen.
Expected: rail 0x19 on, Chestnut 0x05 bit 0x10 on, reset released, `detected HBPP. driver will be kept alive`,
`not bootloading device.. PowerOnly flag is enabled`, ResetCount 0, small steady current step, screen as recorded.
Stop: common signals; screen dark (Chestnut shared bits); repeated power cycles.
Owner approvals: the DFUs; turning ON D2255 rail 0x19 and Chestnut LDO2 (shared with the panel); the mitigation choice;
the HBPP probe of the powered touch controller (coprocessor contact, no firmware).

### Stage 4: `t4` firmware load
Changes: full personality. After boot: tmpfs check, RAM copy of N66.mtprops, run `/usr/libexec/mtmergeprops` by hand (or
`t4f`, or the disk install, as the owner chooses).
Expected: `Successfully merged properties`, `successfully bootloaded device`, `Constructed Firmware Version = 0x0670.mihu`,
ResetCount 0; in the backboardd/HID log a `match IOHIDService name:AppleMultitouchN1SPI` line like 16.1 line 275, then
either the digitizer acquired or the proximity abort; check whether backboardd's PID changes.
Stop: common signals; `Couldn't bootload device after %u tries`; backboardd restart loop; dark screen.
Owner approvals: the DFUs; the touch-controller firmware load (coprocessor bring-up); the SSH copy into RAM and the manual
mtmergeprops run, or a typed "yes, write" for the disk install.

### Stage 5: backboardd and taps
Only if Stage 4 shows the proximity abort. Install the 21H461 backboardd patch from the iOS 16 SSH ramdisk.
Expected: backboardd stays up. The owner taps the lock screen. Confirm in the log (touch events reach backboardd), not
only by eye, since the screen may be dark. Then orientation/scale and 3D Touch (`ForceSupported`, orb-* calibration).
Owner approvals: typed "yes, write" for backboardd and its trust-cache entry; the DFUs.

## Open questions
1. With no firmware, does N1SPI 7150.1 wait for mtmergeprops, or retry, reset and terminate? How long? (0b)
2. Does personality `PowerOnly` stop both bootload and power-off? (0b)
3. Interrupts before HBPP detection; is GPIO 0x8e level-triggered? (0b)
4. Same A9 TCLK register as 16.1? (0c)
5. Chestnut register 0x05 at boot, [+0x98], LDO2 state from iBoot, disable with counter 0, meaning of option bits? (0d)
6. Is rail 0x19 already on from iBoot (if yes, t2 turns touch off)? Is the rail function created only by touch?
7. Does iBoot always give `multi-touch,n66` + `2`? Seen on 16.1 and boot56; inferred stable.
8. MultitouchHID 0xFF00/8 condition (0f).
9. Is `IOPersonalityPublisher = com.apple.driver.AppleMultitouchSPI` (not SPIN66) harmless in userland? Inferred yes.
10. Which AppleSPU class owns start routine 0x5db30b4? Inferred AOP-only, never on A9.
11. Does 17 MultitouchSupport/MultitouchHID still handle family 92 (C1F5C) touch, force and proximity? No 17 device uses it
    (inferred from the iPad 6 move to AppleHIDTransportSPI). Untested.
12. Does a new personality in a kext that had none get registered at boot on 17? Inferred yes (same format, NOCOMP worked).

## Review changes (from the draft)
1. Firmware route: `launchctl kickstart -k system/com.apple.mtmergeprops` replaced by running `/usr/libexec/mtmergeprops`
   by hand. No `/bin/launchctl` in the 21H461 root, and kickstart was refused on these boots.
2. Added: the iOS 17 iPad touch moved to AppleHIDTransportSPI (K1F19); N1SPI is unexercised on 17. "The driver that
   already works" is now string-level evidence only.
3. Fixed profile step: `name_match['multi-touch']` stays `[]`; add `multi-touch,n66` / `multi-touch,n66,2` entries. The name
   scan now includes `name`/`device_type` `multi-touch`.
4. Base: built in the pipeline as an option after the display stage, pinned to the last clean display variant (d5d now
   exists); the scratch d5c file is only a cross-check.
5. Stage 4: no kernel HID child on 16.1; check the backboardd log (16.1 line 275) instead of ioreg DeviceUsagePairs.
6. `Critical Errors` was 131072 on working 16.1; stop on change, not on non-zero.
7. Battery: 24 % on boot56 and no charging on storage boots; charge floor added.
8. Screen-state baseline defined (dark after Home press on these boots).
9. Stages 2 and 3 now flag touch-controller SPI/HBPP contact as coprocessor contact needing the owner's go-ahead;
   back-powering note.
10. Two DFUs per stage named; full boot sequence added; patched ioreg only; `ps -p` fallback.
11. Writer: resolve donor IDREFs, `size="64"` integers; with_overrides limits; t4f needs array-of-data.
12. mtmergeprops 60 s wait, entitlements and `dycal` reading added (verified).
13. backboardd patch goes through `system_patches.PATCHES_BY_BUILD['21H461']` and the ramdisk install flow; no live restart.

Evidence scripts are kept privately (plusra1n-research, `ios17/2026-12-09-touch-plan/`), not in git.
