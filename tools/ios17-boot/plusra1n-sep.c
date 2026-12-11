/* plusra1n-sep: starts the phone's own Secure Enclave on the iOS 17 storage boot with xART served from RAM
   (docs/ios17-logs/77-sep-storage-plan.md; plan 76 R1-e3). launchd runs it as the `data-protection` boot task, the slot
   where stock iOS runs init_data_protection: after mount-phase-1 (plusra1n-earlyboot: RAM /private/var, SSH) and before
   the keybag and usermanagerd boot tasks and before any LaunchDaemon (SpringBoard, keybagd, containermanagerd).

   What it does, each step only after the one before passed:
     0. gates: boot-arg plusra1n-sep=1; a once-per-boot O_EXCL marker; the SEP node and its xART child in the devicetree
        (NOSEP-1 off); nothing mounted on /private/xarts; Preboot not mounted (else init_data_protection loads its own
        sepOS); AppleSEPManager matched and sep-booted = No; no disk image attached yet; the pinned sepOS and gigalocker copies on
        disk1s8 hash right; the host UUID names the gigalocker.
     1. hdik -nomount ram://65536: a 32 MiB RAM disk with no backing file.
     2. the RAM disk is found through IOKit (tools/xart/ramdisk-iokit.h: writable, exactly 32 MiB, under
        IOHDIXController, nothing PCI/NVMe above it). A disk number is never typed or guessed.
     3. newfs_apfs -v xART on that disk; the one new volume is found the same way.
     4. mount_apfs -o nosuid,nodev <volume> /private/xarts, read-write on its first and only mount (the kernel's H6R
        stage lets a RAM container mount read-write; every NVMe container stays read-only under H6).
     5. byte copy of the gigalocker into /private/xarts/<UUID>.gl, 0600 root, fsync, read back and hashed.
     6. /usr/libexec/init_data_protection (seputil, gl_init without create: hands the kernel /private/xarts/<UUID>.gl),
        then /usr/libexec/seputil --load <pinned sepOS>, only if init_data_protection exited 5 with the Preboot-lookup
        failure line and both gigalocker lines (exit 0 would mean it loaded a sepOS itself).
     7. confirms the SEP is up and leaves a marker in /private/var/db/plusra1n (not /var/run, which the stock
        dirs_cleaner boot task wipes). S1 (aks-endpoint=0 kept, AKS never talks to the SEP): sep-booted = Yes. S2: the
        aks-ready.h rule (sep-booted, the AppleKeyStore service, the sep-endpoint,sks nub and AKS's own "negotiated"
        kernel-log line), up to 30 s.
   Never: a disk number, another seputil option, a second gigalocker-init, an unmount, NVRAM, Effaceable, the real xART
   (disk1s3) or Preboot. Everything it writes is in RAM. Exits 0 always (the boot task has RequireSuccess): a refusal
   only means the boot goes on without the SEP. Progress goes to /dev/console and /private/var/log/plusra1n-sep.log. */
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <spawn.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/sysctl.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#include <CommonCrypto/CommonDigest.h>

#include "../xart/ramdisk-iokit.h"
#include "sep-init-rule.h"
#include "aks-ready.h"

extern char **environ;

/* Pinned at build time by boot17.build_programs (the verified xART backup and the phone's own captured sepOS). */
#ifndef PLUSRA1N_GL_NAME
#error PLUSRA1N_GL_NAME (the gigalocker file name, <UUID>.gl) must be defined at build time
#endif
#ifndef PLUSRA1N_GL_SHA256
#error PLUSRA1N_GL_SHA256 must be defined at build time
#endif
#ifndef PLUSRA1N_SEPOS_SHA256
#error PLUSRA1N_SEPOS_SHA256 must be defined at build time
#endif

