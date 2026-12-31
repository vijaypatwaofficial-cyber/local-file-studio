"""FastAPI entrypoint, offline security headers, and local API routes for Local File Studio."""

from __future__ import annotations

import argparse
import asyncio
from contextlib import asynccontextmanager
import mimetypes
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
import uvicorn

from app.config import Settings, get_settings
from app.engines.archives import inspect_zip
from app.engines.estimator import allocate_batch_budgets, estimate_file
from app.engines.pdf_raster import detect_raster_backend, render_pdf_page_thumbnail
from app.models import (
    CleanupResponse,
    EstimateItemResult,
    EstimateRequest,
    EstimateResponse,
    FeasibilityStatus,
    HealthResponse,
    HistoryListResponse,
    JobCreateRequest,
    JobStatusResponse,
    StageFromOutputRequest,
    StageResponse,
    TargetScope,
)
from app.services.history import HistoryManager
from app.services.jobs import JobManager
from app.services.storage import SUPPORTED_TARGETS_BY_EXT, StorageManager, UploadLimitError

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

_CSP_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "media-src 'self' blob:; "
    "font-src 'self'; "
    "connect-src 'self'; "
    "frame-src 'self' blob:; "
    "object-src 'self' blob:; "
    "base-uri 'self'; "
    "frame-ancestors 'self'"
)

