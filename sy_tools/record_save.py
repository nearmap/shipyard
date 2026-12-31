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
import re
import subprocess
import time
from typing import Any, NamedTuple, Protocol
import uuid

import anyio
from anyio import to_thread

from . import config, plan_record, records, session_versions
from .atomic import atomic_write
from .tracker import TrackerError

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


class Store(Protocol):
    """Where a record goes: the parts of a `TrackerAdapter` that a save uses, which a pull request can have too.

    A fault is a `TrackerError`, or its text is not shown.
    """

    body_limit: int

    async def read_comments(self, issue: str) -> dict[str, Any]:
        """As the adapter's. A place that can be public says so in `public`: True, False, or None when not known.

        Unless that is False, a record there leaves out who it is for and what it came from.
        """
        ...

    def as_read(self, body: str) -> str:
        """As the adapter's."""
        ...

    async def post_comment(self, issue: str, body: str) -> dict[str, Any]:
        """As the adapter's: `id`, `comment_id` and `url`."""
        ...


Clean = Callable[[str, str], str]
"""A text without the credentials this process holds. Those that are a part of the second argument stay."""


class Finished(NamedTuple):
    body: str
    faults: list[str]
    leaks: bool = False
    """Whether a credential stands across the finished text, where no single value holds it."""
    too_long: bool = False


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


Refuse = Callable[[Request], list[str]]
"""What a place allows in no text, as faults that name the field."""


def nothing(request: Request) -> list[str]:
    """The `Refuse` of a place that takes any text."""
    return []


Onto = Callable[[Mapping[str, Any], bool], Request]
"""For a ledger whose entries code makes: the entry to save, from the thread as it is under the lock.

The flag says that this save stands already. Then what it gives back must fit the form, and is not posted.
"""


class Ready(NamedTuple):
    draft: records.Draft
    human: str
    agent_detail: str


@dataclass(frozen=True)
class _Kept:
    """A finished comment on disk, from before it is posted until it is known to stand alone."""

    write: str
    kind: str
    call: str
    """What tells this call from another: the id its caller gave it, else a hash of the whole input."""
    body: str
    posted: dict[str, Any] | None = None
    """What the tracker answered, when it did."""

    def path(self, folder: Path) -> Path:
        return folder / f"{self.write}.json"

    def store(self, folder: Path) -> None:
        atomic_write(self.path(folder), json.dumps(asdict(self), indent=1))


