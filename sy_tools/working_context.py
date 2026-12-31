"""What a run knew, taken from its state files for a colleague: the file that is read and the fields that go.

A state file takes any key, and its free text holds paths and ids of this machine. So `project` passes on named fields
only, and every text goes through three steps in one order: the credential scrub, then `clean`, then, over the finished
comment, the scrub again. Cleaning first could cut a credential so that the scrub no longer knows it.

Nothing here writes a file or calls a tracker, and nothing reads the network. Reading and measuring block: from an
event loop, call `choose`, `places` and `measure` in a thread.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
import contextlib
from dataclasses import dataclass, field
from datetime import UTC, datetime
import functools
import hashlib
import json
from pathlib import Path
import re
import subprocess
import time
from typing import Any

import yaml

from . import accounts, config, records, run_state, ship_events, ticket_session
from .cleaning import Places, Scrub, shareable
from .cleaning import clean as clean  # a caller outside this file cleans a path with it

MEASURE_SECONDS = 20.0
"""How long all of `measure`'s git calls may take together."""


# --- The source -----------------------------------------------------------------------------------------------------


class NoState(ValueError):
    """There is no state file of the run that is asked for."""

    def __init__(self, why: str, passed: Mapping[str, tuple[str, object]] | None = None) -> None:
        super().__init__(why)
        self.passed = passed or {}
        """Each state file that is there and does not count, with `run_state.whose`'s answer and the name in it."""


@dataclass(frozen=True)
class Source:
    """The state one share is made from."""

    path: Path
    """The file that was read: say which."""
    workflow: str | None
    """The workflow that the file belongs to; None when it names none that Shipyard has."""
    at: str
    """When the state was last written, as ISO 8601 in UTC."""
    digest: str
    """A hash of the bytes that were read: the same state gives the same one."""
    state: Mapping[str, Any]
    earlier: Mapping[str, Any] | None = None
    """For a ship run, the state that an earlier workflow left on the ticket."""
    settled: Mapping[tuple[str, str], str] = field(default_factory=dict)
    """Who settled each decision, by its `(decision, why)`."""
    draft: Path | None = None
    """Where the draft of the run state is, if it has one: a draft says nothing of its repository, only that does."""
    beside: Mapping[str, Any] | None = None
    """For another workflow, the ship state beside it: its branch and pull request go on."""
    passed: tuple[str, ...] = ()
    """The state files beside it that are not known to be of this repository, so nothing of them is shared."""

    @property
    def is_ship(self) -> bool:
        return run_state.is_ship(self.path)

    @property
    def ship(self) -> Mapping[str, Any] | None:
        """The state of the ship on this ticket, whichever workflow is shared."""
        return self.state if self.is_ship else self.beside


