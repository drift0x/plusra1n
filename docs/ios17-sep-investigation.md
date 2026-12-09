# iOS 17 storage boot: what happens to the SEP (read-only investigation, 2026-12-09)

EXPERIMENTAL. Static analysis of the boot 44/46 logs, the shipped sep.img4, the iOS 17 kernel and the project docs; nothing was run on the phone. Confidence: medium: the conclusion that the SEP is never started is well supported, and all three skeptics confirmed it. The feasibility of a working SEP under iOS 17 is low-to-medium confidence, because it has never been tested.

## Answer

The Secure Enclave (the phone's separate security chip, called SEP) is not broken. The iOS 17 boot never starts it. The Mac sends Apple's signed SEP firmware to the bootloader, but the iOS 17 kernel does not run that copy, and the user-space step that normally loads it is replaced by a do-nothing program (boot17.py:52). So the SEP never gets far enough to answer anything. The project chose this "SEP-less first" route on 2026-12-06, after the only iOS 17 SEP test stopped before it tried a load: its RAM copy of xART (the SEP's storage area on disk) would only mount read-only. Getting the SEP working is possibly feasible but not clearly easier. Three problems have to be solved: making that storage area writable, putting a load step back into the boot, and finding out whether the iOS 15.8.8 SEP software (the only signed version for this phone) can work with the iOS 17 kernel. That last question has never been tested. Even on iOS 16 this same SEP rejects the exact command SpringBoard waits on (command 36), so a working SEP might only turn the endless hang into a quick error. A newer boot (46-autoboot5) changes the picture. It hid the SEP from MobileGestalt (the system's device-info service), and SpringBoard then chose a non-SEP login model, yet it still hung on the same command-36 wait. So hiding the SEP does not fix the hang. Whatever comes next, the hang needs its own fix, and the first step is to find which caller sends command 36. The cheapest next step happens entirely on the Mac: decode the stack snapshot from boot 46 (a record of what each thread was running) to find that caller. If you later want to test the SEP itself, a RAM-only "handshake" boot is safe for the phone's storage, but it needs your approval for a kernel rebuild and must be watched in person.

## What happens to the SEP

The SEP firmware reaches iBoot, but the SEP is never started. It never gets as far as a handshake. This holds for boot 44 and for the newer boot 46 (~/f2log/46-autoboot5, NOSEP-1 device tree).

1. **Sent to iBoot.** The Mac sends sep.img4 and then the rsepfirmware command (~/f2log/44-boot-ios17.log:35,37). No reply from iBoot was captured. The image is Apple's signed 15.8.8 (19H422) N66 sepOS, but its ticket comes from a wiped install (IM4M a93efa0b, Preboot D21E5FAD; receipt.json:7). iBEC does place SEPFW in the memory map (docs/sep-research.md:22).

2. **The kernel does not boot that copy.** AppleSEPManager::start builds a firmware object from iBoot's copy only if the property 'sepfw-loaded' exists (kernel.raw 0xfffffff00645c47c..49c, then bl 0x644c568 / str [x19,#0xd0]). That property was not set in the working iOS 16.1 boot, which used the same iBEC: ioreg-full.txt:3250 shows "rsepfirmware" = <00000000>, and there are 0 'sepfw' lines. It was not checked on boot 44 or 46, because no ioreg exists from those boots. docs/sep-research.md:22-23 says the same: rsepfirmware gives sep-booted = No, and user space loads a second copy.

3. **The driver comes up, then stops.** AppleSEPManager runs start through 'registered' and logs 'power state 0 -> 2' (ul.jsonl line 273, 17:56:45.658Z, early-kernel clock). That is its last line for the whole boot. Boot 46 shows the same single power-on line (line 335).
   - The power-on path calls _bootSEP only if a firmware object exists (ldr x9,[x19,#0xd0] / cbnz), or under one other state condition (w8==2, said to be hibernate resume, not verified) (0x645f590..5b0).
   - The log has 0 hits for 'SEP accepted Tz0', 'SEP booting', 'SEP/OS is alive', 'SEP ROM timeout', 'SEP bootstrap failed', 'AppleSEP:WARNING', 'seputil', 'gigalocker' or 'xART'. Boot 46 also has 0 'SEP booting' lines.
   - Caveat: ul.jsonl has 5 log-loss records (lines 444, 1367, 5127, 5431, 5709).

4. **Nothing in user space loads it either.** The stock data-protection boot task (com.apple.seputil) is replaced by plusra1n-noop (boot17.py:14-15, 52).
   - launchd logs 'Doing boot task' for data-protection at 17:56:07.865Z (ul.jsonl:2271).
   - An AMFI line names pid 8 = /usr/local/bin/plusra1n-noop (ul.jsonl:1188).
   - Linking that task to pid 8 is an inference based on a time-base correction; boot17.py:52 supports it independently.
   - No seputil process appears.

5. **Result for the clients.**
   - **AppleSEPKeyStore** fails at once with 0xE00002D8: 1,879 'SEP is not booted' lines in boot 44 and 2,256 in boot 46. That line is forced by the boot argument aks-endpoint=0 (ul.jsonl:2265; parse at 0x65f9114..9138; is_sep_booted at 0x6603474..34d8; 21-aks-10-SUMMARY.md:9 'fast path is taken'). So it is a setting, not a probe of the SEP. Points 2 to 4 are what show the SEP is unstarted.
   - **AppleCredentialManager (ACM)** waits with no time limit (UINT64_MAX) first for AppleSEPManager, then for 'sep-endpoint,scrd' (0x68eae5c..eaea0). That endpoint only appears after a running sepOS announces it.
   - **Stuck threads.** These all log 'waiting cmd=' and then nothing more:
     - AMFI thread 145 (cmd=25)
     - ACMTRM thread 425 (cmd=25)
     - SpringBoard thread 758 (cmd=36, 18:00:33.960Z, boot 44)
     - SpringBoard thread 778 (cmd=36, 18:42:35.534Z, boot 46)
   - 'Stuck' rests on no later log lines from those threads. That 758 and 778 are SpringBoard's main thread is inferred (first and busiest thread), not proven.

6. **Hiding the SEP does not remove the hang.** In boot 46 the device tree had NOSEP-1_hide_sep_from_mobilegestalt (46-boot-ios17.log:29). SpringBoard chose 'SBFUserAuthenticationModelJournaledDefaults' (ul.jsonl:70202, 18:42:28.43Z), yet it still hung on cmd=36. In both boots the call follows a PassKit/passd step ('com.apple.passd.library' connection, then 'AppleCredentialManagerUserClient: start'). The exact caller is unknown; 46-autoboot5/stackshot.log has not been decoded.

## Feasibility of a working SEP

**Possibly feasible, low-to-medium confidence. Not clearly easier than staying SEP-less, but staying SEP-less is also harder than it looked**, because hiding the SEP did not fix the hang (boot 46).

**For:**
- One Apple-signed sepOS exists for this phone: 15.8.8 (19H422) N66. There is also a copy with the current ticket: ~/Plusra1n/work/targets/n66ap-20H392/devices/0x28ccd1e6e9c/stock/sep-firmware.img4, sha256 354e1723, IM4M 5fb7a062. It was captured on 2026-12-06 and not re-read since iOS 17 was installed.
- That sepOS ran under the iOS 16.1 kernel ('SEP accepted Tz0' ... 'SEP/OS is alive' ... 'negotiated:v2', h8-161-msgbuf...txt:71-159). Under iOS 16.7.16 'SEP, Data Protection, keybag, and passcode work' (STATUS.md:22).
- On iOS 17, AppleSEPManager attaches and registers on this phone's node (seen in the log).
- The iOS 17 seputil `--load` does not require a gigalocker: gigalocker init runs only for the init_data_protection name or the --gigalocker-init flag (seputil disassembly 0x100005434..48, 0x10000657c).

**Against:**
- The 15.8.8 sepOS has never been loaded under the iOS 17 kernel. These iOS 17 steps are untested: new epoch, bncn, TMM, AKS DER (SEP_TEST_PLAN.md:331-332).
- **Writable xART is blocked on both routes.**
  - On the storage boot, the e3 kernel's H6 hold makes APFS read-only. A storage-boot SEP needs rung S4 (drop H6) and rung F1 (H3 -> H9 Effaceable write filter) (INSTALL_PLAN.md:183,185; STORAGE_HOLD.md:185).
  - On the RAM route, the xART image mounts read-only only. The cause is unknown.
- **There is no Data volume or keybag in e3** (boot17.py:51, 438). Every boot where the SEP worked had both. How ACM, AKS and SpringBoard behave with a live SEP but no system keybag is unknown.
- **ACM drift on iOS 16 with this same sepOS.** 'SEP command 36 returns acmErr=-3' and ACMContextCreate returns 0xe00002c9 (KNOWN_ISSUES.md:50-51). A live SEP would publish scrd and end the endless wait, but it may only turn it into an error on the PassKit/passd path. How that caller handles the error on iOS 17 is unknown. The kernel has an ACM SEP-command timeout string, but the timeout values and return codes were not verified.

**Not established:**
- The order 'SEP/OS is alive -> MANIFEST' is shown only for the iOS 16.1 and 15.8.8 kernels. For iOS 17 only the strings were found.
- 'The kernel checks only size and layout' is not established; the investigator only found no other check.
- That AppleA7IOPV2 matches on 'iop,s8000' and that the AKS v1 fallback is a soft fallback were not re-verified beyond the strings.

## Blockers

- **No loader on the storage boot.** data-protection and keybag are plusra1n-noop (boot17.py:51-52), and the kernel does not boot iBoot's rsepfirmware copy without 'sepfw-loaded' (0x645c47c..49c; not set in the 16.1 ioreg, not checked on 44/46). A `seputil --gigalocker-init` + `--load` step would have to be restored.
- **Writable APFS xART on the storage boot needs two hold releases:** S4 (drop H6, INSTALL_PLAN.md:183) and F1 (H3 -> H9 Effaceable write filter, INSTALL_PLAN.md:185; STORAGE_HOLD.md:185). Without writable xART, gl_open fails (SEP_TEST_PLAN.md:32-38), MANIFEST fails and AppleSEPManager panics (sep-research.md:190-195). This order is verified on 16.1, not on 17.
- **The RAM-only xART route is blocked:** mount_apfs read-write gives 'Permission denied' (REHOST.md:2522-2526). Cause unknown. The err-30 line (B-dmesg-final.txt:57) was a sync of a read-only mount during umount, so it does not distinguish lead (a) from lead (b) (REHOST.md:2553-2557).
- **There is no Data volume or system keybag in e3** (boot17.py:51, 438). Every boot where the SEP worked had both. Behaviour with a live SEP but no keybag is unknown.
- **Compatibility of the 15.8.8 sepOS with the iOS 17.7.11 iPad kernel has never been tested** (ios17-tests/sep is empty; T2 stopped before --load). The new epoch, bncn, TMM and AKS DER steps are unknown (SEP_TEST_PLAN.md:331-332).
- **ACM protocol drift.** On iOS 16 the same SEP answers cmd 36 with acmErr=-3 and 0xe00002c9 (KNOWN_ISSUES.md:50-51). The iOS 17 cmd=36 caller (after a PassKit/passd step) may get a fast error instead of working authentication.
- **The hang is independent of the SEP auth model.** With NOSEP-1 (46-autoboot5), SpringBoard used JournaledDefaults and still hung on cmd=36. Staying SEP-less therefore also needs a separate fix. The caller is unknown until stackshot.log is decoded.
- **Anti-replay risk to the iOS 16 install.** Any iOS 17 SEP run that writes the on-storage xART could leave the iOS 16 SEP's state out of step. This is 'Not provable off-phone' (SEP_TEST_PLAN.md:83) and needs the owner's typed approval.
- **Stale personalisation in the iOS 17 bundle:** sep.img4 and the tickets are IM4M a93efa0b / Preboot D21E5FAD, from a wiped install. launchd looks in the D21E5FAD folder (ul.jsonl:2275). Any load must use the current copy (354e1723 / 5fb7a062). Whether a stock task would use the stale folder is inferred, not traced.
- **The e3 NVRAM holds (H5a-c) carry some residual risk.** The iOS 17 _ensure_nvram_writable() waits for IONVRAM with no timeout and is not expected to run on this non-ART platform (SEP_TEST_PLAN.md:71-73). This is unverified on e3. The IODTNVRAM wait in AppleSEPManager is probably harmless, because IODTNVRAM registered in iOS 17 H5a-era ioregs (2026-12-05-display-b8/ioreg.txt:40).
- **Out of scope:** whether the SEP boot ROM accepts a given ticket, and anything about modifying or bypassing SEP firmware or the ROM.

## Next experiment

**Step 0 (Mac only, read-only, no approval needed):** decode ~/f2log/46-autoboot5/stackshot.log to find the user-space caller that sends ACM cmd=36 after the PassKit/passd step. That decides whether the hang can be fixed without a SEP at all. In parallel, finish the off-phone study of why the RAM xART image refuses a read-write mount. Drop the err-30 lead.

The earlier proposed Mac gate (does `seputil --load` refuse without a gigalocker) is already answered: it does not refuse. Drop that gate.

**Step 1 (only with the owner's go, one RAM-only DFU boot): a T2 'handshake-only' run.**

Preparation:
- Rebuild the E1 link kernel (`ios17-kernel ... --pcie e1`) and check raw 70dde81a. Then rebuild the kernel-swap bundle (`build ios16-sshrd --kernel-from n66ap-21H461 --replace`). Both are owner-approved builds and need the admin password. Each bundle is about 262 MB. Afterwards the storage boot rebuilds e3 by itself (boot17.py:293-298, 317-321).
- Keep the E1 bundle's own boot arguments: 'rd=md0 debug=0x2014e cs_enforcement_disable=1 panic-wait-forever=1 -v keepsyms=1 panic=0 wdt=-1'. Do NOT use the iOS 16 H7 panic-reboot arguments: under those the phone rebooted itself into Recovery (PORTING_NOTES.md:1856-1858).
- The existing engine cannot run this variant. It requires xart-ram.dmg, runs --gigalocker-init and has no live dmesg stream (ios17_tests.py:543-552). Add a small, reviewed handshake-only mode with the plan's abort rules and its never-run list (SEP_TEST_PLAN.md:295-299), rather than typing commands by hand.

Run:
1. Do the B0 checks exactly as the engine does (ios17_tests.py:515-526): iOS 17, no storage, sep-booted No, kernel hash.
2. Start the dmesg stream on the Mac BEFORE the load.
3. Push the current Preboot SEP image (354e1723) to /mnt9.
4. Run `seputil --load` only: no --gigalocker-init, no xART image.
5. Photograph the panic screen. That photo is the main result.
6. Stay with the phone. The battery helper is killed in this bundle and wdt=-1 is set, so a hung phone will not reset by itself. Force-reset within about 60 s of losing USB or SSH, and use touch checks for heat (SEP_TEST_PLAN.md:293).

Expected signal:
- **Go:** 'SEP accepted Tz0', 'SEP booting', 'SEP accepted IMG4', 'SEP/OS is alive' (on 16.1 these all came within about 1.5 s). Then probably an error or panic at MANIFEST, not the 'Failed to initialize Gigalocker' panic. This tests the boot path, including BootTmmManifest. It does NOT test the xART epoch/bncn steps, AKS or ACM.
- **No-go:** only 'AppleSEP:WARNING: SEP ROM timeout', a 'SEP Boot Failure: ...' or 'SEP/OS failed to boot at stage N' panic text, or 'SEP bootstrap failed'.
- A dmesg stream that just goes silent is NOT a no-go. Also watch for 'Waiting for IODTNVRAM' without a matching 'Got' line.

Storage: E1 has no NVMe, /dev/disk or Effaceable (REHOST.md:2518-2527), and IONVRAM is never published on E1 (SEP_TEST_PLAN.md:72). This is an observation, not a proof that the SEP keeps no state (SEP_TEST_PLAN.md:83). Whether iBEC writes anything to NVRAM on the next boot after a panic is unchecked.

The safer and more informative option: if a fix for the RAM read-write mount turns up first, use the same boot for a full T2 run (gigalocker-init + load). Fall back to handshake-only if it does not.

## Corrections applied by reviewers

- INSTALL_PLAN.md:16 quote corrected. The exact phrase 'without the Secure Enclave first' is from PORTING_NOTES.md:2732; INSTALL_PLAN.md:16-17 reads 'installed and booted without the / Secure Enclave'.
- The _ensure_nvram_writable cite moved from SEP_TEST_PLAN.md:95-97 to :71-73.
- The gap-survey cite moved from SEP_TEST_PLAN.md:330-331 to :331-332.
- The _bootSEP gate now includes the second branch (w8==2, said to be hibernate resume, unverified).
- 'iBoot never sets sepfw-loaded on this phone' is downgraded to 'not set in the iOS 16.1 boot (same iBEC); not checked on 44/46'. Added that iBEC does place SEPFW in the memory map, so what blocks the copy is the kernel's check.
- H6 release relabelled as rung S4 (INSTALL_PLAN.md:183). F1 also needs H3 -> H9 (STORAGE_HOLD.md:185); that was added as a blocker instead of an 'unknown side effect'.
- Dropped 'err 30 favours lead (a)'. That line was a sync of a read-only mount during umount, so it fits either lead.
- The data-protection task to pid 8 link is marked as inference, supported independently by boot17.py:52.
- Removed the unsupported 'HasSEP true -> SEP auth model -> hang' chain. Boot 46 (NOSEP-1, JournaledDefaults model) shows the same cmd=36 hang after a PassKit/passd step. I re-checked ul.jsonl:70202 and :72945 myself.
- Added that 44-autoboot4 is not the newest boot: 46-autoboot5 has the same SEP state, with 2,256 'SEP is not booted' lines and one power-on line.
- 'SpringBoard main thread' is marked as inferred.
- 'The iOS 17 kernel sends MANIFEST right after alive' is downgraded to 'shown only on the 16.1 and 15.8.8 kernels'.
- 'The kernel checks only size/layout' changed to 'no other check found'.
- The ACM 5000/10000 ms timeout and the 0xE00002C9 return are marked unverified.
- AppleA7IOPV2/iop,s8000 matching and the AKS v1 fallback are marked unverified beyond the strings.
- The E1 NVRAM claim is re-cited to SEP_TEST_PLAN.md:72. 'iBoot +1 NVRAM generation regardless' is dropped as unverified.
- Removed the seputil gate: the 17.7.11 seputil --load does not require a gigalocker.
- Boot-argument guidance changed: keep the E1 bundle's panic-wait-forever=1 arguments, never the H7 panic-reboot ones.
- Experiment cost corrected: it needs owner-approved E1 and swap-bundle rebuilds, plus new reviewed handshake-only code, because the engine cannot run this variant.
- Expected signal corrected: the panic photo is primary, and silence alone is not a no-go. Predicted failure is at MANIFEST, not the gigalocker panic. xART epoch/bncn are not tested; BootTmmManifest is.
- Added that the run must be attended (force reset within about 60 s, touch heat checks) and that the B0 checks must be kept.
- Added a Data/keybag-absent blocker and the 5 log-loss records in ul.jsonl.
- Feasibility comparison updated: SEP-less also needs a separate fix for the cmd=36 wait. Added the Mac-only stackshot decode as step 0.
