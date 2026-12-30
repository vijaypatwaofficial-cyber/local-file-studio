from pathlib import Path
import logging

from fpdf import FPDF

from app.engines.fonts import _load_cmap, configure_fpdf_fonts, resolve_font_for_text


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


def test_non_latin_script_selects_os_fallback_or_bundled_safely(tmp_path, caplog):
    text = "नमस्ते भारत — Test"
    path = resolve_font_for_text(text)
    assert path.exists()
    if Path("C:/Windows/Fonts/Nirmala.ttc").exists():
        assert ord("न") in _load_cmap(str(path))

    caplog.set_level(logging.WARNING)
    pdf = FPDF()
    family = configure_fpdf_fonts(pdf, text)
    pdf.add_page()
    pdf.set_font(family, size=12)
    pdf.multi_cell(0, 8, text)
    out = tmp_path / "indic.pdf"
    pdf.output(str(out))
    assert out.exists() and out.stat().st_size > 1000
    if Path("C:/Windows/Fonts/Nirmala.ttc").exists():
        assert not any("missing the following glyphs" in rec.message for rec in caplog.records)
