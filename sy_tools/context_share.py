"""Puts what a run knows on its ticket for a colleague, when a person says so, and keeps this machine's notes on it.

`share` is typed by a person who may then leave. So it never raises for what can happen while nobody looks: every end
is an answer, `shared` true, false or "unknown", and the text is on disk before the first call to the network. It reads
the run's state and never writes it.

Whether a share was posted is known from a note made before the post, `shared-context.json` in the ticket's scratch
folder: the next share looks for that comment first. `record_save` does the posting, the lock and the reading back.
"""

from __future__ import annotations

import bisect
from collections.abc import Awaitable, Callable, Generator, Iterable, Mapping
import contextlib
from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
import json
from pathlib import Path
import re
from typing import Any
import uuid

from anyio import to_thread
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel

from . import config, record_save, records, session_versions, working_context
from .atomic import atomic_write
from .state_lock import locked
from .tracker import TrackerAdapter

KIND = "context"
FOLDER = "contexts"
NOTES = "shared-context.json"
DRAFT = "plan-draft.md"
MANY_COMMENTS = 40
"""From here on the answer warns: a reader that sees only a ticket's newest comments may soon miss the context."""
TRIES = 3
"""How often one share starts again because another save took its version."""
_PLACEHOLDER = "0" * 40
"""Stands for the draft's id while the text is checked: no tracker gives a longer one."""


# --- What this machine notes -----------------------------------------------------------------------------------------


class Save(BaseModel):
    """One share, noted before it is posted."""

    write: str
    state: str
    """A hash of the state files and the draft it was made from: not of what the agent added, which it words anew."""
    content: str
    """A hash of all that it says."""
    awaited: bool = True
    """Whether nobody has seen yet that it stands."""


class Attached(BaseModel):
    text: str
    """A hash of the copy that was attached."""
    id: str
    filename: str
    by_link: bool = False


class Answered(BaseModel):
    """What the person here has answered a question about."""

    contexts: list[str] = []
    taken_by: list[str] = []


class Notes(BaseModel):
    """What `shared-context.json` holds for one ticket."""

    saves: list[Save] = []
    draft: Attached | None = None
    public: bool = False
    """Whether a person here allowed this ticket to be shared in public."""
    opened: list[str] = []
    answered: Answered = Answered()

    @property
    def writes(self) -> set[str]:
        """The `write` of every context shared from this machine."""
        return {save.write for save in self.saves}


def notes(on: str) -> Notes:
    """The notes on the ticket `on`, the tracker's own reference. A file that cannot be read notes nothing."""
    try:
        folder = config.scratch_path(on)
        return Notes.model_validate_json((folder / NOTES).read_bytes()) if folder else Notes()
    except (config.ConfigError, OSError, ValueError):
        return Notes()


@contextlib.contextmanager
def noting(on: str) -> Generator[Notes]:
    """The notes under their lock, saved when the block ends. Raises `OSError` or `ConfigError`."""
    path = config.scratch_dir(on) / NOTES
    with locked(path):
        held = notes(on)
        yield held
        atomic_write(path, held.model_dump_json(indent=1))


# --- What the readers use too ----------------------------------------------------------------------------------------


def one_line(value: object, limit: int = 300) -> str:
    """Text from outside, safe in a message: one line, shortened, with anything odd escaped."""
    text = " ".join(str(value).split())
    text = f"{text[:limit]}…" if len(text) > limit else text
    return text if text.isprintable() else ascii(text)[1:-1]


def said(exc: Exception) -> str:
    """What an error says, when it was written to be shown, else its type."""
    shown = isinstance(exc, ToolError | config.ConfigError | ValueError)
    return one_line(exc).rstrip(".") if shown else type(exc).__name__


def after_the_last_plan(comments: Iterable[Mapping[str, Any]], moment: datetime | None) -> bool:
    """Whether `moment` is after every plan and bail in the thread. False when a time is not known."""
    for comment in comments:
        first = str(comment["body"]).lstrip().partition("\n")[0]
        if all(records.KINDS[kind].opens(first) is None for kind in ("spec", "bail")):
            continue
        posted = when(comment["created"])
        if moment is None or posted is None or moment <= posted:
            return False
    return moment is not None


def when(stamp: object) -> datetime | None:
    """A tracker's time stamp, or None when it cannot be read."""
    try:
        moment = datetime.fromisoformat(str(stamp))
        return (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).astimezone(UTC)
    except (ValueError, OverflowError):
        return None


