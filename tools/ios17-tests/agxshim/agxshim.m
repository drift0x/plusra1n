/* libagxshim.dylib: makes AGXMetalA9 (16.7.16) run on the iOS 17.7.11 Metal / IOGPU frameworks.
 *
 * Derived from step-b/resolve/resolve.md + objcdiff.json and from the 16.7.16 Metal code itself (16 cache, subcaches
 * .01/.37/.38, see userland/shim/README.md for addresses). Provides:
 *
 *  1. C symbol _copyAndNullifyRefsInDescriptor (Metal 16 exported it, Metal 17 does not; AGXMetalA9 calls it at 6 sites:
 *     -[AGXA9FamilyDevice deserialize{Instance,Primitive}AccelerationStructure...], -[AGXA9FamilyRayTracingGPUBuilder
 *     buildAccelerationStructure:... / deserialize...]). Every site does
 *         d = copyAndNullifyRefsInDescriptor(desc); [accel setDescriptor:d]; objc_release(d);
 *     so the result is +1 (a -copy). Semantics re-derived from Metal 16 at 0x181ace718 (see copyAndNullify below).
 *  2. -getPipelineScript on MTL{Compute,Render,TileRender}PipelineDescriptorInternal and MTLMeshRenderPipelineDescriptor.
 *     16: returns `const PipelineScript *` = flatbuffers GetRoot of an "AIRP" buffer owned by the descriptor (builder at
 *     0x181aca004, returns buf + *(uint32*)buf). 17: -newPipelineScript returns a +1 dispatch_data holding the finished
 *     "AIRP" flatbuffer (checked on the macOS 27 Metal: OS_dispatch_data, root 20, identifier AIRP). The shim maps it
 *     contiguous, keeps the mapping alive on the descriptor (associated object, replaced on the next call, exactly the
 *     lifetime 16 gave), and returns the root table pointer.
 *  3. -pipelineScript / -setPipelineScript: on MTLCompileFunctionRequestData. 16: a raw `const PipelineScript *` ivar
 *     (+0x90). 17: -airScript / -setAirScript: with a dispatch_data. setPipelineScript: looks the root pointer up in the
 *     table filled by 2./3. and stores the owning dispatch_data with -setAirScript:; pipelineScript maps -airScript.
 *  4. -substreamSynchronizeDescriptor: / -substreamSynchronizeAccelerationStructures: on
 *     _MTLSWRaytracingAccelerationStructureCommandEncoder, forwarded to the 17 ...:access: forms (access from
 *     AGXSHIM_SUBSTREAM_ACCESS, default 3 = read|write; UNVERIFIED value; SW ray-tracing path only).
 *  5. -waitUntilSignaledValue:timeoutMS: (B32@0:8Q16Q24) for the LateEval event (required by the 17 MTLLateEvalEvent
 *     protocol, absent in AGXA9FamilyLateEvalEvent's 17 chain): polls -signaledValue.
 *
 * Methods are added with class_addMethod only when the class exists and the selector is NOT implemented anywhere in its
 * chain (never an override): from the constructor, from exported agxshim_install(), and (asynchronously) after any
 * later image load (see on_image). Logging: AGXSHIM_VERBOSE=1 -> stderr.
 *
 * Binding (decided, see README.md): AGXMetalA9's import of _copyAndNullifyRefsInDescriptor must be re-pointed at this
 * dylib when AGXMetalA9 is extracted from the 16 cache: add LC_LOAD_DYLIB "@loader_path/libagxshim.dylib" and set that
 * symbol's library ordinal to it (the shim then also loads in every process that loads AGXMetalA9). Fallback: ordinal
 * BIND_SPECIAL_DYLIB_FLAT_LOOKUP (-2) plus the shim already loaded (DYLD_INSERT_LIBRARIES or metaltest's weak link).
 */
