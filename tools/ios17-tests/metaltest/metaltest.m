/* metaltest: headless Metal smoke test for the iOS 17 userland on AGXMetalA9 (plusra1n GPU re-host, REHOST.md).
 * Every step prints "---- STEP <name>", then PASS / FAIL / SKIP / INFO lines; every NSError is printed in full.
 * Order: environment -> devices -> queue -> buffer -> texture (CPU) -> blit -> compute (runtime source) -> compute
 * (precompiled metallib) -> texture write kernel -> MTLEvent -> MTLSharedEvent (CPU/GPU signal, GPU wait, listener,
 * waitUntilSignaledValue) -> summary. Exit code = number of FAILs (0 = all passed); 100+ = aborted.
 *
 * Usage: metaltest [-t gpu_timeout_s (10)] [-W watchdog_s (180)] [-L file.metallib] [-S] (skip runtime compile)
 *                  [-P] (skip precompiled) [-n] (do not call agxshim_install)
 *                  [-R] (render matrix only) [-E] (-R: request encoder error info) [-V] (-R: dump resource ivars + gpuResourceID/gpuAddress)
 * -R runs environment -> devices -> queue -> render-library -> R1..R10 -> summary and nothing else: render passes into
 * plain / IOSurface / compressed IOSurface / heap / view / depth / MSAA targets, sampling plain and IOSurface textures,
 * and blit-only IOSurface copies, one command buffer per case (isolates CoreAnimation's "Invalid Resource" rejects).
 * The render library is compiled from the embedded source (-S skips that; -L / embedded metallib is the fallback).
 * Each GPU submit uses a completion handler + timeout before waitUntilCompleted, so a dead GPU gives
 * "FAIL ... GPU timeout" instead of a hang; after a GPU timeout all remaining GPU steps are SKIPped. A watchdog (alarm)
 * ends the process on a hang outside GPU waits (e.g. inside MTLCreateSystemDefaultDevice). Fatal signals print
 * "FAIL CRASH signal N in step X" before dying. stdout is line buffered.
 *
 * libagxshim.dylib is weak-linked as @loader_path/libagxshim.dylib: put it next to metaltest (e.g. /mnt1) and it is
 * loaded at launch; absent, metaltest still runs (INFO line). DYLD_INSERT_LIBRARIES works as well. */
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import <IOSurface/IOSurfaceRef.h>
#import <objc/runtime.h>
#import <mach-o/dyld.h>
#import <sys/utsname.h>
#import <sys/sysctl.h>
#import <dlfcn.h>
#import <signal.h>
#import <unistd.h>
#import <string.h>
#import <mach/mach_time.h>

#include "kernels_src.h"     /* kernels_metal[] / kernels_metal_len: kernels.metal as text */
#include "kernels_lib.h"     /* kernels_metallib[] / kernels_metallib_len (0 when built without the Metal toolchain) */

static int g_pass, g_fail, g_skip;
static volatile const char *g_step = "start";
static double g_timeout = 10;
static BOOL g_gpu_dead;

#define STEP(name) do { g_step = name; printf("---- STEP %s\n", name); } while (0)
#define PASS(...) do { g_pass++; printf("PASS %s: ", g_step); printf(__VA_ARGS__); printf("\n"); } while (0)
#define FAIL(...) do { g_fail++; printf("FAIL %s: ", g_step); printf(__VA_ARGS__); printf("\n"); } while (0)
#define SKIP(...) do { g_skip++; printf("SKIP %s: ", g_step); printf(__VA_ARGS__); printf("\n"); } while (0)
#define INFO(...) do { printf("INFO %s: ", g_step); printf(__VA_ARGS__); printf("\n"); } while (0)

/* no QuartzCore on the restore ramdisk: own clock instead of CACurrentMediaTime */
static double now_s(void) {
    static mach_timebase_info_data_t tb; if (!tb.denom) mach_timebase_info(&tb);
    return (double)mach_absolute_time() * tb.numer / tb.denom / 1e9;
}

static void print_error(const char *what, NSError *e) {
    if (!e) return;
    printf("ERROR %s: %s: domain=%s code=%ld\n", g_step, what, e.domain.UTF8String, (long)e.code);
    printf("ERROR %s:   %s\n", g_step, e.localizedDescription.UTF8String ?: "(no description)");
    for (NSString *k in e.userInfo) {
        if ([k isEqualToString:NSLocalizedDescriptionKey]) continue;
        printf("ERROR %s:   userInfo[%s] = %s\n", g_step, k.UTF8String, [[e.userInfo[k] description] UTF8String]);
    }
}

/* ---------------------------------------------------------------- crash / hang reporting */
static void wr(const char *s) { (void)!write(1, s, strlen(s)); }
/* Crash/hang report: fault address + registers of the faulting thread, then pc/lr + frame-pointer chain of every thread
 * (thread_get_state), then the image list (header address + path) so addresses can be symbolised off the phone. */
#include <mach/mach.h>
#include <sys/ucontext.h>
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
#include <pthread.h>
#include <errno.h>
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
/* watchdog on its own thread: works even when main is blocked uninterruptibly inside a GPU user-client call */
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
static void on_exception(NSException *x) {
    printf("FAIL EXCEPTION in step %s: %s: %s\n", g_step, x.name.UTF8String, x.reason.UTF8String);
}

/* ---------------------------------------------------------------- GPU submit helper */
static BOOL submit(id<MTLCommandBuffer> cb, const char *what) {
    if (g_gpu_dead) { SKIP("%s: GPU already timed out", what); return NO; }
    dispatch_semaphore_t sem = dispatch_semaphore_create(0);
    [cb addCompletedHandler:^(id<MTLCommandBuffer> c) { dispatch_semaphore_signal(sem); }];
    CFTimeInterval t0 = now_s();
    [cb commit];
    if (dispatch_semaphore_wait(sem, dispatch_time(DISPATCH_TIME_NOW, (int64_t)(g_timeout * NSEC_PER_SEC)))) {
        FAIL("%s: GPU timeout after %.0f s (status %ld)", what, g_timeout, (long)cb.status);
        print_error("commandBuffer.error", cb.error);
        g_gpu_dead = YES;
        return NO;
    }
    [cb waitUntilCompleted];
    double ms = (now_s() - t0) * 1000;
    double gpu = (cb.GPUEndTime - cb.GPUStartTime) * 1000;
    if (cb.status != MTLCommandBufferStatusCompleted) {
        FAIL("%s: command buffer status %ld after %.2f ms", what, (long)cb.status, ms);
        print_error("commandBuffer.error", cb.error);
        return NO;
    }
    PASS("%s: committed + waitUntilCompleted, status Completed, wall %.2f ms, GPU %.3f ms", what, ms, gpu);
    return YES;
}

static void list_gpu_images(void) {
    uint32_t n = _dyld_image_count();
    for (uint32_t i = 0; i < n; i++) {
        const char *p = _dyld_get_image_name(i);
        if (strstr(p, "AGX") || strstr(p, "IOGPU") || strstr(p, "/Metal.framework") || strstr(p, "agxshim") ||
            strstr(p, "MTLCompiler") || strstr(p, "IOSurface"))
            INFO("image %s", p);
    }
}

/* ---------------------------------------------------------------- compute */
static const uint32_t N = 4096;

static void run_affine(id<MTLDevice> dev, id<MTLCommandQueue> q, id<MTLLibrary> lib, const char *tag) {
    NSError *e = nil;
    id<MTLFunction> f = [lib newFunctionWithName:@"mt_affine"];
    if (!f) { FAIL("%s: newFunctionWithName mt_affine = nil (functions: %s)", tag,
                   [[lib.functionNames componentsJoinedByString:@","] UTF8String]); return; }
    PASS("%s: function %s (%s)", tag, f.name.UTF8String, object_getClassName(f));
    id<MTLComputePipelineState> ps = [dev newComputePipelineStateWithFunction:f error:&e];
    print_error("newComputePipelineStateWithFunction", e);
    if (!ps) { FAIL("%s: compute pipeline = nil", tag); return; }
    PASS("%s: pipeline %s threadExecutionWidth=%lu maxTotalThreadsPerThreadgroup=%lu staticTGMem=%lu", tag,
         object_getClassName(ps), (unsigned long)ps.threadExecutionWidth,
         (unsigned long)ps.maxTotalThreadsPerThreadgroup, (unsigned long)ps.staticThreadgroupMemoryLength);
    id<MTLBuffer> in = [dev newBufferWithLength:N * 4 options:MTLResourceStorageModeShared];
    id<MTLBuffer> out = [dev newBufferWithLength:N * 4 options:MTLResourceStorageModeShared];
    uint32_t *pi = in.contents, *po = out.contents;
    for (uint32_t i = 0; i < N; i++) { pi[i] = i ^ 0x5a5a; po[i] = 0xdeadbeef; }
    uint32_t n = N;
    id<MTLCommandBuffer> cb = [q commandBuffer];
    id<MTLComputeCommandEncoder> ce = [cb computeCommandEncoder];
    [ce setComputePipelineState:ps];
    [ce setBuffer:in offset:0 atIndex:0];
    [ce setBuffer:out offset:0 atIndex:1];
    [ce setBytes:&n length:4 atIndex:2];
    NSUInteger w = MIN((NSUInteger)64, ps.maxTotalThreadsPerThreadgroup);
    [ce dispatchThreadgroups:MTLSizeMake((N + w - 1) / w, 1, 1) threadsPerThreadgroup:MTLSizeMake(w, 1, 1)];
    [ce endEncoding];
    char what[96]; snprintf(what, sizeof what, "%s dispatch %u threads (tg %lu)", tag, N, (unsigned long)w);
    if (!submit(cb, what)) return;
    uint32_t bad = 0, first = UINT32_MAX;
    for (uint32_t i = 0; i < N; i++) if (po[i] != (i ^ 0x5a5a) * 3u + 7u) { if (first == UINT32_MAX) first = i; bad++; }
    if (bad) FAIL("%s: readback %u/%u wrong, first [%u] = 0x%08x expected 0x%08x", tag, bad, N, first, po[first],
                  (first ^ 0x5a5a) * 3u + 7u);
    else PASS("%s: readback %u/%u values = in*3+7", tag, N, N);
}

