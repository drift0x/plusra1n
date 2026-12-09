/* plusra1n-persona: gives the foreground user session a persona set on the SEP-less iOS 17 storage boot (30-seed,
   2026-12-09). Started detached by plusra1n-earlyboot; everything it touches is in the RAM /private/var.

   Why: without the Secure Enclave, usermanagerd's early-boot task creates the foreground session (uid 501) in
   /private/var/keybags/usersession.kb but writes only the system-session persona set (key FFFFFFFF-...) to
   persona.kb. Every per-user persona lookup (key = the session UUID) then fails, containermanagerd loops in
   -[MCMUserIdentityCache _lock_resync], lsd/pkd abort and SpringBoard never gets past its Control Center setup.
   Verified by hand on 30-seed: adding the set below and restarting usermanagerd clears every persona error.

   usermanagerd does create the user's personas in the KERNEL before its save fails: a SYSTEM_PROXY persona (lsd, pkd,
   syncdefaultsd run as it; id 200 on 30-seed) and a DEFAULT one (id 1000), each named with a fresh UUID. containermanagerd
   maps a client's kernel persona name to a user identity through usermanagerd's list, so the set we add must carry
   exactly those ids and names (30-seed: random names gave "Found (null) for <name>"; the kernel's gave containers).

   What: wait for usersession.kb + persona.kb and for uid 501's two kernel personas, add (once) a set keyed by the
   foreground session's MKBUserSessionUUID - System(3) = the SYSTEM_PROXY persona, Default(5, id 199) copied from the
   system-session set, Universal(4) and Personal(0) = the DEFAULT persona, each with UserPersonaUserODUUID = the
   session UUID - write it atomically, then SIGKILL usermanagerd so launchd starts a fresh one that reads it.
   Progress goes to /dev/console. Exits 0 in every case. */
#include <CoreFoundation/CoreFoundation.h>
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

/* libproc is not in the iOS SDK headers; the calls are in libSystem. */
int proc_listallpids(void *buffer, int buffersize);
int proc_pidpath(int pid, void *buffer, uint32_t buffersize);
#define PROC_PIDPATHINFO_MAXSIZE 4096

#ifndef KEYBAGS                                       /* tests build with -DKEYBAGS=<dir> -DPERSONA_TEST */
#define KEYBAGS "/private/var/keybags"
#endif
#define SESSIONS KEYBAGS "/usersession.kb"
#define PERSONAS KEYBAGS "/persona.kb"
#define SYSTEM_KEY "FFFFFFFF-FFFF-FFFF-FFFF-FFFFFFFFFFFF"
#define WAIT_SECONDS 180
#define WATCH_SECONDS 60
#define MAX_ADDS 3

static void say(const char *fmt, const char *arg) {
    char line[256];
    snprintf(line, sizeof line, fmt, arg ? arg : "");
    int fd = open("/dev/console", O_WRONLY | O_NOCTTY);
    if (fd >= 0) { write(fd, "plusra1n-persona: ", 18); write(fd, line, strlen(line)); write(fd, "\n", 1); close(fd); }
}

static CFPropertyListRef read_plist(const char *path) {
    int fd = open(path, O_RDONLY);
    if (fd < 0) return NULL;
    struct stat st;
    if (fstat(fd, &st) != 0 || st.st_size <= 0 || st.st_size > (1 << 20)) { close(fd); return NULL; }
    UInt8 *buf = malloc((size_t)st.st_size);
    ssize_t got = buf ? read(fd, buf, (size_t)st.st_size) : -1;
    close(fd);
    if (got != st.st_size) { free(buf); return NULL; }
    CFDataRef data = CFDataCreate(NULL, buf, got);
    free(buf);
    CFPropertyListRef plist = CFPropertyListCreateWithData(NULL, data, kCFPropertyListMutableContainersAndLeaves, NULL, NULL);
    CFRelease(data);
    return plist;
}

static CFPropertyListRef from_data(CFTypeRef data) {
    if (!data || CFGetTypeID(data) != CFDataGetTypeID()) return NULL;
    return CFPropertyListCreateWithData(NULL, data, kCFPropertyListMutableContainersAndLeaves, NULL, NULL);
}

