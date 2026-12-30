"""Self-contained Office & text document converters and OOXML media compressor."""

from __future__ import annotations

import csv
from dataclasses import dataclass
import io
from pathlib import Path
import re
import shutil
from typing import Any
import zipfile

from bs4 import BeautifulSoup
from docx import Document
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph
from fpdf import FPDF
import markdown as md_lib
from openpyxl import Workbook, load_workbook
from PIL import Image
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from app.engines.fonts import configure_fpdf_fonts

_EMU_PER_MM = 914400.0 / 25.4
_RESAMPLE = getattr(Image, "Resampling", Image).LANCZOS


@dataclass(frozen=True)
class OfficeCompressionResult:
    """Result summary from OOXML internal media optimization."""

    output_path: Path
    original_bytes: int
    output_bytes: int
    reached_target: bool
    already_under_target: bool
    warning: str | None = None


def _safe_rgb_from_color(color_obj: Any) -> tuple[int, int, int] | None:
    try:
        rgb = getattr(color_obj, "rgb", None)
        if rgb is not None:
            return (rgb[0], rgb[1], rgb[2])
    except Exception:
        pass
    return None


def _resolve_slide_bg_rgb(slide: Any) -> tuple[int, int, int] | None:
    for owner in (slide, getattr(slide, "slide_layout", None), getattr(getattr(slide, "slide_layout", None), "slide_master", None)):
        if owner is None:
            continue
        try:
            bg = owner.background
            if bg and bg.fill and bg.fill.type == 1:  # MSO_FILL.SOLID
                rgb = _safe_rgb_from_color(bg.fill.fore_color)
                if rgb is not None:
                    return rgb
        except Exception:
            continue
    return None


def _collect_pptx_text(prs: Presentation) -> str:
    chunks: list[str] = []

    def _walk(shapes: Any) -> None:
        for shp in shapes:
            if shp.shape_type == MSO_SHAPE_TYPE.GROUP:
                _walk(shp.shapes)
                continue
            if getattr(shp, "has_text_frame", False):
                chunks.append(shp.text_frame.text)
            if getattr(shp, "has_table", False):
                for row in shp.table.rows:
                    for cell in row.cells:
                        chunks.append(cell.text)

    for slide in prs.slides:
        _walk(slide.shapes)
    return "\n".join(chunks)


def _flatten_pil_for_pdf(img: Image.Image, bg_rgb: tuple[int, int, int] = (255, 255, 255)) -> io.BytesIO:
    buf = io.BytesIO()
    if img.mode in {"RGBA", "LA"} or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        canvas = Image.new("RGB", rgba.size, bg_rgb)
        canvas.paste(rgba, mask=rgba.split()[3])
        canvas.save(buf, format="JPEG", quality=90, optimize=True)
    else:
        img.convert("RGB").save(buf, format="JPEG", quality=90, optimize=True)
    buf.seek(0)
    return buf