#define SHARE "/usr/local/share/plusra1n/sep"
#define GL_SOURCE SHARE "/" PLUSRA1N_GL_NAME
#define SEPOS SHARE "/sep-firmware.img4"
#define XARTS "/private/xarts"
#define PREBOOT "/private/preboot"
#define GL_TARGET XARTS "/" PLUSRA1N_GL_NAME
#define LOG "/private/var/log/plusra1n-sep.log"
#define DMESG_COPY "/private/var/log/plusra1n-sep-dmesg.txt"   /* kernel log as plusra1n-sep starts (H6 line) */
#define MSGBUF_BYTES 1048576
#define HANG_SPINDUMP "/private/var/log/plusra1n-sep-hang.spindump"
/* Markers live in /private/var/db/plusra1n, not /var/run: the stock dirs_cleaner boot task (after usermanagerd) wipes
   /var/run (seputil verifier). Both are diagnostics plus the once-per-boot guard; plusra1n-keybag gates on the live SEP. */
#define MARKS "/private/var/db/plusra1n"
#define ONCE MARKS "/plusra1n-sep.once"     /* O_EXCL marker: this sequence runs at most once per boot */
#define SEP_UP MARKS "/plusra1n-sep.up"     /* "sep" (S1: sep-booted) or "sks" (S2: aks-ready.h passed) */
#define RAM_SECTORS 65536
#define RAM_BYTES (RAM_SECTORS * 512LL)
#define GL_SIZE (6 * 1024 * 1024)
#define UF_COMPRESSED_FLAG 0x20
#define GATE_ARG "plusra1n-sep=1"
#define AKS_FAST_FAIL "aks-endpoint=0"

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
    if (fd >= 0) { write(fd, "plusra1n-sep: ", 14); write(fd, line, (size_t)n); close(fd); }
    if (log_fd >= 0) { write(log_fd, line, (size_t)n); fsync(log_fd); }
}

static int run(const char *path, char *const argv[], int seconds);

/* A step hit its time limit: keep a stackshot (RAM /private/var/log) of where everything waits, once per boot. This is the
   hang skeptic's stop rule (77-sep-storage-plan.md 4.3): on S2 a gated AKS call could block the very RAM-xART step that
   would start the SEP. spindump has its own 60 s limit and is never waited on longer. */
static void hang_evidence(const char *what)
{
    static int taken;
    if (taken++) return;
    say("HANG: %s hit its time limit; stackshot to " HANG_SPINDUMP, what);
    char *argv[] = {"spindump", "-noIPC", "-notarget", "1", "100", "-stackshotsOnly", "-noProcessingWhileSampling",
                    "-noSymbolicate", "-noBulkSymbolication", "-noText", "-o", HANG_SPINDUMP, NULL};
    int rc = run("/usr/sbin/spindump", argv, 60);
    say("stackshot exit %d", rc);
}

/* Run a program, its output appended to the log, waiting at most `seconds`. Returns its exit status, -1 if it could not
   start or was killed by a signal, -2 if it was still running at the deadline (it is left running: a seputil load is
   never killed half-way). */
static int run(const char *path, char *const argv[], int seconds)
{
    posix_spawn_file_actions_t files;
    posix_spawn_file_actions_init(&files);
    if (log_fd >= 0) {
        posix_spawn_file_actions_adddup2(&files, log_fd, 1);
        posix_spawn_file_actions_adddup2(&files, log_fd, 2);
    }
    pid_t pid;
    int rc = posix_spawn(&pid, path, &files, NULL, argv, environ);
    posix_spawn_file_actions_destroy(&files);
    if (rc != 0) { say("could not start %s (errno %d)", path, rc); return -1; }
    for (int tenth = 0; tenth < seconds * 10; tenth++) {
        int status = 0;
        pid_t done = waitpid(pid, &status, WNOHANG);
        if (done == pid) return WIFEXITED(status) ? WEXITSTATUS(status) : -1;
        if (done < 0 && errno != EINTR) return -1;
        usleep(100000);
    }
    say("%s still running after %d s; left running, not killed", path, seconds);
    if (strcmp(path, "/usr/sbin/spindump")) hang_evidence(path);
    return -2;
}