async def save(
    adapter: Store,
    issue: str,
    request: Request,
    *,
    clean: Clean,
    finish: Finish,
    write: str | None = None,
    refuse: Refuse = nothing,
    onto: Onto | None = None,
) -> dict[str, Any]:
    """Post the record that `request` asks for, unless it stands already, and say what stands now.

    The answer has the comment's `id`, `comment_id` and `url`, its `kind` and `version` or `name`, and `state`:
    `checked`, `clash`, `broken`, `unconfirmed` when it does not show yet, or `old` when it was posted without its
    record, as that made it too long. `warnings` says what to do about it.
    Raises `NotSaved` when nothing was posted, and when that is not known.

    `write` is the save's id, from a caller that notes it before the call. An earlier try under it is then this save,
    whatever `request` says now; without it, one with the same `request` is.

    With `onto`, `request` is the caller's raw input and tells only one call from another. An earlier try that may be
    lost is sent again when nothing was added since, and else made anew, as another save.
    """
    started, call = time.time_ns(), write or request.digest
    thread = await _read(adapter, issue, request.kind)
    folder = _folder(thread["issue"])
    async with _locked(folder, started) as missed:
        if missed:
            thread = await _read(adapter, issue, request.kind)
        copies = _copies(folder)
        own = {str(comment["id"]) for copy in copies for comment in _ours(copy, thread["comments"], adapter)}
        if onto:
            stands = _before(adapter, folder, call, copies, thread).stands
            if not stands:
                _all_shown(copies, request, thread, adapter, folder)
            request = onto(thread, stands)
        try:
            ready = prepare(request, thread["issue"], clean, refuse)
        except records.Faults as exc:
            raise NotSaved(_corrections(exc.each, _old_form(request, thread["comments"], own))) from None
        ready = _follows_as_read(ready, thread["comments"])
        before = _before(adapter, folder, call, copies, thread)
        if before.saved and before.found:
            return {**_standing(before.saved.at, before.found, thread, folder), "already_saved": True}
        kept = before.kept
        if onto and not before.stands:
            fits = (copy for copy in copies if copy.call == call and _still_right(copy, ready.draft, thread, clean))
            kept = next(fits, kept)
        # A post that the tracker confirmed is not sent again, even while no read shows it.
        if kept and before.stands:
            return {**_judged(kept, thread, adapter, folder), "already_saved": True}
        if (kept or before.saved) and thread["comments_truncated"]:
            raise NotKnown(
                "Nothing was posted now, but this save was sent before, and the read of the ticket's comments was cut, "
                f"so whether it stands is unresolved. Look at the ticket's newest comments. {AGAIN}"
            )
        missed = _missed(ready.draft, thread)
        if kept and missed:
            raise NotKnown(
                f"Nothing was posted now. This entry was sent before, no read shows it, and {missed} Make that entry "
                "from the newest one, with its id as `follows`."
            )
        standing, first = _base(ready.draft, thread["comments"], own), kept is None
        if kept is None or not _still_right(kept, ready.draft, thread, clean):
            write = kept.write if kept and not onto else write
            kept = await _composed(request, ready, thread, standing, clean, finish, write, call)
            try:
                kept.store(folder)
            except OSError as exc:
                raise NotSaved(
                    f"Nothing was posted: the copy that every save keeps could not be written. {exc}"
                ) from None
        kept = await _posted(adapter, issue, kept, folder, first=first)
        answer = _judged(kept, await _read_back(adapter, issue, thread["issue"]), adapter, folder)
        # A read that shows the entry says itself what that left out.
        told = [*records.advice(ready.draft), *([missed] if missed and answer["state"] == "unconfirmed" else [])]
        if thread["comments_truncated"] and records.KINDS[ready.draft.kind].carries:
            told.append("The read of the ticket's comments was cut, so an entry that you did not see may not be named.")
        return {**answer, "warnings": [*answer.get("warnings", []), *told]} if told else answer


def _follows_as_read(ready: Ready, comments: list[dict[str, Any]]) -> Ready:
    """`ready` with the entry it `follows` under the id that a read gives it: on some trackers a post gives another."""
    follows = str(getattr(ready.draft.fields, "follows", None) or "")
    for comment in comments if follows else []:
        if follows == comment["id"] or re.search(rf"(?:^|\W){re.escape(follows)}$", str(comment.get("url") or "")):
            fields = ready.draft.fields.model_copy(update={"follows": comment["id"]})
            return ready._replace(draft=ready.draft.model_copy(update={"fields": fields}))
    return ready


def _all_shown(copies: list[_Kept], request: Request, thread: Mapping[str, Any], adapter: Store, folder: Path) -> None:
    """Refuse to build on a thread that does not show yet what this machine added to it."""
    for copy in copies:
        same = request.kind is not None and copy.kind == request.kind.name
        if same and copy.posted and not _ours(copy, thread["comments"], adapter):
            raise NotSaved(
                f"Nothing was posted: this machine added comment {copy.posted['comment_id']} before, no read shows it "
                "yet, and this entry has to build on it. Make the same call again in a moment. If "
                f"{copy.posted['url']} is gone, delete {copy.path(folder)} first."
            )


def _missed(draft: records.Draft, thread: Mapping[str, Any]) -> str | None:
    """What to say of each entry of a ledger that came after the one `draft` was built on, or None."""
    if records.KINDS[draft.kind].carries is None:
        return None
    follows = getattr(draft.fields, "follows", None)
    return _take_over(draft.kind, records.passed_over(thread["comments"], draft.kind, follows))


