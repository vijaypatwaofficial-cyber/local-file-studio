"""Pydantic request and response schemas for Local File Studio."""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel as _PydanticBaseModel, Field


class BaseModel(_PydanticBaseModel):  # type: ignore[no-redef]
    """Compatibility wrapper supporting both Pydantic v2 (desktop) and v1 (Android APK)."""

    if not hasattr(_PydanticBaseModel, "model_copy"):
        def model_copy(self, *, update: dict[str, Any] | None = None, deep: bool = False):  # type: ignore[override]
            return self.copy(update=update, deep=deep)

    if not hasattr(_PydanticBaseModel, "model_dump"):
        def model_dump(self, **kwargs: Any) -> dict[str, Any]:  # type: ignore[override]
            return self.dict(**kwargs)


class FeasibilityStatus(str, Enum):
    """Pre-compression target feasibility classification."""

    ALREADY_UNDER_TARGET = "already_under_target"
    ACHIEVABLE = "achievable"
    TIGHT_QUALITY_TRADEOFF = "tight_quality_tradeoff"
    BELOW_FLOOR = "below_floor"


class CompressionPreset(str, Enum):
    """Named compression intensity presets."""

    LIGHT = "light"
    MEDIUM = "medium"
    HIGH = "high"


class TargetScope(str, Enum):
    """Whether target MB applies to each output individually or combined batch."""

    EACH_FILE = "each_file"
    TOTAL_BATCH = "total_batch"


class JobMode(str, Enum):
    """Supported operation tabs."""

    CONVERT = "convert"
    COMPRESS = "compress"
    ZIP = "zip"
    UNZIP = "unzip"
    MERGE_PDF = "merge_pdf"
    SPLIT_PDF = "split_pdf"
    LOCK = "lock"
    UNLOCK = "unlock"


class ZipEntrySummary(BaseModel):
    """Metadata summary for an entry inside a staged ZIP archive."""

    name: str
    compressed_size: int
    uncompressed_size: int
    is_dir: bool = False


class StageFileInfo(BaseModel):
    """Metadata returned when a file is staged locally."""

    file_id: str
    filename: str
    relative_path: str | None = None
    extension: str
    size_bytes: int
    kind: str
    page_count: int | None = None
    width: int | None = None
    height: int | None = None
    zip_entries: list[ZipEntrySummary] = Field(default_factory=list)
    supported_targets: list[str] = Field(default_factory=list)
    is_encrypted: bool = False
    metadata_note: str | None = None


class StageResponse(BaseModel):
    """Response from staging local files."""

    batch_id: str
    files: list[StageFileInfo]
    total_bytes: int


class StageFromOutputRequest(BaseModel):
    """Promote a completed job output into staging without re-uploading."""

    job_id: str
    file_id: str
    batch_id: str | None = None


class EstimateRequest(BaseModel):
    """Request pre-compression size estimation for a staged batch."""

    batch_id: str
    file_ids: list[str] | None = None
    preset: CompressionPreset | None = None
    target_bytes: int | None = Field(default=None, gt=0)
    scope: TargetScope = TargetScope.EACH_FILE
    preserve_crisp_text: bool = True
    convert_to_pdf: bool = False
    combined_pdf: bool = False
    allow_image_format_fallback: bool = False


class EstimateItemResult(BaseModel):
    """Estimated compression range and feasibility for one file."""

    file_id: str
    filename: str
    original_bytes: int
    allocated_target_bytes: int | None = None
    estimated_min_bytes: int
    estimated_recommended_bytes: int
    feasibility: FeasibilityStatus
    strategy_hint: str


class EstimateResponse(BaseModel):
    """Batch estimation summary including combined totals."""

    batch_id: str
    scope: TargetScope
    items: list[EstimateItemResult]
    total_original_bytes: int
    total_estimated_min_bytes: int
    total_estimated_recommended_bytes: int
    overall_feasibility: FeasibilityStatus
    summary_hint: str


class PdfPageSpec(BaseModel):
    """One page entry for visual PDF reorder/rotate/delete operations."""

    file_id: str
    page_index: int = Field(ge=0)
    rotation: int = Field(default=0)


class JobCreateRequest(BaseModel):
    """Start a batch conversion, compression, archive, or PDF job."""

    batch_id: str
    mode: JobMode
    file_ids: list[str] | None = None
    target_format: str | None = None
    page_size: str = "fit"
    combine_images_to_pdf: bool = False
    convert_quality: int | None = Field(default=None, ge=20, le=100)
    pdf_dpi: int = Field(default=150, ge=72, le=300)
    preset: CompressionPreset | None = None
    target_bytes: int | None = Field(default=None, gt=0)
    scope: TargetScope = TargetScope.EACH_FILE
    preserve_crisp_text: bool = True
    strip_metadata: bool = True
    allow_image_format_fallback: bool = False
    zip_compression: str = "deflate"
    archive_name: str = "bundle.zip"
    compress_before_zip: str | None = None
    split_mode: str = "burst"
    split_ranges: str | None = None
    page_plan: list[PdfPageSpec] | None = None
    password: str | None = None
    lock_method: str = "auto"
    pdf_allow_print: bool = True
    pdf_allow_copy: bool = True
    pdf_allow_modify: bool = False


class JobItemResult(BaseModel):
    """Per-item status and output metrics for a batch job."""

    item_id: str
    source_file_id: str
    source_filename: str
    status: str  # queued | running | completed | failed
    progress: int = 0
    original_bytes: int
    output_bytes: int | None = None
    saved_percent: float | None = None
    output_file_id: str | None = None
    output_filename: str | None = None
    warnings: list[str] = Field(default_factory=list)
    error: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class JobStatusResponse(BaseModel):
    """Live status payload for an executing or completed batch job."""

    job_id: str
    batch_id: str | None = None
    mode: JobMode
    status: str  # queued | running | completed | partial | failed
    progress: int
    total_original_bytes: int
    total_output_bytes: int
    saved_percent: float
    items: list[JobItemResult]
    download_all_ready: bool = False
    created_at: float
    error: str | None = None


class HealthResponse(BaseModel):
    """Local engine capability and offline readiness check."""

    status: str
    local_only: bool
    bind_host: str
    raster_backend: str
    disk_usage_bytes: int
    supported_conversions: dict[str, list[str]]


class CleanupResponse(BaseModel):
    """Response after manual temporary workspace cleanup."""

    removed_entries: int
    disk_usage_bytes: int


class HistoryItem(BaseModel):
    """Persisted completed output item retained across app restarts."""

    history_id: str
    filename: str
    stored_filename: str
    source_filename: str
    mode: str
    original_bytes: int
    output_bytes: int
    saved_percent: float | None = None
    warnings: list[str] = Field(default_factory=list)
    details: dict[str, Any] = Field(default_factory=dict)
    created_at: float


class HistoryListResponse(BaseModel):
    """List of persisted output history items."""

    items: list[HistoryItem]