static void run_fill_tex(id<MTLDevice> dev, id<MTLCommandQueue> q, id<MTLLibrary> lib, const char *tag) {
    NSError *e = nil;
    id<MTLFunction> f = [lib newFunctionWithName:@"mt_fill_tex"];
    if (!f) { FAIL("%s: newFunctionWithName mt_fill_tex = nil", tag); return; }
    id<MTLComputePipelineState> ps = [dev newComputePipelineStateWithFunction:f error:&e];
    print_error("newComputePipelineStateWithFunction(mt_fill_tex)", e);
    if (!ps) { FAIL("%s: pipeline mt_fill_tex = nil", tag); return; }
    MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm
                                                                                  width:64 height:64 mipmapped:NO];
    td.usage = MTLTextureUsageShaderWrite | MTLTextureUsageShaderRead;
    td.storageMode = MTLStorageModeShared;
    id<MTLTexture> t = [dev newTextureWithDescriptor:td];
    if (!t) { FAIL("%s: 64x64 shader-write texture = nil", tag); return; }
    id<MTLCommandBuffer> cb = [q commandBuffer];
    id<MTLComputeCommandEncoder> ce = [cb computeCommandEncoder];
    [ce setComputePipelineState:ps];
    [ce setTexture:t atIndex:0];
    [ce dispatchThreadgroups:MTLSizeMake(8, 8, 1) threadsPerThreadgroup:MTLSizeMake(8, 8, 1)];
    [ce endEncoding];
    char what[64]; snprintf(what, sizeof what, "%s texture-write dispatch 64x64", tag);
    if (!submit(cb, what)) return;
    static uint8_t px[64 * 64 * 4];
    [t getBytes:px bytesPerRow:256 fromRegion:MTLRegionMake2D(0, 0, 64, 64) mipmapLevel:0];
    int bad = 0, fx = -1, fy = -1;
    for (int y = 0; y < 64; y++) for (int x = 0; x < 64; x++) {
        uint8_t *p = px + (y * 64 + x) * 4;
        if (p[0] != x || p[1] != y || (p[2] != 127 && p[2] != 128) || p[3] != 255) { if (fx < 0) { fx = x; fy = y; } bad++; }
    }
    if (bad) { uint8_t *p = px + (fy * 64 + fx) * 4;
        FAIL("%s: %d/4096 texels wrong, first (%d,%d) = %u,%u,%u,%u", tag, bad, fx, fy, p[0], p[1], p[2], p[3]); }
    else PASS("%s: 4096/4096 texels = (x, y, 0.5, 1)", tag);
}

/* ---------------------------------------------------------------- render matrix (-R)
 * Each case is its own STEP, creates everything it needs and commits ONE command buffer. A failing case does not stop
 * the others (exceptions are caught per case); only a GPU timeout (g_gpu_dead) SKIPs the rest. On a failed command
 * buffer: status, error (domain, code, userInfo) and, with -E, the MTLCommandBufferEncoderInfoErrorKey list. */
#define RW 64
#define RH 64
static id<MTLDevice> g_rdev;
static id<MTLCommandQueue> g_rq;
static id<MTLLibrary> g_rlib;
static BOOL g_encinfo, g_ivars;
static const float kDraw[4] = { 0.2f, 0.4f, 0.6f, 1.0f };            /* RGBA -> BGRA8 bytes 153,102,51,255 */
static const uint8_t kDrawPx[4] = { 153, 102, 51, 255 }, kClearPx[4] = { 0, 0, 255, 255 };
static MTLClearColor clear_colour(void) { return MTLClearColorMake(1, 0, 0, 1); }   /* red -> BGRA8 0,0,255,255 */
#define FOURCC_BGRA 0x42475241u   /* 'BGRA' */
#define FOURCC_CBGA 0x26424741u   /* '&BGA' (compressed BGRA, what CoreAnimation asks for) */

typedef void (*expect_fn)(int x, int y, uint8_t o[4]);
/* draws use a viewport over the left half: x < 32 = draw colour, x >= 32 = clear colour (checks load action + draw) */
static void exp_half(int x, int y, uint8_t o[4]) { memcpy(o, x < RW / 2 ? kDrawPx : kClearPx, 4); }
/* CPU pattern (BGRA bytes) for sampled / blitted sources */
static void exp_pattern(int x, int y, uint8_t o[4]) {
    o[0] = (uint8_t)(x * 4); o[1] = (uint8_t)(y * 4); o[2] = (uint8_t)(x * 3 + y * 5 + 17); o[3] = 255;
}

static const char *status_name(MTLCommandBufferStatus s) {
    static const char *n[] = { "NotEnqueued", "Enqueued", "Committed", "Scheduled", "Completed", "Error" };
    return (unsigned long)s < 6 ? n[s] : "?";
}

static void cf_release_surface(IOSurfaceRef *p) { if (*p) CFRelease(*p); }
#define AUTO_SURFACE __attribute__((cleanup(cf_release_surface))) IOSurfaceRef

/* scalar ivars of a resource object (class chain), -V only: compare plain vs IOSurface vs heap textures */
static void dump_ivars(const char *what, id o) {
    size_t size = class_getInstanceSize(object_getClass(o));
    for (Class c = object_getClass(o); c && c != [NSObject class]; c = class_getSuperclass(c)) {
        unsigned n = 0; Ivar *iv = class_copyIvarList(c, &n);
        for (unsigned i = 0; i < n; i++) {
            const char *t = ivar_getTypeEncoding(iv[i]) ?: "?";
            ptrdiff_t off = ivar_getOffset(iv[i]);
            if (t[0] == '@' || t[0] == '#' || off < 0 || (size_t)off >= size) continue;
            uint64_t v = 0; memcpy(&v, (const char *)(__bridge const void *)o + off, MIN((size_t)8, size - (size_t)off));
            INFO("  %s ivar %s.%s +0x%lx [%.24s] = 0x%llx", what, class_getName(c), ivar_getName(iv[i]), (long)off, t, v);
        }
        free(iv);
    }
}

static void describe(const char *what, id<MTLResource> r) {
    if (!r) { INFO("%s: nil", what); return; }
    char extra[192] = "";
    @try {
        id o = r;
        if (g_ivars && [o respondsToSelector:@selector(gpuResourceID)])
            snprintf(extra + strlen(extra), sizeof extra - strlen(extra), " gpuResourceID 0x%llx",
                     [(id<MTLTexture>)o gpuResourceID]._impl);
        if (g_ivars && [o conformsToProtocol:@protocol(MTLBuffer)] && [o respondsToSelector:@selector(gpuAddress)])
            snprintf(extra + strlen(extra), sizeof extra - strlen(extra), " gpuAddress 0x%llx", [(id<MTLBuffer>)o gpuAddress]);
        if ([o conformsToProtocol:@protocol(MTLTexture)]) {
            id<MTLTexture> t = o;
            snprintf(extra + strlen(extra), sizeof extra - strlen(extra), " %lux%lu pf %lu type %lu samples %lu usage 0x%lx%s%s",
                     (unsigned long)t.width, (unsigned long)t.height, (unsigned long)t.pixelFormat,
                     (unsigned long)t.textureType, (unsigned long)t.sampleCount, (unsigned long)t.usage,
                     t.iosurface ? " iosurface" : "", t.parentTexture ? " view" : "");
        }
        if (r.heap) snprintf(extra + strlen(extra), sizeof extra - strlen(extra), " heap %s", object_getClassName(r.heap));
    } @catch (NSException *x) {
        snprintf(extra + strlen(extra), sizeof extra - strlen(extra), " (raised %s)", x.name.UTF8String);
    }
    INFO("%s: %s storage %lu allocatedSize %lu%s", what, object_getClassName(r), (unsigned long)r.storageMode,
         (unsigned long)r.allocatedSize, extra);
    if (g_ivars) dump_ivars(what, r);
}

static void describe_surface(const char *what, IOSurfaceRef s) {
    uint32_t f = IOSurfaceGetPixelFormat(s);
    INFO("%s: IOSurface id %u %zux%zu bpr %zu bpe %zu alloc %zu planes %zu fourcc '%c%c%c%c' (0x%08x)", what,
         IOSurfaceGetID(s), IOSurfaceGetWidth(s), IOSurfaceGetHeight(s), IOSurfaceGetBytesPerRow(s),
         IOSurfaceGetBytesPerElement(s), IOSurfaceGetAllocSize(s), IOSurfaceGetPlaneCount(s),
         (char)(f >> 24), (char)(f >> 16), (char)(f >> 8), (char)f, f);
}

