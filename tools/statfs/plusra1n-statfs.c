/* plusra1n-statfs: print "<available-bytes> <block-size> <total-blocks>" for each path, via statfs(2).
 * Read-only; used by the install free-space preflight because the 16.1 SSHRD has no df. */
#include <stdio.h>
#include <sys/mount.h>

int main(int argc, char **argv) {
    if (argc < 2) { fprintf(stderr, "usage: plusra1n-statfs <path>...\n"); return 64; }
    int status = 0;
    for (int i = 1; i < argc; i++) {
        struct statfs s;
        if (statfs(argv[i], &s) != 0) { perror(argv[i]); status = 1; continue; }
        printf("%llu %u %llu %s\n", (unsigned long long)s.f_bavail * s.f_bsize, s.f_bsize,
               (unsigned long long)s.f_blocks, s.f_mntonname);
    }
    return status;
}