def _take_over(kind: str, entries: list[records.Comment]) -> str | None:
    if not entries:
        return None
    added = ", ".join(f"{records.shown(e['author'] or 'an unknown author')} added {e['id']}" for e in entries[-5:])
    its = "its" if len(entries) == 1 else "their"
    return f"{added} after the entry you read: carry {its} {records.KINDS[kind].carries} over in a next entry."


def prepare(request: Request, on: str, clean: Clean, refuse: Refuse = nothing) -> Ready:
    """What the caller gave for a record of the ticket `on`, scrubbed and checked. Raises `records.Faults`."""
    kind, mark, human = request.kind, records.mark_of(request.record), request.human
    faults = refuse(request)
    if kind and kind.name == plan_record.KIND:
        record, human, wrong = plan_record.checked(request.record, human, on, lambda text: clean(text, on))
        request, faults = request._replace(record=record), faults + wrong
    if kind and mark:
        try:
            # Before the scrub: a credential that is a part of the ticket's reference would change this line's id.
            human = records.without_heading(human, kind.name, *mark)
        except ValueError as exc:
            faults.append(str(exc))
    if not human.strip() and not (kind and kind.speaks):
        faults.append("human: is empty, and a person reads this part")
    if kind and kind.needs_detail and not request.agent_detail.strip():
        faults.append(f"agent_detail: is empty, and the next step needs more than the fields of a {kind.name}")
    human, agent_detail = clean(human, ""), clean(request.agent_detail, "")
    try:
        draft = records.draft(request.record, lambda text: clean(text, on))
    except records.Faults as exc:
        raise records.Faults(exc.each + faults) from None
    if faults:
        raise records.Faults(faults)
    return Ready(draft, human, agent_detail)


async def record_for(
    draft: records.Draft,
    on: str,
    replaces: Iterable[tuple[int, str]],
    clean: Clean,
    write: str | None = None,
    *,
    public: bool = False,
) -> records.Record:
    """The record that `draft` becomes in a save made now, over the `(version, comment)` pairs it `replaces`.

    `write` is the save's id; without it, a new one. In `public` it names no person and no source. Raises
    `records.Faults`.
    """
    draft = draft.model_copy(update={"sources": []}) if public else draft
    person = None if public else await to_thread.run_sync(_git_user)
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


def _public(thread: Mapping[str, Any]) -> bool:
    """Whether anybody may be able to read this thread. A tracker's thread says nothing of it."""
    return thread.get("public", False) is not False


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


async def _read(adapter: Store, issue: str, kind: records.Kind | None) -> dict[str, Any]:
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
            f"unresolved. {AGAIN} "
            + _by_hand(
                "If the person has looked at the ticket and names its newest version, you can save the next one "
                "without the data.",
                kind,
            )
        )
    return thread


async def _read_back(adapter: Store, issue: str, on: str) -> dict[str, Any]:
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
    try:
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
            # On a full disk the save's own answer counts, and this time does not.
            with contextlib.suppress(OSError):
                handle.truncate(0)
                handle.write(str(time.time_ns()))
                handle.flush()
    finally:
        with contextlib.suppress(OSError):
            handle.close()


def _copies(folder: Path) -> list[_Kept]:
    copies = []
    for path in sorted(folder.glob("*.json")):
        try:
            copy = _Kept(**json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError):  # not a copy this version can read: never a reason to stop
            continue
        texts = (copy.write, copy.kind, copy.call, copy.body)
        if all(isinstance(text, str) for text in texts) and _answered(copy.posted) and records.parse(copy.body):
            copies.append(copy)
    return copies


def _answered(posted: object) -> bool:
    """Whether a file's `posted` is what a tracker answers to a post, or null."""
    return posted is None or (isinstance(posted, dict) and {"comment_id", "url"} <= posted.keys())


