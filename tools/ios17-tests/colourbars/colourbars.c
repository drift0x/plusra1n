/*
 * colourbars: first userland pixel test for iOS 17's display driver (AppleMobileADBE0 on disp0) on the
 * iPhone 6s Plus RAM-only research boot. Uses the restore ramdisk's IOMobileFramebuffer.framework and IOSurface.framework,
 * loaded with dlopen/dlsym so a missing symbol is reported instead of being a dyld-fatal error.
 *
 * Usage: colourbars [-W watchdog_s (90)] [-t swapwait_timeout_s (1.0)] [-n] [-p vbars|bands|solid:RRGGBB] [-I] probe|fill|swap
 *   probe : open the main display, print display size, layer-0 default surface + displayed surface info. Writes no pixels.
 *   fill  : lock the layer-0 default surface (kernel sel 3 wraps an IOSubMemoryDescriptor sub-range in an IOSurface; that it is the scanned-out boot framebuffer is UNVERIFIED),
 *           write 8 vertical colour bars ('BGRA' or 'l10r' only; any other format is refused), unlock, sleep 10 s. No swap.
 *   swap  : new 'BGRA' IOSurface (display size, row bytes aligned to 64), colour bars, SwapBegin / SwapSetLayer(layer 0,
 *           full-screen src+dst, flags 0) / SwapEnd / SwapWaitWithTimeout (skipped with -n), hold 10 s.
 * Exactly one mode per run; extra arguments are refused. Exit 0 = mode completed, 1 = a step failed, 100+ = aborted.
 *
 * SAFETY: never calls anything that powers the panel/backlight/display PMU or changes display power state (no
 * SetPowerState / brightness / backlight / DCS / display on-off, no SetDisplayDevice), never touches storage.
 * The only IOMFB user-client operations reachable from this program (framework + kernel disassembly, see below) are:
 *   IOServiceOpen type 0 (Open); selector 0x58 (set display type, issued by IOMobileFramebufferOpenByName after a successful
 *   open, fallback path only; kernel just stores + logs it); selector 8 (GetDisplaySize); selector 3 (GetLayerDefaultSurface)
 *   and, ONLY if selector 3 succeeds but returns port 0, a second IOServiceOpen of type 3 that the framework closes again at
 *   once (framework 0x79c8-0x79fc; kernel newUserClient 0xfffffff005ccb080 makes the same user-client class for every type
 *   and its start 0xfffffff005cb89c8 registers a swap client only for type 2); selector 0x53 (CopyLayerDisplayedSurface):
 *   the kernel (0xfffffff005cbb2fc) refuses it with 0xe00002c1 unless the task has
 *   com.apple.private.allow-explicit-graphics-priority, which this binary deliberately does NOT carry, so it is an
 *   expected INFO; in swap mode only also 4 (SwapBegin), 5 (SwapEnd, struct 0x508), 6 (SwapWaitWithTimeout).
 * KERNEL SIDE OF swap (not power-neutral by construction): SwapBegin makes this client a swap client; the first swap client
 *   can release the kernel console (PE op 5, SystemConsoleMode=false), so console/panic text may stop drawing for the rest
 *   of the boot. Swap submit / swap_begin_gated / last-client exit reach AppleMobileADBE0 power-up and enableBacklight code
 *   that is today blocked only by soft power flag = 0, no lcdE provider (Pinot held) and no "backlight-control" service
 *   (D0 AppleARMBacklight hold). colourtest.sh therefore runs an ioreg preflight before swap and refuses if any hold is gone.
 *   The 5 s swap_wait_gated panic (0xfffffff005cce2a8) only fires with boot-arg iomfb_rack_debug != 0 (not set by plusra1n);
 *   otherwise the kernel cancels after 5 s. -t is still bounded to [0.01, 4) s so the timeout scalar is never 0.
 *
 * SIGNATURES (evidence: otool -tV of the ramdisk IOMobileFramebuffer copy b5/rd/IOMobileFramebuffer and IOSurface;
 * every exported IOMobileFramebuffer* entry is a 4-instruction trampoline `ldr xN,[x0,#off]; br xN` into a per-object
 * function table filled by IOMobileFramebufferOpen 0x22c0. The real (non-virtual, CFPreferences flag [fb+0xca8]=0) table
 * is the 0x25c0 branch; the scratch register a trampoline uses (x1..x4) is the first one not carrying an argument):
 *   IOReturn IOMobileFramebufferGetMainDisplay(IOMobileFramebufferRef *out)
 *       0x9994: populate display list (IOServiceAddMatchingNotification on "IOMobileFramebuffer", up to a 30 s runloop),
 *       picks the entry flagged main ([+0x98]), else returns 0xe00002c0; then _iomfb_get_display 0x2210 =
 *       IOMobileFramebufferOpen(service, mach_task_self(), 0, out).
 *   IOReturn IOMobileFramebufferOpenByName(CFStringRef name, IOMobileFramebufferRef *out)
 *       0x1c94: x0 CFStringCompare'd against the display table names (built in _iomfb_match_callback: "primary",
 *       "external-%d", "dfr", "wireless%d"), then the same _iomfb_get_display. Name "disp0" is not in the table.
 *   IOReturn IOMobileFramebufferOpen(io_service_t, task_port_t, uint32_t type, IOMobileFramebufferRef *out)
 *       0x22c0: IOServiceOpen(x0, x1, x2, &fb->connect) and returns its kern_return_t; then only registry reads.
 *   io_service_t IOMobileFramebufferGetServiceObject(IOMobileFramebufferRef)   0x9394: ldr w0,[x0,#0x10].
 *   IOReturn IOMobileFramebufferGetDisplaySize(IOMobileFramebufferRef, CGSize *out)
 *       trampoline x2 / [+0x7c8] -> 0x3e68: IOConnectCallScalarMethod(sel 8, 0 in, 2 out), ucvtf.2d, 16-byte store to x1.
 *   IOReturn IOMobileFramebufferGetLayerDefaultSurface(IOMobileFramebufferRef, int layer, IOSurfaceRef *out)
 *       trampoline x3 / [+0x7b8] -> 0x78b4: w1 != 0 -> 0xe00002bc; cached at [fb+0x520], else sel 3 (in: 2 scalars
 *       [fb+0x58c],[fb+0x590]; out: 1 scalar = mach port) -> IOSurfaceLookupFromMachPort, stored in the cache. Not retained
 *       for the caller (a Get): do not CFRelease.
 *   IOReturn IOMobileFramebufferCopyLayerDisplayedSurface(IOMobileFramebufferRef, uint32_t layer, IOSurfaceRef *out)
 *       trampoline x3 / [+0x7c0] -> 0x7a08: layer <= 3, sel 0x53 (1 in, 1 out port) -> IOSurfaceLookupFromMachPort (+1).
 *   IOReturn IOMobileFramebufferSwapBegin(IOMobileFramebufferRef, int *token)
 *       trampoline x2 / [+0x880] -> 0x3f3c: sel 4 (0 in, 1 out), bzero swap record [fb+0x18, 0x508], *x1 = token if x1.
 *   IOReturn IOMobileFramebufferSwapSetLayer(IOMobileFramebufferRef, int layer, IOSurfaceRef, CGRect src, CGRect dst, int flags)
 *       trampoline x4 / [+0x7e0] -> 0x3824, whose own __cstring __PRETTY_FUNCTION__ is
 *       "IOReturn kern_SwapSetLayer(IOMobileFramebufferRef, uint32_t, IOSurfaceRef, CGRect, CGRect, uint32_t)";
 *       layer >= 4 -> 0xe00002c2; src in d0-d3, dst in d4-d7, flags in w3. Only fills the user-side record (no syscall).
 *   IOReturn IOMobileFramebufferSwapEnd(IOMobileFramebufferRef)
 *       trampoline x1 / [+0x888] -> 0x2ed8: IOConnectCallStructMethod(sel 5, fb+0x18, 0x508, NULL, NULL).
 *   IOReturn IOMobileFramebufferSwapWaitWithTimeout(IOMobileFramebufferRef, uint32_t token, uint32_t arg2, double timeout_s)
 *       trampoline x3 / [+0x8b0] -> 0x7264: sel 6 with 3 scalars {token, arg2, (uint64)(d0 * 1000.0)} (const 0xd3a8 = 1000.0).
 *       IOMobileFramebufferSwapWait (0x35b4) is the same selector with timeout scalar 0; the kernel string
 *       "IOMFB: swap_wait_gated blocked for more than 5 seconds. Should not happen. Panicking" -> we only use the timeout
 *       form, with a timeout well under 5 s.
 *   IOSurface (exports present in b5/rd/IOSurface; prototypes from the iPhoneOS SDK IOSurfaceRef.h):
 *       IOSurfaceRef IOSurfaceCreate(CFDictionaryRef); kern_return_t IOSurfaceLock/Unlock(IOSurfaceRef, uint32_t, uint32_t *);
 *       void *IOSurfaceGetBaseAddress(IOSurfaceRef); size_t IOSurfaceGetWidth/Height/BytesPerRow/BytesPerElement/AllocSize;
 *       OSType IOSurfaceGetPixelFormat; uint32_t IOSurfaceGetID; size_t IOSurfaceAlignProperty(CFStringRef, size_t);
 *       data symbols kIOSurfaceWidth/Height/BytesPerRow/BytesPerElement/PixelFormat/AllocSize (CFStringRef).
 *
 * -I (IRQ counters, optional; without -I nothing below runs and the output is unchanged): dlopen /usr/lib/libIOReport.dylib
 *   (SKIP line and carry on if absent), copy the channels of group "Interrupt Statistics (by index)", prune them
 *   (IOReportPrune) to the wanted subgroups below and subscribe only to those, and print the simple-format counters of every subgroup whose subgroup or driver name contains "disp0"
 *   (disp0 0/1, dart-disp0 0/1) plus "usb-device" (control: ticks with USB/SSH traffic), with deltas between samples.
 *   probe: two samples 2 s apart at the end. swap: before SwapBegin, right after SwapWait returns ("post-swapwait", or
 *   "post-swapwait-fail" if it returned an error; "post-swapend" with -n or a failed SwapEnd), and after the 10 s hold. fill: -I is ignored. Read-only with respect to hardware: the subscription opens the
 *   IOReportHub user client (IOServiceOpen type 0), selector 0 (open) and 2 (configure interests = configureReport on the
 *   providers' interrupt-statistics reporters, kernel bookkeeping) and maps its shared sample buffer; every sample also
 *   calls selector 3 (_updateKernelBuffer 0x1688, 1 scalar from sub+0x18: the kernel runs updateReport on the subscribed
 *   reporters into that buffer) before reading it.
 * IOReport SIGNATURES (evidence: otool -tV of the ramdisk copy of /usr/lib/libIOReport.dylib, 138576 bytes, from rd17.dmg;
 *   __cfstring keys resolved from the __cfstring section):
 *   CFMutableDictionaryRef IOReportCopyChannelsInGroup(CFStringRef group, CFStringRef subgroup, uint64_t queryOpts, CFErrorRef *err)
 *       0x47d4: both NULL -> err "no group or subgroup!"; x2 -> IOReportCopyFilteredChannels x0 -> IOReportCreateAggregate
 *       (CFNumber "QueryOpts"); x3 is the CFErrorRef* (createCFErr -> CFErrorCreateWithUserInfoKeysAndValues); block 0x4874
 *       CFEquals "IOReportGroupName"/"IOReportSubGroupName", NULL = any. Returns the aggregate (+1).
 *   IOReportSubscriptionRef IOReportCreateSubscription(CFAllocatorRef, CFMutableDictionaryRef channels,
 *                                                      CFMutableDictionaryRef *subbedChannels, uint64_t unused, CFErrorRef *err)
 *       0x3348: x1/x2 NULL -> "bad arguments"; x0 -> _CFRuntimeCreateInstance allocator; x3 never read; x4 CFErrorRef*;
 *       IOServiceOpen("IOReportHub", type 0), IOConnectCallScalarMethod sel 0, IOConnectCallMethod sel 2 (interest list),
 *       IOConnectMapMemory type [sub+0x18]; *x2 = cloneAggregate(channels) (+1). Returns a CF instance (+1).
 *   CFDictionaryRef IOReportCreateSamples(IOReportSubscriptionRef, CFMutableDictionaryRef subbedChannels, CFErrorRef *err)
 *       0x15a0: _updateKernelBuffer(sub, err), CFData over [sub+0x20],[sub+0x28], IOReportCreateSamplesRaw(x1, data, err) (+1).
 *   CFDictionaryRef IOReportCreateSamplesDelta(CFDictionaryRef prev, CFDictionaryRef cur, CFErrorRef *err)
 *       0x14c4: _compareAggregates(prev, cur, block{x2}); _compareSamples stores createCFErr into [x2] (+1 result).
 *   int IOReportIterate(CFDictionaryRef samples, int (^)(CFDictionaryRef channel))
 *       0x1568 -> __iterate: invokes the block per channel (blr [blk+0x10], x1 = channel dict); return bit 0 set = stop.
 *       (Iterate's block sits at ctx+0 and its return is only tested for bit 0 at 0x1d24; it never removes channels.)
 *   void IOReportPrune(CFMutableDictionaryRef channels, int (^)(CFDictionaryRef channel))
 *       0x313c -> __iterate with the block at ctx+8; at 0x1d5c a return of exactly 0x10 -> CFArrayRemoveValueAtIndex
 *       (provider entries left empty are removed at 0x1e8c); 0 keeps the channel, bit 0 stops.
 *   int IOReportGetChannelCount(CFDictionaryRef)   0x3070: -1 on iteration error.
 *   CFStringRef IOReportChannelGetChannelName(CFDictionaryRef)  0x18b8: "ChannelName", else LegendChannel[2] (cached
 *       into the dict with CFDictionarySetValue, so the dict must be mutable: only called on IOReportIterate's dicts).
 *   CFStringRef IOReportChannelGetGroup/GetSubGroup(CFDictionaryRef)  0x4908/0x4924: "IOReportGroupName"/"IOReportSubGroupName".
 *   CFTypeRef IOReportChannelGetDriverName(CFDictionaryRef)  0x5c9c: "DriverName", built at 0x5330 as
 *       CFStringCreateWithFormat("%s <id %#llx>", IORegistryEntryGetName, registry id), e.g. "disp0 <id 0x100000214>".
 *   uint8_t IOReportChannelGetFormat(CFDictionaryRef)  0x2664: low byte of LegendChannel[1] (1 = simple).
 *   int64_t IOReportSimpleGetIntegerValue(CFDictionaryRef, uint64_t *unitOut)  0x2698: needs 1 raw element of format 1,
 *       returns [elem+0x20], INT64_MIN on error; unitOut gets a 64-bit store (IOReportChannelGetUnit) -> we pass NULL.
 */
