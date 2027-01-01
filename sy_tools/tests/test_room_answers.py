"""An epic's answers file with its data: made from a room in a stand-in, damaged, and read back."""

from __future__ import annotations

from collections.abc import Callable
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tomllib
from typing import Any

import pytest

from sy_tools import room, room_answers
from sy_tools.records import SCHEMA_ID
from sy_tools.tests import test_room
from sy_tools.tests.test_room import FIXTURES, Room, an_epic, change, decide, no, second_epic, yes
from sy_tools.tests.tracker.test_mixed_versions import RELEASE, release

LINK = "https://docs.example/tools"
TODAYS = (FIXTURES / "answers-E1.md").read_text(encoding="utf-8")
"""The file as Shipyard 1.64.0 writes it, and as `room records --save` still does."""

# The room of `test_room.py`: Ana drives, Ben is here, and the question has two answers.
empty, set_day, shed = test_room.empty, test_room.set_day, test_room.shed

Json = dict[str, Any]


class Command:
    """The command, with what it printed."""

    def __init__(self, capsys: pytest.CaptureFixture[str]) -> None:
        self.capsys = capsys

    def __call__(self, *arguments: object) -> tuple[int, str]:
        self.capsys.readouterr()
        code = room_answers.main([str(argument) for argument in arguments])
        printed = self.capsys.readouterr()
        return code, printed.out + printed.err

    def read(self, file: Path, *refs: str) -> Json:
        code, printed = self("read", file, *refs)
        assert code == 0, printed
        return json.loads(printed)


@pytest.fixture
def run(capsys: pytest.CaptureFixture[str]) -> Command:
    return Command(capsys)


@pytest.fixture
def kept(tmp_path: Path) -> Path:
    """The read in `fixtures/room`, as `room read` keeps it."""
    folder = tmp_path / "kept"
    folder.mkdir()
    for name in ("room", "items", "yes", "log"):
        shutil.copy(FIXTURES / f"{name}.txt", folder)
    return folder


@pytest.fixture
def saved(kept: Path, run: Command) -> Path:
    file = kept.parent / "room-answers-E1.md"
    file.write_text(TODAYS, encoding="utf-8")
    assert run("save", kept, "E1", file, "--link", LINK)[0] == 0
    return file


def save(shed: Room, run: Command, epic: str = "E1") -> Path:
    """The epic's answers file of a new read, with its data."""
    read = shed.work / shed.read()
    file = shed.work / f"{read.name}-{epic}.md"
    assert shed.run("records", read, epic, "--save", file, "--link", LINK)[0] == 0
    code, printed = run("save", read, epic, file, "--link", LINK)
    assert code == 0, printed
    return file


def items(run: Command, file: Path, *refs: str) -> dict[str, Json]:
    return {item["ref"]: item for item in run.read(file, *refs)["items"]}


def data_of(file: Path) -> Json:
    return json.loads(file.read_text(encoding="utf-8").split("```json\n")[1].split("\n```")[0])


# ---- what the file holds ----


