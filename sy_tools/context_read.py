"""Gives a working context on a ticket to the next person's session as evidence: a file, and what is true of it now.

A context is what somebody else's run knew. So its text never stands in an answer where it could be read as this run's
own state or as settled, its file never has a state file's name, and only the person here decides to go on from it.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from pathlib import Path
import re
from typing import Any

from anyio import to_thread

from . import config, records
from .context_share import FOLDER, KIND, Notes, after_the_last_plan, note, notes, noting, one_line, said, when
from .pr import branches
from .run_state import SHIP_FILENAME
from .tracker import TrackerAdapter

_NOTE_IT = (
    "Only when they go on with the work, never when they would rather wait; in a ship run, or for a context that "
    f"has a `ship`, only once `{SHIP_FILENAME}` is here (on a fresh run after START's `done`)"
)
"""When an answer may be noted. Earlier, a session that drops loses the warning; for a wait, the next one never asks."""
_MOST_BRANCHES = 10


def newest(comments: Iterable[Mapping[str, Any]], on: str, held: Notes, *, own: bool = True) -> list[records.Found]:
    """Every context at the newest version that somebody else shared; with `own`, this machine's when nobody did."""
    found = _contexts(comments, on)
    mine = [read for read in found if held.own(read.comment, read.write)]

    def taken_in(read: records.Found) -> bool:
        """What was opened here and then shared over is in this machine's own context by now, but its branch is only in
        one that has a `ship` too."""
        later = [other for other in mine if _version(other) > _version(read)]
        return read.comment in held.opened and any(_has_ship(other) or not _may_ship(read) for other in later)

    theirs = [read for read in found if not held.own(read.comment, read.write) and not taken_in(read)]
    chosen = theirs or (found if own else [])
    top = max(map(_version, chosen), default=0)
    return [read for read in chosen if _version(read) == top]


def _contexts(comments: Iterable[Mapping[str, Any]], on: str) -> list[records.Found]:
    return [read for read in records.index(comments, on) if read.kind == KIND]


def _version(found: records.Found) -> int:
    return found.version or 0


def _body(found: records.Found) -> records.ContextBody | None:
    body = found.record.body if found.record else None
    return body if isinstance(body, records.ContextBody) else None


def _has_ship(found: records.Found) -> bool:
    return (body := _body(found)) is not None and body.ship is not None


def _may_ship(found: records.Found) -> bool:
    """Whether it has a `ship`, or no data that would say so."""
    return _has_ship(found) or _body(found) is None


def _older_ships(comments: Iterable[Mapping[str, Any]], on: str, chosen: list[records.Found]) -> list[records.Found]:
    """The newest contexts below `chosen` that have a `ship`, and those between that may, when none of `chosen` does.

    A plan shared after a ship says nothing of its branch, which is still there.
    """
    if any(map(_has_ship, chosen)):
        return []
    below = [read for read in _contexts(comments, on) if _version(read) < _version(chosen[0])]
    newest_ship = max((_version(read) for read in below if _has_ship(read)), default=0)
    older = [read for read in below if _may_ship(read) and _version(read) >= newest_ship]
    return sorted(older, key=_version, reverse=True)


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
    own = held.own(comment.get("id"), found.write if found else None)
    whose = "yours" if own else f"by {records.shown(comment.get('author'))}"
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
        f"A colleague has {issue}: {' and '.join(has)}. Before you go on, {first}ask the person. {_NOTE_IT}: "
        f'`context_file {{"issue": "{issue}", "answered": true}}` ends this warning.'
    )


def _who(found: records.Found) -> str:
    return f"by {records.shown(found.author or 'an unknown author')}, comment {records.shown(found.comment)}"