#include <CoreFoundation/CoreFoundation.h>
#include <mach/mach.h>
#include <mach/mach_time.h>
#include <mach-o/dyld.h>
#include <sys/ucontext.h>
#include <sys/utsname.h>
#include <sys/sysctl.h>
#include <ctype.h>
#include <dlfcn.h>
#include <errno.h>
#include <pthread.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

typedef struct { double width, height; } CBSize;                     /* CGSize layout (no CoreGraphics on the ramdisk) */
typedef struct { double x, y, w, h; } CBRect;                         /* CGRect layout: passed in 4 FP registers */
typedef void *IOMFBRef;
typedef void *SurfRef;
typedef mach_port_t io_object_t;
typedef kern_return_t IOReturn;
#define kIOReturnUnsupported ((IOReturn)0xe00002c7)

static volatile const char *g_step = "start";
static int g_fail;
#define STEP(name) do { g_step = name; printf("---- STEP %s\n", name); } while (0)
#define PASS(...) do { printf("PASS %s: ", g_step); printf(__VA_ARGS__); printf("\n"); } while (0)
#define FAIL(...) do { g_fail++; printf("FAIL %s: ", g_step); printf(__VA_ARGS__); printf("\n"); } while (0)
#define INFO(...) do { printf("INFO %s: ", g_step); printf(__VA_ARGS__); printf("\n"); } while (0)

/* ---------------------------------------------------------------- crash / hang reporting (from gpu metaltest.m) */
static void wr(const char *s) { (void)!write(1, s, strlen(s)); }
/* Crash/hang report: fault address + registers of the faulting thread, then pc/lr + frame-pointer chain of every thread
 * (thread_get_state), then the image list (header address + path) so addresses can be symbolised off the phone. */
