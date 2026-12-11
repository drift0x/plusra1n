# Plan 73: hold back bluetoothd, cryptexd and DumpPanic on the storage boot (iOS 17 EXPERIMENTAL)

Date: 2026-12-10. Follows 72-cpu912-boot.md (912 MHz, "way smoother", hitches up to about 1 s remain). Read-only review
workflow (the jobs, their clients, their cost in boots 71-72), key claims checked by separate verifiers. Marks:
PROVEN / SUPPORTED / GUESS as in the review.

## Findings

**bluetoothd: go, with one condition.**
- Job `/System/Library/LaunchDaemons/com.apple.bluetoothd.plist` (com.apple.bluetoothd, user mobile, RunAtLoad,
  KeepAlive SuccessfulExit=false, 14 Mach services) (PROVEN, from the phone's cache).
- It exits with status 1 about every 10.6 s and leaves a `stacks+bluetoothd` report each time (about 430 KB into the
  RAM `/private/var`, about 150 MB per hour). Bluetooth needs the keybag and never works on this boot.
- Eight clients already sit in a synchronous XPC call to it (backboardd's HID remote-control path, CommCenter,
  mDNSResponder, assistantd, corespeechd, UserEventAgent, audiomxd, seserviced) (PROVEN in both spindumps). Held back,
  their lookups fail at once; MobileBluetooth retries with a backoff capped at 10 s (SUPPORTED). **Condition:** none of
  the eight may start crash-looping; backboardd and SpringBoard PIDs must stay the same.
- Gain: about 2 % CPU early in the boot (PROVEN for that window), up to about 10 % if the earlier cost of about 2.3 s
  per stackshot applies later (SUPPORTED). Only the hitches around a bluetoothd launch (about 0.5-0.8 s, for example
  at 412 s in boot 72) are tied to it; most of the about 1 s hitches are not (SUPPORTED).

**cryptexd: go.** Job `com.apple.security.cryptexd.plist`. It crashes (NULL boot chip in
`img4_chip_select_personalized_ap`) before it creates its Mach listener, so it has never answered anyone on this boot
(PROVEN). The OS and App cryptexes are already unpacked on disk1s8 (`install17 cryptex`). Its callers only mount disk
images for a host. 11-14 crash reports per boot go away.

**DumpPanic: go.** Job `com.apple.DumpPanic.plist`, no Mach services (PROVEN), nothing looks it up. It traps every
about 2 minutes (no NVMe panic-log service on this boot) and cannot collect panic logs here anyway.

**Total expected gain: small, about 3-5 % CPU (GUESS)**, plus no stackshot and crash-report churn filling the RAM
`/private/var`. The remaining hitches are probably UI-side and may stay.

**Corrections from the review:** doc 70 said bluetoothd ends in `abort()`: it exits with status 1 (fixed). Doc 71's
crash counts missed `*.000.ips` files: DumpPanic 2 (not none), bluetoothd 33 (fixed). Doc 72: cryptexd 14 (fixed).

## Change

- `boot17.HOLDBACK_SERVICES` = the three plist paths above. Nothing else changes in the code path: `install17 patches`
  builds the edited cache from the phone's `launchd.plist.orig`, sets `Disabled` on the three jobs, signs it, records
  its cdhash, and `build ios17` trusts it. The confirmation now names the held-back jobs.
- Checked on the phone's real cache copy: all three keys present, only they change (13 of 561 jobs Disabled, 10 of
  them already in the stock cache).
- Tests: `tests/test_launchd_service17.py` (the list, only `Disabled` changes, a missing job is refused, the install
  records the list).
- All three at once, as one cache edit (the owner asked for the more efficient path). Their risk surfaces do not
  overlap: DumpPanic and cryptexd serve no one, so a problem on the boot points at bluetoothd.
- **Undo:** empty the tuple, run `install17 patches` again, rebuild. Never copy `launchd.plist.orig` back by hand (it
  would drop the port-2223 SSH job and break the trust-cache match).

## Phone steps (each needs the owner's go)

1. DFU 1: iOS 16 SSH ramdisk, battery check, `install17 check`.
2. `install17 patches` (owner's typed "yes, write"; tool token `INSTALL IOS17 BOOT PROGRAMS`). Writes on disk1s8 only:
   the payload and boot programs again (same files), and the edited `launchd.plist` + `.sig` (originals kept).
3. `build ios17 --replace` (stays at 912 MHz).
4. DFU 2: boot at 912 MHz, same stop rules as boot 72.

## Measure on that boot (against boot 72)

- No bluetoothd, cryptexd or DumpPanic processes, corpses or reports.
- **Stop condition:** new repeating PIDs for backboardd, SpringBoard or any of the eight clients.
- Spindumps at about 120 s and later (over 400 s); `/private/var` free space over time.
- `hidwatch 60` during drags, announced to the owner before it starts. Boot 72: 699 events, 72 gaps over 40 ms,
  longest 1.05 s.

## Result (boot 73, 74-holdback-boot.md)

bluetoothd held back made the CPU worse (audiomxd BTAudioHALPlugin spinning, launchd answering it: about 77 %). The
list is now cryptexd and DumpPanic only; the phone gets it on the next `install17 patches`.
