#!/bin/sh
# Build + ad-hoc sign libagxshim.dylib for arm64 iOS (deployment 16.0; runs on the 17.7.11 userland).
# Only libobjc + libSystem are linked (no Metal/Foundation link: the classes are looked up by name at runtime).
set -eu
cd "$(dirname "$0")"
xcrun --sdk iphoneos clang -arch arm64 -miphoneos-version-min=16.0 -O2 -Wall -Wextra -Wno-unused-parameter \
  -fno-objc-arc -fvisibility=hidden -dynamiclib -install_name @loader_path/libagxshim.dylib \
  -current_version 1.0 -compatibility_version 1.0 -lobjc -o libagxshim.dylib agxshim.m
ldid -S libagxshim.dylib
codesign -dvvv libagxshim.dylib 2>&1 | grep -E '^(Identifier|CDHash|Hash type|CandidateCDHash)' || true
xcrun dyld_info -exports libagxshim.dylib 2>/dev/null | grep -E 'copyAndNullify|agxshim' || nm -gU libagxshim.dylib
