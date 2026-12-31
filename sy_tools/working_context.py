"""What a run knew, taken from its state files for a colleague: the file that is read, the fields that go, the cleaning.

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
from .ship_metrics import SCHEMA_ID as METRICS_ID

MEASURE_SECONDS = 20.0
"""How long all of `measure`'s git calls may take together."""

Scrub = Callable[[str], str]
"""A text without the credentials this process holds."""


# --- The source -----------------------------------------------------------------------------------------------------


class NoState(ValueError):
    """There is no state file of the run that is asked for."""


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

    @property
    def is_ship(self) -> bool:
        return self.path.name == run_state.SHIP_FILENAME


def choose(directory: Path, workflow: str, repo: str) -> Source:
    """The state in the ticket's scratch `directory` of the run that this session drives.

    `run-state.json` stays behind when a ship starts, so both files are normal: `workflow` says which one counts, and
    without it the newer one does. A file of another repository than `repo`, the `config.repo_name()` of this one, does
    not count, as two repositories can have a ticket of one name.

    Raises `NoState` when that file is not there, and `ValueError` when it cannot be read.
    """
    run, ship = directory / run_state.FILENAME, directory / run_state.SHIP_FILENAME
    driven = workflow.strip().removeprefix("/").removeprefix("sy:")
    if driven:
        files = [ship if driven == "ship" else run]
    else:
        files = sorted((path for path in (ship, run) if path.is_file()), key=_written, reverse=True)
    for path in files:
        if not path.is_file():
            continue
        text = _bytes(path)
        state = _parsed(text, path)
        if _foreign(path, state, repo):
            continue
        read = [text]
        earlier = None
        if path == ship and run.is_file():
            try:
                left = _bytes(run)
                earlier = _parsed(left, run)
            except ValueError:  # it adds to a ship share, and is no reason against one
                earlier = None
            else:
                earlier = None if _foreign(run, earlier, repo) else earlier
                read += [left] if earlier else []
        settled = run_state.decided_by(directory)
        read.append(repr(sorted(settled.items())).encode())
        named = "ship" if path == ship else _known_workflow(state.get("workflow"))
        stamp = None if path == ship else state.get("updated_at")
        return Source(path, named, _moment(stamp, path), _digest(read), state, earlier, settled)
    wanted = f"a {driven} run" if driven else "a run"
    raise NoState(f"there is no state file of {wanted} on this ticket in this repository")


def _bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise ValueError(f"{path.name} cannot be read: {exc.strerror}") from None


def _parsed(raw: bytes, path: Path) -> dict[str, Any]:
    try:
        text = raw.decode("utf-8")
        if path.name != run_state.SHIP_FILENAME:
            return run_state.parsed(text, path)
        loaded = yaml.safe_load(text)
    except (ValueError, RecursionError, yaml.YAMLError) as exc:
        raise ValueError(f"{path.name} cannot be read: {exc}") from None
    if not isinstance(loaded, dict):
        raise ValueError(f"{path.name} cannot be read: it is not a mapping")
    return loaded


def _written(path: Path) -> int:
    return path.stat().st_mtime_ns


def _foreign(path: Path, state: Mapping[str, Any], repo: str) -> bool:
    if path.name == run_state.FILENAME:
        return state.get("repo") != repo
    worktree = _directory(state.get("worktree"))
    # A ship whose worktree is gone names no repository; its state still says what it knew.
    return worktree is not None and config.repo_name(worktree) != repo


def _moment(stamp: object, path: Path) -> str:
    try:
        when = datetime.fromisoformat(str(stamp))
        when = when if when.tzinfo else when.replace(tzinfo=UTC)
    except ValueError:
        when = datetime.fromtimestamp(path.stat().st_mtime, UTC)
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


# --- Cleaning -------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Places:
    """The names that belong to this machine, for `clean`."""

    repo: tuple[str, ...] = ()
    """Checkouts of the repository: a path below one becomes relative."""
    scratch: tuple[str, ...] = ()
    """Folders for working files: of a path below one, the file's name stays."""
    private: tuple[str, ...] = ()
    """Any other folder a path must not show."""
    ids: tuple[str, ...] = ()
    """Session ids."""
    accounts: tuple[str, ...] = ()
    """Worker account names."""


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
    _collect([source.state, source.earlier], found)
    for name in (run_state.FILENAME, run_state.SHIP_FILENAME):
        with contextlib.suppress(ValueError):  # a ticket may have none
            other = source.path.parent / name
            _collect(_parsed(_bytes(other), other), found)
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