# --- Sharing ---------------------------------------------------------------------------------------------------------


class _Ended(Exception):
    """The share ends here: why, and what to do next when that is more than to type it again."""

    def __init__(self, why: str, then: str = "") -> None:
        super().__init__(why)
        self.then = then


@dataclass(frozen=True)
class _Copy:
    """The cleaned text of the plan's draft."""

    text: str
    cleaned: int
    written: datetime

    @property
    def digest(self) -> str:
        return _hash(self.text)


@dataclass(frozen=True)
class _Made:
    """All that a share says, before it has a version."""

    projection: working_context.Projection
    draft: _Copy | None
    state: str
    content: str

    def given(self, standing: records.Standing | None) -> dict[str, Any]:
        """The `record` argument that asks for the next version over what stands."""
        base = standing.version if standing else None
        about = {"fields": self.projection.fields, "sources": self.projection.sources}
        return {"kind": KIND, "base_version": base, **about}


def _hash(*parts: str) -> str:
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


async def share(
    adapter: TrackerAdapter,
    issue: str,
    workflow: str,
    *,
    ruled_out: list[Any],
    findings: list[Any],
    questions: list[Any],
    public: bool,
    check: Callable[[], Awaitable[object]],
    clean: record_save.Clean,
    finish: record_save.Finish,
) -> dict[str, Any]:
    """Share the run that this session drives, and say what came of it. It does not raise.

    `check` raises when the tracker cannot be used; `clean` and `finish` are `record_save.save`'s.
    """
    run = _Share(adapter, issue.strip(), clean, finish)
    try:
        return await run.share(workflow, (ruled_out, findings, questions), public, check)
    except _Ended as exc:
        return run.ended(str(exc), exc.then)
    except Exception as exc:  # nobody may be there to see it, and what was posted has to be told
        return run.ended(f"it stopped on a fault: {said(exc)}")


