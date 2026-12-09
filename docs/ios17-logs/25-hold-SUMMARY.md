# 25-hold: backboardd + both cfprefsd held back (Mon Dec 7 2026, ET)
- Revert of -v drop (box 1cca108): ios17_storage_remove_boot_args gone from both target.json; iBEC 5f24ce20... == 22-aks (-v + aks-endpoint=0) build.
- Hold-back (box 3c9b991, e41459c, 6b038a3): phone's /mnt8/System/Library/xpc/launchd.plist(.orig, 1639964 B) -> Disabled=true on
  backboardd, cfprefsd.xpc.daemon, cfprefsd.xpc.daemon.system; nothing else differs (560 daemons). Re-encoded 886846 B, ad hoc
  detached sig 4K pages (7197 B), cdhash 50199f182d3d4c41e2503960114e26a90ffcf927 in trust cache. Originals: launchd.plist.orig / .sig.orig.
- Sync verify 8/8 OK; tests 636: 2 errors = missing .gitignore / docs json in the Mac working copy (not a git checkout), unrelated.
- sshrd boot OK; install17 patches rc=0; install17 check rc=0 (sizes match, hold-back cache in place).
- build ios17 --replace rc=0, TC 2589 entries; boot_args "... -v ... aks-endpoint=0"; plan rc=0.
- Bundle: devicetree/iBSS/kernelcache/sep unchanged; iBEC 5f24ce20; trustcache 8e98b88b (was 13dba63d: + cache cdhash).

## DFU #2 boot (12:46 ET)
- DFU confirmed 12:46:37; boot rc=0 12:47:21; USB +0 Recovery, +2 none, +25 iOS; SSH OK 12:47:22.
- SSH: alive +1s/+4s, DEAD +12..+61s (banner timeout), ALIVE again +65s and stayed alive through 12:51:44 ET (~4.5 min) — no further deaths.
- Proven (launchd.log): no service/state line for backboardd or either cfprefsd; 0 mentions of backboardd; cfprefsd lookups fail "No such process".
- Proven: lockdownd running 09:48:11 PST (was stuck xpcproxy before); mobileactivationd running; usermanagerd, keybagd, containermanagerd.system, runningboardd, configd running.
- Proven: SpringBoard crashed 8x (SIGTRAP, ~200-300 ms each) then pid 175 running since 09:48:31 PST with no exit logged up to 09:51:44.
- Still failing: cryptexd SIGSEGV loop (10x, throttled); chronod SIGTRAP loop. Log goes quiet after 09:50:15.
- Tooling limits: ps returns nothing (rc 1); launchctl print/list -> "141: Reentrancy avoided"; no sort/uniq on phone.
