"""The room page's three files, read as text: what they load, what they run, and that no kind of item lacks a panel."""

from __future__ import annotations

from pathlib import Path
import re

import pytest

PAGE = Path(__file__).resolve().parents[2] / "skills" / "colab" / "page"
FILES = ("index.html", "app.css", "app.js")
KINDS = {"goal", "aim", "question", "answer", "fact", "axiom", "epic", "step", "word", "later"}


def text(name: str) -> str:
    """One of the page's files."""
    return (PAGE / name).read_text(encoding="utf-8")


def keys(name: str) -> set[str]:
    """The keys of one object literal in the script, written on one line or one key to a line."""
    body = re.search(rf"const {name} = \{{(.*?)\}};", text("app.js"), re.DOTALL)
    assert body, f"app.js has no {name}"
    return set(re.findall(r"(?:^ *|, )(\w+):", body[1].strip() if "\n" not in body[1] else body[1], re.MULTILINE))


def test_the_page_is_exactly_its_three_files():
    assert sorted(p.name for p in PAGE.iterdir()) == sorted(FILES)


def test_the_page_loads_only_its_own_files():
    loaded = re.findall(r"""(?:src|href)\s*=\s*["']([^"']*)["']""", text("index.html"))
    assert loaded == ["app.css", "app.js"]


@pytest.mark.parametrize("name", FILES)
def test_no_file_reaches_the_network(name):
    found = re.findall(r"https?://\w|@import|url\(|\bfetch\(|XMLHttpRequest|WebSocket|\bimport\b", text(name))
    assert found == []


def test_the_script_runs_no_text_as_code():
    assert re.findall(r"\beval\b|new Function|document\.write|insertAdjacentHTML|outerHTML", text("app.js")) == []


def test_markup_enters_the_page_in_one_place():
    """`put` is the one writer, and it gets its text from `show`, which escapes each value."""
    script = text("app.js")
    assert script.count("innerHTML") == 1
    assert re.search(r"function put\(.*?const text = show\(content\);.*?innerHTML = text;", script, re.DOTALL)


def test_each_kind_has_a_name_a_panel_and_a_view():
    assert keys("KINDS") == KINDS
    assert {key for key in keys("PANELS") if key in KINDS} == KINDS
    assert keys("HOME") == KINDS


def test_the_page_draws_form_one_and_nothing_newer():
    script = text("app.js")
    assert re.findall(r"const FORM = (\d+);", script) == ["1"]
    assert "main?.form > FORM" in script


def test_the_page_only_follows_the_database():
    script = text("app.js")
    assert set(re.findall(r"\bdb\.(\w+)", script)) == {"doc", "collection"}
    assert re.findall(r"\bdb\.doc\([^)]*\)\.(\w+)", script) == ["onSnapshot"]
    assert re.findall(r"\bquery\.limit\(QUERY_LIMIT\)\.(\w+)", script) == ["onSnapshot"]


def test_what_code_works_out_is_never_read_from_an_item():
    """`owner` is the one exception: an item still names an owner who left."""
    script = text("app.js")
    assert re.findall(r"\bx\.(?:decided|decided_by|agreed|look|waits_on|next)\b", script) == []
    assert re.search(r"derived\(x\)\.owner \? .*x\.owner \?", script)


def test_a_screen_reader_hears_one_place():
    found = re.findall(r"role=.(?:status|alert)|aria-live", text("index.html") + text("app.js"))
    assert found == ['role="status']
