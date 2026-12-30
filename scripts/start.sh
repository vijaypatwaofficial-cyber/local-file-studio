#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

if [ ! -x ".venv/bin/python" ]; then
  echo "Creating virtual environment (.venv)..."
  python3 -m venv .venv
fi

if ! .venv/bin/python -c "import fastapi, uvicorn, pypdf, fpdf, pptx, docx, openpyxl" >/dev/null 2>&1; then
  echo "Installing dependencies from requirements.txt..."
  .venv/bin/pip install -r requirements.txt
fi

URL="http://127.0.0.1:8000"
echo "Starting Local File Studio offline at $URL ..."
(
  sleep 2
  if command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$URL" >/dev/null 2>&1 || true
  elif command -v open >/dev/null 2>&1; then
    open "$URL" >/dev/null 2>&1 || true
  fi
) &

exec .venv/bin/python -m app.main --host 127.0.0.1 --port 8000