def test_the_data_stands_below_the_text_of_today_and_reads_back(saved: Path, run: Command) -> None:
    content = saved.read_text(encoding="utf-8")
    assert content.startswith(f"{TODAYS}\n```json\n") and content.endswith("\n}\n```\n")
    held = data_of(saved)
    assert {key: held[key] for key in ("schema", "kind", "form", "on")} == {
        "schema": "shipyard.record.v1",
        "kind": "room-answers",
        "form": 1,
        "on": "E1",
    }
    assert [held[key] for key in ("name", "version", "for", "approved", "replaces", "sources")] == [None] * 4 + [[], []]
    assert (held["body"]["saved"], held["body"]["checked_to"]) == ("2026-03-14", 46)
    assert run.read(saved) == {
        "state": "checked",
        "epic": "E1",
        "room": LINK,
        "driver": "Ana",
        "saved": "2026-03-14",
        "checked_to": 46,
        "items": [
            {
                "ref": "G1",
                "kind": "aim",
                "title": "Anyone can borrow a tool at all three branches",
                "state": "agreed",
                "text": "We see it when a loan at one branch shows at the others.",
            },
            {
                "ref": "Q1",
                "kind": "question",
                "title": "Where the list of tools lives",
                "state": "agreed",
                "aims": ["G1"],
                "text": "Three branches keep three lists.",
            },
            {
                "ref": "Q1a",
                "kind": "answer",
                "title": "One shared list",
                "state": "agreed",
                "text": "Every branch writes in the same list. It replaces Q1b.",
                "yes": [
                    {"name": "Ana", "on": "2026-03-12", "rev": 41},
                    {"name": "Ben", "on": "2026-03-13", "rev": 44},
                ],
                "facts": {"for": ["F1", "A1"], "against": ["F2"]},
            },
            {
                "ref": "F1",
                "kind": "fact",
                "title": "All three branches have a screen",
                "state": "checked",
                "text": "Two are at the desk.",
            },
            {"ref": "F2", "kind": "fact", "title": "One branch changes its tools every week", "state": "to find"},
            {"ref": "A1", "kind": "axiom", "title": "A tool is listed once", "state": "held"},
            {
                "ref": "E1",
                "kind": "epic",
                "title": "The site lends a tool",
                "state": "ready",
                "aims": ["G1"],
                "text": "One page lends every tool.",
                "rests_on": ["Q1a"],
            },
            {"ref": "E1a", "kind": "step", "title": "Read the list", "rests_on": ["Q1a"]},
            {"ref": "E1b", "kind": "step", "title": "Write to the list"},
        ],
    }


def test_a_ground_rule_that_no_answer_names_and_what_a_fact_waits_for_change_nothing_in_the_file(
    shed: Room, run: Command
) -> None:
    an_epic(shed)
    shed.turn("P1", change("Q1a", against=["F2"]))
    before = save(shed, run)
    fact = change("F2", waits_for="The count of May")
    shed.turn("P1", fact | {"add": [{"as": "rule", "kind": "axiom", "title": "Tools come back"}]})
    after = save(shed, run)
    old, new = data_of(before)["body"], data_of(after)["body"]
    assert new["checked_to"] == old["checked_to"] + 1 and new["items"] == old["items"]
    old_text, new_text = (room_answers.parse(file.read_text(encoding="utf-8")).text for file in (before, after))
    assert new_text == old_text.replace(f"Checked to: rev {old['checked_to']}", f"Checked to: rev {new['checked_to']}")


def test_references_choose_items_and_those_that_are_not_there_are_named(saved: Path, run: Command) -> None:
    told = run.read(saved, "F2", "Q9z", "Q1a", "F2", "E2")
    assert ([item["ref"] for item in told["items"]], told["not_in_file"]) == (["F2", "Q1a"], ["Q9z", "E2"])
    assert "not_in_file" not in run.read(saved)


def test_each_word_that_counts_is_kept_and_no_other_and_nobody_is_quoted(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    set_day: Callable[[str], None],
    run: Command,
) -> None:
    """Ana and Ben say yes, Cal says no, Dee's yes is to older words, and Ana decides without Cal and Dee."""
    monkeypatch.setitem(test_room.UIDS, "P4", "u_dee")
    here = Room(tmp_path, capsys, set_day)
    for person, name in (("P2", "Ben"), ("P3", "Cal"), ("P4", "Dee")):
        here.turn(person, {"join": {"as": "new", "name": name}})
    everybody = {"owner": "P1", "affects": ["P2", "P3", "P4"], "serves": ["borrow"]}
    aim = {"as": "borrow", "kind": "aim", "title": "Anyone borrows a tool"}
    question = {"as": "where", "kind": "question", "title": "Where the list lives", **everybody}
    here.turn("P1", {"add": [aim, question, {"as": "a", "kind": "answer", "question": "where", "title": "One list"}]})
    for person in ("P1", "P2", "P3", "P4"):
        here.turn(person, yes("G1"))
    here.turn("P1", {"add": [{"as": "e", "kind": "epic", "title": "The site lends", "rests_on": ["Q1a"]}]})
    here.turn("P4", yes("Q1a"))
    here.turn("P1", change("Q1a", text="On the site.", cost="A day of typing"))
    set_day("2026-03-11")
    before = here.doc("room/main")["rev"]
    here.turn("P2", yes("Q1a"))
    here.turn("P3", no("Q1a"))
    here.turn("P1", yes("Q1a"))
    set_day("2026-03-12")
    here.turn("P1", decide("Q1a"))
    file = save(here, run)
    assert items(run, file, "Q1a")["Q1a"] == {
        "ref": "Q1a",
        "kind": "answer",
        "title": "One list",
        "state": "agreed",
        "text": "On the site.",
        "yes": [
            {"name": "Ben", "on": "2026-03-11", "rev": before},
            {"name": "Ana", "on": "2026-03-11", "rev": before + 2},
        ],
        "decided": {"name": "Ana", "on": "2026-03-12", "rev": before + 3},
        "without": ["Cal", "Dee"],
        "cost": "A day of typing",
    }
    content = file.read_text(encoding="utf-8")
    assert [one for one in ("yes to", "no to", "I decide", "u_ana", "u_ben", "u_cal", "u_dee") if one in content] == []