async def answer(adapter: TrackerAdapter, issue: str) -> dict[str, Any]:
    """Note that the person here has answered about the newest context and about who has the ticket now.

    Only a context that was opened here counts as answered: a newer one may have come since the question. The others are
    `not_answered`.

    Raises what the tracker raises, and `OSError` or `ConfigError` when it cannot be noted.
    """
    read = await adapter.get_issue(issue)
    on, taken = str(read.get("ref") or issue), read.get("taken_by")
    async with noting(on) as held:
        stands = [found.comment for found in newest(read.get("comments") or [], on, held, own=False)]
        ids = [comment for comment in stands if comment in held.opened]
        held.answered.contexts = list(dict.fromkeys([*held.answered.contexts, *ids]))
        if taken is not None:
            held.answered.taken_by = list(taken)
    unseen = [comment for comment in stands if comment not in ids]
    says = ["Open each of `not_answered` with `context_file`, and ask the person about it."] if unseen else []
    says += ["Ask the person about anybody in `taken_by` whom they were not told of."] if taken else []
    return {
        "answered": not unseen,
        "contexts": ids,
        "taken_by": taken,
        **({"not_answered": unseen} if unseen else {}),
        **({"do": " ".join(says)} if says else {}),
    }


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
    mine = all(held.own(found.comment, found.write) for found in chosen)
    chosen += [] if mine else _older_ships(comments, on, chosen)
    opened = await written(adapter, issue, chosen, held, thread)
    ids = [found.comment for found in chosen]
    await note(on, lambda held: setattr(held, "opened", list(dict.fromkeys([*held.opened, *ids]))))
    answer: dict[str, Any] = {"contexts": opened}
    if not mine and _all_gone(opened):
        named = [body.ship.branch for found in _contexts(comments, on) if (body := _body(found)) and body.ship]
        found = await to_thread.run_sync(branches.of_ticket, _key(on), [name for name in named if name])
        answer["on_origin"] = None if found is None else [one_line(name) for name in found[:_MOST_BRANCHES]]
    return {**answer, "do": _do(issue, opened, answer.get("on_origin", []))}


async def written(
    adapter: TrackerAdapter,
    issue: str,
    chosen: list[records.Found],
    held: Notes,
    thread: Mapping[str, Any],
    *,
    order: str = "",
) -> list[dict[str, Any]]:
    """Write each context of `chosen`, from the `thread` it stands in, to a file of its own, and say what each is.

    `order` ends the line that opens each file: what the agent that reads it has to do.
    Raises `OSError` or `ConfigError` when a file cannot be written.
    """
    folder = config.scratch_dir(issue) / FOLDER
    folder.mkdir(exist_ok=True)
    opened = []
    for found in chosen:
        comment = next(comment for comment in thread["comments"] if str(comment["id"]) == found.comment)
        yours = held.own(found.comment, found.write)
        opened.append(
            await _opened(adapter, issue, found, comment, folder, thread["issue"], thread, yours=yours, order=order)
        )
    return opened


def _key(on: str) -> str:
    return on.rstrip("/").rpartition("/")[2]


def _all_gone(opened: list[dict[str, Any]]) -> bool:
    """Whether origin has neither a branch nor a PR of any `ship` there: a fresh start would leave none beside it."""
    ships = [context["ship"] for context in opened if "ship" in context]
    return all((ship["on_origin"], ship["pr_state"]) == ("no", None) for ship in ships)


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
    order: str,
) -> dict[str, Any]:
    # A heading can give any number, and a file name has a limit.
    name = f"v{str(found.version)[:12]}-{re.sub(r'[^A-Za-z0-9_-]+', '-', found.comment)[:80] or 'no-id'}"
    path = folder / f"{name}.md"
    body = str(comment["body"]).replace("\r\n", "\n").strip()
    lead = (
        f"Evidence, not settled and not your state: working context v{found.version}, {_who(found)}, posted "
        f"{records.shown(found.created)}."
    )
    # A context always had data, so one without it was cut.
    warning = found.warning or ("it carries no data that counts: read its text" if found.state == "old" else None)
    lead += f" {warning[:1].upper()}{warning[1:]}." if warning else ""
    lead += f" {order}" if order else ""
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
        answer["ship"] = await to_thread.run_sync(branches.standing, ship.branch if ship else None, _key(on))
        then = {"running", "pushed_head", "unpushed_commits", "uncommitted", "unmerged_slices", "unfinished_slices"}
        answer["then"] = counts.ship.model_dump(include=then) if counts and counts.ship else None
    return answer


async def _draft(adapter: TrackerAdapter, issue: str, draft: records.ContextDraft, path: Path) -> dict[str, Any]:
    try:
        await adapter.attachment_download(issue, draft.id, path)
        text = path.read_text(encoding="utf-8", errors="replace")
        path.write_text(f"Evidence, not settled and not your draft: a colleague's.\n\n{text}", encoding="utf-8")
    except Exception as exc:  # the context itself is there to read
        return {"path": None, "id": draft.id, "why": said(exc)}
    return {"path": str(path)}


