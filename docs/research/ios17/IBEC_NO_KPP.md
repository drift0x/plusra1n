# iOS 17 milestone #1 (no-KPP boot): iBEC already supports a monitor-less kernel

**Date:** 2026-12-02. Static RE of the 6s Plus **iBoot-7459.140.15** (15.8.8 iBEC, `s8000`, load base
`0x870000000`), read-only, no device. Decrypted iBEC from the project's `stock-sshrd-chain` build.

## The question
The A9 boot gate for iOS 17 (`docs/research/ios17/FEASIBILITY.md` §2a): the A9 kernelcache normally carries a
0xC000-byte **KPP monitor** Mach-O as a trailer after the LZSS stream; iBoot loads it into TZ0 and the monitor
launches the kernel. The iOS 17 A10 kernel has **no** such monitor (it uses CTRR). Does booting it on A9 require
patching iBoot to skip the monitor, or does iBoot already handle a monitor-less kernelcache?

## Finding: iBoot has a native no-monitor path — no iBoot patch needed
The monitor dispatcher (function entry ~`0x870037240`) does, in order:
- `bl 0x870037038` — locate/validate the monitor image embedded in the loaded kernelcache. Returns a pointer, or
  **NULL** when there is no monitor (its body dispatches on image-type codes `0x100/0x200/0x300` and panics
  `0x14d`/`0x166` on a malformed one).
- `0x870037288: cbz x0, 0x8700372d0` — **if the locate call returned NULL, branch past *all* monitor setup** to the
  normal kernel-entry path. Only when a monitor is present does it version-check it and call the TZ0 setup
  (`0x8700373e4`), which is the routine that checks the monitor fits TZ0 (`cmp x8,x19; b.hs`, else panics
  `"monitor too large"` @ `0x870037430`) and programs the region.

So **iBoot already boots a kernelcache that has no monitor, directly, with no TZ0 setup.** There is nothing to patch
in iBoot for the no-KPP path.

## What this actually changes
Milestone #1 is therefore **not an iBoot-patching problem** (hard, and what I first assumed) but a **kernel-packaging**
one (bounded, implementable and unit-testable off-device):

- The A9 packager (`src/plusra1n/kernel_image.package_lzss` / `lzss_layout`) *requires* the 0xC000 KPP trailer and
  keeps it byte-for-byte from the A9 IPSW kernel. For iOS 17 we need a **monitor-less complzss IMG4**: `complzss`
  header + LZSS stream of the CTRR-disabled 17 kernel (`kernel_ctrr.apply_ctrr_disable`), **no trailer**. iBoot's
  `0x37038` then returns NULL and boots it.
- Kernel side: the 17 kernel must not itself fault without an active monitor. Its CTRR *use* is already neutralised by
  `kernel_ctrr`; whether any remaining monitor/`gxf` dependency panics is the first thing a boot would show.

## Concrete next implementation step (off-device, testable)
Add a research packaging mode to `kernel_image` that emits a trailer-less `complzss` IMG4 (guarded to A9 research
targets), round-trip-checked: `lzss_layout` of the output must be `header + stream` with no 0xC000 tail, and the
LZSS must decompress back to the input Mach-O. Then the existing kernel-swap boot (`build/boot ios16-sshrd
--kernel-from n66ap-21H461`) can carry the monitor-less 17 kernel for the first hardware boot attempt — which,
unlike a blind attempt, has a defined expectation (iBoot reaches kernel entry; the kernel then either prints or
panics at platform init for lack of the A9 SoC drivers, the §4 work).

## Packaging: compressed vs uncompressed (to settle at the first boot)
iBEC references the Mach-O magic `0xfeedfacf` in several places (`0x8700103c8`, `0x870011688`, `0x8700121cc`),
including inside the monitor-locate path — i.e. it inspects the kernelcache as a Mach-O. It does **not** build the
`complzss` magic (`0x63 0x6f 0x6d 0x70 ...`) from immediates, and the string `complzss` is absent from this image.
That strongly suggests this iBEC will accept a **raw (uncompressed) Mach-O** kernelcache (`rkrn`), which would make the
monitor-less iOS 17 package trivial: wrap `kernel_ctrr.apply_ctrr_disable(17-kernel)` as an IM4P `rkrn` **with no
compression and no 0xC000 trailer** — no LZSS encoder needed. The two viable packagings, in order of preference:
1. **Uncompressed** `rkrn` IM4P of the CTRR-disabled kernel, no trailer (trivial, fully testable off-device for the
   round-trip; iBoot path unconfirmed).
