# 21-aks boot (DFU #2 verified 11:39:20 ET) — aks-endpoint=0 + earlyboot keybags
PROVEN
- BOOT IOS17 rc=0; USB timeline: +0 Recovery, +2 none, +25 iOS; SSH OK (same as the 2c6598b boot). Log 21-aks-08-boot-ios17.log.
- 11:40:16-17 ET over SSH (21-aks-09-post-01.txt):
  kern.bootargs = "... -v cpus=1 wfi=0       wdt=-1 ioimageloader.debug.csr-access=1 aks-endpoint=0"
  /private/var/keybags exists drwx------ root:wheel, created 08:40 PST by earlyboot (no manual mkdir);
  persona.kb (727 B) and usersession.kb (892 B) already written by usermanagerd at 08:40.
- The owner's screen photo (11:45): repeating "SEP is not booted. AKS request is not processed", "sep_endpoint() failed to initialize",
  "no sks endpoint to send to", "operation failed (sel: 7/17/35/31 ret: e00002d8)" -> AppleSEPKeyStore fast path is taken.
- From ~11:40:30 ET dropbear stopped answering: TCP+usbmux connect OK, no SSH banner even with a 90 s timeout (tried 11:40-11:46,
  ports 2230 and a fresh own iproxy 2231). Phone still enumerated on USB as serial plusra1n-ios17.
NOT OBTAINED (SSH dead): backboardd/lockdownd/cfprefsd/containermanagerd/usermanagerd/SpringBoard states, kernel-log rate, stackshot.
INFERRED (unproven): AKS error spam printed synchronously to the -v framebuffer console (and/or a userland retry loop on sel 7/17/35/31)
  is starving the system, or a new hang blocks dropbear's fork/exec. persona.kb size 727 vs 291 B suggests usermanagerd got further.
