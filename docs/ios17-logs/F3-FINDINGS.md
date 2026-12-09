# F3-noSEP: why backboardd (and the UI) is stuck -- 2026-12-07 ~10:30 ET, live phone, iOS 17.7.11 21H461 on disk1s8

Verdict: a deadlock chain rooted in a missing /private/var/keybags on the RAM /var.

1. Boot task `usermanagerd --init` (pid 15) creates the kernel personas but cannot save them:
   "Failed to atomically write /private/var/keybags/persona.kb: open_dprotected_np(...persona.kb.writing) failed: [2: ENOENT]"
   (also usersession.kb). /private/var/keybags does not exist (`ls: /private/var/keybags: No such file or directory`).
   Stock: keybagd's "keybag" boot task mkdirs keybags while saving the SEP system bag; SEP-less it never gets there,
   and the system volume's /private/var skeleton (copied by plusra1n-earlyboot) has no keybags dir.
2. Daemon usermanagerd (`-t 15`) reads persona.kb -> ENOENT -> SIGABRT "Daemon failed to load persona manifest" (17+ times, throttled 640 s).
3. containermanagerd[71] listener thread is blocked forever in -[MCMClientConnection rebootContainerManagerSetup] ->
   MCMContainerMigrator performSynchronousBuildUpgradeMigration -> MCMUserIdentityCache _refreshFromUserManagementIfNecessary ->
   UserManagement -> NSXPC sync send to usermanagerd (turnstile: blocked on task pid 1 = launchd holding the never-served port).
4. Every xpcproxy that execs a sandboxed daemon is stuck *inside the kernel exec*: kernel LRs
   0xfffffff006a38080/0x6a398c0/0x6a2c000 = com.apple.security.sandbox __TEXT_EXEC (MAC exec hook) waiting PortReceive,
   turnstile inheritor = containermanagerd tid 757. Stackshot shows both the old task (pid N) and the half-built exec image (pid -N).
   21 services: backboardd[64], lockdown[78], cfprefsd system[97] + user[98], CommCenter, bluetoothd, locationd, sharingd, ...
   This is also why `ps`/`launchctl list` hang (KERN_PROCARGS2 on a mid-exec proc).
5. SpringBoard[33] (xpcproxy elided, so it did exec) is alive (taskinfo: run time 1177 s, 2 threads, 1.75 MB footprint, 0.4 s CPU)
   but its main thread is blocked in _SBSystemAppMain -> BaseBoard sbDefaults_getBool -> NSUserDefaults boolForKey ->
   CFPREFERENCES_IS_WAITING_FOR_SYSTEM_AND_USER_CFPREFSDS -> xpc sync send to cfprefsd (which is stuck in step 4).

Fix (smallest): plusra1n-earlyboot.c, after copy_tree: mkdirat(var, "keybags", 0700); fchownat(var,"keybags",0,0,0).