class _Share:
    def __init__(
        self, adapter: TrackerAdapter, issue: str, clean: record_save.Clean, finish: record_save.Finish
    ) -> None:
        self._adapter, self._issue, self._clean, self._finish = adapter, issue, clean, finish
        self._places = working_context.Places()
        self._kept: Path | None = None
        self._unsure = False
        """Whether a comment of this share, from now or from an earlier try, may stand without being seen."""

    def ended(self, why: str, then: str = "") -> dict[str, Any]:
        """The answer when no comment is known to stand."""
        shared, again = False, "Type it again."
        if self._unsure:
            shared, again = "unknown", "Type it again: it looks for the earlier post first."
        kept = {"kept": str(self._kept)} if self._kept else {}
        return {"shared": shared, "why": why, "next": then or again, **kept}

    async def share(
        self, workflow: str, added: tuple[list[Any], ...], public: bool, check: Callable[[], Awaitable[object]]
    ) -> dict[str, Any]:
        if not self._issue:
            raise _Ended("this run has no ticket", "Type it again once the run has one.")
        made = await to_thread.run_sync(self._made, workflow, added)
        self._unsure = _awaited(notes(self._issue), made)
        try:
            await check()
        except Exception as exc:
            raise _Ended(f"the tracker's preflight failed: {said(exc)}", "Mend that, then type it again.") from None
        for _ in range(TRIES):
            with contextlib.suppress(record_save.Stale):
                return await self._once(made, public)
        raise _Ended("other saves took each version it tried")

    def _made(self, workflow: str, added: tuple[list[Any], ...]) -> _Made:
        """The text of this share, written to disk."""
        ruled_out, findings, questions = added
        try:
            directory = config.scratch_dir(self._issue)
            source = working_context.choose(directory, workflow, config.repo_name())
            places = working_context.places(source)
        except working_context.NoState as exc:
            raise _Ended(str(exc), "Type it again once the run has saved its state.") from None
        except (ValueError, config.ConfigError) as exc:
            raise _Ended(said(exc), "Mend that, then type it again.") from None
        projection = working_context.project(
            source,
            self._issue,
            scrub=self._scrub,
            places=places,
            measured=working_context.measure(source.state) if source.is_ship else None,
            ruled_out=ruled_out,
            findings=findings,
            questions=questions,
        )
        self._places = places
        draft = self._draft(directory / DRAFT)
        copied = draft.digest if draft else ""
        content = json.dumps([projection.fields, projection.sources], sort_keys=True)
        self._keep(directory / FOLDER, projection)
        return _Made(projection, draft, _hash(source.digest, copied), _hash(content, copied))

    def _scrub(self, text: str) -> str:
        return self._clean(text, "")

    def _draft(self, path: Path) -> _Copy | None:
        try:
            written = datetime.fromtimestamp(path.stat().st_mtime, UTC)
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        copy, cleaned = working_context.shareable(text, scrub=self._scrub, places=self._places)
        return _Copy(copy, cleaned, written) if copy.strip() else None

    def _keep(self, folder: Path, projection: working_context.Projection) -> None:
        printed = records.KINDS[KIND].printed(records.ContextBody.model_validate(projection.fields))
        path = folder / f"mine-{datetime.now(UTC):%Y%m%dT%H%M%S%fZ}.md"
        lead = f"What this run knew, kept by `share_context` for {self._issue}. Its answer says whether it was posted."
        try:
            folder.mkdir(exist_ok=True)
            path.write_text(f"{lead}\n\n{projection.human}\n\n{printed}\n", encoding="utf-8")
        except OSError as exc:
            raise _Ended(f"its text could not be written to {folder}: {exc.strerror}") from None
        self._kept = path

    async def _once(self, made: _Made, public: bool) -> dict[str, Any]:
        try:
            thread = await self._adapter.read_comments(self._issue)
        except Exception as exc:
            raise _Ended(f"the ticket cannot be read, so nothing was posted now: {said(exc)}") from None
        on, comments = thread["issue"], thread["comments"]
        if public:
            with contextlib.suppress(OSError, config.ConfigError), noting(on) as held:
                held.public = True
        held = notes(on)
        self._unsure = _awaited(held, made)
        if thread["comments_truncated"]:
            raise _Ended("not all of the ticket's comments could be read, so its newest version is not known")
        standing = records.highest(comments, KIND)
        may = public or held.public
        if (answer := await self._earlier(made, held, thread, standing, may)) is not None:
            return answer
        self._unsure = False
        await self._allowed(may)
        return await self._post(made, thread, standing, uuid.uuid4().hex)

    async def _earlier(
        self, made: _Made, held: Notes, thread: dict[str, Any], standing: records.Standing | None, may: bool
    ) -> dict[str, Any] | None:
        """The answer of an earlier share that says the same, posting it when it never arrived; else None."""
        on, base = thread["issue"], standing.version if standing else 0
        for save in reversed(held.saves):
            if save.content != made.content if not save.awaited else save.state != made.state:
                continue
            was = record_save.earlier(self._adapter, thread, save.write)
            read = records.parse(was.body) if was else None
            record = read.record if read else None
            if was and was.stands:
                self._unsure = True
                saved = await self._save(on, made.given(standing), made.projection.human, save.write)
                return self._shared(made, thread, saved, record, again=True, body=was.body)
            if record is None or record.version != base + 1:
                continue
            await self._allowed(may)
            if not self._still_clean(record):
                # The same save, so that the comment is one with the lost one, in words that are clean by now.
                return await self._post(made, thread, standing, save.write)
            body = _body(record)
            given = {**made.given(standing), "fields": body.model_dump(by_alias=True)}
            saved = await self._save(on, given, records.context_human(body), save.write)
            return self._shared(made, thread, saved, record)
        return None

    def _still_clean(self, record: records.Record) -> bool:
        """Whether nothing in a text from before is a credential or a private place that this machine knows of now."""

        def clean(value: object) -> bool:
            if isinstance(value, Mapping):
                return all(map(clean, value.values()))
            if isinstance(value, list):
                return all(map(clean, value))
            if not isinstance(value, str):
                return True
            return working_context.shareable(value, scrub=self._scrub, places=self._places)[0].strip() == value.strip()

        return clean(record.model_dump(by_alias=True, include={"body", "sources"}))

    async def _allowed(self, may: bool) -> None:
        if may or (public := await self._adapter.is_public(self._issue)) is False:
            return
        why = "its repository is public" if public else "whether its repository is public could not be found out"
        raise _Ended(f"{why}, and nobody allowed that here yet", "Type `/sy:afk share public` to allow it.")

    async def _post(
        self, made: _Made, thread: dict[str, Any], standing: records.Standing | None, write: str
    ) -> dict[str, Any]:
        """Share what this run knows now as the save `write`: a new one, or one from before that nobody saw arrive."""
        on, comments = thread["issue"], thread["comments"]
        copy = made.draft if made.draft and after_the_last_plan(comments, made.draft.written) else None
        name = f"{_slug(on)}-context-v{(standing.version if standing else 0) + 1}-draft.md"
        waiting = {"id": _PLACEHOLDER, "filename": name} if copy else None
        given = made.given(standing)
        given["fields"] = {**given["fields"], "draft": waiting}
        human, replaces = made.projection.human, standing.comments if standing else []
        try:
            ready = record_save.prepare(record_save.Request(given, human, ""), on, self._clean)
            pairs = [(standing.version, str(comment["id"])) for comment in replaces] if standing else []
            record = await record_save.record_for(ready.draft, on, pairs, self._clean, write)
            record, shortened = self._fitting(record, human)
        except records.Faults as exc:
            raise _Ended(f"its text cannot be posted: {said(exc)}") from None
        fields = record.body.model_dump(by_alias=True)
        try:
            with noting(on) as held:
                for save in held.saves:
                    save.awaited = False  # it is found by its text or given up: this share says something else
                held.saves = [save for save in held.saves if save.write != write]
                held.saves.append(Save(write=write, state=made.state, content=made.content))
        except (OSError, config.ConfigError) as exc:
            raise _Ended(f"the note that comes before a post could not be written: {said(exc)}") from None
        warnings, attached = [], None
        if copy:
            try:
                attached = await self._attached(copy, name, on)
            except Exception as exc:  # the context is worth sharing without it
                warnings.append(f"The plan's draft is not attached: {said(exc)}.")
                with contextlib.suppress(OSError, config.ConfigError), noting(on) as held:
                    for save in held.saves:
                        save.content = "" if save.write == write else save.content  # the next share still has it to add
        fields["draft"] = {"id": attached.id, "filename": attached.filename} if attached else None
        record = _with_body(record, fields)
        try:
            saved = await self._save(on, {**given, "fields": fields}, human, write)
        except (_Ended, record_save.Stale):
            if not self._unsure:
                with contextlib.suppress(OSError, config.ConfigError), noting(on) as held:
                    held.saves = [save for save in held.saves if save.write != write]
            raise
        if shortened:
            warnings.append(f"Left out, as the comment was too long: {' and '.join(shortened)}.")
        return self._shared(made, thread, saved, record, warnings=warnings, comments=len(comments) + 1)

    def _fitting(self, record: records.Record, human: str) -> tuple[records.Record, list[str]]:
        """`record` cut down until its comment fits the tracker, and what went. Raises `Faults` for any other fault."""
        limit = self._adapter.body_limit
        whole = record.body.model_dump(by_alias=True)

        def fits(made: records.Record) -> bool:
            finished = self._finish(made, human, "")
            if len(finished.body) > limit:
                return False
            if finished.faults:
                raise records.Faults(finished.faults)
            return True

        if fits(record):
            return record, []
        threads = whole["open_threads"]
        gone = ["the evidence of `done`"] if any(entry["evidence"] for entry in whole["done"]) else []

        def cut(keep: int) -> tuple[records.Record, list[str]]:
            left = len(threads) - keep
            what = [*gone, *([f"the last {left} of {len(threads)} open threads"] if left else [])]
            told = f"Left out here, as the comment was too long: {' and '.join(what)}."
            done = [{**entry, "evidence": None} for entry in whole["done"]]
            return _with_body(record, {**whole, "done": done, "open_threads": [*threads[:keep], told]}), what

        # How many threads can go on the ticket: `fits` turns from true to false once along this range.
        keep = bisect.bisect_left(range(len(threads) + 1), True, key=lambda keep: not fits(cut(keep)[0])) - 1
        if keep < 0:
            raise _Ended(
                f"it is too long for a comment of {limit} characters, also without evidence and open threads",
                "Hand over the kept file yourself.",
            )
        return cut(keep)

    async def _attached(self, copy: _Copy, name: str, on: str) -> Attached:
        """The attachment that holds `copy`: the one noted for the same text, else a new one."""
        was = notes(on).draft
        if was and was.text == copy.digest:
            return was
        assert self._kept
        path = self._kept.parent / name
        path.write_text(copy.text, encoding="utf-8")
        evidence = await self._adapter.attach_artifact(self._issue, path)
        made = Attached(text=copy.digest, id=evidence["id"], filename=name, by_link=bool(evidence.get("by_link")))
        with contextlib.suppress(OSError, config.ConfigError), noting(on) as held:
            held.draft = made
        return made

    async def _save(self, on: str, given: dict[str, Any], human: str, write: str) -> dict[str, Any]:
        request = record_save.Request(given, human, "")
        before, self._unsure = self._unsure, True
        try:
            saved = await record_save.save(
                self._adapter, self._issue, request, clean=self._clean, finish=self._finish, write=write
            )
        except record_save.NotKnown as exc:
            raise _Ended(_told(exc)) from None
        except record_save.NotSaved as exc:
            self._unsure = before
            if isinstance(exc, record_save.Stale):
                raise
            raise _Ended(_told(exc)) from None
        if saved["state"] != "unconfirmed":
            self._seen(on, write)
        return saved

    def _seen(self, on: str, write: str) -> None:
        with contextlib.suppress(OSError, config.ConfigError), noting(on) as held:
            for save in held.saves:
                save.awaited = save.awaited and save.write != write

    def _shared(
        self,
        made: _Made,
        thread: dict[str, Any],
        saved: Mapping[str, Any],
        record: records.Record | None,
        *,
        warnings: Iterable[str] = (),
        comments: int = 0,
        again: bool = False,
        body: str = "",
    ) -> dict[str, Any]:
        """The answer when a comment stands. `body` is its text, for one whose `record` cannot be read."""
        held, cleaned, warned = notes(thread["issue"]), made.projection.cleaned, [*warnings, *_state_warnings(saved)]
        written = {str(comment["id"]): comment for comment in thread["comments"]}
        for replaced in record.replaces if record else []:
            comment = written.get(replaced.comment)
            if comment and replaced.comment not in held.opened and _write(comment) not in held.writes:
                who = f"{one_line(comment['author'], 80)} (comment {one_line(comment['id'], 80)})"
                warned.append(f"It replaces v{replaced.version} by {who}, which was never opened here.")
        if record and (draft := _body(record).draft):
            cleaned += made.draft.cleaned if made.draft else 0
            if held.draft and held.draft.id == draft.id and held.draft.by_link:
                warned.append(f"Anybody with the link can open the attached draft, {draft.filename}.")
        count = comments or len(thread["comments"])
        if count >= MANY_COMMENTS:
            warned.append(f"The ticket has {count} comments, and some readers see only the newest 50: send the link.")
        return {
            "shared": True,
            **({"already_shared": True} if again else {}),
            "version": saved["version"],
            "url": saved["url"],
            "text": _text(record) if record else body,
            "cleaned": cleaned,
            "left_out": made.projection.left_out,
            "needs": f"Shipyard {session_versions.plugin_version(config.plugin_root())} or newer",
            **({"warnings": warned} if warned else {}),
        }


