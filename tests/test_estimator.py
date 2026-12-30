import random

from fpdf import FPDF
from PIL import Image
from pptx import Presentation
from pptx.util import Inches

from app.engines.estimator import allocate_batch_budgets, estimate_file
from app.engines.fonts import configure_fpdf_fonts
from app.models import FeasibilityStatus


def _make_jpg(path, w=900, h=600):
    rng = random.Random(21)
    raw = bytes(rng.randrange(0, 256) for _ in range(w * h * 3))
    Image.frombytes("RGB", (w, h), raw).save(path, format="JPEG", quality=95)


def _make_text_pdf(path, pages=3):
    pdf = FPDF()
    fam = configure_fpdf_fonts(pdf, "Sample text")
    for i in range(pages):
        pdf.add_page()
        pdf.set_font(fam, size=12)
        pdf.multi_cell(0, 7, ("Sample clean vector text paragraph line.\n" * 18) + f"Page {i+1}")
    pdf.output(str(path))


def test_estimate_file_classifies_achievable_already_under_and_below_floor(tmp_path):
    img = tmp_path / "photo.jpg"
    _make_jpg(img, w=900, h=600)
    orig = img.stat().st_size

    est_ok = estimate_file(img, target_bytes=int(orig * 0.5), preset=None)
    assert est_ok.feasibility in {FeasibilityStatus.ACHIEVABLE, FeasibilityStatus.TIGHT_QUALITY_TRADEOFF}
    assert est_ok.estimated_min_bytes <= est_ok.estimated_recommended_bytes < orig

    est_under = estimate_file(img, target_bytes=orig + 100_000, preset=None)
    assert est_under.feasibility == FeasibilityStatus.ALREADY_UNDER_TARGET

    pdf = tmp_path / "text_only.pdf"
    _make_text_pdf(pdf, pages=4)
    est_floor = estimate_file(pdf, target_bytes=1500, preset=None, preserve_crisp_text=True)
    assert est_floor.feasibility == FeasibilityStatus.BELOW_FLOOR
    assert "text" in est_floor.strategy_hint.lower() or "raster" in est_floor.strategy_hint.lower()


def test_allocate_batch_budgets_handles_mixed_compressibility(tmp_path):
    small_txt = tmp_path / "notes.txt"
    small_txt.write_text("Important tiny note\n" * 200, encoding="utf-8")
    img_a = tmp_path / "a.jpg"
    img_b = tmp_path / "b.jpg"
    _make_jpg(img_a, w=900, h=650)
    _make_jpg(img_b, w=700, h=500)

    total_target = 260_000
    batch = allocate_batch_budgets([small_txt, img_a, img_b], total_target_bytes=total_target)

    assert len(batch.items) == 3
    allocated_sum = sum(item.allocated_target_bytes for item in batch.items if item.allocated_target_bytes is not None)
    assert allocated_sum <= total_target
    # Tiny text stays untouched/near original rather than crushed below floor
    assert batch.items[0].allocated_target_bytes <= small_txt.stat().st_size
    assert batch.items[1].allocated_target_bytes > batch.items[2].allocated_target_bytes


def test_estimate_unconverted_pptx_to_pdf_returns_positive_range(tmp_path):
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    pic = tmp_path / "pic.jpg"
    _make_jpg(pic, w=500, h=350)
    slide.shapes.add_picture(str(pic), Inches(1), Inches(1), width=Inches(5))
    pptx_path = tmp_path / "deck.pptx"
    prs.save(str(pptx_path))

    est = estimate_file(pptx_path, target_bytes=180_000, preset=None, convert_to_pdf=True)
    assert est.estimated_min_bytes > 0
    assert est.estimated_recommended_bytes >= est.estimated_min_bytes
