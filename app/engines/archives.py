"""ZIP inspection, creation, and Zip-Slip/zip-bomb hardened extraction."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath
import shutil
import stat
import zipfile


class ArchiveSecurityError(ValueError):
    """Raised when an archive violates path safety, symlink, or expansion limits."""


@dataclass(frozen=True)
class ZipEntryInfo:
    """Metadata summary for one member in a ZIP archive."""

    name: str
    compressed_size: int
    uncompressed_size: int
    is_dir: bool


def _sanitize_arcname(raw_name: str) -> str:
    """Validate and normalize an archive entry path against traversal attacks."""
    if "\x00" in raw_name:
        raise ArchiveSecurityError(f"Illegal null byte in archive entry: {raw_name!r}")
    normalized = raw_name.replace("\\", "/")
    if normalized.startswith("/") or (len(normalized) >= 2 and normalized[1] == ":" and normalized[0].isalpha()):
        raise ArchiveSecurityError(f"Absolute or drive-prefixed path blocked: {raw_name!r}")
    parts = [p for p in PurePosixPath(normalized).parts if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise ArchiveSecurityError(f"Path traversal blocked: {raw_name!r}")
    return "/".join(parts)


def _is_symlink_entry(info: zipfile.ZipInfo) -> bool:
    mode = (info.external_attr >> 16) & 0o170000
    return stat.S_ISLNK(mode)


def inspect_zip(zip_path: Path) -> list[ZipEntryInfo]:
    """List archive members and sizes without extracting."""
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            entries: list[ZipEntryInfo] = []
            for info in zf.infolist():
                entries.append(
                    ZipEntryInfo(
                        name=info.filename,
                        compressed_size=info.compress_size,
                        uncompressed_size=info.file_size,
                        is_dir=info.is_dir(),
                    )
                )
            return entries
    except (zipfile.BadZipFile, OSError) as exc:
        raise ValueError(f"Invalid or corrupted ZIP archive: {zip_path.name}") from exc


def create_zip(
    entries: list[tuple[Path, str]],
    dst_zip: Path,
    compression: str = "deflate",
) -> Path:
    """Create a ZIP archive from (source_path, archive_relative_name) pairs."""
    comp_key = compression.strip().lower()
    if comp_key == "deflate":
        comp_method = zipfile.ZIP_DEFLATED
        comp_kwargs = {"compresslevel": 6}
    elif comp_key == "lzma":
        comp_method = zipfile.ZIP_LZMA
        comp_kwargs = {}
    else:
        raise ValueError(f"Unsupported ZIP compression mode: {compression}")

    dst_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dst_zip, "w", compression=comp_method, **comp_kwargs) as zf:
        used_names: set[str] = set()
        for src, arcname in entries:
            clean = _sanitize_arcname(arcname)
            if not clean:
                clean = src.name
            candidate = clean
            stem_path = PurePosixPath(clean)
            counter = 1
            while candidate in used_names:
                candidate = str(stem_path.with_name(f"{stem_path.stem}_{counter}{stem_path.suffix}"))
                counter += 1
            used_names.add(candidate)
            zf.write(src, arcname=candidate)
    return dst_zip


def safe_extract_zip(
    zip_path: Path,
    dst_dir: Path,
    max_total_bytes: int = 500 * 1024 * 1024,
    max_ratio: int = 100,
) -> list[Path]:
    """Safely extract a ZIP archive enforcing path, symlink, size, and ratio limits."""
    try:
        zf = zipfile.ZipFile(zip_path, "r")
    except (zipfile.BadZipFile, OSError) as exc:
        raise ValueError(f"Invalid or corrupted ZIP archive: {zip_path.name}") from exc

    archive_bytes = max(1, zip_path.stat().st_size)
    extracted_paths: list[Path] = []
    created_root = not dst_dir.exists()

    with zf:
        infos = zf.infolist()
        declared_total = 0
        validated: list[tuple[zipfile.ZipInfo, str]] = []

        for info in infos:
            if _is_symlink_entry(info):
                raise ArchiveSecurityError(f"Symlink entry blocked: {info.filename!r}")
            clean_rel = _sanitize_arcname(info.filename)
            if not clean_rel:
                continue
            declared_total += info.file_size
            if declared_total > max_total_bytes:
                raise ArchiveSecurityError(
                    f"Archive uncompressed size exceeds limit ({declared_total} > {max_total_bytes} bytes)."
                )
            if info.file_size > 0:
                denom = info.compress_size if info.compress_size > 0 else archive_bytes
                if (info.file_size / denom) > max_ratio:
                    raise ArchiveSecurityError(
                        f"Archive compression ratio exceeds limit ({max_ratio}:1) for {info.filename!r}."
                    )
            validated.append((info, clean_rel))

        if (declared_total / archive_bytes) > max_ratio and declared_total > 0:
            raise ArchiveSecurityError(f"Total archive compression ratio exceeds {max_ratio}:1 limit.")

        dst_dir.mkdir(parents=True, exist_ok=True)
        resolved_root = dst_dir.resolve()
        streamed_total = 0
        chunk_size = 64 * 1024

        try:
            for info, clean_rel in validated:
                target = (resolved_root / clean_rel).resolve()
                if not target.is_relative_to(resolved_root):
                    raise ArchiveSecurityError(f"Path escapes extraction root: {info.filename!r}")
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src_stream, open(target, "wb") as out_stream:
                    while True:
                        chunk = src_stream.read(chunk_size)
                        if not chunk:
                            break
                        streamed_total += len(chunk)
                        if streamed_total > max_total_bytes:
                            raise ArchiveSecurityError(
                                f"Streamed extraction exceeded byte limit ({max_total_bytes} bytes)."
                            )
                        if streamed_total > 64 * 1024 and (streamed_total / archive_bytes) > max_ratio:
                            raise ArchiveSecurityError(
                                f"Streamed archive expansion exceeded ratio limit ({max_ratio}:1)."
                            )
                        out_stream.write(chunk)
                extracted_paths.append(target)
        except Exception:
            if created_root and dst_dir.exists():
                shutil.rmtree(dst_dir, ignore_errors=True)
            else:
                for p in extracted_paths:
                    if p.exists():
                        p.unlink(missing_ok=True)
            raise

    return extracted_paths
