/* plusra1n-bbfs: serves the cellular modem's own file system from RAM on the iOS 17 storage boot
   (docs/ios17-logs/78-baseband-plan.md). launchd runs it as the `finish-obliteration` boot task (stock: mobile_obliterator,
   never wanted on these boots): after data-protection (plusra1n-sep) and before keybag, usermanagerd and every
   LaunchDaemon, so it is in place before CommCenter and the modem manager start.

   The modem keeps its file system (bbfs/efs1.bin, an encrypted IMGEFS1 image) on the phone's Baseband Data volume,
   normally mounted at /private/var/wireless/baseband_data. Our boots never mount that volume (every NVMe container stays
   read-only, H6). Instead this program copies the verified backup of that file (read only on the iOS 16 ramdisk and
   installed on disk1s8 root-only by install17 patches) into the RAM /private/var, with the owner and modes the phone had:
     /private/var/wireless/baseband_data/bbfs            0710 _wireless:_wireless
     /private/var/wireless/baseband_data/bbfs/backup     0700 _wireless:_wireless
     /private/var/wireless/baseband_data/bbfs/efs1.bin   0600 _wireless:_wireless
   Whatever the modem writes later stays in RAM and is gone at the next boot; the real volume is never touched.

   Without the boot-arg plusra1n-modem=1 it does nothing and exits 0 (every other storage boot). Gates, all before any
   write: RAM tmpfs /private/var; nothing mounted on baseband_data; baseband_data is the skeleton's empty _wireless
   folder; iOS 17's modem firmware is held aside (/usr/standalone/update/Mav13.Release.bbfw absent, the held copy hashing
   to the pin), so no path on the phone has a firmware image to flash; the source copy hashes to the pin.
   Never: a mount, NVRAM, the Baseband Data volume, the firmware file, any path outside the RAM /private/var. Exits 0
   always (a refusal only means the modem boots without its file system). Log: /private/var/log/plusra1n-bbfs.log. */
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/sysctl.h>
#include <time.h>
#include <unistd.h>
#include <CommonCrypto/CommonDigest.h>

#ifndef PLUSRA1N_EFS_SHA256
#error PLUSRA1N_EFS_SHA256 (the verified modem file-system backup) must be defined at build time
#endif
#ifndef PLUSRA1N_MODEM_FW_SHA256
#error PLUSRA1N_MODEM_FW_SHA256 (iOS 17's Mav13.Release.bbfw) must be defined at build time
#endif

#define GATE_ARG "plusra1n-modem=1"
#define VAR "/private/var"
#define BASEBAND_DATA VAR "/wireless/baseband_data"
#define BBFS BASEBAND_DATA "/bbfs"
#define BACKUP BBFS "/backup"
#define EFS BBFS "/efs1.bin"
#define SOURCE "/usr/local/share/plusra1n/bbfs/efs1.bin"     /* boot17.BBFS_SHARE */
#define MODEM_FW "/usr/standalone/update/Mav13.Release.bbfw" /* boot17.MODEM_FIRMWARE */
#define MODEM_FW_HELD MODEM_FW ".plusra1n-held"
#define LOG VAR "/log/plusra1n-bbfs.log"
#define EFS_SIZE 1048576
#define WIRELESS_ID 25                                        /* _wireless uid and gid (21H461 /etc/passwd, /etc/group) */

static int log_fd = -1;

static void say(const char *fmt, ...)
{
    char line[512];
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(line, sizeof line - 1, fmt, ap);
    va_end(ap);
    if (n < 0) return;
    if (n > (int)sizeof line - 2) n = (int)sizeof line - 2;
    line[n++] = '\n';
    int fd = open("/dev/console", O_WRONLY | O_NOCTTY);
    if (fd >= 0) { write(fd, "plusra1n-bbfs: ", 15); write(fd, line, (size_t)n); close(fd); }
    if (log_fd >= 0) { write(log_fd, line, (size_t)n); fsync(log_fd); }
}

static int boot_arg_present(const char *word)
{
    char args[1024] = {0};
    size_t len = sizeof args - 1;
    if (sysctlbyname("kern.bootargs", args, &len, NULL, 0) != 0) return 0;
    size_t wl = strlen(word);
    for (char *p = args; (p = strstr(p, word)); p += wl)
        if ((p == args || p[-1] == ' ') && (p[wl] == ' ' || p[wl] == 0)) return 1;
    return 0;
}

static int sha256_fd(int fd, char hex[65], long long *size)
{
    CC_SHA256_CTX ctx;
    CC_SHA256_Init(&ctx);
    unsigned char buf[65536];
    long long total = 0;
    ssize_t n;
    if (lseek(fd, 0, SEEK_SET) != 0) return -1;
    while ((n = read(fd, buf, sizeof buf)) > 0) { CC_SHA256_Update(&ctx, buf, (CC_LONG)n); total += n; }
    if (n < 0) return -1;
    unsigned char md[CC_SHA256_DIGEST_LENGTH];
    CC_SHA256_Final(md, &ctx);
    for (int i = 0; i < CC_SHA256_DIGEST_LENGTH; i++) snprintf(hex + 2 * i, 3, "%02x", md[i]);
    if (size) *size = total;
    return 0;
}

