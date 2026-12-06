/* plusra1n-noop: stands in for an iOS 17 boot task that the first storage boots must not run (INSTALL_PLAN.md W3/F0):
   data-volume mounts, keybag, data protection, fsck, obliteration, accessory/software-update early boot, the NVRAM
   auto-boot write. Exits 0 so launchd's RequireSuccess is met. Writes nothing. */
int main(void) { return 0; }
