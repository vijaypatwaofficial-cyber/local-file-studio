import csv
import random

from docx import Document
from docx.shared import Inches
from openpyxl import Workbook, load_workbook
from PIL import Image
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE
from pptx.util import Inches as PptxInches, Pt
from pypdf import PdfReader
import pytest

from app.engines.office_docs import (
    compress_ooxml_media,
    convert_document,
    docx_to_pdf,
    pptx_to_pdf,
    xlsx_to_pdf,
)


def _make_sample_png(path, w=500, h=350, noisy=False):
    if noisy:
        rng = random.Random(11)
        raw = bytes(rng.randrange(0, 256) for _ in range(w * h * 3))
        Image.frombytes("RGB", (w, h), raw).save(path, format="PNG")
    else:
        Image.new("RGB", (w, h), (35, 110, 210)).save(path, format="PNG")


def test_pptx_to_pdf_renders_text_table_image_and_warns_on_chart(tmp_path):
    prs = Presentation()
    prs.slide_width = PptxInches(13.333)
    prs.slide_height = PptxInches(7.5)
    blank = prs.slide_layouts[6]

    slide1 = prs.slides.add_slide(blank)
    fill = slide1.background.fill
    fill.solid()
    fill.fore_color.rgb = RGBColor(240, 245, 255)

    tb = slide1.shapes.add_textbox(PptxInches(0.8), PptxInches(0.6), PptxInches(10), PptxInches(1.5))
    tf = tb.text_frame
    p = tf.paragraphs[0]
    p.text = "Deck Title • Budget ₹50,000 — Q4"
    p.font.size = Pt(28)
    p.font.bold = True

    table_shape = slide1.shapes.add_table(2, 2, PptxInches(0.8), PptxInches(2.3), PptxInches(6), PptxInches(1.8))
    table_shape.table.cell(0, 0).text = "Metric"
    table_shape.table.cell(0, 1).text = "Value"
    table_shape.table.cell(1, 0).text = "Savings"
    table_shape.table.cell(1, 1).text = "82%"

    img_path = tmp_path / "slide_img.png"
    _make_sample_png(img_path, w=300, h=200)
    slide1.shapes.add_picture(str(img_path), PptxInches(7.5), PptxInches(2.3), width=PptxInches(4.2))

    slide2 = prs.slides.add_slide(blank)
    chart_data = CategoryChartData()
    chart_data.categories = ["A", "B"]
    chart_data.add_series("Series 1", (10, 20))
    slide2.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, PptxInches(1), PptxInches(1), PptxInches(6), PptxInches(4), chart_data)

    src = tmp_path / "deck.pptx"
    prs.save(str(src))

    dst = tmp_path / "deck.pdf"
    out, warnings = pptx_to_pdf(src, dst)
    assert out.exists()
    reader = PdfReader(str(out))
    assert len(reader.pages) == 2
    assert float(reader.pages[0].mediabox.width) > float(reader.pages[0].mediabox.height)
    extracted = reader.pages[0].extract_text() or ""
    assert "Deck Title" in extracted
    assert "Savings" in extracted
    assert any("chart" in w.lower() for w in warnings)


