/*
 * hidwatch: print the HID digitizer (touch) events iOS sees, for the iOS 17 touch bring-up (67-touch-t4f-plan.md).
 *
 * Receive-only: an IOHIDEventSystemClient of the monitor type (1), the kind thermalmonitord uses, gets a copy of the
 * events the HID event system dispatches. It never calls copyEvent (doc 56: HID copyEvent on charger sensors writes a
 * register), never sets a property and never dispatches an event. It only listens, then prints a summary.
 *
 *   hidwatch [seconds]      default 30, at most 600
 *
 * Output (stdout, line-buffered):
 *   hidwatch: start ...                       the client was created and scheduled
 *   ev t=<s> sender=<id> type=11 mask=.. range=.. touch=.. x=.. y=.. fingers=N
 *     finger i=<index> id=<identity> range=.. touch=.. x=.. y=..
 *   summary: events=<n> digitizer=<n> touching=<n> senders: <id>:<count> ...
 *
 * Links libSystem + CoreFoundation only; the IOKit HID functions are dlopen'ed so a missing symbol is reported instead
 * of being a dyld-fatal error. Run from the RAM /private/var over SSH; its cdhash is enabled in
 * profiles/targets/n66ap-21H461/storage-test-cdhashes.json so the storage-boot trust cache trusts it.
 */
#include <CoreFoundation/CoreFoundation.h>
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

typedef void *HIDClient, *HIDEvent, *HIDService;
typedef void (*EventCallback)(void *target, void *refcon, HIDService sender, HIDEvent event);

static HIDClient (*CreateWithType)(CFAllocatorRef, int, CFDictionaryRef);
static void (*SetMatching)(HIDClient, CFDictionaryRef);
static void (*RegisterEventCallback)(HIDClient, EventCallback, void *, void *);
static void (*ScheduleWithRunLoop)(HIDClient, CFRunLoopRef, CFStringRef);
static void (*UnscheduleWithRunLoop)(HIDClient, CFRunLoopRef, CFStringRef);
static uint32_t (*GetType)(HIDEvent);
static uint64_t (*GetSenderID)(HIDEvent);
static CFIndex (*GetIntegerValue)(HIDEvent, uint32_t);
static double (*GetFloatValue)(HIDEvent, uint32_t);
static CFArrayRef (*GetChildren)(HIDEvent);

enum { TYPE_DIGITIZER = 11 };
#define F(n) ((uint32_t)(TYPE_DIGITIZER << 16) | (n))      /* IOHIDEventFieldBase(kIOHIDEventTypeDigitizer) + n */
enum { FX = 0, FY = 1, FBUTTON = 3, FINDEX = 5, FIDENTITY = 6, FMASK = 7, FRANGE = 8, FTOUCH = 9 };

#define MAX_SENDERS 16
static struct { uint64_t id; unsigned long count; } senders[MAX_SENDERS];
static unsigned long n_events, n_digitizer, n_touching;
static struct timespec t0;

static double now(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (double)(t.tv_sec - t0.tv_sec) + (double)(t.tv_nsec - t0.tv_nsec) / 1e9;
}

static void count_sender(uint64_t id) {
    for (int i = 0; i < MAX_SENDERS; i++) {
        if (senders[i].count && senders[i].id == id) { senders[i].count++; return; }
        if (!senders[i].count) { senders[i].id = id; senders[i].count = 1; return; }
    }
}

