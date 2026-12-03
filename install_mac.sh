#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"

echo "=== AI Viral Clipper — macOS Apple Silicon Installer ==="

if ! command -v ffmpeg >/dev/null 2>&1 || ! command -v ffprobe >/dev/null 2>&1; then
  echo "FFmpeg/FFprobe not found. Install via Homebrew first: brew install ffmpeg"
  exit 1
fi

if ! node -e 'process.exit(Number(process.versions.node.split(".")[0]) >= 22 ? 0 : 1)' >/dev/null 2>&1; then
  echo "Node.js 22+ is needed for YouTube retrieval. Install it via Homebrew: brew install node"
fi

PY_BIN=""
for cand in /opt/homebrew/bin/python3.11 /usr/local/bin/python3.11 "$(command -v python3.11 || true)" "$(command -v python3 || true)"; do
  if [[ -n "${cand}" && -x "${cand}" ]]; then
    PY_BIN="${cand}"
    break
  fi
done

if [[ -z "${PY_BIN}" ]]; then
  echo "Python 3.11+ not found. Install via Homebrew: brew install python@3.11"
  exit 1
fi

echo "Using Python: $(${PY_BIN} --version) ($(${PY_BIN} -c 'import platform; print(platform.machine())'))"

if [[ ! -d ".venv" ]]; then
  echo "Creating virtual environment (.venv)..."
  "${PY_BIN}" -m venv .venv
fi

source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

echo ""
echo "Installation complete! Launch with: ./run_mac.sh or double-click 'Start AI Viral Clipper.command'"