def choose(directory: Path, workflow: str, here: config.Repository) -> Source:
    """The state in the ticket's scratch `directory` of the run that this session drives.

    `run-state.json` stays behind when a ship starts, so both files are normal: `workflow` says which one counts, and
    without it the newer one does. `run_state.look` says which file that is and whether it counts for `here`.

    Raises `NoState` when that file is not there, and `ValueError` when it cannot be read.
    """
    run, ship = run_state.FILENAME, run_state.SHIP_FILENAME
    driven = workflow.strip().removeprefix("/").removeprefix("sy:")
    names = (
        [ship if driven == "ship" else run]
        if driven
        else sorted((ship, run), key=lambda name: -run_state.written(directory / name))
    )
    raw: dict[Path, bytes] = {}
    at: dict[Path, float] = {}

    def read(path: Path) -> dict[str, Any]:
        raw[path], at[path] = _bytes(path)
        return _parsed(raw[path], path)

    passed: dict[str, tuple[str, object]] = {}
    for name in names:
        found = run_state.look(directory, name, here, read)
        if found is None:
            continue
        if found.owner != "ours":
            passed[name] = found.owner, found.state.get("repo")
            continue
        other = None
        with contextlib.suppress(ValueError):  # it adds to a share, and is no reason against one
            other = run_state.look(directory, run if name == ship else ship, here, read)
        if other and other.owner != "ours":
            passed[ship if name == run else run], other = (other.owner, other.state.get("repo")), None
        driving = found if name == run else other
        settled = run_state.decided_by(directory, driving.beside(run_state.DECIDED_BY).name) if driving else {}
        parts = [raw[found.path], *([raw[other.path]] if other else []), repr(sorted(settled.items())).encode()]
        return Source(
            path=found.path,
            workflow="ship" if name == ship else _known_workflow(found.state.get("workflow")),
            at=_moment(None if name == ship else found.state.get("updated_at"), at[found.path]),
            digest=_digest(parts),
            state=found.state,
            earlier=other.state if other and name == ship else None,
            settled=settled,
            draft=driving.beside(run_state.DRAFT) if driving else None,
            beside=other.state if other and name == run else None,
            passed=tuple(passed),
        )
    wanted = f"a {driven} run" if driven else "a run"
    why = [f"there is no state file of {wanted} on this ticket in this repository"]
    says = {"other": "is of another repository", "doubt": "can be of another repository"}
    why += [f"{name} {says[owner]}" for name, (owner, _) in passed.items()]
    raise NoState("; ".join(why), passed)


def _bytes(path: Path) -> tuple[bytes, float]:
    """What a file holds and when it was written."""
    try:
        return path.read_bytes(), path.stat().st_mtime
    except OSError as exc:
        raise ValueError(f"{path.name} cannot be read: {exc.strerror}") from None


def _parsed(raw: bytes, path: Path) -> dict[str, Any]:
    try:
        text = raw.decode("utf-8")
        if not run_state.is_ship(path):
            return run_state.parsed(text, path)
        loaded = yaml.safe_load(text)
    except (ValueError, RecursionError, yaml.YAMLError) as exc:
        raise ValueError(f"{path.name} cannot be read: {exc}") from None
    if not isinstance(loaded, dict):
        raise ValueError(f"{path.name} cannot be read: it is not a mapping")
    return loaded


def _moment(stamp: object, written: float) -> str:
    try:
        when = datetime.fromisoformat(str(stamp))
        when = when if when.tzinfo else when.replace(tzinfo=UTC)
    except ValueError:
        when = datetime.fromtimestamp(written, UTC)
    return when.astimezone(UTC).isoformat(timespec="seconds")


def _digest(parts: Iterable[bytes]) -> str:
    whole = hashlib.sha256()
    for part in parts:
        whole.update(hashlib.sha256(part).digest())
    return whole.hexdigest()


def _known_workflow(name: object) -> str | None:
    """`name` when a skill of this plugin has it: any other name is the person's own."""
    bare = str(name).strip().removeprefix("/").removeprefix("sy:")
    known = re.fullmatch(r"[a-z][a-z-]*", bare) and (config.plugin_root() / "skills" / bare / "SKILL.md").is_file()
    return bare if known else None


# --- The places to clean out ----------------------------------------------------------------------------------------


