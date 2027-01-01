"""The page of a plan: its files read as text, for what they load and hold, and run by node, for what the page says."""

from __future__ import annotations

from collections.abc import Callable
from itertools import pairwise
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any

import pytest

from sy_tools.plan_page import main

from .test_room_page import RUN, words

PLANS = Path(__file__).with_name("fixtures") / "plan_page"
TRACKER = "https://tracker.example.com/browse/"
EVIL = """</script><img src=x onerror=run()>"' & <!-- more"""
SHOWN_EVIL = "&#60;/script&#62;&#60;img src=x onerror=run()&#62;&#34;&#39; &#38; &#60;!-- more"
PAGE = {"url": "https://pages.example.com/shed", "by": "Ana", "updated": True}
EPIC = {"id": "LEND-1", "title": "A shed for tools", "url": f"{TRACKER}LEND-1", "goal": "Tools are easy to borrow."}


def task(ref: str, title: str, state: str, **more: Any) -> dict[str, Any]:
    ticket = {} if state == "not cut yet" else {"url": TRACKER + ref}
    outcome = {} if state == "done" else {"outcome": f"{title}, and it works."}
    return {"id": ref, "title": title, "state": state, **ticket, **outcome, **more}


def shed() -> dict[str, Any]:
    """An invented plan with a stack of three layers, a spike, a held task and work of another epic."""
    return {
        "epic": EPIC,
        "checkpoint": 3,
        "date": "2026-03-10",
        "by": "Ana",
        "page": PAGE,
        "tasks": [
            task("LEND-2", "Count the tools", "done", pr="https://code.example.com/shed/pull/2"),
            task("LEND-3", "Label the tools", "in-review", needs=["LEND-2"], pr="https://code.example.com/shed/pull/3"),
            task("LEND-4", "Build the shelves", "in-progress", needs=["LEND-2"], next="/sy:ship LEND-4"),
            task("LEND-5", "Hang the hooks", "backlog", needs=["LEND-4"], next="/sy:spec LEND-5"),
            task("LEND-6", "Paint the outlines", "backlog", needs=["LEND-5"]),
            task(
                "LEND-7",
                "Who borrows most?",
                "ready-to-spec",
                kind="spike",
                question="Which five people borrow most?",
                next="/sy:spike LEND-7",
            ),
            task("LEND-8", "Write the list of loans", "backlog", needs=["LEND-6", "LEND-7"]),
            task("LEND-9", "Open the shed", "backlog", needs=["LEND-8"], held="The roof is repaired"),
            task("LEND-10", "Rent the ground", "ready", person="Ana signs the lease"),
            task("later-1", "Take a deposit", "not cut yet", needs=["LEND-9", "PAY-7", "PAY-2"], kind="report"),
        ],
        "outside": [
            {"id": "PAY-7", "title": "Open the till", "state": "in-progress", "url": f"{TRACKER}PAY-7"},
            {"id": "PAY-2", "title": "Buy the till", "state": "done", "url": f"{TRACKER}PAY-2"},
            {"id": "PAY-3", "title": "Count the money", "state": "backlog", "url": f"{TRACKER}PAY-3"},
        ],
        "changed": ["LEND-2 shipped.", "LEND-7 is new."],
        "critical": ["LEND-4", "LEND-5", "LEND-6", "LEND-8", "LEND-9"],
        "stacks": [["LEND-4", "LEND-5", "LEND-6"]],
        "together": [["LEND-4", "LEND-7"]],
        "phases": [{"title": "Fill the shed", "state": "in work"}, {"title": "Open it", "state": "waits for the roof"}],
    }


def numbered() -> dict[str, Any]:
    """An invented plan of a tracker whose ids are numbers."""
    tasks = [
        task("#41", "Mow the lawn", "ready", next="/sy:ship #41"),
        task("#4", "Water the lawn", "backlog", needs=["#41"], outcome="After #41 the lawn is green, not before #99."),
    ]
    return {
        "epic": {**EPIC, "id": "#40"},
        "checkpoint": 1,
        "date": "2026-03-10",
        "by": "Ana",
        "page": PAGE,
        "tasks": tasks,
    }


def page(out: Path, plan: dict[str, Any]) -> Path:
    """The folder that people publish for a plan, or for an Epic that has none yet, as the command writes it."""
    if "tasks" not in plan:
        named = [word for name, text in plan["epic"].items() for word in (f"--{name}", text)]
        assert main(["empty", str(out), *named]) == 0
        return out / "page"
    file = out / "plan.json"
    file.write_text(json.dumps(plan), encoding="utf-8")
    assert main(["make", str(file), "--out", str(out), "--max-active", "99"]) == 0
    return out / "page"


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> dict[str, str]:
    """The text of each file that is published, without a plan yet."""
    epic = {"id": "LEND-1", "title": "A shed", "url": f"{TRACKER}LEND-1"}
    folder = page(tmp_path_factory.mktemp("empty"), {"epic": epic})
    return {file.name: file.read_text(encoding="utf-8") for file in folder.iterdir()}


@pytest.fixture
def run(tmp_path: Path) -> Callable[..., list[dict[str, Any]]]:
    """What the page of a plan holds once it is open, and after each step; room_page_run.js says what a step can be.

    Text stands in plan.js in place of a plan that the command would refuse, and None leaves that file out.
    """
    node = shutil.which("node")
    if node is None:
        missing = "node is not on the PATH: the script of the plan's page was not run"
        if os.environ.get("CI"):
            pytest.fail(missing)
        pytest.skip(missing)

    def opened(plan: dict[str, Any] | str | None, *steps: tuple, **given: Any) -> list[dict[str, Any]]:
        folder = page(tmp_path, plan if isinstance(plan, dict) else shed())
        if isinstance(plan, str):
            (folder / "plan.js").write_text(plan, encoding="utf-8")
        elif plan is None:
            (folder / "plan.js").unlink()
        loaded = [str(folder / name) for name in ("plan.js", "app.js") if (folder / name).exists()]
        text = json.dumps({"steps": steps, **given})
        done = subprocess.run([node, str(RUN), *loaded], input=text, capture_output=True, encoding="utf-8", timeout=30)
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout)

    return opened


def refused(plan: dict[str, Any]) -> str:
    """A plan that the command would not take, as plan.js could hold it."""
    return f"const PLAN = {json.dumps(plan)};"


def part(view: str, title: str) -> str:
    """What a person reads in one section of a view, after its title."""
    found = [words(section) for section in re.findall(r"<section.*?</section>", view, re.DOTALL)]
    return next((text.removeprefix(title).strip() for text in found if text.startswith(title)), "")


def jobs(view: str, title: str) -> list[str]:
    """The ids of the cards in one section of Start here, in their order."""
    sections = re.findall(r"<section.*?</section>", view, re.DOTALL)
    found = next((section for section in sections if words(section).startswith(title)), "")
    return re.findall(r'<article[^>]*><button data-go="([^"]*)"', found)


def ids(markup: str) -> list[str]:
    """The ids of the cards in some markup, in their order."""
    return re.findall(r'data-open="([^"]*)"', markup)


# Written by hand from fixtures/plan_page/twelve.json: what a person has to read of each task that is not done.
TWELVE = {
    "SHOP-43": {"State": "in-review", "Person": "Ben reviews the pull request"},
    "SHOP-44": {"State": "in-progress", "Next": "/sy:ship SHOP-44"},
    "SHOP-45": {"State": "backlog", "Builds on": "SHOP-44", "Next": "/sy:spec SHOP-45"},
    "SHOP-46": {"State": "backlog", "Waits for": "SHOP-45"},
    "SHOP-47": {
        "State": "ready-to-spec",
        "Question": "What size and weight does the carrier take back, and what does it cost above that?",
        "Next": "/sy:spike SHOP-47",
    },
    "SHOP-48": {"State": "backlog", "Waits for": "SHOP-44, SHOP-47"},
    "SHOP-49": {"State": "backlog", "Waits for": "SHOP-46"},
    "SHOP-50": {"State": "backlog", "Waits for": "SHOP-49", "Held until": "Legal has approved the new return terms"},
    "later-1": {"State": "not cut yet", "Waits for": "SHOP-49"},
    "later-2": {"State": "not cut yet", "Waits for": "SHOP-50"},
}


