"""Self-contained image inspection, format conversion, PDF assembly, and Target-MB auto-tuner."""

from __future__ import annotations

from dataclasses import dataclass
import io
from pathlib import Path
import shutil
from typing import Any

from fpdf import FPDF
from PIL import Image, ImageOps, UnidentifiedImageError

MAX_IMAGE_PIXELS = 100_000_000
Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tiff", ".tif"}

_FORMAT_ALIASES = {
    "jpg": "JPEG",
    "jpeg": "JPEG",
    "png": "PNG",
    "webp": "WEBP",
    "bmp": "BMP",
    "tif": "TIFF",
    "tiff": "TIFF",
}

_PRESET_SETTINGS = {
    "light": (88, None),
    "medium": (72, 2200),
    "high": (50, 1600),
}

_RESAMPLE = getattr(Image, "Resampling", Image).LANCZOS


@dataclass(frozen=True)
class ImageCompressionResult:
    """Summary of an image compression or Target-MB auto-tuning run."""

    output_path: Path
    original_bytes: int
    output_bytes: int
    applied_quality: int | None
    applied_scale: float
    reached_target: bool
    already_under_target: bool
    converted_format: str | None = None
    warning: str | None = None


def _normalize_format(fmt: str) -> tuple[str, str]:
    key = fmt.strip().lower().lstrip(".")
    if key not in _FORMAT_ALIASES:
        raise ValueError(f"Unsupported target image format: {fmt}")
    ext = "jpg" if key == "jpeg" else key
    return ext, _FORMAT_ALIASES[key]


def _open_image_transposed(path: Path) -> tuple[Image.Image, dict[str, Any]]:
    try:
        with Image.open(path) as raw:
            if (raw.width * raw.height) > MAX_IMAGE_PIXELS:
                raise ValueError(f"Image '{path.name}' exceeds the 100M pixel safety limit.")
            raw_fmt = (raw.format or path.suffix.lstrip(".")).upper()
            raw_exif = raw.getexif()
            exif_orientation = raw_exif.get(274)
            icc_profile = raw.info.get("icc_profile")
            transposed = ImageOps.exif_transpose(raw)
            transposed.load()
            kept_exif: bytes | None = None
            try:
                if raw_exif:
                    raw_exif[274] = 1
                    kept_exif = raw_exif.tobytes()
            except Exception:
                kept_exif = None
            meta = {
                "width": transposed.width,
                "height": transposed.height,
                "format": raw_fmt,
                "has_alpha": "A" in transposed.getbands() or "transparency" in transposed.info,
                "exif_orientation": exif_orientation,
                "exif_bytes": kept_exif,
                "icc_profile": icc_profile,
            }
            return transposed.copy(), meta
    except Image.DecompressionBombError as exc:
        raise ValueError(f"Image '{path.name}' exceeds the 100M pixel safety limit.") from exc
    except ValueError:
        raise
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError(f"Invalid or unsupported image: {path.name}") from exc


def inspect_image(path: Path) -> dict[str, Any]:
    """Return dimensions, format, alpha status, and EXIF orientation for an image."""
    img, meta = _open_image_transposed(path)
    img.close()
    return meta


def _prepare_for_pil_format(img: Image.Image, pil_format: str) -> Image.Image:
    """Flatten alpha onto white matte for formats without transparency support."""
    if pil_format in {"JPEG", "BMP"}:
        if img.mode in {"RGBA", "LA"} or (img.mode == "P" and "transparency" in img.info):
            rgba = img.convert("RGBA")
            canvas = Image.new("RGB", rgba.size, (255, 255, 255))
            canvas.paste(rgba, mask=rgba.split()[3])
            return canvas
        if img.mode != "RGB":
            return img.convert("RGB")
        return img
    if pil_format == "PNG" and img.mode == "CMYK":
        return img.convert("RGB")
    if pil_format == "WEBP" and img.mode not in {"RGB", "RGBA"}:
        return img.convert("RGBA" if "A" in img.getbands() else "RGB")
    return img