def places(source: Source) -> Places:
    """The folders of this machine and repository, and the ids and account names that the config or a state file holds.

    It reads both state files beside `source`, as a text can name what only the other one lists. Raises `ValueError`
    when the config does not resolve: without it, some of them would not be known.
    """
    try:
        root = config.resolved_root()
        main = config.main_checkout()
        scratch = [str(config.get("scratch.dir")), str(source.path.parent)]
        beside = [str(config.get("worktree.root")), str(main.parent), str(Path.home())]
        workers = accounts.workers()
    except (config.ConfigError, accounts.AccountError, AssertionError, OSError, RuntimeError) as exc:
        raise ValueError(f"the places to clean out of the text are not known: {exc}") from None
    found: dict[str, list[str]] = {"worktree": [], "cwd": [], "session_id": [], "ship_session_id": [], "account": []}
    _collect([source.state, source.earlier, source.beside], found)
    for name in (run_state.FILENAME, run_state.SHIP_FILENAME):
        with contextlib.suppress(ValueError):  # a ticket may have none
            other = source.path.parent / name
            _collect(_parsed(_bytes(other)[0], other), found)
    with contextlib.suppress(OSError, ValueError, RecursionError):
        _collect(json.loads((source.path.parent / ticket_session.FILENAME).read_text(encoding="utf-8")), found)
    return Places(
        repo=_folders([str(root), str(main), *found["worktree"]]),
        scratch=_folders(scratch),
        private=_folders([*beside, *found["cwd"], *(str(worker.config_dir) for worker in workers)]),
        ids=tuple(dict.fromkeys(name for name in found["session_id"] + found["ship_session_id"] if len(name) >= 6)),
        accounts=tuple(dict.fromkeys([worker.name for worker in workers] + found["account"])),
    )


def _collect(value: object, found: dict[str, list[str]]) -> None:
    """Every non-empty string that stands under one of `found`'s keys, at any depth."""
    if isinstance(value, Mapping):
        for key, inner in value.items():
            if key in found and isinstance(inner, str) and inner.strip():
                found[key].append(inner.strip())
            _collect(inner, found)
    elif isinstance(value, list):
        for inner in value:
            _collect(inner, found)


def _folders(paths: Iterable[str]) -> tuple[str, ...]:
    """Each absolute path as given and as resolved, without `/` itself."""
    kept: dict[str, None] = {}
    for text in paths:
        try:
            path = Path(text).expanduser()
            spelled = (path, path.resolve()) if path.is_absolute() else ()
        except (OSError, RuntimeError, ValueError):  # a state file may hold a text that is no path at all
            continue
        kept |= {str(way): None for way in spelled if len(way.parts) > 1}
    return tuple(kept)


# --- The shared fields ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Projection:
    """The `context` record's fields, made from one state."""

    fields: dict[str, Any]
    """What `records.draft` takes as `fields` for the kind `context`. Cut it down and it stays valid when a list
    loses entries or a `done` entry's `evidence` becomes None."""
    sources: list[dict[str, str]]
    """The record's `sources`."""
    cleaned: int
    """How many places `clean` changed."""
    left_out: list[str]
    """The name of each field that held something and was not passed on, for the person who shares. A ship run's
    `earlier` state has its names behind `earlier.`."""

    @property
    def human(self) -> str:
        """The `human` to save the record with."""
        return records.context_human(records.ContextBody.model_validate(self.fields))


_RUN_FIELDS = frozenset(
    {
        "workflow",
        "ticket",
        "resume_command",
        "updated_at",
        "goal",
        "decisions",
        "done",
        "open_threads",
        "next",
        "pending_question",
        "tracker_record",
    }
)
_SHIP_FIELDS = frozenset(
    {
        "task",
        "branch",
        "pr",
        "plan_version",
        "plan_comment_id",
        "phase_active",
        "accepted_deviations",
        "pending_question",
        "pregate_checkpoint_request_text",
        "bail",
        "bail_resolved_by",
    }
)
"""The fields of each state that `project` passes on or makes something from; it names any other one as left out."""


