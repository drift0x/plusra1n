/* plusra1n-earlyboot: runs in place of iOS 17's `mount -P 1` boot task on the first storage boots (INSTALL_PLAN.md F0,
   F3-noSEP). It never touches the Data volume: it mounts a RAM tmpfs on /private/var, copies the system volume's own
   small /private/var skeleton into it (skipping staged_system_apps; existing files are never overwritten). Route 1
   'realkeybag' boots alone mount the persistent iOS 17 Data volume there instead (section 53, mount_data_volume below,
   never iOS 16's Data). Then it starts dropbear on port 22, plusra1n-usb and plusra1n-persona
   (puts the phone on USB as a usbmux device; on iOS 17 nothing else does that on these boots, see plusra1n-usb.c).
   Everything it writes is in RAM. Exits 0 (launchd requires success). Progress goes to /dev/console. */
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <spawn.h>
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include <sys/mount.h>
#include <sys/param.h>
#include <sys/stat.h>
#include <sys/sysctl.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;

static void console(const char *line) {
    int fd = open("/dev/console", O_WRONLY | O_NOCTTY);
    if (fd >= 0) { write(fd, line, strlen(line)); close(fd); }
}

/* Start a program in its own session; it outlives this boot task. Returns its pid or -1. */
static pid_t detach(const char *path, char *const argv[]) {
    pid_t pid = -1;
    posix_spawnattr_t attr;
    posix_spawnattr_init(&attr);
    posix_spawnattr_setflags(&attr, POSIX_SPAWN_SETSID);
    if (posix_spawn(&pid, path, NULL, &attr, argv, environ) != 0) pid = -1;
    posix_spawnattr_destroy(&attr);
    return pid;
}

static int run(const char *path, char *const argv[]) {
    pid_t pid;
    if (posix_spawn(&pid, path, NULL, NULL, argv, environ) != 0) return -1;
    int status = 0;
    if (waitpid(pid, &status, 0) < 0) return -1;
    return WIFEXITED(status) ? WEXITSTATUS(status) : -1;
}

/* Copy the tree under (src_fd) into (dst_fd), keeping modes, owners and symlinks. */
static void copy_tree(int src_fd, int dst_fd, int depth) {
    if (depth > 32) return;
    int dup_fd = dup(src_fd);
    DIR *dir = fdopendir(dup_fd);
    if (!dir) { close(dup_fd); return; }
    struct dirent *entry;
    while ((entry = readdir(dir))) {
        const char *name = entry->d_name;
        if (!strcmp(name, ".") || !strcmp(name, "..")) continue;
        if (depth == 0 && !strcmp(name, "staged_system_apps")) continue;
        struct stat st;
        if (fstatat(src_fd, name, &st, AT_SYMLINK_NOFOLLOW) != 0) continue;
        if (S_ISDIR(st.st_mode)) {
            mkdirat(dst_fd, name, st.st_mode & 07777);
            fchownat(dst_fd, name, st.st_uid, st.st_gid, AT_SYMLINK_NOFOLLOW);
            fchmodat(dst_fd, name, st.st_mode & 07777, 0);
            int s = openat(src_fd, name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW);
            int d = openat(dst_fd, name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW);
            if (s >= 0 && d >= 0) copy_tree(s, d, depth + 1);
            if (s >= 0) close(s);
            if (d >= 0) close(d);
        } else if (S_ISLNK(st.st_mode)) {
            char target[1024];
            ssize_t n = readlinkat(src_fd, name, target, sizeof target - 1);
            if (n >= 0) { target[n] = 0; symlinkat(target, dst_fd, name); }
            fchownat(dst_fd, name, st.st_uid, st.st_gid, AT_SYMLINK_NOFOLLOW);
        } else if (S_ISREG(st.st_mode) && st.st_size <= 8 * 1024 * 1024) {
            int s = openat(src_fd, name, O_RDONLY | O_NOFOLLOW);
            int d = openat(dst_fd, name, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, st.st_mode & 07777);
            if (s >= 0 && d >= 0) {
                char buf[65536];
                ssize_t n;
                while ((n = read(s, buf, sizeof buf)) > 0) write(d, buf, (size_t)n);
                fchown(d, st.st_uid, st.st_gid);
                fchmod(d, st.st_mode & 07777);
            }
            if (s >= 0) close(s);
            if (d >= 0) close(d);
        }
    }
    closedir(dir);
}