def pptx_to_pdf(src: Path, dst: Path) -> tuple[Path, list[str]]:
    """Render a PowerPoint presentation to PDF using built-in Python libraries."""
    try:
        prs = Presentation(str(src))
    except Exception as exc:
        raise ValueError(f"Invalid or corrupted PowerPoint file: {src.name}") from exc

    slide_w_mm = max(50.0, float(prs.slide_width) / _EMU_PER_MM)
    slide_h_mm = max(50.0, float(prs.slide_height) / _EMU_PER_MM)
    sample_text = _collect_pptx_text(prs)

    pdf = FPDF(unit="mm")
    pdf.set_auto_page_break(False)
    pdf.set_margin(0)
    family = configure_fpdf_fonts(pdf, sample_text + " • [Chart omitted]")

    warnings: list[str] = []
    chart_warned = False
    media_warned = False

    def _draw_shape(shp: Any, bg_rgb: tuple[int, int, int]) -> None:
        nonlocal chart_warned, media_warned
        if shp.shape_type == MSO_SHAPE_TYPE.GROUP:
            for child in shp.shapes:
                _draw_shape(child, bg_rgb)
            return

        x = max(0.0, float(shp.left) / _EMU_PER_MM)
        y = max(0.0, float(shp.top) / _EMU_PER_MM)
        w = max(4.0, min(slide_w_mm - x, float(shp.width) / _EMU_PER_MM))
        h = max(4.0, min(slide_h_mm - y, float(shp.height) / _EMU_PER_MM))

        if getattr(shp, "has_chart", False) or shp.shape_type == MSO_SHAPE_TYPE.CHART:
            if not chart_warned:
                warnings.append("Native PowerPoint charts/SmartArt render as simplified placeholders in standalone mode.")
                chart_warned = True
            pdf.set_fill_color(241, 245, 249)
            pdf.set_draw_color(148, 163, 184)
            pdf.rect(x, y, w, h, style="DF")
            pdf.set_text_color(71, 85, 105)
            pdf.set_font(family, size=10)
            pdf.set_xy(x + 3, y + max(2, h / 2 - 4))
            pdf.multi_cell(max(10.0, w - 6), 5, "[Chart / SmartArt Element]", align="C")
            return

        if shp.shape_type == MSO_SHAPE_TYPE.PICTURE:
            try:
                blob = shp.image.blob
                with Image.open(io.BytesIO(blob)) as im:
                    buf = _flatten_pil_for_pdf(im, bg_rgb=bg_rgb)
                    pdf.image(buf, x=x, y=y, w=w, h=h)
            except Exception:
                if not media_warned:
                    warnings.append("Some vector WMF/EMF or unsupported slide media were skipped.")
                    media_warned = True
            return

        # Optional fill on auto-shapes/textboxes
        try:
            if hasattr(shp, "fill") and shp.fill.type == 1:
                fill_rgb = _safe_rgb_from_color(shp.fill.fore_color)
                if fill_rgb:
                    pdf.set_fill_color(*fill_rgb)
                    pdf.rect(x, y, w, h, style="F")
        except Exception:
            pass

        if getattr(shp, "has_table", False):
            tbl = shp.table
            nrows = len(tbl.rows)
            ncols = len(tbl.columns)
            if nrows > 0 and ncols > 0:
                col_w = w / ncols
                row_h = max(6.0, h / nrows)
                pdf.set_draw_color(148, 163, 184)
                for r_idx, row in enumerate(tbl.rows):
                    cur_y = y + r_idx * row_h
                    for c_idx, cell in enumerate(row.cells):
                        cur_x = x + c_idx * col_w
                        if r_idx == 0:
                            pdf.set_fill_color(226, 232, 240)
                            pdf.rect(cur_x, cur_y, col_w, row_h, style="DF")
                            pdf.set_font(family, "B", 10)
                        else:
                            pdf.set_fill_color(255, 255, 255)
                            pdf.rect(cur_x, cur_y, col_w, row_h, style="DF")
                            pdf.set_font(family, "", 10)
                        pdf.set_text_color(15, 23, 42)
                        pdf.set_xy(cur_x + 1.5, cur_y + 1.5)
                        pdf.multi_cell(max(4.0, col_w - 3), 4.5, (cell.text or "").strip())
            return

        if getattr(shp, "has_text_frame", False):
            cur_y = y + 1.5
            for para in shp.text_frame.paragraphs:
                text = (para.text or "").strip()
                if not text:
                    cur_y += 3.5
                    continue
                font_pt = 14.0
                style = ""
                text_rgb = (15, 23, 42)
                if para.font and para.font.size:
                    font_pt = max(8.0, min(48.0, float(para.font.size.pt)))
                elif para.runs and para.runs[0].font and para.runs[0].font.size:
                    font_pt = max(8.0, min(48.0, float(para.runs[0].font.size.pt)))
                is_bold = bool(para.font.bold) if para.font and para.font.bold is not None else (
                    bool(para.runs and para.runs[0].font.bold)
                )
                is_italic = bool(para.font.italic) if para.font and para.font.italic is not None else (
                    bool(para.runs and para.runs[0].font.italic)
                )
                if is_bold:
                    style += "B"
                if is_italic:
                    style += "I"

                if para.font:
                    c = _safe_rgb_from_color(para.font.color)
                    if c:
                        text_rgb = c
                if text_rgb == (15, 23, 42) and para.runs:
                    c = _safe_rgb_from_color(para.runs[0].font.color)
                    if c:
                        text_rgb = c

                # Ensure readable contrast against dark slide background
                bg_lum = 0.299 * bg_rgb[0] + 0.587 * bg_rgb[1] + 0.114 * bg_rgb[2]
                txt_lum = 0.299 * text_rgb[0] + 0.587 * text_rgb[1] + 0.114 * text_rgb[2]
                if bg_lum < 90 and txt_lum < 90:
                    text_rgb = (248, 250, 252)

                align = "L"
                if getattr(para, "alignment", None) is not None:
                    al_str = str(para.alignment)
                    if "CENTER" in al_str:
                        align = "C"
                    elif "RIGHT" in al_str:
                        align = "R"

                pdf.set_font(family, style, font_pt)
                pdf.set_text_color(*text_rgb)
                pdf.set_xy(x + 1.5, min(cur_y, slide_h_mm - 6.0))
                line_h = max(4.2, font_pt * 0.45)
                pdf.multi_cell(max(8.0, w - 3), line_h, text, align=align)
                cur_y = pdf.get_y() + 1.5

    if len(prs.slides) == 0:
        pdf.add_page(format=(slide_w_mm, slide_h_mm))
        pdf.set_font(family, size=14)
        pdf.set_xy(15, 15)
        pdf.cell(0, 10, "(Empty presentation)")
    else:
        for slide in prs.slides:
            pdf.add_page(format=(slide_w_mm, slide_h_mm))
            bg_rgb = _resolve_slide_bg_rgb(slide) or (255, 255, 255)
            pdf.set_fill_color(*bg_rgb)
            pdf.rect(0, 0, slide_w_mm, slide_h_mm, style="F")
            for shp in slide.shapes:
                _draw_shape(shp, bg_rgb)

    dst.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(dst))
    return dst, warnings


