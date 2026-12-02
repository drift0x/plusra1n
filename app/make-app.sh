#!/bin/sh
# Build Plusra1n.app from the Swift package. Run on macOS 14+ with Xcode or the Swift toolchain.
set -eu
cd "$(dirname "$0")"
# Universal (Apple Silicon + Intel) app binary.
swift build -c release --arch arm64 --arch x86_64
BIN="$(swift build -c release --arch arm64 --arch x86_64 --show-bin-path)/Plusra1n"
APP="build/Plusra1n.app"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN" "$APP/Contents/MacOS/Plusra1n"
cp Resources/AppIcon.icns "$APP/Contents/Resources/AppIcon.icns"   # drawn by tools/make-icon.swift
if [ -x "../run.sh" ] && [ -d "../src/plusra1n" ]; then
  # Bundle a pinned standalone Python so users need no Xcode/Command Line Tools (run.sh prefers it).
  STAGE="$(mktemp -d)"
  ../tools/fetch-python-runtime.sh "$STAGE"
  COPYFILE_DISABLE=1 tar -czf "$APP/Contents/Resources/engine.tar.gz" -C .. run.sh pyproject.toml LICENSE THIRD_PARTY.md src profiles resources tools Darwin inputs \
    -C "$STAGE" python
  rm -rf "$STAGE"
  shasum -a 256 "$APP/Contents/Resources/engine.tar.gz" | awk '{print $1}' > "$APP/Contents/Resources/engine.tar.gz.sha256"
fi
# App version: PLUSRA1N_VERSION, else the CI tag (GITHUB_REF_NAME), else the newest v* tag, else 0.0.0.
# The in-app updater compares this with release tags, so it must match the tag being released.
# In GitHub Actions a tag build sets GITHUB_REF_NAME (e.g. v0.1.1); checkouts there have no tags to describe.
case "${GITHUB_REF_NAME:-}" in v*) TAG_VERSION="${GITHUB_REF_NAME#v}" ;; *) TAG_VERSION="" ;; esac
VERSION="${PLUSRA1N_VERSION:-${TAG_VERSION:-$(git -C .. describe --tags --abbrev=0 --match 'v*' 2>/dev/null | sed 's/^v//')}}"
VERSION="${VERSION:-0.0.0}"
# UTC build time: the in-app updater compares it with the release DMG's upload time to spot a rebuilt same-version DMG.
BUILD_DATE="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Plusra1n</string>
  <key>CFBundleDisplayName</key><string>Plusra1n</string>
  <key>CFBundleIdentifier</key><string>com.plusra1n.app</string>
  <key>CFBundleExecutable</key><string>Plusra1n</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>Plusra1nBuildDate</key><string>$BUILD_DATE</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>NSHighResolutionCapable</key><true/>
</dict></plist>
PLIST
codesign --force --deep --sign - "$APP"
echo "Built $APP"
