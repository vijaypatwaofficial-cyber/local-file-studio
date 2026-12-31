"""Local staging storage, file metadata inspection, and TTL cleanup manager."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re
import shutil
import threading
import time
import uuid

from app.config import Settings
from app.engines.archives import inspect_zip
from app.engines.images import IMAGE_EXTENSIONS, inspect_image
from app.engines.pdf_engine import inspect_pdf
from app.engines.security import inspect_vault_file, is_office_encrypted, is_vault_file
from app.engines.video import VIDEO_EXTENSIONS, inspect_video
from app.models import StageFileInfo, StageResponse, ZipEntrySummary

SUPPORTED_TARGETS_BY_EXT: dict[str, list[str]] = {
    **{ext.lstrip("."): ["pdf", "jpg", "png", "webp", "bmp", "tiff"] for ext in IMAGE_EXTENSIONS},
    "pdf": ["png", "jpg", "webp", "txt", "docx"],
    "pptx": ["pdf", "txt"],
    "docx": ["pdf", "md", "html", "txt"],
    "md": ["pdf", "html", "txt", "docx"],
    "html": ["pdf", "txt", "md", "docx"],
    "htm": ["pdf", "txt", "md", "docx"],
    "txt": ["pdf", "md", "html", "docx"],
    "xlsx": ["pdf", "csv"],
    "csv": ["pdf", "xlsx"],
    "zip": [],
}


@dataclass
class StagedFileRecord:
    """In-memory descriptor for one staged file on disk."""

    info: StageFileInfo
    path: Path


@dataclass
class StagedBatch:
    """Collection of staged files sharing one staging directory."""

    batch_id: str
    root_dir: Path
    created_at: float
    files: list[StagedFileRecord] = field(default_factory=list)

    def to_response(self) -> StageResponse:
        infos = [rec.info for rec in self.files]
        return StageResponse(
            batch_id=self.batch_id,
            files=infos,
            total_bytes=sum(i.size_bytes for i in infos),
        )


class UploadLimitError(ValueError):
    """Raised when an upload exceeds configured per-file, batch, or workspace limits."""


def _classify_kind(ext: str) -> str:
    low = ext.lower()
    if f".{low}" in IMAGE_EXTENSIONS:
        return "image"
    if f".{low}" in VIDEO_EXTENSIONS:
        return "video"
    if low == "pdf":
        return "pdf"
    if low == "zip":
        return "archive"
    if low in {"pptx", "docx", "xlsx"}:
        return "office"
    if low in {"txt", "md", "html", "htm", "csv"}:
        return "document"
    if low == "lfsenc":
        return "vault"
    return "other"


class StorageManager:
    """Manages local temporary staging folders, inspection, and safe cleanup."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.root = settings.workspace_tmp.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._batches: dict[str, StagedBatch] = {}
        self._active_staging_batches: set[str] = set()

    @staticmethod
    def validate_id(raw_id: str, label: str = "id") -> str:
        """Reject empty, oversized, or path-traversing batch/job identifiers."""
        if not raw_id or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", raw_id):
            raise ValueError(f"Invalid {label}: {raw_id!r}")
        return raw_id

    @staticmethod
    def sanitize_filename(raw_name: str) -> str:
        """Strip path components and unsafe characters from uploaded filenames."""
        cleaned = raw_name.replace("\x00", "").replace("\\", "/")
        base = cleaned.rsplit("/", 1)[-1].strip()
        base = base.replace("..", "_")
        base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base).strip(" .")
        return base or "file"

    def _safe_subdir(self, prefix: str, raw_id: str, label: str) -> Path:
        clean_id = self.validate_id(raw_id, label=label)
        target = (self.root / f"{prefix}{clean_id}").resolve()
        if not target.is_relative_to(self.root):
            raise ValueError(f"Invalid {label}: escapes workspace")
        return target

    def batch_dir(self, batch_id: str) -> Path:
        return self._safe_subdir("stage_", batch_id, "batch_id")

    def job_dir(self, job_id: str) -> Path:
        return self._safe_subdir("job_", job_id, "job_id")

    def _inspect_staged_file(self, file_id: str, filename: str, path: Path) -> StageFileInfo:
        ext = path.suffix.lower().lstrip(".")
        if ext == "htm":
            ext = "html"
        size_bytes = path.stat().st_size
        kind = _classify_kind(ext)
        supported = list(SUPPORTED_TARGETS_BY_EXT.get(ext, []))
        page_count: int | None = None
        width: int | None = None
        height: int | None = None
        zip_entries: list[ZipEntrySummary] = []
        is_encrypted = False
        note: str | None = None

        if kind == "vault" or is_vault_file(path):
            kind = "vault"
            is_encrypted = True
            supported = []
            try:
                vmeta = inspect_vault_file(path)
                note = f"AES-256-GCM locked file ({vmeta['orig_name']})"
            except ValueError as exc:
                note = str(exc)
        elif kind == "image":
            try:
                meta = inspect_image(path)
                width, height = meta["width"], meta["height"]
            except ValueError as exc:
                note = str(exc)
        elif kind == "video":
            meta = inspect_video(path)
            width, height = meta.get("width"), meta.get("height")
        elif kind == "pdf":
            try:
                meta = inspect_pdf(path)
                page_count = meta["page_count"]
                is_encrypted = bool(meta.get("is_encrypted", False))
                if is_encrypted:
                    supported = []
                    note = "Password-protected PDF (unlock to view, convert, or compress)"
            except ValueError as exc:
                note = str(exc)
        elif kind == "office":
            if is_office_encrypted(path):
                is_encrypted = True
                supported = []
                note = "Password-protected Office document"
        elif kind == "archive":
            try:
                raw_entries = inspect_zip(path)
                zip_entries = [
                    ZipEntrySummary(
                        name=e.name,
                        compressed_size=e.compressed_size,
                        uncompressed_size=e.uncompressed_size,
                        is_dir=e.is_dir,
                    )
                    for e in raw_entries[:200]
                ]
            except ValueError as exc:
                note = str(exc)

        return StageFileInfo(
            file_id=file_id,
            filename=filename,
            extension=ext,
            size_bytes=size_bytes,
            kind=kind,
            page_count=page_count,
            width=width,
            height=height,
            zip_entries=zip_entries,
            supported_targets=supported,
            is_encrypted=is_encrypted,
            metadata_note=note,
        )

    def _unique_candidate_name(self, batch: StagedBatch, existing_extra: list[StagedFileRecord], raw_name: str) -> str:
        safe_name = self.sanitize_filename(raw_name)
        stem = Path(safe_name).stem
        suffix = Path(safe_name).suffix
        with self._lock:
            existing_names = {r.info.filename for r in batch.files} | {r.info.filename for r in existing_extra}
            candidate = safe_name
            idx = 1
            while candidate in existing_names:
                candidate = f"{stem}_{idx}{suffix}"
                idx += 1
        return candidate

    def prepare_batch_for_staging(self, batch_id: str | None = None) -> StagedBatch:
        with self._lock:
            bid = self.validate_id(batch_id, "batch_id") if batch_id is not None else uuid.uuid4().hex[:12]
            batch = self._batches.get(bid)
            if batch is None:
                sdir = self.batch_dir(bid)
                sdir.mkdir(parents=True, exist_ok=True)
                batch = StagedBatch(batch_id=bid, root_dir=sdir, created_at=time.time())
                self._batches[bid] = batch
            self._active_staging_batches.add(bid)
            return batch

    def finish_staging_batch(self, batch_id: str) -> None:
        with self._lock:
            self._active_staging_batches.discard(batch_id)

    @staticmethod
    def sanitize_relative_path(raw: str | None) -> str | None:
        """Sanitize an optional folder-relative path for safe ZIP/UI grouping."""
        if not raw:
            return None
        norm = raw.replace("\\", "/").replace("\x00", "").strip().lstrip("/")
        if not norm or "/" not in norm:
            return None
        parts = [p for p in norm.split("/") if p not in ("", ".", "..")]
        if len(parts) < 2:
            return None
        if len(parts[0]) >= 2 and parts[0][1] == ":":
            return None
        return "/".join(parts)

    async def stage_streamed_uploads(
        self,
        uploads: list[Any],
        batch_id: str | None = None,
        chunk_size: int = 1024 * 1024,
        rel_paths: list[str] | None = None,
    ) -> StagedBatch:
        """Stream uploaded files directly to disk while enforcing size, count, and disk quotas."""
        if not uploads:
            raise ValueError("No files supplied to stage")

        batch = self.prepare_batch_for_staging(batch_id)
        try:
            with self._lock:
                current_count = len(batch.files)
            if current_count + len(uploads) > self.settings.max_files_per_batch:
                raise UploadLimitError(
                    f"Batch exceeds the maximum of {self.settings.max_files_per_batch} files per batch."
                )

            workspace_used = self.disk_usage_bytes()
            new_records: list[StagedFileRecord] = []
            written_paths: list[Path] = []
            try:
                for idx, up in enumerate(uploads):
                    raw_name = up.filename or "file"
                    raw_rel = rel_paths[idx] if rel_paths and idx < len(rel_paths) else None
                    clean_rel = self.sanitize_relative_path(raw_rel)
                    candidate = self._unique_candidate_name(batch, new_records, raw_name)
                    fid = uuid.uuid4().hex[:10]
                    disk_path = batch.root_dir / f"{fid}_{candidate}"
                    written_paths.append(disk_path)
                    file_bytes = 0
                    with open(disk_path, "wb") as out_fh:
                        while True:
                            chunk = await up.read(chunk_size)
                            if not chunk:
                                break
                            file_bytes += len(chunk)
                            if file_bytes > self.settings.max_upload_file_bytes:
                                raise UploadLimitError(
                                    f"File '{candidate}' exceeds the {self.settings.max_upload_file_bytes // (1024 * 1024)} MB per-file limit."
                                )
                            workspace_used += len(chunk)
                            if workspace_used > self.settings.max_total_workspace_bytes:
                                out_fh.flush()
                                self.purge_expired(
                                    ttl_seconds=60,
                                    active_batch_ids={batch.batch_id},
                                )
                                workspace_used = self.disk_usage_bytes() + len(chunk)
                            if workspace_used > self.settings.max_total_workspace_bytes:
                                raise UploadLimitError(
                                    "Local temporary workspace quota exceeded. Clear completed files or Temp Storage."
                                )
                            out_fh.write(chunk)
                    info = self._inspect_staged_file(fid, candidate, disk_path)
                    if clean_rel:
                        info = info.model_copy(update={"relative_path": clean_rel})
                    new_records.append(StagedFileRecord(info=info, path=disk_path))
            except Exception:
                for p in written_paths:
                    p.unlink(missing_ok=True)
                raise

            with self._lock:
                batch.files.extend(new_records)
                batch.created_at = time.time()
                return batch
        finally:
            self.finish_staging_batch(batch.batch_id)

    def stage_files(
        self,
        files: list[tuple[str, bytes]],
        batch_id: str | None = None,
    ) -> StagedBatch:
        """Write uploaded byte payloads safely into a staging directory and inspect metadata."""
        if not files:
            raise ValueError("No files supplied to stage")

        batch = self.prepare_batch_for_staging(batch_id)
        try:
            with self._lock:
                current_count = len(batch.files)
            if current_count + len(files) > self.settings.max_files_per_batch:
                raise UploadLimitError(
                    f"Batch exceeds the maximum of {self.settings.max_files_per_batch} files per batch."
                )

            workspace_used = self.disk_usage_bytes()
            new_records: list[StagedFileRecord] = []
            for raw_name, content in files:
                if len(content) > self.settings.max_upload_file_bytes:
                    raise UploadLimitError(
                        f"File '{self.sanitize_filename(raw_name)}' exceeds max configured file limit."
                    )
                workspace_used += len(content)
                if workspace_used > self.settings.max_total_workspace_bytes:
                    raise UploadLimitError("Local temporary workspace quota exceeded.")
                candidate = self._unique_candidate_name(batch, new_records, raw_name)
                fid = uuid.uuid4().hex[:10]
                disk_path = batch.root_dir / f"{fid}_{candidate}"
                disk_path.write_bytes(content)
                info = self._inspect_staged_file(fid, candidate, disk_path)
                new_records.append(StagedFileRecord(info=info, path=disk_path))

            with self._lock:
                batch.files.extend(new_records)
                batch.created_at = time.time()
                return batch
        finally:
            self.finish_staging_batch(batch.batch_id)

    def stage_existing_file(
        self,
        src_path: Path,
        filename: str,
        batch_id: str | None = None,
    ) -> StagedBatch:
        """Copy an existing server-side output file into staging without re-upload."""
        if not src_path.exists():
            raise FileNotFoundError("Output file is no longer available.")
        return self.stage_files([(filename, src_path.read_bytes())], batch_id=batch_id)

    def get_batch(self, batch_id: str) -> StagedBatch:
        clean_id = self.validate_id(batch_id, "batch_id")
        with self._lock:
            batch = self._batches.get(clean_id)
            if batch is None or not batch.root_dir.exists():
                raise KeyError(f"Unknown or expired staging batch: {clean_id}")
            return batch

    def resolve_batch_files(self, batch_id: str, file_ids: list[str] | None = None) -> list[StagedFileRecord]:
        clean_id = self.validate_id(batch_id, "batch_id")
        with self._lock:
            batch = self._batches.get(clean_id)
            if batch is None or not batch.root_dir.exists():
                raise KeyError(f"Unknown or expired staging batch: {clean_id}")
            if not file_ids:
                return list(batch.files)
            by_id = {r.info.file_id: r for r in batch.files}
            selected: list[StagedFileRecord] = []
            for fid in file_ids:
                if fid not in by_id:
                    raise KeyError(f"File '{fid}' not found in batch '{clean_id}'")
                selected.append(by_id[fid])
            return selected

    def delete_staged_file(self, batch_id: str, file_id: str) -> bool:
        clean_bid = self.validate_id(batch_id, "batch_id")
        clean_fid = self.validate_id(file_id, "file_id")
        with self._lock:
            batch = self._batches.get(clean_bid)
            if batch is None:
                raise KeyError(f"Unknown or expired staging batch: {clean_bid}")
            target = next((r for r in batch.files if r.info.file_id == clean_fid), None)
            if target is None:
                raise KeyError(f"File '{clean_fid}' not found in batch '{clean_bid}'")
            batch.files = [r for r in batch.files if r.info.file_id != clean_fid]
            disk_path = target.path
        disk_path.unlink(missing_ok=True)
        return True

    def delete_batch(self, batch_id: str) -> bool:
        clean_id = self.validate_id(batch_id, "batch_id")
        with self._lock:
            batch = self._batches.pop(clean_id, None)
        sdir = batch.root_dir if batch else self.batch_dir(clean_id)
        if sdir.exists():
            shutil.rmtree(sdir, ignore_errors=True)
            return True
        return False

    def purge_expired(
        self,
        ttl_seconds: int,
        active_job_ids: set[str] | None = None,
        active_batch_ids: set[str] | None = None,
    ) -> int:
        """Remove expired staging and job directories while never touching active runs."""
        now = time.time()
        active_jobs = active_job_ids or set()
        with self._lock:
            active_batches = set(active_batch_ids or set()) | set(self._active_staging_batches)
        removed = 0

        if not self.root.exists():
            return 0

        for entry in list(self.root.iterdir()):
            if not entry.is_dir():
                continue
            name = entry.name
            if name.startswith("stage_"):
                bid = name[len("stage_") :]
                if bid in active_batches:
                    continue
                age = now - entry.stat().st_mtime
                if age >= ttl_seconds:
                    shutil.rmtree(entry, ignore_errors=True)
                    with self._lock:
                        self._batches.pop(bid, None)
                    removed += 1
            elif name.startswith("job_"):
                jid = name[len("job_") :]
                if jid in active_jobs:
                    continue
                age = now - entry.stat().st_mtime
                if age >= ttl_seconds:
                    shutil.rmtree(entry, ignore_errors=True)
                    removed += 1
        return removed

    def clear_all_idle(
        self,
        active_job_ids: set[str] | None = None,
        active_batch_ids: set[str] | None = None,
    ) -> int:
        """Immediately wipe all non-active temporary staging and job folders."""
        return self.purge_expired(
            ttl_seconds=0,
            active_job_ids=active_job_ids,
            active_batch_ids=active_batch_ids,
        )

    def disk_usage_bytes(self) -> int:
        if not self.root.exists():
            return 0
        total = 0
        for item in self.root.rglob("*"):
            if item.is_file():
                try:
                    total += item.stat().st_size
                except OSError:
                    pass
        return total
