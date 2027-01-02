"""Saves one checked record as a comment, so that no text is lost, none is posted twice and no clash goes unnamed.

A tracker has no lock of its own, so two machines can still save one version at once: that is found and named, never
settled.

It names no tracker: the adapter is an argument. The caller lends what every comment shares: the scrub, and how two
halves become one checked body.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable, Iterable, Iterator, Mapping, Sequence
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

from anyio import to_thread

from . import cleaning, config, plan_record, records, session_versions
from .atomic import atomic_write
from .state_lock import StillHeld, waiting
from .tracker import TrackerError

LOCK_WAIT = 30.0
LOCK_STEP = 0.1
"""How long a save waits for another one on the same ticket, and how often it looks, in seconds."""

AGAIN = (
    "Make the same call again with nothing changed: it looks for the comment first. If the same message comes back, "
    "stop and tell the person."
)


FOR_CODE = ("read_id", "causes", "others")
"""The keys of `save`'s answer that no agent needs: a caller that is code reads these, never a warning's words."""


class NotSaved(Exception):
    """The save ended without a comment that is known to stand.

    `what` says what was posted and why, `then` what the caller can do, and `kept` where the text is. The message is
    all three.
    """

    def __init__(self, what: str, then: str = "", kept: Path | None = None) -> None:
        where = f"The text is kept in {kept}." if kept else ""
        super().__init__(" ".join(part for part in (what, then, where) if part))
        self.what, self.then, self.kept = what, then, kept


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
        """The whole call as a hash: equal only for the same call made again."""
        return hashlib.sha256(json.dumps(self, sort_keys=True, default=str).encode()).hexdigest()

    @property
    def kind(self) -> records.Kind | None:
        """The kind that `record` names, or None when there is no such kind."""
        name = self.record.get("kind")
        return records.KINDS.get(name) if isinstance(name, str) else None


Refuse = Callable[[Request], list[str]]
"""What a place allows in no text, as faults that name the field."""


def nothing(request: Request) -> list[str]:
    """The `Refuse` of a place that takes any text."""
    return []


Onto = Callable[[Mapping[str, Any], bool, str | None], Request]
"""For a ledger whose entries code makes: the entry to save, from the thread as it is under the lock.