def _render_table_to_fpdf(pdf: FPDF, family: str, rows: list[list[str]], header_row: bool = True) -> None:
    if not rows:
        return
    ncols = max(len(r) for r in rows)
    if ncols == 0:
        return
    avail_w = pdf.w - pdf.l_margin - pdf.r_margin
    col_w = max(14.0, avail_w / ncols)
    font_size = 9.5 if ncols <= 5 else (8.0 if ncols <= 8 else 6.8)
    line_h = 4.6 if font_size >= 8.0 else 3.8

    for r_idx, row in enumerate(rows):
        padded = row + [""] * (ncols - len(row))
        is_hdr = header_row and r_idx == 0
        # Estimate row height conservatively
        max_lines = 1
        for cell_txt in padded:
            chars_per_line = max(6, int(col_w / (font_size * 0.24)))
            lines = max(1, (len(cell_txt) + chars_per_line - 1) // chars_per_line + cell_txt.count("\n"))
            max_lines = max(max_lines, min(lines, 12))
        row_h = max(6.5, max_lines * line_h + 2.0)

        if pdf.get_y() + row_h > pdf.h - pdf.b_margin:
            pdf.add_page()

        y_start = pdf.get_y()
        x_start = pdf.l_margin
        pdf.set_draw_color(203, 213, 225)
        for c_idx, cell_txt in enumerate(padded):
            cx = x_start + c_idx * col_w
            if is_hdr:
                pdf.set_fill_color(226, 232, 240)
                pdf.rect(cx, y_start, col_w, row_h, style="DF")
                pdf.set_font(family, "B", font_size)
            else:
                pdf.set_fill_color(255, 255, 255)
                pdf.rect(cx, y_start, col_w, row_h, style="DF")
                pdf.set_font(family, "", font_size)
            pdf.set_text_color(15, 23, 42)
            pdf.set_xy(cx + 1.5, y_start + 1.2)
            pdf.multi_cell(max(4.0, col_w - 3.0), line_h, cell_txt[:800])
        pdf.set_y(y_start + row_h)
    pdf.ln(3)


def _extract_docx_all_text(doc: Document) -> str:
    parts = [p.text for p in doc.paragraphs if p.text]
    for tbl in doc.tables:
        for row in tbl.rows:
            for cell in row.cells:
                if cell.text:
                    parts.append(cell.text)
    return "\n".join(parts)


def docx_to_pdf(src: Path, dst: Path) -> Path:
    """Render a Word .docx file cleanly to PDF."""
    try:
        doc = Document(str(src))
    except Exception as exc:
        raise ValueError(f"Invalid or corrupted Word file: {src.name}") from exc

    pdf = FPDF(unit="mm", format="A4")
    pdf.set_margins(16, 16, 16)
    pdf.set_auto_page_break(True, margin=16)
    family = configure_fpdf_fonts(pdf, _extract_docx_all_text(doc) + " •")
    pdf.add_page()

    blip_ns = "{http://schemas.openxmlformats.org/drawingml/2006/main}blip"
    embed_attr = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"

    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            para = Paragraph(child, doc)
            style_name = (para.style.name if para.style else "").lower()
            text = para.text.strip()

            # Check for inline images in this paragraph
            blips = child.findall(f".//{blip_ns}")
            for blip in blips:
                rid = blip.get(embed_attr)
                if rid and rid in doc.part.related_parts:
                    try:
                        img_bytes = doc.part.related_parts[rid].blob
                        with Image.open(io.BytesIO(img_bytes)) as im:
                            max_w = pdf.w - pdf.l_margin - pdf.r_margin
                            w_mm = min(max_w, max(20.0, im.width * 25.4 / 96.0))
                            h_mm = w_mm * (im.height / max(1, im.width))
                            if pdf.get_y() + h_mm > pdf.h - pdf.b_margin:
                                pdf.add_page()
                            buf = _flatten_pil_for_pdf(im)
                            pdf.image(buf, x=pdf.l_margin, y=pdf.get_y(), w=w_mm, h=h_mm)
                            pdf.set_y(pdf.get_y() + h_mm + 3)
                    except Exception:
                        pass

            if not text:
                pdf.ln(3)
                continue

            if "heading 1" in style_name or style_name == "title":
                pdf.set_font(family, "B", 18)
                pdf.set_text_color(15, 23, 42)
                pdf.multi_cell(0, 8, text)
                pdf.ln(2)
            elif "heading 2" in style_name:
                pdf.set_font(family, "B", 14)
                pdf.set_text_color(30, 41, 59)
                pdf.multi_cell(0, 7, text)
                pdf.ln(1.5)
            elif "heading" in style_name:
                pdf.set_font(family, "B", 12)
                pdf.set_text_color(51, 65, 85)
                pdf.multi_cell(0, 6.2, text)
                pdf.ln(1)
            elif "list" in style_name:
                pdf.set_font(family, "", 11)
                pdf.set_text_color(30, 41, 59)
                pdf.multi_cell(0, 5.8, f"•  {text}")
                pdf.ln(1)
            else:
                has_bold = any(r.bold for r in para.runs) and all(r.bold or not r.text.strip() for r in para.runs)
                pdf.set_font(family, "B" if has_bold else "", 11)
                pdf.set_text_color(30, 41, 59)
                pdf.multi_cell(0, 5.8, text)
                pdf.ln(2)

        elif isinstance(child, CT_Tbl):
            tbl = Table(child, doc)
            rows = [[cell.text.strip() for cell in row.cells] for row in tbl.rows]
            _render_table_to_fpdf(pdf, family, rows, header_row=True)

    dst.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(dst))
    return dst


