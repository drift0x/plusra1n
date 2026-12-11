/* mkbstate: read-only lock-state probe for the iOS 17 storage boot (77-sep-storage-plan.md). Asks MobileKeyBag the
   questions SpringBoard asks (device lock state, unlocked since boot, the lock-state info dictionary, device
   configurations) and prints the answers. It never unlocks, creates, changes or saves a keybag: only the four Get/query
   calls below. MobileKeyBag is dlopen'ed so a missing symbol is reported, not a launch failure.
   Lock state values (MobileKeyBag): 0 unlocked, 1 locked, 2 locking, 3 no passcode (disabled). */
#include <CoreFoundation/CoreFoundation.h>
#include <dlfcn.h>
#include <stdio.h>

#define MKB "/System/Library/PrivateFrameworks/MobileKeyBag.framework/MobileKeyBag"

static void show(const char *label, CFTypeRef value)
{
    if (!value) { printf("%s: (null)\n", label); return; }
    CFStringRef text = CFCopyDescription(value);
    char buf[4096] = {0};
    if (text) CFStringGetCString(text, buf, sizeof buf, kCFStringEncodingUTF8);
    printf("%s: %s\n", label, buf);
    if (text) CFRelease(text);
}

int main(void)
{
    void *mkb = dlopen(MKB, RTLD_NOW);
    if (!mkb) { printf("MKB_DLOPEN_FAILED %s\n", dlerror()); return 2; }
    int (*lock_state)(CFDictionaryRef) = (int (*)(CFDictionaryRef))dlsym(mkb, "MKBGetDeviceLockState");
    int (*since_boot)(void) = (int (*)(void))dlsym(mkb, "MKBDeviceUnlockedSinceBoot");
    CFDictionaryRef (*info)(CFDictionaryRef) = (CFDictionaryRef (*)(CFDictionaryRef))dlsym(mkb, "MKBGetDeviceLockStateInfo");
    CFDictionaryRef (*configs)(CFDictionaryRef) = (CFDictionaryRef (*)(CFDictionaryRef))dlsym(mkb, "MKBGetDeviceConfigurations");
    if (lock_state) printf("MKBGetDeviceLockState=%d\n", lock_state(NULL)); else printf("MKBGetDeviceLockState=missing\n");
    if (since_boot) printf("MKBDeviceUnlockedSinceBoot=%d\n", since_boot()); else printf("MKBDeviceUnlockedSinceBoot=missing\n");
    if (info) { CFDictionaryRef d = info(NULL); show("MKBGetDeviceLockStateInfo", d); if (d) CFRelease(d); }
    if (configs) { CFDictionaryRef d = configs(NULL); show("MKBGetDeviceConfigurations", d); if (d) CFRelease(d); }
    printf("MKBSTATE_END\n");
    return 0;
}
