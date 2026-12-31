"""The room page's three files, as `room new` writes them: read as text, for what they load and hold, and run by node,
for what the page says."""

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

from sy_tools.room import main

PAGE = Path()  # the folder that `written` fills
RUN = Path(__file__).with_name("room_page_run.js")
FILES = ("index.html", "app.css", "app.js")
KINDS = {"goal", "aim", "question", "answer", "fact", "axiom", "epic", "step", "word", "later"}
PEOPLE = {"P1": "Ana", "P2": "Ben", "P3": "Cal"}


@pytest.fixture(scope="session", autouse=True)
def written(tmp_path_factory: pytest.TempPathFactory) -> None:
    """What people publish, which need not be how the sources are kept."""
    global PAGE
    out = tmp_path_factory.mktemp("room") / "new"
    assert main(["new", str(out)]) == 0
    PAGE = out / "page"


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
    why = "it needs an owner, or somebody whom it affects"
    derived = {"state": "open", "waits_on": ["driver"], "owner": None, "why": why}
    start, opened = run(store({"Q1": {"kind": "question", "title": "Where?"}}, {"Q1": derived}), ("go", "Q1"))
    reason = f"Waits on Ana: {why}."
    assert re.findall(r'<div class="callout"><p>(.*?)</p></div>', opened["panel"]) == [reason]
    assert "<small>Open it needs an owner, or somebody whom it affects</small>" in re.sub(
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


@pytest.mark.parametrize(
    ("ref", "kind", "state", "line"),
    [
        ("Q1", "question", "open", "The question is open. Do not choose an answer yourself."),
        ("Q1a", "answer", "agreed", "You can build on it. Build to this text."),
        ("Q1a", "answer", "proposed", "Do not build on it yet."),
        ("Q1a", "answer", "set aside", "Do not build on it. Read it for the reasons only."),
        ("F1", "fact", "to find", "Do not rely on it: nobody has checked it yet."),
        ("A1", "axiom", "contested", "Do not rely on it: somebody disagrees with it."),
        ("E1", "epic", "pencilled", "Do not start: nobody owns it yet."),
        ("E1", "epic", "not ready", "Do not start yet."),
        ("E1", "epic", "ready", "It can start. Ask its owner first."),
        ("E1", "epic", "building", "It is under way. Talk to its owner first."),
    ],
)
def test_an_agent_reads_what_it_may_do_with_an_item(ref, kind, state, line):
    room = store({ref: {"kind": kind, "title": "A thing"}}, {ref: {"state": state}})
    assert for_agent(panel(room, ref)) == ([line], [])
    room["items"][ref]["removed"] = True
    assert for_agent(panel(room, ref)) == (["It was removed. Do not use it."], [])


def test_each_state_that_the_page_advises_on_is_tested():
    """A new line of advice needs its case above."""
    advice = re.search(r"const ADVICE = \{(.*?)\n\};", text("app.js"), re.DOTALL)
    assert advice and len(re.findall(r": '", advice[1])) == 10


def test_words_that_another_account_wrote_for_a_person_are_not_shown():
    items = {"Q1": {"kind": "question", "title": "Where?"}, "Q1a": {"kind": "answer", "title": "The shed"}}
    said = {"who": "P2", "said": {"Q1a": {"say": "yes", "words": "Fine", "rev": 3}}}
    derived = {"Q1a": {"state": "proposed", "yes": ["P2"]}}
    assert "Ben said yes." in panel(store(items, derived, {"u-Ben": said}), "Q1a")
    assert "Ben said" not in panel(store(items, derived, {"u-Cal": said}), "Q1a")


NO_TEXT = {"toString": 1}  # JavaScript cannot make text of it, and throws


@pytest.mark.parametrize("account", ["u-stranger", "u-Ben"])
@pytest.mark.parametrize(
    "bad",
    [{"who": NO_TEXT}, {"said": NO_TEXT}, {"decided": NO_TEXT}, {"kept": NO_TEXT}, {"kept": [NO_TEXT, None]}]
    + [{part: {"Q1a": {"words": "Bad", key: NO_TEXT}}} for part in ("said", "decided") for key in ("rev", "on", "by")]
    + [{"said": {"Q1a": {"words": NO_TEXT}}}, {"decided": {"Q1a": {"words": "Bad", "to": NO_TEXT}}}]
    + [{"kept": [{"ref": "Q1a", "words": "Bad", key: NO_TEXT}]} for key in ("rev", "on", "by")],
)
def test_a_document_of_words_with_a_wrong_form_stops_nobody_else(account, bad):
    items = {"Q1": {"kind": "question", "title": "Where?"}, "Q1a": {"kind": "answer", "title": "The shed"}}
    fine = {"who": "P1", "said": {"Q1a": {"say": "yes", "words": "Fine", "rev": 3}}}
    room = store(items, {"Q1a": {"state": "proposed", "yes": ["P1"]}}, {"u-Ana": fine, account: {"who": "P2"} | bad})
    room["room"]["main"]["drove"].insert(0, {"who": "P2", "from": 0, "to": 1, "until": None})
    markup = panel(room, "Q1a")
    assert "Ana said yes." in markup and "Bad" not in markup


def test_words_to_an_earlier_text_do_not_read_as_a_yes_that_counts():
    items = {"Q1": {"kind": "question", "title": "Where?"}, "Q1a": {"kind": "answer", "title": "The shed"}}
    yes = {"u-Ben": {"who": "P2", "said": {"Q1a": {"say": "yes", "words": "Fine", "rev": 3}}}}
    markup = panel(store(items, {"Q1a": {"state": "proposed", "yes": []}}, yes), "Q1a")
    assert "Ben said yes to earlier words." in markup


def test_an_answer_that_the_driver_decided_says_so_in_its_tag():
    items = {"Q1": {"kind": "question", "title": "Where?"}, "Q1a": {"kind": "answer", "title": "The shed"}}
    room = store(items, {"Q1": {"state": "agreed"}, "Q1a": {"state": "agreed", "without": ["P2"]}})
    assert [tags(panel(room, ref)) for ref in ("Q1", "Q1a")] == [["✓ Driver decided"]] * 2


@pytest.mark.parametrize(
    ("holds", "shown"),
    [
        ({"decided": 5, "decided_by": "P1"}, "Ana decided."),
        ({"decided": 5, "decided_by": "P2"}, "Ana decided this before, and a later decision replaced it."),
        ({"decided": 7, "decided_by": "P1"}, "Ana decided this before, and a later decision replaced it."),
        ({"decided": None, "decided_by": None}, "Ana decided this before, and it no longer counts."),
    ],
)
def test_only_the_decision_that_the_room_holds_shows_as_decided(holds, shown):
    items = {"Q1": {"kind": "question", "title": "Where?"}, "Q1a": {"kind": "answer", "title": "The shed"}}
    made = {"u-Ana": {"who": "P1", "decided": {"Q1a": {"to": "agreed", "words": "The shed", "rev": 5}}}}
    said = words(panel(store(items, {"Q1": {"state": "open"} | holds, "Q1a": {"state": "proposed"}}, made), "Q1a"))
    assert [line for line in re.findall(r"Ana decided[^.]*\.", said)] == [shown]


def test_a_decision_of_somebody_who_never_drove_is_not_shown():
    items = {"Q1": {"kind": "question", "title": "Where?"}, "Q1a": {"kind": "answer", "title": "The shed"}}
    made = {"u-Ben": {"who": "P2", "decided": {"Q1a": {"to": "agreed", "words": "The shed", "rev": 5}}}}
    derived = {"Q1": {"state": "agreed", "decided": 5, "decided_by": "P2"}, "Q1a": {"state": "agreed"}}
    assert "Ben decided" not in panel(store(items, derived, made), "Q1a")


def half(room, **changed):
    """The room with some of its documents from another batch."""
    return room | {"room": {name: doc | changed.get(name, {}) for name, doc in room["room"].items()}}


@pytest.mark.parametrize(
    "changed",
    [
        {"main": {"rev": 10}},
        {"derived": {"rev": 10}},
        {"main": {"counts": {"items": 2, "log": 0}}},
        {"main": {"last": {"items": 10, "sum": 10}}},
    ],
)
def test_a_batch_that_landed_half_is_not_drawn(changed):
    def aim(title):
        return store({"G1": {"kind": "aim", "title": title}}, {"G1": {"state": "proposed"}})

    part = half(aim("Within an hour"), **changed)
    first, later, whole = run(aim("Within a day"), ("store", part), ("store", aim("Now")))
    assert "Within a day" in first["view"]
    assert later["view"] == first["view"]
    assert "Now" in whole["view"]


def test_words_from_a_batch_that_is_not_drawn_yet_are_not_shown():
    items = {"Q1": {"kind": "question", "title": "Where?"}, "Q1a": {"kind": "answer", "title": "The shed"}}
    doc = {"who": "P1", "said": {"Q1a": {"say": "yes", "words": "Fine", "rev": 10}}}
    doc["decided"] = {"Q1a": {"to": "agreed", "words": "The shed", "rev": 10}}
    doc["kept"] = [{"ref": "Q1a", "words": "Keep", "rev": 10}]
    derived = {"Q1": {"state": "open", "decided": 10, "decided_by": "P1"}, "Q1a": {"state": "proposed", "yes": ["P1"]}}
    assert "What people said" not in panel(store(items, derived, {"u-Ana": doc}), "Q1a")


def test_a_key_in_a_quoted_title_is_no_name():
    why = 'its next step E1a needs E2a "P1 alerts \\"P2\\"" of E2, which is not done; P2 says no to owning it'
    room = store({"E1": {"kind": "epic", "title": "The shed"}}, {"E1": {"state": "building", "why": why}})
    assert 'needs E2a "P1 alerts \\"P2\\"" of E2, which is not done; Ben says no' in words(panel(room, "E1"))


def test_only_a_web_address_and_a_reference_become_a_link():
    """The one place that makes a link from text of the room."""
    typed = "javascript:run() data:text/html,x http://a.example ftp://a.example https://a.example/x Q1"
    items = {"Q1": {"kind": "question", "title": "Where?"}, "F1": {"kind": "fact", "title": "Dry", "source": typed}}
    markup = panel(store(items, {}), "F1")
    assert re.findall(r'href="([^"]*)"', markup) == ["https://a.example/x", "#Q1"]
    assert typed in words(markup)


def test_a_room_of_a_newer_form_is_not_drawn():
    room = store({"G1": {"kind": "aim", "title": "Within a day"}}, {"G1": {"state": "agreed"}})
    room["room"]["main"]["form"] = 2
    [seen] = run(room)
    assert "This room needs a newer page" in seen["message"] and "Within a day" not in seen["view"]


NEEDS = 'its next step E2b needs E1a "Dig" of E1, which is not done'


def road_of_two(why: str = NEEDS) -> dict[str, Any]:
    """E2 is ready, and its next step comes after one of E1 and after one of its own."""
    items = {
        "G1": {"kind": "aim", "title": "Within a day"},
        "E1": {"kind": "epic", "title": "The shed", "serves": ["G1"]},
        "E1a": {"kind": "step", "title": "Dig"},
        "E2": {"kind": "epic", "title": "The list", "serves": ["G1"]},
        "E2a": {"kind": "step", "title": "Read", "order": 1},
        "E2b": {"kind": "step", "title": "Lend", "order": 2, "needs": ["E2a", "E1a"]},
        "E2c": {"kind": "step", "title": "Print", "order": 3, "needs": ["E2b"]},
    }
    ready = {"state": "ready", "next": "E2b", "owner": "P1", "why": why}
    return store(items, {"G1": {"state": "agreed"}, "E1": {"state": "building", "owner": "P2"}, "E2": ready})


def test_a_ready_epic_whose_next_step_needs_other_work_says_so_wherever_it_is_offered():
    start, road, opened = run(road_of_two(), ("go", "road"), ("go", "E2"))
    offered = words(start["view"].partition("What can I pick up?")[2])
    assert f"E2 The list ✓ Ready {NEEDS} Ana. Next: E2b Lend" in offered
    assert f"E2 The list ✓ Ready {NEEDS} Ana" in words(start["view"].partition("The road, roughly in order")[2])
    assert f"E2 The list ✓ Ready {NEEDS} Ana" in words(road["view"])
    steps = [words(part) for part in re.findall(r'<div class="steps">(.*?)</div>', road["view"])]
    assert steps[1] == "E2a Read E2b Lend Next, after E1a E2c Print after E2b"
    assert [words(line) for line in for_agent(opened["panel"])[0]] == [
        'Ask its owner before you start: its next step E2b needs E1a "Dig" of E1 , which is not done.'
    ]


def test_a_ready_epic_that_nothing_holds_gives_no_reason():
    start, opened = run(road_of_two(why=""), ("go", "E2"))
    assert "E2 The list ✓ Ready Ana. Next: E2b Lend" in words(start["view"])
    assert for_agent(opened["panel"])[0] == ["It can start. Ask its owner first."]


@pytest.mark.parametrize(("state", "shown"), [("building", "Under way"), ("not ready", "Not ready")])
def test_an_epic_that_its_owner_gave_up_gives_that_reason_once_to_who_drives(state, shown):
    derived = {"state": state, "waits_on": ["driver"], "owner": "P2", "no": ["P2"], "why": "P2 says no to owning it"}
    [seen] = run(store({"E1": {"kind": "epic", "title": "The shed"}}, {"E1": derived}))
    waits = words(seen["view"].partition("What waits on whom")[2].partition("What can I pick up?")[0])
    assert waits == f"Ana: 1 E1 The shed {shown} Ben says no to owning it"


def test_a_lasting_notice_leaves_room_below_every_list_that_scrolls():
    """The notice is fixed over the page, so the last lines need room to scroll out from under it."""
    [parts] = re.findall(r"#news\.notice ~ #app :is\(([^)]*)\)\{padding-bottom:160px\}", text("app.css"))
    assert set(parts.split(",")) == {".panel", ".rail", ".start", ".sheet", ".columns", ".words"}
    page = text("index.html")
    assert page.index('id="news"') < page.index('id="app"')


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
