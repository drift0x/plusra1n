# Boot 62: touch Stage 2 (t2 SurrenderPowerControl) passes (iOS 17 EXPERIMENTAL)

Date: 2026-12-10 (times ET). Plan: 56-touch-plan.md; Stage 0: 61-touch-stage0.md; Stage 1: 62-touch-stage1.md.
RAM-only kernel change; nothing written to disk1s8. Owner approved both:
- the D2255 0x319 write (rail 0x19 off direction);
- the first touch-controller contact.

**Kernel:** `STORAGE_TOUCH = 't2'`: d5d plus AMSPI's 'AppleMultitouchSPI - C1,N66' (donor) with
`SurrenderPowerControl = true`. Raw 568734b2…, equal to the pinned t2 output. Bundle receipt touch = t2; the trust
cache is unchanged.

**Sequence:**
- 12:37: DFU into the iOS 16 SSH ramdisk; `install17 check` passed read-only.
- 12:39: DFU and `boot ios17`, answering `BOOT IOS17` and `TOUCH T2`.
- USB timeline: Recovery at +11 s, iOS 17 on USB at +37 s. SSH OK.

**Observed** (read-only, about 2 minutes after boot; t1 values are from boot 61):

| | t1 (boot 61) | t2 (boot 62) |
|---|---|---|
| `multi-touch@0` busy time at registration | 53 ms | 1438 ms |
| `multi-touch@0` IOReportLegend (driver interrupt stats) | absent | present |
| driver attached under `multi-touch@0` afterwards | none | none (start returned false) |
| spi2 transfers | 0 | **3** (xfer_hist_count 3), poll 1+2, intrTimeouts 0 |
| AppleMultitouch* objects | 0 | 0 |
| D2255 / power-sensor / PMU objects | as before | unchanged (class-level diff: only user clients differ, by uptime) |
| battery | 89 %, 4.054 V, 27.1 °C | 86 %, 3.998 V, 27.8 °C |
| bogus texture handle / panic | 0 / none | 0 / none |
| screen (owner, about 12:45) | Enter Passcode | Enter Passcode, same |

**Result:** PASS. The pattern fits the plan's prediction. AMSPI's N1SPI matched `multi-touch,n66` and started. It ran
the 3-transfer HBPP probe of an unpowered chip, found nothing, and let go, without leaving an object, touching another
power rail or affecting the display.

**Gap:** the driver's own lines ("**LYING** about setting power state", "Could not detect HBPP") were not captured:
- the kernel message buffer kept only about 160 lines, starting at +93 s, after the probe had finished;
- the iOS 17 system has no `log` tool.

So the result rests on the hardware counters above, not on the log text. Fix before Stage 3: a larger kernel message
buffer, or an early capture of the log.

**Before Stage 3/4** (the owner decides each):
- the t3 redesign: PowerOnly without firmware cannot hold the chip powered;
- the Chestnut shared-supply mitigation: t3/t4 are NO-GO with the stock `function-power_ana` options;
- the firmware route: N66.mtprops into the RAM /var as `N66.dycal`, then mtmergeprops;
- whether to hold back the boot-time mtmergeprops job.

Captures (private, not in git): `plusra1n-research/ios17/2026-12-10-boot62-touch-t2/`. These hold the full IORegistry
for t2 and the kernel log tail; the t1 IORegistry is in `-boot61-touch-t1/`.
