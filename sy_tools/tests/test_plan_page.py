"""The plan as data: what `plan-page` refuses, what it takes, and the comment and the page that it makes."""

from __future__ import annotations

from copy import deepcopy
import io
from itertools import pairwise
import json
from pathlib import Path
import re
from typing import Any

from marklas import to_adf
import pytest

from sy_tools import plan_page

FIXTURES = Path(__file__).parent / "fixtures" / "plan_page"
PAGE_URL = "https://pages.example.com/shed"
GONE = object()

Json = dict[str, Any]


def ticket(ref: str) -> str:
    return f"https://tracker.example.com/{ref}"


# One task of each sort that the rules tell apart: done, ready, the layer above it, and a spike beside it.
SMALL: Json = {
    "epic": {"id": "SHOP-9", "title": "Lend a tool", "url": ticket("SHOP-9"), "goal": "Nobody buys a drill twice."},
    "checkpoint": 2,
    "date": "2026-12-31",
    "by": "Ana",
    "page": {"url": PAGE_URL, "by": "Ana", "updated": True},
    "tasks": [
        {"id": "SHOP-1", "title": "List the tools", "state": "done", "url": ticket("SHOP-1")},
        {
            "id": "SHOP-2",
            "title": "Ask for a tool",
            "state": "ready",
            "url": ticket("SHOP-2"),
            "outcome": "A neighbour can ask.",
            "needs": ["SHOP-1"],
            "next": "/sy:ship SHOP-2",
        },
        {
            "id": "SHOP-3",
            "title": "Bring it back",
            "state": "backlog",
            "url": ticket("SHOP-3"),
            "outcome": "The tool is home again.",
            "needs": ["SHOP-2"],
            "next": "/sy:spec SHOP-3",
        },
        {
            "id": "SHOP-4",
            "title": "Who pays for a broken tool?",
            "state": "ready-to-spec",
            "url": ticket("SHOP-4"),
            "kind": "spike",
            "outcome": "A rule that all accept.",
            "question": "What do the neighbours find fair?",
            "next": "/sy:spike SHOP-4",
        },
    ],
    "critical": ["SHOP-1", "SHOP-2", "SHOP-3"],
    "stacks": [["SHOP-2", "SHOP-3"]],
    "together": [["SHOP-2", "SHOP-4"]],
}


def new_task(ref: str, state: str, **more: Any) -> Json:
    return {"id": ref, "title": "One more", "state": state, "outcome": "It is there.", "url": ticket(ref)} | more


def small(change: Json) -> Json:
    """The small plan with fields replaced: a task's by its id, new tasks under `more`, any other at the top."""
    plan = deepcopy(SMALL)
    tasks = {task["id"]: task for task in plan["tasks"]}
    for name, value in change.items():
        if name == "more":
            plan["tasks"] += value
            continue
        target, fields = (tasks[name], value) if name in tasks else (plan, {name: value})
        target.update(fields)
    if isinstance(plan["tasks"], list):
        plan["tasks"] = [_left(task) if isinstance(task, dict) else task for task in plan["tasks"]]
    return _left(plan)


def _left(fields: Json) -> Json:
    return {name: value for name, value in fields.items() if value is not GONE}


