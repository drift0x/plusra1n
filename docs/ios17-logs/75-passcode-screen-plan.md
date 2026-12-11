# Plan 75: the "requires your passcode after restarting" screen (iOS 17 EXPERIMENTAL)

Date: 2026-12-10. Read-only investigation (13 agents, no phone, no SEP work), key claims adversarially verified. The next
goal after touch (69) and the CPU pin (72): get past the lock screen toward the home screen. Marks PROVEN / SUPPORTED /
GUESS. Nothing here is installed or patched.

## Why the phone shows "requires your passcode after restarting"

- **The subtitle is the generic Before-First-Unlock (BFU) string** (PROVEN): loctable key `PASSCODE_AFTER_REBOOT` =
  `"%@ requires your passcode\nafter restarting"` in SpringBoardUIServices.loctable. It is the "a passcode is set and
  the device has not been unlocked since boot" case, distinct from the Face-ID-reboot wording.
- **The whole AKS keystore fails** (PROVEN): with `aks-endpoint=0`, AppleSEPKeyStore fails at its `is_sep_booted` fast
  path; every request that reaches the SEP returns `0xe00002d8`. On each Home press SpringBoard (pid 48) issues AKS
  selectors 17, 7, 17, 17 (also 31/32/35/135 at startup), all failing. lsd leans on sel 7; UserEventAgent sel 35;
  mobileactivationd sel 43.
- **The patch we already ship does nothing here** (PROVEN, correction): `kernel_lockstate_17.py` forces the ACM
  `_currentDeviceStateFromKeybag` to Unlocked at two sites, but both stores sit *after* a `cbnz` on the keybag call's
  return, and that call always returns `0xe00002d8`, so the forced store is skipped — ACM still logs
  `deviceLockState=LOCKED(1)`. It is also on the wrong path: SpringBoard reads lock state via **MobileKeyBag (MKB)**,
  not ACM. (containermanagerd also reads lock state via MKB.)
- **The exact link from the AKS failure to this subtitle is a GUESS.** No iOS 17 log anywhere records a MobileKeyBag
  return value, and MKB's error path has not been disassembled. The hypothesis — MKB maps `e00002d8` to
  locked + passcode-set + not-unlocked-since-boot, and CoverSheet picks PASSCODE_AFTER_REBOOT from that — fits every
  observation but is unverified.

**When "Hello" instead** (SUPPORTED): boot 60 showed both. Hello is the Setup "press Home to open" cover; a Home press
there appears to run the same failing AKS check and drop to Enter Passcode. Why Hello shows at all, given RAM `/var`
has no purplebuddy SetupDone, is open.

## What is likely past the lock screen (this boot)

Most likely the **home screen**, not Setup or activation (SUPPORTED, boot-60 owner check: Home from Hello went to the
passcode page, not setup; no activation-state line in any kernel log). Caveats, each a real gate:
- **Touch** on that screen is unsolved and separate (boots 69/72 work); the BFU screen has no keypad and there is no
  passcode to type.
- **SpringBoard startup, not a keystore deadlock** (PROVEN): in all spindumps SpringBoard's FrontBoard init waits on
  lsd, which waits on a *busy* (runnable, not stuck) containermanagerd — slow, not hung.
- **Class-key risk** (UNVERIFIED): whether reporting unlocked + no-passcode without real data-protection class keys
  breaks SpringBoard/securityd on this RAM-`/var`, no-Data boot. Probably fine for reaching SpringBoard; not proven.

## Options to make iOS treat this no-passcode phone as having no passcode

Both rest on the same unverified premise (MKB-reported lock state drives the BFU subtitle).

- **Option A — kernel, RAM-only, no disk write (chosen).** Make the AppleKeyStore keybag device-lock-state /
  passcode-set query that MKB reads report "unlocked since boot, no passcode" instead of propagating `e00002d8`, for
  the lock-state/config selectors only. All crypto/key operations stay failing; no SEP, no activation. Undo is just
  rebuilding without the patch. Hard part: AppleSEPKeyStore is stripped and `e00002d8` is generic across ~355 sites,
  so pinning the exact selector-dispatch site is real new work.
- **Option B — userland, disk1s8 write (not chosen).** Patch MKB inside the signed, trustcached shared cache. More
  invasive, fights AMFI/trustcache, and leaves every other AKS consumer broken.

**The decisive check, read-only and Mac-only:** does MobileKeyBag return the AKS error verbatim (A can work) or map it
in userland (only B could)? Resolve by disassembling MKB's lock-state error path from the shared cache. This ranks
above committing to either patch.

## Prior work in the repo (reusable)

- `kernel_lockstate_17.py` (ACM): no runtime effect here; reusable only as the find-sites/verify-then-patch scaffold
  for A, not as a partial fix. It is what made the lock screen appear at all.
- `kernel_acmnowait_17.py` / `kernel_ios17.py`: ACM-only, not on the MKB/AKS path.
- `kernel_aksprobe_17.py` v1/v2/v3 + `ios17-aksprobe*.txt`: v1 found AppleSEPKeyStore stripped and `e00002d8` generic
  in ~355 places; v2/v3 pivoted to APFS class keys. REUSABLE as the starting map for locating the AKS lock-state site,
  but never pinned the selector dispatch. No AKS lock-state answer-shim was ever built or rejected — Option A is new
  work, not a retry.

## Open questions

- CENTRAL: does MKB return `e00002d8` verbatim or map it, and is MKB-reported lock state what drives the BFU subtitle?
- The precise AKS kernel site that reports keybag device-lock-state / passcode-set to userland (A's target).
- Selector meanings (7, 17, …) are a GUESS inferred from callers, not read from the dyld cache.
- Does reporting unlocked + no-passcode without real class keys break SpringBoard/securityd on this boot?
- Why Hello shows on some boots when RAM `/var` has no SetupDone, yet dismissing leads to home not Setup.

## Status

A read-only "locate" analysis for Option A (disassemble MKB's error path + locate the kernel AKS lock-state site) was
started and then stopped before it reported. The dyld shared cache was extracted to scratch for it. No patch written,
nothing on the phone. Next read-only step when resumed: the VERBATIM-vs-MAPPED verdict on MobileKeyBag, which decides
whether A can work.
