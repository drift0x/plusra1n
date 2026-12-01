/* plusra1n-dmesg: print the kernel message buffer via proc_kmsgbuf() (what dmesg uses). Read-only; the SSHRDs
 * have no dmesg. proc_kmsgbuf lives in libSystem but is not declared in the iOS SDK headers. */
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>

extern int proc_kmsgbuf(void *buffer, uint32_t buffersize);

int main(void) {
    uint32_t size = 1 << 20;                  /* comfortably above the 16 KiB+ kernel buffer */
    char *buffer = calloc(1, size);
    if (!buffer) return 2;
    int got = proc_kmsgbuf(buffer, size);
    if (got <= 0) { perror("proc_kmsgbuf"); return 1; }
    for (int i = 0; i < got; i++) if (buffer[i]) putchar(buffer[i]);
    putchar('\n');
    return 0;
}
