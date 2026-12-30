from pathlib import Path
import re


def test_ui_assets_exist_and_contain_zero_external_urls():
    static_dir = Path("static")
    required = [
        "index.html",
        "styles.css",
        "app.js",
        "manifest.json",
        "sw.js",
        "icons/app-icon.svg",
    ]
    for rel in required:
        assert (static_dir / rel).exists(), f"Missing UI asset: {rel}"

    for f in static_dir.rglob("*"):
        if f.is_file() and f.suffix.lower() in {".html", ".css", ".js", ".json"}:
            text = f.read_text(encoding="utf-8")
            assert not re.search(r"https?://", text), f"External network URL found in {f}"

    html = (static_dir / "index.html").read_text(encoding="utf-8")
    assert 'id="theme-toggle"' in html
    assert 'id="privacy-badge"' in html
    assert 'id="dropzone"' in html
    assert 'id="queue-list"' in html
    assert 'id="panel-security"' in html
    assert 'id="sec-password"' in html
    assert 'id="format-wheel"' in html
    assert "wheel-node" in html
