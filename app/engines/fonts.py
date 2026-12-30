"""Offline Unicode font resolution with bundled DejaVu Sans and local OS fallbacks."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Iterable

from fontTools.ttLib import TTFont
from fpdf import FPDF

ASSETS_FONTS_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"
BUNDLED_REGULAR = ASSETS_FONTS_DIR / "DejaVuSans.ttf"
BUNDLED_BOLD = ASSETS_FONTS_DIR / "DejaVuSans-Bold.ttf"
BUNDLED_ITALIC = ASSETS_FONTS_DIR / "DejaVuSans-Oblique.ttf"

OS_FONT_DIRS = (
    Path("C:/Windows/Fonts"),
    Path("/system/fonts"),
    Path("/usr/share/fonts"),
    Path("/usr/local/share/fonts"),
    Path("/System/Library/Fonts"),
    Path("/Library/Fonts"),
)

PREFERRED_MULTILINGUAL_PATTERNS = (
    "nirmala",
    "mangal",
    "lohit",
    "notosans",
    "noto",
    "yugoth",
    "msyh",
    "simsun",
    "meiryo",
    "malgun",
    "segoeui",
    "arialuni",
    "droidsansfallback",
    "freesans",
)


@lru_cache(maxsize=256)
def _load_cmap(font_path: str) -> frozenset[int]:
    """Read supported Unicode codepoints for a TTF/TTC file cleanly."""
    path = Path(font_path)
    if not path.exists():
        return frozenset()
    try:
        kwargs = {"fontNumber": 0} if path.suffix.lower() == ".ttc" else {}
        with TTFont(path, lazy=True, **kwargs) as tt:
            cmap = tt.getBestCmap() or {}
            return frozenset(cmap.keys())
    except Exception:
        return frozenset()


@lru_cache(maxsize=1)
def _discover_os_fonts() -> tuple[Path, ...]:
    """Scan local OS font directories once without touching the network."""
    found: list[Path] = []
    for base in OS_FONT_DIRS:
        if not base.exists():
            continue
        try:
            for pattern in ("*.ttf", "*.otf", "*.ttc"):
                for item in base.rglob(pattern):
                    if item.is_file():
                        found.append(item)
        except OSError:
            continue

    def _priority(p: Path) -> tuple[int, str]:
        lower = p.name.lower()
        for idx, pref in enumerate(PREFERRED_MULTILINGUAL_PATTERNS):
            if pref in lower:
                return (idx, lower)
        return (len(PREFERRED_MULTILINGUAL_PATTERNS), lower)

    found.sort(key=_priority)
    return tuple(found)


def _missing_codepoints(text: str, cmap: frozenset[int]) -> set[int]:
    return {
        ord(ch)
        for ch in text
        if not ch.isspace() and ord(ch) >= 32 and ord(ch) not in cmap
    }


def resolve_font_for_text(text: str = "", bold: bool = False) -> Path:
    """Return a local TTF/TTC path capable of rendering the supplied text."""
    primary = BUNDLED_BOLD if bold and BUNDLED_BOLD.exists() else BUNDLED_REGULAR
    if not text:
        return primary

    primary_cmap = _load_cmap(str(primary))
    missing = _missing_codepoints(text, primary_cmap)
    if not missing:
        return primary

    best_path: Path | None = None
    best_hits = 0
    for candidate in _discover_os_fonts():
        if candidate.suffix.lower() not in {".ttf", ".ttc"}:
            continue
        cmap = _load_cmap(str(candidate))
        hits = sum(1 for cp in missing if cp in cmap)
        if hits == len(missing):
            return candidate
        if hits > best_hits:
            best_hits = hits
            best_path = candidate

    return best_path if best_path is not None and best_hits > 0 else primary


def _find_fallback_fonts(text: str) -> list[Path]:
    """Find additional local TTF/TTC fonts covering characters absent from DejaVu Sans."""
    primary_cmap = _load_cmap(str(BUNDLED_REGULAR))
    remaining = _missing_codepoints(text, primary_cmap)
    if not remaining:
        return []

    fallbacks: list[Path] = []
    for candidate in _discover_os_fonts():
        if candidate.suffix.lower() not in {".ttf", ".ttc"}:
            continue
        cmap = _load_cmap(str(candidate))
        covered = {cp for cp in remaining if cp in cmap}
        if covered:
            fallbacks.append(candidate)
            remaining -= covered
            if not remaining or len(fallbacks) >= 3:
                break
    return fallbacks


def _register_family(pdf: FPDF, family: str, regular: Path, bold: Path | None = None, italic: Path | None = None) -> bool:
    existing = getattr(pdf, "fonts", {})
    if family.lower() in existing:
        return True
    try:
        pdf.add_font(family, "", str(regular))
        pdf.add_font(family, "B", str(bold if bold and bold.exists() else regular))
        pdf.add_font(family, "I", str(italic if italic and italic.exists() else regular))
        return True
    except Exception:
        return False


def configure_fpdf_fonts(pdf: FPDF, sample_text: str = "") -> str:
    """Register bundled offline Unicode fonts (plus local OS fallbacks if needed) on FPDF."""
    family = "StudioSans"
    _register_family(pdf, family, BUNDLED_REGULAR, BUNDLED_BOLD, BUNDLED_ITALIC)

    if sample_text:
        fallback_paths: Iterable[Path] = _find_fallback_fonts(sample_text)
        fallback_families: list[str] = []
        for idx, fb_path in enumerate(fallback_paths):
            fb_name = f"StudioFallback{idx}"
            if _register_family(pdf, fb_name, fb_path):
                fallback_families.append(fb_name)
        if fallback_families and hasattr(pdf, "set_fallback_fonts"):
            pdf.set_fallback_fonts(fallback_families)

    return family
