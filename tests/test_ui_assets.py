from pathlib import Path
import re


def test_ui_assets_exist_and_contain_zero_external_urls():
    static_dir = Path("static")
    required = [
        "index.html",
        "styles.css",
        "app.js",
        "formats.js",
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
    assert 'id="stage-drop-mount"' in html
    assert 'id="panel-mount"' in html
    assert 'id="queue-list"' in html
    assert 'id="tpl-drop-wheel"' in html
    assert 'id="tpl-drop-compact"' in html
    assert 'id="tpl-panel-security"' in html
    assert 'id="sec-password"' in html
    assert 'id="format-wheel"' in html
    assert 'id="preview-modal"' in html
    assert 'id="preview-body"' in html
    assert 'id="preview-save-link"' in html
    assert 'id="preview-close-btn"' in html
    assert 'id="readability-indicator"' in html
    assert 'id="strip-metadata"' in html
    assert 'id="pdf-pages-organizer"' in html
    assert 'id="pdf-thumb-grid"' in html
    assert 'id="history-section"' in html
    assert 'id="select-toggle-btn"' in html
    assert 'id="add-folder-btn"' in html
    assert '<select id="sec-lock-method"' not in html
    assert 'name="sec-lock-method"' in html
