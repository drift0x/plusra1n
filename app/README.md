# Plusra1n.app

A SwiftUI Mac front end for the Plusra1n engine. **It drives the real engine** (`RunShBackend`) whenever it
finds a Plusra1n checkout (`$PLUSRA1N_ROOT`, the folders above the app, or `~/Plusra1n`). Set `PLUSRA1N_MOCK=1` to
run the UI preview on `MockBackend` instead (yellow "UI preview" banner, never touches USB).

## Build and run

```sh
cd app
swift run              # quick run during development
./make-app.sh          # builds app/build/Plusra1n.app (ad-hoc signed)
```

Requires macOS 14+ and Xcode or the Swift 5.9+ toolchain. You can also open
`app/Package.swift` in Xcode.

## Screens

| Screen | What it does | Engine command it will call |
| --- | --- | --- |
| Boot | Device status, the target picker (iOS 17.7.11 first, then iOS 16; Experiments with the current tests and the folded iOS 17 kernel ladder), one-click tethered boot | iOS 17 full system: `build ios17 --replace` + `boot ios17 --plan` on the Mac, then `boot ios17`, then `ios17-test diag`, `sep-check`, `acm-probe` |
| DFU guide | iPhone 6s Plus timing from `DFUTiming`, by starting state (normal iOS 8 s + 8 s, Recovery 10 s + 15 s; locked in at Start) with countdown; stops when DFU is detected | `irecovery -m` polling |
| Install | The 10-step pipeline with per-step run/retry | `start` … `install finalize` |
| Extras | Optional, reversible add-ons: AssistiveTouch, TrollStore helper, full-system SSH, **Activation bypass (hacktivation)** (forces mobileactivationd's `should_hactivate` so the iOS 17 port reaches the home screen when it can't activate with Apple; local bypass only), jailbreak (checkm8, coming soon) | `assistive-touch`, `install trollstore`, `install17 activation-hactivate`/`-restore`, … |
| Research | Kernel stage progress, the transplant survey table, and **Installed system fixes** (re-apply/restore the backboardd display fix, check/create the System placeholder) | `survey`; `install backboardd-proximity-patch/-restore`, `install virtualaudio-haptics-patch/-restore` (partial haptics fix), `install system-role-placeholder`; for iOS 17 targets the **iOS 17 phone tools** card (`ios17-test diag`, `sep-check`, `acm-probe`, `system`, `bbfs-save`, `phone-logs`; **Get modem identity** `modem-identity` = `fdr-bind` + `commcenter-restart` + wait for the IMEI + `bbfs-save`; `hardware-ro`, `fdr-bind`, `bbfs-serve`, `commcenter-restart`, `var-trim`; on the iOS 16 SSH ramdisk `sep-backup`, `bbfs-capture`, `baseband-fw-capture`) |
| Console | The phone's live text (kernel log, what scrolls on its screen) over USB; starts by itself after a boot; red banner with the time and last line when the phone stops answering; filter, follow, copy, show saved file. Also a compact live card on the Boot screen | `console --format app --port 2223` |
| Log | Every command and its output, copyable | — |

## Product principles (user, 2026-11-30)

- **As few presses as possible; the experience should be seamless.** One press to boot: pressing Boot before DFU
  shows the DFU steps inline and boots by itself once DFU is detected. One press for setup: "Continue setup" runs
  every remaining step, waits for DFU before phone boots and carries on by itself.
- **No typing.** Confirmations are buttons. The click that started an action confirms what can't harm the phone
  (RAM-only boots, read-only captures); the SSH question takes the recommended Yes; the seven setup checks are one
  "All of this is true" dialog. Only steps that write to or delete from the phone stop for a button (red when
  destructive), and "Mount the phone's volumes" (may change SEP/xART state) also asks.

## How the real backend works (`RunShBackend.swift`)

- Every action runs `./run.sh --target <n66ap|n66map>-<build> <command>` in a **pseudo-terminal**: the engine
  requires a TTY for its typed confirmations. Output streams into the Log with the engine's tones
  (ANSI 36 info, 32 success, 33 warning, 31 error); `Running:` lines are hidden.
- **Prompts** (`Type '…' to proceed:`, `Type exactly '…' to continue:`, `[Y/n]:`) open one dialog with the engine's
  own sentence about the action, a Details disclosure, and named buttons (Boot / Install / Delete…; destructive
  actions in red, Yes/No for questions). Clicking the action button sends the engine's phrase; Cancel sends an empty
  answer, which makes the engine cancel. **Product decision (user, 2026-11-30): no typing in the app**: typed
  confirmations stay in the terminal engine only; the app replaces them with buttons.
