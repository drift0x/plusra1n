# 52-agx-userland — A9 Metal user driver on disk1s8 (2026-12-09)

## What changed
- `install17 gpu` from the iOS 16 SSH ramdisk (owner typed "yes, write"): new folder
  /System/Library/Extensions/AGXMetalA9.bundle on disk1s8, 48 files checked by size; `install17 check` passes.
- Storage bundle rebuilt: same kernel (raw a1390434…, kernelcache 1d6d6403) and same iBSS/iBEC/devicetree/sep as 51;
  trust cache 5ccf190e, 2591 entries (+ AGXMetalA9 f92f1bad…, libagxshim 68445082…).
- Side repair: the decrypted stock iBSS/iBEC (`work/.../build/stock-sshrd-chain-*`) had been deleted by a Mac disk
  cleanup; re-decrypted with gaster in the same DFU from the local 15.8.8 IPSW, both match the recorded plaintext hashes
  (iBEC d62f6669…, iBSS 8a731d27…), and iBEC.img4 rebuilt byte-identical (5f24ce20).

## Boot (16:14)
USB iOS at +25 s, SSH OK.
- **AGXMetalA9 loads:** backboardd (pid 97) holds 2 AGXDeviceUserClient, mediaserverd 1 (`ioreg-agx-clients.txt`);
  MTLCompilerService running (pid 162). backboardd footprint 12 MB (8 MB on the 13:49 boot without the driver).
- No backboardd/SpringBoard restarts, no new crash reports for them, GPU recoveryCount 0.
- GPU PerformanceStatistics up to 16:21: TiledSceneBytes 0, utilization 0 %, in-use memory 2.85 → 2.95 MB. No frame drawn
  on the GPU yet (static lock screen, or not rendering on the GPU: not settled).
- **CPU at 0.40 GHz:** every process in the 5 s spindump (16:21:53) averages 0.40 GHz (A9 max ~1.85 GHz). Together with
  `cpus=1 wfi=0` this is a likely main cause of the slow UI. (Correction: the CPU domain has Apple's 7-state table,
  396-1848 MHz; the 2-state domain is SOC. No CLPC driver is loaded on clpc@2010000, so nothing raises the state.) backboardd low-priority threads runnable for up to 357 s.
- Battery 16:16: 31 % (652 mAh), -389 mA, not charging (ExternalConnected No), 28.6 °C.
- **Left USB at ~16:22 with 31 % battery, not touched by the owner.** So boot 51's "black and off USB" was most likely
  not a flat battery: the phone goes dark and leaves USB by itself some minutes after boot (system sleep / shutdown
  without wake on this SEP-less boot is the leading guess; unconfirmed).
- Not seen by the owner yet (my mistake: I asked mid-run without waiting): blur, red backdrop, smoothness. No video.

## Next
1. Next boot: owner watches from boot, presses Home every ~20 s to keep it awake, opens "slide to power off", records
   video; GPU counters watched at the same time.
2. CPU clock: why the cores stay at the lowest performance state (DVFS / CLPC on the e3 kernel).
3. Why the phone leaves USB on its own.
