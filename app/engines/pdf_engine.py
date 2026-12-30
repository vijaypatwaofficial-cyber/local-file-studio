"""Self-contained PDF inspection, merge/split, export, and 3-tier Target-MB compressor."""

from __future__ import annotations

from dataclasses import dataclass
import io
from pathlib import Path
import re
import shutil
from typing import Any

from docx import Document
from docx.shared import Inches
from fpdf import FPDF
from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.errors import PdfReadError

from app.engines.pdf_raster import render_pdf_pages

_RESAMPLE = getattr(Image, "Resampling", Image).LANCZOS


@dataclass(frozen=True)
class PdfCompressionResult:
    """Result summary from running the 3-tier PDF compression pipeline."""

    output_path: Path
    original_bytes: int
    output_bytes: int
    tier_used: int
    reached_target: bool
    already_under_target: bool
    warning: str | None = None


def _open_pdf_reader(pdf_path: Path, allow_encrypted: bool = False) -> PdfReader:
    try:
        reader = PdfReader(str(pdf_path))
        if reader.is_encrypted:
            if allow_encrypted:
                return reader
            raise ValueError(f"PDF '{pdf_path.name}' is password-protected; unlock it first.")
        _ = len(reader.pages)
        return reader
    except ValueError:
        raise
    except (PdfReadError, OSError, Exception) as exc:
        raise ValueError(f"Invalid or corrupted PDF: {pdf_path.name}") from exc


def inspect_pdf(pdf_path: Path) -> dict[str, Any]:
    """Inspect PDF page count, embedded image payload, and extractable text size."""
    reader = _open_pdf_reader(pdf_path, allow_encrypted=True)
    if reader.is_encrypted:
        return {
            "page_count": None,
            "embedded_image_count": 0,
            "embedded_image_bytes": 0,
            "text_chars": 0,
            "is_encrypted": True,
        }
    embedded_count = 0
    embedded_bytes = 0
    text_chars = 0
    for page in reader.pages:
        try:
            text_chars += len(page.extract_text() or "")
        except Exception:
            pass
        try:
            imgs = list(page.images)
            embedded_count += len(imgs)
            embedded_bytes += sum(len(im.data) for im in imgs if getattr(im, "data", None))
        except Exception:
            pass
    return {
        "page_count": len(reader.pages),
        "embedded_image_count": embedded_count,
        "embedded_image_bytes": embedded_bytes,
        "text_chars": text_chars,
        "is_encrypted": False,
    }


def merge_pdfs(sources: list[Path], dst: Path) -> Path:
    """Combine multiple PDFs sequentially into a single PDF."""
    if not sources:
        raise ValueError("No PDF files provided to merge")
    writer = PdfWriter()
    for src in sources:
        reader = _open_pdf_reader(src)
        for page in reader.pages:
            writer.add_page(page)
    dst.parent.mkdir(parents=True, exist_ok=True)
    with open(dst, "wb") as fh:
        writer.write(fh)
    return dst


def parse_page_ranges(expr: str, total_pages: int) -> list[list[int]]:
    """Parse 1-indexed comma-separated page ranges such as '1-3, 5, 7-8'."""
    if total_pages < 1:
        raise ValueError("PDF has no pages")
    tokens = [tok.strip() for tok in expr.split(",") if tok.strip()]
    if not tokens:
        raise ValueError("Page range expression cannot be empty")
    groups: list[list[int]] = []
    for tok in tokens:
        if re.fullmatch(r"\d+", tok):
            num = int(tok)
            if num < 1 or num > total_pages:
                raise ValueError(f"Page {num} is out of bounds (1..{total_pages})")
            groups.append([num])
        elif re.fullmatch(r"\d+\s*-\s*\d+", tok):
            a_str, b_str = tok.split("-", 1)
            start, end = int(a_str.strip()), int(b_str.strip())
            if start < 1 or end > total_pages or start > end:
                raise ValueError(f"Invalid page range '{tok}' for {total_pages}-page PDF")
            groups.append(list(range(start, end + 1)))
        else:
            raise ValueError(f"Malformed page range token: '{tok}'")
    return groups