The flag says that this save stands already, and the id is its comment's, once a read shows that. Then what it gives
back must fit the form, and is not posted.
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
    `FOR_CODE` is for the caller itself: `read_id`, the comment's id as a read gives it, once one shows the comment (a
    post can answer with another id); `causes`, for each warning `exposed`, `above`, `edited`, `passed_over`, `cut`,
    `advice`, `credential` or the `state` that it is about; and `others`, a sentence on each other save of the version
    in a clash.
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
        before = _before(adapter, folder, call, copies, thread)
        if onto:
            if not before.stands:
                _all_shown(copies, request, thread, adapter, folder)
            request = onto(thread, before.stands, before.comment)
        try:
            ready = prepare(request, thread["issue"], clean, refuse)
        except records.Faults as exc:
            raise NotSaved(_corrections(exc.each), _old_form(request, thread["comments"], own)) from None
        ready = _follows_as_read(ready, thread["comments"])
        looks = [("credential", text) for text in credentials(ready)]
        if before.saved and (found := before.found):
            # By its `write` too: `_records` leaves out a second comment of the same save.
            writes = [write for write in (found.write, *before.saved.tries) if write]
            stands = [
                comment
                for comment in thread["comments"]
                if str(comment["id"]) == before.saved.comment or any(one in str(comment["body"]) for one in writes)
            ]
            answer = _standing(before.saved.at, found, thread, folder)
            return {**exposed(warned(answer, last=looks), stands, thread["issue"], clean), "already_saved": True}
        kept = before.kept
        if onto and not before.stands:
            fits = (copy for copy in before.tries if _still_right(copy, ready, thread, clean))
            kept = next(fits, kept)
        # A post that the tracker confirmed is not sent again, even while no read shows it.
        if kept and before.stands:
            # Until a read shows the comment, the copy says what it holds.
            stands = _of_any(before.tries, thread["comments"], adapter)
            stands = stands or [{**(kept.posted or {}), "body": kept.body}]
            answer = _judged(kept, thread, adapter, folder)
            return {**exposed(warned(answer, last=looks), stands, thread["issue"], clean), "already_saved": True}
        if (kept or before.saved) and thread["comments_truncated"]:
            raise NotKnown(
                "Nothing was posted now, but this save was sent before, and the read of the ticket's comments was cut, "
                "so whether it stands is unresolved.",
                f"Look at the ticket's newest comments. {AGAIN}",
            )
        passed_over = _passed_over(ready.draft, thread)
        if kept and passed_over and _came_after(ready.draft, thread):
            raise NotKnown(
                f"Nothing was posted now. This entry was sent before, no read shows it, and {passed_over}",
                "Make that entry from the newest one, with its id as `follows`.",
            )
        standing, first = _base(ready.draft, thread["comments"], own), kept is None
        _all_answered(ready.draft, thread, sent_before=not first)
        if kept is None or not _still_right(kept, ready, thread, clean):
            write = kept.write if kept and not onto else write
            kept = await _composed(request, ready, thread, standing, clean, finish, write, call)
            try:
                kept.store(folder)
            except OSError as exc:
                raise NotSaved(
                    f"Nothing was posted: the copy that every save keeps could not be written. {exc}"
                ) from None
        kept = await _posted(adapter, issue, kept, folder, first=first)
        after = await _read_back(adapter, issue, thread["issue"])
        # An earlier try at this save may show only now, with a text that was not yet cleaned of the credential.
        stands = _of_any([kept, *before.tries], after["comments"], adapter)
        answer = _judged(kept, after, adapter, folder)
        told = [("advice", text) for text in records.advice(ready.draft)]
        told += [("lacks", text) for text in _lacks(ready.draft, thread)]
        told += _reviewed_before(ready.draft, after if after["comments"] else thread)
        told += [("advice", text) for text in _review_advice(ready.draft, thread)] + looks
        # A read that shows the entry says itself what that left out.
        if passed_over and answer["state"] == "unconfirmed":
            told.append(("passed_over", passed_over))
        if thread["comments_truncated"] and records.KINDS[ready.draft.kind].carries:
            cut = "The read of the ticket's comments was cut, so an entry that you did not see may not be named."
            told.append(("cut", cut))
        return exposed(warned(answer, last=told), stands, thread["issue"], clean)


def _follows_as_read(ready: Ready, comments: list[dict[str, Any]]) -> Ready:
    """`ready` with each comment it names under the id that a read gives it: on some trackers a post gives another.

    A person's `comment 40`, `#40` or whole link names the same one.
    """

    def as_read(given: str) -> str:
        name = given.strip().removeprefix("comment ").lstrip("#")
        for comment in comments if name else []:
            if name == comment["id"] or re.search(rf"(?:^|\W){re.escape(name)}$", str(comment.get("url") or "")):
                return str(comment["id"])
        return given

    fields, change = ready.draft.fields, {}
    if follows := getattr(fields, "follows", None):
        change["follows"] = as_read(follows)
    if also_seen := getattr(fields, "also_seen", None):
        change["also_seen"] = [as_read(one) for one in also_seen]
    if isinstance(fields, records.SpecBody | records.RunBody) and fields.answers:
        answers = [one.model_copy(update={"review": as_read(one.review)}) for one in fields.answers]
        change["answers"] = answers
    if isinstance(fields, records.ReviewBody):
        change["of"] = fields.of.model_copy(update={"comment": as_read(fields.of.comment)})
    if not change:
        return ready
    return ready._replace(draft=ready.draft.model_copy(update={"fields": fields.model_copy(update=change)}))


