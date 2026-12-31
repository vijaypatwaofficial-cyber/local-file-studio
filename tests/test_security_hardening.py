import io
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from fpdf import FPDF
from PIL import Image
from pypdf import PdfReader

from app.config import Settings
from app.engines.fonts import configure_fpdf_fonts
from app.engines.images import convert_image, inspect_image
from app.engines.pdf_engine import build_pdf_from_page_plan, compress_pdf
from app.engines.pdf_raster import render_pdf_pages
from app.main import _sanitize_disposition_filename, create_app
from app.services.storage import StorageManager


def _make_sample_pdf(path, pages=2):
    pdf = FPDF()
    fam = configure_fpdf_fonts(pdf, "Security test PDF")
    pdf.set_author("Sensitive Author Name")
    for i in range(pages):
        pdf.add_page()
        pdf.set_font(fam, size=12)
        pdf.cell(0, 10, f"Page {i + 1}")
    pdf.output(str(path))


def test_host_header_and_csrf_origin_protection(tmp_path):
    app = create_app(Settings(host="127.0.0.1", workspace_tmp=tmp_path))
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        ok = client.get("/api/health")
        assert ok.status_code == 200
        assert ok.headers.get("x-frame-options") == "SAMEORIGIN"
        assert "script-src 'self'" in ok.headers.get("content-security-policy", "")

        bad_host = client.get("/api/health", headers={"Host": "evil.example.com"})
        assert bad_host.status_code == 400

        bad_origin = client.post("/api/cleanup", headers={"Origin": "https://evil.example.com"})
        assert bad_origin.status_code == 403

        cross_site = client.post("/api/cleanup", headers={"Sec-Fetch-Site": "cross-site"})
        assert cross_site.status_code == 403

        same_origin = client.post("/api/cleanup", headers={"Origin": "http://127.0.0.1:8000"})
        assert same_origin.status_code == 200


def test_disposition_filename_sanitization(tmp_path):
    storage = StorageManager(Settings(workspace_tmp=tmp_path))
    safe = _sanitize_disposition_filename('evil";\r\nheader.pdf', storage)
    assert ";" not in safe
    assert '"' not in safe
    assert "\r" not in safe
    assert "\n" not in safe


def test_streamed_upload_limits_return_413(tmp_path):
    # Single-file limit
    app_file = create_app(Settings(workspace_tmp=tmp_path / "f1", max_upload_file_bytes=50))
    with TestClient(app_file, base_url="http://127.0.0.1:8000") as client:
        resp = client.post("/api/stage", files=[("files", ("big.txt", b"x" * 120, "text/plain"))])
        assert resp.status_code == 413

    # Batch file-count limit
    app_cnt = create_app(Settings(workspace_tmp=tmp_path / "f2", max_files_per_batch=2))
    with TestClient(app_cnt, base_url="http://127.0.0.1:8000") as client:
        resp = client.post(
            "/api/stage",
            files=[
                ("files", ("a.txt", b"a", "text/plain")),
                ("files", ("b.txt", b"b", "text/plain")),
                ("files", ("c.txt", b"c", "text/plain")),
            ],
        )
        assert resp.status_code == 413

    # Workspace disk quota limit
    app_disk = create_app(Settings(workspace_tmp=tmp_path / "f3", max_total_workspace_bytes=100))
    with TestClient(app_disk, base_url="http://127.0.0.1:8000") as client:
        resp = client.post("/api/stage", files=[("files", ("q.txt", b"z" * 150, "text/plain"))])
        assert resp.status_code == 413


def test_decompression_bomb_and_pdf_page_limit_handled_cleanly(tmp_path):
    img_path = tmp_path / "bomb.png"
    Image.new("RGB", (32, 32), (10, 20, 30)).save(img_path, format="PNG")

    with patch("app.engines.images.Image.open", side_effect=Image.DecompressionBombError("boom")):
        with pytest.raises(ValueError, match="100M pixel safety limit"):
            inspect_image(img_path)

    pdf_path = tmp_path / "multi.pdf"
    _make_sample_pdf(pdf_path, pages=3)
    with pytest.raises(ValueError, match="safety limit"):
        render_pdf_pages(pdf_path, dpi=72, max_pages=2)


def test_pdf_thumbnail_endpoint_page_plan_and_metadata_scrub(tmp_path):
    pdf_path = tmp_path / "pages.pdf"
    _make_sample_pdf(pdf_path, pages=2)

    # Strip metadata on PDF compression
    scrubbed = tmp_path / "scrubbed.pdf"
    compress_pdf(pdf_path, scrubbed, preset="light", strip_metadata=True)
    meta = PdfReader(str(scrubbed)).metadata
    assert not meta or not meta.get("/Author")

    # Strip EXIF on image conversion
    jpg_src = tmp_path / "meta.jpg"
    exif = Image.Exif()
    exif[271] = "SecretCameraBrand"
    Image.new("RGB", (100, 80), (40, 80, 120)).save(jpg_src, format="JPEG", exif=exif.tobytes())
    jpg_out = tmp_path / "meta_clean.jpg"
    convert_image(jpg_src, jpg_out, "jpg", strip_metadata=True)
    with Image.open(jpg_out) as im:
        assert 271 not in im.getexif()

    # Reorder, rotate, and delete via page plan
    planned = tmp_path / "planned.pdf"
    build_pdf_from_page_plan([(pdf_path, 1, 90)], planned, strip_metadata=True)
    r = PdfReader(str(planned))
    assert len(r.pages) == 1
    assert int(r.pages[0].get("/Rotate") or 0) % 360 == 90

    # Live thumbnail endpoint
    app = create_app(Settings(workspace_tmp=tmp_path / "api"))
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        st = client.post("/api/stage", files=[("files", ("pages.pdf", pdf_path.read_bytes(), "application/pdf"))])
        assert st.status_code == 200
        bid = st.json()["batch_id"]
        fid = st.json()["files"][0]["file_id"]
        thumb = client.get(f"/api/stage/{bid}/files/{fid}/pages/0/thumb")
        assert thumb.status_code == 200
        assert thumb.headers.get("content-type", "").startswith("image/jpeg")
        assert len(thumb.content) > 100
        assert client.get(f"/api/stage/{bid}/files/{fid}/pages/99/thumb").status_code == 404