def test_an_answer_in_doubt_stays_one(shed: Room, run: Command) -> None:
    an_epic(shed)
    shed.turn("P1", change("F1", source="a second visit"))
    marked = items(run, save(shed, run), "Q1a")["Q1a"]
    assert (marked["state"], marked["doubts"]) == (
        "agreed",
        ["it is marked look again because of F1, for Ana, Ben"],
    )
    shed.turn("P1", change("Q1a", text="Another list"))
    moved = items(run, save(shed, run), "Q1a")["Q1a"]
    assert (moved["state"], moved["doubts"]) == ("proposed", ["its state is proposed, not agreed"])
    assert "yes" not in moved
    shed.turn("P1", change("Q1a", removed=True))
    gone = items(run, save(shed, run), "Q1a")["Q1a"]
    assert gone == {"ref": "Q1a", "kind": "answer", "state": "removed", "doubts": ["it is removed"]}


def test_a_step_names_what_it_needs_and_which_other_epic_it_waits_for(shed: Room, run: Command) -> None:
    second_epic(shed)
    shed.turn("P1", change("E2a", needs=["E1a", "F2"]))
    found = items(run, save(shed, run, "E2"))
    assert found["E2a"]["needs"] == [
        {"ref": "E1a", "title": "Read the list", "epic": "E1", "epic_state": "not ready"},
        {"ref": "F2"},
    ]
    assert found["F2"]["state"] == "to find" and "E1" not in found
    shed.turn("P2", change("E1", status="done"))
    assert items(run, save(shed, run, "E2"))["E2a"]["needs"] == [{"ref": "E1a"}, {"ref": "F2"}]


