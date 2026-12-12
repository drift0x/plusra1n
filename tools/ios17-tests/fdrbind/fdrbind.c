/* fdrbind: give iOS 17 the phone's own factory data the way iOS's mount phase does (78-baseband-plan.md section 35).
   Stock /sbin/mount (21H461) bind-mounts the Hardware volume's FactoryData/System/Library/Caches/com.apple.factorydata
   onto /System/Library/Caches/com.apple.factorydata with mount("bindfs", dest, MNT_RDONLY|MNT_NOSUID|MNT_NODEV|
   MNT_DONTBROWSE, source); libamsupport (AMFDRDataLocalCopy) reads only the destination. plusra1n-earlyboot replaces that
   mount phase, so on our boots the folder is the empty one from the system image and every factory-data read fails.
   This does only that one read-only bind mount, and only from the read-only Hardware volume at /private/var/hardware.
   Needs com.apple.private.bindfs-allow (the kernel refuses bindfs without it: EPERM). Writes nothing. Exit 0 = mounted (or already mounted). */
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/param.h>

#define SOURCE "/private/var/hardware/FactoryData/System/Library/Caches/com.apple.factorydata"
#define DEST "/System/Library/Caches/com.apple.factorydata"

int main(void) {
    struct statfs fs;
    if (statfs(DEST, &fs) == 0 && strcmp(fs.f_fstypename, "bindfs") == 0) {
        printf("ALREADY %s from %s\n", fs.f_mntonname, fs.f_mntfromname);
        return 0;
    }
    if (statfs(SOURCE, &fs) != 0) { printf("NOSOURCE errno=%d (mount the Hardware volume read-only first)\n", errno); return 2; }
    if (strcmp(fs.f_fstypename, "apfs") != 0 || strcmp(fs.f_mntonname, "/private/var/hardware") != 0 || !(fs.f_flags & MNT_RDONLY)) {
        printf("REFUSED source is %s on %s (ro=%d), not the read-only Hardware volume\n", fs.f_fstypename, fs.f_mntonname,
               !!(fs.f_flags & MNT_RDONLY));
        return 3;
    }
    int rc = mount("bindfs", DEST, MNT_RDONLY | MNT_NOSUID | MNT_NODEV | MNT_DONTBROWSE, (void *)SOURCE);
    int err = rc ? errno : 0;
    printf("MOUNT rc=%d errno=%d\n", rc, err);
    if (rc == 0 && statfs(DEST, &fs) == 0)
        printf("NOW %s on %s from %s ro=%d\n", fs.f_fstypename, fs.f_mntonname, fs.f_mntfromname, !!(fs.f_flags & MNT_RDONLY));
    return rc ? 1 : 0;
}
