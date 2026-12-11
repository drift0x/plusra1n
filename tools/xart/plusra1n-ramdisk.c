/*
 * plusra1n-ramdisk: the guarded RAM-disk helper for serving xART from RAM on the iOS 17 storage boot
 * (docs/ios17-logs/76-sep-xart-plan.md, step 3d). On that boot the phone's NVMe volumes are disk nodes too, so a typed
 * disk number could land on real storage. This helper never takes a disk number. It finds the RAM disk through IOKit:
 *
 *   - a whole, writable IOMedia whose Size is exactly the size given;
 *   - with an IOHDIXController ancestor (an hdik disk image);
 *   - and with no PCI / NVMe ancestor (the phone's storage).
 *
 * Exactly one such disk must exist. Modes:
 *   resolve <bytes>          print its BSD name (diskN); nothing is opened or written
 *   write <bytes> <image>    copy <image> (exactly <bytes> long) onto it, then read it back and compare
 *
 * write opens /dev/rdiskN, then checks the open descriptor (fstat st_rdev) against the IOKit media's BSD Major/Minor
 * and re-runs every check on that media, so the bytes go to the checked device and nothing else. Exit 0 = done;
 * any refusal prints "REFUSED: ..." and exits 2; an I/O error exits 3.
 *
 * Build: xcrun --sdk iphoneos clang -arch arm64 -framework IOKit -framework CoreFoundation, signed with
 * ramdisk-entitlements.plist. -DPLUSRA1N_RAMDISK_TEST builds the Mac unit test of the decision rule instead.
 */
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <unistd.h>

#include "ramdisk-iokit.h"

#ifdef PLUSRA1N_RAMDISK_TEST
#define CHECK(cond) do { if (!(cond)) { printf("FAIL line %d\n", __LINE__); return 1; } } while (0)
int main(void)
{
    struct candidate ok = {1, 1, 1, 0, 33554432, "disk3"};
    CHECK(refusal(&ok, 33554432) == NULL);
    struct candidate c = ok; c.has_forbidden = 1; CHECK(refusal(&c, 33554432) != NULL);
    c = ok; c.has_hdix = 0; CHECK(refusal(&c, 33554432) != NULL);
    c = ok; c.size = 1000204886016LL; CHECK(refusal(&c, 33554432) != NULL);
    c = ok; c.writable = 0; CHECK(refusal(&c, 33554432) != NULL);
    c = ok; c.whole = 0; CHECK(refusal(&c, 33554432) != NULL);
    c = ok; strcpy(c.bsd, "disk3s1"); CHECK(refusal(&c, 33554432) != NULL);
    c = ok; strcpy(c.bsd, "rdisk3"); CHECK(refusal(&c, 33554432) != NULL);
    c = ok; strcpy(c.bsd, "disk"); CHECK(refusal(&c, 33554432) != NULL);
    c = ok; strcpy(c.bsd, "disk12"); CHECK(refusal(&c, 33554432) == NULL);
    c = ok; c.size = 33554432 + 4096; CHECK(refusal(&c, 33554432) != NULL);
    c = ok; c.has_hdix = 1; c.has_forbidden = 1; CHECK(refusal(&c, 33554432) != NULL);
    /* The volume rule (plusra1n-sep step 3), on the names the phone really gives (S1 boot 2026-12-11: disk5s1). */
    struct candidate vol = {0, 1, 1, 0, 33554432, "disk5s1"};
    CHECK(volume_refusal(&vol, 33554432) == NULL);
    c = vol; strcpy(c.bsd, "disk1s1"); CHECK(volume_refusal(&c, 33554432) == NULL);
    c = vol; strcpy(c.bsd, "disk12s34"); CHECK(volume_refusal(&c, 33554432) == NULL);
    c = vol; c.size = 33554432 - 4096; CHECK(volume_refusal(&c, 33554432) == NULL);
    const char *bad[] = {"disk5", "disks1", "disk5s", "disk5s1s2", "disk5x1", "rdisk5s1", "dis5s1", "disk", "", NULL};
    for (int i = 0; bad[i]; i++) { c = vol; strcpy(c.bsd, bad[i]); CHECK(volume_refusal(&c, 33554432) != NULL); }
    c = vol; c.whole = 1; CHECK(volume_refusal(&c, 33554432) != NULL);
    c = vol; c.writable = 0; CHECK(volume_refusal(&c, 33554432) != NULL);
    c = vol; c.has_hdix = 0; CHECK(volume_refusal(&c, 33554432) != NULL);
    c = vol; c.has_forbidden = 1; CHECK(volume_refusal(&c, 33554432) != NULL);
    c = vol; c.size = 33554432 + 4096; CHECK(volume_refusal(&c, 33554432) != NULL);
    c = vol; c.size = -1; CHECK(volume_refusal(&c, 33554432) != NULL);
    printf("OK\n");
    return 0;
}
#else
static int refuse(const char *why)
{
    printf("REFUSED: %s\n", why);
    return 2;
}

