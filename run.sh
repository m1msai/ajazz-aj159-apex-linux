#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
PORT="${1:-15900}"
URL="http://127.0.0.1:${PORT}"

if command -v curl >/dev/null && curl -fsS --max-time 1 "${URL}/api/status" >/dev/null 2>&1; then
  command -v xdg-open >/dev/null && xdg-open "$URL" >/dev/null 2>&1 || true
  exit 0
fi

(sleep 1.2 && command -v xdg-open >/dev/null && xdg-open "$URL" >/dev/null 2>&1 || true) &
exec ./run-tray.sh "$PORT"
