#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

REPO_URL="https://github.com/vijaypatwaofficial-cyber/local-file-studio.git"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "=== Local File Studio - Offline Android (Termux) Installer ==="

if [ -f "$SCRIPT_DIR/scripts/termux-setup.sh" ] && [ -f "$SCRIPT_DIR/app/main.py" ]; then
  APP_DIR="$SCRIPT_DIR"
else
  APP_DIR="$HOME/local-file-studio"
  if ! command -v git >/dev/null 2>&1; then
    pkg update -y && pkg install -y git
  fi
  if [ -d "$APP_DIR/.git" ]; then
    echo "Updating existing Local File Studio in $APP_DIR ..."
    git -C "$APP_DIR" pull --ff-only origin main
  else
    echo "Cloning Local File Studio to $APP_DIR ..."
    git clone "$REPO_URL" "$APP_DIR"
  fi
fi

cd "$APP_DIR"
chmod +x scripts/termux-setup.sh scripts/termux-start.sh
./scripts/termux-setup.sh

echo ""
echo "=============================================================="
echo " Mobile install complete! Zero internet needed from now on."
echo " To launch offline anytime:"
echo "   1. Run: $APP_DIR/scripts/termux-start.sh"
echo "   2. Or tap 'LocalFileStudio' in the Termux:Widget home widget."
echo "=============================================================="
