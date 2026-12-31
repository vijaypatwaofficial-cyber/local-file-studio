"""Adaptive PDF page rasterizer supporting pypdfium2 and Termux poppler (pdftoppm) fallback."""

from __future__ import annotations

import io
from pathlib import Path
import shutil
import subprocess
import tempfile

from PIL import Image

from app.engines.images import _encode_bytes, _normalize_format

DEFAULT_MAX_PDF_PAGES = 300
SUBPROCESS_TIMEOUT_SECONDS = 120


def detect_raster_backend() -> str:
    """Return available local PDF rasterization backend ('pypdfium2', 'poppler', or 'none')."""
    try:
        import pypdfium2  # noqa: F401

        return "pypdfium2"
    except ImportError:
        pass
    if shutil.which("pdftoppm"):
        return "poppler"
    return "none"


def render_pdf_pages(pdf_path: Path, dpi: int = 150, max_pages: int = DEFAULT_MAX_PDF_PAGES) -> list[Image.Image]:
    """Render each PDF page to a Pillow RGB Image at the requested DPI."""
    backend = detect_raster_backend()
    if backend == "pypdfium2":
        import pypdfium2 as pdfium

        doc = pdfium.PdfDocument(str(pdf_path))
        images: list[Image.Image] = []
        try:
            page_count = len(doc)
            if page_count > max_pages:
                raise ValueError(f"PDF has {page_count} pages, exceeding the {max_pages}-page safety limit.")
            scale = max(0.2, dpi / 72.0)
            for idx in range(page_count):
                page = doc[idx]
                bitmap = page.render(scale=scale)
                pil_img = bitmap.to_pil().convert("RGB")
                images.append(pil_img)
                page.close()
        finally:
            doc.close()
        return images

    if backend == "poppler":
        with tempfile.TemporaryDirectory() as tmpdir:
            prefix = Path(tmpdir) / "page"
            cmd = ["pdftoppm", "-png", "-r", str(dpi), "-l", str(max_pages + 1), str(pdf_path), str(prefix)]
            try:
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=SUBPROCESS_TIMEOUT_SECONDS,
                )
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError(f"pdftoppm timed out after {SUBPROCESS_TIMEOUT_SECONDS}s.") from exc
            if proc.returncode != 0:
                raise RuntimeError(f"pdftoppm failed: {proc.stderr.strip()}")
            rendered = sorted(Path(tmpdir).glob("page-*.png"))
            if len(rendered) > max_pages:
                raise ValueError(f"PDF exceeds the {max_pages}-page safety limit.")
            out: list[Image.Image] = []
            for p in rendered:
                with Image.open(p) as im:
                    out.append(im.convert("RGB"))
            return out

    raise RuntimeError("No local PDF rasterizer available (install pypdfium2 or poppler).")


def render_pdf_page_thumbnail(pdf_path: Path, page_index: int, max_width: int = 160) -> bytes:
    """Render a single 0-indexed PDF page into a compact JPEG thumbnail."""
    if page_index < 0:
        raise ValueError("Invalid page index")
    backend = detect_raster_backend()
    pil_img: Image.Image | None = None
    if backend == "pypdfium2":
        import pypdfium2 as pdfium

        doc = pdfium.PdfDocument(str(pdf_path))
        try:
            if page_index >= len(doc):
                raise IndexError(f"Page index {page_index} out of bounds")
            page = doc[page_index]
            w_pt, _ = page.get_size()
            scale = max(0.12, min(1.5, max_width / max(1.0, float(w_pt))))
            bitmap = page.render(scale=scale)
            pil_img = bitmap.to_pil().convert("RGB")
            page.close()
        finally:
            doc.close()
    elif backend == "poppler":
        with tempfile.TemporaryDirectory() as tmpdir:
            prefix = Path(tmpdir) / "thumb"
            pno = page_index + 1
            cmd = ["pdftoppm", "-png", "-r", "36", "-f", str(pno), "-l", str(pno), str(pdf_path), str(prefix)]
            try:
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=SUBPROCESS_TIMEOUT_SECONDS,
                )
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError("Thumbnail rendering timed out.") from exc
            if proc.returncode != 0:
                raise RuntimeError("Failed to render PDF thumbnail.")
            matches = sorted(Path(tmpdir).glob("thumb-*.png"))
            if not matches:
                raise IndexError(f"Page index {page_index} out of bounds")
            with Image.open(matches[0]) as im:
                pil_img = im.convert("RGB")
    else:
        raise RuntimeError("No local PDF rasterizer available.")

    assert pil_img is not None
    try:
        if pil_img.width > max_width:
            ratio = max_width / float(pil_img.width)
            pil_img = pil_img.resize((max_width, max(1, int(round(pil_img.height * ratio)))))
        buf = io.BytesIO()
        pil_img.save(buf, format="JPEG", quality=76, optimize=True)
        return buf.getvalue()
    finally:
        pil_img.close()


def pdf_to_images(
    pdf_path: Path,
    out_dir: Path,
    fmt: str = "png",
    dpi: int = 150,
    max_pages: int = DEFAULT_MAX_PDF_PAGES,
) -> list[Path]:
    """Export all pages of a PDF to individual image files in out_dir."""
    ext, pil_format = _normalize_format(fmt)
    pages = render_pdf_pages(pdf_path, dpi=dpi, max_pages=max_pages)
    out_dir.mkdir(parents=True, exist_ok=True)
    outputs: list[Path] = []
    stem = pdf_path.stem
    for idx, img in enumerate(pages, start=1):
        try:
            out_path = out_dir / f"{stem}_page_{idx:03d}.{ext}"
            data = _encode_bytes(img, pil_format, quality=90 if pil_format in {"JPEG", "WEBP"} else None)
            out_path.write_bytes(data)
            outputs.append(out_path)
        finally:
            img.close()
    return outputs