def _all_answered(draft: records.Draft, thread: Mapping[str, Any], *, sent_before: bool) -> None:
    """Refuse a plan that leaves out a finding of a review on the ticket, or answers one as only a person can.

    It offers no way to post without the data: in that form a plan answers nothing.
    """
    if not isinstance(draft.fields, records.SpecBody):
        return
    faults = _ended(_answers_wrong(draft.fields, _records(thread)))
    if not faults:
        return
    what = " ".join(["Nothing was posted: the plan has to answer each finding of a review on the ticket.", *faults])
    then = "Answer these, then ask for the sign-off again, as the approved text has changed."
    if sent_before:
        what = f"{what} This plan was also sent before, and whether that stands is not known."
        raise NotKnown(what, f"Look at the ticket's newest comments first. {then}")
    raise NotSaved(what, then)


def _answers_wrong(fields: records.SpecBody | records.RunBody, found: list[records.Found]) -> list[str]:
    """Each finding in the thread `found` that `answers` leaves open, and each answer that cannot stand there."""
    answers, run, before = fields.answers, isinstance(fields, records.RunBody), records.review_answers(found)
    reviews = {read.comment: read for read in found if read.kind == "review"}
    unanswered = records.open_findings(found)
    given = {(one.review, one.finding) for one in answers}
    faults = []
    for review, findings in unanswered.items():
        who = f"Review {records.who(review, reviews[review].author)}"
        if left := [records.shown(one) for one in findings if (review, one) not in given]:
            faults.append(f"{who}: `answers` leaves out {', '.join(left)}")
        if not findings and (review, None) not in given:
            faults.append(
                f"{who}: its data does not count, and `answers` has nothing for it: show the person its text, and "
                "give their one answer with `finding: null`"
            )
    seen: set[tuple[str, str | None]] = set()
    for at, one in enumerate(answers):
        named, read = f"`answers.{at}`", reviews.get(one.review)
        body = read.record.body if read and read.record and records.usable(read) else None
        kinds = {each.id: each.kind for each in body.findings} if isinstance(body, records.ReviewBody) else None
        if read is None:
            faults.append(f"{named}: no review on the ticket is comment {records.shown(one.review)}")
        elif one.finding is None and kinds is not None:
            faults.append(f"{named}: the data of that review counts, so answer each finding by its id")
        elif one.finding is not None and kinds is None:
            faults.append(f"{named}: the data of that review does not count, so give one answer with `finding: null`")
        elif one.finding is not None and kinds is not None and one.finding not in kinds:
            faults.append(f"{named}: that review has no finding {records.shown(one.finding)}")
        elif run and (stands := before[one.review].get(one.finding)) and stands.by.kind == "spec":
            faults.append(f"{named}: spec v{stands.by.version} answered that already, and its answer stands")
        elif one.by == "agent" and (
            run or one.result == "kept" or one.finding is None or (kinds or {})[one.finding] != "gap"
        ):
            what = "what stays as it was" if one.result == "kept" else "a choice" if one.finding else "a whole review"
            what = "a finding in a retrospective" if run else what
            faults.append(f"{named}: only a person can settle {what}: ask them, and give their answer `by: person`")
        if (one.review, one.finding) in seen:  # named in two ways, which the form cannot see
            faults.append(f"{named}: an earlier answer is for that finding too")
        seen.add((one.review, one.finding))
    return faults


def _reviewed_before(draft: records.Draft, thread: Mapping[str, Any]) -> list[tuple[str, str]]:
    """What to say of a review whose plan has a newer version by now. It is never refused: its findings still count."""
    newest = records.highest(thread["comments"], "spec")
    if not isinstance(draft.fields, records.ReviewBody) or newest is None or newest.version <= draft.fields.of.version:
        return []
    comment = records.shown(newest.comments[-1]["id"])
    told = (
        f"This review is of Execution Plan v{draft.fields.of.version}, and v{newest.version} (comment {comment}) is "
        "newer. Its findings stand: the next version has to answer each. Tell the person."
    )
    return [("advice", told)]