static void wrx(const char *k, uint64_t v) {
    char b[40]; int i = 39; b[i] = 0; do { b[--i] = "0123456789abcdef"[v & 15]; v >>= 4; } while (v && i > 2);
    b[--i] = 'x'; b[--i] = '0'; wr(k); wr(b + i);
}
static void walk(uint64_t pc, uint64_t lr, uint64_t fp) {
    wrx("  pc ", pc); wrx(" lr ", lr); wr("\n");
    for (int k = 0; k < 64 && fp && !(fp & 7); k++) {
        vm_size_t got = 0; uint64_t fr[2];
        if (vm_read_overwrite(mach_task_self(), (vm_address_t)fp, 16, (vm_address_t)fr, &got) != KERN_SUCCESS || got != 16) break;
        if (!fr[1]) break;
        wrx("    ret ", fr[1] & 0x0000000fffffffffULL); wr("\n");
        if (fr[0] <= fp) break;
        fp = fr[0];
    }
}
static struct { uint64_t mh; const char *path; } g_img[1024]; static volatile uint32_t g_nimg;
static void on_add_image(const struct mach_header *mh, intptr_t slide) {
    uint32_t i = g_nimg; if (i >= 1024) return;
    Dl_info d; g_img[i].mh = (uint64_t)mh; g_img[i].path = dladdr(mh, &d) && d.dli_fname ? strdup(d.dli_fname) : "?";
    g_nimg = i + 1;
}
static void report(int sig, siginfo_t *si, void *uc) {
    if (uc) {
        _STRUCT_MCONTEXT64 *m = ((ucontext_t *)uc)->uc_mcontext;
        if (sig != SIGALRM) { wrx("FAULT addr ", (uint64_t)si->si_addr); wrx(" esr ", m->__es.__esr); wrx(" far ", m->__es.__far); wr("\n"); }
        wr(sig == SIGALRM ? "INTERRUPTED thread:\n" : "FAULT thread:\n"); walk(m->__ss.__pc, m->__ss.__lr, m->__ss.__fp);
        for (int r = 0; r < 29; r++) { char k[12] = " x00 "; k[2] = '0' + r / 10; k[3] = '0' + r % 10; wrx(k, m->__ss.__x[r]); if (r % 4 == 3) wr("\n"); }
        wrx(" sp ", m->__ss.__sp); wr("\n");
    }
    thread_act_array_t th; mach_msg_type_number_t n = 0;
    if (task_threads(mach_task_self(), &th, &n) == KERN_SUCCESS) {
        thread_t me = mach_thread_self();
        for (unsigned t = 0; t < n; t++) {
            wrx("THREAD ", t); wr(th[t] == me ? " (reporting thread; signalled context printed above)\n" : "\n");
            if (th[t] == me) continue;
            arm_thread_state64_t st; mach_msg_type_number_t c = ARM_THREAD_STATE64_COUNT;
            if (thread_get_state(th[t], ARM_THREAD_STATE64, (thread_state_t)&st, &c) == KERN_SUCCESS)
                walk(arm_thread_state64_get_pc(st), arm_thread_state64_get_lr(st), arm_thread_state64_get_fp(st));
        }
    }
    for (uint32_t i = 0, n = g_nimg; i < n; i++) { wrx("IMAGE ", g_img[i].mh); wr(" "); wr(g_img[i].path); wr("\n"); }
    wr("REPORT END\n");
}
static volatile sig_atomic_t g_in_report;
static void on_signal(int sig, siginfo_t *si, void *uc) {
    if (g_in_report) { if (sig == SIGALRM) _exit(101); signal(sig, SIG_DFL); raise(sig); return; }
    g_in_report = 1;
    char num[16]; int n = sig, i = 15; num[i] = 0; do { num[--i] = '0' + n % 10; n /= 10; } while (n && i);
    wr(sig == SIGALRM ? "FAIL WATCHDOG: no progress, step " : "FAIL CRASH: signal ");
    if (sig != SIGALRM) { wr(num + i); wr(" in step "); }
    wr((const char *)g_step); wr("\n");
    report(sig, si, uc);
    if (sig == SIGALRM) _exit(101);
    signal(sig, SIG_DFL); raise(sig);
}
/* watchdog on its own thread: works even when main is blocked uninterruptibly inside a user-client call */
static volatile int g_done;
static void *watchdog_thread(void *a) {
    struct timespec ts = { (time_t)(uintptr_t)a, 0 };
    while (nanosleep(&ts, &ts) && errno == EINTR) {}
    if (g_done || g_in_report) return NULL;
    g_in_report = 1;
    wr("FAIL WATCHDOG: no progress, step "); wr((const char *)g_step); wr("\n");
    report(SIGALRM, NULL, NULL);
    _exit(101);
}

/* ---------------------------------------------------------------- dynamic symbols */
static void *h_iokit, *h_surf, *h_iomfb;
/* IOKit (read-only enumeration + one IOSurfaceRoot open/close check in probe) */
static CFMutableDictionaryRef (*pIOServiceMatching)(const char *);
static kern_return_t (*pIOServiceGetMatchingServices)(mach_port_t, CFDictionaryRef, io_object_t *);
static io_object_t (*pIOIteratorNext)(io_object_t);
static kern_return_t (*pIOObjectGetClass)(io_object_t, char *);
static kern_return_t (*pIORegistryEntryGetName)(io_object_t, char *);
static kern_return_t (*pIORegistryEntryGetRegistryEntryID)(io_object_t, uint64_t *);
static kern_return_t (*pIOObjectRelease)(io_object_t);
static kern_return_t (*pIOServiceOpen)(io_object_t, task_port_t, uint32_t, mach_port_t *);
static kern_return_t (*pIOServiceClose)(mach_port_t);
/* IOMobileFramebuffer */
static IOReturn (*pGetMainDisplay)(IOMFBRef *);
static IOReturn (*pOpenByName)(CFStringRef, IOMFBRef *);
static io_object_t (*pGetServiceObject)(IOMFBRef);
static IOReturn (*pGetDisplaySize)(IOMFBRef, CBSize *);
static IOReturn (*pGetLayerDefaultSurface)(IOMFBRef, int, SurfRef *);
static IOReturn (*pCopyLayerDisplayedSurface)(IOMFBRef, uint32_t, SurfRef *);
static IOReturn (*pSwapBegin)(IOMFBRef, int *);
static IOReturn (*pSwapSetLayer)(IOMFBRef, int, SurfRef, CBRect, CBRect, int);
static IOReturn (*pSwapEnd)(IOMFBRef);
static IOReturn (*pSwapWaitWithTimeout)(IOMFBRef, uint32_t, uint32_t, double);
/* IOSurface */
static SurfRef (*pSurfCreate)(CFDictionaryRef);
static kern_return_t (*pSurfLock)(SurfRef, uint32_t, uint32_t *);
static kern_return_t (*pSurfUnlock)(SurfRef, uint32_t, uint32_t *);
static void *(*pSurfBase)(SurfRef);
static size_t (*pSurfWidth)(SurfRef), (*pSurfHeight)(SurfRef), (*pSurfBPR)(SurfRef), (*pSurfBPE)(SurfRef), (*pSurfAlloc)(SurfRef);
static OSType (*pSurfFormat)(SurfRef);
static uint32_t (*pSurfID)(SurfRef);
static size_t (*pSurfAlign)(CFStringRef, size_t);
static CFStringRef *pkW, *pkH, *pkBPR, *pkBPE, *pkFmt, *pkAlloc;

static int g_missing;
static void *sym(void *h, const char *name, int required) {
    void *p = h ? dlsym(h, name) : NULL;
    if (!p) { printf("%s %s: symbol %s missing (%s)\n", required ? "FAIL" : "INFO", g_step, name, dlerror() ?: "no handle");
              if (required) { g_missing++; g_fail++; } }
    return p;
}
static void *open_lib(const char *a, const char *b) {
    void *h = dlopen(a, RTLD_NOW | RTLD_GLOBAL);
    if (!h && b) h = dlopen(b, RTLD_NOW | RTLD_GLOBAL);
    if (h) PASS("dlopen %s", a); else FAIL("dlopen %s: %s", a, dlerror());
    return h;
}

static const char *kr_name(kern_return_t k) {
    switch ((uint32_t)k) {
        case 0: return "success";
        case 0xe00002bc: return "kIOReturnError";          case 0xe00002bd: return "kIOReturnNoMemory";
        case 0xe00002be: return "kIOReturnNoResources";    case 0xe00002c0: return "kIOReturnNoDevice";
        case 0xe00002c1: return "kIOReturnNotPrivileged";  case 0xe00002c2: return "kIOReturnBadArgument";
        case 0xe00002c5: return "kIOReturnExclusiveAccess"; case 0xe00002c7: return "kIOReturnUnsupported";
        case 0xe00002cd: return "kIOReturnNotOpen";        case 0xe00002d6: return "kIOReturnTimeout";
        case 0xe00002d8: return "kIOReturnNotReady";       case 0xe00002e2: return "kIOReturnNotPermitted";
        case 0xe00002e4: return "kIOReturnNoPower";        case 0xe00002eb: return "kIOReturnAborted";
        case 5: return "KERN_FAILURE";                     case 4: return "KERN_INVALID_ARGUMENT";
        default: return "?";
    }
}
static void fourcc(OSType f, char out[8]) {
    for (int i = 0; i < 4; i++) { char c = (char)(f >> (24 - 8 * i)); out[i] = (c >= 32 && c < 127) ? c : '.'; }
    out[4] = 0;
}
static void surf_info(const char *tag, SurfRef s, int map_base) {
    if (!s) { INFO("%s: NULL surface", tag); return; }
    char f[8]; OSType fmt = pSurfFormat ? pSurfFormat(s) : 0; fourcc(fmt, f);
    INFO("%s: id %u, %zux%zu, bytesPerRow %zu, bytesPerElement %zu, pixelFormat 0x%08x '%s', allocSize %zu", tag,
         pSurfID ? pSurfID(s) : 0, pSurfWidth ? pSurfWidth(s) : 0, pSurfHeight ? pSurfHeight(s) : 0, pSurfBPR ? pSurfBPR(s) : 0,
         pSurfBPE ? pSurfBPE(s) : 0, (unsigned)fmt, f, pSurfAlloc ? pSurfAlloc(s) : 0);
    if (map_base && pSurfBase) INFO("%s: baseAddress %p (CPU mapping; no pixel read or write)", tag, pSurfBase(s));
}

