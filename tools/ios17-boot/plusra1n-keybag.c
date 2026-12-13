/* plusra1n-keybag: the iOS 17 storage boot's `keybag` boot task (77-sep-storage-plan.md 4.4). launchd runs it after
   data-protection (plusra1n-sep: the SEP) and before usermanagerd --init, dirs_cleaner, launchd_cache_loader and every
   LaunchDaemon (SpringBoard, keybagd, mobile_obliterator), so no daemon exists while it runs. Stock iOS runs
   `keybagd --init` here, which is fatal without a system keybag (NVRAM auto-boot=false and a reboot, plan 76 section 4),
   so it is never run.

   Stages (boot-args, set by boot17 from STORAGE_SEP; one disk1s8 install serves all of them):
     - no plusra1n-keybag=1 (SEP-less boot, or S1 'sep'): does nothing, exits 0, exactly like plusra1n-noop.
     - plusra1n-keybag=1 (S2 'keybag'): the gates, then ONE call that makes a fresh no-passcode system keybag in RAM:
       MKBKeyBagCreateSystem(NULL, "/private/var") = AKS create (selector 2, type 0x400000) + set_system (5) + save
       handle 0 (3) to /private/var/keybags/systembag.kb + unload (4). No unlock call, no passcode, no XPC.
     - plusra1n-keybag=1 AND plusra1n-realkeybag=1 (Route 1 'realkeybag', 78 section 50-51, EXPERIMENTAL, not wired to
       any boot): the SAME one create call, but with the REAL environment — /private/var is a persistent encrypted
       (MNT_CPROTECT apfs) Data volume and Effaceable is back (NOEFF-1 dropped, H3 un-held, AppleEffaceableStorage
       present), so MobileKeyBag's save writes a real BAG1 to Effaceable and a persistent systembag.kb that survives
       reboot. The program makes NO new call for this: real_gates() just REQUIRES the real environment the RAM gates
       forbid. First boot (no systembag.kb) creates; a later boot (bag present) is detected and skipped so stock keybagd
       loads it. UNPROVEN until step 3 provisions the Data volume; real_gates refuses unless the real environment is
       clearly there. The create writes a real BAG1, overwriting the one iOS 16 shares — a Route-1 destructive step.

   Gates (every one before any AKS call; any failure logs why and exits 0 with no AKS call):
     1. root; /private/var is the RAM tmpfs without MNT_CPROTECT (so MobileKeyBag's volume mapping is a no-op and nothing
        reaches an APFS volume);
     2. kern.bootargs without aks-endpoint=0 (AKS really talks to the SEP) and without -apfs_shared_datavolume;
     3. IODeviceTree:/defaults opens and carries no-effaceable-storage (NOEFF-1): MobileKeyBag's save then skips
        storeBlastableBytes/effaceBlastableBytes('BAG1') and AKS takes its fake-key branch. Strict: a node that does not
        open is a refusal (MobileKeyBag itself would treat that as "present");
     4. IODeviceTree:/filesystems opens and has no e-apfs (else the create silently does nothing);
     5. no AppleEffaceableStorage service (H3 in force);
     6. AKS ready (aks-ready.h): sep-booted, the AppleKeyStore service, the sep-endpoint,sks nub and AKS's "negotiated"
        kernel-log line. Without the nub the first AKS call would block forever;
     7. no systembag.kb, systembag.kb.writing or userbag.kb in /private/var/keybags, which is a root-owned folder (made
        0700 if missing).
   Information only: plusra1n-sep's marker, and whether tmpfs accepts F_FULLFSYNC (a probe file, then unlinked).

   Watchdog: the AKS calls run in a second copy of this program (`plusra1n-keybag create`, posix_spawn: no fork after
   CoreFoundation). It re-checks every gate itself. The boot task waits up to 30 s; if the child is still in the kernel
   then, the result is logged as UNKNOWN (a child blocked in IOConnectCallMethod can still finish later), so every later
   check must re-read AKS state instead of trusting the timeout.

   Afterwards (read-only queries, logged and written to /private/var/log/plusra1n-keybag.result, not /var/run, which
   dirs_cleaner wipes): aks_get_system, the keybags folder listing (both F_FULLFSYNC outcomes: .writing left, or the bag
   present with rc -1), MKBGetDeviceLockState (negative = failure; 3 = no passcode, expected; 0 = unlocked but
   hasPasscode=YES to SpringBoard), MKBDeviceUnlockedSinceBoot and aks_get_lock_state.

   Never in this program: an unlock call, any passcode, keybagd --init, aks_bootstrap_fs, aks_setupallowlist_fs, escrow,
   stash, obliterate, the Unwrapped create, NVRAM, Effaceable. Everything it writes is in RAM. Exits 0 always (the boot
   task has AllowCrash and no RequireSuccess): a refusal only means the boot goes on without a system keybag. */