def in_checkpoint(text: str) -> dict[str, dict[str, str]]:
    """What the lists of a checkpoint say of each task."""
    tasks = text.partition("## Active, or can start now")[2].partition("## Order")[0]
    found = {}
    for entry in re.split(r"^- ", tasks, flags=re.MULTILINE)[1:]:
        lines = dict(re.findall(r"^  - ([^:]+): (.+)$", entry, re.MULTILINE))
        found[re.split("[,:]", entry)[0]] = {name: value.strip("`") for name, value in lines.items() if name != "PR"}
    return found


def in_panel(panel: str) -> dict[str, str]:
    """The same, as the panel of one task shows it."""
    parts = dict(re.findall(r"<h3>([^<]*)</h3>(.*?)(?=<h3>|$)", panel, re.DOTALL))
    cards = {name: re.findall(r'<button class="card" data-go="([^"]*)"', text) for name, text in parts.items()}
    said = {
        "State": re.findall(r'<p class="meta"><span class="tag [^"]*">([^<]*)', panel)[0].lower(),
        "Waits for": ", ".join(cards.get("Blocked by", [])),
        "Builds on": ", ".join(cards.get("Builds on", [])),
        "Held until": "".join(re.findall(r"Held until:</b>(.*?)</p>", panel)),
        "Question": "".join(re.findall(r"The question:</b>(.*?)</p>", panel)),
        "Next": "".join(re.findall(r'data-copy="([^"]*)"', panel)),
        "Person": "".join(re.findall(r"<p[^>]*>(.*?)</p>", parts.get("Waits for a person", ""))),
    }
    return {name: words(text) for name, text in said.items() if text}


def test_the_checkpoint_and_the_page_say_the_same_of_each_task(run, tmp_path: Path) -> None:
    plan = json.loads((PLANS / "twelve.json").read_text(encoding="utf-8"))
    start, *opened = run(plan, *(("go", ref) for ref in TWELVE))
    assert in_checkpoint((tmp_path / "checkpoint.md").read_text(encoding="utf-8")) == TWELVE
    shown = {ref: {**said, "State": said["State"].replace("-", " ")} for ref, said in TWELVE.items()}
    assert {ref: in_panel(seen["panel"]) for ref, seen in zip(TWELVE, opened, strict=True)} == shown
    assert "Next: 2 tasks can start · 1 waits for a person · 1 is held As of" in words(start["view"])
    assert jobs(start["view"], "Can start now") == ["SHOP-45", "SHOP-47"]


def test_each_task_of_a_plan_is_on_the_page(run) -> None:
    plan = json.loads((PLANS / "twelve.json").read_text(encoding="utf-8"))
    tasks = run(plan, ("go", "tasks"))[1]["view"]
    assert sorted(ids(tasks)) == sorted([*TWELVE, "SHOP-41", "SHOP-42"])


def left_out(value: Any, checkpoint: str, place: str = "") -> set[str]:
    """The places in a plan whose text the checkpoint does not have. An entry of a list goes by its id."""
    if isinstance(value, dict | list):
        entries = value.items() if isinstance(value, dict) else ((value_id(one), one) for one in value)
        return {found for name, one in entries for found in left_out(one, checkpoint, f"{place} {name}".strip())}
    return set() if not isinstance(value, str) or value in checkpoint else {place}


def value_id(entry: Any) -> str:
    return entry["id"] if isinstance(entry, dict) and "id" in entry else ""


def test_the_page_shows_nothing_that_the_tracker_does_not_hold(run, tmp_path: Path) -> None:
    plan = json.loads((PLANS / "twelve.json").read_text(encoding="utf-8"))
    plan["room"] = {"url": "https://room.example.com/r", "epic": "E2", "answers": [{"ref": "Q3b", "title": "By post"}]}
    plan["outside"] = [{"id": "PAY-7", "title": "Open the till", "state": "backlog", "url": f"{TRACKER}PAY-7"}]
    run(plan)
    in_the_epic = {f"epic {field}" for field in ("id", "title", "url", "goal")}
    in_tickets = {f"tasks SHOP-{number} {field}" for number in range(41, 51) for field in ("title", "url")}
    in_tickets_of_done_work = {"tasks SHOP-41 pr", "tasks SHOP-42 pr"}
    found = left_out(plan, (tmp_path / "checkpoint.md").read_text(encoding="utf-8"))
    assert found == in_the_epic | in_tickets | in_tickets_of_done_work


def test_the_page_loads_its_own_files_and_the_plan_before_the_script(files) -> None:
    loaded = re.findall(r"""(?:src|href)\s*=\s*["']([^"']*)["']""", files["index.html"])
    assert loaded == ["app.css", "plan.js", "app.js"]


def test_no_file_reaches_the_network_or_keeps_anything(files) -> None:
    for text in (files["index.html"], files["app.css"], files["app.js"]):
        assert re.findall(r"https?://\w|@import|url\(|\bfetch\(|XMLHttpRequest|WebSocket|\bimport\b", text) == []
        assert re.findall(r"localStorage|sessionStorage|indexedDB|\.cookie|claude\.", text) == []


def test_no_text_is_run_as_code(files) -> None:
    script = files["app.js"]
    assert re.findall(r"\beval\b|new Function|document\.write|insertAdjacentHTML|outerHTML", script) == []
    assert script.count("innerHTML") == 1
    assert re.findall(r"<script(?! src=)|\son\w+=|javascript:", files["index.html"]) == []


def test_the_search_is_the_only_place_to_type(files) -> None:
    assert re.findall(r"<(?:input|textarea|select|form)\b[^>]*", files["index.html"] + files["app.js"]) == [
        '<input id="find" type="search" placeholder="Find a task…" autocomplete="off" spellcheck="false"'
    ]
    assert "contenteditable" not in "".join(files.values())


def test_the_head_of_the_page_sends_an_agent_to_the_tracker(files) -> None:
    [note] = re.findall(r"<!--(.*?)-->", files["index.html"], re.DOTALL)
    assert "Never read the plan from here." in note
    assert 'the Epic\'s body, and its newest comment that starts with "# Current plan"' in note


def test_the_start_says_the_goal_the_day_and_what_is_next(run) -> None:
    [seen] = run(shed())
    assert words(seen["title"]) == "LEND-1 A shed for tools: plan"
    assert words(seen["sub"]) == "As of 10 March 2026"
    assert "<h2>Tools are easy to borrow.</h2>" in seen["view"]
    assert "As of 10 March 2026, checkpoint 3. The tracker has the present state." in words(seen["view"])
    assert (
        f'<a href="{TRACKER}LEND-1" target="_blank" rel="noopener noreferrer">LEND-1 in the tracker</a>' in seen["view"]
    )
    assert "Next: 2 tasks can start · 2 wait for a person · 1 is held" in words(seen["view"])


def test_the_start_has_a_card_for_each_task_that_somebody_can_move(run) -> None:
    [seen] = run(shed())
    start = part(seen["view"], "Can start now")
    assert jobs(seen["view"], "Can start now") == ["LEND-5", "LEND-7"]
    assert (
        "Hang the hooks, and it works. Builds on LEND-4 before that is done. /sy:spec LEND-5 Copy"
        " Run it while the ticket still says Backlog." in start
    )
    person = part(seen["view"], "Waits for a person")
    assert jobs(seen["view"], "Waits for a person") == ["LEND-3", "LEND-10"]
    assert "Who: Ana signs the lease" in person
    assert '<a href="https://code.example.com/shed/pull/3" target="_blank"' in seen["view"]
    assert jobs(seen["view"], "Also active") == ["LEND-4"]
    active = part(seen["view"], "Also active")
    assert active.startswith("LEND-4 Build the shelves In progress")
    assert active.endswith("To go on, while the ticket says In progress: /sy:ship LEND-4 Copy")
    assert part(seen["view"], "Held") == "LEND-9 Open the shed Held until: The roof is repaired Waits for LEND-8 ."