/* 8 SMPTE-order bars, stored as little-endian 32-bit BGRA words = 0xAARRGGBB */
static const uint32_t kBars[8] = { 0xffffffff, 0xffffff00, 0xff00ffff, 0xff00ff00, 0xffff00ff, 0xffff0000, 0xff0000ff, 0xff000000 };
static const char *kBarNames = "white yellow cyan green magenta red blue black";
/* l10r = 2:10:10:10 little-endian words, A in bits 31:30, R 29:20, G 19:10, B 9:0 (8-bit 0/255 channels -> 0/1023) */
static uint32_t to_l10r(uint32_t c) {
    uint32_t r = (c >> 16) & 0xff, g = (c >> 8) & 0xff, b = c & 0xff;
    return 3u << 30 | (r * 1023 / 255) << 20 | (g * 1023 / 255) << 10 | (b * 1023 / 255);
}
static void draw_bars(uint8_t *base, size_t w, size_t h, size_t bpr, int l10r) {
    uint32_t bars[8];
    for (int i = 0; i < 8; i++) bars[i] = l10r ? to_l10r(kBars[i]) : kBars[i];
    for (size_t y = 0; y < h; y++) {
        uint32_t *row = (uint32_t *)(base + y * bpr);
        for (size_t x = 0; x < w; x++) row[x] = bars[(x * 8) / w];
    }
}
/* -p pattern: vbars (default, the B5 image) | bands (8 horizontal 240-row bands, top to bottom: black white red green blue
 * 404040 808080 c0c0c0) | solid:RRGGBB (one colour, full screen). Only the 'swap' path and 'fill' use it. */
static const char *g_pattern = "vbars";
static uint32_t g_solid;
static const uint32_t kBands[8] = { 0xff000000, 0xffffffff, 0xffff0000, 0xff00ff00, 0xff0000ff, 0xff404040, 0xff808080, 0xffc0c0c0 };
static const char *kBandNames = "black white red green blue 404040 808080 c0c0c0 (top to bottom)";
static int parse_pattern(const char *p) {
    if (!strcmp(p, "vbars") || !strcmp(p, "bands") || !strcmp(p, "splash")) { g_pattern = p; return 0; }
    if (!strncmp(p, "solid:", 6) && strlen(p) == 12) {
        char *e = NULL; unsigned long v = strtoul(p + 6, &e, 16);
        if (e && !*e) { g_pattern = "solid"; g_solid = 0xff000000u | (uint32_t)v; return 0; }
    }
    return -1;
}
static const char *pattern_names(void) {
    static char buf[64];
    if (!strcmp(g_pattern, "bands")) return kBandNames;
    if (!strcmp(g_pattern, "splash")) return "splash: PLUSRA1N / IOS 17 / IPHONE 6S PLUS";
    if (!strcmp(g_pattern, "solid")) { snprintf(buf, sizeof buf, "solid %06x", g_solid & 0xffffff); return buf; }
    return kBarNames;
}
static void draw_splash(uint8_t *base, size_t w, size_t h, size_t bpr);
static void draw_pattern(uint8_t *base, size_t w, size_t h, size_t bpr, int l10r) {
    if (!strcmp(g_pattern, "vbars")) { draw_bars(base, w, h, bpr, l10r); return; }
    if (!strcmp(g_pattern, "splash") && !l10r) { draw_splash(base, w, h, bpr); return; }
    for (size_t y = 0; y < h; y++) {
        uint32_t *row = (uint32_t *)(base + y * bpr);
        uint32_t c = !strcmp(g_pattern, "solid") ? g_solid : kBands[(y * 8) / h];
        if (l10r) c = to_l10r(c);
        for (size_t x = 0; x < w; x++) row[x] = c;
    }
}
static const struct { char c; uint8_t rows[7]; } kFont[] = {
    { 'P', { 0x1e, 0x11, 0x11, 0x1e, 0x10, 0x10, 0x10 } },
    { 'L', { 0x10, 0x10, 0x10, 0x10, 0x10, 0x10, 0x1f } },
    { 'U', { 0x11, 0x11, 0x11, 0x11, 0x11, 0x11, 0x0e } },
    { 'S', { 0x0f, 0x10, 0x10, 0x0e, 0x01, 0x01, 0x1e } },
    { 'R', { 0x1e, 0x11, 0x11, 0x1e, 0x14, 0x12, 0x11 } },
    { 'A', { 0x0e, 0x11, 0x11, 0x1f, 0x11, 0x11, 0x11 } },
    { '1', { 0x04, 0x0c, 0x04, 0x04, 0x04, 0x04, 0x0e } },
    { 'N', { 0x11, 0x19, 0x15, 0x13, 0x11, 0x11, 0x11 } },
    { 'I', { 0x0e, 0x04, 0x04, 0x04, 0x04, 0x04, 0x0e } },
    { 'O', { 0x0e, 0x11, 0x11, 0x11, 0x11, 0x11, 0x0e } },
    { '7', { 0x1f, 0x01, 0x02, 0x04, 0x08, 0x08, 0x08 } },
    { 'H', { 0x11, 0x11, 0x11, 0x1f, 0x11, 0x11, 0x11 } },
    { 'E', { 0x1f, 0x10, 0x10, 0x1e, 0x10, 0x10, 0x1f } },
    { '6', { 0x06, 0x08, 0x10, 0x1e, 0x11, 0x11, 0x0e } },
    { ' ', { 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00 } }
};

/* splash: gradient + PLUSRA1N / IOS 17 / IPHONE 6S PLUS in white (5x7 bitmap font) + a rainbow bar at the bottom */
static const uint8_t *glyph(char c) {
    for (size_t i = 0; i < sizeof kFont / sizeof *kFont; i++) if (kFont[i].c == c) return kFont[i].rows;
    return kFont[sizeof kFont / sizeof *kFont - 1].rows;
}
static void text(uint8_t *base, size_t w, size_t h, size_t bpr, const char *str, size_t y0, size_t scale, uint32_t col) {
    size_t n = strlen(str), tw = (n * 6 - 1) * scale;
    size_t x0 = tw < w ? (w - tw) / 2 : 0;
    for (size_t i = 0; i < n; i++) {
        const uint8_t *g = glyph(str[i]);
        for (size_t r = 0; r < 7; r++) for (size_t c = 0; c < 5; c++) {
            if (!(g[r] & (0x10 >> c))) continue;
            for (size_t dy = 0; dy < scale; dy++) {
                size_t y = y0 + r * scale + dy;
                if (y >= h) continue;
                uint32_t *row = (uint32_t *)(base + y * bpr);
                for (size_t dx = 0; dx < scale; dx++) { size_t x = x0 + (i * 6 + c) * scale + dx; if (x < w) row[x] = col; }
            }
        }
    }
}
static void draw_splash(uint8_t *base, size_t w, size_t h, size_t bpr) {
    static const uint32_t rainbow[7] = { 0xffff3b30, 0xffff9500, 0xffffcc00, 0xff34c759, 0xff007aff, 0xff5856d6, 0xffaf52de };
    for (size_t y = 0; y < h; y++) {
        uint32_t *row = (uint32_t *)(base + y * bpr);
        uint32_t r = (uint32_t)(20 + 70 * y / h), g = (uint32_t)(10 + 20 * y / h), b = (uint32_t)(80 + 60 * y / h);
        uint32_t c = 0xff000000u | r << 16 | g << 8 | b;
        if (y >= h - h / 12) c = rainbow[(size_t)(y - (h - h / 12)) * 7 / (h / 12 + 1)];
        for (size_t x = 0; x < w; x++) row[x] = c;
    }
    text(base, w, h, bpr, "PLUSRA1N", h * 22 / 100, 20, 0xffffffff);
    text(base, w, h, bpr, "IOS 17", h * 42 / 100, 24, 0xffffffff);
    text(base, w, h, bpr, "IPHONE 6S PLUS", h * 62 / 100, 12, 0xffd0d0ff);
}
static void hold(int seconds, const char *what) {
    INFO("holding %d s (%s)", seconds, what);
    for (int i = 0; i < seconds; i++) sleep(1);
}

/* ---------------------------------------------------------------- -I: IOReport interrupt counters (see header) */
typedef void *IORSubRef;
typedef int (^IORIterBlock)(CFDictionaryRef ch);
/* -K: kernel trace (kdebug) of the display driver's interrupt action during the one swap, read-only.
 * sysctl {CTL_KERN, KERN_KDEBUG=24, op[, value]}; ops from XNU <sys/kdebug.h>. Every call falls through on error. */