2. If iBoot rejects uncompressed, a **trailer-less `complzss`** (needs an Apple-LZSS encoder, which the repo does not
   yet have — the current A9 path only re-encodes via `img4 -P` bpatch over the *same-size* IPSW stream).
Which one is a single boot experiment; until then do not wire either into the production packager.

## Addresses (iBoot-7459.140.15, base 0x870000000)
| what | VA |
|---|---|
| monitor dispatcher entry | ~`0x870037240` |
| monitor-locate call | `0x870037038` |
| **no-monitor skip** `cbz x0` | `0x870037288` → `0x8700372d0` |
| TZ0/monitor-fits-setup fn | `0x8700373e4` |
| `"monitor too large"` panic | `0x870037430` (string VA `0x870059101`) |

Reproduce: decrypt the 15.8.8 iBEC (kept by `boot-stock-sshrd` in `build/stock-sshrd-chain-*/iBEC.dec`); it is a raw
arm64 image at base `0x870000000`; scan for the string ADR and walk the callers (Xcode's `llvm-objdump` can't do raw
binaries — a tiny in-repo ARM64 decoder was used).

## DEVICE RESULT (2026-12-02) — first hardware boot of the monitor-less iOS 17 kernel
Booted `ios16-sshrd --kernel-from n66ap-21H461` (iOS 17.7.11 kernel, CTRR-disabled + A10-CPU-neutralised, packaged
monitor-less) from DFU, clean path, boot-args `-v panic-wait-forever=1 wdt=-1`. **Result: no console text at all; screen
backlit-blank, phone then in Recovery.** Repeated once, same.

### What the image structures confirmed afterwards (off-device, decisive)
Parsed the complzss payloads of all three kernels:
- Working 16.7.16 kernelcache = complzss stream **+ 49,152-byte trailer** = an ARM64 Mach-O (MH_EXECUTE, 8 LCs): the
  KPP monitor.
- iOS 17 (iPad 6 / A10) kernelcache = complzss stream, **no trailer** (A10 uses CTRR; no software monitor exists).
- The `n66ap-20H392nk` build = the 16.7.16 kernel with that trailer stripped.

### Reinterpretation (corrects this doc's optimism above)
The static "no-monitor skip" (`cbz x0` @ 0x870037288) is consistent with the result but does **not** prove the kernel
ran. Two failure shapes produce the same blank screen, and the device can't yet tell them apart:
1. iBoot took the no-monitor path, reached kernel entry, and the **iOS 17 kernel faulted in early CPU/platform init,
   before it brings up any console** (verbose text and `panic-wait-forever` only help *after* the kernel installs its
   console + panic path; a fault in the first instructions of `start`/`arm_init` shows nothing).
2. iBoot rejected/failed the image before entry.

A kernel-entry fault (shape 1) is the most likely reading: the iOS 17 `start` stub branches immediately into init that,
on A9, hits A10-only CPU/SoC state. The A10-CPU pass neutralises 1,053 sites across __TEXT_EXEC, but a single missed
early `msr`/guarded-mode (`gxf`) access, or a platform register read, faults before console.

### Why a `n66ap-20H392nk` isolation boot is a RED HERRING (do not rely on it)
Stripping the monitor from the **16.x** kernel produces a kernel that needs a monitor it no longer has — the 16.x
kernel is built coupled to KPP (early guarded-mode/monitor calls). It would fault regardless of iBoot. So a nokpp-16.x
failure says nothing about the iOS 17 path. Only the iOS 17 kernel is correctly monitor-free by design.

### The real blocker is now a pre-console early-boot fault, which needs EARLY output to debug
Options, in order of leverage:
1. **Serial console** (hardware): a Lightning->UART cable gives the kernel's earliest prints and the fault address
   directly. The normal way to debug a pre-console bring-up; turns each boot into real data. Needs hardware.
2. **Framebuffer early-logging**: patch `start` to write a progress marker to the boot framebuffer iBoot already set
   up, before the kernel's own console. Bounded kernel patch; turns "blank" into "reached marker N".