class Command:
    """The command in a folder of its own, with a page of one line a file."""

    def __init__(self, path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.path, self.out, self.capsys = path, path / "out", capsys

    def make(self, plan: object, *more: str, most: int = 5) -> tuple[int, str]:
        file = self.path / "plan.json"
        file.write_text(json.dumps(plan), encoding="utf-8")
        return self.run("make", str(file), "--out", str(self.out), "--max-active", str(most), *more)

    def run(self, *arguments: str) -> tuple[int, str]:
        self.capsys.readouterr()
        code = plan_page.main([*arguments])
        printed = self.capsys.readouterr()
        return code, printed.out + printed.err

    def refused(self, plan: object, *more: str, most: int = 5) -> list[str]:
        code, printed = self.make(plan, *more, most=most)
        first, *faults = printed.splitlines()
        assert (code, first, self.out.exists()) == (1, "Refused, and nothing was written:", False)
        return [fault.removeprefix("- ") for fault in faults]

    def checkpoint(self, plan: object, most: int = 5) -> str:
        code, printed = self.make(plan, most=most)
        assert code == 0, printed
        return (self.out / "checkpoint.md").read_text(encoding="utf-8")

    def written(self) -> list[str]:
        return sorted(str(file.relative_to(self.out)) for file in self.out.rglob("*") if file.is_file())


@pytest.fixture
def command(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> Command:
    page = tmp_path / "source"
    page.mkdir()
    for name, text in (("index.html", "<p>a plan</p>\n"), ("app.css", "p{color:red}\n"), ("app.js", "PLAN;\n")):
        (page / name).write_text(text, encoding="utf-8")
    monkeypatch.setattr(plan_page, "PAGE", page)
    return Command(tmp_path, capsys)


def read(name: str) -> Json:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


# ---- what is refused ----

FORM = [
    ({"colour": "red"}, 'the plan: "colour" is no field here: leave it out, or use one that `plan-page --help` names'),
    (
        {"SHOP-2": {"nxt": "x"}},
        'SHOP-2: "nxt" is no field here: leave it out, or use one that `plan-page --help` names',
    ),
    ({"epic": {"id": "SHOP-9", "title": "Lend", "url": ticket("SHOP-9")}}, "SHOP-9: goal is missing: add it"),
    ({"checkpoint": GONE}, "the plan: checkpoint is missing: add it"),
    ({"checkpoint": "2"}, "the plan: checkpoint is no number of a checkpoint: write 1 or more, without quotes"),
    ({"checkpoint": 0}, "the plan: checkpoint is no number of a checkpoint: write 1 or more, without quotes"),
    ({"checkpoint": True}, "the plan: checkpoint is no number of a checkpoint: write 1 or more, without quotes"),
    ({"date": "31 December"}, "the plan: date is no day: write it as YYYY-MM-DD"),
    ({"by": " "}, "the plan: by is empty: write it, or leave it out"),
    ({"page": {"url": PAGE_URL, "by": "Ana"}}, "the plan: page: updated is missing: add it"),
    (
        {"page": {"url": PAGE_URL, "by": "Ana", "updated": "no"}},
        "the plan: page: updated is neither true nor false: write one of them, without quotes",
    ),
    ({"room": PAGE_URL}, "the plan: room is no object: write its fields in { }"),
    (
        {"room": {"url": PAGE_URL, "epic": "E1", "answers": [{"ref": "Q1a"}]}},
        "the plan: room: answers, number 1: title is missing: add it",
    ),
    ({"changed": "All of it"}, "the plan: changed is no list: write it in [ ]"),
    ({"changed": ["One", "Two\nthree"]}, "the plan: changed, number 2 has a line break: write it on one line"),
    ({"phases": [{"title": "Lend"}]}, "the plan: phases, number 1: state is missing: add it"),
    ({"SHOP-2": {"title": GONE}}, "SHOP-2: title is missing: add it"),
    ({"SHOP-2": {"title": 7}}, "SHOP-2: title is no text: write it as one"),
    ({"SHOP-2": {"outcome": ""}}, "SHOP-2: outcome is empty: write it, or leave it out"),
    ({"SHOP-2": {"outcome": GONE}}, "SHOP-2: outcome is missing: say what is there when it is done"),
    ({"SHOP-2": {"url": GONE}}, "SHOP-2: url is missing: add the link to its ticket"),
    ({"SHOP-4": {"question": GONE}}, "SHOP-4: question is missing: say what the spike answers"),
    (
        {"SHOP-2": {"state": "doing"}},
        'SHOP-2: state is "doing": write one of backlog, ready-to-spec, ready, in-progress, ready or in progress,'
        " in-review, done, not cut yet",
    ),
    ({"SHOP-2": {"kind": "story"}}, 'SHOP-2: kind is "story": write one of task, bug, spike, report'),
    (
        {"more": [new_task("later-1", "not cut yet")]},
        "later-1 is not cut yet and has url: leave url out, or give the state of its ticket",
    ),
    (
        {"outside": [{"id": "PAY-1", "title": "Pay", "state": "ready"}]},
        "PAY-1: url is missing: add the link to its ticket",
    ),
]
LINKS = ["http://a.example.com", "https://", "https://a.example.com/<b>", 'https://a.example.com/"', "https://a b"]
FORM += [
    (
        {"SHOP-2": {"pr": link}},
        "SHOP-2: pr is no link: write it from https:// on, with no space, quote, < or > in it",
    )
    for link in (*LINKS, "https://a.example.com/'", "https://a.example.com/\u202e", 5)
]
NAMES = [
    ({"more": [new_task("shop-2", "in-progress")]}, "SHOP-2, shop-2: one id twice: keep one entry, or correct the id"),
    (
        {"more": [new_task(ref, "in-progress") for ref in ("41", "#41")]},
        "41, #41: one id twice: keep one entry, or correct the id",
    ),
    (
        {"outside": [{"id": "SHOP-4", "title": "Pay", "state": "done", "url": ticket("SHOP-4")}]},
        "SHOP-4, SHOP-4: one id twice: keep one entry, or correct the id",
    ),
    (
        {"SHOP-1": {"needs": ["SHOP-7"]}},
        "SHOP-1: needs names SHOP-7, which is in neither tasks nor outside: correct the id, or add that work",
    ),
    (
        {"more": [new_task("SHOP-5", "backlog", needs=["SHOP-7", "SHOP-2"])], "critical": ["SHOP-2", "SHOP-5"]},
        "SHOP-5: needs names SHOP-7, which is in neither tasks nor outside: correct the id, or add that work",
    ),
    (
        {"critical": ["SHOP-1", "SHOP-7", "SHOP-2"]},
        "critical names SHOP-7, which is not in tasks: correct the id, or take it out",
    ),
    (
        {"stacks": [["SHOP-2", "SHOP-3"], ["SHOP-1", "SHOP-7", "SHOP-2"]]},
        "stacks names SHOP-7, which is not in tasks: correct the id, or take it out",
    ),
    (
        {"together": [["SHOP-4", "SHOP-7"]]},
        "together names SHOP-7, which is not in tasks: correct the id, or take it out",
    ),
]
ORDER = [
    ({"SHOP-1": {"needs": ["SHOP-1"]}}, "SHOP-1 needs itself: take it out of its needs"),
    (
        {
            "more": [
                new_task("SHOP-5", "in-progress", needs=["SHOP-6"]),
                new_task("SHOP-6", "backlog", needs=["SHOP-5"]),
            ]
        },
        "SHOP-5 waits for SHOP-6 waits for SHOP-5, a circle: take one of these out of needs",
    ),
    (
        {"critical": ["SHOP-2", "SHOP-4"]},
        "critical: SHOP-4 does not wait for SHOP-2, the one before it: add that to its needs, or correct the path",
    ),
    (
        {"stacks": [["SHOP-2", "SHOP-3"], ["SHOP-2", "SHOP-4"]]},
        "stacks: SHOP-4 does not need SHOP-2, the layer below it: add that to its needs, or correct the stack",
    ),
    (
        {"together": [["SHOP-2", "SHOP-3"]]},
        "together: SHOP-3 waits for SHOP-2: take one of them out of this list",
    ),
]
NEXT = [
    ({"SHOP-2": {"next": GONE}}, "SHOP-2 can start and has neither next nor person: add the command, or who does it"),
    ({"SHOP-4": {"next": GONE}}, "SHOP-4 can start and has neither next nor person: add the command, or who does it"),
    # The layer above an open one can start as well.
    ({"SHOP-3": {"next": GONE}}, "SHOP-3 can start and has neither next nor person: add the command, or who does it"),
    # On a done layer it starts like any other task, and waits for whatever else is open.
    (
        {"SHOP-2": {"state": "done", "next": GONE}, "SHOP-3": {"next": GONE}},
        "SHOP-3 can start and has neither next nor person: add the command, or who does it",
    ),
    (
        {"SHOP-2": {"state": "done", "next": GONE}, "SHOP-3": {"needs": ["SHOP-2", "SHOP-4"]}},
        "SHOP-3 cannot start before SHOP-4 and has next: leave next out",
    ),
    (
        {"SHOP-2": {"state": "in-review"}},
        "SHOP-2 is in review and has neither pr nor person: add the link, or who reviews it",
    ),
    ({"SHOP-4": {"held": "Rain"}}, "SHOP-4 is held and has next: leave next out until its trigger is met"),
    ({"SHOP-1": {"next": "/sy:ship SHOP-1"}}, "SHOP-1 is done and has next: leave next out"),
    ({"SHOP-1": {"held": "Rain"}}, "SHOP-1 is done and has held: leave held out"),
    (
        {"more": [new_task("later-1", "not cut yet", url=GONE, next="/sy:spec later-1")]},
        "later-1 is not cut yet and has next: leave next out",
    ),
    ({"stacks": []}, "SHOP-3 cannot start before SHOP-2 and has next: leave next out"),
    (
        {"SHOP-4": {"next": "sy:spike SHOP-4"}},
        "SHOP-4: next does not start with /sy:: write the command alone, and what a person does in person",
    ),
    ({"SHOP-4": {"next": "/sy:spike"}}, "SHOP-4: next does not name SHOP-4: write the id in the command"),
    ({"SHOP-4": {"next": "/sy:spike SHOP-41"}}, "SHOP-4: next does not name SHOP-4: write the id in the command"),
]
DRAFTS = [
    (
        {"SHOP-2": {"title": "Ask, as in new-1."}},
        "SHOP-2: title still says new-1: create that ticket and write its real id",
    ),
    (
        {"changed": ["new-12 is new"]},
        "the plan: changed, number 1 still says new-12: create that ticket and write its real id",
    ),
    (
        {"more": [new_task("new-1", "in-progress", url=GONE)]},
        "new-1: id still says new-1: create that ticket and write its real id",
    ),
]


@pytest.mark.parametrize(("change", "fault"), [*FORM, *NAMES, *ORDER, *NEXT, *DRAFTS])
def test_a_plan_with_one_fault_is_refused_for_it_alone(command: Command, change: Json, fault: str) -> None:
    assert command.refused(small(change)) == [fault]


def test_a_plan_with_no_task_or_no_object_is_refused(command: Command) -> None:
    empty = small({"tasks": [], "critical": [], "stacks": [], "together": []})
    assert command.refused(empty) == ["tasks is empty: add at least one task"]
    assert command.refused([]) == ["the plan is no object: write its fields in { }"]
    assert command.refused(small({"tasks": [*SMALL["tasks"], "SHOP-5"]})) == [
        "the plan: tasks, number 5 is no object: write its fields in { }"
    ]


def test_tasks_with_an_empty_id_are_named_by_their_place(command: Command) -> None:
    unnamed = [new_task("SHOP-5", "in-progress") | {"id": " "} for _ in range(2)]
    assert command.refused(small({"more": unnamed})) == [
        "the plan: tasks, number 5: id is empty: write it, or leave it out",
        "the plan: tasks, number 6: id is empty: write it, or leave it out",
    ]


def test_more_active_tasks_than_the_cap_are_refused_while_one_can_go_back(command: Command) -> None:
    plan = small({"more": [new_task("SHOP-5", "in-progress"), new_task("SHOP-6", "ready or in progress")]})
    assert command.refused(plan, most=3) == [
        "4 tasks are active and the cap is 3: put 1 of SHOP-2, SHOP-4 back in backlog, held until another is done"
    ]
    assert command.make(plan, most=4)[0] == 0


def test_all_faults_are_named_at_once(command: Command) -> None:
    plan = small(
        {
            "date": "today",
            "SHOP-2": {"state": "ready", "next": "/sy:ship"},
            "SHOP-4": {"kind": "story", "next": GONE},
            "critical": ["SHOP-8"],
        }
    )
    assert command.refused(plan, most=1) == [
        "the plan: date is no day: write it as YYYY-MM-DD",
        'SHOP-4: kind is "story": write one of task, bug, spike, report',
        "critical names SHOP-8, which is not in tasks: correct the id, or take it out",
        "2 tasks are active and the cap is 1: put 1 of SHOP-2, SHOP-4 back in backlog, held until another is done",
        "SHOP-2: next does not name SHOP-2: write the id in the command",
        "SHOP-4 can start and has neither next nor person: add the command, or who does it",
    ]


@pytest.mark.parametrize("wrong", [None, 5, "x", [5], {"id": []}, [{"id": 5, "state": []}], [[["x"]]]])
@pytest.mark.parametrize("name", ["epic", "tasks", "outside", "critical", "stacks", "together", "page", "phases"])
def test_a_value_of_any_wrong_shape_is_a_fault_and_no_crash(command: Command, name: str, wrong: object) -> None:
    assert command.refused(small({name: wrong}))


# ---- what is true, and so must pass ----

TRUE = {
    "a blocker outside the epic": {
        "outside": [{"id": "PAY-1", "title": "Pay", "state": "in-progress", "url": ticket("PAY-1")}],
        "SHOP-4": {"needs": ["PAY-1"], "state": "backlog", "next": GONE},
    },
    "a step of another epic that has no ticket": {
        "outside": [{"id": "E3a", "title": "Pay", "state": "not cut yet"}],
        "SHOP-4": {"needs": ["E3a"], "state": "backlog", "next": GONE},
    },
    "a task in review with only a PR": {
        "SHOP-2": {"state": "in-review", "next": GONE, "pr": "https://code.example.com/7"}
    },
    "a task in review with only a person": {"SHOP-2": {"state": "in-review", "next": GONE, "person": "Ben reads it"}},
    "running tasks with no command": {
        "SHOP-2": {"state": "in-progress", "next": GONE},
        "SHOP-4": {"state": "ready or in progress", "next": GONE},
    },
    "a step that only a person can do": {"SHOP-4": {"next": GONE, "person": "Ben asks the neighbours"}},
    "a done spike with no question": {"SHOP-4": {"state": "done", "question": GONE, "outcome": GONE, "next": GONE}},
    "a stack whose merged layers have no needs": {
        "more": [new_task("SHOP-5", "done"), new_task("SHOP-6", "in-progress", needs=["SHOP-5"])],
        "stacks": [["SHOP-2", "SHOP-3"], ["SHOP-1", "SHOP-5", "SHOP-6"]],
        "critical": ["SHOP-1", "SHOP-5", "SHOP-6"],
    },
    "a layer and a next step that no longer name the merged work before them": {
        "stacks": [["SHOP-2", "SHOP-3"], ["SHOP-1", "SHOP-4"]],
        "critical": ["SHOP-1", "SHOP-4"],
    },
    "a layer that landed before the one below it": {
        "SHOP-4": {"state": "done", "next": GONE},
        "stacks": [["SHOP-2", "SHOP-3"], ["SHOP-2", "SHOP-4"]],
        "critical": ["SHOP-2", "SHOP-4"],
    },
    "a third layer that waits for the bottom one": {
        "more": [new_task("SHOP-5", "backlog", needs=["SHOP-3"])],
        "stacks": [["SHOP-2", "SHOP-3", "SHOP-5"]],
    },
    "a layer above one that is held": {
        "SHOP-2": {"held": "The shed has a roof", "next": GONE},
        "SHOP-3": {"next": GONE},
    },
    "tasks specced early, behind an open blocker": {
        "more": [
            new_task("SHOP-5", "ready", needs=["SHOP-4"]),
            new_task("SHOP-6", "ready-to-spec", needs=["SHOP-4"], next="/sy:spec SHOP-6"),
        ]
    },
    "a first plan without lists": {"critical": GONE, "stacks": GONE, "together": [], "SHOP-3": {"next": GONE}},
    "work that is not cut yet and waits for nothing": {"more": [new_task("later-1", "not cut yet", url=GONE)]},
    "a critical path that skips a task between": {"critical": ["SHOP-1", "SHOP-3"]},
    "two that only a done task joins": {
        "SHOP-1": {"needs": ["SHOP-4"]},
        "together": [["SHOP-2", "SHOP-4"]],
    },
    "work of the same time of which a part is done": {"together": [["SHOP-1", "SHOP-2", "SHOP-4"]]},
    "a critical path that skips an open task between": {
        "more": [new_task("SHOP-5", "backlog", needs=["SHOP-3"])],
        "critical": ["SHOP-2", "SHOP-5"],
    },
    "a project whose key is NEW": {
        "more": [new_task("NEW-41", "backlog", next="/sy:spec NEW-41")],
        "changed": ["Move to the New-2 API"],
    },
    "words that hold new but no draft's id": {"changed": ["The brand-new-1 and new-10x drills"]},
    "an emoji of several signs": {"changed": ["Ana \U0001f469\u200d\U0001f527 mends"]},
}


@pytest.mark.parametrize("change", TRUE.values(), ids=TRUE.keys())
def test_a_true_plan_passes(command: Command, change: Json) -> None:
    code, printed = command.make(small(change))
    assert code == 0, printed


def test_work_that_runs_above_the_cap_passes(command: Command) -> None:
    running = [new_task(f"SHOP-{number}", "in-progress") for number in (5, 6, 7)]
    plan = small({"tasks": running, "critical": [], "stacks": [], "together": []})
    assert command.make(plan, most=2)[0] == 0


@pytest.mark.parametrize(("name", "tasks"), [("three", 3), ("twelve", 12), ("sixty", 60)])
def test_the_invented_plans_pass(command: Command, name: str, tasks: int) -> None:
    plan = read(name)
    assert len(plan["tasks"]) == tasks
    assert command.make(plan)[0] == 0


# ---- the checkpoint ----


def lists(checkpoint: str) -> dict[str, dict[str, Json]]:
    """The tasks in the two lists of a checkpoint, by heading and id."""
    found: dict[str, dict[str, Json]] = {}
    for title in ("Active, or can start now", "Queue"):
        part = checkpoint.partition(f"## {title}\n\n")[2].partition("\n\n")[0]
        found[title] = {}
        for entry in re.split(r"^- ", part, flags=re.MULTILINE)[1:]:
            first, *more = entry.splitlines()
            ref, outcome = first.split(": ", 1)
            found[title][ref] = {"Outcome": outcome} | dict(line.removeprefix("  - ").split(": ", 1) for line in more)
    return found


def test_the_checkpoint_of_the_twelve_says_what_each_task_waits_for_and_what_to_run(command: Command) -> None:
    text = command.checkpoint(read("twelve"))
    found = lists(text)
    for task in (one for group in found.values() for one in group.values()):
        assert task.pop("Outcome")
    assert found == {
        "Active, or can start now": {
            "SHOP-43": {
                "State": "in-review",
                "Person": "Ben reviews the pull request",
                "PR": "<https://code.example.com/shop/pull/322>",
            },
            "SHOP-44": {"State": "in-progress", "Next": "`/sy:ship SHOP-44`"},
            "SHOP-45": {"State": "backlog", "Builds on": "SHOP-44", "Next": "`/sy:spec SHOP-45`"},
            "SHOP-47": {
                "State": "ready-to-spec",
                "Question": "What size and weight does the carrier take back, and what does it cost above that?",
                "Next": "`/sy:spike SHOP-47`",
            },
        },
        "Queue": {
            "SHOP-46": {"State": "backlog", "Waits for": "SHOP-45"},
            "SHOP-48": {"State": "backlog", "Waits for": "SHOP-44, SHOP-47"},
            "SHOP-49": {"State": "backlog", "Waits for": "SHOP-46"},
            "SHOP-50": {
                "State": "backlog",
                "Waits for": "SHOP-49",
                "Held until": "Legal has approved the new return terms",
            },
            "later-1, Refund to a gift card": {"State": "not cut yet", "Waits for": "SHOP-49"},
            "later-2, Which items come back most, and why? (report)": {"State": "not cut yet", "Waits for": "SHOP-50"},
        },
    }
    assert text.startswith(
        "# Current plan (checkpoint 3, 2026-12-31)\n\nPlan page: <https://pages.example.com/returns> by Ana\n\n"
        "## What changed\n\n- SHOP-41 and SHOP-42 shipped: a customer can ask for a return, and staff can see it.\n"
    )
    assert text.endswith(
        "## Order\n\n"
        "- Critical path: SHOP-44 → SHOP-45 → SHOP-46 → SHOP-49 → SHOP-50\n"
        "- Stack: SHOP-44 → SHOP-45 → SHOP-46\n"
        "- At the same time: SHOP-44, SHOP-47\n\n"
        "## Phases\n\n"
        "- Ask for a return: done but for one review\n"
        "- Send it back and get the money: in work\n"
        "- Open it to everybody: waits for legal\n"
        "- Learn from what comes back: not planned in detail\n"
    )


def test_the_checkpoints_of_the_other_two_list_what_is_not_done(command: Command) -> None:
    three = lists(command.checkpoint(read("three")))
    assert [list(group) for group in three.values()] == [["#13"], ["#14", "#15"]]
    assert three["Active, or can start now"]["#13"]["Next"] == "`/sy:doit #13`"
    sixty = lists(command.checkpoint(read("sixty")))
    assert [list(group) for group in sixty.values()] == [
        ["SHOP-247", "SHOP-248", "SHOP-254"],
        [f"SHOP-{number}" for number in (249, 250, 251, 252, 253, 255)]
        + [
            f"later-{number}, Clean up the {part} screens"
            for number, part in enumerate(("orders", "stock", "prices", "delivery", "accounts"), start=1)
        ],
    ]


def test_a_layer_that_was_begun_builds_on_the_open_one_below_it(command: Command) -> None:
    running = {"SHOP-2": {"state": "in-progress"}, "SHOP-3": {"state": "in-progress"}}
    assert lists(command.checkpoint(small(running)))["Active, or can start now"]["SHOP-3"]["Builds on"] == "SHOP-2"
    held = {"SHOP-2": {"held": "Rain", "next": GONE}, "SHOP-3": {"next": GONE}}
    assert lists(command.checkpoint(small(held)))["Queue"]["SHOP-3"]["Waits for"] == "SHOP-2"


@pytest.mark.parametrize(
    "text",
    [
        "> 5 MB fails",
        "# of tools is 2",
        "[SHOP-1]: shipped",
        "[x] is ticked",
        "1. Ask",
        "2) Pay",
        "- 3",
        "* 4",
        "+ 5",
        "**Bold** stays",
        "10.5 days",
        "#41 shipped",
        "[Alpha]",
        "[Phase 3] <b>",
    ],
)
def test_a_text_that_opens_a_line_is_kept_whole_by_a_tracker_with_rich_text(command: Command, text: str) -> None:
    def said(node: Json) -> str:
        return node.get("text", "") + "".join(map(said, node.get("content", [])))

    plan = small({"changed": [text], "phases": [{"title": text, "state": "done"}]})
    parts = to_adf(command.checkpoint(plan))["content"]
    after = {said(part): following for part, following in pairwise(parts) if part["type"] == "heading"}
    shown = text.replace("**", "")
    assert [said(after[title]) for title in ("What changed", "Phases")] == [shown, f"{shown}: done"]
    assert {after[title]["type"] for title in ("What changed", "Phases")} == {"bulletList"}


def test_a_text_that_opens_no_block_keeps_its_form(command: Command) -> None:
    changed = ["**Bold** stays", "#41 shipped", "10.5 days", "[SHOP-1](https://tracker.example.com/1) shipped"]
    assert "\n".join(f"- {one}" for one in changed) in command.checkpoint(small({"changed": changed}))


def test_done_work_no_longer_runs_at_the_same_time(command: Command) -> None:
    assert "At the same time" not in command.checkpoint(small({"together": [["SHOP-1", "SHOP-2"]]}))


def test_a_path_or_stack_is_in_the_order_until_all_of_it_is_done(command: Command) -> None:
    done = {"state": "done", "next": GONE}
    begun = command.checkpoint(small({"SHOP-2": done}))
    assert "- Critical path: SHOP-1 → SHOP-2 → SHOP-3\n- Stack: SHOP-2 → SHOP-3\n" in begun
    assert "## Order" not in command.checkpoint(small({"SHOP-2": done, "SHOP-3": done}))


def test_a_console_that_cannot_print_a_name_stops_nothing(command: Command, monkeypatch: pytest.MonkeyPatch) -> None:
    file = command.path / "plan.json"
    file.write_text(json.dumps(small({"page": SMALL["page"] | {"by": "\u0141ucja"}})), encoding="utf-8")
    console = io.BytesIO()
    monkeypatch.setattr("sys.stdout", io.TextIOWrapper(console, encoding="cp1252", write_through=True))
    assert plan_page.main(["make", str(file), "--out", str(command.out), "--max-active", "5"]) == 0
    assert rb"by \u0141ucja" in console.getvalue()
    assert (command.out / "page" / "plan.js").exists()


def test_parts_with_nothing_in_them_are_left_out(command: Command) -> None:
    done = {"tasks": SMALL["tasks"][:1], "page": GONE, "critical": [], "stacks": [[]], "together": GONE}
    assert command.checkpoint(small(done)) == (
        "# Current plan (checkpoint 2, 2026-12-31)\n\n## Active, or can start now\n\nNo task is active.\n"
    )


@pytest.mark.parametrize(
    ("command_text", "line"),
    [
        ("/sy:report SHOP-4 a*b", "`/sy:report SHOP-4 a*b`"),
        ("/sy:report SHOP-4 <why>", "`/sy:report SHOP-4 <why>`"),
        ("/sy:report SHOP-4 `why`", "`` /sy:report SHOP-4 `why` ``"),
        ("/sy:report SHOP-4 ```why", "```` /sy:report SHOP-4 ```why ````"),
    ],
)
def test_a_command_is_a_code_span_with_a_fence_of_its_own(command: Command, command_text: str, line: str) -> None:
    found = lists(command.checkpoint(small({"SHOP-4": {"next": command_text}})))
    assert found["Active, or can start now"]["SHOP-4"]["Next"] == line


@pytest.mark.parametrize(
    "end",
    [
        "why",
        "`why`",
        "`a*b` and ``c``",
        "a*b* _c_ `d`",
        "a\\`b`",
        "<why>",
        "[<why>](x) `a*b*` _c_",
        r"\<b> \*c",
        "```why``` &lt; ~~a~~",
        "<why> https://tracker.example.com/a_b?c=1&d=2",
        "<!-- a </details> b ```c",
        '"two  spaces", "a\ttab" and a no-break\u00a0space',
        "`two  spaces`",
    ],
)
def test_a_command_can_be_copied_whole_from_a_tracker_with_rich_text(command: Command, end: str) -> None:
    def said(node: Json) -> str:
        return node.get("text", "") + "".join(map(said, node.get("content", [])))

    wanted = f"/sy:report SHOP-4 {end}"
    text = said(to_adf(command.checkpoint(small({"SHOP-4": {"next": wanted}}))))
    assert f"Next: {wanted}" in text


def test_a_lone_backtick_does_not_change_the_text_after_it(command: Command) -> None:
    def said(node: Json) -> str:
        return node.get("text", "") + "".join(map(said, node.get("content", [])))

    answers = [{"ref": "Q1", "title": "Press the ` key"}, {"ref": "Q2 `", "title": "`<b>` is a tag"}]
    late = new_task("later-1", "not cut yet", url=GONE, title="The ` key", outcome="`<details>` opens <b>")
    named = new_task("van `", "not cut yet", url=GONE, title="Lend it", outcome="`<!--` is shown")
    room = {"url": PAGE_URL, "epic": "E2", "answers": answers}
    text = said(to_adf(command.checkpoint(small({"room": room, "more": [late, named]}))))
    assert "It rests on: Q1 Press the ` key; Q2 ` <b> is a tag" in text
    assert "later-1, The ` key: <details> opens <b>" in text
    assert "van `, Lend it: <!-- is shown" in text


def test_what_has_no_ticket_here_is_whole_in_the_checkpoint(command: Command) -> None:
    text = command.checkpoint(
        small(
            {
                "room": {
                    "url": "https://pages.example.com/room",
                    "epic": "E2",
                    "answers": [{"ref": "Q3b", "title": "Lend for a week"}, {"ref": "Q5a", "title": "No deposit"}],
                },
                "outside": [
                    {"id": "PAY-1", "title": "Take a payment", "state": "in-progress", "url": ticket("PAY-1")},
                    {"id": "E3a", "title": "Print a label", "state": "not cut yet"},
                ],
                "more": [
                    new_task("later-1", "not cut yet", url=GONE, title="Lend a van", needs=["PAY-1", "E3a"]),
                    new_task("later-2", "not cut yet", url=GONE, title="Who has a van?", kind="spike", question="Who?"),
                ],
            }
        )
    )
    assert text.split("\n\n")[1:5] == [
        "Plan page: <https://pages.example.com/shed> by Ana",
        "Room: <https://pages.example.com/room> E2",
        "It rests on: Q3b Lend for a week; Q5a No deposit",
        "## Active, or can start now",
    ]
    assert text.partition("## Queue\n\n")[2].partition("\n\n## Order")[0] == (
        "- later-1, Lend a van: It is there.\n  - State: not cut yet\n  - Waits for: PAY-1, E3a\n"
        "- later-2, Who has a van? (spike): It is there.\n  - State: not cut yet\n  - Question: Who?\n\n"
        "## Work of other epics\n\n"
        "- PAY-1, Take a payment: in-progress, <https://tracker.example.com/PAY-1>\n"
        "- E3a, Print a label: not cut yet"
    )


def test_a_room_without_answers_has_one_line(command: Command) -> None:
    text = command.checkpoint(small({"page": GONE, "room": {"url": PAGE_URL, "epic": "E2"}}))
    assert text.split("\n\n")[1:3] == ["Room: <https://pages.example.com/shed> E2", "## Active, or can start now"]


def test_a_report_is_linked_as_one(command: Command) -> None:
    review = {"state": "in-review", "kind": "report", "next": GONE, "pr": "https://pages.example.com/fair"}
    found = lists(command.checkpoint(small({"SHOP-4": review})))
    assert found["Active, or can start now"]["SHOP-4"]["Report"] == "<https://pages.example.com/fair>"


def test_no_text_opens_a_comment_a_tag_or_a_fence(command: Command) -> None:
    hostile = "<!-- a </details> b ```c"
    inert = r"\<!-- a \</details> b \`\`\`c"
    fields = dict.fromkeys(("outcome", "question", "person"), hostile)
    plan = small(
        {
            "by": hostile,
            "changed": [hostile],
            "page": {"url": PAGE_URL, "by": hostile, "updated": False},
            "SHOP-2": {"next": GONE, "held": hostile, "needs": [f"SHOP-5 {hostile}"]},
            "SHOP-3": {"next": GONE},
            "SHOP-4": fields | {"next": f"/sy:spike SHOP-4 {hostile}"},
            "phases": [{"title": hostile, "state": hostile}],
            "more": [
                new_task("SHOP-5", "in-progress") | {"id": f"SHOP-5 {hostile}"},
                new_task("later-1", "not cut yet", url=GONE, title=hostile),
            ],
            "critical": [f"SHOP-5 {hostile}"],
            "room": {"url": PAGE_URL, "epic": hostile, "answers": [{"ref": hostile, "title": hostile}]},
            "outside": [{"id": f"E3a {hostile}", "title": hostile, "state": "not cut yet"}],
        }
    )
    text = command.checkpoint(plan)
    span = f"```` /sy:spike SHOP-4 {hostile} ````"  # in a code span nothing opens
    assert (text.count(inert), text.count(span)) == (18, 1)
    assert re.findall(r"(?<!\\)(?:<[!/]|```)", text.replace(span, "")) == []


# ---- the files, and what is printed ----


def plan_js(command: Command) -> str:
    return (command.out / "page" / "plan.js").read_text(encoding="utf-8")


def test_make_writes_the_checkpoint_and_the_page_and_says_how_to_publish(command: Command) -> None:
    code, printed = command.make(SMALL)
    assert code == 0
    assert command.written() == ["checkpoint.md", "page/app.css", "page/app.js", "page/index.html", "page/plan.js"]
    assert (command.out / "page" / "index.html").read_text(encoding="utf-8") == "<p>a plan</p>\n"
    assert printed.splitlines() == [
        f"checkpoint: {command.out / 'checkpoint.md'}: the `plan` record posts this text, so leave `human` empty",
        "first line of the Epic's body: Plan page: <https://pages.example.com/shed> by Ana",
        f"page: {command.out / 'page'}: publish index.html, app.css, app.js, plan.js in one call over {PAGE_URL}",
        "  each time all of them: the page's own code can be newer than what stands there",
        "  title: leave it out, and the page keeps the one it has",
        "  base_version: the version that was read first",
        "  shared_live: what `get_artifact` gave as `read`; leave it out when that is `owner`",
        "  artifact_title: the page's title, only when `read` is `public`",
    ]


def test_plan_js_is_one_line_that_holds_the_plan_as_it_was_written(command: Command) -> None:
    plan = small({"changed": ["</script><!-- é \u00a0 \U0001f527"], "SHOP-1": {"needs": []}})
    command.make(plan)
    text = plan_js(command)
    assert text.startswith("const PLAN = {") and text.endswith("};\n")
    assert len(text.splitlines()) == 1 and "<" not in text
    assert json.loads(text.removeprefix("const PLAN = ").removesuffix(";\n")) == plan


def test_the_plan_js_writer_escapes_the_line_ends_of_a_script(command: Command) -> None:
    assert "\\u2028\\u2029" in plan_page._page({"epic": {"title": "\u2028\u2029"}})["plan.js"]


def test_a_second_run_writes_the_same_files_and_deletes_nothing(command: Command) -> None:
    command.make(SMALL)
    (command.out / "kept.txt").write_text("mine", encoding="utf-8")
    before = {file: file.read_bytes() for file in command.out.rglob("*") if file.is_file()}
    assert command.make(SMALL)[0] == 0
    assert {file: file.read_bytes() for file in command.out.rglob("*") if file.is_file()} == before


def test_a_page_that_this_run_cannot_update_is_named_and_not_written(command: Command) -> None:
    plan = small({"page": {"url": PAGE_URL, "by": "Ben", "updated": False}})
    code, printed = command.make(plan)
    assert (code, command.written()) == (0, ["checkpoint.md"])
    assert printed.splitlines()[-2:] == [
        "No page files were written: `page.updated` is false",
        "  tell the person: it shows an earlier plan, and only Ben can update it, or share it",
    ]
    assert (command.out / "checkpoint.md").read_text(encoding="utf-8").split("\n\n")[1:3] == [
        "Plan page: <https://pages.example.com/shed> by Ben",
        "It shows an earlier plan; Ben can update it, and share it with anyone who cannot open it.",
    ]


def test_without_a_page_the_lists_have_no_page_line(command: Command) -> None:
    code, printed = command.make(small({"page": GONE}))
    assert (code, command.written()) == (0, ["checkpoint.md"])
    assert printed.splitlines()[1:] == ["No page files were written: the plan has no `page`"]
    assert "Plan page" not in (command.out / "checkpoint.md").read_text(encoding="utf-8")


def test_a_draft_takes_tasks_that_do_not_exist_yet_and_writes_no_checkpoint(command: Command) -> None:
    task = new_task("new-1", "backlog", needs=["SHOP-4"])
    del task["url"]
    plan = small({"more": [task], "changed": ["new-1 is new"]})
    code, _ = command.make(plan, "--draft")
    assert (code, command.written()) == (0, ["draft.md"])
    text = (command.out / "draft.md").read_text(encoding="utf-8")
    assert text.splitlines()[0] == "This is a draft of the plan, for the go-ahead. Do not post it."
    assert "- new-1, One more: It is there.\n  - State: backlog\n  - Waits for: SHOP-4\n" in text


def test_a_draft_is_checked_as_well(command: Command) -> None:
    plan = small({"SHOP-4": {"next": GONE}})
    assert command.refused(plan, "--draft") == [
        "SHOP-4 can start and has neither next nor person: add the command, or who does it"
    ]


def test_empty_writes_a_page_that_holds_only_the_epic(command: Command) -> None:
    epic = ["--id", "SHOP-9", "--title", "Lend a tool", "--url", ticket("SHOP-9")]
    code, printed = command.run("empty", str(command.out), *epic)
    assert code == 0
    assert command.written() == ["page/app.css", "page/app.js", "page/index.html", "page/plan.js"]
    assert plan_js(command) == (
        'const PLAN = {"epic":{"id":"SHOP-9","title":"Lend a tool","url":"https://tracker.example.com/SHOP-9"}};\n'
    )
    assert printed.splitlines()[-1] == "title: SHOP-9 Lend a tool: plan"


def test_empty_refuses_an_epic_that_cannot_be_linked(command: Command) -> None:
    code, printed = command.run("empty", str(command.out), "--id", "SHOP-9", "--title", " ", "--url", "SHOP-9")
    assert (code, command.out.exists()) == (1, False)
    assert printed.splitlines()[1:] == [
        "- SHOP-9: title is empty: write it, or leave it out",
        "- SHOP-9: url is no link: write it from https:// on, with no space, quote, < or > in it",
    ]


def test_a_file_that_cannot_be_read_exits_with_2_and_writes_nothing(command: Command) -> None:
    code, printed = command.run("make", str(command.path / "no.json"), "--out", str(command.out), "--max-active", "5")
    assert (code, command.out.exists()) == (2, False)
    assert "a file cannot be read or written" in printed
    (command.path / "source" / "app.js").unlink()
    assert (command.make(SMALL)[0], command.out.exists()) == (2, False)


def test_a_file_that_is_not_json_is_refused(command: Command) -> None:
    file = command.path / "cut.json"
    file.write_text('{"epic": ', encoding="utf-8")
    assert command.run("make", str(file), "--out", str(command.out), "--max-active", "5")[0] == 1


@pytest.mark.parametrize("most", [[], ["--max-active", "0"], ["--max-active", "many"]])
def test_a_wrong_or_missing_cap_is_a_bad_argument(command: Command, most: list[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        command.run("make", "plan.json", "--out", str(command.out), *most)
    assert stopped.value.code == 2


def test_the_help_describes_every_field_and_state(command: Command) -> None:
    with pytest.raises(SystemExit):
        command.run("--help")
    text = command.capsys.readouterr().out
    rows = set(re.findall(r"^  ([a-z]+)  ", text, re.MULTILINE))
    assert rows == plan_page.PLAN.keys() | plan_page.TASK.keys() - {"title"}
    assert [state for state in plan_page.STATES if state not in text] == []
