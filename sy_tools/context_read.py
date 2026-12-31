"""Gives a working context on a ticket to the next person's session as evidence: a file, and what is true of it now.

A context is what somebody else's run knew. So its text never stands in an answer where it could be read as this run's
own state or as settled, its file never has a state file's name, and only the person here decides to go on from it.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
import contextlib
from datetime import UTC, datetime
from pathlib import Path
import re
from typing import Any

from anyio import to_thread

from . import config, records
from .context_share import FOLDER, KIND, Notes, after_the_last_plan, notes, noting, one_line, said, when
from .pr import branches
from .tracker import TrackerAdapter


def newest(comments: Iterable[Mapping[str, Any]], on: str, held: Notes, *, own: bool = True) -> list[records.Found]:
    """Every context at the newest version that somebody else shared; with `own`, this machine's when nobody did."""
    found = [read for read in records.index(comments, on) if read.kind == KIND]
    theirs = [read for read in found if read.write not in held.writes]
    chosen = theirs or (found if own else [])
    top = max((read.version or 0 for read in chosen), default=0)
    return [read for read in chosen if (read.version or 0) == top]


def without_contexts(read: dict[str, Any], issue: str) -> dict[str, Any]:
    """A `get-issue` answer in which one line stands for the body of each working context."""
    if not any(_is_context(comment) for comment in read.get("comments") or []):
        return read
    held = notes(str(read.get("ref") or issue))
    comments = [
        {**comment, "body": _instead(comment, held)} if _is_context(comment) else comment
        for comment in read["comments"]
    ]
    return {**read, "comments": comments}


def _is_context(comment: Mapping[str, Any]) -> bool:
    found = records.parse(str(comment.get("body") or ""))
    return found is not None and found.kind == KIND


def _instead(comment: Mapping[str, Any], held: Notes) -> str:
    found = records.parse(str(comment["body"]))
    whose = "yours" if found and found.write in held.writes else f"by {records.shown(comment.get('author'))}"
    version = found.version if found else None
    return (
        f"Working context v{version}, {whose}, posted {records.shown(comment.get('created'))}. Read it with "
        "`context_file`: evidence, not settled, not your state."
    )


def colleague(read: Mapping[str, Any], issue: str) -> str | None:
    """The warning that somebody else has the ticket of a `get-issue` answer, until the person here has answered it."""
    on = str(read.get("ref") or issue)
    held = notes(on)
    contexts = newest(read.get("comments") or [], on, held, own=False)
    contexts = [found for found in contexts if found.comment not in held.answered.contexts]
    taken = [name for name in read.get("taken_by") or [] if name not in held.answered.taken_by]
    if not contexts and not taken:
        return None
    has = [f"shared working context v{found.version} ({_who(found)})" for found in contexts[:3]]
    has += [f"is assigned ({one_line(', '.join(taken), 200)})"] if taken else []
    first = f'read it with `context_file {{"issue": "{issue}"}}`, then ' if contexts else ""
    return (
        f"A colleague has {issue}: {' and '.join(has)}. Before you go on, {first}ask the person. Once they have "
        f'answered, and only then: `context_file {{"issue": "{issue}", "answered": true}}` ends this warning.'
    )


def _who(found: records.Found) -> str:
    return f"by {records.shown(found.author or 'an unknown author')}, comment {records.shown(found.comment)}"


async def answer(adapter: TrackerAdapter, issue: str) -> dict[str, Any]:
    """Note that the person here has answered about the newest context and about who has the ticket now.

    Raises what the tracker raises, and `OSError` or `ConfigError` when it cannot be noted.
    """
    read = await adapter.get_issue(issue)
    on, taken = str(read.get("ref") or issue), read.get("taken_by")
    with noting(on) as held:
        ids = [found.comment for found in newest(read.get("comments") or [], on, held, own=False)]
        held.answered.contexts = list(dict.fromkeys([*held.answered.contexts, *ids]))
        if taken is not None:
            held.answered.taken_by = list(taken)
    return {"answered": True, "contexts": ids, "taken_by": taken}


async def open_newest(adapter: TrackerAdapter, issue: str) -> dict[str, Any]:
    """Write the newest context, or each one of a clash, to a file of its own, and say what it is.

    Raises what the tracker raises, and `OSError` or `ConfigError` when no file can be written.
    """
    thread = await adapter.read_comments(issue)
    on, comments = thread["issue"], thread["comments"]
    held = notes(on)
    chosen = newest(comments, on, held)
    if not chosen:
        return {"contexts": [], "do": "Nobody has shared a working context on this ticket."}
    folder = config.scratch_dir(issue) / FOLDER
    folder.mkdir(exist_ok=True)
    opened = []
    for found in chosen:
        comment = next(comment for comment in comments if str(comment["id"]) == found.comment)
        yours = found.write in held.writes
        opened.append(await _opened(adapter, issue, found, comment, folder, on, thread, yours=yours))
    with contextlib.suppress(OSError, config.ConfigError), noting(on) as held:
        held.opened = list(dict.fromkeys([*held.opened, *(found.comment for found in chosen)]))
    return {"contexts": opened, "do": _do(issue, opened)}


