# Local File Studio — Design Specification

**Date:** 2026-12-30  
**Status:** Finalized for Implementation (Autonomous Build — Top-Notch UI & Offline Engine)  
**Target Environments:** Windows / Linux / macOS Desktop & Android Mobile via Termux (`127.0.0.1`, 100% offline)

---

## 1. Intent & Why

Users frequently need to convert documents/images to PDF, convert between everyday document formats, zip/unzip archives, and compress files—especially hitting strict upload/sharing limits such as shrinking a `50 MB` PDF down to `10 MB`. Most existing tools either upload private files to remote cloud servers, lock target-size compression behind subscriptions, or fail without internet access.

**Local File Studio** solves this with a single **100% self-contained, privacy-first local application** powered by **Python FastAPI** and a **zero-build mobile-friendly web UI** (Dark & Light mode). It runs completely offline—with zero internet requests, zero cloud uploads, zero external Office/LibreOffice dependencies, and zero Play Store involvement—and can be published cleanly as a standalone Git repository.

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals
- **All-in-One Local Toolkit:** Convert images & documents to PDF, convert between document/image formats, merge/split PDFs, zip/unzip archives, and compress files.
- **Target-MB Auto-Tuner with Live Preview:** Allow users to choose either quality presets (`Light`, `Medium`, `High`) or an exact target size in MB/KB (e.g., `50 MB → 10 MB`), preview estimated achievable sizes beforehand, and automatically tune compression parameters to land just under the target.
- **100% Self-Contained Engine:** Perform all conversions and compressions natively using bundled Python libraries—requiring **no Microsoft Office, no LibreOffice, and no Ghostscript**.
- **Desktop + Offline Mobile (No Wi-Fi / No Internet / No Play Store):** Run identically on a local PC and directly on an Android phone inside **Termux** at `http://127.0.0.1:8000` (with one-tap home-screen launcher support).
- **Smooth, Modern UX:** Drag-and-drop batch queue (plus tap-to-pick on mobile), Light & Dark themes, live per-file progress and savings metrics, one-click "Download All as ZIP", and a visible **Zero-Upload Local Privacy** badge.

### Non-Goals (V1)
- Play Store APK distribution or iOS on-device Python execution (V1 mobile targets Android + Termux).
- Cloud storage integrations, user authentication, or remote multi-tenant hosting.
- Audio/video transcoding or OCR text recognition from scanned images.
- Pixel-identical reproduction of PowerPoint animations, SmartArt, or proprietary Office macros.

### Anti-Goals (Failure Conditions)
- Making any outbound network call at runtime (no external font, icon, CSS, or JS CDNs).
- Silently failing or turning a readable document into an unreadable blur without warning when a target MB is physically below the content floor.
- Relying on external desktop suites (Microsoft Office, LibreOffice) to do core conversions.
- Leaving unbounded temporary files on limited mobile storage after batch runs.

---

## 3. Approaches Considered

| Approach | Summary | Trade-offs | Decision |
|---|---|---|---|
| **1. Hybrid Offline PWA + PC FastAPI** | Browser PWA handles images/ZIPs offline; connects to PC over local Wi-Fi for Office/heavy PDFs. | Maintains two compression/conversion implementations (JS + Python); mobile loses Office conversion away from PC. | Rejected |
| **2. Self-Contained Python FastAPI on PC & Termux (Selected)** | Single Python FastAPI backend + zero-build mobile-first UI runs locally on PC and directly inside Termux on Android (`127.0.0.1`). | Requires initial one-time Termux setup on Android; pure-Python PPTX/DOCX rendering simplifies complex animations/SmartArt. **Wins:** 100% offline everywhere (no Wi-Fi, no internet, no Play Store), single codebase, clean Git repo. | **Selected** |
| **3. PC-Only FastAPI + Wi-Fi/Hotspot** | Backend runs only on PC; phone accesses via local Wi-Fi. | Simplest deployment, but completely unusable on phone away from PC. | Rejected |

---

## 4. Constraints

