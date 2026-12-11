/* plusra1n-keybag: the iOS 17 storage boot's `keybag` boot task (77-sep-storage-plan.md). launchd runs it after
   data-protection (plusra1n-sep: the SEP) and before usermanagerd --init, launchd_cache_loader and every LaunchDaemon
   (SpringBoard, keybagd). Stock iOS runs `keybagd --init` here, which is fatal without a system keybag (it writes NVRAM
   auto-boot=false and reboots, plan 76 section 4), so it is never run.

   Stages (boot-args, set by boot17 from STORAGE_SEP; one disk1s8 install serves all of them):
     - no plusra1n-keybag=1 (SEP-less boot, or S1 'sep'): does nothing, exits 0, exactly like plusra1n-noop.
     - plusra1n-keybag=1 (S2 'keybag'): gates first, then the no-passcode RAM system keybag. Until that step is built
       from the research (which API, which entitlements, whether it needs an unlock, and proof that it never reaches
       Effaceable storage), this build REFUSES after the gates.
   Gates (S2): aks-endpoint=0 absent (AKS really talks to the SEP); the devicetree's /defaults no-effaceable-storage
   (NOEFF-1) present, so AKS keeps the bag key out of Effaceable (NAND); the SEP's sks endpoint with AppleSEPKeyStore attached
   (plusra1n-sep's marker is only logged); /private/var is the RAM tmpfs; no systembag.kb yet. Everything it writes is in RAM. Exits 0 always
   (the boot task has RequireSuccess): a refusal only means the boot goes on without a keybag. */
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/sysctl.h>
#include <time.h>
#include <unistd.h>
#include <CoreFoundation/CoreFoundation.h>
#include <IOKit/IOKitLib.h>

#define GATE_ARG "plusra1n-keybag=1"
#define AKS_FAST_FAIL "aks-endpoint=0"
#define NOEFF_PROPERTY "no-effaceable-storage"
#define SEP_UP "/private/var/db/plusra1n/plusra1n-sep.up"
#define KEYBAGS "/private/var/keybags"
#define SYSTEMBAG KEYBAGS "/systembag.kb"
#define LOG "/private/var/log/plusra1n-keybag.log"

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
    if (fd >= 0) { write(fd, "plusra1n-keybag: ", 17); write(fd, line, (size_t)n); close(fd); }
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

static int dt_property_present(const char *path, const char *name)
{
    io_registry_entry_t e = IORegistryEntryFromPath(kIOMainPortDefault, path);
    if (e == MACH_PORT_NULL) return 0;
    CFStringRef key = CFStringCreateWithCString(NULL, name, kCFStringEncodingUTF8);
    CFTypeRef value = key ? IORegistryEntryCreateCFProperty(e, key, NULL, 0) : NULL;
    if (key) CFRelease(key);
    IOObjectRelease(e);
    if (!value) return 0;
    CFRelease(value);
    return 1;
}

static int sep_endpoint_present(const char *name)
{
    io_service_t s = IOServiceGetMatchingService(kIOMainPortDefault, IOServiceNameMatching(name));
    if (s == MACH_PORT_NULL) return 0;
    IOObjectRelease(s);
    return 1;
}

static int keystore_attached(void)
{
    io_service_t s = IOServiceGetMatchingService(kIOMainPortDefault, IOServiceMatching("AppleSEPKeyStore"));
    if (s == MACH_PORT_NULL) return 0;
    IOObjectRelease(s);
    return 1;
}

static int var_is_tmpfs(void)
{
    struct statfs st;
    return statfs("/private/var", &st) == 0 && !strcmp(st.f_fstypename, "tmpfs");
}

static int stop(const char *why)
{
    say("REFUSED: %s. The boot goes on without a system keybag; nothing was written outside RAM.", why);
    return 0;
}

int main(void)
{
    if (!boot_arg_present(GATE_ARG)) return 0;      /* SEP-less or S1: exactly plusra1n-noop (writes nothing) */
    log_fd = open(LOG, O_WRONLY | O_CREAT | O_APPEND | O_NOFOLLOW, 0644);
    say("start (%ld)", (long)time(NULL));
    if (!var_is_tmpfs()) return stop("/private/var is not the RAM tmpfs");
    if (boot_arg_present(AKS_FAST_FAIL)) return stop("boot-arg " AKS_FAST_FAIL " is set: AKS would not talk to the SEP");
    if (!dt_property_present("IODeviceTree:/defaults", NOEFF_PROPERTY))
        return stop("the devicetree has no /defaults " NOEFF_PROPERTY " (NOEFF-1): the bag key could reach Effaceable");
    struct stat st;
    /* The live SEP is the gate: keybag also runs after a userspace reboot, when plusra1n-sep (data-protection) does
       not, so plusra1n-sep's marker is only logged (seputil verifier). */
    if (!sep_endpoint_present("sep-endpoint,sks") || !keystore_attached())
        return stop("the SEP's sks endpoint with AppleSEPKeyStore is not present");
    if (stat(SEP_UP, &st) != 0) say("note: plusra1n-sep's marker " SEP_UP " is missing (userspace reboot?)");
    if (lstat(SYSTEMBAG, &st) == 0) return stop("a system keybag already exists (" SYSTEMBAG ")");
    say("gates passed: RAM /private/var, no " AKS_FAST_FAIL ", /defaults " NOEFF_PROPERTY ", SEP up, no system keybag");
    /* The no-passcode RAM system keybag step goes here once the research has settled it (77-sep-storage-plan.md). */
    return stop("the keybag creation step is not built into this version yet");
}