/* F4 containers: on a RAM /private/var, pkd and lsd abort about every 40 s because their container directories are
   missing (pkd: NSException in -[PKDAnnotationStore containerURL] <- initWithDatabase:; lsd: SIGABRT on the CoreServices
   launchservices.defaults queue). containermanagerd and containermanagerd.system run but do not create these on this
   boot, and SpringBoard's ControlCenter module repository waits behind those two services. Same shape as the keybags
   fix: a few mkdirat calls in the tmpfs, nothing on the Data or system volumes.
   Parents come before children. Only a directory this program creates gets the owner and mode below, so whatever the
   skeleton copy already provided (/private/var/mobile in particular) is left exactly as it was.
   The mobile/ rows take their owner from the skeleton's own /private/var/mobile (copied from the system volume), so
   nothing here is guessed; 501:501 (iOS's `mobile` account) is only the fallback if that directory is missing. */
#define FALLBACK_MOBILE_ID 501

static const struct { const char *path; int mobile_owner; mode_t mode; } containers[] = {
    {"containers",                      0, 0755},
    {"containers/Data",                 0, 0755},
    {"containers/Data/InternalDaemon",  0, 0755},
    {"containers/Data/PluginKitPlugin", 0, 0755},
    {"mobile",                          1, 0755},   /* normally already in the skeleton, then left alone */
    {"mobile/Containers",               1, 0755},
    {"mobile/Containers/Data",          1, 0755},
    {"mobile/Containers/Data/System",   1, 0755},
};

/* Create the missing container directories under the RAM /private/var. Returns how many this call created, so the
   console line shows whether the skeleton already had some. */
static int make_containers(int var) {
    uid_t mobile_uid = FALLBACK_MOBILE_ID;
    gid_t mobile_gid = FALLBACK_MOBILE_ID;
    struct stat mobile;
    if (fstatat(var, "mobile", &mobile, AT_SYMLINK_NOFOLLOW) == 0 && S_ISDIR(mobile.st_mode)) {
        mobile_uid = mobile.st_uid;
        mobile_gid = mobile.st_gid;
    }
    int made = 0;
    for (size_t i = 0; i < sizeof containers / sizeof containers[0]; i++) {
        if (mkdirat(var, containers[i].path, containers[i].mode) != 0) continue;   /* already there: leave it alone */
        uid_t uid = containers[i].mobile_owner ? mobile_uid : 0;
        gid_t gid = containers[i].mobile_owner ? mobile_gid : 0;
        fchownat(var, containers[i].path, uid, gid, AT_SYMLINK_NOFOLLOW);
        fchmodat(var, containers[i].path, containers[i].mode, 0);
        made++;
    }
    return made;
}

/* Migration marker (30-seed, 2026-12-09): a fresh RAM /private/var has no record of the last booted build, so the data
   migrator reports "System build version changed from (null) to 21H461. Migration necessary", backboardd/SpringBoard
   wait for migration and PreBoard shows "Press Home to Upgrade" then a passcode prompt (unusable without the SEP).
   The migrator reads LastSystemVersion from mobile's com.apple.migration preferences; with it set to this system's
   build it answers "System build version unchanged ... Migration not necessary" (verified by hand on 30-seed).
   Writes only into the RAM /private/var, and never replaces a file the skeleton already provided. */
#ifndef SYSTEM_VERSION                                 /* tests point it at a sample file */
#define SYSTEM_VERSION "/System/Library/CoreServices/SystemVersion.plist"
#endif
#define MIGRATION_PREFS "mobile/Library/Preferences/com.apple.migration.plist"

/* ProductBuildVersion from SystemVersion.plist (XML) into out; 0 on success. */
static int system_build(char *out, size_t size) {
    char buf[4096];
    int fd = open(SYSTEM_VERSION, O_RDONLY);
    if (fd < 0) return -1;
    ssize_t n = read(fd, buf, sizeof buf - 1);
    close(fd);
    if (n <= 0) return -1;
    buf[n] = 0;
    char *key = strstr(buf, "<key>ProductBuildVersion</key>");
    char *open_tag = key ? strstr(key, "<string>") : NULL;
    char *close_tag = open_tag ? strstr(open_tag, "</string>") : NULL;
    if (!close_tag) return -1;
    open_tag += strlen("<string>");
    size_t len = (size_t)(close_tag - open_tag);
    if (len == 0 || len >= size || len > 16) return -1;
    for (size_t i = 0; i < len; i++)
        if (!((open_tag[i] >= '0' && open_tag[i] <= '9') || (open_tag[i] >= 'A' && open_tag[i] <= 'Z') ||
              (open_tag[i] >= 'a' && open_tag[i] <= 'z'))) return -1;
    memcpy(out, open_tag, len);
    out[len] = 0;
    return 0;
}