enum { KD_ENABLE = 3, KD_SETBUF = 4, KD_SETUP = 6, KD_REMOVE = 7, KD_READTR = 10, KD_SET_TYPEFILTER = 22 };
typedef struct { uint64_t ts, a1, a2, a3, a4, a5; uint32_t debugid, cpuid; uint64_t unused; } kd_rec;   /* 64 bytes */
static int g_kd, g_kd_on;
static unsigned g_wait_mode;   /* -M: SwapWaitWithTimeout options (0 = until replaced by a later swap; 1 = until no longer queued/current) */
static int kd_op(int op, int val, void *buf, size_t *len) {
    int mib[4] = { CTL_KERN, 24, op, val };
    size_t z = 0;
    return sysctl(mib, (op == KD_SETBUF || op == KD_ENABLE) ? 4 : 3, buf, len ? len : &z, NULL, 0);
}
static void kd_start(void) {
    if (!g_kd) return;
    STEP("kdebug");
    kd_op(KD_REMOVE, 0, NULL, NULL);
    if (kd_op(KD_SETBUF, 65536, NULL, NULL)) { INFO("kdebug: SETBUF failed, errno %d (%s); continuing without trace", errno, strerror(errno)); return; }
    if (kd_op(KD_SETUP, 0, NULL, NULL)) { INFO("kdebug: SETUP failed, errno %d (%s); continuing without trace", errno, strerror(errno)); return; }
    static uint8_t tf[8192];
    memset(tf, 0, sizeof tf);
    tf[0x3180 >> 3] |= 1 << (0x3180 & 7);             /* class 0x31 (DBG_IMG) subclass 0x80 only */
    size_t tl = sizeof tf;
    if (kd_op(KD_SET_TYPEFILTER, 0, tf, &tl)) INFO("kdebug: typefilter failed, errno %d (%s); tracing unfiltered", errno, strerror(errno));
    if (kd_op(KD_ENABLE, 1, NULL, NULL)) { INFO("kdebug: ENABLE failed, errno %d (%s); continuing without trace", errno, strerror(errno)); kd_op(KD_REMOVE, 0, NULL, NULL); return; }
    g_kd_on = 1;
    INFO("kdebug: tracing class/subclass 0x3180 (65536-entry buffer)");
}
static void kd_stop_dump(void) {
    if (!g_kd_on) return;
    g_kd_on = 0;
    STEP("kdebug-dump");
    kd_op(KD_ENABLE, 0, NULL, NULL);
    kd_rec *ev = calloc(65536, sizeof *ev);
    size_t n = 65536;
    if (!ev) INFO("kdebug: no memory for the read buffer");
    else if (kd_op(KD_READTR, 0, ev, &n)) INFO("kdebug: READTR failed, errno %d (%s)", errno, strerror(errno));
    else {
        INFO("kdebug: %zu events (ts = mach ticks; debugid; a1 a2 a3 a4)", n);
        uint64_t t0 = n ? ev[0].ts : 0;
        size_t shown = 0, dbg = 0;
        for (size_t i = 0; i < n; i++) {
            if ((ev[i].debugid >> 16) != 0x3180) continue;
            dbg++;
            if (shown++ < 4000)
                printf("KD +%llu %08x %llx %llx %llx %llx\n", (unsigned long long)(ev[i].ts - t0), ev[i].debugid,
                       (unsigned long long)ev[i].a1, (unsigned long long)ev[i].a2, (unsigned long long)ev[i].a3, (unsigned long long)ev[i].a4);
        }
        INFO("kdebug: %zu display (0x3180) events, %zu printed", dbg, shown);
    }
    free(ev);
    kd_op(KD_REMOVE, 0, NULL, NULL);
}

static int g_irq, g_irq_state;               /* -I given; 0 = not set up yet, 1 = subscribed, -1 = unavailable */
static void *h_ior;
static CFMutableDictionaryRef (*pIORCopyChannelsInGroup)(CFStringRef, CFStringRef, uint64_t, CFErrorRef *);
static IORSubRef (*pIORCreateSubscription)(CFAllocatorRef, CFMutableDictionaryRef, CFMutableDictionaryRef *, uint64_t, CFErrorRef *);
static CFDictionaryRef (*pIORCreateSamples)(IORSubRef, CFMutableDictionaryRef, CFErrorRef *);
static CFDictionaryRef (*pIORCreateSamplesDelta)(CFDictionaryRef, CFDictionaryRef, CFErrorRef *);
static int (*pIORIterate)(CFDictionaryRef, IORIterBlock);
static void (*pIORPrune)(CFMutableDictionaryRef, IORIterBlock);
static int (*pIORGetChannelCount)(CFDictionaryRef);
static CFStringRef (*pIORChannelName)(CFDictionaryRef), (*pIORSubGroup)(CFDictionaryRef);
static CFTypeRef (*pIORDriverName)(CFDictionaryRef);
static uint8_t (*pIORFormat)(CFDictionaryRef);
static int64_t (*pIORSimpleInt)(CFDictionaryRef, uint64_t *);
static IORSubRef g_irq_sub;
static CFMutableDictionaryRef g_irq_subbed;
static CFDictionaryRef g_irq_prev;
static char g_irq_prev_label[32];
static uint64_t g_irq_prev_t;
#define IRQ_GROUP "Interrupt Statistics (by index)"
#define IRQ_ROWS 16
#define IRQ_CH 8
typedef struct { char sub[64], drv[96]; int n; char key[IRQ_CH][16], name[IRQ_CH][64]; int fmt[IRQ_CH]; int64_t v[IRQ_CH]; } IrqRow;
typedef struct { int nrows, total, matched, dropped; IrqRow r[IRQ_ROWS]; } IrqTab;
static IrqTab g_irq_cur, g_irq_old, g_irq_dt;

static void cfstr(CFTypeRef s, char *buf, size_t n) {
    snprintf(buf, n, "(null)");
    if (!s) return;
    if (CFGetTypeID(s) == CFStringGetTypeID()) { if (!CFStringGetCString(s, buf, (CFIndex)n, kCFStringEncodingUTF8)) snprintf(buf, n, "?"); return; }
    CFStringRef d = CFCopyDescription(s);
    if (d) { if (!CFStringGetCString(d, buf, (CFIndex)n, kCFStringEncodingUTF8)) snprintf(buf, n, "?"); CFRelease(d); }
}
static void irq_err(const char *what, CFErrorRef e) {
    char b[256] = "no CFError returned";
    if (e) { cfstr(e, b, sizeof b); CFRelease(e); }
    INFO("irq: %s failed: %s", what, b);
}
static int irq_want(const char *sub, const char *drv) {
    return strstr(sub, "disp0") || strstr(drv, "disp0") || strstr(sub, "usb-device") || strstr(drv, "usb-device");
}
/* "               First Level Interrupt Handler Count" -> name "First Level ... Count", key "FLIHC" (word initials) */
static void irq_names(const char *raw, char *name, size_t nn, char *key, size_t kn) {
    while (*raw == ' ') raw++;
    snprintf(name, nn, "%s", raw);
    size_t k = 0; int start = 1;
    for (const char *p = raw; *p && k + 1 < kn; p++) {
        if (isalnum((unsigned char)*p)) { if (start) key[k++] = (char)toupper((unsigned char)*p); start = 0; } else start = 1;
    }
    key[k] = 0;
}
/* Walk a channels/samples/delta dictionary; keep the wanted channels, grouped by (subgroup, driver) in iteration order. */
static int irq_collect(CFDictionaryRef d, IrqTab *t) {
    memset(t, 0, sizeof *t);
    return pIORIterate(d, ^int(CFDictionaryRef ch) {
        t->total++;
        char sub[64], drv[96], nm[96];
        cfstr(pIORSubGroup(ch), sub, sizeof sub);
        cfstr(pIORDriverName(ch), drv, sizeof drv);
        if (!irq_want(sub, drv)) return 0;
        t->matched++;
        IrqRow *row = NULL;
        for (int i = 0; i < t->nrows && !row; i++) if (!strcmp(t->r[i].sub, sub) && !strcmp(t->r[i].drv, drv)) row = &t->r[i];
        if (!row) {
            if (t->nrows >= IRQ_ROWS) { t->dropped++; return 0; }
            row = &t->r[t->nrows++];
            snprintf(row->sub, sizeof row->sub, "%s", sub); snprintf(row->drv, sizeof row->drv, "%s", drv);
        }
        if (row->n >= IRQ_CH) { t->dropped++; return 0; }
        int i = row->n++;
        cfstr(pIORChannelName(ch), nm, sizeof nm);
        irq_names(nm, row->name[i], sizeof row->name[i], row->key[i], sizeof row->key[i]);
        row->fmt[i] = pIORFormat(ch);
        row->v[i] = row->fmt[i] == 1 ? pIORSimpleInt(ch, NULL) : INT64_MIN;
        return 0;
    });
}
static void irq_val(char *b, size_t n, int64_t v, int sign) {
    if (v == INT64_MIN) snprintf(b, n, "n/a"); else snprintf(b, n, sign ? "%+lld" : "%lld", (long long)v);
}
static int irq_setup(void) {
    if (g_irq_state) return g_irq_state > 0;
    g_irq_state = -1;
    h_ior = dlopen("/usr/lib/libIOReport.dylib", RTLD_NOW | RTLD_LOCAL);
    if (!h_ior) { const char *e = dlerror(); printf("SKIP irq: dlopen /usr/lib/libIOReport.dylib failed (%s); continuing without IRQ counters\n", e ? e : "?"); return 0; }
    INFO("irq: dlopen /usr/lib/libIOReport.dylib ok");
    pIORCopyChannelsInGroup = sym(h_ior, "IOReportCopyChannelsInGroup", 0);
    pIORCreateSubscription = sym(h_ior, "IOReportCreateSubscription", 0);
    pIORCreateSamples = sym(h_ior, "IOReportCreateSamples", 0);
    pIORCreateSamplesDelta = sym(h_ior, "IOReportCreateSamplesDelta", 0);
    pIORIterate = sym(h_ior, "IOReportIterate", 0);
    pIORPrune = sym(h_ior, "IOReportPrune", 0);
    pIORGetChannelCount = sym(h_ior, "IOReportGetChannelCount", 0);
    pIORChannelName = sym(h_ior, "IOReportChannelGetChannelName", 0);
    pIORSubGroup = sym(h_ior, "IOReportChannelGetSubGroup", 0);
    pIORDriverName = sym(h_ior, "IOReportChannelGetDriverName", 0);
    pIORFormat = sym(h_ior, "IOReportChannelGetFormat", 0);
    pIORSimpleInt = sym(h_ior, "IOReportSimpleGetIntegerValue", 0);
    if (!pIORCopyChannelsInGroup || !pIORCreateSubscription || !pIORCreateSamples || !pIORCreateSamplesDelta || !pIORIterate || !pIORPrune ||
        !pIORGetChannelCount || !pIORChannelName || !pIORSubGroup || !pIORDriverName || !pIORFormat || !pIORSimpleInt) {
        printf("SKIP irq: libIOReport symbol(s) missing; continuing without IRQ counters\n"); return 0; }
    CFErrorRef e = NULL;
    CFMutableDictionaryRef chans = pIORCopyChannelsInGroup(CFSTR(IRQ_GROUP), NULL, 0, &e);
    if (!chans) { irq_err("IOReportCopyChannelsInGroup(\"" IRQ_GROUP "\")", e); return 0; }
    if (e) { CFRelease(e); e = NULL; }
    int rc = irq_collect(chans, &g_irq_cur);
    INFO("irq: group \"%s\": %d channels (iterate rc %d); wanted (disp0 / usb-device): %d channels in %d subgroups%s",
         IRQ_GROUP, pIORGetChannelCount(chans), rc, g_irq_cur.matched, g_irq_cur.nrows, g_irq_cur.dropped ? " (some dropped: table full)" : "");
    for (int i = 0; i < g_irq_cur.nrows; i++) INFO("irq: subgroup \"%s\" driver \"%s\": %d channels", g_irq_cur.r[i].sub, g_irq_cur.r[i].drv, g_irq_cur.r[i].n);
    if (g_irq_cur.nrows) {
        IrqRow *r = &g_irq_cur.r[0];
        for (int i = 0; i < r->n; i++) INFO("irq: key %s = \"%s\" (format %d)", r->key[i], r->name[i], r->fmt[i]);
    }
    /* Subscribe only to the wanted channels: selector 2 then configures just those reporters, and selector 3 per sample
     * updates just those (instead of every interrupt reporter on the system). */
    pIORPrune(chans, ^int(CFDictionaryRef ch) {
        char s[64], d[96];
        cfstr(pIORSubGroup(ch), s, sizeof s); cfstr(pIORDriverName(ch), d, sizeof d);
        return irq_want(s, d) ? 0 : 0x10;
    });
    int kept = pIORGetChannelCount(chans);
    INFO("irq: pruned to %d channels", kept);
    if (kept <= 0) { INFO("irq: no disp0/usb-device channels to subscribe to; continuing without IRQ counters"); CFRelease(chans); return 0; }
    g_irq_sub = pIORCreateSubscription(NULL, chans, &g_irq_subbed, 0, &e);
    CFRelease(chans);
    if (!g_irq_sub || !g_irq_subbed) { irq_err("IOReportCreateSubscription", e); return 0; }
    if (e) CFRelease(e);
    INFO("irq: subscribed, %d channels", pIORGetChannelCount(g_irq_subbed));
    g_irq_state = 1;
    return 1;
}
/* One sample: absolute counters for the wanted subgroups, then the delta since the previous sample (IOReportCreateSamplesDelta,
 * cross-checked against the difference of the two absolute samples). Does not change g_step for the code that follows. */
