/* plusra1n-earlyboot: runs in place of iOS 17's `mount -P 1` boot task on the first storage boots (INSTALL_PLAN.md F0,
   F3-noSEP). It never touches the Data volume: it mounts a RAM tmpfs on /private/var, copies the system volume's own
   small /private/var skeleton into it (skipping staged_system_apps), then starts dropbear on port 22 and plusra1n-usb
   (puts the phone on USB as a usbmux device; on iOS 17 nothing else does that on these boots, see plusra1n-usb.c).
   Everything it writes is in RAM. Exits 0 (launchd requires success). Progress goes to /dev/console. */
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <spawn.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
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

int main(void) {
    /* Keep a handle on the system volume's /private/var before the tmpfs hides it. */
    int skeleton = open("/private/var", O_RDONLY | O_DIRECTORY);
    char *mount_argv[] = {"mount_tmpfs", "-s", "512m", "/private/var", NULL};
    if (run("/sbin/mount_tmpfs", mount_argv) != 0) {
        fprintf(stderr, "plusra1n-earlyboot: tmpfs on /private/var failed (errno %d)\n", errno);
        return 0;                              /* keep booting: launchd shows what fails next */
    }
    int var = open("/private/var", O_RDONLY | O_DIRECTORY);
    if (skeleton >= 0 && var >= 0) copy_tree(skeleton, var, 0);
    if (var >= 0) {
        /* F3-noSEP: keybagd's boot task needs the SEP to create /private/var/keybags; without it usermanagerd cannot write
           persona.kb/usersession.kb, aborts, and containermanagerd (and every sandboxed daemon behind it) waits forever. */
        mkdirat(var, "keybags", 0700);
        fchownat(var, "keybags", 0, 0, AT_SYMLINK_NOFOLLOW);
        fchmodat(var, "keybags", 0700, 0);
    }
    if (skeleton >= 0) close(skeleton);
    if (var >= 0) close(var);
    console("plusra1n-earlyboot: RAM /private/var ready\n");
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
    return 0;
}
