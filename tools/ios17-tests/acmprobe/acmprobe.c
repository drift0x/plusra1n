/* acmprobe: read-only Apple Credential Manager probe for the iOS 17 storage boot (78-baseband-plan.md section 15).
   On the S2 boots the SEP answers every ACM command except the init with kACMErrorBadParameter (-3), although the
   requests are built exactly as on iOS 16.7. This asks the SEP the simplest questions, through iOS 17's own userland
   ACM library (LocalAuthentication, dlopen'ed so a missing symbol is reported, not a launch failure):
     1. ACMPing()                              command 29, no payload: does any normal command get through?
     2. ACMGetEnvironmentVariable(var, &value) command 25, read only, for var 0..47: is -3 per variable or for all?
     3. ACMContextCreate(&ctx)                 command 36 (activation's key step); a created context is deleted at
                                               once with ACMContextDelete(ctx, true).
   It never sets a variable, never sends kernel-control, TRM, SEP-control or credential commands, and never keeps a
   context. Signatures read from the macOS LocalAuthentication exports (same AppleCredentialManager source). */
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define LA "/System/Library/Frameworks/LocalAuthentication.framework/LocalAuthentication"

typedef int (*ping_fn)(void);
typedef int (*getenv_fn)(uint32_t, void *);
typedef int (*create_fn)(void **);
typedef int (*delete_fn)(void *, int);

int main(void)
{
    setvbuf(stdout, NULL, _IONBF, 0);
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
