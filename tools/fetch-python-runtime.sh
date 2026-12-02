#!/bin/sh
# Download the pinned standalone Python for both Mac architectures into <dest>/python/<arch>/ (used by make-app.sh).
# Verifies each archive against tools/python-runtime.json before unpacking. Cached under ~/Library/Caches/plusra1n.
set -eu
DEST="$1"
HERE="$(cd "$(dirname "$0")" && pwd)"
CACHE="$HOME/Library/Caches/plusra1n/python"
mkdir -p "$CACHE"
for ARCH in arm64 x86_64; do
  URL=$(plutil -extract "$ARCH.url" raw "$HERE/python-runtime.json")
  SUM=$(plutil -extract "$ARCH.sha256" raw "$HERE/python-runtime.json")
  FILE="$CACHE/$SUM.tar.gz"
  if [ ! -f "$FILE" ] || [ "$(shasum -a 256 "$FILE" | cut -d' ' -f1)" != "$SUM" ]; then
    curl -fsSL -o "$FILE.part" "$URL"
    mv "$FILE.part" "$FILE"
  fi
  [ "$(shasum -a 256 "$FILE" | cut -d' ' -f1)" = "$SUM" ] || { echo "Python runtime checksum mismatch ($ARCH)" >&2; exit 1; }
  rm -rf "$DEST/python/$ARCH" && mkdir -p "$DEST/python/$ARCH"
  tar -xzf "$FILE" -C "$DEST/python/$ARCH" --strip-components 1
done