/* Write one of mobile's preference files into the RAM /private/var, owned by mobile, mode 0600, from the plist <dict>
   body given. Never replaces an existing file. Returns 1 written, 0 already present, -1 failed. */
static int write_mobile_prefs(int var, const char *path, const char *dict_body) {
    struct stat mobile;
    if (fstatat(var, "mobile", &mobile, AT_SYMLINK_NOFOLLOW) != 0 || !S_ISDIR(mobile.st_mode)) return -1;
    const char *dirs[] = {"mobile/Library", "mobile/Library/Preferences"};
    for (size_t i = 0; i < 2; i++)
        if (mkdirat(var, dirs[i], 0755) == 0) {
            fchownat(var, dirs[i], mobile.st_uid, mobile.st_gid, AT_SYMLINK_NOFOLLOW);
            fchmodat(var, dirs[i], 0755, 0);
        }
    int fd = openat(var, path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0600);
    if (fd < 0) return errno == EEXIST ? 0 : -1;
    char plist[1024];
    int len = snprintf(plist, sizeof plist,
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
        "<!DOCTYPE plist PUBLIC \"-//Apple//DTD PLIST 1.0//EN\" \"http://www.apple.com/DTDs/PropertyList-1.0.dtd\">\n"
        "<plist version=\"1.0\">\n<dict>\n%s</dict>\n</plist>\n", dict_body);
    int ok = len > 0 && len < (int)sizeof plist && write(fd, plist, (size_t)len) == len;
    fchown(fd, mobile.st_uid, mobile.st_gid);
    fchmod(fd, 0600);
    close(fd);
    return ok ? 1 : -1;
}

/* Returns 1 written, 0 already present, -1 failed. */
static int mark_migrated(int var) {
    char build[32], body[128];
    if (system_build(build, sizeof build) != 0) return -1;
    snprintf(body, sizeof body, "\t<key>LastSystemVersion</key>\n\t<string>%s</string>\n", build);
    return write_mobile_prefs(var, MIGRATION_PREFS, body);
}

/* Setup assistant (35-autoboot, 2026-12-09): on a fresh RAM /private/var SpringBoard logs "BYSetupAssistantNeedsToRun
   is YES because !setupDone" and wants the Hello/setup flow, which needs activation, the SEP and touch. The setup
   assistant's own switch ForceNoBuddy ("BYSetupAssistantNeedsToRun is NO due to ForceNoBuddy", 21H461 Setup code)
   is not honoured on this build, so SetupDone/SetupFinishedAllSteps record a completed setup and SetupVersion 11
   passes the iPhone check (SetupAssistant 21H461: "upgrade mini buddy" unless SetupVersion > 10, 38-autoboot2);
   the later mini-buddies run only on ShouldRun* flags we never set. RAM /var only. */
#define PURPLEBUDDY_PREFS "mobile/Library/Preferences/com.apple.purplebuddy.plist"

static int mark_setup_done(int var) {
    return write_mobile_prefs(var, PURPLEBUDDY_PREFS,
        "\t<key>ForceNoBuddy</key>\n\t<true/>\n"
        "\t<key>SetupDone</key>\n\t<true/>\n"
        "\t<key>SetupFinishedAllSteps</key>\n\t<true/>\n"
        "\t<key>SetupVersion</key>\n\t<integer>11</integer>\n");
}