def _review_advice(draft: records.Draft, thread: Mapping[str, Any]) -> list[str]:
    """What to say of a retrospective's answers that close nothing, and of a review that names another plan or id."""
    fields, found = draft.fields, _records(thread)
    if isinstance(fields, records.RunBody):
        return _ended(_answers_wrong(fields, found))
    if not isinstance(fields, records.ReviewBody):
        return []
    of, told = fields.of, []
    plans = [*found, *records.headed(thread["comments"])]
    named = any((read.kind, read.comment, read.version) == ("spec", of.comment, of.version) for read in plans)
    if not named and not thread["comments_truncated"]:
        told.append(f"`of`: comment {records.shown(of.comment)} is not Execution Plan v{of.version} of this ticket.")
    if same := [read.comment for read in found if read.kind == "review" and read.name == fields.id]:
        told.append(f"`id`: the review in comment {records.shown(same[0])} has it too. `colab_start` gives a free one.")
    return told


async def on_the_ticket(adapter: Store, issue: str, ready: Ready) -> tuple[list[str], list[str]]:
    """What a save on `issue` would refuse for its reviews as they stand now, and what it would warn of."""
    thread = await _read(adapter, issue, records.KINDS[ready.draft.kind])
    draft = _follows_as_read(ready, thread["comments"]).draft
    wrong = _answers_wrong(draft.fields, _records(thread)) if isinstance(draft.fields, records.SpecBody) else []
    return wrong, [*(text for _, text in _reviewed_before(draft, thread)), *_review_advice(draft, thread)]


def _all_shown(copies: list[_Kept], request: Request, thread: Mapping[str, Any], adapter: Store, folder: Path) -> None:
    """Refuse to build on a thread that does not show yet what this machine added to it."""
    for copy in copies:
        same = request.kind is not None and copy.kind == request.kind.name
        if same and copy.posted and not _ours(copy, thread["comments"], adapter):
            raise NotSaved(
                f"Nothing was posted: this machine added comment {records.shown(copy.posted['comment_id'])} before, no "
                "read shows it yet, and this entry has to build on it.",
                f"Make the same call again in a moment. If {_url(copy.posted)} is gone or was changed, delete "
                f"{copy.path(folder)} first.",
            )


def _passed_over(draft: records.Draft, thread: Mapping[str, Any]) -> str | None:
    """What to say of each entry of a ledger that `draft` was made without, or None."""
    if records.KINDS[draft.kind].carries is None:
        return None
    follows, also_seen = getattr(draft.fields, "follows", None), getattr(draft.fields, "also_seen", ())
    cut = bool(thread["comments_truncated"])
    entries = records.unseen(thread["comments"], draft.kind, follows, also_seen, cut=cut)
    return _take_over(draft.kind, entries, follows, thread)


def _came_after(draft: records.Draft, thread: Mapping[str, Any]) -> bool:
    """Whether an entry came after the one `draft` was built on that it does not name."""
    follows, named = getattr(draft.fields, "follows", None), getattr(draft.fields, "also_seen", ())
    later = records.passed_over(thread["comments"], draft.kind, follows)
    return later is None or any(entry["id"] not in named for entry in later)


def _lacks(draft: records.Draft, thread: Mapping[str, Any]) -> list[str]:
    """What to say of each entry that `draft` names in `also_seen` and that is not there, or has what `draft` lacks."""
    named, (_, place) = getattr(draft.fields, "also_seen", ()), records.entries(thread["comments"], draft.kind)
    whole = draft.kind == "mvp-ledger" and not thread["comments_truncated"]
    nowhere = [f"`{records.shown(one)}`" for one in named if whole and one not in place]
    gone = f"`also_seen` names {', '.join(nowhere)}, and no entry of this ledger on the ticket has that id."
    return [gone] * bool(nowhere) + [
        f"This entry names {records.shown(entry['id'])} by {_author(entry)} in `also_seen`, but lacks some of its "
        f"{', '.join(f'`{name}`' for name in fields)}. If that was not on purpose, give them in a next entry."
        for entry, fields in records.lacks(thread["comments"], draft.fields, named)
    ]


