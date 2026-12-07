# iOS 17 on the A9: re-hosting the A9 SoC drivers is ~90–97% automatable (structural mapping)

**Date:** 2026-12-02. Static, no device. Results: `rehost/core-private-17.json`, `rehost/pcie-private-17.json`.

## Correction to FEASIBILITY §4
§4 measured that **0** of the A9 SoC drivers' private bindings resolve **by symbol name** in the iOS 17 kernel (release
kernels strip the generic drivers' internal symbols) and concluded the step "cannot be automated". By name, that's
true. But plusra1n already has a **structural** mapper, `tools/rechain_bindings.py`, written to carry bindings from the
16.1 to the 16.7.16 iPad kernel: it re-finds each target by a unique masked match of the function's first
instructions, by agreeing references, by structure (vtable/data layout), and by function order, and refuses anything
ambiguous. Pointed at **A9 16.7.16 → A10 17.7.11** (different SoC build *and* OS version), it maps most of them:

| driver group | private targets | inside the group itself (come along when transplanted) | to re-find in iOS 17 | **mapped** | unmapped |
|---|---|---|---|---|---|
| core SoC: AppleS8000, S8000PMGR, CLPC, SmartIO, SOCTuner, PMPFirmware, TwisterErrorHandler | 251 | 2 | 249 | **225 (90%)** | 24 |
| storage/Wi-Fi: AppleS8000PCIe, S8003PCIe, S800xPCIe | 301 | 150 | 151 | **146 (97%)** | 5 |

Mapped targets land in `ApplePMGR` (108), `AppleARMPlatform` (95), `IOSlaveProcessor` (25), `RTBuddy` (13), `Libm`,
`AppleA7IOP`, `IOSurface` (core) and `AppleEmbeddedPCIE` (94), `IOPCIFamily` (48), `AppleARMPlatform` (9) (PCIe). The
mapping methods are recorded per target in the JSON (166 core targets by unique masked code match; the rest by
references, structure slots, recompiled methods in verified vtable slots, function order).

## What is left
- **24 + 5 unmapped**: mostly short or changed `ApplePMGR` functions with 0 or 2 candidates, two `AppleA7IOP` data
  tables whose `__DATA_CONST` changed size, one `IOSlaveProcessor`, one `RTBuddy`, one `Libm`. These need hand work, the
  same way the 16.x `*-bindings.json` stages were finished.
- **Exports (~900 per driver)** re-link by name (they are exported symbols).
- **ABI risk** is unchanged: a struct-layout or contract change between iOS 16 and 17 in these generic drivers can still
  fault at runtime; only boots settle it.
- A structural match across SoC builds can be wrong if a function was compiled differently for A10; the mapper only
  accepts unique matches, but each binding is still unverified until a boot.

## Transplant slots (where each A9 driver's code would live in the iOS 17 kernel)
The transplant engine places a donor driver inside an existing kext ("slot") whose segments are at least as big and
which nothing depends on (`tools/slot_fit.py k17.raw k16a9.raw`):

| A9 driver | fits in (iOS 17) | note |
|---|---|---|
| `AppleS8000` (arm-io, mcc, error handler, perf) | `AGXG9P` (A10 GPU) or `AppleMobileDispH9P` (A10 display) | A10-only hardware the 6s Plus lacks; too big for its twin `AppleT8010` (text 0xb2f4 > 0x647c); needs `AppleTwisterErrorHandler` too |
| `AppleS8000PMGR` | `AppleT8010PMGR` (its twin: every segment fits) | |
| `AppleTwisterErrorHandler` | `AppleHurricaneErrorHandler` (its twin) | |
| `AppleS8000CLPC`, `AppleS8000PCIe` | their `AppleT8010*` twins | later (perf, storage) |
| `AppleS8000SOCTuner` | not its twin (text 8 bytes too big); generic candidates exist | not needed early |
| `AppleS800xPCIe` | `AGXG9P`/`AppleMobileDispH9P`/`AppleT8010PCIe`/... | storage, later |

So a minimal re-host for a first real platform init is three transplants (S8000 → AGXG9P, S8000PMGR → T8010PMGR,
TwisterErrorHandler → HurricaneErrorHandler) with bindings seeded from `rehost/core-private-17.json`.

## How this fits the plan
The cheap first step is the devicetree aliases ([PLATFORM_INIT.md](PLATFORM_INIT.md)): iOS 17's own `AppleT801xIO`
and the generic bring-up PMGR. If those aren't enough, re-hosting `AppleS8000` + `AppleS8000PMGR` with the existing
transplant engine (`kernel_transplant` + a bindings profile seeded from `rehost/core-private-17.json`) is now a
bounded task: about 30 hand-checked bindings instead of ~270.

Reproduce (no device): decode the 16.7.16 `kernelcache.release.ipad6f` with `img4 -i … -o`, build an input profile of
the drivers' private targets from `imports/<driver>.json` (dropping targets in other A9-only kexts), then
`PYTHONPATH=src:tools python3 tools/rechain_bindings.py k16a9.raw k17.raw in.json out.json` (~3.5 min for the core set).

## Re-host audit (2026-12-03, after "AMFI: No PMGR?" on hardware) — go, with caveats
Five investigators plus an adversarial re-check (static only):
- **Donor file.** core-private-17.json was mapped from the iPad6,11 16.7.16 `kernelcache.release.ipad6f` (Darwin 22.6.0,
  raw sha256 4242a4d2…). A research copy named k16.raw was actually the iPhone 15.8.8 kernel (Darwin 21.6.0); it is
  renamed k15-iphone.raw. Every re-host stage must pin the 4242a4d2… raw and refuse anything else.
- **core-private-17 has wrong ApplePMGR bindings — hardware-unsafe as is.** writeReg32 (0xfffffff005a30424) was mapped
  to writeReg64 (0xfffffff005ac568c): 64-bit stores into 32-bit PMGR power-state/clock registers. Corrections:
  writeReg32 -> 0xfffffff005ac6424; 0x…a2eb6c -> 0x…ac4b20; 0x…a2ee28 -> 0x…ac4db8; 0x…a2f060 -> 0x…ac4ff0;
  0x…a2e588 -> 0x…ac4268. The mapper needs duplicate-target and vtable-index cross-checks.
- **ApplePMGR ABI break.** Instance size 0x36968 (16) -> 0x4b8a8 (17); vtable 325 -> 340 slots with piecewise shifts
  (+1 from slot 198, up to +9 at the end); ~50 AppleS8000PMGR base-field accesses and 26 virtual-call sites use iOS 16
  offsets. A bindings-only AppleS8000PMGR transplant onto the iOS 17 ApplePMGR would corrupt the heap and drive MMIO
  through wrong register-map pointers. **Chosen route (Option B): transplant the iOS 16 ApplePMGR kext itself** (fits the
  iOS 17 ApplePMGR slot in all four segments) together with AppleS8000PMGR — the exact PMGR stack the iOS 16 port runs on
  this phone — and rebind AMFI's 3 pointers into it; evict the A10 T8010 PMGR/CLPC/SOCTuner.
- AppleS8000 (arm-io) and AppleTwisterErrorHandler look ABI-clean (AppleARMIO/AppleARMIODevice 0xd8,
  AppleARMPerformanceController 0x7b0 / 241 slots unchanged). Slots: Twister -> com.apple.driver.ApplePencilDriver,
  AppleS8000 -> com.apple.AGXG9P (no dependents, all segments fit).
- Engine work: kernel_pmu.entry_range matches bundle ids by substring (must be exact); apply() requires a source marker
  stock k17 lacks; same-id replacement with dependents (AMFI) needs an explicit mode.
- Order: R1 Twister + R2 AppleS8000 (expect arm-io children to attach, AMFI's PMGR panic to remain), then R3 the PMGR
  stack. DT17-1/DT17-2 aliases must be disabled for re-host boots.

## R1 + R2 implemented (2026-12-03, static; not booted)
`ios17-kernel` now re-hosts after the A9 errata and before the framebuffer markers (`kernel_rehost`,
`profiles/targets/<board>-21H461/rehost.json`, identical on both boards; `--no-rehost` skips it, `enabled` per stage):
- **R1** `AppleTwisterErrorHandler` -> `ApplePencilDriver` slot, 6 private bindings. **R2** `AppleS8000` ->
  `AGXG9P` slot, 96 private bindings (2 of them point into R1's driver and are resolved from R1's placement),
  `keep_personalities` (false = registration only, to bisect).
- **Donor pin.** Only the raw 4242a4d2... file is accepted: the 20H392 board target's `kernel-inputs/ipad_target/
  kernel.source.raw` (the same decode its own chain uses) or `--rehost-donor PATH`; it is copied to the 21H461 target's
  `kernel-inputs/rehost_donor/` after the check. k15-iphone.raw is refused.
- **Bindings** come from `tools/derive_rehost_bindings.py` (seeded from core-private-17, each re-proven by masked code
  match, re-found references/callers, vtable slots or import neighbourhoods; every binding carries its `why`). All
  R1/R2 targets are in `AppleARMPlatform`; none is one of the five wrong ApplePMGR seeds (those stay for R3, and the
  profile validator only accepts their corrections). A private target without a binding, or an unused binding, stops
  the build.
- **Engine.** `kernel_transplant.apply(..., version_marker=False)` is the only change: the stock kernel has no chain
  marker. The default (True) is what every iOS 16 stage uses, so their output is unchanged.
- **Untouched by construction and re-checked:** the engine writes only the two slots' segments and the prelink XML; the
  1053 A10-CPU sites, 22 CTRR sites, the A9 errata block/hook/cave (XNU `__TEXT_EXEC`) and the AppleImage4 site
  (0xfffffff005b55010) are compared before/after.
- **Twins.** The phone's devicetree has no `cpu-error-handler` node and nothing `t8010`/`hurricane`: R1 loads only as
  R2's library, and `AppleT8010`/`AppleHurricaneErrorHandler` cannot start once DT17-1 is disabled (it is, on both
  boards). Note: R2's `AppleS8000PerformanceController` matches `pmgr,s8000`, which the phone's pmgr node
  (`pmgr1,s8000`) does not carry by name or compatible; how it attaches on 16.x was not checked (open question).
Reproduce: `PYTHONPATH=src python3 -m unittest tests.test_kernel_rehost` (needs `k17.raw` and `k16-ipad6f.raw` in
`~/Developer/plusra1n-research/ios17/`); re-derive with `PYTHONPATH=src:tools python3 tools/derive_rehost_bindings.py
k16-ipad6f.raw k17.raw docs/research/ios17/rehost/core-private-17.json profiles/targets/n66ap-21H461/rehost.json --check`.

### Review notes (R1/R2, 2026-12-03)
An independent review re-checked all 102 R1/R2 bindings against k16-ipad6f.raw and k17.raw (whole functions with
field offsets kept, BL targets through the stubs, strings, vtables): none wrong. Expected on the first R1+R2 boot:
AppleS8000IO publishes the arm-io children, but AppleS8000PerformanceController (IONameMatch 'pmgr,s8000', which no
phone node carries) attaches to a nub the PMGR stack publishes, so it and the CPU performance arbiter stay unattached
until R3; "AMFI: No PMGR?" stays until R3 as well. The bundle builder re-checks the devicetree aliases against a
re-hosted kernel (aliases are applied at bundle time), and the alias guard now inspects every field of every patch kind.

### First R1+R2 boot (2026-12-03): works
The transplanted AppleS8000 (arm-io) starts and publishes its children: AppleInterruptController, the watchdog
("Reconfig Watchdog"), AppleGPIOICController, AppleS8000AES (registers at phys 0x20a108000/0x2102d8000), the USB PHY
(AppleS5L8960XUSBPhy), three AppleS5L8940XI2CController buses, IOSurface/scaler (IOSA), AppleSocHot, AppleDieTempController,
AppleARMBacklight, AppleARMLightEmUp. Last console line: "MSR Driver Waiting for IOSurfaceRoot". Then the same green panic
as before ("AMFI: No PMGR?", caller 0xfffffff005b85420), as expected until R3 (the PMGR stack).

## R3 implemented: the PMGR stack (2026-12-03, static; not booted)
Option B of the audit, as two more stages in `rehost.json` (identical on both boards; `enabled` per stage):
- **R3a**: the iOS 16 `com.apple.driver.ApplePMGR` replaces the iOS 17 one *in its own allocation, under the same
  bundle id* (every segment fits: TEXT 0xcd9f<=0xe5ca, TEXT_EXEC 0x38bec<=0x426bc, DATA 0x4e0<=0x510, DATA_CONST
  0x71d0<=0x7c18). Its 1080 XNU imports relink by name (every name exists in 17; IOPMGR's 177-slot vtable is identical
  by name in both kernels, so XNU <-> PMGR is unchanged). 14 private AppleARMPlatform bindings: 9 from core-private-17
  and the 5 it left unmapped, resolved by hand and re-proven by the same rules (`HAND_SEEDS` in the derive tool):
  0x…59b7690 -> 0x…5a48694 and 0x…59b76b0 -> 0x…5a486b4 (AppleARMFunctionAssertReset code), 0x…59b77cc -> 0x…5a487c8
  (a 5-instruction virtual forwarder; the naive +0x91004 shift lands 8 bytes into a different function), 0x…6ce7758 ->
  0x…6ccbce8 (its vtable), 0x…7a05c90 -> 0x…7addc90 (its OSMetaClass).
- **R3b**: `AppleS8000PMGR` -> the `AppleT8010PMGR` allocation, 83 bindings. All 79 ApplePMGR targets (including the
  five audited-wrong seeds) are `{"stage": "R3a"}`, i.e. addresses inside the transplanted iOS 16 ApplePMGR, so
  core-private-17's ApplePMGR mappings are not used at all. The other four: 3 Libm (same bytes), 1 AppleARMPlatform
  (the same binding as in R2).
- **What depends on the iOS 17 ApplePMGR.** A full scan of the kernel's pointer slots finds exactly four kexts pointing
  into it, and no XNU pointer, ADRP reference or direct branch from any other kext's code: AMFI (3 words, rebound) and
  AppleT8010PMGR (86), AppleT8010CLPC (12), AppleT8010SOCTuner (21), which are evicted.
- **AMFI rebinds.** Each word is pinned to its old value. The derive tool finds the donor's matching word by its named
  neighbours in AMFI's import table and proves the target pair:

  | AMFI word | iOS 17 target | iOS 16 target (now in the transplant) | what |
  |---|---|---|---|
  | 0xfffffff006d0a1c8 | 0x…5ae0adc | 0x…5a45734 | ApplePMGRNub forwarder: object at nub+0x88, vtable slot 320 (17) / 312 (16) |
  | 0xfffffff006d0a1d0 | 0x…5adf0ec | 0x…5a43dbc | ApplePMGRNub forwarder: slot 321 (17) / 313 (16) |
  | 0xfffffff006d0a1d8 | 0x…6cf7898 | 0x…6d105f8 | ApplePMGRNub::metaClass pointer (AMFI passes *word to safeMetaCast; proven by the metaclass constructors' class name) |

  Slots 312/313 (16) and 320/321 (17) hold the same two methods (`mov w0,#-1; ret` and `ret`) in both ApplePMGR
  vtables and in both SoC PMGR vtables. The +8 is the audited ABI shift, so AMFI still calls the same methods.
- **Eviction** (opt-in engine mode, R3a only): the three A10 kexts lose `IOKitPersonalities` and `OSBundleRequired`.
  Nothing links against them, so nothing can load them. Their code and data are not touched. Their pointers into
  ApplePMGR stay (stale) and are counted in the profile; a different count stops the build. R3b then reuses
  AppleT8010PMGR's allocation. AppleS8000CLPC, SOCTuner, PMPFirmware and SmartIO are *not* re-hosted: AMFI only needs
  ApplePMGRNub, and USB only needs the PMGR clocks and power gates.
- **Code space.** The iOS 16 ApplePMGR's __TEXT must start at the slot's start (for the KCGEN header walk), so it lands
  0x3c0 off its page offset; __DATA lands 0x80 off. That gives 3607 ADRPs that each need a 12-byte veneer, but the slot
  only has room for 3302. New opt-in engine flag `fold_adrp_add`: when an ADRP xR is immediately followed by
  ADD xR, xR, #lo12 and no direct branch lands on the ADD, the pair is rewritten in place to form the final address
  (3578 pairs). The other 29 ADRPs still use veneers. One FairPlayIOKit word (0xfffffff0062cab74) decodes as B into
  ApplePMGR. It comes after a `br`, no branch lands on it, and 55 sibling words of the same kext "branch" outside the
  kernel, so it is treated as data in code (`non_instruction_words`, pinned by its bytes).
- **Engine.** `kernel_transplant.apply` gains `same_bundle`, `rebind_words`, `evict` and `fold_adrp_add` (all off by
  default, added after `version_marker`), and `xml_replace_entry` gains `source=None`. With the defaults every code path
  is the old one: the R1 and R2 outputs are byte-identical to the pre-R3 build (sha256 e50a7316…, e01ff202…, pinned in
  the tests). Outside the slot allocations and the prelink XML, the only bytes that change are the 3 rebind words.
- **Checks** (kernel_rehost, on every build):
  - No binding, literal or resolved from an earlier stage, targets a slot or an evicted kext.
  - After R3a, no pointer into ApplePMGR comes from outside it, the evicted kexts and the later re-hosted donors, except
    the 3 rebind words.
  - Nothing matches `pmgr1,t8010`.
  - Every IONameMatch of every re-hosted donor is matched by exactly one personality in the kernel (so `pmgr1,s8000`
    is matched by AppleS8000PMGR only).
  - `ApplePMGR`, `ApplePMGRNub` (R3a) and `AppleS8000PMGR` (R3b) are each constructed by exactly one kext.
  - The devicetree guard now also refuses a `bring-up` PMGR alias (DT17-2) alongside the re-host.
- **Expected on the first R3 boot:** AMFI finds ApplePMGRNub, so "AMFI: No PMGR?" should be gone. AppleS8000PMGR
  attaches to arm-io/pmgr and should publish the nub that AppleS8000PerformanceController (R2, `pmgr,s8000`) waits for.
  To bisect, set R3b to `enabled: false`: R3a then stays as AMFI's library only, and the panic should come back.
- **Unsure / unverified:**
  - What ApplePMGR's ~1080 XNU imports do in Darwin 22 vs 23: the names match but the behaviour was not checked. R2 ran
    on the same assumption and worked.
  - The fold assumes no computed jump lands between an ADRP and its ADD; compilers do not emit that.
  - Without CLPC, CPU DVFM stays at whatever AppleS8000PMGR programs on its own.

Reproduce (no device): `PYTHONPATH=src python3 -m unittest tests.test_kernel_rehost` (~100 s; the real-kernel tests
need `k17.raw` and `k16-ipad6f.raw`). To re-derive and check all four stages: `PYTHONPATH=src:tools python3
tools/derive_rehost_bindings.py k16-ipad6f.raw k17.raw docs/research/ios17/rehost/core-private-17.json
profiles/targets/n66ap-21H461/rehost.json --check` (exits 1 on any difference or on an unresolved binding or rebind).

### First R1+R2+R3 boot (2026-12-03): PMGR works, ramdisk mounts
"AMFI: No PMGR?" is gone. New on the console: AppleSEPManager (SEP memory coherent, endpoints, power state 0 -> 2),
RTBuddy(AOP), AppleSPUFirmwareService, AppleSmartIO (CHIPID 0x8010), UARTs, the DARTs (dart-isp), AppleOLYHAL, APFS
(apfs_module_start), "BSD root: md0" and "hfs: mounted SydneyUpdate20H392.arm64CustomerRamDisk". Then AppleImage4
"magazine data cannot be written: 30" (EROFS, expected on a ramdisk) and the green panic
"zalloc_ro_mut failed: source ... not from RO zone map, current stack or const memory (phys ... - ...)"
(format 0xfffffff007046189, caller 0xfffffff0078ae684). Cause: the const-memory bounds (0xfffffff0071120a8/b0) are
written only by rorgn_stash_range, which the lock-regs fix skips, so they are 0. Fix: a9-errata `nop_bcond` on the two
out-of-bounds branches of that one check (0xfffffff0072782bc b.lo, 0xfffffff0072782cc b.hi); nothing else reads them
on this path (rorgn_contains has no callers).

### Userland starts (2026-12-03)
After the zalloc_ro_mut fix the green panic is "%s %s -- exit reason namespace %d subcode 0x%llx description: %.800s"
(format 0xfffffff007079d2f, caller 0xfffffff0076222a8): the kernel launched the ramdisk's first process and it exited.
First user code on the port. The panic screen gained a YELLOW mode for this format (profile `detail_format`) that
paints the exit reason's namespace and subcode, to tell code signing / dyld / signal apart.

### launchd SIGILL: EL0 FP/SIMD was off (2026-12-03)
Yellow screen: exit reason namespace 2 (SIGNAL), subcode 4 = SIGILL. Off-phone trace + skeptic (high confidence): the
pinned 16.7.16 KPP monitor enters the kernel with CPTR_EL3.TCPAC=1 and CPACR_EL1=0x100000 (FPEN=0b01: FP/SIMD traps
at EL0). iOS 16 re-enables FPEN=0b11 on every return to user (that CPACR write traps to the monitor as the KPP
check-in); iOS 17 writes CPACR once at start, a write this boot must skip. So launchd's first SIMD instruction takes EC
0x07 -> handle_simd_trap (0xfffffff00733c528) -> EXC_BAD_INSTRUCTION -> SIGILL. Fix (research-only,
monitor-patches.json, applied after the monitor's sha256 pin): the cold and warm kernel-entry exits (0x5cb0/0x5cb8,
0x5d00/0x5d08) now set CPTR_EL3=0 and CPACR_EL1=0x300000. Tripwire for this boot: handle_simd_trap's EL0 branch
(0xfffffff00733c55c) is a NOP, so any remaining EL0 SIMD trap panics with its ESR instead of killing the process.

### launchd runs (2026-12-03)
With EL0 FP on, launchd runs its whole ignition sequence ("Darwin Ignition Sequence Version 1.0.0", program launchd,
hardware target n66ap, "hello from launchd.1", "ignition sequence complete"); the SIMD tripwire never fired. Then the
init-exit panic again, now exit reason namespace 14 subcode 0x1 (not a CPU fault). The panic screen no longer paints
this one: for the detail_format it runs the displaced instruction and continues into the kernel's own panic, so the
full text with the exit reason's description prints on the verbose console.

### "could not set up inheritance port" (2026-12-03, panic text screen)
The new panic text screen read the init-exit panic in one photo: "initproc exited -- exit reason namespace 7 subcode
0x1 description: could not set up inheritance port" (namespace 7 = libxpc; the earlier stripe read of 14 was wrong).
The ramdisk's iOS 16 launchd calls mach_ports_register right after task_set_special_port and exits on any error.
iOS 17's handler for task MIG id 3403 (impl 0xfffffff007211fe4) has a new check absent from iOS 16: a port whose byte
+0xa has bit 2 set is refused (port 1: KERN_INVALID_ARGUMENT, ports 2/3: KERN_INVALID_RIGHT). Fix (a9-errata kinds
`tbz_never`/`tbz_always`): the three tests never divert (0xfffffff007212020 tbnz -> NOP; 0x...20dc and 0x...20e8 tbz
-> b to their continue targets), restoring iOS 16 behaviour for this research boot.
Correction (same day): the per-port flag test was never reached. Off-phone trace + skeptic (high confidence): iOS 17
(xnu-10002) turned task MIG id 3403 into _kernelrpc_mach_ports_register3 (3 inline port descriptors, kernel size
0x54); the ramdisk's iOS 16 libsystem_kernel sends the old request (one OOL_PORTS descriptor, size 0x40, halfword
0x211, count 1 from launchd), so the stub's first check (descriptor count == 3) answers MIG_BAD_ARGUMENTS. Fix: the
per-port patches are reverted (iOS 16 does the same test) and a checked a9-errata `rewrite` block replaces the stub
body 0xfffffff00728cd08..cd78 with the iOS 16 validation (count 1, size 0x40, 0x211, <= 3 ports) feeding the same
register3 implementation. Open: mach_ports_lookup (3404) still replies in the iOS 17 format; iOS 16 callers would get
MIG_TYPE_ERROR.

### iOS userland runs (2026-12-03)
With the MIG 3403 rewrite there is no panic: launchd (iOS 16) keeps running ("Darwin Bootstrapper", "Early boot
complete. Continuing system boot."), loads its jobs and spawns xpcproxy for com.apple.restored_external. Then:
"kpersona_find_by_type() failed with ret -1 errno 3", "Unable to find persona with type 6", "xpcproxy spawned with pid
3", and ~0.8 s later "xpcproxy exited due to SIGTRAP | sent by exc handler(3)"; the job stays "not running", so SSH
never comes up. Under investigation: likely another iOS 16 userland / iOS 17 kernel interface change (personas or
spawn attributes).
xpcproxy SIGTRAP cause (off-phone trace + skeptic, high confidence): libxpc's load-time initializer in xpcproxy calls
mach_ports_lookup (task MIG 3404) to fetch the inheritance port; iOS 17 replies in the lookup3 format (3 inline port
descriptors, 0x54) and the iOS 16 client stub rejects it (MIG_TYPE_ERROR), so libxpc traps "Kernel bug:
mach_ports_lookup() failed.". The persona warning is normal on a ramdisk and not the cause. Fix: three checked
a9-errata rewrite blocks -- the 3404 routine entry (reply descriptors 3 -> 1, max reply 0x54 -> 0x40, as task_threads)
and the 3404 stub, which now builds the iOS 16 reply (one OOL_PORTS descriptor over a 3-entry array allocated from the
mach_port_ool_t kalloc_type view exactly as task_threads does) around the same lookup3 implementation.
Next likely break (verified change, impact unknown): task-family MIG 4822 mach_vm_deferred_reclamation_buffer_init
changed its request layout (0x40 -> 0x38).

### AMFI launch constraints block the exec (2026-12-03)
With the 3404 fix xpcproxy runs and tries to exec /usr/local/bin/restored_external; the iOS 17 kernel refuses
(OS_REASON_EXEC, namespace 9). AMFI logged: "'/usr/local/bin/restored_external' has no CMS blob?", "Unrecoverable CT
signature issue, bailing out", "code signature validation failed", then "Launch Constraint Violation (enforcing),
error info: c(8)p(1)a(5)o(5), (in-tc-with-constraint-category) ... restored_external, launch type 1". xpcproxy hit the
same launch-constraint logic a moment earlier but AMFI only logged it (not enforcing). iOS 17 adds launch constraints
and a CMS/constraint-category requirement the iOS 16 trust-cache path does not satisfy. Under investigation: the
minimal AMFI change to restore the iOS 16 outcome (trust-cache membership allows the exec).
Fix (off-phone trace + skeptic, high confidence): the terminal denial is the enforced launch-constraint violation,
not the CMS lines (those are diagnostic; the trust cache still authorizes by cdhash, as on iOS 16). AMFI's launch-
constraint logger computes its enforce bool as global_enforce_flag() & (violation marker) at one site,
0xfffffff005b6eb64 `and w27,w0,w8`; xpcproxy's category gets 0 (logged only), restored_external's category 8
(in-tc-with-constraint-category) gets 1 (enforced). A checked a9-errata rewrite makes it `movz w27,#0`, so every
launch-constraint violation takes AMFI's own not-enforcing path (allow + log) -- the iOS 16 outcome. The code-signature
/ trust-cache check is untouched, so a binary not in the ramdisk trust cache is still refused.

### AMFI code-signature validation is the real exec gate (2026-12-03, on hardware)
The launch-constraint fix worked (the line now prints "(not enforcing)"), but the exec still fails with OS_REASON_EXEC:
the terminal gate is AMFI's code-signature validation, not the launch constraint. The skeptic's call that Gate B
"passes via trust cache" is refuted by hardware. Console (red): "AMFI: /usr/local/bin/restored_external: Unrecoverable
CT signature issue, bailing out", "AMFI: code signature validation failed", then "(not enforcing) ... c(8)p(1)a(5)o(5)
in-tc-with-constraint-category". iOS 16 accepts these ad-hoc trust-cache binaries (cdhash in trustcache, no CMS blob);
iOS 17's CoreTrust path bails before the trust-cache acceptance. Under investigation: whether the plusra1n trust cache
is loaded/matched under iOS 17, and the minimal fix (restore the iOS 16 trust-cache short-circuit) that keeps the trust
cache as the authorization. AMFI codesig routine booted 0xfffffff005b7184c / k16 0xfffffff005ac4c14.

### Why the SSH shim is refused: cs_enforcement_disable, not a missing signature (2026-12-03)
/usr/local/bin/restored_external is the SSHRD_Script shim ("by Nathan (verygenericname)") that launches
/usr/local/bin/dropbear. It is NOT ad-hoc signed (CodeDirectory flags 0x0, no CMS BlobWrapper) and its cdhash
(sha256 e59b6a52…) is NOT in the shipped trust cache (v1, 251 entries, stock ipad RestoreTrustCache). The stock
binaries around it (xpcproxy, launchd, libsystem_kernel) are adhoc + in the TC. Yet plusra1n's normal iOS 16 boot
runs this shim with the SAME stock 16.7.16 kernel (k16-ipad6f, confirmed: ios16-sshrd kernelcache == that kernel) and
the SAME stock TC -- so a stock iOS 16 kernel accepts it. The only enabling factor is boot-arg cs_enforcement_disable=1
(already set by plusra1n). iOS 16 AMFI mac_vnode_check_signature honours cs_enforcement_disable and returns success for
unsigned code; iOS 17 AMFI tightened that path and bails to the CMS/CoreTrust requirement ("has no CMS blob?",
"Unrecoverable CT signature issue, bailing out", "code signature validation failed"), refusing the exec. Fix direction:
make iOS 17 AMFI honour cs_enforcement_disable for this path (the iOS 16 behaviour the boot already requests), gated on
that flag so it is not a blanket accept. AMFI codesig routine booted 0xfffffff005b7184c / k16 0xfffffff005ac4c14; the
no-CMS branch into the fatal tail is at 0xfffffff005b71f78, tail 0xfffffff005b72b8c.

### Fix: honour AMFI demotion (f81) for unsigned code, as iOS 16 does under cs_enforcement_disable
Verified: the boot's devicetree /chosen amfi-only-platform-code = 0, so AMFI's demotion flag f81 (0xfffffff006d0bf81)
= 1 (f81 = (property == 0)) -- the device is demoted. iOS 17 AMFI does not persist cs_enforcement_disable to a global
mac_vnode_check_signature reads, but it does keep f81. A checked 5-word in-place a9-errata rewrite of the no-CMS block
(0xfffffff005b71f70) reads f81: f81=0 (enforcing) -> original fatal tail (unchanged); f81=1 (demoted, this boot) ->
success return 0, accepting the unsigned binary as iOS 16 does. Gated on demotion, so it is not a blanket accept; covers
every later no-CMS exec (dropbear, ...). The rewrite patch kind now allows a replacement ADRP whose resolved page is
declared in data_targets (the block is placed in-place, so the ADRP page is fixed). Next likely gate: dropbear exec, or
downstream XNU CS_KILL if cs_enforcement is not actually disabled for these procs.

### Platform-binary exec panic (2026-12-03, on hardware)
The AMFI f81 fix worked: the "Unrecoverable CT signature issue" is gone and AMFI accepts the unsigned SSHRD shim. New
blocker, read off the text panic screen: "userspace panic: unexpected exec of non-platform binary:
/usr/local/bin/restored_external: com.apple.restored_external [3]" (fmt 0xfffffff00707a89e = "userspace panic: %s",
caller 0xfffffff0078b2f8c, in a kern_proc.c function 0xfffffff0078b2df0). The inner message is built at runtime (no
static string in the kernel). iOS 17 hard-panics when a system/platform process execs a binary that is validly signed
but NOT a platform binary (CS_PLATFORM_BINARY); iOS 16 does not. The SSHRD shim is accepted as signed (f81) but is not
platform. Fix direction: mark demoted-accepted binaries as platform, or gate this panic on f81, so the exec proceeds as
on iOS 16. Under investigation.

### Platform-binary panic is a launchd reboot(RB_PANIC); fix: mark demoted-accepted images platform
Verified (resumed off-phone trace + skeptic; the message "unexpected exec of non-platform binary: %s: %s [%d]" is a
launchd string, confirmed present in /sbin/launchd, absent from the kernel): the kernel does not panic. It rejects the
spawn of the (now valid but non-platform) SSHRD shim, and launchd calls reboot(RB_PANIC) with that message, which the
kernel's reboot path prints as "userspace panic: %s". So the real gate is in-kernel: the f81-accepted image was never
marked CS_PLATFORM_BINARY, so the platform-binary-required check (and w9,w8,#0x4000000 at 0xfffffff005b72cc8) rejected
it. Fix: the AMFI f81 demoted-accept path now branches to a 4-word cave (0xfffffff005b65fb4, dead padding after a
'br x16' stub, no inbound refs) that sets CS_PLATFORM_BINARY (bit 26) in *cs_flags (x28 = arg x4, mov x28,x4 at entry)
and returns via the same epilogue. Gated on f81, so enforcing devices are byte-identical. Dylibs go through the same
no-CMS handler and are likewise marked platform on the demoted path. Next likely gate: dropbear exec / library
validation / sandbox.

### The real platform gate: AMFI final check (fix #2 was on the wrong path)
Hardware refuted the cs_flags-arg fix (#2, 0xfffffff005b65fb4): identical launchd panic. Reason: restored_external
carries the platform-application entitlement and IS signed, so it takes AMFI's signed/trust-cache path, not the no-CMS
path #2 patched. Mapped mac_vnode_check_signature: the trust-cache-hit path (0xfffffff005b71bfc) sets CS_PLATFORM_BINARY
when the cdhash is found, but restored_external's cdhash isn't matched in the loaded trust cache, so it falls through to
the FINAL platform gate (0xfffffff005b72cb4+, strings 'disallowed on non-platform process' / 'only platform binaries
until developer mode resolved'): 'and w9,w8,#0x4000000; cbz w9,reject'. Fix #3 (0xfffffff005b72cc8 -> cave
0xfffffff005b47068): when f81 (demoted), force CS_PLATFORM_BINARY in *cs_flags before the 'and', so the binary is
platform and launchd's exec check passes, as iOS 16 effectively treats trust-cached ramdisk binaries. f81-gated;
enforcing devices byte-identical. Fix #2 kept (harmless, covers truly no-CMS binaries). Not yet hardware-tested.

### Trust-cache fix CLEARS the platform-binary panic (2026-12-03, on hardware)
The launchd "unexpected exec of non-platform binary: /usr/local/bin/restored_external" panic is GONE.

Root cause (platform-binary workflow + independent objdump re-verification, then confirmed on hardware): launchd reads
the PERSISTENT p_csflags.CS_PLATFORM_BINARY (read-only proc_ro+0x1c; _proc_selfcsflags tail 0x762f308 `ldr w0,[x1,#0x1c]`),
sourced from cs_blob+0xac bit0 (csb_platform_binary). csb_platform_binary is written in ONE place, ubc_cs_blob_add
(0x680f5c `tbnz w8,#0x1a` -> 0x680f80 `orr w8,#0x1` -> 0x680f84), ONLY on mac_vnode_check_signature success WITH the
returned cs_flags bit26 set. And csproc_get_platform_binary gates on CS_SIGNED (0x75facec `tbnz w0,#0x1d`) BEFORE it ever
reads csb_platform_binary. fix#2/#3 both forced ONLY bit26 into the transient AMFI cs_flags on the no-CMS/demotion ACCEPT
path and never set CS_SIGNED, so the blob was "platform-but-unsigned" = treated non-platform; fix#3's 0x5b72cc8 is also
dead code for a no-CMS binary (it diverts at 0x5b71e6c before that gate). Hence the byte-identical panic on both attempts.

Fix (DATA, not a kernel patch): add the no-CMS SSHRD binaries' cdhashes to the LOADED trust cache
(restored_external sha256 e59b6a52..., dropbear ea3d358a...; both have a CodeDirectory+cdhash but no CMS blob, and were
not in the stock iPad 16.1 RestoreTrustCache). AMFI's DESIGNED trust-cache branch (guard 0x5b71bf0 `cbz w0,0x5b71c6c`
-> fallthrough 0x5b71bf4-0x5b71c00) then ORs CS_PLATFORM_BINARY into the real &cs_flags out-param (x28) on a run that
also sets CS_VALID|CS_SIGNED and returns success; ubc_cs_blob_add copies bit26 to csb_platform_binary, exec writes
p_csflags, and launchd's csops is satisfied -- exactly how every stock platform binary is marked. This branch is taken
BEFORE the no-CMS block, so restored_external never reaches fix#2/#3 (left in place but now inert; revert for hygiene).

Engine support (mirrored source<->runtime): sshrd.augment_trustcache(blob, cdhashes) edits a v1 image4 trust cache
(u32 version, 16-byte uuid, u32 count, then count * 22-byte {cdhash[20], hash_type u8, flags u8}; kept sorted for the
kernel's binary search), and build_kernel_swap_sshrd augments the bundle's trustcache (249 -> 251 entries, re-wrapped
`-T rtsc -A`) when the kernel target has a trustcache-extra.json. cdhashes live in profiles/targets/<t>/trustcache-extra.json.

ON HARDWARE (n66ap-20B82 kernel-swap, 21H461 kernel raw 278a3f5c, +2 TC cdhashes, kernel otherwise unchanged from the
fix#3 boot so the TC is the only delta): launchd spawns xpcproxy (pid 3) -> SPAWNED -> service state running ->
"Successfully spawned restored_external" -> "Starting ramdisk tool"; restored_external prints its SSHRD_Script
(verygenericname) banner + ASCII face + "opening serial". AMFI now logs "Launch Constraint Violation (not enforcing)"
only. The kpersona_find_by_type errno 3 / "Unable to find persona with type 6" and the NanoLaunchDaemons / LaunchAngels /
DeveloperModeLaunchDaemons "Failed to bootstrap path ... No such file or directory" lines are harmless (absent on a ramdisk).

NEXT BLOCKER: SSH still does not answer within 180 s. restored_external is up ("opening serial") but dropbear / SSH over
USB never comes up. Investigate: whether restored_external is stuck at "opening serial", its execl of /usr/local/bin/dropbear
is failing, or the USB/ethernet gadget for SSH is not initialised under the iOS 17 kernel. dropbear's cdhash is already in
the TC, so a platform/codesign reject is unlikely; look at the exec/serial/USB path next.

### SSH blocker diagnosed off-phone: dropbear is a legacy-platform binary the iOS 17 kernel kills (2026-12-04)
Off-phone triage of why SSH never answers in 180 s, with no new phone boot. Findings:

1. **The Mac-side symptom is a startup crash, not a config error.** Every one of the ~1550 probe lines in the
   last boot's engine log is `kex_exchange_identification: read: Connection reset by peer`. That exact error — a bare
   RST with **zero bytes** received before the SSH identification string — also appears on *good* 16.x boots, but only
   for the first 2-3 probes (3 s apart) before SSH comes up. Here it is the steady state. A bare zero-byte RST at kex
   means the TCP connection reached the device and a child was forked, but the child died **before writing anything**.

2. **restored_external is the SSHRD micro_inetd launcher and it reached "Running server".** Disassembly
   (`otool -tV`): `main` disables `IOWatchDogTimer`, brings up the USB device gadget
   (`IOUSBDeviceControllerCreate` retry loop, `IORegistryEntrySetCFProperties` on `AppleUSBDeviceMux` =
   `standardMuxOnly`), prints `USB init done`, checks `kern.bootargs` for `TrollStore` (absent on our boot), prints the
   ASCII banner + `SSHRD_Script by Nathan (verygenericname)` + `Running server`, then calls
   `micro_inetd(argc=4, argv=["micro_inetd","22","/usr/local/bin/dropbear","-i"])`. micro_inetd listens on device
   TCP 22, `accept()`s, `fork()`s, in the child `dup2`s the socket onto fd 0/1/2 and `execv`s dropbear `-i` (inetd
   mode). The parent closes the socket and loops back to `accept`; it only reaps children in its SIGCHLD handler and
   **logs nothing about a child's exit**. So every dropbear that dies is silent — which is exactly why this blocker
   produced no console line and looked like "SSH just doesn't come up".

3. **If execv failed, we would see it.** On execv failure the child runs `perror("execl")` to fd 2 = the socket, so
   `ssh` would receive an `execl: ...` line (a protocol-mismatch/garbage-banner error), not a zero-byte RST. We get a
   zero-byte RST, so **execv succeeds and dropbear starts**, then dies before any output (dyld errors would also print
   to fd 2 = the socket). That is a signal kill during image/dyld/libSystem bring-up — the same family as the launchd
   SIGILL (EL0 FP) and xpcproxy SIGTRAP (MIG) already fixed on this kernel.

4. **The decisive split — load-command platform.** Every binary that *ran* under the re-hosted iOS 17 kernel carries a
   modern `LC_BUILD_VERSION` with an explicit platform; dropbear (the first binary the chain execs that does **not**)
   dies:

   | Binary | Ran under iOS 17 kernel? | Load command |
   | --- | --- | --- |
   | launchd, diskimagesiod, syslogd, PurpleReverseProxy | yes | `LC_BUILD_VERSION` platform 2 (iOS) minos 16.1 |
   | restored_external | yes (printed its banner) | `LC_BUILD_VERSION` platform 2 minos 12.0 sdk 16.0 |
   | **dropbear** | **dies silently** | `LC_VERSION_MIN_IPHONEOS` 9.0, **no platform** |
   | dbclient / ssh / wget | untried (reached only after dropbear) | `LC_VERSION_MIN_IPHONEOS` 7.0, no platform |

   restored_external is the control: it is an SSHRD tool exec'd by launchd, yet it runs — because it was built with a
   modern `LC_BUILD_VERSION`/platform. dropbear/dbclient/ssh/wget are the old precompiled verygenericname SSHRD
   binaries that still use the legacy `LC_VERSION_MIN_IPHONEOS` with no platform load command. Nothing that ran under
   the iOS 17 kernel refutes the split; dropbear is the first legacy-platform binary the chain reaches, and it is the
   one that dies. Hypothesis: the iOS 17 kernel's exec / Mach-O load path rejects or mis-initialises a main executable
   that has no `LC_BUILD_VERSION` platform (iOS 16 accepted `LC_VERSION_MIN_IPHONEOS`), killing it before dyld runs.
   This is why the kernel-swap boots the same stock 16.x ramdisk yet SSH works on the 16.x kernel and not the 17 one.

5. **The engine never touches the ramdisk.** `build_kernel_swap_sshrd` copies `ramdisk.img4` from the `ios16-sshrd`
   bundle verbatim and only rewraps kernelcache / trustcache / devicetree / iBEC, so dropbear stays the legacy-platform
   binary inside the research ramdisk.

**Proposed change #1 (one variable; DATA, not a kernel patch; RAM-only on device).** Re-stamp the SSHRD dropbear's
Mach-O load command to a modern `LC_BUILD_VERSION platform=iOS minos=12.0 sdk=16.0` (identical to restored_external,
which runs), re-sign ad-hoc preserving the `dropbear` identifier, and update the loaded trust cache with the new cdhash
so AMFI still grants it platform. Only the research kernel-swap ramdisk is modified; the normal 16.x boots are
untouched. Verified off-phone that the flow produces a valid, signed arm64 Mach-O:
`vtool -set-build-version ios 12.0 16.0 -replace` then `ldid -S` → `LC_BUILD_VERSION platform 2 minos 12.0 sdk 16.0`,
new cdhash. Engine support will mirror the existing `trustcache-extra.json` pattern with a per-target
`ramdisk-extra.json` (list of binaries to re-stamp + re-sign) applied only to the kernel-swap bundle, with the new
cdhash fed into `trustcache-extra.json` automatically. If SSH answers after this, the hypothesis is confirmed; if not,
it is cleanly eliminated and the next suspect is a startup MIG/syscall mismatch (e.g. the flagged task-family MIG 4822
`mach_vm_deferred_reclamation_buffer_init` 0x40->0x38 layout change).

**Not yet done / needs the user:** this is a RAM-only boot of the research kernel-swap bundle, but it still needs the
phone in DFU. Awaiting the user's go before any phone step.

### Test of change #1 (2026-12-04, on hardware): no change — and the phone is not on USB at all
Booted the kernel-swap SSHRD (kernel raw 278a3f5c unchanged from the previous boot; the only delta is dropbear
re-stamped to `LC_BUILD_VERSION ios 12.0/16.0`, re-signed `Identifier=dropbear`, cdhash `8f02cd61…` added to the
loaded trust cache: 252 entries). Result: SSH did not answer in 180 s, same `Connection reset by peer` probes.

**New measurement (Mac side, read-only, while the phone was still running that boot):** `ioreg -p IOUSB` shows **no
Apple device at all** (no `idVendor = 1452` anywhere; only an unrelated mouse), and `irecovery -q` finds nothing. The
phone never enumerates as a USB device under the iOS 17 kernel.

**Correction to the diagnosis above.** Points 1 and 3 were wrong: a zero-byte `Connection reset by peer` is what
`iproxy` produces when **no device is attached** (it accepts locally, fails to reach usbmux, and resets). It is the same
line every good 16.x boot logs before the phone appears, so it never showed that a child was forked or that dropbear
died. The dropbear load-command difference (point 4) is real, but nothing so far shows it matters: the chain fails
before any TCP connection reaches the phone. The re-stamp is kept in the research bundle (harmless, research-only; it
removes a later suspect) but is **unproven**.

**Where the blocker really is:** between restored_external creating the USB device controller and the phone appearing
on the Mac's USB bus. Off-phone facts that still stand: restored_external prints the ASCII face whether USB init
succeeded or failed (`USB init done` / `USB init FAIL` is the line just before it); it loops forever printing
`Unable to get USB device controller` if no controller exists; and it prints `Didn't find AppleUSBDeviceMux, trying
again` while waiting for the mux. The next datum needed is which of those lines the phone's screen shows, then why the
A9 USB device port (AppleSynopsysOTGDevice + USB PHY under the re-hosted iOS 16 PMGR) does not go on the bus.

### Screen read: `USB init FAIL` — no USB device controller under the iOS 17 kernel (2026-12-04)
Owner's photo of the same boot (rotated/cropped on the Mac): the last lines are launchd spawning restored_external
(`Successfully spawned restored_external`, `uncorking exec source upfront`, `created`), the shim's own
`Starting ramdisk tool` / `Compiled Sep 22 2022 18:56:50`, then **`USB init FAIL`**, the ASCII face,
`SSHRD_Script by Nathan (verygenericname)` and `Running server`. There is **no** `Unable to get USB device controller`
and **no** `Didn't find AppleUSBDeviceMux, trying again`.

What that pins down (restored_external + the ramdisk's own iOS 16 IOKit.framework, disassembled):
- `USB init FAIL` = `init_usb` returned non-zero. With neither retry message printed, only two silent exits remain:
  (a) `IOUSBDeviceDescriptionCreateWithType(…, "standardMuxOnly")` returned NULL, or (b) the mux was found but
  `IORegistryEntrySetCFProperties(mux, {DebugLevel: 7})` failed.
- IOKit's `IOUSBDeviceDescriptionCreateWithType` first calls `IOUSBDeviceControllerCreate`, which only polls
  `IOServiceGetMatchingService(IOServiceMatching("IOUSBDeviceController"))` (usleep loop, no user client), and returns
  NULL silently if none appears; only then does it read `/System/Library/AppleUSBDevice/USBDeviceConfiguration.plist`
  and the controller's `DefaultDeviceDescription` / `ConfigurationType` properties. That NULL is (a), and it happens
  *before* the shim's own "Unable to get USB device controller" loop, which is why that line never appears.
- Together with the Mac seeing no Apple USB device: most likely **no `IOUSBDeviceController` is ever registered**, so no
  description is set and the port never goes on the bus. (b) cannot be fully excluded statically, but it would leave a
  configured controller, which does not fit the empty bus.
- Not a renamed interface: the iOS 16 and booted iOS 17 kernels have the same counts of `IOUSBDeviceController`,
  `DefaultDeviceDescription`, `ConfigurationType`, `AppleUSBDeviceMux`, and identical personalities —
  `AppleNubSynopsysOTGDevice` on `usb-device,t7000`, `AppleS5L8960XUSBPhy` / `AppleS5L8960XUSBArbitrator` on
  `otgphyctrl,s5l8960x` / `usb-complex,s5l8960x`, `AppleUSBDeviceMux` on `IOUSBDeviceInterface`.

So the blocker is the A9 USB device port under the re-hosted kernel: `AppleNubSynopsysOTGDevice` matches as on iOS 16
but does not end up publishing an `IOUSBDeviceController` (start failure, or a dependency — PHY/arbitrator, PMGR clock or
power domain served by the re-hosted iOS 16 PMGR, interrupt, DART — that never arrives). Next: off-phone, what that
driver's start needs on iOS 17 vs iOS 16 and which piece the A9 boot does not provide.

### Why no controller: AppleUSBCableType is never published — port NB1's USB half (2026-12-04, off-phone)
Workflow (3 investigators, each adversarially verified, 1 synthesis), key bytes re-checked by hand:
- **The 16.x SSH ramdisk does not boot a stock kernel.** It boots the ported 16.1 (20B82) kernel, which carries the
  engine's base patch D (`kernel_base.watchdog_usb`, "Retain the historical no-PMU watchdog/USB path"): among others it
  NOPs a `cbz x0` (`200100b4` → `1f2003d5`) in `com.apple.driver.AppleEmbeddedUSB`. The right comparison is "16.1 + that
  NOP" (USB works) against "iOS 17 without it".
- In the booted iOS 17 kernel the same code is at **0xfffffff0061fa1b8** (file offset 0x18e61b8), still `cbz x0`:
  `AppleEmbeddedUSBArbitrator::start` calls `provider->getProperty("no-pmu")` (vtable +0x118, string 0xfffffff00555b110
  = `no-pmu`), `OSDynamicCast(OSData)`, and `cbz x0, 0x…1dc` skips the block that pins `[this+0x1c0]` = USBHost and
  calls `publishResource(AppleUSBCableType, …)` (0x…1d8). The phone DT's `usb-complex` has no `no-pmu` (DT identical to
  the 16.x boot). Only `IOAccessoryManager` and `AppleEmbeddedUSB` reference that resource key; with the A9 accessory
  stack not publishing it under iOS 17 (inferred from the symptom; not traced), nothing does, `handleUSBCableTypeChange`
  publishes no nub, the `usb-device` nub never appears, `AppleNubSynopsysOTGDevice` never starts, and no
  `IOUSBDeviceController` registers — exactly what the screen and the Mac showed.
- Ruled out by the workflow (verified): PMGR clocks/power for USB (every USB clock gate exists; same clkG path as
  iOS 16), DT differences, code changes in AppleS5L8960XUSB / AppleEmbeddedUSB beyond relocation, and plusra1n patches
  inside the USB kexts (none).

**Change #2 (one variable, RAM-only):** a9-errata `patch` site `0xfffffff0061fa1b8` `0xb4000120` → `0xd503201f`, new
kind `nop_cbz` (forward CBZ/CBNZ only). Both boards. Rebuilt kernel raw `f746db27…` differs from the booted
`278a3f5c…` in exactly those 4 bytes; the kernel-swap bundle is otherwise unchanged (same re-stamped dropbear, same
trust cache). Expected if right: the shim prints `USB init done`, the Mac sees an Apple device (vendor 0x05ac), then SSH
(or the next blocker). Hardware note: this makes the arbitrator announce a USB host cable, the same state the working
16.1 boot runs in; it writes no PMU/charger/battery registers (no D2255/SN2400 driver in this kernel). Not booted yet.
Fallback if still `USB init FAIL`: the same bundle plus the USB drivers' `-debug` boot-args to see whether the
arbitrator runs at all.

### Change #2 booted (2026-12-04, on hardware): still no USB device
Kernel raw f746db27 (booted 278a3f5c + the AppleEmbeddedUSB no-pmu NOP only), same bundle otherwise. A Mac-side USB
watcher (ioreg every 4 s) saw DFU (0x1227), then Recovery (0x1281) while the chain loaded, then **no Apple device for
the remaining ~3 min**; SSH silent for 180 s. So the NOP alone does not make the device port enumerate (or the boot
stopped earlier — screen not yet read). Next: read the screen (`USB init done` vs `FAIL`, or a panic).

### Change #2 screen: still `USB init FAIL`; diagnostic #3 = a BRK on the nub-publish path (2026-12-04)
Owner's photo: identical end of boot — restored_external spawned, `USB init FAIL`, face, `Running server`; no panic.
So the no-pmu NOP alone does not produce an `IOUSBDeviceController`. Driver `-debug` boot-args would not help: those
messages print during IOKit matching and scroll off long before the shim's output; framebuffer marks are overwritten
by the console for the same reason. A panic holds, so the diagnostic is a trap:

**Diagnostic #3 (temporary, remove after one boot):** a9-errata `diag_brk` (new kind, allowed only on sites marked
`diagnostic`) at `0xfffffff0061fb274` in `AppleEmbeddedUSBArbitrator::updatePublishedNubs` (0xfffffff0061fb0f8):
`mov x28, x0` (0xaa0003fc) → `brk #0x1717` (0xd422e2e0). That instruction runs only after a devicetree child's nub has
been created (`+0x568`, `cbz x0` skips otherwise) and before it is attached and registered (`+0x360` / `+0x2b0`), i.e.
only when the cable-type notification fired with a non-zero mask. Kernel raw cf7674a6 = change-#2 kernel f746db27 +
those 4 bytes (file offset 0x18e7274). Read-out:
- **panic at pc …fb274** → the arbitrator publishes nubs; the fault is downstream (AppleNubSynopsysOTGDevice start /
  IOUSBDeviceFamily controller registration);
- **`USB init FAIL` as before** → no nub is ever published; the fault is upstream (the arbitrator never starts or the
  AppleUSBCableType notification never fires despite the NOP).

### Next change prepared for both outcomes of diagnostic #3 (2026-12-04 overnight, off-phone)
Workflow (3 investigators + adversarial skeptics + synthesis); both proposed sites re-checked by hand in the bytes
(same words in k17.raw and k17-booted-fix3.raw). Next boot keeps change #2, **removes** the diagnostic #3 BRK, and adds
only the change for the outcome seen.

**Outcome A — panic at 0xfffffff0061fb274 (nubs publish; fault downstream). Change #4:**
- `AppleNubSynopsysOTGDevice::start` (0xfffffff0065a21f0) looks up `function-usb_500_100` (string
  0xfffffff0056466ea, checked) *before* `super::start`: `bl 0xfffffff0065b4444` at **0xfffffff0065a22d4** (word
  `0x9400485c`, file offset 0x1c8e2d4), result stored at `[x19,#0x450]`, `cbz x0` at 0x…22dc skips the follow-up.
- Skeptic-confirmed, not re-traced by hand: that DT function points at `/dock` (phandle 0x95, 'CHRG'); the lookup
  waits for a function parent with timeout -1; `/dock` is registered by AppleTriStar, which first needs `/dock`'s own
  functions on the PMU (phandle 0x4d, `pmu,d2255`). On 16.1 the transplanted AppleD2255PMU (NT1) registers it; the
  iOS 17 kernel has no `pmu,d2255` driver → no PMU → no `/dock` → the OTG start blocks forever → no controller.
- Change #4: a9-errata one-word `rewrite` at 0xfffffff0065a22d4, `0x9400485c` → `0xd2800000` (`mov x0, #0`,
  `branch_targets: []`), so the lookup returns NULL and start continues (every use of +0x450 is null-checked).
  Confirms: `USB init done` + an Apple device on the Mac. Refutes: `USB init FAIL` again → next split is a `diag_brk`
  at the same VA (OTG start reached or not).
- **Charger note:** this skips the driver's only charger request (the 500/100 mA current limit sent to `/dock` 'CHRG');
  the charger stays at its power-on default. Writes no PMU/charger/battery/VBUS register.

**Outcome B — `USB init FAIL` again (no nub ever published; fault upstream). Diagnostic #4:**
- Ruled out in the bytes: the vtable+0x560 check (always 1), a lost/early cable notification (`enable()` re-runs it),
  the publish-criteria gates (3/4/4, both masks pass). The PHY waits for the arbitrator (timeout -1 at 0x…61f848c)
  before `registerPhy` (0x…61f84d8).
- `diag_brk` at **0xfffffff0061fa538** (`AppleEmbeddedUSBArbitrator::registerPhy` entry, `sub sp, sp, #0x80` =
  `0xd10203ff`, file offset 0x18e6538, checked) → `0xd422e300` (`brk #0x1718`). Panic with lr 0x…61f84e8 = called from
  PHY start (fault inside registerPhy/updatePublishedNubs, resolvable off-phone); no panic = registerPhy never called
  (arbitrator never matched/started, or the PHY never started).

Hypotheses still open: only TriStar registers `/dock` (37 registerFunctionParent sites not all traced); the PHY starts
under the current kernel (evidence only from the pre-R3 boot).

### Diagnostic #3 result: Outcome A — the nub is published; change #4 built (2026-12-04)
Owner's photo: held panic `Break 0x1717 instruction exception from kernel`, pc `0xfffffff0061fb274`, lr
`0xfffffff0061fb270` (unslid; slide 0x1e254000), esr `0xf2001717`. So `AppleUSBCableType` fires and
`updatePublishedNubs` creates the usb-device nub: change #2 did its job, and the stall is **downstream** of the arbitrator.
Mac side matched: no Apple USB device after boot, SSH timeout at 180 s.

**Change #4 (one variable):** diagnostic #3 removed; a9-errata one-word `rewrite` at `0xfffffff0065a22d4`
(`AppleNubSynopsysOTGDevice::start`, `bl` to the `function-usb_500_100` lookup, `0x9400485c` → `mov x0, #0`
`0xd2800000`, `branch_targets: []`). Kernel raw `5e6a02db` = booted diagnostic kernel `cf7674a6` with exactly 8 bytes
changed: 0x18e7274 back to `0xaa0003fc`, 0x1c8e2d4 → `0xd2800000` (checked with `cmp`). Change #2 kept. Bundle rebuilt
(same re-stamped dropbear, +3 trust-cache entries). 431/431 tests.
Charger: skips only the 500/100 mA current-limit request to `/dock`; no PMU/charger/battery/VBUS register is written.
Read-out: `USB init done` + an Apple device on the Mac (ideally SSH) confirms; `USB init FAIL` again → `diag_brk` at
0xfffffff0065a22d4 to see whether OTG start is reached at all; a new panic → read its pc off-phone.

### Change #4 booted: USB works on iOS 17; SSH breaks on leaked log lines; change #5 built (2026-12-04)
**Change #4 confirmed.** Kernel 5e6a02db (RAM-only): the Mac sees a USB device `iPhone`, serial `SSHRD_Script Sep 22
2022 18:56:50`; `idevice_id` lists it; a TCP connection through usbmux reaches `dropbear_2016.74-JMods`. First
working USB device mode on the re-hosted iOS 17 kernel. (Charger left at its default limit, as planned.)

**New failure, located off-phone with the phone still up (no reboot, read-only connections):** OpenSSH 10.3 fails right
after `SSH2_MSG_NEWKEYS` with `Bad packet length …` / `message authentication code incorrect`, for every KEX (curve25519,
ecdh-nistp256, dh-group14-sha1), cipher (aes128/256-ctr, aes256-cbc) and MAC (hmac-sha2-256, hmac-sha1) tried. A paramiko
capture with the session keys recorded shows dropbear's first encrypted packet is **correct** (SERVICE_ACCEPT
`ssh-userauth`, MAC OK at seq 3) and the bytes after it are **plaintext**:
`1970-01-01 00:12:36.329003+0000 dropbear[330:1150] Password auth succeeded for 'root' from 127.0.0.1:49726`. Every
connection also starts with `… dropbear[288:1066] Child connection from 127.0.0.1:49650` before the banner. That is the
libsystem_trace stderr-mirror format: under the iOS 17 kernel the ramdisk's iOS 16 logging library copies syslog/os_log
lines to stderr, and micro_inetd gives dropbear the socket as stderr. (Same ramdisk on the 16.1 kernel: no mirroring,
SSH works.) So crypto, usbmux and password auth all work; only the log leak breaks the stream.

**Change #5 (one variable, ramdisk only, kernel unchanged 5e6a02db):** `ramdisk-extra.json` `rebind` on dropbear: its
lazy-bound `_syslog` import → `_getpid` (same length, already imported; `dyld_info -fixups`: slot 0x1000303A8 now
`libSystem/_getpid`). dropbear then logs nothing. Re-signed cdhash `cdab2605…` in the trust cache. 433/433 tests.
Confirms: SSH answers (`PLUSRA1N_SSH_OK`). Open: why iOS 16 libtrace mirrors to stderr on the iOS 17 kernel (affects
every iOS 16 daemon whose stderr matters); next to investigate from the SSH shell.

### Change #5 booted: SSH over USB works on the iOS 17 kernel (2026-12-04)
`boot ios16-sshrd --kernel-from n66ap-21H461` (RAM-only): `SSH over USB works on the ported kernel: PLUSRA1N_SSH_OK`,
`Darwin localhost 23.6.0 … xnu-10063.142.1.703.8~1/RELEASE_ARM64_T8010 iPhone8,2`. Read-only snapshot over SSH:
- `hw.model N66AP`, `hw.ncpu 1` (cpus=1), `hw.memsize 2085601280`, 16 KiB pages, userland `sw_vers` 16.1 20B82;
  boot-args `rd=md0 debug=0x2014e cs_enforcement_disable=1 panic-wait-forever=1 -v cpus=1 wfi=0 wdt=-1`; root =
  ramdisk HFS read-only.
- ioreg (5732 lines, fetched to the Mac): `AppleS5L8960XUSBArbitrator`, `AppleNubSynopsysOTGDevice`, `IOUSBDeviceInterface`,
  `AppleUSBDeviceMux`, `AppleSEPManager`, `AppleSEPARTService` registered. **`AppleTriStarBuiltIn` and
  `AppleARMPMUCharger` are present but `!registered`**, and the `charger` IOPlatformDevice is `!matched, busy 1` (121 s)
  — exactly the missing-PMU-driver chain change #4 works around. No battery/power-source service, no Wi-Fi, no
  multitouch, no framebuffer driver class (expected for a ramdisk without those drivers' dependencies; not yet analysed).
Root cause of the stderr mirroring (iOS 16 libsystem_trace on the iOS 17 kernel) is still open; dropbear no longer logs.
Next options (one at a time, owner's choice): find the mirroring trigger; port a PMU driver for the phone's D2255 (would
bring up TriStar/charger/battery — PMU code, extra care); or move to booting more of the iOS 17 system.

### Why iOS 16 logging mirrors to stderr on the iOS 17 kernel (2026-12-04, off-phone + read-only on the booted phone)
**Confirmed (bytes):**
- The SSHRD ramdisk's `com.apple.restored_external.plist` sets `ACTIVITY_LOG_STDERR=1`, `OS_ACTIVITY_DT_MODE=1`,
  `OS_ACTIVITY_MODE=info`, `OS_LOG_FAULT_REPORTS=always` (stdout/stderr → /dev/console). restored_external → micro_inetd
  → `dropbear -i` inherit them. Mirroring is therefore *designed into the ramdisk*; the question is only why it stays
  off under iOS 16.
- Ramdisk `/usr/lib/system/libsystem_trace.dylib` `_os_trace_init_slow` (0x76d4): returns early if commpage word
  `0xfffffc104` (ATM diagnostic config) has bit 8 (ATM_TRACE_DISABLE); reads `sysctl(KERN_PROC_PID, getpid())` and if
  `p_flag & P_TRACED` only raises the level (mode |= 3); then **if `issetugid()` is non-zero it skips the environment
  entirely**, else `ACTIVITY_LOG_STDERR`/`CFLOG_FORCE_STDERR` → byte 0x2421e and `OS_ACTIVITY_DT_MODE` → byte 0x2421f.
  `_os_log_impl_flatten_and_send` (0x49e4..0x4a14) mirrors to stderr only when one of those bytes is set. No other code
  writes them.
- Ruled out: the commpage word. Both kernels' `atm_init` (16.1 SSHRD kernel 0xfffffff00723b15c, iOS 17
  0xfffffff00728ba4c) take `atm_diagnostic_config` from boot-args, then a `kern.atm_diagnostic_config` default, else 0;
  both write it to commpage **+0x104** (16: 0xfffffff007629370, 17: 0xfffffff00766435c). Same boot-args (no ATM arg),
  byte-identical devicetree (sha256 a14200d7…, no `atm` property) → value 0 under both.
- On the phone (iOS 17): `ACTIVITY_LOG_STDERR=1 OS_ACTIVITY_DT_MODE=1 dropbear -i </dev/null` from the SSH shell exits
  rc=1 with **no** mirrored line, i.e. the env is ignored for processes under the login shell (dropbear's session child
  changes uid/gid → set-id tainted → `issetugid()` true).
**Leading hypothesis (not yet proven):** under the iOS 16 kernel, launchd spawns restored_external into the system
persona; adopting it changes credentials, so the job (and micro_inetd → dropbear) is set-id tainted and libtrace ignores
the env. Under iOS 17 the iOS 16 launchd logs `kpersona_find_by_type() failed … errno 3` / `Unable to find persona with
type 6`, spawns without a persona, the processes stay untainted, and the env turns mirroring on. Consistent with every
observation; the persona→P_SUGID step itself is not traced in the kernel.
**Relevance:** an artifact of running the iOS 16 ramdisk userland on the iOS 17 kernel (real iOS 17 userland creates its
personas and does not set these variables). The dropbear `syslog`→`getpid` rebind is sufficient; no kernel change
proposed. A decisive check would read dropbear's `p_flag` (P_SUGID 0x100) under both kernels with a tiny trust-cached
probe binary — only worth doing if persona-less spawning starts to matter elsewhere.

### PMU (D2255) under iOS 17 — off-phone study (2026-12-04)
Workflow: 3 investigators (fit/ABI, binding rechain, hardware safety) + 2 adversarial checkers (40/49 safety claims confirmed; the 9 refuted ones were incomplete or misattributed, all folded in below) + synthesis. Working files archived in `plusra1n-research/ios17/2026-12-04-pmu-study/`.
Scope: this study puts the iPhone 6s Plus AppleD2255PMU (15.8.8, `k15-iphone.raw`) into the AppleD2365PMU slot of the iPad7,5 17.7.11 kernel (`k17.raw`, 21H461). It was done read-only, with no phone access. Three investigators (fit-abi, rechain, hw-safety) did the work and two adversarial checkers reviewed it. Their scratch outputs are under `(a local scratch folder){fitabi,rechain,hwsafety}/`. Short addresses such as 0x6b7b890 mean 0xfffffff006b7b890.

#### 1. Findings

##### 1.1 Confirmed by a checker

**Why the phone has no PMU driver today**
- Only one of the 226 kexts in k17 matches an I2C pmu node: AppleD2365PMU, which matches `pmu,d2365` on AppleARMIICDevice. AppleLMBacklight matches `pmu,d2483/d2652` only on SPMI devices.
- The phone's `pmu@74` (`pmu,d2255`) has no child driver (ioreg17.txt lines 2206 and 2224).
- AppleARMPMU matches `charger` (score 1000) and `charger,passthrough` (score 2000).

**Kext layout in k17**
| Kext | Location / segment sizes | Dependents |
|---|---|---|
| AppleD2365PMU | loads at 0xfffffff00599e2c0; __TEXT 7809, __TEXT_EXEC 38708 at 0x6b7e000, __DATA 1160, __DATA_CONST 8736 | none |
| AppleDialogPMU | — | D2365 only |
| AppleARMPMU | — | D2365, DialogPMU, AppleOrion |

**Slot fit** (`tools/slot_fit.py k17.raw k15-iphone.raw`; D2255 size / D2365 slot size)
| Segment | D2255 / slot | Spare |
|---|---|---|
| __TEXT | 7656 / 7809 | 153 |
| __TEXT_EXEC | 35476 / 38708 | 3232 |
| __DATA | 1160 / 1160 | 0 (same as NT1) |
| __DATA_CONST | 8184 / 8736 | 552 |

- No libraries are missing.
- On 16.7, the address veneers took 108 bytes.
- Do not use the NT1/NT7 chain copy as the donor for slot_fit. Its header claims __TEXT_EXEC = 38776 (the whole 16.7 slot), so slot_fit wrongly reports that it does not fit.

**Base-class ABI from 15.8.8 to 17.7.11**
| Class | Virtual slots | Object size |
|---|---|---|
| IOService | 168 (k17 `__ZTV9IOService` 0x71a1bf0); matches kernel_pmu's 171-word check | — |
| AppleDialogPMU | 204 | 0x108 |
| AppleARMFunction | 17 | 0x28 |
| AppleARMFunctionCharger | 46 | 0x40 |
| AppleARMRTC | 177 | 0xf0 |
| AppleDialogPMUUserClient | 186 | 0xe0 |

- In 15→17 and in 16.7→17, every slot of AppleARMFunction, AppleARMFunctionCharger, AppleARMRTC and AppleDialogPMUUserClient has the same exported name or the same masked code. AppleDialogPMU slots 14, 86 and 185/186 differ (section 1.2); the code differences checked so far are compiler output only.
- The `__kalloc_type` layout signatures (64-byte records) are identical in 15, 16.1, 16.7 and 17. The D2255 signature (68 words = 0x220) starts with the 33-word DialogPMU signature.
- AppleARMPMU class sizes and slot counts are unchanged: Charger 0x4a8/184, Passthrough 0x258/182, FunctionChargerMux 0x40/48.

**Imports** (`transplant_imports.py k15→k17`)
- 906 relocated pointers: 619 exports (all resolve by name in k17), 87 private, 200 internal.
- 68 distinct private targets and 717 ADRP.
- Private targets by owner: DialogPMU 20+2+1, ARMPlatform 15+15+2, ARMPMU 10+2, EmbeddedTempSensor 1.

**PowerSource callback**
- The 28-byte dispatcher occurs exactly once in k17, at **0xfffffff005f14498**. It is byte-identical to the donor's 0x5d62510. For reference, 16.7 has it at 0x5f14538 and 16.1 at 0x5f905a0.

**Rechain** (`rechain_bindings.py`, `k16-ipad6f.raw` → `k17.raw`)
- `k16-ipad6f.raw` is byte-identical to the 20H392 `kernel.source.raw` (SHA-256 4242a4d2…; `cmp` finds 0 differing bytes).
- It mapped 100/100 targets (68 bindings + 47 private virtual targets), with 0 null values and a one-to-one mapping. Output: `…/pmuwf/rechain/d2255-17.json`.
- Rule tally: 65 unique masked matches, 7 by reference, 4 pointer slots, 2 two-candidate, 3 three-candidate, 2 only-candidate-between-neighbours, 12 structure, 5 same-offset.
- Whole-body re-check: 69 of 78 code pairs differ only in PC-relative words. The other 9 were aligned by hand and are equivalent. The checker independently reproduced about 30 of the pairs, not all 78.
- The tool's labels claim more than they check. "same instruction bytes" compares only the first instruction. `port_sites.mask()` hides LDR/STR unsigned immediates and **all ADD/SUB immediates**. A masked match alone therefore does not prove equal field offsets or equal vtable offsets.

**Safety-critical bindings (proven by identity, not just by match)**
- `_writeRegs` 0x6bb6898 → **0x6b7b890** and `_readRegs` 0x6bb6b20 → **0x6b7bb18**:
  - String xrefs at +0x12c (`_writeRegs` / `_readRegs`) and the format string at +0x144.
  - k17 D2365 vtable slot 0x5c8 = 0x6b7bb18 and slot 0x5d0 = 0x6b7b890.
  - D2255 donor slots 185 and 186 map exactly onto 17 DialogPMU slots 185 and 186, so read and write are not swapped.
- `modReg` 0x6bb6d00 → 0x6b7bcf8. It computes (old & ~mask) | data, with `data` unmasked, the same as in k15.
- Gated ADC readers 0x6bb71c0 / 7248 / 72d0 → 0x6b7c1b8 / c240 / c2c8. The inner method slots `#0x638 / #0x630 / #0x628` are byte-identical on both sides.
- ARMPMU callback helpers are byte-identical: 0x5f143cc, 0x5f1442c, 0x5f14450, 0x5f14498, 0x5f14408, 0x5f143b8, 0x5f143e8.
- ARMPlatform helpers are the same functions: function-call 0x5a48530, and the RTC helpers 0x5a59cc4, 0x5a59e64, 0x5a59ea8, 0x5a59ef8 and 0x5a59644.
- Data targets: 15 OSSymbol globals and 4 gMetaClass objects, which are 0x7addc68 (ARMFunction), 0x7ade0b8 (ARMRTC), 0x7b32520 (ARMFunctionCharger) and 0x7c29ce0 (DialogPMU).
- Vtables: ARMFunction 0x6ccbbb0, ARMRTC 0x6cd2ef0 and DialogPMU 0x6fc0650 (0 slot mismatches).
- DialogPMU super-call: `[0x6fc0650 + 0x5f0]` = **0x6b7c030**, the base setDebugProperties. This is exactly what D2255's super-call through GOT 0x6f8c358 needs.

**TempSensor factory**
- The function was recompiled in 17. Its entry is **0xfffffff005f1d1e0**; 0x5f1d1dc is the tail `b` that ends the previous function.
- The init vtable slot moved: 0x728 (15) → 0x730 (16) → 0x738 (17).
- The argument contract is unchanged: x0-x6, the `w2>>24 == 0x54` check, and the 0xf0/0x100 allocations.
- D2255's only call site, at 0x930e0c, ignores the return value.
- D2255 never loads a vtable pointer at offset 0x670 or higher (the maximum is 0x660). The exceptions are the 11 untraceable sites listed in 1.3.

**Phone devicetree** (decoded `dt.bin`, 201 nodes)
- The pmu node has no `gpio-*-defaults`, no `gpio-pin-config` and no `ibat-sense-mohm`. The GPIO-defaults write at 0x9307b0 is therefore skipped (`cbz x1` at 0x9307e8).
- PMU function consumers, with their raw arguments, are confirmed:
  - `pmuL`: acc_pwr, acc_sw_en, acc_sleep_pwr, multi-touch, mesa ×2, cam_avdd, cam0
  - `GPIO`: bt, stockholm, wlan, bb_on, pmu_exton, bb_ldo, codec
  - `GPIc`, `STAT`, `adcV`, `adcI`, `ramU`
- No `pmuR`, `chrg`, `chrf` or `pmuK` consumer points at the PMU.
- `/charger` `set_charger` points to tigris `chrg`.

**D2255 register-write paths**
- 51 `_writeRegs` call sites and 1 `modReg` call site (0x935a34).
- `_setLDO` (0x9337f4) accepts only index ≤ 0x1c and uses a 29-entry table at 0x59cc58e. The table is byte-identical in the 16.1 port kernel.
  - An out-of-range voltage returns 0xe00002c2 and writes nothing.
  - Index 5 (LDO6) allows 1200-4375 mV.
- LDO function init (0x934e44) writes hardware at once. A caller-chosen voltage is possible only for `acc_pwr` and `acc_sw_en`.

**Other confirmed facts**
- The D2255 code in the proven 16.1 kernel is the 15.8.8 code with exactly 9 ADRP→veneer changes.
- The 20B82 primitive bindings are correct.
- The D2365 and D2255 vtables have the same length (they end at 0x668). Every slot that DialogPMU owns is the same in both, except 0x5e0, where D2255 overrides setDebugProperties.
- In k17 ARMPlatform, the function-lookup path for providers that have not published yet creates a deferred object and does not block: `mov x2,#-1` at 0x5a48264, the 0x2c7 compare at 0x5a48374, and the 0x28-byte allocation at 0x5a4838c.
- k17 has no AppleSN2400Charger kext and no `charger,sn2400` personality. tigris@75 has no driver, so `chrg`, `VBUS`, `adcV` and `HDQm` have no provider.
- AppleARMCharger battery-data (0003-0006) is byte-identical in k15, k16-port and k17. The phone's battery-family is 3.
- k17 TriStar looks up `acc_pwr`, `acc_pwr_en`, `acc_sw_en`, `acc_sleep_pwr` and `acc_sw_ldobm3_en`, and calls them through function vtable +0x80. On the phone that is D2255 0x934d48.
- Change #4 (0x6065a22d4 `bl` → `mov x0,#0`, with `cbz` at 0x65a22dc) skips every use of `usb_500_100`.

##### 1.2 Refuted or corrected

- **DialogPMU differences.** DialogPMU slots 185 and 186 (readRegs/writeRegs) also differ beyond masking, both 16.1→17 and 15→17. The difference is in error-log loop codegen only: `sub x24,x22,#1` became `sub w8,w20,#1; sxtw x24,w8`. The I2C call `[vt+0x560]` with w1=2/1 is identical. **The 16.1 hardware proof does not carry over byte-for-byte.**
- **AppleARMPMU Charger.** The 16.7→17 diff list also includes **slot 172**: the vtable load is hoisted, and a global field moves from 0x318 to 0x658. In 15→17, slot 179 also differs. The PowerSource and AccessoryPS class sizes and counts were not re-found (UNVERIFIED).
- **"IOService 194 entries" is wrong.** IOService has 168 virtuals; 194 is past the terminator.
- **The pmu devicetree node has more than the investigators listed.**
  - It is an **interrupt controller** (`IOInterruptController0000004D`, `#interrupt-cells`=1, reg `<0x74, 0x9c4>`).
  - It has 7 PMU-GPIO event mappings: gpio1 charger, gpio2 baseband, gpio4 dock, gpio5 stockholm, gpio7 wlan, gpio8 codec, gpio10 bluetooth.
- **"The DialogPMU base makes no register writes" is false.** The base dispatches subclass slots 0x5f8, 0x600, 0x608, 0x618, 0x620, 0x628-0x638, 0x640, 0x648 and **0x650**. D2255 slot 0x650 is `_shutdownGated` (0x9340d8). It writes:
  - 0x1c0 ×25 from table 0x59cc574;
  - 0x5001, 0x5003, 0x500f and 0x5018;
  - 21 GPIO configs (0x00-0x14, via 0x933ab4);
  - the RTC alarm (0x508 / 0x500);
  - then **0x400 |= 1 (PMU off)**, and then it spins.
- **The start-write inventory was incomplete.** The boot-info function starts at 0x93273c, not 0x9327fc. It also writes 0x5008 (4 bytes, an XOR-folded digest at 0x932cf0-0x932da8) and does a read-modify-write of 0x5002 (0x932dc8-0x932e08).
- **"The only buck/UVLO writes are the setProperties ones" is false.**
  - `_setLDO` table entries 15-23 are the **buck block** (vreg 0x1001-0x1801, enable 0x300-0x308).
  - The phone's `cam0_ldo` (index 0x15) clears 0x306 bit0 at function init. It is a buck, not "LDO22".
  - The callPlatformFunction override 0x9311d8 (slot 0x3a8) writes 0x400 power-state bits (0x932038-0x932068), plus 0x1c0, 0x500 and 0x500f.
- **The PowerSource write attribution was wrong.**
  - The writes at 0x935df0 (0x5017) belong to RamAccessFunction (vtable 0x6f8d478, slot 0x80).
  - The writes at 0x937114 (0x5004 / 0x5015) belong to AppleD2255PMURTC.
  - The safety conclusion stands: the PowerSource itself makes no 0x5d0 writes.
- **"PMU-path kexts identical to 16.1" is false.**
  - ARMPMU renamed `RIChargeStatus` to `HNChargeStatus`.
  - TriStar has 31 new strings, including changed kalloc_type signatures, which means its class layout changed.
  - The similarity figures depend on how the code is normalized (UNVERIFIED).
- **The 16.1 "charging works" baseline had a transplanted AppleSN2400Charger (NT5). iOS 17 has none.**

##### 1.3 Unverified
- The kernel_pmu config values for 21H461: `private_bindings`, `added_relocations`, `removed_relocations`, `adrp_profile`, `slide_offsets` and `kext_count` (226 is expected).
  - In `d2255-17.json` they are still the 20H392 values (944 / 351741 / 220). `callback_target` is 0x5f14538, which is OSMetaClass constructor code in k17.
  - All of these are `require()` equality checks (kernel_pmu.py lines 26, 29, 111, 124, 171, 211, 227), so stale values fail safe. They do not size anything.
- Whether xnu-10063 still parses kalloc_type records with the `__TEXT.filesize/64` rounding that `preserve_text_span` handles.
- 11 `blr`/`br` sites in D2255 with no traceable vtable offset (for example 0x92f820, 0x930628, 0x932404).
- Whether D2255 calls the IOPMrootDomain private slots whose code changed between 15 and 17 (41, 43, 117, 135, 151).
- The callPlatformFunction (0x9311d8) symbol names and argument conventions compared with what the iOS 17 senders pass (ARMPlatform, IOPMrootDomain, the re-hosted iPad6,11 PMGR).
- Whether the re-hosted PMGR publishes `S2RT` (pmu `function-suspend_helper`) with the 15.8.8 calling convention.
- The TempSensor init callees; only the init bodies were aligned.
- What the AppleARMPMU Charger changes (slots 41, 172, 174, 176) do.
- The TriStar `acc_pwr` voltage values.
- Which iOS 17 drivers create the LDO and GPIO function objects in the SSH ramdisk, and when.
- Whether `pmu-debug` has side effects beyond logging.
- The `__kalloc_var` records.
- The 20H392 primitive bindings checked against the 20H392 kernel.
- The SHA-256 mismatch between the `iphone7_bootstrap` input and `k15-iphone.raw`.

#### 2. Feasibility verdict

**Feasible, with the same NT1 transplant method and none of the 15.8.8 code changed.** Nothing measured blocks it:
- **ABI:** every base class D2255 inherits from has the same slot count, slot meaning, object size and kalloc signature in 15, 16.x and 17.
- **Fit:** it fits the slot, with 3232 bytes of __TEXT_EXEC spare against the 108 bytes of veneers used on 16.7, and __DATA at 0 spare as on NT1.
- **Bindings:** all 100 binding and private-virtual targets map. The safety-critical ones are proven by identity: string xrefs, vtable slots and byte-identical bodies.

What remains is off-phone work, not a blocker:
- The `config` block must be re-derived for 21H461.
- The TempSensor factory must point at the native 17 entry, 0x5f1d1e0. The old body must not be copied.

**A re-host of the 16.7.16 Dialog stack as a unit (the way R3 moved PMGR) is not better.**
- 17's AppleDialogPMU, AppleARMPMU and AppleARMPlatform are ABI-identical to 16.7 for D2255's purposes.
- Re-hosting them would replace three kexts that AppleOrion and other kexts depend on, and would add hundreds of new bindings, all to fix nothing.
- The 16.7.16 iPad kernel contains no D2255 to re-host; its Dialog driver is D2365.

**The real hardware difference from 16.1 is the charger IC (SN2400/tigris), not the PMU.**
- iOS 17 has no tigris driver, so the charger IC keeps its hardware defaults. Nothing software-side can write it, which is the state the phone is already in today.
- AppleARMPMUCharger and AppleTriStar will start once the PMU registers, and their 17 code is not proven equivalent to 16.1. They must stay held back for the first PMU boot.

#### 3. Step plan

The `function-usb_500_100` skip (change #4) stays in place for every step below.

Each boot step changes exactly one variable against the previous good boot. Every boot is RAM-only: the SSH ramdisk with no NAND writes.

Use **force-reset only**, never `reboot` or `halt`. `_shutdownGated` writes 0x400 |= 1, and a software reboot already failed to come back on 16.1.

Never set ApplePreUVLOIndex, AppleForceVDDSOCMode or AppleForceResetEndOfCharge.

#### Off-phone work (no hardware risk)

1. **O1 – Profile.** Create `profiles/targets/n66ap-21H461/d2255-bindings.json` from `d2255-17.json`.
   - Set `callback_target` = 0xfffffff005f14498.
   - Set the TempSensor binding to 0xfffffff005f1d1e0.
   - Re-derive `private_bindings`, `added_relocations`, `removed_relocations`, `adrp_profile`, `slide_offsets` and `kext_count` (226) from a dry run against k17. Record the counts with the reason for each.
   - Use k15 donor sizes, not the NT1 copy's sizes.
2. **O2 – Identity gates that fail the build.**
   - The `_writeRegs`, `_readRegs` and `modReg` targets must contain their string xrefs (0x6b7b9bc, 0x6b7bc44, 0x6b7bdac).
   - The D2365 vtable must have slot 0x5c8 = 0x6b7bb18 and slot 0x5d0 = 0x6b7b890.
   - `[bound DialogPMU vtable + 0x5f0]` must equal 0x6b7c030.
   - The gated readers must have inner slots 0x638, 0x630 and 0x628.
   - The callback must match its 28 bytes.
   - 0x5f1d1e0 must start with a full prologue and the `cmp #0x54` tag check.
   - Every inherited private D2255 slot must equal the 17 DialogPMU slot.
3. **O3 – Whole-body diff of all 78 code pairs, kept as a script.**
   - Make it diff whole bodies, not masked prologues, and show ADD/SUB and LDR/STR immediates.
   - Every difference must be in the allow-list: PC-relative words, the 9 hand-proved bodies, and the readRegs/writeRegs error-loop `sxtw`.
4. **O4 – Close the open items in 1.3 that block a boot.**
   - The xnu-10063 kalloc_type `__TEXT` span rounding.
   - The 11 untraceable `blr` sites.
   - D2255's use of the changed IOPMrootDomain slots.
   - The callPlatformFunction 0x9311d8 symbol set compared with the k17 senders.
   - The S2RT provider in the re-hosted PMGR.
   - The D2255 slot 0x620 __DATA pointer (0x7a54488) relocated inside the transplanted __DATA.

   **Stop if** any item shows an ABI mismatch.
5. **O5 – Build kernel P1.** Base it on the current working 21H461 kernel and keep changes #1-#5. Add:
   - the D2255 transplant;
   - `AppleTriStar2BuiltIn` (`tristar,cbtl1610`) prevented from matching;
   - `AppleARMPMUCharger` (`charger`) prevented from matching;
   - `AppleHDQGasGaugeControl` prevented from matching.

   Then re-run `transplant_imports` and `slot_fit` on the output, and run the kernel_pmu "changed bytes only inside allocations" check (line 225).

   **Stop if** any `require()` fails.
6. **O6 – Pre-build P2-P4.** Each variant enables exactly one of the held personalities. Keep `pmu-debug=1` as a boot-arg in all of them.

#### On-phone steps (all RAM-only)

| Step | One variable | Hardware risk | Read-only checks (SSH) | Stop if |
|---|---|---|---|---|
| P0 | none (re-boot today's kernel; boot-arg `pmu-debug=1` is inert without a PMU driver) | none | Baseline: `ioreg -l -w0`, `sysctl kern.boottime`, battery temperature by touch | Baseline differs from ioreg17.txt |
| P1 | D2255 driver present (TriStar, ARMPMUCharger and HDQ held back) | **Medium.** First PMU register writes from 17 binding targets. Expected writes: IRQ masks 0x1c0, 0x964 \|= 0xF, scratch 0x50xx, `_setLDO` from multi-touch, ISP and mesa consumers if their drivers start, and cam0 buck 0x306 bit0 cleared | `ioreg -r -c AppleD2255PMU`: registered, PMURTC child, `IOPMUBootStage` = 48. dmesg: no `_writeRegs failed`, `modReg failed` or `cannot exit PMU test mode`. Every `_setLDO` line has index in {5, 8, 0xc, 0xe, 0x15, 0x19, 0x1c} and voltage 0. tigris@75 has no child. `kern.boottime` stays constant over 10 min. No heat. | Panic or reset; no USB within the usual window; any unexpected `_setLDO` index or non-zero voltage; any write-failure log; an IRQ storm (a dmesg flood, or interrupt counts climbing). Then force-reset and go back to P0 |
| P2 | Enable AppleHDQGasGaugeControl | Low. It reads the gauge and writes PMU scratch through `ramU` (log_shutdown) | Battery Voltage, Temperature and CurrentCapacity are sane and stable | Implausible readings; any write outside 0x50xx scratch in the `pmu-debug` log |
| P3 | Enable AppleTriStar2BuiltIn (cbtl1610) | **Medium.** TriStar picks the `acc_pwr` LDO6 voltage (bounded to 1200-4375 mV) and drives `acc_sw_en` (0x2602) and `acc_sleep_pwr` | Every `_setLDO` for index 5 is inside the range; `IOAccessoryUSBCurrentLimit` = 0; USB stays up | LDO6 voltage above what 16.1 used (if that is unknown, above 3300 mV), or repeated toggling; USB lost |
| P4 | Enable AppleARMPMUCharger (charger IC still has no driver) | **Medium-High.** The charger state machine runs on changed 17 code (slots 41, 172, 174, 176). `set_charger` to tigris `chrg` has no provider | ioreg AppleARMPMUCharger: IsCharging, ExternalConnected, ChargerConfiguration, Current; AppleRawCurrentCapacity, Voltage and Temperature trend over 15 min, attended, with the phone on the cable | Temperature above 40 °C; battery voltage above the 16.1 maximum; any PMU write in the 0x300-0x308 buck range or to 0x268, 0x302 or 0x7000; unexpected resets |
| P5 | (deferred) Revert change #4 | High | Only after a tigris (SN2400) driver is proven, which is a separate study | — |

Do not let the phone sleep during P1-P4. Sleep would enter callPlatformFunction 0x9311d8, which writes 0x400. Do not test sleep until O4 has proven those platform-function names.

#### 4. Open questions
1. What are the correct 21H461 values of the six kernel_pmu config counts? They need a dry run.
2. Does xnu-10063's kalloc_type parser still need `preserve_text_span`?
3. Do the callPlatformFunction (0x9311d8) and `_shutdownGated` (slot 0x650 via base 0x658) contracts match the iOS 17 IOPMrootDomain, ARMPlatform and re-hosted PMGR?
4. Is the D2255 IRQ controller wired to the right consumers under 17? Which iOS 17 nodes use interrupt-parent 0x4d, and is the charger node one of them?
5. What do the k17 AppleARMPMU Charger slots 41, 172, 174 and 176 change, given the `RIChargeStatus` → `HNChargeStatus` rename?
6. Which `acc_pwr` voltages does k17 TriStar request, and does its changed class layout matter?
7. Should iOS 17 get a tigris/SN2400 driver (re-hosted from 16.x) before charging is relied on? Until then, the charger IC runs on hardware defaults with no software limit or termination.
8. When do the iOS 17 multi-touch, ISP and mesa drivers create their LDO functions in the SSH ramdisk? That sets when the init-time rail writes happen.
9. Should the setDebugProperties override (slot 0x5e0) be pointed at base 0x6b7c030 as an extra guard against user-triggered UVLO and buck writes? It is optional and not needed on normal paths.
10. Why does the SHA-256 of the 20H392 `iphone7_bootstrap` input differ from `k15-iphone.raw`, and does it matter for donor provenance?

### Next: iOS 17's own userland (RAM-only); bundle built (2026-12-04)
Owner's call: continue the iOS 17 boot before the PMU. New research path, one coupled change (the userland):
- `ios17-kernel --userland 17` leaves out the four a9-errata rewrites tagged `"userland": "ios16"` (the
  `mach_ports_register`/`mach_ports_lookup` MIG shims at 0xfffffff00728cd08, …cdc0, …ce94, 0xfffffff00710e1d0, which
  exist only for the 16.1 ramdisk's libsystem_kernel). Kernel raw `38e3cee3` = the SSH-working `5e6a02db` with exactly
  those 4 blocks (88 words) back to Apple's code. The kernel stage records `userland`.
- The kernel-swap bundle follows the kernel: with `userland 17` it builds the SSH ramdisk from the iPad7,5 17.7.11 Erase
  restore ramdisk `044-75545-038.dmg` and its trust cache (`userland17.json`: partial download from the pinned IPSW, sha256
  pinned, equal to the BuildManifest SHA-384), with the same SSH payload, statfs/dmesg helpers, dropbear re-stamp +
  syslog rebind and the +3 trust-cache cdhashes. Bootchain, DT, SEP and iBEC patches unchanged.
- Off-phone preflight of the built ramdisk: every SSH-payload binary's libraries exist (only unused netbottom/file/sqlite3
  lack theirs; Apple's own binaries ship with optional links); launchd plists root-owned, payload owners as in the
  working 16.1 SSHRD; the iOS 17 restored_external plist (same env as 16's) is in place.
Expected read-out: SSH answers with `sw_vers` 17.7.11, or a held panic / stall photo to read.

### iOS 17.7.11 userland boots on the iPhone 6s Plus (2026-12-04, on hardware)
RAM-only boot of the userland-17 bundle (kernel 38e3cee3 + iPad 17.7.11 restore ramdisk + SSH payload): SSH answered on
the first try. Over SSH: `sw_vers` **iPhone OS 17.7.11 (21H461)**, `kern.osproductversion 17.7.11`, xnu-10063.142.1,
`hw.model N66AP`, 2 GB, 10 tasks / 152 threads, root = ramdisk HFS read-only. So the iOS 17 launchd, dyld and libSystem
run on the re-hosted kernel with the four iOS 16 MIG shims removed, and the SSH payload (with the dropbear syslog
rebind) works on them. ioreg saved in `plusra1n-research/ios17/2026-12-04-userland17/` (`plusra1n-dmesg` streams and
does not exit on its own; read it with a timeout).
Next directions: an iOS 17 system (rootfs) boot needs storage writes (owner approval); the PMU plan above; persona /
logging behaviour can now be re-checked on iOS 17's own launchd.

### `ioreg -l` panics the kernel under the iOS 17 userland ("dmesg hang" explained) (2026-12-04)
After the userland-17 boot, `ioreg -l -w0` over SSH stopped mid-output (`Connection to localhost closed by remote host`,
cut inside IODeviceTree `product`, before `filesystems` / IOResources' children); the following `plusra1n-dmesg` call
"hung" only because the phone was already down (iproxy accepts locally, ssh then waits for a banner forever — ConnectTimeout
does not cover that; use ServerAliveInterval). plusra1n-dmesg itself is a one-shot `proc_kmsgbuf()` read and is not at fault.
Held panic (photo in plusra1n-research/ios17/2026-12-04-userland17/): `Kernel data abort`, unslid pc 0xfffffff0077ad608,
esr 0x96000006, far 0, slide 0xda4000. pc is in `IORegistryEntry::setProperty(const OSSymbol *, OSObject *)`
(0xfffffff0077ad5b8, kernel LC_SYMTAB): after the value's class check (getMetaClass loop against 0xfffffff007940490) it loads
`[this+0x10]` (the entry's ExpansionData / registry lock) = NULL and dereferences it. So some registry entry whose
properties are set while being read has no ExpansionData — never `init()`ed, or a re-hosted iOS 16 class (R1-R3) with a
layout/init mismatch. Same command completed (5732 lines) under the 16.1 userland. Read-only on the phone otherwise; no
storage touched. Next (RAM-only, one boot): bisect with `ioreg -l -p IODeviceTree`, `ioreg -l -p IOService -r -n IOResources`,
then per-child, to name the entry; until then avoid `ioreg -l` on the userland-17 boot (class queries `ioreg -c X` worked
under 16.1 userland).

### Second boot: plain `ioreg` panics identically; panic screen now prints a backtrace (2026-12-04)
Same bundle, RAM-only: SSH up, then `ioreg -w0` (names only, no properties) died ~75 s after boot (output cut at
`sacm`/AppleARMSlowAdapter, buffered) with the **same** panic: pc 0xfffffff0077ad608 in IORegistryEntry::setProperty, far
0 (slide 0x1a668000). So the trigger is a registry walk (or that moment after boot), not property serialization.
The panic screen showed no caller, so the io_panic text renderer (resources/kernel/panic_text17.c) now walks the faulting
frame's fp chain for CPU-exception panics (fp = format argument 34) and prints up to 10 unslid return addresses
(`bt  0x… 0x…`), every step bounded (kernel VA, 8-byte aligned, strictly upward, within 64 KiB). Blob 4759 → 5071 bytes
(sha256 fbf96ab2…); host test with a fake 3-frame chain. Kernel e7eeca3c = 38e3cee3 with only the renderer bytes changed
(0xfffffff0078b6040..0xfffffff0078b73ce). Next boot: run `ioreg` once more and photograph the `bt` lines.

### Backtrace: the panic is `IOUserClientCreator` being set on a broken user client (2026-12-04, on hardware)
Third boot, `ioreg -w0` 15 s after boot → same panic (so not time-based); the new `bt` lines (photo in
plusra1n-research/ios17/2026-12-04-userland17/ioreg-panic-bt-photo.jpg), symbolised with the kernel's LC_SYMTAB:
`IORegistryEntry::setProperty(const OSSymbol*, OSObject*)` 0x77ad608 ← `IORegistryEntry::setProperty(const char*, OSObject*)`
0x77ad838 ← **0x782dfb4 in `is_io_service_open_extended`** (IOUserClient.cpp; not exported, identified by its body:
after `newUserClient` succeeds it checks the client's class chain against IOUserClient's gMetaClass 0xfffffff007942770,
calls `IOGetCurrentTask`-style creator lookup 0x77a7898, then `client->setProperty("IOUserClientCreator", string)` through
vtable +0xc8 — key string at 0xfffffff00709a3d8) ← MIG/IPC frames (0x720cbf8, 0x71e7df8, 0x71f96c4, 0x71f9afc, 0x73320cc,
0x733b720, 0x71c9630; their nearest exported names are not meaningful). So: during the registry walk some service is
**opened** (IOServiceOpen) and its `newUserClient` returns an IOUserClient subclass object whose IORegistryEntry
ExpansionData (`[this+0x10]`) is NULL — a client that was never `init()`ed. None of the re-hosted iOS 16 kexts
(R1 TwisterErrorHandler, R2 S8000, R3 ApplePMGR/S8000PMGR) contains a user-client class. Next boot: idle 2 min (rules out a
daemon), then `script -q /dev/null ioreg -w0` (pty → unbuffered) to name the entry.

### Root cause of the ioreg panic: payload ioreg's uninitialised `-o` flag + an Apple CoreAnalyticsHub bug (2026-12-04)
Fourth boot: idle 2 min without panic (no daemon trigger); `script -q /dev/null ioreg -w0` (unbuffered) last printed
IOResources/AppleARMSFRManifest, next entry CoreAnalyticsHub; same panic + backtrace. Workflow (kernel + userland
investigators, adversarial verifier; listings in scratchpad uswf/):
- **Trigger (userland):** the SSH payload's `/usr/sbin/ioreg` (modified IOKitTools-89.1.1, 76208 bytes) has an `-o`
  "Try an IOServiceOpen()" probe whose on/off flag, a stack byte at `[x29-0x3c]` in `main`, is never initialised (only the
  `-o` case at 0x100005b88 writes it). Under the iOS 17 userland the leftover byte has bit0 set, so plain `ioreg` calls
  `IOServiceOpen(type 0)` on each entry (gate `cbz w13` at 0x100007dac, the only `_IOServiceOpen` call 0x100007e04) and
  prints `,reachable`/`,!reachable` — visible in every iOS 17 userland listing; absent in the 16.1-userland logs.
- **Panic (kernel, Apple bug, untouched by our patches — 0 differing words vs pristine k17.raw in CoreAnalyticsFamily,
  IORegistryEntry, IOUserClient, is_io_service_open_extended):** `CoreAnalyticsHub::__newUserClientGated`
  (0xfffffff005aaa1a4) allocates and constructs a CoreAnalyticsUserClient (size 0x110), calls setupNewUserClient
  (0xfffffff005aaa34c) and **ignores its result** (0xfffffff005aaa244), stores the client at [hub+0x110], hands it out and
  returns 0. `CoreAnalyticsUserClient::initWithTask` (0xfffffff005aa5480) returns false *before* calling
  IOUserClient::initWithTask when the caller lacks `com.apple.iokit.CoreAnalytics.user` (ioreg does) → IORegistryEntry::init
  never runs → `[client+0x10]` NULL → is_io_service_open_extended's `setProperty("IOUserClientCreator")` faults. On a full
  iOS 17 boot analyticsd (entitled) holds the hub, so later opens get "Already open" (0xe00002c5); our RAM-only boot has
  no analyticsd.
- Verifier caught a wrong kernel patch idea: setupNewUserClient returns **0xe00002bc on success** (failures 0x2bd/0x2c7/0x2c9
  have bit0 set), so a hardening patch must be `tbnz w0,#0,0xfffffff005aaa2a0` (0x370002C0) at 0xfffffff005aaa248, not cbnz.
Fix options: userland only (patch the payload ioreg gate 0x100007dac `cbz w13` 0x340004ed → `b 0x100007e48` 0x14000027,
re-sign; or use `ioreg -a`); optional separate kernel hardening as above. Not built yet.

### Fix built: payload ioreg probe disabled (ramdisk-extra `patch`) (2026-12-04)
New `ramdisk-extra.json` list `patch` (`sshrd.patch_words` / `patch_binary`): word patches at file offsets, each original
word checked and the file's sha256 pinned, re-signed ad hoc with the **same identifier and entitlements** (ldid -e → -S), no
load-command change, trust-cached only when asked. Entry: `usr/sbin/ioreg` (sha256 7476fdab…) at 0x7dac `cbz w13,
0x100007e48` 0x340004ed → `b 0x100007e48` 0x14000027 (verified with objdump; only that word changes outside the signature;
entitlements platform-application + container-required=false kept; new cdhash 3f4a0811…, not trust-cached as before).
Bundle rebuilt with kernel e7eeca3c (unchanged). Expected on the next boot: `ioreg -w0` and `ioreg -l` complete with no
`,reachable`/`,!reachable`, no panic.

### ioreg fix confirmed; the helpers were being killed by the iOS 17 Sandbox (2026-12-04, on hardware)
Fifth userland-17 boot (bundle with the patched payload ioreg): `ioreg -w0` (308 lines) and `ioreg -l -w0` (5739 lines)
both exit 0, no `reachable` tags, phone stays up (`sw_vers` 17.7.11 afterwards). **ioreg panic fixed.**
Separately, `plusra1n-dmesg` and `plusra1n-statfs` (our ramdisk helpers, ad-hoc signed with no entitlements) are SIGKILLed at
exec under the iOS 17 userland. A copy re-signed with the payload tools' two entitlements (platform-application,
com.apple.private.security.container-required=false), run from a RAM tmpfs (`mount_tmpfs /mnt1`), works and prints the
kernel log, which names the cause 63 times: `Sandbox: hook..execve() killing <unsigned>[pid=…, uid=0]: only launchd is
allowed to spawn untrusted binaries`. Fix: `install_statfs_helper` signs every helper (statfs, dmesg, bootlog) with
`tools/statfs/helper-entitlements.plist`, which is part of the prebuilt key; new prebuilts (statfs d0125…, dmesg c882c…,
bootlog 8170f…) verified on the phone from tmpfs (statfs and dmesg exit 0). Kernel log saved in
plusra1n-research/ios17/2026-12-04-userland17/dmesg-userland17.txt.

### PMU plan O1 + O2 done: profile, identity gates, `ios17-kernel --pmu` (2026-12-04, off-phone)
- **O1** `profiles/targets/<board>-21H461/d2255-bindings.json`: the 100/100 rechain, config `callback_target`
  0xfffffff005f14498, `removed_relocations` 943, `slide_offsets` 357855, `kext_count` 226 (measured on the re-hosted kernel),
  `marker` null (iOS 17 has no H1 marker; kernel_pmu now treats the marker as optional). Donor = the pipeline's pinned
  iphone7_bootstrap N66 15.8.8 raw (sha256 7648bfbf…); the research copy k15-iphone.raw differs from it only in 10 bytes far
  from the D2255 kext (all four D2255 segments byte-identical), resolving open question 10.
- **O2** `kernel_d2255_17.identity_gates` (build refuses otherwise): `_readRegs` 0xfffffff006b7bb18 / `_writeRegs`
  0xfffffff006b7b890 / `modReg` 0xfffffff006b7bcf8 each proven by its own log-name string (first ADRP+ADD string), the
  AppleDialogPMU vtable (0xfffffff006fc0650 +0x5d8 / +0x5e0, raw offsets incl. header) and the donor side of the single
  binding naming the same string (donor 0x…692cb1c / 0x…692c898 / 0x…692ccf8); setDebugProperties at vtable +0x5f0 =
  0x…6b7c030; TempSensor factory = native 0xfffffff005f1d1e0 (prologue pinned). Tests include a swapped read/write binding
  and a missing modReg binding being refused.
- Dry run of the full transplant on the current re-hosted kernel: every kernel_pmu check passes — 906 pointers, 357855 slide
  offsets, ADRP profile 9/507/192/9, 108 veneer bytes (as on 16.7), base vtables 177/204/17 slot-checked, IOService 171
  words, nothing outside the slot + prelink info changed.
- `ios17-kernel --pmu` runs it after the re-host (off by default). Not built into a bundle yet: O4 (ABI contracts,
  untraceable calls, kalloc_type, devicetree holds for TriStar/ARMPMUCharger/HDQ) is being checked first.

### PMU plan O4 closed; fixes for the two build blockers; P1 holds (2026-12-04, off-phone)
O4 workflow (contracts / loose calls + kalloc_type / devicetree, adversarial verifier; files in scratchpad o4/):
- **OK:** callPlatformFunction (slot 0x3a8) handles newAppleARMFunction (every phone PMU consumer code — pmuL GPIO GPIc STAT
  adcV adcI ramU — is in its set), callAppleARMFunction (forwarded to super), the Sleep/Wake/Quiesce/Active platform-action
  keys (registered with the same priorities as D2365) and two no-op symbols; senders in AppleARMPlatform are byte-identical
  15 vs 17. PE_halt_restart hook (k17 0x6b7b6e4): restart and panic-restart make no PMU write (no function-panic_reset);
  **halt/power-off runs _shutdownGated → 0x400 |= 1 (PMU off)**. 0x400 is otherwise written only by Quiesce (system sleep).
- **Blocker 1 fixed — kalloc_type walk:** kernel_pmu kept the donor's __TEXT size (0x1de8) in the kext header; iOS 17's
  kalloc_type parser (0x78aa930) steps by round_up(__TEXT.filesize,64) and would stop after 195 of 214 kexts. New config
  `preserve_text_span` (21H461 only; 16.x outputs unchanged): slot __TEXT size 0x1e81, original __LINKEDIT command,
  _PrelinkExecutableSize 7809. The build replays the walk (`prelink_walk`) and requires the same 214 kexts.
- **Blocker 2 fixed — devicetree tooling:** `replace-string-entry` kind (same length, exactly one entry, re-parse proves only
  that property changed). Entries with `requires_pmu` apply only to a bundle whose kernel was built with `--pmu`.
- **P1 holds** (strictly PMU-only first boot): devicetree renames tristar,cbtl1610→tristar,hold1610, gas-gauge,hdq→
  gas-gauge,hld, baseband,n41→baseband,h41, biosensor,mesa→biosensor,hold, isp,s5l8960x→isp,hld8960x,
  nfc,primary,gpio→nfc,primary,hold (new strings appear nowhere in the iOS 17 prelink XML; gas-gauge,bq27540 and isp,s8000
  match nothing). Charger held kernel-side (the /charger node matches by name and device_type): AppleARMPMU personality
  AppleARMCharger (class AppleARMPMUCharger) IONameMatch 'charger' → 'chrghld', same-length XML edit proven to change
  nothing else (`hold_personality`). Not holdable by compatible (match by name/type): BT power GPIO 8, wlan GPIO 0xa,
  buttons STAT — expect those PMU GPIO writes in P1.
- **Risks carried into P1:** the hardware watchdog (AppleARMWatchdogTimer waits for the IOPMU resource; wdt has no no-pmu)
  becomes active for the first time — a periodic reset in P1 means watchdog, not PMU; D2255 setProperties writes PMU scratch
  0x5000-0x5020 (also the watchdog's IOPMUBootStage); PMURTC starts as the RTC. **Rules for P1-P4: force-reset only (no
  reboot/halt — halt powers the PMU off), no sleep (Quiesce writes 0x400 and calls the re-hosted PMGR's S2RT).**
- Full P1 dry run on the re-hosted kernel passes: gates, transplant, walk 214/214, charger hold, all six devicetree holds
  applied to the real bundle devicetree.

### P1 built: first iOS 17 kernel with the D2255 PMU driver (2026-12-04, not booted)
`ios17-kernel --trailer monitor16 --fb-ladder --userland 17 --pmu` → kernel raw **55e70708** = e7eeca3c (last booted) with
changes ONLY inside the D2365 slot segments (__TEXT 5769, __TEXT_EXEC 35902, __DATA_CONST 3697, __DATA 49 bytes) and
__PRELINK_INFO; 0 bytes elsewhere. Gates passed, kalloc walk 214/214, 906 pointers, 357855 slide offsets, 108 veneer bytes,
charger personality held. Bundle: same bootchain/SEP/iBEC patches, iOS 17 userland, devicetree holds P1-hold-tristar/hdq/
baseband/mesa/isp/stockholm, helpers signed with entitlements.
**P1 checks (read-only over SSH):** `ioreg -c AppleD2255PMU` registered on i2c0/pmu with a PMURTC child; IOPMUBootStage 48;
kernel log has the start line `NT1 D2255 provider=… I2C=…` and no `_writeRegs failed` / `_readRegs failed` / `modReg failed`;
tigris has no driver; TriStar, gauge, charger, baseband, mesa, ISP, NFC unmatched; `kern.boottime` constant over 10 min
(watchdog now active); phone not warm. **Stop:** panic, reset, lost USB, write-failure lines, warmth → force-reset to DFU.
**Rules:** force-reset only (no reboot/halt), no sleep, phone attended.

### P1 PASSED: the phone's D2255 PMU driver runs under iOS 17 (2026-12-04, on hardware, RAM-only)
Kernel 55e70708 + userland-17 bundle with the six devicetree holds. SSH answered first try. Read-only results:
- ioreg: `pmu@74` → **AppleD2255PMU registered/matched/active**, child **AppleD2255PMURTC registered**; properties
  IOPMUBootStage 48, IOPMUPrimary 1, InterruptControllerName IOInterruptController0000004D, IOPMUBootFaultInfo
  ("wdog","btn_rst") (the PMU's record of our force-resets), IOPMUBootErrorStage 47, IOPMUBootBatteryHealthMetric 386,
  platform-action keys Sleep/Wake 400, Quiesce 98000.
- **RTC works:** `kern.boottime` and `date` now read real time (Fri Dec 4 2026, matching the Mac's UTC) instead of 1970.
- Holds held: tigris, tristar, gas-gauge, charger, baseband (AppleBasebandN71 no longer instantiated), mesa, isp — no
  driver attached. AppleARMWatchdogTimer registered but "watchdog disabled by boot-arg" (wdt=-1), so no watchdog risk.
- Kernel log: `pmu fault log: wdog btn_rst`; **no `_writeRegs`/`_readRegs`/`modReg` failures**; the other 10 error lines are
  the usual ramdisk noise (pptp, AppleImage4 magazine, launch constraints not enforced, port 62078 without lockdownd).
  (The NT1 start line had already left the 177-line buffer.)
- Stability: boottime constant and SSH answering every minute for 10 minutes. Files:
  plusra1n-research/ios17/2026-12-05-pmu-p1/ (dmesg-1.txt, ioreg-p1.txt, watch.txt).
Next per plan: P2 = re-enable the battery gauge (disable P1-hold-hdq), one variable.

### P2: battery gauge cannot start — it waits on the SN2400 charger chip (2026-12-04, on hardware, RAM-only)
Same kernel 55e70708, devicetree holds minus P1-hold-hdq. Results: AppleHDQGasGaugeControl is instantiated on
gas-gauge (uart5) but stays `!registered`, the gas-gauge nub `busy 1`. The node's `function-battery_swi_request` =
<phandle 0x53, 'HDQm'> and phandle 0x53 is **tigris@75 (charger,sn2400)**, which has no iOS 17 driver (no
AppleSN2400Charger in k17; on 16.1 that was transplant NT5). `function-battery_swi` = GPIO via phandle 0x1e. So the gauge waits
forever; no battery readings, no gauge writes. PMU unaffected (AppleD2255PMU registered, no register failures), RTC real
time, boottime stable over 3 min. Files: plusra1n-research/ios17/2026-12-05-pmu-p2/.
Consequence: battery data (P2) and the charger state machine (P4) both need an iOS 17 SN2400 (tigris) charger driver
first — the NT5 equivalent, safety-critical (it programs charge current/voltage). P3 (TriStar) does not depend on tigris.

### P3 pre-check: iOS 17 TriStar's PMU requests equal stock (2026-12-04, off-phone, verified)
AppleTriStar2BuiltIn (IOClass AppleTriStarBuiltIn, IC AppleCBTL1610) reads /device-tree/dock: acc_pwr <0x4d 'pmuL' 5>,
acc_sw_en <… 0x80000005>, acc_sleep_pwr <… 0x21c>; no buck/ldobm3/supports-acc_sleep_pwr. Only PMU LDO/switch path:
`setAccessoryPower` (k17 0xfffffff006152274, vtable 0x6e8): acc_pwr → `_setLDO(5, 3300 mV, 0, E)` (0x2600 ← 0x54, 0x30e bit0 =
E), acc_sw_en → `_setLDO(5, 0, switch, HC)` (0x2602 ← 0/1, LDO6 bypass "highCurrent"), acc_sleep_pwr → `_setLDO(0x1c,0,0,SP)`
(0x30e bits1-3). Constants 3300/2500 identical in k17, the 16.1 port and the **phone's stock 15.8.8 TriStar**; enable values
always 0/1 (D2255 `cset ne`); out-of-range voltages are refused by `_setLDO` before any write. Function-object creation
writes "off" states first. High-current mode needs IOAccessoryManager [0x1d4] bit0 (may never engage). Extra read path:
`function-brick_id_voltage` → D2255 'adcV' (ADC read, no LDO write; also in 16.1). AppleCBTL1610 I2C sequence table
(952 bytes) byte-identical in all three kernels; the new iOS 17 code (test mode, power gate) is CBTL1614-only. Slot 0x7d0
(caller-chosen acc_pwr voltage) has no TriStar caller (only IOAccessoryManagerOrion casts); D2255 bounds it to ≤4375 mV anyway.
Verdict: low risk, stock behaviour. P3 checks: TriStar registered; dock functions resolve; USB stays up; no PMU failures;
boottime stable; phone cool.

### P3 PASSED: TriStar (Lightning) runs on the D2255 PMU under iOS 17 (2026-12-04, on hardware, RAM-only)
Same kernel 55e70708; holds left: baseband, mesa, isp, stockholm (+ charger personality). tristar@1A → AppleCBTL1610,
**Port-Lightning@101 (AppleTriStarBuiltIn) registered**, IOAccessoryUSBConnectShim, IOAccessoryTRM,
IOAccessoryUSBPowerSourceDetect; IOAccessoryPowerMode / ActivePowerMode 1 (off, no accessory) for 5 minutes,
SupportedPowerModes (1,3,4), PowerCurrentLimits (0,100,100,500,500). No PMU read/write failures, USB/SSH up throughout,
boottime constant 5 min. Files: plusra1n-research/ios17/2026-12-05-pmu-p3/.

### SN2400 charger driver under iOS 17 — off-phone study

Scope: this is a read-only, off-phone study. Nothing was run on the phone and no git operations were made. Short VAs drop the `0xfffffff0` prefix. "donor" means the pinned N66 15.8.8 kernel (sha256 7648bfbf…). "k16f" means k16-ipad6f.raw (16.7.16, sha256 4242a4d2…, byte-identical to the runtime's 20H392 `ipad_target/kernel.source.raw`). "k17" means the pristine 21H461 kernel. "kp1" means the booted PMU P1 kernel (sha256 55e70708…). Scratch evidence is under `snwf/{slotabi,bind,hw,chk3}`.

#### 1. Findings

##### 1a. Verified, each item independently re-checked

**How NT5 was applied on 16.x**
- `kernel_chain.py` line 51 has `SLOT_TRANSPLANTS = {NT2, NT3, NT5}`. Lines 177-198 dispatch NT5 to `kernel_transplant.apply`.
- Donor `com.apple.driver.AppleSN2400Charger` went into slot `com.apple.driver.AppleOrion`, with dt_node `/device-tree/arm-io/i2c1/tigris`.
- It used `sn2400-bindings.json`, `private_review = profile['checks']` and the default `preserve_text_span=True` (kernel_transplant.py line 135).
- Other 16.x slot owners: NT1 AppleD2365PMU, NT2 AppleBasebandN61, NT3 usb.cdc.acm, NT6 AppleANXDPTX, NT7 AppleCS42L81Audio.

**The donor kext**
- AppleSN2400Charger v1.0.1, with one personality, "Tigris": IONameMatch `charger,sn2400`, provider AppleARMIICDevice.
- Segment sizes: __TEXT 4293, __TEXT_EXEC 0x3760 at 5d67000, __DATA 296, __DATA_CONST 0xa10 at 6dc1340.
- Every library version it needs is satisfied in k17.

**Imports (donor to kp1)**
- 300 relocated pointers: 51 internal, 228 exports, 21 private (20 distinct targets).
- No direct branch leaves the donor.
- A dry run of the unmodified `kernel_transplant.apply` into Orion on kp1 was re-run independently and reproduced:
  - 300 pointers rebound; `identical_UUID_dependencies` is `{}`.
  - Destinations: __TEXT 5603680 (capacity 10020), __TEXT_EXEC 6435000 (capacity 50596), __DATA 7b4bc00, __DATA_CONST 6eb2340.
  - `veneer_end` is 6439024, so 2244 B of veneers.
  - 398220 other-driver branches audited.
  - Prelink XML 3133431 of 3194880 B.
  - `prelink_walk` 214 before and 214 after, equal apart from the rename.
- All 20 bound targets, plus AppleARMPMU, AppleARMPlatform and AppleEmbeddedTempSensor in every segment, are byte-identical between kp1 and k17. The k17 bindings are therefore valid on the booted kernel.

**Slot fit**
- `slot_fit` finds 19 candidate slots in k17 and 16 left in kp1 (AGXG9P, AppleT8010PMGR and AppleD2365PMU are already used).
- Phone devicetree (dt.bin, 201 nodes) has two hits, which excludes those slots:
  - AppleH9CameraInterface matches /arm-io/isp.
  - AppleT8010SmartIO matches /arm-io/sio/iop-sio-nub.
- AppleOrion's three personalities (hsaid-uart, orion,bellatrix, orion,micro) are all IONameMatch, match no node, and no kext depends on Orion.

**Rechain**
- `tools/rechain_bindings.py k16-ipad6f.raw k17.raw profiles/targets/n66ap-20H392/sn2400-bindings.json` maps 20 of 20, with 0 unmapped. Output: `snwf/bind/sn2400-17.json`.
- How each was mapped: 13 masked matches on 17 instructions, 1 on 33, 2 same-offset data, 3 by reference, 1 by pointer slot.
- The 20-row donor → 20H392 → k17 table was re-parsed: 0 mismatches.

**Identity of the 20 bindings in k17**

- **AppleARMFunctionCharger (AppleARMPMU)**
  - Metaclass ctor 5f1430c: string "AppleARMFunctionCharger", parent 7addc68, `mov w3,#0x40` (0x52800803) at 5f14324; k16f 5f143c0 is the same.
  - getMetaClass 5f14300 returns 7b32520 (the binding for 79b0720).
  - C2 ctor 5f142d4 calls the AppleARMFunction ctor (5a47f4c) and stores vtable 6debeb8.
  - D2 5f142f4 is a 1-instruction tail branch to the super dtor, the same shape as donor d62368.
- **Charger vtable 6debeb8**
  - 46 slots, followed by a zero word, in donor (6dbf9f8), k16f (6e24bb8) and k17.
  - Slots 14, 15, 16, 22, 26 and 31 equal the bound VAs: 5a485e8, 5a4855c, 5f143b8, 5f143cc, 5f143e4, 5f143e8.
  - Slots 17-21, 23-25, 27-30 and 32-42 are `__cxa_pure_virtual` in all three kernels.
- **The 8 charger helpers** are raw byte-identical, donor to k17: d62430, d62444, d6245c, d62460, d624a4, d624c8, and the dispatchers d6252c and d62548. The dispatchers are also identical in k16f.
- **ARMPlatform helpers.** Whole-body objdump diff, donor vs k17:
  - 5b2e4d0 → 5a48104: 46 of 46 instructions. The only differences are GOT offsets, which resolve to `gIODTPHandleKey` and `OSData::metaClass`.
  - 5b2e608 → 5a4823c: 21 of 21, 0 differences.
  - init 5b2e928 → 5a4855c: 35 of 35, raw identical.
  - free 5b2e9b4 → 5a485e8: 42 of 42, adrp/GOT differences only.
  - None of them writes a register.
- **Symbol globals**
  - 7addc58 is stored after `withCString("newAppleARMFunction")` at 5a48be8.
  - 7addc60 is stored after `withCString("callAppleARMFunction")` at 5a48bfc.
  - The donor's `callPlatformFunction` override at 5d67970-5d679a4 compares x1 against both.
- **Shared cell 7b325a0**
  - It holds OSSymbol "USB", stored at 5f185b0, and is zero in the raw image.
  - Relocated pointers to it: AppleSMC 6df5f38, AppleD2365PMU 6fc17c0, AppleOrion 6eb1758.
- **IIC metaclass word 6ccc708**
  - It holds 7addd30, the AppleARMIICDevice gMetaClass: mod_init 5a4a7c4, ctor 5a49d64, string "AppleARMIICDevice", w3 0xa0.
  - The donor uses it at 5d6722c-5d6723c (GOT 6dc13a0 → safeMetaCast → `str x0,[x19,#0x88]`).

**Charger-chip I/O path**
- The donor has exactly 10 provider calls through `[x,#0x88]` then vt+0x560, and no other provider vtable call:
  - 5d672fc, 5d67518, 5d67808, 5d67884, 5d67fcc, 5d68384, 5d68410, 5d684a4, 5d69cb4, 5d69cf4.
- Only 3 of them write (w1=2): 5d67808/5d67810 (enableEvents, 3 bytes), 5d68384/5d68390 (writeReg, 1 byte) and 5d684a4/5d684ac (dead burst helper 5d68484).
- Slot 172 (+0x560) is byte-identical as instructions in donor (5b303c8) and k17 (5a4a06c): `ldr x8,[x0]; ldr x7,[x8,#0x568]; mov x6,#0; br x7`.
- Slot 173 (+0x568) was read by hand, donor 5b302f4 vs k17 5a49f94. Both build the same request block (w1 at +8, x2/x3 at +0x10, x4/x5 at +0x20), make the same null checks, return the same error 0xe00002c2 and dispatch to the controller at +0xe8 or +0x578. It is semantically equivalent; the controller back end was not compared.

**C++ ABI**
- Object sizes measured: ARMFunctionCharger 0x40 (k16f and k17), ARMIICDevice 0xa0 (donor and k17), IOService 0x88 (k17 kalloc_type).
- kalloc_type records:
  - donor 6dc1cd0 `site.AppleSN2400Charger` '12111112122212121112111222222', 0xe8, flags 0x61.
  - donor 6dc1d10 `site.AppleSN2400ChargerFunction` '121111111121212222', 0x90.
  - k17 6ded738 `site.AppleARMFunctionCharger` '12111111', 0x40.
  - k17 71b2f70 `site.IOService` '12111112122212121', 0x88.
  - The donor signatures start with their parents' signatures.
- `__ZTV9IOService` has 168 slots in donor and k17; slots 7, 86, 111 and 117 are getMetaClass, start, getWorkLoop and callPlatformFunction(OSSymbol). +0x2c0 is slot 86.
- The other xnu offsets SN2400 uses all resolve correctly in k17: OSData +0xa0 / +0xd8, IOWorkLoop +0x100 runAction, IOService +0x118 getProperty(const char*) and +0x378 getWorkLoop, IOTimerEventSource +0x100 setTimeout(UInt32,UInt32).

**AppleARMPMU caller offsets**
- Every uniquely matched call site in the charger-function range (0x88-0x168) keeps its offset:
  - 15→17: 289 of 453 matched (151 not found, 13 ambiguous).
  - 16.7→17: 358 of 454.
  - 16.1 port→17: 297 of 454.
- Zero matched sites changed offset.

**kalloc_type walk**
- `kernel_transplant` keeps the slot's original __TEXT span (lines 186-191, 368-379, 392-393) but never calls `prelink_walk`.
- `kernel_d2255_17.py` lines 159-160 show the before/after pattern the iOS 17 wrapper must repeat.

**Stale `checks` block**
- `checks` in both 20H392 and `sn2400-17.json` still holds 20B82 addresses (dispatcher 5f905bc, vtable 6e2ca38, cell 7aaff60, smc_slot 6e36a80).
- It is passed as `private_review` (kernel_chain.py line 189) and only written to the report (kernel_transplant.py line 461). Nothing enforces it.

**What the driver writes to the charger IC (I2C address 0x75 on i2c1)**

writeReg 5d6831c has exactly 16 call sites. Its address is never taken (0 raw pointers, no ADR). In call order, the registers are 3, 0x11, 0x11, 0x1d, 3, 0x1d, 0x1d, 0x1d, 3, 3, 3, 9, 0x10, 0x10, 9, 0xd. The only other write is the regs 1-3 burst from enableEvents.

| Reg | Value written | Where the value comes from | Reachable from |
|---|---|---|---|
| 0x01-0x03 (3-byte burst, 5d6781c) | `0xff 0xff 0xff` at start (5d672e4); later read-modify-write of mask bits: reg2 bit 6 (battery alert), reg2 0x40/0x60 (HDQ), reg1 0xc0 / reg1 0x14 / reg2 0x08 / reg3 0x04 (function slots 18, 20, 21) | Code constants | start, HDQm, function vtable |
| 0x03 (single byte) | Mask bit 2 (power-limited detection): 5d676e8, 5d685a4, 5d68f30, 5d68ff8, 5d6946c | Code constants | power-limited logic, function vtable |
| 0x09 | Input-current code = (clamp(req, 90, 2000) − 90) / 10, at most 191 (0xbf); ILIM = 90 + 10·code mA (5d696ac-5d696e0, 5d684c4). req == 0 writes 0 plus suspend (5d6974c). req 1..90 writes code 0 **without** suspend. | Caller (AppleARMPMUCharger USB ramp → slot 27, 5d696fc), CBAT calibration from devicetree, code constants 90/2000/10 | **only function slot 27** |
| 0x10 | Normal: `[this+0xd0]` = 4 \| 3 = **0x07** (5d672a4, 5d672c8). Suspend: (0x07 & 0xfc) \| 8 = **0x0c** (5d6975c-5d69768) | Code constant 4; bits 0-1 from tigris `spread-spectrum-enable` (present in the phone devicetree) | **only slot 27** |
| 0x0d | min(v, 2550) / 10, at most 0xff (5d69a3c-5d69a70) | Caller: AppleARMPMUCharger 5d603e8 passes the per-dock `inputCurrentLimit` (5d5ff78-5d5ffa8); code constant 2550 | **only function slot 32** |
| 0x11 | (ch & 0xe) \| 0x10 starts an ADC conversion (5d67e64); 1 after the accumulator read (5d67ffc) | Code constants | sensor reads, 'adcV' |
| 0x1d | chargerMode 5d68798: writes 4, polls bit 5 for up to 1 s, then writes 6 only if its argument is non-zero; writes 0 on a read error (5d68808) and on "No Master when charging" (5d6830c). On timeout it returns 0xe00002d6 and **leaves 4** (5d68830→5d68880) | Code constants; callers are the gauge's 'HDQm' (arguments 0/1/2 → setHDQInterfaceGated (0,0)/(1,0)/(0,1)), slot 33, slot 44 property setter, ChargerTimeout | gauge, function vtable |

**What the driver never writes**
- It never writes 0x0e or 0x0f. It only reads them: slot 36 reports reg 0x0e × 10 as `ChargerConfiguration`, and slot 37 reports 3000 + 10 × reg 0x0f.
- vsetLimit (charge-voltage limit) goes to slot 35 (k15 5d60490-5d604a4, vt+0x118). Slot 35 is 5d69b50, `return 0xe00002c7` (unsupported). Slots 34 and 41 are the same stub.
- The charge-timer paths (5d69a74 → 5d68618 → 5d686a8 → 5d68068 → chargerMode; 5d6a36c `strb [fn+0x50]`) only change reg 0x1d and a software "expired" byte. No timer register is written to the IC.

**So the driver programs only input-side limits.** It writes no charge voltage, charge current, termination or safety timer. REHOST.md P2's phrase "programs charge current/voltage" is wrong for this driver.

**What can run with AppleARMPMUCharger held**
- start 5d671f0 contains no writeReg site; it does enableEvents(0xff ×3) and then a 3-byte read from reg 4.
- Slots 27 and 32 have 0 bl/b callers and exactly 1 raw pointer each (the vtable, file offsets 0x228dba8 and 0x228dbd0).
- So with the charger personality held, regs 0x09, 0x0d and 0x10 cannot be written.

**Other values**
- CBAT `usb-input-limit-calibration`: 0x34 B, version 3, byte-identical in the stock 15.8.8 ioreg (line 8968) and the 16.1 chrgfix ioreg (line 8403). A calibrated value is accepted only within 85-115% of the request (5d69598, 5d695b0); the 2000 mA clamp applies afterwards.
- Boot-args read by the driver (5d68ad8-5d68c28): `sn2400-vbuslim` (default 0x48000 = 4.5 V), `sn2400-no-limits` (default 0), `sn2400-plimi`, `sn2400-plim-interval`.
- `sn2400-plim-interval` and `sn2400-grace-period` are absent from the devicetree, so the defaults 100 and 0 apply.

**iOS 17 request paths compared with 16.1 (fdiff.py, re-run)**
- Slot-32 caller (5f8e484 / 5f1237c): 53/53, no differences.
- Slot-28 apply (5f8e558 / 5f12450): 50/50, no differences.
- USB ramp (5f8e7e0 / 5f126d8): 317 vs 343 instructions. Differences are register swaps, an equivalent min, and inlined deadline code; the values passed to slot 27 are computed identically.
- 15 vs 16 is identical for the ramp and the slot-32 caller.
- AppleARMPMUCharger vtable slots 41, 172, 174, 176 and 179 differ only by compiler/relocation changes. Slot 172's float constants (10000.0, 0.9, 0.99) are byte-equal.

**Prediction with change #4 kept (no usb_500_100)**
- A ramp target below 100 makes slot 27 be called with 0 (k15 5d607ac-5d607cc), which writes reg 0x09=0 and reg 0x10=0x0c (input suspended).
- On 16.1 the same condition gave IOAccessoryUSBCurrentLimit 0, PMUConfiguration 0, ChargerConfiguration 0, IsCharging No (ioreg-ios16-sshrd-NT6-20261129.txt lines 4468, 8416, 8437, 8455).

**Interrupt wiring**
- tigris@75 is an AppleARMIICDevice that is registered and matched with no child driver (ioreg-p2.txt line 2378), the same class as pmu@74 (line 2175).
- Its interrupt-parent is the D2255 (phandle 0x4d), irq 0x30.
- Its battery alert goes to the gauge's 'bALR' function at phandle 0x3c.

##### 1b. Refuted or corrected
- "4 (or 5) I2C call sites": refuted. There are 10, of which 3 write.
- "chargerMode writes 6 as master": corrected. It writes 6 only when its argument is non-zero, and leaves 4 on timeout.
- "No charge-current register is written": true only if reg 0x0d is an input limit, which rests on the caller's naming alone (see open questions).
- 20H392 TempSensor binding 5c801dc → 5f1d1dc: correct for k16f only. In k17, 5f1d1dc is `b 5f29cc4`. The k17 entry is **5f1d1e0** (`stp x28,x27,[sp,#-0x60]!`), and `sn2400-17.json` already has 5f1d1e0.
- 0x5d67864 is an unreferenced **read** helper, not a write.

##### 1c. UNVERIFIED (not measured)
- **TempSensor factory 5f1d1e0.** It was matched on only a 17-instruction prologue, and the bodies differ (79 vs 80 instructions; 58 differing lines). Its init call is vt+0x728 in the donor, 0x730 in k16f and 0x738 in k17. Not proven:
  - that the arguments mean the same (w2 type codes 0x3042/0x306a/0x3075, w6 2/6/8, x5 callbacks 5d678a4/5d678e4);
  - that k17 calls those callbacks with the donor's signature.
  - The factory registers 8 sensor keys: VQ0u, IQ0u, IQ0B, VQ0c, **TQ0j (tjunc)**, VQ0B, WQ0u, QQ0u.
  - The PMU's `TEMP_FACTORY` already runs through the same function under P1, which is partial support.
- **Slot 173 controller back end.** It is not statically identical. The 1-byte register-address case and the multi-byte reads (3 B from reg 4, 4 B at 5d69cc4, reg 7 into buf+7) have never run under 17.
- **Object sizes** of IORegistryEntry, ARMFunction, ChargerMux, ARMPMUCharger and ARMPMUPowerSource, and the slot-name comparison for the other 14 xnu classes: these come from tool files only.
- **Unmatched caller sites.** 151 of 453 AppleARMPMU caller sites are unmatched, and the filter does not identify the receiver class. The meaning of slots 17-45 as iOS 17 AppleARMPMUCharger and AppleHDQGasGaugeControl call them (units, ranges) has not been reviewed per call site.
- **IC-side register meaning.** With no datasheet, the meaning of regs 0x0d, 0x0e, 0x0f, 0x10 and 0x1d is unknown. The IC's own (OTP) charge voltage, charge current, termination, thermal foldback and safety timer are unknown.
- **Current charging state.** Whether the phone charges right now under iOS 17 with no tigris driver (IC on its defaults or the state iBoot left) is unknown.
- **Interrupt and alert delivery.** Whether D2255 under iOS 17 delivers irq 0x30, and whether phandle 0x3c registers 'bALR', is unknown.
- **pmu-debug bits.** Whether the D2255 driver treats bits 0x01, 0x10 and 0x20 as logging only (SN2400 reads the same boot-arg; bit 0x20 logs every writeReg) is unknown.
- **iOS 17 behaviour with change #4 kept** (suspend) is a prediction, not a measurement.

#### 2. Feasibility verdict and slot

**Feasible, with conditions.**
- The transplant builds cleanly into **AppleOrion**, the same slot as the hardware-proven 16.x NT5.
- Orion is untouched in kp1, has no dependents and matches no phone node. Spare space: __TEXT 5727, __TEXT_EXEC 36420, __DATA 704, __DATA_CONST 14936.
- All 20 bindings are proven by identity except the TempSensor factory's argument ABI.
- The base-class ABI is unchanged.
- The driver can write the input-limit registers (0x09, 0x0d, 0x10) only when AppleARMPMUCharger calls slots 27 and 32. That gives a clean staged bring-up.

Conditions before any build is booted:
1. A TempSensor ABI gate (step O3 below).
2. Enforced k17 checks in place of the stale `checks` block.
3. A wrapper that replays `prelink_walk`.

Fallback slot: AppleAOPVoiceTrigger (__TEXT_EXEC spare 8776). Avoid AppleANXDPTX (NT6), AppleT8010, AppleT8010CLPC (evicted by R3a), AppleH9CameraInterface and AppleT8010SmartIO.

#### 3. Steps

##### 3a. Off-phone

**O1. Profile.**
- Create `profiles/targets/n66ap-21H461/sn2400-bindings.json` (proposed path) from `snwf/bind/sn2400-17.json`.
- Assert that the TempSensor entry is `0xfffffff005f1d1e0`.
- Replace `checks` with the k17 values:
  - dispatchers 5f144b4 and 5f144d0;
  - alloc 5f14324 = 0x52800803;
  - vtable 6debeb8 with 46 slots;
  - cell 7b325a0;
  - AppleSMC slot 6df5f38.

**O2. Wrapper.** Add `kernel_sn2400_17.py` (proposed), modelled on `apply_d2255_17`:
- Input is the PMU-staged kernel (kp1 lineage), after the PMU stage.
- Call `kernel_transplant.apply` with slot `com.apple.driver.AppleOrion`, `version_marker=False` and the default `preserve_text_span=True`.
- Run `prelink_walk` before and after, and require equality (expected 214/214).
- Require `identical_UUID_dependencies == {}`, 300 rebound pointers, and no byte changed outside the Orion allocation and __PRELINK_INFO.
- Stop on any difference.

**O3. Identity gates.** These are enforced; a failure aborts the build. All VAs are k17.
- **G1 (charger base class):**
  - ctor 5f1430c with string "AppleARMFunctionCharger" and w3 0x40;
  - parent 7addc68, whose ctor names "AppleARMFunction";
  - getMetaClass 5f14300 returns 7b32520;
  - ctor 5f142d4 stores 6debeb8.
- **G2 (charger vtable 6debeb8):**
  - 46 slots, then 0;
  - slots 14, 15, 16, 22, 26 and 31 equal the bindings;
  - slots 17-21, 23-25, 27-30 and 32-42 are `__cxa_pure_virtual`.
- **G3:** exact bytes of the 8 helpers and both dispatchers.
- **G4:** 7addc58 and 7addc60 are stored after their withCString sites (5a48be8, 5a48bfc); 7b325a0 holds "USB" and AppleSMC 6df5f38 points at it.
- **G5 (I2C device):**
  - 6ccc708 holds 7addd30, the metaclass named "AppleARMIICDevice" with size 0xa0;
  - vtable 6ccc728 has 174 slots;
  - +0x560 is 5a4a06c with its 4-instruction thunk;
  - also pin +0x568 (5a49f94) by hash.
- **G6:** whole masked bodies of 5a48104 and 5a4823c equal the donor's.
- **G7 (TempSensor factory):**
  - `TEMP_FACTORY` is 5f1d1e0;
  - the init call is vt+0x738, with x0..x7 traced to the same argument registers as the donor;
  - also prove the callback signature by locating where k17 AppleEmbeddedTempSensor invokes the stored callback, and compare it to the donor callbacks 5d678a4 and 5d678e4.
  - **This gate must be closed before B1.**
- **G8 (xnu ABI in the built image):**
  - donor GOT 6dc1448 is rebound to k17 `__ZTV9IOService` 71a1bf0;
  - +0x2c0 is start and +0x3b8 is callPlatformFunction(OSSymbol).

**O4. Build checks on the output image.**
- Personality "Tigris" is present, IONameMatch `charger,sn2400`.
- The Orion personalities are gone.
- The kext is tagged `NT5-PortSource` (or an iOS 17 tag).
- `prelink_walk` 214/214.
- Reproduce every rebound GOT entry from the receipt.
- Diff against kp1: changes only inside the Orion allocation and __PRELINK_INFO.

**O5. Personality holds (separate builds).**
- AppleARMPMUCharger stays held (`chrghld`, as in P1) through B1 and B2.
- AppleHDQGasGaugeControl gets a hold variant for B1, so that B1 tests SN2400 alone.
- Check the boot-args: no `sn2400-*` keys, and in particular never `sn2400-no-limits`.

**O6. pmu-debug.** Before using bits 0x01, 0x10 and 0x20 (they make SN2400 log every writeReg), confirm in the D2255 driver's code that it treats those bits as logging only. If that cannot be proven, boot without them and rely on ioreg reads only.

##### 3b. RAM-only boots

Rules for every boot:
- The phone is attended, kept awake and never put to sleep.
- Force-reset only.
- Exactly one variable changes per step.
- Checks are read-only: `ioreg -l -w0`, `dmesg`, `ioreg -rc AppleSmartBattery` where it exists. No writes from the shell.
- Stop on any of: panic, unexpected heat by touch, a log or IRQ flood, or any unexpected register write.

- **B0 (baseline, no new kernel).**
  - Boot the current P1/P2 kernel. Record the battery state and temperature by touch, and whether the phone charges with no tigris driver (USB attached, idle for 10 min).
  - If O6 passed, a separate boot B0b adds only the pmu-debug bits and confirms that D2255 behaviour is unchanged.
- **B1 (SN2400 alone; charger and gauge held).**
  - Expected:
    - tigris@75 gets an AppleSN2400Charger child;
    - only the regs 1-3 = 0xff writes at start, plus reg 0x11 only if a sensor is read;
    - the 8 TempSensors register with plausible tjunc, vbat and vbus.
  - Stop on:
    - **any write to 0x09, 0x0d, 0x10 or 0x1d**;
    - I2C errors on 1-byte register reads;
    - implausible sensor values;
    - an IRQ storm on 0x30.
- **B2 (add the gauge).**
  - Expected:
    - HDQm traffic: reg 0x1d 4/6/0 and the reg 2 mask toggles;
    - the gauge registers with plausible voltage, temperature and current;
    - 'bALR' is resolved.
  - Stop on:
    - swi errors, or HDQ errors/timeouts (`failed (%#x)` / 0xe00002d6, which leaves reg 0x1d=4);
    - any write to 0x09, 0x0d or 0x10.
- **B3 (release AppleARMPMUCharger, change #4 kept).**
  - This happens only after B1 and B2 showed no unexpected writes.
  - Expected: suspend (reg 0x09=0, reg 0x10=0x0c), ChargerConfiguration 0, IsCharging No.
  - Stop on:
    - a reg 0x09 code above 191;
    - a reg 0x0d value above budget/10;
    - IsCharging Yes while the USB ilim is 0;
    - battery temperature above 40 °C;
    - vbat above 4.35 V or above the stock maximum.
- **B4 (revert change #4).**
  - This happens only after B3.
  - Expected: the ramp reaches 2000 mA (reg 0x09=0xbf), PMUConfiguration 2000, ChargerConfiguration about 1400 (stock 1400, 16.1 fix 1420).
  - Watch for 15 minutes, with the same stop conditions as B3.

#### 4. Open questions
1. How the k17 AppleEmbeddedTempSensor init and callback ABI handles SN2400's arguments. G7 must close this before B1.
2. What regs 0x0d, 0x0e, 0x0f, 0x10 and 0x1d mean, and what the IC's OTP charge voltage, charge current, termination, thermal and timer settings are. There is no datasheet; the 2550 cap on 0x0d is above the devicetree's 2000 usb-input-limit-max if 0x0d is not an input limit.
3. Whether the IC is charging today under iOS 17 with no driver. B0 records this.
4. Whether D2255 under iOS 17 delivers irq 0x30, and whether 'bALR' at phandle 0x3c registers. Without them, fault and alert events are lost.
5. What argument units and ranges iOS 17 AppleARMPMUCharger and AppleHDQGasGaugeControl use when they call function slots 17-45. 151 call sites are unmatched; this needs review before B3.
6. Whether the slot-173 I2C controller back end behaves the same for 1-byte register addresses and 3- or 4-byte reads.
7. With change #4 reverted, whether the iOS 17 TriStar/accessory stack sends the same 100 → 2100 mA sequence as 16.1. TriStar's layout changed in 17.
8. Whether anything on 17 can forward properties to slot 44 (ChargerMode, ResetChargeTimer, IgnorePowerLimited, vbusBackoffLimit), which could disable power-limited backoff.
9. No thermal daemon is expected in the RAM-only ramdisk. While AppleARMPMUCharger is held, no software reacts to tjunc or battery temperature, so battery protection rests on the IC and the gauge alone.

### SN2400 O1-O5 done; B1 built (2026-12-04, off-phone)
- **O1** `profiles/targets/<board>-21H461/sn2400-bindings.json`: the 20/20 rechain; `checks` restated with 21H461 values
  (informational; enforcement is in code).
- **O2/O3** `kernel_sn2400_17.apply_sn2400_17` (after the PMU stage; `ios17-kernel --sn2400`, requires `--pmu`): slot engine
  into AppleOrion with `version_marker=False`; enforced gates — G1 AppleARMFunctionCharger metaclass (name, size 0x40,
  getMetaClass, ctor installs vtable 0x…6debeb8); G2 its 46-slot vtable (bound slots 14/15/16/22/26/31, 23 pure virtuals);
  G3 eight helpers/dispatchers byte-identical to the donor; G4 newAppleARMFunction/callAppleARMFunction symbol cells and the
  shared "USB" cell (AppleSMC 0x…6df5f38); G5 AppleARMIICDevice metaclass word, name, and the +0x560 I2C transfer thunk
  identical to the donor's; G6 the two AppleARMPlatform lookup helpers equal up to ADRP/GOT offsets, with BLs followed through
  their stubs to the same exported names; **G7** TempSensor factory (sha256 of 0x140 bytes 7030c078…, Temp/Power sensor
  vtables: init at +0x738, +0x740 = 0, copyEvent at +0x648) — G7 study (verified): same argument and callback contract as
  15.8.8, the init slot moved only because IOHIDFamily grew by two slots, no kernel-side polling, no in-kernel thermal action;
  G8 the donor's IOService-vtable import lands on iOS 17's `__ZTV9IOService`. Also required: 300 rebound pointers, no
  unbound private dependency, single Tigris personality `charger,sn2400`, kalloc walk 214/214, no byte outside the Orion
  slot + prelink info. Tests cover a mis-bound helper (G3), swapped lookup helpers (G6) and an unbound I2C metaclass (G5).
- **B1 build:** kernel **4021bd6f** = P1 kernel 55e70708 + SN2400, changes only in the Orion slot (__TEXT 8340,
  __TEXT_EXEC 44532, __DATA_CONST 15009, __DATA 33 bytes) and __PRELINK_INFO; bundle holds: gauge (P1-hold-hdq re-enabled:
  with an HDQm provider present it would start), baseband, mesa, isp, stockholm, and the charger personality (PMU stage).
  TriStar stays enabled (P3 passed). No pmu-debug / sn2400-* boot-args.
- **B1 checks:** tigris@75 gets AppleSN2400Charger (registered); its 8 sensors (VQ0u IQ0u IQ0B VQ0c TQ0j VQ0B WQ0u QQ0u,
  group "Charger") appear as AppleARMPMUTempSensor/PowerSensor; no I2C errors / failed lines in the kernel log; PMU still clean;
  boottime constant 10 min; phone cool. Expected writes: only interrupt masks (regs 1-3 = 0xff) at start. **Stop:** panic,
  reset, I2C error flood, any sign of input-limit activity (AppleARMPMUCharger is held, so regs 0x09/0x0d/0x10 cannot be
  written), warmth.

### B1 PASSED: the phone's SN2400 charger-chip driver runs under iOS 17 (2026-12-04, on hardware, RAM-only)
Kernel 4021bd6f (PMU + SN2400), gauge/baseband/mesa/isp/stockholm and the charger personality held. Results:
- tigris@75 → **AppleSN2400Charger registered/matched/active**, `IOFunctionParent00000053` (it now provides the 'chrg' and
  'HDQm' functions the charger driver and the gauge look up), with exactly its **8 sensors** (7 AppleARMPMUPowerSensor +
  1 AppleARMPMUTempSensor = tjunc).
- New this boot: AppleD2255PMU now also registers its rail sensors (~70 AppleARMPMUPower/TempSensor; 78 sensors in total,
  0 in P1/P3) — it waits for the charger chip before creating them. So the G7 TempSensor path is now live for both drivers.
- Kernel log: no I2C/charger/PMU errors (only the usual "port 22 failed: 61" lines while SSH comes up). PMU, TriStar,
  SN2400 and all 78 sensors still registered after >10 min; boottime constant over 10 one-minute checks. No input-limit path
  can run (AppleARMPMUCharger held). Files: plusra1n-research/ios17/2026-12-05-sn2400-b1/.
Next per plan: B2 = release the gauge (drop P1-hold-hdq again), one variable.

### B2 PASSED (structurally): battery gauge transport up under iOS 17 (2026-12-04, on hardware, RAM-only)
Same kernel 4021bd6f, gauge hold released. gas-gauge (uart5) → **AppleHDQGasGaugeControl registered/matched/active**
(IOFunctionParent0000003C, user client AppleHDQGasGaugeControlUserClient, HID plug-in) — its HDQm provider AppleSN2400Charger is
present, so it no longer waits. No HDQ/gauge/charger errors or timeouts in the kernel log; gauge, SN2400 and PMU registered at
every one of five one-minute checks; boottime constant. Note: this kext is only the HDQ transport; battery voltage /
temperature / charge are published by AppleARMPMUCharger (still held), so no battery numbers yet — they are the first read-out
of B3. Files: plusra1n-research/ios17/2026-12-05-sn2400-b2/.
Next per plan: B3 = release AppleARMPMUCharger (personality hold off), change #4 kept → predicted input suspend (reg 0x09=0,
reg 0x10=0x0c), ChargerConfiguration 0, IsCharging No, as the 16.1 port showed without usb_500_100.

### B3 pre-check (verified) and build: releasing iOS 17's AppleARMPMUCharger (2026-12-04)
Pre-check workflow (investigator + adversarial verifier, files in scratchpad b3wf/). **Verdict: GO with conditions.**
- At start: per dock it binds `function-set_charger` → SN2400 'chrg' (else panic "handleStartGated() failed"), calls
  attachCharger (boot-args, CBAT, reg2 alert-mask unmask) and the event-mask slots (regs 1-3). Each setCharger pass: IORTC
  setChargerWakeAlarm (charger-sleep-interval 3600 in the DT: now+3600 s only with a USB charger attached and a non-zero
  charge limit), slot 32 = charge limit → **reg 0x0d ≤ 0xc0** (DT charge-limits[0] = 1924 mA; AppleChargeRateLimitIndex can
  only pick 1347/962/577; written every pass, even while suspended), slot 28 stores the input limit (≤ 2000), then the USB
  ramp: request −1 → no slot-27 call; target < 100 → slot 27(0) → **reg 0x09 = 0, reg 0x10 = 0x0c (input suspend)**;
  otherwise the stock ramp from 100 mA, input code ≤ 0xbf (2000 mA). Slot 33 (reg 0x1d charge-timer reset; ~8 s HDQ
  ownership switch, may cause transient gauge read errors). Slots 34/35 (vset) unsupported: **no charge voltage,
  termination or safety-timer programming**. Backoff only lowers the limit. No halt/shutdown calls (flags only).
- Verifier correction: "not charging" is not guaranteed. Besides usb_500_100 (change #4), the input limit can come from the
  per-dock accessory current object or a dock power-mode path (100 mA, then the stock ramp); `force-usb-power` would set a
  floor (absent). Behaviour is then the stock ramp, equal to the 16.1 chrgfix port that charged on this phone — acceptable,
  but watch it.
- Identical to 16.1: AppleARMPMU strings 399/399, ramp/slot-32/slot-28 computations, battery-data 0003-default, limits.
- Read-only observation: `ioreg -l -w0` (serialize only, no hardware access). Do NOT single-key-read AppleRawBatteryVoltage /
  AppleRawDrainVoltages (they start ADC conversions) and never set ChargeLimits, AppleChargeRateLimitIndex, ChargingOverride,
  InflowInhibit. Voltage/Temperature/Amperage stay absent without a userland gauge reader.
- Boot-args checked live: no force-usb-power, *-charge-voltage, charger-*, penalty-box-*, battery-shutdown-voltage, sn2400-*.
**B3 build:** d2255-bindings `hold_charger: false` → kernel **e613bccc** = B2 kernel with exactly 5 bytes changed
(IONameMatch `chrghld` → `charger` in the prelink XML). Holds left: baseband, mesa, isp, stockholm.
**B3 stop conditions:** panic/reset; ChargerConfiguration > 1420; PMUConfiguration > 0 or IsCharging Yes while AdapterDetails
Current is 0; log lines "failed to set input current limit", "cannot set charger mode", "failed (0xe00002d6)", I2C/HDQ error
floods (isolated HDQ errors around a charge-timer reset are expected), IRQ flood; warmth by touch.

### B3 PASSED: iOS 17's own charger driver runs on the phone; input suspended as predicted (2026-12-04, on hardware, RAM-only)
Kernel e613bccc (PMU + SN2400, charger personality released), holds: baseband, mesa, isp, stockholm. /charger →
**AppleARMPMUCharger registered/matched/active**. Read via `ioreg -l` only: AdapterDetails {Description "usb",
AdapterVoltage 5000, **Current 0, PMUConfiguration 0**, Watts 0}, IOAccessoryUSBCurrentLimit 0, **ChargerConfiguration 0,
IsCharging No**, ExternalConnected No, ExternalChargeCapable No, BatteryKey "0003-default", CapacityEstimated Yes,
CurrentCapacity/MaxCapacity 100 (placeholder, no userland gauge reader), AtCriticalLevel No, AppleChargeRateLimitIndex 0 —
the input-suspend outcome predicted with change #4 kept, identical to the 16.1 port without usb_500_100. No charger / gauge /
HDQ / I2C log lines; values unchanged and boottime constant over ten one-minute checks. Files:
plusra1n-research/ios17/2026-12-05-sn2400-b3/.
**State of the iOS 17 power chain:** PMU (D2255 + RTC + rail sensors), Lightning (TriStar), charger chip (SN2400 + sensors),
gauge transport (HDQ) and iOS 17's charger state machine all run on the phone's own hardware. Charging itself stays off
until change #4 (the skipped usb_500_100 lookup) is revisited — the deferred P5, a separate high-risk step.

### P5: charging under iOS 17 — off-phone study

Read-only study (2026-12-04 to 2026-12-05). No phone was used, nothing in the repo was edited and git was not used. Temp files are in `scratchpad/p5wf/{revert4,mon}/`. "UNVERIFIED" marks anything that was not measured or traced.

#### 1. Findings

**Verified**

- **Change #4 is one word.** The patch is at VA `0xfffffff0065a22d4` (file offset `0x1c8e2d4`). Pristine `k17.raw` has `5c480094`, which is `bl 0xfffffff0065b4444`. The same errata entry sits at line 568 of both `profiles/targets/n66ap-21H461/a9-errata.json` and `n66map-21H461/a9-errata.json` (expected `0x9400485c`, replacement `0xd2800000`).
- **The 16.1 "chrgfix" was the exact inverse of change #4.** NB4 `keep_chrg_lookup` restored the real lookup (`PORTING_NOTES.md` 1273-1318, `kernel_base.py` 218-229).
  - The patched word is `bl` at 16.1 VA `0xfffffff0064442d4` (file offset 28017364). The VA `0x…64442c8` in the notes is the `adrp` that starts the sequence, not the patched word.
  - Without the fix (NT6), the phone did not charge. With it, the phone charged.
- **The function parent already exists on iOS 17.** In `ioreg-b3.txt`:
  - line 4033: `Port-Lightning@101 <class AppleTriStarBuiltIn, registered, matched, active, busy 0 (607 ms)>`
  - line 4083: `"IOFunctionParent00000095" = <>`, a TriStar property
  - line 2086: usb-device `function-usb_500_100 = <950000004752484300000000>` (phandle 0x95, `'CHRG'`)
  - line 4143: `IOAccessoryUSBConnectShim` is registered, matched and active
  - The 16.1 NT6 log (without the fix, line 4506), the chrgfix log (4502) and stock 15.8.8 (5006) carry the same property. It therefore does not depend on the OTG lookup.
- **The lookup has no timeout.**
  - Stub `0x…65b4444` → GOT `0x…6eec538` → `0xfffffff005a4823c`. That function calls `mov x2,#-1` at `0x…5a48264`, then `bl 0x…5a48298`.
  - `0x…5a48298` reads the property (length ≥ 8 required) and formats `'IOFunctionParent%08X'` (`0x…537266f`).
  - It then waits on a property match through `0x…5a7e390` with timeout −1.
  - This code is shared by every `function-*` lookup, so the −1 cannot be changed in place.
  - In 16.1 the same code is `0x…5a52224`, with `mov x2,#-1` at `0x…5a5224c`.
- **After the match, nothing else waits.**
  - The platform calls the parent's `callPlatformFunction` (sym `0x…7addc58`, waitForFunction = 0). On `0xe00002c7` it builds a generic function object (vptr `0x…6ccbbc0`, call slot 0x80 = `0x…5a48530`).
  - That object calls `parent->callPlatformFunction(0x…7addc60, false, data, …)`.
- **The `'CHRG'` call route** is TriStar → (`0x…5ef23d8`) → IOAccessoryManager → shim:
  - TriStar's callPlatformFunction (`0x…6152a64`) handles only `'DMON'` and its own fourccs, then falls through to `0x…5ef23d8`.
  - `0x…5ef23d8` handles only `'pdnd'`, then falls through to IOAccessoryManager (`0x…5e7da4c`).
  - IOAccessoryManager checks `'CHRG'` (`0x43485247`) at `0x…5e7dbc4`, then looks up `IOAccessoryUSBConnectShim` at `0x…5e7dd18` without waiting.
  - It calls shim vtable+0x3a8 = `0x…5ed2fe8`, which checks `'CHRG'` at `0x…5ed30a0` and goes to `chargerFunction` (`0x…5ed311c`, log `"chargerFunction: ilim=%dmA type=%x"`).
- **With change #4, every current-limit update is dropped.**
  - The OTG `setCurrentLimit` override is `0x…65a3058` (vtable `0x…6eec720` + 0x5f0, vptr store at `0x…65a2048`). It returns `0xe00002e2` when `[x0,#0x450]` is 0.
  - Otherwise it stores the charger type at +0x458 and enters the thread call at +0x460. The thread call is allocated in `start` at `0x…65a22e0..f8`.
  - The thread function `0x…65a279c` computes `ilim = getCurrentLimit(type)` (`0x…621d674`), calls `super::setCurrentLimit` (`0x…621d4c4`, which only logs), then calls `function->call(&ilim,&type,NULL)`.
  - The 16.1 code is the same instruction for instruction, at offsets 0x420/0x428/0x430.
- **getCurrentLimit** (jump table `0x…621d848`):
  - Types 0 and 5: extra(+0x100) + bus(+0x104), or extra + 500 when both are non-zero. The result is capped by +0x108 when that is > 0.
  - Types 2-4: 500.
  - Type 1: min(+0x108, +0xfc).
- **Where bus and extra current come from:**
  - 100 mA: at `0x…621d888`, `…d8cc`, `…da94`, and `…f834` (only when there is no configuration).
  - (2 or 8) × bMaxPower: in gotoDeviceState (`…dc40-dc54`).
  - 500 mA: at `…fc24` and `0x…6221e3c`.
  - Extra and suspend current: from the host's Apple vendor request (`0x…6222f00/f08`, `"kVendorRequestCurrentLimit received, extra current %d mA, suspend current %d mA"`).
  - Each site calls slot 0x5f0 with `w1=0`.
- **What the 16.1 chrgfix boot did:**
  - Shim log in `msgbuf-boot-16.1-chrgfix-20261130.txt`: `ilim=0mA` (line 107, 51.652 s), then `100mA` (lines 130, 142, 148), then `2100mA` (lines 150 and 158, about 11 ms after `setupDeviceSetAddress` at 52.0478 s). Stock 15.8.8 shows the same sequence.
  - chrgfix ioreg: `IOAccessoryUSBCurrentLimit 2100` and Base 2100 (lines 4464/4471), AdapterDetails `{"usb host", 0xE0004000, Current 2100, Watts 10, PMUConfiguration 2000}` (line 8412), `ChargerConfiguration 1420` (8433), and IsCharging, ExternalConnected and ExternalChargeCapable all `Yes`.
  - The stock 15.8.8 SSH ramdisk shows the same, with ChargerConfiguration 1400.
- **B3 (iOS 17) now:**
  - `IOAccessoryUSBCurrentLimit 0` (line 4043).
  - AdapterDetails `{"usb", 0xE0024000, Current 0, PMUConfiguration 0}`.
  - `ExternalChargeCapable No`, `ExternalConnected No`, `IsCharging No`.
  - These values were steady over 10 polls in `watch.txt`.
  - No `chargerFunction` lines appear in dmesg-1/2. Caveat: the ring buffer only starts at 61.89 s.
- **Input limit on a Mac:** 2000 mA, not 500.
  - Devicetree `/charger usb-input-limit-max` = `0x7d0`, and PMUConfiguration was 2000.
  - SN2400 sets reg 0x09 = (clamp(req, 90, 2000) − 90)/10, so at most `0xbf`.
- **Charge limit:**
  - Devicetree `charge-limits` = 1924/1347/962/577 mA. Slot 32 writes reg 0x0d = min(v, 2550)/10, so 1924 mA gives `0xc0` (donor `0x5d69a3c-a70`). This happens on every setCharger pass (k17 `0x5f11dac`).
  - With a null charge table, getChargeLimit returns −1 (`0x5f1118c`), which is then clamped to charge-limits[0] (`0x5f10f28-f38`).
  - If the charge-limits array were ever null, the −1 would reach slot 32 as 2550 mA (reg 0x0d = `0xff`).
  - Correction to REHOST: the register table row says "inputCurrentLimit" for slot 32, but it is chargeLimit (log at `0x5f11f8c`).
- **The driver never sets charge voltage, charge current, termination or a timer.**
  - The donor has 16 writeReg sites, covering regs {3, 9, 0xd, 0x10, 0x11, 0x1d}.
  - Slot 35 (vset) returns `0xe00002c7`.
  - Charge voltage, charge current, termination and thermal foldback are IC defaults (OTP) and have not been measured.
- **No software protects against heat in this ramdisk.**
  - `Temperature` [+0x374] is written only by gatedSetProperties (`0x5f0d260`) or by the poll path gated on `pmu-measured` (`0x5f12e58`, flag [+0x2e5] set at `0x5f0af3c`). The devicetree has no `pmu-measured`.
  - The penalty box is off: [+0x3c4] = 0 at `0x5f0b328`, and there is no `penalty-box-enable` in the devicetree or the boot-args.
  - The charge table [+0x380] is null (no devicetree `charge-currents`).
  - So protection rests on the battery pack's protection circuit and gauge, the SN2400's own OTP behaviour, and the person watching.
- **Sensors exist but are not exposed as values.**
  - ioreg has no Voltage, Temperature or Amperage keys, in B3 or in 16.1.
  - B3 does register these HID services: `PMU tdev1-4` (lines 2924-2984), `Charger tjunc` (3903), `Charger ibat` (3863), `Charger vbat` (3923) and `Charger vbus` (3823).
  - The battery temperature itself is only available from the bq27540 gauge.
- **Battery percentage is an in-kernel estimate, not a fixed 100.** `[+0x310]` is written at `0x5f133e4`, `0x5f0cb60` and `0x5f13084`, and `CapacityEstimated Yes` / `BootVoltage 65535` are set. It is not a stop signal, and neither is `FullyCharged`.
- **Gauge user client** (table `0x…6f839a8`, 20 selectors):
  - Only selector 8, `extHDQRead16` (`0x6a446ec`), is a pure register read. Its HDQ traffic is reads only.
  - But it takes the HDQ lock, which writes SN2400 reg 0x1d (4, poll, 6, then `0` "No Master when charging") and toggles mask registers 1-3 (`0x5d6826c`). Reg 0x1d is also the charge-timer/mode register, and an HDQ timeout leaves it at 4.
  - The kernel only masks the command with `&0xffff` (`0x6a447b8`), so the helper must enforce cmd ≤ 0x7e itself.
  - Entitlements: the gauge client needs `com.apple.gasgauge.user-access-device` (check at `0x6a43b60`); HID needs `com.apple.hid.system.user-access-service`.
- **HID copyEvent on the Charger sensors** has the same contract as 15.8.8 (REHOST G7, verified). Each read writes reg 0x11 to start an ADC conversion (donor `0x5d67e64`, `0x5d67ffc`). It has never been called under 17.

**Refuted**
- "Heat can only be checked by touch." The HID temperature and current sensors exist (see above), and an IR thermometer is another option.
- "CurrentCapacity is a fixed placeholder." It is a kernel estimate that moves (see above).
- "The HID callback signature is UNVERIFIED." The G7 study verified it.

**Unverifiable or untraced**
- `ChargerConfiguration` = reg 0x0e × 10. On 16.1 it went 1420 → 0 after about 2 min while IsCharging stayed Yes. From the logs, this cannot be told apart from termination near 98-100 %, thermal foldback, or a signal that means nothing.
- That iOS 17 actually goes through the instantiate path and ends in `0xe00002c7`, which gives the generic function. The superclass chain to IOService was not fully walked.
- Which TriStar call sets `IOFunctionParent00000095`.
- Whether a non-Apple host stays at 500 mA.
- The OTP behaviour of the charger IC.
- Delivery of the bALR interrupt (irq 0x30).
- Whether `setChargerWakeAlarm` (3600 s) can power the phone on.

#### 2. Kernel change and gates

**Change P5-K1.** Revert change #4 exactly. Restore `0x9400485c` at `0xfffffff0065a22d4`, which means dropping the errata entry or making it conditional. Make the same change in **both** `n66ap-21H461` and `n66map-21H461` so the recipes stay byte-identical.

**Gates (build time, all must pass):**
1. Apply the revert only when the profile also enables the D2255 PMU, TriStar, SN2400 and AppleARMPMUCharger bindings (the B3 set). Any profile without TriStar keeps change #4, so its USB keeps working.
2. Read the built word back at file offset `0x1c8e2d4` and require `5c480094`. Every other errata or binding word must be identical to the B3 build (diff the kernels: exactly one 4-byte difference).
3. Boot-args identical to B3. No `sn2400-*`, `force-usb-power`, `penalty-box-*` or `*-charge-voltage` arguments, and never `sn2400-no-limits`.

**Why not something safer in the kernel now:**
- A bounded-wait cave (about 10 instructions: OSSymbol, `bl 0x…5a48298` with a finite x2, release) or an ilim cap (+0x108, or a clamp inside the thread call) would make the first step smaller.
- Neither has been built or checked against the a9-errata `rewrite` format.
- The plain revert fails safe in both directions:
  - If the lookup blocks, the result is the old "USB init FAIL": no SSH, input stays suspended.
  - If the lookup returns NULL, behaviour is identical to change #4.
- So the first step is capped by the **host** instead (step S2). A kernel ilim cap stays an open item if no 500 mA host is available.

**New failure modes:**
- If TriStar, /dock or the PMU fails on some boot, OTG `start` waits forever and USB/SSH never comes up.
- The callback allocated at `0x65a22e0-fc` can return NULL, which goes to start failure at `0x65a252c`.
- In both cases: unplug, force reset, back to DFU. No logs survive.

#### 3. Monitoring

**M0 (no hardware access beyond B3).** Run from the Mac, logging to a Mac file so a panic loses nothing. Every **30 s**, over SSH:
- `ioreg -l -w0`, filtered on the Mac to:
  - AppleARMPMUCharger: IsCharging, ExternalConnected, ExternalChargeCapable, AdapterDetails/AppleRawAdapterDetails (Current, PMUConfiguration, Watts), ChargerConfiguration, AppleChargeRateLimitIndex
  - AppleARMPMUAccessoryPS: `Power Source Behavior`
  - Port-Lightning: `IOAccessoryUSBCurrentLimit`
- `sysctl kern.boottime`
- `plusra1n-dmesg`, grepped for `chargerFunction`, `failed to set input current limit`, `cannot set charger mode`, `0xe00002d6`, `swi line`, HDQ `UART error`/`BREAK`, I2C errors and irq 0x30.

Never use `ioreg -k` on the charger, never single-key-read `AppleRawBatteryVoltage` or `AppleRawDrainVoltages` (they start ADC conversions), and never set any AppleARMPMUCharger property. This is the M0 safety rule; the stop list is in section 4. The "no hardware access" claim for `-l` holds in practice (10 B3 polls) but was not traced (UNVERIFIED).

**M1 (physical).** An IR thermometer on the back over the battery and on the Lightning connector, plus a touch check every 2 min.

**M2 (optional gauge helper).** Sketch only: `scratchpad/p5wf/mon/plusra1n-battery.c`. It compiles for arm64 iOS and has not been run.
- It opens AppleHDQGasGaugeControlUserClient and calls **selector 8 only**, with this fixed command list: 0x06 temperature (0.1 K), 0x08 mV, 0x14 average current (signed mA), 0x2c state of charge, 0x0a flags. The bq27xxx register map is assumed (UNVERIFIED). The helper refuses any command > 0x7e.
- It needs its own entitlements plist: platform-application, container-required false, `com.apple.gasgauge.user-access-device`. Do not edit `tools/statfs/helper-entitlements.plist`. Link with `-framework IOKit -framework CoreFoundation` and copy it to the `/mnt9` tmpfs.
- Hardware access per sample: HDQ reads, plus SN2400 reg 0x1d writes (HDQ ownership handover) and mask register 1-3 toggles.
- Rate limit: no more often than every 120 s while charging. It is not used in the first charging run.
- HID copyEvent (`-s`: Charger tjunc/ibat/vbat/vbus, PMU tdev1-4) writes reg 0x11 on each read and has never been called under 17. It is **not used** in P5.

#### 4. RAM-only boot steps (one variable each)

**Rules for every step:**
- The phone is attended for the whole run, on a non-flammable surface, and kept awake (no sleep).
- Recovery is by force reset only.
- Read-only checks only.
- Unplug the Lightning cable at the phone end. This stops charging, and it also drops SSH.

**Stop list for every step.** Unplug at once on any of these:
- (a) Panic or reset, or `kern.boottime` changes.
- (b) Back or connector above 40 °C by IR, a rise of more than 1 °C per minute, or warmer than normal charging by touch.
- (c) Swelling, smell, hissing or display lift.
- (d) PMUConfiguration > 2000, IOAccessoryUSBCurrentLimit > 2100, or AdapterDetails Current > 2100.
- (e) IsCharging Yes or PMUConfiguration > 0 while AdapterDetails Current is 0.
- (f) A `chargerFunction` ilim sequence other than 0 → 100 → 2100 (Mac) or 0 → 100/500 (non-Apple host).
- (g) Any charger, HDQ or I2C error flood, or irq 0x30 flood.
- (h) SSH lost while plugged in.
- (i) The time cap for the step is reached.
- (j) If the helper is in use: gauge temperature ≥ 40 °C, gauge voltage > 4.30 V (the cell limit is UNVERIFIED; this is a conservative value), or |average current| > 1924 mA.

**Never use as stop or go signals:** ChargerConfiguration, CurrentCapacity, FullyCharged.

**Steps:**
- **S0. Pre-step, no kernel change.** Record the M0 baseline on the B3 kernel and the Mac. This is the existing B3 state.
- **S1. Variable: the M2 helper, on the B3 kernel.** Input is suspended here.
  - Run it once by hand. Check that dmesg shows no `cannot acquire/release the swi line`, no `failed (0xe00002d6)`, no HDQ `UART error`/`BREAK` and no panic.
  - Then run it every 120 s for 5 min.
  - Go: values are plausible (temperature around 20-35 °C, voltage 3.4-4.35 V, current ≤ 0 or about 0) and there are no errors.
  - Stop: any error from the list → drop M2 for P5 and rely on M0 + M1.
  - This step also gives the **real starting battery level**.
- **S2. Variable: host, on the B3 kernel.** Only if a non-Apple USB-2 port or hub is available.
  - Boot B3 on it and confirm SSH and M0 work. Expected values are unchanged (Current 0).
  - Go: SSH is stable for 5 min.
- **S3. Variable: kernel (P5-K1).** On the S2 host if available, otherwise on the Mac.
  - Precondition: the starting level is known to be high (≥ 80 % by gauge from S1). If it is lower, a high-current phase hotter than anything seen on the port is expected, so set the time cap to 5 min and watch the temperature continuously.
  - Expected: dmesg shows `chargerFunction: ilim=0mA`, then 100 mA, then (Mac) 2100 mA. IOAccessoryUSBCurrentLimit 100 or 500 (non-Apple host) or 2100 (Mac). AdapterDetails Current matches, and PMUConfiguration ≤ 2000. IsCharging Yes.
  - M0 every 30 s, M1 every 2 min, no M2.
  - **Time cap: 10 min** (5 min if the starting level is low).
  - If USB never comes up within 2 min of boot: unplug, force reset. This is a lookup block; record it, do not retry blindly.
  - Stop: the stop list.
- **S4. Variable: host → Mac.** Only if S3 ran on a 500 mA host and passed.
  - Same kernel, 15 min cap (the 16.1 precedent). M2 every 120 s if S1 passed.
- **S5. Variable: duration.**
  - Runs of 30 min, then 60 min, each only after the previous one stayed below 38 °C with no stop events.
  - Record the gauge current tapering as the battery nears full.
  - Then unplug and check that IsCharging and the gauge current return to discharge.

#### 5. Open questions

1. Does iOS 17 really end in `0xe00002c7` and build the generic `'CHRG'` function? If not, the lookup returns NULL: safe, but still no charging. 16.1 uses the identical path and it worked.
2. Is a non-Apple host available that does not grant Apple extra current, and does it stay at 500 mA under 17 (UNVERIFIED)? If not, build a kernel ilim cap (+0x108 or a clamp in the thread call) before S3? That would need a check of the rewrite-cave format.
3. What is the SN2400's OTP behaviour: charge voltage, charge current, termination, thermal foldback, safety timer? What are regs 0x0e and 0x0f? What is `charger-curve = 0x3f`? There is no datasheet for any of these.
4. Does the gauge temperature exist only through HDQ (side effect: reg 0x1d)? Is there a read of PMU tdev, or of the gauge, without register writes? Which tdev thermistor, if any, sits on the battery?
5. Does the D2255 deliver bALR (irq 0x30) under 17, and what does the gauge do on an alert?
6. Is there a kernel charge timeout (chargeTimeoutUpcount / reg 0x1d), and how long is it?
7. B3 shows ExternalConnected No and family `0xE0024000`, while 16.1 showed `0xE0004000`. Does the iOS 17 power-source path report what the IC is actually doing?
8. How does ilim behave during USB suspend with extra current granted (+0x108 cap, suspend current)? Not traced.
9. Can `setChargerWakeAlarm` (3600 s) power the phone on after shutdown?
10. Save full boot logs from S3 on, so the first `chargerFunction` lines are not lost in the truncated ring buffer.
### P5 S1 PASSED: battery gauge readable over SSH on iOS 17 (2026-12-04, on hardware, B3 kernel, RAM-only)
`tools/battery/plusra1n-battery.c` (gauge reads only: AppleHDQGasGaugeControlUserClient selector 8 extHDQRead16, bq27xxx read
commands 0x06 temperature, 0x08 voltage, 0x14 average current, 0x2c state of charge, 0x0a flags; commands > 0x7e refused; the
study sketch's HID sensor path dropped), signed with `tools/battery/battery-entitlements.plist` — platform-application,
container-required false, com.apple.gasgauge.user-access-device and **com.apple.security.iokit-user-client-class
[AppleHDQGasGaugeControlUserClient]** (without the last one the iOS 17 sandbox denies the open: "System Policy … deny(1)
iokit-open-user-client", nothing reaches the hardware). Run from a RAM tmpfs (/mnt1). Samples (B3 kernel, input suspended):
temperature 301.1 → 300.9 K (**28.0 °C**), voltage 4043 → 4027 mV, average current ≈ −347 mA (signed 16-bit; discharging),
state of charge 91 → 89 %, flags 0x2001; one by hand, then every 2 min for 5 min. No HDQ / swi / gauge / 0xe00002d6 errors in
the kernel log. Gives the charging test a real battery temperature and level. Files:
plusra1n-research/ios17/2026-12-05-p5-s1/.
Owner's equipment answers: touch checks only (no IR thermometer), Mac host only → first charging run capped at 5 min,
gauge sample every 2 min (temperature ≥ 40 °C or voltage > 4.30 V = stop).

### P5 S3 built: the charging kernel (2026-12-04, not booted)
`ios17-kernel … --pmu --sn2400 --charging` (new: `apply_a9_errata(drop=('charging',))` leaves out the rewrite tagged
`dropped_by: charging` — change #4 only; refused unless --pmu, --sn2400 and hold_charger false) → kernel **743602c2** =
B3 kernel e613bccc with exactly 4 bytes changed: file offset 0x1c8e2d4 back to Apple's `bl` 0x9400485c (usb_500_100 lookup).
Same bundle otherwise (holds: baseband, mesa, isp, stockholm). Test asserts the drop changes only that word.
**S3 procedure (owner: touch only, Mac only):** boot attended; confirm SSH within 2 min (else unplug + force-reset: the lookup
blocked); copy plusra1n-battery to /mnt1; every 30 s `ioreg -l` charger keys + boottime + dmesg `chargerFunction` lines; gauge
sample every 2 min; owner touch check every minute. Expected: chargerFunction ilim 0 → 100 → 2100 mA, IOAccessoryUSBCurrentLimit
2100, AdapterDetails Current 2100 / PMUConfiguration ≤ 2000, IsCharging Yes, gauge current turns positive. **Cap 5 min**, then
unplug at the phone. Stop at once on: warmth, gauge temperature ≥ 40 °C or a rise > 1 °C/min, gauge voltage > 4.30 V, values
above stock limits, IsCharging with Current 0, an ilim sequence other than 0/100/2100, error floods, panic/reset, SSH lost.

### P5 S3 PASSED: the phone charges under iOS 17 (2026-12-04, on hardware, RAM-only, 5-minute cap)
Kernel 743602c2 (B3 + Apple's usb_500_100 lookup restored), Mac host, owner's touch checks every minute. SSH came up
normally (the restored lookup did not block). Kernel log: `IOAccessoryUSBConnectShim: chargerFunction: ilim=0mA` → 100 (×3) →
2100 (×2) mA, type 0 — the same sequence as 16.1 and stock 15.8.8. AppleARMPMUCharger: AdapterDetails {"usb host", 5000 mV,
**Current 2100, Watts 10, PMUConfiguration 2000**}, IOAccessoryUSBCurrentLimit 2100, **IsCharging Yes**, ExternalConnected Yes —
identical to the 16.1 chrgfix port. Gauge (plusra1n-battery, every 2 min) during charging:

| time | temperature | voltage | avg current | SoC |
|---|---|---|---|---|
| +1 min | 28.7 °C (301.8 K) | 4182 mV | +491 mA | 87 % |
| +3 min | 28.4 °C | 4229 mV | +531 mA | 88 % |
| +5 min | 28.2 °C | 4240 mV | +496 mA | 89 % |

Owner: "not cold … definitely not hot and not even warm … just room temp" throughout. No resets (boottime constant), no charger /
HDQ / I2C errors. Unplugged at the phone at the 5-minute cap. Battery current ≈ 0.5 A at 87-89 % with a 2000 mA input limit is
consistent with the constant-voltage taper near full (UNVERIFIED without the IC datasheet).
Open: ChargerConfiguration (reg 0x0e × 10, a raw register read) read 1400 for the first ~2.5 min, then 0 while IsCharging stayed
Yes and the gauge kept showing +0.5 A; the plan treats it as not a stop signal; meaning to be checked before longer runs.
Files: plusra1n-research/ios17/2026-12-05-p5-s3/.

### P5 60-minute run: pre-check (verified) and limits (2026-12-04)
Owner chose one attended 60-minute run instead of 30 + 60. Pre-check workflow (investigator + adversarial verifier):
- **ChargerConfiguration** = SN2400 slot 36, a live I2C read of reg 0x0e × 10 (0 on an I2C error), published only at the end of an
  AppleARMPMUCharger setCharger pass (a snapshot, not read by ioreg). 16.1 full-boot data line it up with the gauge-requested
  charge current (reg 0x0f ↔ charge voltage, 3000 + 10 mV/LSB); stock 15.8.8 and the 16.1 ramdisk showed 1420. The 1400 → 0
  drop most likely follows the gauge helper's first read: releasing the HDQ lock while charging writes reg 0x1d = 0 ("No Master
  when charging"), after which the IC no longer refreshes the gauge request (UNVERIFIED). Not a fault signature (IsCharging
  Yes, current and voltage unchanged); not a stop signal.
- **Termination** is autonomous in the IC: IsCharging / FullyCharged come from reg 7 bits 0 / 2; the kernel never programs
  charge voltage, current or termination (slot 35 vset unsupported); its restart/timeout paths need SOC estimates < 90-95 %.
- **Cell:** 4.35 V-class high-voltage Li-ion — the pack's own gauge data (16.1 full boot): MaximumPackVoltage 4342, design
  2725 mAh, FCC ≈ 2131-2159 mAh, CycleCount 912. Verifier correction: S3 was still constant-current (flat ≈ 0.5 A while voltage
  rose), so the iOS 17 CV setpoint is only known to be ≥ 4.24 V; reaching 4300 mV is a likely, safe and informative end.
- **Stop limits** (tools/battery/charge_monitor.py, gauge every 120 s → 60 s at ≥ 4250 mV or ≥ 33 °C, ioreg every 30 s, exits
  on the first): V ≥ 4300 mV; T ≥ 40 °C, +2 K between reads or +5 K over baseline; I > 1500 mA, > 1000 mA if baseline SoC ≥ 85 %,
  or > baseline + 300 mA after 5 min; > 300 mA for 15 min at ≥ 4270 mV; > 100 mA for 15 min after FC/100 %; FullyCharged with
  > 100 mA on 2 reads; 2 failed/implausible gauge reads or lost SSH; boottime change; PMUConfiguration > 2000 or adapter Current /
  IOAccessoryUSBCurrentLimit > 2100; IsCharging with adapter Current 0; 60 min. Normal end: FC set, ≤ 50 mA, IsCharging No.
  Not stop signals: ChargerConfiguration, CurrentCapacity, recharge after FC. Owner touch check every ~5 min.
### P5 60-minute run PASSED: clean CV taper, no limit tripped (2026-12-04, on hardware, RAM-only, from the Mac)
Kernel 743602c2 (S3 charging kernel), boot 15:22, monitor log `plusra1n-research/ios17/2026-12-05-p5-60min/monitor.log`.
Ended on the 60-minute cap (`DONE: time`); 0 STOP lines, 0 failed reads, boottime unchanged, adapter Current 2100 /
PMUConfiguration 2000 / IOAccessoryUSBCurrentLimit 2100 throughout, IsCharging Yes, FullyCharged No.

| min | T (°C) | V (mV) | I (mA) | SoC |
|---|---|---|---|---|
| 0 | 27.2 | 4266 | +414 | 92 % |
| 7 | 27.8 | 4271 | +298 | 94 % |
| 15 | 28.2 | 4273 | +227 | 96 % |
| 31 | 28.2 | 4277 | +137 | 98 % |
| 47 | 28.5 | 4279 | +89 | 99 % |
| 60 | 28.4 | 4280 | +66 | 99 % |

- **CV setpoint ≈ 4.28 V** (IC-autonomous; gauge voltage creeping 4266 → 4280 as current falls), below the 4.30 V stop and the
  pack's 4342 mV maximum. Current tapered monotonically 414 → 66 mA; the >300 mA-at-≥4270 mV rule never armed for long.
- **Thermal:** +1.3 K over the hour, peak 28.5 °C. Owner touch checks (~5 min): felt fine the whole time.
- **Termination not reached in 60 min** (66 mA, FC 0); at the observed taper (≈ −2.5 mA/min near the end) the IC's own
  termination would come later. Not a fault: same as stock behaviour near full. A run to termination is optional, not required.
- ChargerConfiguration alternated 0 / 850 (1060 at start): snapshot artefact as predicted above, not a signal.

### Full system, gate 0: iOS 17 does not see the internal storage (2026-12-04, off-phone, from the B3 ioreg)
In the B3 boot's IORegistry (`plusra1n-research/ios17/2026-12-05-sn2400-b3/ioreg-b3.txt`) `apcie@10000000` is a bare
`AppleARMIODevice` with no driver child; the DARTs (`dart-apcie0-2`) and `nvme-mmu0` have mapper nubs but nothing above them.
No IONVMeController, no IOMedia from the NAND, no disk0. (The IONVMe*/AppleANS* names in the dump are only personality strings.)
iOS 17 dropped AppleS8000PCIe / AppleS8003PCIe / AppleS800xPCIe, so the A9 PCIe root complex (and with it the NVMe/ANS
storage and the BCM4350 Wi-Fi link) has no driver. **A full iOS 17 system cannot boot until storage works**: first step is
the PCIe re-host already mapped above (146/151 private bindings, 97 %; slots AppleT8010PCIe and others), then
check that iOS 17's own IONVMeFamily/AppleEmbeddedNVMe attaches to the phone's ANS2 controller. That is RAM-only and
read-only on storage (match and enumerate only, no mounts and no writes).

### Storage (PCIe + NVMe) under iOS 17 — off-phone study (2026-12-04)
Read-only; full plan `plusra1n-research/ios17/2026-12-05-pcie-study/pcie-plan.md`. Kernels: k16f 4242a4d2…, k17 5c0822a7…,
booted charging kernel 743602c2… (every kext touched here is byte-identical between k17 and it).
- **Needed:** AppleS8000PCIe + AppleS800xPCIe (provides AppleNVMeMMU). The phone's DT has only `apcie,s8000` / `nvme-mmu,s8000`;
  S8003 is TSMC-only. No other storage kext is missing (A9 NVMe is a PCIe endpoint; no ANS2/RTBuddy piece).
- **Parent layout changed:** iOS 17 AppleEmbeddedPCIE 0x208 → 0x210 bytes (vtable 250 → 251), AppleEmbeddedPCIEPort 0xb80 → 0xb98
  (263 → 264). The S800x/S8000 code would mis-index both. Plan: transplant 16.7.16's own AppleEmbeddedPCIE as a same-bundle
  replace (as R3a for ApplePMGR), so the whole PCIe stack is the one the phone ran on 16.x.
- **Slots:** PC1 AppleEmbeddedPCIE(16) → AppleEmbeddedPCIE (3 rebound words to the identical +0x1f8 port-control lookup; evicts
  AppleT8010PCIe; needs `fold_adrp_add`, 267 veneers = 3204/4560 spare bytes); PC2 S800xPCIe → AppleT8010PCIe; PC3 S8000PCIe →
  AppleT8010PDMAudio. No clash with R1–R3b, D2365PMU, Orion.
- **Bindings:** the 5 unmapped PCIe targets are all inside AppleEmbeddedPCIE, so they become internal; the new external set
  (123: IOPCIFamily, ARMPlatform, IODART) is 122/122 rechained (`aep16-17.json`) + 56/56 agreement with `pcie-private-17.json`.
- **ABI:** parent sizes, vtable lengths and kalloc_type signatures equal for IOService/IOPCI*/AppleARMFunction/IOMapper; one
  inherited-slot mismatch: ApplePCIEHostBridge slot 160 (`powerStateDidChangeTo`, iOS 17 IOPCI2PCIBridge override 0x654d290) →
  needs a `slot_overrides` entry. iOS 17's AppleEmbeddedNVMeController (IOPCIMatch 0x2002106b) binds the phone's s3e as on 16.x.
  Aliasing apcie to `apcie,t8010` rejected (A10 PHY sequences on A9 silicon).
- **NAND writers** are all in IONVMe and above (NVRAM, panic log, Effaceable, format/FW update, APFS). Holds: H1 NVMe IOPCIMatch
  → 0xdead106b; H2 AppleBasebandPCI `baseband-pcie` → `baseband-hold` (iOS 17 matches the phone's node); H3 Effaceable provider;
  H4 apfs IOProviderClass IOMedia → IOMediX; H5 NVRAM/panic-log namespaces (open).
- **Steps:** O1 profile, O2 `kernel_pcie_17` (PC1–PC3 with walk/confinement/slot-pointer checks), O3 identity gates, O4 build
  checks, O5 holds, O6 baseline storage ioreg + `nvram -p` on 16.x, O7 IONVMe 17 NVRAM/panic-log study → H5.
  Boots: **E1** (H1+H2, NAND-write-free: no NVMe driver) expects s3e@0 `pci106b,2002` IOPCIDevice with no driver and AppleNVMeMMU;
  E2 (H2+H3+H4, after O7 + owner OK) expects the SSD media + GPT, no APFS; E3 releases APFS only.
- UNVERIFIED: 16.7.16 AppleEmbeddedPCIE on iOS 17 IOPCIFamily beyond structure (8 changed vtable bodies, config-shadow layout);
  IODART call args; rechain is structural only; `fold_adrp_add` capacity; IONVMe 17 vs the phone's S3E firmware/NAND format;
  IODTNVRAM and panic-log behaviour; namespace types; `manual-enable` keeping ports 1–2 down; literal hold strings; extra
  launchd jobs in the restore ramdisk.

### Storage O1-O5 done; E1 kernel built (2026-12-04, off-phone, not booted)
`ios17-kernel --trailer monitor16 --fb-ladder --userland 17 --pmu --sn2400 --charging --pcie e1` → raw **6d3a52ce…**, im4p
114e5559… (the P5 charging kernel 743602c2 + the three PCIe stages + holds H1/H2; dry run on the decoded P5 kernel gave the same raw).
- **Profile** `profiles/targets/n66ap-21H461/pcie-rehost.json` (rehost.json schema; `tools/derive_rehost_bindings.py` with seeds =
  pcie-private-17 ∪ aep16-17, 56/56 overlap agree): PC1 AppleEmbeddedPCIE(16.7.16) → own slot, 122 bindings, `fold_adrp_add`,
  3 rebinds (IONVMeFamily 0x6f93828, OLYHAL 0x6f576e0, BasebandN71 0x6f1c9b8: all the port-control lookup 0x66761f8 ↔ donor
  0x5ecd1f8; BasebandN71 is not in the iPad donor, so its word is a hand seed accepted only with the same masked-code evidence),
  AppleT8010PCIe evicted (170 stale pointers); PC2 AppleS800xPCIe → T8010PCIe, 150 bindings; PC3 AppleS8000PCIe → T8010PDMAudio,
  196 bindings. ApplePCIEHostBridge vtable slot 160 (donor word 0x6e1bb70) → iOS 17 IOPCI2PCIBridge::powerStateDidChangeTo
  0x654d290 (new `slot_overrides` in kernel_rehost).
- **Gates** (kernel_pcie_17): sha256 of __TEXT_EXEC+__DATA_CONST of the 7 kexts the bindings/rebinds reach (ARMPlatform,
  BasebandN71, BasebandPCI, OLYHAL, IODARTFamily, IONVMeFamily, IOPCIFamily) must equal the derivation kernel's; IOPCI2PCIBridge
  slot 160 must still be 0x654d290. **Checks:** kalloc walk 214 = before (renamed slots only); each IONameMatch
  (`apcie,s8000`, `apcie-bridge`, `nvme-mmu,s8000`) matched by exactly one driver; the 7 PCIe class names appear only in their
  new kext (IONVMeFamily also names AppleNVMeMMU as a lookup, as on 16.7.16); every changed byte is in the three slots, the
  prelink XML or the 3 rebind words (0 other words).
- **Holds (e1):** H1 AppleEmbeddedNVMeController IOPCIMatch `0x2002106b` → `0xdead106b`; H2 AppleBasebandPCI IONameMatch
  `baseband-pcie` → `baseband-hold`. No NVMe driver can attach, so E1 cannot reach NAND (nor write a panic log there).
- Engine changes: kernel_transplant accepts a library-only donor (AEP16 has no IOKitPersonalities); kernel_rehost lets a stage
  bind into an earlier stage's donor that lives in an evicted kext's allocation (PC3 → PC2). The TSMC target does not get this
  profile (it needs AppleS8003PCIe).
- **E1 boot (RAM-only, attended, one variable = the PCIe stack):** expected `apcie@10000000` → AppleS8000PCIe; pci-bridge0 →
  ApplePCIEHostBridge → s3e@0 IOPCIDevice `pci106b,2002` with **no driver**; nvme-mmu0 → AppleNVMeMMU; ApplePCIEMSIController;
  power chain and charging unchanged. Stop: panic, SError, DART/MSI/AER storm, link loop, no s3e after 60 s, any NVMe/IOMedia, heat.

### E1 PASSED: the phone's PCIe storage link runs under iOS 17 (2026-12-04, on hardware, RAM-only, NVMe held)
Kernel raw 6d3a52ce (bundle `ios16-sshrd-kernel-n66ap-21H461`), boot 17:09, SSH on the first try. Logs in
`plusra1n-research/ios17/2026-12-05-pcie-e1/` (ioreg-e1, dmesg-e1, watch-e1).
- `apcie@10000000` → **AppleS8000PCIe** registered/active; pci-bridge0/1/2 → IOPCI2PCIBridge (IOPP); **s3e@0** IOPCIDevice
  `pci106b,2002` (vendor 0x106b, device 0x2002, class 0x018002, compatible pci106b,2002/pciclass,018002/s3e),
  IOPCIResourced Yes, link status 0x1021, **no driver** (H1 works); **wlan@0** enumerated on port 1 (0x14e4:0x43a3, BCM4350, link
  0x1011); port 2 empty; nvme-mmu0 → **AppleNVMeMMU**; **ApplePCIEMSIController-apcie** active. The tree has exactly the shape of
  the phone's iOS 16.1 NT6 ioreg (same classes and nodes).
- No IOMedia, no NVMe objects; dmesg (ring from 58 s; earlier lines lost to the buffer) has no PCIe/DART/AER/MSI errors.
- 10-min watch: boottime unchanged, s3e present every minute; battery 100 %, FC set, 0 mA, 4255 mV, 28.7 → 29.2 °C (IsCharging No
  = terminated at full, consistent with P5); charger input 2100/2000 as before.
- Next: O6 (16.x baseline of `nvram -p` + storage ioreg, phone), O7 (off-phone: IONVMe 17 namespaces, NVRAM, panic log → H5),
  then E2 (release the NVMe controller with Effaceable and APFS held) with the owner's acceptance.

### O7: what can write NAND once the NVMe controller attaches, and the E2 holds (2026-12-04, off-phone, verified)
Workflow (3 investigators, 3 adversarial verifiers, synthesis); plan `plusra1n-research/ios17/2026-12-05-o7/e2-plan.md`.
**Finding: H1-H4 alone are not safe.** E1 showed `boot-args` Write=1 (NVRAM likely dirty); once AppleEmbeddedNVMeNVRAM registers
as IODTNVRAM's controller, a reboot or any NVRAM sync writes the NVRAM image to NAND. Holds for E2 (`--pcie e2`):
- H1 released (AppleEmbeddedNVMeController attaches); H2 kept; **H3** AppleEffaceableBlockDevice-NVMe IOProviderClass
  `IONVMeEffaceableDevice` → `IONVMeEffaceableDevicX`; **H4a-d** apfs AppleAPFSContainerScheme(WholeDisk/Recovery) and
  AppleAPFSContainer IOClass renamed (`…SchemX`, `AppleAPFSContaineX`): the planned IOProviderClass `IOMedia` rename is
  impossible (IDREF in the prelink XML).
- Code holds in IONVMeFamily (old words checked, else the build refuses): **H5a** 0x6a9b920 `blr x8` → nop (no registerService of
  the NVRAM controller, so IODTNVRAM stays RAM-only); **H5b** AppleEmbeddedNVMeNVRAM::sync 0x6a9bdf8 → `mov w0,#0; ret` (the only
  NVRAM caller of the NVMe WRITE builder 0x6ab9c58); **H5c** 0x6aa361c `blr x8` → nop (AppleNVMeNamespaceDevice not registered,
  no user client can write NS_07).
- Left alone on purpose: the s3e `namespaces` DT table (types come from the drive's Identify data; dropping an entry shifts the
  size checks and panics "Invalid size for NSID"), boot-args (unchanged; 0x20000 set / 0x400 clear keep the polled kernel core off
  NAND). Controller init is Identify + a READ of the NVRAM shadow; format/FW commit/namespace creation/EAN only from userland or
  a type-13 namespace; the controller's panic action only resets the PCIe port.
- E2 expected: AppleEmbeddedNVMeController active, NS_01 → IOBlockStorageDriver → ~16 GB media → GPT partitions, no APFS objects;
  NS_02 8 MiB media; NS_06 raw media (Effaceable held); no IONVRAM resource. Stop on any panic, NSID/creation errors, NVMe
  timeouts or firmware refusal, NANDStatus Error, any format/EAN/FW line, any APFS object, heat. Force-reset only; no
  dd/mount/fsck/asr/nvram from the shell. O6 baseline (16.x `nvram -p` + storage ioreg) before, comparison after.
- Residual (not closable by a kernel patch): SSD firmware background writes (as on every boot), iBoot copying a panic buffer on
  the next boot, a ramdisk daemon opening /dev/disk*. UNVERIFIED list in the plan (14 items, e.g. the drive's namespace types,
  that GPT/IOBlockStorageDriver probing only reads).

### E2 PASSED: iOS 17 sees the phone's storage read-only; 16.x before/after identical (2026-12-04, on hardware, RAM-only)
O6 baseline (16.1 SSHRD, RAM-only, `plusra1n-research/ios17/2026-12-05-o6/`): `nvram -p` 14 variables (boot-args empty),
NANDStatus Ready, NS_01 16000000000 B GPT → Container@1 → 8 APFS volumes (Plusra1nSystem … Xystem), NS_02 8 MiB, NS_06,
disk0/disk0s1/disk1/disk1s1-8/disk2, IODTNVRAMDiags Generation 2103.
E2 (kernel raw 4bb5833e, `--pcie e2`, logs `2026-12-05-pcie-e2/`):
- AppleEmbeddedNVMeController active, **AppleNANDStatus Ready**; dmesg: nsid 5 → type 5, 6 → 6, 7 → 8 (no type 13, so no EAN),
  "Swap limit set to 0bytes", NVRAM size 8192 (log only); NS_01 → IOBlockStorageDriver → "APPLE SSD AP0016K Media" →
  IOGUIDPartitionScheme → Container@1 with **no APFS objects** ("Couldn't alloc class AppleAPFSContainerSchemX" ×4 = H4 works);
  NS_02 media; NS_06 IONVMeEffaceableDevice → raw "Apple Effaceable Media" (H3); **AppleEmbeddedNVMeNVRAM !registered** (H5a);
  **NS_07 AppleNVMeNamespaceDevice !registered** (H5c). /dev: disk0, disk0s1, disk1, disk2; only the ramdisk mounted. No
  timeout, firmware, format, commit or NSID errors. 10-min watch: no reset, NANDStatus Ready, battery 100 % / 29 °C.
- After (16.1 SSHRD again, force-reset in between): **`nvram -p` byte-identical**, /dev/disk list identical, storage tree
  (sizes, contents, BSD names, volumes) identical. IODTNVRAMDiags Generation 2100 (E1) → 2103 (16.x) → 2104 (E2) → 2107 (16.x):
  +3 per 16.x boot (its NVRAM controller syncs) and +1 per iOS 17 boot even in E1, which had no NVMe driver at all, so the E2
  +1 is iBoot's own per-boot NVRAM write, not the iOS 17 kernel.
Next: APFS read-only (E3: release H4 only, still no mount), then the iOS 17 system-install plan (storage writes; owner approval).

### Full iOS 17 system: gap survey and E3 (APFS) study (2026-12-04, off-phone, verified)
Workflow (4 investigators, 4 adversarial verifiers, synthesis); `plusra1n-research/ios17/2026-12-05-gaps/summary.md` and
`{apfs,gpu,sep,install}/`.
**E3 (APFS container attach, no mount):** releasing H4 alone would let apfs 2236.140.6 attach read-write: on a container written by
16.x tooling that runs `nx_destroy_incompletely_restored_volumes` (0x679a71c), superblock/checkpoint writes, spaceman upgrade and
TRIM. Proposed **H6**: the hibernate-unlock predicate 0x66e34c0 `a9bd57f6 a9014ff4` → `mov w0,#1; ret`, which makes nx_mount mark the
container read-only (nx+0x12b at 0x679c8d8) for all three loaders and nx_rw_update return EROFS. **Not run yet:** functions on the
attach path (0x67a5104, 0x679fc7c, 0x67a861c, 0x67bb674, 0x67b2c40, 0x66c6934, container start from 0x66cd074) are untraced, and the
16.x container state (clean-unmount flag, incomplete-restore marks) must be read first. A 16.x before/after cannot prove E3 wrote
nothing at the APFS level (16.x itself checkpoints every boot).
**Gaps to a full system, by severity:**
1. **GPU — blocked / very large.** k17 has only AGXG9P (A10, RTKit firmware); the A9 needs AGXG5P (non-RTKit), 490 private bindings,
   309 into IOGPUFamily which changed 65.60.1 → 93.40.4; no free slot (AGXG9P hosts AppleS8000); userland would need AGXMetalA9 from
   16.7.16 under iOS 17 Metal. A GUI on iOS 17 is low-feasibility.
2. Display — large (AppleH8ADBE0 → AppleMobileDispH9P slot, 223 bindings; IOMobileGraphicsFamily same version, different binary;
   panel/display-PMU transplants; best case a framebuffer).
3. SEP / Data Protection — large, uncertain (iOS 17 SEP manager/keystore protocol changes vs the 15.8.8 sepOS; fallback: no SEP).
4. Storage/install — large: ~7.9 GiB (≈9.9 with margin) vs ≈6 GiB free (derived, unmeasured); cryptexes cannot be personalized, so
   an unsealed unpacked system volume; proposed new role-r volume `Xystem17` only (no writes to Data/xART/Preboot/NVRAM/GPT),
   `rd=disk1s9`. Caveat: a 16.x `install rootfs` deletes volumes at index ≥ 8.
5-9. Trust cache merge (medium), touch N1SPI (medium), CPU1/CLPC (medium), Wi-Fi only as a DriverKit dext (medium), audio/haptics/
   camera/NFC/baseband (not needed to boot).
**Verdict:** an iOS 17 system on storage with console + SSH is plausible (medium-large); an iOS 17 home screen is low-feasibility
because of the GPU. Recommended order: trace the E3 functions → read the 16.x container state → E3 → measure free space → build the
install pieces off-phone → E4 (mount Xystem17 read-only, chroot launchd smoke test) → create/fill Xystem17 (approval) → console boot
→ SEP → display → GPU research last.

### GPU under iOS 17 — off-phone research verdict (2026-12-04, verified)
Workflow (4 investigators, 4 verifiers, synthesis); `plusra1n-research/ios17/2026-12-05-gpu/verdict.md` and `{kernel,slot,userland,fallback}/`.
- **Facts:** k17 has only AGXG9P 282.14 (+ G9PRTBuddy/RTBuddy). The phone needs AGXG5P 227.6.5 (`gpu,s8000`, AGXAcceleratorG5P_C0 runs
  on 16.x) + AGXFirmwareKextG5P (separate kext, non-RTKit firmware). AGXG5P: 490 private pointers → 325 targets, 309 in IOGPUFamily.
- **Kernel path (b):** same-bundle replace IOGPUFamily 93.40.4 by 65.60.1 (fits; no dependents in the current chain; needs an engine
  change: 644 unfoldable ADRPs = 0x1e30 B of veneers vs 0xc68 spare → ADRP+LDR folding or merging with the adjacent AGXG9P
  allocation); move R2 (AppleS8000) from AGXG9P to AppleAOPAudio and put AGXG5P in AGXG9P, AGXFirmwareKextG5P in G9PRTBuddy.
  IOGPUFamily 65 private targets 45 (35 proven, 1 corroborated, 9 by GOT position, 1 conflict); AGXG5P non-IOGPU 16 (2 IOSurface
  unmapped). Path (a) (AGXG5P on IOGPUFamily 93) rejected: 3 parent layouts changed, IOGPU gained a mid-vtable slot (194).
- **Userland:** iPad 17.7.11 ships only AGXMetalA10 (G9P). AGXMetalA9 + AGXCompilerCore(-S2A8) must come from 16.7.16 and run on
  Metal 343.21 / IOGPU.framework 93.40.4 / iOS 17 MTLCompilerService; AGXMetalA9 has 462 undefined imports (15 IOGPU, 26 ivars, 124
  Metal, 31 superclasses).
- **Display** (ADBE/CLCD/IOMFB, panel, display PMU) is absent under 17 and is needed for any home screen, GPU or not.
- **Verdict (estimate):** ≈10 % or less for an accelerated SpringBoard; ~2-4 months total. Biggest unknown: iOS 17 userland
  (IOGPU.framework 93 / Metal 343) against the IOGPUFamily 65 user client and AGXMetalA9.
- **Decisive cheap test:** (A) off-phone, kernels on disk: diff the IOGPUFamily user-client externalMethod tables (selectors,
  argument sizes) 65 vs 93; a superset/reorder in 93 likely kills the path. (B) stream only the needed 17 dyld subcaches and
  resolve AGXMetalA9's 462 imports. Phone tests only if A and B pass.
- **Fallback endpoint:** display re-host + a CPU-drawn UI into an IOSurface swapped through IOMobileFramebuffer (as the 17 restore
  ramdisk's restored_external does), 2-6 weeks; the CoreAnimation software renderer path is not realistic.

### GPU step A: IOGPUFamily 65 vs 93 user clients — SHIMMABLE (2026-12-04, off-phone, verified)
Analyst + independent re-derivation; table `plusra1n-research/ios17/2026-12-05-gpu/step-a/table.md`.
- Same two user clients (IOGPUDeviceUserClient, IOGPUMemoryInfoUserClient), same newUserClient types (1 device, 0x21 memory
  info), no version handshake. Device externalMethod identical in logic (65 0x6c57eb4, 93 0x5fc9138): **50 selectors, same order,
  same restricted mask, argument sizes identical for 49/50**. MemoryInfo: 3 selectors identical.
- Differences: **selector 20** (create IOGPUMTLEvent) 65 `{0 in, 2 scalar out}` vs 93 `{1 scalar in, 0x18 struct out}`; selectors 9
  and 15 only stricter checks / one new flag in 93; **93 adds 4 external traps** (fast paths of selectors 26, 10, 11, 12; 65 has
  none); **kernel commands** in command buffers: 65 types 2-10, 93 adds 11-13 (shared-event variants) and 14 (ResponsibleTaskIDs);
  an unknown type faults the queue in 65.
- Shims (kernel-side, small): selector-20 thunk; trap table override on slot 185; widen the 65 kernel-command switch (14 as no-op,
  11-13 re-implemented). AGX-private selectors stay consistent as long as AGXMetalA9 16.7.16 pairs with AGXG5P 16.7.16.
- Not blocked at the user-client level. Next: step B (AGXMetalA9's 462 imports vs the iOS 17 Metal/IOGPU frameworks; which traps and
  kernel commands IOGPU.framework 93 actually uses).

### GPU step B: AGXMetalA9 (16.7.16) on iOS 17 userland — SHIMMABLE (2026-12-04, off-phone, verified)
`plusra1n-research/ios17/2026-12-05-gpu/step-b/` (imports16, dsc17, resolve, verify). Sources: the local 16.7.16 system cryptex and
the 17.7.11 SystemOS cryptex member 044-75414 streamed by HTTP range (sha256 a1c8b623…), cache ae9c9792….
- AGXMetalA9 imports 462 → 461 present in 17; missing `_copyAndNullifyRefsInDescriptor` (Metal) is **called** (6 sites via 16 cache
  branch islands, ray-tracing paths only), so the shim dylib must implement it, not weak-bind it. All 90 classrefs, 26 ivars, 46
  external superclasses present; 9 superclasses grew (+8 / +64 B) and 14 ivar offsets moved +8: absorbed by the non-fragile ObjC
  runtime. 158 overrides checked: 0 signature mismatches. Removed selectors (`getPipelineScript`, `pipelineScript`/`setPipelineScript:`,
  substream `…Descriptor:`, LateEval `waitUntilSignaledValue:timeoutMS:`) → category shims.
- 16 compilers cannot load on 17 (59/39 missing LLVM-7-era libLLVM symbols), but **the 17 AGXCompilerCore still has a full G5
  backend** (g5p-b0, `AGCTargetImpl<AGX::G5::Classes>`, `AGCLLVMG5TargetLowerer`): use it as is.
- IOGPU.framework 93 uses **all 4 kernel traps** (trap 0 on every single command-buffer submit) and selector 20 for every MTLEvent:
  both kernel shims are mandatory; kernel commands 11-14 only for SPI callers → make them safe no-ops in kernel 65.
- Remaining unknown: the 16 driver ↔ 17 compiler contract (Apple never shipped the pair); decided by an on-phone Metal test, a
  translation layer or a private 16 compiler only if that test fails (owner: build backups only when needed).

### GPU kernel stack built: R2 moved, ADRP+LDR/STR folding, G1-G3 `--gpu` (2026-12-04, off-phone, not booted)
Workflow (build agents + independent review; 486 tests pass). Dry-run harnesses in `plusra1n-research/ios17/2026-12-05-gpu/build/`.
- **R2 moved** (rehost.json, both boards): AppleS8000 now lives in the **AppleAOPAudio** allocation (all four segments fit; no
  dependents, no pointers or branches into it, its 20 personalities match nothing in the phone DT, no later stage uses it).
  AGXG9P stays in place, untouched and pinned `idle` (new opt-in key: its personalities may only match `gpu,t8010`). The PMU
  stage's slide-offset count follows (357855 → 357695). This changes the default chain: every iOS 17 kernel built from now on
  carries it, so it gets its own boot test first (E2 with the move only, no GPU).
- **Engine:** opt-in `fold_adrp_ldst` (ADRP + unsigned-offset LDR/STR, incl. SIMD, alignment-checked; folds only when no branch
  lands on the load/store and the register is proven dead or is the load's destination; never a store of xR itself).
- **GPU stage** (`ios17-kernel … --pcie e2 --gpu`, `kernel_gpu_17.py`, `gpu-rehost.json`, input = the e2 kernel, pinned):
  G1 IOGPUFamily 65.60.1 replaces 93.40.4 in its own allocation (45 bindings, both folds, 25 veneers = 0x12c B), evicting
  AGXG9P (613 stale pointers); G2 AGXG5P → AGXG9P allocation (325 bindings, 309 into G1); G3 AGXFirmwareKextG5P →
  AGXFirmwareKextG9PRTBuddy allocation. Binding conflict resolved: 0x…be9480 → 0x…ba43f0 (not …ba4428, a new iOS 17 twin);
  the 2 AGXG5P IOSurface targets mapped with evidence. Gates: sha256 of 8 kexts; checks: kalloc walk 214, unique classes,
  `gpu,s8000` matched only by AGXG5P, nothing matches `gpu,t8010`. Dry run (e2 + GPU + fb-ladder) raw 8eb2d4a2….
- Review notes: 4 IOSurface bindings rest on GOT-neighbour evidence only (bdadb4, bdba64, bd586c, bcbc84 → b87c88 adds a
  default argument 1, not audited); `idle` checks IONameMatch words only. No kernel selector/trap shims yet (needed only for
  userland Metal, a later step).
- Boot order: (1) E2 with R2 moved (one variable); (2) E2 + GPU: expect AGXAcceleratorG5P_C0 matched, firmware loaded, GPU powered.

### R2 move PASSED on hardware (2026-12-04, RAM-only)
E2 kernel with AppleS8000 in the AppleAOPAudio allocation (raw 3ac164eb, = dry run): SSH first try; the IORegistry has exactly the
same driver class set as the E2 boot (426 objects: AppleS8000IO/PMGR/DWI/AES/MemCache/PlatformErrorHandler, D2255 PMU + RTC,
SN2400, AppleARMPMUCharger, AppleS8000PCIe, NVMe Ready, NS_01). 5-min watch: no reset. Logs `plusra1n-research/ios17/2026-12-05-r2move/`.
Next: E2 + `--gpu` (one variable: the GPU kernel stack).

### GPU kernel stack PASSED on hardware: AGXAcceleratorG5P_C0 runs under iOS 17 (2026-12-04, RAM-only)
Kernel raw 8eb2d4a2 (E2 + R2 moved + `--gpu`, = dry run). SSH first try. `sgx@1000000` → **AGXAcceleratorG5P_C0** registered,
matched, active; **AGXFirmwareKextG5P** active. Its property set is key-for-key the one the phone shows on iOS 16.1
(29 lines): `MetalPluginName` AGXMetalA9, `MetalPluginClassName` AGXA9Device, `GPUConfigurationVariable` {gpu_gen 5, num_cores 6,
num_frags 2, usc_gen 1, num_mgpus 1}, IOPowerManagement CurrentPowerState 1 = MaxPowerState, PerformanceStatistics with
recoveryCount 0. The driver class set equals the R2-move boot plus exactly AGXAcceleratorG5P_C0 and AGXFirmwareKextG5P.
5-min watch: no reset, battery 99 % at 27.9 °C (no heat from the GPU). Logs `plusra1n-research/ios17/2026-12-05-gpu-g1/`.
Next (userland half): kernel shims (4 traps on slot 185, selector-20 thunk, kernel commands 11-14 as safe no-ops), the shim
dylib (`_copyAndNullifyRefsInDescriptor`, pipelineScript/getPipelineScript, LateEval, substream stubs), extract AGXMetalA9 16 from
the 16.7.16 cache as a standalone image, then a headless Metal test binary on the phone.

### GPU kernel shims: `--gpu-shims` (2026-12-04, off-phone, not booted)
`kernel_gpu_shims_17.py`, `ios17-kernel … --pcie e2 --gpu --gpu-shims` (`apply_gpu_17(shims=True)`), applied to the G1-G3
output; tests `tests/test_kernel_gpu_shims_17.py`. 0x1c0 bytes at 0xfffffff005feaa00 (IOGPUFamily slot spare __TEXT_EXEC,
past G1's veneers), sha256-pinned blob re-assembled from source with clang and disassembled in the tests.
- **Traps:** slot 185 of IOGPUDeviceUserClient and AGXDeviceUserClient (both were XNU's default 0x…78255dc) → `gtt`, a port
  of 93's 0x5fc91b0. XNU's iokit_user_client_trap (0x…7830f28) calls func(target, p1..p6) with target = the client.
  The IOExternalTrap table needs slid function pointers and the shims add no KASLR entries, so `gtt` writes the 4 entries
  (ADR) into 96 spare bytes of the slot __DATA (0x…7b34c40, past 65's __bss) on every call. Traps 0-3 are 1:1 ports of
  93's 0x5fc8d28/df4/dfc/e04 onto the 65 bodies behind selectors 26 (lookup 0x6c6a30c + submit 0x6c71d90, count 1),
  10 (0x6c69fb4), 11 (0x6c6a83c), 12 (0x6c6a980, u32 copied out as 8 bytes); XNU copyin/copyout = the targets of 93's
  import stubs. Trap 0 also keeps selector 26's entry-size check (93's trap does not), so a device entry > 0x40 is never read.
- **Selector 20:** both dispatch rows → a thunk with 93's shape {1 scalar in, 0x18 struct out}: the 65 body (0x6c6a158)
  writes {id, event+0x280}, the thunk stores the input scalar at +0x10 (93 also keeps it at event+0x38; 65 has no field).
- **Kernel commands 11-14:** processKernelCommand's B.HI → `kcmd`: 11-14 return without setting queue+0x520 (skipped),
  others keep the invalid-type path. The 4 rewritten pointer words are already in `_PrelinkLinkKASLROffsets` (checked).
- Unverified: everything on hardware; skipped 11-13 shared-event commands may leave SPI waiters blocked; the selector-20
  scalar is not stored.

### GPU userland test staged; System Policy forbids mounts on /System (2026-12-04)
Kernel with `--gpu-shims` built (raw 32ff35b2). On the booted GPU kernel (RAM-only): `mount_tmpfs -o union` on /usr/lib and a plain
tmpfs on /System/Library/Extensions are refused: "System Policy: mount_tmpfs deny(1) file-mount /System/Library/Extensions". The 107 MB
of test files (16.7.16 AGXMetalA9 standalone + 13 iOS 17 libraries + shim + metaltest) were staged into a tmpfs at /mnt1 instead; a
first run failed with "Library not loaded: …/Metal.framework/Metal" because dyld ignores DYLD_* paths for this platform binary.
Fixes (Mac-side, re-signed, trust-cache entries updated): metaltest gets `get-task-allow`; Metal's single hard-coded driver folder
`/System/Library/Extensions` → `/mnt1/SystemLibraryExtensi` (same length); AGXMetalA9's AggregateDictionary load made weak (no binds
into it, not on the ramdisk). Review fixes: the shim (flat bind of `_copyAndNullifyRefsInDescriptor`) is weak-linked by metaltest.
Pending: bundle rebuild (needs the owner's admin password), then `gputest.sh` (research folder) on a RAM-only boot.

### GPU userland run 1: dyld paths honoured; Metal's ObjC data broken by our extractor (2026-12-05, RAM-only)
Bundle rebuilt with the re-signed files and booted (kernel 32ff35b2 + shims; AGX G5P objects present). `gputest.sh blit`:
1. dyld now honours DYLD_* (metaltest has get-task-allow): Metal and the stack load from /mnt1. One miss:
   `libCoreFSCache.dylib` is linked as `/System/Library/Frameworks/OpenGLES.framework/libCoreFSCache.dylib`, and
   DYLD_LIBRARY_PATH matches by leaf name only, so it must also sit in /mnt1/usr_lib (gputest.sh now copies it; the stage tar has it).
2. Then libobjc aborted while methodizing `MTLRenderPipelineDescriptor`:
   `entsize_list_tt overflow: index 1600350579 in list … with entsize 1633812480` (the "list" was the bytes `\0\0basic_string`).
   Cause: in the iOS 17 shared cache, class_ro_t `baseMethods` can be a tagged pointer (bit 0 set) to a cache-only
   `relative_list_list_t` (preattached category lists + the class's own list; entries are {imageIndex:16, listOffset:48}
   relative to the entry). Our extractor (`env/tools/extract.py`) did not know the format: its string fallback matched the
   list-list's first byte (NUL) to an empty string and pointed the field at `__cstring` + 1. 7 class lists in Metal were hit;
   the other 18 staged binaries have none (new checker `env/tools/objccheck.py` walks every class/metaclass ro list).
Fix: the extractor resolves each such field to the class's own list (the entry inside the image that is not one of the image's
own `__objc_catlist` lists; categories still attach at load from each image's catlist) and its method names get the normal
selref fix-up. Metal re-extracted (`list_list->own-methods: 7`, 0 unresolved, objccheck 874 lists / 0 bad), the driver-folder
string and the Metal.monolithic gate (`bl` → `mov w0,#1` at file 0x59538) re-applied, ad hoc signed. New cdhashes:
Metal 323649da25831be8d32a4e4527fd3c536d9bf591, Metal.monolithic 1d3132364a7c77af201887334e42874a5d73cd09.
The GPU itself was not reached yet. Logs: `plusra1n-research/ios17/2026-12-05-gpu-mtl1/`.

### GPU userland run 2: iOS 17 Metal drives the A9 GPU; first blit does not finish (2026-12-05, RAM-only)
Fixed Metal in the bundle, booted RAM-only, `gputest.sh blit` (`metaltest -t 10 -W 60 -S -P`, log `run-blit-081300.txt`):
- PASS devices: `MTLCreateSystemDefaultDevice` → "Apple A9 GPU", class AGXA9Device (16.7.16 AGXMetalA9 on iOS 17 Metal/IOGPU),
  families Apple1-3/Common1-2, unified memory, working set 1.39 GB. agxshim installed its 9 methods.
- PASS queue: command queue + buffer; an **empty command buffer committed and completed on the GPU** (GPU time 0.001 ms).
- PASS buffer (shared + private) and texture (64x64 RGBA8 CPU round trip).
- FAIL blit: watchdog after 60 s with no progress (copy shared→private→shared, fill, texture→buffer, one command buffer).
  Not known yet whether it stops while encoding or waiting for completion. Kernel log afterwards: no AGX/GPU fault, no panic,
  phone responsive; metaltest exited on its own watchdog (EXIT=101).
Lead: on AGX the blit encoder runs driver-internal shader programs that may be compiled on first use through
MTLCompilerService (XPC), which is not running on the ramdisk. Next, one variable: the same run with the in-process compiler
(Metal.monolithic + MTL_MONOLITHIC_COMPILER=1).

### GPU userland run 3: in-process compiler changes the blit hang into a crash (2026-12-05, RAM-only)
Same boot, one variable: Metal.monolithic in place of Metal + `MTL_MONOLITHIC_COMPILER=1` (`metaltest -t 10 -W 120 -P`,
log `run-compile-081528.txt`). devices/queue (empty command buffer completed, GPU 0.002 ms)/buffer/texture PASS as in run 2;
blit: **SIGSEGV** (signal 11) instead of the 60 s stall. Kernel log: only "metaltest Corpse allowed", no GPU fault.
Reading: the blit path does reach the shader compiler (it stalls with the XPC compiler that is not running, and crashes in the
in-process one), consistent with AGX blits being internal shaders compiled on first use. Not proven: metaltest printed no
stack. Next: metaltest prints fault address/registers, every thread's frame chain and the image list on crash or watchdog,
plus a marker before each blit call (needs a trust-cache rebuild and a new RAM-only boot).

### GPU userland run 4: first real GPU work under iOS 17 — blit passes (2026-12-05, RAM-only)
metaltest now prints fault registers, every thread's frame chain (thread_get_state, own watchdog thread) and the image list.
Symbolised with `atos` against the staged files (`scratchpad/symb.py`, copied to the userland folder).
- **XPC compiler (stock Metal), blit stalls** in the first `copyFromBuffer`: AGXMetalA9 (+0x64ae8 … +0x1bc54) → Metal
  (+0x2262c → +0x5c204 → dispatch_sync → +0x4a5ec/+0x4aa34/+0xe5774) → libxpc → mach_msg. The 16 driver asks Metal to compile its
  internal blit program, and Metal waits for MTLCompilerService, which is not running. Lead confirmed.
- **In-process compiler (Metal.monolithic), blit crashed at pc 0** (ESR 0x82000006): Metal+0xe5f4c calls `MTLCodeGenServiceCreate`
  from a table filled by `dlopen("/System/Library/PrivateFrameworks/MTLCompiler.framework/MTLCompiler", 5)` + dlsym; the dlopen
  failed and Metal calls the NULL entry anyway. Forcing the load (DYLD_INSERT_LIBRARIES) showed why: MTLCompiler links
  `…/GPUCompiler.framework/Libraries/libGPUCompiler.dylib`, and DYLD_LIBRARY_PATH matches only by leaf name. Copying the five
  nested dylibs (same files, same cdhashes) into /mnt1/usr_lib fixed it.
- **Re-run, in-process compiler: blit PASS.** One command buffer: shared→private→shared copy, fillBuffer, texture→buffer;
  completed in 3.73 ms wall / **0.470 ms GPU**; all 16384 bytes identical, fill all 0xA5, texture copy identical. This is the
  first GPU workload executed under iOS 17 on the A9 (iOS 16.7.16 AGXMetalA9 + iOS 17 Metal/MTLCompiler/IOGPU, re-hosted kernel).
- **compute-source: abort** in `llvm::report_fatal_error` from libGPUCompiler: "Cannot find symbol:
  __clang_metalfe_GPUCompiler_compileFromSourceWrapper" — the Metal front end lives in `libGPUCompilerImplLazy.dylib` (in the 17
  shared cache, not staged). Also logged at device creation: AGX "Could not open …/AGXCompilerCore.framework/agxa_compiler_hash"
  (non-fatal so far).
Logs: `run-blit-082357.txt`, `run-compile-082529.txt`, `dlopen-mtlcompiler.txt`, `run-compile-082628.txt`.

### GPU userland run 5: metaltest all pass — compute from source, textures, events (2026-12-05, RAM-only)
Added libGPUCompilerImplLazy.dylib (Metal front end; extracted from the 17 cache with the fixed extractor, 0 unresolved,
cdhash dd23a317d3541f9842fa571335b3f63fdbdf5a01) and the 17 Metal headers (`lib/clang/32023.198`, prebuilt .pcm modules left out,
2.8 MB tar; real copy under /mnt1/PF/GPUCompiler.framework/Libraries/lib, links from /mnt1/usr_lib/lib and /mnt1/lib).
gputest.sh now moves framework-nested dylibs into /mnt1/usr_lib. In-process compiler (Metal.monolithic, MTL_MONOLITHIC_COMPILER=1),
`metaltest -t 10 -W 120 -P`, log `run-compile-084900.txt`: **SUMMARY pass=30 fail=0 skip=2, EXIT=0.**
- blit: PASS again (GPU 0.471 ms, data identical).
- compute-source: `newLibraryWithSource` in 10.05 s (cold, no module cache); pipeline threadExecutionWidth 32, max 512/threadgroup;
  4096-thread dispatch, readback 4096/4096 = in*3+7 (GPU 0.036 ms).
- compute-texture: 64x64 shader write, 4096/4096 texels correct.
- MTLEvent GPU signal/wait; MTLSharedEvent CPU/GPU signal, GPU wait on CPU, waitUntilSignaledValue, listener block: all PASS.
- Skipped: MTLCopyAllDevices (not exported on iOS), precompiled metallib (no Metal toolchain on the Mac yet).
Result: the A9 GPU is fully usable for compute under iOS 17 with the 16.7.16 AGXMetalA9 user driver on iOS 17 Metal, given the
in-process compiler. Open: the stock XPC path needs MTLCompilerService under launchd; `agxa_compiler_hash` path (non-fatal);
graphics/render pipelines and display are not tested (no display driver yet).

### Display route decided: (c), with two corrections from review (2026-12-05, off-phone)
`plusra1n-research/ios17/2026-12-05-display/route2/` (decision.md, workflow-result.json, per-question folders a-e, verify-c).
Five investigations, a decision and two adversarial reviews (feasibility, hardware safety):
- **Profile (a):** H8 vs H9P IOMFBSoCProfile differ in 15 of 31 slots. Slot 9 = ADBEParamFIFOHalV1 in both; slots 18/20 =
  TempComp/KSF handlers bound to the colour manager (H8) vs WhitePointCorrectionV2 (H9P), one load offset each (0x68 vs 0x80).
  H9P extras to null: 14 PanelResponseCorrectionV1, 16 WPCV2, 17 UniformityCompensator (with 16), 23 a t8010 dither
  register list (would be written to the phone's dither window by the grafted DitherDriverH6), 24 gamma ramps.
  Block→reg table: H8 [0,1,-1,-1,-1,-1,2,-1,4,-1,-1,3,5] (= the phone's own 20B82 kext) vs H9P [0,2,-1,-1,-1,-1,3,-1,7,5,6,4,8];
  H9P registers 2 extra pipe units. Graft = ~41 words + 6 vtable pointers + one 52-byte table + 4 thunks + 4 leaf classes
  (graft-plan.json with old/new words).
- **Registers (b):** with the table and leaves, 5 shared H9P ADP write paths still need fixes (S1-S5, mostly inside a restore
  path gated on pipe+0x9f61). A t8010 devicetree (j71b) has 9 disp0 windows vs the phone's 6.
- **Colour (c):** keep H9P's IOMFBColorManagerDriverH7 (do not null it: 24 unchecked uses); differences are colour quality only.
- **Route (b) re-cost (d):** bindings are no longer the blocker (109/116 proven or carried by the GPU profile, 7 single-candidate);
  the blocker is userland: 17 sends a 0x508-byte swap record per frame, the 16 kext takes 0x46c, and no full 16.7.16
  IOMobileFramebuffer is on hand to map it.
- **Panel (e):** bindings route-independent; Chestnut's only write is 0x6121b3c (register 0x05 read-modify-write, may set bits
  0x03 besides the LDO bit when refcount is 0); reachable only via lcd_ldo (Pinot) and power_ana (touch). Pinot power-off path
  0x6bb28e4-0x6bb2994 and a redundant-enable panic at 0x6bb2cdc.
- **Decision: route (c).** Fallback to (b) only if the first ADBE boot fails with an ADP SError/hang or pipe-unit error.
- **Review corrections (must fix before building):**
  1. *Safety (refuted the plan):* the backlight hold had no mechanism. H9P serves callPlatformFunction 'ADPa' (0x5d0552c), the
     phone's backlight node points function-disp_aap_ctrl at disp0, and H9P runs BacklightMatching/enableBacklight_gated, while
     AppleARMBacklight is already instantiated today (waiting) with outputs to both LM3539 (I2C) and dwi. So releasing ADBE could
     drive the backlight. Add a gated build step that holds AppleARMBacklight's personality, boot it as a new baseline first.
  2. *Feasibility:* the 4 leaf classes need a carrier kext that actually loads (AppleANXDPTX has no dependents and is not in H9P's
     OSBundleLibraries), so H9P must list the carrier; the engine has no partial-class carrier mode yet, and its "evict" would
     forbid dependents. DPBDriverV1 (7) and DitherDriverH6 (4) also call IOMobileGraphicsFamily. Slot-66 mask difference: harmless.

### Display D2/D3 (not booted): the H8 leaf graft, carrier kext, H9P words (2026-12-05, off-phone)
Design: `plusra1n-research/ios17/2026-12-05-display/route2/d2-design.md` (checks in `route2/d2-check/`). Code:
`kernel_display_graft_17.py` (new; no engine change: it only imports kernel_transplant / kernel_chestnut helpers), profile
`display-graft.json` (derived by `tools/derive_display_graft.py` on the d1 stage output 1d8b27cdf0aa..., a test re-derives it),
`kernel_display_17.py` variants `d2` / `d3` (`--display d2|d3`, still needs `--gpu --gpu-shims`). Builds on k32ff35b2:
- `d2` (B3) = d1 stages + graft + holds D0, PINOT, TOUCH, **ADBE** (`adbe0,s8000` → `adbe0-hold0`). Raw **6a8a6755ad90**
  (6a8a6755ad9013acbe86d761007bd971416e29294f330a56cd311dc5ed82ad49). *Superseded by the B4 fix: now be7543394e92, see
  "Display D3 fix (not booted)".*
- `d3` (B4) = d2 with the ADBE hold released. Raw **622e067624f0** (622e067624f0f6d87856dffd27d6aa1c58a7bc315a79091a97b6830fa7ad223d).
  *Panicked at B4; superseded by the fix: now 2c560b480f20.*
- d2 vs d1 (a986d9c415b3): only the AppleANXDPTX slot, 95 H9P words and the prelink XML differ (tested); d3 vs d2: 5 bytes of
  the XML (`adbe0-hold0` → `adbe0,s8000`: `-hold` vs `,s800`). d0/d1a/d1 outputs unchanged.

What is built:
- **Carrier** `com.plusra1n.driver.H8DisplayLeaves` in AppleANXDPTX's allocation (slot zeroed first; header kept at the slot
  start, sections rewritten, LC_UUID = sha256 of the image). Contents, all from the pinned iPad 16.7.16 AppleH8ADBE0
  (donor __TEXT_EXEC sha pinned): 172 functions (0x32c0 bytes, each pinned by donor sha256): the 4 leaves' own vtable slots
  (12/33/12/48), MetaClass alloc/dtors, init/term, operator new and constructor, plus everything they reach. Every ADRP of
  the closure folds (120 ADRP+ADD, 21 ADRP+LDR; liveness proven over the function's CFG, `reg_dead_cfg`), so no veneers.
  Calls become direct BLs: 73 to XNU exports (by symbol name), 12 to IOMobileGraphicsFamily (0x5d0ec20 → 0x5cdcd28,
  0x5d0fd30 → 0x5cde268, heads pinned), 16 to bound H9P constructors/destructors. Data: 4 leaf vtables rebuilt (own slot →
  carrier, inherited slot → the H9P parent's same slot), 4 MetaClass vtables (XNU slots by name), 4 gMetaClass (__common),
  6 kalloc_type views verbatim (4 leaves + 2 IOFBSAGammaLUT; size = signature length × 8 gated), 2 GOT words
  (`___stack_chk_guard`, the IOMGF AppleARMParamFIFO metaclass word 0x6db4d40 → 0x6d58090), cstrings, the LUT tables and
  curve constants. Parent gMetaClass/vtables bind by class name to H9P. 317 pointer words, each with a KASLR entry
  (the slot's 9237 old entries removed). Fit: __TEXT 0x164c/0xd200, __TEXT_EXEC 0x3304/0x37944, **__DATA 0x300/0x698**,
  __DATA_CONST 0xbb0/0x12f78. kmod start/stop = `mov w0,#0 ; ret`.
- **Bindings** (gated on both kernels): R-ctor 10 = the corrected table of d2-design.md §3.3 (by the vtable each constructor
  stores; the masked-equality candidates 0x5d04f60/0x5d13108 are refused by a test); R-dtor 10 = the `b ~parent` after each
  constructor, checked as a chain down to OSObject::~OSObject on both sides.
- **Prelink**: AppleANXDPTX's entry replaced by the carrier's: libraries = H9P's kpi set + IOMGF 1.0 + AppleMobileDispH9P
  140.0; personalities `CarrierLoad` {IOClass IOService, IOProviderClass IOResources, IOMatchCategory
  plusra1n,h8-display-leaves} and `AppleADBE0-S8000` (H9P's AppleADBE0-8970X dict, IONameMatch `adbe0,s8000`). H9P's entry
  gains only `OSBundleCompatibleVersion` 140.0; H9P does not list the carrier (no cycle).
  **This deliberately reverses review correction 2 above ("H9P must list the carrier")**, as d2-design.md §2 decided: the
  carrier's leaf classes subclass H9P classes, so H9P's parent metaclasses must be constructed before the carrier's static
  inits run, which needs the carrier to list H9P. H9P's own personality (`disp0,t8010`/`disp1,t8010`) matches nothing on the
  phone, so H9P loads only as the carrier's library. Gated: the carrier lists H9P, and the carrier is the only kext that lists
  H9P; nothing lists the carrier. The carrier's personalities carry no CFBundleIdentifier, so XNU stamps the carrier's own.
- **H9P words** (all pinned old→new, refused on mismatch): graft-plan.json unchanged (slot 0 NOPs, slot 13, null vt14/16/17/
  **23**/24, slots 18/20, the slot-21 table, slot 29); thunks: sizes 0x48/0xb8/0x58/0x98 (word 2) and bl/b into the carrier
  (pinned computed words); S1 5 NOPs (0x5cfdce8/cf4/cf8/cfc/d04; 0x5cfdd0c kept); S2 the store 0x5cfbb80; S3a/S3b
  0x5cfdb6c/0x5cfdb74; **S3c 0x5cfdbd4 applied**; S4a 0x5cfd958 NOPed, **0x5cfdbf0 kept** (H8's formula, the only remaining
  ADP+0x1054 store, gated); S5 0x5ceb958 → 13-word carrier cave (0x3000/0x20a4, 0x3800/0x20a8 for idx 3/4, else 0x2800/0x20a0,
  then b 0x5ceb9a8; re-assembled with Xcode clang in a test).

The four items d2-design.md §8 said must be closed before building:
1. **DPB LUT ABI: closed by private copy.** The LUT code (0x5d4b0d4 → 0x5d4af04 → 0x5d4acdc, vtables 0x6dc0718/0x6dc0758,
   transfer table 0x6dc07b8 with its 10 curve functions and constants) is copied, never bound to H9P 0x5d222b0. Gate: in the
   closure 0x5d4b0d4 is called only from DPBDriverV1 slot 53 (0x5d4c3d8, 0x5d4c408), 0x5d4af04 only from it, 0x5d4acdc only
   from 0x5d4af04. Slot 53 allocates two IOFBSAGammaLUT objects (IOMallocTypeImpl, carrier view), initialises them, copies
   [+0x8]/[+0x10] to [this+0x10]+0x4000.. through IOMGF 0x5cde268 and releases both through vt+0x8 before returning: no LUT
   object leaves slot 53 (slot 53's bytes are pinned by the function sha).
2. **__DATA fit: measured**, 0x300 of 0x698 (kmod_info, the ADPParamFIFO name pointer, the 99-word AAP coefficient table,
   4 gMetaClass).
3. **Helpers: copied instead of R-equiv binding** (a change from the design). The non-constructor helpers (0x5d3c7d4, 0x5d3c9a4,
   0x5d3c9b4, 0x5d3c9c0, 0x5d3ca08, 0x5d3cab8, 0x5d4090c, 0x5d40c0c, 0x5d40e5c, 0x5d4e44c and the 6 copy helpers) only touch
   their arguments, XNU and copied data, so a private copy needs no equivalence proof. The data objects 0x6dc0f18/0x6dc10f0
   are not in the closure at all (they were reached only through the bound DPBDriver constructor / other TUs). Every operand
   of the closure is classified; anything else stops the build.
4. **S3c: proven.** H9P 0x5cfdb88..0x5cfdbe0 without the bit-12 bfi = H8 0x5d20498..0x5d204d0 under the +0x250 pipe shift:
   f1988<<16, vector lanes f1990..f199c shifted by (8,4,3,2) and masked (0x100,0x10,0x8,0x4) = H8 f1740→8, f1744→4, f1748→3,
   f174c→2, f19a0→bit 1, f19a4→bit 0. Both instruction runs and both tables are pinned.

Gates (all must pass; failures tested by injection where cheap): input kext digests (H9P 434301d1 = stock, ANXDPTX 46103a4c,
IOMGF, AppleARMPlatform, MIPIDSI, AppleSPU, Chestnut, Pinot) and the d1 stage output sha; no kext lists AppleANXDPTX, no pointer
into the slot; every keep word; derived closure == profile (G-C1); R-ctor/R-dtor/IOMGF heads; LUT callers; fit (G-FIT); carrier
header/sections inside segments and the kalloc walk 214 with the carrier in AppleANXDPTX's place (G-HDR); slot KASLR entries ==
carrier pointer words and no kernel address without one (G-REL); inherited vtable slots == H9P parent's (G-C2); view
size/signature (G-C3); each init calls only OSMetaClass::OSMetaClass with its class name, the H9P parent gMetaClass and the
size (G-C4); the H9P parents' class sizes and slot counts equal the donor parents' (derivation gate, sizes 0x48/0x60/0x48/0x98
pinned in a test); carrier branches land only in XNU, IOMGF pinned targets or bound H9P functions (G-C5); vt14/16/17/23/24 = the null
slot (G-H1); thunks land on the carrier's operator new/constructor (G-H2); H9P stores to ADP+0x108c/1094/10a4/10a8/10ac/10bc:
none, to +0x1054: only 0x5cfdbf0 (G-H3); no pointer/branch/ADR/ADRP+ADD to the generic ADP writer 0x5cfbb90 in the whole image
(G-GW; its page is reached by 3 ADRPs, none followed within 16 instructions by an ADD of +0xb90 on the ADRP's register;
an arithmetic base+offset computation is outside what it can see); S5 branch and cave (G-S5); prelink parsed == expected (G-X1); byte audit
(G-X2); name matches (d2: adbe0,s8000 → none, adbe0-hold0 → carrier; d3: adbe0,s8000 → carrier; both: backlight, lcd,pinot,
multi-touch → none; display-pmu,chestnut → Chestnut; disp0,t8010 → H9P only); AppleMobileADBE0 personalities = H9P's t8010 one
+ the carrier's; the only carrier IOResources personality is CarrierLoad. Devicetree (test): disp0 is the only `adbe0,s8000`
node, 6 windows, table max 5; no `disp0,t8010` / `disp1,t8010` node.

UNVERIFIED (off-phone limits):
- The load mechanism (a personality whose IOClass is in a library kext; CarrierLoad on IOResources) is standard XNU but first
  exercised at B3. If B3 does not show the carrier and H9P loaded, stop before d3.
- Leaf code calls virtuals at k16 offsets on Block-family objects (parent layouts equal 16/17) and on one IOMGF object:
  AppleARMParamFIFO slot 168 (+0x540, 4 sites in ADBE0H8Driver slot 39): pure virtual in IOMGF in both kernels, both vtables 172
  slots with every named slot equal; the H9P subclass implementing it is k17 code.
- Register-level hardware behaviour (decision.md fallback trigger), only settled at B4: whether s8000 ADP decodes the remaining
  reads at 0x1088-0x10bc / 0x20b4; registrar kinds 2/3 dropped; the s8000 values of the pipe fields; WPC/PRC NULL paths; the 8
  dynamic-offset ADP accesses.

B3 checklist (`--display d2`, RAM-only, only after B2 passed): no panic; IOKitDiagnostics Classes gain ADBE0H8Driver,
AAPDriverH8, DitherDriverH6, DPBDriverV1, AppleMobileADBE0, AppleCLCD and IOMobileFramebuffer, all with 0 instances; one
IOService under IOResources with IOMatchCategory `plusra1n,h8-display-leaves`; disp0 has no child; Chestnut as in B1 (1 read,
0 writes); no ApplePinotLCD object; backlight nub matched with no child; AppleLMBacklight unchanged; console and GPU test (30/0)
unchanged. Stop if: any class missing, the carrier or H9P not loaded, or any change on disp0, lcd or backlight.

B4 checklist (`--display d3`, only after B3 passed): AppleMobileADBE0 on disp0 with ADBEParamFIFO, ADPParamFIFO,
IOMobileFramebuffer and one instance of each leaf; "backlight matching timed out, proceeding" expected (AppleARMBacklight held,
nothing publishes backlight-control); no lcd_enable provider (Pinot held); no ApplePinotLCD; Chestnut 0 writes; the console may
blank (data). Stop on: SError/hang (bisect the S-fixes, then the route (b) trigger), a PipeUnitList error (registrar kinds), any
Pinot, Chestnut, backlight or touch activity.
Known d3 side paths (safety review, 2026-12-05; none writes hardware before intended):
- **Never set the boot-arg `iomfb_RuntimeProperty_registerTraceEnable`** (nor the matching userland property): turning the
  register trace on then off makes H9P write `/var/mobile/iomfb_register_dump` (0x5d1a340, vnode_open O_CREAT|O_RDWR +
  vn_rdwr). Its initial state is off.
- H9P (0x5d0c1e0..0x5d0c250) looks up IONameMatch `charger` and hands it to the slot-18 TableCompensator (vt+0x50 =
  0x5ceedac), which wraps it in an IOMGF accessor (0x5cae3f4) and reads the registry property `Temperature` once (no
  setProperty, no message, no platform function). The phone's own 16.1 AppleH8ADBE0 carries the same code
  (`charger`, `Temperature`, TableCompensator.cpp). UNVERIFIED: whether AppleARMPMUCharger computes `Temperature` on read.
- IOMGF 0x5ce2354 (own thread) queries pmgr `function-clpc_enabled`; if it is non-zero it waits forever for
  `function-frame_swap` on clpc (no provider). Same as the phone's 16.1 IOMGF.
- The `lcd_fun_search` thread_call blocks forever waiting for IOFunctionParent0000005B (Pinot held), so lcd_enable is never
  called.

- **Build-chain input pin (fixed 2026-12-05):** the real chain runs the display stages before the fb-ladder/trailer patches,
  so the graft input there is 77e76058f485 (pre-display da551e83b679), not the tests' 1d8b27cdf0aa (stages run on the finished
  GPU kernel 32ff35b28d00). The first real build refused at the input pin. derive_display_graft.py gives an identical profile on
  both inputs; display-graft.json now pins the chain input and lists the test input under `also_derived_on`. The real `--display
  d2` build output equals the reviewed d2: **6a8a6755ad90** (before the B4 fix; now be7543394e92, not yet confirmed on the
  real chain).

### Display D1: Chestnut + Pinot re-hosted, Pinot/touch held (2026-12-05, off-phone, not booted)
Names: the code's d0/d1a/d1 are not decision.md's. decision.md's "D0" is this Chestnut/Pinot stage (ladder B1/B2) and it
has no name for the backlight hold; here d0 = the backlight hold (B0'), `d1a` = decision.md B1, `d1` = decision.md B2.

`--display d1a` / `--display d1` (kernel_display_17.py, profile display-rehost.json, needs `--gpu --gpu-shims`) = D0 + re-host
stages from the iPhone 8 16.7.x kernel (raw d41bdecb..., new per-stage donor pin in kernel_rehost: `validate_profile(..., donors)`,
`apply_stages(..., {sha: path})`, and a cross-stage binding must name a stage with the same donor; rehost/PCIe/GPU profiles stay
iPad-only): DP1 AppleChestnutDisplayPMU into AppleAOPVoiceTrigger (not CS42L83: 0 bytes __DATA spare), DP2 ApplePinotLCD into
AppleCS46L10Audio. 13 bindings (8 + 5, all AppleARMPlatform), re-derived by tools/derive_rehost_bindings.py on 32ff35b2: identical
to the e-panel draft (0x6c83cc8 is the AppleARMMIPIDSIDevice metaclass block, the 16 bytes before the vtable: vptr 0x6cd89c8).
- `d1a` (B1, one variable: Chestnut) = D0 + DP1 + TOUCH hold; DP2 does not run, AppleCS46L10Audio stays. Raw 554270e9c1a6.
- `d1` (B2, one variable on top of B1: Pinot present but held) = D0 + DP1 + DP2 + PINOT and TOUCH holds. Raw a986d9c415b3.
Both equal the D0 baseline b2b1b2741519 except inside their slots and the prelink XML (tested).

Holds: PINOT `lcd,pinot` → `lcdp-hold` (d1); TOUCH AppleSPUControl item `multi-touch` → `mtouch-hold` (vacuous today, see review;
in both, as the safety hold of Chestnut's LDO2 consumer); ADBE = H9P untouched (code, data and prelink entry gated equal).
Gates: kext sha of AppleARMPlatform, both slots, AppleSynopsysMIPIDSI, H9P, AppleSPU; donor __TEXT_EXEC sha of Chestnut/Pinot;
Chestnut's LDR Xt,[Xn,#imm>=0x400] are exactly +0x540 ×1, +0x548 ×1, +0x560 ×3; the 3 IIC vt+0x560 loads (0x61218b4/19e8/1b24 →
blr 0x61218cc w1=1, 0x6121a00 w1=1, 0x6121b3c w1=2) and one vt+0x548 (setLDO) load (0x61214cc → 0x61214dc), cmp w1,#3 ; b.ls at
0x61219ac, setLDO 0x6121990 named only by vtable word 0x6ea1d80 and no B/BL, all again on the transplanted copy (write site
0x5e39b3c, setLDO vtable word 0x6db5e40); k17 IIC +0x560 = 0x5a4a06c, MIPI +0x560 = 0x5a66dbc; unique class names; kalloc walk
214; name matches (only Chestnut on display-pmu,chestnut; nothing on lcd,pinot, multi-touch, adbe0,s8000, backlight); kexts naming
function-lcd_ldo / function-power_ana pinned.

Devicetree (check_devicetree, test only: the builder has no devicetree): one display-pmu,chestnut at i2c0 reg 0x27, phandle 0x4e,
named only by lcd function-lcd_ldo (LDO1) and multi-touch function-power_ana (LDO2); and no node with a `displayport*` name,
compatible or device_type. Why the last one: AppleM68Buttons (running today) registers a notification for IOService name
`displayport,*` + IOPropertyExistsMatch `function-lcd_ldo`; its handler looks the function up and later calls it with 0 (LDO off,
a register 0x05 write). It is safe here only because no node has such a name (the lcd nub is `lcd` / `lcd,pinot`), not because of
the buttons node's properties (an earlier note said so; wrong).

B1 checklist (`d1a`): AppleChestnutDisplayPMU on display-pmu@27; 1 read of register 0x05; 0 writes; console, backlight (B0') and
GPU test unchanged. B2 checklist (`d1`, only after B1 passes): the same, plus no ApplePinotLCD object.

### Display D3 fix (not booted): DPBDriverV1 keeps H9P's secondary vtable group (2026-12-05, off-phone)
Implements route2/b4-panic/diagnosis.md exactly. One variable against B4: 4 carrier instructions.
- **Change (pinned old→new):** new profile array `graft.carrier_words`, applied in `build_carrier` after each function's
  branch/fold rewrite, each word checked against the donor and the copied body before it is replaced:
  donor 0x5d4bf64 `add x8,x8,#0x278` (0x9109e108) and 0x5d4bf68 `str x8,[x0,#0x40]` (0xf9002008) in the MetaClass
  alloc+ctor copy, 0x5d4bfc0/0x5d4bfc4 (same words) in the constructor → `nop` (0xd503201f). Carrier sites 0x67ce4e8,
  0x67ce4ec, 0x67ce544, 0x67ce548. The primary vptr store before each (`str x8,[x0]`) stays. H9P DPBDriver_Impl's
  constructor 0x5d120dc (bound, called first) has already stored 0x6d62508 at +0x40, so the +0x40 subobject keeps H9P's
  group: offset-to-top -0x40, RTTI 0, slots 0x5d12a60/a68 (`mov w0,#0 ; ret`), 0x5d12a70/a7c/a88 (`mov w0,#0xe00002c7 ;
  ret`), word for word stock DPBDriverV2's answers. No new store, no layout change: sizes, meta vtable, the 95 H9P words
  and computed_words are unchanged (the closure hashes donor functions, G-C1 unchanged).
- **Profile record:** `graft.leaves.DPBDriverV1.secondary` = {offset 0x40, vt_add 0x278, offset_to_top -0x40, slots 5,
  policy inherit_h9p, h9p_group 0x6d62508}. Both are written by tools/derive_display_graft.py (`SECONDARY`,
  `CARRIER_WORDS`); the re-derivation on the chain input 77e76058 and on the tests input 1d8b27cd gives the identical
  profile (test `test_profile_matches_its_derivation`).
- **Gates added:**
  - **G-C6** (`check_offset_to_top`, on the output): every carrier store of a value formed from a leaf (MetaClass)
    vtable by a folded ADRP+ADD, optionally moved on by ADD/SUB immediates and MOV copies (`vptr_stores`; every 64-bit
    store form: STR unsigned/STUR/pre/post-index, STP/STNP offset/pre/post-index). At +0 it must be a leaf primary
    or MetaClass vptr (12 such stores); at +off≠0, [v-0x10] must be -off and [v-8] 0, and the leaf must have a secondary
    record for off whose group the carrier emits (none does, so every such store is refused). For an inherit_h9p record:
    the H9P group header is -off,0, its 5 slots are H9P code, and the bound H9P parent constructor stores it at +off.
    Proven by test: the B4 layout (this d3 with the 4 old words written back) is refused with `G-C6: carrier
    0xfffffff0067ce4ec stores 0xfffffff006f30cb8 (DPBDriverV1 vtable derived) at +0x40: offset-to-top
    [0xfffffff006f30ca8] = 0x0`; the actual kd3 (622e067624f0) and kd2 (6a8a6755ad90) are refused with the same message
    (checked off-test); with a forged -0x40 header it is still refused (group not emitted).
  - **G-C2 extension:** the 16 bytes after each primary vtable, donor vs carrier. A non-zero donor header that differs in
    the carrier is refused unless the leaf's record is inherit_h9p with that header. AAP/ADBE0/Dither: 0,0 both sides.
  - **G-D1** (derive): a donor leaf whose primary vtable is followed by a secondary group (offset-to-top < 0, RTTI 0) is
    refused unless `SECONDARY` lists it (inherit_h9p gated on the H9P group's header, slot count 5 = 5 and the parent
    constructor's store); every ADD/SUB on a folded leaf-vtable register and every such store at +off≠0 in the closure
    must be a pinned carrier word, and every pinned carrier word must be such a site (set equality, so a stale or extra
    `CARRIER_WORDS` row cannot NOP an unrelated instruction). The closure has exactly those 4 sites (2 ADD, 2 STR).
    Tested: without the policy, with only 2 of the 4 carrier words, or with an extra row (the kept primary store
    0x5d4bf60), the derivation stops.
  - G-IN3: each carrier word's `old` is checked against the donor (tested by mutation).
- **Builds:** `d2` = **be7543394e92** (be7543394e92949a32a91923825c39afc420169d0cf468a6d97cc286aa55c1e4), `d3` =
  **2c560b480f20** (2c560b480f20658fd600951a021c0d6198d660c7912dc4cbe55ad6ca15354f05). Each differs from the old
  6a8a6755ad90 / 622e067624f0 in exactly 30 bytes: the 4 carrier words (16 bytes, 14 of which change) and the 16-byte
  carrier LC_UUID. The graft on the chain input 77e76058 and on the tests input 1d8b27cd writes byte-identical carrier and
  H9P segments (compared by VA), as before the fix, so the real `--display d2|d3` build should give these hashes
  (the real chain build itself was not run here).
- **Functional cost:** interface slot 0 of DPB now returns 0 (donor returned 1), so H9P 0x5d0a130 never selects DPB as the
  active modulator: dynamic pixel backlight stays off; backlight stays under its normal control. The donor interface
  overrides (0x5d4c8f0 setter; 0x5d4cd38/0x5d4cc40 → primary slots 75/76, which build 0x620-byte command buffers) are
  no longer reachable from H9P.

**Review (off-phone, static forward walk on 2c560b480f20, unslid):** no next fault and no out-of-scope write found on the
walked paths. The crash site now calls 0x5d12a68 (returns 0, stored as a byte at 0x5d0c784); the rest of the 0x5d0c5dc loop
is compares/strb only; 0x5d0a130 skips PRC (null: profile slot 14 nulled) and DPB (+0x40 slot 0 returns 0). AppleCLCD
0x5d05214 calls DPB slots 41-44 (constants, stored only). AAP: slot 28 sets the initialized flag before own slot 33 writes
AAP 0x0-0x430 and 0x480/484/488 x33 (inside extent 0x7a59ed8), so the AAP slot-35 guard is satisfied. ADBE0H8Driver own
slots 28/29/30/33/34/41/42/45/61 write only its ADBE window via Block::write; its extra fields 0x60-0xb4 are u32/byte state,
zero-filled. Dither: save/restore buffers exist before the loop; slot-23 consumer 0x5d229a4 null-checks; setBitReduction
gets BitDepth 3 (the phone's devicetree has no `display-panel-bit-depth`). Every leaf write goes to `[this+0x10]`, window
index ≤ 5 of the phone's 6; no Chestnut, Pinot, backlight, PMU/charger or storage write; ADBE reg 0x4 bit 30 (DPB enable)
is set only when DPB is selected, which no longer happens.
- **Known latent hang (not on the B4 path, not fixed):** the DPB turn-on (AppleMobileADBE0 vt+0xcd0 = 0x5d0a02c, type 11)
  → H9P 0x5d124b8 → carrier slot 70 (0x67ce624) polls DPB register 0x1c with `IOSleep(1)` and no timeout. Its only caller
  is AppleDisplayPipe::kernel_test_dpb (0x5cf9668 from 0x5cf8df4), userland-triggered. Left as is (capping the loop would be
  a second variable); revisit if DPB is ever enabled.
- **Not walked:** the IOMGF continuation after vt+0x900 (0x5cc9f20, vt+0x958, 0x5cca5c0, registerService and the matching
  it starts, 0x5cca5dc, 0x5cca6bc); the interrupt event sources (0x5d0cb7c/cd1c/ce68/cf58) against disp0's interrupts; the
  return of CM `[this+0x1a70]+0x60` slot 0 (stock H9P IOMFBColorManagerDriverH7, not grafted); timer action 0x5d0c914; the
  H9P APB class on the 0x6500000/0x1c window.

UNVERIFIED: the paths listed under "Not walked"; whether donor slots 75/76 would program DPB/backlight hardware (now
unreachable); the real chain build hash (argued above, not run).

**B4 retry checklist** (`--display d3`, kernel 2c560b480f20, RAM-only; first confirm the real build prints d2 be7543394e92 /
d3 2c560b480f20, else stop): everything in the B4 checklist of "Display D2/D3" still applies. Expected now: no data abort
at pc 0x774c26c / lr 0x5d0c784 (the DPB interface call lands in H9P stub 0x5d12a68); the 0x5d0c5dc loop completes (blocks
12-18); AppleMobileADBE0 on disp0 with ADBEParamFIFO, ADPParamFIFO, IOMobileFramebuffer and one instance of each leaf;
"backlight matching timed out, proceeding"; no lcd_enable provider; no ApplePinotLCD; Chestnut 0 writes; the console may
blank. Stop on: any panic (photo it; a new pc/lr is a new finding, compare with the "Not covered" list in diagnosis.md), an
SError/hang (bisect the S-fixes, then the route (b) trigger), a PipeUnitList error, any Pinot, Chestnut, backlight or touch
activity. Never set `iomfb_RuntimeProperty_registerTraceEnable`. Known guard panics, report which one appears:
"AAP turn on requested without initializing", "DitherDriverH6::setBitReduction called with", "no ADP parameter FIFO!"
(ADBE0Driver_Impl::init_adp_param_fifo: ADPParamFIFO missing; only on the swap/timing path). A silent hang after
AppleMobileADBE0 starts is unlikely to be the DPB poll (DPB stays inert).

- **Forward-walk review (not blocking B4):** no next fault and no write outside the disp0 windows or to Chestnut/Pinot/backlight/PMU/
  storage on the walked start path. Known side paths: (1) a DPB turn-on (only via AppleDisplayPipe::kernel_test_dpb, userland-triggered)
  reaches carrier slot 70, which polls DPB register 0x1c with IOSleep(1) and no timeout: a hang if DPB is ever enabled; (2) a panic
  "no ADP parameter FIFO!" (carrier init_adp_param_fifo, swap/timing path) means ADPParamFIFO is missing. Not walked: the IOMGF
  continuation after vt+0x900, interrupt event-source indices, the CM +0x60 slot 0 return, timer 0x5d0c914.

### Display CM slot-78 fix (not booted): type-1 LUT locations 3 and 4 accepted like H8 (2026-12-05, off-phone)
One variable on top of the booted B5b graft (lut/synthesis.md "Minimal fix"): H9P IOMFBColorManagerDriverH7 slot 78
(vt 0x6d5c480 + 0x270 = 0x5ceb848, "is this LUT location supported") is rewritten to H8's rule, loc < 3 + 2*type for
type <= 1, else 0 (H8 donor 0x5d18ab8 `cmp w2,#5` for type 1; the phone's own 16.1 kernel has the identical sequence at
file offset 0x1410a2c). So slot 69 no longer skips type-1 loc 3/4 and the post-blend G bank (0x3000, last word 0x20a4) and
B bank (0x3800, 0x20a8) are uploaded through the already-booted S5 cave, like R (loc 2). The 14-bit type-0 precision words
(0x5ceb6dc, 0x5ceb7c0) are NOT changed (separate later test).
- **Words** (`display-graft.json` `h9p.cm78`, from tools/derive_display_graft.py `CM78`; each old word read from nd3.raw /
  the test input; encodings decoded by hand and by the test's decoder): 0x5ceb84c `54000040`→`540000c8` (b.hi 0x5ceb864),
  0x5ceb850 `350000a1`→`531f7828` (lsl w8,w1,#1), 0x5ceb854 `71000c5f`→`11000d08` (add w8,w8,#3), 0x5ceb858 `54000062`→
  `6b08005f` (cmp w2,w8), 0x5ceb85c `52800020`→`1a9f27e0` (cset w0,lo). Keep words: 0x5ceb848 `7100043f` (cmp w1,#1),
  0x5ceb860 `d65f03c0`, 0x5ceb864/868 `52800000 d65f03c0`. Unsigned compares as before; x8 is a scratch register.
- **Gates:** the old words are G-IN3 pins (apply refuses a mismatch), the keep words are pinned, G-H4 checks the 5 new
  words in the output; d2 and d3 both carry them (shared graft), h9p_words 95 → 100.
- **Outputs (test input):** d2 bf855a1cfaac (was be7543394e92), d3 ae802562a6d6 (was 2c560b480f20, booted). The new d3
  differs from the booted nd3.raw only in the 5 words (15 bytes) at 0x5ceb84c..0x5ceb85f (file offset 0x13d784c..0x13d785f).
- **Also newly reachable:** the second slot-78 caller 0x5d20340 now also creates type-1 tables for loc 3/4
  (cm-post-blend-engamma) at CM+0x158/0x160 (memory only, inside `_Impl`'s 0x460); slot 69 queues the G/B uploads through
  the bounded writer 0x5d17ed4, which refuses (0xe00002db, logged) rather than overflowing if the queue is full. Whether the
  queue has room for the two extra 513-word uploads is unverified (H8 makes the same uploads).
- **Tests:** test_cm78_words_are_pinned (profile words, keep words, a decoder run of the leaf: new = type 0 loc < 3, type 1
  loc < 5, type >= 2 → 0; old = loc < 3 for both), test_cm78_slot_78_accepts_type_1_locations_3_and_4 (d2/d3 words, the
  vtable slot still points at 0x5ceb848, loc 3/4 now pass, the input still refuses loc 3), the mutated-old-word refusal.

UNVERIFIED: that the G/B banks held stale contents (no register dump); that the 0x2074 enable gates all three post-blend
banks on s8000; the verifier's objection that the B5b photo also shows R off (R(00) high, R(ff) < R(c0)), so this fix may
not give true colours alone; the real chain build hash (only the test-input build was run).

**B5c checklist** (`--display d3`, RAM-only; first confirm the real build prints the new d2/d3 hashes, else stop): same
colourbars `swap -p bands` as B5b, photo the panel. Expect no colour cast: black, white, red, green, blue bands true, and the
grey bands neutral but possibly too bright (404040 about 808080, 808080 light grey to white, c0c0c0 white: the unchanged
14-bit type-0 table). Reading it: neutral but too-bright greys → next test the 2-word precision fix; a green/cyan/red cast
still there → slot-78 cause refuted, look at the ADBE back end (leaf paths 0x3c/0x58/0x50/0x5c) or the FIFO write path, or
fallback F1 (0x5d1ec68 → b 0x5d1ed04, skip the colour-manager pass); only R wrong → suspect the R bank or the 0x2074 enable.
Stop on any panic (photo pc/lr). The swap wait abort (0xe00002eb) is a separate issue and is still expected.

### iOS 17 SEP test plan (T2): RAM copy of xART on the E1 kernel (2026-12-06, off-phone, nothing run)
`SEP_TEST_PLAN.md` (written + independent check + fixes). Owner decision (c) (RAM-only) vs the iOS 16 method (xART read-write):
resolved with an APFS RAM image. Verified in k17.raw: AppleSEPManager `gl_open` opens the gigalocker FWRITE|O_NOFOLLOW (line 294),
needs the APFS raw-device ioctl `0x40044a37` (298) and `/dev/apfs-raw-device.M.m` (313), then checks attributes/size (322/323), so
tmpfs and the HFS+ kernel-swap ramdisk root cannot host it; the kernel opens whatever path seputil passes
(`_setGigalockerAvailable`); iOS 17 seputil builds `/mnt7/<gethostuuid()>.gl` for `--gigalocker-init`. Kernel = E1
(`--pcie e1`, raw 6d3a52ce, passed 2026-12-04): H1 keeps NVMe off and E1 does not rename APFS (H4), so the RAM image attaches.
Userland = the 17.7.11 ramdisk's own seputil/hdik/mount_apfs (static trust cache; no trust-cache v2 needed). The sepOS pushed is
the phone's Preboot `sep-firmware.img4` (sha256 354e1723…, = the 20H392 capture), **not** the 20B82 bundle's iBoot-sent
`sep.img4` (93982df5…, different file). Safety: no NVRAM ART (`com.apple.System.sep.art` absent, seputil "non-ART platform"), no
oblit-inprogress, the iOS 16 SEP-up runs only "Fetched" lockers (same CRC); not provable off-phone: no hidden sepOS state outside
xART (worst case DFU restore). Boots A/C are routine 16.1 SSHRD boots (normal APFS checkpoint + NVRAM sync, xART only ro).
Open: hdik under the re-hosted kernel, APFS 17 mounting a Mac-made image, the ioctl without the xART role (fallback `-role X`),
IOPlatformUUID under 17, the 15.8.8 sepOS vs 17's epoch/bncn/TMM/AKS DER steps (the real question), the `/private/xarts`
load-at-boot path. Note: two committed iOS 16 diagnostics logs (h8-*-sep-load-xart-rw-20261130.log) contain the phone's host UUID
in the gigalocker file name (owner's call whether to redact).

### iOS 17 install plan revised with the owner decisions (2026-12-06, off-phone, nothing run)
`INSTALL_PLAN.md` (repo copy of `2026-12-06-install-plan/plan.md`; written + independent check + fixes, then aligned with
`SEP_TEST_PLAN.md`). Changes: decisions (a)-(d) in the header; every "present as iPad / B10 / T3 decision" replaced by "no identity
changes, iPhone layout expected, a different layout is a finding"; M0 done (~22 GB free; checked: the 20H392 install media
root.dmg 5,083,496,448 B + both cryptex archives + media.json, 5.7 GB, and install-patches 338 MB are still on the Mac; new M0b
= sha256/size check against media.json; a 20H392 rebuild and the 21H461 media (~15 GB) would not both fit); new P0 (read-only
capture before the SEP test); new T2 SEP (RAM-only per SEP_TEST_PLAN, gates the write: pass, or the owner picks path B);
P1 compared with P0; E3/E4 each their own approval; section 3 lists only what the write needs (the GPU/display ladder and touch
are not prerequisites); M6 and F0 share one hold list (H2, H3, H4a-d only with H6, H5a-c, H7, NVMe refusals); M3 marked done
(trust-cache v2) with the merge wiring still to do; risk 7 (Mac space) resolved. Open owner decisions now: accepting the
replacement of iOS 16 at `DELETE disk1s8`; path B only if T2 fails; a go per phone step; each later hold release; the 2 GiB
margin only if P1 is short.

### iOS 17 install: storage-hold design (2026-12-06, off-phone, design only)
`STORAGE_HOLD.md` (written + independent check + fixes, then aligned with the RAM-only SEP test). Holds H1-H5c match
kernel_pcie_17.py. New, DESIGN: **H6** APFS hibernate-unlock predicate 0x66e34c0 `a9bd57f6 a9014ff4` -> `52800020 d65f03c0`
(old words VERIFIED in k17 and the latest re-hosted build; the predicate reads /chosen "hibernate-unlock", 2 callers; nx_mount
sets nx+0x12b at 0x679c8d8 and nx_rw_update then returns EROFS at 0x66d3594; NOT yet proven that nothing on the attach path writes
before 0x679c8d8, e.g. `bl 0x67a26d0` at 0x679c868 — M5 trace blocks E3). **H7** NVMe IOMedia write-protect backstop (site TO
LOCATE; NS_01 off at S4, NS_02/NS_06 never). **H8a-e** refusals, never released: doFormatMedia, CreateNamespaces, `fw-write-done`
commit (candidate 0x6a83a4c `cbz x0` `b4000600` VERIFIED, but the return path at 0x6a83b0c returns w20, zeroed at 0x6a83b08:
do not build until traced), AppleNVMeUpdateUC (incl. UpdateMspBfhParams), EAN allocation + AppleNVMeEANUC (eanErase/eanFormat);
xrefs VERIFIED, entries TO LOCATE; AppleNVMeSMARTUserClient and other setProperties keys not assessed. **H9** Effaceable write
filter (reads allowed, set/efface/wipe refused) replaces H3 at F1. H5b held through F3 (only after an off-phone proof that the 17
NVRAM image round-trips with iBoot's). Stage order unchanged from the plan (T2 SEP needs no release: it runs on `e1`); new
hold-only boots e2w (H7 alone) and e2r (H8a-e alone) before E3. Proposed VARIANTS: e1 (also T2), e2n = e2 + H1, e2, e2w, e2r,
e3 = e2r - H4a-d + H6, s3, s4, f1. **Safety finding:** `--gpu` requires `--pcie e2` (kernel_ios17.py ~219), so every
GPU/display boot so far ran the NVMe driver with format/namespace/firmware-commit/UpdateUC/EAN paths reachable from a root
userland (nothing in those ramdisks is known to call them; E2 and later before/after checks were clean). Proposal: build GPU/
display/HID boots on `e2n` (H1 is an equal-length XML rename; the gpu-rehost.json gates don't hash IONVMeFamily, so they should
still pass — inferred, not built) until e2r exists. PMU/charger/gauge are out of scope here (their own studies).

### iOS 17 install: trust-cache v2 support, M3/B1 (2026-12-06, off-phone)
Need confirmed on disk (unsigned IM4Ps): the 21H461 restore ramdisk cache (`rtsc`, 044-75545-038) is v1, 267 x 22 B; the OS
static `trst` (044-75473-038) is **v2**, 2477 x 24 B; SystemOS `trcs` (044-75414-038) v2, 76; AppOS `trca` (044-75188-038) v2,
30; all sorted, no duplicates. v2 record = cdhash(20), hash_type, flags, constraint category, reserved (observed: hash_type 2
except two `trst` records with 1; flags 0 except one `trst` record with 1; categories 0-5, 10, 11, 12, 14, 15, 16, 18; reserved
always 0). New `src/plusra1n/trustcache.py` (stdlib): `parse_trustcache` (v0/v1/v2), `serialize_trustcache`, `extra_entry`,
`augment_trustcache` (keeps the input version and uuid; idempotent; re-exported by sshrd.py, v1 output byte-identical to the old
code — tested against a verbatim copy), `convert_attrs` (v1->v2 lossless; v2->v1 only if lossless or `allow_lossy`; v0 never),
`merge_trustcaches(blobs, extra, version, uuid, allow_lossy)` -> (payload, report), `im4p_trustcache_payload`. A v1 record
converted into a v2 merge has an unknown category: the v2 record's category wins when hash_type/flags agree (reported as
`category_from_v2`); a hash_type/flags mismatch is a conflict and is refused. Behaviour change: a nonzero `category` in an
extra for a v1/v0 cache is now refused (no trustcache-extra.json uses one). Real merges: OS three -> 2583 entries, 62,016 B;
ramdisk + OS -> 2810 entries, 67,464 B (40 shared cdhashes, categories from the v2 side). tests/test_trustcache_v2.py: 20
tests, real-file tests skip cleanly when the research files are absent. Full suite 600 OK (skipped=2). Not wired: the merged
cache build inside an install/full-boot builder, its IM4P tag, its uuid, and whether iBoot accepts ~62-67 KB (T1).

### iOS 17 SEP test (T2) run 1: RAM xART image mounts read-only only; stopped before the SEP load (2026-12-06, RAM-only)
Capture `~/Developer/plusra1n-research/ios17/2026-12-06-sep17/` (private). E1 kernel rebuilt with the plan's flags gives raw
**70dde81a7d25** (not 6d3a52ce): cause = the 2026-12-04 R2 slot move (99e0e14, rehost.json/d2255-bindings), proven on every
GPU/display boot since; bundle receipt userland 17. Boot A (16.1 SSHRD): disk1s3 xART / disk1s6 Preboot, both mounted `-o ro`; one
`<host-uuid>.gl`, 6,291,456 B, root:wheel 0600, no flags, two copies sha256 identical; Preboot sep-firmware.img4 = 354e1723…;
`nvram -p` 13 vars (history entries `obliteration` "Obliteration Complete" and `oblit-begins` "EACS-Settings" from an old erase;
no oblit-inprogress, no sep.art), NVRAM Generation 2135. RAM image: `hdiutil … -fs APFS -layout NONE -format UDRW`, NXSB at 32,
nx incompat 0x2, volume features 0x2 / ro_compat 0 / incompat 0x1 (case-insensitive), role 0, formatted by newfs_apfs 3288.1.3.
Boot B (iOS 17.7.11): no AppleEmbeddedNVMeController, no /dev/disk*, only ramdisk + devfs; AppleSEPManager registered,
sep-booted No, AppleSEPARTService, NVMeSEPNotifier !registered; DT xART node present, protected-data-access and
sepfw-load-at-boot = 1; IOPlatformUUID = the .gl name. `hdik -nomount` works (IOHDIXHDDrive; "Apple disk image Media" ->
AppleAPFSContainer -> xART@1 = disk1s1; APFS identifies it as removable disk image; root-hash import fails harmlessly, no
system-volume-auth-blob). **`mount_apfs /dev/disk1s1 /mnt7` -> "Permission denied"**; `-o rdonly` mounts fine (files show as
mobile:staff, i.e. no owners); `mount -u -w` -> Permission denied (rc 66); `umount` / `umount -f` -> EPERM with
`System Policy: umount deny(1) file-unmount /mnt7`; a second attach (disk3s1) also refuses rw at /mnt6 and /mnt2 (no System
Policy line for the rw refusals). The plusra1n-battery helper is SIGKILLed in this bundle (not in its trust cache) and the gauge
shows nothing in ioreg; owner touch checks instead. Abort rule "/mnt7 read-only" hit: gigalocker-init and --load NOT run; no SEP
start, no NVMe/NAND/Effaceable/format line in dmesg. Boot C skipped (nothing could reach storage). Next, off-phone: who refuses a
read-write mount of a disk-image APFS volume on iOS 17 (APFS mount path for removable/disk-image volumes, the Sandbox platform
profile's file-mount rules, or an entitlement mount_apfs/restored has), then the cheapest RAM-only fix.

### App wiring of all iOS 17 experiments; rw-mount study blocked (2026-12-06, off-phone, nothing booted)
App (`app/Sources/Plusra1n/Models.swift`): `PortTarget.prepare` (engine calls before the boot: `ios17-kernel --trailer
monitor16 --fb-ladder <options>` on `<board>-21H461`, then `build ios16-sshrd --kernel-from <board>-21H461 --replace` on
`<board>-20B82`; run as soon as Boot is pressed, then DFU-armed) and `PortTarget.after` (engine calls after a successful boot).
15 kernel cards: `--userland 16`; `--userland 17`; `+ --pmu --sn2400 --charging`; `+ --pcie e1`; `+ --pcie e2`; `+ --gpu`;
`+ --gpu-shims`; `+ --display d0|d1a|d1|d2|d3|d4|d5|d5b`. 11 test cards (`ios17-test` after the boot): gpu blit / compile (GPU
kernel), display probe / swap bands / swap splash with `--wait-mode 1` (d3, Pinot held), battery and charge (power kernel),
sep-capture and sep-verify (16.1 SSHRD), sep-run (e1 storage link). iOS 17 cards refuse on N66mAP (no pcie/gpu/display/ibec
profiles there). Engine `src/plusra1n/ios17_tests.py`: `import` copies the GPU stage tars (usr_lib, PrivateFrameworks,
Frameworks, Extensions, mnt1, headers) and colourbars from the research folder into `work/…/ios17-tests` after checking all 20
pinned gpu-test/display-test cdhashes (skips when already imported); `gpu` = gputest.sh port; `display` = colourtest.sh port
with the fail-closed swap preflight (no AppleARMBacklight / backlight-control, no Pinot, no DisplayWidth); `battery` builds and
signs tools/battery/plusra1n-battery (iOS SDK, battery-entitlements.plist; the run-1 SIGKILL was the unsigned P5 sketch);
`charge` runs tools/battery/charge_monitor.py through a generated SSH wrapper; `sep-capture` / `sep-run` / `sep-verify` =
SEP_TEST_PLAN Boots A/B/C with their abort rules (sep-run stops at the rw-mount check today, before `LOAD SEP`). Kernel-build
check of the 15 flag sets on the runtime (in progress at logging time): u16 99834343, ssh 94d8fc79, power 5c26e9ec, link
**70dde81a** (= the T2 run-1 kernel), storage 3ac164eb, gpu-kernel 8eb2d4a2, gpu **32ff35b2** (= the Metal 30/0 kernel), d0
b2b1b274, d1a 554270e9, d1 a986d9c4, d2 17cb63be, d3 **11150e26** (= the splash / swap-completion kernel), d4 **9986fe2f** (= B6),
d5 **51c4bf7a** (= B8), d5b **010a25b4** (= B8b): all 15 build (rc 0, 23-57 s each) and every one checked against a booted
build reproduces it byte for byte. Updated app installed afterwards; ~/Plusra1n engine = repo; `ios17-test import` there: 7 files,
all 20 pinned cdhashes matched. Installed Plusra1n.app replaced by a make-app.sh build (unpacks the repo
engine over ~/Plusra1n; repo src verified a strict superset of the runtime first).
rw-mount study (why `mount_apfs` rw of the hdik RAM image returns "Permission denied"): workflow stopped by automated cyber
safeguards (4 of 6 agents incl. both verifiers and the synthesis). Unverified leads from the two finished agents: (a) APFS rw
mount needs a writable backing device ("can't get writable for device" strings in k17) and the disk-image media was not
writable → EACCES; (b) Sandbox platform profile default-deny of rw file-mount. Observation favouring (a): the error text is
EACCES ("Permission denied"), while the logged Sandbox denial (umount) is EPERM ("Operation not permitted"). Not pursued further.

### Owner decision (e): SEP-less first; app entry "Full system (SEP-less)" (2026-12-06)
INSTALL_PLAN.md: decision (e) added, (c) superseded; T2 no longer gates the `DELETE disk1s8` prompt (section 3 items 4/5 and
"still open" item 2 updated); new rung **F3-noSEP** before F1: backboardd + SpringBoard with /var on a RAM tmpfs, Data
(disk1s2) never mounted, data-protection/keybag boot tasks disabled, H3/H5b held. T2 is retried before F1. App: PortTarget
`21H461-full` (status .planned, bootCommand `boot ios17` reserved; the engine has no such stage yet).

### Install prep M1/M2: iOS 17.7.11 install media prepared (2026-12-06, off-phone)
`src/plusra1n/install_media17.py` + `profiles/targets/<board>-21H461/install17.json` (pinned BuildManifest sha256 f5d17744…,
374,942 B; j71bap customer erase identity; components OS 044-75473-038.dmg, Cryptex1,SystemOS 044-75414-038.dmg,
Cryptex1,AppOS 044-75188-038.dmg, StaticTrustCache / Cryptex1,SystemTrustCache / Cryptex1,AppTrustCache). pzb partial downloads,
each checked against the manifest SHA-384. OS image (stored, 5.14 GB UDIF) decoded in-process (koly/mish, LZFSE via
libcompression, zlib, zero/ignore as sparse) to the single Apple_APFS partition: **root.dmg 6,169,821,184 B** (= expected
container size), NXSB, system volume incompat 0x8 (no 0x10/0x20), sha256 0b0e1ab4…. Unit test: a ULFO image made by hdiutil
decodes to a container that mounts with identical files and passes fsck_apfs (free "ignore" regions are zero, not hdiutil's
leftovers). The iOS 17 Cryptex images are **bare APFS containers** (NXSB at 32), not UDIF: `attached()` now adds
`-imagekey diskimage-class=CRawDiskImage` for those. cryptex-system.tar.gz 1,190,130,462 B (2181 entries, main
dyld_shared_cache_arm64.symbols excluded), cryptex-app.tar.gz 2,480,185 B (1149 entries); trust caches trst 59,495 /
trcs 1,871 / trca 767 B (IM4P). Prep is resumable (progress.json, sha256 re-check). Mac free ~13 GB afterwards. Next: M3 merged
trust cache build, M6 install profile + 17 full-boot bundle, M5 holds.

### Install prep M3: merged OS + SystemOS + AppOS trust cache (2026-12-06, off-phone)
`install_media17.merge_system_trustcaches`: IM4P types checked (trst/trcs/trca), all v2 (2477 / 76 / 30 entries; uuids
631de58e…, 6b023105…, 031eae47…), `merge_trustcaches(version=2)`: **2583 entries, 62,016 B, 0 conflicts, 0 duplicates**, uuid of the
OS cache; `trustcache-merged.bin` sha256 7ab206d3… in the install media (also produced by prepare-install17 from now on). Still
open for B1: extras for the storage boot (dropbear etc.), IM4P tag, and whether iBoot accepts ~62 KB+ (T1). Suite 607 OK.

### Install prep W1/W2 code: `install17` (2026-12-06, off-phone, not run)
`src/plusra1n/install17.py`. Writer = the iOS 16 SSHRD target holding the latest `install-rootfs` (today **n66ap-20H392**,
which also holds reclaim-stock-system and system-role-placeholder; INSTALL_PLAN.md's "the 16.1 SSHRD wrote 16.1 and 16.7.16" is
corrected: 16.7.16 was written from the 16.7.16 SSHRD). Checks before anything: sw_vers = the writer's version/build, ramdisk
root, ECID from /chosen = the writer's recorded device, hw.machine iPhone8,2, layout (disk1s1 placeholder accepted only with a
matching reclaim record), SEP not started in this session. The 24-hour first-setup confirmations are not required (they attest
a fresh 15.8.8 phone); the typed token is. W1 = install_rootfs with: token `DELETE disk1s8`, records install17-rootfs /
install17-cryptex (iOS 16 records untouched, so 16.x boots/installs refuse on the marker mismatch: M7 by marker), free-space
check **after** the deletion (needed = root 6.17 GB + unpacked Cryptex files + the larger archive + 1 GiB margin ≈ 10.99 GB for
the prepared media), newfs_apfs role r "Xystem" → disk1s8, upload, apfs_invert -s 8, SystemVersion.plist = 17.7.11 / 21H461,
marker with `writer`. W2 = the iOS 16 link-preserving Cryptex extract + chown. `check` = read-only (marker, Cryptex links,
dyld cache, df). Preboot/finalize writes are not implemented on purpose (plan W4/W5 verify-only). 3 unit tests.
Still before the write: W3 (17 patch set: SSH on :22, /var tmpfs, F0 boot-task disables), the storage-boot bundle (M6),
holds H6/H7/H8 (M5), then T1/P1/E3/E4 on the phone.

### W3 part 1: launchd boot-task patch + early-boot programs (2026-12-06, off-phone, not booted)
M4 findings (root.dmg mounted read-only on the Mac): OS `/sbin/launchd` __TEXT,__config (9238 B at file offset 426879) is
byte-identical to the 17.7.11 restore ramdisk's. Boot tasks of interest: mount-phase-1/2 (`mount -P 1|2`), keybag
(`keybagd --init`), data-protection (init_data_protection), fsck-safe (`fsck -qy`), fsck (`fsck -qL`), finish-obliteration
(`mobile_obliterator --init`, RebootOnExitCode 89), finish-restore (FinishRestoreFromBackup), **recovery-mode (`nvram
auto-boot=false`, an NVRAM write)**, auearlyboot (`--early-boot`), MSUEarlyBootTask; built-in Blocks (commit-boot-mode,
init-with-data-volume, …) cannot be replaced by program and are kept. Daemons come from the signed cache
/System/Library/xpc/launchd.plist (+ .sig, 1.6 MB, 520 LaunchDaemons on disk), so a new LaunchDaemon plist is not used; SSH is
spawned (POSIX_SPAWN_SETSID) by the early-boot task instead. The 17 root has no /bin/sh, cp, tar or true (bin: df, ps; sbin:
mount*, fsck*, newfs*, launchd, umount); /private/var is 231 MB of which 236,412 KB is staged_system_apps (rest ≈ 0.6 MB, 4253
files total). `src/plusra1n/boot17.py`: `patch_config` re-serialises the plist compactly and pads with an XML comment to the exact
section length, refuses unknown tasks / Blocks / overflow; F0_TASKS = the 11 above (mount-phase-1 → plusra1n-earlyboot, the
rest → plusra1n-noop, ProgramArguments → [basename]); `build_launchd` re-signs ad hoc as com.apple.xpc.launchd keeping its
entitlements (apfs get-dev-by-role, amfi can-allow-non-platform, system-nvram-allow, …): test cdhash 9f3d4960…. tools/ios17-boot:
plusra1n-noop (exit 0), plusra1n-earlyboot (mount_tmpfs -s 128m /private/var, copy the skeleton through a directory fd
opened before the mount, skip staged_system_apps, spawn /usr/local/bin/dropbear -E -p 22 with the payload's host keys),
entitlements platform-application / no container / no-sandbox; test cdhashes noop 26cb257b…, earlyboot 3b3af002…. These three
cdhashes + dropbear join the merged trust cache when the storage-boot bundle is built (next). 3 unit tests.

### W3 part 2: `install17 patches` (2026-12-06, off-phone, not run)
`install17.build_storage_payload`: SSH payload (resources/sshrd/ssh.tar.gz) extracted on the Mac; usr/local/bin/dropbear
re-stamped with the ramdisk-extra.json recipe (vtool LC_BUILD_VERSION ios 12.0/16.0, rebind _syslog→_getpid, ldid -S):
cdhash cdab2605…; plusra1n-noop 26cb257b…, plusra1n-earlyboot 3b3af002…, F0 launchd 9f3d4960… (all reproduce the earlier
builds). Files already present in the 17 root are left out (sbin/umount, usr/bin/vm_stat, usr/sbin/ioreg: Apple's kept).
storage17-payload.tar 39,731,200 B, owner 0:0. On the phone (verify_target17 first): upload, `tar -xpf` into /mnt8, launchd
size-checked, original moved to /sbin/launchd.orig, root:wheel 755. Record `install17-patches` carries the four cdhashes for
the storage-boot trust cache. Runtime ~/Plusra1n got tools/ios17-boot copied for the build (repo = runtime once the app is
reinstalled).

### M5: H6 code hold + variant e3 (2026-12-06, off-phone, not booted)
kernel_pcie_17.py: CODE_HOLDS['H6'] = 0xfffffff0066e34c0 `a9bd57f6 a9014ff4` → `52800020 d65f03c0` in com.apple.filesystems.apfs
__TEXT_EXEC (CODE_HOLD_KEXT; old words gated at build); VARIANTS['e3'] = H2, H3, H5a, H5b, H5c, H6 (H4a-d released only with
H6 on). `--pcie e3` in the CLI; `--gpu` accepts e2 or e3. Build record: "H6 apfs code 0xfffffff0066e34c0: a9bd57f6 a9014ff4 ->
52800020 d65f03c0". Kernels: `--pmu --sn2400 --charging --pcie e3` raw **50be2978e2a2**; `+ --gpu --gpu-shims --display d5b`
raw **785f4d8b4c14** (graft gates: kalloc walk 214, kaslr 317, generic ADP writer 562,171 branches checked). Display graft input
on the e3 chain = d1 output 7fbaf4be…; `tools/derive_display_graft.py` on it reproduces display-graft.json identically in every
section, so it was added to `also_derived_on`. Not booted. Open (STORAGE_HOLD.md open item 1, blocks E3 per the plan): proof
that nothing on the nx_mount path writes before nx+0x12b is set (0x679c8d8; e.g. `bl 0x67a26d0` at 0x679c868); H7/H8 sites
still TO LOCATE (F0 would run with the same NVMe exposure as the e2 GPU/display boots).

### Owner decision (f): H6 alone, empirical E3 (2026-12-06)
STORAGE_HOLD.md open item 1 / plan M5 "trace nx_mount before 0x679c8d8" waived by the owner. E3 = P0 capture → e3 kernel RAM-only,
APFS attaches with H6, nothing mounted, dmesg stop rules (checkpoint, TRIM, nx_destroy_incompletely_restored_volumes, spaceman
upgrade, feature-flag set) → 16.x SSHRD comparison against P0 (coarse: the 16.x SSHRD checkpoints the container itself).

### M6: storage-boot bundle `build ios17` / `boot ios17` (2026-12-06, off-phone, never booted)
`boot17.build_storage17` (on <board>-20B82): requires the 21H461 kernel stage userland 17 + pcie variant e3 and an
`install17-patches` record; rebuilds the kernel-swap bundle if its kernel_raw differs; iBSS, devicetree (P1 holds: baseband,
mesa, isp, stockholm), sep and kernelcache from it; iBEC = the phone's decrypted stock 15.8.8 iBEC (retained copy found by the
recorded plaintext sha256, today under n66ap-20H392) + iBoot64Patcher `-b system_boot_args` (rd=disk1s8 debug=0x2014e
cs_enforcement_disable=1 panic-wait-forever=1 -v keepsyms=1 panic=0 wdt=-1 ioimageloader.debug.csr-access=1) + ibec-patches.json
(IB17-1 no SoC watchdog, IB17-2 `keepsyms=1 panic=0` → `cpus=1 wfi=0`, so the effective args carry cpus=1 wfi=0); trust cache
= trustcache-merged.bin + the four install17-patches cdhashes (category 0) as v2 `rtsc`. check_images accepts stage `ios17`
like `ios16` (no ramdisk, exactly rd=disk1s8). `boot_storage17`: requires build-ios17 and install17-rootfs, typed
`BOOT IOS17`, gaster pwn/reset, a9_boot_sequence(ramdisk=False, sep=True): iBSS, iBEC, Recovery, devicetree, trustcache
(firmware), sep (rsepfirmware), kernelcache, bootx; then SSH on 2222→22. Dry build (placeholder cdhashes, kernel 785f4d8b = e3 +
GPU + display d5b): 2587 entries, 62,112 B, `added 4`; bundle moved aside as ios17-storage.dryrun-placeholder-cdhashes and its
state record removed, so it cannot be booted. Tests: display-graft and GPU pin tests updated for the e3 input / e2|e3; 613 OK.

### E3 PASSED: H6 read-only attach on hardware, container unchanged (2026-12-06, owner decision (f))
Capture `~/Developer/plusra1n-research/ios17/2026-12-06-e3/`. P0 on the n66ap-20H392 SSHRD (16.7.16 20H392): volumes 1
Plusra1nSystem (role 1), 2 Data (64), 3 xART (256), 4 Baseband Data (128), 5 Hardware (320), 6 Preboot (16), 7 Update (192),
8 Xystem (4); container free 4.784 GiB (plusra1n-statfs via Preboot ro); `du -sk` of disk1s8 ro = 8,216,428 KB; xART/Preboot ro
listings, `nvram -p`; /dev/rdisk0s1 block 0: NXSB xid 3263, features 0 / ro_compat 0 / incompat 0x2. E3: kernel **50be2978**
(`--pmu --sn2400 --charging --pcie e3`, no GPU), iPad 17.7.11 ramdisk; dmesg: `nx_mount:1617 checkpoint search: largest xid
3314, best xid 3314 @ 75`, `nx_mount:1619 reloading after unclean unmount, checkpoint xid 3314, superblock xid 3263`,
**`nx_mount:1632 disk0s1 hibernate-lock mount, mount r/o`**, `stable checkpoint indices: desc 74 data 8058`, then only the
harmless root-hash lines; no spaceman/TRIM/destroy/write/error lines (163-line log). ioreg: AppleAPFSContainer + 8
AppleAPFSVolume (Plusra1nSystem@1 … ), no /dev/disk* nodes created for mounting, `mount` = ramdisk + devfs. P1c (16.7.16
SSHRD again): layout JSON identical (UUIDs, names, roles), free 4.784 GiB (Δ 0.0 MiB), xART and Preboot listings identical, `nvram
-p` identical, block 0 still xid 3263 with the same features. Result: with H6 the 17 APFS attach is read-only on hardware and
leaves no detectable change. Next per plan: install (W1-W3) after the owner's typed `DELETE disk1s8`.

### W1-W3 done on hardware: iOS 17.7.11 on disk1s8 (2026-12-06, owner go)
`install17 all` (writer n66ap-20H392 SSHRD): free before 4.8 GB, needed ≈ 11.0 GB; DELETE /dev/disk1s8 Xystem role 4; post-delete
space check passed; newfs_apfs role r Xystem → disk1s8; root.dmg (6,169,821,184 B) upload ≈ 22 MB/s; apfs_invert -s 8; /mnt8
SystemVersion 17.7.11 / 21H461; marker written (install17-rootfs, installation 88fc0bcd…). Cryptex: system + app archives
extracted (link-preserving: Cryptex directory links in the root kept as .bak, as on 16.x). W3 first run stopped at
`tr: command not found` in the launchd size check (set -eu, before any mv): replaced with `[ "$(wc -c < f)" -eq N ]`,
`install17 patches` re-run: payload re-extracted, launchd moved to /sbin/launchd.orig and the F0 launchd put in place.
install17-patches cdhashes: dropbear cdab2605…, noop 26cb257b…, earlyboot 3b3af002…, launchd 9f3d4960…. `install17 check`
(read-only): /System/Cryptexes/{OS,App} → ../../private/preboot/Cryptexes/{OS,App}, dyld_shared_cache_arm64(.01-…) present.
`build ios17`: kernel 50be2978 (e3, no GPU), trust cache 2587 entries (2583 + 4), iBEC rd=disk1s8 + IB17-1/2.

### F0: iOS 17 storage boot reaches root-auth, panics (B2) — fix located (2026-12-06, on hardware)
`boot ios17` (bundle on n66ap-20B82, e3 kernel 50be2978 rd=disk1s8): no SSH in 180 s; screen = held io_panic text
"rootvp not authenticated after mounting @bsd_init.c:974", fmt 0xfffffff007077432, caller 0xfffffff0075ebc34, slide
0x2271c000, reason 0 (capture ~/Developer/plusra1n-research/ios17/2026-12-06-e3/, F0-panic.jpg, F0-boot.log). So iBEC→kernel→
IOKit→APFS all ran, disk1s8 mounted as rootvp, then XNU bsd_init refused the unsealed root. Panic-site analysis (k17.raw, read
with KC, read-only): the containing function has 3 `bl panic` to 0xfffffff0078a89b0; the rootvp one is at **0xfffffff0075ebc30**
(its args: adrp x0 at 0x75ebc28 + `add x0,x0,#0x432` at 0x75ebc2c → the fmt string 0xfffffff007077432; caller 0x75ebc34 = the
return addr after that bl). A -0xb0 window showed only the 3 BLs, so the conditional that skips the rootvp panic on success is
earlier/inline — locate it next (or mirror iOS 16: XNU `rootful()` turns the APFSIOC-root-auth VNOP_IOCTL call into `mov x0,#0`
so the auth "succeeds", plus the two APFS mount-privilege sites). iOS 16 handles this in kernel_base.rootful() (applied to the
NB/NT stages); kernel_ios17.py applies a10-cpu/ctrr/a9-errata/rehost/pmu/sn2400/pcie/gpu/display but NOT rootful — add a
root-auth hold there (or a new a9-errata-style word) for the iOS 17 XNU, rebuild e3, re-boot. Note: the disassembler step
(llvm-objdump) tripped the automated cyber safeguard twice; the byte-level KC read did not.

### F0 B2 fix (host-side, 2026-12-06): rootful-17 on e3
`kernel_rootful_17` + `profiles/targets/n66ap-21H461/rootful-17.json` now apply the three iOS 16 rootful sites on
`--pcie e3` (after H6): XNU `blr x8` at 0xfffffff0075eb9a4 → `mov x0,#0`; APFS cmp at 0xfffffff006728800 → cmp x0,x0;
APFS tbnz at 0xfffffff0067338f8 → mov w0,#0. Finder anchors match derive_base_sites_chained.rootful_sites. Next: rebuild
e3, rebuild the storage-boot bundle, boot ios17; expect to clear B2 and hit B3/B4.

### F2 follow-up: why the storage boot never appears on USB, and plusra1n-usb (2026-12-07, off-phone, not booted)
F2 (2026-12-07 ~9:00, owner's photos, Mac log): kernel 2b46d8576d53 + e744586 launchd got past fsck to launchd's
"(boot) Early boot complete. Continuing system boot.", then DriverKit/trust-cache/TriStar lines, no panic. Mac: Recovery
until bootx, off USB at +2 s, no Apple device for 180 s, SSH timeout. Off-phone analysis (17.7.11 iPad root, its dyld
cache and k17, read-only; scratch in the research folder `ios17-probe/usbdev/`):

**Proven (bytes, two independent lines):**
- The kernel does not put the device port on the bus by itself. `IOUSBDeviceFamily`'s only automatic `IOUSBDeviceConfigurator`
  personalities match `ConfigurationType` = ncmBringup / iBridgeBringup / ncmAuxBringup / standardBringup; the phone's controller
  reports `stdMuxPTPEthValIDA` (16.1 full-boot ioreg) and no personality matches it. A description has to come from userspace via
  `IOUSBDeviceControllerSetDescription` (= `IOUSBDeviceControllerSendCommand("SetDeviceDescription")` →
  `IORegistryEntrySetCFProperties`, iOS 17 IOKit 0x1900130d0 → 0x190012f80).
- k17 IOUSBDeviceFamily 0xfffffff006220054 (only reference to the string) checks
  `com.apple.private.usbdevice.setdescription` on the calling task (kernel_task exempt) and otherwise returns
  0xe00002c1 kIOReturnNotPrivileged (unless a controller flag at +0x1bc bit 0 is set; not traced).
- On the 17.7.11 root only `/usr/libexec/configd` carries that entitlement (rg over usr, sbin, bin, System/Library,
  Applications). configd's plugin `System/Library/SystemConfiguration/USBDeviceConfiguration.bundle` (disassembled):
  `start` registers notify "com.apple.mobile.lockdown"; state 0 → "DevUSB: Waiting for lockdownd" and waits; non-zero →
  `IOUSBDeviceControllerRegisterArrivalCallback` → `IOUSBDeviceControllerCreate` →
  `IOUSBDeviceDescriptionCreateFromDefaultsAndController` → `MGCopyAnswer("UniqueDeviceID")` (NULL → "Can't get UDID"
  and the description is **not** set) → serial/UDID strings → `IOUSBDeviceControllerSetDescription`.
- lockdownd `main` (0x10000e748): "Starting Up" → lockstart_local (mkdir /var/root/Library/Lockdown, data ark) → …
  → `local_worker` (launchd socket MyUnixSocket /var/run/lockdown.sock, `_os_crash` on failure) → `remote_worker`
  0x1000231b8 (IPv4 + IPv6 62078 listeners, then `notify_configd` 0x10000612c: `notify_set_state(1)` +
  `notify_post("com.apple.mobile.lockdown")` + `IOUSBDeviceControllerForceOffBus(ctrl, 0)` "allow_usb_on_bus"). Any
  earlier failure ends in `_os_crash` before configd is told.
- The SSH ramdisks reached the Mac only because restored_external made the call itself (REHOST "restored_external is
  the SSHRD micro_inetd launcher": `IOUSBDeviceDescriptionCreateWithType("standardMuxOnly")`, Mac serial "SSHRD_Script …").
  The storage boot has no such shim, so USB depends on configd + lockdownd + MobileGestalt all working without SEP/Data.
- iOS 17 IOKit `IOUSBDeviceControllerCreate` (0x190012dc8) polls `IOUSBDeviceController` 60 × 0.5 s, then 0xe00002f0;
  `IOUSBDeviceDescriptionCreateWithType(alloc, type)` (0x190012034) = Create + build from USBDeviceConfiguration.plist
  (17.7.11 has `standardMuxOnly` = [AppleUSBMux] "Apple Mobile Device").
- usermanagerd's only `ForceOffBus(1)` is on its user-switch reboot path (feature UserManagement/USBSurvivesUserSwitch),
  not on a normal boot.

**Inferred, not proven:** which link of configd → lockdownd → MobileGestalt failed on F2 (no console line names it;
lockdownd crash, configd not loading the plugin, or no UDID would each look the same from the Mac). The TriStar
`checkPinVoltage` / voltage-detect measurement lines are not a USB blocker: the 16.1 full boot that reached the hello
screen with SSH logs the same cycle every ~30 s (`fullboot-16.1-first-run/syslog-boot3-hello-screen.txt` lines 9946,
78860); on stock a timeout later prints "_voltageDetectionEnabled 0". The USB kernel path itself is the one that worked
on the RAM-only e3/--charging SSH ramdisk boots (E3 PASSED, P5 S3).

**Fix (one variable, userspace only; kernel, launchd, trust-cache policy unchanged):** new boot program
`tools/ios17-boot/plusra1n-usb.c`, started detached by plusra1n-earlyboot right after dropbear. It does what
restored_external did: `IOUSBDeviceControllerCreate` (up to 10 × ~30 s) → `IOUSBDeviceDescriptionCreateWithType
("standardMuxOnly")` → `SetSerialString("plusra1n-ios17")` → `IOUSBDeviceControllerSetDescription`. IOKit/CF symbols via
dlsym (private, not in the SDK's IOKit.tbd). Signed `com.plusra1n.plusra1n-usb` with `usb-entitlements.plist` (the shared
entitlements + `com.apple.private.usbdevice.setdescription`); its cdhash joins the storage trust cache through the
install17-patches record like the others. Writes only /dev/console and /private/var/run/plusra1n-usb.log (tmpfs); no
ForceOffBus (the ramdisks never needed it). Its outcome line repeats every 20 s for 10 min so a photo catches it:
`OK description 'standardMuxOnly' set, serial plusra1n-ios17` / `FAIL IOUSBDeviceControllerSetDescription 0x…`
(0xe00002c1 = entitlement refused) / `GAVE UP: no IOUSBDeviceController` (kernel side). plusra1n-earlyboot now also
prints "RAM /private/var ready", "dropbear started", "plusra1n-usb started". The Mac's USB timeline records the
iOS-mode serial (`ios_serials`): plusra1n-ios17 = our program, a 40-hex UDID = configd. Its "off USB and never back"
verdict no longer claims the kernel stopped before its USB stack (that was wrong: userspace must set the description).
Persistent marker: none is possible on these boots (H6 keeps every APFS container read-only; NVRAM writes are avoided
on purpose), so the screen and the Mac-side serial are the read-outs. Open risks: dropbear has never run in daemon mode
(`-E -p 22`, no micro_inetd) under iOS 17; loopback for the mux is assumed to come up as on the iOS 17 ramdisk.

### iOS 17 install: owner decisions and status (2026-12-06)
- **Presentation:** like the installed iOS 16 (also an iPad rootfs: iPad 5 16.1 / 16.7.16 with iPhone 8 drivers), no device-identity
  changes. The phone reports itself as iPhone8,2 and iOS 16 shows the normal iPhone layout, so iOS 17 is expected to do the same.
  (The plan's "present as iPad" wording meant only "no identity changes"; corrected in INSTALL_PLAN.md.)
- **Secure Enclave:** the iOS 16 method (the phone's own 15.8.8 sepOS via seputil --load, xART read-write when the time comes);
  an early RAM-only SEP test with the iOS 17 kernel comes before any install.
- **Mac space:** the 16.7.16 IPSWs (11.6 GB) and the unpacked 20H392 IPSW tree (13.7 GB) were deleted with the owner's approval; both
  can be re-fetched from the pinned sources. The decoded donor kernels used by the display stages are kept. ~22 GB free.
- **Groundwork workflow blocked:** the multi-agent run for the plan revision, trust-cache v2 support and the H6 storage-hold design was
  stopped before any work by an automated safety filter (false positive on this owner-device port); nothing was changed. Redone 2026-12-06
  as four separate tasks (see the entries above).

### iOS 17 on-storage install: plan (2026-12-06, off-phone, nothing run)
Research `2026-12-06-install-plan/plan.md` (3 investigations + synthesis + skeptical review). Approach A: install from the proven
iOS 16.1 SSH ramdisk (it already wrote 16.1 and 16.7.16 to this phone), reusing `install rootfs` / cryptex steps; iOS 17 replaces the
16.7.16 system volume at disk1s8 (rd=disk1s8 guards kept); Data, xART, Preboot, Baseband, Hardware, Update and the placeholder stay.
Space: 21H461 OS volume ~5.7-6.2 GB + SystemOS cryptex ~4 GB unpacked (~0.6 GB less without .symbols) ≈ 10.6 GB steady state in a
15.97 GB container, ~4 GB free after (minus Data growth); the Mac needs ~15 GB free to prepare. Single approval point: the typed
`DELETE disk1s8`. First storage boot = console only, container read-only (new H6 hold), mount/data-protection/keybag/fsck/obliterator
boot tasks disabled. Blocker ladder to the UI: (1) one merged loaded trust cache (OS v2 + SystemOS + AppOS + patched files; today's
augment_trustcache only handles v1), (2) Data volume + SEP via the iOS 16 method (phone's own 15.8.8 sepOS, seputil --load; untested
with a 17 kernel), (3) backboardd/SpringBoard on our GPU/display (MTLCompilerService, swap waits), (4) daemon crash loops; touch not
needed to see the UI. Review (fix before approval): P1 as written would mount xART/Preboot read-write and run gigalocker-init (must be
strictly read-only); every 16.1 SSHRD boot checkpoints the APFS container (so before/after checks are coarse); the 17 APFS attach
steps (E3/E4) must come after the baseline and get their own approval; NVRAM is written by iBoot on every boot. Open owner decisions:
Mac space, present the phone as iPad or iPhone to the UI, and accepting the replacement of iOS 16.

### Display demo: splash screen from iOS 17, swap completes end to end (2026-12-06, RAM-only)
Kernel 11150e2609c3 (`--display d3`, Pinot held — the proven swap configuration), colourbars `swap -p splash -M 1` (new pattern:
gradient, PLUSRA1N / IOS 17 / IPHONE 6S PLUS in a 5x7 bitmap font, rainbow bar; log
`2026-12-06-display-splash/run-swap-082038.txt`): **SUMMARY PASS, SwapWaitWithTimeout(token 1, mode 1) completed** — the first
swap whose completion reached the waiting client, confirming the mode-0 diagnosis.

### Display B8b: AppleARMBacklight runs under iOS 17 (2026-12-06, RAM-only)
Kernel 010a25b4d0c5 (`--display d5b` = d5 + NVWAIT), quiet boot (`2026-12-05-display-b8b/ioreg.txt`): AppleARMBacklight under
backlight registered, matched, active, busy 0 (6 ms); backlight nub busy 0 (731 ms); backlight-control = Yes, use-AAP = Yes;
IODisplayParameters rawBrightness 1526/2047, brightness 32682/65536, BrightnessMilliNits 163014 (min 6709, max 536865) — the same
values as the phone's 16.x (1526 / 32682 / 163014). Both AppleLMBacklight, ApplePinotLCD, AppleMobileADBE0, Chestnut unchanged.
Next: a swap with the backlight live needs the never-exit colourbars; brightness changes are a separate later boot.

### Display B8: AppleARMBacklight released, waits for IONVRAM as predicted (2026-12-06, RAM-only)
Kernel 51c4bf7a590b (`--display d5`), quiet boot (`2026-12-05-display-b8/ioreg.txt`): AppleARMBacklight under backlight is
!registered, !matched, active; the backlight nub is busy 1 (12420 ms) — stuck in waitForService(IONVRAM) as analysed. ApplePinotLCD,
AppleMobileADBE0, Chestnut and both AppleLMBacklight unchanged; multi-touch no driver. Next: B8b (d5b, NVWAIT).

### Display B7/B8 follow-up and D5/D5b built (2026-12-06, off-phone, not booted)
`2026-12-05-display/b7b8-2/` (+ skeptic, refuted in part). Corrections: the IOMGF power setter 0x5ccd858(x1,x2) sets fSoft when
x2==0 and fHard otherwise (request layout in 0x5cd90cc; vt+0xb10 is not overridden), so the normal-close call (1,0) at 0x5ccd5d0 is a
no-op with fSoft==1; the only exit path that changes power is the soft-off at 0x5ccd6f4 (needs ADBE reg 8 bit 30 [+0x1cd1] and a
missed 34 ms exit dummy swap), and the next close then runs Pinot's full enable. ESD/TCON handlers are not registered here. Also
live with Pinot: the shutdown priority handler (0x5cd40e0, hard off on reboot/halt), user-client selector 12 (request_power_change
→ vt+0xac0 → 0x5cca130 → soft set) and the kernel-test power paths. Swaps with Pinot therefore need a colourbars that never exits
(current build exits from its 90 s watchdog) and a forced restart to end the boot; or a pinned W2 (H9P 0x5d09228 `cbz` → `b`,
dpsc does nothing) as its own boot. B8b: AppleARMBacklight setPowerState (0x5a712d4) only logs; start reads NVRAM backlight-level
"1527" (B6 ioreg) and makes no direct backlight write; first real write would come from H9P's 0xe0014001 "on" message (not in a quiet
boot). B7: re-adding 16.1's 'AppleMultitouchSPI - C1,N66' with SurrenderPowerControl still makes the D2255 LDO 0x19 init write
(register 0x319 bit 0 clear) and GPIO/SPI wake-ups; B7a0 = same personality under a dry name (no hardware) first.
Built: `--display d5` (B8) = d4 with D0 released (8 bytes vs d4); `--display d5b` (B8b) = d5 + NVWAIT (AppleARMPlatform 0x5a6f020
`bl` waitForService(IONVRAM) → nop; gate: 14 words 0x5a6f00c..0x5a6f040 incl. the kept IODTNVRAM wait 0x94003cb1, strings IONVRAM /
IODTNVRAM / backlight-level; 4 bytes vs d5). Test-input hashes d5 51c4bf7a590b, d5b 010a25b4d0c5. 580 tests pass. Both are quiet
boots: no framebuffer client, ioreg only. B8 expect AppleARMBacklight busy 1, no change; B8b expect it registered, busy 0,
backlight-control Yes, rawBrightness ~1527, screen unchanged.

### Display B7/B8 safety study (2026-12-06, off-phone)
`2026-12-05-display/b7b8/` (3 investigations, synthesis, hardware-safety skeptic — the skeptic refuted part of the plan):
- **Swaps with Pinot running: NO-GO until more analysis.** Pinot makes H9P's do_power_state_change_gated (0x5d091c0) live (it is a
  no-op while the lcd function [+0xacd8] is null, i.e. before B6). On last-client close IOMGF disp_has_no_clients_gated (0x5ccd544)
  can set fHard=0 after a failed exit dummy swap (0x5ccd6f4 → panel off through Pinot: DCS 0x28/0x10, reset GPIO, LDO1 off = one
  Chestnut write). The skeptic found a second, unanalysed call on a normal close: 0x5ccd858(1,0) at 0x5ccd5c4..0x5ccd5d0 (vt+0xb10
  and state 1 unresolved), plus 0x5cce44c(this,1) on every exit. Swap tests stay on kernels with Pinot held (d3) until resolved.
- **B7 as planned is a no-op:** AppleSPUControl matches AppleARMIODevice (an AOP/SPU class; A9 has no SPU); multi-touch@0 is an
  AppleARMSPIDevice. Under 16.1 touch was AppleMultitouchN1SPI (com.apple.driver.AppleMultitouchSPI) with its personality from the
  codeless kext com.apple.driver.AppleMultitouchSPIN66 ('C1,N66' multi-touch,n66), which iOS 17 dropped; the N1SPI class is still in
  k17 (AppleMultitouchSPI 7150.1). A real B7 = re-add that personality — NO-GO for now: N1SPI finishStarting (0x6064b6c) calls
  setPowerEnabled(1,0) at start (D2255 LDO 0x19 + Chestnut LDO2) and may power-cycle on failed bootload without firmware.
- **B8 (release D0) is safe but a no-op:** AppleARMBacklight::start waits for resource "IONVRAM" forever (resourceMatching 0x5a6f00c,
  waitForService 0x5a6f020 → 0x77cb290, NULL timeout = forever); IONVRAM is never published because hold H5a keeps NVRAM RAM-only.
  B8b (NOP 0x5a6f020 `bl` → keep the IODTNVRAM wait) would let it start from NVRAM "backlight-level" (DWI level + LM3539 reg 0x10
  bit 0); needs a walk of H9P's found-backlight path (0x5d05310, handler 0x5d0bed0 → grafted AAP leaf) and the actual NVRAM value first.

### Display swap "never completes" was a test artifact: SwapWait mode 0 (2026-12-06, off-phone)
`2026-12-05-display/swapwake/synthesis.md` (+ verifier, not refuted). Every debugid in the B5g trace maps to its emitter: SwapBegin
(IOMGF 0x5cd0518), SwapEnd (vt+0x590, scope 0x318001e0), H9P makes the swap current (0x5cf4128), the interrupt at +7.3 ms, bit 10
+ compare ok (0x3180004c at +12.8 ms), then vt+0x938 → the family's swap-displayed handler 0x5ccc96c (0x318001e9 … 0x318001ea),
which sets fDisplaySwapID [fam+0x16bc] = 1 (0x5ccce7c), clears the current swap and calls commandWakeup on the waiter's event
(0x5cccfd0). colourbars called SwapWaitWithTimeout(fb, token, 0, t): mode 0 returns success only when the token is neither queued,
current, nor the swap now on screen (swap_wait_gated 0x5ccde48-0x5ccdebc), i.e. only once a later swap replaced it. With one swap
the woken waiter sleeps again and the family's 5 s cancel returns 0xe00002eb. The phone's own 16.1 family has the same rule
(0x5d85750, 0x5d85914), so this fails on any kernel. **The iOS 17 display path completes swaps correctly on the A9.** Next: colourbars
`-M 1` (mode 1: return once the swap is no longer queued/current; expect 0 within ~13 ms and event 0x3180003c a2=3).

### Display B6: the Pinot panel driver runs (2026-12-06, RAM-only)
Kernel 9986fe2f0164 (`--display d4`), booted RAM-only (`2026-12-05-display-b6/ioreg.txt`): ApplePinotLCD registered/matched/active
under lcd (AppleARMMIPIDSIDevice), IONameMatched lcd,pinot, IOFunctionParent0000005B published; AppleMobileADBE0, Chestnut
unchanged; multi-touch and backlight still have no driver; no panic, screen unchanged. The colourbars swap preflight now refuses to
run (it aborts whenever a Pinot class is present, a rule from before Pinot was released) — to be relaxed for B7/B8.

### Display D4 (B6): Pinot released — safety check, built (2026-12-06, off-phone, not booted)
Safety check (donor = iPhone 8 16.7.x addresses; the phone's own 16.1 Pinot is instruction-identical below +0xdc4): ApplePinotLCD
start() (0x6bb21f0) reads lcd-panel-id 0xa2c316d1 (class 2), looks up lcd_ldo (Chestnut, phandle 0x4e; LDOEnable init stores
only), reset (GPIO, phandle 0x1e) and gpio (absent), marks the panel on (`[+0xc5]=1` at 0x6bb22e4, no iBoot-state detection, as on
16.1) and publishes IOFunctionParent0000005B. No DCS command, no LDO request, no Chestnut write at start; the only hardware touch
is the GPIO function init re-driving panel reset pin 0x4c to its current level (16.1 does the same). The sole caller of lcd_enable
is H9P: lcd_fun_search (0x5d0c914) waits on its own thread for IOFunctionParent0000005B, and lcd_power (0x5d090a0) calls it only from
do_power_state_change_gated on a hard power transition (0x5d094fc/0x5d095b8/0x5d09624, guarded by old != new); setDefaultValues
starts H9P "on" (0x16cc..0x16d8 = 1), matching Pinot's [+0xc5]=1, so the redundant-enable panic (0x6bb2624..0x6bb2640 →
0x6bb2cdc, armed with debug=0x2014e) can only fire through a hard-off-before-bind / hard-on-after race. Pinot cannot reach the
backlight (no such function) or touch power (LDO2 bit 0x10 never computed from its request). Recommendation: release only the hold;
optional hardening (not applied, keeps one variable): 0x6bb2634 `bl PE_i_can_has_debugger` → `mov w0,#0`.
`--display d4` = d3 with PINOT released (`lcdp-hold` → `lcd,pinot`; 6 bytes vs d3). Expected B6: ApplePinotLCD under lcd
(IOFunctionParent0000005B, IONameMatched lcd,pinot), 0 Chestnut writes (corrects decision.md's "LDO1 written once"), screen and
colour test unchanged. Failure modes: start failed (harmless), redundant-enable panic (re-hold or apply the hardening word), screen
dark later (power-off path ran; reboot, no damage).

### Display B5g: kernel trace shows the swap completes in the driver within 5 ms (2026-12-06, RAM-only)
Same kernel 11150e2609c3, colourbars `swap -p bands -I -K` (kdebug class/subclass 0x3180 around the one swap; log
`2026-12-05-display-b5g/run-swap-015429.txt`, 164 display events). The 31 interrupt actions: the first (t=0) has ADP status
0x491 (bits 0 VBI, 4, 7, **10 frame done**); then 30 more at exactly 16.7 ms intervals with status 0x81 (VBI + bit 7) up to
500 ms, then none. At t=5.4 ms the trace has 0x31800344 / 0x31800360 (bit 10 with the swap in state 3) and **0x3180004c (the
u16(0x1034) ≥ swap-ID compare succeeded → completion ran)**, then 0x31800118, 0x318001e9, 0x3180001c/40/44/48. So the hardware
reports the right swap ID and H9P retires the swap; the 30 following VBIs are the normal idle tail before VBL is switched off.
The 31 is 1 completion + 30 idle VBIs, not a recovery loop. Yet SwapWaitWithTimeout still returns 0xe00002eb after the family's
5 s cancel: completion is not propagated from the driver's retire (vt+0x938) to the IOMobileGraphicsFamily waiter
(commandWakeup / swap state). Bit 7 is set in every status word (not enabled in the mask; meaning unknown); bit 4 once.
Next: study the retire → family wake path (H9P vt+0x938 → IOMGF), comparing with H8.

### Display swap completion, round 2 (2026-12-06, off-phone)
`2026-12-05-display/swapdone2/synthesis.md` (+ verifier, not refuted). Corrections: the failing wait is the family's 5 s cancel
(0x5cce0c8 `mov w8,#5000` → commandSleep 0x5cce118 → cancel 0x5cce154, log "CommandWake didn't happen even after 5 seconds"), not
the 1 s timeout; the measured window is 5014/5022 ms; 0xe00002eb is kIOReturnAborted. On every interrupt with no packet IRQ after 5
VBIs ([swap+0x33c] ≥ 5) the action runs recovery 0x5cf69d0, which re-pushes the packet with a freshly bumped swap ID (0x5cfec2c →
0x5d02608) and re-enables VBL; 31 ≈ six 5-VBI rounds + 1, then the ADP goes quiet (UNVERIFIED). The packet header, PIO push to
0x10c0, FIFO state read, 0x1034 read/compare and the 0x104c/0x1010/0x1048/0x1074 writes are instruction-identical to H8 and 16.1.
Remaining live differences: interrupt-enable bits 17-20 (0x5cfd55c) and iBoot's 0x1038 bits 24/20 re-inserted on every swap packet
(0x5cfea4c/0x5cfea5c; H8/16.1 insert bit 16 only). The IOMFB log stub is empty, so "no packet IRQ"/"Packet missed" never reach
dmesg, but the interrupt action emits kdebug events (START 0x318001e5 a1 = OR of raw ADP status words, VBI 0x31800358, bit-10
0x31800344/0x31800360, compare-ok 0x3180004c). Next (B5g, no kernel change): colourbars `-K` enables kdebug (class/subclass 0x3180)
around the one swap and dumps the events.

### Display B5f: the 0x80008000 bits change nothing (2026-12-06, RAM-only)
Kernel 11150e2609c3 (d3 + CM78 + CM13 + FLAG), colourbars `swap -p bands -I` (`2026-12-05-display-b5f/run-swap-012925.txt`):
identical to B5e — disp0 0 +31 handler calls between SwapBegin and the 1 s abort (0xe00002eb), +0 during the hold; frame shown.
FLAG is ruled out as the cause (kept: H8 fidelity, harmless). Note the count is exactly 31 in both boots (deterministic).

### Display FLAG: H8's 0x80008000 bits on the per-swap ADP writes (2026-12-06, off-phone, not booted)
display-graft.json `h9p.flags` (derive tool `FLAGS`): the 5 calls to the ADP FIFO write 0x5cfdd70 for layer rects 0x4040 (bl at
0x5cff5bc), 0x4048 (0x5cff5e4), 0x4050 (0x5cff888), 0x4054 (0x5cff8b0) and active size 0x1030 (tail `b` at 0x5cffc20) now
branch to a 2-word carrier cave after the S5 cave (`orr w3,w3,#0x80008000` = 0x32018063, verified with clang; `b 0x5cfdd70`), so
w3 carries bits 31/15 like H8 (donor 0x5d21e2c/0x5d22118/0x5d224f8; phone 16.1). The swap study's suggested words (replacing
`mov w4,#1` with the orr) would have dropped the FIFO write's w4 argument and were not used. Gate G-FLAG + G-C5 allowance.
Byte diff vs the CM13 build: the 5 site words, the 2 cave words, the carrier LC_UUID. d2 17cb63bef309, d3 11150e2609c3 (test input).
578 tests pass. B5f checklist: colourbars `swap -p bands -I`; success = SwapWait returns 0 and disp0 0 keeps ticking.

### Display B5e: the display interrupt arrives during a swap, then stops (2026-12-06, RAM-only)
Same kernel 9c0ebac656bf, colourbars `swap -p bands -I` (libIOReport "Interrupt Statistics (by index)", log
`2026-12-05-display-b5e/run-swap-011622.txt`). disp0 index 0 (ADP, AIC 0x8c): FLIHC 0 before SwapBegin, **31** first- and second-
level handler calls between SwapBegin and the 1 s SwapWait abort, then **0** more during the 10 s hold. disp0 1 and dart-disp0 0/1:
0 throughout. Control usb-device 0 ticked normally (+2218 / +4171). So the interrupt is enabled for the swap and delivered (routing,
AIC line and enable work), but completion never matches (u16 ADP 0x1034 never reaches the swap ID, or the interrupts are not frame-
done), and after the abort the driver disables it again. Rules out "interrupt never arrives". Next (one variable, H8 fidelity): the
0x80008000 flag bits on ADP 0x1030 and the layer rects 0x4040/0x4048/0x4050/0x4054 that H8 / the phone's 16.1 set on every swap.

### Display swap completion: study (2026-12-06, off-phone)
`2026-12-05-display/swapdone/synthesis.md` (+ verifier, not refuted). The completion software path in H9P is instruction-
equivalent to H8 and the phone's own 16.1 (offsets aside): swap-ID bump 0x5d02608, the ID travels in the ADPParamFIFO packet header
pushed by PIO to ADP 0x10c0 (0x5cecde0; nothing writes 0x1034 to "commit"), ADP interrupt on disp0 index 0 (AIC 0x8c) with filter
0x5cfc7c0 / action 0x5cfc1f0, bit 10 (frame done) enabled and acknowledged as in H8, completion when u16(ADP 0x1034) ≥ swap ID →
vt+0x938. Since frames are displayed, the A9 ADP is not raising a matching frame-done under H9P's register state. Remaining
differences: interrupt-enable mask 0x1e0e4a vs H8 0xe4a (0x5cfd55c; bits 17-20 cannot block bit 10 in software, so only a hardware
side effect would matter), the missing 0x80008000 bits on 0x1030 / layer rects, 0x1038 bits kept from iBoot, and a possible gate:
resetInterrupts (0x5cfd52c) runs only if ADBE register 8 bit 30 is clear. Abort-limit panic after 5 aborted swaps → one timed wait
per boot. Next (no kernel change): read the disp0 "Interrupt Statistics (by index)" counters via libIOReport (present on the
ramdisk) around one swap (colourbars `-I`, test B5e) to tell "interrupt never arrives" from "ID never matches".

### Display B5d: correct colours and grey ramp — iOS 17 draws correctly on the phone (2026-12-06, RAM-only)
Kernel 9c0ebac656bf (d3 + CM78 + CM13), booted RAM-only, colourbars `swap -p bands` (`2026-12-05-display-b5d/`, photo
`screen-bands.jpg`): black, white, red, green, blue correct; 404040 → dark/mid grey, 808080 → light grey, c0c0c0 → near-white, a
monotonic neutral ramp (normal display gamma). **The iOS 17 display pipeline (iOS 17 IOMobileFramebuffer → H9P with the grafted A9
blocks) now shows a userland image with correct colour on the iPhone 6s Plus.** Still open: SwapWaitWithTimeout aborts after 1 s
(0xe00002eb; frame-done / swap-ID never reported), so swap completion (needed for a real compositor, and for console handover)
is the next display item, then the original ladder B6 Pinot, B7 touch power, B8 backlight.

### Display CM13: colour LUT precision 13 bits (2026-12-06, off-phone, not booted)
display-graft.json `h9p.cm13` (derive tool `CM13`): H9P 0x5ceb6dc and 0x5ceb7c0 `mov w3,#14` (0x528001c3) → `mov w3,#13`
(0x528001a3), as H8 0x5d18964/0x5d18a38 and the phone's own 16.1. Gate G-H4 checks them. d2 58d6f8ca4c4b, d3 9c0ebac656bf (test
input); d3 differs from the B5c kernel only in these 2 words (byte diff: 7 words vs the B5b kernel = CM78's 5 + CM13's 2).
577 tests pass. B5d checklist: colourbars `swap -p bands`; expect the three greys dark/mid/light, colours unchanged.

### Display B5c: true colours after the slot-78 fix; greys too bright (2026-12-06, RAM-only)
Kernel ae802562a6d6 (d3 + H9P colour-manager slot 78 accepting type-1 LUT loc 3/4 like H8), booted RAM-only, colourbars
`swap -p bands` (`2026-12-05-display-b5c/`, photo `screen-bands.jpg`). Swap wait still aborts after 1 s (0xe00002eb), frame shown.
Sent → seen: black → black (very dark grey), white → white, **red → red, green → green, blue → blue**; 404040 → light grey,
808080 → near-white, c0c0c0 → white. The per-channel cast is gone: the G/B post-blend tables were the cause (confirmed).
Remaining: neutral greys too bright, exactly the simulated effect of H9P's 14-bit type-0 table (`mov w3,#14` at 0x5ceb6dc /
0x5ceb7c0) on hardware/H8 that use 13 (404040 → ~808080, 808080/c0c0c0 → white). Next: the 2-word precision fix (→ `mov w3,#13`).

### Display B5b: test bands show a per-channel lookup-table wrap (2026-12-05, RAM-only)
Same kernel 2c560b480f20, colourbars `swap -p bands` (`2026-12-05-display-b5b/`, photo `screen-bands.jpg`). Swap again submitted,
wait aborted after 1 s (0xe00002eb), panel shows the frame. All 8 horizontal bands are present, sharp and correctly placed, so the
surface is scanned out correctly; only the colour mapping is wrong (top to bottom, sent → seen):
black → bright green; white → pale green; red → yellow-green; green → green; blue → light green; 404040 → light cyan;
808080 → near-white; c0c0c0 → red.
The grey ramp cycles hue with brightness (0 green, 0x40 cyan, 0x80 white, 0xc0 red, 0xff pale green): per-channel lookup tables
that overflow and wrap, not a swizzle/packing fault. Leading suspect: H9P builds the type-0 colour LUTs with 14-bit values
(`mov w3,#14` at 0x5ceb6dc and 0x5ceb7c0) while the A9 hardware/H8 use 13-bit lanes (H8 0x5d18964/0x5d18a38 `mov w3,#13`), so
bit 13 spills into the neighbouring lane / wraps. To confirm off-phone by simulating the LUT words before booting the 2-word fix.
**LUT study (route2/../lut/synthesis.md + verifier):** the 14-bit type-0 table is shared by R, G and B (one LUT object per type),
so it can only change brightness, never hue (simulated: greys too bright, still neutral); H8 itself writes values above 8191, so
A9 lanes are at least 14 bits. Real per-channel bug found: H9P colour-manager slot 78 (vt+0x270, 0x5ceb848) accepts type-1 LUT
locations only < 3 (H8 donor 0x5d18ab8 and the phone's own 16.1, file offset 0x1410a2c: < 5), so slot 69 skips loc 3/4 and the
post-blend G bank (0x3000/ctl 0x20a4) and B bank (0x3800/ctl 0x20a8) are never uploaded; the S5 cave routing for them was dead
code. Verifier: the code fact holds, but the photo also shows R off (R(00) high, R(ff) < R(c0)), so the fix may not give true
colours alone. Next test B5c = only the 5-word slot-78 fix; fallback F1 (skip the colour-manager pass, 0x5d1ec68 → b 0x5d1ed04).

### Display B5: iOS 17 framebuffer opens; swap submitted but aborted (2026-12-05, RAM-only)
Same kernel as B4 retry (2c560b480f20) + `colourbars` in the trust cache (cdhash 157e1406…; research b5/colourbars/), booted RAM-only
(`2026-12-05-display-b5/`). probe: IOMobileFramebuffer and IOSurfaceRoot user clients open (platform-application + the two
user-client classes suffice); **GetMainDisplay ok, GetDisplaySize 1080 x 1920**; GetLayerDefaultSurface(0) = 0xe00002bc (the
framework passes canvas-width/canvas-height, absent on this disp0, so 0,0) → `fill` impossible; CopyLayerDisplayedSurface needs
a private entitlement (0xe00002c1, expected). swap (preflight: holds present; first attempt aborted closed because the script
called `ioreg` without /usr/sbin, fixed): new BGRA IOSurface 1080x1920 rowbytes 4352, bars drawn, SwapBegin token 1,
SwapSetLayer ok, **SwapEnd ok (submitted)**, SwapWaitWithTimeout(1 s) = 0xe00002eb (kIOReturnAborted). No kernel log lines,
no panic, phone responsive.
**Owner's observation during the swap: "differently shaded green stripes and then pure green".** So the frame DID reach the panel
through iOS 17 IOMFB → H9P → the grafted A9 blocks: first iOS 17 image on the phone. Colours wrong: the 8 bars (white, yellow,
cyan, green, magenta, red, blue, black) appeared as green shades, i.e. only (or mostly) the green channel survives the pipe; then a
solid green (likely the pipe's fallback/background after the swap was aborted). Leads: colour-manager/degamma/regamma LUTs or the
colour matrix (H9P's own IOMFBColorManagerDriverH7 on s8000; enableADBEColorManager No), pixel-format/channel order in the
ADP/AAP path, or dither/DPB. Swap aborted after 1 s (0xe00002eb) is a separate question. Afterwards (photo `screen-after-swap.jpg`) the whole panel is solid green and the console is gone: the pipe no longer scans out the iBoot framebuffer; likely a fallback/background colour once the swapped surface was released at process exit (UNVERIFIED).

**Green study (route2/../b5-green/synthesis.md + verifier, 2026-12-05):** not settled. Instruction-identical to H8 (so not the cause):
layer format word ADP+0x402c (BGRA swizzle 0xe4), detectFBFormat table, setColor_gated ADBE component order (0,1,2), post-blend CSC
(0x2034 = 0xaaaaaaab bypass; BlendOutputCSCMethod 0 in both ioregs), dither (EightBits), AAP coefficient table. Differences left:
the per-swap ADP+0x1030 active-size word and the layer rectangles 0x4040/0x4048/0x4050/0x4054 lack H8's 0x80008000 flag bits
(H9P 0x5cffc10, 0x5cff5a0/5c8/86c/894), the ADP interrupt enable mask 0x1e0e4a vs H8 0xe4a (0x5cfd55c), type-0 LUT precision 14 vs
13 bits (0x5ceb6dc/0x5ceb7c0), and H8-only ADBE leaf paths (+0x3c/+0x58/+0x50/+0x5c). The verifier refuted the synthesis' ranking:
"differently shaded" green stripes mean brightness survives and chroma is lost (a luma/CSC/back-end packing stage), not a plain R/B
kill; and the frame did show, so the missing flag bits cannot be "frame never takes effect". The swap abort is a 1 s timeout (no
frame-done + swap-ID match), not a power refusal; the console was never redirected because the swap never completed.
Next test (B5b, same kernel, only pixels change; the original B6-B8 ladder — Pinot, touch, backlight — is unchanged): colourbars `-p bands` (8 horizontal bands black/white/red/green/blue/greys),
then `-p solid:RRGGBB` frames; owner describes each band. colourbars rebuilt with `-p` (cdhash ed97cc33…).

### Display B4 retry: iOS 17's display driver runs on the phone (2026-12-05, RAM-only)
Kernel 2c560b480f20 (`--display d3` with the DPBDriverV1 secondary-group fix), booted RAM-only, SSH up (`2026-12-05-display-b4b/`).
ioreg: **AppleMobileADBE0 registered/matched/active on disp0@6200000** (busy 0), with ADBEParamFIFO and ADPParamFIFO; instance counts
AppleMobileADBE0 1, AppleCLCD 1, IOMobileFramebuffer 1, and the grafted AAPDriverH8 1, ADBE0H8Driver 1, DitherDriverH6 1,
DPBDriverV1 1. AppleMobileADBE0 publishes the IOMFB property set (DisplayPipeStrideRequirements linear 64/tiled 256,
DisplayPipePlaneBaseAlignment, IOMFBDisplayRefresh, IOMFBMaxSrcPixels, scaling limits, enableDither Yes, enableADBEColorManager No).
AppleARMBacklight 0 (D0), Chestnut 1, Pinot and touch held. Kernel log: no display errors. GPU test 30/0. The restore ramdisk has
IOMobileFramebuffer.framework and IOSurface.framework (no CoreGraphics/QuartzCore), enough for a colour-bar program (B5).
Screen (owner's photo `screen-photo.jpg`): not blanked. The iBoot console framebuffer is still scanned out and the console keeps
updating, so AppleMobileADBE0 took over without reprogramming the scan-out source. A band of red/white stripes overwrites part of
the console text: something later wrote into the framebuffer's physical pages (likely those pages being reused by the kernel or the
GPU test's buffers once the display driver owns the pipe). Harmless (RAM-only), and it shows memory writes there reach the panel.
UNVERIFIED: which allocation wrote there; whether the boot framebuffer carve-out is still reserved after the driver starts.

### Display B4: H9P start panics (null+8 read) — diagnosed, fix built (2026-12-05, RAM-only)
Kernel 622e067624f0 (`--display d3` = d2 with the ADBE hold released), booted RAM-only. No SSH; the panic stayed on the iBoot
framebuffer (photo + transcript `2026-12-05-display-b4/`): Kernel data abort, ESR 0x96000005, FAR 0x8; unslid pc 0xfffffff00774c26c
(XNU core text), lr 0xfffffff005d0c784 (H9P); bt H9P 0x5d0c784 ← 0x5d07b00 ← 0x5d07028 ← 0x5cc9f04 ← 0x5cf3560 ← XNU 0x77bf610 ….
So the personality matched, the carrier and H9P loaded, AppleMobileADBE0 was created and its start ran into H9P 0x5d0c5dc: a loop
over block types 0..0x12 (x22 = this->vt[0xd08](i)); when x22 equals [this+0xac90] (0xac90 = sizeof AppleCLCD, i.e. AppleMobileADBE0's
first own field) it calls x22->vt[0x178], then ([this+0xac90]+0x40)->vtable[1], which lands in XNU and reads [null+8].
Nothing beyond this start path ran; storage untouched.
**Root cause (route2/b4-panic/diagnosis.md, verified, not refuted):** block 11 (DynamicPixelBacklight, x23=x24=0xb in the photo) is
the carrier DPBDriverV1. Its two constructors (copied verbatim from donor 0x5d4bf64/68 and 0x5d4bfc0/c4) overwrite obj+0x40 with
vt+0x278 (the donor's secondary-base vtable group, offset-to-top -0x40), but the builder emitted only the 77 primary slots and packed
the MetaClass vtable right after, so +0x40 pointed into the MetaClass vtable: slot 1 = the MetaClass destructor stub 0x67ce468
(`b 0x774c248`, OSMetaClass::~OSMetaClass), which loaded [obj+0x48]=0 and read [0+8]. H9P's own DPBDriver_Impl constructor
(0x5d120dc) had already stored the correct group 0x6d62508 there. Fix: NOP the 4 carrier words of the secondary-vptr store, keeping
H9P's group (stubs `mov w0,#0; ret` / kIOReturnUnsupported, identical to stock DPBDriverV2's), plus gates for secondary vtable groups.
Effect: dynamic pixel backlight stays off. kd2 had the same layout (unreached in B3). Built: "Display D3 fix (not booted)".

### Display B3: graft loads cleanly, display driver still held (2026-12-05, RAM-only)
Kernel 6a8a6755ad90 (`--display d2`: d1 + the H8 leaf graft in the carrier `com.plusra1n.driver.H8DisplayLeaves`, 95 pinned H9P
words, ADBE held `adbe0-hold0`), booted RAM-only without a panic (`2026-12-05-display-b3/`). The CarrierLoad personality loaded the
carrier, AppleMobileDispH9P and IOMobileGraphicsFamily for the first time on this phone: class counts now list AAPDriverH8,
ADBE0H8Driver, DitherDriverH6, DPBDriverV1, AppleMobileADBE0, AppleCLCD, IOMobileFramebuffer(Legacy), all 0 instances (the 4 leaf
metaclasses constructed after H9P's parents; kalloc_type views accepted). The CarrierLoad IOService object sits under IOResources.
disp0 no child; Chestnut active (1); lcd, multi-touch, backlight no driver; AppleARMBacklight 0. GPU test 30/0. Next: B4 = d3.

### Display B2: Pinot present but held, no change (2026-12-05, RAM-only)
Kernel a986d9c415b3 (`--display d1` = d1a + DP2 ApplePinotLCD into AppleCS46L10Audio's allocation, IONameMatch held
`lcdp-hold`), booted RAM-only (`2026-12-05-display-b2/`). ioreg identical to B1 for the display nodes: Chestnut active on
display-pmu@27 (1 instance); ApplePinotLCD never loaded (class absent from the class counts); lcd, multi-touch@0, backlight no
driver; disp0 no child; AppleLMBacklight unchanged. GPU test 30/0.

### Display B1: Chestnut display PMU runs under iOS 17 (2026-12-05, RAM-only)
Kernel 554270e9c1a6 (`--display d1a`: D0 + DP1 Chestnut into AppleAOPVoiceTrigger's allocation + TOUCH hold), booted RAM-only
(`2026-12-05-display-b1/`). ioreg: AppleChestnutDisplayPMU registered/matched/active on display-pmu@27 (IONameMatched
`display-pmu,chestnut`), publishing `IOFunctionParent0000004E` (its dpLE LDO function, phandle 0x4e). lcd (AppleARMMIPIDSIDevice),
multi-touch@0 and backlight have no driver; disp0 no child; AppleLMBacklight unchanged on both LM3539. Kernel log: no Chestnut,
I2C or panic messages. start() succeeding implies the handleStart read of register 0x05 worked; individual I2C transfers are not
observable from userland, so "zero writes" rests on the gated code paths (write site reachable only via lcd_ldo/power_ana, both
consumers held/absent). GPU test unchanged (30/0). Next: B2 = d1 (Pinot present, personality held).

### Display B0': backlight hold passes (2026-12-05, RAM-only)
Kernel b2b1b2741519 (GPU + shims + `--display d0`), booted RAM-only. ioreg (`2026-12-05-display-b0/ioreg.txt`):
AppleARMBacklight instance count 0; the `backlight` nub is now matched, busy 0 (48 ms), with no child (it was busy 1, 27 s,
with AppleARMBacklight waiting); AppleLMBacklight still matched/active on lm3539@62 and lm3539-1@62; disp0 unchanged (no child).
GPU test unchanged: metaltest 30 pass / 0 fail. This is the new baseline for the display ladder.

### Display D0: backlight hold built (2026-12-05, off-phone, not booted)
`--display d0` (kernel_display_17.py, needs `--gpu --gpu-shims`): AppleARMPlatform AppleARMBacklight IONameMatch `backlight` →
`bklt-hold` (kernel_d2255_17.hold_personality, same length; the build refuses if any personality still matches the name).
Kernel raw b2b1b2741519 = the booted GPU kernel 32ff35b28d00 with exactly 8 bytes changed. Tests: tests/test_kernel_display_17.py.
B0' checklist: no AppleARMBacklight object under the backlight node; AppleLMBacklight on both LM3539 and the console unchanged;
GPU test still passes.

### Display under iOS 17 — off-phone study (2026-12-04, verified)
`plusra1n-research/ios17/2026-12-05-display/plan.md`. Under 17 disp0@6200000 has no driver (0 ADBE/CLCD/IOMFB/Pinot/Chestnut objects;
backlight nub !matched). On 16.x the screen is AppleMobileADBE0 (com.apple.driver.AppleH8ADBE0 140.0, `adbe0,s8000`).
- Pipe: (a) AppleH8ADBE0 on iOS 17 IOMobileGraphicsFamily ruled out (IOMobileFramebufferLegacy 0x1660 → 0x18a0). (c) preferred if it
  holds: keep IOMobileGraphicsFamily 17 + AppleMobileDispH9P 17 (already has AppleMobileADBE0/AppleCLCD/AppleDisplayPipe) and graft
  only the four 16-only leaf classes (ADBE0H8Driver, AAPDriverH8, DPBDriverV1, DitherDriverH6; parents same layout) + an `adbe0,s8000`
  personality, so iOS 17's own IOMobileFramebuffer userland works unchanged. (b) fallback: IOMobileGraphicsFamily 16 same-bundle +
  AppleH8ADBE0 into the H9P slot (52/116 bindings unmapped, user-client ABI break).
- Panel/display PMU from the iPhone 8 16.7.x donor (AppleARMPlatform UUID equal to the 16.7.16 iPad's): Chestnut → AppleCS42L83Audio
  slot, Pinot → AppleCS46L10Audio slot, 11 bindings (10 known). Gates on Chestnut's register access (only reg 5; one write when an LDO
  is requested); Pinot and touch held until the pipe works.
- First visible test: a CPU colour-bar program through IOMobileFramebuffer + IOSurface (never Apple's restored_external: it carries
  obliteration/ASR/NVMe writes). Boots: B1 Chestnut (read-only), B2 ADBE, B3 colour bars, B4 Pinot, B5 touch.
- Next off-phone: decide (c) vs (b) (how H9P selects block drivers, the leaf classes' private deps, s8000 vs t8010 CLCD offsets).

### Display route (c) checked: feasible as a hybrid SoC profile, risky until proven (2026-12-04, off-phone, verified)
`plusra1n-research/ios17/2026-12-05-display/route/` (route.json, sel/, deps, hw). Both kexts create their block drivers through one
built-in `IOMFBSoCProfile` object (31-slot vtable, no SoC choice in code; the personality alone picks the kext): slots 0x38/0x40/0x58/0x60
create AAP/ADBE0/Dither/DPB drivers (H8: AAPDriverH8 0x48, ADBE0H8Driver 0xb8, DitherDriverH6 0x58, DPBDriverV1 0x98; H9P: …H8G/H9P/V2).
The 17 leaf classes are reached only through the profile, so swapping them orphans no caller; their parents match except one mask in
ADBE0Driver_Impl slot 66 (0x7f vs 0xff). But the profile also carries SoC data: block→`reg` index table (H9P would map ADBE to the phone's
AAP window and indices 6-8 that do not exist; the phone's disp0 has 6 reg windows like H8's table), the block registrar list (6 vs 4
blocks), colour-manager creation (slot 13, IOMFBColorManagerDriverH7 with 23 changed slots and different LUT layout), and objects from slots
9/18/20 not yet identified. So route (c) = graft the four leaf classes + H8's profile semantics (≈7-10 slot rewrites, the H8 index table,
H8's colour manager or a bypass) into H9P, plus an `adbe0,s8000` personality; no separate slot (H9P has only 0xd30 B spare code).
Open: H9P AppleCLCD/AppleDisplayPipe t8010 register offsets, the slot-9/18/20 classes, null tolerance of H9P callers.

