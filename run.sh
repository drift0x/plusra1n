#!/bin/sh
set -eu
PROJECT_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
export PYTHONPATH="$PROJECT_ROOT/src${PYTHONPATH:+:$PYTHONPATH}"
# Apps started from Finder get a minimal PATH; Homebrew tools (ldid, libimobiledevice) live here.
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"
# Prefer the Python bundled with the app (no Xcode/Command Line Tools needed); developers fall back to python3.
PYTHON="$PROJECT_ROOT/python/$(uname -m)/bin/python3"
[ -x "$PYTHON" ] || PYTHON=python3
exec "$PYTHON" -m plusra1n --project "$PROJECT_ROOT" "$@"
