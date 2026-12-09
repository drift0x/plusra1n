/* plusra1n-usb: puts the phone on USB as an Apple mobile device (usbmux) on the iOS 17 storage boots, so the Mac's
   usbmuxd / iproxy can reach dropbear. Started detached by plusra1n-earlyboot (INSTALL_PLAN.md F2/F3-noSEP).

   Why (2026-12-07, off-phone analysis, docs/research/ios17/REHOST.md "USB device mode on the storage boot"):
   on a normal iOS 17 boot the kernel does not choose a USB description by itself. configd's USBDeviceConfiguration
   plugin waits for lockdownd to set notify state "com.apple.mobile.lockdown" (lockdownd does that only after its
   launchd sockets and listeners are up), then calls IOUSBDeviceControllerCreate,
   IOUSBDeviceDescriptionCreateFromDefaultsAndController, MGCopyAnswer(UniqueDeviceID) and
   IOUSBDeviceControllerSetDescription. The kernel (IOUSBDeviceFamily) refuses that call from any task without
   com.apple.private.usbdevice.setdescription, which on the iOS 17 system only configd carries. On the storage boot
   (no SEP, no Data, RAM /var) that chain did not finish and the Mac never saw the phone. The SSH ramdisks got onto
   USB because their restored_external shim made the same call itself; this program does exactly that:
   IOUSBDeviceDescriptionCreateWithType("standardMuxOnly") + SetSerialString + IOUSBDeviceControllerSetDescription.

   IOKit's USB-device functions are private (not in the SDK's IOKit.tbd), so they are looked up with dlsym in the
   shared-cache IOKit; CoreFoundation the same way, so the build line stays the one the other boot programs use.
   Writes only to /dev/console and to /private/var/run/plusra1n-usb.log (RAM /var). Never touches storage. */
#include <dlfcn.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

typedef const void *CFTypeRef;
typedef const struct __CFAllocator *CFAllocatorRef;
typedef const struct __CFString *CFStringRef;
typedef void *USBControllerRef;
typedef void *USBDescriptionRef;
typedef int IOReturn;

#define SERIAL "plusra1n-ios17"
#define DESCRIPTION_TYPE "standardMuxOnly"
#define ATTEMPTS 10                    /* each IOUSBDeviceControllerCreate polls up to ~30 s (60 x 0.5 s, iOS 17.7.11) */
#define K_CF_STRING_ENCODING_UTF8 0x08000100u

static void say(const char *format, ...) {
    char line[512];
    va_list args;
    va_start(args, format);
    int n = vsnprintf(line, sizeof line - 1, format, args);
    va_end(args);
    if (n < 0) return;
    if ((size_t)n > sizeof line - 2) n = (int)sizeof line - 2;
    line[n++] = '\n';
    int console = open("/dev/console", O_WRONLY | O_NOCTTY);
    if (console >= 0) { write(console, line, (size_t)n); close(console); }
    int log = open("/private/var/run/plusra1n-usb.log", O_WRONLY | O_CREAT | O_APPEND | O_NOFOLLOW, 0644);
    if (log >= 0) { write(log, line, (size_t)n); close(log); }
}

/* The kernel console keeps scrolling (TriStar polling, DriverKit lines), so the outcome is repeated every 20 s for
   10 minutes: a photo of the screen at any time during that window shows it. */
static int finish(int code, const char *line) {
    for (int i = 0; i < 30; i++) {
        say("%s", line);
        sleep(20);
    }
    return code;
}

int main(void) {
    say("plusra1n-usb: start (pid %d)", (int)getpid());
    void *cf = dlopen("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation", RTLD_NOW);
    void *iokit = dlopen("/System/Library/Frameworks/IOKit.framework/Versions/A/IOKit", RTLD_NOW);
    if (!cf || !iokit) { say("plusra1n-usb: dlopen: %s", dlerror()); return finish(1, "plusra1n-usb: FAIL dlopen"); }

    CFStringRef (*create_string)(CFAllocatorRef, const char *, unsigned) = dlsym(cf, "CFStringCreateWithCString");
    void (*release)(CFTypeRef) = dlsym(cf, "CFRelease");
    IOReturn (*controller_create)(CFAllocatorRef, USBControllerRef *) = dlsym(iokit, "IOUSBDeviceControllerCreate");
    USBDescriptionRef (*description_with_type)(CFAllocatorRef, CFStringRef) =
        dlsym(iokit, "IOUSBDeviceDescriptionCreateWithType");
    void (*set_serial)(USBDescriptionRef, CFStringRef) = dlsym(iokit, "IOUSBDeviceDescriptionSetSerialString");
    IOReturn (*set_description)(USBControllerRef, USBDescriptionRef) =
        dlsym(iokit, "IOUSBDeviceControllerSetDescription");
    if (!create_string || !release || !controller_create || !description_with_type || !set_serial || !set_description) {
        return finish(1, "plusra1n-usb: FAIL a USB-device symbol is missing from IOKit/CoreFoundation");
    }

    USBControllerRef controller = NULL;
    IOReturn status = -1;
    for (int attempt = 1; attempt <= ATTEMPTS; attempt++) {
        status = controller_create(NULL, &controller);
        if (status == 0 && controller) break;
        controller = NULL;
        say("plusra1n-usb: no IOUSBDeviceController yet (0x%08x), attempt %d/%d", (unsigned)status, attempt, ATTEMPTS);
    }
    if (!controller) {
        return finish(2, "plusra1n-usb: GAVE UP: no IOUSBDeviceController (kernel side: OTG controller never registered)");
    }
    say("plusra1n-usb: IOUSBDeviceController found");

    CFStringRef type = create_string(NULL, DESCRIPTION_TYPE, K_CF_STRING_ENCODING_UTF8);
    USBDescriptionRef description = type ? description_with_type(NULL, type) : NULL;
    if (type) release(type);
    if (!description) {
        release(controller);
        return finish(3, "plusra1n-usb: FAIL no '" DESCRIPTION_TYPE "' description (USBDeviceConfiguration.plist?)");
    }
    CFStringRef serial = create_string(NULL, SERIAL, K_CF_STRING_ENCODING_UTF8);
    if (serial) { set_serial(description, serial); release(serial); }
    status = set_description(controller, description);
    release(description);
    release(controller);
    if (status != 0) {
        /* 0xe00002c1 = kIOReturnNotPrivileged: the com.apple.private.usbdevice.setdescription entitlement was refused */
        char line[128];
        snprintf(line, sizeof line, "plusra1n-usb: FAIL IOUSBDeviceControllerSetDescription 0x%08x", (unsigned)status);
        return finish(4, line);
    }
    return finish(0, "plusra1n-usb: OK description '" DESCRIPTION_TYPE "' set, serial " SERIAL
                     " (the Mac should now see an iPhone)");
}
