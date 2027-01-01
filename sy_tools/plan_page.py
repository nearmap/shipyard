#!/usr/bin/env python3
"""Checks a plan that is written as data, and makes its checkpoint comment and its page from it.

  plan-page empty OUT --id ID --title TITLE --url URL
      For an Epic that has no page yet. Writes OUT/page/, which says that the plan is in the tracker, and prints the
      title to publish it with.
  plan-page make PLAN.json --out OUT --max-active N --draft
      For the go-ahead, before any ticket is written. Writes OUT/draft.md, to show and not to post.
  plan-page make PLAN.json --out OUT --max-active N
      Once every task is in the tracker. Writes OUT/checkpoint.md, the text that the `plan` record posts, and OUT/page/,
      and prints how to publish it.

N is `plan.max_active_tasks` as the session resolved it for its own repository. A relative path starts at the folder the
command is run from. Exit 0 when done, 1 when the plan is refused (every fault is named, nothing is written), 2 on bad
arguments or a file that cannot be read.

PLAN.json is one object. A text is one line. A link starts with https://. Leave out a field that has nothing to say.
  epic        id, title, url, and goal: the North Star in one or two sentences
  checkpoint  the number of this checkpoint
  date        its day, YYYY-MM-DD
  by          who runs the plan: their name as the session knows it, else `git config user.name`, else ask
  tasks       every child of the Epic and every queued piece of work, in the order of the plan
Only when there is one:
  page        url; by: who made it; updated: true when this run publishes over it, false when it cannot
  room        url; epic: its reference in the room; answers: a list of ref and title
  outside     work of another epic that a task waits for: a list of id, title, state and url, as in a task
  changed     what changed since the last plan and why, a list of texts
  critical    the ids of the critical path, first to last; each waits for the one before it while both are undone
  stacks      lists of ids, bottom layer first; each needs the one below it directly while both are undone
  together    lists of ids that can run at the same time; none waits for another
  phases      the conceptual ladder: a list of title and state, both in your own words

A task has id, title, state, and what else is true of it:
  id          as people write it: SHOP-41 or #41. later-1 for work with no ticket yet: a later plan keeps it for the
              same work; new-1, only in a draft, for a ticket that this plan creates
  state       backlog, ready-to-spec, ready, in-progress, in-review, done, "ready or in progress", or "not cut yet"
              for work with no ticket
  url         its ticket. Not for "not cut yet", and not needed for new-1
  outcome     what is there when it is done. Needed until then
  kind        task, bug, spike or report. Without it: task
  needs       the ids it waits for, of tasks or outside. For a decomposed or superseded task name what replaced it
  next        the exact command to run now. It starts with /sy: and names the id
  person      what only a person does, and who
  held        the trigger it is held on
  question    what a spike answers. Needed until it is done
  pr          the link to its PR, or to its report

A task can start when it is in backlog, ready-to-spec or ready, is not held, and needs nothing that is not done. It can
also start when all that it needs is done but the stack layer directly below it, while that layer is not held and itself
needs nothing that is not done.
- A task that can start has next or person. A task in review has pr or person.
- A task has no next when it is held, done, not cut yet, or in backlog and cannot start.
- ready-to-spec to in-review is active. Over N active tasks, those not yet in progress go back to backlog,
  held until another is done.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Iterator
from dataclasses import dataclass
import io
from itertools import combinations, pairwise
import json
from pathlib import Path
import re
import sys
from typing import Any

from .atomic import atomic_write
from .command_input import Refused, given_path, is_date, quoted, read_json, read_text
from .page_files import joined
from .plain_text import one_line, plain_line, rich_line

PAGE = Path(__file__).resolve().parents[1] / "skills" / "plan" / "page"
DONE, NOT_CUT, IN_REVIEW, BACKLOG = "done", "not cut yet", "in-review", "backlog"
NOT_BEGUN = ("ready-to-spec", "ready")
BEGUN = ("in-progress", "ready or in progress", IN_REVIEW)
ACTIVE = (*NOT_BEGUN, *BEGUN)
STATES = (BACKLOG, *ACTIVE, DONE, NOT_CUT)
KINDS = ("task", "bug", "spike", "report")
NEW = re.compile(r"(?<![\w-])new-[0-9]+(?![\w-])")
NO_POST = "This is a draft of the plan, for the go-ahead. Do not post it."

Json = dict[str, Any]
# Says what is wrong with the value at a place; the last argument is whether the plan is a draft.
Check = Callable[[str, Any, bool], Iterator[str]]
Form = dict[str, tuple[Check, bool]]


# ---- the form of the plan file ----


def _text(where: str, value: Any, draft: bool) -> Iterator[str]:
    yield from _id(where, value, draft)
    if not draft and isinstance(value, str) and (left := NEW.search(value)):
        yield f"{where} still says {left[0]}: create that ticket and write its real id"


def _id(where: str, value: Any, draft: bool) -> Iterator[str]:
    if not isinstance(value, str):
        yield f"{where} is no text: write it as one"
    elif not value.strip():
        yield f"{where} is empty: write it, or leave it out"
    elif value.splitlines() != [value]:
        yield f"{where} has a line break: write it on one line"


def _link(where: str, value: Any, draft: bool) -> Iterator[str]:
    whole = isinstance(value, str) and value.isprintable() and re.fullmatch(r"https://[^\s<>\"'`]+", value)
    if not whole:
        yield f"{where} is no link: write it from https:// on, with no space, quote, < or > in it"


def _day(where: str, value: Any, draft: bool) -> Iterator[str]:
    if not is_date(value):
        yield f"{where} is no day: write it as YYYY-MM-DD"


def _number(where: str, value: Any, draft: bool) -> Iterator[str]:
    if type(value) is not int or value < 1:
        yield f"{where} is no number of a checkpoint: write 1 or more, without quotes"


def _yes_or_no(where: str, value: Any, draft: bool) -> Iterator[str]:
    if type(value) is not bool:
        yield f"{where} is neither true nor false: write one of them, without quotes"


def _word(*choices: str) -> Check:
    def check(where: str, value: Any, draft: bool) -> Iterator[str]:
        if value not in choices:
            yield f"{where} is {quoted(value)}: write one of {', '.join(choices)}"

    return check


def _list(one: Check) -> Check:
    def check(where: str, value: Any, draft: bool) -> Iterator[str]:
        if not isinstance(value, list):
            yield f"{where} is no list: write it in [ ]"
            return
        for number, entry in enumerate(value, start=1):
            yield from one(f"{where}, number {number}", entry, draft)

    return check


def _object(form: Form) -> Check:
    def check(where: str, value: Any, draft: bool) -> Iterator[str]:
        if not isinstance(value, dict):
            yield f"{where} is no object: write its fields in {{ }}"
            return
        name = _called(where, value)
        for key in value:
            if key not in form:
                yield f"{name}: {quoted(key)} is no field here: leave it out, or use one that `plan-page --help` names"
        for key, (one, needed) in form.items():
            if key in value:
                yield from one(f"{name}: {key}", value[key], draft)
            elif needed:
                yield f"{name}: {key} is missing: add it"

    return check


def _called(where: str, value: Json) -> str:
    """What a fault calls this object: its id when it has one."""
    own = value.get("id")
    return plain_line(own) if isinstance(own, str) and own.strip() else where


def _work(form: Form) -> Check:
    """A task or work outside: what its state asks for comes on top of its form."""

    def check(where: str, value: Any, draft: bool) -> Iterator[str]:
        yield from _object(form)(where, value, draft)
        state = value.get("state") if isinstance(value, dict) else None
        if state not in STATES:
            return
        name = _called(where, value)
        if state == NOT_CUT and "url" in value:
            yield f"{name} is {NOT_CUT} and has url: leave url out, or give the state of its ticket"
        # An id that is still `new-1` outside a draft is a fault of its own.
        if state != NOT_CUT and "url" not in value and not NEW.fullmatch(name):
            yield f"{name}: url is missing: add the link to its ticket"
        if state == DONE:
            return
        if "outcome" in form and "outcome" not in value:
            yield f"{name}: outcome is missing: say what is there when it is done"
        if value.get("kind") == "spike" and "question" not in value:
            yield f"{name}: question is missing: say what the spike answers"

    return check


OUTSIDE: Form = {"id": (_text, True), "title": (_text, True), "state": (_word(*STATES), True), "url": (_link, False)}
TASK: Form = OUTSIDE | {
    "kind": (_word(*KINDS), False),
    "needs": (_list(_id), False),
    "pr": (_link, False),
    **{name: (_text, False) for name in ("outcome", "next", "person", "held", "question")},
}
EPIC: Form = {"id": (_text, True), "title": (_text, True), "url": (_link, True)}
PLAN: Form = {
    "epic": (_object(EPIC | {"goal": (_text, True)}), True),
    "checkpoint": (_number, True),
    "date": (_day, True),
    "by": (_text, True),
    "tasks": (_list(_work(TASK)), True),
    "page": (_object({"url": (_link, True), "by": (_text, True), "updated": (_yes_or_no, True)}), False),
    "room": (
        _object(
            {
                "url": (_link, True),
                "epic": (_text, True),
                "answers": (_list(_object({"ref": (_text, True), "title": (_text, True)})), False),
            }
        ),
        False,
    ),
    "outside": (_list(_work(OUTSIDE)), False),
    "changed": (_list(_text), False),
    "critical": (_list(_id), False),
    "stacks": (_list(_list(_id)), False),
    "together": (_list(_list(_id)), False),
    "phases": (_list(_object({"title": (_text, True), "state": (_text, True)})), False),
}


# ---- the rules on the plan as a whole ----


@dataclass(frozen=True)
class Work:
    """One task, or work of another epic. A field that is absent, or that has not its form, is empty."""

    id: str
    state: str
    needs: list[str]
    title: str = ""
    url: str = ""
    kind: str = ""
    outcome: str = ""
    next: str = ""
    person: str = ""
    held: str = ""
    question: str = ""
    pr: str = ""


class Plan:
    """What the rules and the checkpoint read from a plan file, which may still be wrong in any way."""

    def __init__(self, data: Json) -> None:
        self.tasks = _all_work(data.get("tasks"))
        self.outside = _all_work(data.get("outside"))
        self.critical = _ids(data.get("critical"))
        self.stacks = [_ids(one) for one in _entries(data.get("stacks"))]
        self.together = [_ids(one) for one in _entries(data.get("together"))]
        self.own = {task.id: task for task in self.tasks}
        self.known = {one.id: one for one in self.outside} | self.own
        self._layers = {pair for stack in self.stacks for pair in pairwise(stack)}

    def open_blockers(self, task: Work) -> list[str]:
        """What the task waits for now, each once."""
        return [one for one in dict.fromkeys(task.needs) if one not in self.known or self.known[one].state != DONE]

    def layer_below(self, task: Work) -> Work | None:
        """The stack layer directly below, when that is all the task still needs."""
        blockers = self.open_blockers(task)
        return self.own.get(blockers[0]) if len(blockers) == 1 and (blockers[0], task.id) in self._layers else None

    def startable(self, task: Work) -> bool:
        """Whether nothing but a command or a person is missing for the task to start."""
        if task.state not in (BACKLOG, *NOT_BEGUN) or task.held:
            return False
        below = self.layer_below(task)
        return not self.open_blockers(below or task) and not (below and below.held)

    def builds_on(self, task: Work) -> bool:
        """Whether the task goes on, or can start, although the layer below it is not done."""
        return self.layer_below(task) is not None and (task.state in BEGUN or self.startable(task))

    def both_open(self, one: str, other: str) -> bool:
        """Whether both ids are tasks that are not done: once either is, no blocker has to join them."""
        return all(ref in self.own and self.own[ref].state != DONE for ref in (one, other))

    def until_done(self, ids: list[str]) -> list[str]:
        """The ids of a path or a stack, or none once all of it is done."""
        return ids if any(self.own[one].state != DONE for one in ids) else []

    def waits_for(self, task: Work) -> set[str]:
        """Every id that the task waits for, directly or through work that is not done."""
        found: set[str] = set()
        left = list(task.needs)
        while left:
            one = left.pop()
            if one not in found:
                found.add(one)
                if one in self.known and self.known[one].state != DONE:
                    left += self.known[one].needs
        return found


def _entries(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _ids(value: Any) -> list[str]:
    return [one for one in _entries(value) if isinstance(one, str)]


def _all_work(value: Any) -> list[Work]:
    names = ("title", "url", "kind", "outcome", "next", "person", "held", "question", "pr")
    return [
        Work(
            one["id"],
            one["state"] if one.get("state") in STATES else "",
            _ids(one.get("needs")),
            **{name: one[name].strip() for name in names if isinstance(one.get(name), str)},
        )
        for one in _entries(value)
        if isinstance(one, dict) and isinstance(one.get("id"), str) and one["id"].strip()
    ]


def _named(ids: list[str]) -> str:
    return ", ".join(map(rich_line, ids))


def _names(plan: Plan) -> Iterator[str]:
    """Ids that stand twice, and ids that name nothing."""
    seen: dict[str, str] = {}
    for one in (*plan.tasks, *plan.outside):
        key = one.id.casefold().removeprefix("#")
        if key in seen:
            yield f"{_named([seen[key], one.id])}: one id twice: keep one entry, or correct the id"
        seen.setdefault(key, one.id)
    for task in plan.tasks:
        for one in dict.fromkeys(task.needs):
            if one not in plan.known:
                yield (
                    f"{_named([task.id])}: needs names {_named([one])}, which is in neither tasks nor outside:"
                    " correct the id, or add that work"
                )
    for name, ids in (
        ("critical", plan.critical),
        *(("stacks", stack) for stack in plan.stacks),
        *(("together", group) for group in plan.together),
    ):
        for one in dict.fromkeys(ids):
            if one not in plan.own:
                yield f"{name} names {_named([one])}, which is not in tasks: correct the id, or take it out"


def _circles(plan: Plan) -> Iterator[str]:
    """Each circle of tasks once."""
    for task in plan.tasks:
        if task.id in task.needs:
            yield f"{_named([task.id])} needs itself: take it out of its needs"
    left = {one: [need for need in task.needs if need != one] for one, task in plan.own.items()}
    while left:
        left = {one: [need for need in needs if need in left] for one, needs in left.items()}
        if free := [one for one, needs in left.items() if not needs]:
            left = {one: needs for one, needs in left.items() if one not in free}
            continue
        # Everything that is left waits for something that is left, so the walk comes back to its own path.
        path = [next(iter(left))]
        while (step := left[path[-1]][0]) not in path:
            path.append(step)
        circle = path[path.index(step) :]
        yield f"{' waits for '.join(map(plain_line, [*circle, step]))}, a circle: take one of these out of needs"
        left = {one: needs for one, needs in left.items() if one not in circle}


def _order(plan: Plan) -> Iterator[str]:
    """The critical path, the stacks and what runs at the same time, against `needs`."""
    for first, then in pairwise(plan.critical):
        if plan.both_open(first, then) and first not in plan.waits_for(plan.own[then]):
            yield (
                f"critical: {_named([then])} does not wait for {_named([first])}, the one before it:"
                " add that to its needs, or correct the path"
            )
    for below, layer in (pair for stack in plan.stacks for pair in pairwise(stack)):
        if plan.both_open(below, layer) and below not in plan.own[layer].needs:
            yield (
                f"stacks: {_named([layer])} does not need {_named([below])}, the layer below it:"
                " add that to its needs, or correct the stack"
            )
    for group in plan.together:
        undone = [plan.own[one] for one in dict.fromkeys(group) if one in plan.own and plan.own[one].state != DONE]
        for one, other in combinations(undone, 2):
            for task, blocker in ((one, other), (other, one)):
                if blocker.id in plan.waits_for(task):
                    yield (
                        f"together: {_named([task.id])} waits for {_named([blocker.id])}:"
                        " take one of them out of this list"
                    )


def _cap(plan: Plan, most: int) -> Iterator[str]:
    over = sum(task.state in ACTIVE for task in plan.tasks) - most
    can_wait = [task.id for task in plan.tasks if task.state in NOT_BEGUN]
    if over > 0 and can_wait:
        many = min(over, len(can_wait))
        yield (
            f"{over + most} tasks are active and the cap is {most}: put {many} of {_named(can_wait)} back in backlog,"
            " held until another is done"
        )


def _next_steps(plan: Plan) -> Iterator[str]:
    for task in plan.tasks:
        name = _named([task.id])
        if plan.startable(task) and not (task.next or task.person):
            yield f"{name} can start and has neither next nor person: add the command, or who does it"
        if task.state == IN_REVIEW and not (task.pr or task.person):
            yield f"{name} is in review and has neither pr nor person: add the link, or who reviews it"
        if task.state == DONE and task.held:
            yield f"{name} is done and has held: leave held out"
        if not task.next:
            continue
        if task.state in (DONE, NOT_CUT):
            yield f"{name} is {task.state} and has next: leave next out"
        elif task.held:
            yield f"{name} is held and has next: leave next out until its trigger is met"
        elif task.state == BACKLOG and not plan.startable(task):
            yield f"{name} cannot start before {_named(plan.open_blockers(task))} and has next: leave next out"
        if not task.next.startswith("/sy:"):
            yield f"{name}: next does not start with /sy:: write the command alone, and what a person does in person"
        if not re.search(rf"(?<![\w-]){re.escape(task.id)}(?![\w-])", task.next):
            yield f"{name}: next does not name {name}: write the id in the command"


def faults(data: Any, most: int, draft: bool = False) -> list[str]:
    """Everything that is wrong with a plan, each with what to do; `most` is the cap on active tasks."""
    if not isinstance(data, dict):
        return ["the plan is no object: write its fields in { }"]
    plan = Plan(data)
    none = ["tasks is empty: add at least one task"] if data.get("tasks") == [] else []
    form = _object(PLAN)("the plan", data, draft)
    return [*form, *none, *_names(plan), *_circles(plan), *_order(plan), *_cap(plan, most), *_next_steps(plan)]


# ---- what the commands write ----


def page_line(page: Json) -> str:
    """The first line of the Epic's body, which the checkpoint has too."""
    # In angle brackets every tracker makes a link of it and keeps the address readable.
    return f"Plan page: <{page['url']}> by {plain_line(page['by'])}"