static CFDataRef to_data(CFPropertyListRef plist) {
    return CFPropertyListCreateData(NULL, plist, kCFPropertyListBinaryFormat_v1_0, 0, NULL);
}

static int write_atomic(const char *path, CFDataRef data) {
    char tmp[256];
    snprintf(tmp, sizeof tmp, "%s.plusra1n-tmp", path);
    int fd = open(tmp, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (fd < 0) return -1;
    CFIndex len = CFDataGetLength(data);
    int ok = write(fd, CFDataGetBytePtr(data), (size_t)len) == len && fsync(fd) == 0;
    close(fd);
    if (!ok || rename(tmp, path) != 0) { unlink(tmp); return -1; }
    return 0;
}

/* Kernel personas (xnu struct kpersona_info, version 2; offsets as usermanagerd 21H461 reads them). */
#define KPERSONA_INFO_V2 2
#define KPERSONA_DEFAULT 5
#define KPERSONA_SYSTEM_PROXY 6
#define USER_UID 501
int kpersona_info(uid_t id, void *info);
struct user_persona { int id; char name[256]; };

/* Fills *proxy and *personal from uid 501's SYSTEM_PROXY and DEFAULT kernel personas; 0 when both exist. */
static int kernel_personas(struct user_persona *proxy, struct user_persona *personal) {
    proxy->id = personal->id = -1;
#ifdef PERSONA_TEST
    const char *p = getenv("PROXY"), *d = getenv("DEFAULT");      /* "id:name" */
    if (p) { proxy->id = atoi(p); snprintf(proxy->name, sizeof proxy->name, "%s", strchr(p, ':') + 1); }
    if (d) { personal->id = atoi(d); snprintf(personal->name, sizeof personal->name, "%s", strchr(d, ':') + 1); }
#else
    for (int id = 1; id < 4096 && (proxy->id < 0 || personal->id < 0); id++) {
        uint8_t info[0x200];
        memset(info, 0, sizeof info);
        *(uint32_t *)info = KPERSONA_INFO_V2;
        if (kpersona_info((uid_t)id, info) != 0) continue;
        int type = *(int32_t *)(info + 0x8);
        uint32_t uid = *(uint32_t *)(info + 0x158);
        struct user_persona *slot = type == KPERSONA_SYSTEM_PROXY ? proxy : type == KPERSONA_DEFAULT ? personal : NULL;
        if (!slot || uid != USER_UID || slot->id >= 0) continue;
        slot->id = (int)*(uint32_t *)(info + 0x4);
        memcpy(slot->name, info + 0x58, 255);
        slot->name[255] = 0;
    }
#endif
    return proxy->id >= 0 && personal->id >= 0 && proxy->name[0] && personal->name[0] ? 0 : -1;
}

static void set_identity(CFMutableDictionaryRef p, const struct user_persona *k) {
    CFNumberRef n = CFNumberCreate(NULL, kCFNumberIntType, &k->id);
    CFDictionarySetValue(p, CFSTR("UserPersonaID"), n); CFRelease(n);
    CFStringRef s = CFStringCreateWithCString(NULL, k->name, kCFStringEncodingUTF8);
    CFDictionarySetValue(p, CFSTR("UserPersonaUniqueString"), s); CFRelease(s);
}

/* The foreground session's UUID string (caller releases), or NULL. */
static CFStringRef foreground_session(void) {
    CFPropertyListRef bag = read_plist(SESSIONS);
    if (!bag || CFGetTypeID(bag) != CFDictionaryGetTypeID()) { if (bag) CFRelease(bag); return NULL; }
    CFPropertyListRef list = from_data(CFDictionaryGetValue(bag, CFSTR("BLOB")));
    CFRelease(bag);
    CFStringRef found = NULL;
    if (list && CFGetTypeID(list) == CFArrayGetTypeID()) {
        for (CFIndex i = 0; i < CFArrayGetCount(list) && !found; i++) {
            CFDictionaryRef s = CFArrayGetValueAtIndex(list, i);
            if (CFGetTypeID(s) != CFDictionaryGetTypeID()) continue;
            CFTypeRef fg = CFDictionaryGetValue(s, CFSTR("MKBUserSessionForeground"));
            CFTypeRef uuid = CFDictionaryGetValue(s, CFSTR("MKBUserSessionUUID"));
            int on = 0;
            if (fg && CFGetTypeID(fg) == CFBooleanGetTypeID()) on = CFBooleanGetValue(fg);
            else if (fg && CFGetTypeID(fg) == CFNumberGetTypeID()) CFNumberGetValue(fg, kCFNumberIntType, &on);
            if (on && uuid && CFGetTypeID(uuid) == CFStringGetTypeID()) found = CFRetain(uuid);
        }
    }
    if (list) CFRelease(list);
    return found;
}

static CFMutableDictionaryRef persona(int type, int id, const char *nick, CFStringRef odid) {
    CFMutableDictionaryRef p = CFDictionaryCreateMutable(NULL, 0, &kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
    CFNumberRef t = CFNumberCreate(NULL, kCFNumberIntType, &type);
    CFDictionarySetValue(p, CFSTR("UserPersonaType"), t); CFRelease(t);
    if (id >= 0) { CFNumberRef n = CFNumberCreate(NULL, kCFNumberIntType, &id); CFDictionarySetValue(p, CFSTR("UserPersonaID"), n); CFRelease(n); }
    CFStringRef name = CFStringCreateWithCString(NULL, nick, kCFStringEncodingUTF8);
    CFDictionarySetValue(p, CFSTR("UserPersonaNickName"), name); CFRelease(name);
    CFUUIDRef u = CFUUIDCreate(NULL); CFStringRef us = CFUUIDCreateString(NULL, u); CFRelease(u);
    CFDictionarySetValue(p, CFSTR("UserPersonaUniqueString"), us); CFRelease(us);
    CFDictionarySetValue(p, CFSTR("UserPersonaUserODUUID"), odid);
    return p;
}

static void add_strings(CFMutableDictionaryRef p, CFStringRef key, const char **items, int n) {
    CFMutableArrayRef a = CFArrayCreateMutable(NULL, n, &kCFTypeArrayCallBacks);
    for (int i = 0; i < n; i++) { CFStringRef s = CFStringCreateWithCString(NULL, items[i], kCFStringEncodingUTF8); CFArrayAppendValue(a, s); CFRelease(s); }
    CFDictionarySetValue(p, key, a); CFRelease(a);
}

static int type_of(CFDictionaryRef p) {
    int t = -1;
    CFTypeRef n = CFDictionaryGetValue(p, CFSTR("UserPersonaType"));
    if (n && CFGetTypeID(n) == CFNumberGetTypeID()) CFNumberGetValue(n, kCFNumberIntType, &t);
    return t;
}

/* 1 = added, 0 = already there, -1 = cannot yet (files missing or unexpected). */
static int add_user_set(void) {
    CFStringRef session = foreground_session();
    if (!session) return -1;
    struct user_persona proxy, personal;
    if (kernel_personas(&proxy, &personal) != 0) { CFRelease(session); return -1; }
    CFPropertyListRef manifest = read_plist(PERSONAS);
    int result = -1;
    CFMutableDictionaryRef dict = NULL;
    if (manifest && CFGetTypeID(manifest) == CFDictionaryGetTypeID())
        dict = (CFMutableDictionaryRef)CFDictionaryGetValue(manifest, CFSTR("UserPersonaDictionary"));
    if (dict && CFGetTypeID(dict) == CFDictionaryGetTypeID()) {
        if (CFDictionaryContainsKey(dict, session)) result = 0;
        else {
            CFPropertyListRef sys = from_data(CFDictionaryGetValue(dict, CFSTR(SYSTEM_KEY)));
            CFPropertyListRef list = sys && CFGetTypeID(sys) == CFDictionaryGetTypeID() ? from_data(CFDictionaryGetValue(sys, CFSTR("BLOB"))) : NULL;
            CFMutableArrayRef set = CFArrayCreateMutable(NULL, 4, &kCFTypeArrayCallBacks);
            for (int want = 3; list && CFGetTypeID(list) == CFArrayGetTypeID() && want <= 5; want += 2)
                for (CFIndex i = 0; i < CFArrayGetCount(list); i++) {
                    CFMutableDictionaryRef p = (CFMutableDictionaryRef)CFArrayGetValueAtIndex(list, i);
                    if (CFGetTypeID(p) == CFDictionaryGetTypeID() && type_of(p) == want) {
                        CFDictionarySetValue(p, CFSTR("UserPersonaUserODUUID"), session);
                        if (want == 3) set_identity(p, &proxy);   /* the user's System persona = SYSTEM_PROXY */
                        CFArrayAppendValue(set, p);
                        break;
                    }
                }
            if (CFArrayGetCount(set) == 2) {          /* System + Default found in the system-session set */
                const char *universal_ids[] = {"com.apple.mobilenotes", "com.apple.mobilecal"};
                const char *observers[] = {"com.apple.searchd.personaobserver"};
                CFMutableDictionaryRef universal = persona(4, -1, "Universal", session);
                add_strings(universal, CFSTR("UserPersonaBundleIDS"), universal_ids, 2);
                CFMutableDictionaryRef personal_p = persona(0, personal.id, "Personal", session);
                set_identity(personal_p, &personal);
                add_strings(personal_p, CFSTR("UserPersonaObserverService"), observers, 1);
                CFArrayAppendValue(set, universal); CFArrayAppendValue(set, personal_p);
                CFRelease(universal); CFRelease(personal_p);
                CFMutableDictionaryRef entry = CFDictionaryCreateMutable(NULL, 0, &kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
                CFDataRef blob = to_data(set);
                int count = (int)CFArrayGetCount(set);
                CFNumberRef n = CFNumberCreate(NULL, kCFNumberIntType, &count);
                CFDictionarySetValue(entry, CFSTR("BLOB"), blob); CFDictionarySetValue(entry, CFSTR("NUMENT"), n);
                CFRelease(blob); CFRelease(n);
                CFDataRef entry_data = to_data(entry);
                CFRelease(entry);
                CFDictionarySetValue(dict, session, entry_data);
                CFRelease(entry_data);
                CFDataRef out = to_data(manifest);
                result = out && write_atomic(PERSONAS, out) == 0 ? 1 : -1;
                if (out) CFRelease(out);
            }
            CFRelease(set);
            if (list) CFRelease(list);
            if (sys) CFRelease(sys);
        }
    }
    if (manifest) CFRelease(manifest);
    CFRelease(session);
    return result;
}

static pid_t find_process(const char *path) {
    pid_t pids[4096];
    int n = proc_listallpids(pids, sizeof pids);
    char p[PROC_PIDPATHINFO_MAXSIZE];
    for (int i = 0; i < n; i++)
        if (pids[i] > 1 && proc_pidpath(pids[i], p, sizeof p) > 0 && strcmp(p, path) == 0) return pids[i];
    return -1;
}

int main(void) {
#ifdef PERSONA_TEST
    int r = add_user_set();
    printf("%d\n", r);
    return r < 0;
#endif
    if (fork() != 0) return 0;                       /* detach: earlyboot does not wait for us */
    setsid();
    /* Keep checking for WATCH_SECONDS after the last write: if usermanagerd rewrites persona.kb without our set
       (a write racing ours), add it again - at most MAX_ADDS times. */
    int adds = 0, last_add = -1;
    for (int t = 0; t < WAIT_SECONDS + WATCH_SECONDS; t++, sleep(1)) {
        if (last_add >= 0 && t - last_add > WATCH_SECONDS) return 0;
        if (last_add < 0 && t >= WAIT_SECONDS) break;
        int r = add_user_set();
        if (r < 0) continue;
        if (r == 0) {
            if (last_add < 0) { say("user persona set already present", NULL); return 0; }
            continue;
        }
        if (++adds > MAX_ADDS) { say("set keeps disappearing; leaving it", NULL); return 0; }
        last_add = t;
        say("added the foreground session's persona set to persona.kb", NULL);
        {
            struct user_persona a, b;
            char ids[96];
            if (kernel_personas(&a, &b) == 0) {
                snprintf(ids, sizeof ids, "System = kernel persona %d, Personal = kernel persona %d", a.id, b.id);
                say("%s", ids);
            }
        }
        pid_t umd = find_process("/usr/libexec/usermanagerd");
        if (umd > 0 && kill(umd, SIGKILL) == 0) say("restarted usermanagerd so it reads the new set", NULL);
        else say("usermanagerd not running; it reads the set when launchd starts it", NULL);
    }
    say("gave up: no foreground session, system persona set or uid 501 kernel personas within %s s", "180");
    return 0;
}
