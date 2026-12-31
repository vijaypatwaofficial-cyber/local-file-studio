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
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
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
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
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
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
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
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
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
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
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


def test_api_convert_quality_pdf_dpi_and_partial_download(tmp_path):
    from fpdf import FPDF
    from app.engines.fonts import configure_fpdf_fonts

    app = create_app(Settings(workspace_tmp=tmp_path))
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        png_bytes = _make_png_bytes(420, 300)
        pdf = FPDF()
        fam = configure_fpdf_fonts(pdf, "DPI check")
        pdf.add_page()
        pdf.set_font(fam, size=14)
        pdf.cell(0, 10, "DPI export verification")
        pdf_p = tmp_path / "dpi.pdf"
        pdf.output(str(pdf_p))

        st_img = client.post("/api/stage", files=[("files", ("src.png", png_bytes, "image/png"))])
        assert st_img.status_code == 200
        img_bid = st_img.json()["batch_id"]

        hi_q = _poll_job(
            client,
            client.post(
                "/api/jobs",
                json={"batch_id": img_bid, "mode": "convert", "target_format": "jpg", "convert_quality": 95},
            ).json()["job_id"],
        )
        lo_q = _poll_job(
            client,
            client.post(
                "/api/jobs",
                json={"batch_id": img_bid, "mode": "convert", "target_format": "jpg", "convert_quality": 35},
            ).json()["job_id"],
        )
        assert hi_q["status"] == "completed" and lo_q["status"] == "completed"
        assert lo_q["items"][0]["output_bytes"] < hi_q["items"][0]["output_bytes"]

        st_pdf = client.post("/api/stage", files=[("files", ("dpi.pdf", pdf_p.read_bytes(), "application/pdf"))])
        assert st_pdf.status_code == 200
        pdf_bid = st_pdf.json()["batch_id"]

        lo_dpi = _poll_job(
            client,
            client.post(
                "/api/jobs",
                json={"batch_id": pdf_bid, "mode": "convert", "target_format": "png", "pdf_dpi": 72},
            ).json()["job_id"],
        )
        hi_dpi = _poll_job(
            client,
            client.post(
                "/api/jobs",
                json={"batch_id": pdf_bid, "mode": "convert", "target_format": "png", "pdf_dpi": 200},
            ).json()["job_id"],
        )
        assert lo_dpi["status"] == "completed" and hi_dpi["status"] == "completed"
        img_lo = Image.open(io.BytesIO(client.get(f"/api/jobs/{lo_dpi['job_id']}/download/{lo_dpi['items'][0]['output_file_id']}").content))
        img_hi = Image.open(io.BytesIO(client.get(f"/api/jobs/{hi_dpi['job_id']}/download/{hi_dpi['items'][0]['output_file_id']}").content))
        assert img_hi.width > img_lo.width and img_hi.height > img_lo.height

        # Partial batch (1 good PNG + 1 corrupt PDF) produces status='partial' and downloadable ready-items zip
        st_mix = client.post(
            "/api/stage",
            files=[
                ("files", ("ok.png", png_bytes, "image/png")),
                ("files", ("bad.pdf", b"not-a-pdf", "application/pdf")),
            ],
        )
        assert st_mix.status_code == 200
        mix_job = _poll_job(
            client,
            client.post(
                "/api/jobs",
                json={"batch_id": st_mix.json()["batch_id"], "mode": "compress", "preset": "medium"},
            ).json()["job_id"],
        )
        assert mix_job["status"] == "partial"
        assert mix_job["download_all_ready"] is True
        dl_zip = client.get(f"/api/jobs/{mix_job['job_id']}/download-all")
        assert dl_zip.status_code == 200
        assert dl_zip.content.startswith(b"PK")


