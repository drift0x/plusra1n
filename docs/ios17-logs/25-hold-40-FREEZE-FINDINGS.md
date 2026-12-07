# Why backboardd/cfprefsd "freeze" (25-hold boot, live 12:47-13:05 ET)
PROVEN
- /private/var tmpfs (earlyboot mount_tmpfs -s 128m) is 100% full: 131072/131072 KB.
- 121,309,531 B in /private/var/db/uuidtext/dsc/AE9C97920FBA3A37A5634137FDF02B20, written by logd (_logd) 09:47:44-09:47:46 PST, 9-11 s after launchd start (.migrated 09:47:43).
- After that: logd "assertion failed ... 0x1c" every ~30 s; launchd.log stops at 09:50:15 (coresymbolicationd pid 370 shown in xpcproxy, but pid 370 no longer exists -> its exit never logged); tar on phone: "No space left on device".
- Manual exec as root from SSH: /usr/sbin/cfprefsd daemon -> exec OK, kept running (>16 s). /usr/libexec/backboardd -> exec OK, died SIGTRAP <1 s (no crash report; ReportCrash can't write). => exec/AMFI/sandbox/container resolution of these binaries does NOT hang in the steady state.
- xpcproxy is slow for sandboxed+container daemons during the boot storm: lockdownd 30 s (09:47:41->09:48:11), mobileactivationd 14 s; both then ran. On 23-fast boot SSH died 13 s into backboardd/lockdownd xpcproxy, so "stuck forever" was never actually observed.
- launchd log has no gap in 09:47:40-09:48:40 (40 lines/s) while SSH was dead 09:47:25..09:48:26 -> not a whole-kernel freeze.
- boot-args seen by launchd include "cpus=1 wfi=0" (from the iBEC patch set), i.e. one CPU.
- backboardd launchd entry has _Conclave=com.apple.backboardd.conclave + entitlement com.apple.private.exclaves.conclave-host; cfprefsd has com.apple.security.system-groups; backboardd has system-container.
- ps -ax hangs (killed at 8 s) but ps -p N works for every pid; launchctl print/list -> "141: Reentrancy avoided".
INFERRED
- SSH-dead window = CPU starvation on cpus=1 during earlyboot copy + ~100-daemon spawn storm + logd's 121 MB copy.
- With /var full from +11 s, cfprefsd (writes plists), containermanagerd (creates containers), keybag/usermanager paths hit ENOSPC; everything waiting on cfprefsd then blocks -> the "freeze" on earlier boots.
- unified log could not be decoded (log show SIGTRAP on the partial archive).
