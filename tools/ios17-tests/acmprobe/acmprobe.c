/* acmprobe: read-only Apple Credential Manager probe for the iOS 17 storage boot (78-baseband-plan.md section 15).
   On the S2 boots the SEP answers every ACM command except the init with kACMErrorBadParameter (-3), although the
   requests are built exactly as on iOS 16.7. This asks the SEP the simplest questions, through iOS 17's own userland
   ACM library (LocalAuthentication, dlopen'ed so a missing symbol is reported, not a launch failure):
     1. ACMPing()                              command 29, no payload: does any normal command get through?
     2. ACMGetEnvironmentVariable(var, &value) command 25, read only, for var 0..47: is -3 per variable or for all?
     3. ACMContextCreate(&ctx)                 command 36 (activation's key step); a created context is deleted at
                                               once with ACMContextDelete(ctx, true).
   It never sets a variable, never sends kernel-control, TRM, SEP-control or credential commands, and never keeps a
   context. Signatures read from the macOS LocalAuthentication exports (same AppleCredentialManager source).

   `acmprobe raw` (78 section 18): talks to the AppleCredentialManager user client directly (selector 0 =
   extPerformCommand, struct in / struct out) with hand-built commands, 'SCRD' <cmd> <b5> <b6> <b7> + payload, the
   layout LibCall_BuildCommand writes. Only ping (cmd 29) is varied: byte 5 swept 0..255, then byte 6 swept 0..255
   (each sweep stops at the first success); then controls: plain ping, ping with a 4-byte zero payload, and one
   unknown command number (240, no payload) to see whether the SEP answers it differently from ping. No other
   command is sent. IOKit is dlopen'ed (Versions/A path on the stock 15.8.8 ramdisk, which has no shared
   cache). Built for iOS 15.0 so the same binary runs on the 15.8.8 ramdisk baseline (78 section 20) and on iOS 17. */
#include <dlfcn.h>
#include <mach/mach.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define LA "/System/Library/Frameworks/LocalAuthentication.framework/LocalAuthentication"
#define IOKIT "/System/Library/Frameworks/IOKit.framework/IOKit"
#define IOKIT_A "/System/Library/Frameworks/IOKit.framework/Versions/A/IOKit"   /* 15.8.8 ramdisk: no shared cache */
#define CMD_PING 29
#define CMD_UNKNOWN 240

typedef int (*ping_fn)(void);
typedef int (*getenv_fn)(uint32_t, void *);
typedef int (*create_fn)(void **);
typedef int (*delete_fn)(void *, int);

typedef void *(*matching_fn)(const char *);
typedef uint32_t (*getservice_fn)(uint32_t, void *);
typedef int (*open_fn)(uint32_t, uint32_t, uint32_t, uint32_t *);
typedef int (*structcall_fn)(uint32_t, uint32_t, const void *, size_t, void *, size_t *);
typedef int (*close_fn)(uint32_t);
typedef int (*release_fn)(uint32_t);

static structcall_fn call_struct;
static uint32_t conn;

static int send_cmd(uint8_t cmd, uint8_t b5, uint8_t b6, uint8_t b7, uint32_t payload_len)
{
    uint8_t in[16];
    memset(in, 0, sizeof in);
    memcpy(in, "DRCS", 4);                  /* 'SCRD' as the little-endian word 0x53435244 */
    in[4] = cmd; in[5] = b5; in[6] = b6; in[7] = b7;
    size_t out_len = 0;
    return call_struct(conn, 0, in, 8 + payload_len, NULL, &out_len);
}

static void sweep(const char *name, int byte_index)
{
    int codes[16], counts[16], kinds = 0, other = 0, first_ok = -1;
    for (int v = 0; v < 256; v++) {
        int rc = send_cmd(CMD_PING, byte_index == 5 ? v : 0, byte_index == 6 ? v : 0, 0, 0);
        int k = 0;
        while (k < kinds && codes[k] != rc) k++;
        if (k == kinds) {
            if (kinds < 16) {
                codes[kinds] = rc; counts[kinds] = 0; kinds++;
                printf("%s: first value giving 0x%08x: %d\n", name, (unsigned)rc, v);
            } else {
                k = -1;
            }
        }
        if (k >= 0) counts[k]++; else other++;
        if (rc == 0) { first_ok = v; break; }
    }
    printf("%s summary:", name);
    for (int k = 0; k < kinds; k++) printf(" 0x%08x x%d", (unsigned)codes[k], counts[k]);
    printf(" | other codes %d | first success: %d\n", other, first_ok);
}

