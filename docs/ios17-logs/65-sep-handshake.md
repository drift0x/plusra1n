# 65: Secure Enclave handshake on iOS 17: the SEP boots, then asks for xART (2026-12-10, RAM only)

Status: first SEP run under the iOS 17.7.11 kernel. iOS 17 EXPERIMENTAL. Nothing on the phone's storage was reachable
on this boot: no NVMe controller, no `/dev/disk*`, no Effaceable, no xART, no gigalocker step. The owner approved the run
and the `LOAD SEP` step in chat.

## Result in one line

The phone's own iOS 15.8.8 sepOS **boots and runs** under the iOS 17 kernel and talks to iOS 17's SEP driver. Then it
asks the kernel for its anti-replay store (xART), which this test deliberately did not provide, and the kernel panics.
That makes it a "go" in the sense of 58-sep-system.md: the next blocker is the RAM xART store, as expected.

## What ran

- Kernel: E1 "storage-link" build, raw `70dde81a7d25…` (matches `E1_LINK_RAW`). Bundle: `build ios16-sshrd --kernel-from
  n66ap-21H461 --replace`; all seven images matched the receipt.
- Owner decision A: NOSEP-1 (the devicetree SEP rename) was **off for this build only**, so the SEP node was not renamed.
  Bundle devicetree patches: P1 holds (baseband, mesa, isp, stockholm) and NOSLEEP-1. It is still off in the working
  copy and must be turned back on (and the normal storage kernel rebuilt) before the next normal iOS 17 boot.
- Owner decision B: "no storage reachable at all" accepted as meeting the RAM-only rule.
- Boot: SSH answered on Darwin 23.6.0. B0 checks passed: E1 boot-args, no storage, no Effaceable, no IONVRAM resource,
  `sep-booted = No`, one xART devicetree node.
- sepOS: the stock Preboot copy captured at install (sha256 `354e17230d35…`), pushed to tmpfs `/mnt9` and re-hashed on
  the phone. Then `seputil --load /mnt9/sep.img4` only.

## What the kernel log showed (streamed to the Mac)

| Step | Seen |
|---|---|
| sepOS copied into SEP memory (`sepos_avail_size 0x670000`) | yes |
| NVRAM read: `oblit-inprogress` not present (read only, nothing written) | yes |
| SEP accepted Tz0 | yes, +131.32 s |
| SEP booting (shared buffer 0x5b000) | yes |
| SEP accepted IMG4 | yes, +132.19 s |
| AppleSEPManager starting trace boot timer | yes |
| SEP alive | not logged: SSH dropped right after |

`summary.json`: verdict `partial`, `load_rc 0`, `ssh_lost true`, no alarm lines, no no-go lines.

## The panic (photo, kept local)

```
PANIC (plusra1n io_panic text)
fmt    0xfffffff005606469
caller 0xfffffff006474c58
slide  0x16778000  reason 0
"REQUIRE fail: _gigalocker_state.available @ void AppleSEPXART::_handle_sep_driven_msg(XARTMessage *):227:
 .../AppleSEPManager/xART/AppleSEPXART_embedded.cpp" @AppleSEPXART_embedded.cpp:227
[held: b . with interrupts masked]
```

Meaning: the sepOS was up far enough to send a SEP-driven xART message (fetch or save of its anti-replay data). The
kernel's xART handler requires an initialised gigalocker and there was none, so it panicked. This matches the
`gigalocker_panic` row of 58-sep-system.md ("same next step as go"). The summary's `gigalocker_panic` flag is false only
because the panic text shows on screen, not in the streamed log.

## What this answers

- The iOS 15.8.8 sepOS and the iOS 17.7.11 (iPad, A10) SEP driver are compatible far enough to boot the SEP and
  exchange xART messages. The SEP route is realistic.
- xART is needed next. The real xART stays untouched: the next step gives the SEP a RAM copy.

## Re-reading the 12-06 RAM xART failure (Mac only, from the saved capture)

- The RAM image (`hdiutil -fs APFS -layout NONE -format UDRW`, formatted by macOS newfs_apfs 3288.1.3, case-insensitive,
  unencrypted, role 0) attaches with `hdik -nomount` and mounts **read-only fine**; a read-write mount gives
  "Permission denied", `mount -u -w` too, and `umount` is refused with `System Policy: umount deny(1) file-unmount /mnt7`.
- The repeated `apfs_vfsop_mount ... unable to mount livefs as volume is mounted ... err 16` lines are the later
  read-write retries hitting the read-only mount already in place, not the first cause. The first refusal scrolled out
  of the saved buffer.
- So the refusal looks like a policy check in the iOS 17 kernel (the "System Policy" lines), not the image format.
  Not proven yet.

## Lead for the next step (not verified)

The iOS 17 kernel has `AppleSEPXART::gl_initialize(const char *)`: the gigalocker is opened from a **path** handed in
by user space (`seputil --gigalocker-init` takes no path, so seputil chooses it). If neither seputil nor the kernel
requires that path to be on an APFS xART volume, a gigalocker file on a RAM tmpfs could stand in, and the read-write
APFS mount problem would not matter. To check on the Mac: the path seputil uses (seputil from the iOS 16.1 SSH ramdisk)
and what `gl_initialize` checks about the file.

### seputil's gigalocker path (Mac only, read from the iOS 16.1 SSH ramdisk's `/usr/libexec/seputil`)

The ramdisk (HFS+, attached read-only on the Mac) carries seputil 186,400 bytes. Its strings show how the gigalocker
is found:

- Folder paths: `/private/xarts` and `/mnt7`; file name format `%s/%s.gl` (the `<uuid>.gl` inside the folder).
- Messages: `Gigalocker file (%s) doesn't exist: %s`, `Gigalocker file (%s) exists`, `Gigalocker initialization
  completed`, `Failed to initialize gigalocker: %d`, `xART OS UUID setup failed: %d`, `Gigalocker partition does not
  exist`, `xART is not supported on platform, skipping initialization`. Also `xart_os_uuid` and the devicetree path
  `IODeviceTree:/arm-io/sep/iop-sep-nub/xART`.

So seputil works with a gigalocker **file at a folder path**; nothing in these strings mounts a volume. The read-write
APFS mount of 12-06 was a choice of our run, not a seputil requirement. A writable RAM folder (tmpfs) holding the
`<uuid>.gl` file could stand in, provided the kernel side accepts it. Still open: what `AppleSEPXART::gl_initialize`
checks about that path or file, and what "Gigalocker partition does not exist" is tested against.

## Also recorded today

- Owner check on boot 60's "Hello" screen: pressing Home goes to the passcode page, not activation or setup. Setup is
  treated as done; the passcode page is the only screen between touch and the home screen.
- `boot ios17` now saves the kernel message buffer to the Mac right after SSH first answers and raises `kern.msgbuf`
  to 1 MiB, so boot-time driver lines (touch bring-up) are not lost (`capture_boot_kernel_log`,
  `tests/test_early_log17.py`). The d5d kernel has no msgbuf boot-arg; `kern.msgbuf` is a writable sysctl.

## Next (each phone step only with the owner's OK)

1. Mac only: seputil's gigalocker path and `gl_initialize`'s checks (RAM tmpfs gigalocker possible or not).
2. Mac only, if not: who refuses the read-write disk-image mount on iOS 17 (APFS embedded path or the platform policy).
3. Phone: handshake plus a RAM gigalocker (`sep-run` style), one E1 boot.
4. Restore NOSEP-1 and the normal storage kernel before the next normal iOS 17 boot.
