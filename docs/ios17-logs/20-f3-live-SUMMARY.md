# F3 live keybags test, 2026-12-07 10:48-10:59 ET (phone clock = PST, 3h behind)
Result: PARTIAL. Link 1 of the deadlock is fixed live; link 2 (AppleSEPKeyStore) now blocks. No UI.

- /private/var/keybags: created (phone has no mkdir binary; made via sftp mkdir+chmod 700+chown/chgrp 0 -> drwx------ root:wheel).
- usermanagerd --init rc=0; wrote persona.kb (291 B, valid bplist, generation 1) and usersession.kb (892 B).
  kpersona_alloc errors EEXIST(17) are expected (kernel personas already made by boot-time init).
  "atomic swap [45 Operation not supported]" on rewrite of usersession.kb/persona.kb (RAM fs lacks renamex RENAME_SWAP) - files still exist and load.
- launchd respawned usermanagerd[542] at 07:53:07 (phone) after its 1200 s throttle: "Loaded persona manifest version 1, generation 1", stays running (no crash).
- Still stuck: backboardd[64], lockdown[78], cfprefsd system[97]/user[98] remain xpcproxy (no new launchd lines); ps -p 64/78/97/98 and ps -ax still hang; SpringBoard[33] ps ok.
- New stackshot (20-f3-live-10-stackshot.buf, 07:57:51 phone): containermanagerd[71] tid 836 left usermanagerd wait, now in
  _containermanagerd_keybagd_notification_callback -> MobileKeyBag _get_device_lock_state -> AppleKeyStore _copy_aks_client_connection -> IOServiceOpen
  -> kernel blocks on KernelMutex owned by tid 144 'thread call kernel #1' stuck inside AppleSEPKeyStore (called from AppleMobileFileIntegrity +0xe65c/+0x1d48).
  tid 144 stack identical to the pre-test stackshot: it has been stuck since boot (SEP-less wait). xpcprocs still wait on containermanagerd.