/* full = width/height/bytesPerElement 4/bytesPerRow/pixelFormat; !full = width/height/pixelFormat only */
static IOSurfaceRef make_surface(uint32_t fourcc, BOOL full) {
    NSMutableDictionary *p = [@{ (__bridge id)kIOSurfaceWidth: @RW, (__bridge id)kIOSurfaceHeight: @RH,
                                 (__bridge id)kIOSurfacePixelFormat: @(fourcc) } mutableCopy];
    if (full) {
        p[(__bridge id)kIOSurfaceBytesPerElement] = @4;
        p[(__bridge id)kIOSurfaceBytesPerRow] = @(IOSurfaceAlignProperty(kIOSurfaceBytesPerRow, RW * 4));
    }
    return IOSurfaceCreate((__bridge CFDictionaryRef)p);
}

static BOOL fill_surface(IOSurfaceRef s, expect_fn ex) {
    kern_return_t kr = IOSurfaceLock(s, 0, NULL);
    if (kr) { FAIL("IOSurfaceLock (write) = 0x%x", kr); return NO; }
    uint8_t *b = IOSurfaceGetBaseAddress(s); size_t bpr = IOSurfaceGetBytesPerRow(s);
    for (int y = 0; y < RH; y++) for (int x = 0; x < RW; x++) ex(x, y, b + y * bpr + x * 4);
    IOSurfaceUnlock(s, 0, NULL);
    return YES;
}

static BOOL verify(const char *what, const uint8_t *p, size_t bpr, expect_fn ex) {
    int bad = 0, fx = -1, fy = -1;
    for (int y = 0; y < RH; y++) for (int x = 0; x < RW; x++) {
        uint8_t e[4]; ex(x, y, e); const uint8_t *g = p + y * bpr + x * 4;
        for (int c = 0; c < 4; c++) if (abs((int)g[c] - (int)e[c]) > 1) { if (fx < 0) { fx = x; fy = y; } bad++; break; }
    }
    if (!bad) { PASS("%s: %d/%d pixels match", what, RW * RH, RW * RH); return YES; }
    uint8_t e[4]; ex(fx, fy, e); const uint8_t *g = p + fy * bpr + fx * 4;
    FAIL("%s: %d/%d pixels wrong, first (%d,%d) = BGRA %u,%u,%u,%u expected %u,%u,%u,%u", what, bad, RW * RH, fx, fy,
         g[0], g[1], g[2], g[3], e[0], e[1], e[2], e[3]);
    static const int pts[][2] = { { 0, 0 }, { RW - 1, 0 }, { 0, RH - 1 }, { RW - 1, RH - 1 }, { RW / 2 - 1, RH / 2 }, { RW / 2, RH / 2 } };
    for (unsigned i = 0; i < sizeof pts / sizeof *pts; i++) {
        g = p + pts[i][1] * bpr + pts[i][0] * 4; ex(pts[i][0], pts[i][1], e);
        INFO("  (%d,%d) = BGRA %u,%u,%u,%u expected %u,%u,%u,%u", pts[i][0], pts[i][1], g[0], g[1], g[2], g[3], e[0], e[1], e[2], e[3]);
    }
    return NO;
}

static BOOL verify_surface(const char *what, IOSurfaceRef s, expect_fn ex) {
    kern_return_t kr = IOSurfaceLock(s, kIOSurfaceLockReadOnly, NULL);
    if (kr) { FAIL("%s: IOSurfaceLock (read) = 0x%x", what, kr); return NO; }
    BOOL ok = verify(what, IOSurfaceGetBaseAddress(s), IOSurfaceGetBytesPerRow(s), ex);
    IOSurfaceUnlock(s, kIOSurfaceLockReadOnly, NULL);
    return ok;
}

static BOOL verify_texture(const char *what, id<MTLTexture> t, expect_fn ex) {
    static uint8_t px[RW * RH * 4];
    memset(px, 0xEE, sizeof px);
    [t getBytes:px bytesPerRow:RW * 4 fromRegion:MTLRegionMake2D(0, 0, RW, RH) mipmapLevel:0];
    return verify(what, px, RW * 4, ex);
}

static MTLTextureDescriptor *tdesc(MTLPixelFormat pf, MTLStorageMode sm, MTLTextureUsage u) {
    MTLTextureDescriptor *d = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:pf width:RW height:RH mipmapped:NO];
    d.storageMode = sm; d.usage = u;
    return d;
}

static id<MTLTexture> plain_texture(const char *what, MTLStorageMode sm, MTLTextureUsage u) {
    id<MTLTexture> t = [g_rdev newTextureWithDescriptor:tdesc(MTLPixelFormatBGRA8Unorm, sm, u)];
    if (!t) FAIL("%s: newTextureWithDescriptor BGRA8Unorm %dx%d storage %lu = nil", what, RW, RH, (unsigned long)sm);
    else describe(what, t);
    return t;
}

/* IOSurface-backed BGRA8Unorm texture; *surf receives the surface (+1). optional: refusals are SKIPs (compressed) */
static id<MTLTexture> surface_texture(const char *what, uint32_t fourcc, MTLTextureUsage u, IOSurfaceRef *surf, BOOL optional) {
    IOSurfaceRef s = make_surface(fourcc, YES);
    if (!s && optional) {
        INFO("%s: IOSurfaceCreate(fourcc 0x%08x, width/height/bpe/bpr/pixelFormat) = NULL; retrying width/height/pixelFormat only",
             what, fourcc);
        s = make_surface(fourcc, NO);
    }
    if (!s) {
        if (optional) SKIP("%s: IOSurfaceCreate(fourcc 0x%08x) refused (NULL)", what, fourcc);
        else FAIL("%s: IOSurfaceCreate(fourcc 0x%08x) = NULL", what, fourcc);
        return nil;
    }
    *surf = s;
    describe_surface(what, s);
    MTLTextureDescriptor *td = tdesc(MTLPixelFormatBGRA8Unorm, MTLStorageModeShared, u);
    id<MTLTexture> t = nil;
    @try { t = [g_rdev newTextureWithDescriptor:td iosurface:s plane:0]; }
    @catch (NSException *x) {
        if (optional) { SKIP("%s: newTextureWithDescriptor:iosurface: raised %s: %s", what, x.name.UTF8String, x.reason.UTF8String); return nil; }
        @throw;
    }
    if (!t) {
        if (optional) SKIP("%s: newTextureWithDescriptor:iosurface:plane:0 refused (nil) for fourcc 0x%08x", what, fourcc);
        else FAIL("%s: newTextureWithDescriptor:iosurface:plane:0 = nil", what);
        return nil;
    }
    describe(what, t);
    return t;
}

static id<MTLRenderPipelineState> make_pipeline(const char *frag, MTLPixelFormat depth, NSUInteger samples) {
    if (!g_rlib) { SKIP("no shader library (render-library step failed or -S)"); return nil; }
    id<MTLFunction> vf = [g_rlib newFunctionWithName:@"mt_fs_vert"], ff = [g_rlib newFunctionWithName:@(frag)];
    if (!vf || !ff) { FAIL("newFunctionWithName mt_fs_vert %s, %s %s", vf ? "ok" : "nil", frag, ff ? "ok" : "nil"); return nil; }
    MTLRenderPipelineDescriptor *d = [MTLRenderPipelineDescriptor new];
    d.vertexFunction = vf; d.fragmentFunction = ff;
    d.colorAttachments[0].pixelFormat = MTLPixelFormatBGRA8Unorm;
    d.depthAttachmentPixelFormat = depth;
    d.rasterSampleCount = samples;
    NSError *e = nil; CFTimeInterval t0 = now_s();
    id<MTLRenderPipelineState> ps = [g_rdev newRenderPipelineStateWithDescriptor:d error:&e];
    print_error("newRenderPipelineStateWithDescriptor", e);
    if (!ps) { FAIL("render pipeline mt_fs_vert+%s (depth pf %lu, %lu samples) = nil", frag, (unsigned long)depth, (unsigned long)samples); return nil; }
    INFO("pipeline mt_fs_vert+%s: %s in %.0f ms", frag, object_getClassName(ps), (now_s() - t0) * 1000);
    return ps;
}

static id<MTLSamplerState> nearest_sampler(void) {
    MTLSamplerDescriptor *d = [MTLSamplerDescriptor new];
    d.minFilter = d.magFilter = MTLSamplerMinMagFilterNearest;
    d.sAddressMode = d.tAddressMode = MTLSamplerAddressModeClampToEdge;
    id<MTLSamplerState> s = [g_rdev newSamplerStateWithDescriptor:d];
    if (!s) FAIL("newSamplerStateWithDescriptor = nil");
    else INFO("sampler: %s", object_getClassName(s));
    return s;
}