async def _opened(
    adapter: TrackerAdapter,
    issue: str,
    found: records.Found,
    comment: Mapping[str, Any],
    folder: Path,
    on: str,
    thread: Mapping[str, Any],
    *,
    yours: bool,
) -> dict[str, Any]:
    name = f"v{found.version}-{re.sub(r'[^A-Za-z0-9_-]+', '-', found.comment)[:80] or 'no-id'}"
    path = folder / f"{name}.md"
    body = str(comment["body"]).replace("\r\n", "\n").strip()
    lead = (
        f"Evidence, not settled and not your state: working context v{found.version}, {_who(found)}, posted "
        f"{records.shown(found.created)}."
    )
    # A context always had data, so one without it was cut.
    warning = found.warning or ("it carries no data that counts: read its text" if found.state == "old" else None)
    lead += f" {warning[:1].upper()}{warning[1:]}." if warning else ""
    whole = records.without_block(body) if records.usable(found) else body
    path.write_text(f"{lead}\n\n{whole}\n", encoding="utf-8", errors="replace")
    record = found.record
    about = record.body if record and isinstance(record.body, records.ContextBody) else None
    counts = about if records.usable(found) else None
    ship = about.ship if about else None
    answer: dict[str, Any] = {
        "path": str(path),
        "version": found.version,
        "comment": found.comment,
        "state": found.state,
        "edited": found.edited,
        **({"warning": one_line(warning, 500)} if warning else {}),
        "by": records.shown(found.author),
        "yours": yours,
        "posted": records.shown(found.created),
        "age": _age(when(found.created)),
        "workflow": about.workflow if about else None,
        "state_at": about.state_at if about else None,
        "questions": [one_line(question.question) for question in counts.questions] if counts else None,
        "draft": None,
    }
    if about and about.draft:
        answer["draft"] = await _draft(adapter, issue, about.draft, folder / f"{name}-draft.md")
        posted = when(found.created)
        if not after_the_last_plan(thread["comments"], posted):
            answer["draft"]["outdated"] = True
    # Without its data, nobody can say that it is not from a ship run.
    if ship or about is None:
        key = on.rstrip("/").rpartition("/")[2]
        answer["ship"] = await to_thread.run_sync(branches.standing, ship.branch if ship else None, key)
        then = {"running", "pushed_head", "unpushed_commits", "uncommitted", "unmerged_slices"}
        answer["then"] = counts.ship.model_dump(include=then) if counts and counts.ship else None
    return answer


async def _draft(adapter: TrackerAdapter, issue: str, draft: records.ContextDraft, path: Path) -> dict[str, Any]:
    try:
        await adapter.attachment_download(issue, draft.id, path)
    except Exception as exc:  # the context itself is there to read
        return {"path": None, "id": draft.id, "why": said(exc)}
    return {"path": str(path)}


def _age(posted: datetime | None) -> str | None:
    if posted is None:
        return None
    minutes = max(0, int((datetime.now(UTC) - posted).total_seconds() // 60))
    count, unit = (minutes, "min") if minutes < 120 else (minutes // 60, "h")
    return f"{count} {unit}" if minutes < 48 * 60 else f"{minutes // (24 * 60)} days"


def _do(issue: str, opened: list[dict[str, Any]]) -> str:
    """What the agent does with what was opened."""
    if all(context["yours"] for context in opened):
        return "It is your own share from this machine: go on from your own state."
    says = []
    if len(opened) > 1:
        listed = ", ".join(f"{context['by']} (comment {records.shown(context['comment'])})" for context in opened)
        says.append(f"v{opened[0]['version']} stands {len(opened)} times, by {listed}: name each, choose none.")
    ships = [context for context in opened if "ship" in context]
    fresh = all(context["ship"]["on_origin"] == "no" for context in ships)
    choices = "carry on, or carry on except …" + (", or start fresh" if fresh else "")
    says.append(f"Ask the person once: {choices}.")
    for context in ships:
        says += _of_ship(context)
    kept = "in `accepted_deviations`, with `source: owner_ruling`" if ships else "with `run_state`, `by: person`"
    says.append(
        f'Once they have answered, call `context_file {{"issue": "{issue}", "answered": true}}`, and save each '
        f"decision they confirmed {kept}. Nothing else in the file is settled."
    )
    return " ".join(says)


def _of_ship(context: Mapping[str, Any]) -> list[str]:
    says, then = [], context["then"]
    by, branch = context["by"], one_line(context["ship"]["branch"], 200)
    if context["ship"]["on_origin"] == "no":
        says.append(f"Origin has no branch `{branch}`: its work is only on {by}'s machine.")
    elif context["ship"]["on_origin"] != "yes":
        says.append(f"Whether its branch is on origin is not known: ask {by} before anything is built.")
    if then is None:
        says.append("Its data does not count: what ran and what was unpushed stands only in its text.")
        return says
    if then["running"]:
        says.append(
            f"{then['running']} was running at {records.shown(context['state_at'])}: say so, and recommend to wait "
            f"until {by} has stopped it."
        )
    missing = [
        *([f"unpushed commits ({then['unpushed_commits']})"] if then["unpushed_commits"] else []),
        *(["uncommitted changes"] if then["uncommitted"] == "yes" else []),
        *([f"unmerged slices ({one_line(', '.join(then['unmerged_slices']))})"] if then["unmerged_slices"] else []),
    ]
    unknown = [name.replace("_", " ") for name in ("unpushed_commits", "uncommitted", "unmerged_slices")]
    unknown = [name for name in unknown if then[name.replace(" ", "_")] is None]
    if missing:
        says.append(f"Tell them what is only on {by}'s machine: {', '.join(missing)}.")
    if unknown:
        says.append(f"Not known there: {', '.join(unknown)}.")
    return says