1. **Zero Internet at Runtime:** Every HTML, CSS, JS, icon, and engine dependency runs from local disk. No external CDNs; `Content-Security-Policy` restricts scripts/styles/connections to `'self'`.
2. **Self-Contained Converters:** No Microsoft Office, LibreOffice, or Ghostscript calls.
3. **Cross-Environment Python Compatibility:** Must run cleanly on modern desktop Python (3.11–3.15) **and** Termux Python on Android ARM64 without brittle build chains.
   - *(Settled call)* Desktop uses `.venv` with `fastapi`, `uvicorn`, `python-multipart`, `Pillow`, `pypdf`, `fpdf2`, `fonttools`, `python-pptx`, `python-docx`, `openpyxl`, `markdown`, `beautifulsoup4`, and `pypdfium2`. Termux ARM64 (`scripts/termux-setup.sh`) uses Termux prebuilt `pkg` packages (`python`, `python-pillow`, `python-lxml`, `python-pydantic` / `rust` fallback if needed, `poppler`) exposed into `.venv --system-site-packages` so C/Rust extensions install smoothly on Android Bionic libc.
   - For PDF page rasterization (`PDF → Images` and strict rasterized PDF compression): use an adaptive rasterizer adapter (`pypdfium2` on PC; `pypdfium2` or Termux `poppler` (`pdftoppm`) on ARM64) so pure-Python PDF operations (`merge`, `split`, `text extract`, `embedded image compression`) always work cleanly everywhere.
4. **Offline Fonts & Multilingual Script Support:** *(Settled call)* Bundle a compact Unicode TTF font (e.g., `DejaVuSans.ttf` / `DejaVuSans-Bold.ttf` or `LiberationSans`) locally in `app/assets/fonts/` for guaranteed offline Latin + extended symbols (`•`, `—`, `₹`, `€`), **and** auto-discover local OS fonts offline (`C:\Windows\Fonts` on Windows, `/system/fonts` on Android, `/usr/share/fonts` on Linux) when rendering non-Latin scripts (Hindi/Indic, Arabic, CJK) without bloating the Git repo.
5. **Localhost Binding by Default:** Binds to `127.0.0.1:8000` by default for privacy and security.

---

## 5. V1 Capabilities & Conversion Matrix

### A. Convert to PDF
- **Images → PDF:** `JPG`, `JPEG`, `PNG`, `WebP`, `BMP`, `TIFF` → `PDF`. Supports single-file conversion or combining a multi-image batch into one ordered PDF (`Fit to Image`, `A4`, or `Letter` page sizing; auto-rotates via EXIF orientation; flattens alpha cleanly).
- **PowerPoint → PDF:** `PPTX` → `PDF` via built-in `python-pptx` + `fpdf2` + `Pillow` renderer. *(Settled call)* Handles direct slide elements—slide dimensions/aspect ratio, slide & master background solid fills, positioned text boxes (font sizing, bold/italic, color, alignment), tables, basic geometric shapes, and embedded images. Complex SmartArt, animated builds, and native vector charts render cleanly as simplified elements or explicit placeholder notices rather than re-implementing PowerPoint's full chart/SmartArt engine.
- **Word & Text → PDF:** `DOCX`, `TXT`, `MD` (Markdown), `HTML` → `PDF` with headings, paragraphs, bold/italic styling, lists, tables, and embedded images (`python-docx`, `markdown`, `beautifulsoup4`, `fpdf2` using bundled Unicode TTF + offline OS font fallback). Multi-column CSS layouts simplify cleanly to linear readable document flow.
- **Spreadsheets → PDF:** `XLSX`, `CSV` → `PDF` rendered as paginated tables with column auto-sizing and header styling (`openpyxl`, `csv`, `fpdf2`).

### B. Convert from PDF & PDF Tools
- **PDF → Images:** `PDF` → `PNG`, `JPG`, or `WebP` (outputs single image for 1-page PDFs, or a `.zip` of numbered page images for multi-page PDFs).
- **PDF → Text / Word:** `PDF` → `TXT` (text extraction via `pypdf`) and `PDF` → `DOCX` (extracted paragraphs and embedded images packed into `.docx`).
- **Merge & Split PDF:**
  - **Merge:** Combine multiple uploaded PDFs in user-chosen order.
  - **Split:** Split by page range expression (e.g., `1-3, 5, 8-10`) or burst into single-page PDFs (delivered as a `.zip`).