def test_only_the_command_of_a_task_that_can_start_stands_out(run) -> None:
    [seen] = run(shed())
    buttons = re.findall(r'<button class="([^"]*)" data-copy="([^"]*)"', seen["view"])
    assert buttons == [
        ("button main", "/sy:spec LEND-5"),
        ("button main", "/sy:spike LEND-7"),
        ("link", "/sy:ship LEND-4"),
        ("link", "/sy:plan LEND-1"),
    ]


def test_the_start_says_what_changed_the_order_and_how_to_get_a_newer_plan(run) -> None:
    [seen] = run(shed())
    assert part(seen["view"], "What changed since the last plan") == "LEND-2 shipped. LEND-7 is new."
    order = part(seen["view"], "The order")
    assert "LEND-4 Build the shelves LEND-5 Hang the hooks LEND-6 Paint the outlines LEND-8" in order
    assert "LEND-4 → LEND-5 → LEND-6" in order
    assert order.endswith("Can run at the same time LEND-4 , LEND-7")
    assert part(seen["view"], "The phases") == "Fill the shed (in work) Open it (waits for the roof)"
    assert part(seen["view"], "For a newer plan") == "Ana made this plan. To plan again, run: /sy:plan LEND-1 Copy"


def test_a_plan_without_lists_shows_no_empty_part(run) -> None:
    [seen] = run(numbered())
    titles = re.findall(r"<h3[^>]*>([^<]*)</h3>", seen["view"])
    assert titles == ["Can start now", "For a newer plan"]
    assert "Next: 1 task can start As of 10 March 2026" in words(seen["view"])


def test_a_plan_from_a_room_links_to_the_epic_and_the_answers_there(run) -> None:
    room = {"url": "https://room.example.com/r", "epic": "E2", "answers": [{"ref": "Q3b", "title": "Hooks, no boxes"}]}
    [seen] = run({**shed(), "room": room})
    assert "This plan comes from epic E2 of a planning room . The answers it rests on Q3b Hooks, no boxes" in words(
        seen["view"]
    )
    for address in ("https://room.example.com/r", "https://room.example.com/r#E2", "https://room.example.com/r#Q3b"):
        assert f'href="{address}"' in seen["view"]


@pytest.mark.parametrize(
    ("changed", "starts"),
    [
        ({}, ["LEND-5", "LEND-7"]),
        ({"LEND-4": {"held": "The wood is dry", "next": None}}, ["LEND-7"]),  # the layer below is held
        ({"LEND-4": {"needs": ["LEND-10"]}}, ["LEND-7"]),  # the layer below waits itself
        ({"LEND-4": {"state": "done"}}, ["LEND-5", "LEND-7"]),
        ({"LEND-4": {"state": "done"}, "LEND-6": {"next": "/sy:spec LEND-6"}}, ["LEND-5", "LEND-6", "LEND-7"]),
        ({"LEND-6": {"next": "/sy:spec LEND-6"}}, ["LEND-5", "LEND-7"]),  # a third layer waits
        (
            {"LEND-5": {"state": "done"}, "LEND-6": {"needs": ["LEND-4"], "next": "/sy:spec LEND-6"}},
            ["LEND-7"],
        ),  # two below
        ({"LEND-5": {"needs": ["LEND-4", "LEND-7"]}}, ["LEND-7"]),
        ({"LEND-5": {"needs": ["LEND-4", "PAY-2"]}}, ["LEND-5", "LEND-7"]),
        ({"LEND-5": {"needs": ["LEND-4", "PAY-7"]}}, ["LEND-7"]),  # open work of another epic
        ({"LEND-8": {"needs": ["LEND-7"], "next": "/sy:spec LEND-8"}}, ["LEND-5", "LEND-7"]),  # no stack
        ({"LEND-7": {"held": "Ben is back"}}, ["LEND-5"]),
        ({"LEND-7": {"state": "in-progress"}}, ["LEND-5"]),
        ({"LEND-7": {"next": None}}, ["LEND-5"]),
    ],
)
def test_a_task_can_start_by_the_rule_of_the_plan(run, changed: dict[str, dict[str, Any]], starts: list[str]) -> None:
    plan = shed()
    plan["tasks"] = [{**one, **changed.get(one["id"], {})} for one in plan["tasks"]]
    [seen] = run(refused(plan))  # `next` stays on a task that cannot start, so that only the rule decides
    assert jobs(seen["view"], "Can start now") == starts
    assert f"Next: {len(starts)} task{'' if len(starts) == 1 else 's'} can start" in words(seen["view"])


@pytest.mark.parametrize(
    ("tasks", "line"),
    [
        ([task("LEND-2", "Count", "done")], "Next: every task is done"),
        ([task("LEND-2", "Count", "in-progress")], "Next: nothing can start now"),
        ([task("LEND-2", "Count", "backlog", held="Rain")], "Next: 1 is held"),
        ([task("LEND-2", "Count", "in-review", person="Ana reviews")], "Next: 1 waits for a person"),
        (
            [task("LEND-2", "Count", "done", person="Ana counts"), task("LEND-3", "Sort", "backlog", held="Rain")],
            "Next: 1 is held",
        ),
    ],
)
def test_what_is_next_leaves_out_what_there_is_none_of(run, tasks: list[dict[str, Any]], line: str) -> None:
    [seen] = run({**numbered(), "tasks": tasks})
    [shown] = re.findall(r'<p class="next">.*?</p>', seen["view"])
    assert words(shown) == line


@pytest.mark.parametrize(
    ("state", "shown", "note"),
    [
        ("backlog", "Backlog", ""),
        ("ready-to-spec", "Ready to spec", ""),
        ("ready", "Ready", ""),
        ("in-progress", "In progress", ""),
        ("ready or in progress", "Ready or in progress", ""),
        ("in-review", "In review", ""),
        ("done", "✓ Done", ""),
        ("not cut yet", "Not cut yet", "no ticket yet "),
    ],
)
def test_each_state_stands_in_words_on_the_card_and_in_the_panel(run, state: str, shown: str, note: str) -> None:
    one = task("LEND-2", "Count", state, person="Ana counts")
    _, tasks, opened = run({**numbered(), "tasks": [one]}, ("go", "tasks"), ("go", "LEND-2"))
    assert f">{shown}</span>" in tasks["view"]
    assert f"Count {shown} {note}as of 10 March 2026" in words(opened["panel"])


def test_on_a_phone_the_map_is_one_list_for_each_step(run) -> None:
    seen = run(shed(), ("go", "map"))[1]
    steps = [
        (title, ids(cards))
        for title, cards in re.findall(r"<h3>(Step \d)</h3>(.*?)</section>", seen["view"], re.DOTALL)
    ]
    assert steps == [
        ("Step 1", ["PAY-7", "LEND-3", "LEND-4", "LEND-7", "LEND-10"]),
        ("Step 2", ["LEND-5"]),
        ("Step 3", ["LEND-6"]),
        ("Step 4", ["LEND-8"]),
        ("Step 5", ["LEND-9"]),
        ("Step 6", ["later-1"]),
    ]
    assert words(seen["head"]) == (
        "What comes before what A task in step 1 needs no other open task. A later one needs a task of the step before"
        " it. Not cut yet: there is no ticket yet."
    )
    text = words(seen["view"])
    assert text.startswith("1 done Step 1 PAY-7 Other epic Open the till In progress")
    assert "LEND-5 Hang the hooks Backlog Can start Critical path Layer 2 of 3 Builds on LEND-4" in text
    assert "LEND-8 Write the list of loans Backlog Critical path Waits for LEND-6 and LEND-7" in text
    assert "LEND-9 Open the shed Backlog Held until: The roof is repaired Critical path Waits for LEND-8" in text


def row(*ids: str) -> dict[str, Any]:
    """A plan of tasks that wait for nothing, so that they stand in one column of the map."""
    return {**numbered(), "tasks": [task(ref, "Mow", "in-progress") for ref in ids]}


def test_the_map_starts_with_the_heading_and_the_first_tasks_also_when_ids_are_numbers(run) -> None:
    seen = run(row(*(f"#{number}" for number in range(60, 40, -1))), ("go", "map"), size=[1440, 700])[1]
    assert seen["shown"][:3] == ["column-0", "60", "59"]
    assert "above" not in seen["signs"] and "More below" in seen["signs"]