def xlsx_to_pdf(src: Path, dst: Path) -> Path:
    """Render an Excel .xlsx workbook as paginated tables in PDF."""
    try:
        wb = load_workbook(str(src), data_only=True)
    except Exception as exc:
        raise ValueError(f"Invalid or corrupted Excel file: {src.name}") from exc

    sheets_data: list[tuple[str, list[list[str]]]] = []
    all_text: list[str] = []
    max_cols = 1
    for name in wb.sheetnames:
        ws = wb[name]
        rows: list[list[str]] = []
        for row in ws.iter_rows(values_only=True):
            str_row = ["" if v is None else str(v) for v in row]
            if any(cell != "" for cell in str_row):
                rows.append(str_row)
                all_text.extend(str_row)
                max_cols = max(max_cols, len(str_row))
        sheets_data.append((name, rows))
        all_text.append(name)

    orientation = "L" if max_cols > 6 else "P"
    pdf = FPDF(unit="mm", format="A4", orientation=orientation)
    pdf.set_margins(12, 14, 12)
    pdf.set_auto_page_break(True, margin=14)
    family = configure_fpdf_fonts(pdf, "\n".join(all_text))

    for idx, (sheet_name, rows) in enumerate(sheets_data):
        pdf.add_page()
        pdf.set_font(family, "B", 13)
        pdf.set_text_color(15, 23, 42)
        pdf.cell(0, 8, f"Sheet {idx + 1}: {sheet_name}")
        pdf.ln(9)
        if rows:
            _render_table_to_fpdf(pdf, family, rows, header_row=True)
        else:
            pdf.set_font(family, "I", 10)
            pdf.cell(0, 6, "(Empty sheet)")

    dst.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(dst))
    return dst


def csv_to_pdf(src: Path, dst: Path) -> Path:
    """Render a CSV spreadsheet as a paginated PDF table."""
    raw = src.read_text(encoding="utf-8", errors="replace")
    rows = list(csv.reader(io.StringIO(raw)))
    max_cols = max((len(r) for r in rows), default=1)
    orientation = "L" if max_cols > 6 else "P"

    pdf = FPDF(unit="mm", format="A4", orientation=orientation)
    pdf.set_margins(12, 14, 12)
    pdf.set_auto_page_break(True, margin=14)
    family = configure_fpdf_fonts(pdf, raw)
    pdf.add_page()
    pdf.set_font(family, "B", 13)
    pdf.cell(0, 8, src.stem)
    pdf.ln(9)
    _render_table_to_fpdf(pdf, family, rows, header_row=True)
    dst.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(dst))
    return dst


