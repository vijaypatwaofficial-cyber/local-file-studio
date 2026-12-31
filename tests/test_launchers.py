from pathlib import Path


def test_desktop_and_termux_launchers_and_readme_exist():
    required = [
        Path("install.ps1"),
        Path("install_mobile.sh"),
        Path("scripts/start.ps1"),
        Path("scripts/start.bat"),
        Path("scripts/start.sh"),
        Path("scripts/termux-setup.sh"),
        Path("scripts/termux-start.sh"),
        Path("README.md"),
    ]
    for path in required:
        assert path.exists(), f"Missing file: {path}"
        assert path.stat().st_size > 40, f"Empty file: {path}"

    termux_setup = Path("scripts/termux-setup.sh").read_text(encoding="utf-8")
    assert "--system-site-packages" in termux_setup
    assert "poppler" in termux_setup
    assert "python-pillow" in termux_setup

    termux_start = Path("scripts/termux-start.sh").read_text(encoding="utf-8")
    assert "127.0.0.1" in termux_start
    assert "app.main" in termux_start

    readme = Path("README.md").read_text(encoding="utf-8")
    assert "Termux" in readme
    assert "127.0.0.1" in readme
    assert "Target MB" in readme or "Target-MB" in readme

    from app.desktop import _pick_free_port

    port = _pick_free_port(0)
    assert 1 <= port <= 65535
