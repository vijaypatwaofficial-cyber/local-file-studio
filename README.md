# Local File Studio

**100% offline, self-contained local file converter, Target-MB/KB auto-tuner compressor, PDF organizer, and AES-256 lock/unlock studio** built with **Python FastAPI** and a mobile-first **Light & Dark** web interface.

- **Zero Internet Required:** No external CDNs, telemetry, fonts, analytics, or cloud APIs. Runs strictly on `127.0.0.1:8000`.
- **Zero External Office Suites:** Built-in Python engines convert `PPTX`, `DOCX`, `XLSX`, `CSV`, `MD`, `HTML`, `TXT`, and images (`JPG`, `PNG`, `WebP`, `BMP`, `TIFF`) locally without Microsoft Office, LibreOffice, or Ghostscript.
- **Desktop + Offline Android Mobile:** Runs natively on Windows, macOS, Linux, and directly on Android phones via **Termux** (no Wi-Fi, no cellular internet, no Play Store).

---

## Privacy & Zero-Upload Guarantee

Anyone inspecting or running this project can verify directly in the code and automated test suite that **your files never leave your device**:

1. **Loopback-Only Binding & DNS-Rebinding / CSRF Guard:** The local server binds to `127.0.0.1:8000`, validates the `Host` header against local loopback hosts, and blocks cross-origin/cross-site state-changing requests to `/api/*` (`app/main.py`).
2. **Zero External Network Calls:** All JavaScript, CSS, icons, and bundled Unicode fonts live inside `static/` and `app/engines/`. An automated test (`tests/test_ui_assets.py`) verifies zero `http://` or `https://` URLs exist anywhere in `static/`, enforced at runtime by Content-Security-Policy (`default-src 'self'`, `script-src 'self'`, `connect-src 'self'`).
3. **Automatic Metadata & EXIF Scrubbing:** Strips GPS/camera EXIF tags from images and author/producer metadata from PDFs by default (`Strip Metadata / EXIF`).
4. **Ephemeral On-Device Temp Storage:** Uploaded and processed files reside strictly inside `workspace_tmp/` on your own disk, auto-purge after 30 minutes of inactivity, and can be wiped anytime in one click from the **100% Local · Zero Upload** inspector.
5. **No Hidden Tracking or Data Collection:** This tool exists solely for offline file conversion, compression, archiving, and encryption.

---

## Install on Windows (PowerShell — 1 Command from GitHub)

Run this in **PowerShell** (requires Git and Python 3.10+):

```powershell
irm https://raw.githubusercontent.com/vijaypatwaofficial-cyber/local-file-studio/main/install.ps1 | iex
```

Or clone manually and launch:

```powershell
git clone https://github.com/vijaypatwaofficial-cyber/local-file-studio.git
cd local-file-studio
.\scripts\start.ps1
```

`install.ps1` clones the repository to `$env:USERPROFILE\local-file-studio`, creates a local `.venv`, installs dependencies, adds a **Local File Studio** shortcut to your Desktop, and starts the offline app at `http://127.0.0.1:8000`.

---

## Install on Android Mobile (Standalone APK — Zero Setup)

1. Download **`LocalFileStudio.apk`** directly on your phone from [GitHub Releases](https://github.com/vijaypatwaofficial-cyber/local-file-studio/releases/latest/download/LocalFileStudio.apk).
2. Tap the downloaded `.apk` file to install it (allow "Install unknown apps" if prompted by Android).
3. Open **Local File Studio** — embedded Python + FastAPI runs 100% offline inside the app with zero Termux, browser, or extra setup required.

### Alternative: Install via Termux (for FFmpeg video & Poppler PDF raster support)

1. Install **Termux** (and **Termux:Widget** for a one-tap home-screen app icon) from F-Droid or GitHub Releases.
2. Copy [`install_mobile.sh`](install_mobile.sh) onto your phone (or run directly inside Termux):
   ```bash
   curl -fsSL https://raw.githubusercontent.com/vijaypatwaofficial-cyber/local-file-studio/main/install_mobile.sh -o install_mobile.sh
   bash install_mobile.sh
   ```
   *(Internet is used only during this one-time setup.)*
3. Launch anytime **completely offline** (airplane mode / zero Wi-Fi / zero cellular):
   - Tap **LocalFileStudio** in the **Termux:Widget** on your Android home screen, **or**
   - Run `~/local-file-studio/scripts/termux-start.sh` inside Termux.

---

## Key Features

1. **Universal Local Converter (Orbital Format Wheel)**
   - **To PDF:** `PPTX`, `DOCX`, `XLSX`, `CSV`, `MD`, `HTML`, `TXT`, `JPG`, `PNG`, `WebP`, `BMP`, `TIFF` → `PDF` (single file or multi-image ordered PDF with `Fit`, `A4`, or `Letter` sizing).
   - **From PDF:** `PDF` → `PNG` / `JPG` / `WebP` (pages or ZIP, selectable DPI), `TXT`, `DOCX`.
   - **Cross-Format:** `JPG ↔ PNG ↔ WebP ↔ BMP ↔ TIFF`, `DOCX ↔ MD / HTML / TXT`, `XLSX ↔ CSV`.
   - **Smart Compatibility Guard:** Automatically disables incompatible target formats on drag-and-drop and queue staging.
2. **Smart Compression & Target-MB / KB Auto-Tuner (`10 KB` – `50 MB`)**
   - Logarithmic Target Size slider + instant numeric input (`10 KB` minimum) and 1-click presets (`Signature (20 KB)`, `Photo (50 KB)`, `Resume (200 KB)`, `Form PDF (500 KB)`, `Portal (1 MB)`).
   - **3-Pass Progressive PDF Compression:** Lossless stream/metadata cleanup → embedded image DPI/quality binary search → optional aggressive page rasterization (`Compress aggressively (rasterize pages)`).
   - **Live Preview & Readability Guardrail:** Real-time size estimate and color-coded readability indicator (`Sharp text`, `Balanced`, `Low DPI — small text may blur`).
3. **100% Offline In-App Preview Modal**
   - Inspect compressed **PDFs** inline, compare **Before vs. After** images with an interactive **Squoosh-style split slider** and `Fit` / `100%` zoom, or browse **ZIP** archive contents before saving to disk.
4. **Visual PDF Page Organizer**
   - Preview page thumbnails in **Merge / Split PDF**, drag-to-reorder pages, rotate 90°, or delete unwanted pages before merging.
5. **Hardened Zip / Unzip & AES-256 Lock / Unlock**
   - Zip-Slip and zip-bomb protected `.zip` creation/extraction.
   - Native `AES-256` PDF locking, Office encryption (`.docx`, `.pptx`, `.xlsx`), and universal `.lfsenc` Vault (`Scrypt + AES-256-GCM`).
   - Global `Ctrl + V` clipboard paste support for screenshots/images.

---

## Running Tests

```bash
pytest -v
```