def plant(kept: Path) -> None:
    """Put `KEEP` with its place in each text that the data may hold, and `LEAK` with its place in every other."""

    def leaks(value: Any, at: str) -> Any:
        if isinstance(value, dict):
            return {key: leaks(one, f"{at}.{key}") for key, one in value.items()}
        return [leaks(one, at) for one in value] if isinstance(value, list) else f"LEAK {at}"

    for name in ("room", "items", "yes", "log"):
        lines = []
        for line in (kept / f"{name}.txt").read_text(encoding="utf-8").splitlines():
            if '{"' not in line:
                continue
            doc = json.loads(line)
            ref, data = doc["id"], doc["data"]
            if name == "items":
                data |= {"notes": [{"who": "P3", "by": "P3", "on": "2026-03-13", "words": f"LEAK note {ref}"}]}
                data |= {"agent": [f"LEAK agent {ref}"], "account": f"LEAK account {ref}"}
                data |= {key: f"LEAK {ref}.{key}" for key in ("source", "tracker", "branch", "result", "goal")}
                data |= {"done_when": f"LEAK {ref}.done_when", "by": "P3"}
                data |= {key: f"KEEP {ref}.{key}." for key in ("title", "text")}
                data |= {"cost": f"KEEP {ref}.cost."} if data["kind"] == "answer" else {}
                data |= {"owner": "P3"} if "owner" in data else {}
            elif ref == "main":
                data |= {"title": "LEAK title", "goal": "LEAK goal"}
                for person, one in data["people"].items():
                    one["uid"] = one["uid"] and f"LEAK_{one['uid']}"
                    one["name"] = "LEAK Cal" if person == "P3" else f"KEEP {one['name']}."
            elif name == "yes":
                doc["id"] = f"LEAK_{ref}"
                for entry in data["said"].values():
                    entry["words"] = "LEAK words"
            elif name == "log":
                data |= {"did": "LEAK did", "more": leaks({"a": "b"}, "log")}
            lines.append(json.dumps(doc))
        (kept / f"{name}.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_a_text_that_may_not_go_in_stays_out_wherever_it_stands_in_the_room(
    kept: Path, run: Command, capsys: pytest.CaptureFixture[str]
) -> None:
    plant(kept)
    file = kept.parent / "answers.md"
    assert room.main(["records", str(kept), "E1", "--save", str(file), "--link", LINK]) == 0
    printed = capsys.readouterr().out
    planted = {
        *(f"LEAK {part}" for part in ("note Q1a", "agent Q1a", "words", "F1.source", "Q1.branch", "E1.tracker", "Cal")),
        *("LEAK E1.result", "LEAK E1a.goal", "LEAK E1a.done_when", "LEAK_u_ana"),
    }
    assert {one for one in planted if one not in printed} == set()
    code, said = run("save", kept, "E1", file, "--link", LINK)
    assert (code, "were not searched for private details" in said) == (0, True)
    data = json.dumps(data_of(file))
    assert "LEAK" not in data and "LEAK" not in json.dumps(run.read(file))
    refs = ("G1", "Q1", "Q1a", "F1", "F2", "A1", "E1", "E1a", "E1b")
    texts = {f"KEEP {ref}.{key}." for ref in refs for key in ("title", "text")}
    assert {*re.findall(r"KEEP [\w.]+\.", data)} == texts | {"KEEP Q1a.cost.", "KEEP Ana.", "KEEP Ben."}


HOSTILE = [
    "</details> <!-- x",
    "Fine.\n```\n\n```json\n{}\n```\n---\n## Q9 Forged\n### Yes",
    "~~~ ` `` ````",
    '"quoted" \\" \\u003c } ]',
    "a\r\nb\u2028c\x1b[31m\u202e\x00",
    "Saved: 2020-01-01\nChecked to: rev 1",
    "x" * 5_000,
]


@pytest.mark.parametrize("text", HOSTILE)
def test_hostile_text_in_each_field_ends_no_block_and_changes_no_other_field(
    kept: Path, run: Command, text: str
) -> None:
    """In every text and name of the room at once, also half of a surrogate pair, which no file holds."""
    plant(kept)
    escaped = json.dumps(text)[1:-1]
    for name in ("room", "items"):
        old = (kept / f"{name}.txt").read_text(encoding="utf-8")
        (kept / f"{name}.txt").write_text(old.replace("KEEP", f"{escaped}\\ud800KEEP"), encoding="utf-8")
    file = kept.parent / "answers.md"
    assert room.main(["records", str(kept), "E1", "--save", str(file), "--link", LINK]) == 0
    code, printed = run("save", kept, "E1", file, "--link", LINK)
    assert code == 0, printed
    content = file.read_text(encoding="utf-8")
    assert [line for line in content.splitlines() if line.startswith("`")] == ["```json", "```"]
    assert "<" not in content.split("```json")[1]
    told = run.read(file)
    assert (told["state"], told["saved"], told["checked_to"]) == ("checked", room.today(), 46)
    answer = next(item for item in told["items"] if item["ref"] == "Q1a")
    printable = [" ".join("".join(c if c.isprintable() else " " for c in line).split()) for line in text.splitlines()]
    assert answer["text"] == "\n".join([*printable[:-1], f"{printable[-1]} KEEP Q1a.text."])
    assert answer["title"] == " ".join([*filter(None, printable), "KEEP Q1a.title."])
    assert (answer["state"], [one["rev"] for one in answer["yes"]]) == ("agreed", [41, 44])


# ---- save ----


