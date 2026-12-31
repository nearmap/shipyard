"""The three files of a page: the drawing that all pages share, then what one page adds to it."""

from __future__ import annotations

from pathlib import Path

SHARED = Path(__file__).resolve().parents[1] / "skills" / "shared" / "page"


def joined(own: Path) -> dict[str, str]:
    """The text of each file to publish, by its name, for the page whose own sources are in `own`.

    Raises `OSError` when a source is missing.
    """
    return {
        "index.html": _text(own / "index.html"),
        "app.css": _text(SHARED / "draw.css") + _text(own / "app.css"),
        "app.js": _text(SHARED / "draw.js") + _text(own / "app.js"),
    }


def _text(path: Path) -> str:
    return path.read_bytes().decode("utf-8")