def _awaited(held: Notes, made: _Made) -> bool:
    return any(save.awaited and save.state == made.state for save in held.saves)


def _write(comment: Mapping[str, Any]) -> str | None:
    read = records.parse(str(comment["body"]))
    return read.write if read else None


def _state_warnings(saved: Mapping[str, Any]) -> list[str]:
    if saved["state"] == "unconfirmed":
        return ["The tracker took the comment, but no read shows it yet. It is not sent a second time."]
    if saved["state"] == "broken":
        return ["The comment stands, but its data came back damaged: a colleague has only its text."]
    warnings = list(saved.get("warnings", []))
    if saved["state"] == "clash":
        # A plan has to be settled at once. A context does not: the next person opens each one.
        others = [text.partition(_SETTLE)[0] for text in warnings if _SETTLE in text]
        named = f"It is not the only v{saved['version']}. {' '.join(others)} A colleague is shown each of them."
        return [named, *(text for text in warnings if _SETTLE not in text)]
    return warnings


_SETTLE = " None of them is chosen"
"""Where a clash's own words turn to what somebody has to do about it."""


def _told(exc: record_save.NotSaved) -> str:
    text = str(exc).replace(record_save.AGAIN, "").partition(" The text is kept in ")[0]
    return one_line(text).rstrip(". ")


def _body(record: records.Record) -> records.ContextBody:
    assert isinstance(record.body, records.ContextBody)
    return record.body


def _with_body(record: records.Record, fields: dict[str, Any]) -> records.Record:
    return record.model_copy(update={"body": records.ContextBody.model_validate(fields)})


def _text(record: records.Record) -> str:
    """The comment for a person to read: all of it but the data, which says the same."""
    halves = records.compose(record, records.context_human(_body(record)), "")
    return f"{halves.human}\n\n{records.without_block(halves.agent_detail)}"


def _slug(on: str) -> str:
    """The ticket's reference as a part of a file name."""
    return re.sub(r"[^\w-]+", "-", on.rstrip("/").rpartition("/")[2]).strip("-") or "ticket"