def _take_over(
    kind: str, entries: list[records.Comment] | None, follows: str | None, thread: Mapping[str, Any]
) -> str | None:
    if entries is None:
        # A read that was cut may have left it out, and the save says so itself.
        return None if thread["comments_truncated"] else f"{records.not_there(follows)}."
    if not entries:
        return None
    added = ", ".join(f"{_author(entry)} added {records.shown(entry['id'])}" for entry in entries[-5:])
    added = f"{added}, with {len(entries) - 5} more before them," if len(entries) > 5 else added
    its = "its" if len(entries) == 1 else "their"
    them, each = ("it", "it") if len(entries) == 1 else ("them", "each")
    later = records.passed_over(thread["comments"], kind, follows) or []
    # A way back that is lost looks like a fork here, and an older entry can hold what was released or dropped since.
    shows = f"and nothing shows that the entry you built on had {them}"
    when = "after the entry you read" if entries[0] in later else shows
    # The tool of another ledger names them itself.
    name = f", and name {each} there in `also_seen`" if kind == "mvp-ledger" else ""
    return (
        f"{added} {when}: compare {its} {records.KINDS[kind].carries} with yours, and give what should still stand "
        f"in a next entry{name}."
    )


def _author(entry: records.Comment) -> str:
    return records.shown(entry["author"] or "an unknown author")


def prepare(request: Request, on: str, clean: Clean, refuse: Refuse = nothing) -> Ready:
    """What the caller gave for a record of the ticket `on`, scrubbed and checked. Raises `records.Faults`."""
    kind, mark, human = request.kind, records.mark_of(request.record), request.human
    faults = [clean(fault, "") for fault in refuse(request)]  # it shows the words beside what it names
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


def credentials(ready: Ready) -> list[str]:
    """What to say of each text that looks like a credential by its form, and that this process does not hold.

    It only tells: a sample, or the login of a local test database, has such a form too.
    """
    given = Request(ready.draft.model_dump(by_alias=True), ready.human, ready.agent_detail)
    found = (marked(*one, cleaning.CREDENTIAL, cleaning.without_known_credentials) for one in texts(given))
    return [
        f"{at[0]}: holds what looks like a credential, `{at[1]}`. If it is a real one, tell the person now: it has to "
        "be replaced, and taken out here. A sample, or the login of a local test service, can stay."
        for at in found
        if at
    ]


def marked(name: str, text: str, marker: str, without: Callable[[str], str]) -> tuple[str, str] | None:
    """Where in the field `name` `without` puts the first new `marker` into `text`, and the words around that."""
    if without(text).count(marker) <= text.count(marker):
        return None
    # A key's block runs over lines, so where no line has it alone, the field is all there is to name.
    for number, line in enumerate(text.splitlines(), 1):
        cut = without(line)
        if cut.count(marker) > line.count(marker):
            before, _, after = cut.replace("`", " ").partition(marker)
            words = " ".join([*before.split()[-1:], marker, *after.split()[:1]])
            return f"{name}, line {number}" if "\n" in text else name, records.shown(words)
    return name, marker


def texts(request: Request) -> Iterator[tuple[str, str]]:
    """Each text of `request`, by its field."""
    yield "human", request.human
    yield "agent_detail", request.agent_detail
    yield from _within(request.record, "")


def _within(value: Any, name: str) -> Iterator[tuple[str, str]]:
    if isinstance(value, str):
        yield name, value
    elif isinstance(value, Mapping | list):
        for key, inner in value.items() if isinstance(value, Mapping) else enumerate(value):
            yield from _within(inner, f"{name}.{records.shown(key)}" if name else records.shown(key))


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
            f"The tracker said: {_said(exc)}.",
            AGAIN,
        ) from None
    if thread["comments_truncated"] and kind and kind.versioned:
        by_hand = _by_hand(
            "If the person has looked at the ticket and names its newest version, you can save the next one without "
            "the data.",
            kind,
        )
        raise NotSaved(
            "Nothing was posted: the read of the ticket's comments was cut, so which version is the newest is "
            "unresolved.",
            f"{AGAIN} {by_hand}".strip(),
        )
    return thread


async def _read_back(adapter: Store, issue: str, on: str) -> dict[str, Any]:
    try:
        return await adapter.read_comments(issue)
    except Exception as exc:  # whatever failed here, the comment stands and the caller must get its id
        return {"issue": on, "comments": [], "failed": _said(exc)}