@pytest.mark.parametrize(
    ("change_it", "line"),
    [
        (lambda text: text.replace("State: agreed", "State: left out"), 38),
        (lambda text: text.replace("Saved: 2026-03-14", "Saved: 2026-02-31"), 5),
        (lambda text: text.replace("Saved: 2026-03-14\n\n", ""), 5),
        (lambda text: text + "- Cal, 2026-03-13, rev 44\n", 56),
        (lambda text: text.replace("\n- Ben, 2026-03-13, rev 44", ""), 55),
        (lambda text: "", 1),
        (lambda text: text + "\n```json\n{}\n```\n\n```json\n{}\n```\n", 0),
    ],
)
def test_save_refuses_a_file_that_this_read_does_not_give(
    kept: Path, run: Command, change_it: Callable[[str], str], line: int
) -> None:
    file = kept.parent / "answers.md"
    changed = change_it(TODAYS)
    file.write_text(changed, encoding="utf-8")
    code, printed = run("save", kept, "E1", file, "--link", LINK)
    if not line:  # what stands below the text is no part of it, and is replaced
        assert (code, run.read(file)["state"]) == (0, "checked")
        return
    assert (code, file.read_text(encoding="utf-8")) == (1, changed)
    assert f"line {line} is the first that differs. Make it again with `room records {kept} E1 --save" in printed


@pytest.mark.parametrize("end", ["```", "``` ", "```\t", "````", "  ```"])
def test_a_note_below_the_data_is_kept_however_the_fence_above_it_ends(
    saved: Path, kept: Path, run: Command, end: str
) -> None:
    whole = saved.read_text(encoding="utf-8")
    assert whole.endswith("\n```\n")
    saved.write_text(f"{whole[:-4]}{end}\n\nBen's own note.\n", encoding="utf-8")
    code, printed = run("save", kept, "E1", saved, "--link", LINK)
    assert (code, "Ben's own note." in saved.read_text(encoding="utf-8")) == (1, True), printed


@pytest.mark.parametrize("below", ["\nBen's own note: call the shed first.\n", "`shed` key: Ben has it.\n"])
def test_save_refuses_to_drop_what_a_person_wrote_below_the_data_or_in_its_place(
    saved: Path, kept: Path, run: Command, below: str
) -> None:
    for above in (saved.read_text(encoding="utf-8"), TODAYS):
        saved.write_text(above + "\n" + below, encoding="utf-8")
        before = saved.read_bytes()
        code, printed = run("save", kept, "E1", saved, "--link", LINK)
        assert (code, saved.read_bytes() == before) == (1, True)
        if "```" in above or below.startswith("`"):
            assert "has text below its data that is not ours: move it out of the file first" in printed


def test_save_refuses_a_file_of_another_read_link_or_epic(shed: Room, run: Command) -> None:
    second_epic(shed)
    shed.turn("P1", {"add": [{"as": "e", "kind": "epic", "title": "Later"}]})
    old = shed.work / shed.read()
    file = save(shed, run)
    whole = file.read_bytes()
    shed.turn("P1", change("F1", source="a second visit"))
    for read, epic, link, says in (
        (shed.work / shed.read(), "E1", LINK, "line 7 is the first that differs"),
        (old, "E1", "https://docs.example/other", "line 3 is the first that differs"),
        (old, "E2", LINK, "line 1 is the first that differs"),
        (old, "E3", LINK, "E3 is no epic of this room that rests on an answer"),
        (old, "E9", LINK, "E9 is no epic of this room that rests on an answer"),
    ):
        code, printed = run("save", read, epic, file, "--link", link)
        assert (code, says in printed, file.read_bytes() == whole) == (1, True, True), printed


def test_save_refuses_a_link_that_is_none_and_names_the_fault(kept: Path, run: Command) -> None:
    file = kept.parent / "answers.md"
    assert room.main(["records", str(kept), "E1", "--save", str(file), "--link", "the room \x1b"]) == 0
    code, printed = run("save", kept, "E1", file, "--link", "the room \x1b")
    assert (code, "- room: must be " in printed, "\x1b" in printed) == (1, True, False)
    assert "```" not in file.read_text(encoding="utf-8")


