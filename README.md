# Local File Studio

**100% offline, self-contained local file converter, Target-MB auto-tuner compressor, and ZIP/UNZIP studio** built with **Python FastAPI** and a mobile-first **Light & Dark** web interface.

- **Zero Internet Required:** No external CDNs, fonts, or cloud APIs. Runs strictly on `127.0.0.1:8000`.
- **Zero External Office Suites:** Built-in Python engines convert `PPTX`, `DOCX`, `XLSX`, `CSV`, `MD`, `HTML`, `TXT`, and images (`JPG`, `PNG`, `WebP`, `BMP`, `TIFF`) without Microsoft Office, LibreOffice, or Ghostscript.
- **Desktop + Offline Android Mobile:** Runs natively on Windows, macOS, Linux, and directly on your Android phone via **Termux** (no Wi-Fi, no cellular internet, no Play Store).

---

## Key Features

1. **Universal Local Converter**
   - **To PDF:** `PPTX`, `DOCX`, `XLSX`, `CSV`, `MD`, `HTML`, `TXT`, `JPG`, `PNG`, `WebP`, `BMP`, `TIFF` → `PDF` (single file or multi-image ordered PDF with `Fit`, `A4`, or `Letter` sizing).
   - **From PDF:** `PDF` → `PNG` / `JPG` / `WebP` (pages or ZIP), `TXT`, `DOCX`, plus **Merge PDFs** and **Split PDF** (burst or page ranges like `1-3, 5, 7-9`).
   - **Cross-Format:** `JPG ↔ PNG ↔ WebP ↔ BMP ↔ TIFF`, `DOCX ↔ MD / HTML / TXT`, `XLSX ↔ CSV`.
2. **Smart Compression & Target-MB Auto-Tuner**
   - Enter an exact **Target MB / KB** (e.g., shrink a `50 MB` PDF down to `10 MB`) or pick **Light / Medium / High** presets.
   - **Live Pre-Compression Preview:** Shows estimated output range and feasibility (`Achievable`, `Already under target`, `Tight tradeoff`, `Floor notice`) before running.
   - **Multi-File Target Scope:** Apply Target MB to **Each file** or **Total batch (ZIP)** using proportional byte-budget allocation.
   - **3-Tier PDF Pipeline:** Lossless stream cleanup → embedded XObject image recompression (preserving crisp selectable text!) → optional page rasterization down to a `72 DPI / Q=20` readability floor.
   - **One-Pass Convert/Merge + Compress:** Shrink output PDFs right inside **Convert → PDF** and **Merge PDF**, or use **"Send to…"** to chain outputs without re-uploading.
3. **Hardened Zip / Unzip**
   - Create `.zip` archives (`Standard Deflate` or `Maximum LZMA`).
   - Inspect ZIP contents upfront and extract safely with **Zip-Slip traversal blocking** (`../`, `..\`, absolute paths, symlinks) and **zip-bomb limits**.
4. **Offline Password Lock & Unlock (`AES-256`)**
   - **PDF (`AES-256`):** Standard password encryption with configurable Print / Copy / Modify permissions.
   - **Office (`.docx`, `.pptx`, `.xlsx`):** Native Office password encryption compatible with Word, PowerPoint, and Excel.
   - **Universal Vault (`.lfsenc`):** Lock *any* file format using **Scrypt + chunked AES-256-GCM** authenticated encryption, with a live password strength meter.
5. **Top-Notch Mobile-First UI**
   - Drag-and-drop batch queue on desktop + effortless multi-file picker on mobile.
   - **Light & Dark themes**, **Zero-Upload Local Privacy** status modal, and automatic 30-minute temp cleanup.

---

## Quick Start (Desktop)

### Windows
Double-click `scripts/start.bat` or run in PowerShell:
```powershell
.\scripts\start.ps1
```

### macOS / Linux
```bash
chmod +x scripts/start.sh
./scripts/start.sh
```

The app launches locally at `http://127.0.0.1:8000`.

---

## Offline Android Mobile Setup (Termux — No Wi-Fi, No Play Store)

1. Install **Termux** (and optionally **Termux:Widget** for a one-tap home-screen icon) from F-Droid or GitHub Releases.
2. Clone or copy this repository onto your phone, then run the one-time setup (internet needed **only** during this setup step):
   ```bash
   cd "file-format-convertor"
   chmod +x scripts/termux-setup.sh
   ./scripts/termux-setup.sh
   ```
3. Launch anytime **completely offline** (airplane mode / zero Wi-Fi / zero cellular):
   ```bash
   ./scripts/termux-start.sh
   ```
   Or tap the **LocalFileStudio** widget on your Android home screen! Open `http://127.0.0.1:8000` in Chrome/Brave and tap **"Add to Home screen"** for a full-screen offline app shell.

> **Note on Standalone PowerPoint Rendering:** Because this app operates 100% independently without Microsoft Office or LibreOffice, standard slides (text, fonts, colors, tables, shapes, images) convert natively to PDF, while complex animations or native charts/SmartArt appear as clean placeholder notices.

---

## Running Tests

```bash
pytest -v
```
