# 26-var512 boot (tmpfs 512m, cfprefsd re-enabled, backboardd held back) - 2026-12-07 ET
- DFU #2 13:18:13; boot rc=0 13:18:50; USB +0 Recovery, +2 none, +25 iOS.
- SSH: alive +1..+32s; DEAD +40..+92s; alive again +96s and every check to +421s (13:25:51), plus 13:26:12 check.
- /var: +1s 1%, +19s 25% (uuidtext 129 MB), +101s 43%, +163s 52% (peak, 269 MB), then 44-45% (~230 MB) to +415s. Never full.
- cfprefsd: system pid 107 and user pid 108 xpcproxy 10:19:19 -> running 10:19:42 (23 s); still running 10:26:12 (06:53 etime). 0 failed cfprefsd lookups.
- launchd.log still being written (5728 lines, last 10:26:09).
- SpringBoard: 17 SIGTRAP exits; each right after failed lookups of com.apple.backboard.system-app-server and com.apple.CARenderServer (backboardd held back), throttled 20 s.
- Crash loops: cryptexd SIGSEGV (11x), chronod SIGTRAP (11x), bluetoothd exit(1), lsd SIGABRT x2, webbookmarksd exit(78).