static id<MTLCommandBuffer> new_cb(const char *label) {
    id<MTLCommandBuffer> cb = nil;
    if (g_encinfo) {
        @try {
            MTLCommandBufferDescriptor *d = [MTLCommandBufferDescriptor new];
            d.errorOptions = MTLCommandBufferErrorOptionEncoderExecutionStatus;
            cb = [g_rq commandBufferWithDescriptor:d];
        } @catch (NSException *x) { INFO("commandBufferWithDescriptor raised %s: %s", x.name.UTF8String, x.reason.UTF8String); }
        if (!cb) INFO("commandBufferWithDescriptor(EncoderExecutionStatus) = nil; plain commandBuffer");
    }
    if (!cb) cb = [g_rq commandBuffer];
    cb.label = @(label);
    return cb;
}

static MTLRenderPassDescriptor *pass_into(id<MTLTexture> t) {
    MTLRenderPassDescriptor *rp = [MTLRenderPassDescriptor renderPassDescriptor];
    rp.colorAttachments[0].texture = t;
    rp.colorAttachments[0].loadAction = MTLLoadActionClear;
    rp.colorAttachments[0].clearColor = clear_colour();
    rp.colorAttachments[0].storeAction = MTLStoreActionStore;
    return rp;
}

static id<MTLRenderCommandEncoder> render_encoder(id<MTLCommandBuffer> cb, MTLRenderPassDescriptor *rp) {
    id<MTLRenderCommandEncoder> re = [cb renderCommandEncoderWithDescriptor:rp];
    if (!re) FAIL("renderCommandEncoderWithDescriptor = nil");
    else re.label = [cb.label stringByAppendingString:@" render"];
    return re;
}