/* run() with the child's output kept in `out` (also appended to the log). The output goes to a RAM file first so
   seputil never writes into a pipe that could fill or close under it. */
static int run_capture(const char *path, char *const argv[], int seconds, const char *file, char *out, size_t size)
{
    int fd = open(file, O_RDWR | O_CREAT | O_TRUNC | O_NOFOLLOW, 0600);
    if (fd < 0) { say("cannot create %s", file); return -1; }
    posix_spawn_file_actions_t files;
    posix_spawn_file_actions_init(&files);
    posix_spawn_file_actions_adddup2(&files, fd, 1);
    posix_spawn_file_actions_adddup2(&files, fd, 2);
    pid_t pid;
    int rc = posix_spawn(&pid, path, &files, NULL, argv, environ);
    posix_spawn_file_actions_destroy(&files);
    int status = -2;
    if (rc != 0) { say("could not start %s (errno %d)", path, rc); status = -1; }
    else {
        for (int tenth = 0; tenth < seconds * 10; tenth++) {
            int st = 0;
            pid_t done = waitpid(pid, &st, WNOHANG);
            if (done == pid) { status = WIFEXITED(st) ? WEXITSTATUS(st) : -1; break; }
            if (done < 0 && errno != EINTR) { status = -1; break; }
            usleep(100000);
        }
        if (status == -2) { say("%s still running after %d s; left running, not killed", path, seconds); hang_evidence(path); }
    }
    ssize_t n = pread(fd, out, size - 1, 0);
    out[n > 0 ? n : 0] = 0;
    close(fd);
    if (log_fd >= 0 && n > 0) { write(log_fd, out, (size_t)n); fsync(log_fd); }
    return status;
}

