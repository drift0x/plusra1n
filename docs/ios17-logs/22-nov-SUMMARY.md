# 22-nov boot (no -v, aks-endpoint=0, earlyboot keybags) — 2026-12-07
PROVEN
- DFU 11:52:07 ET; BOOT IOS17 rc=0; USB timeline +0 Recovery, +2 none, +21 iOS (4 s faster than with -v); SSH OK.
- Probe 11:53:07-14 ET ran (see 22-nov-10-probe-RECONSTRUCTED.md): launchd had reached SpringBoard spawn ("launching: system support" 08:53:04.947 PST);
  backboardd/containermanagerd/keybagd/lockdown/usermanagerd only "pending spawn, domain in on-demand-only mode" at that moment (boot ~30 s old).
  ps capture failed (phone lacks mkdir/awk; probe bug, fixed in 22-nov-probe-remote.sh).
- SSH then died between 11:53:14 and 11:53:32 ET (2nd probe: banner timeout) and stayed dead: 6/6 tries 11:53:42-11:56:13 banner timeout (22-nov-12).
  Phone still enumerated on USB as plusra1n-ios17 at 11:56:52.
- Same death ~1 min after boot as the -v boot (11:40:30). The 2c6598b boot WITHOUT aks/keybags kept SSH for >1 h.
=> -v console spam is NOT (solely) what kills SSH.
INFERRED
- Unblocking AKS/containermanagerd lets the stuck daemons (backboardd/SpringBoard etc.) proceed, and something they start wedges the whole system
  (most likely candidates: display/GPU bring-up via backboardd -> IOMFB/AGX, or a kernel panic held by panic-wait-forever). Not distinguishable without the screen or a log.
NOT OBTAINED: daemon states after spawn, stackshot (SSH gone before step), AKS spam rate.