def _html_to_pdf(html_text: str, dst: Path) -> Path:
    soup = BeautifulSoup(html_text, "lxml")
    body = soup.body or soup
    plain = body.get_text(" ", strip=True)

    pdf = FPDF(unit="mm", format="A4")
    pdf.set_margins(16, 16, 16)
    pdf.set_auto_page_break(True, margin=16)
    family = configure_fpdf_fonts(pdf, plain + " •")
    pdf.add_page()

    block_tags = ["h1", "h2", "h3", "h4", "p", "li", "pre", "blockquote", "table", "div", "section", "article"]
    for elem in body.find_all(block_tags, recursive=True):
        # Skip elements nested inside tables or other blocks already handled
        if elem.name != "table" and elem.find_parent("table") is not None:
            continue
        if elem.name == "p" and elem.find_parent(["li", "blockquote"]) is not None:
            continue
        if elem.name in {"div", "section", "article"} and elem.find(["h1", "h2", "h3", "h4", "p", "li", "pre", "blockquote", "table", "div", "section", "article"]) is not None:
            continue

        if elem.name == "table":
            rows: list[list[str]] = []
            for tr in elem.find_all("tr"):
                cells = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
                if cells:
                    rows.append(cells)
            _render_table_to_fpdf(pdf, family, rows, header_row=True)
            continue

        txt = elem.get_text(" ", strip=True)
        if not txt:
            continue
        if elem.name == "h1":
            pdf.set_font(family, "B", 18)
            pdf.multi_cell(0, 8, txt)
            pdf.ln(2)
        elif elem.name == "h2":
            pdf.set_font(family, "B", 14)
            pdf.multi_cell(0, 7, txt)
            pdf.ln(1.5)
        elif elem.name in {"h3", "h4"}:
            pdf.set_font(family, "B", 12)
            pdf.multi_cell(0, 6.2, txt)
            pdf.ln(1)
        elif elem.name == "li":
            pdf.set_font(family, "", 11)
            pdf.multi_cell(0, 5.8, f"•  {txt}")
            pdf.ln(1)
        elif elem.name == "pre":
            pdf.set_fill_color(241, 245, 249)
            pdf.set_font(family, "", 9.5)
            pdf.multi_cell(0, 5, elem.get_text().rstrip(), fill=True)
            pdf.ln(2)
        elif elem.name == "blockquote":
            pdf.set_font(family, "I", 11)
            pdf.multi_cell(0, 5.8, f"│ {txt}")
            pdf.ln(2)
        else:
            pdf.set_font(family, "", 11)
            pdf.multi_cell(0, 5.8, txt)
            pdf.ln(2)

    if pdf.page == 0 or (pdf.page == 1 and pdf.get_y() <= 17 and plain):
        pdf.set_font(family, "", 11)
        pdf.multi_cell(0, 5.8, plain)

    dst.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(dst))
    return dst


def text_doc_to_pdf(src: Path, dst: Path, kind: str) -> Path:
    """Render TXT, Markdown, or HTML documents to PDF."""
    kind_key = kind.strip().lower().lstrip(".")
    raw = src.read_text(encoding="utf-8", errors="replace")
    if kind_key == "html":
        return _html_to_pdf(raw, dst)
    if kind_key == "md":
        html = md_lib.markdown(raw, extensions=["tables", "fenced_code"])
        return _html_to_pdf(html, dst)
    if kind_key == "txt":
        pdf = FPDF(unit="mm", format="A4")
        pdf.set_margins(16, 16, 16)
        pdf.set_auto_page_break(True, margin=16)
        family = configure_fpdf_fonts(pdf, raw)
        pdf.add_page()
        pdf.set_font(family, "", 11)
        for line in raw.splitlines() or [""]:
            if not line.strip():
                pdf.ln(4)
            else:
                pdf.multi_cell(0, 5.8, line)
        dst.parent.mkdir(parents=True, exist_ok=True)
        pdf.output(str(dst))
        return dst
    raise ValueError(f"Unsupported text document type: {kind}")


def _docx_to_markdown(src: Path) -> str:
    try:
        doc = Document(str(src))
    except Exception as exc:
        raise ValueError(f"Invalid or corrupted Word file: {src.name}") from exc

    lines: list[str] = []
    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            para = Paragraph(child, doc)
            text = para.text.strip()
            if not text:
                continue
            style_name = (para.style.name if para.style else "").lower()
            if "heading 1" in style_name or style_name == "title":
                lines.append(f"# {text}")
            elif "heading 2" in style_name:
                lines.append(f"## {text}")
            elif "heading" in style_name:
                lines.append(f"### {text}")
            elif "list" in style_name:
                lines.append(f"- {text}")
            else:
                lines.append(text)
            lines.append("")
        elif isinstance(child, CT_Tbl):
            tbl = Table(child, doc)
            rows = [[c.text.strip().replace("\n", " ") for c in r.cells] for r in tbl.rows]
            if rows:
                lines.append("| " + " | ".join(rows[0]) + " |")
                lines.append("| " + " | ".join(["---"] * len(rows[0])) + " |")
                for row in rows[1:]:
                    lines.append("| " + " | ".join(row) + " |")
                lines.append("")
    return "\n".join(lines).strip() + "\n"