static int sha256_path(const char *path, char hex[65], long long *size)
{
    int fd = open(path, O_RDONLY | O_NOFOLLOW);
    if (fd < 0) return -1;
    struct stat st;
    int rc = (fstat(fd, &st) == 0 && S_ISREG(st.st_mode)) ? sha256_fd(fd, hex, size) : -1;
    close(fd);
    return rc;
}

/* 1 something is mounted on `dir`, 0 nothing, -1 cannot list. */
static int mounted_on(const char *dir)
{
    struct statfs *mounts = NULL;
    int n = getmntinfo(&mounts, MNT_NOWAIT);
    if (n <= 0) return -1;
    for (int i = 0; i < n; i++)
        if (!strcmp(mounts[i].f_mntonname, dir)) return 1;
    return 0;
}

/* 1 empty directory, 0 not empty, -1 cannot read. */
static int dir_empty(const char *path)
{
    DIR *d = opendir(path);
    if (!d) return -1;
    struct dirent *e;
    int empty = 1;
    while ((e = readdir(d)))
        if (strcmp(e->d_name, ".") && strcmp(e->d_name, "..")) { empty = 0; break; }
    closedir(d);
    return empty;
}

/* All gates, in order. NULL = passed. Writes nothing. */
static const char *gates(void)
{
    struct statfs fs;
    if (statfs(VAR, &fs) != 0 || strcmp(fs.f_fstypename, "tmpfs")) return VAR " is not the RAM tmpfs";
    int on = mounted_on(BASEBAND_DATA);
    if (on != 0) return on < 0 ? "cannot list mounts" : "something is mounted on " BASEBAND_DATA;
    struct stat st;
    if (lstat(BASEBAND_DATA, &st) != 0 || !S_ISDIR(st.st_mode)) return BASEBAND_DATA " is not a folder (no skeleton?)";
    if (st.st_uid != WIRELESS_ID || st.st_gid != WIRELESS_ID) return BASEBAND_DATA " is not _wireless's folder";
    if (statfs(BASEBAND_DATA, &fs) != 0 || strcmp(fs.f_fstypename, "tmpfs")) return BASEBAND_DATA " is not in the RAM tmpfs";
    if (dir_empty(BASEBAND_DATA) != 1) return BASEBAND_DATA " is not empty";
    /* The firmware block: no image at the path an updater would use, and the held copy is iOS 17's own file. */
    if (lstat(MODEM_FW, &st) == 0 || errno != ENOENT) return MODEM_FW " is present: the firmware block is not in place";
    char hex[65];
    long long size = 0;
    if (sha256_path(MODEM_FW_HELD, hex, &size) != 0 || strcmp(hex, PLUSRA1N_MODEM_FW_SHA256) != 0)
        return "the held firmware copy " MODEM_FW_HELD " is missing or not the pinned file";
    if (sha256_path(SOURCE, hex, &size) != 0 || strcmp(hex, PLUSRA1N_EFS_SHA256) != 0 || size != EFS_SIZE)
        return "the modem file-system copy on disk1s8 is missing or does not hash to the pinned backup";
    return NULL;
}

static int make_dir(const char *path, mode_t mode)
{
    if (mkdir(path, 0700) != 0) return -1;
    if (chown(path, WIRELESS_ID, WIRELESS_ID) != 0 || chmod(path, mode) != 0) return -1;
    return 0;
}

static int stop(const char *why)
{
    say("REFUSED: %s. The modem boots without its file system; nothing was written outside RAM.", why);
    return 0;
}

int main(void)
{
    if (!boot_arg_present(GATE_ARG)) return 0;      /* every other storage boot: exactly plusra1n-noop */
    log_fd = open(LOG, O_WRONLY | O_CREAT | O_APPEND | O_NOFOLLOW, 0644);
    say("start (%ld)", (long)time(NULL));
    const char *refused = gates();
    if (refused) return stop(refused);
    say("gates passed: RAM " VAR ", nothing mounted on baseband_data, empty _wireless folder, firmware held aside, "
        "source copy hashes to the pin");
    if (make_dir(BBFS, 0710) != 0) return stop("could not make " BBFS);
    if (make_dir(BACKUP, 0700) != 0) return stop("could not make " BACKUP);
    int src = open(SOURCE, O_RDONLY | O_NOFOLLOW);
    int dst = open(EFS, O_RDWR | O_CREAT | O_EXCL | O_NOFOLLOW, 0600);
    if (src < 0 || dst < 0) {
        if (src >= 0) close(src);
        if (dst >= 0) close(dst);
        return stop("cannot open the source copy or create " EFS);
    }
    unsigned char buf[65536];
    ssize_t n;
    long long copied = 0;
    while ((n = read(src, buf, sizeof buf)) > 0) {
        if (write(dst, buf, (size_t)n) != n) { n = -1; break; }
        copied += n;
    }
    close(src);
    char hex[65];
    long long size = 0;
    int ok = n == 0 && copied == EFS_SIZE && fsync(dst) == 0 && fchown(dst, WIRELESS_ID, WIRELESS_ID) == 0
             && fchmod(dst, 0600) == 0 && sha256_fd(dst, hex, &size) == 0 && size == EFS_SIZE
             && !strcmp(hex, PLUSRA1N_EFS_SHA256);
    close(dst);
    if (!ok) {
        unlink(EFS);
        return stop("the RAM copy did not read back as the pinned backup (removed)");
    }
    say("modem file system in RAM: " EFS " (%lld bytes, sha256 %.16s…, 0600 _wireless); backup/ empty", size, hex);
    return 0;
}
