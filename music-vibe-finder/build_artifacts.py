#!/usr/bin/env python3
"""Build the standalone Sonar HTML and the distributable project ZIP."""
from __future__ import annotations

from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parent


def build_standalone() -> None:
    html_path = ROOT / "index.html"
    html = html_path.read_text(encoding="utf-8")
    css = (ROOT / "styles.css").read_text(encoding="utf-8")
    js = (ROOT / "app.js").read_text(encoding="utf-8")
    css_link = '<link rel="stylesheet" href="styles.css?v=vibe-result-filters-v4">'
    js_link = '<script src="app.js?v=vibe-result-filters-v4"></script>'
    if html.count(css_link) != 1 or html.count(js_link) != 1:
        raise SystemExit("Could not locate exactly one stylesheet and script link in index.html")
    html = html.replace(css_link, f"<style>\n{css}\n  </style>")
    html = html.replace(js_link, f"<script>\n{js}\n  </script>")
    (ROOT / "sonar.html").write_text(html, encoding="utf-8")


def build_archive() -> None:
    files = (
        "index.html",
        "styles.css",
        "app.js",
        "server.py",
        "verified_language_snapshot.json",
        "README.md",
        "START_HERE.txt",
        ".gitignore",
        ".env.example",
        "start.bat",
        "start.command",
        "start.sh",
        "launch.py",
        "build_artifacts.py",
        "tests/test_server.py",
        "sonar.html",
    )
    archive = ROOT / "sonar-project.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as bundle:
        for name in files:
            path = ROOT / name
            if not path.is_file():
                raise SystemExit(f"Required project file is missing: {name}")
            bundle.write(path, arcname=f"music-vibe-finder/{name}")


if __name__ == "__main__":
    build_standalone()
    build_archive()
    print("Updated sonar.html and sonar-project.zip")
