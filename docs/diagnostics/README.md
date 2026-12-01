# Device diagnostics (iPhone 6s Plus N66AP, session 4, 2026-11-29/30)

Captures from the phone over SSH-over-USB during RAM-only research boots. Copied here from the
gitignored `work/targets/n66ap-20B82/diagnostics/` so the evidence survives. Read with
`PORTING_NOTES.md` (search the dated entries).

| File | What it is |
| --- | --- |
| `sep-load-hang-20261130.log` | Kernel log streamed live while `seputil --load` boots the captured SEP under the **16.1** kernel (no xART mounted). Ends: `SEP/OS is alive` → `AppleSEPARTStorage ... Sending MANIFEST` → hang. |
| `sep-load-hang-xart-20261130.log` | Same but with **xART mounted + gigalocker-init** first. Ends: `SEP accepted IMG4` → `trace boot timer` → hang (before "alive" this run). |
| `msgbuf-boot-16.1-chrgfix-20261130.txt` | Kernel message buffer, 16.1 SSHRD (charging-fix NT6). |
| `msgbuf-replug-15.8.8-stock-20261129.txt` | Kernel message buffer, stock 15.8.8 SSHRD. |
| `msgbuf-replug-16.1-DT1-20261129.txt` | Kernel message buffer, 16.1 SSHRD with the DT1 device-tree experiment. |
| `ioreg-ios16-sshrd-NT6-20261129.txt` | Full `ioreg -l` from the first ported 16.1 SSHRD boot (all NT1–NT6 drivers attached). |
| `ioreg-ios16-sshrd-NT6-chrgfix-20261130.txt` | Full `ioreg -l` from the charging-fix 16.1 SSHRD boot. |
| `ioreg-stock-sshrd-15.8.8-20261129.txt` | `ioreg -l` from the stock 15.8.8 SSHRD boot (baseline). **Truncated: the walk hangs the stock kernel** (see h2 files). |
| `h2-ioreg-dt-stock-15.8.8-20261130.txt` | H2: IODeviceTree plane, plain stock SSHRD, no rsepfirmware (memory-map, carveout-memory-map with TZ0-sized region-id-2, sep node). |
| `h2-nvram-stock-15.8.8-20261130.txt` | H2: `nvram -p` (`tz0-size 0xC00000`). |
| `h2-msgbuf-stock-15.8.8-20261130.txt` | H2: kernel message buffer from the same boot. |
| `h1-sep-load-stock-nors-20261130.log` | H1: stock kernel, no rsepfirmware, userland `seputil --load` with the kernel log streamed. Ends `SEP/OS is alive` → `Sending MANIFEST` → hang. |
| `h1-sep-load-stock-nors-20261130-h4-wdt.log` | H4: same as H1 with the watchdog left on and gigalocker-init; hang after `trace boot timer`, no reset in ~7 min. |
| `h3-rsep-restore-stock-20261130.log` | H3: stock kernel, rsep via rsepfirmware, `seputil --restore` of the rsep image; hang after `SEP booting`. |
| `ioreg-probe-ioresources-confirm-20261130.log`, `…-confirm2-…` | Repeat on a fresh boot: all other IOResources entries fine, AppleKeyStore blocks (phone alive), CoreAnalyticsHub freezes (2/2). |
| `msgbuf-keystore-block-stock-20261130.txt` | Kernel log while AppleKeyStore was blocked: shows ioreg opening a user client per entry. |
| `ioreg-probe-ioresources-20261130.log` | One-entry names-only probes: `CoreAnalyticsHub` froze the stock SSHRD; the entries before it were fine. |
| `idle-watch-stock-20261130.log` | Idle control: plain stock SSHRD answered SSH every 5 s for 10 min (no SEP, no ioreg). |
| `ioreg-bisect-stock-20261130.log` | Names-only `ioreg -w0` walk also hung the stock SSHRD within ~1 s. |
| `wdt-control-stock-20261130.log` | Watchdog positive control: AppleARMWatchdogTimer state, then the full-ioreg hang under `--keep-watchdog`; no reset in 5 min. |
| `h2-ioreg-stock-15.8.8-20261130.txt` | H2 run: full IOService `ioreg -l`; hung the phone at the same offset as the 11-29 dump. |

**Decisive finding (2026-11-30):** the SEP hang reproduces with Apple's unmodified 15.8.8 kernel too
(`boot-stock-sshrd --with-sep`), so it is the checkm8 tethered SEP bring-up on this A9, not the iOS 16 port.
