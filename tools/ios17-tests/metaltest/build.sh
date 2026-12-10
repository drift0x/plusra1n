#!/bin/sh
# Build + sign metaltest for arm64 iOS (deployment 16.0). Signed like plusra1n-battery (ldid -S<entitlements>):
# gpu-entitlements.plist = platform-application, container-required false, iokit-user-client-class for the GPU /
# IOSurface user clients (the battery-entitlements.plist pattern; without the class list the iOS 17 sandbox denies
# iokit-open-user-client). libagxshim.dylib is weak-linked as @loader_path/libagxshim.dylib. IOSurface.framework is
# linked for the -R render matrix (IOSurface-backed textures).
# kernels.metallib is built and embedded only when the Xcode Metal toolchain is installed
# (xcodebuild -downloadComponent MetalToolchain); otherwise the precompiled step is SKIPped unless -L is given.
set -eu
cd "$(dirname "$0")"
SHIM=../agxshim/libagxshim.dylib
[ -f "$SHIM" ] || ../agxshim/build.sh
xxd -i -n kernels_metal kernels.metal > kernels_src.h
if xcrun --sdk iphoneos metal --version >/dev/null 2>&1; then
  xcrun --sdk iphoneos metal -std=ios-metal2.4 -mios-version-min=16.0 -c kernels.metal -o kernels.air
  xcrun --sdk iphoneos metallib kernels.air -o kernels.metallib
  rm -f kernels.air
  xxd -i -n kernels_metallib kernels.metallib > kernels_lib.h
  echo "metallib: built ($(wc -c < kernels.metallib) bytes)"
else
  printf 'static const unsigned char kernels_metallib[1] = {0};\nstatic const unsigned int kernels_metallib_len = 0;\n' > kernels_lib.h
  echo "metallib: Metal toolchain not installed -> precompiled variant not embedded"
fi
xcrun --sdk iphoneos clang -arch arm64 -miphoneos-version-min=16.0 -O2 -Wall -Wno-unused-parameter -fobjc-arc \
  -framework Foundation -framework Metal -framework IOSurface -Wl,-weak_library,"$SHIM" -o metaltest metaltest.m
ldid -S${ENTS:-gpu-entitlements.plist} metaltest
codesign -dvvv metaltest 2>&1 | grep -E '^(Identifier|CDHash)='
ldid -e metaltest | grep -c iokit-user-client-class >/dev/null && echo "entitlements: embedded"
otool -L metaltest | sed 1d