int main(int argc, char **argv)
{
    if (argc < 3 || (strcmp(argv[1], "resolve") && strcmp(argv[1], "write")) || (!strcmp(argv[1], "write") && argc != 4))
        return refuse("usage: plusra1n-ramdisk resolve <bytes> | write <bytes> <image>");
    char *end = NULL;
    long long want = strtoll(argv[2], &end, 10);
    if (!end || *end || want <= 0 || want > (256LL << 20) || want % 4096) return refuse("size must be 4 KiB-aligned, at most 256 MiB");
    const char *why = NULL;
    struct candidate c;
    io_object_t media = find_ram_disk(want, &why, &c);
    if (!media) return refuse(why);
    long long major = number_property(media, "BSD Major"), minor = number_property(media, "BSD Minor");
    if (!strcmp(argv[1], "resolve")) {
        printf("%s\n", c.bsd);
        IOObjectRelease(media);
        return 0;
    }

    int image = open(argv[3], O_RDONLY);
    struct stat is;
    if (image < 0 || fstat(image, &is) != 0 || !S_ISREG(is.st_mode) || is.st_size != want) {
        IOObjectRelease(media);
        return refuse("the image is not a regular file of exactly that size");
    }
    char path[64];
    snprintf(path, sizeof path, "/dev/r%s", c.bsd);
    int disk = open(path, O_RDWR);
    struct stat ds;
    if (disk < 0 || fstat(disk, &ds) != 0 || !S_ISCHR(ds.st_mode)) {
        IOObjectRelease(media);
        return refuse("cannot open the RAM disk's raw node");
    }
    /* The open descriptor must be the checked media: same BSD major/minor, and the media still passes every check. */
    struct candidate again;
    describe(media, &again);
    if (major < 0 || minor < 0 || (long long)major(ds.st_rdev) != major || (long long)minor(ds.st_rdev) != minor
        || refusal(&again, want) != NULL || strcmp(again.bsd, c.bsd) != 0) {
        IOObjectRelease(media);
        return refuse("the opened node is not the checked RAM disk");
    }
    IOObjectRelease(media);

    static char buf[1 << 20], back[1 << 20];
    long long done = 0;
    while (done < want) {
        ssize_t n = pread(image, buf, sizeof buf, done);
        if (n <= 0 || pwrite(disk, buf, n, done) != n) { printf("ERROR: write at %lld: %s\n", done, strerror(errno)); return 3; }
        done += n;
    }
    if (fsync(disk) != 0) { printf("ERROR: fsync: %s\n", strerror(errno)); return 3; }
    for (done = 0; done < want;) {
        ssize_t n = pread(image, buf, sizeof buf, done);
        if (n <= 0 || pread(disk, back, n, done) != n || memcmp(buf, back, n) != 0) {
            printf("ERROR: read-back differs at %lld\n", done);
            return 3;
        }
        done += n;
    }
    printf("WROTE %lld bytes to %s (read back equal)\n", want, c.bsd);
    return 0;
}
#endif
