#!/bin/sh
# Build + sign acmprobe for arm64 iOS, like mkbstate (ldid -S<entitlements>). Links libSystem only; LocalAuthentication
# is dlopen'ed. Read-only: ping, get-environment-variable, and a context create that is deleted at once.
set -eu
cd "$(dirname "$0")"
xcrun --sdk iphoneos clang -arch arm64 -miphoneos-version-min=15.0 -O2 -Wall -Wextra -o acmprobe acmprobe.c
ldid -S${ENTS:-acmprobe-entitlements.plist} acmprobe
codesign -dvvv acmprobe 2>&1 | grep -E '^(Identifier|CDHash|Hash type)='