def checkpoint(data: Json) -> str:
    """The checkpoint comment of a plan without faults."""
    plan, page = Plan(data), data.get("page")
    undone = [task for task in plan.tasks if task.state != DONE]
    now = [task for task in undone if task.state in ACTIVE or plan.startable(task)]
    open_together = [[one for one in group if plan.own[one].state != DONE] for group in plan.together]
    order = [
        *_chain("Critical path", " → ", plan.until_done(plan.critical)),
        *(line for stack in plan.stacks for line in _chain("Stack", " → ", plan.until_done(stack))),
        *(line for group in open_together if len(group) > 1 for line in _chain("At the same time", ", ", group)),
    ]
    phases = [f"- {_opening(f'{one["title"]}: {one["state"]}')}" for one in data.get("phases", [])]
    parts = [f"# Current plan (checkpoint {data['checkpoint']}, {data['date']})"]
    if page:
        parts.append(page_line(page))
        if not page["updated"]:
            # A page starts private, so a reader of the ticket may not be able to open it.
            who = plain_line(page["by"])
            parts.append(f"It shows an earlier plan; {who} can update it, and share it with anyone who cannot open it.")
    if room := data.get("room"):
        parts.append(f"Room: <{room['url']}> {plain_line(room['epic'])}")
        if answers := [f"{rich_line(one['ref'])} {rich_line(one['title'])}" for one in room.get("answers", [])]:
            parts.append(f"It rests on: {'; '.join(answers)}")
    for title, lines in (
        ("What changed", [f"- {_opening(one)}" for one in data.get("changed", [])]),
        ("Active, or can start now", [_lines(plan, task) for task in now] or ["No task is active."]),
        ("Queue", [_lines(plan, task) for task in undone if task not in now]),
        ("Work of other epics", [_elsewhere(one) for one in plan.outside]),
        ("Order", order),
        ("Phases", phases),
    ):
        if lines:
            parts += [f"## {title}", "\n".join(lines)]
    return "\n\n".join(parts) + "\n"