### C. Image ↔ Image & Document ↔ Document
- **Images:** `JPG` ↔ `PNG` ↔ `WebP` ↔ `BMP` ↔ `TIFF` (RGBA → RGB white matte flattening when converting to formats without alpha like JPG).
- **Documents:**
  - `DOCX` ↔ `TXT` / `MD` / `HTML`
  - `MD` ↔ `HTML` / `TXT`
  - `XLSX` ↔ `CSV` (for multi-sheet `.xlsx` → `.csv`, produces a `.zip` containing one `.csv` per sheet; single-sheet produces `.csv` directly).

### D. Archives (Zip & Unzip)
- **Zip:** Pack one or more queued files (preserving relative folder paths when provided) into a `.zip` archive with selectable compression (`Standard Deflate` default for universal OS/mobile compatibility, or `Maximum LZMA`).
- **Unzip:** Inspect `.zip` entries upfront (file list, paths, uncompressed sizes) and extract safely for individual file download or clean re-bundle download. Includes strict **Zip-Slip path traversal blocking** and **zip-bomb expansion ratio/byte caps**.

---

## 6. Smart Compression & Target-MB Auto-Tuner

### Modes
1. **Quality Presets:**
   - **Light:** Minimal visual loss (`~88` JPEG quality, full resolution).
   - **Medium:** Balanced everyday sharing (`~72` JPEG quality, gentle large-dimension cap e.g. `2200px` max edge for oversized photos/PDF images).
   - **High:** Maximum space savings (`~50` JPEG quality, tighter resolution/DPI cap).