def _encode_bytes(
    img: Image.Image,
    pil_format: str,
    quality: int | None = None,
    palette_quantize: bool = False,
    strip_metadata: bool = True,
    exif_bytes: bytes | None = None,
    icc_profile: bytes | None = None,
) -> bytes:
    prepared = _prepare_for_pil_format(img, pil_format)
    buf = io.BytesIO()
    kwargs: dict[str, Any] = {}
    if pil_format == "JPEG":
        kwargs["quality"] = quality if quality is not None else 90
        kwargs["optimize"] = True
    elif pil_format == "WEBP":
        kwargs["quality"] = quality if quality is not None else 85
        kwargs["method"] = 4
    elif pil_format == "PNG":
        kwargs["optimize"] = True
        if palette_quantize:
            if prepared.mode == "RGBA":
                prepared = prepared.quantize(colors=256)
            else:
                prepared = prepared.convert("RGB").quantize(colors=256)
    elif pil_format == "TIFF":
        kwargs["compression"] = "tiff_deflate"

    if not strip_metadata:
        if exif_bytes and pil_format in {"JPEG", "WEBP", "TIFF"}:
            kwargs["exif"] = exif_bytes
        if icc_profile and pil_format in {"JPEG", "PNG", "WEBP", "TIFF"}:
            kwargs["icc_profile"] = icc_profile

    prepared.save(buf, format=pil_format, **kwargs)
    return buf.getvalue()


def convert_image(
    src: Path,
    dst: Path,
    target_format: str,
    quality: int | None = None,
    strip_metadata: bool = True,
) -> Path:
    """Convert an image file cleanly to target_format at dst."""
    _, pil_format = _normalize_format(target_format)
    img, meta = _open_image_transposed(src)
    try:
        data = _encode_bytes(
            img,
            pil_format,
            quality=quality,
            strip_metadata=strip_metadata,
            exif_bytes=meta.get("exif_bytes"),
            icc_profile=meta.get("icc_profile"),
        )
    finally:
        img.close()
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(data)
    return dst


def images_to_pdf(sources: list[Path], dst: Path, page_size: str = "fit") -> Path:
    """Pack one or more images in order into a single PDF document."""
    if not sources:
        raise ValueError("No images provided for PDF creation")

    size_key = page_size.strip().lower()
    if size_key not in {"fit", "a4", "letter"}:
        raise ValueError(f"Unsupported PDF page size: {page_size}")

    pdf = FPDF(unit="mm")
    pdf.set_auto_page_break(False)
    pdf.set_margin(0)

    for src in sources:
        img, _ = _open_image_transposed(src)
        try:
            rgb = _prepare_for_pil_format(img, "JPEG")
            w_px, h_px = rgb.size
            # Convert pixels at 96 DPI -> mm
            w_mm = max(10.0, w_px * 25.4 / 96.0)
            h_mm = max(10.0, h_px * 25.4 / 96.0)

            img_buf = io.BytesIO()
            rgb.save(img_buf, format="JPEG", quality=92, optimize=True)
            img_buf.seek(0)

            if size_key == "fit":
                pdf.add_page(format=(w_mm, h_mm))
                pdf.image(img_buf, x=0, y=0, w=w_mm, h=h_mm)
            else:
                std_fmt = "A4" if size_key == "a4" else "Letter"
                pdf.add_page(format=std_fmt)
                margin = 10.0
                avail_w = pdf.w - 2 * margin
                avail_h = pdf.h - 2 * margin
                scale = min(avail_w / w_mm, avail_h / h_mm)
                draw_w = w_mm * scale
                draw_h = h_mm * scale
                x = (pdf.w - draw_w) / 2.0
                y = (pdf.h - draw_h) / 2.0
                pdf.image(img_buf, x=x, y=y, w=draw_w, h=draw_h)
        finally:
            img.close()

    dst.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(dst))
    return dst


def _resize_to_max_edge(img: Image.Image, max_edge: int) -> tuple[Image.Image, float]:
    longest = max(img.width, img.height)
    if longest <= max_edge:
        return img, 1.0
    scale = max_edge / float(longest)
    new_size = (max(1, int(round(img.width * scale))), max(1, int(round(img.height * scale))))
    return img.resize(new_size, _RESAMPLE), round(scale, 3)


