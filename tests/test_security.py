import struct

from docx import Document
from fpdf import FPDF
from openpyxl import Workbook
from pptx import Presentation
from pypdf import PdfReader
import pytest

from app.engines.fonts import configure_fpdf_fonts
from app.engines.security import (
    inspect_vault_file,
    is_office_encrypted,
    is_pdf_encrypted,
    is_vault_file,
    lock_office_file,
    lock_pdf,
    lock_vault_file,
    unlock_office_file,
    unlock_pdf,
    unlock_vault_file,
)


def _make_sample_pdf(path):
    pdf = FPDF()
    fam = configure_fpdf_fonts(pdf, "Confidential Report")
    pdf.add_page()
    pdf.set_font(fam, size=14)
    pdf.cell(0, 10, "Confidential Report — Top Secret")
    pdf.output(str(path))


def test_pdf_aes256_lock_and_unlock_roundtrip_and_rejects_wrong_password(tmp_path):
    src = tmp_path / "plain.pdf"
    _make_sample_pdf(src)
    assert is_pdf_encrypted(src) is False

    locked = tmp_path / "locked.pdf"
    lock_pdf(src, locked, user_password="Strong!Password#2026", allow_print=False, allow_copy=False)
    assert is_pdf_encrypted(locked) is True

    reader = PdfReader(str(locked))
    assert reader.is_encrypted is True
    assert reader.decrypt("wrong-password") == 0

    with pytest.raises(ValueError, match="Incorrect password"):
        unlock_pdf(locked, tmp_path / "bad.pdf", "wrong-password")

    unlocked = tmp_path / "unlocked.pdf"
    unlock_pdf(locked, unlocked, "Strong!Password#2026")
    assert is_pdf_encrypted(unlocked) is False
    assert "Confidential Report" in (PdfReader(str(unlocked)).pages[0].extract_text() or "")


def test_office_native_lock_and_unlock_for_docx_pptx_xlsx(tmp_path):
    docx_src = tmp_path / "secret.docx"
    d = Document()
    d.add_paragraph("Private Board Minutes")
    d.save(str(docx_src))

    pptx_src = tmp_path / "secret.pptx"
    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[6])
    s.shapes.add_textbox(0, 0, 5000000, 1000000).text_frame.text = "Secret Deck"
    prs.save(str(pptx_src))

    xlsx_src = tmp_path / "secret.xlsx"
    wb = Workbook()
    wb.active.append(["Account", "Balance"])
    wb.active.append(["Reserve", 99999])
    wb.save(str(xlsx_src))

    for src in (docx_src, pptx_src, xlsx_src):
        assert is_office_encrypted(src) is False
        locked = tmp_path / f"locked_{src.name}"
        lock_office_file(src, locked, "Office#Secret99")
        assert is_office_encrypted(locked) is True

        with pytest.raises(ValueError, match="Incorrect password"):
            unlock_office_file(locked, tmp_path / f"bad_{src.name}", "wrong")

        unlocked = tmp_path / f"unlocked_{src.name}"
        unlock_office_file(locked, unlocked, "Office#Secret99")
        assert is_office_encrypted(unlocked) is False

    assert "Private Board Minutes" in "\n".join(p.text for p in Document(str(tmp_path / "unlocked_secret.docx")).paragraphs)


def test_vault_aes256_gcm_lock_unlock_tamper_and_filename_safety(tmp_path):
    payload = b"Sensitive binary & text data \x00\x01\xff" * 40000  # > 1.3 MB (exercises multi-chunk AEAD)
    src = tmp_path / "my secret photo.png"
    src.write_bytes(payload)

    vault = tmp_path / "my secret photo.png.lfsenc"
    lock_vault_file(src, vault, "Vault!Master$2026", orig_filename="../../evil/my secret photo.png")
    assert is_vault_file(vault) is True

    meta = inspect_vault_file(vault)
    assert ".." not in meta["orig_name"]
    assert "/" not in meta["orig_name"]
    assert meta["orig_size"] == len(payload)

    # Wrong password fails AEAD tag check and leaves no partial file
    bad_dir = tmp_path / "bad_out"
    with pytest.raises(ValueError, match="Incorrect password or corrupted"):
        unlock_vault_file(vault, bad_dir, "wrong-pass")
    assert not any(bad_dir.glob("*")) if bad_dir.exists() else True

    # Tampering a ciphertext byte fails AEAD verification
    tampered = tmp_path / "tampered.lfsenc"
    raw = bytearray(vault.read_bytes())
    raw[-10] ^= 0xFF
    tampered.write_bytes(bytes(raw))
    with pytest.raises(ValueError, match="Incorrect password or corrupted"):
        unlock_vault_file(tampered, tmp_path / "tamper_out", "Vault!Master$2026")

    # Correct password restores exact original bytes
    good_dir = tmp_path / "good_out"
    restored = unlock_vault_file(vault, good_dir, "Vault!Master$2026")
    assert restored.name == "my secret photo.png"
    assert restored.read_bytes() == payload


def test_vault_rejects_oversized_malformed_header(tmp_path):
    bad = tmp_path / "bad.lfsenc"
    bad.write_bytes(b"LFSENC1\x00" + struct.pack(">I", 999999) + b"{}")
    with pytest.raises(ValueError, match="Invalid or corrupted"):
        inspect_vault_file(bad)