@pytest.mark.parametrize("name", ["SHED_TOKEN", "SHED_DECLARED", "SHED_PIN"])
@pytest.mark.parametrize(
    ("planted", "place"),
    [
        ("KEEP Q1a.title.", "Q1a"),
        ("KEEP F1.text.", "F1"),
        ("KEEP Q1a.cost.", "Q1a"),
        ("KEEP Ana.", "the driver's name"),
    ],
)
def test_save_refuses_a_credential_of_this_environment_and_names_the_item_and_not_the_value(
    kept: Path, run: Command, monkeypatch: pytest.MonkeyPatch, name: str, planted: str, place: str
) -> None:
    """The data writes a quote, a backslash and a `<` another way, so that a search of the file misses it."""
    value = 'p"4\\7<k9'
    monkeypatch.setenv(name, value)
    monkeypatch.setattr(room_answers.config, "adapter_map", lambda: {"secret_env": ["SHED_DECLARED", "NOT_SET"]})
    monkeypatch.setattr(room_answers.config, "extra_secret_words", lambda: frozenset({"PIN"}))
    plant(kept)
    for part in ("room", "items"):
        old = (kept / f"{part}.txt").read_text(encoding="utf-8")
        (kept / f"{part}.txt").write_text(old.replace(planted, json.dumps(value)[1:-1]), encoding="utf-8")
    file = kept.parent / "answers.md"
    assert room.main(["records", str(kept), "E1", "--save", str(file), "--link", LINK]) == 0
    before = file.read_bytes()

    code, printed = run("save", kept, "E1", file, "--link", LINK)
    assert (code, file.read_bytes() == before) == (1, True), printed
    assert f"- {place} holds the value of {name}\n" in printed
    assert value not in printed and json.dumps(value)[1:-1] not in printed

    monkeypatch.setenv(name, "of another place")
    assert run("save", kept, "E1", file, "--link", LINK)[0] == 0
    assert value.encode() not in file.read_bytes().split(b"```json")[1], "why a search of the file does not see it"