#import <objc/runtime.h>
#import <objc/message.h>
#import <objc/NSObject.h>
#import <dispatch/dispatch.h>
#import <os/lock.h>
#import <mach/mach_time.h>
#import <stdarg.h>
#import <stdio.h>
#import <stdlib.h>
#import <string.h>
#import <unistd.h>

#define EXPORT __attribute__((visibility("default")))

/* ---------------------------------------------------------------- logging + status */
static int g_verbose = -1;
static char g_status[2048];
static os_unfair_lock g_status_lock = OS_UNFAIR_LOCK_INIT;

static void logf_(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
static void logf_(const char *fmt, ...) {
    if (g_verbose < 0) { const char *e = getenv("AGXSHIM_VERBOSE"); g_verbose = e && *e && *e != '0'; }
    if (!g_verbose) return;
    va_list ap; va_start(ap, fmt);
    fprintf(stderr, "agxshim: "); vfprintf(stderr, fmt, ap); fputc('\n', stderr);
    va_end(ap);
}

static void note_installed(const char *cls, const char *sel) {
    os_unfair_lock_lock(&g_status_lock);
    size_t n = strlen(g_status);
    snprintf(g_status + n, sizeof g_status - n, "%s-[%s %s]", n ? " " : "", cls, sel);
    os_unfair_lock_unlock(&g_status_lock);
    logf_("added -[%s %s]", cls, sel);
}

static unsigned long g_calls_copy, g_calls_getps, g_calls_setps, g_setps_miss, g_calls_ps, g_calls_wait, g_calls_sub;

/* ---------------------------------------------------------------- small helpers */
static BOOL responds(id o, SEL s) {
    return o && ((BOOL (*)(id, SEL, SEL))objc_msgSend)(o, @selector(respondsToSelector:), s);
}
static void send0(id o, const char *sel) {          /* setter with nil / 0 (both are x2 = 0) */
    SEL s = sel_registerName(sel);
    if (responds(o, s)) ((void (*)(id, SEL, uintptr_t))objc_msgSend)(o, s, 0);
}
static id get(id o, const char *sel) {
    SEL s = sel_registerName(sel);
    return responds(o, s) ? ((id (*)(id, SEL))objc_msgSend)(o, s) : nil;
}
static BOOL kind(id o, Class c) {                  /* 16 used [[o class] isSubclassOfClass:[C class]] */
    return o && c && ((BOOL (*)(id, SEL, Class))objc_msgSend)(object_getClass(o), @selector(isSubclassOfClass:), c);
}
static void each(id array, void (^fn)(id)) {        /* for-in over an NSArray without linking Foundation */
    if (!array) return;
    NSUInteger n = ((NSUInteger (*)(id, SEL))objc_msgSend)(array, sel_registerName("count"));
    for (NSUInteger i = 0; i < n; i++)
        fn(((id (*)(id, SEL, NSUInteger))objc_msgSend)(array, sel_registerName("objectAtIndex:"), i));
}

/* ---------------------------------------------------------------- 1. copyAndNullifyRefsInDescriptor */
/* Metal 16.7.16 0x181ace718, instruction for instruction (selectors in the order 16 sends them):
 *   c = [desc copy]
 *   if ([[c class] isSubclassOfClass:MTLPrimitiveAccelerationStructureDescriptor])
 *     for g in [c geometryDescriptors]:
 *       Triangle:        setVertexBuffer:nil, setVertexBufferOffset:0, -> index
 *       MotionTriangle:  for kf in [g vertexBuffers]: [kf setBuffer:nil]; -> index
 *       MotionBoundingBox: for kf in [g boundingBoxBuffers]: [kf setBuffer:nil]; -> prim
 *       else (BoundingBox): setBoundingBoxBuffer:nil, setBoundingBoxBufferOffset:0; -> prim
 *       index: setIndexBuffer:nil, setIndexBufferOffset:0
 *       prim:  setPrimitiveDataBuffer:nil, setPrimitiveDataBufferOffset:0
 *   else (instance): setInstanceDescriptorBuffer:nil, setInstanceDescriptorBufferOffset:0,
 *     setInstancedAccelerationStructures:nil, setMotionTransformBuffer:nil, setMotionTransformBufferOffset:0,
 *     setMotionTransformCount:0
 *   return c   (+1)
 * Differences from 16, all no-ops for the descriptor classes 16 knew: every setter is guarded by respondsToSelector:
 * (16 would raise on a 17-only class); 17's curve geometries and the indirect-instance descriptor get their buffer
 * references cleared too (controlPoint/radius/index buffers; instanceCount / motionTransformCount buffers). */
EXPORT id copyAndNullifyRefsInDescriptor(id desc) {
    __sync_fetch_and_add(&g_calls_copy, 1);
    if (!desc) return nil;
    id c = ((id (*)(id, SEL))objc_msgSend)(desc, @selector(copy));
    if (!c) return nil;
    Class prim = objc_getClass("MTLPrimitiveAccelerationStructureDescriptor");
    if (kind(c, prim)) {
        Class tri = objc_getClass("MTLAccelerationStructureTriangleGeometryDescriptor");
        Class mtri = objc_getClass("MTLAccelerationStructureMotionTriangleGeometryDescriptor");
        Class mbox = objc_getClass("MTLAccelerationStructureMotionBoundingBoxGeometryDescriptor");
        Class box = objc_getClass("MTLAccelerationStructureBoundingBoxGeometryDescriptor");
        Class curve = objc_getClass("MTLAccelerationStructureCurveGeometryDescriptor");
        Class mcurve = objc_getClass("MTLAccelerationStructureMotionCurveGeometryDescriptor");
        each(get(c, "geometryDescriptors"), ^(id g) {
            BOOL index = NO;
            if (kind(g, tri)) {
                send0(g, "setVertexBuffer:"); send0(g, "setVertexBufferOffset:"); index = YES;
            } else if (kind(g, mtri)) {
                each(get(g, "vertexBuffers"), ^(id kf) { send0(kf, "setBuffer:"); }); index = YES;
            } else if (kind(g, mbox)) {
                each(get(g, "boundingBoxBuffers"), ^(id kf) { send0(kf, "setBuffer:"); });
            } else if (kind(g, mcurve)) {                         /* 17-only class */
                each(get(g, "controlPointBuffers"), ^(id kf) { send0(kf, "setBuffer:"); });
                each(get(g, "radiusBuffers"), ^(id kf) { send0(kf, "setBuffer:"); });
                index = YES;
            } else if (kind(g, curve)) {                          /* 17-only class */
                send0(g, "setControlPointBuffer:"); send0(g, "setControlPointBufferOffset:");
                send0(g, "setRadiusBuffer:"); send0(g, "setRadiusBufferOffset:"); index = YES;
            } else if (!box || kind(g, box) || responds(g, sel_registerName("setBoundingBoxBuffer:"))) {
                send0(g, "setBoundingBoxBuffer:"); send0(g, "setBoundingBoxBufferOffset:");
            }
            if (index) { send0(g, "setIndexBuffer:"); send0(g, "setIndexBufferOffset:"); }
            send0(g, "setPrimitiveDataBuffer:"); send0(g, "setPrimitiveDataBufferOffset:");
        });
    } else {
        send0(c, "setInstanceDescriptorBuffer:"); send0(c, "setInstanceDescriptorBufferOffset:");
        send0(c, "setInstancedAccelerationStructures:");
        send0(c, "setMotionTransformBuffer:"); send0(c, "setMotionTransformBufferOffset:");
        send0(c, "setMotionTransformCount:");
        send0(c, "setInstanceCountBuffer:"); send0(c, "setInstanceCountBufferOffset:");          /* indirect, 17 */
        send0(c, "setMotionTransformCountBuffer:"); send0(c, "setMotionTransformCountBufferOffset:");
    }
    return c;
}

/* ---------------------------------------------------------------- 2./3. pipeline script bridge */
/* Holder: owns the contiguous map of one "AIRP" dispatch_data and the original object; registered in a root -> holder
 * table so a raw root pointer handed back by AGX (setPipelineScript:) finds its dispatch_data again. */
@interface AGXShimScriptHolder : NSObject {
@public
    dispatch_data_t data;   /* original, retained */
    dispatch_data_t map;    /* contiguous, retained */
    const void *root;
    size_t size;
}
@end

#define TABLE_MAX 256
static struct { const void *root; AGXShimScriptHolder *holder; } g_table[TABLE_MAX];   /* holders NOT retained */
static os_unfair_lock g_table_lock = OS_UNFAIR_LOCK_INIT;

@implementation AGXShimScriptHolder
- (void)dealloc {
    os_unfair_lock_lock(&g_table_lock);
    for (int i = 0; i < TABLE_MAX; i++) if (g_table[i].holder == self) { g_table[i].root = NULL; g_table[i].holder = nil; }
    os_unfair_lock_unlock(&g_table_lock);
    if (map) dispatch_release(map);
    if (data) dispatch_release(data);
    [super dealloc];
}
@end

static char kAssocDesc, kAssocReq;

/* dd is borrowed. Returns the root table pointer, the holder is retained by `owner` under `key`. */
static const void *bind_script(id owner, void *key, dispatch_data_t dd) {
    if (!dd) { objc_setAssociatedObject(owner, key, nil, OBJC_ASSOCIATION_RETAIN_NONATOMIC); return NULL; }
    AGXShimScriptHolder *cur = objc_getAssociatedObject(owner, key);
    if (cur && cur->data == dd) return cur->root;
    const void *buf = NULL; size_t n = 0;
    dispatch_data_t map = dispatch_data_create_map(dd, &buf, &n);
    if (!map || n < 8) { if (map) dispatch_release(map); logf_("pipeline script: %zu bytes, not a flatbuffer", n); return NULL; }
    uint32_t off = *(const uint32_t *)buf;
    if (off >= n || off % 4) { dispatch_release(map); logf_("pipeline script: bad root offset %u / %zu", off, n); return NULL; }
    if (memcmp((const char *)buf + 4, "AIRP", 4)) logf_("pipeline script: identifier %.4s, not AIRP", (const char *)buf + 4);
    AGXShimScriptHolder *h = [AGXShimScriptHolder new];
    dispatch_retain(dd);
    h->data = dd; h->map = map; h->root = (const char *)buf + off; h->size = n;
    os_unfair_lock_lock(&g_table_lock);
    int slot = -1;
    for (int i = 0; i < TABLE_MAX; i++) if (!g_table[i].holder) { slot = i; break; }
    if (slot < 0) slot = (int)(((uintptr_t)h->root >> 4) % TABLE_MAX);   /* full: overwrite (entry only, holder lives) */
    g_table[slot].root = h->root; g_table[slot].holder = h;
    os_unfair_lock_unlock(&g_table_lock);
    objc_setAssociatedObject(owner, key, h, OBJC_ASSOCIATION_RETAIN_NONATOMIC);   /* releases the previous holder */
    [h release];
    return h->root;
}

/* - (const PipelineScript *)getPipelineScript   (r^v16@0:8) */
static const void *imp_getPipelineScript(id self, SEL _cmd) {
    __sync_fetch_and_add(&g_calls_getps, 1);
    dispatch_data_t dd = ((id (*)(id, SEL))objc_msgSend)(self, sel_registerName("newPipelineScript"));   /* +1 */
    const void *root = bind_script(self, &kAssocDesc, dd);
    if (dd) dispatch_release(dd);
    return root;
}

/* - (const PipelineScript *)pipelineScript   (r^v16@0:8) */
static const void *imp_pipelineScript(id self, SEL _cmd) {
    __sync_fetch_and_add(&g_calls_ps, 1);
    dispatch_data_t dd = ((id (*)(id, SEL))objc_msgSend)(self, sel_registerName("airScript"));
    return bind_script(self, &kAssocReq, dd);
}

/* - (void)setPipelineScript:(const PipelineScript *)s   (v24@0:8r^v16) */
static void imp_setPipelineScript(id self, SEL _cmd, const void *root) {
    __sync_fetch_and_add(&g_calls_setps, 1);
    dispatch_data_t dd = NULL;
    if (root) {
        os_unfair_lock_lock(&g_table_lock);
        for (int i = 0; i < TABLE_MAX; i++)
            if (g_table[i].holder && g_table[i].root == root) { dd = g_table[i].holder->data; dispatch_retain(dd); break; }
        os_unfair_lock_unlock(&g_table_lock);
        if (!dd) {
            __sync_fetch_and_add(&g_setps_miss, 1);
            fprintf(stderr, "agxshim: setPipelineScript: %p was not handed out by getPipelineScript/pipelineScript; "
                            "airScript set to nil\n", root);
        }
    }
    ((void (*)(id, SEL, id))objc_msgSend)(self, sel_registerName("setAirScript:"), (id)dd);
    if (dd) {
        bind_script(self, &kAssocReq, dd);        /* so a later -pipelineScript returns the very same pointer */
        dispatch_release(dd);
    }
}

/* ---------------------------------------------------------------- 4. substream forwarders */
static NSUInteger g_access = 3;
static void imp_subDesc(id self, SEL _cmd, id d) {
    __sync_fetch_and_add(&g_calls_sub, 1);
    ((void (*)(id, SEL, id, NSUInteger))objc_msgSend)(self, sel_registerName("substreamSynchronizeDescriptor:access:"), d, g_access);
}
static void imp_subAS(id self, SEL _cmd, id a) {
    __sync_fetch_and_add(&g_calls_sub, 1);
    ((void (*)(id, SEL, id, NSUInteger))objc_msgSend)(self, sel_registerName("substreamSynchronizeAccelerationStructures:access:"), a, g_access);
}

/* ---------------------------------------------------------------- 5. LateEval wait */
static BOOL imp_waitUntilSignaled(id self, SEL _cmd, uint64_t value, uint64_t timeoutMS) {
    __sync_fetch_and_add(&g_calls_wait, 1);
    SEL sv = sel_registerName("signaledValue");
    if (!responds(self, sv)) return NO;
    mach_timebase_info_data_t tb; mach_timebase_info(&tb);
    uint64_t t0 = mach_absolute_time(); useconds_t nap = 50;
    for (;;) {
        if (((uint64_t (*)(id, SEL))objc_msgSend)(self, sv) >= value) return YES;
        uint64_t ms = (mach_absolute_time() - t0) * tb.numer / tb.denom / 1000000ull;
        if (timeoutMS != UINT64_MAX && ms >= timeoutMS) return NO;
        usleep(nap); if (nap < 1000) nap *= 2;
    }
}

/* ---------------------------------------------------------------- installation */
static os_unfair_lock g_install_lock = OS_UNFAIR_LOCK_INIT;

static void add_if_missing(const char *clsname, const char *selname, IMP imp, const char *types, const char *requires) {
    Class c = objc_getClass(clsname);
    if (!c) return;
    SEL s = sel_registerName(selname);
    if (class_getInstanceMethod(c, s)) return;                              /* implemented (or already added) */
    if (requires && !class_getInstanceMethod(c, sel_registerName(requires))) {
        logf_("not adding -[%s %s]: no -%s to forward to", clsname, selname, requires); return;
    }
    if (class_addMethod(c, s, imp, types)) note_installed(clsname, selname);
}

EXPORT void agxshim_install(void) {
    os_unfair_lock_lock(&g_install_lock);
    static const char *descs[] = { "MTLComputePipelineDescriptorInternal", "MTLRenderPipelineDescriptorInternal",
                                   "MTLTileRenderPipelineDescriptorInternal", "MTLMeshRenderPipelineDescriptor",
                                   "MTLMeshRenderPipelineDescriptorInternal" };
    for (unsigned i = 0; i < sizeof descs / sizeof *descs; i++)
        add_if_missing(descs[i], "getPipelineScript", (IMP)imp_getPipelineScript, "r^v16@0:8", "newPipelineScript");
    add_if_missing("MTLCompileFunctionRequestData", "pipelineScript", (IMP)imp_pipelineScript, "r^v16@0:8", "airScript");
    add_if_missing("MTLCompileFunctionRequestData", "setPipelineScript:", (IMP)imp_setPipelineScript, "v24@0:8r^v16",
                   "setAirScript:");
    add_if_missing("_MTLSWRaytracingAccelerationStructureCommandEncoder", "substreamSynchronizeDescriptor:",
                   (IMP)imp_subDesc, "v24@0:8@16", "substreamSynchronizeDescriptor:access:");
    add_if_missing("_MTLSWRaytracingAccelerationStructureCommandEncoder", "substreamSynchronizeAccelerationStructures:",
                   (IMP)imp_subAS, "v24@0:8@16", "substreamSynchronizeAccelerationStructures:access:");
    /* base first (covers every LateEval subclass), then the A9 class itself */
    add_if_missing("_IOGPUMetalMTLLateEvalEvent", "waitUntilSignaledValue:timeoutMS:", (IMP)imp_waitUntilSignaled,
                   "B32@0:8Q16Q24", "signaledValue");
    add_if_missing("AGXA9FamilyLateEvalEvent", "waitUntilSignaledValue:timeoutMS:", (IMP)imp_waitUntilSignaled,
                   "B32@0:8Q16Q24", "signaledValue");
    os_unfair_lock_unlock(&g_install_lock);
}

/* One-line status for metaltest (dlsym "agxshim_status"). */
EXPORT const char *agxshim_status(void) {
    static char out[2600];
    os_unfair_lock_lock(&g_status_lock);
    snprintf(out, sizeof out, "added=[%s] calls: copyAndNullify=%lu getPipelineScript=%lu setPipelineScript=%lu "
             "(miss %lu) pipelineScript=%lu wait=%lu substream=%lu access=%lu",
             g_status, g_calls_copy, g_calls_getps, g_calls_setps, g_setps_miss, g_calls_ps, g_calls_wait, g_calls_sub,
             (unsigned long)g_access);
    os_unfair_lock_unlock(&g_status_lock);
    return out;
}

/* objc_addLoadImageFunc callbacks run with the ObjC runtime lock held (objc_getClass there aborts with
 * os_unfair_lock_recursive_abort, seen on macOS 27), so a later image only schedules agxshim_install() on a global
 * queue. Deterministic paths: (a) AGXMetalA9 links this dylib -> our constructor runs after the whole load batch is
 * ObjC-mapped and before AGXMetalA9's initializers (checked on macOS: a dependent's classes are visible in the
 * dependency's constructor); (b) a test program calls agxshim_install() itself after MTLCreateSystemDefaultDevice. */
static volatile int g_pending, g_armed;
static void install_async(void *ctx) { (void)ctx; __sync_lock_release(&g_pending); agxshim_install(); }
static void on_image(const struct mach_header *mh) {
    (void)mh;
    if (!g_armed || __sync_lock_test_and_set(&g_pending, 1)) return;
    dispatch_async_f(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), NULL, install_async);
}

__attribute__((constructor)) static void agxshim_init(void) {
    const char *a = getenv("AGXSHIM_SUBSTREAM_ACCESS");
    if (a && *a) g_access = (NSUInteger)strtoull(a, NULL, 0);
    agxshim_install();
    if (__builtin_available(iOS 14.0, macOS 11.0, *)) objc_addLoadImageFunc(on_image);   /* immediate calls ignored */
    g_armed = 1;
    logf_("loaded; %s", agxshim_status());
}