def _opening(text: str) -> str:
    """A text that stands first in a list's line, where a mark such as `>` or `1.` would open a block and be lost."""
    marks = r"^(\d{1,9}(?=[.)](?: |$))|(?=(?:#{1,6}|[-+*])(?: |$)|>|\[[^]]*\]:|\[[ xX]\] ))"
    return re.sub(marks, r"\1\\", rich_line(text))


def _chain(title: str, between: str, ids: list[str]) -> list[str]:
    return [f"- {title}: {between.join(map(plain_line, ids))}"] if ids else []


def _elsewhere(work: Work) -> str:
    link = f", <{work.url}>" if work.url else ""
    return f"- {_named([work.id])}, {rich_line(work.title)}: {work.state}{link}"


def _command(text: str) -> str:
    """A command that a person can copy whole from the tracker, with each space and tab inside it."""
    fence = "`" * (1 + max(map(len, re.findall("`+", text)), default=0))
    return f"{fence} {text} {fence}" if "`" in text else f"`{text}`"


def _lines(plan: Plan, task: Work) -> str:
    said = {
        "State": task.state,
        "Builds on" if plan.builds_on(task) else "Waits for": _named(plan.open_blockers(task)),
        "Held until": rich_line(task.held),
        "Question": rich_line(task.question),
        "Next": _command(task.next) if task.next else "",
        "Person": rich_line(task.person),
        "Report" if task.kind in ("spike", "report") else "PR": f"<{task.pr}>" if task.pr else "",
    }
    # Without a ticket, this comment is the only place in the tracker that can hold the title.
    title = "" if task.url else f", {rich_line(task.title)}"
    kind = f" ({task.kind})" if title and task.kind not in ("", "task") else ""
    first = f"- {_named([task.id])}{title}{kind}: {rich_line(task.outcome)}"
    return "\n".join([first, *(f"  - {name}: {text}" for name, text in said.items() if text)])


