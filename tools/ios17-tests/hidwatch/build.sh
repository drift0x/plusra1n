#!/bin/sh
# Build + sign hidwatch for arm64 iOS (deployment 16.0), signed like colourbars (ldid -S<entitlements>).
# Links only libSystem + CoreFoundation; the IOKit HID functions are dlopen'ed.
set -eu
cd "$(dirname "$0")"
xcrun --sdk iphoneos clang -arch arm64 -miphoneos-version-min=16.0 -O2 -Wall -Wextra -Wno-unused-parameter \
  -framework CoreFoundation -o hidwatch hidwatch.c
ldid -S${ENTS:-hidwatch-entitlements.plist} hidwatch
codesign -dvvv hidwatch 2>&1 | grep -E '^(Identifier|CDHash|Hash type)='
ldid -e hidwatch | grep -q event-monitor && echo "entitlements: embedded"
otool -L hidwatch | sed 1d
