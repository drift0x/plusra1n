# 23-fast boot (bundle = 39b5be6: no -v, aks-endpoint=0, earlyboot keybags) — 2026-12-07 (phone PST = ET-3h)
Pre-boot: sync verify 8/8 OK; bundle identical to 22-nov build (iBEC 706b36b4, TC 13dba63d, kernel 2c7fd4be, DT 64c29f85, iBSS dddfa3bb, sep 93982df5); plan OK.
install17 check NOT re-run (needs the iOS 16 ramdisk = extra DFU). Replaced by an on-device read-only check during this boot (r2-verify):
  /.plusra1n-install.json installation_id 88fc0bcd..., Cryptexes links OK, earlyboot pulled back sha256 d122f6df... == build, bootargs ok.
Boot: DFU 12:02:32; BOOT IOS17 rc=0; USB +0 Recovery, +2 none, +21 iOS; first SSH answer 12:03:07 ET.
SSH: last answer 12:03:36 (+ r2-verify session completed 09:03:42 phone = 12:03:42 ET); first failure 12:03:41; 30 consecutive failures to 12:06:09.
  Phone still enumerated on USB (plusra1n-ios17). Failure mode = TCP/usbmux connect OK, no SSH banner.
Launchd (r2, up to 09:03:41.58):
  RUNNING: SpringBoard[80] (09:03:28.76), keybagd[99] (29.73), containermanagerd[118] (29.73), usermanagerd[142] (32.08, persona OK; only "usermanagerd.xpc already in progress" warning),
           containermanagerd_system[150] (34.99, 95 ms from spawn), watchdogd 106/164 (exit 0 normally).
  STUCK in xpcproxy (spawned, never "running" through 09:03:41): backboardd[111] (attached 09:03:28.76, 13 s), lockdown[125] (13 s),
           cfprefsd system[149] (since 34.31), cfprefsd user[151] (since 35.40).
  cryptexd: SIGSEGV x3 at 09:03:39.18/.28/.35 (57-95 ms each), throttled 10 s. coresymbolicationd created 09:03:40.5, familynotificationd 09:03:41.58 (last line).
  ps -ax at 09:03:41 hung (killed at 8 s) — same signature as the old exec deadlock.
Probe gaps: r1 spindump + ioreg sessions got "Connection reset by peer" (6 parallel sessions at once at 12:03:07 — dropbear refused some). No kernel log: phone has no dmesg; sysctl prints only kern.msgbuf size.
