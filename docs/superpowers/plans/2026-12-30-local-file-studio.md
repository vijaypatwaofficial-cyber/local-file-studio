# Local File Studio Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a 100% offline, self-contained local file conversion, compression (with Target-MB auto-tuner and live preview), and ZIP/UNZIP studio powered by Python FastAPI and a top-notch mobile-first Light/Dark UI that runs on PC and offline Android Termux.

**Architecture:** Modular Python FastAPI backend (`app/`) dispatching CPU-bound conversions through a bounded `ThreadPoolExecutor` (`app/services/jobs.py`) across focused pure-Python + Pillow engines (`images.py`, `archives.py`, `pdf_engine.py`, `pdf_raster.py`, `office_docs.py`, `estimator.py`, `fonts.py`), paired with a zero-build, zero-CDN ES-module frontend (`static/`) and desktop/Termux launcher scripts (`scripts/`).

**Tech Stack:** Python 3.11–3.15, FastAPI, Uvicorn, Pydantic v2, Pillow, pypdf, fpdf2, fonttools, pypdfium2 (with `pdftoppm` fallback), python-pptx, python-docx, openpyxl, markdown, beautifulsoup4, Vanilla HTML/CSS/ES Modules, pytest + httpx.

**Spec:** `docs/superpowers/specs/2026-12-30-local-file-studio-design.md`

---

## Global Constraints

