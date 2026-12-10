# Boot 61: touch Stage 1 (t1 dry) passes (iOS 17 EXPERIMENTAL)

Date: 2026-12-10 (times ET). Plan: docs/ios17-logs/56-touch-plan.md; Stage 0: 61-touch-stage0.md. RAM-only kernel change,
nothing written to disk1s8.

**Kernel:** the storage boot with `STORAGE_TOUCH = 't1'`: d5d plus AMSPI's 'AppleMultitouchSPI - C1,N66' personality,
with IONameMatch `multi-touch,n66-dry`, so it matches nothing. Raw 4aa26589…, equal to the pinned t1 output. Bundle
receipt touch = t1; the trust cache is unchanged (fixed AGXMetalA9, libagxshim, launchd cache, metaltest).

**Sequence:**
- 12:11: DFU into the iOS 16 SSH ramdisk; `install17 check` passed read-only (iOS 17 install 88fc0bcd, A9 Metal driver
  48 files).
- 12:17: DFU and `boot ios17`, answering `BOOT IOS17` and then the new stage prompt `TOUCH T1`.
- USB timeline: DFU, then Recovery at +11 s, then iOS 17 on USB at +37 s. SSH over USB worked.

**Checks** (read-only, over the launchd SSH on port 2223, about 1 minute after boot), all equal to the pre-touch boot:
- `multi-touch@0` (AppleARMSPIDevice) has no child, and no driver matched it.
- There are 0 AppleMultitouchSPI / N1SPI / Z2 objects in the IORegistry.
- spi2 (the touch bus) stats are all zero: no transfers, polls or interrupt timeouts.
- The kernel log has 0 lines matching multitouch / N1SPI / HBPP / mtouch.
- The kernel log has 0 "bogus texture handle" lines (the GPU fix holds).
- SpringBoard and backboardd are running.
- Screen (owner, about 12:24): the same clean "Enter Passcode" page as boot 60.

**Result:** PASS. Adding the personality does no harm, and the stage prompt works. As the plan says, this cannot prove
that IOKit registered the personality, because the IOCatalogue is not visible from SSH.

**Next:** Stage 2 (t2 SurrenderPowerControl). It needs the owner's approval for:
- the D2255 register 0x319 write (rail 0x19 off), or the devicetree alternative that avoids it;
- the first contact with the touch controller: GPIO reset/CS, the TCLK enable and an SPI probe.

Captures (private, not in git): `plusra1n-research/ios17/2026-12-10-boot61-touch-t1/`.
