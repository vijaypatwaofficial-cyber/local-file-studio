import stat
import zipfile

import pytest

from app.engines.archives import (
    ArchiveSecurityError,
    create_zip,
    inspect_zip,
    safe_extract_zip,
)


def test_create_inspect_and_extract_zip_roundtrip(tmp_path):
    f1 = tmp_path / "doc.txt"
    f2 = tmp_path / "sub.txt"
    f1.write_text("hello world " * 50, encoding="utf-8")
    f2.write_text("nested content", encoding="utf-8")

    for mode in ("deflate", "lzma"):
        arc = tmp_path / f"bundle_{mode}.zip"
        create_zip([(f1, "doc.txt"), (f2, "nested/sub.txt")], arc, compression=mode)
        entries = inspect_zip(arc)
        assert [e.name for e in entries] == ["doc.txt", "nested/sub.txt"]

        out_dir = tmp_path / f"extract_{mode}"
        extracted = safe_extract_zip(arc, out_dir)
        assert len(extracted) == 2
        assert (out_dir / "nested" / "sub.txt").read_text(encoding="utf-8") == "nested content"


@pytest.mark.parametrize(
    "bad_name",
    [
        "../../evil.txt",
        r"..\..\windows_evil.txt",
        "/etc/passwd",
        r"C:\temp\evil.txt",
    ],
)
def test_zip_slip_paths_are_rejected(tmp_path, bad_name):
    malicious = tmp_path / "slip.zip"
    with zipfile.ZipFile(malicious, "w") as zf:
        zf.writestr(bad_name, "pwned")

    out_dir = tmp_path / "out"
    with pytest.raises(ArchiveSecurityError):
        safe_extract_zip(malicious, out_dir)
    assert not out_dir.exists() or not any(out_dir.rglob("*"))


def test_zip_symlink_entry_is_rejected(tmp_path):
    arc = tmp_path / "symlink.zip"
    with zipfile.ZipFile(arc, "w") as zf:
        zi = zipfile.ZipInfo("link.txt")
        zi.create_system = 3  # Unix
        zi.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(zi, "/etc/passwd")

    with pytest.raises(ArchiveSecurityError):
        safe_extract_zip(arc, tmp_path / "out")


def test_zip_bomb_size_and_ratio_limits(tmp_path):
    bomb = tmp_path / "bomb.zip"
    with zipfile.ZipFile(bomb, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("zeros.bin", b"\x00" * (2 * 1024 * 1024))

    out_size = tmp_path / "out_size"
    with pytest.raises(ArchiveSecurityError):
        safe_extract_zip(bomb, out_size, max_total_bytes=100_000, max_ratio=10_000)
    assert not out_size.exists() or not any(out_size.rglob("*"))

    out_ratio = tmp_path / "out_ratio"
    with pytest.raises(ArchiveSecurityError):
        safe_extract_zip(bomb, out_ratio, max_total_bytes=10_000_000, max_ratio=50)
    assert not out_ratio.exists() or not any(out_ratio.rglob("*"))


def test_invalid_zip_raises_value_error(tmp_path):
    fake = tmp_path / "fake.zip"
    fake.write_text("not a zip", encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid or corrupted ZIP"):
        inspect_zip(fake)


def test_spoofed_header_zip_bomb_rejected_during_streaming_ratio_check(tmp_path):
    import struct

    bomb = tmp_path / "forged.zip"
    with zipfile.ZipFile(bomb, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("zeros.bin", b"\x00" * 200_000)

    with zipfile.ZipFile(bomb, "r") as zf:
        real_comp = zf.infolist()[0].compress_size

    raw = bytearray(bomb.read_bytes())
    # Forge compress_size in ZIP headers to 50_000 so declared ratio (200k/50k = 4) looks safe
    # while actual archive file on disk is < 500 bytes (real ratio > 400:1)
    raw = raw.replace(struct.pack("<I", real_comp), struct.pack("<I", 50_000))
    bomb.write_bytes(bytes(raw))

    out_dir = tmp_path / "out_forged"
    with pytest.raises(ArchiveSecurityError):
        safe_extract_zip(bomb, out_dir, max_total_bytes=10_000_000, max_ratio=100)
    assert not out_dir.exists() or not any(out_dir.rglob("*"))
