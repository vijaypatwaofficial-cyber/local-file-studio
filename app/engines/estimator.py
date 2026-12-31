"""Fast pre-compression size estimator and total-batch byte-budget allocator."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import zipfile

from app.engines.images import IMAGE_EXTENSIONS, _encode_bytes, _open_image_transposed, _scale_image
from app.engines.pdf_engine import inspect_pdf
from app.engines.video import VIDEO_EXTENSIONS
from app.models import FeasibilityStatus


@dataclass(frozen=True)
class ItemEstimate:
    """Estimated compression bounds and feasibility for a single file."""

    path: Path
    original_bytes: int
    estimated_min_bytes: int
    estimated_recommended_bytes: int
    feasibility: FeasibilityStatus
    strategy_hint: str
    allocated_target_bytes: int | None = None


@dataclass(frozen=True)
class BatchBudgetResult:
    """Proportional batch budget allocation across multiple files."""

    items: list[ItemEstimate]
    total_original_bytes: int
    total_estimated_min_bytes: int
    total_estimated_recommended_bytes: int
    overall_feasibility: FeasibilityStatus
    summary_hint: str


def _classify_feasibility(
    baseline_bytes: int,
    est_min: int,
    est_rec: int,
    target_bytes: int | None,
) -> FeasibilityStatus:
    if target_bytes is None:
        return FeasibilityStatus.ACHIEVABLE
    if baseline_bytes <= target_bytes:
        return FeasibilityStatus.ALREADY_UNDER_TARGET
    if target_bytes >= est_rec:
        return FeasibilityStatus.ACHIEVABLE
    if target_bytes >= est_min:
        return FeasibilityStatus.TIGHT_QUALITY_TRADEOFF
    return FeasibilityStatus.BELOW_FLOOR


def _estimate_image(
    path: Path,
    original_bytes: int,
    target_bytes: int | None,
    preset: str | None,
    convert_to_pdf: bool,
    allow_image_format_fallback: bool,
) -> ItemEstimate:
    ext = path.suffix.lower()
    pil_fmt = "WEBP" if ext == ".webp" else ("JPEG" if ext in {".jpg", ".jpeg"} else "PNG")
    try:
        img, _ = _open_image_transposed(path)
    except Exception:
        return ItemEstimate(
            path=path,
            original_bytes=original_bytes,
            estimated_min_bytes=original_bytes,
            estimated_recommended_bytes=original_bytes,
            feasibility=FeasibilityStatus.BELOW_FLOOR,
            strategy_hint="Could not inspect image header; check file validity.",
            allocated_target_bytes=target_bytes,
        )

    try:
        if convert_to_pdf:
            rec_data = _encode_bytes(img, "JPEG", quality=75)
            min_data = _encode_bytes(_scale_image(img, 0.5), "JPEG", quality=28)
            est_rec = len(rec_data) + 2500
            est_min = len(min_data) + 2500
            feas = _classify_feasibility(est_rec, est_min, est_rec, target_bytes)
            hint = "Converts image into PDF and auto-tunes embedded JPEG payload."
        elif pil_fmt in {"JPEG", "WEBP"} or allow_image_format_fallback:
            probe_fmt = "WEBP" if (pil_fmt == "PNG" and allow_image_format_fallback) else ("JPEG" if pil_fmt == "PNG" else pil_fmt)
            q_rec = {"light": 88, "medium": 72, "high": 50}.get((preset or "medium").lower(), 72)
            rec_data = _encode_bytes(img, probe_fmt, quality=q_rec)
            min_data = _encode_bytes(_scale_image(img, 0.45), probe_fmt, quality=24)
            est_rec = min(original_bytes, len(rec_data)) if not allow_image_format_fallback else len(rec_data)
            est_min = min(est_rec, len(min_data))
            feas = _classify_feasibility(original_bytes, est_min, est_rec, target_bytes)
            hint = (
                "Already smaller than target; original preserved untouched."
                if feas == FeasibilityStatus.ALREADY_UNDER_TARGET
                else (
                    "Auto-tuner will optimize quality"
                    + (" and convert PNG -> WebP if needed." if allow_image_format_fallback and ext == ".png" else " and resolution if needed.")
                )
            )
        else:
            # Lossless PNG/BMP/TIFF without format conversion
            rec_data = _encode_bytes(img, pil_fmt, palette_quantize=(pil_fmt == "PNG"))
            min_data = _encode_bytes(_scale_image(img, 0.45), pil_fmt, palette_quantize=(pil_fmt == "PNG"))
            est_rec = min(original_bytes, len(rec_data))
            est_min = min(est_rec, len(min_data))
            feas = _classify_feasibility(original_bytes, est_min, est_rec, target_bytes)
            hint = (
                "Already smaller than target; original preserved untouched."
                if feas == FeasibilityStatus.ALREADY_UNDER_TARGET
                else "Lossless PNG/bitmap floor; enable WebP/JPG fallback for much smaller sizes."
            )
    finally:
        img.close()

    return ItemEstimate(
        path=path,
        original_bytes=original_bytes,
        estimated_min_bytes=max(512, est_min),
        estimated_recommended_bytes=max(512, est_rec),
        feasibility=feas,
        strategy_hint=hint,
        allocated_target_bytes=target_bytes,
    )


def _estimate_pdf(
    path: Path,
    original_bytes: int,
    target_bytes: int | None,
    preset: str | None,
    preserve_crisp_text: bool,
) -> ItemEstimate:
    try:
        info = inspect_pdf(path)
    except Exception:
        return ItemEstimate(
            path=path,
            original_bytes=original_bytes,
            estimated_min_bytes=original_bytes,
            estimated_recommended_bytes=original_bytes,
            feasibility=FeasibilityStatus.BELOW_FLOOR,
            strategy_hint="Could not inspect PDF structure; file may be corrupted.",
            allocated_target_bytes=target_bytes,
        )

    pages = max(1, info.get("page_count") or 1)
    img_bytes = info["embedded_image_bytes"]
    non_img_bytes = max(4096, original_bytes - img_bytes)

    if img_bytes > 0:
        est_rec = int(non_img_bytes * 0.82 + img_bytes * 0.25)
        est_min_crisp = int(non_img_bytes * 0.72 + img_bytes * 0.05)
    else:
        est_rec = int(original_bytes * 0.90)
        est_min_crisp = int(original_bytes * 0.75)

    est_min_raster = max(6144, pages * 9_500)
    est_min = est_min_crisp if preserve_crisp_text else min(est_min_crisp, est_min_raster)
    est_rec = max(est_min, min(original_bytes, est_rec))
    feas = _classify_feasibility(original_bytes, est_min, est_rec, target_bytes)

    if feas == FeasibilityStatus.ALREADY_UNDER_TARGET:
        hint = "Already under target size; PDF will stay untouched."
    elif img_bytes > 0 and feas != FeasibilityStatus.BELOW_FLOOR:
        hint = f"Will recompress {info['embedded_image_count']} embedded image(s) while keeping crisp vector text."
    elif preserve_crisp_text:
        min_kb = max(1.0, est_min / 1024.0)
        hint = (
            f"Best with crisp text: ~{min_kb:.1f} KB — "
            "click Compress aggressively (rasterize pages) or uncheck Preserve crisp text to hit lower KB targets."
        )
    else:
        hint = f"Will rasterize {pages} page(s) to compact JPEG streams (down to ~28 DPI / grayscale if needed) to hit target."

    return ItemEstimate(
        path=path,
        original_bytes=original_bytes,
        estimated_min_bytes=max(1024, est_min),
        estimated_recommended_bytes=max(1024, est_rec),
        feasibility=feas,
        strategy_hint=hint,
        allocated_target_bytes=target_bytes,
    )


def _estimate_ooxml(
    path: Path,
    original_bytes: int,
    target_bytes: int | None,
    convert_to_pdf: bool,
) -> ItemEstimate:
    media_bytes = 0
    try:
        with zipfile.ZipFile(path, "r") as zf:
            for info in zf.infolist():
                low = info.filename.lower()
                if (low.startswith("ppt/media/") or low.startswith("word/media/")) and any(
                    low.endswith(ext) for ext in (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff")
                ):
                    media_bytes += info.compress_size
    except Exception:
        media_bytes = 0

    non_media = max(4096, original_bytes - media_bytes)
    if convert_to_pdf:
        est_rec = max(8192, int(non_media * 0.8 + media_bytes * 0.45))
        est_min = max(4096, int(non_media * 0.45 + media_bytes * 0.12))
        hint = "Converts document to PDF, then compresses PDF streams and images."
        feas = _classify_feasibility(max(est_rec, original_bytes), est_min, est_rec, target_bytes)
    else:
        est_rec = int(non_media + media_bytes * 0.35) if media_bytes else original_bytes
        est_min = int(non_media + media_bytes * 0.12) if media_bytes else original_bytes
        feas = _classify_feasibility(original_bytes, est_min, est_rec, target_bytes)
        hint = (
            "Already under target MB."
            if feas == FeasibilityStatus.ALREADY_UNDER_TARGET
            else (
                "Will optimize embedded Office media images while preserving editable document."
                if media_bytes > 0
                else "Document has minimal embedded media; already near minimum OOXML size."
            )
        )

    return ItemEstimate(
        path=path,
        original_bytes=original_bytes,
        estimated_min_bytes=max(1024, est_min),
        estimated_recommended_bytes=max(1024, est_rec),
        feasibility=feas,
        strategy_hint=hint,
        allocated_target_bytes=target_bytes,
    )


def estimate_file(
    path: Path,
    target_bytes: int | None,
    preset: str | None,
    preserve_crisp_text: bool = True,
    convert_to_pdf: bool = False,
    allow_image_format_fallback: bool = False,
) -> ItemEstimate:
    """Estimate achievable compressed size and feasibility for a single file."""
    original_bytes = path.stat().st_size
    ext = path.suffix.lower()

    if ext in IMAGE_EXTENSIONS:
        return _estimate_image(
            path, original_bytes, target_bytes, preset, convert_to_pdf, allow_image_format_fallback
        )
    if ext in VIDEO_EXTENSIONS:
        est_rec = max(16384, int(original_bytes * 0.45))
        est_min = max(12288, int(original_bytes * 0.12))
        feas = _classify_feasibility(original_bytes, est_min, est_rec, target_bytes)
        hint = (
            "Already under target size; video will stay untouched."
            if feas == FeasibilityStatus.ALREADY_UNDER_TARGET
            else f"Compresses {ext.lstrip('.').upper()} video natively via ffmpeg (keeps real video format)."
        )
        return ItemEstimate(
            path=path,
            original_bytes=original_bytes,
            estimated_min_bytes=est_min,
            estimated_recommended_bytes=est_rec,
            feasibility=feas,
            strategy_hint=hint,
            allocated_target_bytes=target_bytes,
        )
    if ext == ".pdf":
        return _estimate_pdf(path, original_bytes, target_bytes, preset, preserve_crisp_text)
    if ext in {".pptx", ".docx", ".xlsx"}:
        return _estimate_ooxml(path, original_bytes, target_bytes, convert_to_pdf)

    # Text, Markdown, HTML, CSV, ZIP, or generic binary
    if convert_to_pdf:
        est_rec = max(4096, int(original_bytes * 0.9 + 4096))
        est_min = max(3072, int(original_bytes * 0.6 + 3072))
        feas = _classify_feasibility(est_rec, est_min, est_rec, target_bytes)
        hint = "Converts text/structured document into a compact Unicode PDF."
    elif ext == ".zip":
        est_rec = original_bytes
        est_min = original_bytes
        feas = _classify_feasibility(original_bytes, est_min, est_rec, target_bytes)
        hint = "ZIP archive is already deflated; kept untouched."
    else:
        est_rec = int(original_bytes * 0.7) if original_bytes > 8192 else original_bytes
        est_min = int(original_bytes * 0.45) if original_bytes > 8192 else original_bytes
        feas = _classify_feasibility(original_bytes, est_min, est_rec, target_bytes)
        hint = (
            "Already under target MB."
            if feas == FeasibilityStatus.ALREADY_UNDER_TARGET
            else "Small or plain document kept near current size."
        )

    return ItemEstimate(
        path=path,
        original_bytes=original_bytes,
        estimated_min_bytes=max(256, est_min),
        estimated_recommended_bytes=max(256, est_rec),
        feasibility=feas,
        strategy_hint=hint,
        allocated_target_bytes=target_bytes,
    )


def allocate_batch_budgets(
    items: list[Path],
    total_target_bytes: int | None,
    preset: str | None = None,
    preserve_crisp_text: bool = True,
    convert_to_pdf: bool = False,
    allow_image_format_fallback: bool = False,
    combined_pdf: bool = False,
) -> BatchBudgetResult:
    """Distribute a combined Target-MB budget proportionally across batch files."""
    if not items:
        return BatchBudgetResult(
            items=[],
            total_original_bytes=0,
            total_estimated_min_bytes=0,
            total_estimated_recommended_bytes=0,
            overall_feasibility=FeasibilityStatus.ACHIEVABLE,
            summary_hint="Add files to preview size estimates.",
        )

    base_estimates = [
        estimate_file(
            p,
            target_bytes=None,
            preset=preset,
            preserve_crisp_text=preserve_crisp_text,
            convert_to_pdf=convert_to_pdf,
            allow_image_format_fallback=allow_image_format_fallback,
        )
        for p in items
    ]

    total_orig = sum(e.original_bytes for e in base_estimates)
    total_min = sum(e.estimated_min_bytes for e in base_estimates)
    total_rec = sum(e.estimated_recommended_bytes for e in base_estimates)

    if total_target_bytes is None:
        return BatchBudgetResult(
            items=base_estimates,
            total_original_bytes=total_orig,
            total_estimated_min_bytes=total_min,
            total_estimated_recommended_bytes=total_rec,
            overall_feasibility=FeasibilityStatus.ACHIEVABLE,
            summary_hint=f"Preset '{preset or 'medium'}' estimated ~{total_rec // 1024} KB total.",
        )

    zip_overhead = 0 if (combined_pdf or len(items) <= 1) else (len(items) * 128 + 1024)
    usable_budget = max(512, total_target_bytes - zip_overhead)

    if total_orig <= usable_budget:
        allocated = [
            ItemEstimate(
                path=e.path,
                original_bytes=e.original_bytes,
                estimated_min_bytes=e.estimated_min_bytes,
                estimated_recommended_bytes=e.estimated_recommended_bytes,
                feasibility=FeasibilityStatus.ALREADY_UNDER_TARGET,
                strategy_hint="Combined batch already fits inside Target MB.",
                allocated_target_bytes=e.original_bytes,
            )
            for e in base_estimates
        ]
        return BatchBudgetResult(
            items=allocated,
            total_original_bytes=total_orig,
            total_estimated_min_bytes=total_min,
            total_estimated_recommended_bytes=total_rec,
            overall_feasibility=FeasibilityStatus.ALREADY_UNDER_TARGET,
            summary_hint="Batch is already under your Target MB limit.",
        )

    if total_min > usable_budget:
        allocated = [
            ItemEstimate(
                path=e.path,
                original_bytes=e.original_bytes,
                estimated_min_bytes=e.estimated_min_bytes,
                estimated_recommended_bytes=e.estimated_recommended_bytes,
                feasibility=FeasibilityStatus.BELOW_FLOOR,
                strategy_hint=e.strategy_hint,
                allocated_target_bytes=e.estimated_min_bytes,
            )
            for e in base_estimates
        ]
        return BatchBudgetResult(
            items=allocated,
            total_original_bytes=total_orig,
            total_estimated_min_bytes=total_min,
            total_estimated_recommended_bytes=total_rec,
            overall_feasibility=FeasibilityStatus.BELOW_FLOOR,
            summary_hint=f"Minimum combined readable batch size is ~{max(1, (total_min + zip_overhead) // 1024)} KB.",
        )

    # Water-filling distribution across each item's reducible span [min_bytes .. original_bytes]
    headroom = usable_budget - total_min
    spans = [max(0, e.original_bytes - e.estimated_min_bytes) for e in base_estimates]
    total_span = sum(spans)
    last_flex_idx = max((i for i, s in enumerate(spans) if s > 0), default=-1)

    # First pass computes non-last shares cleanly, reserving exact remainder for last_flex_idx
    shares: list[int] = [e.estimated_min_bytes for e in base_estimates]
    for idx, (est, span) in enumerate(zip(base_estimates, spans)):
        if span == 0:
            shares[idx] = est.original_bytes
        elif idx != last_flex_idx and total_span > 0:
            extra = int(headroom * (span / total_span))
            shares[idx] = min(est.original_bytes, est.estimated_min_bytes + extra)
    if last_flex_idx >= 0:
        allocated_others = sum(s for i, s in enumerate(shares) if i != last_flex_idx)
        last_est = base_estimates[last_flex_idx]
        shares[last_flex_idx] = min(
            last_est.original_bytes,
            max(last_est.estimated_min_bytes, usable_budget - allocated_others),
        )

    allocated_items: list[ItemEstimate] = []
    for est, share in zip(base_estimates, shares):
        feas = _classify_feasibility(est.original_bytes, est.estimated_min_bytes, est.estimated_recommended_bytes, share)
        allocated_items.append(
            ItemEstimate(
                path=est.path,
                original_bytes=est.original_bytes,
                estimated_min_bytes=est.estimated_min_bytes,
                estimated_recommended_bytes=est.estimated_recommended_bytes,
                feasibility=feas,
                strategy_hint=est.strategy_hint,
                allocated_target_bytes=share,
            )
        )

    overall = (
        FeasibilityStatus.ACHIEVABLE
        if usable_budget >= total_rec
        else FeasibilityStatus.TIGHT_QUALITY_TRADEOFF
    )
    return BatchBudgetResult(
        items=allocated_items,
        total_original_bytes=total_orig,
        total_estimated_min_bytes=total_min,
        total_estimated_recommended_bytes=total_rec,
        overall_feasibility=overall,
        summary_hint=f"Budget split across {len(items)} files (leaving ~{zip_overhead} B ZIP margin).",
    )
