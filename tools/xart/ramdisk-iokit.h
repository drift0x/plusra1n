/*
 * ramdisk-iokit.h: the RAM-disk decision rule shared by plusra1n-ramdisk (tools/xart) and plusra1n-sep
 * (tools/ios17-boot). On the iOS 17 storage boot the phone's NVMe volumes are disk nodes too, so nothing here ever takes
 * a disk number: the RAM disk is found through IOKit.
 *
 *   - a writable IOMedia of the exact size wanted (whole disk), or any IOMedia below it (an APFS volume);
 *   - with an IOHDIXController ancestor (an hdik disk image);
 *   - and with no PCI / NVMe ancestor (the phone's storage).
 *
 * The pure part (struct candidate, refusal) builds without IOKit for the Mac unit tests
 * (-DPLUSRA1N_RAMDISK_TEST); the IOKit part only for iOS.
 */
#ifndef PLUSRA1N_RAMDISK_IOKIT_H
#define PLUSRA1N_RAMDISK_IOKIT_H

#include <string.h>

struct candidate {
    int whole, writable, has_hdix, has_forbidden;
    long long size;
    char bsd[32];
};

/* A whole-disk BSD name: "disk" followed by digits only. */
static int whole_disk_name(const char *bsd)
{
    if (strncmp(bsd, "disk", 4) != 0 || !bsd[4]) return 0;
    for (const char *p = bsd + 4; *p; p++)
        if (*p < '0' || *p > '9') return 0;
    return 1;
}

/* The decision rule for the whole RAM disk (pure, unit-tested on the Mac). */
static const char *refusal(const struct candidate *c, long long want)
{
    if (!c->whole) return "not a whole disk";
    if (!c->writable) return "not writable";
    if (c->size != want) return "size differs";
    if (!c->has_hdix) return "no IOHDIXController ancestor (not an hdik disk image)";
    if (c->has_forbidden) return "has a PCI / NVMe ancestor (the phone's storage)";
    if (!whole_disk_name(c->bsd)) return "not a whole-disk BSD name";
    return NULL;
}

/* The decision rule for an APFS volume on the RAM disk: diskMsN, writable, below the disk image, not below NVMe, and
   no larger than the RAM disk (pure, unit-tested on the Mac). */
static const char *volume_refusal(const struct candidate *c, long long ram_size)
{
    if (c->whole) return "a whole disk, not a volume";
    if (!c->writable) return "not writable";
    if (!c->has_hdix) return "no IOHDIXController ancestor (not on the hdik disk image)";
    if (c->has_forbidden) return "has a PCI / NVMe ancestor (the phone's storage)";
    if (c->size < 0 || c->size > ram_size) return "larger than the RAM disk";
    /* The slice 's' is searched after the "disk" prefix: "disk" itself has an 's' (S1 boot 2026-12-11 refused disk5s1). */
    if (strncmp(c->bsd, "disk", 4) != 0) return "not a volume BSD name (diskMsN)";
    const char *s = strchr(c->bsd + 4, 's');
    if (!s || s == c->bsd + 4 || !s[1]) return "not a volume BSD name (diskMsN)";
    for (const char *p = c->bsd + 4; p < s; p++)
        if (*p < '0' || *p > '9') return "not a volume BSD name (diskMsN)";
    for (const char *p = s + 1; *p; p++)
        if (*p < '0' || *p > '9') return "not a volume BSD name (diskMsN)";
    return NULL;
}

#ifndef PLUSRA1N_RAMDISK_TEST
#include <CoreFoundation/CoreFoundation.h>
#include <IOKit/IOKitLib.h>

static const char *FORBIDDEN[] = {"IOPCIDevice", "IONVMeController", "AppleEmbeddedNVMeController",
                                  "IONVMeBlockStorageDevice", "AppleNVMeEANS", NULL};

static long long number_property(io_object_t entry, const char *key)
{
    long long value = -1;
    CFStringRef name = CFStringCreateWithCString(NULL, key, kCFStringEncodingUTF8);
    CFTypeRef ref = IORegistryEntryCreateCFProperty(entry, name, NULL, 0);
    CFRelease(name);
    if (ref && CFGetTypeID(ref) == CFNumberGetTypeID()) CFNumberGetValue(ref, kCFNumberLongLongType, &value);
    if (ref) CFRelease(ref);
    return value;
}