def project(
    source: Source,
    ticket: str,
    *,
    scrub: Scrub,
    places: Places,
    measured: Mapping[str, Any] | None = None,
    ruled_out: Iterable[Any] = (),
    findings: Iterable[Any] = (),
    questions: Iterable[Any] = (),
    draft: Mapping[str, str] | None = None,
) -> Projection:
    """The fields of a `context` record for `ticket`, from `source` and what the agent adds.

    Only the fields named here pass; any other is left out and named in `left_out`. Every text is scrubbed, then
    cleaned. `measured` is `measure`'s answer for `source.ship`. The agent gives `ruled_out` as `{option, why}`,
    `findings` as `{text, link}` and `questions` as `{question, options, context, owner}`, each with only its first
    key required. `draft` is the attached copy's `{id, filename}`.

    From a ship run's `earlier` state only `goal` and `decisions` are taken: its next step and its saved question
    belong to a run that has ended.
    """
    make = _Make(scrub, places)
    make.left |= set(source.passed)
    state, ship = source.state, source.is_ship
    make.skipped(state, _SHIP_FIELDS if ship else _RUN_FIELDS)
    built, unfinished = _built(make, source.ship)
    told = ("accepted_deviations", "pending_question", "pregate_checkpoint_request_text")
    make.left |= {f"ship.{name}" for name in told if (source.beside or {}).get(name)}
    goal_from = (source.earlier or {}) if ship else state
    decided = _decisions(make, goal_from.get("decisions"), _origin(source), source.settled)
    threads: list[Any] = [] if ship else state.get("open_threads") or []
    if ship:
        make.skipped(goal_from, ("workflow", "ticket", "resume_command", "updated_at", "goal", "decisions"), "earlier.")
        decided += _deviations(make, state.get("accepted_deviations"))
        if asked := make.text(state.get("pregate_checkpoint_request_text")):
            threads = [f"Changes asked for at the pre-gate checkpoint: {asked}"]
    fields = {
        "workflow": source.workflow,
        "state_at": source.at,
        "resume": f"/sy:{source.workflow} {ticket}" if source.workflow else None,
        "goal": make.text(goal_from.get("goal")),
        "next": _ship_next(state, unfinished) if ship else make.text(state.get("next")),
        "decisions": decided,
        "done": built if ship else make.rows(state.get("done"), "done", "item", "evidence"),
        "open_threads": [text for text in (make.text(thread, "open_threads") for thread in threads) if text],
        "questions": _questions(make, state.get("pending_question"), "pending_question", owner=False)
        + _questions(make, list(questions), "questions", owner=True),
        "ruled_out": make.rows(list(ruled_out), "ruled_out", "option", "why"),
        "findings": make.rows(list(findings), "findings", "text", "link", flat=True),
        "ship": _ship(make, source.ship, measured or {}, unfinished, places) if source.ship else None,
        "draft": {"id": draft["id"], "filename": draft["filename"]} if draft else None,
    }
    return Projection(fields, _sources(make, state.get("tracker_record")), make.changed, sorted(make.left))


def _sources(make: _Make, given: object) -> list[dict[str, str]]:
    """The `tracker_record` of a run state, when it is a web address: a record takes nothing else as its source."""
    record = make.line(given)
    if record is None:
        return []
    try:
        return [records.GivenSource(what="tracker record", ref=record).model_dump()]
    except ValueError:
        make.left.add("tracker_record")
        return []


class _Make:
    """Makes shareable values, and keeps count of what it changed and left out."""

    def __init__(self, scrub: Scrub, places: Places) -> None:
        self._scrub, self._places = scrub, places
        self.changed = 0
        self.left: set[str] = set()

    def skipped(self, given: Mapping[Any, Any], known: Iterable[str], at: str = "") -> None:
        """Note each key of `given` that is not in `known` and holds something."""
        taken = set(known)
        self.left |= {f"{at}{key}" for key, value in given.items() if key not in taken and value}

    def text(self, value: object, name: str = "", places: Places | None = None) -> str | None:
        """`value` as text, or None when it is empty or is no text; the second is left out under `name`.

        `places` takes the place of the run's own.
        """
        if value is None:
            return None
        if isinstance(value, bool | dict | list):
            self.left |= {name} if name else set()
            return None
        made, changed = shareable(str(value), scrub=self._scrub, places=places or self._places)
        self.changed += changed
        return made.strip() or None

    def line(self, value: object, name: str = "", places: Places | None = None) -> str | None:
        """As `text`, on one line."""
        text = self.text(value, name, places)
        return " ".join(text.split()) if text else None

    def rows(
        self, given: object, name: str, first: str, second: str, *, flat: bool = False
    ) -> list[dict[str, str | None]]:
        """A list of `{first, second}`: an entry with text in neither is dropped, and one that is a text is a `first`.

        `flat` puts `second` on one line.
        """
        made = []
        for entry in _entries(given):
            entry = entry if isinstance(entry, Mapping) else {first: entry}
            self.skipped(entry, (first, second), f"{name}.")
            lead = self.text(entry.get(first), f"{name}.{first}")
            more = (self.line if flat else self.text)(entry.get(second), f"{name}.{second}")
            if lead or more:
                made.append({first: lead or records.NOT_RECORDED, second: more})
        return made


