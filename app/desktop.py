"""Standalone native desktop window launcher for Local File Studio (no browser required)."""

from __future__ import annotations

import socket
import threading
import time
import urllib.request

import uvicorn
import webview

from app.config import Settings, get_settings
from app.main import create_app


def _pick_free_port(preferred: int = 8000) -> int:
    """Return preferred loopback port if free, else an ephemeral free port."""
    for candidate in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", candidate))
                return int(sock.getsockname()[1])
            except OSError:
                continue
    raise RuntimeError("Could not allocate a free loopback port on 127.0.0.1")


def _wait_for_health(url: str, timeout: float = 12.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{url}/api/health", timeout=1.0) as resp:
                if resp.status == 200:
                    return
        except Exception:
            time.sleep(0.1)
    raise RuntimeError("Local File Studio engine failed to start in time.")


def main() -> None:
    """Start the local FastAPI engine and open a standalone native desktop window."""
    cfg = get_settings()
    port = _pick_free_port(cfg.port)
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
    server_thread = threading.Thread(target=server.run, name="lfs-server", daemon=True)
    server_thread.start()

    url = f"http://127.0.0.1:{port}"
    try:
        _wait_for_health(url)
        webview.settings["ALLOW_DOWNLOADS"] = True
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = False
        webview.create_window(
            "Local File Studio",
            url,
            width=1240,
            height=840,
            min_size=(380, 620),
            background_color="#080c15",
        )
        profile_dir = (cfg.workspace_tmp / "webview_profile").resolve()
        profile_dir.mkdir(parents=True, exist_ok=True)
        webview.start(private_mode=False, storage_path=str(profile_dir))
    finally:
        server.should_exit = True
        server_thread.join(timeout=3.0)


if __name__ == "__main__":
    main()