static int bool_property(io_object_t entry, const char *key)
{
    int value = 0;
    CFStringRef name = CFStringCreateWithCString(NULL, key, kCFStringEncodingUTF8);
    CFTypeRef ref = IORegistryEntryCreateCFProperty(entry, name, NULL, 0);
    CFRelease(name);
    if (ref && CFGetTypeID(ref) == CFBooleanGetTypeID()) value = CFBooleanGetValue(ref);
    if (ref) CFRelease(ref);
    return value;
}

static void describe(io_object_t media, struct candidate *c)
{
    memset(c, 0, sizeof *c);
    c->whole = bool_property(media, "Whole");
    c->writable = bool_property(media, "Writable");
    c->size = number_property(media, "Size");
    CFTypeRef bsd = IORegistryEntryCreateCFProperty(media, CFSTR("BSD Name"), NULL, 0);
    if (bsd && CFGetTypeID(bsd) == CFStringGetTypeID())
        CFStringGetCString(bsd, c->bsd, sizeof c->bsd, kCFStringEncodingUTF8);
    if (bsd) CFRelease(bsd);
    /* Walk every provider up to the root (service plane). */
    io_registry_entry_t entry = media;
    IOObjectRetain(entry);
    for (int depth = 0; depth < 64; depth++) {
        io_registry_entry_t parent = MACH_PORT_NULL;
        if (IORegistryEntryGetParentEntry(entry, kIOServicePlane, &parent) != KERN_SUCCESS) break;
        IOObjectRelease(entry);
        entry = parent;
        if (IOObjectConformsTo(entry, "IOHDIXController")) c->has_hdix = 1;
        for (int i = 0; FORBIDDEN[i]; i++)
            if (IOObjectConformsTo(entry, FORBIDDEN[i])) c->has_forbidden = 1;
    }
    IOObjectRelease(entry);
}

/* Count the IOMedia below any IOHDIXController (every disk-image medium on this boot). */
static int hdix_media_count(void)
{
    io_iterator_t it = MACH_PORT_NULL;
    if (IOServiceGetMatchingServices(kIOMainPortDefault, IOServiceMatching("IOMedia"), &it) != KERN_SUCCESS) return -1;
    int count = 0;
    io_object_t media;
    while ((media = IOIteratorNext(it))) {
        struct candidate c;
        describe(media, &c);
        if (c.has_hdix) count++;
        IOObjectRelease(media);
    }
    IOObjectRelease(it);
    return count;
}

/* The one whole RAM disk that passes refusal(), or 0 with *why set. */
static io_object_t find_ram_disk(long long want, const char **why, struct candidate *out)
{
    io_iterator_t it = MACH_PORT_NULL;
    if (IOServiceGetMatchingServices(kIOMainPortDefault, IOServiceMatching("IOMedia"), &it) != KERN_SUCCESS) {
        *why = "cannot list IOMedia";
        return 0;
    }
    io_object_t found = 0, media;
    int matches = 0;
    while ((media = IOIteratorNext(it))) {
        struct candidate c;
        describe(media, &c);
        if (refusal(&c, want) == NULL) {
            matches++;
            if (found) IOObjectRelease(found);
            found = media;
            *out = c;
        } else {
            IOObjectRelease(media);
        }
    }
    IOObjectRelease(it);
    if (matches != 1) {
        if (found) IOObjectRelease(found);
        *why = matches ? "more than one RAM disk of that size" : "no RAM disk of that size";
        return 0;
    }
    return found;
}

/* The one APFS volume IOMedia on the RAM disk (passes volume_refusal and has Content Hint/Role of an APFS volume is
   not required: the only non-whole medium below the image after newfs_apfs is the one volume). 0 with *why set. */
static io_object_t find_ram_volume(long long ram_size, const char **why, struct candidate *out)
{
    io_iterator_t it = MACH_PORT_NULL;
    if (IOServiceGetMatchingServices(kIOMainPortDefault, IOServiceMatching("IOMedia"), &it) != KERN_SUCCESS) {
        *why = "cannot list IOMedia";
        return 0;
    }
    io_object_t found = 0, media;
    int matches = 0;
    while ((media = IOIteratorNext(it))) {
        struct candidate c;
        describe(media, &c);
        if (volume_refusal(&c, ram_size) == NULL) {
            matches++;
            if (found) IOObjectRelease(found);
            found = media;
            *out = c;
        } else {
            IOObjectRelease(media);
        }
    }
    IOObjectRelease(it);
    if (matches != 1) {
        if (found) IOObjectRelease(found);
        *why = matches ? "more than one volume on the RAM disk" : "no volume on the RAM disk";
        return 0;
    }
    return found;
}
#endif /* !PLUSRA1N_RAMDISK_TEST */
#endif /* PLUSRA1N_RAMDISK_IOKIT_H */
