/* plusra1n-battery: one-shot battery gauge sample for the iOS 17 charging test (REHOST.md "P5"). Gauge reads only.
 * Gauge: AppleHDQGasGaugeControlUserClient selector 8 (extHDQRead16, 1 scalar in = command, 1 scalar out),
 *   k17 dispatch table 0xfffffff006f839a8 (24-byte entries, 20 selectors). Each call = lockForClient (HDQm(1) on SN2400)
 *   + 3 HDQ 8-bit reads (hi, lo, hi) + unlockForClient (HDQm(0)). Only read commands 0x00..0x7e are allowed.
 * Entitlements (k17 check): com.apple.gasgauge.user-access-device (0x6a43b64), plus platform-application and
 * container-required false (tools/battery/battery-entitlements.plist). The HID sensor read of the study sketch is left out:
 * it starts SN2400 ADC conversions and has never run under iOS 17. */
#include <stdio.h>
#include <stdint.h>
#include <string.h>
#include <mach/mach.h>
#include <CoreFoundation/CoreFoundation.h>

typedef mach_port_t io_object_t; typedef io_object_t io_service_t, io_iterator_t, io_connect_t;
extern const mach_port_t kIOMainPortDefault;
CFMutableDictionaryRef IOServiceMatching(const char *);
io_service_t IOServiceGetMatchingService(mach_port_t, CFDictionaryRef);
kern_return_t IOServiceGetMatchingServices(mach_port_t, CFDictionaryRef, io_iterator_t *);
io_object_t IOIteratorNext(io_iterator_t);
kern_return_t IOObjectRelease(io_object_t);
kern_return_t IOServiceOpen(io_service_t, task_port_t, uint32_t, io_connect_t *);
kern_return_t IOServiceClose(io_connect_t);
kern_return_t IOConnectCallScalarMethod(io_connect_t, uint32_t, const uint64_t *, uint32_t, uint64_t *, uint32_t *);
kern_return_t IOConnectCallMethod(io_connect_t, uint32_t, const uint64_t *, uint32_t, const void *, size_t,
                                  uint64_t *, uint32_t *, void *, size_t *);
CFTypeRef IORegistryEntryCreateCFProperty(io_object_t, CFStringRef, CFAllocatorRef, uint32_t);

static const struct { uint8_t cmd; const char *name; } kGauge[] = {   /* bq27xxx standard commands, read only */
    {0x06, "temp_0.1K"}, {0x08, "volt_mV"}, {0x14, "avgcur_mA"}, {0x2c, "soc_pct"}, {0x0a, "flags"},
};

static void gauge(void) {
    io_service_t s = IOServiceGetMatchingService(kIOMainPortDefault, IOServiceMatching("AppleHDQGasGaugeControl"));
    io_connect_t c = 0;
    if (!s || IOServiceOpen(s, mach_task_self(), 0, &c) != KERN_SUCCESS) { printf("gauge=open-failed "); goto out; }
    for (unsigned i = 0; i < sizeof kGauge / sizeof *kGauge; i++) {
        uint64_t in = kGauge[i].cmd, v = 0; uint32_t n = 1;
        if (in > 0x7e) continue;                                     /* never send a command byte with bit 7 (write) */
        kern_return_t kr = IOConnectCallScalarMethod(c, 8 /* extHDQRead16 only */, &in, 1, &v, &n);
        if (kr) printf("%s=err:%#x ", kGauge[i].name, kr); else printf("%s=%u ", kGauge[i].name, (unsigned)(v & 0xffff));
    }
    IOServiceClose(c);
out:
    if (s) IOObjectRelease(s);
}

int main(void) {
    gauge();
    putchar('\n');
    return 0;
}
