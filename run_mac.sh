#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if [[ ! -d ".venv" ]]; then
  echo "Virtual environment not found. Running install_mac.sh first..."
  bash ./install_mac.sh
fi

source .venv/bin/activate

PORT="${CLIPPER_PORT:-8765}"
URL="http://127.0.0.1:${PORT}"

echo "Starting AI Viral Clipper at ${URL} ..."
(
  for _ in $(seq 1 30); do
    if curl -s "${URL}/api/status" >/dev/null 2>&1; then
      open "${URL}" >/dev/null 2>&1 || true
      break
    fi
    sleep 0.5
  done
) &

exec python -m clipper.cli --serve --port "${PORT}"
