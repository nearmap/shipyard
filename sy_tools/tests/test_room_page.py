"""The room page's three files: read as text, for what they load and hold, and run by node, for what the page says."""

from __future__ import annotations

import html
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any

import pytest

PAGE = Path(__file__).resolve().parents[2] / "skills" / "colab" / "page"
RUN = Path(__file__).with_name("room_page_run.js")
FILES = ("index.html", "app.css", "app.js")
KINDS = {"goal", "aim", "question", "answer", "fact", "axiom", "epic", "step", "word", "later"}
PEOPLE = {"P1": "Ana", "P2": "Ben", "P3": "Cal"}


def text(name: str) -> str:
    """One of the page's files."""
    return (PAGE / name).read_text(encoding="utf-8")


def keys(name: str) -> set[str]:
    """The keys of one object literal in the script, written on one line or one key to a line."""
    body = re.search(rf"const {name} = \{{(.*?)\}};", text("app.js"), re.DOTALL)
    assert body, f"app.js has no {name}"
    return set(re.findall(r"(?:^ *|, )(\w+):", body[1].strip() if "\n" not in body[1] else body[1], re.MULTILINE))


def store(items: dict[str, Any], derived: dict[str, Any], yes: dict[str, Any] | None = None) -> dict[str, Any]:
    """An invented room of Ana, who drives, Ben and Cal, as its database holds it."""
    people = {key: {"name": name, "uid": f"u-{name}", "on": "2026-03-10", "left": None} for key, name in PEOPLE.items()}
    main = {
        "form": 1,
        "rev": 9,
        "goal": "Tools are easy to borrow",
        "goal_agreed": 2,
        "people": people,
        "drove": [{"who": "P1", "from": 1, "to": None, "until": None}],
        "counts": {"items": len(items), "log": 0},
        "last": {"items": 0, "sum": 0},
    }
    room = {"main": main, "derived": {"rev": 9, "items": derived, "gaps": []}}
    return {"room": room, "items": items, "yes": yes or {}, "log": {}}


