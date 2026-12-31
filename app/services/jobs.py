"""Asynchronous batch job runner handling conversions, compression, archives, PDF tools, and chaining."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import os
from pathlib import Path
import shutil
import threading
import time
import uuid

from app.config import Settings
from app.engines.archives import create_zip, safe_extract_zip
from app.engines.estimator import allocate_batch_budgets
from app.engines.images import IMAGE_EXTENSIONS, compress_image, convert_image, images_to_pdf
from app.engines.office_docs import compress_ooxml_media, convert_document
from app.engines.pdf_engine import (
    build_pdf_from_page_plan,
    compress_pdf,
    inspect_pdf,
    merge_pdfs,
    pdf_to_docx,
    pdf_to_txt,
    split_pdf,
)
from app.engines.pdf_raster import pdf_to_images
from app.engines.video import VIDEO_EXTENSIONS, compress_video
from app.engines.security import (
    is_vault_file,
    lock_office_file,
    lock_pdf,
    lock_vault_file,
    unlock_office_file,
    unlock_pdf,
    unlock_vault_file,
)
from app.models import CompressionPreset, JobCreateRequest, JobItemResult, JobMode, JobStatusResponse, TargetScope
from app.services.history import HistoryManager
from app.services.storage import StagedBatch, StagedFileRecord, StorageManager


@dataclass
class _TrackedJob:
    job_id: str
    batch_id: str
    mode: JobMode
    status: str
    created_at: float
    out_dir: Path
    items: list[JobItemResult] = field(default_factory=list)
    output_paths: dict[str, tuple[Path, str]] = field(default_factory=dict)
    bundle_zip: Path | None = None
    error: str | None = None


class JobManager:
    """Executes staged file jobs in a bounded thread pool with live progress tracking."""

    def __init__(self, settings: Settings, storage: StorageManager, history: HistoryManager | None = None) -> None:
        self.settings = settings
        self.storage = storage
        self.history = history
        self._lock = threading.Lock()
        self._bundle_lock = threading.Lock()
        self._jobs: dict[str, _TrackedJob] = {}
        self._executor = ThreadPoolExecutor(max_workers=settings.max_workers, thread_name_prefix="lfs-worker")

    def active_job_ids(self) -> set[str]:
        with self._lock:
            return {jid for jid, job in self._jobs.items() if job.status in {"queued", "running"}}

    def active_batch_ids(self) -> set[str]:
        with self._lock:
            return {job.batch_id for job in self._jobs.values() if job.status in {"queued", "running"}}

    def _to_status_response(self, job: _TrackedJob) -> JobStatusResponse:
        total_orig = sum(it.original_bytes for it in job.items)
        completed_outputs = [it.output_bytes for it in job.items if it.status == "completed" and it.output_bytes is not None]
        total_out = sum(completed_outputs)
        saved_pct = round(((total_orig - total_out) / total_orig) * 100.0, 1) if total_orig > 0 and completed_outputs else 0.0
        progress = int(round(sum(it.progress for it in job.items) / max(1, len(job.items))))
        ready_count = sum(1 for it in job.items if it.status == "completed" and it.output_file_id)
        return JobStatusResponse(
            job_id=job.job_id,
            batch_id=job.batch_id,
            mode=job.mode,
            status=job.status,
            progress=progress,
            total_original_bytes=total_orig,
            total_output_bytes=total_out,
            saved_percent=saved_pct,
            items=list(job.items),
            download_all_ready=ready_count >= 1,
            created_at=job.created_at,
            error=job.error,
        )

    def _register_output(self, job: _TrackedJob, path: Path, filename: str) -> str:
        fid = uuid.uuid4().hex[:10]
        with self._lock:
            job.output_paths[fid] = (path, filename)
        return fid

    @staticmethod
    def _calc_saved(orig: int, out: int) -> float:
        if orig <= 0:
            return 0.0
        return round(((orig - out) / orig) * 100.0, 1)

    def _maybe_compress_generated_pdf(
        self,
        pdf_path: Path,
        out_dir: Path,
        req: JobCreateRequest,
    ) -> tuple[Path, list[str], dict]:
        if req.target_bytes is None and req.preset is None:
            return pdf_path, [], {}
        compressed_path = out_dir / f"{pdf_path.stem}_compressed.pdf"
        res = compress_pdf(
            pdf_path,
            compressed_path,
            preset=req.preset.value if req.preset else None,
            target_bytes=req.target_bytes,
            preserve_crisp_text=req.preserve_crisp_text,
            min_dpi=self.settings.min_dpi,
            min_quality=self.settings.min_quality,
            strip_metadata=req.strip_metadata,
        )
        warns = [res.warning] if res.warning else []
        details = {
            "tier_used": res.tier_used,
            "reached_target": res.reached_target,
            "preserve_crisp_text": req.preserve_crisp_text,
            "target_bytes_requested": req.target_bytes,
            "best_achievable_bytes": res.output_bytes,
            "can_rasterize_aggressively": bool(
                not res.reached_target and req.preserve_crisp_text and req.target_bytes is not None
            ),
        }
        return res.output_path, warns, details

    def _process_single_convert(
        self,
        rec: StagedFileRecord,
        work_dir: Path,
        req: JobCreateRequest,
    ) -> tuple[Path, str, list[str], dict]:
        if not req.target_format:
            raise ValueError("target_format is required for convert mode")
        tgt = req.target_format.strip().lower().lstrip(".")
        src = rec.path
        stem = Path(rec.info.filename).stem
        ext = rec.info.extension.lower()
        warnings: list[str] = []
        details: dict = {}

        if f".{ext}" in IMAGE_EXTENSIONS:
            if tgt == "pdf":
                raw_pdf = work_dir / f"{stem}.pdf"
                images_to_pdf([src], raw_pdf, page_size=req.page_size)
                final_pdf, c_warns, c_det = self._maybe_compress_generated_pdf(raw_pdf, work_dir, req)
                warnings.extend(c_warns)
                details.update(c_det)
                return final_pdf, f"{stem}.pdf", warnings, details
            out_img = work_dir / f"{stem}.{tgt}"
            convert_image(src, out_img, tgt, quality=req.convert_quality, strip_metadata=req.strip_metadata)
            return out_img, f"{stem}.{tgt}", warnings, details

        if ext == "pdf":
            if tgt in {"png", "jpg", "jpeg", "webp"}:
                img_dir = work_dir / f"pages_{rec.info.file_id}"
                imgs = pdf_to_images(src, img_dir, fmt=tgt, dpi=req.pdf_dpi, max_pages=self.settings.max_pdf_pages)
                if len(imgs) == 1:
                    out_name = f"{stem}.{ 'jpg' if tgt == 'jpeg' else tgt }"
                    return imgs[0], out_name, warnings, details
                zip_path = work_dir / f"{stem}_pages.zip"
                create_zip([(p, p.name) for p in imgs], zip_path)
                return zip_path, f"{stem}_pages.zip", warnings, {"page_images": len(imgs)}
            if tgt == "txt":
                out_txt = work_dir / f"{stem}.txt"
                pdf_to_txt(src, out_txt)
                return out_txt, f"{stem}.txt", warnings, details
            if tgt == "docx":
                out_docx = work_dir / f"{stem}.docx"
                pdf_to_docx(src, out_docx)
                return out_docx, f"{stem}.docx", warnings, details
            raise ValueError(f"Unsupported PDF conversion target: {tgt}")

        doc_dir = work_dir / f"doc_{rec.info.file_id}"
        out_files, doc_warns = convert_document(src, doc_dir, tgt)
        warnings.extend(doc_warns)
        if tgt == "pdf":
            final_pdf, c_warns, c_det = self._maybe_compress_generated_pdf(out_files[0], work_dir, req)
            warnings.extend(c_warns)
            details.update(c_det)
            return final_pdf, f"{stem}.pdf", warnings, details
        if len(out_files) == 1:
            return out_files[0], f"{stem}.{tgt}", warnings, details
        zip_path = work_dir / f"{stem}_{tgt}.zip"
        create_zip([(p, p.name) for p in out_files], zip_path)
        return zip_path, f"{stem}_{tgt}.zip", warnings, {"parts": len(out_files)}

    def _process_single_compress(
        self,
        rec: StagedFileRecord,
        work_dir: Path,
        req: JobCreateRequest,
        item_target_bytes: int | None,
    ) -> tuple[Path, str, list[str], dict]:
        src = rec.path
        orig_name = rec.info.filename
        stem = Path(orig_name).stem
        ext = rec.info.extension.lower()
        preset_val = req.preset.value if req.preset else None

        if f".{ext}" in IMAGE_EXTENSIONS:
            dst = work_dir / f"{stem}_compressed.{ext}"
            res = compress_image(
                src,
                dst,
                preset=preset_val,
                target_bytes=item_target_bytes,
                allow_image_format_fallback=req.allow_image_format_fallback,
                min_quality=self.settings.min_quality,
                strip_metadata=req.strip_metadata,
            )
            out_ext = res.converted_format or ext
            warns = [res.warning] if res.warning else []
            return (
                res.output_path,
                f"{stem}.{out_ext}",
                warns,
                {
                    "already_under_target": res.already_under_target,
                    "reached_target": res.reached_target,
                    "applied_quality": res.applied_quality,
                    "applied_scale": res.applied_scale,
                },
            )

        if ext == "pdf":
            dst = work_dir / f"{stem}_compressed.pdf"
            res = compress_pdf(
                src,
                dst,
                preset=preset_val,
                target_bytes=item_target_bytes,
                preserve_crisp_text=req.preserve_crisp_text,
                min_dpi=self.settings.min_dpi,
                min_quality=self.settings.min_quality,
                strip_metadata=req.strip_metadata,
            )
            warns = [res.warning] if res.warning else []
            return (
                res.output_path,
                orig_name,
                warns,
                {
                    "already_under_target": res.already_under_target,
                    "reached_target": res.reached_target,
                    "tier_used": res.tier_used,
                    "preserve_crisp_text": req.preserve_crisp_text,
                    "target_bytes_requested": item_target_bytes,
                    "best_achievable_bytes": res.output_bytes,
                    "can_rasterize_aggressively": bool(
                        not res.reached_target and req.preserve_crisp_text and item_target_bytes is not None
                    ),
                },
            )

        if ext in {"pptx", "docx"}:
            dst = work_dir / f"{stem}_compressed.{ext}"
            res = compress_ooxml_media(
                src,
                dst,
                preset=preset_val,
                target_bytes=item_target_bytes,
                min_quality=self.settings.min_quality,
            )
            warns = [res.warning] if res.warning else []
            return (
                res.output_path,
                orig_name,
                warns,
                {
                    "already_under_target": res.already_under_target,
                    "reached_target": res.reached_target,
                },
            )

        # General / text / archive fallback
        if item_target_bytes is not None and (rec.info.size_bytes <= item_target_bytes or rec.info.size_bytes <= 8192):
            dst = work_dir / orig_name
            shutil.copy2(src, dst)
            return dst, orig_name, [], {"already_under_target": rec.info.size_bytes <= item_target_bytes, "reached_target": rec.info.size_bytes <= item_target_bytes}

        if f".{ext}" in VIDEO_EXTENSIONS:
            dst = work_dir / f"{stem}_compressed.{ext}"
            res = compress_video(
                src,
                dst,
                preset=preset_val,
                target_bytes=item_target_bytes,
                strip_metadata=req.strip_metadata,
            )
            warns = [res.warning] if res.warning else []
            return (
                res.output_path,
                orig_name,
                warns,
                {
                    "already_under_target": res.already_under_target,
                    "reached_target": res.reached_target,
                },
            )

        # Keep real original format instead of wrapping unsupported single files into .zip
        dst = work_dir / orig_name
        shutil.copy2(src, dst)
        return (
            dst,
            orig_name,
            [f"Kept original .{ext.upper() or 'FILE'} format (use Zip / Unzip tab to archive)."],
            {"reached_target": item_target_bytes is None or rec.info.size_bytes <= item_target_bytes},
        )

    def _process_single_lock(
        self,
        rec: StagedFileRecord,
        work_dir: Path,
        req: JobCreateRequest,
    ) -> tuple[Path, str, list[str], dict]:
        if not req.password:
            raise ValueError("Password is required to lock files.")
        src = rec.path
        orig_name = rec.info.filename
        stem = Path(orig_name).stem
        ext = rec.info.extension.lower()
        method = (req.lock_method or "auto").strip().lower()

        if method == "vault":
            out_name = f"{orig_name}.lfsenc"
            dst = lock_vault_file(src, work_dir / out_name, req.password, orig_filename=orig_name)
            return dst, out_name, [], {"encryption": "AES-256-GCM + Scrypt"}

        if method != "auto":
            raise ValueError(f"Unsupported lock method: {req.lock_method}")

        if ext == "pdf":
            out_name = f"{stem}_locked.pdf"
            dst = lock_pdf(
                src,
                work_dir / out_name,
                user_password=req.password,
                allow_print=req.pdf_allow_print,
                allow_copy=req.pdf_allow_copy,
                allow_modify=req.pdf_allow_modify,
            )
            return dst, out_name, [], {"encryption": "PDF AES-256"}

        if ext in {"docx", "pptx", "xlsx"}:
            out_name = f"{stem}_locked.{ext}"
            dst = lock_office_file(src, work_dir / out_name, req.password)
            return dst, out_name, [], {"encryption": "Office Agile AES"}

        out_name = f"{orig_name}.lfsenc"
        dst = lock_vault_file(src, work_dir / out_name, req.password, orig_filename=orig_name)
        return dst, out_name, [], {"encryption": "AES-256-GCM + Scrypt"}

    def _process_single_unlock(
        self,
        rec: StagedFileRecord,
        work_dir: Path,
        req: JobCreateRequest,
    ) -> tuple[Path, str, list[str], dict]:
        if not req.password:
            raise ValueError("Password is required to unlock files.")
        src = rec.path
        orig_name = rec.info.filename
        stem = Path(orig_name).stem
        ext = rec.info.extension.lower()

        if ext == "lfsenc" or is_vault_file(src):
            out_path = unlock_vault_file(src, work_dir, req.password)
            return out_path, out_path.name, [], {"decrypted_from": "lfsenc"}

        if ext == "pdf":
            base_stem = stem[:-7] if stem.endswith("_locked") and len(stem) > 7 else f"{stem}_unlocked"
            out_name = f"{base_stem}.pdf"
            out_path = unlock_pdf(src, work_dir / out_name, req.password)
            return out_path, out_name, [], {"decrypted_from": "pdf"}

        if ext in {"docx", "pptx", "xlsx"}:
            base_stem = stem[:-7] if stem.endswith("_locked") and len(stem) > 7 else f"{stem}_unlocked"
            out_name = f"{base_stem}.{ext}"
            out_path = unlock_office_file(src, work_dir / out_name, req.password)
            return out_path, out_name, [], {"decrypted_from": ext}

        raise ValueError(f"'{orig_name}' is not a supported password-locked file (.pdf, .docx, .pptx, .xlsx, .lfsenc).")

    def _record_job_history(self, job: _TrackedJob) -> None:
        if self.history is None:
            return
        with self._lock:
            items = list(job.items)
            paths = dict(job.output_paths)
            mode_val = job.mode.value
        for it in items:
            if it.status != "completed" or not it.output_file_id or it.output_file_id not in paths:
                continue
            out_path, out_name = paths[it.output_file_id]
            try:
                self.history.record_item(
                    src_path=out_path,
                    filename=out_name,
                    source_filename=it.source_filename,
                    mode=mode_val,
                    original_bytes=it.original_bytes,
                    output_bytes=it.output_bytes or out_path.stat().st_size,
                    saved_percent=it.saved_percent,
                    warnings=it.warnings,
                    details=it.details,
                )
            except Exception:
                continue

    def _run_job(self, job_id: str, records: list[StagedFileRecord], req: JobCreateRequest) -> None:
        with self._lock:
            job = self._jobs[job_id]
            job.status = "running"

        try:
            self._execute_job_body(job, records, req)
        except Exception as exc:
            with self._lock:
                job.status = "failed"
                job.error = str(exc)
        finally:
            self._record_job_history(job)

    def _execute_job_body(self, job: _TrackedJob, records: list[StagedFileRecord], req: JobCreateRequest) -> None:
            # Combined multi-file pipelines
            if req.mode == JobMode.CONVERT and req.combine_images_to_pdf and (req.target_format or "").lower() == "pdf":
                with self._lock:
                    job.items[0].status = "running"
                    job.items[0].progress = 20
                try:
                    raw_pdf = job.out_dir / "combined_images.pdf"
                    images_to_pdf([r.path for r in records], raw_pdf, page_size=req.page_size)
                    final_pdf, warns, details = self._maybe_compress_generated_pdf(raw_pdf, job.out_dir, req)
                    fid = self._register_output(job, final_pdf, "combined_images.pdf")
                    out_size = final_pdf.stat().st_size
                    orig_sum = sum(r.info.size_bytes for r in records)
                    with self._lock:
                        it = job.items[0]
                        it.status = "completed"
                        it.progress = 100
                        it.output_bytes = out_size
                        it.saved_percent = self._calc_saved(orig_sum, out_size)
                        it.output_file_id = fid
                        it.output_filename = "combined_images.pdf"
                        it.warnings = warns
                        it.details = details
                        job.status = "completed"
                except Exception as exc:
                    with self._lock:
                        job.items[0].status = "failed"
                        job.items[0].progress = 100
                        job.items[0].error = str(exc)
                        job.status = "failed"
                return

            if req.mode == JobMode.ZIP:
                with self._lock:
                    job.items[0].status = "running"
                    job.items[0].progress = 15
                try:
                    arc_name = self.storage.sanitize_filename(req.archive_name or "bundle.zip")
                    if not arc_name.lower().endswith(".zip"):
                        arc_name += ".zip"
                    dst_zip = job.out_dir / arc_name
                    pre_mode = (req.compress_before_zip or "").strip().lower()
                    zip_entries: list[tuple[Path, str]] = []
                    if pre_mode in {"high", "ultra"}:
                        pre_dir = job.out_dir / "_pre"
                        pre_dir.mkdir(parents=True, exist_ok=True)
                        total_recs = max(1, len(records))
                        for r_idx, r in enumerate(records):
                            item_pre_dir = pre_dir / r.info.file_id
                            item_pre_dir.mkdir(parents=True, exist_ok=True)
                            ext = r.info.extension.lower()
                            rel_parent = Path(r.info.relative_path).parent.as_posix() if r.info.relative_path else ""
                            if f".{ext}" in VIDEO_EXTENSIONS:
                                v_name = f"{Path(r.info.filename).stem}_c.{ext}"
                                v_dst = item_pre_dir / v_name
                                v_res = compress_video(
                                    r.path,
                                    v_dst,
                                    preset=pre_mode,
                                    target_bytes=max(32768, int(r.info.size_bytes * 0.12)) if pre_mode == "ultra" else None,
                                    strip_metadata=req.strip_metadata,
                                )
                                arc_entry = f"{rel_parent}/{r.info.filename}" if rel_parent and rel_parent != "." else r.info.filename
                                zip_entries.append((v_res.output_path, arc_entry))
                            else:
                                sub_req = req.model_copy(
                                    update={
                                        "preset": CompressionPreset.HIGH,
                                        "target_bytes": max(10240, int(r.info.size_bytes * 0.15)) if pre_mode == "ultra" else None,
                                        "preserve_crisp_text": pre_mode != "ultra",
                                    }
                                )
                                out_p, out_n, _, _ = self._process_single_compress(r, item_pre_dir, sub_req, sub_req.target_bytes)
                                arc_entry = f"{rel_parent}/{Path(out_n).name}" if rel_parent and rel_parent != "." else out_n
                                zip_entries.append((out_p, arc_entry))
                            with self._lock:
                                job.items[0].progress = 15 + int(round(((r_idx + 1) / total_recs) * 70))
                    else:
                        zip_entries = [(r.path, r.info.relative_path or r.info.filename) for r in records]
                    create_zip(zip_entries, dst_zip, compression=req.zip_compression)
                    fid = self._register_output(job, dst_zip, arc_name)
                    out_size = dst_zip.stat().st_size
                    orig_sum = sum(r.info.size_bytes for r in records)
                    with self._lock:
                        it = job.items[0]
                        it.status = "completed"
                        it.progress = 100
                        it.output_bytes = out_size
                        it.saved_percent = self._calc_saved(orig_sum, out_size)
                        it.output_file_id = fid
                        it.output_filename = arc_name
                        job.status = "completed"
                except Exception as exc:
                    with self._lock:
                        job.items[0].status = "failed"
                        job.items[0].progress = 100
                        job.items[0].error = str(exc)
                        job.status = "failed"
                return

            if req.mode == JobMode.MERGE_PDF:
                with self._lock:
                    job.items[0].status = "running"
                    job.items[0].progress = 25
                try:
                    raw_merged = job.out_dir / "merged.pdf"
                    if req.page_plan:
                        by_id = {r.info.file_id: r.path for r in records}
                        specs = []
                        for pspec in req.page_plan:
                            if pspec.file_id not in by_id:
                                raise ValueError(f"Unknown PDF file in page plan: {pspec.file_id}")
                            specs.append((by_id[pspec.file_id], pspec.page_index, pspec.rotation))
                        build_pdf_from_page_plan(specs, raw_merged, strip_metadata=req.strip_metadata)
                    else:
                        merge_pdfs([r.path for r in records], raw_merged)
                    final_pdf, warns, details = self._maybe_compress_generated_pdf(raw_merged, job.out_dir, req)
                    fid = self._register_output(job, final_pdf, "merged.pdf")
                    out_size = final_pdf.stat().st_size
                    orig_sum = sum(r.info.size_bytes for r in records)
                    with self._lock:
                        it = job.items[0]
                        it.status = "completed"
                        it.progress = 100
                        it.output_bytes = out_size
                        it.saved_percent = self._calc_saved(orig_sum, out_size)
                        it.output_file_id = fid
                        it.output_filename = "merged.pdf"
                        it.warnings = warns
                        it.details = details
                        job.status = "completed"
                except Exception as exc:
                    with self._lock:
                        job.items[0].status = "failed"
                        job.items[0].progress = 100
                        job.items[0].error = str(exc)
                        job.status = "failed"
                return

            if req.mode == JobMode.UNZIP:
                expanded_items: list[JobItemResult] = []
                any_failed = False
                any_ok = False
                for rec in records:
                    extract_dir = job.out_dir / f"unzip_{rec.info.file_id}"
                    try:
                        extracted = safe_extract_zip(
                            rec.path,
                            extract_dir,
                            max_total_bytes=self.settings.max_zip_uncompressed_bytes,
                            max_ratio=self.settings.max_zip_ratio,
                        )
                        for p in extracted:
                            rel_name = p.relative_to(extract_dir).as_posix()
                            fid = self._register_output(job, p, rel_name)
                            size = p.stat().st_size
                            expanded_items.append(
                                JobItemResult(
                                    item_id=uuid.uuid4().hex[:8],
                                    source_file_id=rec.info.file_id,
                                    source_filename=rec.info.filename,
                                    status="completed",
                                    progress=100,
                                    original_bytes=rec.info.size_bytes,
                                    output_bytes=size,
                                    saved_percent=0.0,
                                    output_file_id=fid,
                                    output_filename=rel_name,
                                )
                            )
                        any_ok = True
                    except Exception as exc:
                        any_failed = True
                        expanded_items.append(
                            JobItemResult(
                                item_id=uuid.uuid4().hex[:8],
                                source_file_id=rec.info.file_id,
                                source_filename=rec.info.filename,
                                status="failed",
                                progress=100,
                                original_bytes=rec.info.size_bytes,
                                error=str(exc),
                            )
                        )
                with self._lock:
                    job.items = expanded_items
                    job.status = "completed" if not any_failed else ("partial" if any_ok else "failed")
                return

            if req.mode == JobMode.SPLIT_PDF:
                split_items: list[JobItemResult] = []
                any_failed = False
                any_ok = False
                for rec in records:
                    split_dir = job.out_dir / f"split_{rec.info.file_id}"
                    try:
                        parts = split_pdf(rec.path, split_dir, mode=req.split_mode, ranges=req.split_ranges)
                        for p in parts:
                            fid = self._register_output(job, p, p.name)
                            size = p.stat().st_size
                            split_items.append(
                                JobItemResult(
                                    item_id=uuid.uuid4().hex[:8],
                                    source_file_id=rec.info.file_id,
                                    source_filename=rec.info.filename,
                                    status="completed",
                                    progress=100,
                                    original_bytes=rec.info.size_bytes,
                                    output_bytes=size,
                                    saved_percent=self._calc_saved(rec.info.size_bytes, size),
                                    output_file_id=fid,
                                    output_filename=p.name,
                                )
                            )
                        any_ok = True
                    except Exception as exc:
                        any_failed = True
                        split_items.append(
                            JobItemResult(
                                item_id=uuid.uuid4().hex[:8],
                                source_file_id=rec.info.file_id,
                                source_filename=rec.info.filename,
                                status="failed",
                                progress=100,
                                original_bytes=rec.info.size_bytes,
                                error=str(exc),
                            )
                        )
                with self._lock:
                    job.items = split_items
                    job.status = "completed" if not any_failed else ("partial" if any_ok else "failed")
                return

            # Per-file Convert or Compress
            def _run_one(idx: int, rec: StagedFileRecord, target_b: int | None) -> int | None:
                with self._lock:
                    job.items[idx].status = "running"
                    job.items[idx].progress = 20
                item_work_dir = job.out_dir / rec.info.file_id
                item_work_dir.mkdir(parents=True, exist_ok=True)
                try:
                    if req.mode == JobMode.CONVERT:
                        out_path, out_name, warns, details = self._process_single_convert(rec, item_work_dir, req)
                    elif req.mode == JobMode.LOCK:
                        out_path, out_name, warns, details = self._process_single_lock(rec, item_work_dir, req)
                    elif req.mode == JobMode.UNLOCK:
                        out_path, out_name, warns, details = self._process_single_unlock(rec, item_work_dir, req)
                    else:
                        out_path, out_name, warns, details = self._process_single_compress(
                            rec, item_work_dir, req, target_b
                        )
                    fid = self._register_output(job, out_path, out_name)
                    out_size = out_path.stat().st_size
                    with self._lock:
                        it = job.items[idx]
                        it.status = "completed"
                        it.progress = 100
                        it.output_bytes = out_size
                        it.saved_percent = self._calc_saved(rec.info.size_bytes, out_size)
                        it.output_file_id = fid
                        it.output_filename = out_name
                        it.warnings = warns
                        it.details = details
                    return out_size
                except Exception as exc:
                    with self._lock:
                        it = job.items[idx]
                        it.status = "failed"
                        it.progress = 100
                        it.error = str(exc)
                    return None

            if req.mode == JobMode.COMPRESS and req.scope == TargetScope.TOTAL_BATCH and req.target_bytes is not None:
                def _is_flexible(rec: StagedFileRecord) -> bool:
                    ext = rec.info.extension.lower()
                    if f".{ext}" in IMAGE_EXTENSIONS or f".{ext}" in VIDEO_EXTENSIONS or ext in {"pptx", "docx"}:
                        return True
                    if ext == "pdf":
                        if not req.preserve_crisp_text:
                            return True
                        try:
                            return inspect_pdf(rec.path)["embedded_image_count"] > 0
                        except Exception:
                            return False
                    return False

                indexed = list(enumerate(records))
                fixed_group = [(i, r) for i, r in indexed if not _is_flexible(r)]
                flex_group = [(i, r) for i, r in indexed if _is_flexible(r)]

                zip_overhead = (len(records) * 128 + 1024) if len(records) > 1 else 0
                remaining_budget = max(512, req.target_bytes - zip_overhead)

                for i, r in fixed_group:
                    out_sz = _run_one(i, r, min(r.info.size_bytes, remaining_budget))
                    if out_sz is not None:
                        remaining_budget = max(512, remaining_budget - out_sz)

                for pos, (i, r) in enumerate(flex_group):
                    rem_records = [rec for _, rec in flex_group[pos:]]
                    alloc = allocate_batch_budgets(
                        [rec.path for rec in rem_records],
                        total_target_bytes=remaining_budget,
                        preset=req.preset.value if req.preset else None,
                        preserve_crisp_text=req.preserve_crisp_text,
                        allow_image_format_fallback=req.allow_image_format_fallback,
                        combined_pdf=True,
                    )
                    target_for_item = alloc.items[0].allocated_target_bytes if alloc.items else remaining_budget
                    out_sz = _run_one(i, r, target_for_item)
                    if out_sz is not None:
                        remaining_budget = max(512, remaining_budget - out_sz)
            else:
                for idx, rec in enumerate(records):
                    _run_one(idx, rec, req.target_bytes)

            with self._lock:
                ok_count = sum(1 for it in job.items if it.status == "completed")
                fail_count = sum(1 for it in job.items if it.status == "failed")
                if fail_count == 0:
                    job.status = "completed"
                elif ok_count > 0:
                    job.status = "partial"
                else:
                    job.status = "failed"

    def create_and_start_job(self, req: JobCreateRequest) -> JobStatusResponse:
        """Validate staged inputs and dispatch a background batch job."""
        clean_batch_id = self.storage.validate_id(req.batch_id, "batch_id")
        if req.mode in {JobMode.LOCK, JobMode.UNLOCK} and not req.password:
            raise ValueError("Password is required for lock and unlock operations.")
        records = self.storage.resolve_batch_files(clean_batch_id, req.file_ids)
        if not records:
            raise ValueError("No files selected for job")

        job_id = uuid.uuid4().hex[:12]
        out_dir = self.storage.job_dir(job_id)

        is_combined_single = req.mode in {JobMode.ZIP, JobMode.MERGE_PDF} or (
            req.mode == JobMode.CONVERT
            and req.combine_images_to_pdf
            and (req.target_format or "").lower() == "pdf"
        )
        if is_combined_single:
            combined_name = ", ".join(r.info.filename for r in records[:3])
            if len(records) > 3:
                combined_name += f" (+{len(records) - 3} more)"
            init_items = [
                JobItemResult(
                    item_id=uuid.uuid4().hex[:8],
                    source_file_id=records[0].info.file_id,
                    source_filename=combined_name,
                    status="queued",
                    progress=0,
                    original_bytes=sum(r.info.size_bytes for r in records),
                )
            ]
        else:
            init_items = [
                JobItemResult(
                    item_id=uuid.uuid4().hex[:8],
                    source_file_id=r.info.file_id,
                    source_filename=r.info.filename,
                    status="queued",
                    progress=0,
                    original_bytes=r.info.size_bytes,
                )
                for r in records
            ]

        job = _TrackedJob(
            job_id=job_id,
            batch_id=clean_batch_id,
            mode=req.mode,
            status="queued",
            created_at=time.time(),
            out_dir=out_dir,
            items=init_items,
        )
        with self._lock:
            self._jobs[job_id] = job
            out_dir.mkdir(parents=True, exist_ok=True)
            snapshot = self._to_status_response(job)

        self._executor.submit(self._run_job, job_id, records, req)
        return snapshot

    def get_job(self, job_id: str) -> JobStatusResponse:
        clean_id = self.storage.validate_id(job_id, "job_id")
        with self._lock:
            job = self._jobs.get(clean_id)
            if job is None:
                raise KeyError(f"Unknown or expired job: {clean_id}")
            return self._to_status_response(job)

    def get_output_file(self, job_id: str, file_id: str) -> tuple[Path, str]:
        clean_id = self.storage.validate_id(job_id, "job_id")
        with self._lock:
            job = self._jobs.get(clean_id)
            if job is None or file_id not in job.output_paths:
                raise KeyError(f"Output '{file_id}' not found in job '{clean_id}'")
            path, filename = job.output_paths[file_id]
        if not path.exists():
            raise FileNotFoundError(f"Output file no longer exists on disk: {filename}")
        return path, filename

    def build_batch_zip(self, job_id: str) -> Path:
        clean_id = self.storage.validate_id(job_id, "job_id")
        with self._bundle_lock:
            with self._lock:
                job = self._jobs.get(clean_id)
                if job is None:
                    raise KeyError(f"Unknown job: {clean_id}")
                if job.bundle_zip and job.bundle_zip.exists():
                    return job.bundle_zip
                entries = [
                    (job.output_paths[it.output_file_id][0], it.output_filename or Path(job.output_paths[it.output_file_id][0]).name)
                    for it in job.items
                    if it.status == "completed" and it.output_file_id and it.output_file_id in job.output_paths
                ]
            if not entries:
                raise ValueError("No completed output files available to bundle")
            bundle_path = job.out_dir / f"batch_{clean_id}.zip"
            tmp_bundle = job.out_dir / f"batch_{clean_id}.{uuid.uuid4().hex[:6]}.zip.tmp"
            create_zip(entries, tmp_bundle, compression="deflate")
            os.replace(tmp_bundle, bundle_path)
            with self._lock:
                job.bundle_zip = bundle_path
            return bundle_path

    def promote_output_to_stage(
        self,
        job_id: str,
        file_id: str,
        target_batch_id: str | None = None,
    ) -> StagedBatch:
        path, filename = self.get_output_file(job_id, file_id)
        safe_leaf = self.storage.sanitize_filename(filename.replace("/", "_"))
        return self.storage.stage_existing_file(path, safe_leaf, batch_id=target_batch_id)

    def delete_job(self, job_id: str) -> bool:
        clean_id = self.storage.validate_id(job_id, "job_id")
        with self._lock:
            job = self._jobs.pop(clean_id, None)
        jdir = job.out_dir if job else self.storage.job_dir(clean_id)
        if jdir.exists():
            shutil.rmtree(jdir, ignore_errors=True)
            return True
        return job is not None

    def evict_expired_jobs(self, ttl_seconds: int) -> int:
        """Purge expired workspace artifacts on disk and evict stale job metadata from memory."""
        removed = self.storage.purge_expired(
            ttl_seconds=ttl_seconds,
            active_job_ids=self.active_job_ids(),
            active_batch_ids=self.active_batch_ids(),
        )
        with self._lock:
            stale_ids = [
                jid
                for jid, job in self._jobs.items()
                if job.status not in {"queued", "running"} and not job.out_dir.exists()
            ]
            for jid in stale_ids:
                self._jobs.pop(jid, None)
        return removed

    def shutdown(self) -> None:
        self._executor.shutdown(wait=True)
