"""Self-contained local video inspection and compression via installed ffmpeg/ffprobe."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import shutil
import subprocess
from typing import Any

VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"}

_CRF_PRESETS = {
    "light": (23, 1920),
    "medium": (28, 1280),
    "high": (34, 960),
    "ultra": (38, 480),
}


@dataclass(frozen=True)
class VideoCompressionResult:
    """Summary of a local video compression run."""

    output_path: Path
    original_bytes: int
    output_bytes: int
    reached_target: bool
    already_under_target: bool
    warning: str | None = None


def inspect_video(path: Path) -> dict[str, Any]:
    """Return duration, dimensions, and audio presence using ffprobe if available."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return {"duration_sec": None, "width": None, "height": None, "has_audio": True}
    cmd = [
        ffprobe,
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=15)
        if proc.returncode != 0 or not proc.stdout:
            return {"duration_sec": None, "width": None, "height": None, "has_audio": True}
        data = json.loads(proc.stdout)
        fmt = data.get("format") or {}
        streams = data.get("streams") or []
        v_stream = next((s for s in streams if s.get("codec_type") == "video"), {})
        has_audio = any(s.get("codec_type") == "audio" for s in streams)
        dur = float(fmt["duration"]) if fmt.get("duration") else None
        return {
            "duration_sec": dur,
            "width": int(v_stream["width"]) if v_stream.get("width") else None,
            "height": int(v_stream["height"]) if v_stream.get("height") else None,
            "has_audio": has_audio,
        }
    except Exception:
        return {"duration_sec": None, "width": None, "height": None, "has_audio": True}


def _run_ffmpeg_encode(
    ffmpeg: str,
    src: Path,
    dst: Path,
    ext: str,
    has_audio: bool,
    strip_metadata: bool,
    max_width: int | None = None,
    crf: int | None = None,
    video_kbps: int | None = None,
    audio_kbps: int = 64,
) -> None:
    cmd = [ffmpeg, "-y", "-i", str(src)]
    if strip_metadata:
        cmd.extend(["-map_metadata", "-1"])

    if max_width is not None:
        cmd.extend(["-vf", f"scale='min({max_width},iw)':-2"])

    if ext == ".webm":
        cmd.extend(["-c:v", "libvpx-vp9" if shutil.which(ffmpeg) else "libvpx"])
        if video_kbps is not None:
            cmd.extend(["-b:v", f"{video_kbps}k", "-maxrate", f"{int(video_kbps * 1.2)}k", "-bufsize", f"{video_kbps * 2}k"])
        else:
            cmd.extend(["-crf", str(crf or 32), "-b:v", "0"])
        cmd.extend(["-deadline", "realtime", "-cpu-used", "4"])
        if has_audio:
            cmd.extend(["-c:a", "libopus", "-b:a", f"{audio_kbps}k"])
        else:
            cmd.append("-an")
    else:
        cmd.extend(["-c:v", "libx264", "-preset", "fast", "-pix_fmt", "yuv420p"])
        if video_kbps is not None:
            cmd.extend(["-b:v", f"{video_kbps}k", "-maxrate", f"{int(video_kbps * 1.15)}k", "-bufsize", f"{video_kbps * 2}k"])
        else:
            cmd.extend(["-crf", str(crf or 28)])
        if ext in {".mp4", ".mov", ".m4v"}:
            cmd.extend(["-movflags", "+faststart"])
        if has_audio:
            cmd.extend(["-c:a", "aac", "-b:a", f"{audio_kbps}k"])
        else:
            cmd.append("-an")

    cmd.append(str(dst))
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=300)
    if proc.returncode != 0 or not dst.exists():
        raise RuntimeError(f"ffmpeg compression failed: {(proc.stderr or '').strip()[:240]}")


def compress_video(
    src: Path,
    dst: Path,
    preset: str | None = None,
    target_bytes: int | None = None,
    strip_metadata: bool = True,
) -> VideoCompressionResult:
    """Compress a video in its real container format using ffmpeg without zipping."""
    original_bytes = src.stat().st_size
    ext = src.suffix.lower()
    dst.parent.mkdir(parents=True, exist_ok=True)

    if target_bytes is not None and original_bytes <= target_bytes:
        shutil.copy2(src, dst)
        return VideoCompressionResult(
            output_path=dst,
            original_bytes=original_bytes,
            output_bytes=original_bytes,
            reached_target=True,
            already_under_target=True,
        )

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        shutil.copy2(src, dst)
        return VideoCompressionResult(
            output_path=dst,
            original_bytes=original_bytes,
            output_bytes=original_bytes,
            reached_target=False,
            already_under_target=False,
            warning="ffmpeg is not installed on this device; kept original video format.",
        )

    info = inspect_video(src)
    has_audio = bool(info.get("has_audio", True))

    if target_bytes is None:
        preset_key = (preset or "medium").lower()
        crf, max_w = _CRF_PRESETS.get(preset_key, (28, 1280))
        audio_rate = 96 if preset_key == "light" else (32 if preset_key == "ultra" else 64)
        _run_ffmpeg_encode(
            ffmpeg,
            src,
            dst,
            ext=ext,
            has_audio=has_audio,
            strip_metadata=strip_metadata,
            max_width=max_w,
            crf=crf,
            audio_kbps=audio_rate,
        )
        out_size = dst.stat().st_size
        if out_size >= original_bytes:
            shutil.copy2(src, dst)
            return VideoCompressionResult(
                output_path=dst,
                original_bytes=original_bytes,
                output_bytes=original_bytes,
                reached_target=True,
                already_under_target=False,
                warning="Video is already compact; kept original file.",
            )
        return VideoCompressionResult(
            output_path=dst,
            original_bytes=original_bytes,
            output_bytes=out_size,
            reached_target=True,
            already_under_target=False,
        )

    duration = max(0.5, float(info.get("duration_sec") or 10.0))
    for factor in (0.86, 0.68):
        total_kbps = max(110, int((target_bytes * 8 * factor) / duration / 1000))
        audio_kbps = (64 if total_kbps >= 260 else (48 if total_kbps >= 160 else 32)) if has_audio else 0
        video_kbps = max(80, total_kbps - audio_kbps)
        max_w = 1280 if total_kbps >= 1000 else (854 if total_kbps >= 450 else 640)
        _run_ffmpeg_encode(
            ffmpeg,
            src,
            dst,
            ext=ext,
            has_audio=has_audio,
            strip_metadata=strip_metadata,
            max_width=max_w,
            video_kbps=video_kbps,
            audio_kbps=max(32, audio_kbps),
        )
        out_size = dst.stat().st_size
        if out_size <= target_bytes:
            return VideoCompressionResult(
                output_path=dst,
                original_bytes=original_bytes,
                output_bytes=out_size,
                reached_target=True,
                already_under_target=False,
            )

    out_size = dst.stat().st_size
    if out_size >= original_bytes:
        shutil.copy2(src, dst)
        out_size = original_bytes
    return VideoCompressionResult(
        output_path=dst,
        original_bytes=original_bytes,
        output_bytes=out_size,
        reached_target=out_size <= target_bytes,
        already_under_target=False,
        warning="Reached readable video bitrate floor; kept real video format.",
    )