def _said(exc: Exception) -> str:
    # Only an adapter's own error is written to be shown.
    return records.shown(str(exc).rstrip("."), records.LONG) if isinstance(exc, TrackerError) else type(exc).__name__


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

    Without file locks it goes on, and a clash is named later.
    """
    async with contextlib.AsyncExitStack() as held:
        try:
            handle, waited = await held.enter_async_context(waiting(folder / ".lock", LOCK_WAIT, LOCK_STEP))
        except StillHeld:
            raise NotSaved(
                f"Nothing was posted: another save on this ticket has been running for {LOCK_WAIT:.0f} seconds.", AGAIN
            ) from None
        except OSError as exc:
            raise NotSaved(f"Nothing was posted: the ticket's lock file could not be opened. {exc}") from None
        if handle is None:
            yield False
            return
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
    tries: Sequence[str] = ()
    """The `write` of each earlier try that was made anew under another one, as that may show later."""

    def store(self, folder: Path) -> None:
        # An older version takes no file with a key that it does not know.
        kept = {key: value for key, value in asdict(self).items() if value}
        with contextlib.suppress(OSError):
            (folder / "saved").mkdir(exist_ok=True)
            atomic_write(folder / "saved" / f"{self.call}.json", json.dumps(kept))


def _saved_before(folder: Path, call: str) -> _Saved | None:
    """What an earlier save of this same call left, when it was confirmed."""
    try:
        saved = _Saved(**json.loads((folder / "saved" / f"{call}.json").read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        return None
    return saved if saved.at and _answered(saved.at) else None


class _Before(NamedTuple):
    """What an earlier try at one call left, here and on the ticket."""

    tries: list[_Kept]
    """Each copy of the call. A ledger's entry that was made anew has one of each try."""
    kept: _Kept | None
    """The one to go by."""
    saved: _Saved | None
    found: records.Found | None
    """The comment that `saved` names, when a read shows it."""
    stands: bool
    """Whether a comment of it is known to stand: a read shows it, or the tracker confirmed the post."""
    comment: str | None
    """The id of that comment, when a read shows it."""


def _before(adapter: Store, folder: Path, call: str, copies: list[_Kept], thread: Mapping[str, Any]) -> _Before:
    saved = _saved_before(folder, call)
    found = next((read for read in _records(thread) if saved and read.comment == saved.comment), None)
    tries = [copy for copy in copies if copy.call == call]
    shows = next(((copy, ours[0]) for copy in tries if (ours := _ours(copy, thread["comments"], adapter))), None)
    kept = shows[0] if shows else next(iter(tries), None)
    comment = found.comment if found else str(shows[1]["id"]) if shows else None
    return _Before(tries, kept, saved, found, bool(comment or (kept and kept.posted)), comment)


def _still_right(kept: _Kept, ready: Ready, thread: Mapping[str, Any], clean: Clean) -> bool:
    """Whether the kept text can go as it is. Sent twice with one text, a save is one record, so it goes when it can.

    A caller that names its save may ask for other fields now. And this process may hold a credential by now that it
    did not hold when the copy was made, or the place may be public now.
    """
    read, (draft, _, detail) = records.parse(kept.body), ready
    if read is None or read.record is None or read.record.body != draft.fields:
        return False
    # The state of such a kind stands in the block of its own, and the thread that code made it from may have changed.
    if records.KINDS[draft.kind].own_block and detail.strip() not in kept.body:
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


def _of_any(tries: list[_Kept], comments: list[dict[str, Any]], adapter: Store) -> list[dict[str, Any]]:
    """The comments that are one of `tries`, each once."""
    ids = {comment["id"] for one in tries for comment in _ours(one, comments, adapter)}
    return [comment for comment in comments if comment["id"] in ids]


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
        f"{records.who(comment['id'], comment['author'])} at {records.shown(comment['created'])}"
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
    if not kind.match(heading) or records.shown(heading, records.LONG) != heading:
        heading = kind.title.format(version="<N>", name="<id>")
    # Without a record the next step has the text alone, so each field has to stand in it.
    return (
        f"{offer} Put every field into `agent_detail`: {kind.by_hand}. Then post without `record`, with `{heading}` "
        "as the first line of `human`."
    )