_PATH = "(local path)"
_EMAIL = "(e-mail address)"
_SESSION = "(session id)"
_ID = "(id)"
_ACCOUNT = "(account)"
_FAR = "(only on the first machine)"

_S = r"(?:\\?/)+"
"""A path's separator, also doubled or as JSON may escape it."""
_AT = r"(?:(?<![A-Za-z0-9./~\\])|(?<=(?<![\w-])-[A-Za-z])|(?<=\\[nrt]))"
"""Where a path may start: not inside another path or word, though after an option like `-I` or a written `\\n`."""
_IN_PATH = r"[^\s'\"`<>|),;\]\u201c\u201d\u2018\u2019\u00ab\u00bb]"
_REST = rf"(?:\\ |{_IN_PATH})*"
"""The rest of a path: up to a space that is not escaped, a quote or a closing mark."""
_SPACED = r"(?:[^\s/\\'\"`]+(?: [A-Z][\w.-]*){1,3}(?=[/\\]))?"
"""A folder named after a person, `Ana Smith`: capital words up to the next separator."""
_PRIVATE = "|".join(
    (
        rf"{_AT}(?:{_S}(?:var|usr|export|System{_S}Volumes{_S}Data)|{_S}[A-Za-z](?={_S}Users))?"
        rf"{_S}(?:home|Users){_S}(?=[^\s'\"`<>|),;]){_SPACED}",
        rf"{_AT}\.\.(?:{_S}\.\.){{2,}}{_S}(?:home|Users){_S}",
        rf"{_AT}{_S}(?:root|tmp)(?![\w-]|\.\w)",
        rf"{_AT}{_S}(?:mnt|Volumes){_S}{_SPACED}",
        rf"{_AT}{_S}(?:private|var{_S}folders){_S}",
        rf"(?<![\w~/.\\])~(?:[A-Za-z_][\w.-]*)?{_S}",
        rf"\$(?:HOME|\{{HOME\}}){_S}",
        rf"(?<![A-Za-z0-9])[A-Za-z]:[\\/]+(?:Users[\\/]+)?{_SPACED}",
        rf"(?<![\\\w.$-])(?:\\+[\w.$-]+){{0,20}}\\+(?:home|Users)\\+{_SPACED}",
    )
)
"""How a path opens that says something of its machine, whoever it belongs to."""
_FILE_LINK = r"\b[Ff][Ii][Ll][Ee]://"
_URL = re.compile(rf"(https?://(?:(?![),;:\]}}(]+(?:{_FILE_LINK}|{_PRIVATE}|/(?!/)))[^\s<>\"'`|])+)", re.IGNORECASE)
"""A web address, which stays whole. It ends where a mark is followed by what may be a path of this machine."""


def _whole(opening: str) -> re.Pattern[str]:
    """A path that opens like `opening`, up to its end, which in quotes is the closing quote."""
    return re.compile(rf"(?<=\")(?:{opening})[^\"\n]*(?=\")|(?<=')(?:{opening})[^'\n]*(?=')|(?:{opening}){_REST}")


_LINK = _whole(rf"{_FILE_LINK}|\b[A-Za-z][A-Za-z0-9+.-]{{0,20}}://(?=[^\s'\"`]{{0,500}}?/(?:home|Users|root)/)")
_LOCAL = _whole(_PRIVATE)
_MAIL = re.compile(r"(?<![\w.+%-])(?!git@)[\w.+%-]+(?:'[\w.+%-]+){0,3}@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}")
_UUID = re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}(?![0-9A-Fa-f])")
_SENTENCE_END = re.compile(r"[.:!?]+$")

_ORDINARY = (
    "account agent alternate another archive backup batch builder client cloud company default desktop docker extra "
    "first fourth general group heavy house laptop large local mobile office other personal plain primary private "
    "product public queue remote research review reviewer runner sandbox second secondary server shared shipyard small "
    "spare staff standard studio third tools worker workers"
)
_PLAIN_WORDS = frozenset(_ORDINARY.split())
"""Account names that ordinary text uses too. No list is complete: a name outside it is cut wherever it stands."""