def test_the_map_starts_with_the_headings_also_when_its_first_column_holds_only_done_work(run) -> None:
    tasks = [task(f"LEND-{number}", "Mow", "in-progress", needs=["LEND-2"]) for number in range(3, 23)]
    plan = {**numbered(), "tasks": [task("LEND-2", "Buy a mower", "done"), *tasks]}
    seen = run(plan, ("go", "map"), size=[1440, 700])[1]
    assert {"column-0", "column-1", "LEND-3"} <= {*seen["shown"]}
    assert "above" not in seen["signs"] and "More below" in seen["signs"]


def test_an_open_task_that_is_higher_than_the_window_is_shown_from_its_top(run) -> None:
    tasks = [task("LEND-2", "Mow", "in-progress"), task("LEND-3", "Rake", "backlog", needs=["LEND-2"])]
    plan = {**numbered(), "tasks": tasks}
    seen = run(plan, ("go", "LEND-2"), size=[911, 560], around=260, heights={"LEND-2": 400, "LEND-3": 60})[1]
    assert {"LEND-2", "LEND-3"} <= {*seen["shown"]}
    assert "above" not in seen["signs"] and "More below" in seen["signs"]


def test_the_map_is_never_empty_when_no_task_is_whole(run) -> None:
    plan = row("LEND-3", "LEND-4")
    plan["tasks"].append(task("LEND-2", "Count", "done"))
    heights = {"list-done": 20, "LEND-3": 200, "LEND-4": 148}  # the done work stands beside the middle of the two
    assert "LEND-3" in run(plan, ("go", "map"), size=[911, 560], around=285, heights=heights)[1]["shown"]


def chain() -> dict[str, Any]:
    """A plan of ten steps, of which a window holds the first ones."""
    refs = [f"LEND-{number}" for number in range(2, 12)]
    tasks = [task(ref, "Mow", "backlog", needs=[before]) for before, ref in pairwise(refs)]
    return {**numbered(), "tasks": [task(refs[0], "Mow", "in-progress"), *tasks]}


def test_a_task_that_is_closed_stays_on_the_map(run) -> None:
    opened, closed = run(chain(), ("go", "map"), ("go", "LEND-11"), ("press", "Escape"), size=[1180, 700])[2:]
    assert "LEND-11" in opened["shown"] and "LEND-11" in closed["shown"]


def tasks_on(seen: dict[str, Any]) -> list[str]:
    """The tasks that a map shows."""
    return [ref for ref in seen["shown"] if ref.startswith("LEND-")]


def test_a_sign_goes_on_and_leaves_the_focus_on_what_is_seen(run) -> None:
    there, back = ["sign", "right"], ["sign", "left"]
    first, *went = run(chain(), ("go", "map"), there, there, back, back, size=[860, 700])[1:]
    assert "LEND-11" in tasks_on(went[1]) and tasks_on(went[3]) == tasks_on(first)
    assert all(seen["on"] in (*tasks_on(seen), "left", "right") for seen in went)


def test_a_sign_goes_on_to_the_end_when_no_task_is_whole(run) -> None:
    plan = row(*(f"LEND-{number}" for number in range(2, 7)))
    seen = run(plan, ("go", "map"), *[("sign", "below")] * 5, size=[911, 575], around=410)
    assert "More below" in seen[-2]["signs"] and "More below" not in seen[-1]["signs"]
    assert (seen[-2]["on"], seen[-1]["on"]) == ("below", "above")


def test_a_task_that_gets_the_focus_is_shown_whole_with_the_rest_of_its_step(run) -> None:
    before, after = run(chain(), ("go", "map"), ("node", "LEND-8"), size=[1000, 700])[1:]
    assert "LEND-8" not in before["shown"] and "LEND-8" in after["shown"]
    assert "More: Step" in after["signs"] and "← More: Step 1" in after["signs"]


@pytest.mark.parametrize(
    "moves",
    [
        [("sign", "right")],
        [("node", "LEND-2"), ("drag", -900, 0)],
        [("node", "LEND-9")],
        [("go", "LEND-2"), ("sign", "right")],
    ],
)
def test_a_change_of_the_window_keeps_the_place(run, moves: list[tuple]) -> None:
    sizes = [("resize", 1000, 850), ("resize", 1000, 560), ("resize", 860, 860), ("resize", 1000, 860)]
    seen = run(chain(), ("go", "map"), *moves, *sizes, size=[1000, 860], around=160)[1 + len(moves) :]
    assert all({*tasks_on(seen[0])} & {*tasks_on(after)} for after in seen[1:])
    assert all("LEND-2" not in after["shown"] and "LEND-8" in after["shown"] for after in seen[1:])
    assert all(after["on"] != "LEND-9" or "LEND-9" in after["shown"] for after in seen)


def test_a_column_of_which_an_edge_is_seen_does_not_displace_one_that_is_whole(run) -> None:
    plan = chain()
    plan["tasks"] += [task(f"LEND-{number}", "Mow", "in-progress") for number in range(20, 24)]  # beside LEND-2
    dragged, after = run(plan, ("go", "map"), ("drag", -170, 0), ("resize", 860, 700), size=[1000, 700])[2:]
    assert {"LEND-2", "LEND-6"} <= {*tasks_on(dragged)}
    assert tasks_on(after) == ["LEND-3", "LEND-4", "LEND-5", "LEND-6"]


def test_a_window_that_comes_back_shows_the_same_again(run) -> None:
    sizes = [("resize", 1000, 959), ("resize", 1000, 560), ("resize", 1000, 1460), ("resize", 1000, 960)]
    plan = row(*(f"LEND-{number}" for number in range(2, 22)))
    seen = run(plan, ("go", "map"), ("drag", 0, -900), *sizes, size=[1000, 960], around=260)
    assert tasks_on(seen[-1]) == tasks_on(seen[3]) != tasks_on(seen[1])


def test_the_place_stays_in_a_window_that_holds_no_whole_task(run) -> None:
    plan, steps = row(*(f"LEND-{number}" for number in range(2, 12))), [("sign", "below")] * 4
    low = {"size": [911, 575], "around": 410}
    seen = run(plan, ("go", "map"), *steps, ("resize", 911, 570), ("resize", 911, 565), **low)
    assert "LEND-5" in seen[5]["shown"]
    assert all({*tasks_on(seen[5])} <= {*tasks_on(after)} for after in seen[6:])
    high = {f"LEND-{number}": 250 for number in range(2, 12)}
    steps = [("go", "map"), ("drag", 0, -236), ("resize", 911, 570)]
    dragged, after = run(plan, *steps, heights=high, **low)[2:]
    assert tasks_on(dragged) == ["LEND-2", "LEND-3"] and "LEND-3" in after["shown"]  # of the first an edge was left


def test_a_card_higher_than_the_window_keeps_its_place(run) -> None:
    plan = chain()
    steps = [("go", "map"), ("node", "LEND-8"), ("resize", 1000, 560)]
    seen = run(plan, *steps, size=[1000, 570], around=270, heights={"LEND-8": 400})[-1]
    assert seen["on"] == "LEND-8" and "LEND-8" in seen["shown"]


def test_a_high_card_of_which_an_edge_is_seen_comes_into_view_with_the_focus(run) -> None:
    plan, high = row("LEND-2", "LEND-3", "LEND-4"), {"LEND-2": 290, "LEND-3": 290}
    steps = [("go", "map"), ("sign", "below"), ("node", "LEND-3")]
    edge, after = run(plan, *steps, size=[1000, 560], around=260, heights=high)[2:]
    assert tasks_on(edge) == ["LEND-2", "LEND-3"] and "LEND-4" in after["shown"]


def test_the_focus_stays_in_view_when_a_drag_has_cut_its_card(run) -> None:
    dragged, after = run(
        chain(), ("go", "map"), ("node", "LEND-2"), ("drag", -100, 0), ("resize", 860, 700), size=[1000, 700]
    )[3:]
    assert "LEND-2" in dragged["shown"] and "LEND-2" in after["shown"]