#include <dirent.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <spawn.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/sysctl.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#include <CoreFoundation/CoreFoundation.h>
#include <IOKit/IOKitLib.h>

#include "aks-ready.h"

extern char **environ;

#define GATE_ARG "plusra1n-keybag=1"
#define REALKEYBAG_ARG "plusra1n-realkeybag=1"       /* Route 1: the real persistent keybag (SEP_STAGE_ARGS['realkeybag']) */
#define REALKEYBAG_EXISTING "a persistent system keybag already exists (later boot)"   /* not a failure; keybagd loads it */
#define AKS_FAST_FAIL "aks-endpoint=0"
#define SHARED_DATAVOLUME "-apfs_shared_datavolume"
#define NOEFF_PROPERTY "no-effaceable-storage"
#define SEP_UP "/private/var/db/plusra1n/plusra1n-sep.up"
#define VAR "/private/var"
#define KEYBAGS VAR "/keybags"
#define SYSTEMBAG KEYBAGS "/systembag.kb"
#define SYSTEMBAG_WRITING SYSTEMBAG ".writing"
#define USERBAG KEYBAGS "/userbag.kb"
#define FSYNC_PROBE KEYBAGS "/.plusra1n-fsync-probe"
#define LOG VAR "/log/plusra1n-keybag.log"
#define RESULT VAR "/log/plusra1n-keybag.result"
#define SELF "/usr/local/bin/plusra1n-keybag"        /* boot17.KEYBAG_PROGRAM */
#define CHILD_ARG "create"
#define WATCHDOG_SECONDS 30
#define MKB "/System/Library/PrivateFrameworks/MobileKeyBag.framework/MobileKeyBag"
#define AKS "/System/Library/PrivateFrameworks/AppleKeyStore.framework/AppleKeyStore"
#define AKS_NOT_FOUND 0xe00002f0u                     /* aks_get_system before any system bag */
#define MSGBUF_BYTES 1048576
#ifndef MNT_CPROTECT
#define MNT_CPROTECT 0x00000080
#endif
#ifndef F_FULLFSYNC
#define F_FULLFSYNC 51
#endif

static int log_fd = -1;
static const char *who = "plusra1n-keybag: ";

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
    if (fd >= 0) { write(fd, who, strlen(who)); write(fd, line, (size_t)n); close(fd); }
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

/* 1 property present, 0 absent, -1 the node does not open. */
static int dt_property(const char *path, const char *name)
{
    io_registry_entry_t e = IORegistryEntryFromPath(kIOMainPortDefault, path);
    if (e == MACH_PORT_NULL) return -1;
    CFStringRef key = CFStringCreateWithCString(NULL, name, kCFStringEncodingUTF8);
    CFTypeRef value = key ? IORegistryEntryCreateCFProperty(e, key, NULL, 0) : NULL;
    if (key) CFRelease(key);
    IOObjectRelease(e);
    if (!value) return 0;
    CFRelease(value);
    return 1;
}

static int service_named(const char *name)
{
    io_service_t s = IOServiceGetMatchingService(kIOMainPortDefault, IOServiceNameMatching(name));
    if (s == MACH_PORT_NULL) return 0;
    IOObjectRelease(s);
    return 1;
}

static int service_of_class(const char *cls)
{
    io_service_t s = IOServiceGetMatchingService(kIOMainPortDefault, IOServiceMatching(cls));
    if (s == MACH_PORT_NULL) return 0;
    IOObjectRelease(s);
    return 1;
}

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

extern int proc_kmsgbuf(void *buffer, uint32_t buffersize);   /* libSystem, not in the iOS SDK headers */
static char kmsg[MSGBUF_BYTES + 1];

static void read_kernel_log(void)
{
    int got = proc_kmsgbuf(kmsg, MSGBUF_BYTES);
    if (got <= 0) { kmsg[0] = 0; return; }
    if (got > MSGBUF_BYTES) got = MSGBUF_BYTES;
    int n = 0;
    for (int i = 0; i < got; i++) if (kmsg[i]) kmsg[n++] = kmsg[i];
    kmsg[n] = 0;
}

static int exists(const char *path)
{
    struct stat st;
    return lstat(path, &st) == 0 || errno != ENOENT;   /* anything but a clean ENOENT counts as present */
}

