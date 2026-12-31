"""Saves one checked record as a comment, so that no text is lost, none is posted twice and no clash goes unnamed.

`save` reads the ticket's thread, takes the ticket's lock on this machine, checks what it was given, looks for an
earlier save whose answer was lost, compares the version, keeps a copy, posts, and judges what then stands. A tracker
has no lock of its own, so two machines can still save one version at once: that is found and named, never settled.

It names no tracker: the adapter is an argument. The caller lends what every comment shares: the scrub, and how two
halves become one checked body.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable, Iterable, Mapping
import contextlib
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
import hashlib
import json
from pathlib import Path
import subprocess
import time
from typing import Any, NamedTuple
import uuid

import anyio
from anyio import to_thread

from . import config, records, session_versions
from .atomic import atomic_write
from .tracker import TrackerAdapter, TrackerError

LOCK_WAIT = 30.0
LOCK_STEP = 0.1
"""How long a save waits for another one on the same ticket, and how often it looks, in seconds."""

AGAIN = (
    "Make the same call again with nothing changed: it looks for the comment first. If the same message comes back, "
    "stop and tell the person."
)


class NotSaved(Exception):
    """The save ended without a comment that is known to stand. The message says what was posted and what to do."""


class NotKnown(NotSaved):
    """The comment of this save may stand: the tracker gave no clear answer to a post of it."""


class Stale(NotSaved):
    """Nothing was posted: the version that was built on is not the highest that stands."""


Clean = Callable[[str, str], str]
"""A text without the credentials this process holds. Those that are a part of the second argument stay."""


class Finished(NamedTuple):
    body: str
    faults: list[str]
    leaks: bool = False
    """Whether a credential stands across the finished text, where no single value holds it."""


Finish = Callable[[records.Record, str, str], Finished]
"""The whole comment for a record and its two halves, and what is wrong with it."""


class Request(NamedTuple):
    """What the caller gave: the `record` argument and the two halves."""

    record: Mapping[str, Any]
    human: str
    agent_detail: str

    @property
    def digest(self) -> str:
        return hashlib.sha256(json.dumps(self, sort_keys=True, default=str).encode()).hexdigest()

    @property
    def kind(self) -> records.Kind | None:
        name = self.record.get("kind")
        return records.KINDS.get(name) if isinstance(name, str) else None


class Ready(NamedTuple):
    draft: records.Draft
    human: str
    agent_detail: str


@dataclass(frozen=True)
class _Kept:
    """A finished comment on disk, from before it is posted until it is known to stand alone."""

    write: str
    kind: str
    digest: str
    """The caller's whole input as a hash, so that only the same call finds it again."""
    body: str
    posted: dict[str, Any] | None = None
    """What the tracker answered, when it did."""

    def path(self, folder: Path) -> Path:
        return folder / f"{self.write}.json"

    def store(self, folder: Path) -> None:
        atomic_write(self.path(folder), json.dumps(asdict(self), indent=1))


async def save(
    adapter: TrackerAdapter, issue: str, request: Request, *, clean: Clean, finish: Finish, write: str | None = None
) -> dict[str, Any]:
    """Post the record that `request` asks for, unless it stands already, and say what stands now.

    The answer has the comment's `id`, `comment_id` and `url`, its `kind` and `version` or `name`, and `state`:
    `checked`, `clash`, `broken`, or `unconfirmed` when it does not show yet. `warnings` says what to do about it.
    Raises `NotSaved` when nothing was posted, and when that is not known.

    `write` is the save's id, from a caller that notes it before the call. A copy kept under it is then this save,
    whatever `request` says; without it, the same request is.
    """
    started = time.time_ns()
    thread = await _read(adapter, issue, request.kind)
    folder = _folder(thread["issue"])
    async with _locked(folder, started) as missed:
        if missed:
            thread = await _read(adapter, issue, request.kind)
        copies = _copies(folder)
        own = {str(comment["id"]) for copy in copies for comment in _ours(copy, thread["comments"], adapter)}
        try:
            ready = prepare(request, thread["issue"], clean)
        except records.Faults as exc:
            raise NotSaved(_corrections(exc.each, _old_form(request, thread["comments"], own))) from None
        same = [copy for copy in copies if (copy.write == write if write else copy.digest == request.digest)]
        kept = next((copy for copy in same if _ours(copy, thread["comments"], adapter)), next(iter(same), None))
        # A post that the tracker confirmed is not sent again, even while no read shows it.
        if kept and (kept.posted or _ours(kept, thread["comments"], adapter)):
            return {**_judged(kept, thread, adapter, folder), "already_saved": True}
        if kept and thread["comments_truncated"]:
            raise NotKnown(
                "Nothing was posted now, but this save was sent before, and the read of the ticket's comments was cut, "
                f"so whether it stands is unresolved. Look at the ticket's newest comments. {AGAIN}"
            )
        standing = _base(ready.draft, thread["comments"], own)
        if kept is None:
            kept = await _composed(request, ready, thread, standing, clean, finish, write)
            try:
                kept.store(folder)
            except OSError as exc:
                raise NotSaved(
                    f"Nothing was posted: the copy that every save keeps could not be written. {exc}"
                ) from None
        kept = await _posted(adapter, issue, kept, folder, first=not same)
        return _judged(kept, await _read_back(adapter, issue, thread["issue"]), adapter, folder)