2. **Target MB (Exact Size Control):**
   - User enters an exact size in `MB` or `KB` (or taps quick chips: `1 MB`, `2 MB`, `5 MB`, `10 MB`).
   - *(Settled call)* **Multi-File Target Scope Toggle:** Users can toggle between **`Each file`** (default — every output file individually `<= Target MB`) and **`Total batch`** (combined sum of all outputs / batch ZIP `<= Target MB`, where the backend distributes the byte budget proportionally by each item's original size and compressibility floor, accounting for ZIP container overhead).

### Cross-Mode Chaining & One-Pass Pipelines *(Settled call)*
- **Convert → PDF** and **Merge PDF** include an optional **"Also Compress / Target MB"** control panel right inside the tab so users can convert (e.g., `45 MB PPTX → 10 MB PDF` or `15 raw photos → 5 MB PDF`) in a single job without re-uploading.
- Every completed output card in the queue also provides a one-click **"Send to next tool"** action (e.g., `Compress`, `Convert`, or `Zip` an already-processed output server-side by `file_id`, zero re-upload).

### Pre-Compression Preview (`/api/estimate`)
When files are staged or Target MB / scope changes, the backend performs a fast inspection + sampling pass and returns:
- `original_bytes`
- `estimated_min_bytes` (realistic readable minimum) and `estimated_recommended_bytes`
- `feasibility`:
  - `already_under_target`: File is already `<= Target MB`; left untouched with zero quality loss (not treated as an error).
  - `achievable`: Target fits comfortably with good quality.
  - `tight_quality_tradeoff`: Target is reachable by downscaling images or rasterizing PDF pages.
  - `below_floor`: Target cannot be met cleanly (e.g., text-only PDF or incompressible archive) — displays clear explanation and expected floor size. Jobs are **never blocked** on `below_floor`; instead, they produce the best readable result with an explicit warning badge.

### Auto-Tuner Execution Strategy
- **Images (`JPG`, `WebP`, `PNG`, `BMP`, `TIFF`):**
  - If already `<= target_bytes`, returns original untouched (unless user explicitly forces format/preset compression).
  - Runs up to 8 fast binary-search passes across JPEG/WebP quality (`95 → 20`), then progressive pixel scaling (`90% → 30%`) paired with quality tuning until `output_bytes <= target_bytes` (aiming for `90%–100%` of target to maximize quality).
  - For lossless `PNG` targets where palette quantization (`P` mode / `256` colors) still exceeds Target MB, warns in preview and offers automatic `PNG → WebP/JPG` conversion toggle or best achievable PNG.
- **PDFs (Multi-Tier Pipeline):**
  - If already `<= target_bytes`, returns original untouched.
  - **Tier 1 — Lossless Structure Cleanup:** Compress content streams and strip unused objects/metadata (`pypdf`). If already `<= target_bytes`, finish immediately with zero quality loss.
  - **Tier 2 — Embedded Image Recompression (Preserves Crisp Vector Text):** Re-encodes embedded PDF `/Image` objects via `Pillow` using binary search over quality & scale proportionally across pages.
  - **Tier 3 — Strict Rasterization Fallback (User-Controlled Toggle):** UI exposes *"Preserve crisp text (recommended)"* (default ON) vs *"Strictly hit Target MB (rasterize pages if needed)"*. When strict mode is enabled and Tier 2 still exceeds target (common on heavy vector/font PDFs), renders pages and binary-searches DPI (`200 → 72`) + JPEG quality (`90 → 20`) to hit Target MB reliably.
- **Office Files (`PPTX`, `DOCX`) & General Files:**
  - Optimizes embedded media (`ppt/media/*`, `word/media/*`) inside the OOXML container with `Pillow` while keeping `.pptx`/`.docx` valid and editable.
  - For non-media formats (plain `TXT`, `CSV`, already-compressed `.zip`), reports honest floor and applies max archive deflation if requested.
- **Readability Guardrail:** *(Settled call)* Auto-tuner stops at the readability floor (`DPI >= 72`, `quality >= 20`) by default even in strict rasterize mode, returning the smallest readable file (`best_achievable`) with an explicit warning badge when a 200+ page file physically exceeds Target MB (never silently corrupting output into illegible thumbnails).

---

## 7. Frontend UX & Architecture

### Visual & Ergonomic Design
- **Mobile-First Responsive Layout:** Clean single-page app (`static/index.html`, `static/styles.css`, `static/app.js`) that adapts effortlessly from `360px` phone screens (thumb-friendly bottom action bar, large tap targets) to wide desktop displays.
- **Light & Dark Mode:** Crisp design tokens (`--bg`, `--surface`, `--text`, `--accent`, `--border`) toggled via header button, persisted in `localStorage`, defaulting to `prefers-color-scheme`.
- **Zero-Upload Local Privacy Badge:** Persistent header badge (`100% Local · Offline Engine`) backed by `/api/health` verification; clicking shows local storage/cleanup status and confirms zero outbound network usage.
- **Unified Drag-and-Drop Batch Queue:**
  - Desktop drag-and-drop zone + mobile multi-file picker (`<input type="file" multiple>`).
  - Mode tabs: **Convert**, **Compress / Target MB**, **Zip / Unzip**, **Merge / Split PDF**.
  - Each queued item shows: file icon, original size, target format/preset, **live estimated output size & feasibility pill**, progress state, final compressed size & `% saved`, and individual download—plus batch **Download All (.zip)** when multiple outputs succeed.

### Backend Architecture & API
- **`app/main.py`:** FastAPI application mounting static assets, configuring strict local headers, and running background TTL cleanup.
- **`app/services/jobs.py`:** Async-safe job store (`ThreadPoolExecutor` so CPU-bound Pillow/PDF/Office operations never block the event loop), storing staged uploads and outputs under a local `workspace_tmp/<job_id>/` folder. Auto-purges jobs after 30 minutes of inactivity and provides instant `DELETE /api/jobs/{job_id}` + manual **"Clear Temp Files"** UI action.
- **`app/engines/`:**
  - `images.py` — format conversion, EXIF fix, alpha matte, binary-search Target-MB tuner
  - `pdf_engine.py` — PDF merge/split/text/docx export, 3-tier PDF compressor, adaptive page rasterizer (`pypdfium2` / `poppler` fallback)
  - `office_docs.py` — pure-Python `PPTX/DOCX/XLSX/CSV/MD/HTML/TXT → PDF`, cross-doc conversions, and OOXML embedded media compression
  - `archives.py` — safe ZIP inspection, Zip-Slip & zip-bomb hardened extraction, archive creation
  - `estimator.py` — fast pre-compression sampling and feasibility classifier
- **API Endpoints:**
  - `GET /api/health` — engine readiness, detected PDF rasterizer backend, supported conversions
  - `POST /api/stage` — upload local files into a session staging batch (returns `batch_id` + inspected metadata: page counts, dimensions, ZIP entry tree)
  - `POST /api/stage/from-output` — promote a completed job output (`job_id`, `file_id`) directly into staging for zero-upload chaining
  - `POST /api/estimate` — compute Target-MB / preset achievable estimates for staged files (supports `each_file` and `total_batch` scope plus optional post-conversion PDF target estimates)
  - `POST /api/jobs` — start batch conversion/compression/archive/merge-split job (`job_id`), including single-pass `convert/merge -> compress` pipelines
  - `GET /api/jobs/{job_id}` — live per-file progress, status, warnings, output bytes
  - `GET /api/jobs/{job_id}/download/{file_id}` — stream single result file
  - `GET /api/jobs/{job_id}/download-all` — stream all completed outputs as one `.zip`
  - `DELETE /api/jobs/{job_id}` & `POST /api/cleanup` — immediate temp storage cleanup

---

## 8. Launchers & Offline Mobile Setup (Git-Ready)

Repository includes ready-to-use scripts and documentation (`README.md`):
- **Desktop:**
  - `scripts/start.ps1` / `scripts/start.bat` (Windows): creates/activates `.venv`, verifies dependencies, starts `uvicorn` on `127.0.0.1:8000`, opens browser automatically.
  - `scripts/start.sh` (macOS/Linux): equivalent launcher.
- **Android Mobile (Termux — Zero Wi-Fi, Zero Internet after initial setup, Zero Play Store):**
  - `scripts/termux-setup.sh`: installs Termux packages (`python`, `python-pillow`, `poppler`, `termux-api` optional) and Python dependencies into local `.venv`.
  - `scripts/termux-start.sh`: starts local `uvicorn` on `127.0.0.1:8000` and opens `http://127.0.0.1:8000` via `termux-open-url` (compatible with **Termux:Widget** for a one-tap Android home-screen icon).

---

## 9. Security & Reliability Guardrails

- **Local-Only Binding:** Server listens on `127.0.0.1` by default (`--host 0.0.0.0` only via explicit opt-in CLI flag).
- **Zip-Slip & Zip-Bomb Defense:** All extracted ZIP paths are resolved and verified against the target extraction root; extraction enforces configurable per-file and total uncompressed byte/ratio caps (default `500 MB` batch / `100:1` ratio guard).
- **Filename Sanitization:** Strip directory components and unsafe characters from all uploaded filenames.
- **Memory & Storage Safety (Mobile Friendly):** Stream large downloads via `FileResponse` / `StreamingResponse`; cap concurrent workers (e.g., 2 workers on mobile/low-RAM) and enforce automatic temp-directory TTL cleanup.

---

## 10. Testing Strategy

Automated `pytest` suite (`tests/`) using generated synthetic fixtures (no external sample files or internet required):
- **Image Tests:** JPG/PNG/WebP/BMP/TIFF cross-conversion, RGBA → JPG matte flattening, EXIF orientation preservation, Target-MB binary search landing `<= target_bytes`.
- **PDF Tests:** Multi-page PDF generation, Image/PPTX/DOCX/XLSX/MD/HTML → PDF validity, Merge/Split page counts, Tier 1/2/3 Target-MB compression hitting target on image-heavy and vector-heavy synthetic PDFs, `below_floor` warning test.
- **Office & Doc Tests:** DOCX ↔ MD/HTML/TXT, XLSX ↔ CSV (single and multi-sheet ZIP), PPTX/DOCX internal media compression preserving valid archive structure.
- **Archive & Security Tests:** ZIP creation & extraction round-trip, Zip-Slip `../../evil.txt` rejection, oversized expansion ratio rejection.
- **API & Cleanup Tests:** Full `/api/stage` → `/api/estimate` → `/api/jobs` → poll → download → `/api/cleanup` integration tests via FastAPI `TestClient`.

---

## 11. Decisions Left to the Builder / Implementation Plan

The implementation plan will settle exact engineering details that do not alter the product contract:
- Exact visual palette hex codes, spacing scale, and SVG icon artwork for Light & Dark themes.
- Exact worker pool size (`ThreadPoolExecutor` concurrency) and chunk streaming buffer sizes.
- Exact sampling heuristics for fast `/api/estimate` turnaround on large multi-page PDFs (e.g., sampling representative pages + scaling rather than compressing every page twice).
- Specific `pypdfium2` vs `poppler` detection order and error message phrasing when optional PDF rasterization is missing.
