# 24-stack single-session capture — 2026-12-07 (phone PST = ET-3h). Bundle = 39b5be6 (no -v, aks-endpoint=0, keybags).
Pre: sync verify 8/8 OK, bundle identical, plan OK. spindump: /usr/sbin/spindump present (rootfs, unsandboxed: entitlements com.apple.private.stackshot, no seatbelt profile).
 Args: -noIPC -notarget 1 100 -stackshotsOnly -noProcessingWhileSampling -noSymbolicate -noBulkSymbolication -noText -o /private/var/tmp/s24.spindump (parsed OK by Mac spindump).
First attempt 12:17: my tool call was aborted by the harness during `gaster pwn`; the phone was left in a half-exploited DFU (irecovery hung, then Recovery). No harm; the owner re-entered DFU.
Detached runner (PID 76469): DFU 12:22:18, BOOT IOS17 rc=0, USB +0 Recovery, +2 none, +21 iOS, engine SSH OK 12:22:55.
Single session opened 12:22:56; phone printed "T0 09:23:14 PST" (spindump started) and then NOTHING — not even the in-session 25 s timer line.
 => phone userspace stopped executing between 09:23:14 and ~09:23:39 (12:23:14-39 ET), ~19-44 s after SSH answered. 0 bytes of spindump; no launchd tail; no install verify.
Session killed by my 75 s cap 12:24:11. Real SSH check 12:25:14: banner timeout. Phone still on USB (plusra1n-ios17).
Death-logging flaw: my nc banner checks returned immediately (BSD nc quits on stdin EOF) — those "NO banner" lines are not valid evidence.
