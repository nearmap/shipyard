"""An epic's plan between its file and its record: read and checked before a save, and written back from the newest.

The plan file has one form, the plan page's, and `plan_page.faults` holds a new plan to it. A stored plan is held only
to what a reader needs, by `records.PlanBody`, so that one from a newer Shipyard still reads.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
import json
from pathlib import Path
import re
from typing import Any

from . import config, plan_page, records, tracker
from .atomic import atomic_write
from .command_input import Refused, read_json, read_text

KIND = "plan"
HEADING = "# Current plan"
"""What a plan's comment opens with: a re-plan starts from the newest such comment."""

LONG = 300
"""How much a message keeps of a path, a link or a fault, which are of no use when cut as short as a name."""


def with_plan(record: Mapping[str, Any], issue: str) -> tuple[Mapping[str, Any], list[str]]:
    """`record` with what its `plan_file` holds in that field's place, and what is wrong with that file.

    Call it before anything tells this save from another: a corrected file at the same path is then another call. A
    record of another kind comes back as it is. After a fault the plan is empty.
    """
    fields = record.get("fields", {})
    if record.get("kind") != KIND or not isinstance(fields, Mapping):
        return record, []
    plan: dict[str, Any] = {}
    faults = []
    if "plan" in fields:
        faults.append("fields.plan: is not a field of this form: give the plan's file as `plan_file`")
    if "plan_file" not in fields:
        faults.append("fields.plan_file: is missing")
    else:
        try:
            plan = _read(fields["plan_file"], issue)
        except Refused as exc:
            faults += [f"fields.plan_file: {line}" for line in exc.lines]
    rest = {name: value for name, value in fields.items() if name not in ("plan", "plan_file")}
    return {**record, "fields": {**rest, "plan": plan}}, faults


def _read(given: object, issue: str) -> dict[str, Any]:
    """The plan in the file at `given`. Raises `Refused`, also for a file that is not in the Epic's own folder."""
    if not isinstance(given, str) or not Path(given).is_absolute():
        raise Refused(f"is {records.shown(given, LONG)}: give the file's whole path")
    path = records.shown(given, LONG)
    try:
        # Links are followed, so that none in the folder leads to a file outside it.
        file, root = Path(given).resolve(), Path(str(config.get("scratch.dir"))).resolve()
        # A ticket has more than one spelling, and the folder is named after the one that made it.
        own = {issue}
        inside = file.is_relative_to(root)
        if inside and not file.is_file():
            raise Refused(f"no file is at {path}")
        plan = read_json(read_text(file), "the file") if inside else None
        epic = plan.get("epic") if isinstance(plan, dict) else None
        if isinstance(epic, dict):
            own |= {epic[name] for name in ("id", "url") if isinstance(epic.get(name), str)}
        folders = [folder.resolve() for name in own if (folder := config.scratch_path(name))]
    except Refused as exc:
        raise Refused(*(records.shown(line, LONG) for line in exc.lines)) from None
    except (config.ConfigError, OSError, ValueError, RuntimeError) as exc:
        raise Refused(f"{path} cannot be read: {records.shown(exc, LONG)}") from None
    if not any(file.is_relative_to(folder) for folder in folders):
        raise Refused(f"{path} is not in the folder that `scratch_dir` gives for this Epic: write the plan file there")
    if not isinstance(plan, dict) or not plan:
        raise Refused(f"{path} holds no plan: write one object with the fields that `plan-page --help` names")
    return plan


def checked(
    record: Mapping[str, Any], human: str, on: str, clean: Callable[[str], str]
) -> tuple[Mapping[str, Any], str, list[str]]:
    """`record` from `with_plan` with each text of its plan through `clean`, `human`, and every fault of that plan.

    What is checked here is what is then printed and stored. `on` is the Epic that the record goes on.
    """
    fields = record.get("fields")
    plan = fields.get("plan") if isinstance(fields, Mapping) else None
    if not isinstance(fields, Mapping) or not isinstance(plan, dict) or not plan:
        return record, human, []
    plan = _cleaned(plan, clean)
    try:
        wrong = plan_page.faults(plan, int(str(config.get("plan.max_active_tasks"))))
    except (config.ConfigError, ValueError) as exc:
        wrong = [f"the cap `plan.max_active_tasks` cannot be read: {exc}"]
    faults = [*wrong, *_of_another(plan.get("epic"), on), *_misnumbered(plan.get("checkpoint"), record)]
    said = [f"fields.plan_file: {records.shown(fault, LONG)}" for fault in faults]
    if records.KINDS[KIND].opens(human.lstrip().partition("\n")[0]) is not None:
        # The text that `plan-page` made, which code prints anyway: anything else under this heading is another plan's.
        if not wrong and _lines(clean(human)) != _lines(plan_page.checkpoint(plan)):
            said.append("human: is not the text of this plan file: leave it empty, as code prints that text")
        human = ""
    return {**record, "fields": {**fields, "plan": plan}}, human, said