def _entries(given: object) -> list[Any]:
    if given is None:
        return []
    return given if isinstance(given, list) else [given]


def _origin(source: Source) -> str:
    """The workflow whose decisions the run state holds; a ship run was planned by `spec` where its file names none."""
    if not source.is_ship:
        return source.workflow or records.NOT_RECORDED
    return _known_workflow((source.earlier or {}).get("workflow")) or "spec"


def _decisions(
    make: _Make, given: object, origin: str, settled: Mapping[tuple[str, str], str]
) -> list[dict[str, str | None]]:
    made = []
    for entry in _entries(given):
        for row in make.rows([entry], "decisions", "decision", "why"):
            by = settled.get((entry["decision"], entry["why"]))
            made.append({**row, "by": by, "from": origin})
    return made


def _deviations(make: _Make, given: object) -> list[dict[str, str | None]]:
    """What the run decided against its plan. `source: owner_ruling` marks a person's; another source is not one's."""
    made = []
    for entry in _entries(given):
        row: dict[str, Any] = {"decision": entry}
        by = None
        if isinstance(entry, Mapping):
            make.skipped(entry, ("source", "finding", "choice"), "accepted_deviations.")
            row = {"decision": entry.get("choice"), "why": entry.get("finding")}
            source = entry.get("source")
            by = "person" if source == "owner_ruling" else "agent" if source else None
        made += [
            {**kept, "by": by, "from": "ship"} for kept in make.rows([row], "accepted_deviations", "decision", "why")
        ]
    return made


def _questions(make: _Make, given: object, name: str, *, owner: bool) -> list[dict[str, Any]]:
    made = []
    keys = ("question", "options", "context", *(("owner",) if owner else ()))
    for entry in _entries(given):
        entry = entry if isinstance(entry, Mapping) else {"question": entry}
        make.skipped(entry, keys, f"{name}.")
        options = make.rows(entry.get("options"), f"{name}.options", "label", "description")
        question, context = make.text(entry.get("question"), name), make.text(entry.get("context"), f"{name}.context")
        if question or context or options:
            whose = make.line(entry.get("owner"), f"{name}.owner") if owner else None
            made.append(
                {
                    "question": question or records.NOT_RECORDED,
                    "options": options,
                    "context": context,
                    "owner": whose,
                }
            )
    return made


def _built(make: _Make, state: Mapping[str, Any] | None) -> tuple[list[dict[str, str | None]], list[str] | None]:
    """The slices that a ship state calls integrated, as `done` entries, and the names of all others.

    The others are None when the state lists no slice, which does not say that there is none.
    """
    checkpoint = (state or {}).get("phase_checkpoint")
    listed = _entries_below(checkpoint, top=True)
    done: list[dict[str, str | None]] = []
    rest = []
    for name, entry in listed:
        shown = make.line(name) or records.NOT_RECORDED
        if _integrated(entry):
            done.append({"item": f"slice {shown}", "evidence": make.line(entry.get("sha"))})
        else:
            rest.append(shown)
    return done, rest if listed else None


def _ship_next(state: Mapping[str, Any], unfinished: list[str] | None) -> str | None:
    """What the state itself says is ahead, as a fact: a ship keeps no `next` of its own."""
    phase = state.get("phase_active")
    says = [f"slices not finished: {', '.join(unfinished)}"] if unfinished else []
    says += [f"{phase} was running"] if phase in ship_events.PHASES else []
    return "; ".join(says) or None


