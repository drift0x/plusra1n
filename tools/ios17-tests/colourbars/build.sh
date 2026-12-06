#!/bin/sh
# Build + sign colourbars for arm64 iOS (deployment 16.0), signed like metaltest (ldid -S<entitlements>).
# Links only libSystem + CoreFoundation; IOKit, IOSurface and IOMobileFramebuffer are dlopen'ed from their ramdisk paths.
set -eu
cd "$(dirname "$0")"
xcrun --sdk iphoneos clang -arch arm64 -miphoneos-version-min=16.0 -O2 -Wall -Wextra -Wno-unused-parameter \
  -framework CoreFoundation -o colourbars colourbars.c
ldid -S${ENTS:-colourbars-entitlements.plist} colourbars
codesign -dvvv colourbars 2>&1 | grep -E '^(Identifier|CDHash|Hash type)='
ldid -e colourbars | grep -q IOMobileFramebufferUserClient && echo "entitlements: embedded"
otool -L colourbars | sed 1d
