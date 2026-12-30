import random
from pathlib import Path

from docx import Document
from fpdf import FPDF
from PIL import Image
from pypdf import PdfReader
import pytest

from app.engines.fonts import configure_fpdf_fonts
from app.engines.pdf_engine import (
    compress_pdf,
    inspect_pdf,
    merge_pdfs,
    parse_page_ranges,
    pdf_to_docx,
    pdf_to_txt,
    split_pdf,
)
from app.engines.pdf_raster import detect_raster_backend, pdf_to_images


def _make_text_plus_photo_pdf(path: Path, pages: int = 2, img_size: tuple[int, int] = (700, 500), mode: str = "RGB") -> None:
    rng = random.Random(7)
    pdf = FPDF()
    family = configure_fpdf_fonts(pdf, "Quarterly Report • Page")
    for idx in range(pages):
        pdf.add_page()
        pdf.set_font(family, size=14)
        pdf.cell(0, 10, f"Quarterly Report • Page {idx + 1}")
        img_path = path.parent / f"_tmp_img_{idx}.png"
        if mode == "RGBA":
            raw = bytes(rng.randrange(0, 256) for _ in range(img_size[0] * img_size[1] * 4))
            im = Image.frombytes("RGBA", img_size, raw)
        elif mode == "CMYK":
            raw = bytes(rng.randrange(0, 256) for _ in range(img_size[0] * img_size[1] * 4))
            im = Image.frombytes("CMYK", img_size, raw)
            img_path = path.parent / f"_tmp_img_{idx}.jpg"
            im.save(img_path, format="JPEG", quality=95)
            pdf.image(str(img_path), x=15, y=30, w=170)
            continue
        elif mode == "P":
            raw = bytes(rng.randrange(0, 256) for _ in range(img_size[0] * img_size[1] * 3))
            im = Image.frombytes("RGB", img_size, raw).quantize(colors=256)
        else:
            raw = bytes(rng.randrange(0, 256) for _ in range(img_size[0] * img_size[1] * 3))
            im = Image.frombytes("RGB", img_size, raw)
        im.save(img_path, format="PNG")
        pdf.image(str(img_path), x=15, y=30, w=170)
    pdf.output(str(path))


