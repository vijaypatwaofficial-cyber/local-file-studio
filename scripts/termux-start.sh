#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

if [ ! -x ".venv/bin/python" ]; then
  echo "Virtual environment missing. Run ./scripts/termux-setup.sh first (one-time setup)."
  exit 1
fi

URL="http://127.0.0.1:8000"
echo "Starting Local File Studio offline on Android ($URL)..."

(
  sleep 2
  if command -v termux-open-url >/dev/null 2>&1; then
    termux-open-url "$URL" || true
  fi
) &

exec .venv/bin/python -m app.main --host 127.0.0.1 --port 8000
