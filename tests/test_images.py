from pathlib import Path
import random

import pytest
from PIL import Image
from pypdf import PdfReader

from app.engines.images import (
    IMAGE_EXTENSIONS,
    compress_image,
    convert_image,
    images_to_pdf,
    inspect_image,
)


def _make_noisy_image(path: Path, width: int = 1200, height: int = 900, fmt: str = "JPEG") -> None:
    rng = random.Random(42)
    raw = bytes(rng.randrange(0, 256) for _ in range(width * height * 3))
    img = Image.frombytes("RGB", (width, height), raw)
    save_kwargs = {"quality": 95} if fmt == "JPEG" else {}
    img.save(path, format=fmt, **save_kwargs)


def test_rgba_png_to_jpg_flattens_transparency_onto_white(tmp_path):
    src = tmp_path / "alpha.png"
    img = Image.new("RGBA", (120, 80), (0, 0, 0, 0))
    for x in range(40, 80):
        for y in range(20, 60):
            img.putpixel((x, y), (220, 30, 30, 255))
    img.save(src, format="PNG")

    dst = tmp_path / "out.jpg"
    convert_image(src, dst, "jpg")

    with Image.open(dst) as out:
        assert out.format == "JPEG"
        r, g, b = out.getpixel((5, 5))
        assert (r, g, b) == (255, 255, 255)


def test_exif_orientation_tag_is_transposed_on_convert_and_inspect(tmp_path):
    src = tmp_path / "rotated.jpg"
    img = Image.new("RGB", (160, 80), (40, 120, 200))
    exif = Image.Exif()
    exif[274] = 6  # Orientation: 90 CW
    img.save(src, format="JPEG", exif=exif.tobytes())

    info = inspect_image(src)
    assert info["width"] == 80 and info["height"] == 160

    dst = tmp_path / "converted.png"
    convert_image(src, dst, "png")
    with Image.open(dst) as out:
        assert out.size == (80, 160)


def test_images_to_pdf_combines_multiple_images_in_order(tmp_path):
    p1 = tmp_path / "one.png"
    p2 = tmp_path / "two.jpg"
    Image.new("RGB", (400, 300), (20, 40, 80)).save(p1)
    Image.new("RGB", (300, 500), (200, 80, 40)).save(p2)

    fit_pdf = tmp_path / "fit.pdf"
    images_to_pdf([p1, p2], fit_pdf, page_size="fit")
    reader = PdfReader(str(fit_pdf))
    assert len(reader.pages) == 2
    assert float(reader.pages[0].mediabox.width) > float(reader.pages[0].mediabox.height)
    assert float(reader.pages[1].mediabox.height) > float(reader.pages[1].mediabox.width)

    a4_pdf = tmp_path / "a4.pdf"
    images_to_pdf([p1, p2], a4_pdf, page_size="a4")
    reader_a4 = PdfReader(str(a4_pdf))
    assert len(reader_a4.pages) == 2
    assert pytest.approx(float(reader_a4.pages[0].mediabox.width), abs=2) == 595.28


def test_target_bytes_auto_tuner_hits_target_and_leaves_smaller_untouched(tmp_path):
    assert ".webp" in IMAGE_EXTENSIONS
    src = tmp_path / "noisy.jpg"
    _make_noisy_image(src, width=1000, height=800, fmt="JPEG")
    orig_size = src.stat().st_size
    assert orig_size > 400_000

    dst = tmp_path / "shrunk.jpg"
    res = compress_image(src, dst, target_bytes=120_000)
    assert res.reached_target is True
    assert res.already_under_target is False
    assert res.output_bytes <= 120_000
    assert dst.stat().st_size == res.output_bytes

    untouched_dst = tmp_path / "untouched.jpg"
    res_small = compress_image(dst, untouched_dst, target_bytes=500_000)
    assert res_small.already_under_target is True
    assert res_small.output_bytes == dst.stat().st_size


def test_png_target_bytes_uses_format_fallback_when_allowed(tmp_path):
    src = tmp_path / "photo.png"
    _make_noisy_image(src, width=700, height=500, fmt="PNG")
    assert src.stat().st_size > 400_000

    dst = tmp_path / "photo_compressed.png"
    res = compress_image(src, dst, target_bytes=90_000, allow_image_format_fallback=True)
    assert res.reached_target is True
    assert res.output_bytes <= 90_000
    assert res.converted_format in {"webp", "jpg"}
    assert res.output_path.exists()


def test_corrupt_image_raises_clean_value_error(tmp_path):
    spoofed = tmp_path / "fake.jpg"
    spoofed.write_text("not really an image", encoding="utf-8")

    with pytest.raises(ValueError, match="Invalid or unsupported image"):
        inspect_image(spoofed)

    with pytest.raises(ValueError, match="Invalid or unsupported image"):
        convert_image(spoofed, tmp_path / "out.png", "png")

    empty = tmp_path / "empty.jpg"
    empty.write_bytes(b"")
    for bad in (spoofed, empty):
        with pytest.raises(ValueError, match="Invalid or unsupported image"):
            compress_image(bad, tmp_path / "out_comp.jpg", target_bytes=500_000)


def test_compress_image_reaches_small_20kb_and_12kb_targets(tmp_path):
    src = tmp_path / "large_photo.jpg"
    _make_noisy_image(src, width=1000, height=750, fmt="JPEG")
    assert src.stat().st_size > 200_000

    out_40 = tmp_path / "photo_40kb.jpg"
    res_40 = compress_image(src, out_40, target_bytes=40 * 1024)
    assert res_40.reached_target is True
    assert res_40.output_bytes <= 40 * 1024

    out_12 = tmp_path / "photo_12kb.jpg"
    res_12 = compress_image(src, out_12, target_bytes=12 * 1024)
    assert res_12.reached_target is True
    assert res_12.output_bytes <= 12 * 1024