/* All gates, in order. NULL = passed. Makes /private/var/keybags (0700 root) if it is missing; nothing else. */
static const char *gates(void)
{
    if (getuid() != 0) return "not running as root";
    struct statfs fs;
    if (statfs(VAR, &fs) != 0 || strcmp(fs.f_fstypename, "tmpfs")) return VAR " is not the RAM tmpfs";
    if (fs.f_flags & MNT_CPROTECT) return VAR " has content protection (MNT_CPROTECT): not the plain RAM tmpfs";
    if (boot_arg_present(AKS_FAST_FAIL)) return "boot-arg " AKS_FAST_FAIL " is set: AKS would not talk to the SEP";
    if (boot_arg_present(SHARED_DATAVOLUME)) return "boot-arg " SHARED_DATAVOLUME " is set: the create would do nothing";
    int noeff = dt_property("IODeviceTree:/defaults", NOEFF_PROPERTY);
    if (noeff < 0) return "IODeviceTree:/defaults does not open";
    if (noeff == 0) return "the devicetree has no /defaults " NOEFF_PROPERTY " (NOEFF-1): the bag key could reach Effaceable";
    int eapfs = dt_property("IODeviceTree:/filesystems", "e-apfs");
    if (eapfs < 0) return "IODeviceTree:/filesystems does not open";
    if (eapfs > 0) return "/filesystems has e-apfs: the create would do nothing";
    if (service_of_class("AppleEffaceableStorage")) return "an AppleEffaceableStorage service exists (H3 not in force)";
    read_kernel_log();
    const char *aks = aks_ready_refusal(sep_booted(), service_of_class(AKS_SERVICE_CLASS), service_named(SKS_NUB), kmsg);
    if (aks) return aks;
    struct stat st;
    if (lstat(KEYBAGS, &st) != 0) {
        if (errno != ENOENT) return KEYBAGS " cannot be read";
        if (mkdir(KEYBAGS, 0700) != 0 || lstat(KEYBAGS, &st) != 0) return KEYBAGS " could not be made";
    }
    if (!S_ISDIR(st.st_mode) || st.st_uid != 0) return KEYBAGS " is not a root-owned folder";
    if (exists(SYSTEMBAG)) return "a system keybag already exists (" SYSTEMBAG ")";
    if (exists(SYSTEMBAG_WRITING)) return "a half-written system keybag exists (" SYSTEMBAG_WRITING ")";
    if (exists(USERBAG)) return "a user keybag already exists (" USERBAG ")";
    return NULL;
}

/* Route 1 'realkeybag' (78 section 50-51, EXPERIMENTAL): the REAL persistent keybag's preconditions — the inverse of
   the RAM gates. The RAM gates() above is left byte-for-byte for the shipped S2 'keybag' boot; this runs only with
   plusra1n-realkeybag=1, which is never set unless STORAGE_SEP is 'realkeybag' (off). The one create call is the same
   as gates()'s; only the environment it requires differs. UNPROVEN until step 3 provisions the Data volume; every check
   refuses rather than create when the real environment is not clearly present. Makes /private/var/keybags if missing. */
static const char *real_gates(void)
{
    if (getuid() != 0) return "not running as root";
    struct statfs rfs;
    if (statfs(VAR, &rfs) != 0) return VAR " cannot be stat'd";
    if (strcmp(rfs.f_fstypename, "apfs")) return VAR " is not a persistent apfs volume (realkeybag needs the Data volume, not the RAM tmpfs)";
    if (!(rfs.f_flags & MNT_CPROTECT)) return VAR " has no content protection (needs the encrypted Data volume for a real keybag)";
    if (boot_arg_present(AKS_FAST_FAIL)) return "boot-arg " AKS_FAST_FAIL " is set: AKS would not talk to the SEP";
    if (boot_arg_present(SHARED_DATAVOLUME)) return "boot-arg " SHARED_DATAVOLUME " is set: the create would do nothing";
    int rnoeff = dt_property("IODeviceTree:/defaults", NOEFF_PROPERTY);
    if (rnoeff < 0) return "IODeviceTree:/defaults does not open";
    if (rnoeff > 0) return "the devicetree still carries " NOEFF_PROPERTY " (NOEFF-1): realkeybag needs Effaceable back";
    if (!service_of_class("AppleEffaceableStorage")) return "no AppleEffaceableStorage service (H3 still held): the real BAG1 key needs it";
    read_kernel_log();
    const char *raks = aks_ready_refusal(sep_booted(), service_of_class(AKS_SERVICE_CLASS), service_named(SKS_NUB), kmsg);
    if (raks) return raks;
    struct stat st;
    if (lstat(KEYBAGS, &st) != 0) {
        if (errno != ENOENT) return KEYBAGS " cannot be read";
        if (mkdir(KEYBAGS, 0700) != 0 || lstat(KEYBAGS, &st) != 0) return KEYBAGS " could not be made";
    }
    if (!S_ISDIR(st.st_mode) || st.st_uid != 0) return KEYBAGS " is not a root-owned folder";
    /* First boot (no bag) -> create. A present bag is a LATER boot: refuse with REALKEYBAG_EXISTING so the child never
       re-creates and stock keybagd loads the persisted bag; main treats that sentinel as a clean exit, not a failure. */
    if (exists(SYSTEMBAG)) return REALKEYBAG_EXISTING;
    if (exists(SYSTEMBAG_WRITING)) return "a half-written system keybag exists (" SYSTEMBAG_WRITING ")";
    return NULL;
}