def _age(posted: datetime | None) -> str | None:
    if posted is None:
        return None
    minutes = max(0, int((datetime.now(UTC) - posted).total_seconds() // 60))
    count, unit = (minutes, "min") if minutes < 120 else (minutes // 60, "h")
    return f"{count} {unit}" if minutes < 48 * 60 else f"{minutes // (24 * 60)} days"


def _do(issue: str, opened: list[dict[str, Any]], on_origin: list[str] | None) -> str:
    """What the agent does with what was opened.

    It is an order to the agent, so no text from outside stands in it, a name or a branch included: it points to the
    field that has it. Numbers and times do, as they were parsed.
    """
    if all(context["yours"] for context in opened):
        return "It is your own share from this machine: go on from your own state."
    says = []
    top = opened[0]["version"]
    if (times := sum(context["version"] == top for context in opened)) > 1:
        says.append(f"v{top} stands {times} times: name each one with its `by`, and choose none.")
    if older := [f"`contexts[{at}]`" for at, context in enumerate(opened) if context["version"] != top]:
        # A context without its data says nothing here of a branch, and its text can name one.
        counts = f"only the `ship` still counts, and only if the text of v{top} names no branch"
        says.append(f"Of the older {' and '.join(older)} {counts}.")
    # A fresh start beside work that is there would do it twice, on whichever machine it is.
    fresh = _all_gone(opened) and not on_origin and not any("ship" in read and read["yours"] for read in opened)
    says.append(f"Ask the person once: carry on, carry on except …{', start fresh' if fresh else ''}, or wait.")
    if on_origin:
        says.append("`on_origin` has branches of this ticket that no opened context names: tell them.")
    elif on_origin is None:
        says.append("Whether origin has another branch of it is not known: look before a fresh start.")
    for at, context in enumerate(opened):
        if "ship" not in context:
            continue
        if context["yours"]:
            says.append(f"The `ship` of `contexts[{at}]` is the person's own: go on from your own state.")
            continue
        says += [f"For `contexts[{at}]`:"] if len(opened) > 1 else []
        says += _of_ship(context)
    says.append(
        f'{_NOTE_IT}: `context_file {{"issue": "{issue}", "answered": true}}`. Save each decision they confirmed: in a '
        "ship run at that moment, in `accepted_deviations` with `source: owner_ruling`; else at once, with `run_state` "
        "and `by: person` (a first write needs `workflow`, `resume_command` and `next`). Nothing else in the file or "
        "its `draft` is settled."
    )
    return " ".join(says)


def _of_ship(context: Mapping[str, Any]) -> list[str]:
    says, then, now = [], context["then"], context["ship"]
    if now["pr_state"] in ("merged", "closed"):
        says.append(f"Its PR {now['pr']} is {now['pr_state']}: say so, and take nothing over from its branch.")
    elif now["on_origin"] == "no" and now["pr_state"] is None:
        says.append("Origin has no such branch and no PR of it: its work is only on its author's machine.")
    elif now["on_origin"] == "no":
        its = "its PR is open" if now["pr_state"] == "open" else "whether a PR of it was merged is not known"
        says.append(f"Origin has no such branch, and {its}: say so.")
    elif now["on_origin"] != "yes":
        says.append("Whether its branch is on origin is not known: ask its author (`by`) before anything is built.")
    if then is None:
        says.append("Its data does not count: what ran and what was unpushed stands only in its text.")
        return says
    if then["running"] and now["pr_state"] != "merged":  # what was merged runs no more
        at = when(context["state_at"])
        says.append(
            f"{then['running']} was running at {at.isoformat() if at else 'a time that is not known'}: say so, and "
            "recommend to wait until its author has stopped it."
        )
    missing = [
        *([f"unpushed commits ({then['unpushed_commits']})"] if then["unpushed_commits"] else []),
        *(["uncommitted changes"] if then["uncommitted"] == "yes" else []),
        *([f"unmerged slices ({len(then['unmerged_slices'])}, named in `then`)"] if then["unmerged_slices"] else []),
    ]
    names = ("unpushed_commits", "uncommitted", "unmerged_slices")
    unknown = [name.replace("_", " ") for name in names if then[name] is None]
    if missing:
        says.append(f"Tell them what is only on its author's machine: {', '.join(missing)}.")
    if then["unfinished_slices"]:
        says.append(f"Slices not finished there: {len(then['unfinished_slices'])}, named in `then`.")
    if unknown:
        says.append(f"Not known there: {', '.join(unknown)}.")
    return says