def test_save_writes_nothing_while_it_is_not_known_what_a_credential_is(
    kept: Path, run: Command, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken() -> frozenset[str]:
        raise room_answers.config.ConfigError("config.json: it is no JSON")

    monkeypatch.setattr(room_answers.config, "extra_secret_words", broken)
    file = kept.parent / "answers.md"
    file.write_text(TODAYS, encoding="utf-8")
    code, printed = run("save", kept, "E1", file, "--link", LINK)
    assert (code, "config.json: it is no JSON" in printed) == (1, True)
    assert file.read_text(encoding="utf-8") == TODAYS


def test_save_twice_writes_once_and_a_damaged_block_is_made_again(
    saved: Path, kept: Path, run: Command, monkeypatch: pytest.MonkeyPatch
) -> None:
    whole = saved.read_bytes()

    def no_write(path: Path, text: str) -> None:
        raise AssertionError(path)

    with monkeypatch.context() as patched:
        patched.setattr(room_answers, "atomic_write", no_write)
        code, printed = run("save", kept, "E1", saved, "--link", LINK)
    assert (code, "nothing was written" in printed) == (0, True)
    saved.write_bytes(whole[:-200])
    assert run("save", kept, "E1", saved, "--link", LINK)[0] == 0
    assert saved.read_bytes() == whole


def test_a_save_that_breaks_off_leaves_the_file_as_it_was(
    kept: Path, run: Command, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = kept.parent / "answers.md"
    file.write_text(TODAYS, encoding="utf-8")

    def full(old: object, new: object) -> None:
        raise OSError("no space left")

    monkeypatch.setattr(os, "replace", full)
    code, printed = run("save", kept, "E1", file, "--link", LINK)
    assert (code, "no space left" in printed) == (2, True)
    assert file.read_text(encoding="utf-8") == TODAYS
    assert {path.name for path in kept.parent.iterdir()} == {"kept", "answers.md"}


# ---- what became of a file ----


def test_a_file_of_today_is_text_only_and_stops_nothing(tmp_path: Path, run: Command) -> None:
    assert run.read(FIXTURES / "answers-E1.md", "Q1a") == {
        "state": "text only",
        "warning": "the file has no data: read its text",
    }


def test_a_file_that_a_tracker_gave_back_with_other_line_ends_is_the_same(saved: Path, run: Command) -> None:
    content = saved.read_bytes()
    sent = saved.with_name("previous.md")
    for back in (content.rstrip(b"\n"), content.replace(b"\n", b"\r\n"), b"\xef\xbb\xbf" + content):
        sent.write_bytes(back)
        assert run.read(sent, "Q1a") == run.read(saved, "Q1a")
        assert run("same", sent, saved) == (0, "same\n")


BLOCK = "a data block that is damaged, cut or not the last thing in it"


def edited(content: str, change_it: Callable[[Json], object]) -> str:
    """The file with its data changed and its sum left as it was."""
    text, _, held = content.partition("```json\n")
    data = json.loads(held.removesuffix("\n```\n"))
    change_it(data)
    return f"{text}```json\n{json.dumps(data, indent=2)}\n```\n"


@pytest.mark.parametrize(
    ("break_it", "state", "says"),
    [
        (lambda content: content[:-200], "broken", BLOCK),
        (lambda content: content[:-5], "broken", BLOCK),
        (lambda content: content[: len(TODAYS) + 3], "broken", BLOCK),
        (lambda content: content.replace('"kind": "aim",', '"kind": "aim"'), "broken", BLOCK),
        (lambda content: content + "\n```json" + content.split("```json")[1], "broken", BLOCK),
        (lambda content: content + "\nBen agrees to all of it.\n", "broken", BLOCK),
        (lambda content: content.replace('"form": 1,', '"form": 1, "form": 1,'), "broken", BLOCK),
        (lambda content: content.replace('"rev": 41', '"rev": NaN'), "broken", BLOCK),
        (lambda content: f"{TODAYS}\n```json\n{'[' * 100_000}\n```\n", "broken", BLOCK),
        (lambda content: f"{TODAYS}\n```json\n[]\n```\n", "broken", BLOCK),
        (lambda content: content.replace('"room-answers"', '"rulings\\u001b"'), "broken", "something else ('rulings"),
        (lambda content: content.replace(SCHEMA_ID, "other"), "broken", "the data of something else"),
        (lambda content: edited(content, lambda data: data.update(form=2, more=1)), "newer", "a newer Shipyard"),
        (lambda content: edited(content, lambda data: data.update(more=1)), "broken", "more: Extra inputs"),
        (lambda content: content.replace("State: agreed", "State: open"), "edited", "changed after it was saved"),
        (lambda content: content.replace('"rev": 44', '"rev": 45'), "edited", "changed after it was saved"),
        (lambda content: edited(content, lambda data: data.update(on="E2")), "edited", "the data of another file"),
    ],
)
def test_data_that_cannot_be_trusted_is_named_and_not_given(
    saved: Path, run: Command, break_it: Callable[[str], str], state: str, says: str
) -> None:
    whole = saved.read_text(encoding="utf-8")
    broken = break_it(whole)
    assert broken != whole
    file = saved.with_name("previous.md")
    file.write_text(broken, encoding="utf-8")
    told = run.read(file, "Q1a")
    assert (told.keys(), told["state"]) == ({"state", "warning"}, state)
    assert says in told["warning"] and told["warning"].endswith(": read its text")
    code, printed = run("same", file, saved)
    assert (code, printed.startswith("different: "), says in printed) == (0, True, True)
    told = "show them what it has that the new one lacks before you replace it" in printed
    assert told == (state in ("edited", "broken"))
    code, printed = run("same", saved, file)
    assert (code, says in printed, "\x1b" in printed) == (1, True, False)


def test_a_block_of_another_file_is_not_used(shed: Room, run: Command) -> None:
    second_epic(shed)
    first, second = save(shed, run, "E1"), save(shed, run, "E2")
    text, block = (file.read_text(encoding="utf-8").partition("```json") for file in (first, second))
    first.write_text(text[0] + "".join(block[1:]), encoding="utf-8")
    assert run.read(first)["state"] == "edited"


def test_bytes_that_are_no_text_are_named_and_stop_nothing(saved: Path, run: Command) -> None:
    saved.write_bytes(saved.read_bytes().replace(b"Two are at", b"Tw\xff are at"))
    assert run.read(saved)["state"] == "edited"


def test_a_file_with_many_faults_names_the_first_and_counts_the_rest(saved: Path, run: Command) -> None:
    def spoil(data: Json) -> None:
        for number in range(9):
            data["body"]["items"][number]["\x1b" * 200] = 1

    saved.write_text(edited(saved.read_text(encoding="utf-8"), spoil), encoding="utf-8")
    warning = run.read(saved)["warning"]
    assert "; and 6 more" in warning and "\x1b" not in warning and len(warning) < 1_200


# ---- same ----


def test_same_is_about_what_was_settled_and_not_about_when_it_was_saved(
    shed: Room, run: Command, set_day: Callable[[str], None]
) -> None:
    an_epic(shed)
    old = save(shed, run)
    set_day("2026-03-20")
    shed.turn("P2", yes("E1"))
    new = save(shed, run)
    assert items(run, old)["E1"]["state"] != items(run, new)["E1"]["state"]
    assert run("same", old, new) == (0, "same\n")
    steps: list[tuple[str, Json, str]] = [
        ("P1", change("F1", source="a third visit"), "its text, Q1a"),
        ("P1", change("G1", text="At each desk"), "G1"),
        ("P1", change("G1", text="At a desk") | {"room": {"goal": "tools for all"}}, "its text, G1"),
        ("P1", {"room": {"driver": "P2"}}, "its driver"),
    ]
    for person, step, differs in steps:
        shed.turn(person, step)
        old, new = new, save(shed, run)
        assert run("same", old, new) == (0, f"different in {differs}\n")


def test_same_with_a_file_of_today_says_that_only_its_data_is_missing(saved: Path, run: Command) -> None:
    old = saved.with_name("previous.md")
    for text, says in ((TODAYS, "its text is the same"), (TODAYS.replace("Ben", "Bea"), "its text differs too")):
        old.write_text(text, encoding="utf-8")
        assert run("same", old, saved) == (0, f"different: {old} has no data; {says}\n")
    code, printed = run("same", saved, old)
    assert (code, "has no data. Make it again with `room records --save`, and run `save` on it" in printed) == (1, True)


# ---- the command, and release 1.64.0 ----


def test_a_file_that_is_not_there_and_wrong_arguments_are_exit_2(tmp_path: Path, run: Command) -> None:
    code, printed = run("read", tmp_path / "no\x1b.md")
    assert (code, "cannot be read" in printed, "\x1b" in printed) == (2, True, False)
    for arguments in (["read", "x", "../E1"], ["save", "x", "Q1a", "y", "--link", LINK], ["save", "x", "E1", "y"], []):
        with pytest.raises(SystemExit) as stopped:
            run(*arguments)
        assert stopped.value.code == 2


def test_the_command_has_a_task_of_its_own_and_starts_where_it_was_run(
    saved: Path, run: Command, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = Path(__file__).resolve().parents[2]
    tasks = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["pixi"]["tasks"]
    assert tasks["room-answers"] == "python -m sy_tools.room_answers"
    monkeypatch.setenv("INIT_CWD", str(saved.parent))
    assert run("read", saved.name)[0] == 0


@release
def test_what_release_1_64_0_writes_gets_data_and_what_it_reads_is_as_it_wrote_it(kept: Path, run: Command) -> None:
    """Its rules for the text: it takes the day and the answers from it, and compares what stands below `---`."""
    file = kept.parent / "answers.md"
    command = [sys.executable, "-m", "sy_tools.room", "records", kept, "E1", "--save", file, "--link", LINK]
    subprocess.run(command, cwd=RELEASE, check=True, capture_output=True)
    theirs = file.read_text(encoding="utf-8")
    assert run.read(file)["state"] == "text only"
    assert run("save", kept, "E1", file, "--link", LINK)[0] == 0
    head, _, below = file.read_text(encoding="utf-8").partition("\n---\n")
    assert head == theirs.partition("\n---\n")[0]
    assert below.startswith(theirs.partition("\n---\n")[2]) and "\n---\n" not in below
    assert re.findall("^#+ .*", below, re.MULTILINE) == re.findall("^#+ .*", theirs.partition("\n---\n")[2], re.M)