- **Zero Internet at Runtime:** Every HTML, CSS, JS, icon, font, and engine dependency runs locally from disk; `Content-Security-Policy` restricts scripts, styles, fonts, images, and connections to `'self'`.
- **100% Self-Contained Converters:** Zero calls to Microsoft Office, LibreOffice, or Ghostscript.
- **Cross-Environment Python Compatibility:** Runs on desktop Python (3.11–3.15) and Android Termux ARM64 (`scripts/termux-setup.sh` uses Termux `pkg` prebuilts + `.venv --system-site-packages`).
- **Offline Fonts & Multilingual Scripts:** Bundles a local Unicode TTF font in `app/assets/fonts/` for guaranteed offline Latin + symbol (`•`, `—`, `₹`, `€`) rendering and auto-discovers local OS fonts (`C:\Windows\Fonts`, `/system/fonts`, `/usr/share/fonts`) offline for Indic/Arabic/CJK.
- **Localhost Default Binding:** Binds strictly to `127.0.0.1:8000` by default.
- **Readability Guardrail:** Auto-tuner stops at `DPI >= 72` and `quality >= 20`, returning best achievable output with an explicit warning badge when below target; files already `<= target_bytes` stay untouched (`already_under_target`).
- **Archive Safety Caps:** Blocks Zip-Slip traversal (POSIX `../`, Windows `..\`, absolute paths, symlinks) and enforces default `500 MB` uncompressed / `100:1` ratio limits.

## Review Focus

1. **Corrupted, zero-byte, or extension-spoofed uploads** (e.g., plain text renamed to `.pdf` or `.jpg`): must fail per item cleanly with a readable error message without crashing the worker pool or other batch items (tested in Task 3, Task 5, Task 6, Task 9).
2. **Mixed-compressibility `total_batch` Target-MB allocation & `already_under_target` files**: when combining already-small or incompressible files with large compressible files under `total_batch`, the allocator must leave already-compliant files untouched and accurately redistribute remaining byte budget (tested in Task 7).
3. **PDFs with CMYK, indexed palette, transparent mask, or non-JPEG XObject images**: Tier 2 embedded-image recompression must normalize color modes cleanly without corrupting colors or throwing on unusual PDF image filters (tested in Task 5).
4. **Non-Latin-1 Unicode text (`—`, `•`, `₹`, Hindi/Devanagari) in TXT/MD/HTML/DOCX/PPTX → PDF**: PDF generation must never raise Latin-1 codec errors and must gracefully render via bundled Unicode TTF / local OS font discovery (tested in Task 2 and Task 6).
5. **Zip-Slip traversal with backslashes/absolute paths, zip bombs, and active-job TTL race**: archive extraction must reject `..\` and `/etc/...` entries regardless of OS, cap expansion ratio/bytes, and cleanup must skip active/running jobs (tested in Task 4 and Task 8).

---

### Task 1: Project Scaffolding, Git Setup & Core Config/Models

**Files:**
- Create: `.gitignore`
- Create: `pyproject.toml`
- Create: `requirements.txt`
- Create: `app/__init__.py`
- Create: `app/config.py`
- Create: `app/models.py`
- Test: `tests/test_config_models.py`

**Interfaces:**
- Produces:
  - `app.config.Settings` (dataclass/model with `host: str`, `port: int`, `workspace_tmp: Path`, `job_ttl_seconds: int`, `max_zip_uncompressed_bytes: int`, `max_zip_ratio: int`, `min_dpi: int`, `min_quality: int`, `max_workers: int`) and `get_settings() -> Settings`
  - `app.models`: `FeasibilityStatus` (`already_under_target`, `achievable`, `tight_quality_tradeoff`, `below_floor`), `CompressionPreset` (`light`, `medium`, `high`), `TargetScope` (`each_file`, `total_batch`), `JobMode` (`convert`, `compress`, `zip`, `unzip`, `merge_pdf`, `split_pdf`), `StageFileInfo`, `EstimateRequest`, `EstimateItemResult`, `EstimateResponse`, `JobCreateRequest`, `JobItemResult`, `JobStatusResponse`, `HealthResponse`

- [ ] **Step 1: Initialize Git repository on `main`, branch cleanly (`feat/local-file-studio`), and commit spec**

Run: `git init -b main && git add -- docs/superpowers/specs/2026-12-30-local-file-studio-design.md && git commit -m "docs: add finalized Local File Studio design spec" && git switch -c feat/local-file-studio`
Expected: Branch `feat/local-file-studio` checked out with spec committed.

- [ ] **Step 2: Write the failing test for `Settings` defaults & `models` validation**

```python
from app.config import get_settings
from app.models import EstimateRequest, JobCreateRequest, TargetScope

def test_settings_enforce_local_and_readability_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("LFS_WORKSPACE_TMP", str(tmp_path))
    s = get_settings()
    assert s.host == "127.0.0.1"
    assert s.min_dpi == 72
    assert s.min_quality == 20
    assert s.max_zip_ratio == 100
    assert s.workspace_tmp == tmp_path

def test_estimate_and_job_models_accept_target_bytes_and_scope():
    req = EstimateRequest(batch_id="b1", target_bytes=10 * 1024 * 1024, scope=TargetScope.TOTAL_BATCH)
    assert req.scope == TargetScope.TOTAL_BATCH
    job = JobCreateRequest(batch_id="b1", mode="convert", target_format="pdf", target_bytes=5_000_000)
    assert job.preserve_crisp_text is True
```

- [ ] **Step 3: Run test to verify it fails**

Run: `pytest tests/test_config_models.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app'`

- [ ] **Step 4: Create `.gitignore`, `pyproject.toml`, `requirements.txt`, `app/__init__.py`, `app/config.py`, and `app/models.py`**

Implement `Settings` reading optional `LFS_*` environment overrides (with `127.0.0.1`, `8000`, `min_dpi=72`, `min_quality=20`, `max_zip_uncompressed_bytes=500*1024*1024`, `max_zip_ratio=100`, `job_ttl_seconds=1800`) and Pydantic v2 models matching the Produces block.

- [ ] **Step 5: Run test to verify it passes**

Run: `pytest tests/test_config_models.py -v`
Expected: PASS (2 passed)

- [ ] **Step 6: Commit**

```bash
git add .gitignore pyproject.toml requirements.txt app/__init__.py app/config.py app/models.py tests/test_config_models.py
git commit -m "chore: scaffold project config and Pydantic API models"
```

---

### Task 2: Offline Font Resolver & Bundled Unicode Font

**Files:**
- Create: `app/assets/fonts/` (bundled compact Unicode TTF font pair, e.g., `DejaVuSans.ttf` & `DejaVuSans-Bold.ttf` or `LiberationSans`, verified license-clean and zero-network)
- Create: `app/engines/__init__.py`
- Create: `app/engines/fonts.py`
- Test: `tests/test_fonts.py`

**Interfaces:**
- Produces:
  - `app.engines.fonts.FontRegistry` with `resolve_font_for_text(text: str, bold: bool = False) -> Path` and `configure_fpdf_fonts(pdf: FPDF, sample_text: str = "") -> str` (returns registered family name safe for Unicode rendering of `sample_text` with `fpdf2`).

- [ ] **Step 1: Write the failing test**

```python
from fpdf import FPDF
from app.engines.fonts import configure_fpdf_fonts, resolve_font_for_text

def test_bundled_unicode_font_renders_symbols_without_latin1_crash(tmp_path):
    text = "Summary • Bullet — Price ₹499 / €12"
    font_path = resolve_font_for_text(text)
    assert font_path.exists()
    pdf = FPDF()
    family = configure_fpdf_fonts(pdf, text)
    pdf.add_page()
    pdf.set_font(family, size=12)
    pdf.multi_cell(0, 8, text)
    out = tmp_path / "unicode.pdf"
    pdf.output(str(out))
    assert out.exists() and out.stat().st_size > 1000

def test_non_latin_script_selects_os_fallback_when_present_or_bundled_safely():
    path = resolve_font_for_text("नमस्ते भारत")
    assert path.exists()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_fonts.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.engines'`

- [ ] **Step 3: Bundle compact Unicode TTF in `app/assets/fonts/` and implement `app/engines/fonts.py`**

Inspect TTF glyph coverage via `fontTools.ttLib.TTFont` (cmap table check) so `resolve_font_for_text` picks the bundled Unicode font first for Latin + extended symbols (`•`, `—`, `₹`, `€`), and scans local OS font directories (`C:\Windows\Fonts`, `/system/fonts`, `/usr/share/fonts`) offline when characters fall outside the bundled cmap (caching font cmap metadata in-memory). `configure_fpdf_fonts` registers regular/bold TTF variants with `fpdf2` cleanly.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_fonts.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/assets/fonts app/engines/__init__.py app/engines/fonts.py tests/test_fonts.py
git commit -m "feat: add offline Unicode font bundling and OS font fallback"
```

---

### Task 3: Image Engine & Target-MB Binary-Search Auto-Tuner

**Files:**
- Create: `app/engines/images.py`
- Test: `tests/test_images.py`

**Interfaces:**
- Produces:
  - `IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tiff", ".tif"}`
  - `inspect_image(path: Path) -> dict` (`width`, `height`, `format`, `has_alpha`, `exif_orientation`)
  - `convert_image(src: Path, dst: Path, target_format: str, quality: int | None = None) -> Path`
  - `images_to_pdf(sources: list[Path], dst: Path, page_size: str = "fit") -> Path` (`"fit"`, `"a4"`, `"letter"`)
  - `compress_image(src: Path, dst: Path, preset: str | None = None, target_bytes: int | None = None, allow_format_fallback: bool = False, min_quality: int = 20) -> ImageCompressionResult` (dataclass with `output_path`, `original_bytes`, `output_bytes`, `applied_quality`, `applied_scale`, `reached_target`, `already_under_target`, `converted_format`, `warning`)

- [ ] **Step 1: Write the failing tests**

Cover:
1. RGBA PNG → JPG matte flattening (no transparency crash, white background).
2. EXIF orientation tag `6` (90° CW) auto-applied on conversion/PDF creation.
3. Multi-image → single ordered PDF (`fit` and `a4` sizes verified via `pypdf.PdfReader`).
4. Target-MB auto-tuner shrinks a high-res noisy `~1.5 MB` JPG down to `<= 250 KB` landing cleanly inside `[180 KB, 250 KB]` when possible, or downscales if quality=20 isn't enough.
5. `already_under_target`: image smaller than `target_bytes` returns untouched (`already_under_target=True`, `output_bytes == original_bytes`).
6. Corrupt/spoofed `.jpg` raises a clean `ValueError` with descriptive message.

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_images.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `app/engines/images.py`**

Use `Pillow` (`ImageOps.exif_transpose`, white RGB composite for RGBA→JPEG/BMP, in-memory `io.BytesIO` binary search over quality `[95..min_quality]` then progressive scale `[0.9, 0.78, 0.65, 0.52, 0.4, 0.3]` paired with quality binary search, and `fpdf2` for clean `fit`/`a4`/`letter` multi-image PDF assembly).

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_images.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/engines/images.py tests/test_images.py
git commit -m "feat: add image conversion, multi-image PDF, and Target-MB auto-tuner"
```

---

### Task 4: Hardened ZIP / UNZIP Archive Engine

**Files:**
- Create: `app/engines/archives.py`
- Test: `tests/test_archives.py`

**Interfaces:**
- Produces:
  - `ZipEntryInfo` (dataclass: `name`, `compressed_size`, `uncompressed_size`, `is_dir`)
  - `inspect_zip(zip_path: Path) -> list[ZipEntryInfo]`
  - `create_zip(entries: list[tuple[Path, str]], dst_zip: Path, compression: str = "deflate") -> Path` (`"deflate"` or `"lzma"`)
  - `safe_extract_zip(zip_path: Path, dst_dir: Path, max_total_bytes: int = 500*1024*1024, max_ratio: int = 100) -> list[Path]` (raises `ArchiveSecurityError(ValueError)` on Zip-Slip, symlinks, or zip-bomb triggers)

- [ ] **Step 1: Write the failing tests**

Cover:
1. Create & extract round-trip preserving nested relative directory structure (`deflate` and `lzma`).
2. `inspect_zip` returns entry names and sizes accurately.
3. Zip-Slip attack rejection for `../../evil.txt`, `..\\..\\evil.txt`, `/etc/passwd`, `C:\\evil.txt`, and symlink mode bits (`0o120000`).
4. Zip-bomb rejection when `uncompressed_size > max_total_bytes` or `uncompressed / compressed > max_ratio`, verifying nothing is written to `dst_dir` on rejection (or fails before exceeding cap during streaming read).

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_archives.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `app/engines/archives.py`**

Normalize both `/` and `\`, reject absolute/drive-prefixed paths, verify `(dst_dir / clean_rel).resolve().is_relative_to(dst_dir.resolve())`, skip/reject symlinks (`(info.external_attr >> 16) & 0o170000 == 0o120000`), and stream-count bytes against `max_total_bytes` during extraction so spoofed header sizes cannot bypass limits.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_archives.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/engines/archives.py tests/test_archives.py
git commit -m "feat: add ZIP creation, inspection, and Zip-Slip/zip-bomb hardened extraction"
```

---

### Task 5: Adaptive PDF Rasterizer & 3-Tier PDF Engine

**Files:**
- Create: `app/engines/pdf_raster.py`
- Create: `app/engines/pdf_engine.py`
- Test: `tests/test_pdf_engine.py`

**Interfaces:**
- Produces:
  - `app.engines.pdf_raster`: `detect_raster_backend() -> str` (`"pypdfium2"`, `"poppler"`, or `"none"`), `render_pdf_pages(pdf_path: Path, dpi: int = 150) -> list[Image.Image]`, `pdf_to_images(pdf_path: Path, out_dir: Path, fmt: str = "png", dpi: int = 150) -> list[Path]`
  - `app.engines.pdf_engine`:
    - `inspect_pdf(pdf_path: Path) -> dict` (`page_count`, `embedded_image_count`, `embedded_image_bytes`, `text_chars`)
    - `merge_pdfs(sources: list[Path], dst: Path) -> Path`
    - `parse_page_ranges(expr: str, total_pages: int) -> list[list[int]]` (1-indexed page groups)
    - `split_pdf(src: Path, out_dir: Path, mode: str = "burst", ranges: str | None = None) -> list[Path]`
    - `pdf_to_txt(src: Path, dst: Path) -> Path`
    - `pdf_to_docx(src: Path, dst: Path) -> Path`
    - `compress_pdf(src: Path, dst: Path, preset: str | None = None, target_bytes: int | None = None, preserve_crisp_text: bool = True, min_dpi: int = 72, min_quality: int = 20) -> PdfCompressionResult` (`output_path`, `original_bytes`, `output_bytes`, `tier_used`, `reached_target`, `already_under_target`, `warning`)

- [ ] **Step 1: Write the failing tests**

Cover:
1. `detect_raster_backend()` detects `pypdfium2` on PC (or `poppler` fallback).
2. `pdf_to_images` produces PNG/JPG/WebP per page; `merge_pdfs` combines page counts; `split_pdf` bursts pages and parses `"1-2, 4"` cleanly (rejecting invalid out-of-range expressions).
3. `pdf_to_txt` and `pdf_to_docx` extract text & produce valid readable `.docx`.
4. **3-Tier PDF Compression:**
   - Already-smaller PDF returns untouched (`already_under_target=True`).
   - Synthetic image-heavy multi-page PDF (`> 600 KB`) shrinks cleanly via Tier 2 (`preserve_crisp_text=True`) to `<= 200 KB` while **preserving selectable text** (`PdfReader.pages[0].extract_text()` still contains text!).
   - CMYK / RGBA-alpha / indexed-palette image inside PDF recompresses cleanly in Tier 2 without crashing or inverting colors.
   - Vector-heavy / high-text PDF when `preserve_crisp_text=False` uses Tier 3 rasterization to hit tight Target MB; when even `72 DPI / Q=20` exceeds an absurd `5 KB` target, stops at floor and sets `reached_target=False` with a clear `warning`.
5. Spoofed invalid `.pdf` raises clean `ValueError`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_pdf_engine.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `app/engines/pdf_raster.py` and `app/engines/pdf_engine.py`**

Implement `pypdfium2` renderer with `pdftoppm` CLI subprocess fallback; `pypdf` for merge, split, text extraction, metadata strip, content-stream compression (Tier 1), and XObject image replacement via Pillow normalizing CMYK/P/LA/RGBA modes cleanly (Tier 2); `pdf_raster` + `fpdf2` (or `Pillow` multi-page PDF save) binary-searching `dpi` `[200..min_dpi]` and `quality` `[90..min_quality]` for Tier 3.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_pdf_engine.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/engines/pdf_raster.py app/engines/pdf_engine.py tests/test_pdf_engine.py
git commit -m "feat: add adaptive PDF rasterizer, tools, and 3-tier Target-MB PDF compressor"
```

---

### Task 6: Self-Contained Office & Document Conversion Engine + OOXML Media Compressor

**Files:**
- Create: `app/engines/office_docs.py`
- Test: `tests/test_office_docs.py`

**Interfaces:**
- Produces:
  - `pptx_to_pdf(src: Path, dst: Path) -> tuple[Path, list[str]]` (returns output path and any simplification warnings e.g. SmartArt/native chart placeholders)
  - `docx_to_pdf(src: Path, dst: Path) -> Path`
  - `xlsx_to_pdf(src: Path, dst: Path) -> Path`
  - `csv_to_pdf(src: Path, dst: Path) -> Path`
  - `text_doc_to_pdf(src: Path, dst: Path, kind: str) -> Path` (`kind` in `"txt"`, `"md"`, `"html"`)
  - `convert_document(src: Path, out_dir: Path, target_format: str) -> tuple[list[Path], list[str]]` (unified dispatcher covering `DOCX ↔ TXT/MD/HTML`, `MD ↔ HTML/TXT`, `XLSX ↔ CSV` single/multi-sheet, and `* → PDF`)
  - `compress_ooxml_media(src: Path, dst: Path, preset: str | None = None, target_bytes: int | None = None, min_quality: int = 20) -> OfficeCompressionResult` (recompresses `ppt/media/*` or `word/media/*` inside valid `.pptx`/`.docx` archives)

- [ ] **Step 1: Write the failing tests**

Cover:
1. Synthetic `.pptx` (widescreen slide, background color, positioned text box with Unicode `• ₹ —`, table, embedded PNG image, plus a native chart/placeholder check) → valid multi-page `.pdf` preserving text extractability and returning non-empty PDF.
2. `.docx` (headings, bold text, bullet list, table, embedded image) → `.pdf`, `.md`, `.html`, `.txt`; and `.md`/`.html`/`.txt` → `.docx` and `.pdf`.
3. `.xlsx` (2 sheets with headers & rows) → `.pdf` and → `.csv` (produces 2 CSV files when multi-sheet, 1 CSV when single-sheet); `.csv` → `.xlsx` and `.pdf`.
4. `compress_ooxml_media`: `.pptx` containing a huge unoptimized PNG photo shrinks cleanly toward target MB while remaining loadable by `python-pptx`.
5. Spoofed corrupt `.pptx`/`.docx` raises clean `ValueError`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_office_docs.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `app/engines/office_docs.py`**

Use `fonts.py` (`configure_fpdf_fonts` / `resolve_font_for_text`) for all PDF text output so Unicode never fails; keep PPTX slide dimensions mapped cleanly to `fpdf2` custom page sizes (converting EMU → mm), render slide/master background fills, shapes, positioned text boxes, tables, and embedded raster images (skipping unsupported WMF/EMF gracefully with notice); handle OOXML media optimization via `zipfile` + `images.compress_image`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_office_docs.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/engines/office_docs.py tests/test_office_docs.py
git commit -m "feat: add self-contained PPTX/DOCX/XLSX/MD/HTML/TXT converters and OOXML compressor"
```

---

### Task 7: Pre-Compression Estimator & `total_batch` Byte-Budget Allocator

**Files:**
- Create: `app/engines/estimator.py`
- Test: `tests/test_estimator.py`

**Interfaces:**
- Produces:
  - `estimate_file(path: Path, target_bytes: int | None, preset: str | None, preserve_crisp_text: bool = True, convert_to_pdf: bool = False) -> ItemEstimate`
  - `allocate_batch_budgets(items: list[Path], total_target_bytes: int, preset: str | None, preserve_crisp_text: bool = True) -> BatchEstimate` (distributes `total_target_bytes` across items accounting for `already_under_target` items, incompressible floors, and ZIP container overhead, returning per-item target byte allocations and overall `BatchEstimate`)

- [ ] **Step 1: Write the failing tests**

Cover:
1. Image larger than target returns `achievable` or `tight_quality_tradeoff` with `estimated_min_bytes <= estimated_recommended_bytes < original_bytes`.
2. File already `<= target_bytes` returns `feasibility == "already_under_target"` and untouched estimate.
3. Text-only PDF with tiny target (`5 KB`) returns `below_floor` when `preserve_crisp_text=True` with clear `strategy_hint`.
4. `total_batch` allocation across `[small_txt (10 KB, floor 8 KB), image_a (600 KB), image_b (400 KB)]` targeting `300 KB` leaves `small_txt` within its floor, deducts ZIP overhead margin, and assigns proportional per-item byte budgets to `image_a` and `image_b` whose sum `<= 300 KB`.
5. `convert_to_pdf=True` on raw image / `.pptx` provides a sensible post-conversion PDF size estimate instead of returning `0` or crashing.

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_estimator.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `app/engines/estimator.py`**

Run fast sampling (e.g., encode image once at Q=72 and Q=25/50% scale or inspect PDF embedded image ratio + content-stream floor) so `/api/estimate` stays snappy even on mobile CPUs, and implement water-filling proportional budget allocation for `total_batch`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_estimator.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/engines/estimator.py tests/test_estimator.py
git commit -m "feat: add pre-compression estimator and total-batch byte-budget allocator"
```

---

### Task 8: Storage Manager, Async Job Runner & Chaining Service

**Files:**
- Create: `app/services/__init__.py`
- Create: `app/services/storage.py`
- Create: `app/services/jobs.py`
- Test: `tests/test_jobs_storage.py`

**Interfaces:**
- Produces:
  - `app.services.storage.StorageManager`: `stage_files(...) -> StagedBatch`, `get_batch(batch_id)`, `promote_output_to_stage(job_id: str, file_id: str, target_batch_id: str | None = None) -> StagedBatch`, `sanitize_filename(name: str) -> str`, `purge_expired(ttl_seconds: int) -> int`, `clear_all_idle() -> int`, `disk_usage_bytes() -> int`
  - `app.services.jobs.JobManager`: `create_and_start_job(req: JobCreateRequest) -> JobState`, `get_job(job_id: str) -> JobState`, `get_output_file(job_id: str, file_id: str) -> tuple[Path, str]`, `build_batch_zip(job_id: str) -> Path`, `delete_job(job_id: str) -> bool`, `shutdown()`

- [ ] **Step 1: Write the failing tests**

Cover:
1. Filename sanitization strips `../../`, `C:\evil\`, null bytes, and handles duplicate filenames in a batch without overwriting.
2. Single-pass pipeline: `mode="convert"`, `target_format="pdf"`, `target_bytes=120_000` converts a high-res image or PPTX to PDF AND runs the PDF compressor in one job.
3. Zero-upload chaining: `promote_output_to_stage(job_id, file_id)` creates/appends to a staged batch ready for a second job (e.g., `zip` or `compress`).
4. Batch mixed job where one file is spoofed/corrupt marks that item `failed` with readable error while valid sibling items still `completed`, and `build_batch_zip` packs only succeeded outputs cleanly.
5. `purge_expired` deletes expired idle batches/jobs while **skipping** jobs in `running` status.

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_jobs_storage.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `app/services/storage.py` and `app/services/jobs.py`**

Use `threading.Lock` + `ThreadPoolExecutor(max_workers=settings.max_workers)` with per-item progress updates, supporting all 6 job modes (`convert`, `compress`, `zip`, `unzip`, `merge_pdf`, `split_pdf`) including multi-image merge-to-PDF and `convert/merge -> compress` pipelines.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_jobs_storage.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/services/__init__.py app/services/storage.py app/services/jobs.py tests/test_jobs_storage.py
git commit -m "feat: add staging storage manager, TTL cleanup, and batch job runner"
```

---

### Task 9: FastAPI Application, Security Headers & Full API Integration Tests

**Files:**
- Create: `app/main.py`
- Test: `tests/test_api.py`

**Interfaces:**
- Produces:
  - `app.main.create_app(settings: Settings | None = None) -> FastAPI` and `app` ASGI instance
  - Endpoints: `GET /`, `GET /api/health`, `POST /api/stage`, `POST /api/stage/from-output`, `POST /api/estimate`, `POST /api/jobs`, `GET /api/jobs/{job_id}`, `GET /api/jobs/{job_id}/download/{file_id}`, `GET /api/jobs/{job_id}/download-all`, `DELETE /api/jobs/{job_id}`, `POST /api/cleanup`

- [ ] **Step 1: Write the failing tests**

Using FastAPI `TestClient`, cover:
1. `GET /api/health` returns `status="ok"`, `local_only=True`, raster backend name, and supported formats map.
2. `GET /` includes strict `Content-Security-Policy` header (`default-src 'self'` / no external network directives).
3. Full workflow: upload PNG + PPTX via `POST /api/stage` → `POST /api/estimate` → `POST /api/jobs` (`convert` to `pdf` with `target_bytes`) → poll `GET /api/jobs/{job_id}` until `completed` → `GET .../download/{file_id}` & `.../download-all` → `POST /api/stage/from-output` → `zip` job → `POST /api/cleanup`.
4. Corrupted upload returns clean per-item error state via API without HTTP 500 crash.

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_api.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `app/main.py`**

Wire lifespan TTL background cleanup task, strict CSP & `X-Content-Type-Options: nosniff` middleware, static asset mounting (`static/`), and clean Pydantic route handlers with CLI `--host`/`--port` entrypoint (`python -m app.main`).

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_api.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/main.py tests/test_api.py
git commit -m "feat: implement FastAPI routes, CSP offline headers, and API integration tests"
```

---

### Task 10: Top-Notch Mobile-First Light/Dark UI, PWA App Shell & Frontend Verification

**Files:**
- Create: `static/index.html`
- Create: `static/styles.css`
- Create: `static/app.js`
- Create: `static/manifest.json`
- Create: `static/sw.js`
- Create: `static/icons/app-icon.svg`
- Test: `tests/test_ui_assets.py`

**Interfaces:**
- Consumes: `/api/health`, `/api/stage`, `/api/stage/from-output`, `/api/estimate`, `/api/jobs`, `/api/jobs/{job_id}`, `/api/jobs/{job_id}/download/{file_id}`, `/api/jobs/{job_id}/download-all`, `/api/cleanup`
- Produces: Complete offline-only responsive Light/Dark studio UI with drag-and-drop batch queue, live Target-MB auto-tuner preview (`Each file` / `Total batch` toggle, quality chips, strict-raster toggle), one-pass Convert+Compress controls, Zip inspector & Unzip view, Merge/Split PDF reorder list, zero-upload local privacy modal, and "Send to next tool" chaining.

- [ ] **Step 1: Write the failing asset & offline-hygiene test**

```python
from pathlib import Path
import re

def test_ui_assets_exist_and_contain_zero_external_urls():
    static_dir = Path("static")
    for rel in ["index.html", "styles.css", "app.js", "manifest.json", "sw.js", "icons/app-icon.svg"]:
        assert (static_dir / rel).exists(), f"Missing {rel}"
    for f in static_dir.rglob("*"):
        if f.suffix in {".html", ".css", ".js", ".json"}:
            text = f.read_text(encoding="utf-8")
            assert not re.search(r"https?://", text), f"External URL found in {f}"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_ui_assets.py -v`
Expected: FAIL asserting `static/index.html` exists

- [ ] **Step 3: Craft `static/index.html`, `static/styles.css`, `static/app.js`, `static/manifest.json`, `static/sw.js`, and `static/icons/app-icon.svg`**

Design highlights:
- **Refined Studio Aesthetic:** Warm alabaster Light theme (`#F8FAFC` canvas, crisp `#FFFFFF` elevated cards, subtle slate borders, deep indigo/emerald accents) & deep obsidian Dark theme (`#0B101B` canvas, `#131A29` cards, glowing subtle accent borders), crisp system font stack + tabular monospace byte metrics, custom inline SVG icons—zero external URLs.
- **Top Header:** Brand emblem, live **`100% Local · Zero Upload`** interactive privacy pill (opens popover showing local bind address, temp disk usage, and one-click `Clear Temp Files`), and Light/Dark theme switch.
- **Segmented Workspace Tabs:** `Convert`, `Compress / Target MB`, `Zip / Unzip`, `Merge / Split PDF` (clean scroll/pill tabs on 360px mobile).
- **Interactive Dropzone & Batch Queue:** Desktop drag-and-drop + mobile multi-file button; per-card live size gauge, feasibility badge (`Already under target`, `Achievable`, `Tight tradeoff`, `Floor notice`), animated progress bar, `% saved` pill, `Save` button, and **`Send to next tool`** menu (`Compress`, `Convert`, `Zip`).
- **Sticky Mobile Bottom Action Bar:** Primary `Run Batch` + `Download All (.zip)` always within thumb reach on phone viewports.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_ui_assets.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add static tests/test_ui_assets.py
git commit -m "feat: add top-notch responsive Light/Dark offline studio UI and PWA shell"
```

---

### Task 11: Desktop & Android Termux Launchers, README & End-to-End Verification

**Files:**
- Create: `scripts/start.ps1`
- Create: `scripts/start.bat`
- Create: `scripts/start.sh`
- Create: `scripts/termux-setup.sh`
- Create: `scripts/termux-start.sh`
- Create: `README.md`
- Test: `tests/test_launchers.py`

- [ ] **Step 1: Write the failing test verifying launcher scripts and README completeness**

Test that all launcher scripts exist, bash scripts have valid syntax (`bash -n` on Unix/Git Bash), and `README.md` documents desktop launch, offline Termux + Termux:Widget setup, supported conversions, and Target-MB privacy behavior.

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_launchers.py -v`
Expected: FAIL asserting `scripts/start.ps1` exists

- [ ] **Step 3: Create launcher scripts (`scripts/*.ps1`, `*.bat`, `*.sh`) and `README.md`**

Ensure `scripts/termux-setup.sh` uses Termux `pkg` prebuilts (`python`, `python-pillow`, `python-lxml`, `poppler`, optional `python-pydantic` / `rust`) + `python -m venv --system-site-packages .venv` and `scripts/termux-start.sh` launches `uvicorn` on `127.0.0.1:8000` and opens browser locally (`termux-open-url`).

- [ ] **Step 4: Run full pytest suite and end-to-end live server + browser visual UI check**

Run: `pytest -v`
Expected: 100% pass across all unit, security, API, UI hygiene, and launcher tests.
Also launch the real `uvicorn app.main:app` server locally and visually verify desktop + mobile (`390x844`) Dark & Light modes, drag/stage, live Target-MB estimator, Convert → PDF, Compress, and Zip/Unzip flows in a live browser!

- [ ] **Step 5: Commit**

```bash
git add scripts README.md tests/test_launchers.py
git commit -m "docs: add desktop and offline Android Termux launchers and README"
```

---

## Plan Self-Review

1. **Spec coverage:** Every section in `docs/superpowers/specs/2026-12-30-local-file-studio-design.md` maps directly to Tasks 1–11 (Config/Models → Fonts → Images → Archives → PDF Raster & 3-Tier Compressor → Office/Docs & OOXML Compressor → Estimator & Total-Batch Allocator → Storage/Jobs/Chaining → FastAPI Routes/CSP → Top-Notch UI → Launchers/README/E2E Verification).
2. **Type & signature consistency:** `TargetScope`, `FeasibilityStatus`, `EstimateRequest`, `JobCreateRequest`, `StorageManager`, and `JobManager` match across Tasks 1, 7, 8, 9, and 10.
3. **Review Focus:** All 5 failure modes are tied explicitly to tests in Tasks 2, 3, 4, 5, 6, 7, 8, and 9.
4. **Proportion:** Concise, unambiguous task boundaries without turning the plan into full source code transcripts.