def _cleaned(value: Any, clean: Callable[[str], str]) -> Any:
    if isinstance(value, str):
        return clean(value)
    if isinstance(value, list):
        return [_cleaned(one, clean) for one in value]
    return {clean(name): _cleaned(one, clean) for name, one in value.items()} if isinstance(value, dict) else value


def _lines(text: str) -> list[str]:
    return [line.rstrip() for line in text.strip().splitlines()]


def _of_another(epic: object, on: str) -> list[str]:
    """That the plan is another Epic's than `on`, which is a link or an id, as the tracker names a ticket."""
    if not isinstance(epic, dict) or on.startswith("<"):  # `<task>`: a check that names no ticket
        return []
    name, url = epic.get("id"), epic.get("url")
    if not isinstance(name, str) or not isinstance(url, str):
        return []  # a fault of its own
    if "://" in on:
        number = re.split(r"[/#]", name.strip().rstrip("/"))[-1].casefold()
        same = plain_link(url) == plain_link(on) and number == plain_link(on).rpartition("/")[2]
    else:
        own = on.rpartition("#")[2].casefold()
        same = own == name.rpartition("#")[2].casefold() and own in re.split(r"[^\w-]+", url.casefold())
    if same:
        return []
    shown = [records.shown(one, LONG) for one in (name, url, on)]
    return [f"it is the plan of {shown[0]}, {shown[1]}, and this record goes on {shown[2]}: give that Epic's plan"]


def plain_link(url: str) -> str:
    """The address of the page that `url` leads to, without the place on it, so that two spellings compare equal."""
    return re.split(r"[?#]", url.strip(), maxsplit=1)[0].rstrip("/").casefold()


def _misnumbered(number: object, record: Mapping[str, Any]) -> list[str]:
    base = record.get("base_version")
    if type(number) is not int or type(base) is not int or number == base + 1:
        return []
    return [f"its `checkpoint` is {number}, and on `base_version: {base}` it is {base + 1}"]


async def write_newest(adapter: tracker.TrackerAdapter, issue: str) -> dict[str, Any]:
    """Write the plan file that the Epic's newest plan was posted from, or say why not and which comment to read.

    It writes only what is sure to be the current plan. Raises what the tracker raises, and `OSError` or `ConfigError`
    when no file can be written.
    """
    thread = await adapter.read_comments(issue)
    comments = thread["comments"]
    latest = tracker.latest_comment(comments[::-1], HEADING)["comments"]
    standing = records.highest(comments, KIND)
    if thread["comments_truncated"]:
        why = "The read of the Epic's comments was cut, so a newer plan may stand"
        seen = f" The newest plan of this read is {_named(latest)}." if latest else ""
        return _nothing(why, f"Look at the Epic's newest comments on the tracker.{seen}")
    if not latest:
        why = f"No comment opens with `{HEADING}`"
        return _nothing(why, "Start from the Epic's body and comments, as for a plan in the old form.")
    if standing is None or latest[0]["id"] not in [comment["id"] for comment in standing.comments]:
        why = "The newest plan's heading has no number"
        if standing:
            why = f"The newest plan is not the one with the highest number, checkpoint {standing.version}"
        return _nothing(why, _work_from(latest))
    index = records.index(comments, thread["issue"])
    found = [read for read in index if read.kind == KIND and read.version == standing.version]
    plan = found[0].record.body if len(found) == 1 and records.usable(found[0]) and found[0].record else None
    if not isinstance(plan, records.PlanBody):
        said = "it was posted without `record`" if found else "its heading has more in it than code writes"
        said = next((read.warning for read in found if read.warning), said)
        return _nothing(
            f"The data of checkpoint {standing.version} does not count: {said}", _work_from(standing.comments)
        )
    number = standing.version
    path = config.scratch_dir(issue) / f"checkpoint-{number}-from-tracker.json"
    text = json.dumps(plan.plan, ensure_ascii=False, indent=2)
    # Half of a surrogate pair is no text, and its escape is what JSON has for it.
    atomic_write(path, text.encode(errors="backslashreplace").decode() + "\n")
    return {
        "path": str(path),
        "checkpoint": number,
        "comment": records.shown(found[0].comment),
        "by": records.shown(found[0].author or "an unknown author"),
        "do": f"Make `plan-{number + 1}.json` from it, with `date`, `by`, `changed` and `page` of this run, and save "
        f"that on `base_version: {number}`. The decisions, what is not in the room and the state of its answers stand "
        "in the comment.",
    }


def _nothing(why: str, do: str) -> dict[str, Any]:
    return {"path": None, "why": f"Nothing was written. {why}.", "do": do}


def _work_from(comments: list[Any]) -> str:
    return f"Work from the text of {_named(comments)}."


def _named(comments: list[Any]) -> str:
    return "; ".join(
        f"comment {records.shown(comment['id'])} by {records.shown(comment['author'] or 'an unknown author')}, "
        f"{records.shown(comment['url'], LONG)}"
        for comment in comments
    )