/* solid colour over the left-half viewport */
static void encode_solid(id<MTLRenderCommandEncoder> re, id<MTLRenderPipelineState> ps) {
    [re setRenderPipelineState:ps];
    [re setViewport:(MTLViewport){ 0, 0, RW / 2, RH, 0, 1 }];
    [re setFragmentBytes:kDraw length:sizeof kDraw atIndex:0];
    [re drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
}

static const char *cb_error_name(NSInteger c) {
    switch (c) {
        case 0: return "None"; case 1: return "Internal"; case 2: return "Timeout"; case 3: return "PageFault";
        case 4: return "AccessRevoked"; case 7: return "NotPermitted"; case 8: return "OutOfMemory";
        case 9: return "InvalidResource"; case 10: return "Memoryless"; case 11: return "DeviceRemoved";
        case 12: return "StackOverflow"; default: return "?";
    }
}

static void print_cb_detail(id<MTLCommandBuffer> cb) {
    if (cb.status == MTLCommandBufferStatusNotEnqueued) return;   /* not committed (GPU already dead) */
    NSError *e = cb.error;
    INFO("command buffer \"%s\" (%s): status %ld %s, error %s", cb.label.UTF8String, object_getClassName(cb),
         (long)cb.status, status_name(cb.status), e ? "set" : "nil");
    if (e && [e.domain isEqualToString:MTLCommandBufferErrorDomain])
        INFO("MTLCommandBufferError %ld = %s%s", (long)e.code, cb_error_name(e.code),
             e.code == MTLCommandBufferErrorInvalidResource
                 ? " <== INVALID RESOURCE (CoreAnimation reject signature: kernel 'bogus texture handle')" : "");
    int depth = 0;
    for (NSError *u = e.userInfo[NSUnderlyingErrorKey]; [u isKindOfClass:[NSError class]] && depth < 8;
         u = u.userInfo[NSUnderlyingErrorKey], depth++)
        INFO("underlying[%d]: domain=%s code=%ld %s", depth, u.domain.UTF8String, (long)u.code,
             u.localizedDescription.UTF8String ?: "");
    NSArray *infos = e.userInfo[MTLCommandBufferEncoderInfoErrorKey];
    if (infos.count) {
        static const char *st[] = { "Unknown", "Completed", "Affected", "Pending", "Faulted" };
        INFO("MTLCommandBufferEncoderInfoErrorKey: %lu encoder(s)", (unsigned long)infos.count);
        for (id<MTLCommandBufferEncoderInfo> i in infos)
            INFO("  encoder \"%s\" errorState %ld (%s) signposts [%s]", i.label.UTF8String, (long)i.errorState,
                 (unsigned long)i.errorState < 5 ? st[i.errorState] : "?",
                 [[i.debugSignposts componentsJoinedByString:@","] UTF8String]);
    } else if (e) INFO("no MTLCommandBufferEncoderInfoErrorKey in userInfo%s", g_encinfo ? "" : " (run with -E to request it)");
    @try { for (id<MTLFunctionLog> l in cb.logs) INFO("log: %s", [[l description] UTF8String]); }
    @catch (NSException *x) { INFO("cb.logs raised %s", x.name.UTF8String); }
}

static BOOL rsubmit(id<MTLCommandBuffer> cb, const char *what) {
    if (!cb) { FAIL("%s: command buffer = nil (not committed)", what); return NO; }
    if (submit(cb, what)) return YES;
    print_cb_detail(cb);
    return NO;
}

/* ---- R1 / R2 / R3: solid draw into a target */
enum { T_PRIVATE, T_SHARED, T_IOSURFACE, T_IOSURFACE_COMPRESSED };
static void r_solid(int kind) {
    static const char *names[] = { "private BGRA8 texture", "shared BGRA8 texture",
                                   "IOSurface 'BGRA' texture", "IOSurface '&BGA' (compressed) texture" };
    AUTO_SURFACE s = NULL;
    MTLTextureUsage u = MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead;
    id<MTLTexture> t = kind == T_PRIVATE ? plain_texture("target", MTLStorageModePrivate, u)
                     : kind == T_SHARED ? plain_texture("target", MTLStorageModeShared, u)
                     : surface_texture("target", kind == T_IOSURFACE ? FOURCC_BGRA : FOURCC_CBGA, u, &s,
                                       kind == T_IOSURFACE_COMPRESSED);
    if (!t) return;
    id<MTLRenderPipelineState> ps = make_pipeline("mt_solid", MTLPixelFormatInvalid, 1);
    if (!ps) return;
    id<MTLBuffer> rb = nil;
    if (kind == T_PRIVATE) {
        rb = [g_rdev newBufferWithLength:RW * RH * 4 options:MTLResourceStorageModeShared];
        if (!rb) { FAIL("readback buffer %d bytes = nil", RW * RH * 4); return; }
        memset(rb.contents, 0xEE, RW * RH * 4);
    }
    id<MTLCommandBuffer> cb = new_cb((const char *)g_step);
    id<MTLRenderCommandEncoder> re = render_encoder(cb, pass_into(t));
    if (!re) return;
    encode_solid(re, ps);
    [re endEncoding];
    if (rb) {
        id<MTLBlitCommandEncoder> be = [cb blitCommandEncoder]; be.label = @"readback blit";
        [be copyFromTexture:t sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake(0, 0, 0) sourceSize:MTLSizeMake(RW, RH, 1)
                   toBuffer:rb destinationOffset:0 destinationBytesPerRow:RW * 4 destinationBytesPerImage:RW * RH * 4];
        [be endEncoding];
    }
    char what[128]; snprintf(what, sizeof what, "clear + solid draw into %s%s", names[kind], rb ? " + blit to buffer" : "");
    if (!rsubmit(cb, what)) return;
    if (rb) verify("pixels (blit readback)", rb.contents, RW * 4, exp_half);
    else if (s) {
        if (kind == T_IOSURFACE_COMPRESSED) describe_surface("target after render", s);
        if (!verify_surface("pixels (IOSurfaceLock)", s, exp_half) && kind == T_IOSURFACE_COMPRESSED)
            INFO("compressed surface: the CPU view may not be linear BGRA; the command buffer completing is the key result");
    } else verify_texture("pixels (getBytes)", t, exp_half);
}

/* ---- R4 / R5 / R10: sample a CPU-filled pattern texture into a target */
static id<MTLTexture> pattern_texture(BOOL iosurf, IOSurfaceRef *surf) {
    if (iosurf) {
        id<MTLTexture> t = surface_texture("source", FOURCC_BGRA, MTLTextureUsageShaderRead, surf, NO);
        if (t && !fill_surface(*surf, exp_pattern)) return nil;
        return t;
    }
    id<MTLTexture> t = plain_texture("source", MTLStorageModeShared, MTLTextureUsageShaderRead);
    if (!t) return nil;
    static uint8_t px[RW * RH * 4];
    for (int y = 0; y < RH; y++) for (int x = 0; x < RW; x++) exp_pattern(x, y, px + (y * RW + x) * 4);
    [t replaceRegion:MTLRegionMake2D(0, 0, RW, RH) mipmapLevel:0 withBytes:px bytesPerRow:RW * 4];
    return t;
}

static void r_sample(BOOL srcIOSurface, BOOL dstIOSurface) {
    AUTO_SURFACE ss = NULL; AUTO_SURFACE ds = NULL;
    id<MTLTexture> src = pattern_texture(srcIOSurface, &ss);
    if (!src) return;
    MTLTextureUsage u = MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead;
    id<MTLTexture> dst = dstIOSurface ? surface_texture("target", FOURCC_BGRA, u, &ds, NO)
                                      : plain_texture("target", MTLStorageModeShared, u);
    if (!dst) return;
    id<MTLSamplerState> smp = nearest_sampler();
    id<MTLRenderPipelineState> ps = make_pipeline("mt_sample", MTLPixelFormatInvalid, 1);
    if (!smp || !ps) return;
    id<MTLCommandBuffer> cb = new_cb((const char *)g_step);
    id<MTLRenderCommandEncoder> re = render_encoder(cb, pass_into(dst));
    if (!re) return;
    [re setRenderPipelineState:ps];
    [re setFragmentTexture:src atIndex:0];
    [re setFragmentSamplerState:smp atIndex:0];
    [re drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
    [re endEncoding];
    char what[128]; snprintf(what, sizeof what, "sample %s texture into %s texture", srcIOSurface ? "IOSurface" : "plain",
                             dstIOSurface ? "IOSurface" : "plain");
    if (!rsubmit(cb, what)) return;
    if (ds) verify_surface("pixels (IOSurfaceLock) = source pattern", ds, exp_pattern);
    else verify_texture("pixels (getBytes) = source pattern", dst, exp_pattern);
}

/* ---- R6: render into a texture allocated from an MTLHeap, blit it into a heap buffer, then to a plain buffer */
static void r_heap(BOOL useHeap) {
    MTLTextureDescriptor *td = tdesc(MTLPixelFormatBGRA8Unorm, MTLStorageModePrivate,
                                     MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead);
    MTLSizeAndAlign ta = [g_rdev heapTextureSizeAndAlignWithDescriptor:td];
    MTLSizeAndAlign ba = [g_rdev heapBufferSizeAndAlignWithLength:RW * RH * 4 options:MTLResourceStorageModePrivate];
    MTLHeapDescriptor *hd = [MTLHeapDescriptor new];
    hd.storageMode = MTLStorageModePrivate;
    hd.hazardTrackingMode = MTLHazardTrackingModeTracked;   /* render -> blit -> blit in one command buffer */
    hd.size = (ta.size + ba.align - 1) / ba.align * ba.align + ba.size + 65536;
    id<MTLHeap> h = [g_rdev newHeapWithDescriptor:hd];
    if (!h) { FAIL("newHeapWithDescriptor(private, tracked, %lu bytes) = nil", (unsigned long)hd.size); return; }
    INFO("heap %s size %lu (texture %lu/%lu, buffer %lu/%lu)", object_getClassName(h), (unsigned long)h.size,
         (unsigned long)ta.size, (unsigned long)ta.align, (unsigned long)ba.size, (unsigned long)ba.align);
    id<MTLTexture> t = [h newTextureWithDescriptor:td];
    if (!t) { FAIL("heap newTextureWithDescriptor = nil (maxAvailable %lu)", (unsigned long)[h maxAvailableSizeWithAlignment:ta.align]); return; }
    describe("heap texture", t);
    id<MTLBuffer> hb = [h newBufferWithLength:RW * RH * 4 options:MTLResourceStorageModePrivate];
    if (!hb) { FAIL("heap newBufferWithLength = nil (maxAvailable %lu)", (unsigned long)[h maxAvailableSizeWithAlignment:ba.align]); return; }
    describe("heap buffer", hb);
    id<MTLBuffer> rb = [g_rdev newBufferWithLength:RW * RH * 4 options:MTLResourceStorageModeShared];
    if (!rb) { FAIL("readback buffer %d bytes = nil", RW * RH * 4); return; }
    memset(rb.contents, 0xEE, RW * RH * 4);
    id<MTLRenderPipelineState> ps = make_pipeline("mt_solid", MTLPixelFormatInvalid, 1);
    if (!ps) return;
    id<MTLCommandBuffer> cb = new_cb((const char *)g_step);
    id<MTLRenderCommandEncoder> re = render_encoder(cb, pass_into(t));
    if (!re) return;
    if (useHeap) {
        [re useHeap:h stages:MTLRenderStageVertex | MTLRenderStageFragment];
        [re useResource:hb usage:MTLResourceUsageRead stages:MTLRenderStageFragment];
    }
    encode_solid(re, ps);
    [re endEncoding];
    id<MTLBlitCommandEncoder> be = [cb blitCommandEncoder]; be.label = @"heap readback blit";
    [be copyFromTexture:t sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake(0, 0, 0) sourceSize:MTLSizeMake(RW, RH, 1)
               toBuffer:hb destinationOffset:0 destinationBytesPerRow:RW * 4 destinationBytesPerImage:RW * RH * 4];
    [be copyFromBuffer:hb sourceOffset:0 toBuffer:rb destinationOffset:0 size:RW * RH * 4];
    [be endEncoding];
    if (!rsubmit(cb, useHeap ? "render into heap texture (useHeap + useResource) + blits" : "render into heap texture + blits")) return;
    verify("pixels (heap texture -> heap buffer -> buffer)", rb.contents, RW * 4, exp_half);
}

/* ---- R7: render into a texture view (BGRA8Unorm view of a BGRA8Unorm_sRGB texture); read the parent */
static void r_view(void) {
    id<MTLTexture> base = [g_rdev newTextureWithDescriptor:tdesc(MTLPixelFormatBGRA8Unorm_sRGB, MTLStorageModeShared,
        MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead | MTLTextureUsagePixelFormatView)];
    if (!base) { FAIL("BGRA8Unorm_sRGB texture = nil"); return; }
    describe("parent", base);
    id<MTLTexture> v = [base newTextureViewWithPixelFormat:MTLPixelFormatBGRA8Unorm];
    if (!v) { FAIL("newTextureViewWithPixelFormat:BGRA8Unorm = nil"); return; }
    describe("view", v);
    id<MTLRenderPipelineState> ps = make_pipeline("mt_solid", MTLPixelFormatInvalid, 1);
    if (!ps) return;
    id<MTLCommandBuffer> cb = new_cb((const char *)g_step);
    id<MTLRenderCommandEncoder> re = render_encoder(cb, pass_into(v));
    if (!re) return;
    encode_solid(re, ps);
    [re endEncoding];
    if (!rsubmit(cb, "clear + solid draw into texture view")) return;
    verify_texture("pixels (parent getBytes)", base, exp_half);
}

/* ---- R8: depth attachment / 4x MSAA, private or memoryless */
static BOOL memoryless_ok(void) {
    if ([g_rdev supportsFamily:MTLGPUFamilyApple2]) return YES;
    SKIP("device does not report MTLGPUFamilyApple2 (memoryless render targets)");
    return NO;
}

static void r_depth(MTLStorageMode sm) {
    if (sm == MTLStorageModeMemoryless && !memoryless_ok()) return;
    id<MTLTexture> c = plain_texture("colour", MTLStorageModeShared, MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead);
    if (!c) return;
    id<MTLTexture> d = [g_rdev newTextureWithDescriptor:tdesc(MTLPixelFormatDepth32Float, sm, MTLTextureUsageRenderTarget)];
    if (!d) { FAIL("Depth32Float texture storage %lu = nil", (unsigned long)sm); return; }
    describe("depth", d);
    MTLDepthStencilDescriptor *dd = [MTLDepthStencilDescriptor new];
    dd.depthCompareFunction = MTLCompareFunctionLess; dd.depthWriteEnabled = YES;
    id<MTLDepthStencilState> ds = [g_rdev newDepthStencilStateWithDescriptor:dd];
    if (!ds) { FAIL("newDepthStencilStateWithDescriptor = nil"); return; }
    id<MTLRenderPipelineState> ps = make_pipeline("mt_solid", MTLPixelFormatDepth32Float, 1);
    if (!ps) return;
    MTLRenderPassDescriptor *rp = pass_into(c);
    rp.depthAttachment.texture = d;
    rp.depthAttachment.loadAction = MTLLoadActionClear;
    rp.depthAttachment.clearDepth = 1.0;
    rp.depthAttachment.storeAction = sm == MTLStorageModeMemoryless ? MTLStoreActionDontCare : MTLStoreActionStore;
    id<MTLCommandBuffer> cb = new_cb((const char *)g_step);
    id<MTLRenderCommandEncoder> re = render_encoder(cb, rp);
    if (!re) return;
    [re setDepthStencilState:ds];
    encode_solid(re, ps);
    [re endEncoding];
    if (!rsubmit(cb, sm == MTLStorageModeMemoryless ? "colour + memoryless Depth32Float" : "colour + private Depth32Float")) return;
    verify_texture("pixels (getBytes)", c, exp_half);
}

static void r_msaa(MTLStorageMode sm) {
    if (sm == MTLStorageModeMemoryless && !memoryless_ok()) return;
    if (![g_rdev supportsTextureSampleCount:4]) { SKIP("supportsTextureSampleCount:4 = NO"); return; }
    MTLTextureDescriptor *md = tdesc(MTLPixelFormatBGRA8Unorm, sm, MTLTextureUsageRenderTarget);
    md.textureType = MTLTextureType2DMultisample; md.sampleCount = 4;
    id<MTLTexture> m = [g_rdev newTextureWithDescriptor:md];
    if (!m) { FAIL("4x MSAA BGRA8Unorm texture storage %lu = nil", (unsigned long)sm); return; }
    describe("msaa colour", m);
    id<MTLTexture> r = plain_texture("resolve", MTLStorageModeShared, MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead);
    if (!r) return;
    id<MTLRenderPipelineState> ps = make_pipeline("mt_solid", MTLPixelFormatInvalid, 4);
    if (!ps) return;
    MTLRenderPassDescriptor *rp = pass_into(m);
    rp.colorAttachments[0].resolveTexture = r;
    rp.colorAttachments[0].storeAction = MTLStoreActionMultisampleResolve;
    id<MTLCommandBuffer> cb = new_cb((const char *)g_step);
    id<MTLRenderCommandEncoder> re = render_encoder(cb, rp);
    if (!re) return;
    encode_solid(re, ps);
    [re endEncoding];
    if (!rsubmit(cb, sm == MTLStorageModeMemoryless ? "4x MSAA memoryless colour, resolve" : "4x MSAA private colour, resolve")) return;
    verify_texture("pixels (resolve getBytes)", r, exp_half);
}

/* ---- R9: blit only (no render, no shaders): IOSurface texture -> plain texture, plain texture -> IOSurface texture */
static void r_blit(BOOL fromIOSurface) {
    AUTO_SURFACE s = NULL;
    id<MTLTexture> src = pattern_texture(fromIOSurface, &s);
    if (!src) return;
    id<MTLTexture> dst = fromIOSurface ? plain_texture("target", MTLStorageModeShared, MTLTextureUsageShaderRead)
                                       : surface_texture("target", FOURCC_BGRA, MTLTextureUsageShaderRead, &s, NO);
    if (!dst) return;
    id<MTLCommandBuffer> cb = new_cb((const char *)g_step);
    id<MTLBlitCommandEncoder> be = [cb blitCommandEncoder]; be.label = @"texture copy";
    [be copyFromTexture:src sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake(0, 0, 0) sourceSize:MTLSizeMake(RW, RH, 1)
              toTexture:dst destinationSlice:0 destinationLevel:0 destinationOrigin:MTLOriginMake(0, 0, 0)];
    [be endEncoding];
    if (!rsubmit(cb, fromIOSurface ? "blit IOSurface texture -> plain texture" : "blit plain texture -> IOSurface texture")) return;
    if (fromIOSurface) verify_texture("pixels (getBytes) = source pattern", dst, exp_pattern);
    else verify_surface("pixels (IOSurfaceLock) = source pattern", s, exp_pattern);
}

static void run_case(const char *name, void (^body)(void)) {
    STEP(name);
    if (g_gpu_dead) { SKIP("GPU already timed out"); return; }
    @autoreleasepool {
        @try { body(); }
        @catch (NSException *x) { FAIL("raised %s: %s", x.name.UTF8String, x.reason.UTF8String); }
    }
}

static void run_render_matrix(id<MTLDevice> dev, id<MTLCommandQueue> q, BOOL skipSrc, BOOL skipLib, const char *libPath) {
    g_rdev = dev; g_rq = q;
    STEP("render-library");
    if (skipSrc) INFO("-S given: runtime compile skipped");
    else {
        NSError *e = nil;
        NSString *code = [[NSString alloc] initWithBytes:kernels_metal length:kernels_metal_len encoding:NSUTF8StringEncoding];
        CFTimeInterval t0 = now_s();
        @try { g_rlib = [dev newLibraryWithSource:code options:[MTLCompileOptions new] error:&e]; }
        @catch (NSException *x) { FAIL("newLibraryWithSource raised %s: %s", x.name.UTF8String, x.reason.UTF8String); }
        print_error("newLibraryWithSource", e);
        if (g_rlib) PASS("newLibraryWithSource: %s in %.0f ms, functions %s", object_getClassName(g_rlib), (now_s() - t0) * 1000,
                         [[g_rlib.functionNames componentsJoinedByString:@","] UTF8String]);
        else FAIL("newLibraryWithSource = nil after %.0f ms", (now_s() - t0) * 1000);
    }
    if (!g_rlib && !skipLib && (libPath || kernels_metallib_len)) {   /* fallback: precompiled (-L or embedded) */
        NSError *e = nil; dispatch_data_t dd = nil;
        if (libPath) {
            NSData *d = [NSData dataWithContentsOfFile:@(libPath) options:0 error:&e];
            print_error("read -L file", e); e = nil;
            if (d) dd = dispatch_data_create(d.bytes, d.length, NULL, DISPATCH_DATA_DESTRUCTOR_DEFAULT);
        } else dd = dispatch_data_create(kernels_metallib, kernels_metallib_len, NULL, DISPATCH_DATA_DESTRUCTOR_DEFAULT);
        if (dd) {
            @try { g_rlib = [dev newLibraryWithData:dd error:&e]; }
            @catch (NSException *x) { FAIL("newLibraryWithData raised %s: %s", x.name.UTF8String, x.reason.UTF8String); }
            print_error("newLibraryWithData", e);
            if (g_rlib) PASS("newLibraryWithData(%s): %s, functions %s", libPath ?: "embedded", object_getClassName(g_rlib),
                             [[g_rlib.functionNames componentsJoinedByString:@","] UTF8String]);
            else FAIL("newLibraryWithData(%s) = nil", libPath ?: "embedded");
        }
    }
    if (!g_rlib) SKIP("no shader library: shader cases SKIP, blit-only cases (R9) still run");
    INFO("memoryless (Apple2+): %s, 4x MSAA: %s, encoder error info (-E): %s, ivar dump (-V): %s",
         [dev supportsFamily:MTLGPUFamilyApple2] ? "yes" : "no", [dev supportsTextureSampleCount:4] ? "yes" : "no",
         g_encinfo ? "on" : "off", g_ivars ? "on" : "off");

    run_case("R1a render-private-texture", ^{ r_solid(T_PRIVATE); });
    run_case("R1b render-shared-texture", ^{ r_solid(T_SHARED); });
    run_case("R2 render-iosurface-BGRA", ^{ r_solid(T_IOSURFACE); });
    run_case("R3 render-iosurface-&BGA-compressed", ^{ r_solid(T_IOSURFACE_COMPRESSED); });
    run_case("R4 sample-iosurface-into-plain", ^{ r_sample(YES, NO); });
    run_case("R5 sample-plain-into-plain", ^{ r_sample(NO, NO); });
    run_case("R6a render-heap-texture", ^{ r_heap(NO); });
    run_case("R6b render-heap-texture-useHeap", ^{ r_heap(YES); });
    run_case("R7 render-texture-view", ^{ r_view(); });
    run_case("R8a depth-private", ^{ r_depth(MTLStorageModePrivate); });
    run_case("R8b depth-memoryless", ^{ r_depth(MTLStorageModeMemoryless); });
    run_case("R8c msaa4-private-resolve", ^{ r_msaa(MTLStorageModePrivate); });
    run_case("R8d msaa4-memoryless-resolve", ^{ r_msaa(MTLStorageModeMemoryless); });
    run_case("R9a blit-iosurface-to-plain", ^{ r_blit(YES); });
    run_case("R9b blit-plain-to-iosurface", ^{ r_blit(NO); });
    run_case("R10 sample-iosurface-into-iosurface", ^{ r_sample(YES, YES); });
}

static int summary(id<MTLDevice> dev, const char *(*shimStatus)(void)) {
    STEP("summary");
    if (shimStatus) INFO("libagxshim: %s", shimStatus());
    INFO("device currentAllocatedSize %lu", (unsigned long)dev.currentAllocatedSize);
    printf("SUMMARY pass=%d fail=%d skip=%d%s\n", g_pass, g_fail, g_skip, g_gpu_dead ? " (GPU timed out)" : "");
    g_done = 1; alarm(0);
    return g_fail > 99 ? 99 : g_fail;
}

/* ---------------------------------------------------------------- main */
int main(int argc, char **argv) {
    @autoreleasepool {
        setvbuf(stdout, NULL, _IOLBF, 0);
        int watchdog = 180, ch; BOOL skipSrc = NO, skipLib = NO, noInstall = NO, renderOnly = NO; const char *libPath = NULL;
        while ((ch = getopt(argc, argv, "t:W:L:SPnREVh")) != -1) switch (ch) {
            case 't': g_timeout = atof(optarg); break;
            case 'W': watchdog = atoi(optarg); break;
            case 'L': libPath = optarg; break;
            case 'S': skipSrc = YES; break;
            case 'P': skipLib = YES; break;
            case 'n': noInstall = YES; break;
            case 'R': renderOnly = YES; break;
            case 'E': g_encinfo = YES; break;
            case 'V': g_ivars = YES; break;
            default: printf("usage: %s [-t gpu_timeout_s] [-W watchdog_s] [-L file.metallib] [-S] [-P] [-n] [-R [-E] [-V]]\n", argv[0]);
                     return 100;
        }
        int sigs[] = { SIGSEGV, SIGBUS, SIGILL, SIGABRT, SIGTRAP, SIGFPE, SIGALRM };
        for (unsigned i = 0; i < sizeof sigs / sizeof *sigs; i++) {
            struct sigaction sa; memset(&sa, 0, sizeof sa); sa.sa_sigaction = on_signal; sa.sa_flags = SA_SIGINFO | SA_ONSTACK;
            sigfillset(&sa.sa_mask);
            sigaction(sigs[i], &sa, NULL);
        }
        NSSetUncaughtExceptionHandler(on_exception);
        _dyld_register_func_for_add_image(on_add_image);
        static char altstk[128 * 1024]; stack_t ss = { .ss_sp = altstk, .ss_size = sizeof altstk, .ss_flags = 0 };
        sigaltstack(&ss, NULL);
        pthread_t wdt; pthread_create(&wdt, NULL, watchdog_thread, (void *)(uintptr_t)watchdog);
        alarm(watchdog + 15);   /* backup only */

        STEP("environment");
        struct utsname u; uname(&u);
        char model[64] = "?"; size_t ml = sizeof model; sysctlbyname("hw.machine", model, &ml, NULL, 0);
        INFO("%s %s %s, %s, pid %d", u.sysname, u.release, model, u.version, getpid());
        INFO("process: %s", NSProcessInfo.processInfo.operatingSystemVersionString.UTF8String);
        const char *(*shimStatus)(void) = (const char *(*)(void))dlsym(RTLD_DEFAULT, "agxshim_status");
        void (*shimInstall)(void) = (void (*)(void))dlsym(RTLD_DEFAULT, "agxshim_install");
        void *cnr = dlsym(RTLD_DEFAULT, "copyAndNullifyRefsInDescriptor");
        if (shimStatus) INFO("libagxshim loaded: %s", shimStatus());
        else INFO("libagxshim NOT loaded (AGXMetalA9's _copyAndNullifyRefsInDescriptor must then resolve elsewhere)");
        INFO("copyAndNullifyRefsInDescriptor resolves to %p (%s)", cnr, cnr ? "present" : "absent");

        STEP("devices");
        id<MTLDevice> dev = nil;
        @try { dev = MTLCreateSystemDefaultDevice(); }
        @catch (NSException *x) { FAIL("MTLCreateSystemDefaultDevice raised %s: %s", x.name.UTF8String, x.reason.UTF8String); }
        NSArray *(*copyAll)(void) = (NSArray * (*)(void)) dlsym(RTLD_DEFAULT, "MTLCopyAllDevices");
        if (copyAll) {
            NSArray *all = copyAll();
            INFO("MTLCopyAllDevices: %lu device(s)", (unsigned long)all.count);
            for (id<MTLDevice> d in all) INFO("  %s (%s)", d.name.UTF8String, object_getClassName(d));
            if (all.count) PASS("MTLCopyAllDevices returned %lu", (unsigned long)all.count);
            else FAIL("MTLCopyAllDevices returned an empty array");
        } else SKIP("MTLCopyAllDevices not exported by this Metal");
        list_gpu_images();
        if (!dev) {
            FAIL("MTLCreateSystemDefaultDevice returned nil");
            INFO("checks: IORegistry AGXAcceleratorG5P_C0 MetalPluginName -> /System/Library/Extensions/AGXMetalA9.bundle;"
                 " AGXMetalA9 loads (dyld errors above, run with DYLD_PRINT_LIBRARIES=1); IOGPUDeviceUserClient open"
                 " allowed (sandbox log)");
            printf("SUMMARY pass=%d fail=%d skip=%d (aborted: no device)\n", g_pass, g_fail, g_skip);
            return 100 + g_fail;
        }
        PASS("MTLCreateSystemDefaultDevice: name \"%s\" class %s", dev.name.UTF8String, object_getClassName(dev));
        for (Class c = object_getClass(dev); c; c = class_getSuperclass(c)) INFO("  class chain: %s", class_getName(c));
        INFO("registryID 0x%llx maxThreadsPerThreadgroup %lux%lux%lu maxBufferLength %lu", dev.registryID,
             (unsigned long)dev.maxThreadsPerThreadgroup.width, (unsigned long)dev.maxThreadsPerThreadgroup.height,
             (unsigned long)dev.maxThreadsPerThreadgroup.depth, (unsigned long)dev.maxBufferLength);
        INFO("hasUnifiedMemory %d recommendedMaxWorkingSetSize %llu currentAllocatedSize %lu", dev.hasUnifiedMemory,
             dev.recommendedMaxWorkingSetSize, (unsigned long)dev.currentAllocatedSize);
        char fam[128] = "";
        for (MTLGPUFamily f = MTLGPUFamilyApple1; f <= MTLGPUFamilyApple9; f++)
            if ([dev supportsFamily:f]) snprintf(fam + strlen(fam), sizeof fam - strlen(fam), " Apple%ld", (long)(f - 1000));
        INFO("families:%s%s%s", fam, [dev supportsFamily:MTLGPUFamilyCommon1] ? " Common1" : "",
             [dev supportsFamily:MTLGPUFamilyCommon2] ? " Common2" : "");
        if (shimInstall && !noInstall) { shimInstall(); INFO("agxshim_install() after device: %s", shimStatus()); }
        list_gpu_images();

        STEP("queue");
        id<MTLCommandQueue> q = [dev newCommandQueue];
        if (!q) { FAIL("newCommandQueue = nil"); printf("SUMMARY pass=%d fail=%d skip=%d (aborted)\n", g_pass, g_fail, g_skip); return 100 + g_fail; }
        PASS("newCommandQueue: %s", object_getClassName(q));
        id<MTLCommandBuffer> cb0 = [q commandBuffer];
        if (cb0) { PASS("commandBuffer: %s", object_getClassName(cb0)); submit(cb0, "empty command buffer"); }
        else FAIL("commandBuffer = nil");

        if (renderOnly) {
            run_render_matrix(dev, q, skipSrc, skipLib, libPath);
            return summary(dev, shimStatus);
        }

        STEP("buffer");
        id<MTLBuffer> buf = [dev newBufferWithLength:N * 4 options:MTLResourceStorageModeShared];
        if (!buf) FAIL("newBufferWithLength:%u shared = nil", N * 4);
        else {
            uint32_t *p = buf.contents; for (uint32_t i = 0; i < N; i++) p[i] = i * 2654435761u;
            uint32_t bad = 0; for (uint32_t i = 0; i < N; i++) bad += p[i] != i * 2654435761u;
            if (bad || !p) FAIL("CPU write/read of contents: %u mismatches", bad);
            else PASS("buffer %s length %lu gpuAddress-backed contents %p CPU round trip ok", object_getClassName(buf),
                      (unsigned long)buf.length, p);
        }
        id<MTLBuffer> priv = [dev newBufferWithLength:N * 4 options:MTLResourceStorageModePrivate];
        if (priv) PASS("private buffer %s", object_getClassName(priv)); else FAIL("private buffer = nil");

        STEP("texture");
        MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm
                                                                                      width:64 height:64 mipmapped:NO];
        td.storageMode = MTLStorageModeShared;
        td.usage = MTLTextureUsageShaderRead;
        id<MTLTexture> tex = [dev newTextureWithDescriptor:td];
        static uint8_t src[64 * 64 * 4], back[64 * 64 * 4];
        for (int i = 0; i < 64 * 64 * 4; i++) src[i] = (uint8_t)(i * 7 + 3);
        if (!tex) FAIL("64x64 RGBA8Unorm shared texture = nil");
        else {
            [tex replaceRegion:MTLRegionMake2D(0, 0, 64, 64) mipmapLevel:0 withBytes:src bytesPerRow:256];
            [tex getBytes:back bytesPerRow:256 fromRegion:MTLRegionMake2D(0, 0, 64, 64) mipmapLevel:0];
            if (memcmp(src, back, sizeof src)) FAIL("texture replaceRegion/getBytes round trip differs");
            else PASS("texture %s 64x64 RGBA8Unorm CPU replaceRegion/getBytes round trip ok", object_getClassName(tex));
        }

        STEP("blit");
        if (buf && priv && tex) {
            id<MTLBuffer> dst = [dev newBufferWithLength:N * 4 options:MTLResourceStorageModeShared];
            id<MTLBuffer> fill = [dev newBufferWithLength:N * 4 options:MTLResourceStorageModeShared];
            id<MTLBuffer> texOut = [dev newBufferWithLength:64 * 64 * 4 options:MTLResourceStorageModeShared];
            memset(dst.contents, 0, N * 4); memset(fill.contents, 0, N * 4); memset(texOut.contents, 0, 64 * 64 * 4);
            id<MTLCommandBuffer> cb = [q commandBuffer];
            INFO("blit: blitCommandEncoder");
            id<MTLBlitCommandEncoder> be = [cb blitCommandEncoder];
            INFO("blit: copy shared->private");
            [be copyFromBuffer:buf sourceOffset:0 toBuffer:priv destinationOffset:0 size:N * 4];   /* shared -> private */
            INFO("blit: copy private->shared");
            [be copyFromBuffer:priv sourceOffset:0 toBuffer:dst destinationOffset:0 size:N * 4];   /* private -> shared */
            INFO("blit: fillBuffer");
            [be fillBuffer:fill range:NSMakeRange(0, N * 4) value:0xA5];
            INFO("blit: copyFromTexture->buffer");
            [be copyFromTexture:tex sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake(0, 0, 0)
                     sourceSize:MTLSizeMake(64, 64, 1) toBuffer:texOut destinationOffset:0
            destinationBytesPerRow:256 destinationBytesPerImage:64 * 64 * 4];
            INFO("blit: endEncoding");
            [be endEncoding];
            INFO("blit: submit");
            if (submit(cb, "blit: buffer->private->buffer, fill, texture->buffer")) {
                if (memcmp(dst.contents, buf.contents, N * 4)) FAIL("buffer copy via private buffer differs");
                else PASS("buffer copy via private buffer: %u bytes identical", N * 4);
                const uint8_t *f = fill.contents; uint32_t bad = 0; for (uint32_t i = 0; i < N * 4; i++) bad += f[i] != 0xA5;
                if (bad) FAIL("fillBuffer: %u/%u bytes not 0xA5", bad, N * 4); else PASS("fillBuffer: %u bytes = 0xA5", N * 4);
                if (memcmp(texOut.contents, src, sizeof src)) FAIL("texture->buffer copy differs from uploaded texels");
                else PASS("texture->buffer copy: 16384 bytes identical");
            }
        } else SKIP("needs buffer, private buffer and texture");

        STEP("compute-source");
        id<MTLLibrary> srcLib = nil;
        if (skipSrc) SKIP("-S given");
        else {
            NSError *e = nil;
            NSString *code = [[NSString alloc] initWithBytes:kernels_metal length:kernels_metal_len encoding:NSUTF8StringEncoding];
            CFTimeInterval t0 = now_s();
            @try { srcLib = [dev newLibraryWithSource:code options:[MTLCompileOptions new] error:&e]; }
            @catch (NSException *x) { FAIL("newLibraryWithSource raised %s: %s", x.name.UTF8String, x.reason.UTF8String); }
            print_error("newLibraryWithSource", e);
            if (!srcLib) FAIL("newLibraryWithSource = nil after %.0f ms (front end / MTLCompilerService)", (now_s() - t0) * 1000);
            else {
                PASS("newLibraryWithSource: %s in %.0f ms, functions %s", object_getClassName(srcLib),
                     (now_s() - t0) * 1000, [[srcLib.functionNames componentsJoinedByString:@","] UTF8String]);
                run_affine(dev, q, srcLib, "source");
            }
        }

        STEP("compute-metallib");
        id<MTLLibrary> binLib = nil;
        if (skipLib) SKIP("-P given");
        else {
            NSError *e = nil; dispatch_data_t dd = nil; const char *from = "embedded";
            if (libPath) {
                NSData *d = [NSData dataWithContentsOfFile:@(libPath) options:0 error:&e];
                print_error("read -L file", e); e = nil;
                if (d) dd = dispatch_data_create(d.bytes, d.length, NULL, DISPATCH_DATA_DESTRUCTOR_DEFAULT);
                from = libPath;
            } else if (kernels_metallib_len)
                dd = dispatch_data_create(kernels_metallib, kernels_metallib_len, NULL, DISPATCH_DATA_DESTRUCTOR_DEFAULT);
            if (!dd) SKIP("no precompiled metallib (built without the Metal toolchain; pass -L file.metallib)");
            else {
                CFTimeInterval t0 = now_s();
                @try { binLib = [dev newLibraryWithData:dd error:&e]; }
                @catch (NSException *x) { FAIL("newLibraryWithData raised %s: %s", x.name.UTF8String, x.reason.UTF8String); }
                print_error("newLibraryWithData", e);
                if (!binLib) FAIL("newLibraryWithData(%s, %zu bytes) = nil", from, dispatch_data_get_size(dd));
                else {
                    PASS("newLibraryWithData(%s, %zu bytes): %s in %.0f ms, functions %s", from, dispatch_data_get_size(dd),
                         object_getClassName(binLib), (now_s() - t0) * 1000,
                         [[binLib.functionNames componentsJoinedByString:@","] UTF8String]);
                    run_affine(dev, q, binLib, "metallib");
                }
            }
        }

        STEP("compute-texture");
        if (srcLib || binLib) run_fill_tex(dev, q, binLib ?: srcLib, binLib ? "metallib" : "source");
        else SKIP("no library");

        STEP("event");
        id<MTLEvent> ev = [dev newEvent];
        if (!ev) FAIL("newEvent = nil (IOGPU selector 20 / kernel thunk)");
        else {
            PASS("newEvent: %s", object_getClassName(ev));
            id<MTLBuffer> b = [dev newBufferWithLength:256 options:MTLResourceStorageModeShared];
            memset(b.contents, 0, 256);
            id<MTLCommandBuffer> c1 = [q commandBuffer], c2 = [q commandBuffer];
            [c1 encodeSignalEvent:ev value:1];
            [c2 encodeWaitForEvent:ev value:1];
            id<MTLBlitCommandEncoder> be = [c2 blitCommandEncoder];
            [be fillBuffer:b range:NSMakeRange(0, 256) value:0x3C]; [be endEncoding];
            [c1 enqueue]; [c2 enqueue];
            if (submit(c1, "event signal 1") && submit(c2, "event wait 1 + fill")) {
                if (((uint8_t *)b.contents)[255] == 0x3C) PASS("GPU wait on MTLEvent released, fill ran");
                else FAIL("fill after event wait did not run");
            }
        }

        STEP("shared-event");
        id<MTLSharedEvent> se = [dev newSharedEvent];
        if (!se) FAIL("newSharedEvent = nil");
        else {
            PASS("newSharedEvent: %s", object_getClassName(se));
            se.signaledValue = 1;
            if (se.signaledValue == 1) PASS("CPU signaledValue = 1 reads back 1"); else FAIL("CPU signal: reads %llu", se.signaledValue);
            /* GPU signal from a command buffer */
            id<MTLCommandBuffer> c = [q commandBuffer];
            [c encodeSignalEvent:se value:2];
            if (submit(c, "shared event GPU signal 2")) {
                if (se.signaledValue == 2) PASS("GPU signal: signaledValue = 2"); else FAIL("GPU signal: signaledValue = %llu", se.signaledValue);
            }
            /* GPU waits for a CPU signal */
            if (!g_gpu_dead) {
                id<MTLBuffer> b = [dev newBufferWithLength:256 options:MTLResourceStorageModeShared];
                memset(b.contents, 0, 256);
                id<MTLCommandBuffer> w = [q commandBuffer];
                [w encodeWaitForEvent:se value:3];
                id<MTLBlitCommandEncoder> be = [w blitCommandEncoder];
                [be fillBuffer:b range:NSMakeRange(0, 256) value:0x77]; [be endEncoding];
                [w encodeSignalEvent:se value:4];
                dispatch_semaphore_t done = dispatch_semaphore_create(0);
                [w addCompletedHandler:^(id<MTLCommandBuffer> x) { dispatch_semaphore_signal(done); }];
                [w commit];
                usleep(100000);
                INFO("before CPU signal 3: status %ld, fill byte 0x%02x (expect not completed / 0x00)", (long)w.status,
                     ((uint8_t *)b.contents)[0]);
                if (w.status == MTLCommandBufferStatusCompleted) FAIL("GPU did not wait for value 3");
                se.signaledValue = 3;
                if (dispatch_semaphore_wait(done, dispatch_time(DISPATCH_TIME_NOW, (int64_t)(g_timeout * NSEC_PER_SEC)))) {
                    FAIL("GPU wait on CPU signal 3: timeout after %.0f s", g_timeout); g_gpu_dead = YES;
                } else {
                    print_error("commandBuffer.error", w.error);
                    if (w.status == MTLCommandBufferStatusCompleted && ((uint8_t *)b.contents)[0] == 0x77 && se.signaledValue == 4)
                        PASS("GPU waited for CPU signal 3, filled, signaled 4");
                    else FAIL("GPU wait/fill/signal: status %ld fill 0x%02x value %llu", (long)w.status,
                              ((uint8_t *)b.contents)[0], se.signaledValue);
                }
            }
            /* waitUntilSignaledValue:timeoutMS: (CPU side) */
            @try {
                if ([se respondsToSelector:@selector(waitUntilSignaledValue:timeoutMS:)]) {
                    BOOL y = [se waitUntilSignaledValue:se.signaledValue timeoutMS:1000];
                    CFTimeInterval t0 = now_s();
                    BOOL n = [se waitUntilSignaledValue:1000 timeoutMS:50];
                    double ms = (now_s() - t0) * 1000;
                    if (y && !n) PASS("waitUntilSignaledValue: reached -> YES, unreached -> NO after %.0f ms", ms);
                    else FAIL("waitUntilSignaledValue: reached %d (want 1), unreached %d (want 0)", y, n);
                } else SKIP("%s has no waitUntilSignaledValue:timeoutMS:", object_getClassName(se));
            } @catch (NSException *x) { FAIL("waitUntilSignaledValue raised %s: %s", x.name.UTF8String, x.reason.UTF8String); }
            /* listener notification */
            if (!g_gpu_dead) {
                MTLSharedEventListener *l = [[MTLSharedEventListener alloc] initWithDispatchQueue:dispatch_queue_create("mt.listener", NULL)];
                dispatch_semaphore_t got = dispatch_semaphore_create(0);
                uint64_t target = se.signaledValue + 1;
                [se notifyListener:l atValue:target block:^(id<MTLSharedEvent> e, uint64_t v) { dispatch_semaphore_signal(got); }];
                id<MTLCommandBuffer> c3 = [q commandBuffer];
                [c3 encodeSignalEvent:se value:target];
                submit(c3, "shared event GPU signal for listener");
                if (dispatch_semaphore_wait(got, dispatch_time(DISPATCH_TIME_NOW, 2 * NSEC_PER_SEC)))
                    FAIL("listener block not called for value %llu (signaledValue %llu)", target, se.signaledValue);
                else PASS("listener block called at value %llu", target);
            }
        }

        return summary(dev, shimStatus);
    }
}