/* No-SEP, so report HasSEP=false to MobileGestalt (41-autoboot3, 2026-12-09). With the setup gate passed, SpringBoard's
   startup hangs forever in the kernel: its main thread calls ACMContextCreate (AppleCredentialManager) through the SEP
   user client, which never answers without a live SEP (stackshot spindump.14: SpringBoard -> SpringBoardFoundation
   +203880 -> ACMContextCreate -> IOKit -> blocked). SpringBoardFoundation chooses SBFUserAuthenticationModelSEP vs
   ...ModelJournaledDefaults purely on MGGetBoolAnswer("HasSEP") (SBF 0x190071060: adrp "HasSEP"; bl MGGetBoolAnswer;
   cbz -> JournaledDefaults). libMobileGestalt computes HasSEP from the device-tree node IODeviceTree:/arm-io/sep (which
   this boot still advertises) but first consults the per-user override plist below (the only override file this build
   reads, xref 0x1a0206018). The obfuscated question key for "HasSEP" is base64(md5("MGCopyAnswer" "HasSEP"))[:22] =
   "7DfjbzhvH/GDkhio1dv8fA", verified byte-for-byte in libMobileGestalt 21H461. We publish it both flat and under
   CacheExtra so whichever shape the reader expects delivers false; the stray key is a question no one asks. Forcing
   the whole device to "no SEP" matches the truth of a SEP-less boot and keeps SEP-trusting daemons off the dead SEP.
   RAM /var only; reversible by not writing it. UNPROVEN until a boot draws (or doesn't draw) the lock screen. */
#define MOBILEGESTALT_PREFS "mobile/Library/Preferences/com.apple.MobileGestalt.plist"
#define MG_HASSEP_KEY "7DfjbzhvH/GDkhio1dv8fA"

static int mark_no_sep(int var) {
    return write_mobile_prefs(var, MOBILEGESTALT_PREFS,
        "\t<key>" MG_HASSEP_KEY "</key>\n\t<false/>\n"
        "\t<key>CacheExtra</key>\n\t<dict>\n"
        "\t\t<key>" MG_HASSEP_KEY "</key>\n\t\t<false/>\n"
        "\t</dict>\n");
}

static int boot_arg_present(const char *word) {
    char args[1024] = {0};
    size_t len = sizeof args - 1;
    if (sysctlbyname("kern.bootargs", args, &len, NULL, 0) != 0) return 0;
    size_t wl = strlen(word);
    for (char *p = args; (p = strstr(p, word)); p += wl)
        if ((p == args || p[-1] == ' ') && (p[wl] == ' ' || p[wl] == 0)) return 1;
    return 0;
}

/* 78-baseband-plan.md section 35: the phone's own factory data, as iOS's mount phase does (stock /sbin/mount -P 1):
   the Hardware volume at /private/var/hardware (here read-only), then bindfs its FactoryData copy onto
   /System/Library/Caches/com.apple.factorydata, the only place libamsupport reads (CommCenter's baseband calibration and
   provisioning, bbcl/bbpv). Only on the modem stage (boot-arg plusra1n-modem=1). Read-only; refuses anything whose
   FactoryData folder is not where the Hardware volume keeps it. */
#define HW_MOUNT "/private/var/hardware"
#define FDR_SOURCE HW_MOUNT "/FactoryData/System/Library/Caches/com.apple.factorydata"
#define FDR_DEST "/System/Library/Caches/com.apple.factorydata"
static void mount_factory_data(void) {
    char *argv[] = {"mount_apfs", "-o", "ro,nodev,nosuid", "/dev/disk1s5", HW_MOUNT, NULL};
    if (run("/sbin/mount_apfs", argv) != 0) { console("plusra1n-earlyboot: Hardware volume not mounted\n"); return; }
    struct statfs fs;
    if (statfs(FDR_SOURCE, &fs) != 0 || strcmp(fs.f_mntonname, HW_MOUNT) != 0 || !(fs.f_flags & MNT_RDONLY)) {
        unmount(HW_MOUNT, 0);
        console("plusra1n-earlyboot: disk1s5 has no factory data where the Hardware volume keeps it; unmounted\n");
        return;
    }
    if (mount("bindfs", FDR_DEST, MNT_RDONLY | MNT_NOSUID | MNT_NODEV | MNT_DONTBROWSE, (void *)FDR_SOURCE) == 0)
        console("plusra1n-earlyboot: factory data bound read-only\n");
    else
        console("plusra1n-earlyboot: factory data bind failed\n");
}

/* RAM /private/var size in MB: boot-arg plusra1n-varsize=<MB> (256..1024), else 512 (78-baseband-plan.md section 33:
   with the SEP working, 512 MB filled up within minutes of Setup on 2026-12-12). */