def test_docx_roundtrips_and_pdf_with_unicode(tmp_path):
    img_path = tmp_path / "doc_pic.png"
    _make_sample_png(img_path, w=240, h=140)

    doc = Document()
    doc.add_heading("Project Brief • Phase 1", level=1)
    p = doc.add_paragraph("Target budget is ")
    run = p.add_run("₹12,000 — confirmed")
    run.bold = True
    tbl = doc.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "Item"
    tbl.cell(0, 1).text = "Status"
    tbl.cell(1, 0).text = "Offline"
    tbl.cell(1, 1).text = "Ready"
    doc.add_picture(str(img_path), width=Inches(2.5))

    docx_path = tmp_path / "brief.docx"
    doc.save(str(docx_path))

    pdf_out = tmp_path / "brief.pdf"
    docx_to_pdf(docx_path, pdf_out)
    reader = PdfReader(str(pdf_out))
    assert len(reader.pages) >= 1
    assert "Project Brief" in (reader.pages[0].extract_text() or "")

    md_files, _ = convert_document(docx_path, tmp_path / "out_md", "md")
    assert len(md_files) == 1
    assert "# Project Brief" in md_files[0].read_text(encoding="utf-8")

    html_files, _ = convert_document(docx_path, tmp_path / "out_html", "html")
    assert "<h1>" in html_files[0].read_text(encoding="utf-8")

    txt_files, _ = convert_document(docx_path, tmp_path / "out_txt", "txt")
    assert "Target budget" in txt_files[0].read_text(encoding="utf-8")

    # MD -> DOCX and PDF
    md_src = tmp_path / "notes.md"
    md_src.write_text("# Hello — World\n\n- Item one • ₹99\n- Item two\n", encoding="utf-8")
    docx_from_md, _ = convert_document(md_src, tmp_path / "from_md", "docx")
    assert docx_from_md[0].suffix == ".docx"
    assert len(Document(str(docx_from_md[0])).paragraphs) >= 2

    pdf_from_md, _ = convert_document(md_src, tmp_path / "from_md_pdf", "pdf")
    assert "Hello" in (PdfReader(str(pdf_from_md[0])).pages[0].extract_text() or "")


def test_xlsx_and_csv_conversions_and_pdf(tmp_path):
    wb = Workbook()
    ws1 = wb.active
    ws1.title = "Sales"
    ws1.append(["Month", "Amount"])
    ws1.append(["Jan", 100])
    ws2 = wb.create_sheet("Costs")
    ws2.append(["Category", "Total"])
    ws2.append(["Hosting", 0])
    xlsx_path = tmp_path / "finance.xlsx"
    wb.save(str(xlsx_path))

    pdf_out = tmp_path / "finance.pdf"
    xlsx_to_pdf(xlsx_path, pdf_out)
    text = "\n".join(p.extract_text() or "" for p in PdfReader(str(pdf_out)).pages)
    assert "Sales" in text and "Costs" in text and "Hosting" in text

    csv_files, _ = convert_document(xlsx_path, tmp_path / "csvs", "csv")
    assert len(csv_files) == 2

    # CSV -> XLSX & PDF
    csv_src = tmp_path / "items.csv"
    with open(csv_src, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["Name", "Size"])
        w.writerow(["Report", "10MB"])

    xlsx_out, _ = convert_document(csv_src, tmp_path / "csv2xlsx", "xlsx")
    wb2 = load_workbook(str(xlsx_out[0]))
    assert wb2.active["A2"].value == "Report"

    csv_pdf, _ = convert_document(csv_src, tmp_path / "csv2pdf", "pdf")
    assert "Report" in (PdfReader(str(csv_pdf[0])).pages[0].extract_text() or "")


def test_compress_ooxml_media_shrinks_pptx_while_keeping_valid(tmp_path):
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    big_png = tmp_path / "big.png"
    _make_sample_png(big_png, w=900, h=600, noisy=True)
    slide.shapes.add_picture(str(big_png), PptxInches(1), PptxInches(1), width=PptxInches(6))

    src = tmp_path / "heavy.pptx"
    prs.save(str(src))
    orig = src.stat().st_size
    assert orig > 500_000

    dst = tmp_path / "light.pptx"
    res = compress_ooxml_media(src, dst, target_bytes=180_000)
    assert res.reached_target is True
    assert res.output_bytes <= 180_000
    reloaded = Presentation(str(dst))
    assert len(reloaded.slides) == 1


def test_corrupt_office_file_raises_value_error(tmp_path):
    fake = tmp_path / "fake.docx"
    fake.write_text("not a docx", encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid or corrupted"):
        docx_to_pdf(fake, tmp_path / "out.pdf")


def test_htm_extension_and_div_section_html_render_to_pdf(tmp_path):
    htm = tmp_path / "page.htm"
    htm.write_text(
        "<!doctype html><html><body><h1>Header</h1><div>Section One</div><section><article>Visible Paragraph</article></section></body></html>",
        encoding="utf-8",
    )
    out_files, _ = convert_document(htm, tmp_path / "htm_out", "pdf")
    text = "\n".join(p.extract_text() or "" for p in PdfReader(str(out_files[0])).pages)
    assert "Header" in text
    assert "Section One" in text
    assert "Visible Paragraph" in text