def clean(text: str, places: Places) -> tuple[str, int]:
    """`text` without what belongs to one machine or person, and how many places changed. It never refuses.

    A path in a checkout becomes relative, one in a scratch folder keeps its file's name, and any other path of a
    known kind, an e-mail address, a session id, a UUID and an account name become a marker. Web addresses, `/sy:…`
    commands and other paths such as `/api/v2` stay. Scrub credentials before this, never after it alone.
    """
    changed = 0

    def swap(pattern: re.Pattern[str], make: str | Callable[[re.Match[str]], str], part: str) -> str:
        nonlocal changed
        part, times = pattern.subn(make if callable(make) else lambda match: make, part)
        changed += times
        return part

    known, names = _known_places(places), _account_names(places.accounts)
    ids = _literal(places.ids)
    parts = _URL.split(text)
    for at in range(0, len(parts), 2):  # every other part is a web address
        part = parts[at]
        if known:
            part = swap(known[0], functools.partial(_placed, known[1]), part)
        for pattern in (_LINK, _LOCAL):
            part = swap(pattern, _hidden, part)
        part = swap(ids, _SESSION, part) if ids else part
        part = swap(_UUID, _ID, part)
        part = swap(_MAIL, _EMAIL, part)
        parts[at] = swap(names, _ACCOUNT, part) if names else part
    return "".join(parts), changed


def _hidden(match: re.Match[str]) -> str:
    end = _SENTENCE_END.search(match[0])
    return _PATH + (end[0] if end else "")


def _placed(kinds: list[str], match: re.Match[str]) -> str:
    """What stands for a path below a known folder, by the kind of that folder."""
    at = next(at for at in range(len(kinds)) if match[f"root{at}"] is not None)
    if kinds[at] == "private":
        return _hidden(match)
    if kinds[at] == "repo":
        below = match[0].endswith("/") and re.match(_IN_PATH, match.string[match.end() :])
        return "" if below else "(the repository)"
    rest = match[f"rest{at}"] or ""
    end = _SENTENCE_END.search(rest)
    name = rest.removesuffix(end[0] if end else "").rstrip("\\/").rpartition("/")[2]
    line = match.string[: match.start()].rpartition("\n")[2]
    tick = "" if line.count("`") % 2 else "`"  # inside a code span already
    return f"{tick}{name or 'scratch folder'}{tick} {_FAR}{end[0] if end else ''}"


@functools.lru_cache(maxsize=8)
def _known_places(places: Places) -> tuple[re.Pattern[str], list[str]] | None:
    """One pattern for every known folder, in each way it is written, and the kind of each in the pattern's order."""
    kinds: dict[str, str] = {}
    home = str(Path.home())
    for kind in ("private", "scratch", "repo"):  # a folder of two kinds is the last one
        for folder in getattr(places, kind):
            kinds[folder] = kind
            if home != "/" and folder.startswith(f"{home}/"):
                for short in ("~", "$HOME", "${HOME}"):
                    kinds[f"{short}{folder.removeprefix(home)}"] = kind
    if not kinds:
        return None
    options = []
    # The longest first: a worktree inside the scratch folder is a checkout.
    ordered = sorted(kinds, key=len, reverse=True)
    for at, folder in enumerate(ordered):
        name = _S.join(re.escape(step) for step in folder.split("/"))
        # A name that only starts like the folder's is another folder, and so is a path that climbs out of it.
        root = rf"(?P<root{at}>{name})(?![\w-]|\.\w|{_S}\.\.)"
        # Below a checkout the rest stays in the text, where a second path may follow in it.
        options.append(rf"{root}(?:{_S})?" if kinds[folder] == "repo" else rf"{root}(?P<rest{at}>{_S}{_REST})?")
    link = r"\b[a-z][a-z0-9+.-]{0,20}://[^\s'\"`]{0,500}?"
    pattern = re.compile(rf"(?:{link}|{_AT})(?:{'|'.join(options)})", re.IGNORECASE)
    return pattern, [kinds[folder] for folder in ordered]


@functools.lru_cache(maxsize=8)
def _account_names(names: tuple[str, ...]) -> re.Pattern[str] | None:
    """Every account name as a whole word; a short or ordinary one only where the text says that it is an account."""
    options = []
    for name in sorted(filter(None, map(str.strip, names)), key=len, reverse=True):
        word = rf"(?<![\w-]){re.escape(name)}(?![\w-])"
        letters = sum(char.isalpha() for char in name)
        if letters < 5 or name.casefold() in _PLAIN_WORDS:
            options += [
                rf"(?<=\baccount ){word}",
                rf"(?<=\baccount: ){word}",
                rf"(?<=\baccount[=:]){word}",
                rf"(?<=\baccount [\"'`]){word}",
                rf"{word}(?=[\"'`]? accounts?\b)",
            ]
        else:
            options.append(word)
    return re.compile("|".join(options), re.IGNORECASE) if options else None


@functools.lru_cache(maxsize=8)
def _literal(values: tuple[str, ...]) -> re.Pattern[str] | None:
    return re.compile("|".join(map(re.escape, sorted(values, key=len, reverse=True)))) if values else None


