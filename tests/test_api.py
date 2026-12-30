import io
import random
import time

from fastapi.testclient import TestClient
from PIL import Image
from pptx import Presentation
from pptx.util import Inches

from app.config import Settings
from app.main import create_app


def _make_png_bytes(w=500, h=360) -> bytes:
    rng = random.Random(9)
    raw = bytes(rng.randrange(0, 256) for _ in range(w * h * 3))
    buf = io.BytesIO()
    Image.frombytes("RGB", (w, h), raw).save(buf, format="PNG")
    return buf.getvalue()


def _make_pptx_bytes() -> bytes:
    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[6])
    tb = s.shapes.add_textbox(Inches(1), Inches(1), Inches(6), Inches(1.5))
    tb.text_frame.text = "API Integration Deck • ₹999"
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def _poll_job(client: TestClient, job_id: str, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        resp = client.get(f"/api/jobs/{job_id}")
        assert resp.status_code == 200
        data = resp.json()
        if data["status"] in {"completed", "partial", "failed"}:
            return data
        time.sleep(0.05)
    raise TimeoutError("Timed out polling job")


def test_health_and_offline_csp_headers(tmp_path):
    app = create_app(Settings(workspace_tmp=tmp_path))
    with TestClient(app) as client:
        h = client.get("/api/health")
        assert h.status_code == 200
        body = h.json()
        assert body["status"] == "ok"
        assert body["local_only"] is True
        assert "pdf" in body["supported_conversions"]

        root = client.get("/")
        assert root.status_code == 200
        csp = root.headers.get("content-security-policy", "")
        assert "default-src 'self'" in csp
        assert root.headers.get("x-content-type-options") == "nosniff"


def test_full_stage_estimate_convert_chain_zip_and_cleanup(tmp_path):
    app = create_app(Settings(workspace_tmp=tmp_path))
    with TestClient(app) as client:
        png_bytes = _make_png_bytes(550, 380)
        pptx_bytes = _make_pptx_bytes()

        stage_resp = client.post(
            "/api/stage",
            files=[
                ("files", ("photo.png", png_bytes, "image/png")),
                ("files", ("deck.pptx", pptx_bytes, "application/vnd.openxmlformats-officedocument.presentationml.presentation")),
            ],
        )
        assert stage_resp.status_code == 200
        staged = stage_resp.json()
        batch_id = staged["batch_id"]
        assert len(staged["files"]) == 2

        est_resp = client.post(
            "/api/estimate",
            json={
                "batch_id": batch_id,
                "target_bytes": 140_000,
                "scope": "each_file",
                "convert_to_pdf": True,
            },
        )
        assert est_resp.status_code == 200
        est = est_resp.json()
        assert len(est["items"]) == 2

        job_resp = client.post(
            "/api/jobs",
            json={
                "batch_id": batch_id,
                "mode": "convert",
                "target_format": "pdf",
                "target_bytes": 140_000,
            },
        )
        assert job_resp.status_code == 200
        job_id = job_resp.json()["job_id"]
        done = _poll_job(client, job_id)
        assert done["status"] == "completed"
        assert all(it["output_filename"].endswith(".pdf") for it in done["items"])
        assert done["items"][0]["output_bytes"] <= 140_000

        dl = client.get(f"/api/jobs/{job_id}/download/{done['items'][0]['output_file_id']}")
        assert dl.status_code == 200
        assert dl.content.startswith(b"%PDF")

        dl_all = client.get(f"/api/jobs/{job_id}/download-all")
        assert dl_all.status_code == 200
        assert dl_all.content.startswith(b"PK")

        # Promote output to staging and pack into ZIP
        chain_resp = client.post(
            "/api/stage/from-output",
            json={"job_id": job_id, "file_id": done["items"][0]["output_file_id"]},
        )
        assert chain_resp.status_code == 200
        chained_batch = chain_resp.json()["batch_id"]

        zip_resp = client.post(
            "/api/jobs",
            json={"batch_id": chained_batch, "mode": "zip", "archive_name": "final.zip"},
        )
        zip_done = _poll_job(client, zip_resp.json()["job_id"])
        assert zip_done["status"] == "completed"
        assert zip_done["items"][0]["output_filename"] == "final.zip"

        # Cleanup
        cleanup_resp = client.post("/api/cleanup")
        assert cleanup_resp.status_code == 200
        assert cleanup_resp.json()["removed_entries"] >= 1


def test_corrupt_upload_surfaces_per_item_error_without_500(tmp_path):
    app = create_app(Settings(workspace_tmp=tmp_path))
    with TestClient(app) as client:
        st = client.post(
            "/api/stage",
            files=[("files", ("broken.pdf", b"not-a-pdf", "application/pdf"))],
        )
        assert st.status_code == 200
        batch_id = st.json()["batch_id"]

        job = client.post(
            "/api/jobs",
            json={"batch_id": batch_id, "mode": "compress", "preset": "medium"},
        )
        assert job.status_code == 200
        done = _poll_job(client, job.json()["job_id"])
        assert done["status"] == "failed"
        assert done["items"][0]["error"] is not None


def test_api_rejects_traversal_batch_id_supports_file_delete_and_combined_pdf_estimate(tmp_path):
    from fpdf import FPDF
    from app.engines.fonts import configure_fpdf_fonts

    app = create_app(Settings(workspace_tmp=tmp_path))
    with TestClient(app) as client:
        bad = client.post(
            "/api/stage",
            data={"batch_id": "../evil"},
            files=[("files", ("a.txt", b"hi", "text/plain"))],
        )
        assert bad.status_code == 400

        # File deletion prevents resurrection on subsequent stage
        s1 = client.post("/api/stage", files=[("files", ("one.txt", b"1", "text/plain")), ("files", ("two.txt", b"2", "text/plain"))])
        assert s1.status_code == 200
        bid = s1.json()["batch_id"]
        fid1 = s1.json()["files"][0]["file_id"]
        d_resp = client.delete(f"/api/stage/{bid}/files/{fid1}")
        assert d_resp.status_code == 200

        s2 = client.post("/api/stage", data={"batch_id": bid}, files=[("files", ("three.txt", b"3", "text/plain"))])
        assert s2.status_code == 200
        names = [f["filename"] for f in s2.json()["files"]]
        assert names == ["two.txt", "three.txt"]

        # Combined PDF estimate checks sum against target rather than per-file
        pdf_bytes = []
        for idx in range(2):
            pdf = FPDF()
            fam = configure_fpdf_fonts(pdf, "Combined test")
            pdf.add_page()
            pdf.set_font(fam, size=12)
            pdf.multi_cell(0, 8, f"Combined PDF content {idx}\n" * 40)
            p = tmp_path / f"m{idx}.pdf"
            pdf.output(str(p))
            pdf_bytes.append(p.read_bytes())

        ms = client.post(
            "/api/stage",
            files=[
                ("files", ("m0.pdf", pdf_bytes[0], "application/pdf")),
                ("files", ("m1.pdf", pdf_bytes[1], "application/pdf")),
            ],
        )
        mbid = ms.json()["batch_id"]
        combined_orig = sum(len(b) for b in pdf_bytes)
        est = client.post(
            "/api/estimate",
            json={
                "batch_id": mbid,
                "target_bytes": max(5000, int(combined_orig * 0.75)),
                "scope": "each_file",
                "combined_pdf": True,
            },
        )
        assert est.status_code == 200
        assert est.json()["overall_feasibility"] != "already_under_target"


def test_api_lock_and_unlock_pdf_docx_and_vault_roundtrip(tmp_path):
    from docx import Document
    from fpdf import FPDF
    from app.engines.fonts import configure_fpdf_fonts

    app = create_app(Settings(workspace_tmp=tmp_path))
    with TestClient(app) as client:
        pdf = FPDF()
        fam = configure_fpdf_fonts(pdf, "Lock API Test")
        pdf.add_page()
        pdf.set_font(fam, size=12)
        pdf.cell(0, 10, "Lock API Test")
        pdf_p = tmp_path / "doc.pdf"
        pdf.output(str(pdf_p))

        doc = Document()
        doc.add_paragraph("Secret API Docx")
        docx_p = tmp_path / "note.docx"
        doc.save(str(docx_p))

        png_bytes = _make_png_bytes(160, 120)

        stage = client.post(
            "/api/stage",
            files=[
                ("files", ("doc.pdf", pdf_p.read_bytes(), "application/pdf")),
                ("files", ("note.docx", docx_p.read_bytes(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")),
                ("files", ("img.png", png_bytes, "image/png")),
            ],
        )
        assert stage.status_code == 200
        bid = stage.json()["batch_id"]
        assert all(f["is_encrypted"] is False for f in stage.json()["files"])

        # Missing password -> HTTP 400
        no_pwd = client.post("/api/jobs", json={"batch_id": bid, "mode": "lock"})
        assert no_pwd.status_code == 400

        pwd = "My#Ultra$StrongPassword99"
        lock_resp = client.post(
            "/api/jobs",
            json={"batch_id": bid, "mode": "lock", "password": pwd, "lock_method": "auto"},
        )
        assert lock_resp.status_code == 200
        assert pwd not in lock_resp.text
        lock_done = _poll_job(client, lock_resp.json()["job_id"])
        assert lock_done["status"] == "completed"
        assert pwd not in str(lock_done)

        out_names = [it["output_filename"] for it in lock_done["items"]]
        assert out_names == ["doc_locked.pdf", "note_locked.docx", "img.png.lfsenc"]

        # Re-stage locked outputs via zero-upload chaining and check is_encrypted=True
        chained_bid = None
        for it in lock_done["items"]:
            ch = client.post(
                "/api/stage/from-output",
                json={"job_id": lock_done["job_id"], "file_id": it["output_file_id"], "batch_id": chained_bid},
            )
            assert ch.status_code == 200
            chained_bid = ch.json()["batch_id"]
        assert all(f["is_encrypted"] is True for f in ch.json()["files"])

        # Wrong password -> per-item failed
        bad_unlock = client.post(
            "/api/jobs",
            json={"batch_id": chained_bid, "mode": "unlock", "password": "wrong"},
        )
        bad_done = _poll_job(client, bad_unlock.json()["job_id"])
        assert bad_done["status"] == "failed"

        # Correct password -> all 3 restored cleanly
        good_unlock = client.post(
            "/api/jobs",
            json={"batch_id": chained_bid, "mode": "unlock", "password": pwd},
        )
        good_done = _poll_job(client, good_unlock.json()["job_id"])
        assert good_done["status"] == "completed"
        restored_names = [it["output_filename"] for it in good_done["items"]]
        assert restored_names == ["doc.pdf", "note.docx", "img.png"]
        dl_png = client.get(f"/api/jobs/{good_done['job_id']}/download/{good_done['items'][2]['output_file_id']}")
        assert dl_png.content == png_bytes