def _page(plan: Json) -> dict[str, str]:
    """The page's files by their names, with the plan beside them as data."""
    # Escaped to ASCII, and without `<`, no text can end the line or the script that holds it.
    data = json.dumps(plan, separators=(",", ":")).replace("<", "\\u003c")
    return joined(PAGE) | {"plan.js": f"const PLAN = {data};\n"}


def _write(out: Path, files: dict[str, str]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        atomic_write(out / name, text)


# ---- the commands ----


def _empty(args: argparse.Namespace) -> int:
    epic = {"id": args.id, "title": args.title, "url": args.url}
    if wrong := list(_object(EPIC)("the epic", epic, True)):
        raise Refused(*wrong)
    files = _page({"epic": epic})
    _write(args.out / "page", files)
    print(f"page: {args.out / 'page'}: publish {', '.join(files)} in one call, as a new page")
    print(f"title: {args.id} {args.title}: plan")
    return 0


def _make(args: argparse.Namespace) -> int:
    data = read_json(read_text(args.plan), str(args.plan))
    if wrong := faults(data, args.max_active, args.draft):
        raise Refused(*wrong)
    text, page = checkpoint(data), data.get("page")
    if args.draft:
        _write(args.out, {"draft.md": f"{NO_POST}\n\n{text}"})
        print(f"draft: {args.out / 'draft.md'}: show it for the go-ahead, and do not post it")
        return 0
    files = _page(data) if page and page["updated"] else {}
    _write(args.out, {"checkpoint.md": text})
    print(f"checkpoint: {args.out / 'checkpoint.md'}: the `plan` record posts this text, so leave `human` empty")
    if page:
        print(f"first line of the Epic's body: {page_line(page)}")
    if not files:
        why = "`page.updated` is false" if page else "the plan has no `page`"
        print(f"No page files were written: {why}")
        if page:
            who = one_line(page["by"])
            print(f"  tell the person: it shows an earlier plan, and only {who} can update it, or share it")
        return 0
    _write(args.out / "page", files)
    print(f"page: {args.out / 'page'}: publish {', '.join(files)} in one call over {page['url']}")
    print("  each time all of them: the page's own code can be newer than what stands there")
    print("  title: leave it out, and the page keeps the one it has")
    print("  base_version: the version that was read first")
    print("  shared_live: what `get_artifact` gave as `read`; leave it out when that is `owner`")
    print("  artifact_title: the page's title, only when `read` is `public`")
    return 0


def _count(text: str) -> int:
    if int(text) < 1:
        raise argparse.ArgumentTypeError("the cap is a whole number, 1 or more")
    return int(text)


def _parser() -> argparse.ArgumentParser:
    raw = argparse.RawDescriptionHelpFormatter
    parser = argparse.ArgumentParser(prog="plan-page", description=__doc__, formatter_class=raw)
    commands = parser.add_subparsers(required=True, metavar="{empty,make}")
    fields = "The fields of the plan: `plan-page --help`"
    empty = commands.add_parser("empty", help="the page of an Epic before its first plan", description=fields)
    empty.set_defaults(run=_empty)
    empty.add_argument("out", type=given_path)
    for name in ("--id", "--title", "--url"):
        empty.add_argument(name, required=True)
    make = commands.add_parser("make", help="the checkpoint and the page of a plan", description=fields)
    make.set_defaults(run=_make)
    make.add_argument("plan", type=given_path)
    make.add_argument("--out", type=given_path, required=True)
    make.add_argument("--max-active", type=_count, required=True, metavar="N")
    make.add_argument("--draft", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point; see the module docstring for the commands and exit codes."""
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="backslashreplace")  # a console of one language cannot print every name
    args = _parser().parse_args(argv)
    try:
        return args.run(args)
    except Refused as error:
        print("\n".join(["Refused, and nothing was written:", *(f"- {one}" for one in error.lines)]), file=sys.stderr)
        return 1
    except (OSError, UnicodeError) as error:
        print(f"a file cannot be read or written: {error}. Check the path, or save the file again", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
