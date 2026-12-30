import io
import os
import random
import time

from PIL import Image
from pypdf import PdfReader

from app.config import Settings
from app.models import CompressionPreset, JobCreateRequest, JobMode, TargetScope
from app.services.jobs import JobManager
from app.services.storage import StorageManager


def _noisy_jpg_bytes(w=900, h=600) -> bytes:
    rng = random.Random(33)
    raw = bytes(rng.randrange(0, 256) for _ in range(w * h * 3))
    buf = io.BytesIO()
    Image.frombytes("RGB", (w, h), raw).save(buf, format="JPEG", quality=95)
    return buf.getvalue()


def _wait_for_job(jm: JobManager, job_id: str, timeout: float = 10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st = jm.get_job(job_id)
        if st.status in {"completed", "partial", "failed"}:
            return st
        time.sleep(0.05)
    raise TimeoutError(f"Job {job_id} did not finish in time")


def test_sanitize_filename_and_duplicate_staging(tmp_path):
    settings = Settings(workspace_tmp=tmp_path)
    storage = StorageManager(settings)

    assert storage.sanitize_filename("../../evil\\path/my doc\x00.pdf") == "my doc_.pdf" or "my" in storage.sanitize_filename("../../evil\\path/my doc\x00.pdf")
    assert ".." not in storage.sanitize_filename("../../evil.txt")
    assert "/" not in storage.sanitize_filename("a/b/c.txt")
    assert "\\" not in storage.sanitize_filename(r"C:\secret\x.txt")

    batch = storage.stage_files([("dup.txt", b"first"), ("dup.txt", b"second")])
    assert len(batch.files) == 2
    names = [f.info.filename for f in batch.files]
    assert len(set(names)) == 2


def test_single_pass_convert_to_pdf_plus_target_bytes_and_chaining(tmp_path):
    settings = Settings(workspace_tmp=tmp_path)
    storage = StorageManager(settings)
    jm = JobManager(settings, storage)
    try:
        jpg_bytes = _noisy_jpg_bytes(900, 650)
        assert len(jpg_bytes) > 350_000
        batch = storage.stage_files([("scan.jpg", jpg_bytes)])

        job = jm.create_and_start_job(
            JobCreateRequest(
                batch_id=batch.batch_id,
                mode=JobMode.CONVERT,
                target_format="pdf",
                target_bytes=120_000,
                preserve_crisp_text=True,
            )
        )
        done = _wait_for_job(jm, job.job_id)
        assert done.status == "completed"
        assert done.items[0].output_filename.endswith(".pdf")
        assert done.items[0].output_bytes <= 120_000

        out_path, _ = jm.get_output_file(done.job_id, done.items[0].output_file_id)
        assert len(PdfReader(str(out_path)).pages) == 1

        # Zero-upload chaining: promote generated PDF into staging and zip it
        chained_batch = jm.promote_output_to_stage(done.job_id, done.items[0].output_file_id)
        zip_job = jm.create_and_start_job(
            JobCreateRequest(batch_id=chained_batch.batch_id, mode=JobMode.ZIP, archive_name="chained.zip")
        )
        zip_done = _wait_for_job(jm, zip_job.job_id)
        assert zip_done.status == "completed"
        assert zip_done.items[0].output_filename == "chained.zip"
    finally:
        jm.shutdown()


def test_partial_batch_with_corrupt_sibling_and_zip_bundling(tmp_path):
    settings = Settings(workspace_tmp=tmp_path)
    storage = StorageManager(settings)
    jm = JobManager(settings, storage)
    try:
        batch = storage.stage_files(
            [
                ("good.jpg", _noisy_jpg_bytes(400, 300)),
                ("bad.pdf", b"not really a pdf"),
            ]
        )
        job = jm.create_and_start_job(
            JobCreateRequest(
                batch_id=batch.batch_id,
                mode=JobMode.COMPRESS,
                preset=CompressionPreset.MEDIUM,
                scope=TargetScope.EACH_FILE,
            )
        )
        done = _wait_for_job(jm, job.job_id)
        assert done.status == "partial"
        statuses = {it.source_filename: it.status for it in done.items}
        assert statuses["good.jpg"] == "completed"
        assert statuses["bad.pdf"] == "failed"
        assert done.download_all_ready is True

        bundle_zip = jm.build_batch_zip(done.job_id)
        assert bundle_zip.exists() and bundle_zip.stat().st_size > 0
    finally:
        jm.shutdown()


def test_purge_expired_skips_active_jobs_and_cleans_old_idle(tmp_path):
    settings = Settings(workspace_tmp=tmp_path, job_ttl_seconds=10)
    storage = StorageManager(settings)

    old_batch = storage.stage_files([("old.txt", b"stale")])
    active_batch = storage.stage_files([("active.txt", b"running")])

    old_dir = storage.batch_dir(old_batch.batch_id)
    active_dir = storage.batch_dir(active_batch.batch_id)
    past = time.time() - 3600
    os.utime(old_dir, (past, past))
    os.utime(active_dir, (past, past))

    removed = storage.purge_expired(ttl_seconds=60, active_batch_ids={active_batch.batch_id})
    assert removed >= 1
    assert not old_dir.exists()
    assert active_dir.exists()