def test_api_compress_40kb_estimate_and_aggressive_rasterize_fallback(tmp_path):
    import random
    from fpdf import FPDF
    from app.engines.fonts import configure_fpdf_fonts

    app = create_app(Settings(workspace_tmp=tmp_path))
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        # Build a ~62.5 KB 1-page PDF with heavy vector strokes so crisp text hits floor above 40 KB
        rng = random.Random(7)
        pdf = FPDF()
        fam = configure_fpdf_fonts(pdf, "Vector floor API test")
        pdf.add_page()
        pdf.set_font(fam, size=11)
        pdf.cell(0, 8, "Vector floor API test")
        for _ in range(3150):
            x1 = round(rng.uniform(10, 195), 2)
            y1 = round(rng.uniform(20, 280), 2)
            pdf.line(x1, y1, round(x1 + rng.uniform(-6, 6), 2), round(y1 + rng.uniform(-6, 6), 2))
        pdf_p = tmp_path / "vec_62kb.pdf"
        pdf.output(str(pdf_p))
        orig_sz = pdf_p.stat().st_size
        assert orig_sz > 55_000

        st = client.post("/api/stage", files=[("files", ("vec_62kb.pdf", pdf_p.read_bytes(), "application/pdf"))])
        assert st.status_code == 200
        bid = st.json()["batch_id"]

        est = client.post(
            "/api/estimate",
            json={"batch_id": bid, "target_bytes": 40 * 1024, "scope": "each_file", "preserve_crisp_text": True},
        )
        assert est.status_code == 200
        est_body = est.json()
        assert est_body["overall_feasibility"] != "already_under_target"

        crisp_job = _poll_job(
            client,
            client.post(
                "/api/jobs",
                json={"batch_id": bid, "mode": "compress", "target_bytes": 40 * 1024, "preserve_crisp_text": True},
            ).json()["job_id"],
        )
        assert crisp_job["status"] == "completed"
        crisp_item = crisp_job["items"][0]
        assert crisp_item["details"]["best_achievable_bytes"] == crisp_item["output_bytes"]
        if not crisp_item["details"]["reached_target"]:
            assert crisp_item["details"]["can_rasterize_aggressively"] is True

        # Trigger aggressive rasterization -> <= 40 KB
        agg_job_40 = _poll_job(
            client,
            client.post(
                "/api/jobs",
                json={"batch_id": bid, "mode": "compress", "target_bytes": 40 * 1024, "preserve_crisp_text": False},
            ).json()["job_id"],
        )
        assert agg_job_40["status"] == "completed"
        assert agg_job_40["items"][0]["output_bytes"] <= 40 * 1024
        assert agg_job_40["items"][0]["details"]["reached_target"] is True

        # Also test 20 KB target
        agg_job_20 = _poll_job(
            client,
            client.post(
                "/api/jobs",
                json={"batch_id": bid, "mode": "compress", "target_bytes": 20 * 1024, "preserve_crisp_text": False},
            ).json()["job_id"],
        )
        assert agg_job_20["status"] == "completed"
        assert agg_job_20["items"][0]["output_bytes"] <= 20 * 1024
        assert agg_job_20["items"][0]["details"]["reached_target"] is True


