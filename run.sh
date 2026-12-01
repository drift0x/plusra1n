#!/bin/sh
set -eu
PROJECT_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
export PYTHONPATH="$PROJECT_ROOT/src${PYTHONPATH:+:$PYTHONPATH}"
# Apps started from Finder get a minimal PATH; Homebrew tools (ldid, libimobiledevice) live here.
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"
exec python3 -m plusra1n --project "$PROJECT_ROOT" "$@"