def _corrections(faults: list[str]) -> str:
    return " ".join(["Nothing was posted. Correct this, then make the call again:", *_ended(faults)])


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
        raise NotSaved(_corrections(finished.faults), offer)
    return _Kept(record.write, record.kind, call, finished.body)


async def _posted(adapter: Store, issue: str, kept: _Kept, folder: Path, *, first: bool) -> _Kept:
    """Post the comment, and give the copy back with the tracker's answer in it."""
    try:
        kept = replace(kept, posted=await adapter.post_comment(issue, kept.body))
    except Exception as exc:
        if not getattr(exc, "refused", False):
            raise NotKnown(
                f"It is not known whether the comment was posted. The tracker said: {_said(exc)}.",
                AGAIN,
                kept.path(folder),
            ) from None
        if not first:
            raise NotKnown(
                f"The tracker refused the comment this time: {_said(exc)}. Whether the earlier attempt at this save "
                "was posted is not known: look for it in the ticket's comments first."
            ) from None
        kept.path(folder).unlink(missing_ok=True)
        raise NotSaved(
            f"Nothing was posted: the tracker refused the comment. It said: {_said(exc)}.",
            "Correct what it names, then make the call again.",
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
            f"The tracker took the comment ({records.shown(at['comment_id'])}), but {why}. Make the same call again "
            "before you go on: it looks again and posts nothing twice. If it never shows, look at "
            f"{_url(at)}; if it is gone there, delete {kept.path(folder)} and make the call again."
        )
        return _answer(at, written, "unconfirmed", [("unconfirmed", warning)], thread)
    by_itself = found.state == "old" and _went_without(kept, found, ours, adapter)
    if found.state == "checked" or by_itself:
        others = [copy for copy in _copies(folder) if copy.call == kept.call and copy.write != kept.write]
        _Saved(kept.call, found.comment, at, [copy.write for copy in others]).store(folder)
        for copy in (kept, *others):
            copy.path(folder).unlink(missing_ok=True)
    return _standing(at, found, thread, folder, None if by_itself else kept)


def _went_without(kept: _Kept, found: records.Found, ours: list[dict[str, Any]], adapter: Store) -> bool:
    """Whether the comment was posted without a record, and stands whole."""
    read = records.parse(kept.body)
    if read is None or read.record is not None:
        return False
    body = next(str(comment["body"]) for comment in ours if comment["id"] == found.comment)
    return body.replace("\r\n", "\n").strip() == adapter.as_read(kept.body).strip()


def _url(comment: Mapping[str, Any]) -> str:
    return records.shown(comment["url"], records.LONG)


def exposed(answer: dict[str, Any], stands: Iterable[records.Comment], on: str, clean: Clean) -> dict[str, Any]:
    """`answer`, with a first warning when a comment in `stands` shows a credential that `clean` takes out by now."""
    urls = [
        _url(comment)
        for comment in stands
        if any(clean(text, on) != text for text in (str(comment["body"]), records.unescaped(str(comment["body"]))))
    ]
    warning = (
        f"A credential that `scrub` names stands in {', '.join(urls)}, posted before this process knew it. Tell the "
        "person now to take it out there and to replace it."
    )
    return warned(answer, first=[("exposed", warning)] if urls else [])


def warned(
    answer: dict[str, Any], *, first: Sequence[tuple[str, str]] = (), last: Sequence[tuple[str, str]] = ()
) -> dict[str, Any]:
    """`answer` with more warnings before and after its own, each with its cause before its text."""
    own = zip(answer.get("causes", []), answer.get("warnings", []), strict=True)
    pairs = [*first, *own, *last]
    told = {"warnings": [text for _, text in pairs], "causes": [cause for cause, _ in pairs]} if pairs else {}
    return {**answer, **told}


def _records(thread: Mapping[str, Any]) -> list[records.Found]:
    return records.index(thread["comments"], thread["issue"])


