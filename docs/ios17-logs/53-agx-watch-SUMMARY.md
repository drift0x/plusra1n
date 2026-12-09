# 53-agx-watch — same bundle as 52, owner watching (2026-12-09)

No disk write. DFU 16:29, `boot ios17` (bundle of 52: kernel a1390434…, trust cache 5ccf190e with AGXMetalA9 + libagxshim).
USB iOS at +26 s, SSH OK.

- NVRAM at SSH-up: no `aapl,panic-info` (so boot 52's drop left no panic record there; not conclusive).
- No `/usr/bin/log` on this system: the planned log stream could not run. Polled IOPMrootDomain + AGX statistics every
  10 s instead. **Correction (triage):** polling did not stop at 16:35; from 16:36:42 IOPMrootDomain DriverPowerState was 2
  and at 16:37:52 it showed `"Last Sleep Reason" = "Idle Sleep"`, a new SleepWakeUUID, DesiredPowerState 2; every poll
  after that was lost. **The phone idle-sleeps ~7-8 min into the boot and never wakes.** See `53-triage-plan.md`.
- Owner: verbose text until ~16:35, then **blank** (no lock screen; boot 51 without AGXMetalA9 showed the lock screen at
  ~6 min).
- 16:36 ps: SpringBoard / backboardd up 6:37, no restarts; 4 MTLCompilerService (two from ~16:34:40); budd and
  **Setup.app** (started ~16:34:55; boot 51 showed the passcode lock screen instead); ReportCrash.
- CrashReporter at 16:37 had new DumpPanic, cryptexd and bluetoothd stack reports. Not copied (RAM /var, lost).
- AGX statistics stayed 0 (TiledSceneBytes 0, utilisation 0, recoveryCount 0). Not known yet whether these counters
  work on this driver at all.
- Spindump 16:33: every process at 0.40 GHz; backboardd render threads idle, waiting.
- **Left USB at ~16:38 (~9 min after boot).** Boot 52 left at ~7.5 min, boot 51 after the session: the drop happens
  on every storage boot, with or without AGXMetalA9, so it is not the driver and (52: 31 %) not a flat battery.

Captures (contain device identifiers, kept out of git): `plusra1n-research/ios17/2026-12-09-boot52-53/`.
Mistakes: I asked the owner to look mid-run without waiting (boot 52), and deleted the retained stock iBEC during a Mac
cleanup (re-decrypted, byte-identical). Next: read-only investigation of the USB drop, the 0.40 GHz clock and the blank
screen; next boot copies CrashReporter (DumpPanic) off /var first.

Triage (read-only, 7 agents + my own re-check): `53-triage-plan.md`. Project rule REHOST.md P1-P4: no sleep
(D2255 Quiesce writes PMU 0x400 and calls the re-hosted PMGR S2RT) and no halt (powers the PMU off): boots 51-53 broke the
no-sleep rule without us knowing.
