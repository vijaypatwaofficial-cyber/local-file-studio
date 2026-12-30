from app.config import get_settings
from app.models import EstimateRequest, JobCreateRequest, JobMode, TargetScope


def test_settings_enforce_local_and_readability_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("LFS_WORKSPACE_TMP", str(tmp_path))
    s = get_settings()
    assert s.host == "127.0.0.1"
    assert s.port == 8000
    assert s.min_dpi == 72
    assert s.min_quality == 20
    assert s.max_zip_ratio == 100
    assert s.max_zip_uncompressed_bytes == 500 * 1024 * 1024
    assert s.job_ttl_seconds == 1800
    assert s.workspace_tmp == tmp_path


def test_estimate_and_job_models_accept_target_bytes_and_scope():
    req = EstimateRequest(
        batch_id="b1",
        target_bytes=10 * 1024 * 1024,
        scope=TargetScope.TOTAL_BATCH,
    )
    assert req.scope == TargetScope.TOTAL_BATCH
    assert req.preserve_crisp_text is True

    job = JobCreateRequest(
        batch_id="b1",
        mode=JobMode.CONVERT,
        target_format="pdf",
        target_bytes=5_000_000,
    )
    assert job.mode == JobMode.CONVERT
    assert job.preserve_crisp_text is True
    assert job.scope == TargetScope.EACH_FILE