def _html_or_md_to_docx(html_text: str, dst: Path) -> Path:
    soup = BeautifulSoup(html_text, "lxml")
    body = soup.body or soup
    doc = Document()

    for elem in body.find_all(["h1", "h2", "h3", "p", "li", "table", "pre"], recursive=True):
        if elem.name != "table" and elem.find_parent("table") is not None:
            continue
        if elem.name == "p" and elem.find_parent("li") is not None:
            continue
        if elem.name == "table":
            tr_list = elem.find_all("tr")
            if not tr_list:
                continue
            grid = [[c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])] for tr in tr_list]
            ncols = max((len(r) for r in grid), default=0)
            if ncols == 0:
                continue
            tbl = doc.add_table(rows=len(grid), cols=ncols)
            for r_i, row in enumerate(grid):
                for c_i, val in enumerate(row):
                    tbl.cell(r_i, c_i).text = val
            continue
        txt = elem.get_text(" ", strip=True)
        if not txt:
            continue
        if elem.name == "h1":
            doc.add_heading(txt, level=1)
        elif elem.name == "h2":
            doc.add_heading(txt, level=2)
        elif elem.name == "h3":
            doc.add_heading(txt, level=3)
        elif elem.name == "li":
            doc.add_paragraph(txt, style="List Bullet")
        else:
            doc.add_paragraph(txt)

    if len(doc.paragraphs) == 0 and len(doc.tables) == 0:
        plain = body.get_text("\n", strip=True)
        for line in plain.splitlines():
            if line.strip():
                doc.add_paragraph(line.strip())

    dst.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(dst))
    return dst