def split_pdf(src: Path, out_dir: Path, mode: str = "burst", ranges: str | None = None) -> list[Path]:
    """Split a PDF into single-page PDFs ('burst') or range-grouped PDFs ('ranges')."""
    reader = _open_pdf_reader(src)
    total = len(reader.pages)
    mode_key = mode.strip().lower()
    if mode_key == "burst":
        groups = [[idx] for idx in range(1, total + 1)]
    elif mode_key == "ranges":
        if not ranges:
            raise ValueError("Page ranges expression is required when mode='ranges'")
        groups = parse_page_ranges(ranges, total)
    else:
        raise ValueError(f"Unsupported split mode: {mode}")

    out_dir.mkdir(parents=True, exist_ok=True)
    outputs: list[Path] = []
    stem = src.stem
    for idx, page_nums in enumerate(groups, start=1):
        writer = PdfWriter()
        for pno in page_nums:
            writer.add_page(reader.pages[pno - 1])
        label = f"{page_nums[0]}" if len(page_nums) == 1 else f"{page_nums[0]}-{page_nums[-1]}"
        out_path = out_dir / f"{stem}_part_{idx:02d}_p{label}.pdf"
        with open(out_path, "wb") as fh:
            writer.write(fh)
        outputs.append(out_path)
    return outputs


def pdf_to_txt(src: Path, dst: Path) -> Path:
    """Extract readable text from every page of a PDF into a UTF-8 .txt file."""
    reader = _open_pdf_reader(src)
    chunks: list[str] = []
    for idx, page in enumerate(reader.pages, start=1):
        txt = (page.extract_text() or "").strip()
        chunks.append(f"--- Page {idx} ---\n{txt}" if txt else f"--- Page {idx} ---")
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text("\n\n".join(chunks).strip() + "\n", encoding="utf-8")
    return dst


def pdf_to_docx(src: Path, dst: Path) -> Path:
    """Convert extracted PDF text and embedded images into an editable DOCX document."""
    reader = _open_pdf_reader(src)
    doc = Document()
    for idx, page in enumerate(reader.pages, start=1):
        if idx > 1:
            doc.add_page_break()
        doc.add_heading(f"Page {idx}", level=2)
        text = (page.extract_text() or "").strip()
        if text:
            for block in re.split(r"\n{2,}", text):
                cleaned = " ".join(line.strip() for line in block.splitlines() if line.strip())
                if cleaned:
                    doc.add_paragraph(cleaned)
        try:
            for im in page.images:
                try:
                    with Image.open(io.BytesIO(im.data)) as pil_im:
                        rgb = pil_im.convert("RGB")
                        buf = io.BytesIO()
                        rgb.save(buf, format="PNG")
                        buf.seek(0)
                        doc.add_picture(buf, width=Inches(5.5))
                except Exception:
                    continue
        except Exception:
            pass
    dst.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(dst))
    return dst


def _normalize_embedded_pil(img: Image.Image) -> Image.Image:
    """Normalize exotic PDF embedded image modes (RGBA/CMYK/P/LA) cleanly to RGB/L."""
    if img.mode in {"RGBA", "LA"} or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        canvas = Image.new("RGB", rgba.size, (255, 255, 255))
        canvas.paste(rgba, mask=rgba.split()[3])
        return canvas
    if img.mode == "CMYK":
        return img.convert("RGB")
    if img.mode in {"RGB", "L"}:
        return img
    return img.convert("RGB")