def test_api_inline_preview_staged_compare_zip_info_and_csp(tmp_path):
    from fpdf import FPDF
    from app.engines.fonts import configure_fpdf_fonts

    app = create_app(Settings(workspace_tmp=tmp_path))
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        root_csp = client.get("/").headers.get("content-security-policy", "")
        assert "frame-src 'self' blob:" in root_csp
        assert "frame-ancestors 'self'" in root_csp

        png_bytes = _make_png_bytes(320, 240)
        pdf = FPDF()
        fam = configure_fpdf_fonts(pdf, "Inline PDF Preview")
        pdf.add_page()
        pdf.set_font(fam, size=12)
        pdf.cell(0, 10, "Inline PDF Preview Body")
        pdf_p = tmp_path / "preview.pdf"
        pdf.output(str(pdf_p))

        st = client.post(
            "/api/stage",
            files=[
                ("files", ("sample.png", png_bytes, "image/png")),
                ("files", ("preview.pdf", pdf_p.read_bytes(), "application/pdf")),
            ],
        )
        assert st.status_code == 200
        staged = st.json()
        bid = staged["batch_id"]
        png_fid = staged["files"][0]["file_id"]
        pdf_fid = staged["files"][1]["file_id"]

        # Original staged image inline endpoint works and rejects invalid IDs
        orig_inline = client.get(f"/api/stage/{bid}/files/{png_fid}?inline=1")
        assert orig_inline.status_code == 200
        assert orig_inline.headers.get("content-type", "").startswith("image/png")
        assert orig_inline.headers.get("content-disposition", "").startswith("inline;")
        assert orig_inline.content == png_bytes
        assert client.get(f"/api/stage/{bid}/files/missing999").status_code == 404
        assert client.get("/api/stage/bad!id/files/abc").status_code == 400

        # PDF compress job exposes batch_id + supports attachment vs inline=1
        pdf_job = _poll_job(
            client,
            client.post("/api/jobs", json={"batch_id": bid, "mode": "compress", "file_ids": [pdf_fid], "preset": "medium"}).json()["job_id"],
        )
        assert pdf_job["batch_id"] == bid
        pdf_out_id = pdf_job["items"][0]["output_file_id"]

        att = client.get(f"/api/jobs/{pdf_job['job_id']}/download/{pdf_out_id}")
        assert att.status_code == 200
        assert "attachment" in att.headers.get("content-disposition", "")

        inl = client.get(f"/api/jobs/{pdf_job['job_id']}/download/{pdf_out_id}?inline=1")
        assert inl.status_code == 200
        assert inl.headers.get("content-disposition", "").startswith("inline;")
        assert inl.headers.get("content-type", "").startswith("application/pdf")
        assert inl.content == att.content

        # JPG conversion inline preview serves image/jpeg
        jpg_job = _poll_job(
            client,
            client.post(
                "/api/jobs",
                json={"batch_id": bid, "mode": "convert", "file_ids": [png_fid], "target_format": "jpg"},
            ).json()["job_id"],
        )
        jpg_out_id = jpg_job["items"][0]["output_file_id"]
        jpg_inl = client.get(f"/api/jobs/{jpg_job['job_id']}/download/{jpg_out_id}?inline=1")
        assert jpg_inl.status_code == 200
        assert jpg_inl.headers.get("content-type", "").startswith("image/jpeg")
        assert jpg_inl.headers.get("content-disposition", "").startswith("inline;")

        # ZIP archive preview-info returns structured file list
        zip_job = _poll_job(
            client,
            client.post("/api/jobs", json={"batch_id": bid, "mode": "zip", "archive_name": "prev.zip"}).json()["job_id"],
        )
        zip_out_id = zip_job["items"][0]["output_file_id"]
        zinfo = client.get(f"/api/jobs/{zip_job['job_id']}/preview-info/{zip_out_id}")
        assert zinfo.status_code == 200
        zdata = zinfo.json()
        assert zdata["kind"] == "archive"
        assert zdata["total_entries"] == 2
        assert sorted(e["name"] for e in zdata["entries"]) == ["preview.pdf", "sample.png"]


def test_api_history_persists_across_app_restart_and_video_keeps_real_format(tmp_path):
    import shutil
    import subprocess

    ws = tmp_path / "ws"
    app1 = create_app(Settings(workspace_tmp=ws))
    with TestClient(app1, base_url="http://127.0.0.1:8000") as c1:
        png_bytes = _make_png_bytes(220, 160)
        st = c1.post(
            "/api/stage",
            files=[
                ("files", ("first.png", png_bytes, "image/png")),
                ("files", ("second.png", png_bytes, "image/png")),
            ],
        )
        assert st.status_code == 200
        bid = st.json()["batch_id"]
        first_id = st.json()["files"][0]["file_id"]

        # Selective compression of ONLY first.png leaves second.png staged untouched
        j1 = _poll_job(
            c1,
            c1.post("/api/jobs", json={"batch_id": bid, "mode": "compress", "file_ids": [first_id], "preset": "high"}).json()["job_id"],
        )
        assert len(j1["items"]) == 1
        assert j1["items"][0]["output_filename"] == "first.png"

        # If ffmpeg is present, verify video compresses as .mp4 (NOT .zip!)
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg:
            vid_p = tmp_path / "clip.mp4"
            subprocess.run(
                [ffmpeg, "-y", "-f", "lavfi", "-i", "testsrc=duration=1.5:size=640x360:rate=24", "-c:v", "libx264", str(vid_p)],
                capture_output=True,
                check=True,
                timeout=30,
            )
            vst = c1.post("/api/stage", files=[("files", ("clip.mp4", vid_p.read_bytes(), "video/mp4"))])
            assert vst.status_code == 200
            vjob = _poll_job(
                c1,
                c1.post("/api/jobs", json={"batch_id": vst.json()["batch_id"], "mode": "compress", "preset": "high"}).json()["job_id"],
            )
            assert vjob["status"] == "completed"
            assert vjob["items"][0]["output_filename"] == "clip.mp4"
            assert not vjob["items"][0]["output_filename"].endswith(".zip")

    # Simulate closing and reopening the app with a brand-new create_app() instance
    app2 = create_app(Settings(workspace_tmp=ws))
    with TestClient(app2, base_url="http://127.0.0.1:8000") as c2:
        hist = c2.get("/api/history")
        assert hist.status_code == 200
        items = hist.json()["items"]
        assert any(it["filename"] == "first.png" for it in items)
        hid = items[0]["history_id"]

        dl = c2.get(f"/api/history/{hid}/download?inline=1")
        assert dl.status_code == 200
        assert dl.headers.get("content-disposition", "").startswith("inline;")

        prom = c2.post(f"/api/history/{hid}/promote")
        assert prom.status_code == 200
        assert len(prom.json()["files"]) == 1