static long var_size_mb(void) {
    char args[1024] = {0};
    size_t len = sizeof args - 1;
    if (sysctlbyname("kern.bootargs", args, &len, NULL, 0) != 0) return 512;
    const char *key = "plusra1n-varsize=";
    for (char *p = args; (p = strstr(p, key)); p += strlen(key)) {
        if (p != args && p[-1] != ' ') continue;
        char *end = NULL;
        long mb = strtol(p + strlen(key), &end, 10);
        if (end && (*end == ' ' || *end == 0) && mb >= 256 && mb <= 1024) return mb;
    }
    return 512;
}

/* 78-baseband-plan.md section 53 (Route 1 step 3, EXPERIMENTAL): on the realkeybag boot only (boot-args
   plusra1n-realkeybag=1 AND plusra1n-datavol=<9..32>), /private/var is the persistent iOS 17 Data volume install17 data
   made, not the RAM tmpfs. Mounted read-write (nodev,nosuid), then kept only if it is apfs, really on /private/var,
   writable, and carries install17 data's marker; anything else is unmounted and the boot falls back to the RAM tmpfs.
   Slots 1-8 (the stock volumes, iOS 16's Data at disk1s2, and disk1s8) are never mounted here. */
#define DATAVOL_KEY "plusra1n-datavol="
#ifndef MNT_CPROTECT
#define MNT_CPROTECT 0x00000080
#endif
#define DATA_MARKER "/private/var/.plusra1n-data17"
#define DATA_MARKER_PREFIX "plusra1n-data17 "
static int data_slot(void) {
    if (!boot_arg_present("plusra1n-realkeybag=1")) return 0;
    char args[1024] = {0};
    size_t len = sizeof args - 1;
    if (sysctlbyname("kern.bootargs", args, &len, NULL, 0) != 0) return 0;
    for (char *p = args; (p = strstr(p, DATAVOL_KEY)); p += strlen(DATAVOL_KEY)) {
        if (p != args && p[-1] != ' ') continue;
        char *end = NULL;
        long slot = strtol(p + strlen(DATAVOL_KEY), &end, 10);
        if (end && (*end == ' ' || *end == 0) && slot >= 9 && slot <= 32) return (int)slot;
    }
    return 0;
}

static int data_marker_ok(void) {
    int fd = openat(AT_FDCWD, DATA_MARKER, O_RDONLY | O_NOFOLLOW);   /* read-only */
    if (fd < 0) return 0;
    char buf[64] = {0};
    ssize_t n = read(fd, buf, sizeof buf - 1);
    close(fd);
    return n > (ssize_t)strlen(DATA_MARKER_PREFIX) && !strncmp(buf, DATA_MARKER_PREFIX, strlen(DATA_MARKER_PREFIX));
}

/* 1 = the persistent Data volume is on /private/var and checked; 0 = not used (RAM tmpfs follows). */
static int mount_data_volume(int slot) {
    char dev[32], line[128];
    snprintf(dev, sizeof dev, "/dev/disk1s%d", slot);
    char *argv[] = {"mount_apfs", "-o", "nodev,nosuid", dev, "/private/var", NULL};
    if (run("/sbin/mount_apfs", argv) != 0) {
        snprintf(line, sizeof line, "plusra1n-earlyboot: Data volume %s did not mount; RAM /private/var instead\n", dev);
        console(line);
        return 0;
    }
    struct statfs fs;
    const char *why = NULL;
    if (statfs("/private/var", &fs) != 0) why = "statfs failed";
    else if (strcmp(fs.f_fstypename, "apfs")) why = "not apfs";
    else if (strcmp(fs.f_mntonname, "/private/var")) why = "not on /private/var";
    else if (fs.f_flags & MNT_RDONLY) why = "mounted read-only";
    else if (!data_marker_ok()) why = "no install17 data marker";
    if (why) {
        unmount("/private/var", 0);
        snprintf(line, sizeof line, "plusra1n-earlyboot: %s refused (%s), unmounted; RAM /private/var instead\n", dev, why);
        console(line);
        return 0;
    }
    snprintf(line, sizeof line, "plusra1n-earlyboot: persistent /private/var = %s (%s)\n", dev,
             (fs.f_flags & MNT_CPROTECT) ? "content protection on" : "NO content protection: the real keybag will refuse");
    console(line);
    return 1;
}

