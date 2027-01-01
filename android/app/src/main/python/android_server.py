"""Embedded FastAPI launcher for the standalone Android APK (Chaquopy)."""

from __future__ import annotations

import os
import socket
import threading

_SERVER_THREAD: threading.Thread | None = None
_SERVER_PORT: int | None = None
_LOCK = threading.Lock()


def _pick_free_port(preferred: int = 8765) -> int:
    for candidate in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", candidate))
                return int(sock.getsockname()[1])
            except OSError:
                continue
    raise RuntimeError("Could not allocate a free local loopback port")


def start_server(workspace_dir: str) -> int:
    """Start the local FastAPI engine once and return its loopback port."""
    global _SERVER_THREAD, _SERVER_PORT
    with _LOCK:
        if _SERVER_PORT is not None and _SERVER_THREAD is not None and _SERVER_THREAD.is_alive():
            return _SERVER_PORT

        os.makedirs(workspace_dir, exist_ok=True)
        os.environ["LFS_WORKSPACE_TMP"] = workspace_dir
        os.environ["LFS_HOST"] = "127.0.0.1"

        from app.config import Settings, get_settings
        from app.main import create_app
        import uvicorn

        cfg = get_settings()
        port = _pick_free_port(8765)
        runtime_cfg = Settings(
            host="127.0.0.1",
            port=port,
            workspace_tmp=cfg.workspace_tmp,
            job_ttl_seconds=cfg.job_ttl_seconds,
            max_zip_uncompressed_bytes=cfg.max_zip_uncompressed_bytes,
            max_zip_ratio=cfg.max_zip_ratio,
            min_dpi=cfg.min_dpi,
            min_quality=cfg.min_quality,
            max_workers=cfg.max_workers,
            max_upload_file_bytes=cfg.max_upload_file_bytes,
            max_files_per_batch=cfg.max_files_per_batch,
            max_total_workspace_bytes=cfg.max_total_workspace_bytes,
            max_pdf_pages=cfg.max_pdf_pages,
        )

        server = uvicorn.Server(
            uvicorn.Config(
                create_app(runtime_cfg),
                host="127.0.0.1",
                port=port,
                log_level="warning",
            )
        )
        t = threading.Thread(target=server.run, name="lfs-android-server", daemon=True)
        t.start()
        _SERVER_THREAD = t
        _SERVER_PORT = port
        return port