def test_the_open_task_keeps_its_place_when_the_window_changes(run) -> None:
    steps = [("go", "map"), ("go", "LEND-8"), ("resize", 1000, 690)]
    assert {"LEND-7", "LEND-8", "LEND-9"} <= {*run(chain(), *steps, size=[1000, 700])[-1]["shown"]}
    column = row(*(f"LEND-{number}" for number in range(2, 12)))
    steps, high = [("go", "map"), ("go", "LEND-6"), ("resize", 1000, 560)], {"size": [1000, 960], "around": 260}
    assert "LEND-6" in run(column, *steps, **high)[-1]["shown"]
    dragged, after = run(column, *steps[:2], ("drag", 0, 100), steps[2], **high)[-2:]
    assert tasks_on(dragged)[0] != "LEND-6" and "LEND-6" in after["shown"]


@pytest.mark.parametrize("end", [("press", "Escape"), ("go", "map")])
def test_a_task_that_is_closed_after_others_has_the_focus_and_is_seen(run, end: tuple) -> None:
    on = [("click", "panel", "go", f"LEND-{number}") for number in range(3, 9)]
    seen = run(chain(), ("go", "map"), ("node", "LEND-2"), ("go", "LEND-2"), *on, end, size=[1000, 700])[-1]
    assert (seen["on"], seen["panel"]) == ("LEND-8", "") and "LEND-8" in seen["shown"]


def test_a_task_opened_by_its_address_has_the_focus_when_it_is_closed(run) -> None:
    seen = run(chain(), ("go", "map"), ("node", "LEND-2"), ("go", "LEND-11"), ("press", "Escape"), size=[1000, 700])[-1]
    assert seen["on"] == "LEND-11" and "LEND-11" in seen["shown"]


def test_a_task_that_has_the_focus_in_the_list_is_seen_on_the_map(run) -> None:
    seen = run(chain(), ("go", "tasks"), ("focus", "view", "open", "LEND-11", 0), ("go", "map"), size=[1000, 700])[-1]
    assert seen["on"] == "LEND-11" and "LEND-11" in seen["shown"]


WIDE, PHONE = [1000, 700], [700, 1000]
TO_LIST = ("resize", *PHONE)
IN_LIST = ("click", "view", "open", "LEND-8")
WROTE = {  # each way in which a reader makes a place, and its anchor when it has one
    "tab": ([], None),
    "focus": ([("node", "LEND-8")], "LEND-8"),
    "open": ([("go", "LEND-8")], "LEND-8"),
    "open and close": ([("go", "LEND-8"), ("press", "Escape")], "LEND-8"),
    "open and Back": ([("go", "LEND-8"), ("go", "map")], "LEND-8"),
    "sign": ([("sign", "right")], None),
    "sign beside a panel": ([("go", "LEND-3"), ("sign", "right")], None),
    "sign after a focus": ([("node", "LEND-2"), ("sign", "right")], None),
    "drag": ([("drag", -900, 0)], None),
    "focus in the list": ([TO_LIST, ("focus", "view", "open", "LEND-8", 0)], "LEND-8"),
    "open in the list": ([TO_LIST, IN_LIST], "LEND-8"),
    "open and close in the list": ([TO_LIST, IN_LIST, ("press", "Escape")], "LEND-8"),
    "open and Back in the list": ([TO_LIST, IN_LIST, ("go", "map")], "LEND-8"),
    "on through the panel in the list": (
        [TO_LIST, ("click", "view", "open", "LEND-5"), ("click", "panel", "go", "LEND-6"), ("press", "Escape")],
        "LEND-6",
    ),
}


@pytest.mark.parametrize(("moves", "anchor"), WROTE.values(), ids=WROTE)
def test_only_the_reader_changes_the_place(run, moves: list[tuple], anchor: str | None) -> None:
    sizes = [[1000, 690], [880, 700], PHONE, [390, 800], WIDE, PHONE]
    seen = run(chain(), ("go", "map"), *moves, *[("resize", *size) for size in sizes], size=WIDE)
    start, lower, narrower, phone, _, back, again = seen[-7:]
    first = start if tasks_on(start) else lower
    assert all({anchor} if anchor else {*tasks_on(first)} & {*tasks_on(at)} for at in (lower, narrower, back))
    assert not anchor or all(anchor in at["shown"] for at in (first, lower, narrower, back))
    assert not anchor or phone["scrolled"] == again["scrolled"] == anchor
    assert not anchor or {at["on"] for at in (start, lower, narrower, phone, back, again)} == {start["on"]}
    assert ("drag", -900, 0) in moves or start is not first or tasks_on(back) == tasks_on(start)


@pytest.mark.parametrize(
    ("size", "listed"),
    [
        ([844, 390], True),  # phones held sideways
        ([956, 440], True),
        ([1180, 559], True),
        ([1180, 560], False),
        ([821, 560], False),
        ([820, 900], True),
    ],
)
def test_a_window_too_low_or_too_narrow_for_a_map_has_a_list(run, size: list[int], listed: bool) -> None:
    for seen in run(chain(), ("go", "map"), ("go", "LEND-8"), size=size)[1:]:
        assert ("<h3>Step 1</h3>" in seen["view"], bool(seen["shown"])) == (listed, not listed)


def test_the_list_of_a_low_window_has_the_room_round_it_that_it_has_on_a_phone(files) -> None:
    everywhere = files["app.css"].partition("@media")[0]
    assert ".sheet{padding:14px 16px 60px}" in everywhere and ".sheet section{margin-top:20px}" in everywhere


LOW, SIDEWAYS = [1000, 450], [932, 430]


@pytest.mark.parametrize(("moves", "anchor"), WROTE.values(), ids=WROTE)
def test_the_place_stays_when_the_height_alone_makes_a_list_of_the_map(
    run, moves: list[tuple], anchor: str | None
) -> None:
    sizes = [("resize", *size) for size in (WIDE, LOW, WIDE, LOW)]
    before, wide, low, back, again = run(chain(), ("go", "map"), *moves, *sizes, size=WIDE)[-5:]
    assert "<h3>Step 1</h3>" in low["view"] and low["shown"] == again["shown"] == []
    assert tasks_on(back) == tasks_on(wide) != []
    assert not anchor or (anchor in back["shown"] and low["scrolled"] == again["scrolled"] == anchor)
    assert not anchor or {at["on"] for at in (wide, low, back, again)} == {before["on"]}


def test_a_phone_that_is_turned_keeps_its_place_and_its_bars_move_nothing(run) -> None:
    sizes = [[932, 380], SIDEWAYS, [430, 932], SIDEWAYS]
    steps = [("focus", "view", "open", "LEND-8", 0), *[("resize", *size) for size in sizes]]
    seen = run(chain(), ("go", "map"), *steps, size=SIDEWAYS)[2:]
    assert [at["scrolled"] for at in seen] == [None, None, None, "LEND-8", "LEND-8"]
    assert {at["on"] for at in seen} == {"LEND-8"}


def test_the_bars_of_a_phone_do_not_scroll_its_list_back_to_the_open_task(run) -> None:
    steps = [("go", "LEND-8"), ("scroll",), ("resize", 932, 380), ("resize", 430, 932)]
    seen = run(chain(), ("go", "map"), *steps, size=SIDEWAYS)[2:]
    assert [at["scrolled"] for at in seen] == ["LEND-8", None, None, "LEND-8"]


@pytest.mark.parametrize(("size", "other"), [(WIDE, LOW), (LOW, WIDE), (SIDEWAYS, PHONE), (PHONE, SIDEWAYS)])
def test_a_window_that_changes_twice_at_once_shows_what_its_size_asks_for(run, size: list, other: list) -> None:
    steps = [("go", "LEND-8"), ("scroll",), ("resize", *other, 60), ("resize", *size), ("resize", *other)]
    opened, _, _, back, after = run(chain(), ("go", "map"), *steps, size=size)[2:]
    assert (back["shown"], back["view"], back["on"]) == (opened["shown"], opened["view"], "panel")
    assert bool(back["shown"]) == (size == WIDE) and bool(after["shown"]) == (other == WIDE)
    assert "LEND-8" in after["shown"] if other == WIDE else after["scrolled"] == "LEND-8"


