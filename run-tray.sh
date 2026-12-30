#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
PORT="${1:-15900}"
LOCK_FILE="/tmp/aj159-apex-tray.lock"
exec flock -n "$LOCK_FILE" python3 aj159ctl.py tray --port "$PORT"