def _scale_image(img: Image.Image, scale: float) -> Image.Image:
    if scale >= 0.999:
        return img
    new_size = (max(1, int(round(img.width * scale))), max(1, int(round(img.height * scale))))
    return img.resize(new_size, _RESAMPLE)


def _binary_search_lossy(
    img: Image.Image,
    pil_format: str,
    target_bytes: int,
    min_quality: int,
    max_quality: int = 95,
    strip_metadata: bool = True,
    exif_bytes: bytes | None = None,
    icc_profile: bytes | None = None,
) -> tuple[bytes, int, bool]:
    """Binary-search quality inside [min_quality, max_quality] to stay <= target_bytes."""
    low_data = _encode_bytes(
        img,
        pil_format,
        quality=min_quality,
        strip_metadata=strip_metadata,
        exif_bytes=exif_bytes,
        icc_profile=icc_profile,
    )
    if len(low_data) > target_bytes:
        return low_data, min_quality, False

    best_data = low_data
    best_q = min_quality
    lo = min_quality
    hi = max_quality

    for _ in range(7):
        if lo > hi:
            break
        mid = (lo + hi) // 2
        candidate = _encode_bytes(
            img,
            pil_format,
            quality=mid,
            strip_metadata=strip_metadata,
            exif_bytes=exif_bytes,
            icc_profile=icc_profile,
        )
        if len(candidate) <= target_bytes:
            best_data = candidate
            best_q = mid
            lo = mid + 1
        else:
            hi = mid - 1
    return best_data, best_q, True


def _compress_lossy_to_target(
    img: Image.Image,
    pil_format: str,
    target_bytes: int,
    min_quality: int,
    strip_metadata: bool = True,
    exif_bytes: bytes | None = None,
    icc_profile: bytes | None = None,
) -> tuple[bytes, int, float, bool]:
    """Binary-search quality and progressively downscale to hit target_bytes."""
    best_data, best_q, hit = _binary_search_lossy(
        img,
        pil_format,
        target_bytes,
        min_quality,
        strip_metadata=strip_metadata,
        exif_bytes=exif_bytes,
        icc_profile=icc_profile,
    )
    best_scale = 1.0
    if hit:
        return best_data, best_q, best_scale, True
    for scale in (0.9, 0.78, 0.65, 0.52, 0.4, 0.3, 0.22, 0.16, 0.12):
        scaled = _scale_image(img, scale)
        floor_q = min_quality if scale >= 0.3 else min(min_quality, 14)
        cand_data, cand_q, cand_hit = _binary_search_lossy(
            scaled,
            pil_format,
            target_bytes,
            floor_q,
            max_quality=92,
            strip_metadata=strip_metadata,
            exif_bytes=exif_bytes,
            icc_profile=icc_profile,
        )
        if len(cand_data) < len(best_data):
            best_data, best_q, best_scale = cand_data, cand_q, scale
        if cand_hit:
            return best_data, best_q, best_scale, True
    return best_data, best_q, best_scale, False


