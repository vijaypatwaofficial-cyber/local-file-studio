"""Runtime configuration for Local File Studio."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    """Application settings with safe offline and mobile-friendly defaults."""

    host: str = "127.0.0.1"
    port: int = 8000
    workspace_tmp: Path = Path("workspace_tmp")
    job_ttl_seconds: int = 1800
    max_zip_uncompressed_bytes: int = 500 * 1024 * 1024
    max_zip_ratio: int = 100
    min_dpi: int = 72
    min_quality: int = 20
    max_workers: int = 2
    max_upload_file_bytes: int = 500 * 1024 * 1024
    max_files_per_batch: int = 500
    max_total_workspace_bytes: int = 10 * 1024 * 1024 * 1024
    max_pdf_pages: int = 300


def _int_env(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return int(raw)


def get_settings() -> Settings:
    """Load settings from environment variables with offline local defaults."""
    root = Path(os.getenv("LFS_WORKSPACE_TMP", "workspace_tmp"))
    return Settings(
        host=os.getenv("LFS_HOST", "127.0.0.1"),
        port=_int_env("LFS_PORT", 8000),
        workspace_tmp=root,
        job_ttl_seconds=_int_env("LFS_JOB_TTL_SECONDS", 1800),
        max_zip_uncompressed_bytes=_int_env("LFS_MAX_ZIP_BYTES", 500 * 1024 * 1024),
        max_zip_ratio=_int_env("LFS_MAX_ZIP_RATIO", 100),
        min_dpi=_int_env("LFS_MIN_DPI", 72),
        min_quality=_int_env("LFS_MIN_QUALITY", 20),
        max_workers=max(1, _int_env("LFS_MAX_WORKERS", 2)),
        max_upload_file_bytes=_int_env("LFS_MAX_UPLOAD_BYTES", 500 * 1024 * 1024),
        max_files_per_batch=max(1, _int_env("LFS_MAX_FILES_PER_BATCH", 500)),
        max_total_workspace_bytes=max(1024 * 1024, _int_env("LFS_MAX_WORKSPACE_BYTES", 10 * 1024 * 1024 * 1024)),
        max_pdf_pages=max(1, _int_env("LFS_MAX_PDF_PAGES", 300)),
    )