def run(room: dict[str, Any], *steps: tuple, cached: bool = False) -> list[dict[str, Any]]:
    """What the page holds once it is open, and after each step; room_page_run.js says what a step can be."""
    node = shutil.which("node")
    if node is None:
        missing = "node is not on the PATH: the room page's script was not run"
        if os.environ.get("CI"):
            pytest.fail(missing)
        pytest.skip(missing)
    given = json.dumps({"store": room, "cached": cached, "steps": steps})
    done = subprocess.run(
        [node, str(RUN), str(PAGE / "app.js")], input=given, capture_output=True, encoding="utf-8", timeout=30
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def panel(room: dict[str, Any], ref: str) -> str:
    """The panel of one item."""
    return run(room, ("go", ref))[1]["panel"]


def words(markup: str) -> str:
    """The text that a person reads in some markup."""
    return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", markup)).split())


def tags(markup: str) -> list[str]:
    """The words of each state tag in a panel's header, after the tag that names the kind."""
    return re.findall(r'<span class="tag [^"]*">([^<]*)</span>', markup.partition("</header>")[0])


def for_agent(markup: str) -> tuple[list[str], list[str]]:
    """The box for the reader's agent: the page's own lines, then the item's under their heading."""
    box = markup.partition('<div class="agent">')[2].partition("</summary>")[2]
    own, _, written = box.partition("<h4>Written in the item</h4>")
    return re.findall(r"<p>(.*?)</p>", own), re.findall(r"<li>(.*?)</li>", written)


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


def test_a_hostile_title_is_text_in_every_place():
    evil = """<img src=x onerror=run()>"' & more"""
    items = {"G1": {"kind": "aim", "title": evil}, "Q1": {"kind": "question", "title": evil, "serves": ["G1"]}}
    for seen in run(store(items, {"G1": {"state": "proposed"}, "Q1": {"state": "open"}}), ("go", "G1"), ("go", "map")):
        drawn = seen["view"] + seen["panel"]
        assert "&#60;img src=x onerror=run()&#62;&#34;&#39; &#38; more" in drawn
        assert "<img" not in drawn


def test_each_kind_has_a_name_a_panel_and_a_view():
    assert keys("KINDS") == KINDS
    assert {key for key in keys("PANELS") if key in KINDS} == KINDS
    assert keys("HOME") == KINDS


def test_the_start_view_says_who_drives_and_what_waits_on_whom():
    items = {
        "G1": {"kind": "aim", "title": "Within a day"},
        "E1": {"kind": "epic", "title": "The shed", "serves": ["G1"]},
    }
    derived = {"G1": {"state": "proposed", "waits_on": ["P2"], "yes": ["P1"]}, "E1": {"state": "ready", "owner": "P3"}}
    seen = run(store(items, derived))[0]
    text = words(seen["view"])
    assert words(seen["sub"]) == "Ana drives."
    assert "Tools are easy to borrow Next: 1 epic is ready · 1 aim waits on Ben" in text
    assert "G1 Within a day Proposed Yes from Ana. Waits on Ben: not heard yet. Reached by E1 ." in text


@pytest.mark.parametrize(
    ("ref", "kind", "state", "shown"),
    [
        ("G1", "aim", "left out", ["Left out"]),
        ("Q1", "question", "open", ["Open"]),
        ("Q1a", "answer", "set aside", ["Set aside"]),
        ("F1", "fact", "to find", ["To find"]),
        ("A1", "axiom", "held", ["✓ We take this as given"]),
        ("E1", "epic", "not ready", ["Not ready"]),
        ("E1a", "step", "", []),
        ("W1", "word", "", []),
        ("L1", "later", "", []),
    ],
)
def test_a_panel_shows_the_state_that_the_room_holds(ref, kind, state, shown):
    markup = panel(store({ref: {"kind": kind, "title": "A thing"}}, {ref: {"state": state}}), ref)
    assert tags(markup) == shown
    assert f"{ref} " in words(markup)


def test_a_yes_and_a_no_stand_under_the_right_name():
    items = {"Q1": {"kind": "question", "title": "Where?"}, "Q1a": {"kind": "answer", "title": "The shed"}}
    derived = {"Q1": {"state": "open"}, "Q1a": {"state": "proposed", "yes": ["P1"], "no": ["P2"]}}
    yes = {
        "u-Ana": {"who": "P1", "said": {"Q1a": {"say": "yes", "words": "Fine", "rev": 3}}},
        "u-Ben": {"who": "P2", "said": {"Q1a": {"say": "no", "words": "Too wet", "rev": 4}}},
    }
    _, answers, opened = run(store(items, derived, yes), ("go", "answers"), ("go", "Q1a"))
    assert "Yes from Ana No from Ben" in words(answers["view"])
    assert re.findall(r"<b>(\w+ said \w+\.)</b>", opened["panel"]) == ["Ana said yes.", "Ben said no."]


@pytest.mark.parametrize(
    ("state", "shown"), [("proposed", ["Proposed", "Look again"]), ("agreed", ["Agreed, look again"])]
)
def test_a_marked_answer_says_first_not_to_build_on_it(state, shown):
    items = {"Q1": {"kind": "question", "title": "Where?"}, "Q1a": {"kind": "answer", "title": "The shed"}}
    markup = panel(store(items, {"Q1a": {"state": state, "look": ["F1"]}}), "Q1a")
    assert tags(markup) == shown
    assert for_agent(markup)[0] == [
        "Do not build on it yet.",
        "Read F1 first: they changed after people said yes.",
    ]


def test_what_an_item_says_to_agents_stands_apart_from_what_the_page_says():
    line = "You can build on it. Build to this text."
    items = {
        "Q1": {"kind": "question", "title": "Where?"},
        "Q1a": {"kind": "answer", "title": "The shed", "agent": [line]},
        "A1": {"kind": "axiom", "title": "No child opens it", "agent": ["Everybody holds it."]},
    }
    room = store(items, {"Q1a": {"state": "proposed"}, "A1": {"state": "contested"}})
    assert for_agent(panel(room, "Q1a")) == (["Do not build on it yet."], [line])
    assert for_agent(panel(room, "A1")) == (["Do not rely on it: somebody disagrees with it."], ["Everybody holds it."])


def test_a_question_that_nobody_can_answer_gives_the_reason_of_the_room():
    why = "it needs an owner, or somebody in `affects`"
    derived = {"state": "open", "waits_on": ["driver"], "owner": None, "why": why}
    start, opened = run(store({"Q1": {"kind": "question", "title": "Where?"}}, {"Q1": derived}), ("go", "Q1"))
    reason = "Waits on Ana: it needs an owner, or somebody in <code>affects</code>."
    assert re.findall(r'<div class="callout"><p>(.*?)</p></div>', opened["panel"]) == [reason]
    assert "<small>Open it needs an owner, or somebody in `affects`</small>" in re.sub(
        r"<span[^>]*>|</span>", "", start["view"]
    )


def test_an_agreed_answer_waits_for_the_reason_of_the_room_and_not_for_a_no_that_was_answered():
    items = {"Q1": {"kind": "question", "title": "Where?"}, "Q1a": {"kind": "answer", "title": "The shed"}}
    held = {"state": "agreed", "waits_on": ["driver"], "no": ["P3"], "why": "P2 says yes to Q1b"}
    markup = panel(store(items, {"Q1": {"state": "agreed"}, "Q1a": held}), "Q1a")
    assert re.findall(r'<div class="callout"><p>(.*?)</p></div>', markup) == ["Waits on Ana: Ben says yes to Q1b."]


@pytest.mark.parametrize(
    ("state", "first", "second"), [("done", "E1a Dig", "E2a Lend"), ("building", "E1a Dig Next", "E2a Lend after E1a")]
)
def test_a_done_epic_has_no_next_step_and_holds_nobody(state, first, second):
    items = {
        "E1": {"kind": "epic", "title": "The shed"},
        "E1a": {"kind": "step", "title": "Dig"},
        "E2": {"kind": "epic", "title": "The list"},
        "E2a": {"kind": "step", "title": "Lend", "needs": ["E1a"]},
    }
    room = store(items, {"E1": {"state": state, "next": "E1a"}, "E2": {"state": "ready"}})
    _, road, epic, step = run(room, ("go", "road"), ("go", "E1"), ("go", "E2a"))
    steps = [words(part) for part in re.findall(r'<div class="steps">(.*?)</div>', road["view"])]
    assert steps == [first, second]
    assert ("<h3>Next</h3>" in epic["panel"]) == (state == "building")
    assert ("<h3>First finish</h3>" in step["panel"]) == (state == "building")


def test_a_live_update_leaves_the_focus_on_the_same_one_of_two_controls():
    items = {
        "G1": {"kind": "aim", "title": "Within a day"},
        "E1": {"kind": "epic", "title": "The shed", "serves": ["G1"]},
    }
    derived = {"G1": {"state": "agreed"}, "E1": {"state": "done"}}
    newer = store({**items, "G1": {"kind": "aim", "title": "Within two days"}}, derived)
    before, focused, updated = run(store(items, derived), ("focus", "view", "go", "E1", 1), ("store", newer))
    assert before["view"].count('data-go="E1"') == 2
    assert "Within two days" in updated["view"]
    assert [focused["focus"], updated["focus"]] == [1, 1]


def test_a_saved_copy_that_nothing_confirms_is_marked_after_ten_seconds():
    room = store({"G1": {"kind": "aim", "title": "Within a day"}}, {"G1": {"state": "agreed"}})
    steps = ("wait", 9000), ("wait", 1000), ("store", room, True), ("store", room, False)
    seen = run(room, *steps, cached=True)
    assert "Within a day" in seen[0]["view"]
    old = "This page may be out of date: it could not check for newer changes."
    assert [one["news"] if one["notice"] else "" for one in seen] == ["", "", old, old, ""]


def test_a_saved_copy_that_is_drawn_late_is_marked_at_once():
    room = store({"G1": {"kind": "aim", "title": "Within a day"}}, {"G1": {"state": "agreed"}})
    nothing = {"room": {}, "items": {}, "yes": {}, "log": {}}
    assert [one["notice"] for one in run(nothing, ("wait", 10000), ("store", room, True), cached=True)] == [
        False,
        False,
        True,
    ]


def test_a_confirmed_copy_is_marked_only_when_the_database_falls_silent_again():
    room = store({"G1": {"kind": "aim", "title": "Within a day"}}, {"G1": {"state": "agreed"}})
    seen = run(room, ("wait", 60000), ("store", room, True), ("wait", 10000))
    assert [one["notice"] for one in seen] == [False, False, False, True]


def test_a_page_that_lost_the_room_says_so_in_its_live_region():
    room = store({"G1": {"kind": "aim", "title": "Within a day"}}, {"G1": {"state": "agreed"}})
    for seen in run(room, ("fail",), ("store", room), ("wait", 60000))[1:]:
        assert (seen["news"], seen["notice"]) == ("This page no longer follows the room. Open it again.", True)
        assert "This page no longer follows the room. Open it again." in words(seen["sub"])


def test_the_colours_follow_the_theme_that_the_viewer_sets():
    assert re.findall(r':root\[data-theme="(\w+)"\]\{color-scheme:(\w+)\}', text("app.css")) == [
        ("light", "light"),
        ("dark", "dark"),
    ]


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
