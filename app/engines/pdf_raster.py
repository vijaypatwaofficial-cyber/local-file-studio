"""Adaptive PDF page rasterizer supporting pypdfium2 and Termux poppler (pdftoppm) fallback."""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import tempfile

from PIL import Image

from app.engines.images import _encode_bytes, _normalize_format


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


def render_pdf_pages(pdf_path: Path, dpi: int = 150) -> list[Image.Image]:
    """Render each PDF page to a Pillow RGB Image at the requested DPI."""
    backend = detect_raster_backend()
    if backend == "pypdfium2":
        import pypdfium2 as pdfium

        doc = pdfium.PdfDocument(str(pdf_path))
        images: list[Image.Image] = []
        try:
            scale = max(0.2, dpi / 72.0)
            for idx in range(len(doc)):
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
            cmd = ["pdftoppm", "-png", "-r", str(dpi), str(pdf_path), str(prefix)]
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if proc.returncode != 0:
                raise RuntimeError(f"pdftoppm failed: {proc.stderr.strip()}")
            rendered = sorted(Path(tmpdir).glob("page-*.png"))
            out: list[Image.Image] = []
            for p in rendered:
                with Image.open(p) as im:
                    out.append(im.convert("RGB"))
            return out

    raise RuntimeError("No local PDF rasterizer available (install pypdfium2 or poppler).")


def pdf_to_images(pdf_path: Path, out_dir: Path, fmt: str = "png", dpi: int = 150) -> list[Path]:
    """Export all pages of a PDF to individual image files in out_dir."""
    ext, pil_format = _normalize_format(fmt)
    pages = render_pdf_pages(pdf_path, dpi=dpi)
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