static int sha256_file(const char *path, char hex[65], long long *size)
{
    int fd = open(path, O_RDONLY | O_NOFOLLOW);
    if (fd < 0) return -1;
    CC_SHA256_CTX ctx;
    CC_SHA256_Init(&ctx);
    static unsigned char buf[1 << 16];
    ssize_t n;
    long long total = 0;
    while ((n = read(fd, buf, sizeof buf)) > 0) { CC_SHA256_Update(&ctx, buf, (CC_LONG)n); total += n; }
    close(fd);
    if (n < 0) return -1;
    unsigned char digest[CC_SHA256_DIGEST_LENGTH];
    CC_SHA256_Final(digest, &ctx);
    for (int i = 0; i < CC_SHA256_DIGEST_LENGTH; i++) snprintf(hex + 2 * i, 3, "%02x", digest[i]);
    if (size) *size = total;
    return 0;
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

static int dt_entry_exists(const char *path)
{
    io_registry_entry_t e = IORegistryEntryFromPath(kIOMainPortDefault, path);
    if (e == MACH_PORT_NULL) return 0;
    IOObjectRelease(e);
    return 1;
}

/* The mount on `dir`, if any: 1 with *st filled, 0 none, -1 error. */
static int mount_on(const char *dir, struct statfs *st)
{
    struct statfs *mounts = NULL;
    int n = getmntinfo(&mounts, MNT_NOWAIT);
    if (n <= 0) return -1;
    for (int i = 0; i < n; i++)
        if (!strcmp(mounts[i].f_mntonname, dir)) { if (st) *st = mounts[i]; return 1; }
    return 0;
}

static int sep_endpoint_present(const char *name)
{
    io_service_t s = IOServiceGetMatchingService(kIOMainPortDefault, IOServiceNameMatching(name));
    if (s == MACH_PORT_NULL) return 0;
    IOObjectRelease(s);
    return 1;
}

/* The key-store driver's service (kext com.apple.driver.AppleSEPKeyStore, IOClass AppleKeyStore on IOResources;
   aks-ready.h). */
static int keystore_service(void)
{
    io_service_t s = IOServiceGetMatchingService(kIOMainPortDefault, IOServiceMatching(AKS_SERVICE_CLASS));
    if (s == MACH_PORT_NULL) return 0;
    IOObjectRelease(s);
    return 1;
}

/* AppleSEPManager matched at all. AKS's is_sep_booted and seputil both wait for it with no (AKS) or a 60 s (seputil)
   limit, and sep_booted() below reads "absent" as "not booted", so this is checked on its own first. */
static int sep_manager_matched(void)
{
    io_service_t m = IOServiceGetMatchingService(kIOMainPortDefault, IOServiceMatching("AppleSEPManager"));
    if (m == MACH_PORT_NULL) return 0;
    IOObjectRelease(m);
    return 1;
}

/* AppleSEPManager's sep-booted property: 1 true, 0 false or absent. The SEP must be reported not booted before we start
   it (seputil-order lane): a true here means the SEP is already up and a second gigalocker path/load would change the
   kernel's state. */
static int sep_booted(void)
{
    io_service_t m = IOServiceGetMatchingService(kIOMainPortDefault, IOServiceMatching("AppleSEPManager"));
    if (m == MACH_PORT_NULL) return 0;
    CFTypeRef ref = IORegistryEntryCreateCFProperty(m, CFSTR("sep-booted"), NULL, 0);
    IOObjectRelease(m);
    int booted = ref && CFGetTypeID(ref) == CFBooleanGetTypeID() && CFBooleanGetValue(ref);
    if (ref) CFRelease(ref);
    return booted;
}

/* IOPlatformUUID: the value seputil's gethostuuid() returns, upper case (plan 76 section 2), which names the
   gigalocker. */
static int platform_uuid(char *out, size_t size)
{
    io_service_t pe = IOServiceGetMatchingService(kIOMainPortDefault, IOServiceMatching("IOPlatformExpertDevice"));
    if (pe == MACH_PORT_NULL) return -1;
    CFTypeRef ref = IORegistryEntryCreateCFProperty(pe, CFSTR("IOPlatformUUID"), NULL, 0);
    IOObjectRelease(pe);
    int ok = ref && CFGetTypeID(ref) == CFStringGetTypeID() && CFStringGetCString(ref, out, (CFIndex)size, kCFStringEncodingUTF8);
    if (ref) CFRelease(ref);
    if (!ok || strlen(out) != 36) return -1;
    for (char *p = out; *p; p++)
        if (!((*p >= '0' && *p <= '9') || (*p >= 'A' && *p <= 'F') || *p == '-')) return -1;
    return 0;
}

extern int proc_kmsgbuf(void *buffer, uint32_t buffersize);   /* libSystem, not in the iOS SDK headers */

/* Keep the evidence that H6 holds: copy the kernel log into RAM /private/var/log as soon as this boot task starts
   (about 1 s after mount-phase-1 mounted disk1 and logged "disk1 hibernate-lock mount, mount r/o"), then make the kernel
   buffer larger so later lines stop pushing early ones out. Read-only on storage; RAM only. S1 2026-12-11: the second
   boot's sep-check log started at +42 s and had lost the H6 line. */
static char kmsg[MSGBUF_BYTES + 1];

/* The kernel log as one C string (NUL bytes dropped). Returns its length, or -1. */
static int read_kernel_log(void)
{
    int got = proc_kmsgbuf(kmsg, MSGBUF_BYTES);
    if (got <= 0) { kmsg[0] = 0; return -1; }
    if (got > MSGBUF_BYTES) got = MSGBUF_BYTES;
    int n = 0;
    for (int i = 0; i < got; i++) if (kmsg[i]) kmsg[n++] = kmsg[i];
    kmsg[n] = 0;
    return n;
}

static void keep_kernel_log(void)
{
    int got = read_kernel_log();
    int fd = open(DMESG_COPY, O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW, 0600);
    if (fd >= 0 && got > 0) {
        write(fd, kmsg, (size_t)got);
        fsync(fd);
    }
    if (fd >= 0) close(fd);
    int size = MSGBUF_BYTES;
    int rc = sysctlbyname("kern.msgbuf", NULL, NULL, &size, sizeof size);
    say("kernel log kept: %d bytes in " DMESG_COPY "; kern.msgbuf %d -> %s", got, size, rc == 0 ? "set" : "unchanged");
}

static void mark_up(const char *what)
{
    int up = open(SEP_UP, O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW, 0600);
    if (up >= 0) { write(up, what, strlen(what)); fsync(up); close(up); }
}

static int stop(const char *why)
{
    say("REFUSED: %s. The boot goes on without the SEP; nothing was written outside RAM.", why);
    return 0;
}

int main(void)
{
    log_fd = open(LOG, O_WRONLY | O_CREAT | O_APPEND | O_NOFOLLOW, 0644);
    time_t now = time(NULL);
    say("start (%ld)", (long)now);

    /* 0. Gates. */
    if (!boot_arg_present(GATE_ARG)) { say("boot-arg " GATE_ARG " not set: SEP not started (normal SEP-less boot)"); return 0; }
    keep_kernel_log();
    /* Run this sequence at most once per boot: an O_EXCL marker in RAM. A second run would hand the kernel a second
       gigalocker path and a second load once the SEP is up (seputil-order lane). */
    mkdir("/private/var/db", 0755);
    mkdir(MARKS, 0700);
    int once = open(ONCE, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0600);
    if (once < 0) return stop("plusra1n-sep already ran this boot (" ONCE " exists); not starting the SEP again");
    close(once);
    if (!dt_entry_exists("IODeviceTree:/arm-io/sep") || !dt_entry_exists("IODeviceTree:/arm-io/sep/iop-sep-nub/xART"))
        return stop("the devicetree has no /arm-io/sep/iop-sep-nub/xART (NOSEP-1 still on?)");
    struct statfs st;
    int on = mount_on(XARTS, &st);
    if (on != 0) return stop(on < 0 ? "cannot list mounts" : "something is already mounted on /private/xarts");
    /* Preboot must not be mounted: init_data_protection would then load Preboot's own sepOS (exit 0) and our --load
       would be a second load (seputil-order lane, gate a). */
    int preboot = mount_on(PREBOOT, NULL);
    if (preboot != 0) return stop(preboot < 0 ? "cannot list mounts" : "Preboot is mounted; init_data_protection would load its own sepOS");
    if (!sep_manager_matched()) return stop("AppleSEPManager is not matched; AKS and seputil would wait for it");
    if (sep_booted()) return stop("AppleSEPManager already reports sep-booted = Yes; the SEP is up, not starting it again");
    int images = hdix_media_count();
    if (images != 0) return stop(images < 0 ? "cannot list IOMedia" : "a disk image is already attached");
    char text[64];
    if (platform_uuid(text, sizeof text) != 0) return stop("cannot read IOPlatformUUID");
    char gl_name[80];
    snprintf(gl_name, sizeof gl_name, "%s.gl", text);
    if (strcmp(gl_name, PLUSRA1N_GL_NAME) != 0) return stop("the host UUID does not name the pinned gigalocker");
    char hex[65];
    long long size = 0;
    if (sha256_file(SEPOS, hex, NULL) != 0 || strcmp(hex, PLUSRA1N_SEPOS_SHA256) != 0)
        return stop("the sepOS copy on disk1s8 is missing or does not hash to the pinned value");
    if (sha256_file(GL_SOURCE, hex, &size) != 0 || strcmp(hex, PLUSRA1N_GL_SHA256) != 0 || size != GL_SIZE)
        return stop("the gigalocker copy on disk1s8 is missing or does not hash to the pinned value");
    say("gates passed: boot-arg, once-marker, SEP node + xART child, /private/xarts free, Preboot unmounted, "
        "AppleSEPManager matched, sep-booted No, no disk image, UUID %s, sepOS and gigalocker hashes", text);

    /* 1. RAM disk. */
    char ram_url[32];
    snprintf(ram_url, sizeof ram_url, "ram://%d", RAM_SECTORS);
    char *hdik_argv[] = {"hdik", "-nomount", ram_url, NULL};
    int rc = run("/usr/sbin/hdik", hdik_argv, 60);
    if (rc != 0) return stop("hdik could not attach the RAM disk");

    /* 2. Find it through IOKit. */
    const char *why = NULL;
    struct candidate disk;
    io_object_t media = find_ram_disk(RAM_BYTES, &why, &disk);
    if (!media) return stop(why);
    IOObjectRelease(media);
    if (hdix_media_count() != 1) return stop("the disk image did not attach as exactly one medium");
    say("RAM disk %s: %lld bytes, writable, under IOHDIXController, no NVMe/PCI ancestor", disk.bsd, disk.size);

    /* 3. APFS on it. */
    char whole[48];
    snprintf(whole, sizeof whole, "/dev/%s", disk.bsd);
    media = find_ram_disk(RAM_BYTES, &why, &disk);          /* re-check right before the format */
    if (!media) return stop(why);
    IOObjectRelease(media);
    char *newfs_argv[] = {"newfs_apfs", "-v", "xART", whole, NULL};
    if (run("/sbin/newfs_apfs", newfs_argv, 120) != 0) return stop("newfs_apfs on the RAM disk failed");
    struct candidate volume;
    io_object_t vol = MACH_PORT_NULL;
    for (int tries = 0; tries < 50 && !(vol = find_ram_volume(RAM_BYTES, &why, &volume)); tries++) usleep(100000);
    if (!vol) return stop(why);
    IOObjectRelease(vol);
    say("APFS volume %s on the RAM disk", volume.bsd);

    /* 4. Mount it read-write at /private/xarts (first and only mount; never unmounted). */
    char volpath[48];
    snprintf(volpath, sizeof volpath, "/dev/%s", volume.bsd);
    char *mount_argv[] = {"mount_apfs", "-o", "nosuid,nodev", volpath, XARTS, NULL};
    if (run("/sbin/mount_apfs", mount_argv, 60) != 0) return stop("mount_apfs of the RAM volume failed");
    if (mount_on(XARTS, &st) != 1 || strcmp(st.f_mntfromname, volpath) != 0)
        return stop("/private/xarts is not the RAM volume after the mount");
    if (st.f_flags & MNT_RDONLY)
        return stop("the RAM volume mounted read-only (H6R not in the kernel?): the SEP would panic on it");
    say("%s mounted read-write on /private/xarts", volpath);

    /* 5. Byte copy of the gigalocker. */
    int src = open(GL_SOURCE, O_RDONLY | O_NOFOLLOW);
    int dst = open(GL_TARGET, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0600);
    if (src < 0 || dst < 0) return stop("cannot open the gigalocker source or target");
    static unsigned char buf[1 << 16];
    ssize_t n;
    long long copied = 0;
    while ((n = read(src, buf, sizeof buf)) > 0) {
        if (write(dst, buf, (size_t)n) != n) { close(src); close(dst); return stop("write of the gigalocker copy failed"); }
        copied += n;
    }
    fchown(dst, 0, 0);
    fchmod(dst, 0600);
    int synced = fsync(dst);
    close(src);
    close(dst);
    sync();
    struct stat gl;
    if (n < 0 || synced != 0 || copied != GL_SIZE || stat(GL_TARGET, &gl) != 0 || gl.st_size != GL_SIZE ||
        gl.st_blocks * 512 < GL_SIZE || (gl.st_flags & UF_COMPRESSED_FLAG) || gl.st_uid != 0 || !S_ISREG(gl.st_mode))
        return stop("the RAM gigalocker is not a plain, fully allocated 6 MiB copy");
    if (sha256_file(GL_TARGET, hex, &size) != 0 || strcmp(hex, PLUSRA1N_GL_SHA256) != 0)
        return stop("the RAM gigalocker does not hash to the pinned value");
    say("gigalocker copied: %s, %lld bytes, %lld blocks, sha256 %.12s…", GL_TARGET, (long long)gl.st_size,
        (long long)gl.st_blocks, hex);

    /* 6. Hand the kernel the gigalocker path, then load the sepOS. */
    /* --load without a registered gigalocker is what panicked in doc 65 (AppleSEPXART line 227): only go on when
       seputil reports the path accepted for exactly this file. */
    static char out[8192];
    char *init_argv[] = {"init_data_protection", NULL};
    /* 75 s, not 60: seputil may itself wait up to 60 s for AppleSEPManager to appear (seputil-order lane F3). On the
       storage boot it exits 5 (Preboot not mounted, so its own load fails); that is the only exit accepted below. */
    rc = run_capture("/usr/libexec/init_data_protection", init_argv, 75, "/private/var/log/plusra1n-sep-init.txt", out,
                     sizeof out);
    say("init_data_protection exit %d (5 expected: Preboot not mounted, so its own load fails after the path is stored)", rc);
    if (rc == -1 || rc == -2) return stop("init_data_protection did not finish");
    /* Accept ONLY exit 5, the RAM gigalocker lines and its own Preboot load failing (sep-init-rule.h): exit 0 means it
       loaded a sepOS by itself (Preboot mounted or sepfw-loaded), and our --load would be a second load (seputil
       verifier). A missing xART node also exits 5 but prints no gigalocker lines, so every condition is needed.
       Gigalocker initialization completed is required inside the rule. */
    const char *refused = sep_init_refusal(rc, out, "Gigalocker file (" GL_TARGET ") exists");
    if (refused) return stop(refused);
    if (sep_booted()) return stop("AppleSEPManager reports sep-booted = Yes after init_data_protection; seputil --load not run");
    char *load_argv[] = {"seputil", "--load", SEPOS, NULL};
    rc = run_capture("/usr/libexec/seputil", load_argv, 90, "/private/var/log/plusra1n-sep-load.txt", out, sizeof out);
    say("seputil --load exit %d", rc);
    if (rc != 0) return stop("seputil --load did not succeed");

    /* 7. Confirm the SEP is up and leave a marker (diagnostics; plusra1n-keybag re-checks the live state itself). */
    if (boot_arg_present(AKS_FAST_FAIL)) {
        /* S1: aks-endpoint=0 makes AKS treat the SEP as not booted, so it never negotiates (boot 3: "SEP is not booted.
           AKS request is not processed"); sep-booted is the whole answer here. */
        for (int tenth = 0; tenth < 100; tenth++) {
            if (sep_booted()) {
                mark_up("sep\n");
                say("SEP UP (S1): sep-booted = Yes %.1f s after the load; " AKS_FAST_FAIL " keeps AKS off the SEP (marker "
                    SEP_UP ")", tenth / 10.0);
                return 0;
            }
            usleep(100000);
        }
        say("sep-booted did not become Yes within 10 s of the load");
        return 0;
    }
    const char *aks_why = "not checked";
    for (int half = 0; half < 60; half++) {
        read_kernel_log();
        aks_why = aks_ready_refusal(sep_booted(), keystore_service(), sep_endpoint_present(SKS_NUB), kmsg);
        if (!aks_why) {
            mark_up("sks\n");
            say("SEP UP: sep-booted, " AKS_SERVICE_CLASS ", " SKS_NUB " and AKS negotiated, %.1f s after the load (marker "
                SEP_UP ")", half / 2.0);
            return 0;
        }
        usleep(500000);
    }
    say("AKS not ready within 30 s of the load: %s", aks_why);
    return 0;
}
