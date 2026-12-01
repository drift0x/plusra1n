# A9 tethered SEP hang: research notes (2026-11-30, session 5)

Research only. Nothing touched the phone and no boot code changed. Inputs: `docs/diagnostics/*`, `src/plusra1n/sshrd.py`,
PORTING_NOTES (session 3 yigitzra1n read, session 4 SEP entries), the retained decrypted stock 15.8.8 iBEC
(`work/.../stock-sshrd-chain-*/iBEC.dec`, strings only), and public source/docs of the tools below (read only, nothing run).

## 1. What we do today

`a9_boot_sequence` / `stock_boot_sequence` (`src/plusra1n/sshrd.py`):

1. `gaster pwn`, `gaster reset` (checkm8, pwned DFU)
2. iBSS, wait 2 s, iBEC (15.8.8 IPSW restore bootchain, iBoot64Patcher `-b "<args>" -n`; no `go` on A9). Boot-args:
   `rd=md0 debug=0x2014e cs_enforcement_disable=1 panic-wait-forever=1 -v keepsyms=1 panic=0 wdt=-1`
   (`rd=disk1s8 …` for `boot ios16`)
3. ramdisk → `ramdisk`; devicetree → `devicetree`
4. **`sep.img4` → `rsepfirmware`** (the phone's own Preboot `sep-firmware.img4`, type `sepi`, phone IM4M).
   In the 16.1 SSHRD and in `boot-stock-sshrd --with-sep`. Full system: after trustcache.
5. trustcache → `firmware`; kernelcache → `bootx`
6. From the SSH ramdisk, by hand: (optionally mount xART + `seputil --gigalocker-init`) then
   `seputil --load /mnt6/<hash>/usr/standalone/firmware/sep-firmware.img4`

Effect of step 4, seen in ioreg: the `iop-sep-nub` gains `rsepfirmware = 0`, but `sep-booted = No`. (Correction, H2 run:
the memory-map has `SEPFW` even without step 4; iBEC creates it because `/chosen/sepfw-load-at-boot = 1`.) The kernel does not boot it; step 6 loads a second copy.

## 2. What the logs show

| | `sep-load-hang` (16.1, no xART) | `sep-load-hang-xart` (16.1, xART + gigalocker) | stock 15.8.8 `--with-sep` |
|---|---|---|---|
| `sepos_avail_size` | 0x670000 | 0x670000 | (log not kept) |
| Tz0 / IMG4 accepted | yes / yes | yes / yes | seputil printed digests + nonce |
| last line | `AppleSEPARTStorage … Sending MANIFEST` (after `SEP/OS is alive`) | `trace boot timer` (~0.2 s after IMG4, before alive) | off USB within 20 s |

Other evidence:
- **Display goes backlit blank.** A software deadlock or panic would leave the last verbose text or panic text on screen
  (`panic-wait-forever=1`). A blank screen means the display pipe lost DRAM access, clock or power, which points to a
  fabric/memory/power-level stall, not a kernel spin. `wdt=-1` means nothing resets it.
- The hang point **moves** (before or after "alive"), so it is not tied to one IPC message. It looks like something that
  happens a short, variable time after the sepOS starts running.
- NVRAM on this phone: `com.apple.System.tz0-size = 0xC00000` (12 MiB, written by the installed OS).
  The kernel reports `sepos_avail_size: 0x670000`. The actual TZ0 range used in our boot was never dumped.
- `sep@DA00000` has `ap-manifest = <>` (empty) in both dumps. Whether a normal NAND-iBoot boot fills it is unknown.
- The stock iBEC contains: `/usr/standalone/firmware/sep-firmware.img4`, `/boot/sep-firmware`, `sepfw-path`,
  `sepfw-loaded`, `SEPFW`, `rsepfirmware`, `com.apple.System.tz0-size`, `tz0-size-override`, `-restore`,
  `arm-io/sep/iop-sep-nub`. So iBoot itself knows how to load sepOS from the filesystem, size TZ0 from NVRAM, and mark it loaded.
- The "decisive" stock-kernel test **also** sent `rsepfirmware` before `seputil --load`. The combination
  "uploaded iBEC, no rsepfirmware, seputil --load" has **never been tried**.

## 3. How the other tools handle SEP on A9

### SSHRD_Script (`sshrd.sh` @ d99ec4a, read only)
- **Never loads SEP.** No sep/rsep upload, no `rsepfirmware`. "sep" does not appear in `sshrd.sh`.
- Order (`sshrd.sh:180-203`): `gaster pwn`, `gaster reset`, iBSS, sleep 2, iBEC, (`go` only on 0x8010/8011/8012/8015),
  logo + `setpicture`, ramdisk, devicetree, trustcache (`firmware`), kernelcache (`bootx`).
- Boot-args baked into iBEC (`:274`): `rd=md0 debug=0x2014e -v wdt=-1 …`. `-restore` and `nand-enable-reformat=1` only on
  0x8960/0x7000/0x7001, not A9. Generic SHSH (`other/shsh/0x8000.shsh`). Restore-tagged kernel `rkrn`, devicetree `rdtr`,
  trustcache `rtsc`, RestoreRamDisk. No SEP/TZ0/DT patches.
- Only SEP mention: README:27, "SEP has to be compatible".
- **Takeaway:** SSHRD ramdisks never start the SEP, so they never reach the path where we hang. Our step 4 and step 6
  go beyond anything SSHRD_Script does.

### palera1n + PongoOS (palera1n 3ba32c4, PongoOS checkra1n 4c9b754 + palera1n fork e98323f, read only)
- **Bootloader:** the device's own **NAND iBoot in normal-boot profile**, not uploaded iBSS/iBEC. Pongo patches each stage
  and redirects iBoot's final jump into Pongo (`src/boot/stage3.c:60-85`), inheriting iBoot's normal boot-args and DT.
  A9-specific patch (`stage3.c:110-113`): if the iBoot stages take >1.5 s, APCIe fails to come up, and iBoot only resets it
  "in the iBEC profile", so Pongo forces it on.
- palera1n → Pongo commands (`src/pongo_helper.c:60-119`): `fuse lock`, `sep auto`, KPF `modload`, `palera1n_flags`, ramdisk,
  overlay, `xargs`, `bootx`. **No SEP image is uploaded.** A9 listed as supported (`src/devhelper.c:56-79`).
- `sep_setup` (`src/drivers/sep/sep.c:1180-1194`): reads `/arm-io/sep` `sepfw-booted` and `/chosen/memory-map` `SEPFW`,
  i.e. the sepOS that **NAND iBoot already loaded from Preboot**.
- `sep_auto` (`sep.c:1082-1127`): return if TZ0 already locked. If XNU doesn't expect SEP booted, run `tz_lockdown()`. A10 gets
  its own path. **A9 falls to `default`: "No need to pwn SEP, just booting..."** → `tz_lockdown(); seprom_boot_tz0();` and
  a hook that sends the `SEPFW` image right before XNU starts (`kernel/entry.c:263`). `seprom_boot_tz0` also calls
  `fuse_lock()`. `xnu_boot` always calls `tz_lockdown()` (`drivers/xnu/xnu.c:1124-1126`).
- No SEP devicetree edits. KPF has no SEP patches.
- **Takeaway:** the known-working A9 path boots the **normal-profile iBoot's own SEPFW**, with fuses and TZ0 locked, from the
  boot environment, **before XNU**. It never does "restore iBEC + rsepfirmware + userland seputil --load".

### turdus_m3rula (closed source; public docs only: sep.lol, sep.lol/usage, the ios.cfw.guide tethered guide)
- Supports A9–A10X. A9 has its own SEPROM-handling options: `--get-shcblock`, `--get-pteblock`, `--load-shcblock`,
  `--load-pteblock` (usage 97-98). It takes control of the SEPROM boot on A9 rather than relying on it as-is.
- Tethered flow (guide 72-133): `turdusra1n -D` (pwned DFU) → `--get-shcblock` → restore `-o --load-shcblock` →
  `turdusra1n -g` → `turdusra1n -g -i signed-SEP.img4 -C shcblock` (pteblock) → **every boot** `turdusra1n -TP pteblock`.
- Components it names as sent: "iBSS/iBEC/PongoOS" (sep.lol FAQ). The boot runs through PongoOS, with module overrides for
  pongo/kpf/cpf/sep_racer/overlay. `-T` needs a personalized `SEP.img4` and the target version's `SEP.im4p` (usage 134-138).
- FAQ: futurerestore "requires a compatible SEP"; turdus "does not have this limitation".
- Not documented: devicetree/kernel send order, boot-args, which SEP version the personalized image must be.
- **Takeaway:** even its iBSS/iBEC path hands control to **PongoOS**, which sets up and boots the SEP before XNU, using
  per-device data captured beforehand. No documented A9 flow loads SEP from userland after an uploaded iBEC.
- (A broader first research attempt was cut off by the API safety filter. Only the public docs above were read.)

### yigitzra1n (from the session-3 read, PORTING_NOTES "yigitzra1n reference read"; not re-read today)
- A9, same 15.8.8 bootchain/SEP baseline, iPad iOS 16 kernel. README: the 15.8.8 SEP is **incompatible** with its iOS 16
  setup, so it runs **SEP-less**: AMFI/AppleKeyStore "SEP-less" patches, an IOWatchdog disable, and an **`AppleSEPManager`
  sleep power-gate bypass**.
- Boots via turdus_m3rula + PongoOS (`sep xargsadd`, KPF module, `tethered_flags 1`, `bootux`).
- Uses a hybrid DeviceTree (phone 15.8.8 DT plus iPad props).
- **Takeaway:** its "incompatible" claim comes from a Pongo-booted chain, and our hang reproduces on the stock 15.8.8 kernel, so it
  doesn't explain our case directly. The power-gate bypass is a hint that SEP power-gating misbehaves on this setup (H4).

## 4. Hypotheses, ranked

**H1 — Wrong handoff: `rsepfirmware` (restore SEPFW) plus a second userland load. Most likely.**
Evidence: every hanging run sent `rsepfirmware`. That puts a `sepi` image in `SEPFW` and sets `rsepfirmware = 0` on the nub,
the restore-flow handoff meant for `rsep`. Then `seputil --load` copies another sepOS into TZ0. No reference tool does
this. SSHRD never starts SEP. palera1n/Pongo boot the NAND iBoot's SEPFW once, before XNU. The "decisive" stock test kept
`rsepfirmware`, so this variable was never isolated.
Test (RAM only): `boot-stock-sshrd` **without** `--with-sep` → mount Preboot + xART read-only → `seputil --gigalocker-init` →
`seputil --load …` with the kernel log streamed. Before loading, save `ioreg -p IODeviceTree -l` (memory-map SEPFW present or absent).
Survives → H1 confirmed (drop step 4 and let iOS load SEP itself). Still hangs → H1 ruled out.

**H2 — TZ0 size/placement in the DFU-uploaded chain doesn't match what 15.8.8 sepOS needs.**
Evidence: NVRAM asks for `tz0-size = 0xC00000`, and iBoot has `tz0-size`/`tz0-size-override` logic. Our TZ0 is set up by a pwned
iBSS/iBEC, not NAND LLB/iBoot. The kernel reports `sepos_avail_size 0x670000`. A sepOS that runs past its region would
fault on the memory fabric. That fits a **blank display, no panic**, and a hang point that moves.
Test (read only, no SEP load): on the plain stock SSHRD, `ioreg -p IODeviceTree -l` (find `/chosen/memory-map` TZ0/SEPFW and
any `tz0`/`sep` props in `/chosen` and `/arm-io/sep`), plus `nvram -p | grep tz0`. TZ0 region < 0xC00000 → strong support.
It would be fixed later with the iBEC's own `tz0-size` handling (a code change, not now). TZ0 == 0xC00000 → ruled out.

**H3 — `sepi` booted inside a restore-profile environment.**
Evidence: our iBEC/DT/kernel/ramdisk are the restore set (`rdtr`, `rkrn`, restore iBEC), and Apple's restore boots **`rsep`**
there, not `sepi`. `ap-manifest` is empty. The Pongo note shows iBEC vs normal iBoot profiles really differ on A9.
`boot ios16` uses the same restore iBEC with `rd=disk1s8`, so a full boot inherits this too.
Test (RAM only): on the stock SSHRD with `rsepfirmware` of the IPSW's `sep-firmware.n66.RELEASE.im4p` (type `rsep`) wrapped with
the phone's IM4M (seputil already prints an rsep digest from that ticket, so the ticket should cover it). Check whether that SEP
comes up and stays up (first check `seputil` help for a "boot already-loaded firmware" option). rsep stays up while sepi hangs → H3
supported, and the fix direction is a normal-profile boot, not a different sepOS.

**H4 — SEP power-gating/PMGR interaction (`function-wait_for_power_gate`, `sep_sleep_prep`).**
Evidence: yigitzra1n ships an `AppleSEPManager` sleep power-gate bypass. The nub declares power-gate functions on gate 0x7d. An
AP access to a gated SEP block stalls the bus with no panic. `wdt=-1` hides any reset.
Test (RAM only): repeat the H1 repro with the existing `--keep-watchdog` chain (no `wdt=-1`). If the phone **resets**
instead of hanging, the AP was stalled but the watchdog was alive. Combine with a live log at higher AppleSEP verbosity if
a debug boot-arg exists. A reset alone doesn't separate H2 from H4, so run H2's read-only check first.

**H5 — checkm8/pwned-chain state: fuses or TZ0 not locked the way the SEP expects.**
Evidence: Pongo explicitly runs `fuse lock` and `tz_lockdown()` before booting SEP or XNU on every chip. Our chain relies on
patched iBSS/iBEC from a pwned bootrom to do that. Weaker, because "SEP accepted Tz0" shows the SEPROM was satisfied with TZ0.
Test (RAM only, heavier): boot the stock 15.8.8 kernel + SSHRD ramdisk through PongoOS by hand (`fuse lock`, `sep auto`, `bootx`;
**not** palera1n's installer, which writes to the phone). SEP comes up → the boot environment is at fault (H1/H2/H3/H5 together).
Hang → it's the sepOS/kernel pair itself.

**H6 — xART/anti-replay storage I/O over APCIe.** Least likely.
Evidence: the first hang came at `Sending MANIFEST`, and Pongo notes APCIe link quirks on A9. Against: with xART mounted and
gigalocker initialized, the hang came **earlier**, before alive, and NVMe stays usable right up to it.
Test: covered by H1's run (xART mounted). If H1 passes, xART is fine.

## 5. Suggested order (when the phone is used again; ask first)
1. H2 read-only dump (no SEP load, zero risk). 2. H1 repro without `rsepfirmware`. 3. Depending on results: H3 (rsep), H4
(watchdog on), H5 (Pongo). Each is one variable, RAM only. Return to stock is always a normal reboot (or DFU + `idevicerestore -e`).

## 6. Test results (session 6, 2026-11-30)

| Test | Result | Verdict |
|---|---|---|
| **H2** read-only dump, plain stock SSHRD (no rsepfirmware) | NVRAM `tz0-size 0xC00000`; iBEC's `carveout-memory-map` `region-id-2` = 0x87F400000 + **0xC00000**, ending at the top of DRAM | **Ruled out** (TZ0 identified by size + position; region ids unlabelled, AMCC locks unreadable from userland) |
| **H1** plain stock SSHRD (no rsepfirmware), xART + Preboot ro, `seputil --load`, log streamed | `SEP accepted Tz0` → `accepted IMG4` → `SEP/OS is alive` → `AppleSEPARTStorage … Sending MANIFEST` → hang (off USB < 5 s, backlit blank). Gigalocker-init did not run (script slip, fixed) | **Ruled out**: the hang needs no rsepfirmware. Same last line on the stock and 16.1 kernels |
| **H4** same as H1 with `--keep-watchdog` (no `wdt=-1`), gigalocker-init ran | Tz0 → IMG4 → trace boot timer → hang; **no reset in ~7 min**, backlit blank | **Not testable this way**: positive control (full `ioreg -l` hang, no SEP, same chain) did not reset either, so the watchdog is not effective here |
| **H3** `--with-rsep` (captured SEP retagged `rsep`, digest = BuildManifest RestoreSEP) via rsepfirmware, then `seputil --restore` | Nothing boots the SEP by itself; on `--restore`: Tz0 → SEP booting → hang (before IMG4 accepted), off USB < 5 s | **Ruled out**: restore image + mode hang the same way |

Also found in the H2 run:
- `SEPFW` is in the memory-map without rsepfirmware (iBEC, `sepfw-load-at-boot = 1`); iBEC adds `aot-power = 1` to `sep@DA00000`.
- **A full `ioreg -l` hangs the stock 15.8.8 SSHRD** (2/2, stops at the same byte offset in IOResources after `IOReportHub`;
  backlit blank, off USB) with no SEP involved. Same symptom class as the SEP hang (an AP access that stalls the fabric),
  which slightly strengthens H4-style "AP touches something gated" explanations. The decisive `--with-sep` test is not
  confounded (only a class-restricted ioreg, which returned before the load). Files: `docs/diagnostics/h2-*-20261130.txt`.
- Watchdog positive control: the no-SEP `ioreg -l` hang under `--keep-watchdog` also never resets (5 min, backlit blank).
  The two hangs look identical from outside, which suggests the same mechanism (an AP access that never completes).
  Finding which registry entry the ioreg walk stalls on is a cheap, SEP-free way to learn which block stalls.
- Hang points so far: after `Sending MANIFEST` (2 runs), after `trace boot timer` (2), after `Shmbuf for SEP` (1). It moves,
  so the trigger is not one SEP message. Whatever the SEP does in its first ~1 s of running stalls the AP the same way
  the ioreg walk does. Remaining: H5 (Pongo-style boot environment: `fuse lock` + `tz_lockdown` before XNU), and the
  SEP-free ioreg stall as a lead on which block stalls.
- Idle control: the plain stock SSHRD answers SSH for 10+ min when left alone, so the hangs are triggered (SEP start,
  or an IOService-plane ioreg walk, even names-only), not a timer. Two unrelated-looking triggers, one symptom.
- **The ioreg trigger is `CoreAnalyticsHub`** (stock kernel): a one-line, names-only listing of that single entry froze the
  phone; the entries before it were fine (1 direct + 2 consistent full dumps). The 16.1 kernel lists it fine, yet still
  hangs on SEP start, so whether the SEP hang goes through CoreAnalyticsHub is unproven.
- Confirmed 2/2 on a fresh boot. Mechanism: this ioreg opens a user client on each entry it lists, so the trigger is
  **CoreAnalyticsHub's user-client open path**, which freezes the SoC. AppleKeyStore's open just waits (no SEP running);
  every other IOResources entry is fine.

**H7 (new, from static RE): the freezes are hidden kernel panics.** CoreAnalyticsHub's `__newUserClientGated` ignores
`setupNewUserClient`'s failure and registers a half-built client, which is a classic NULL-dereference panic; there is no hardware access on
that path. With `debug=0x2014e panic-wait-forever=1 wdt=-1` a panic waits forever and the text does not reach the
screen, which matches "backlit blank, off USB, no reset". If the SEP hangs are panics too, their panic strings name the
real culprit. Test: boot args without those three, so a panic reboots and leaves its string in NVRAM.

## 7. RESOLVED (2026-11-30): xART must be writable

**The SEP boots and stays up when the xART volume is mounted read-write** (stock 15.8.8 kernel, captured SEP,
`seputil --gigalocker-init`, `--load`): sep-booted Yes for minutes, SEP-xART locker fetched, AppleSEPKeyStore up,
security mode answers, Touch ID drivers active. Every earlier test had xART unmounted or read-only, so the kernel's
gigalocker could not open its file for writing (gigalocker.cpp:294), the SEP failed its first anti-replay exchange
(MANIFEST), and AppleSEPManager panicked ("Error return on MANIFEST" or "SEP Panic"; not the 60 s timeout). The debug
boot args turned that panic into a silent backlit-blank freeze. H1, H2, H3 ruled out; H4/H5 moot; H6 (xART) was the
right area but the cause was write access, not I/O. Next: confirm on the 16.1 kernel; then make the installed 16.1
system mount xART read-write and initialise the gigalocker before it loads the SEP.