/* Which gate set this boot uses (the child re-reads the boot-arg, so it is computed, not passed). */
static const char *keybag_gates(void)
{
    return boot_arg_present(REALKEYBAG_ARG) ? real_gates() : gates();
}

static void fsync_probe(void)
{
    int fd = open(FSYNC_PROBE, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0600);
    if (fd < 0) { say("note: F_FULLFSYNC probe file not made (errno %d)", errno); return; }
    write(fd, "probe\n", 6);
    int rc = fcntl(fd, F_FULLFSYNC);
    int err = rc == 0 ? 0 : errno;
    close(fd);
    unlink(FSYNC_PROBE);
    say("note: tmpfs F_FULLFSYNC %s (errno %d)", rc == 0 ? "accepted" : "REFUSED: the save may leave .writing or return -1", err);
}

static void list_keybags(char *out, size_t size)
{
    out[0] = 0;
    DIR *d = opendir(KEYBAGS);
    if (!d) { snprintf(out, size, "(cannot list, errno %d)", errno); return; }
    struct dirent *e;
    while ((e = readdir(d))) {
        if (e->d_name[0] == '.' && (!e->d_name[1] || (e->d_name[1] == '.' && !e->d_name[2]))) continue;
        char path[512];
        struct stat st;
        snprintf(path, sizeof path, KEYBAGS "/%s", e->d_name);
        size_t used = strlen(out);
        if (used + 1 >= size) break;
        if (lstat(path, &st) == 0)
            snprintf(out + used, size - used, "%s%s %lld 0%o uid %d", used ? "; " : "", e->d_name, (long long)st.st_size,
                     st.st_mode & 07777, st.st_uid);
        else
            snprintf(out + used, size - used, "%s%s ?", used ? "; " : "", e->d_name);
    }
    closedir(d);
}

/* The child: gates again, then the one create call, then read-only queries. */
static int create_child(void)
{
    const char *refused = keybag_gates();
    if (refused) { say("REFUSED (create step): %s. No AKS call made.", refused); return 3; }
    void *mkb = dlopen(MKB, RTLD_NOW);
    void *aks = dlopen(AKS, RTLD_NOW);
    if (!mkb || !aks) { say("REFUSED: dlopen failed (%s). No AKS call made.", dlerror()); return 3; }
    int (*create_system)(CFDataRef, const char *) = (int (*)(CFDataRef, const char *))dlsym(mkb, "MKBKeyBagCreateSystem");
    int (*lock_state)(CFDictionaryRef) = (int (*)(CFDictionaryRef))dlsym(mkb, "MKBGetDeviceLockState");
    int (*since_boot)(void) = (int (*)(void))dlsym(mkb, "MKBDeviceUnlockedSinceBoot");
    uint32_t (*get_system)(int32_t, int32_t *) = (uint32_t (*)(int32_t, int32_t *))dlsym(aks, "aks_get_system");
    uint32_t (*get_lock)(int32_t, uint32_t *) = (uint32_t (*)(int32_t, uint32_t *))dlsym(aks, "aks_get_lock_state");
    if (!create_system || !lock_state || !since_boot || !get_system || !get_lock) {
        say("REFUSED: a MobileKeyBag/AppleKeyStore symbol is missing. No AKS call made.");
        return 3;
    }
    int32_t handle = -1;
    uint32_t before = get_system(0, &handle);   /* first AKS call: read-only */
    if (before != AKS_NOT_FOUND) {
        say("REFUSED: aks_get_system before the create returned 0x%08x (handle %d), not 0x%08x (no system bag). Nothing "
            "created.", before, handle, AKS_NOT_FOUND);
        return 3;
    }
    say("creating the no-passcode system keybag: MKBKeyBagCreateSystem(NULL, \"" VAR "\")");
    int rc = create_system(NULL, VAR);
    say("MKBKeyBagCreateSystem returned %d (0 ok, -4 exists, -1 save failed, else an AKS error)", rc);

    int32_t after_handle = -1;
    uint32_t after = get_system(0, &after_handle);
    char bags[1024];
    list_keybags(bags, sizeof bags);
    int lock = lock_state(NULL);
    int since = since_boot();
    uint32_t aks_lock = 0;
    uint32_t lock_rc = get_lock(0, &aks_lock);
    const char *meaning = lock < 0 ? "FAILURE (an MKB error, not a lock state)" : lock == 3 ? "no passcode (expected)"
                        : lock == 0 ? "unlocked, but SpringBoard would see hasPasscode=YES" : "LOCKED";
    say("aks_get_system after: 0x%08x handle %d", after, after_handle);
    say("keybags: %s", bags);
    say("MKBGetDeviceLockState=%d: %s", lock, meaning);
    say("MKBDeviceUnlockedSinceBoot=%d", since);
    say("aks_get_lock_state(0)=0x%08x state 0x%08x", lock_rc, aks_lock);
    int fd = open(RESULT, O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW, 0644);
    if (fd >= 0) {
        char line[1600];
        int n = snprintf(line, sizeof line, "create=%d\nsystem_before=0x%08x\nsystem_after=0x%08x handle=%d\nlock_state=%d\n"
                         "unlocked_since_boot=%d\naks_lock_state=0x%08x rc=0x%08x\nkeybags=%s\n", rc, before, after,
                         after_handle, lock, since, aks_lock, lock_rc, bags);
        if (n > 0) write(fd, line, (size_t)(n < (int)sizeof line ? n : (int)sizeof line - 1));
        fsync(fd);
        close(fd);
    }
    return rc == 0 && after == 0 && lock == 3 ? 0 : 1;
}