def convert_document(src: Path, out_dir: Path, target_format: str) -> tuple[list[Path], list[str]]:
    """Convert any supported document/spreadsheet/presentation to target_format."""
    src_ext = src.suffix.lower().lstrip(".")
    if src_ext == "htm":
        src_ext = "html"
    tgt = target_format.strip().lower().lstrip(".")
    out_dir.mkdir(parents=True, exist_ok=True)
    warnings: list[str] = []

    if src_ext == tgt:
        dst = out_dir / src.name
        shutil.copy2(src, dst)
        return [dst], warnings

    if tgt == "pdf":
        dst = out_dir / f"{src.stem}.pdf"
        if src_ext == "pptx":
            out_path, pptx_warns = pptx_to_pdf(src, dst)
            return [out_path], pptx_warns
        if src_ext == "docx":
            return [docx_to_pdf(src, dst)], warnings
        if src_ext == "xlsx":
            return [xlsx_to_pdf(src, dst)], warnings
        if src_ext == "csv":
            return [csv_to_pdf(src, dst)], warnings
        if src_ext in {"txt", "md", "html"}:
            return [text_doc_to_pdf(src, dst, src_ext)], warnings
        raise ValueError(f"Unsupported conversion: {src_ext} -> pdf")

    if src_ext == "pptx":
        if tgt == "txt":
            try:
                prs = Presentation(str(src))
            except Exception as exc:
                raise ValueError(f"Invalid or corrupted PowerPoint file: {src.name}") from exc
            dst = out_dir / f"{src.stem}.txt"
            dst.write_text(_collect_pptx_text(prs), encoding="utf-8")
            return [dst], warnings
        raise ValueError(f"Unsupported conversion: pptx -> {tgt}")

    if src_ext == "docx":
        md_text = _docx_to_markdown(src)
        if tgt == "md":
            dst = out_dir / f"{src.stem}.md"
            dst.write_text(md_text, encoding="utf-8")
            return [dst], warnings
        if tgt == "html":
            dst = out_dir / f"{src.stem}.html"
            html_body = md_lib.markdown(md_text, extensions=["tables", "fenced_code"])
            dst.write_text(f"<!doctype html><html><meta charset='utf-8'><body>\n{html_body}\n</body></html>", encoding="utf-8")
            return [dst], warnings
        if tgt == "txt":
            doc = Document(str(src))
            dst = out_dir / f"{src.stem}.txt"
            dst.write_text(_extract_docx_all_text(doc), encoding="utf-8")
            return [dst], warnings
        raise ValueError(f"Unsupported conversion: docx -> {tgt}")

    if src_ext == "md":
        raw = src.read_text(encoding="utf-8", errors="replace")
        if tgt == "html":
            dst = out_dir / f"{src.stem}.html"
            body = md_lib.markdown(raw, extensions=["tables", "fenced_code"])
            dst.write_text(f"<!doctype html><html><meta charset='utf-8'><body>\n{body}\n</body></html>", encoding="utf-8")
            return [dst], warnings
        if tgt == "txt":
            body = md_lib.markdown(raw, extensions=["tables", "fenced_code"])
            plain = BeautifulSoup(body, "lxml").get_text("\n", strip=True)
            dst = out_dir / f"{src.stem}.txt"
            dst.write_text(plain, encoding="utf-8")
            return [dst], warnings
        if tgt == "docx":
            body = md_lib.markdown(raw, extensions=["tables", "fenced_code"])
            dst = out_dir / f"{src.stem}.docx"
            return [_html_or_md_to_docx(body, dst)], warnings
        raise ValueError(f"Unsupported conversion: md -> {tgt}")

    if src_ext == "html":
        raw = src.read_text(encoding="utf-8", errors="replace")
        soup = BeautifulSoup(raw, "lxml")
        if tgt == "txt":
            dst = out_dir / f"{src.stem}.txt"
            dst.write_text(soup.get_text("\n", strip=True), encoding="utf-8")
            return [dst], warnings
        if tgt == "md":
            lines: list[str] = []
            for el in (soup.body or soup).find_all(["h1", "h2", "h3", "p", "li"]):
                t = el.get_text(" ", strip=True)
                if not t:
                    continue
                if el.name == "h1":
                    lines.append(f"# {t}")
                elif el.name == "h2":
                    lines.append(f"## {t}")
                elif el.name == "h3":
                    lines.append(f"### {t}")
                elif el.name == "li":
                    lines.append(f"- {t}")
                else:
                    lines.append(t)
            dst = out_dir / f"{src.stem}.md"
            dst.write_text("\n\n".join(lines) + "\n", encoding="utf-8")
            return [dst], warnings
        if tgt == "docx":
            dst = out_dir / f"{src.stem}.docx"
            return [_html_or_md_to_docx(raw, dst)], warnings
        raise ValueError(f"Unsupported conversion: html -> {tgt}")

    if src_ext == "txt":
        raw = src.read_text(encoding="utf-8", errors="replace")
        if tgt == "md":
            dst = out_dir / f"{src.stem}.md"
            dst.write_text(raw, encoding="utf-8")
            return [dst], warnings
        if tgt == "html":
            paras = "".join(f"<p>{line}</p>\n" for line in raw.splitlines() if line.strip())
            dst = out_dir / f"{src.stem}.html"
            dst.write_text(f"<!doctype html><html><meta charset='utf-8'><body>\n{paras}</body></html>", encoding="utf-8")
            return [dst], warnings
        if tgt == "docx":
            doc = Document()
            for line in raw.splitlines():
                if line.strip():
                    doc.add_paragraph(line)
            dst = out_dir / f"{src.stem}.docx"
            doc.save(str(dst))
            return [dst], warnings
        raise ValueError(f"Unsupported conversion: txt -> {tgt}")

    if src_ext == "xlsx" and tgt == "csv":
        try:
            wb = load_workbook(str(src), data_only=True)
        except Exception as exc:
            raise ValueError(f"Invalid or corrupted Excel file: {src.name}") from exc
        csv_paths: list[Path] = []
        for idx, name in enumerate(wb.sheetnames, start=1):
            ws = wb[name]
            safe_sheet = re.sub(r"[^A-Za-z0-9_-]+", "_", name).strip("_") or f"sheet_{idx}"
            out_name = f"{src.stem}.csv" if len(wb.sheetnames) == 1 else f"{src.stem}_{safe_sheet}.csv"
            out_csv = out_dir / out_name
            with open(out_csv, "w", newline="", encoding="utf-8") as fh:
                writer = csv.writer(fh)
                for row in ws.iter_rows(values_only=True):
                    writer.writerow(["" if v is None else v for v in row])
            csv_paths.append(out_csv)
        return csv_paths, warnings

    if src_ext == "csv" and tgt == "xlsx":
        raw = src.read_text(encoding="utf-8", errors="replace")
        wb = Workbook()
        ws = wb.active
        ws.title = src.stem[:31] or "Sheet1"
        for row in csv.reader(io.StringIO(raw)):
            ws.append(row)
        dst = out_dir / f"{src.stem}.xlsx"
        wb.save(str(dst))
        return [dst], warnings

    raise ValueError(f"Unsupported conversion: {src_ext} -> {tgt}")