int main(void) {
    int made_containers = 0;
    /* Keep a handle on the system volume's /private/var before the tmpfs hides it. */
    int skeleton = open("/private/var", O_RDONLY | O_DIRECTORY);
    int slot = data_slot();
    if (!slot || !mount_data_volume(slot)) {
        char size[16];
        snprintf(size, sizeof size, "%ldm", var_size_mb());
        char *mount_argv[] = {"mount_tmpfs", "-s", size, "/private/var", NULL};
        char line[96];
        snprintf(line, sizeof line, "plusra1n-earlyboot: RAM /private/var %s\n", size);
        console(line);
        if (run("/sbin/mount_tmpfs", mount_argv) != 0) {
            fprintf(stderr, "plusra1n-earlyboot: tmpfs on /private/var failed (errno %d)\n", errno);
            return 0;                              /* keep booting: launchd shows what fails next */
        }
    }
    int var = open("/private/var", O_RDONLY | O_DIRECTORY);
    if (skeleton >= 0 && var >= 0) copy_tree(skeleton, var, 0);
    if (boot_arg_present("plusra1n-modem=1")) mount_factory_data();
    if (var >= 0) {
        /* F3-noSEP: keybagd's boot task needs the SEP to create /private/var/keybags; without it usermanagerd cannot write
           persona.kb/usersession.kb, aborts, and containermanagerd (and every sandboxed daemon behind it) waits forever. */
        mkdirat(var, "keybags", 0700);
        fchownat(var, "keybags", 0, 0, AT_SYMLINK_NOFOLLOW);
        fchmodat(var, "keybags", 0700, 0);
        made_containers = make_containers(var);
        int marked = mark_migrated(var);
        console(marked == 1 ? "plusra1n-earlyboot: migration marker written (LastSystemVersion)\n"
                : marked == 0 ? "plusra1n-earlyboot: migration marker already present\n"
                : "plusra1n-earlyboot: migration marker NOT written\n");
        int setup = mark_setup_done(var);
        console(setup == 1 ? "plusra1n-earlyboot: setup assistant marked done (ForceNoBuddy)\n"
                : setup == 0 ? "plusra1n-earlyboot: setup assistant prefs already present\n"
                : "plusra1n-earlyboot: setup assistant prefs NOT written\n");
        int nosep = mark_no_sep(var);
        console(nosep == 1 ? "plusra1n-earlyboot: MobileGestalt HasSEP forced false (no SEP)\n"
                : nosep == 0 ? "plusra1n-earlyboot: MobileGestalt override already present\n"
                : "plusra1n-earlyboot: MobileGestalt override NOT written\n");
    }
    if (skeleton >= 0) close(skeleton);
    if (var >= 0) close(var);
    console("plusra1n-earlyboot: RAM /private/var ready\n");
    {   /* F4: how many container directories this boot had to create (0 means the skeleton already had them all). */
        char line[96];
        snprintf(line, sizeof line, "plusra1n-earlyboot: container directories created: %d\n", made_containers);
        console(line);
    }
    /* SSH over USB (usbmuxd forwards the Mac's iproxy). Started first so it listens before the phone is on USB. */
    char *dropbear_argv[] = {"dropbear", "-E", "-p", "22", NULL};
    if (detach("/usr/local/bin/dropbear", dropbear_argv) < 0) {
        fprintf(stderr, "plusra1n-earlyboot: dropbear did not start\n");
        console("plusra1n-earlyboot: dropbear did not start\n");
    } else {
        console("plusra1n-earlyboot: dropbear started\n");
    }
    /* USB device mode: sets the usbmux description configd would set after lockdownd (plusra1n-usb.c). */
    char *usb_argv[] = {"plusra1n-usb", NULL};
    if (detach("/usr/local/bin/plusra1n-usb", usb_argv) < 0)
        console("plusra1n-earlyboot: plusra1n-usb did not start\n");
    else
        console("plusra1n-earlyboot: plusra1n-usb started\n");
    /* No SEP: usermanagerd writes only the system-session persona set; plusra1n-persona adds the foreground
       user's set once usermanagerd has written the keybags (plusra1n-persona.c). RAM /private/var only. */
    char *persona_argv[] = {"plusra1n-persona", NULL};
    if (detach("/usr/local/bin/plusra1n-persona", persona_argv) < 0)
        console("plusra1n-earlyboot: plusra1n-persona did not start\n");
    else
        console("plusra1n-earlyboot: plusra1n-persona started\n");
    return 0;
}
