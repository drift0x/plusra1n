#!/bin/sh
# Build + sign mkbstate for arm64 iOS, like hidwatch (ldid -S<entitlements>). Links libSystem + CoreFoundation only;
# MobileKeyBag is dlopen'ed. Read-only: no keybag call that changes state.
set -eu
cd "$(dirname "$0")"
xcrun --sdk iphoneos clang -arch arm64 -miphoneos-version-min=16.0 -O2 -Wall -Wextra -framework CoreFoundation \
  -o mkbstate mkbstate.c
ldid -S${ENTS:-mkbstate-entitlements.plist} mkbstate
codesign -dvvv mkbstate 2>&1 | grep -E '^(Identifier|CDHash|Hash type)='