def _repack_ooxml_with_media(src_bytes: bytes, scale: float, quality: int, quantize_png: bool) -> bytes:
    in_buf = io.BytesIO(src_bytes)
    out_buf = io.BytesIO()
    with zipfile.ZipFile(in_buf, "r") as zin, zipfile.ZipFile(out_buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zout:
        for info in zin.infolist():
            data = zin.read(info.filename)
            lower = info.filename.lower()
            is_media = (lower.startswith("ppt/media/") or lower.startswith("word/media/")) and any(
                lower.endswith(ext) for ext in (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff")
            )
            if is_media:
                try:
                    with Image.open(io.BytesIO(data)) as im:
                        working = im.copy()
                        if scale < 0.999:
                            new_sz = (max(16, int(round(working.width * scale))), max(16, int(round(working.height * scale))))
                            working = working.resize(new_sz, _RESAMPLE)
                        mbuf = io.BytesIO()
                        if lower.endswith((".jpg", ".jpeg")):
                            working.convert("RGB").save(mbuf, format="JPEG", quality=quality, optimize=True)
                        elif lower.endswith(".png"):
                            if quantize_png:
                                if working.mode == "RGBA":
                                    working = working.quantize(colors=256)
                                else:
                                    working = working.convert("RGB").quantize(colors=256)
                            working.save(mbuf, format="PNG", optimize=True)
                        elif lower.endswith(".webp"):
                            working.save(mbuf, format="WEBP", quality=quality, method=4)
                        else:
                            working.save(mbuf, format=im.format or "PNG")
                        cand = mbuf.getvalue()
                        if len(cand) < len(data):
                            data = cand
                except Exception:
                    pass
            zout.writestr(info, data)
    return out_buf.getvalue()


def compress_ooxml_media(
    src: Path,
    dst: Path,
    preset: str | None = None,
    target_bytes: int | None = None,
    min_quality: int = 20,
) -> OfficeCompressionResult:
    """Optimize embedded raster images inside .pptx or .docx archives while keeping valid OOXML."""
    try:
        src_bytes = src.read_bytes()
        with zipfile.ZipFile(io.BytesIO(src_bytes), "r") as zf:
            _ = zf.namelist()
    except Exception as exc:
        raise ValueError(f"Invalid or corrupted OOXML archive: {src.name}") from exc

    original_bytes = len(src_bytes)
    if target_bytes is not None and original_bytes <= target_bytes:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        return OfficeCompressionResult(
            output_path=dst,
            original_bytes=original_bytes,
            output_bytes=original_bytes,
            reached_target=True,
            already_under_target=True,
        )

    if target_bytes is None:
        preset_map = {"light": (1.0, 86, False), "medium": (0.85, 72, True), "high": (0.65, 50, True)}
        key = (preset or "medium").lower()
        if key not in preset_map:
            raise ValueError(f"Unsupported compression preset: {preset}")
        scale, q, quant = preset_map[key]
        out_bytes = _repack_ooxml_with_media(src_bytes, scale=scale, quality=q, quantize_png=quant)
        if len(out_bytes) >= original_bytes:
            out_bytes = src_bytes
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(out_bytes)
        return OfficeCompressionResult(
            output_path=dst,
            original_bytes=original_bytes,
            output_bytes=len(out_bytes),
            reached_target=True,
            already_under_target=False,
        )

    best_bytes = src_bytes
    for scale in (1.0, 0.85, 0.7, 0.55, 0.4, 0.3):
        cand = _repack_ooxml_with_media(src_bytes, scale=scale, quality=min_quality, quantize_png=True)
        if len(cand) < len(best_bytes):
            best_bytes = cand
        if len(cand) <= target_bytes:
            lo, hi = min_quality, 90
            final_best = cand
            for _ in range(5):
                if lo > hi:
                    break
                mid = (lo + hi) // 2
                probe = _repack_ooxml_with_media(src_bytes, scale=scale, quality=mid, quantize_png=True)
                if len(probe) <= target_bytes:
                    final_best = probe
                    lo = mid + 1
                else:
                    hi = mid - 1
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(final_best)
            return OfficeCompressionResult(
                output_path=dst,
                original_bytes=original_bytes,
                output_bytes=len(final_best),
                reached_target=True,
                already_under_target=False,
            )

    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(best_bytes)
    return OfficeCompressionResult(
        output_path=dst,
        original_bytes=original_bytes,
        output_bytes=len(best_bytes),
        reached_target=False,
        already_under_target=False,
        warning="Reached Office embedded-media floor while keeping document structure editable.",
    )
