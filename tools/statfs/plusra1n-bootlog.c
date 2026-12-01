/* plusra1n-bootlog: boot-time diagnostics for the ported full system. Started by the existing launchd job
 * com.plusra1n.ssh1.capture (its capture.sh just execs this), so the signed launchd cache is unchanged.
 * At fixed times after launch it writes, into /private/preboot/plusra1n-bootlog/ (Preboot mounts from the SSHRD
 * without SEP) and best-effort into /private/var/log/plusra1n-bootlog/:
 *   dmesg-<t>.txt (kernel log via proc_kmsgbuf), ps-<t>.txt, mount-<t>.txt, and ioreg at 20 s and 60 s.
 * The iPad 16.1 rootfs has no mkdir/date/sync binaries, hence C. Read back with: ./run.sh bootlog fetch */
#include <errno.h>
#include <fcntl.h>
#include <spawn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

extern int proc_kmsgbuf(void *buffer, uint32_t buffersize);
extern char **environ;

static const char *dirs[] = {"/private/preboot/plusra1n-bootlog", "/private/var/log/plusra1n-bootlog"};

static void run_to(const char *dir, const char *name, char *const argv[]) {
    char path[512];
    snprintf(path, sizeof path, "%s/%s", dir, name);
    int fd = open(path, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (fd < 0) return;
    posix_spawn_file_actions_t fa;
    posix_spawn_file_actions_init(&fa);
    posix_spawn_file_actions_adddup2(&fa, fd, 1);
    posix_spawn_file_actions_adddup2(&fa, fd, 2);
    pid_t pid;
    if (posix_spawn(&pid, argv[0], &fa, NULL, argv, environ) == 0) {
        int status;
        waitpid(pid, &status, 0);
    } else {
        dprintf(fd, "spawn %s failed: %s\n", argv[0], strerror(errno));
    }
    posix_spawn_file_actions_destroy(&fa);
    close(fd);
}

static void write_kmsg(const char *dir, int t) {
    static char buffer[1 << 20];
    char path[512];
    snprintf(path, sizeof path, "%s/dmesg-%d.txt", dir, t);
    int got = proc_kmsgbuf(buffer, sizeof buffer);
    FILE *f = fopen(path, "w");
    if (!f) return;
    if (got <= 0) fprintf(f, "proc_kmsgbuf failed: %s\n", strerror(errno));
    for (int i = 0; i < got; i++) if (buffer[i]) fputc(buffer[i], f);
    fclose(f);
}

static void stamp(const char *dir, const char *name, int t) {
    char path[512];
    snprintf(path, sizeof path, "%s/%s", dir, name);
    FILE *f = fopen(path, "a");
    if (!f) return;
    fprintf(f, "t=%d unix=%ld pid=%d\n", t, (long)time(NULL), getpid());
    fclose(f);
}

int main(void) {
    char *mount_uw[] = {"/sbin/mount", "-uw", "/private/preboot", NULL};
    run_to("/private/var/tmp", "plusra1n-bootlog-mount-uw.txt", mount_uw);   /* Preboot is usually read-only */
    for (size_t d = 0; d < 2; d++) mkdir(dirs[d], 0700);
    static const int steps[] = {2, 3, 5, 10, 10, 10, 20, 30, 30, 60, 120, 300};
    int t = 0;
    for (size_t d = 0; d < 2; d++) stamp(dirs[d], "progress.txt", 0);
    for (size_t i = 0; i < sizeof steps / sizeof steps[0]; i++) {
        sleep(steps[i]);
        t += steps[i];
        for (size_t d = 0; d < 2; d++) {
            mkdir(dirs[d], 0700);                       /* /private/var may only now be mounted */
            char name[64];
            write_kmsg(dirs[d], t);
            char *ps[] = {"/bin/ps", "-axo", "pid,ppid,stat,etime,command", NULL};
            snprintf(name, sizeof name, "ps-%d.txt", t); run_to(dirs[d], name, ps);
            char *mnt[] = {"/sbin/mount", NULL};
            snprintf(name, sizeof name, "mount-%d.txt", t); run_to(dirs[d], name, mnt);
            if (t == 20 || t == 60) {
                char *io[] = {"/usr/sbin/ioreg", "-l", "-w", "0", NULL};
                snprintf(name, sizeof name, "ioreg-%d.txt", t); run_to(dirs[d], name, io);
            }
            stamp(dirs[d], "progress.txt", t);
        }
        sync();
    }
    return 0;
}