@dataclass(frozen=True)
class _Saved:
    """What stays of a copy whose comment stood alone and whole: enough to know the same call again, and no text."""

    call: str
    """As in the copy."""
    comment: str
    """The comment's id as a read gives it."""
    at: dict[str, Any]
    """What the tracker answered to the post."""

    def store(self, folder: Path) -> None:
        with contextlib.suppress(OSError):
            (folder / "saved").mkdir(exist_ok=True)
            atomic_write(folder / "saved" / f"{self.call}.json", json.dumps(asdict(self)))


def _saved_before(folder: Path, call: str) -> _Saved | None:
    """What an earlier save of this same call left, when it was confirmed."""
    try:
        saved = _Saved(**json.loads((folder / "saved" / f"{call}.json").read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        return None
    return saved if saved.at and _answered(saved.at) else None


class _Before(NamedTuple):
    """What an earlier try at one call left, here and on the ticket."""

    kept: _Kept | None
    saved: _Saved | None
    found: records.Found | None
    """The comment that `saved` names, when a read shows it."""
    stands: bool
    """Whether a comment of it is known to stand: a read shows it, or the tracker confirmed the post."""


def _before(adapter: Store, folder: Path, call: str, copies: list[_Kept], thread: Mapping[str, Any]) -> _Before:
    saved = _saved_before(folder, call)
    found = next((read for read in _records(thread) if saved and read.comment == saved.comment), None)
    same = [copy for copy in copies if copy.call == call]
    shows = next((copy for copy in same if _ours(copy, thread["comments"], adapter)), None)
    kept = shows or next(iter(same), None)
    return _Before(kept, saved, found, bool(found or shows or (kept and kept.posted)))


def _still_right(kept: _Kept, draft: records.Draft, thread: Mapping[str, Any], clean: Clean) -> bool:
    """Whether the kept text can go as it is. Sent twice with one text, a save is one record, so it goes when it can.

    A caller that names its save may ask for other fields now. And this process may hold a credential by now that it
    did not hold when the copy was made, or the place may be public now.
    """
    read = records.parse(kept.body)
    if read is None or read.record is None or read.record.body != draft.fields:
        return False
    named = read.record.for_ or read.record.sources
    return not (named and _public(thread)) and clean(kept.body, thread["issue"]) == kept.body


class Earlier(NamedTuple):
    """An earlier try at a save whose id the caller gave."""

    body: str
    """Its comment, as a read shows it, or as it was kept here to be posted."""
    stands: bool


def earlier(adapter: Store, thread: Mapping[str, Any], write: str) -> Earlier | None:
    """What `save` will go by for `write` on the ticket of `thread`, or None. Raises `NotSaved` without a folder."""
    folder = _folder(thread["issue"])
    before = _before(adapter, folder, write, _copies(folder), thread)
    if before.found:
        body = next(comment["body"] for comment in thread["comments"] if str(comment["id"]) == before.found.comment)
        return Earlier(str(body), stands=True)
    return Earlier(before.kept.body, before.stands) if before.kept else None


def _ours(kept: _Kept, comments: list[dict[str, Any]], adapter: Store) -> list[dict[str, Any]]:
    """The comments that are this save: under its heading, with its `write`, or with a cut-off part of its text.

    The heading alone is no such part, as anybody can post that.
    """
    whole = adapter.as_read(kept.body).strip()
    heading = whole.partition("\n")[0]
    ours = []
    for comment in comments:
        text = str(comment["body"]).replace("\r\n", "\n").strip()
        first, below, _ = text.partition("\n")
        if first == heading and (kept.write in text or (below and whole.startswith(text))):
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
    said = f" and `checkpoint: {standing.version + 1}` in the plan file" if records.KINDS[kind].numbered else ""
    if any(comment["id"] in own for comment in standing.comments):
        return (
            f"{stands} It is your own earlier save from this machine, which was not confirmed. If its text is right, "
            f"nothing is left to do. To change it, save again with `base_version: {standing.version}`{said}."
        )
    return f"{stands} Read it, then save on it with `base_version: {standing.version}`{said}."


def without_data(request: Request) -> str:
    """How to post a record that is too long with its data, for a kind that may go without; else empty."""
    if request.kind is None or request.kind.large is None:
        return ""
    return _by_hand("If it cannot be shorter, save it without the data.", request.kind, records.mark_of(request.record))


def _old_form(request: Request, comments: list[dict[str, Any]], own: set[str]) -> str:
    """How to post without `record` when the fields cannot be given; on a stale base, what stands instead."""
    kind, mark = request.kind, records.mark_of(request.record)
    if kind is None:
        return ""
    if kind.versioned and mark:
        standing, base = records.highest(comments, kind.name), request.record.get("base_version")
        if (standing.version if standing else None) != base:
            return _stale(kind.name, base, standing, own)
    return _by_hand("If you cannot give the fields, save it without the data.", kind, mark)


def _by_hand(offer: str, kind: records.Kind, mark: records.Mark | None = None) -> str:
    """`offer`, then how to post a record of `kind` without its data; empty for a kind that is never posted so."""
    if kind.by_hand is None:
        return ""
    heading = kind.heading(*mark) if mark else ""
    if not kind.match(heading):
        heading = kind.title.format(version="<N>", name="<id>")
    # Without a record the next step has the text alone, so each field has to stand in it.
    return (
        f"{offer} Put every field into `agent_detail`: {kind.by_hand}. Then post without `record`, with `{heading}` "
        "as the first line of `human`."
    )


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
    call: str,
) -> _Kept:
    replaces = [(standing.version, comment["id"]) for comment in standing.comments] if standing else []
    try:
        record = await record_for(ready.draft, thread["issue"], replaces, clean, write, public=_public(thread))
        finished = finish(record, ready.human, ready.agent_detail)
    except records.Faults as exc:
        raise NotSaved(_corrections(exc.each)) from None
    if finished.faults:
        # The entry that releases a hold must never be stuck, so a ledger that is too long may go without its data.
        stuck = finished.leaks or (finished.too_long and records.KINDS[record.kind].carries)
        offer = _old_form(request, thread["comments"], set()) if stuck else ""
        offer = offer or (without_data(request) if finished.too_long else "")
        raise NotSaved(_corrections(finished.faults, offer))
    return _Kept(record.write, record.kind, call, finished.body)


async def _posted(adapter: Store, issue: str, kept: _Kept, folder: Path, *, first: bool) -> _Kept:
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


def _judged(kept: _Kept, thread: dict[str, Any], adapter: Store, folder: Path) -> dict[str, Any]:
    """What the thread says of this save. The copy goes only when the comment stands alone and whole."""
    ours = _ours(kept, thread["comments"], adapter)
    ids = {comment["id"] for comment in ours}
    found = next((read for read in _records(thread) if read.comment in ids), None)
    at = kept.posted or {"id": thread["issue"], "comment_id": ours[0]["id"], "url": ours[0]["url"]}
    if found is None:
        written = records.parse(kept.body)
        assert written is not None  # `finish` read it before it was kept
        why = f"reading it back failed: {thread['failed']}" if "failed" in thread else "no read shows it yet"
        warning = (
            f"The tracker took the comment ({at['comment_id']}), but {why}. Make the same call again before you go on: "
            f"it looks again and posts nothing twice. If it never shows, look at {at['url']}; if it is gone there, "
            f"delete {kept.path(folder)} and make the call again."
        )
        return _answer(at, written, "unconfirmed", [warning], thread)
    by_itself = found.state == "old" and _went_without(kept, found, ours, adapter)
    if found.state == "checked" or by_itself:
        _Saved(kept.call, found.comment, at).store(folder)
        kept.path(folder).unlink(missing_ok=True)
        # A ledger's entry that was made anew has a copy of each earlier try.
        for copy in _copies(folder):
            if copy.call == kept.call:
                copy.path(folder).unlink(missing_ok=True)
    return _standing(at, found, thread, folder, None if by_itself else kept)


def _went_without(kept: _Kept, found: records.Found, ours: list[dict[str, Any]], adapter: Store) -> bool:
    """Whether the comment was posted without a record, and stands whole."""
    read = records.parse(kept.body)
    if read is None or read.record is not None:
        return False
    body = next(str(comment["body"]) for comment in ours if comment["id"] == found.comment)
    return body.replace("\r\n", "\n").strip() == adapter.as_read(kept.body).strip()


def _records(thread: Mapping[str, Any]) -> list[records.Found]:
    return records.index(thread["comments"], thread["issue"])


def _standing(
    at: dict[str, Any], found: records.Found, thread: dict[str, Any], folder: Path, kept: _Kept | None = None
) -> dict[str, Any]:
    """The answer for a save whose comment a read shows as `found`, with its copy where one is still kept."""
    if found.state == "clash":
        warning = f"{found.warning}. Yours is comment {found.comment}. Tell the person before you go on."
        return _answer(at, found, "clash", [warning], thread)
    if found.state == "old" and kept is None and records.KINDS[found.kind].own_block:
        warning = (
            "The entry counts. It stands without its record, as one that is too long with it does, so a later read "
            "cannot tell which entry it was built on."
        )
        return _answer(at, found, "old", [warning], thread)
    if found.state != "checked":
        again = f"with `base_version: {found.version}`" if found.version else "with a word changed"
        why = found.warning or "it was cut above its data, or text was added below it"
        where = f" The text you gave is kept in {kept.path(folder)}." if kept else ""
        # The text of such a kind is never whole without its data.
        by_text = not records.KINDS[found.kind].in_data_only
        then = "The next step works from its text, so read that. If it is not whole, save" if by_text else "Save"
        warning = f"The comment stands, but its data does not count: {why}. {then} it again {again}.{where}"
        return _answer(at, found, "broken", [warning], thread)
    warnings = [f"The comment was {found.warning}."] if found.warning else []
    if missed := _take_over(found.kind, records.left_out(thread["comments"], found)):
        warnings.append(missed)
    unseen = _unseen(found, thread, folder)
    return _answer(at, found, "clash" if unseen else "checked", unseen + warnings, thread)


def _unseen(found: records.Found, thread: dict[str, Any], folder: Path) -> list[str]:
    """What to say of each other save of this version that the tracker took from this machine and no read shows."""
    if found.version is None:
        return []
    shown = {read.write for read in _records(thread)}
    said = []
    for copy in _copies(folder):
        other = records.parse(copy.body)
        if not copy.posted or copy.write in shown or other is None or other.kind != found.kind:
            continue
        if other.version == found.version:
            said.append(
                f"This machine saved another v{found.version} before, comment {copy.posted['comment_id']}, and no read "
                f"shows it yet. None of them is chosen: when {copy.posted['url']} shows it, agree on one, then save "
                f"the next version on it. If it is gone there, delete {copy.path(folder)}."
            )
    return said


def _answer(
    at: dict[str, Any], found: records.Found, state: str, warnings: list[str], thread: dict[str, Any]
) -> dict[str, Any]:
    version = {"version": found.version} if found.version else {"name": found.name} if found.name else {}
    newest = records.highest(thread["comments"], found.kind)
    if found.version and newest and newest.version > found.version:
        warnings = [*warnings, f"v{newest.version} stands above it by now: read that before you go on."]
    if found.comment and records.KINDS[found.kind].carries:
        for entry in records.passed_over(thread["comments"], found.kind, found.comment)[-1:]:
            warnings = [
                *warnings,
                f"Comment {entry['id']} by {records.shown(entry['author'] or 'an unknown author')} stands above it by "
                "now: read that before you go on. To save this once more on top of that, change a word in it.",
            ]
    return {**at, "kind": found.kind, **version, "state": state, **({"warnings": warnings} if warnings else {})}