def _ship(
    make: _Make, state: Mapping[str, Any], measured: Mapping[str, Any], unfinished: list[str] | None, places: Places
) -> dict[str, Any]:
    bail, phase, version = state.get("bail"), state.get("phase_active"), state.get("plan_version")
    open_bail = None
    if bail and state.get("bail_resolved_by") is None:
        open_bail = make.line(bail.get("id") if isinstance(bail, Mapping) else None) or records.NOT_RECORDED
    branch = make.line(state.get("branch"), "branch", places.for_branch)
    # A branch name that cleaning changed names nothing on origin.
    if branch is not None and (branch != state.get("branch") or re.search(r"[\s`]", branch)):
        branch = None
        make.left.add("branch")
    # A number, `PR #4` or the PR's own address.
    number = re.search(r"(?:^|[/#])([1-9]\d{0,8})/?$", str(state.get("pr") or ""))
    slices = measured.get("unmerged_slices")
    return {
        "plan_version": version if type(version) is int and version > 0 else None,
        "plan_comment": make.line(state.get("plan_comment_id"), "plan_comment_id"),
        "branch": branch,
        "pushed_head": measured.get("pushed_head"),
        "pr": int(number[1]) if number else None,
        "running": phase if phase in ship_events.PHASES else None,
        "unpushed_commits": measured.get("unpushed_commits"),
        "uncommitted": measured.get("uncommitted"),
        "unmerged_slices": None if slices is None else [make.line(name) or records.NOT_RECORDED for name in slices],
        "unfinished_slices": unfinished,
        "bail": open_bail,
    }


# --- Measuring a ship run -------------------------------------------------------------------------------------------


class _Unknown(Exception):
    """One measurement has no answer."""


def measure(ship_state: Mapping[str, Any]) -> dict[str, Any]:
    """What of a ship run is on this machine only: `{pushed_head, unpushed_commits, uncommitted, unmerged_slices}`.

    Local git alone answers, so `pushed_head` is where this machine last saw the branch on origin. It takes no lock, so
    a commit that a running worker makes does not fail, and it stops after `MEASURE_SECONDS`. Whatever cannot be
    measured is None, each by itself; it never raises.
    """
    git = _Git()
    worktree = ship_state.get("worktree")
    branch, base = ship_state.get("branch"), ship_state.get("ship_base_sha")
    pushed = None
    try:
        pushed = git.commit(worktree, f"refs/remotes/origin/{branch}")
        unpushed = git.count(worktree, pushed)
    except _Unknown:
        unpushed = None
        # Never pushed, as far as this machine knows: then every commit of the run is unpushed.
        if pushed is None and isinstance(base, str) and re.fullmatch(r"[0-9a-f]{40}", base):
            unpushed = git.known(lambda: git.count(worktree, base))
    slices = git.known(lambda: _slices(ship_state.get("phase_checkpoint")))
    return {
        "pushed_head": pushed,
        "unpushed_commits": unpushed,
        "uncommitted": _uncommitted(git, worktree, slices),
        "unmerged_slices": git.known(lambda: _unmerged(git, worktree, slices)),
    }