def _tier1_lossless_bytes(src_bytes: bytes) -> bytes:
    reader = PdfReader(io.BytesIO(src_bytes))
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    for page in writer.pages:
        try:
            page.compress_content_streams()
        except Exception:
            pass
    writer.add_metadata({})
    try:
        writer.compress_identical_objects(remove_duplicates=True, remove_unreferenced=True)
    except Exception:
        pass
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _tier2_recompress_bytes(
    src_bytes: bytes,
    quality: int,
    scale: float = 1.0,
    max_edge: int | None = None,
) -> bytes:
    reader = PdfReader(io.BytesIO(src_bytes))
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)

    seen_refs: set[tuple[int, int]] = set()
    for page in writer.pages:
        try:
            page.compress_content_streams()
        except Exception:
            pass
        try:
            images = list(page.images)
        except Exception:
            continue
        for img_file in images:
            ref = getattr(img_file, "indirect_reference", None)
            if ref is not None:
                ref_key = (ref.idnum, ref.generation)
                if ref_key in seen_refs:
                    continue
                seen_refs.add(ref_key)
            raw_data = getattr(img_file, "data", None)
            if not raw_data or len(raw_data) < 512:
                continue
            try:
                with Image.open(io.BytesIO(raw_data)) as pil_im:
                    norm = _normalize_embedded_pil(pil_im)
                    if max_edge is not None and max(norm.width, norm.height) > max_edge:
                        edge_scale = max_edge / float(max(norm.width, norm.height))
                        norm = norm.resize(
                            (max(16, int(round(norm.width * edge_scale))), max(16, int(round(norm.height * edge_scale)))),
                            _RESAMPLE,
                        )
                    elif scale < 0.999:
                        norm = norm.resize(
                            (max(16, int(round(norm.width * scale))), max(16, int(round(norm.height * scale)))),
                            _RESAMPLE,
                        )
                    # Verify replacing actually reduces embedded stream footprint
                    probe = io.BytesIO()
                    norm.save(probe, format="JPEG", quality=quality, optimize=True)
                    if len(probe.getvalue()) < len(raw_data):
                        img_file.replace(norm, quality=quality)
            except Exception:
                continue

    writer.add_metadata({})
    try:
        writer.compress_identical_objects(remove_duplicates=True, remove_unreferenced=True)
    except Exception:
        pass
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _assemble_raster_pdf_bytes(pages: list[Image.Image], page_sizes_mm: list[tuple[float, float]], quality: int) -> bytes:
    pdf = FPDF(unit="mm")
    pdf.set_auto_page_break(False)
    pdf.set_margin(0)
    for img, (w_mm, h_mm) in zip(pages, page_sizes_mm):
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=True)
        buf.seek(0)
        pdf.add_page(format=(max(10.0, w_mm), max(10.0, h_mm)))
        pdf.image(buf, x=0, y=0, w=max(10.0, w_mm), h=max(10.0, h_mm))
    return bytes(pdf.output())


def _tier3_raster_target(
    src: Path,
    target_bytes: int,
    min_dpi: int,
    min_quality: int,
) -> tuple[bytes, bool, int, int]:
    reader = _open_pdf_reader(src)
    page_sizes_mm = [
        (float(p.mediabox.width) * 25.4 / 72.0, float(p.mediabox.height) * 25.4 / 72.0)
        for p in reader.pages
    ]

    dpi_steps = [d for d in (180, 140, 110, 90, min_dpi) if d >= min_dpi]
    if min_dpi not in dpi_steps:
        dpi_steps.append(min_dpi)

    best_bytes: bytes | None = None
    best_dpi = dpi_steps[0]
    best_q = 80

    for dpi in dpi_steps:
        rendered = render_pdf_pages(src, dpi=dpi)
        try:
            low_bytes = _assemble_raster_pdf_bytes(rendered, page_sizes_mm, quality=min_quality)
            if best_bytes is None or len(low_bytes) < len(best_bytes):
                best_bytes = low_bytes
                best_dpi = dpi
                best_q = min_quality

            if len(low_bytes) > target_bytes:
                continue

            # Binary search quality inside [min_quality..88]
            lo, hi = min_quality, 88
            cand_best = low_bytes
            cand_q = min_quality
            for _ in range(6):
                if lo > hi:
                    break
                mid = (lo + hi) // 2
                probe = _assemble_raster_pdf_bytes(rendered, page_sizes_mm, quality=mid)
                if len(probe) <= target_bytes:
                    cand_best = probe
                    cand_q = mid
                    lo = mid + 1
                else:
                    hi = mid - 1
            return cand_best, True, dpi, cand_q
        finally:
            for im in rendered:
                im.close()

    assert best_bytes is not None
    return best_bytes, False, best_dpi, best_q