_INLINE_MEDIA_TYPES: dict[str, str] = {
    ".pdf": "application/pdf",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/plain; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
    ".html": "text/plain; charset=utf-8",
    ".htm": "text/plain; charset=utf-8",
    ".zip": "application/zip",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
    ".mkv": "video/x-matroska",
    ".avi": "video/x-msvideo",
    ".m4v": "video/x-m4v",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
_STATE_CHANGING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _extract_host_name(raw_host: str | None) -> str:
    if not raw_host:
        return ""
    host = raw_host.strip().lower()
    if host.startswith("["):
        end = host.find("]")
        return host[1:end] if end > 1 else host
    if ":" in host:
        return host.split(":", 1)[0]
    return host


def _sanitize_disposition_filename(raw_name: str, storage: StorageManager) -> str:
    cleaned = storage.sanitize_filename(raw_name.replace("/", "_"))
    for ch in (";", '"', "\r", "\n"):
        cleaned = cleaned.replace(ch, "_")
    return cleaned or "file"


def _serve_local_file(path: Path, raw_name: str, storage: StorageManager, inline: bool = False) -> FileResponse:
    safe_name = _sanitize_disposition_filename(raw_name, storage)
    media_type = _INLINE_MEDIA_TYPES.get(path.suffix.lower()) or mimetypes.guess_type(safe_name)[0] or "application/octet-stream"
    if inline:
        return FileResponse(
            path,
            media_type=media_type,
            headers={"Content-Disposition": f'inline; filename="{safe_name}"'},
        )
    return FileResponse(path, filename=safe_name, media_type=media_type)


def _build_preview_info_payload(path: Path, filename: str) -> dict[str, Any]:
    ext = path.suffix.lower().lstrip(".")
    payload: dict[str, Any] = {
        "filename": filename,
        "extension": ext,
        "size_bytes": path.stat().st_size,
    }
    if ext == "zip":
        entries = inspect_zip(path)
        payload["kind"] = "archive"
        payload["total_entries"] = len(entries)
        payload["truncated"] = len(entries) > 500
        payload["entries"] = [
            {
                "name": e.name,
                "compressed_size": e.compressed_size,
                "uncompressed_size": e.uncompressed_size,
                "is_dir": e.is_dir,
            }
            for e in entries[:500]
        ]
    else:
        payload["kind"] = ext
    return payload


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application."""
    cfg = settings or get_settings()
    storage = StorageManager(cfg)
    history = HistoryManager(cfg)
    jobs = JobManager(cfg, storage, history=history)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        storage.clear_all_idle()
        stop_event = asyncio.Event()

        async def _sweeper() -> None:
            while not stop_event.is_set():
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=60.0)
                except asyncio.TimeoutError:
                    jobs.evict_expired_jobs(cfg.job_ttl_seconds)

        task = asyncio.create_task(_sweeper())
        try:
            yield
        finally:
            stop_event.set()
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            jobs.shutdown()

    application = FastAPI(
        title="Local File Studio",
        version="0.1.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    application.state.settings = cfg
    application.state.storage = storage
    application.state.history = history
    application.state.jobs = jobs

    @application.middleware("http")
    async def _offline_security_headers(request: Request, call_next: Any) -> Response:
        is_loopback_bind = cfg.host.strip().lower() in _LOOPBACK_HOSTS
        req_host = _extract_host_name(request.headers.get("host"))
        if is_loopback_bind and req_host not in _LOOPBACK_HOSTS:
            return JSONResponse(status_code=400, content={"detail": "Invalid Host header for local server."})

        if request.method in _STATE_CHANGING_METHODS and request.url.path.startswith("/api/"):
            sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
            if sec_fetch_site == "cross-site":
                return JSONResponse(status_code=403, content={"detail": "Cross-site API requests are blocked."})
            origin = request.headers.get("origin")
            if origin:
                parsed_origin = urlparse(origin)
                origin_host = (parsed_origin.hostname or "").strip().lower()
                if origin_host != req_host or (is_loopback_bind and origin_host not in _LOOPBACK_HOSTS):
                    return JSONResponse(status_code=403, content={"detail": "Cross-origin API requests are blocked."})

        response = await call_next(request)
        response.headers["Content-Security-Policy"] = _CSP_POLICY
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store" if request.url.path.startswith("/api/") else "no-cache"
        return response

    if STATIC_DIR.exists():
        application.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @application.get("/", response_class=HTMLResponse)
    async def index() -> Response:
        index_file = STATIC_DIR / "index.html"
        if index_file.exists():
            return FileResponse(index_file, media_type="text/html; charset=utf-8")
        return HTMLResponse("<!doctype html><html><body><h1>Local File Studio</h1></body></html>")

    @application.get("/manifest.json")
    async def manifest() -> Response:
        manifest_file = STATIC_DIR / "manifest.json"
        if not manifest_file.exists():
            raise HTTPException(status_code=404, detail="Manifest not found")
        return FileResponse(manifest_file, media_type="application/manifest+json")

    @application.get("/sw.js")
    async def service_worker() -> Response:
        sw_file = STATIC_DIR / "sw.js"
        if not sw_file.exists():
            raise HTTPException(status_code=404, detail="Service worker not found")
        return FileResponse(sw_file, media_type="application/javascript")

    @application.get("/api/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        return HealthResponse(
            status="ok",
            local_only=cfg.host in {"127.0.0.1", "localhost", "::1"},
            bind_host=f"{cfg.host}:{cfg.port}",
            raster_backend=detect_raster_backend(),
            disk_usage_bytes=storage.disk_usage_bytes(),
            supported_conversions=SUPPORTED_TARGETS_BY_EXT,
        )

    @application.post("/api/stage", response_model=StageResponse)
    async def stage_uploads(
        files: list[UploadFile] = File(...),
        batch_id: str | None = Form(default=None),
        rel_paths: list[str] | None = Form(default=None),
    ) -> StageResponse:
        try:
            batch = await storage.stage_streamed_uploads(files, batch_id=batch_id, rel_paths=rel_paths)
            return batch.to_response()
        except UploadLimitError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.post("/api/stage/from-output", response_model=StageResponse)
    async def stage_from_output(req: StageFromOutputRequest) -> StageResponse:
        try:
            batch = jobs.promote_output_to_stage(req.job_id, req.file_id, target_batch_id=req.batch_id)
            return batch.to_response()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except (KeyError, FileNotFoundError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @application.post("/api/estimate", response_model=EstimateResponse)
    async def estimate(req: EstimateRequest) -> EstimateResponse:
        try:
            records = storage.resolve_batch_files(req.batch_id, req.file_ids)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        preset_val = req.preset.value if req.preset else None
        if req.scope == TargetScope.TOTAL_BATCH or req.combined_pdf:
            batch_est = allocate_batch_budgets(
                [r.path for r in records],
                total_target_bytes=req.target_bytes,
                preset=preset_val,
                preserve_crisp_text=req.preserve_crisp_text,
                convert_to_pdf=req.convert_to_pdf,
                allow_image_format_fallback=req.allow_image_format_fallback,
                combined_pdf=req.combined_pdf,
            )
            items = [
                EstimateItemResult(
                    file_id=rec.info.file_id,
                    filename=rec.info.filename,
                    original_bytes=est.original_bytes,
                    allocated_target_bytes=est.allocated_target_bytes,
                    estimated_min_bytes=est.estimated_min_bytes,
                    estimated_recommended_bytes=est.estimated_recommended_bytes,
                    feasibility=est.feasibility,
                    strategy_hint=est.strategy_hint,
                )
                for rec, est in zip(records, batch_est.items)
            ]
            overall = batch_est.overall_feasibility
            summary = batch_est.summary_hint
            if req.combined_pdf and req.target_bytes is not None:
                if batch_est.total_estimated_recommended_bytes <= req.target_bytes:
                    overall = FeasibilityStatus.ACHIEVABLE
                    summary = "Combined output PDF fits cleanly inside your Target MB."
                elif batch_est.total_estimated_min_bytes <= req.target_bytes:
                    overall = FeasibilityStatus.TIGHT_QUALITY_TRADEOFF
                    summary = "Combined output PDF can reach Target MB via stronger image/stream compression."
                else:
                    overall = FeasibilityStatus.BELOW_FLOOR
                    summary = f"Combined PDF floor is ~{max(1, batch_est.total_estimated_min_bytes // 1024)} KB."
            return EstimateResponse(
                batch_id=req.batch_id,
                scope=req.scope,
                items=items,
                total_original_bytes=batch_est.total_original_bytes,
                total_estimated_min_bytes=batch_est.total_estimated_min_bytes,
                total_estimated_recommended_bytes=batch_est.total_estimated_recommended_bytes,
                overall_feasibility=overall,
                summary_hint=summary,
            )

        items = []
        for rec in records:
            est = estimate_file(
                rec.path,
                target_bytes=req.target_bytes,
                preset=preset_val,
                preserve_crisp_text=req.preserve_crisp_text,
                convert_to_pdf=req.convert_to_pdf,
                allow_image_format_fallback=req.allow_image_format_fallback,
            )
            items.append(
                EstimateItemResult(
                    file_id=rec.info.file_id,
                    filename=rec.info.filename,
                    original_bytes=est.original_bytes,
                    allocated_target_bytes=est.allocated_target_bytes,
                    estimated_min_bytes=est.estimated_min_bytes,
                    estimated_recommended_bytes=est.estimated_recommended_bytes,
                    feasibility=est.feasibility,
                    strategy_hint=est.strategy_hint,
                )
            )

        total_orig = sum(i.original_bytes for i in items)
        total_min = sum(i.estimated_min_bytes for i in items)
        total_rec = sum(i.estimated_recommended_bytes for i in items)
        if not items:
            overall = FeasibilityStatus.ACHIEVABLE
            summary = "Add files to preview size estimates."
        elif any(i.feasibility == FeasibilityStatus.BELOW_FLOOR for i in items):
            overall = FeasibilityStatus.BELOW_FLOOR
            summary = "One or more files sit below readable minimum for the requested target."
        elif any(i.feasibility == FeasibilityStatus.TIGHT_QUALITY_TRADEOFF for i in items):
            overall = FeasibilityStatus.TIGHT_QUALITY_TRADEOFF
            summary = "Target is achievable with stronger image compression or downscaling."
        elif all(i.feasibility == FeasibilityStatus.ALREADY_UNDER_TARGET for i in items):
            overall = FeasibilityStatus.ALREADY_UNDER_TARGET
            summary = "All files are already under your target limit."
        else:
            overall = FeasibilityStatus.ACHIEVABLE
            summary = "All files fit cleanly within target."

        return EstimateResponse(
            batch_id=req.batch_id,
            scope=req.scope,
            items=items,
            total_original_bytes=total_orig,
            total_estimated_min_bytes=total_min,
            total_estimated_recommended_bytes=total_rec,
            overall_feasibility=overall,
            summary_hint=summary,
        )

    @application.post("/api/jobs", response_model=JobStatusResponse)
    async def create_job(req: JobCreateRequest) -> JobStatusResponse:
        try:
            return jobs.create_and_start_job(req)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.get("/api/jobs/{job_id}", response_model=JobStatusResponse)
    async def get_job_status(job_id: str) -> JobStatusResponse:
        try:
            return jobs.get_job(job_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @application.get("/api/jobs/{job_id}/download/{file_id}")
    async def download_output(job_id: str, file_id: str, inline: bool = Query(default=False)) -> FileResponse:
        try:
            path, filename = jobs.get_output_file(job_id, file_id)
            return _serve_local_file(path, filename, storage, inline=inline)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except (KeyError, FileNotFoundError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @application.get("/api/stage/{batch_id}/files/{file_id}")
    async def read_staged_file(batch_id: str, file_id: str, inline: bool = Query(default=True)) -> FileResponse:
        try:
            storage.validate_id(file_id, "file_id")
            records = storage.resolve_batch_files(batch_id, [file_id])
            rec = records[0]
            if not rec.path.exists():
                raise FileNotFoundError("Staged file is no longer available.")
            return _serve_local_file(rec.path, rec.info.filename, storage, inline=inline)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except (KeyError, FileNotFoundError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @application.get("/api/stage/{batch_id}/files/{file_id}/pages/{page_index}/thumb")
    async def get_pdf_page_thumbnail(batch_id: str, file_id: str, page_index: int) -> Response:
        try:
            storage.validate_id(file_id, "file_id")
            if page_index < 0 or page_index >= cfg.max_pdf_pages:
                raise HTTPException(status_code=400, detail="Page index out of allowed range.")
            records = storage.resolve_batch_files(batch_id, [file_id])
            rec = records[0]
            if rec.info.extension.lower() != "pdf" or rec.info.is_encrypted:
                raise HTTPException(status_code=400, detail="Thumbnails are available only for unlocked PDFs.")
            thumb_bytes = render_pdf_page_thumbnail(rec.path, page_index, max_width=160)
            return Response(content=thumb_bytes, media_type="image/jpeg")
        except HTTPException:
            raise
        except IndexError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except (KeyError, FileNotFoundError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @application.get("/api/jobs/{job_id}/preview-info/{file_id}")
    async def preview_output_info(job_id: str, file_id: str) -> dict[str, Any]:
        try:
            path, filename = jobs.get_output_file(job_id, file_id)
            return _build_preview_info_payload(path, filename)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except (KeyError, FileNotFoundError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @application.get("/api/history", response_model=HistoryListResponse)
    async def list_history() -> HistoryListResponse:
        return HistoryListResponse(items=history.list_items())

    @application.get("/api/history/{history_id}/download")
    async def download_history_file(history_id: str, inline: bool = Query(default=False)) -> FileResponse:
        try:
            path, filename = history.get_file(history_id)
            return _serve_local_file(path, filename, storage, inline=inline)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except (KeyError, FileNotFoundError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @application.get("/api/history/{history_id}/preview-info")
    async def preview_history_info(history_id: str) -> dict[str, Any]:
        try:
            path, filename = history.get_file(history_id)
            return _build_preview_info_payload(path, filename)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except (KeyError, FileNotFoundError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @application.post("/api/history/{history_id}/promote", response_model=StageResponse)
    async def promote_history_to_stage(history_id: str, batch_id: str | None = Query(default=None)) -> StageResponse:
        try:
            path, filename = history.get_file(history_id)
            batch = storage.stage_existing_file(path, filename, batch_id=batch_id)
            return batch.to_response()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except (KeyError, FileNotFoundError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @application.delete("/api/history/{history_id}")
    async def delete_history_entry(history_id: str) -> dict[str, bool]:
        try:
            return {"deleted": history.delete_item(history_id)}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.delete("/api/history")
    async def clear_history_entries() -> dict[str, int]:
        return {"removed": history.clear_all()}

    @application.get("/api/jobs/{job_id}/download-all")
    async def download_all(job_id: str) -> FileResponse:
        try:
            bundle = jobs.build_batch_zip(job_id)
            return FileResponse(bundle, filename=f"local-file-studio-{job_id}.zip", media_type="application/zip")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @application.delete("/api/jobs/{job_id}")
    async def delete_job(job_id: str) -> dict[str, bool]:
        try:
            return {"deleted": jobs.delete_job(job_id)}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.delete("/api/stage/{batch_id}/files/{file_id}")
    async def delete_staged_file(batch_id: str, file_id: str) -> dict[str, bool]:
        try:
            return {"deleted": storage.delete_staged_file(batch_id, file_id)}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @application.delete("/api/stage/{batch_id}")
    async def delete_batch(batch_id: str) -> dict[str, bool]:
        try:
            return {"deleted": storage.delete_batch(batch_id)}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.post("/api/cleanup", response_model=CleanupResponse)
    async def cleanup_idle() -> CleanupResponse:
        removed = jobs.evict_expired_jobs(0)
        return CleanupResponse(removed_entries=removed, disk_usage_bytes=storage.disk_usage_bytes())

    return application


app = create_app()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Local File Studio offline web engine")
    cfg = get_settings()
    parser.add_argument("--host", default=cfg.host, help="Bind host (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=cfg.port, help="Bind port (default 8000)")
    args = parser.parse_args()
    runtime_cfg = Settings(
        host=args.host,
        port=args.port,
        workspace_tmp=cfg.workspace_tmp,
        job_ttl_seconds=cfg.job_ttl_seconds,
        max_zip_uncompressed_bytes=cfg.max_zip_uncompressed_bytes,
        max_zip_ratio=cfg.max_zip_ratio,
        min_dpi=cfg.min_dpi,
        min_quality=cfg.min_quality,
        max_workers=cfg.max_workers,
        max_upload_file_bytes=cfg.max_upload_file_bytes,
    )
    uvicorn.run(create_app(runtime_cfg), host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