3. **Audit/expand the early path blind**: disassemble iOS 17 `start`->`arm_init` prologue, enumerate every
   system-register / guarded-mode access before console, extend the A10-CPU pass to cover them, retest. Slow (one DFU
   boot per iteration) but needs no hardware.

Entry point (iOS 17.7.11 kernel): PC `0xfffffff0071d04e8`, first 64 insns = a branch into init, no sysreg access at the
stub. The early faulting code is past that branch.

## MILESTONE (2026-12-02, hardware): the iOS 17 kernel reaches entry on the 6s Plus
Corrections to the two sections above, from three more boots with the framebuffer entry marker (`kernel_fbmark`):
- **No trailer** and a **zero-block trailer**: iBEC drops straight back to Recovery; its console prints the loader's
  shared reject exit (`…:339`), the marker never paints. iBEC needs a **Mach-O after the LZSS stream**; the
  "no-monitor skip" described above is not reachable with a monitor-less kernelcache. (The stripped 16.7.16 kernel was
  refused at the same check, so the "red herring" note above is also wrong: it was the same loader rejection.)
- **`--trailer monitor16`** (the phone's own 16.7.16 KPP monitor, sha256 `c463fae0…`, appended after the iOS 17 LZSS
  stream): iBEC prints the normal boot sequence (`571, 613, 586, 589, 1397`, identical to a working 16.7.16 boot),
  releases USB, and **the white entry bar appears**: the iOS 17.7.11 kernel's first instruction runs on the A9.
  No verbose text follows, so execution stops (fault or hang) between entry and console bring-up.

Build: `ios17-kernel --fb-marker --trailer monitor16`, then the kernel-swap SSHRD as before.
Next: move the marker deeper (start path, before and after the MMU switch) to bracket where it stops.

## Progress and corrections (2026-12-02, hardware + adversarially verified static review)
Fixed on the way through start_first_cpu (each confirmed by a marker before/after it):
- `__LAST` pinst trampolines check their stub words: the two NOP-ed CTRR bound writes needed the checks updated
  (`pinst_expect`); the A10 boot-CPU errata (HID0/1/3) is replaced by the A9 block from 16.7.16 (`kernel_a9errata`);
  `msr CPACR_EL1` is skipped (the A9 KPP monitor traps it; FP still works -- probed after the first `ldr d0`).
Reached: entry, MMU on, arm_init, the first PE_init_platform(FALSE), ml_parse_cpu_topology, arm_vm_init up to its
TTBR0 switch.

Corrections to readings made during the ladder runs:
- Every marker placed after arm_vm_init+0x214 was itself fatal: arm_vm_init zeroes the bootstrap root/L2 tables the
  markers borrow to reach the screen, so the first pixel store faults after the next TLB flush. The "stops" after
  arm_vm_init (serial setup, PE_init_platform, the boot-CPU assertion) were marker faults, not kernel failures, and
  the "kernel zeroes screen rows" reading was bands that never painted. Ladders now stop before +0x214 (enforced by a
  test via the profile's `last_safe_va`).
- The band in 0xfffffff00788021c is reached only from the FIRST PE_init_platform call (arm_init+0x334, before
  arm_vm_init), never from the second one (+0x74c). The boot-CPU flag at 0xfffffff0071341ac stays 1 on this tree
  (default cpumask -1, no cpus=/cpumask=); the temporary bypass of its two clears was reverted.
- Real mismatch fixed: arm_vm_init read boot_args->memSizeActual at +0x478 (iOS 17 layout, 1024-byte CommandLine);
  iBoot-7459 writes the 608-byte layout, so it is at +0x2d8 (`a9-errata.json` `patch`, kind `load_offset`).
- /chosen dram-base/dram-size (read by arm_init+0x7e0, mandatory): iBoot-7459 adds both at boot; no patch needed.
Next unknown: everything after arm_vm_init's TTBR0 switch. A marker that survives it has to re-create its own
mapping (or use ml_io_map once the kernel can), not borrow the bootstrap tables.

## Root cause found (2026-12-02): zeroed APRR reads made the first read-only page panic
Paint-only markers and a stripe code (entry func/arg bits) showed: vm_mem_bootstrap runs through kmem/KMEM/vm_fault;
in startup(7) the ZALLOC entry kauth_cred_init (0xfffffff0078b2c18) starts and never returns; inside it the first
zalloc_ro (read-only zone 4) never returns. Adversarially verified static analysis: zalloc_ro -> zone_expand ->
kernel_memory_populate(VM_PROT_READ) -> pmap_enter -> pmap_page_protect, whose xPRR check XORs APRR_EL0/EL1
(S3_4_C15_C2_0/1 -- these are APRR, not CTRR bounds as the ctrr profile first said) with their boot values. The
kernel_ctrr pass made those reads 0, so every read-only kernel PTE looked xPRR-remapped -> "modifying an xPRR
mapping" panic, invisible with no console. The A9 16.7.16 kernel has no APRR code. Fix (a9-errata.json
`aprr_result`): the ORR combining the two checks becomes MOVZ #0 (nothing xPRR-protected, the A9 behaviour) at all
five check sites. Also `pan_read_one`: the kernel's only two PAN reads (zeroed by kernel_a10cpu) feed "context
switch / stack handoff with PAN disabled" panics; they read 1. Audit of every other zeroed register read: the rest are
overwritten, unused, architecturally 0 (ID_AA64*), PMC8/9 overflow tests, or in the A10-only Hurricane error handler.