def test_a_keyboard_that_makes_the_window_low_does_not_disturb_the_search(run) -> None:
    steps = [("type", "LEND-9"), ("resize", *LOW), ("click", "hits", "go", "LEND-9"), ("resize", *WIDE)]
    typed, low, chosen, back = run(chain(), ("go", "map"), *steps, size=WIDE)[2:]
    assert (typed["on"], low["on"], low["hits"]) == ("find", "find", typed["hits"])
    assert chosen["on"] == back["on"] == "panel" and "LEND-9" in back["shown"]


def test_an_open_task_that_a_sign_has_hidden_does_not_come_back(run) -> None:
    column = row(*(f"LEND-{number}" for number in range(2, 14)))
    steps, low = [("go", "map"), ("go", "LEND-6"), ("sign", "below"), ("resize", 1000, 560)], [1000, 580]
    on, after = run(column, *steps, size=low, around=180)[-2:]  # an edge of its card still stands under the sign
    assert tasks_on(on) == tasks_on(after) == ["LEND-8", "LEND-9"]


@pytest.mark.parametrize("back", [[("fit",)], [("go", "tasks"), ("go", "map")]])
def test_the_whole_map_and_a_tab_are_a_new_place(run, back: list[tuple]) -> None:
    steps = [("drag", -900, 0), *back, ("resize", 1000, 690), ("resize", 1000, 700)]
    first, *_, last = run(chain(), ("go", "map"), *steps, size=WIDE)[1:]
    assert tasks_on(last) == tasks_on(first)


def test_a_task_found_by_the_search_is_the_place_once_it_is_closed(run) -> None:
    found = [("type", "LEND-3"), ("click", "hits", "go", "LEND-3")]
    steps = [*found, ("sign", "right"), ("press", "Escape"), ("resize", 880, 700)]
    on, closed, after = run(chain(), ("go", "map"), *steps, size=WIDE)[-3:]
    assert closed["on"] == after["on"] == "find" and "LEND-3" not in on["shown"]
    assert "LEND-3" in closed["shown"] and "LEND-3" in after["shown"]


def test_a_heading_over_hidden_tasks_is_not_the_anchor(run) -> None:
    plan = chain()
    plan["tasks"] += [task(f"LEND-{number}", "Mow", "backlog", needs=["LEND-6"]) for number in range(20, 32)]
    before, after = run(plan, ("go", "map"), ("resize", 900, 700), size=[1100, 700])[-2:]
    assert "column-0" in before["shown"] and "LEND-2" not in before["shown"]
    assert {*tasks_on(before)} & {*tasks_on(after)}


def test_a_card_that_has_the_focus_is_in_view_on_the_next_tab(run) -> None:
    seen = run(chain(), ("go", "map"), ("node", "LEND-11"), ("go", "tasks"), size=WIDE)[-1]
    assert seen["on"] == seen["scrolled"] == "LEND-11"


def test_the_card_that_a_sign_gave_the_focus_is_the_place_and_not_the_open_one(run) -> None:
    column = row(*(f"LEND-{number}" for number in range(2, 14)))
    steps = [("go", "map"), ("go", "LEND-9"), ("sign", "below"), ("resize", 1000, 560)]
    on, after = run(column, *steps, size=[1000, 960], around=260)[-2:]
    assert on["on"] == "LEND-8" and "LEND-9" in on["shown"]  # the sign has nothing more to go on to
    assert after["on"] == "LEND-8" and "LEND-8" in after["shown"]


def test_an_edge_of_a_task_is_the_place_before_a_heading_that_is_whole(run) -> None:
    plan = chain()
    plan["tasks"] += [task(f"LEND-{number}", "Mow", "backlog", needs=["LEND-6"]) for number in range(20, 32)]
    before, after = run(plan, ("go", "map"), ("drag", 0, 620), ("resize", 860, 700), size=[1100, 700])[-2:]
    assert "column-0" in before["shown"] and tasks_on(before) == ["LEND-7"]
    assert "LEND-7" in after["shown"]


@pytest.mark.parametrize(("steps", "on"), [([], "LEND-6"), ([("go", "LEND-4")], "panel")])
def test_a_sign_with_the_focus_gives_it_on_when_the_window_becomes_a_list(run, steps: list[tuple], on: str) -> None:
    seen = run(chain(), ("go", "map"), *steps, ("sign", "right"), TO_LIST, size=[860, 700])
    assert seen[-2]["on"] == "right" and seen[-1]["on"] == on


def test_a_sign_beside_an_open_task_gives_the_focus_to_the_panel_when_the_window_gets_too_low(run) -> None:
    steps = [("go", "map"), ("go", "LEND-4"), ("sign", "right"), ("resize", 860, 450)]
    sign, low = run(chain(), *steps, size=[860, 700])[-2:]
    assert (sign["on"], low["on"], low["scrolled"]) == ("right", "panel", "LEND-4")


def test_the_tab_has_the_focus_when_no_task_can_and_a_reader_without_it_gets_none(run) -> None:
    away = [("drag", -5000, 0), ("focus", "view", "zoom", "1.2", 0)]
    assert run(chain(), ("go", "map"), *away, TO_LIST, size=WIDE)[-1]["on"] == "map"
    assert run(chain(), ("go", "map"), TO_LIST, size=WIDE)[-1]["on"] == "body"


def test_a_list_is_scrolled_only_when_the_window_goes_over_the_width_of_a_phone(run) -> None:
    sizes = [[690, 1000], [690, 940], WIDE, [990, 700], PHONE]
    steps = [("focus", "view", "open", "LEND-8", 0), *[("resize", *size) for size in sizes]]
    seen = run(chain(), ("go", "tasks"), *steps, size=PHONE)[2:]
    assert [at["scrolled"] for at in seen] == [None, None, None, "LEND-8", "LEND-8", "LEND-8"]
    assert {at["on"] for at in seen} == {"LEND-8"}


@pytest.mark.parametrize("tab", ["map", "tasks"])
@pytest.mark.parametrize("end", ["Escape", "Back"])
def test_a_task_closed_in_a_list_has_the_focus_there(run, tab: str, end: str) -> None:
    close = ("press", "Escape") if end == "Escape" else ("go", tab)
    on = ("click", "panel", "go", "LEND-9")
    first = ("focus", "view", "open", "LEND-8", 0)
    seen = run(chain(), ("go", tab), first, IN_LIST, on, close, size=PHONE)[-1]
    assert (seen["panel"], seen["on"], seen["scrolled"]) == ("", "LEND-9", "LEND-9")


@pytest.mark.parametrize("size", [WIDE, PHONE])
def test_back_after_a_done_task_goes_to_the_one_before_it_and_then_to_its_card(run, size: list[int]) -> None:
    plan = chain()
    plan["tasks"].append(task("LEND-20", "Buy a mower", "done"))
    plan["tasks"][9]["needs"].append("LEND-20")  # LEND-11, which is not among the first columns
    on = [("go", "LEND-11"), ("click", "panel", "go", "LEND-20"), ("go", "LEND-11"), ("go", "map")]
    done, again, closed = run(plan, ("go", "map"), *on, size=size)[3:]
    assert "Buy a mower" in done["panel"] and ">LEND-11</span>" in again["panel"]
    assert (closed["panel"], closed["on"]) == ("", "LEND-11")
    assert "LEND-11" in closed["shown"] if size == WIDE else closed["scrolled"] == "LEND-11"


@pytest.mark.parametrize("size", [SIDEWAYS, PHONE])
@pytest.mark.parametrize("tab", ["map", "tasks"])
def test_back_in_a_list_shows_the_card_of_a_task_that_the_search_opened(run, size: list[int], tab: str) -> None:
    steps = [("type", "LEND-9"), ("click", "hits", "go", "LEND-9"), ("scroll",), ("go", tab)]
    seen = run(chain(), ("go", tab), *steps, size=size)[-1]
    assert (seen["panel"], seen["on"], seen["scrolled"]) == ("", "find", "LEND-9")