static void irq_sample(const char *label) {
    if (!g_irq) return;
    volatile const char *saved = g_step;
    static char st[48]; snprintf(st, sizeof st, "irq-%s", label);
    STEP(st);
    if (irq_setup()) {
        CFErrorRef e = NULL;
        uint64_t now = mach_absolute_time();
        CFDictionaryRef s = pIORCreateSamples(g_irq_sub, g_irq_subbed, &e);
        if (!s) irq_err("IOReportCreateSamples", e);
        else {
            if (e) { CFRelease(e); e = NULL; }
            int rc = irq_collect(s, &g_irq_cur);
            if (rc) INFO("irq: IOReportIterate(samples) rc %d", rc);
            for (int i = 0; i < g_irq_cur.nrows; i++) {
                IrqRow *r = &g_irq_cur.r[i]; char line[512]; size_t o = 0;
                for (int j = 0; j < r->n && o < sizeof line; j++) { char v[32]; irq_val(v, sizeof v, r->v[j], 0); o += snprintf(line + o, sizeof line - o, " %s=%s", r->key[j], v); }
                INFO("IRQ %s | %s | %s |%s", label, r->sub, r->drv, o ? line : " (no channels)");
            }
            if (!g_irq_cur.nrows) INFO("IRQ %s: no disp0/usb-device channels in the samples (%d channels total)", label, g_irq_cur.total);
            if (g_irq_prev) {
                mach_timebase_info_data_t tb; mach_timebase_info(&tb);
                double ms = (double)(now - g_irq_prev_t) * tb.numer / tb.denom / 1e6;
                CFDictionaryRef d = pIORCreateSamplesDelta(g_irq_prev, s, &e);
                if (!d) { irq_err("IOReportCreateSamplesDelta", e); memset(&g_irq_dt, 0, sizeof g_irq_dt); }
                else { if (e) { CFRelease(e); e = NULL; } irq_collect(d, &g_irq_dt); CFRelease(d); }
                for (int i = 0; i < g_irq_cur.nrows; i++) {
                    IrqRow *r = &g_irq_cur.r[i], *p = NULL, *dr = NULL; char line[640]; size_t o = 0;
                    for (int k = 0; k < g_irq_old.nrows; k++) if (!strcmp(g_irq_old.r[k].sub, r->sub) && !strcmp(g_irq_old.r[k].drv, r->drv)) p = &g_irq_old.r[k];
                    for (int k = 0; k < g_irq_dt.nrows; k++) if (!strcmp(g_irq_dt.r[k].sub, r->sub) && !strcmp(g_irq_dt.r[k].drv, r->drv)) dr = &g_irq_dt.r[k];
                    for (int j = 0; j < r->n && o < sizeof line; j++) {
                        int64_t calc = (p && j < p->n && r->v[j] != INT64_MIN && p->v[j] != INT64_MIN) ? r->v[j] - p->v[j] : INT64_MIN;
                        int64_t api = (dr && j < dr->n) ? dr->v[j] : INT64_MIN;
                        char v[32], a[48] = ""; irq_val(v, sizeof v, api != INT64_MIN ? api : calc, 1);
                        if (api == INT64_MIN) snprintf(a, sizeof a, "(calc)");
                        else if (calc != INT64_MIN && calc != api) { char c[32]; irq_val(c, sizeof c, calc, 1); snprintf(a, sizeof a, "(calc %s)", c); }
                        o += snprintf(line + o, sizeof line - o, " %s=%s%s", r->key[j], v, a);
                    }
                    INFO("IRQ-DELTA %s-%s %.0f ms | %s |%s", g_irq_prev_label, label, ms, r->sub, o ? line : " (no channels)");
                }
                CFRelease(g_irq_prev);
            }
            g_irq_prev = s; g_irq_prev_t = now; g_irq_old = g_irq_cur;
            snprintf(g_irq_prev_label, sizeof g_irq_prev_label, "%s", label);
        }
    }
    g_step = saved;
}
static void irq_done(void) {
    if (g_irq_prev) { CFRelease(g_irq_prev); g_irq_prev = NULL; }
    if (g_irq_subbed) { CFRelease(g_irq_subbed); g_irq_subbed = NULL; }
    if (g_irq_sub) { CFRelease(g_irq_sub); g_irq_sub = NULL; }
}