static int raw_mode(void)
{
    void *iokit = dlopen(IOKIT, RTLD_NOW);
    if (!iokit) iokit = dlopen(IOKIT_A, RTLD_NOW);
    if (!iokit) { printf("IOKIT_DLOPEN_FAILED %s\n", dlerror()); return 2; }
    matching_fn matching = (matching_fn)dlsym(iokit, "IOServiceMatching");
    getservice_fn getservice = (getservice_fn)dlsym(iokit, "IOServiceGetMatchingService");
    open_fn open_service = (open_fn)dlsym(iokit, "IOServiceOpen");
    close_fn close_service = (close_fn)dlsym(iokit, "IOServiceClose");
    release_fn release = (release_fn)dlsym(iokit, "IOObjectRelease");
    call_struct = (structcall_fn)dlsym(iokit, "IOConnectCallStructMethod");
    if (!matching || !getservice || !open_service || !close_service || !release || !call_struct) {
        printf("IOKIT_SYMBOL_MISSING\n");
        return 2;
    }
    uint32_t service = getservice(0, matching("AppleCredentialManager"));
    if (!service) { printf("raw: no AppleCredentialManager service\n"); return 2; }
    int rc = open_service(service, mach_task_self(), 0, &conn);
    release(service);
    printf("raw: IOServiceOpen=0x%08x\n", (unsigned)rc);
    if (rc != 0) return 2;

    sweep("raw ping byte5", 5);
    sweep("raw ping byte6", 6);
    printf("raw control ping=0x%08x\n", (unsigned)send_cmd(CMD_PING, 0, 0, 0, 0));
    printf("raw control ping+4=0x%08x\n", (unsigned)send_cmd(CMD_PING, 0, 0, 0, 4));
    printf("raw control unknown cmd %d=0x%08x\n", CMD_UNKNOWN, (unsigned)send_cmd(CMD_UNKNOWN, 0, 0, 0, 0));
    close_service(conn);
    printf("ACMPROBE_RAW_END\n");
    return 0;
}

int main(int argc, char **argv)
{
    setvbuf(stdout, NULL, _IONBF, 0);
    if (argc > 1 && strcmp(argv[1], "raw") == 0) return raw_mode();
    void *la = dlopen(LA, RTLD_NOW);
    if (!la) { printf("LA_DLOPEN_FAILED %s\n", dlerror()); return 2; }
    ping_fn ping = (ping_fn)dlsym(la, "ACMPing");
    getenv_fn getenv_acm = (getenv_fn)dlsym(la, "ACMGetEnvironmentVariable");
    create_fn create = (create_fn)dlsym(la, "ACMContextCreate");
    delete_fn delete_ctx = (delete_fn)dlsym(la, "ACMContextDelete");
    printf("symbols: ACMPing=%s ACMGetEnvironmentVariable=%s ACMContextCreate=%s ACMContextDelete=%s\n",
           ping ? "yes" : "missing", getenv_acm ? "yes" : "missing", create ? "yes" : "missing",
           delete_ctx ? "yes" : "missing");

    if (ping) printf("ACMPing=%d\n", ping());

    if (getenv_acm) {
        int ok = 0, bad = 0, other = 0;
        for (uint32_t var = 0; var < 48; var++) {
            uint8_t value[64];
            memset(value, 0, sizeof value);
            int rc = getenv_acm(var, value);
            uint64_t v64;
            memcpy(&v64, value, sizeof v64);
            printf("ACMGetEnvironmentVariable(%u)=%d value=0x%llx\n", var, rc, (unsigned long long)v64);
            if (rc == 0) ok++; else if (rc == -3) bad++; else other++;
        }
        printf("ACMGetEnvironmentVariable summary: ok=%d bad_parameter=%d other=%d\n", ok, bad, other);
    }

    if (create) {
        void *ctx = NULL;
        int rc = create(&ctx);
        printf("ACMContextCreate=%d ctx=%s\n", rc, ctx ? "set" : "null");
        if (rc == 0 && ctx && delete_ctx) printf("ACMContextDelete=%d\n", delete_ctx(ctx, 1));
    }
    printf("ACMPROBE_END\n");
    return 0;
}