- `deviceState()`: `Darwin/irecovery -q` (DFU / Recovery, board from `MODEL`), else `ideviceinfo` for normal mode.
  The board picks the engine target folder.
- Targets: **iOS 17.7.11 full system** (`boot ios17`: the phone's own SEP with a RAM keybag, touch, GPU, Wi-Fi, modem; default card since 2026-12-12; after the boot `diag`, `sep-check`, `acm-probe`, then `modem-identity`, which brings the IMEI back; activation then stops at FairPlay signing, -42052), **Update boot programs** (`install17 check` + `patches`, then `build ios17 --replace`), **Install everything (after a restore)** (`prepare-install17` on the Mac, then one iOS 16.7.16 SSH-ramdisk session: `ios17-test sep-capture`, `sep-backup --rebaseline`, `bbfs-capture --pin`, `baseband-fw-capture --pin`, `install17 all`, `gpu`, `prox`, `keyboard`, `wifi`, `modem-vendor`, `modem-block`, `baseband-fw`, `check`, then `build ios17 --replace`; every write asks; needs Install steps 1-5 for both iOS 16.1 and iOS 16.7.16 first, plus Make room on 16 GB phones), the iOS 16.1 and 16.7.16 SSH ramdisks, and the iOS 16 full systems, which the engine refuses while disk1s8 holds iOS 17 (`require_ios16_on_disk`).
  test (`boot ios16-sshrd --kernel-from n66ap-20H392`).
- iOS 17 kernel tests (Experiments, RAM only, Samsung A9 / N66AP only): every configuration the engine builds — iOS 16
  userland (`--userland 16`), SSH (`--userland 17`), power (`+ --pmu --sn2400 --charging`), storage link (`+ --pcie e1`,
  storage invisible; the Secure Enclave test's kernel), storage read-only (`+ --pcie e2`), GPU kernel only (`+ --gpu`), GPU
  (`+ --gpu-shims`), the display steps d0, d1a, d1, d2, d3 (panel held: the swap/splash configuration), d4, d5, and display
  with all drivers (d5b).
- iOS 17 **test cards** (Experiments, `PortTarget.after`): each builds its kernel, runs `ios17-test import` (private test
  files into work/, checked against the pinned cdhashes; skipped when already imported), boots, then runs its test over
  SSH: GPU Metal (`gpu --mode blit|compile`), display probe / colour bands / splash (`display`, on the d3 "panel held"
  kernel; swaps refused unless backlight/panel/soft power are still held), battery reading (`battery`), charging monitor
  (`charge`), and the RAM-only Secure Enclave test in three cards: capture on the 16.1 SSH ramdisk (`sep-capture`), run on
  the storage-link kernel (`sep-run`, asks `LOAD SEP` first), check on the 16.1 SSH ramdisk (`sep-verify`), plus the
  handshake-only card (`sep-handshake`: seputil --load only, no xART; not tried on hardware yet). None of them
  writes the phone's storage.
- iOS 17 research cards (Experiments): SEP test 2 (E1 kernel, `build ios16-sshrd --kernel-from <board>-21H461 --replace --keep-sep-node`, then `ios17-test sep-ram` with the credential-manager probe), the stock 15.8.8 baseline (`boot-stock-sshrd --no-storage`, then `ios17-test sep-ram-stock`), the GPU/display/battery tests, and the earlier kernel ladder folded under its own heading. Safety in the app: never let the phone start up on its own after an iOS 17 test (force reset straight into DFU); no restore or Finder update without deciding first.
  touch, no Secure Enclave): after the boot it runs `ios17-test system`, then `ios17-test render` (the GPU render matrix,
  `metaltest -R`, over the launchd SSH on phone port 2223; only the program the boot's trust cache lists, copied into the
  RAM /private/var/tmp and removed after). Its GPU driver has its own cards: **Install GPU driver** (`install17 check`,
  `install17 gpu` with the typed `INSTALL A9 METAL DRIVER`, then `build ios17 --replace`) and **Remove GPU driver**
  (`install17 gpu-remove`, then the same rebuild); both boot the iOS 16 SSH ramdisk and write only the
  AGXMetalA9.bundle folder on disk1s8. Pressing Boot first runs the target's `prepare` calls on the Mac (no DFU needed yet):
  `--target <board>-21H461 ios17-kernel --trailer monitor16 --fb-ladder <options>`, then
  `--target <board>-20B82 build ios16-sshrd --kernel-from <board>-21H461 --replace` (macOS may ask for a password for the
  root-owned ramdisk), then waits for DFU and runs `boot ios16-sshrd --kernel-from <board>-21H461`. Choosing another iOS 17
  test rebuilds, since all of them share one kernel slot. The Install screen follows the A9 flow used on 2026-11-30
  (`prepare` … `install finalize`, `install system-role-placeholder`, `install backboardd-proximity-patch`, `install virtualaudio-haptics-patch`, `boot ios16 --panic-hold`).
- Checked headless on 2026-11-30 (no phone): device none, kernel 13/14, survey 7 rows, `boot ios16 --plan` streamed
  20 lines with tones, the `confirm` prompt was detected as a phrase and cancelling it left state.json unchanged.

## Live console (2026-11-30)

- Engine: `./run.sh --target <t> console [--format app] [--port N] [--interval S]` (`src/plusra1n/phone_console.py`).
  It forwards SSH, uses `plusra1n-dmesg` (built into the 16.1 SSHRD; copied into a RAM tmpfs on `/mnt9` otherwise),
  polls the kernel message buffer every 0.25 s and prints only new lines (`ConsoleDiff`: resumes after the last
  lines already shown, timestamps included; reports a gap if the ring buffer moved on; holds a half-written last
  line). Saves to `work/targets/<t>/diagnostics/console-<time>.log`. When the phone stops answering it reports the
  time and the last (possibly cut-off) line, then waits for SSH again. It exits by itself if the app goes away.
- App format: `K<TAB>line`, `P<TAB>cut-off line`, `S<TAB>state<TAB>text` (file, waiting, connected, gap, lost, stopped).
- The app runs it on port **2223** so it never clashes with the boot/install forward on 2222. A boot stops the
  console first and starts a new one when the boot finishes.
- **Follows any session**: while the app runs no console itself, it shows the newest
  `work/targets/<t>/diagnostics/console-*.log` and tails it every 0.5 s (so a console started from the terminal shows
  up live too). File format: `### HH:MM:SS state: text`, `[partial] text`, else a console line.
- Limit: text printed after USB drops (a panic message) can't arrive over USB; see `boot-stock-sshrd --panic-reboot`.
- Checked 2026-11-30 without a phone: UI preview (mock) shows live lines, the cut-off line and the loss banner; the
  real engine from the app waits for SSH and cleans up when the app is killed. **Not yet run against the phone.**

## Engine notes for the UI



The whole engine boundary is the `Plusra1nBackend` protocol in `Backend.swift`.
To connect the app, write a `RunShBackend` and pass it to `AppModel(backend:)`
in `Plusra1nApp.swift`. Nothing else has to change.

- Run `./run.sh --target <build> <command>` with `Process`, and stream stdout/stderr
  into `log`. Map the engine's `say()` tones (success/warning/error) to `LogLine.Tone`.
- `deviceState()`: poll `irecovery -q` for DFU/recovery and `ideviceinfo` for normal mode.
  Only accept ProductType `iPhone8,2`, and read `HardwareModel` (N66AP = Samsung, N66mAP = TSMC) to pick the
  engine target: `PortTarget.engineTarget(board:)` gives `n66ap-20B82` or `n66map-20B82`.
- `survey()`: read `work/targets/<build>/survey.json`.
- `kernelProgress()`: count `"ported": true` in
  `profiles/targets/<target>/kernel-stages.json`.
- `survey()`: show `driver_diff.phone_only` (the 6s Plus drivers the iPad 5 kernel lacks).
- Confirmations are buttons in the app (user decision, 2026-11-30); the engine's typed phrases remain for the CLI.
  The app only answers a prompt when the user clicks.
- Interactive prompts: the engine asks yes/no questions on stdin. Pipe the
  user's answers through instead of passing `--yes`-style shortcuts.

## Icon

`Resources/AppIcon.icns` is drawn in code by `tools/make-icon.swift` (dark navy-teal rounded square, glowing iPhone 6s outline, upward arrow). Regenerate: `swift tools/make-icon.swift /tmp/AppIcon.iconset && iconutil -c icns /tmp/AppIcon.iconset -o Resources/AppIcon.icns`. `make-app.sh` copies it into the bundle.