def test_back_to_a_list_without_the_card_shows_what_has_the_focus(run) -> None:
    plan = chain()
    plan["tasks"].append(task("LEND-20", "Buy a mower", "done"))
    seen = run(plan, ("go", "map"), ("go", "LEND-20"), ("go", "map"), size=PHONE)[-1]
    assert (seen["panel"], seen["on"], seen["scrolled"]) == ("", "map", "map")


@pytest.mark.parametrize("size", [WIDE, PHONE])
def test_back_to_the_start_goes_to_the_task_that_was_opened_there(run, size: list[int]) -> None:
    *_, opened, closed = run(shed(), ("click", "view", "go", "LEND-9"), ("go", "start"), size=size)
    assert opened["on"] == "panel"
    assert (closed["panel"], closed["on"], closed["scrolled"]) == ("", "LEND-9", "LEND-9")


def test_a_line_to_a_card_that_is_not_shown_is_a_short_piece(run, files) -> None:
    fitted, on, dragged = run(chain(), ("go", "map"), ("sign", "right"), ("drag", -40, 0), size=[1000, 700])[1:]
    refs = [f"LEND-{number}" for number in range(2, 12)]
    for seen in (fitted, on):
        shown = tasks_on(seen)
        assert seen["lines"] == [list(pair) for pair in pairwise(shown)]
        before, after = refs[: refs.index(shown[0])], refs[refs.index(shown[-1]) + 1 :]
        into = [(before[-1], shown[0], "to")] if before else []
        out = [(shown[-1], after[0], "from")] if after else []
        assert {(*piece[:3],) for piece in seen["pieces"]} == {*into, *out} != set()
    assert (len(dragged["lines"]), dragged["pieces"]) == (9, [])
    assert ".world :is(.node,.edges path).cut{opacity:0" in files["app.css"]


def test_a_short_piece_goes_from_the_side_of_its_card_into_the_gap(run) -> None:
    first, on = run(chain(), ("go", "map"), ("sign", "right"), size=[860, 700])[1:]
    into = [piece[3] for piece in on["pieces"] if piece[2] == "to"]
    # A card is 180 wide and 100 high, and a column begins each 222: LEND-5 stands in the fourth, LEND-6 in the fifth.
    assert [piece[3] for piece in first["pieces"]] == [f"M846,50h{long}" for long in (20, 15, 10)]
    assert into == [f"M888,50h-{long}" for long in (20, 15, 10)]


def test_the_map_is_fitted_to_what_its_legend_leaves(run) -> None:
    first, _, again = run(chain(), ("go", "map"), TO_LIST, ("resize", *WIDE), size=WIDE, legend=60)[1:]
    assert first["camera"] == again["camera"]


def test_the_browser_does_not_scroll_the_map_under_its_own_place(files) -> None:
    assert ".viewport{overflow:clip}" in files["app.css"]


def test_the_map_is_drawn_when_only_work_of_another_epic_is_done(run) -> None:
    outside = [{"id": "PAY-2", "title": "Buy the till", "state": "done", "url": f"{TRACKER}PAY-2"}]
    plan = {**numbered(), "tasks": [task("LEND-2", "Mow", "in-progress", needs=["PAY-2"])], "outside": outside}
    seen = run(plan, ("go", "map"), size=[1440, 700])[1]
    assert (seen["message"], seen["shown"]) == ("", ["column-0", "LEND-2"])


def test_a_need_that_stands_twice_counts_once(run) -> None:
    plan = shed()
    plan["tasks"] = [{**one, "needs": one["needs"] * 2} if "needs" in one else one for one in plan["tasks"]]
    seen, panel = run(plan, ("go", "LEND-5"))
    assert jobs(seen["view"], "Can start now") == ["LEND-5", "LEND-7"]
    assert panel["panel"].count('data-go="LEND-4"') == 2  # in Builds on, and in the order


def test_a_layer_that_was_begun_builds_on_the_open_one_below_it(run) -> None:
    plan = shed()
    plan["tasks"] = [{**one, "state": "in-progress"} if one["id"] == "LEND-5" else one for one in plan["tasks"]]
    start, upper, lower = run(plan, ("go", "LEND-5"), ("go", "LEND-4"))
    assert "Builds on LEND-4 before that is done." in part(start["view"], "Also active")
    assert "Builds on LEND-4 Build the shelves" in words(upper["panel"]) and "Blocked by" not in upper["panel"]
    assert "Next layer LEND-5 builds on it. LEND-5 Hang the hooks In progress" in words(lower["panel"])


def test_done_work_is_not_spoken_of_as_open(run) -> None:
    tasks = [task("LEND-2", "Count", "done", needs=["LEND-3"]), task("LEND-3", "Sort", "in-progress")]
    lists = {"critical": ["LEND-2"], "stacks": [["LEND-2"]], "together": [["LEND-2", "LEND-3"]]}
    plan = {**numbered(), "tasks": tasks, **lists}
    start, first, second = run(refused(plan), ("go", "LEND-2"), ("go", "LEND-3"))
    assert part(start["view"], "The order") == ""
    assert "Blocked by" not in first["panel"] and "delays" not in first["panel"]
    assert "Can run at the same time" not in first["panel"] + second["panel"]


def test_a_held_task_that_was_begun_stands_under_held_only(run) -> None:
    plan = shed()
    plan["tasks"] = [{**one, "held": "Rain", "next": None} if one["id"] == "LEND-4" else one for one in plan["tasks"]]
    [seen] = run(refused(plan))
    assert jobs(seen["view"], "Also active") == []
    assert jobs(seen["view"], "Held") == ["LEND-4", "LEND-9"]


def test_the_tasks_stand_in_groups_and_each_stands_in_one(run) -> None:
    seen = run(shed(), ("go", "tasks"))[1]
    groups = re.findall(
        r"<section[^>]*>(?:<h3[^>]*>|<details.*?<summary>)([^<(]*).*?</section>", seen["view"], re.DOTALL
    )
    assert [title.strip() for title in groups] == [
        "Active",
        "Queue",
        "Held",
        "Not cut yet: there is no ticket yet",
        "Work of other epics",
        "Done",
    ]
    found = [ids(section) for section in re.findall(r"<section.*?</section>", seen["view"], re.DOTALL)]
    assert found == [
        ["LEND-3", "LEND-4", "LEND-7", "LEND-10"],
        ["LEND-5", "LEND-6", "LEND-8"],
        ["LEND-9"],
        ["later-1"],
        ["PAY-7", "PAY-2", "PAY-3"],
        ["LEND-2"],
    ]


@pytest.mark.parametrize(("count", "is_open"), [(5, True), (6, False)])
def test_a_long_list_of_done_tasks_is_closed_until_one_is_wanted(run, count: int, is_open: bool) -> None:
    plan = {**numbered(), "tasks": [task(f"LEND-{n}", "Count", "done") for n in range(count)]}
    _, tasks, opened = run(plan, ("go", "tasks"), ("go", "LEND-2"))
    assert ('data-fold="done" open' in tasks["view"]) is is_open
    assert 'data-fold="done" open' in opened["view"]
    assert (
        run(plan, ("go", "map"), ("click", "view", "list", "list-done"))[2]["view"].count('data-fold="done" open') == 1
    )