def compress_pdf(
    src: Path,
    dst: Path,
    preset: str | None = None,
    target_bytes: int | None = None,
    preserve_crisp_text: bool = True,
    min_dpi: int = 72,
    min_quality: int = 20,
) -> PdfCompressionResult:
    """Compress a PDF using 3-tier lossless, embedded-image, and optional raster passes."""
    _open_pdf_reader(src)
    src_bytes = src.read_bytes()
    original_bytes = len(src_bytes)

    if target_bytes is not None and original_bytes <= target_bytes:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        return PdfCompressionResult(
            output_path=dst,
            original_bytes=original_bytes,
            output_bytes=original_bytes,
            tier_used=0,
            reached_target=True,
            already_under_target=True,
        )

    tier1 = _tier1_lossless_bytes(src_bytes)
    best_data = tier1 if len(tier1) < original_bytes else src_bytes
    best_tier = 1 if len(tier1) < original_bytes else 0

    if target_bytes is None:
        preset_key = (preset or "medium").lower()
        preset_map = {
            "light": (85, None),
            "medium": (70, 1800),
            "high": (48, 1200),
        }
        if preset_key not in preset_map:
            raise ValueError(f"Unsupported compression preset: {preset}")
        q, max_edge = preset_map[preset_key]
        tier2 = _tier2_recompress_bytes(src_bytes, quality=q, scale=1.0, max_edge=max_edge)
        if len(tier2) < len(best_data):
            best_data = tier2
            best_tier = 2
        if preset_key == "high" and not preserve_crisp_text:
            try:
                raster_data, _, _, _ = _tier3_raster_target(
                    src, target_bytes=max(1, int(original_bytes * 0.55)), min_dpi=max(min_dpi, 110), min_quality=52
                )
                if len(raster_data) < len(best_data):
                    best_data = raster_data
                    best_tier = 3
            except Exception:
                pass
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(best_data)
        return PdfCompressionResult(
            output_path=dst,
            original_bytes=original_bytes,
            output_bytes=len(best_data),
            tier_used=best_tier,
            reached_target=True,
            already_under_target=False,
        )

    # Target bytes specified: check Tier 1 first
    if len(best_data) <= target_bytes:
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(best_data)
        return PdfCompressionResult(
            output_path=dst,
            original_bytes=original_bytes,
            output_bytes=len(best_data),
            tier_used=best_tier,
            reached_target=True,
            already_under_target=False,
        )

    # Tier 2: binary search embedded images across progressive scale steps
    for scale in (1.0, 0.8, 0.65, 0.5, 0.35):
        low_t2 = _tier2_recompress_bytes(src_bytes, quality=min_quality, scale=scale)
        if len(low_t2) < len(best_data):
            best_data = low_t2
            best_tier = 2
        if len(low_t2) <= target_bytes:
            lo, hi = min_quality, 90
            cand_best = low_t2
            for _ in range(6):
                if lo > hi:
                    break
                mid = (lo + hi) // 2
                probe = _tier2_recompress_bytes(src_bytes, quality=mid, scale=scale)
                if len(probe) <= target_bytes:
                    cand_best = probe
                    lo = mid + 1
                else:
                    hi = mid - 1
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(cand_best)
            return PdfCompressionResult(
                output_path=dst,
                original_bytes=original_bytes,
                output_bytes=len(cand_best),
                tier_used=2,
                reached_target=True,
                already_under_target=False,
            )

    # Tier 3: optional page rasterization if user opted out of preserve_crisp_text
    warning: str | None = None
    if not preserve_crisp_text:
        try:
            raster_bytes, hit, used_dpi, used_q = _tier3_raster_target(
                src, target_bytes=target_bytes, min_dpi=min_dpi, min_quality=min_quality
            )
            if len(raster_bytes) < len(best_data):
                best_data = raster_bytes
                best_tier = 3
            if hit:
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(best_data)
                return PdfCompressionResult(
                    output_path=dst,
                    original_bytes=original_bytes,
                    output_bytes=len(best_data),
                    tier_used=3,
                    reached_target=True,
                    already_under_target=False,
                    warning=f"Rasterized pages at {used_dpi} DPI (Q={used_q}) to hit Target MB.",
                )
            warning = (
                f"Reached readability floor ({used_dpi} DPI, Q={used_q}); "
                "best achievable size exceeds requested target."
            )
        except Exception as exc:
            warning = f"Rasterization unavailable ({exc}); returned best text-preserving compression."
    else:
        warning = (
            "Preserved crisp vector text; enable 'Strict target MB (rasterize)' to shrink further."
        )

    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(best_data)
    return PdfCompressionResult(
        output_path=dst,
        original_bytes=original_bytes,
        output_bytes=len(best_data),
        tier_used=best_tier,
        reached_target=False,
        already_under_target=False,
        warning=warning,
    )