static void callback(void *target, void *refcon, HIDService sender, HIDEvent event) {
    (void)target; (void)refcon; (void)sender;
    n_events++;
    if (!event || GetType(event) != TYPE_DIGITIZER) return;
    n_digitizer++;
    uint64_t id = GetSenderID(event);
    count_sender(id);
    CFIndex touch = GetIntegerValue(event, F(FTOUCH));
    if (touch) n_touching++;
    CFArrayRef children = GetChildren ? GetChildren(event) : NULL;
    CFIndex fingers = children ? CFArrayGetCount(children) : 0;
    printf("ev t=%.3f sender=%llx type=11 mask=%#lx range=%ld touch=%ld x=%.4f y=%.4f fingers=%ld\n", now(),
           (unsigned long long)id, (long)GetIntegerValue(event, F(FMASK)), (long)GetIntegerValue(event, F(FRANGE)),
           (long)touch, GetFloatValue(event, F(FX)), GetFloatValue(event, F(FY)), (long)fingers);
    for (CFIndex i = 0; i < fingers; i++) {
        HIDEvent child = (HIDEvent)CFArrayGetValueAtIndex(children, i);
        if (!child || GetType(child) != TYPE_DIGITIZER) continue;
        printf("  finger i=%ld id=%ld range=%ld touch=%ld x=%.4f y=%.4f\n", (long)GetIntegerValue(child, F(FINDEX)),
               (long)GetIntegerValue(child, F(FIDENTITY)), (long)GetIntegerValue(child, F(FRANGE)),
               (long)GetIntegerValue(child, F(FTOUCH)), GetFloatValue(child, F(FX)), GetFloatValue(child, F(FY)));
    }
}

static void *need(void *h, const char *name) {
    void *p = dlsym(h, name);
    if (!p) { printf("FAIL dlsym %s\n", name); exit(2); }
    return p;
}

int main(int argc, char **argv) {
    setvbuf(stdout, NULL, _IOLBF, 0);
    double seconds = argc > 1 ? atof(argv[1]) : 30.0;
    if (!(seconds > 0) || seconds > 600) { printf("usage: hidwatch [seconds 1-600]\n"); return 64; }
    void *h = dlopen("/System/Library/Frameworks/IOKit.framework/IOKit", RTLD_NOW);
    if (!h) { printf("FAIL dlopen IOKit: %s\n", dlerror()); return 2; }
    CreateWithType = need(h, "IOHIDEventSystemClientCreateWithType");
    SetMatching = need(h, "IOHIDEventSystemClientSetMatching");
    RegisterEventCallback = need(h, "IOHIDEventSystemClientRegisterEventCallback");
    ScheduleWithRunLoop = need(h, "IOHIDEventSystemClientScheduleWithRunLoop");
    UnscheduleWithRunLoop = need(h, "IOHIDEventSystemClientUnscheduleWithRunLoop");
    GetType = need(h, "IOHIDEventGetType");
    GetSenderID = need(h, "IOHIDEventGetSenderID");
    GetIntegerValue = need(h, "IOHIDEventGetIntegerValue");
    GetFloatValue = need(h, "IOHIDEventGetFloatValue");
    GetChildren = dlsym(h, "IOHIDEventGetChildren");          /* optional: without it only the parent event prints */

    HIDClient client = CreateWithType(kCFAllocatorDefault, 1 /* monitor */, NULL);
    if (!client) { printf("FAIL IOHIDEventSystemClientCreateWithType(monitor) returned NULL (entitlement?)\n"); return 3; }
    int page = 13;                                            /* kHIDPage_Digitizer: only digitizer services */
    CFNumberRef value = CFNumberCreate(NULL, kCFNumberIntType, &page);
    const void *keys[] = { CFSTR("PrimaryUsagePage") }, *values[] = { value };
    CFDictionaryRef match = CFDictionaryCreate(NULL, keys, values, 1, &kCFTypeDictionaryKeyCallBacks,
                                               &kCFTypeDictionaryValueCallBacks);
    SetMatching(client, match);
    RegisterEventCallback(client, callback, NULL, NULL);
    ScheduleWithRunLoop(client, CFRunLoopGetCurrent(), kCFRunLoopDefaultMode);
    clock_gettime(CLOCK_MONOTONIC, &t0);
    printf("hidwatch: start, monitor client, matching PrimaryUsagePage 13, %.0f s\n", seconds);
    CFRunLoopRunInMode(kCFRunLoopDefaultMode, seconds, false);
    UnscheduleWithRunLoop(client, CFRunLoopGetCurrent(), kCFRunLoopDefaultMode);
    printf("summary: events=%lu digitizer=%lu touching=%lu senders:", n_events, n_digitizer, n_touching);
    for (int i = 0; i < MAX_SENDERS && senders[i].count; i++)
        printf(" %llx:%lu", (unsigned long long)senders[i].id, senders[i].count);
    printf("\n");
    CFRelease(match);
    CFRelease(value);
    CFRelease(client);
    return 0;
}