class _Git:
    """Local git under one time limit."""

    def __init__(self) -> None:
        self._until = time.monotonic() + MEASURE_SECONDS

    def run(self, worktree: object, *arguments: str, fine: tuple[int, ...] = (0,)) -> subprocess.CompletedProcess[str]:
        where, left = _directory(worktree), self._until - time.monotonic()
        if where is None or left <= 0:
            raise _Unknown
        try:
            # Without the option, a status can take the index lock and fail a commit that runs in the same checkout.
            done = subprocess.run(
                ["git", "--no-optional-locks", *arguments],
                cwd=where,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=left,
                stdin=subprocess.DEVNULL,
            )
        except (OSError, ValueError, subprocess.SubprocessError):
            raise _Unknown from None
        if done.returncode not in fine:
            raise _Unknown
        return done

    def commit(self, worktree: object, name: str) -> str:
        sha = self.run(worktree, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{name}^{{commit}}").stdout
        if not re.fullmatch(r"[0-9a-f]{40}", sha.strip()):
            raise _Unknown
        return sha.strip()

    def count(self, worktree: object, since: str) -> int:
        return int(self.run(worktree, "rev-list", "--count", f"{since}..HEAD").stdout)

    def changed(self, worktree: object) -> bool:
        return bool(self.run(worktree, "status", "--porcelain").stdout.strip())

    def holds(self, worktree: object, commit: str) -> bool:
        return self.run(worktree, "merge-base", "--is-ancestor", commit, "HEAD", fine=(0, 1)).returncode == 0

    @staticmethod
    def known[T](ask: Callable[[], T]) -> T | None:
        try:
            return ask()
        except _Unknown:
            return None


def _directory(value: object) -> Path | None:
    try:
        path = Path(value) if isinstance(value, str) and value else None
        return path if path and path.is_absolute() and path.is_dir() else None
    except (OSError, ValueError):
        return None


_Slices = list[tuple[str, Mapping[str, Any]]]


def _slices(checkpoint: object) -> _Slices:
    """Each unfinished slice that a `phase_checkpoint` lists, with its name.

    The checkpoint's shape is not fixed. One that lists no slice, such as a line of prose, does not say that there is
    none.
    """
    if checkpoint in (None, "", [], {}):
        return []
    found = _entries_below(checkpoint, top=True)
    if not found and not (isinstance(checkpoint, Mapping) and checkpoint.get("slices") in ([], {})):
        raise _Unknown
    return [(name, entry) for name, entry in found if not _integrated(entry)]


def _integrated(entry: Mapping[str, Any]) -> bool:
    return str(entry.get("status")).strip().casefold() == "integrated"


def _entries_below(value: object, name: str = "", *, top: bool = False) -> _Slices:
    if isinstance(value, list):
        return [found for inner in value for found in _entries_below(inner)]
    if not isinstance(value, Mapping) or "root_cause_key" in value:  # a finding, which can have a status too
        return []
    inside = [found for key, inner in value.items() for found in _entries_below(inner, str(key))]
    # The checkpoint as a whole may have a status of its own.
    if inside or not ("worktree" in value or ("status" in value and not top)):
        return inside
    named = next((value[key] for key in ("id", "slice", "name") if value.get(key)), name or value.get("branch"))
    return [(str(named or "a slice"), value)]


def _uncommitted(git: _Git, worktree: object, slices: _Slices | None) -> str | None:
    """Whether the build worktree, or an unfinished slice's that the state names, has a change that no commit holds."""
    trees = [worktree, *(entry["worktree"] for _, entry in slices or [] if entry.get("worktree"))]
    seen = [git.known(functools.partial(git.changed, tree)) for tree in trees]
    return "yes" if True in seen else None if None in seen else "no"


def _unmerged(git: _Git, worktree: object, slices: _Slices | None) -> list[str]:
    """The slices with a commit that the build worktree's HEAD does not hold."""
    if slices is None:
        raise _Unknown
    names = []
    for name, entry in slices:
        tree, branch, sha = entry.get("worktree"), entry.get("branch"), entry.get("sha")
        ways = [
            *([functools.partial(git.commit, tree, "HEAD")] if tree else []),
            *([functools.partial(git.commit, worktree, f"refs/heads/{branch}")] if branch else []),
            *([functools.partial(git.commit, worktree, str(sha))] if sha else []),
        ]
        if not ways:
            names += [name] if entry.get("status") == "committed" else []  # else it has not started
            continue
        # A slice's worktree goes first after a merge, so its branch or its commit may still answer.
        head = next((commit for way in ways if (commit := git.known(way))), None)
        if head is None:
            raise _Unknown
        names += [] if git.holds(worktree, head) else [name]
    return names