## machine_init: the A10 AMCC/KTRR lock-regs panic (2026-12-02/03)
Stripe code 0xF10003: kernel_bootstrap passes mapping_free_prime and stops in machine_init; the phone then reset
in ~5 s. Adversarially verified: machine_init tail-calls rorgn_stash_range (amcc_rorgn_ppl_amcc.c), whose lock-regs
parser needs /chosen/lock-regs/amcc; the A9 tree's lock-regs node is empty, so it panics ("lock-regs:
/chosen/lock-regs/%s not found", string 0xfffffff00704e709). rorgn_lockdown (machine_lockdown) calls the same parser.
The A9 has no AMCC/KTRR region lock (the 16.7.16 kernel has no such code): a9-errata `ret_function` skips both, and
`nop_selfloop` removes the low reset vector's waits for the never-set region bounds.
For unattended boots: `io_panic` hooks panic_trap_to_debugger, paints the panic format string and caller (unslid,
white/BLUE stripe codes) and holds in `b .`; the kernel-swap bundle's iBEC (ibec-patches.json, research only) no longer
arms the ~30 s SoC watchdog, and boots with `cpus=1 wfi=0` (cpu1 start/core wake need the EL3 monitor this kernel never
initialises). Known next blocker, deliberately not patched unattended: AppleT8010IO wants a 4th arm-io reg range (GPIO,
0x20f100000/0x4000 -- the A9's GPIO is at the same address) and would configure pins with the A10 pin map.

### Overnight result (2026-12-03)
With the lock-regs fix the kernel ran past machine_init and stopped in a CPU-exception panic; the hold kept the screen
(no reset for 20+ min). Photo decode (glare widens white stripes by ~0.2 stripe per edge; fit run widths with that
correction): format 0xfffffff00704f3e1 = "%s at pc 0x%016llx, lr 0x%016llx (saved state: ...)" (the kernel exception
panic), caller 0xfffffff0078b29a8 = the `bl` right after loading that string. The panic screen now shows four codes
with a black gap after each stripe: format, caller, the message (first vararg) and the faulting pc (second vararg).
Four-code screen (2026-12-03 morning): A/B as overnight, C = 0xfffffff00704fcd4 "Kernel data abort." -- a data abort
in kernel mode. The pc code's low 15 bits read cleanly (…7f26) but its top bits sit under glare, so the panic screen
now paints only the faulting pc and lr, 24 stripes each, with half of every stripe black.
pc/lr screen (2026-12-03, 57 of 58 photo columns agree): pc 0xfffffff005b5f930, lr 0xfffffff005b5b9e0, both in
com.apple.security.AppleImage4's __TEXT_EXEC (matches the last console lines: "magazine[...]: failed to read nonce
slot data: 2", "root power domain not yet available: 19"). The faulting `ldr x0, [x9]` is a bounds-checked slot lookup
(x9 = x0 + 0x40 + 8 * index) on its first argument, which the caller passes through from its own third argument:
that object pointer is bad (most likely NULL). Before it, the progress codes showed the boot running the sysctl
startup entries; the kernel itself is past machine_init.

### Why AppleImage4 faults (off-phone analysis, 2026-12-03)
The console tail and the decoded fault agree. AppleImage4 reaches IOKit init and tries to set up its nonce "magazines"
(pdmg, cptx, dvdl, c1bt, c1ab, c1gn, c1sm, c1ep): each logs "failed to read nonce slot data: 2" (ENOENT), then
"root power domain not yet available: 19" (printed from 0xfffffff005b5411c). Shortly after, the data abort: the
crashing leaf (0xfffffff005b5f904) reads entry[idx] from a fixed property table at obj+0x40..obj+0x138 (31 slots);
obj is the context passed down as the caller's 3rd argument and is NULL/near-NULL, so obj+0x40+8*idx faults.
Interpretation: AppleImage4's nonce/power setup depends on platform services the A9 boot does not yet bring up
(PMGR root power domain; nonce storage behind nvram/SIO). With the power domain absent it proceeds with a
half-built environment object and then dereferences it. This is downstream of the deferred platform-driver work
(AppleT8010IO arm-io ranges, PMGR), not a kernel-core A10/A9 difference. Band-aiding the NULL in AppleImage4 would
only move the fault; the real next step is A9 platform/power support. That step modifies the device tree to describe
A9 hardware and must be done with the user present (it drives real power/GPIO blocks), so it is not applied unattended.
After the AppleImage4 SHA-1 chip fix (524cf17) the boot runs far into IOKit (AMFI, AppleARMBacklight, AppleSEPKeyStore,
AppleCredentialManager/ACM, AppleLockdownMode: last line "LDMShouldEnforceParity] restoreOS check passed") and then
panics. A straight photo read the pc/lr screen 33/35 columns (0x6ea03a / 0x93bf7c), but neither value is a faulting
load or a return address, so it is not a CPU-exception panic. io_panic is now adaptive: BLUE zeros = exception panic
(pc, lr), GREEN zeros = any other panic (format string, caller); the exception format address is a profile field.

## Panic text screen (2026-12-03, off-phone; not yet booted)
The yellow exit-reason screen gives only namespace/subcode; the kernel's own panic path prints the description but
blanks the screen ~2 s later. io_panic now draws the whole formatted panic message itself and holds, whenever the
video console is up (`kernel_panic_text`, `resources/kernel/panic_text17.c/.s`); before that it paints the stripes.
- Console record: video_console.c `vinfo` (struct vc_info) = 0xfffffff0079203b8 (__DATA). Found from PE_init_platform
  (0xfffffff007881440, the only user of "BBBBBBBBGGGGGGGGRRRRRRRR"): PE_state = 0xfffffff0071a2fb0, video at +8.
  PE_initialize_console (cmp against &PE_state.video, then calls 0xfffffff007318e18) and the PE_init_iokit tail call
  name initialize_screen = 0xfffffff007318e18. It sets x24 = &vinfo, maps the screen with
  ml_io_map(phys page, size, 7, 3, 1), and under its lock stores height @0, width @4, depth @8, rowbytes @0xc,
  baseaddr @0x10 (= mapping + v_offset), physaddr @0x40; it then derives rows/columns/rowscanbytes @0x48/0x4c/0x50.
  Same layout as public XNU and as the iOS 16 overlay's `struct video`. v_depth is PE_state's (boot depth & 0xff).
- Dispatcher (14 words before the unchanged stripe stub): DAIF masked, x0-x7/x30 saved, `bl` renderer with the panic's
  own x0 (format), x1 (va_list *), x2 (reason), x6 (caller); restore; fall into the stripes if it returns.
- Renderer: own formatter (%% %c %s %d %i %u %o %x %X %p, flags, width/precision incl. `*`, h/hh/l/ll/q/z/j/t),
  8-byte va_list slots read only through kernel pointers, %s only from kernel addresses and at most 1024 bytes
  (precision honoured, so %.800s gives 800), at most 32 slots, 2048 format bytes, 8192 output characters. Screen
  cleared to black, white 5x8 font, scale = width/270 (1080 px: 24x40 px cells, 44 x 47 characters). Header: format
  and caller unslid, slide, reason; pc/lr unslid for the exception-panic format. Returns (stripes) if vinfo base is 0,
  the depth is not 32/30, the geometry is out of range, or the panic is an exception whose pc lies in the renderer.
- Placement: page-aligned (its C code uses ADRP) in a __TEXT_EXEC zero run clear of the ladder cave:
  0xfffffff0078b6000..0xfffffff0078b7249 in the current build. Blob pinned by sha256; tests rebuild it from source.