def prepare(request: Request, on: str, clean: Clean) -> Ready:
    """What the caller gave for a record of the ticket `on`, scrubbed and checked. Raises `records.Faults`."""
    kind, mark, human = request.kind, records.mark_of(request.record), request.human
    faults: list[str] = []
    if kind and mark:
        try:
            # Before the scrub: a credential that is a part of the ticket's reference would change this line's id.
            human = records.without_heading(human, kind.name, *mark)
        except ValueError as exc:
            faults.append(str(exc))
    if not human.strip():
        faults.append("human: is empty, and a person reads this part")
    if kind and kind.needs_detail and not request.agent_detail.strip():
        faults.append(f"agent_detail: is empty, and the fields of a {kind.name} do not say what to do")
    human, agent_detail = clean(human, ""), clean(request.agent_detail, "")
    try:
        draft = records.draft(request.record, lambda text: clean(text, on))
    except records.Faults as exc:
        raise records.Faults(exc.each + faults) from None
    if faults:
        raise records.Faults(faults)
    return Ready(draft, human, agent_detail)


async def record_for(
    draft: records.Draft, on: str, replaces: Iterable[tuple[int, str]], clean: Clean, write: str | None = None
) -> records.Record:
    """The record that `draft` becomes in a save made now, over the `(version, comment)` pairs it `replaces`.

    `write` is the save's id; without it, a new one. Raises `records.Faults`.
    """
    person = await to_thread.run_sync(_git_user)
    # `Claude` is a session's own git identity, and a record names a person or nobody.
    # Nor does it hold an e-mail address, which some set as their name.
    plain = person is not None and person.isprintable() and person != "Claude" and "@" not in person
    named = person is not None and plain and clean(person, on) == person
    return records.new_record(
        draft,
        on=on,
        write=write or uuid.uuid4().hex,
        program=session_versions.plugin_version(config.plugin_root()),
        for_=person if named else None,
        approved_at=datetime.now(UTC).isoformat(timespec="seconds"),
        replaces=[{"version": version, "comment": comment or "(no id)"} for version, comment in replaces],
    )


