#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

echo "Installing Termux prebuilt packages (Python, Pillow, lxml, Poppler, Cryptography)..."
pkg update -y
pkg install -y python python-pillow python-lxml poppler python-cryptography termux-api
pkg install -y python-pydantic || pkg install -y rust binutils || true

echo "Creating Termux virtual environment (--system-site-packages)..."
python -m venv --system-site-packages .venv

echo "Installing Local File Studio Python dependencies..."
.venv/bin/pip install --upgrade pip
.venv/bin/pip install \
  "fastapi>=0.115.0" \
  "uvicorn>=0.30.0" \
  "python-multipart>=0.0.12" \
  "pypdf>=5.0.0" \
  "fpdf2>=2.8.0" \
  "fonttools>=4.54.0" \
  "python-pptx>=1.0.0" \
  "python-docx>=1.1.0" \
  "openpyxl>=3.1.5" \
  "markdown>=3.7" \
  "beautifulsoup4>=4.12.3" \
  "msoffcrypto-tool>=5.4.0"

# Optional Termux:Widget home-screen shortcut
if [ -d "$HOME/.shortcuts" ] || mkdir -p "$HOME/.shortcuts"; then
  SHORTCUT="$HOME/.shortcuts/LocalFileStudio.sh"
  cat > "$SHORTCUT" <<EOF
#!/data/data/com.termux/files/usr/bin/bash
exec "$REPO_ROOT/scripts/termux-start.sh"
EOF
  chmod +x "$SHORTCUT"
  echo "Created Termux:Widget shortcut at $SHORTCUT"
fi

chmod +x "$REPO_ROOT/scripts/termux-start.sh"
echo ""
echo "Setup complete! From now on, Local File Studio works 100% offline with zero internet or Wi-Fi."
echo "Run: ./scripts/termux-start.sh (or tap LocalFileStudio in Termux:Widget)"