def _make_vector_heavy_pdf(path: Path, pages: int = 8) -> None:
    pdf = FPDF()
    family = configure_fpdf_fonts(pdf, "Vector Drawing Test")
    for p in range(pages):
        pdf.add_page()
        pdf.set_font(family, size=11)
        pdf.cell(0, 8, f"Vector Drawing Test {p + 1}")
        for i in range(600):
            x = 10 + (i % 60) * 3
            y = 25 + (i // 60) * 20
            pdf.rect(x, y, 2.2, 2.2)
    pdf.output(str(path))


def test_detect_raster_backend_and_pdf_to_images(tmp_path):
    backend = detect_raster_backend()
    assert backend in {"pypdfium2", "poppler"}

    pdf_path = tmp_path / "sample.pdf"
    _make_text_plus_photo_pdf(pdf_path, pages=2, img_size=(300, 200))
    out_dir = tmp_path / "imgs"
    imgs = pdf_to_images(pdf_path, out_dir, fmt="png", dpi=110)
    assert len(imgs) == 2
    assert all(p.exists() and p.suffix == ".png" for p in imgs)


def test_merge_split_and_range_parsing(tmp_path):
    p1 = tmp_path / "a.pdf"
    p2 = tmp_path / "b.pdf"
    _make_text_plus_photo_pdf(p1, pages=2, img_size=(120, 90))
    _make_text_plus_photo_pdf(p2, pages=3, img_size=(120, 90))

    merged = tmp_path / "merged.pdf"
    merge_pdfs([p1, p2], merged)
    assert inspect_pdf(merged)["page_count"] == 5

    groups = parse_page_ranges("1-2, 4-5", 5)
    assert groups == [[1, 2], [4, 5]]
    with pytest.raises(ValueError):
        parse_page_ranges("1-9", 5)

    split_dir = tmp_path / "split_ranges"
    parts = split_pdf(merged, split_dir, mode="ranges", ranges="1-2, 3, 4-5")
    assert [inspect_pdf(p)["page_count"] for p in parts] == [2, 1, 2]

    burst_dir = tmp_path / "burst"
    burst = split_pdf(merged, burst_dir, mode="burst")
    assert len(burst) == 5


def test_pdf_to_txt_and_docx(tmp_path):
    src = tmp_path / "doc.pdf"
    _make_text_plus_photo_pdf(src, pages=2, img_size=(120, 90))

    txt = tmp_path / "out.txt"
    pdf_to_txt(src, txt)
    content = txt.read_text(encoding="utf-8")
    assert "Quarterly Report" in content

    docx_path = tmp_path / "out.docx"
    pdf_to_docx(src, docx_path)
    doc = Document(str(docx_path))
    joined = "\n".join(p.text for p in doc.paragraphs)
    assert "Quarterly Report" in joined


def test_compress_pdf_tier2_preserves_text_and_handles_cmyk_rgba_palette(tmp_path):
    for mode in ("RGB", "RGBA", "CMYK", "P"):
        src = tmp_path / f"img_{mode}.pdf"
        _make_text_plus_photo_pdf(src, pages=2, img_size=(650, 450), mode=mode)
        orig = src.stat().st_size
        assert orig > 250_000

        dst = tmp_path / f"shrunk_{mode}.pdf"
        res = compress_pdf(src, dst, target_bytes=160_000, preserve_crisp_text=True)
        assert res.reached_target is True
        assert res.output_bytes <= 160_000
        assert res.tier_used in {1, 2}

        reader = PdfReader(str(dst))
        assert "Quarterly Report" in (reader.pages[0].extract_text() or "")


def test_compress_pdf_tier3_raster_and_floor_guardrail(tmp_path):
    src = tmp_path / "vector.pdf"
    _make_vector_heavy_pdf(src, pages=6)
    orig = src.stat().st_size

    # Small target below text/vector floor when preserve_crisp_text=True vs Tier 3
    dst_strict = tmp_path / "strict.pdf"
    res_strict = compress_pdf(
        src,
        dst_strict,
        target_bytes=max(20_000, int(orig * 0.55)),
        preserve_crisp_text=False,
    )
    assert res_strict.output_bytes <= orig

    # Impossible 2 KB target must stop cleanly at readability floor with warning
    dst_floor = tmp_path / "floor.pdf"
    res_floor = compress_pdf(src, dst_floor, target_bytes=2000, preserve_crisp_text=False)
    assert res_floor.reached_target is False
    assert res_floor.warning is not None
    assert dst_floor.exists()

    # Already under target remains untouched
    dst_ok = tmp_path / "untouched.pdf"
    res_ok = compress_pdf(src, dst_ok, target_bytes=orig + 500_000)
    assert res_ok.already_under_target is True
    assert res_ok.output_bytes == orig


def test_corrupt_pdf_raises_clean_value_error(tmp_path):
    fake = tmp_path / "fake.pdf"
    fake.write_text("not a pdf", encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid or corrupted PDF"):
        inspect_pdf(fake)


def test_compress_pdf_reaches_small_40kb_and_20kb_targets_via_3_passes(tmp_path):
    # Case 1: 1-page PDF with an embedded high-detail image (> 60 KB) hits <= 40 KB and <= 20 KB with crisp text preserved
    img_pdf = tmp_path / "mixed_65kb.pdf"
    _make_text_plus_photo_pdf(img_pdf, pages=1, img_size=(480, 320), mode="RGB")
    assert img_pdf.stat().st_size > 55_000

    out_40 = tmp_path / "mixed_40kb.pdf"
    res_40 = compress_pdf(img_pdf, out_40, target_bytes=40 * 1024, preserve_crisp_text=True)
    assert res_40.reached_target is True
    assert res_40.output_bytes <= 40 * 1024
    assert "Quarterly Report" in (PdfReader(str(out_40)).pages[0].extract_text() or "")

    out_20 = tmp_path / "mixed_20kb.pdf"
    res_20 = compress_pdf(img_pdf, out_20, target_bytes=20 * 1024, preserve_crisp_text=True)
    assert res_20.reached_target is True
    assert res_20.output_bytes <= 20 * 1024

    # Case 2: 1-page vector-dense PDF (~62.5 KB) where Pass 1/2 alone cannot fit <= 40 KB -> clear crisp floor + Pass 3 hits <= 40 KB & <= 20 KB
    import random
    rng = random.Random(7)
    vec_pdf = tmp_path / "vector_1p.pdf"
    pdf = FPDF()
    family = configure_fpdf_fonts(pdf, "Vector floor check")
    pdf.add_page()
    pdf.set_font(family, size=11)
    pdf.cell(0, 8, "Vector floor check")
    for _ in range(3150):
        x1 = round(rng.uniform(10, 195), 2)
        y1 = round(rng.uniform(20, 280), 2)
        pdf.line(x1, y1, round(x1 + rng.uniform(-6, 6), 2), round(y1 + rng.uniform(-6, 6), 2))
    pdf.output(str(vec_pdf))
    vec_orig = vec_pdf.stat().st_size
    assert vec_orig > 55_000

    crisp_out = tmp_path / "vec_crisp.pdf"
    res_crisp = compress_pdf(vec_pdf, crisp_out, target_bytes=40 * 1024, preserve_crisp_text=True)
    assert res_crisp.reached_target is False
    assert "Best with crisp text:" in (res_crisp.warning or "")

    agg_40 = tmp_path / "vec_agg_40.pdf"
    res_agg_40 = compress_pdf(vec_pdf, agg_40, target_bytes=40 * 1024, preserve_crisp_text=False)
    assert res_agg_40.reached_target is True
    assert res_agg_40.output_bytes <= 40 * 1024
    assert res_agg_40.output_bytes < vec_orig

    agg_20 = tmp_path / "vec_agg_20.pdf"
    res_agg_20 = compress_pdf(vec_pdf, agg_20, target_bytes=20 * 1024, preserve_crisp_text=False)
    assert res_agg_20.reached_target is True
    assert res_agg_20.output_bytes <= 20 * 1024