def _git_user() -> str | None:
    try:
        found = subprocess.run(
            ["git", "config", "user.name"],
            cwd=config.resolved_root(),
            capture_output=True,
            text=True,
            timeout=5,
            stdin=subprocess.DEVNULL,  # the server's own carries protocol frames
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return found.stdout.strip() or None


async def _read(adapter: TrackerAdapter, issue: str, kind: records.Kind | None) -> dict[str, Any]:
    try:
        thread = await adapter.read_comments(issue)
    except TrackerError as exc:
        raise NotSaved(
            "Nothing was posted: the ticket's comments could not be read, so what stands on it is unresolved. "
            f"The tracker said: {_said(exc)}. {AGAIN}"
        ) from None
    if thread["comments_truncated"] and kind and kind.versioned:
        raise NotSaved(
            "Nothing was posted: the read of the ticket's comments was cut, so which version is the newest is "
            f"unresolved. {AGAIN}"
        )
    return thread


async def _read_back(adapter: TrackerAdapter, issue: str, on: str) -> dict[str, Any]:
    try:
        return await adapter.read_comments(issue)
    except Exception as exc:  # whatever failed here, the comment stands and the caller must get its id
        return {"issue": on, "comments": [], "failed": _said(exc)}


def _said(exc: Exception) -> str:
    # Only an adapter's own error is written to be shown.
    return str(exc).rstrip(".") if isinstance(exc, TrackerError) else type(exc).__name__


def _folder(on: str) -> Path:
    try:
        folder = config.scratch_dir(on) / "records"
        folder.mkdir(exist_ok=True)
    except (config.ConfigError, OSError) as exc:
        raise NotSaved(f"Nothing was posted: there is no folder for the copy that every save keeps. {exc}") from None
    return folder


@contextlib.asynccontextmanager
async def _locked(folder: Path, since: int) -> AsyncGenerator[bool]:
    """Hold the folder's lock for the block, and say whether another save may have posted after `since`.

    It tries and sleeps, and never waits inside the lock call: the saves of one server share one event loop, so a
    blocked second one would stop the first for good. Without file locks it goes on, and a clash is named later.
    """
    try:
        import fcntl  # POSIX-only
    except ImportError:
        yield False
        return
    try:
        handle = (folder / ".lock").open("a+")
    except OSError as exc:
        raise NotSaved(f"Nothing was posted: the ticket's lock file could not be opened. {exc}") from None
    with handle:
        waited = False
        until = time.monotonic() + LOCK_WAIT
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= until:
                    raise NotSaved(
                        f"Nothing was posted: another save on this ticket has been running for {LOCK_WAIT:.0f} "
                        f"seconds. {AGAIN}"
                    ) from None
                waited = True
                await anyio.sleep(LOCK_STEP)
            except OSError:  # this file system has no locks
                break
        handle.seek(0)
        ended = handle.read()
        try:
            # A save that ended between the read and the lock was not waited for, and the read missed its comment.
            yield waited or (ended.isdigit() and int(ended) >= since)
        finally:
            handle.truncate(0)
            handle.write(str(time.time_ns()))


def _copies(folder: Path) -> list[_Kept]:
    copies = []
    for path in sorted(folder.glob("*.json")):
        try:
            copies.append(_Kept(**json.loads(path.read_text(encoding="utf-8"))))
        except (OSError, ValueError, TypeError):  # not a copy this version can read: never a reason to stop
            continue
    return copies


class Earlier(NamedTuple):
    """What this machine kept of a save that was not confirmed."""

    body: str
    stands: bool
    """Whether it is on the ticket, or the tracker confirmed the post of it."""


def earlier(adapter: TrackerAdapter, thread: Mapping[str, Any], write: str) -> Earlier | None:
    """The kept copy of the save `write` on the ticket of `thread`, or None. Raises `NotSaved` without a folder."""
    kept = next((copy for copy in _copies(_folder(thread["issue"])) if copy.write == write), None)
    return Earlier(kept.body, bool(kept.posted or _ours(kept, thread["comments"], adapter))) if kept else None


def _ours(kept: _Kept, comments: list[dict[str, Any]], adapter: TrackerAdapter) -> list[dict[str, Any]]:
    """The comments that are this save: under its heading, with its `write`, or with a cut-off part of its text."""
    whole = adapter.as_read(kept.body).strip()
    heading = whole.partition("\n")[0]
    ours = []
    for comment in comments:
        text = str(comment["body"]).replace("\r\n", "\n").strip()
        if text.partition("\n")[0] == heading and (kept.write in text or whole.startswith(text)):
            ours.append(comment)
    return ours


def _base(draft: records.Draft, comments: list[dict[str, Any]], own: set[str]) -> records.Standing | None:
    """The version that `draft` builds on, which must be the highest that stands."""
    if not records.KINDS[draft.kind].versioned:
        return None
    standing = records.highest(comments, draft.kind)
    if (standing.version if standing else None) != draft.base_version:
        raise Stale(f"Nothing was posted. {_stale(draft.kind, draft.base_version, standing, own)}")
    return standing


def _stale(kind: str, base: object, standing: records.Standing | None, own: set[str]) -> str:
    gave = f"you gave `base_version: {base}`" if base else "you gave no `base_version`"
    if standing is None:
        return f"The ticket has no {kind}, and {gave}. Leave `base_version` out for the first one."
    listed = ", ".join(
        f"comment {comment['id']} by {comment['author'] or 'an unknown author'} at {comment['created']}"
        for comment in standing.comments
    )
    stands = f"The newest {kind} on the ticket is v{standing.version} ({listed}), and {gave}."
    if any(comment["id"] in own for comment in standing.comments):
        return (
            f"{stands} It is your own earlier save from this machine, which was not confirmed. If its text is right, "
            f"nothing is left to do. To change it, save again with `base_version: {standing.version}`."
        )
    return f"{stands} Read it, then save on it with `base_version: {standing.version}`."


def _old_form(request: Request, comments: list[dict[str, Any]], own: set[str]) -> str:
    """How to post without `record` when the fields cannot be given; on a stale base, what stands instead."""
    kind, mark = request.kind, records.mark_of(request.record)
    if kind is None:
        return ""
    if kind.versioned and mark:
        standing, base = records.highest(comments, kind.name), request.record.get("base_version")
        if (standing.version if standing else None) != base:
            return _stale(kind.name, base, standing, own)
    heading = kind.heading(*mark) if mark else ""
    if not kind.match(heading):
        heading = kind.title.format(version="<N>", name="<id>")
    return f"If you cannot give the fields, post without `record`, with `{heading}` as the first line of `human`."


def _corrections(faults: list[str], offer: str = "") -> str:
    return " ".join(["Nothing was posted. Correct this, then make the call again:", *_ended(faults), offer]).strip()


def _ended(faults: list[str]) -> list[str]:
    return [fault if fault.endswith(".") else f"{fault}." for fault in faults]


async def _composed(
    request: Request,
    ready: Ready,
    thread: dict[str, Any],
    standing: records.Standing | None,
    clean: Clean,
    finish: Finish,
    write: str | None,
) -> _Kept:
    replaces = [(standing.version, comment["id"]) for comment in standing.comments] if standing else []
    try:
        record = await record_for(ready.draft, thread["issue"], replaces, clean, write)
        finished = finish(record, ready.human, ready.agent_detail)
    except records.Faults as exc:
        raise NotSaved(_corrections(exc.each)) from None
    if finished.faults:
        offer = _old_form(request, thread["comments"], set()) if finished.leaks else ""
        raise NotSaved(_corrections(finished.faults, offer))
    return _Kept(record.write, record.kind, request.digest, finished.body)


async def _posted(adapter: TrackerAdapter, issue: str, kept: _Kept, folder: Path, *, first: bool) -> _Kept:
    """Post the comment, and give the copy back with the tracker's answer in it."""
    try:
        kept = replace(kept, posted=await adapter.post_comment(issue, kept.body))
    except Exception as exc:
        if not getattr(exc, "refused", False):
            raise NotKnown(
                f"It is not known whether the comment was posted. The tracker said: {_said(exc)}. {AGAIN} The text is "
                f"kept in {kept.path(folder)}."
            ) from None
        if not first:
            raise NotKnown(
                f"The tracker refused the comment this time: {_said(exc)}. Whether the earlier attempt at this save "
                "was posted is not known: look for it in the ticket's comments first."
            ) from None
        kept.path(folder).unlink(missing_ok=True)
        raise NotSaved(
            f"Nothing was posted: the tracker refused the comment. It said: {_said(exc)}. Correct what it names, then "
            "make the call again."
        ) from None
    with contextlib.suppress(OSError):
        kept.store(folder)
    return kept


def _judged(kept: _Kept, thread: dict[str, Any], adapter: TrackerAdapter, folder: Path) -> dict[str, Any]:
    """What the thread says of this save. The copy goes only when the comment stands alone and whole."""
    ours = _ours(kept, thread["comments"], adapter)
    ids = {comment["id"] for comment in ours}
    found = next((read for read in records.index(thread["comments"], thread["issue"]) if read.comment in ids), None)
    written = records.parse(kept.body)
    assert written is not None  # `finish` read it before it was kept
    at = kept.posted or {"id": thread["issue"], "comment_id": ours[0]["id"], "url": ours[0]["url"]}
    version = {"version": written.version} if written.version else {"name": written.name}
    state, warnings = "checked", []
    if found is None:
        state = "unconfirmed"
        why = f"reading it back failed: {thread['failed']}" if "failed" in thread else "no read shows it yet"
        warnings.append(
            f"The tracker took the comment ({at['comment_id']}), but {why}. Make the same call again before you go on: "
            f"it looks again and posts nothing twice. If it never shows, look at {at['url']}; if it is gone there, "
            f"delete {kept.path(folder)} and make the call again."
        )
    elif found.state == "clash":
        state = "clash"
        warnings.append(f"{found.warning}. Yours is comment {found.comment}. Tell the person before you go on.")
    elif found.state != "checked":
        state = "broken"
        again = f"with `base_version: {written.version}`" if written.version else "with a word changed"
        warnings.append(
            f"The comment stands, but its data does not count: {found.warning}. The next step works from its text, so "
            f"read that. If it is not whole, save it again {again}. The text you gave is kept in {kept.path(folder)}."
        )
    else:
        kept.path(folder).unlink(missing_ok=True)
        if found.warning:
            warnings.append(f"The comment was {found.warning}.")
    newest = records.highest(thread["comments"], kept.kind)
    if written.version and newest and newest.version > written.version:
        warnings.append(f"v{newest.version} stands above it by now: read that before you go on.")
    return {**at, "kind": kept.kind, **version, "state": state, **({"warnings": warnings} if warnings else {})}
