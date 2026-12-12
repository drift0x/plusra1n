#!/bin/sh
# Build + sign fdrbind for arm64 iOS (ldid -S<entitlements>), like acmprobe. One read-only bindfs mount; writes nothing.
set -eu
cd "$(dirname "$0")"
xcrun --sdk iphoneos clang -arch arm64 -miphoneos-version-min=15.0 -O2 -Wall -Wextra -o fdrbind fdrbind.c
ldid -S${ENTS:-fdrbind-entitlements.plist} fdrbind
codesign -dvvv fdrbind 2>&1 | grep -E '^(Identifier|CDHash|Hash type)='