int main(int argc, char **argv) {
    setvbuf(stdout, NULL, _IOLBF, 0);
    int watchdog = 90, ch, nowait = 0; double wait_s = 1.0;
    while ((ch = getopt(argc, argv, "W:t:np:IKM:h")) != -1) switch (ch) {
        case 'p': if (parse_pattern(optarg)) { printf("FAIL args: bad pattern '%s' (vbars | bands | splash | solid:RRGGBB)\n", optarg); return 100; } break;
        case 'W': watchdog = atoi(optarg); break;
        case 't': { char *e = NULL; wait_s = strtod(optarg, &e); if (!e || e == optarg || *e) wait_s = -1; } break;
        case 'n': nowait = 1; break;
        case 'I': g_irq = 1; break;
        case 'K': g_kd = 1; break;
        case 'M': { char *e = NULL; unsigned long m = strtoul(optarg, &e, 10);
                    if (!e || e == optarg || *e || m > 2) { printf("FAIL args: -M must be 0, 1 or 2\n"); return 100; }
                    g_wait_mode = (unsigned)m; } break;
        default: goto usage;
    }
    if (argc - optind != 1) {
    usage:
        printf("usage: %s [-W watchdog_s] [-t swapwait_timeout_s (0.01..<4)] [-n (no SwapWait)] [-p vbars|bands|solid:RRGGBB] [-I (IRQ counters)] [-K (kernel trace of the swap)] [-M 0|1|2 (SwapWait mode, default 0)] probe|fill|swap   (exactly one mode)\n", argv[0]);
        return 100;
    }
    const char *mode = argv[optind];
    int m_probe = !strcmp(mode, "probe"), m_fill = !strcmp(mode, "fill"), m_swap = !strcmp(mode, "swap");
    if (!m_probe && !m_fill && !m_swap) { printf("FAIL args: unknown mode '%s'\n", mode); return 100; }
    /* NaN fails both comparisons; the framework sends (uint64)(t*1000.0) ms and 0 ms would mean the untimed SwapWait */
    if (!(wait_s >= 0.01 && wait_s < 4.0) || (uint64_t)(wait_s * 1000.0) < 10) {
        printf("FAIL args: -t must be a number in [0.01, 4) s (0 ms = untimed wait; kernel waits at most 5 s)\n"); return 100; }
    if (watchdog < 45) watchdog = 45;   /* GetMainDisplay may legitimately wait up to 30 s for display enumeration */

    int sigs[] = { SIGSEGV, SIGBUS, SIGILL, SIGABRT, SIGTRAP, SIGFPE, SIGALRM };
    for (unsigned i = 0; i < sizeof sigs / sizeof *sigs; i++) {
        struct sigaction sa; memset(&sa, 0, sizeof sa); sa.sa_sigaction = on_signal; sa.sa_flags = SA_SIGINFO | SA_ONSTACK;
        sigfillset(&sa.sa_mask);
        sigaction(sigs[i], &sa, NULL);
    }
    _dyld_register_func_for_add_image(on_add_image);
    static char altstk[128 * 1024]; stack_t ss = { .ss_sp = altstk, .ss_size = sizeof altstk, .ss_flags = 0 };
    sigaltstack(&ss, NULL);
    pthread_t wdt; pthread_create(&wdt, NULL, watchdog_thread, (void *)(uintptr_t)watchdog);
    alarm(watchdog + 15);   /* backup only */

    STEP("environment");
    struct utsname u; uname(&u);
    char model[64] = "?"; size_t ml = sizeof model; sysctlbyname("hw.machine", model, &ml, NULL, 0);
    INFO("%s %s %s, pid %d, uid %d, mode %s, watchdog %d s", u.sysname, u.release, model, getpid(), getuid(), mode, watchdog);

    STEP("dlopen");
    h_iokit = open_lib("/System/Library/Frameworks/IOKit.framework/Versions/A/IOKit", "/System/Library/Frameworks/IOKit.framework/IOKit");
    h_surf = open_lib("/System/Library/Frameworks/IOSurface.framework/IOSurface", NULL);
    h_iomfb = open_lib("/System/Library/PrivateFrameworks/IOMobileFramebuffer.framework/IOMobileFramebuffer", NULL);
    pIOServiceMatching = sym(h_iokit, "IOServiceMatching", 0);
    pIOServiceGetMatchingServices = sym(h_iokit, "IOServiceGetMatchingServices", 0);
    pIOIteratorNext = sym(h_iokit, "IOIteratorNext", 0);
    pIOObjectGetClass = sym(h_iokit, "IOObjectGetClass", 0);
    pIORegistryEntryGetName = sym(h_iokit, "IORegistryEntryGetName", 0);
    pIORegistryEntryGetRegistryEntryID = sym(h_iokit, "IORegistryEntryGetRegistryEntryID", 0);
    pIOObjectRelease = sym(h_iokit, "IOObjectRelease", 0);
    pIOServiceOpen = sym(h_iokit, "IOServiceOpen", 0);
    pIOServiceClose = sym(h_iokit, "IOServiceClose", 0);
    pGetMainDisplay = sym(h_iomfb, "IOMobileFramebufferGetMainDisplay", 0);
    pOpenByName = sym(h_iomfb, "IOMobileFramebufferOpenByName", 0);
    pGetServiceObject = sym(h_iomfb, "IOMobileFramebufferGetServiceObject", 0);
    pGetDisplaySize = sym(h_iomfb, "IOMobileFramebufferGetDisplaySize", 1);
    pGetLayerDefaultSurface = sym(h_iomfb, "IOMobileFramebufferGetLayerDefaultSurface", m_probe || m_fill);
    pCopyLayerDisplayedSurface = sym(h_iomfb, "IOMobileFramebufferCopyLayerDisplayedSurface", 0);
    pSwapBegin = sym(h_iomfb, "IOMobileFramebufferSwapBegin", m_swap);
    pSwapSetLayer = sym(h_iomfb, "IOMobileFramebufferSwapSetLayer", m_swap);
    pSwapEnd = sym(h_iomfb, "IOMobileFramebufferSwapEnd", m_swap);
    pSwapWaitWithTimeout = sym(h_iomfb, "IOMobileFramebufferSwapWaitWithTimeout", m_swap && !nowait);
    pSurfCreate = sym(h_surf, "IOSurfaceCreate", m_swap);
    pSurfLock = sym(h_surf, "IOSurfaceLock", !m_probe);
    pSurfUnlock = sym(h_surf, "IOSurfaceUnlock", !m_probe);
    pSurfBase = sym(h_surf, "IOSurfaceGetBaseAddress", !m_probe);
    pSurfWidth = sym(h_surf, "IOSurfaceGetWidth", 1);
    pSurfHeight = sym(h_surf, "IOSurfaceGetHeight", 1);
    pSurfBPR = sym(h_surf, "IOSurfaceGetBytesPerRow", 1);
    pSurfBPE = sym(h_surf, "IOSurfaceGetBytesPerElement", 1);
    pSurfAlloc = sym(h_surf, "IOSurfaceGetAllocSize", 1);
    pSurfFormat = sym(h_surf, "IOSurfaceGetPixelFormat", 1);
    pSurfID = sym(h_surf, "IOSurfaceGetID", 1);
    pSurfAlign = sym(h_surf, "IOSurfaceAlignProperty", 0);
    pkW = sym(h_surf, "kIOSurfaceWidth", m_swap); pkH = sym(h_surf, "kIOSurfaceHeight", m_swap);
    pkBPR = sym(h_surf, "kIOSurfaceBytesPerRow", m_swap); pkBPE = sym(h_surf, "kIOSurfaceBytesPerElement", m_swap);
    pkFmt = sym(h_surf, "kIOSurfacePixelFormat", m_swap); pkAlloc = sym(h_surf, "kIOSurfaceAllocSize", m_swap);
    if (!h_iomfb || !h_surf || g_missing) { printf("SUMMARY %s: aborted, required library/symbol missing\n", mode); g_done = 1; return 102; }
    PASS("all required symbols resolved");

    STEP("enumerate");   /* read-only registry walk */
    if (pIOServiceMatching && pIOServiceGetMatchingServices && pIOIteratorNext) {
        const char *classes[] = { "IOMobileFramebuffer", "IOSurfaceRoot" };
        for (int c = 0; c < 2; c++) {
            io_object_t it = 0; kern_return_t k = pIOServiceGetMatchingServices(0, pIOServiceMatching(classes[c]), &it);
            if (k) { INFO("%s: IOServiceGetMatchingServices 0x%x (%s)", classes[c], k, kr_name(k)); continue; }
            int n = 0; io_object_t s;
            while ((s = pIOIteratorNext(it))) {
                char cls[128] = "?", nm[128] = "?"; uint64_t id = 0;
                if (pIOObjectGetClass) pIOObjectGetClass(s, cls);
                if (pIORegistryEntryGetName) pIORegistryEntryGetName(s, nm);
                if (pIORegistryEntryGetRegistryEntryID) pIORegistryEntryGetRegistryEntryID(s, &id);
                INFO("%s match %d: class %s, name %s, id 0x%llx", classes[c], n++, cls, nm, id);
                if (pIOObjectRelease) pIOObjectRelease(s);
            }
            if (pIOObjectRelease) pIOObjectRelease(it);
            if (!n) INFO("%s: no matching service", classes[c]);
        }
    }

    if (m_probe && pIOServiceOpen && pIOServiceClose && pIOServiceMatching && pIOServiceGetMatchingServices) {
        STEP("iosurface-uc");   /* report the IOSurfaceRootUserClient open result directly (IOSurface only syslogs it) */
        io_object_t it = 0, s = 0;
        if (!pIOServiceGetMatchingServices(0, pIOServiceMatching("IOSurfaceRoot"), &it) && (s = pIOIteratorNext(it))) {
            mach_port_t c = 0; kern_return_t k = pIOServiceOpen(s, mach_task_self(), 0, &c);
            if (k) FAIL("IOServiceOpen(IOSurfaceRoot, type 0) = 0x%x (%s)", k, kr_name(k));
            else { PASS("IOServiceOpen(IOSurfaceRoot, type 0) ok, connect 0x%x (closed again)", c); pIOServiceClose(c); }
            pIOObjectRelease(s);
        } else INFO("no IOSurfaceRoot service");
        if (it) pIOObjectRelease(it);
    }

    STEP("open");   /* IOServiceOpen(IOMobileFramebuffer, type 0) inside the framework; its kern_return_t is returned */
    IOMFBRef fb = NULL; IOReturn r = kIOReturnUnsupported;
    if (pGetMainDisplay) {
        r = pGetMainDisplay(&fb);
        if (r == 0 && fb) PASS("GetMainDisplay ok, fb %p", fb);
        else INFO("GetMainDisplay = 0x%x (%s), fb %p", r, kr_name(r), fb);
    }
    const char *names[] = { "primary", "disp0" };
    for (int i = 0; i < 2 && !(r == 0 && fb) && pOpenByName; i++) {
        fb = NULL;
        CFStringRef n = CFStringCreateWithCString(NULL, names[i], kCFStringEncodingUTF8);
        r = pOpenByName(n, &fb); CFRelease(n);
        if (r == 0 && fb) PASS("OpenByName(\"%s\") ok, fb %p", names[i], fb);
        else INFO("OpenByName(\"%s\") = 0x%x (%s)", names[i], r, kr_name(r));
    }
    if (!(r == 0 && fb)) { FAIL("no framebuffer opened (last 0x%x %s; 0xe00002e2/0xe00002c1 = user-client open refused)", r, kr_name(r));
                           printf("SUMMARY %s: FAIL (open)\n", mode); g_done = 1; return 1; }
    if (pGetServiceObject) INFO("service object 0x%x", pGetServiceObject(fb));

    STEP("display-size");
    CBSize sz = { 0, 0 };
    r = pGetDisplaySize(fb, &sz);
    if (r) { FAIL("GetDisplaySize = 0x%x (%s)", r, kr_name(r)); }
    else PASS("GetDisplaySize %.0f x %.0f", sz.width, sz.height);

    if (m_probe || m_fill) {
        STEP("default-surface");
        SurfRef def = NULL;
        r = pGetLayerDefaultSurface(fb, 0, &def);
        if (r || !def) FAIL("GetLayerDefaultSurface(0) = 0x%x (%s), surface %p", r, kr_name(r), def);
        else { PASS("GetLayerDefaultSurface(0) surface %p", def); surf_info("default", def, m_probe); }
        if (pCopyLayerDisplayedSurface) {
            STEP("displayed-surface");
            SurfRef disp = NULL;
            IOReturn r2 = pCopyLayerDisplayedSurface(fb, 0, &disp);
            if (r2) INFO("CopyLayerDisplayedSurface(0) = 0x%x (%s)%s", r2, kr_name(r2),
                         (uint32_t)r2 == 0xe00002c1 ? " (expected: needs com.apple.private.allow-explicit-graphics-priority, not granted)" : "");
            else { surf_info("displayed", disp, 0);
                   if (disp && def) INFO("displayed surface %s the default surface", pSurfID(disp) == pSurfID(def) ? "IS" : "is NOT"); }
            if (disp) CFRelease(disp);
        }
        if (m_probe && g_irq) {
            irq_sample("probe-t0");
            INFO("irq: sleeping 2 s before the second sample");
            sleep(2);
            irq_sample("probe-t2");
        }
        if (m_fill && g_irq) INFO("irq: -I is only used by probe and swap; ignored in fill");
        if (m_fill && def) {
            STEP("fill-default");
            size_t w = pSurfWidth(def), h = pSurfHeight(def), bpr = pSurfBPR(def), bpe = pSurfBPE(def), alloc = pSurfAlloc(def);
            OSType fmt = pSurfFormat(def); char f4[8]; fourcc(fmt, f4);
            int is_bgra = fmt == 0x42475241 /* 'BGRA' */, is_l10r = fmt == 0x6c313072 /* 'l10r' ARGB2101010 LE */;
            if (!is_bgra && !is_l10r) {
                FAIL("refusing to write: pixel format 0x%08x '%s' is not 'BGRA' or 'l10r' (colours would be wrong)", (unsigned)fmt, f4);
            } else if (bpe != 4 || w == 0 || h == 0 || bpr < w * 4 || (alloc && bpr * h > alloc)) {
                FAIL("refusing to write: %zux%zu bpe %zu bpr %zu alloc %zu (need 4 bytes/pixel and bpr*h <= alloc)", w, h, bpe, bpr, alloc);
            } else {
                uint32_t seed = 0; kern_return_t k = pSurfLock(def, 0, &seed);
                if (k) FAIL("IOSurfaceLock = 0x%x (%s)", k, kr_name(k));
                else {
                    uint8_t *base = pSurfBase(def);
                    INFO("locked, seed %u, base %p", seed, base);
                    if (!base) FAIL("no CPU base address");
                    else { draw_pattern(base, w, h, bpr, is_l10r); PASS("wrote %zux%zu pattern as '%s' (%s)", w, h, f4, pattern_names()); }
                    k = pSurfUnlock(def, 0, &seed);
                    if (k) FAIL("IOSurfaceUnlock = 0x%x (%s)", k, kr_name(k)); else INFO("unlocked, seed %u", seed);
                    hold(10, "no swap; bars visible only if this surface is the scanned-out buffer");
                }
            }
        }
    }

    if (m_swap) {
        STEP("create-surface");
        size_t w = (size_t)sz.width, h = (size_t)sz.height;
        if (r || w == 0 || h == 0 || w > 4096 || h > 4096) { FAIL("bad display size %zux%zu", w, h); printf("SUMMARY %s: FAIL\n", mode); g_done = 1; return 1; }
        size_t bpr = (w * 4 + 63) & ~(size_t)63;     /* DisplayPipeStrideRequirements StrideLinearHorizontal = 64 */
        if (pSurfAlign) { size_t a = pSurfAlign(*pkBPR, bpr); if (a != bpr) INFO("IOSurfaceAlignProperty(BytesPerRow, %zu) = %zu, using the larger", bpr, a); if (a > bpr) bpr = a; }
        size_t alloc = bpr * h;
        int32_t vw = (int32_t)w, vh = (int32_t)h, vbpr = (int32_t)bpr, vbpe = 4, vfmt = 0x42475241 /* 'BGRA' */, valloc = (int32_t)alloc;
        CFMutableDictionaryRef d = CFDictionaryCreateMutable(NULL, 0, &kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
        struct { CFStringRef k; int32_t *v; } kv[] = { { *pkW, &vw }, { *pkH, &vh }, { *pkBPR, &vbpr }, { *pkBPE, &vbpe }, { *pkFmt, &vfmt }, { *pkAlloc, &valloc } };
        for (unsigned i = 0; i < 6; i++) { CFNumberRef n = CFNumberCreate(NULL, kCFNumberSInt32Type, kv[i].v); CFDictionarySetValue(d, kv[i].k, n); CFRelease(n); }
        SurfRef s = pSurfCreate(d); CFRelease(d);
        if (!s) { FAIL("IOSurfaceCreate(%zux%zu BGRA bpr %zu) returned NULL (IOSurfaceRootUserClient refused?)", w, h, bpr);
                  printf("SUMMARY %s: FAIL\n", mode); g_done = 1; return 1; }
        PASS("IOSurfaceCreate ok"); surf_info("new", s, 0);

        STEP("fill-new");
        uint32_t seed = 0; kern_return_t k = pSurfLock(s, 0, &seed);
        uint8_t *base = k ? NULL : pSurfBase(s);
        if (k || !base) { FAIL("IOSurfaceLock = 0x%x (%s), base %p", k, kr_name(k), base); printf("SUMMARY %s: FAIL\n", mode); g_done = 1; return 1; }
        draw_pattern(base, w, h, pSurfBPR(s), 0);
        pSurfUnlock(s, 0, &seed);
        PASS("pattern drawn (%s)", pattern_names());

        irq_sample("pre-swap");
        kd_start();
        STEP("swap");
        int token = -1;
        r = pSwapBegin(fb, &token);
        if (r) { kd_stop_dump(); FAIL("SwapBegin = 0x%x (%s)", r, kr_name(r)); printf("SUMMARY %s: FAIL\n", mode); g_done = 1; return 1; }
        INFO("SwapBegin ok, token %d", token);
        CBRect full = { 0, 0, (double)w, (double)h };
        r = pSwapSetLayer(fb, 0, s, full, full, 0);
        if (r) { kd_stop_dump(); FAIL("SwapSetLayer = 0x%x (%s)", r, kr_name(r)); printf("SUMMARY %s: FAIL\n", mode); g_done = 1; return 1; }
        INFO("SwapSetLayer(0, %zux%zu -> %zux%zu, flags 0) ok", w, h, w, h);
        r = pSwapEnd(fb);
        if (r) FAIL("SwapEnd = 0x%x (%s)", r, kr_name(r)); else PASS("SwapEnd ok (swap submitted)");
        int waited = 0;
        if (!r && !nowait) {
            waited = 1;
            STEP("swap-wait");
            r = pSwapWaitWithTimeout(fb, (uint32_t)token, g_wait_mode, wait_s);
            if (r) FAIL("SwapWaitWithTimeout(token %d, mode %u, %.3f s) = 0x%x (%s)", token, g_wait_mode, wait_s, r, kr_name(r));
            else PASS("SwapWaitWithTimeout(token %d, mode %u) completed", token, g_wait_mode);
        }
        kd_stop_dump();
        irq_sample(waited ? (r ? "post-swapwait-fail" : "post-swapwait") : "post-swapend");
        hold(10, "new surface on layer 0");
        irq_sample("post-hold");
        CFRelease(s);
    }

    if (g_irq) irq_done();
    g_done = 1;
    printf("SUMMARY %s: %s (%d fail)\n", mode, g_fail ? "FAIL" : "PASS", g_fail);
    return g_fail ? 1 : 0;
}