static int stop(const char *why)
{
    say("REFUSED: %s. The boot goes on without a system keybag; nothing was written outside RAM.", why);
    return 0;
}

int main(int argc, char **argv)
{
    if (!boot_arg_present(GATE_ARG)) return 0;      /* SEP-less or S1: exactly plusra1n-noop (writes nothing) */
    log_fd = open(LOG, O_WRONLY | O_CREAT | O_APPEND | O_NOFOLLOW, 0644);
    if (argc == 2 && !strcmp(argv[1], CHILD_ARG)) {
        who = "plusra1n-keybag[create]: ";
        return create_child();
    }
    if (argc != 1) return stop("unexpected arguments");
    say("start (%ld)", (long)time(NULL));
    int real = boot_arg_present(REALKEYBAG_ARG);
    const char *refused = keybag_gates();
    if (real && refused && !strcmp(refused, REALKEYBAG_EXISTING)) {
        say("realkeybag: %s; stock keybagd loads it. No AKS call made.", refused);
        return 0;
    }
    if (refused) return stop(refused);
    struct stat st;
    if (stat(SEP_UP, &st) != 0) say("note: plusra1n-sep's marker " SEP_UP " is missing (userspace reboot?)");
    if (real) {
        say("realkeybag gates passed: root, persistent cprotect apfs " VAR ", no " AKS_FAST_FAIL ", no " NOEFF_PROPERTY
            ", AppleEffaceableStorage present, AKS negotiated with the SEP, no keybag yet (first boot: creating)");
    } else {
        say("gates passed: root, RAM " VAR ", no " AKS_FAST_FAIL ", /defaults " NOEFF_PROPERTY ", no e-apfs, no Effaceable, "
            "AKS negotiated with the SEP, no keybag yet");
        fsync_probe();
    }

    char *child_argv[] = {"plusra1n-keybag", CHILD_ARG, NULL};
    pid_t pid;
    int rc = posix_spawn(&pid, SELF, NULL, NULL, child_argv, environ);
    if (rc != 0) return stop("could not start the create step");
    for (int tenth = 0; tenth < WATCHDOG_SECONDS * 10; tenth++) {
        int status = 0;
        pid_t done = waitpid(pid, &status, WNOHANG);
        if (done == pid) {
            if (WIFEXITED(status))
                say("create step finished: exit %d (0 = no-passcode system bag set and lock state 3; see " RESULT ")",
                    WEXITSTATUS(status));
            else
                say("create step ended by signal %d: outcome UNKNOWN, re-read AKS state",
                    WIFSIGNALED(status) ? WTERMSIG(status) : -1);
            return 0;
        }
        if (done < 0 && errno != EINTR) break;
        usleep(100000);
    }
    say("create step still running after %d s (pid %d): outcome UNKNOWN. It may still finish in the kernel; every later "
        "check must re-read AKS state. The boot goes on.", WATCHDOG_SECONDS, pid);
    return 0;
}