@pytest.mark.parametrize(
    ("ref", "shown"),
    [
        (
            "LEND-2",
            [
                "Task LEND-2",
                "Comes after it LEND-3 Label the tools In review LEND-4 Build the shelves",
                "The pull request",
            ],
        ),
        ("LEND-3", ["Came before it LEND-2 Count the tools ✓ Done", "LEND-3 in the tracker The pull request"]),
        (
            "LEND-5",
            [
                "Hang the hooks, and it works.",
                "Start it with /sy:spec LEND-5 Copy Run it while the ticket still says Backlog.",
                "Builds on LEND-5 can start now, before LEND-4 is done. LEND-4 Build the shelves In progress",
                "Blocks LEND-6 Paint the outlines Backlog",
                "The order Layer 2 of 3 of a stack: LEND-4 → LEND-5 → LEND-6",
                "On the critical path",
            ],
        ),
        (
            "LEND-4",
            [
                "To go on, while the ticket says In progress: /sy:ship LEND-4",
                "Next layer LEND-5 builds on it and can start now. LEND-5 Hang the hooks Backlog Came before it LEND-2",
                "Can run at the same time as LEND-7 .",
            ],
        ),
        ("LEND-6", ["What to run Nothing yet. It waits for LEND-5 ."]),
        ("LEND-7", ["Spike LEND-7", "The question: Which five people borrow most?", "Start it with /sy:spike LEND-7"]),
        ("LEND-9", ["Held until: The roof is repaired"]),
        ("LEND-10", ["Waits for a person Ana signs the lease"]),
        (
            "later-1",
            [
                "Report later-1",
                "Not cut yet no ticket yet",
                "Nothing yet. It waits for LEND-9 , PAY-7 .",
                "Blocked by LEND-9 Open the shed Backlog PAY-7 Open the till In progress",
                "Came before it PAY-2 Buy the till ✓ Done",
            ],
        ),
        ("PAY-7", ["Other epic PAY-7", "Blocks later-1 Take a deposit Not cut yet", "PAY-7 in the tracker"]),
    ],
)
def test_a_panel_says_everything_about_its_task(run, ref: str, shown: list[str]) -> None:
    panel = words(run(shed(), ("go", ref))[1]["panel"])
    assert [text for text in shown if text not in panel] == []


@pytest.mark.parametrize(
    ("ref", "tab"), [("LEND-2", "tasks"), ("PAY-2", "tasks"), ("PAY-3", "tasks"), ("PAY-7", "map"), ("LEND-5", "map")]
)
def test_a_task_opens_where_it_is_drawn(run, ref: str, tab: str) -> None:
    seen = run(shed(), ("go", ref))[1]
    assert ref in ids(seen["view"])
    assert ("What comes before what" if tab == "map" else "Every task") in seen["head"]


def test_a_number_is_shown_with_its_sign_and_found_without_it(run) -> None:
    plan = numbered()
    for address in ("41", "#41"):  # a browser gives the address of #41 as either
        assert '<span class="ref">#41</span>' in run(plan, ("go", address.lstrip("#")))[1]["panel"]
    opened = run(plan, ("go", "4"))[1]["panel"]
    assert 'After <a href="#41" data-go="41">#41</a> the lawn is green, not before #99.' in opened
    for typed in ("#41", "41"):
        assert words(run(plan, ("type", typed))[1]["hits"]).startswith("#41 Mow the lawn")


def test_an_address_finds_a_task_in_any_case_and_says_when_there_is_none(run) -> None:
    _, found, missing, other = run(shed(), ("go", "lend-5"), ("go", "LEND-99"), ("go", "nowhere"))
    assert "Hang the hooks" in found["panel"]
    assert words(missing["head"]) == "LEND-99 is not in this plan."
    assert words(other["head"]) == "nowhere is not in this plan."
    assert words(run(numbered(), ("go", "99"))[1]["head"]) == "#99 is not in this plan."


def test_an_id_without_a_number_is_shown_by_the_search_too(run) -> None:
    plan = {**numbered(), "tasks": [task("later-shelf", "Build a shelf", "not cut yet")]}
    assert words(run(plan, ("type", "build"))[1]["hits"]).startswith("later-shelf Build a shelf")


def test_an_id_with_strange_signs_opens(run) -> None:
    odd = 'shed/yard#4 "b"'
    plan = {**numbered(), "tasks": [{**task(odd, "Count", "ready", next=f"/sy:ship {odd}"), "url": f"{TRACKER}4"}]}
    key = "shed%2Fyard%234%20%22b%22"
    _, tasks, opened = run(plan, ("go", "tasks"), ("click", "view", "open", key))
    assert ids(tasks["view"]) == [key]
    assert "shed/yard#4 &#34;b&#34;" in opened["panel"]


def test_the_search_reads_what_a_task_is_for(run) -> None:
    for typed, title in (("five people", "Who borrows most?"), ("roof", "Open the shed"), ("lease", "Rent the ground")):
        assert title in run(shed(), ("type", typed))[1]["hits"]


def test_copy_writes_the_command_and_says_so_for_a_while(run) -> None:
    command = "/sy:spec LEND-5"
    _, copied, later = run(shed(), ("click", "view", "copy", command), ("wait", 5000), clipboard="takes")
    assert (copied["copied"], copied["selected"], copied["news"], copied["notice"]) == ([command], [], "Copied", True)
    assert (later["news"], later["notice"]) == ("", False)
    assert re.search(rf'data-copy="{command}"[^>]*>Copy</button>', copied["view"])


@pytest.mark.parametrize("clipboard", ["refuses", None])
def test_a_browser_that_refuses_to_copy_gets_the_command_selected(run, clipboard: str | None) -> None:
    seen = run(shed(), ("click", "view", "copy", "/sy:spec LEND-5"), clipboard=clipboard)[1]
    assert seen["copied"] == []
    assert seen["selected"] == ['beside data-copy="/sy:spec LEND-5"']
    assert "The command is selected" in seen["news"]


def test_hostile_text_is_text_in_every_place(run) -> None:
    plan = shed()
    for one in [*plan["tasks"], *plan["outside"]]:
        one["title"] += EVIL
        for name in ("outcome", "next", "person", "held", "question"):
            if name in one:
                one[name] += EVIL
    plan["epic"] = {**EPIC, "title": EVIL, "goal": EVIL}
    plan |= {"by": EVIL, "changed": [EVIL], "phases": [{"title": EVIL, "state": EVIL}]}
    plan["room"] = {"url": "https://room.example.com/r", "epic": EVIL, "answers": [{"ref": EVIL, "title": EVIL}]}
    steps = [("go", one["id"]) for one in [*plan["tasks"], *plan["outside"]]]
    for seen in run(plan, *steps, ("go", "map"), ("go", "tasks"), ("go", "start"), ("type", "onerror")):
        drawn = "".join(seen[name] for name in ("title", "sub", "head", "view", "panel", "hits"))
        assert SHOWN_EVIL in drawn
        assert "<img" not in drawn and "<script" not in drawn and "<!--" not in drawn


@pytest.mark.parametrize("url", ["javascript:run()", "http://example.com", '"onclick="run()'])
def test_only_a_safe_web_address_becomes_a_link(run, url: str) -> None:
    plan = {**numbered(), "tasks": [{**task("LEND-2", "Count", "in-review"), "url": url, "pr": url}]}
    opened = run(refused(plan), ("go", "LEND-2"))[1]["panel"]
    assert "Links" not in opened and "<a " not in opened


def test_a_page_without_a_plan_yet_says_where_the_plan_is(run) -> None:
    [seen] = run({"epic": {"id": "LEND-1", "title": EVIL, "url": f"{TRACKER}LEND-1"}})
    assert SHOWN_EVIL in seen["message"] and "<img" not in seen["message"]
    assert "The plan is in the tracker: LEND-1 . A picture of it comes here with the next checkpoint." in words(
        seen["message"]
    )
    assert f'href="{TRACKER}LEND-1"' in seen["message"]
    assert seen["view"] == ""


@pytest.mark.parametrize(
    "script",
    [None, "", "const PLAN = {", "const PLAN = null;", "const PLAN = [];", "const PLAN = nothing;", "const PLAN = {};"]
    + [f"const PLAN = {json.dumps({'epic': EPIC, 'tasks': tasks})};" for tasks in ("text", [None], [{"id": 4}])],
)
def test_a_plan_that_is_missing_or_broken_is_said_in_words(run, script: str | None) -> None:
    [seen] = run(script, faulty=True)
    assert seen["logged"] == ["TypeError"]
    assert words(seen["message"]).startswith("This plan cannot be shown The file with the plan is missing or broken.")
    assert seen["view"] == ""
    assert ("tracker: LEND-1 ." in words(seen["message"])) is ("LEND-1" in (script or ""))


def test_a_script_that_never_runs_leaves_words_on_the_page(files) -> None:
    assert (
        "If this text stays, the page cannot be drawn here. The plan itself is in the tracker." in files["index.html"]
    )