def compress_image(
    src: Path,
    dst: Path,
    preset: str | None = None,
    target_bytes: int | None = None,
    allow_image_format_fallback: bool = False,
    min_quality: int = 20,
    strip_metadata: bool = True,
) -> ImageCompressionResult:
    """Compress an image via preset or Target-MB binary-search auto-tuner."""
    original_bytes = src.stat().st_size
    ext, pil_format = _normalize_format(src.suffix)

    img, meta = _open_image_transposed(src)
    exif_b = meta.get("exif_bytes")
    icc_b = meta.get("icc_profile")
    try:
        if target_bytes is not None and original_bytes <= target_bytes:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            return ImageCompressionResult(
                output_path=dst,
                original_bytes=original_bytes,
                output_bytes=original_bytes,
                applied_quality=None,
                applied_scale=1.0,
                reached_target=True,
                already_under_target=True,
            )
        if target_bytes is None:
            preset_key = (preset or "medium").lower()
            if preset_key not in _PRESET_SETTINGS:
                raise ValueError(f"Unsupported compression preset: {preset}")
            q, max_edge = _PRESET_SETTINGS[preset_key]
            working = img
            scale = 1.0
            if max_edge is not None:
                working, scale = _resize_to_max_edge(img, max_edge)
            data = _encode_bytes(
                working,
                pil_format,
                quality=q,
                palette_quantize=(pil_format == "PNG" and preset_key in {"medium", "high"}),
                strip_metadata=strip_metadata,
                exif_bytes=exif_b,
                icc_profile=icc_b,
            )
            warning = None
            if len(data) >= original_bytes and scale == 1.0:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                return ImageCompressionResult(
                    output_path=dst,
                    original_bytes=original_bytes,
                    output_bytes=original_bytes,
                    applied_quality=q,
                    applied_scale=1.0,
                    reached_target=True,
                    already_under_target=False,
                    warning="File is already well-optimized; original preserved.",
                )
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
            return ImageCompressionResult(
                output_path=dst,
                original_bytes=original_bytes,
                output_bytes=len(data),
                applied_quality=q if pil_format in {"JPEG", "WEBP"} else None,
                applied_scale=scale,
                reached_target=True,
                already_under_target=False,
                warning=warning,
            )

        # Target-bytes auto-tuner
        if pil_format in {"JPEG", "WEBP"}:
            best_data, best_q, best_scale, hit = _compress_lossy_to_target(
                img,
                pil_format,
                target_bytes,
                min_quality,
                strip_metadata=strip_metadata,
                exif_bytes=exif_b,
                icc_profile=icc_b,
            )
            warning = None if hit else f"Reached readability floor (quality={best_q}, scale={int(best_scale*100)}%)."
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(best_data)
            return ImageCompressionResult(
                output_path=dst,
                original_bytes=original_bytes,
                output_bytes=len(best_data),
                applied_quality=best_q,
                applied_scale=best_scale,
                reached_target=hit,
                already_under_target=False,
                warning=warning,
            )

        # PNG / BMP / TIFF path: try palette quantization + downscale first
        best_data = _encode_bytes(img, pil_format, palette_quantize=(pil_format == "PNG"))
        best_scale = 1.0
        hit = len(best_data) <= target_bytes

        if not hit and not allow_image_format_fallback:
            for scale in (0.85, 0.7, 0.55, 0.4, 0.3, 0.22, 0.15):
                scaled = _scale_image(img, scale)
                cand = _encode_bytes(scaled, pil_format, palette_quantize=(pil_format == "PNG"))
                if len(cand) < len(best_data):
                    best_data = cand
                    best_scale = scale
                if len(cand) <= target_bytes:
                    hit = True
                    break

        if not hit and allow_image_format_fallback:
            fallback_ext, fallback_pil = ("webp", "WEBP")
            best_data, best_q, best_scale, hit = _compress_lossy_to_target(
                img,
                fallback_pil,
                target_bytes,
                min_quality,
                strip_metadata=strip_metadata,
                exif_bytes=exif_b,
                icc_profile=icc_b,
            )
            out_dst = dst.with_suffix(f".{fallback_ext}")
            out_dst.parent.mkdir(parents=True, exist_ok=True)
            out_dst.write_bytes(best_data)
            return ImageCompressionResult(
                output_path=out_dst,
                original_bytes=original_bytes,
                output_bytes=len(best_data),
                applied_quality=best_q,
                applied_scale=best_scale,
                reached_target=hit,
                already_under_target=False,
                converted_format=fallback_ext,
                warning=(
                    f"Converted {ext.upper()} to {fallback_ext.upper()} to meet Target MB cleanly."
                    if hit
                    else f"Converted to {fallback_ext.upper()} and reached readability floor."
                ),
            )

        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(best_data)
        return ImageCompressionResult(
            output_path=dst,
            original_bytes=original_bytes,
            output_bytes=len(best_data),
            applied_quality=None,
            applied_scale=best_scale,
            reached_target=hit,
            already_under_target=False,
            warning=None if hit else f"{ext.upper()} reached lossless/palette floor without format conversion.",
        )
    finally:
        img.close()