def _standing(
    at: dict[str, Any], found: records.Found, thread: dict[str, Any], folder: Path, kept: _Kept | None = None
) -> dict[str, Any]:
    """The answer for a save whose comment a read shows as `found`, with its copy where one is still kept."""
    if found.state == "clash":
        warning = f"{found.warning}. Yours is comment {records.shown(found.comment)}. Tell the person before you go on."
        others = [
            f"Another v{found.version} is {records.who(read.comment, read.author)}."
            for read in _records(thread)
            if (read.kind, read.version) == (found.kind, found.version) and read.comment != found.comment
        ]
        return _answer(at, found, "clash", [("clash", warning)], thread, others[:5])
    if found.state == "old" and kept is None and records.KINDS[found.kind].own_block:
        warning = (
            "The entry counts. It stands without its record, as one that is too long with it does, so a later read "
            "cannot tell which entry it was built on."
        )
        return _answer(at, found, "old", [("old", warning)], thread)
    if found.state != "checked":
        again = f"with `base_version: {found.version}`" if found.version else "with a word changed"
        why = found.warning or "it was cut above its data"
        where = f" The text you gave is kept in {kept.path(folder)}." if kept else ""
        # The text of such a kind is never whole without its data.
        by_text = not records.KINDS[found.kind].in_data_only
        then = "The next step works from its text, so read that. If it is not whole, save" if by_text else "Save"
        warning = f"The comment stands, but its data does not count: {why}. {then} it again {again}.{where}"
        return _answer(at, found, "broken", [("broken", warning)], thread)
    unseen = _unseen(found, thread, folder)
    warnings = [("clash", f"{which} {then}") for which, then in unseen]
    warnings += [("edited", f"The comment was {found.warning}.")] if found.warning else []
    missed = records.left_out(thread["comments"], found, cut=bool(thread["comments_truncated"]))
    if passed_over := _take_over(found.kind, missed, records.follows_of(found), thread):
        warnings.append(("passed_over", passed_over))
    return _answer(at, found, "clash" if unseen else "checked", warnings, thread, [which for which, _ in unseen])


def _unseen(found: records.Found, thread: dict[str, Any], folder: Path) -> list[tuple[str, str]]:
    """Each other save of this version that the tracker took from this machine and no read shows, and what to do."""
    if found.version is None:
        return []
    shown = {read.write for read in _records(thread)}
    said = []
    for copy in _copies(folder):
        other = records.parse(copy.body)
        if not copy.posted or copy.write in shown or other is None or other.kind != found.kind:
            continue
        if other.version == found.version:
            which = (
                f"This machine saved another v{found.version} before, comment "
                f"{records.shown(copy.posted['comment_id'])}, and no read shows it yet."
            )
            then = (
                f"None of them is chosen: when {_url(copy.posted)} shows it, agree on one, then save the next version "
                f"on it. If it is gone there, delete {copy.path(folder)}."
            )
            said.append((which, then))
    return said


def _answer(
    at: dict[str, Any],
    found: records.Found,
    state: str,
    warnings: list[tuple[str, str]],
    thread: dict[str, Any],
    others: Sequence[str] = (),
) -> dict[str, Any]:
    """`warnings` has each one's cause before its text."""
    version = {"version": found.version} if found.version else {"name": found.name} if found.name else {}
    newest = records.highest(thread["comments"], found.kind)
    if found.version and newest and newest.version > found.version:
        above = f"v{newest.version} stands above it by now: read that before you go on."
        warnings = [*warnings, ("above", above)]
    if found.comment and records.KINDS[found.kind].single:
        later = records.passed_over(thread["comments"], found.kind, found.comment) or []
        # Another try at this very save can stand above it, with a credential taken out.
        for entry in [one for one in later if not found.write or found.write not in str(one["body"])][-1:]:
            above = (
                f"Comment {records.shown(entry['id'])} by {_author(entry)} stands above it by now: read that before "
                "you go on. To save this once more on top of that, change a word in it."
            )
            warnings = [*warnings, ("above", above)]
    for_code = {"read_id": found.comment} if found.comment else {}
    answer = {**at, "kind": found.kind, **version, "state": state}
    return {**warned(answer, last=warnings), **for_code, **({"others": list(others)} if others else {})}