def test_api_zip_precompress_media_shrinks_far_beyond_lossless_zip(tmp_path):
    app = create_app(Settings(workspace_tmp=tmp_path))
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        big_png = _make_png_bytes(700, 500)
        st = client.post("/api/stage", files=[("files", ("big.png", big_png, "image/png"))])
        assert st.status_code == 200
        bid = st.json()["batch_id"]

        lossless_zip = _poll_job(
            client,
            client.post("/api/jobs", json={"batch_id": bid, "mode": "zip", "archive_name": "lossless.zip"}).json()["job_id"],
        )
        ultra_zip = _poll_job(
            client,
            client.post(
                "/api/jobs",
                json={"batch_id": bid, "mode": "zip", "archive_name": "ultra.zip", "compress_before_zip": "ultra"},
            ).json()["job_id"],
        )
        assert lossless_zip["status"] == "completed"
        assert ultra_zip["status"] == "completed"
        assert ultra_zip["items"][0]["output_bytes"] < lossless_zip["items"][0]["output_bytes"] * 0.4


def test_api_stage_allows_more_than_50_files_chunked(tmp_path):
    app = create_app(Settings(workspace_tmp=tmp_path))
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        chunk1 = [("files", (f"doc_{i:03d}.txt", b"hello", "text/plain")) for i in range(35)]
        st1 = client.post("/api/stage", files=chunk1)
        assert st1.status_code == 200
        bid = st1.json()["batch_id"]

        chunk2 = [("files", (f"doc_{i:03d}.txt", b"world", "text/plain")) for i in range(35, 65)]
        st2 = client.post("/api/stage", data={"batch_id": bid}, files=chunk2)
        assert st2.status_code == 200
        assert len(st2.json()["files"]) == 65


def test_api_folder_relative_path_preserved_in_stage_and_zip(tmp_path):
    app = create_app(Settings(workspace_tmp=tmp_path))
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        st = client.post(
            "/api/stage",
            data={"rel_paths": ["economics/ch1.txt", "economics/sub/ch2.txt", "../evil.txt"]},
            files=[
                ("files", ("ch1.txt", b"chapter one", "text/plain")),
                ("files", ("ch2.txt", b"chapter two", "text/plain")),
                ("files", ("evil.txt", b"plain", "text/plain")),
            ],
        )
        assert st.status_code == 200
        files = st.json()["files"]
        assert files[0]["relative_path"] == "economics/ch1.txt"
        assert files[1]["relative_path"] == "economics/sub/ch2.txt"
        assert files[2]["relative_path"] is None

        job = _poll_job(
            client,
            client.post(
                "/api/jobs",
                json={"batch_id": st.json()["batch_id"], "mode": "zip", "archive_name": "economics.zip"},
            ).json()["job_id"],
        )
        assert job["status"] == "completed"
        dl = client.get(f"/api/jobs/{job['job_id']}/download/{job['items'][0]['output_file_id']}")
        assert dl.status_code == 200
        import zipfile
        with zipfile.ZipFile(io.BytesIO(dl.content)) as zf:
            names = set(zf.namelist())
        assert "economics/ch1.txt" in names
        assert "economics/sub/ch2.txt" in names
        assert "evil.txt" in names



