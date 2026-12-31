"""How a page's own sources and the shared drawing become the three files that are published."""

from __future__ import annotations

from pathlib import Path
import re

import pytest

from sy_tools import page_files, room

SKILLS = Path(__file__).resolve().parents[2] / "skills"


@pytest.fixture
def own(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An invented page of one line a file, with a shared drawing of one line a file."""
    texts = {
        "own/index.html": "<p>shed</p>\n",
        "own/app.css": "p{color:red}\n",
        "own/app.js": "Drawing('shed');\n",
        "shared/draw.css": "p{margin:0}\n",
        "shared/draw.js": "function Drawing() {}\n",
    }
    for name, text in texts.items():
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")
    monkeypatch.setattr(page_files, "SHARED", tmp_path / "shared")
    return tmp_path / "own"


def test_the_shared_part_comes_first_with_nothing_between(own: Path) -> None:
    assert page_files.joined(own) == {
        "index.html": "<p>shed</p>\n",
        "app.css": "p{margin:0}\np{color:red}\n",
        "app.js": "function Drawing() {}\nDrawing('shed');\n",
    }


def test_the_same_sources_give_the_same_files(tmp_path: Path) -> None:
    written = []
    for out in (tmp_path / "first", tmp_path / "second"):
        assert room.main(["new", str(out)]) == 0
        written.append({str(file.relative_to(out)): file.read_bytes() for file in out.rglob("*") if file.is_file()})
    assert written[0] and written[0] == written[1]


@pytest.mark.parametrize("name", ["own/index.html", "own/app.css", "own/app.js", "shared/draw.css", "shared/draw.js"])
def test_a_missing_source_is_an_error(own: Path, name: str) -> None:
    (own.parent / name).unlink()
    with pytest.raises(FileNotFoundError):
        page_files.joined(own)


def test_the_source_folders_hold_nothing_that_is_not_published() -> None:
    assert sorted(file.name for file in (SKILLS / "shared" / "page").iterdir()) == ["draw.css", "draw.js"]
    for skill in ("colab", "plan"):
        assert sorted(file.name for file in (SKILLS / skill / "page").iterdir()) == ["app.css", "app.js", "index.html"]


@pytest.mark.parametrize("name", ["draw.css", "draw.js"])
def test_the_shared_drawing_has_no_word_of_the_room(name: str) -> None:
    text = (SKILLS / "shared" / "page" / name).read_text(encoding="utf-8")
    words = "yes|driver|answers?|questions?|aims?|goals?|epics?|look|agreed|rev|database"
    assert re.findall(rf"\b(?:{words})\b", text, re.IGNORECASE) == []