_COLOURS = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_BREAKS = re.compile("\r\n?|[\x0b\x0c\x85\u2028\u2029]")
_CONTROLS = re.compile("[\x00-\x08\x0e-\x1f\x7f-\x9f\ud800-\udfff]")


def shareable(text: str, *, scrub: Scrub, places: Places) -> tuple[str, int]:
    """`text` as it may leave the machine, such as the copy of a plan's draft, and how many places `clean` changed.

    It scrubs, then cleans, then scrubs once more. Lines and layout stay.
    """
    plain = _CONTROLS.sub("\ufffd", _BREAKS.sub("\n", _COLOURS.sub("", scrub(text))))
    cleaned, changed = clean(plain, places)
    # `post-comment` takes the literal id for a machine log and refuses the comment.
    return scrub(cleaned).replace(METRICS_ID, "the ship metrics log"), changed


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
    cleaned. `measured` is `measure`'s answer for a ship run. The agent gives `ruled_out` as `{option, why}`,
    `findings` as `{text, link}` and `questions` as `{question, options, context, owner}`, each with only its first
    key required. `draft` is the attached copy's `{id, filename}`.

    From a ship run's `earlier` state only `goal` and `decisions` are taken: its next step and its saved question
    belong to a run that has ended.
    """
    make = _Make(scrub, places)
    state, ship = source.state, source.is_ship
    make.skipped(state, _SHIP_FIELDS if ship else _RUN_FIELDS)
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
        "next": None if ship else make.text(state.get("next")),
        "decisions": decided,
        "done": [] if ship else make.rows(state.get("done"), "done", "item", "evidence"),
        "open_threads": [text for text in (make.text(thread, "open_threads") for thread in threads) if text],
        "questions": _questions(make, state.get("pending_question"), "pending_question", owner=False)
        + _questions(make, list(questions), "questions", owner=True),
        "ruled_out": make.rows(list(ruled_out), "ruled_out", "option", "why"),
        "findings": make.rows(list(findings), "findings", "text", "link", flat=True),
        "ship": _ship(make, state, measured or {}) if ship else None,
        "draft": {"id": draft["id"], "filename": draft["filename"]} if draft else None,
    }
    return Projection(fields, _sources(make, state.get("tracker_record")), make.changed, sorted(make.left))


def _sources(make: _Make, given: object) -> list[dict[str, str]]:
    """The `tracker_record` of a run state, when it is an id or a web address and a record can name it as its source."""
    record = make.line(given) or ""
    if re.fullmatch(r"https?://\S+|(?=\S*\d)#?[\w-]+", record):
        with contextlib.suppress(ValueError):  # such as `v3`, which says no comment
            return [records.GivenSource(what="tracker record", ref=record).model_dump()]
    make.left |= {"tracker_record"} if record else set()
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

    def text(self, value: object, name: str = "") -> str | None:
        """`value` as text, or None when it is empty or is no text; the second is left out under `name`."""
        if value is None:
            return None
        if isinstance(value, bool | dict | list):
            self.left |= {name} if name else set()
            return None
        made, changed = shareable(str(value), scrub=self._scrub, places=self._places)
        self.changed += changed
        return made.strip() or None

    def line(self, value: object, name: str = "") -> str | None:
        """As `text`, on one line."""
        text = self.text(value, name)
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
    """What the run decided against its plan. Only `source: owner_ruling` says who settled it."""
    made = []
    for entry in _entries(given):
        row: dict[str, Any] = {"decision": entry}
        by = None
        if isinstance(entry, Mapping):
            make.skipped(entry, ("source", "finding", "choice"), "accepted_deviations.")
            row = {"decision": entry.get("choice"), "why": entry.get("finding")}
            by = "person" if entry.get("source") == "owner_ruling" else None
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


def _ship(make: _Make, state: Mapping[str, Any], measured: Mapping[str, Any]) -> dict[str, Any]:
    bail, phase, version = state.get("bail"), state.get("phase_active"), state.get("plan_version")
    open_bail = None
    if bail and state.get("bail_resolved_by") is None:
        open_bail = make.line(bail.get("id") if isinstance(bail, Mapping) else None) or records.NOT_RECORDED
    branch = make.line(state.get("branch"), "branch")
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
    return [(name, entry) for name, entry in found if str(entry.get("status")).strip().casefold() != "integrated"]


def _entries_below(value: object, name: str = "", *, top: bool = False) -> _Slices:
    if isinstance(value, list):
        return [found for inner in value for found in _entries_below(inner)]
    if not isinstance(value, Mapping):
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
