"""One workflow run's resume state, `run-state.json` in the run's scratch directory, and the hook that surfaces it.

Every workflow keeps the same small file; `/sy:ship`'s is its `ship-state.yaml`, which this module only reads.
The tracker keeps the team-facing record, so losing this file costs a slower resume and never a decision.

Commands:
  PYTHONPATH="${CLAUDE_PLUGIN_ROOT}" python -P -m sy_tools.run_state hook
      SessionStart: print the resume block of the run this session's transcript last wrote, else of the run this
      branch's ticket drives, or nothing when there is none.
      UserPromptSubmit, or PreToolUse on `Skill`: on a run's own resume command, typed or started by Claude, give the
      model that block when the run has a saved question.
"""

from __future__ import annotations

# A hook on bare `python`: stdlib only, hence JSON state and `ship_scalars` over a YAML library.
from collections.abc import Callable, Mapping
import contextlib
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any

from . import config
from .atomic import atomic_write
from .guards.actor import event_agent, shipyard_skill

FILENAME = "run-state.json"
DECIDED_BY = "decided-by.json"
"""Who settled each decision, beside the state: release 1.64.0 refuses a state file with a key inside a decision."""
DRAFT = "plan-draft.md"
"""The plan that a spec run saved for its sign-off, beside the state."""
SETTLERS = ("person", "agent")
SHIP_FILENAME = "ship-state.yaml"
TEXT_FIELDS = ("workflow", "resume_command", "goal", "next", "tracker_record")
LIST_FIELDS = ("open_threads", "dont_reread")
CALLER_FIELDS = (*TEXT_FIELDS, *LIST_FIELDS, "done", "decisions", "pending_question")
REQUIRED = ("workflow", "resume_command", "next")
ORDER = (
    "workflow",
    "ticket",
    "repo",
    "repo_id",
    "resume_command",
    "updated_at",
    "goal",
    "decisions",
    "done",
    "open_threads",
    "next",
    "pending_question",
    "dont_reread",
    "tracker_record",
)
STATE_TOOLS = tuple(
    f"{prefix}{name}"
    for prefix in ("mcp__plugin_sy_sy__", "mcp__sy__")
    for name in ("run_state", "ship_phase", "ship_state_update", "ship_gate_round")
)
SHIP_KEYS = (
    "task",
    "worktree",
    "pr",
    "phase_active",
    "phase_checkpoint",
    "gate_rounds_total",
    "bail",
    "ship_session_started_at",
)
TICKET = re.compile(r"[A-Za-z][A-Za-z0-9_]*-\d+")
RUN_COMMAND = re.compile(r"^\s*/sy:([a-z][a-z-]*)\s+(\S+)")
ASK_AGAIN = (
    "pending question: after this command's own resume checks and before new work, ask it again through "
    "AskUserQuestion, its question and options word for word, then act on its context. Drop it if those checks show "
    "it is out of date. Clear it once answered."
)
_SHIP_QUESTION = re.compile(r"^pending_question:\n(?:- | +\S)", re.MULTILINE)
_TOP_KEY = re.compile(r"([A-Za-z_][\w-]*):(?:\s+(.*))?$")


_ASKED = "?"
"""Leads the `repo_id` of a state in doubt that a run went on with, before that run's own stamp. It is nobody's until a
person says whose it is, but each repository gets back the one it wrote. Alone it stands in what a person denied."""


def stamp(here: config.Repository) -> dict[str, str]:
    """The fields that name the repository of a state. Release 1.64.0 knows `repo` and drops `repo_id` on a write."""
    return {"repo": here.name, "repo_id": f"{here.address}:{here.place}"}


def whose(state: Mapping[str, Any], here: config.Repository) -> str:
    """Whether a state belongs to the repository `here`: `ours`, `other`, or `doubt` when its stamp does not tell.

    Every reader and writer of either state file asks this: two repositories can have a ticket and a folder of one name.
    In doubt a run goes on as in 1.64.0, but nothing of it is shared before a person has said whose it is, as a posted
    text cannot be taken back.
    """
    name, given = state.get("repo"), str(state.get("repo_id") or "")
    if given.startswith(_ASKED):
        return "doubt" if _names(state, here) or name in (None, here.name) else "other"
    address, _, place = given.partition(":")
    if address and here.address:
        if address == here.address:
            return "ours"
        return "doubt" if place == here.place else "other"  # in the same place its address was changed
    if place and place == here.place:
        return "ours"
    if name is not None and str(name) != here.name:
        return "other"
    # Only the name, as 1.64.0 wrote it. It is enough where the ticket's own name says which tracker it is of.
    ticket = str(state.get("ticket") or state.get("task") or "").strip()
    return "ours" if name and not given and not re.fullmatch(r"#?\d+", ticket) else "doubt"


def _names(state: Mapping[str, Any], here: config.Repository) -> bool:
    """Whether the stamp of a state has the address or the place of `here`: a run of this repository wrote it last."""
    address, _, place = str(state.get("repo_id") or "").removeprefix(_ASKED).partition(":")
    return (bool(address) and address == here.address) or (bool(place) and place == here.place)


def ship_owner(state: Mapping[str, Any], here: config.Repository) -> str:
    """As `whose`, for a ship state, where a worktree that is still there says more than a name."""
    stamped, given = whose(state, here), str(state.get("repo_id") or "")
    if given and (stamped == "ours" or given.startswith(_ASKED)):
        return stamped  # a person has said it, or still has to, whatever the worktree says
    if not (live := ship_stamp(state)):
        return stamped
    found = whose({**state, **live}, here)
    # A run of this repository can have made its worktree where the one of another's run was.
    return "doubt" if given and found == "ours" and given.partition(":")[2] != here.place else found


def ship_stamp(state: Mapping[str, Any]) -> dict[str, str]:
    """The `stamp` of a ship state by its worktree; {} once that is gone, so that an earlier one stays."""
    worktree = _worktree(state)
    return stamp(config.repository(worktree)) if worktree else {}


def way_out(owner: str, filename: str, ticket: str, here: config.Repository, name: object = None) -> str:
    """What to do about the state `filename` that is `other`, of the repository `name`, or in `doubt`."""
    tool, key = ("ship_state_update", "task") if filename == SHIP_FILENAME else ("run_state", "ticket")
    call = f"`{tool} {json.dumps({key: ticket, 'fields': {'repo': here.name}}, ensure_ascii=False)}`"
    if owner == "other":
        named = f", {name}" if name else ""
        return (
            f"{filename} is of another repository{named}: it is not yours. Only when the person says that it is this "
            f"one, renamed or moved, call {call}."
        )
    return (
        f"Whether {filename} is of this repository is not known: another can have a ticket and a folder of the same "
        f"name. Ask the person, with its goal and decisions. Yes: call {call}. No: the same with `null`, which sets it "
        "aside. Until then nothing of it can be shared."
    )


@dataclass(frozen=True)
class Found:
    """A state file, whether it stands under its own name or was set aside, and whose it is."""

    path: Path
    state: dict[str, Any]
    owner: str
    """What `whose` says of it."""

    def beside(self, name: str) -> Path:
        """Where `name`, a file that goes with this state, is: it was set aside under the same lead."""
        own = SHIP_FILENAME if is_ship(self.path) else FILENAME
        return self.path.with_name(f"{self.path.name.removesuffix(own)}{name}")


def is_ship(path: Path) -> bool:
    return path.name.endswith(SHIP_FILENAME)


def look(
    directory: Path, filename: str, here: config.Repository, read: Callable[[Path], dict[str, Any]] | None = None
) -> Found | None:
    """The state `filename` in `directory` that counts for `here`; it moves nothing.

    It is what stands there, unless a run of another repository wrote that last and one of this repository was set
    aside. So nobody is ever asked about another one's state while the own one is there.
    """
    there = None
    for _ in range(2):  # without the lock, a file can go to its other name between the two looks
        there = _standing(directory / filename, here, read or load)
        if there and _stays(there, here):
            return there
        if own := next(
            (aside for aside in _asides(directory, filename, here, read or load) if _returns(aside, here)), None
        ):
            return own
    return there


@dataclass
class Settled:
    """What `settle` left standing, and how a write goes on from it."""

    found: Found | None
    owner: str
    stamp: dict[str, str]
    """The fields that say whose the state is after a write: only a person's word makes one ours that was not."""
    keep: str = ""
    """What a write does first with what stands there: `move` it aside and start anew, `copy` it aside, or nothing."""
    set_aside: list[str] = field(default_factory=list)
    note: str = ""
    """What the caller has to tell: an own state that came back, a question for the person, and what is set aside."""

    def make_room(self) -> None:
        """Carry out `keep`, right before the write, so that one that is refused moves nothing."""
        if self.found and self.keep:
            names = _set_aside(self.found, copy=self.keep == "copy")
            self.set_aside += names if self.keep == "move" else []


def settle(
    directory: Path,
    filename: str,
    here: config.Repository,
    fields: Mapping[str, Any],
    read: Callable[[Path], dict[str, Any]] | None = None,
) -> Settled:
    """Make what stands at `filename` what `look` says, and carry out what a person said in the `repo` of `fields`.

    `run_state` and the three ship tools call it first, under the file's lock; nothing else moves, copies or claims a
    state. `accounts` and `gate_stop` only add to one that a step of the same run has settled.

    Null is about what stands there now, also after an earlier yes: it is set aside, without a stamp that names this
    repository. Then an own state that was set aside comes back, and what stood there makes room. This repository's name
    is about what stands there after that: it is ours from this write on, and a copy of what it was stays.
    """
    said, denied = fields.get("repo"), dict(fields) == {"repo": None}
    if "repo" in fields and said != here.name and not denied:
        raise ValueError(
            f"'repo' is only ever {here.name!r} here, or null alone: it says whether the state is this one's"
        )
    path, read = directory / filename, read or load
    there = _standing(path, here, read)
    moved: list[str] = []
    if there and denied:
        if _surely(there, here):
            _deny(path)  # before the move: cut off in between, it is asked about again and claimed by nobody
        moved, there = _set_aside(there), None
    said_of: list[str] = []
    aside = [each for each in _asides(directory, filename, here, read) if each.path.name not in moved]
    if there is None or not _stays(there, here):
        for at, own in enumerate(aside):
            if _returns(own, here):
                there, aside = _bring_back(own, there, path, said_of), aside[:at]
                break
    left = [each.path.name for each in aside if each.owner != "other"]  # beside an own one only what is newer
    if there is None:
        return Settled(None, "ours", stamp(here), set_aside=moved, note=" ".join([*said_of, *_perhaps_ours(left)]))
    was, mine = str(there.state.get("repo_id") or ""), stamp(here)
    keep = "" if was.startswith(_ASKED) and _names(there.state, here) else "copy"
    if there.owner == "ours" and (was or _surely(there, here)):  # more than a name says it
        keep = ""
        if was and not here.address:
            mine["repo_id"] = was  # its remote was removed, and a second clone still has that address
    elif there.owner == "other" and not said and not is_ship(path):
        keep = "move"
    elif there.owner != "ours" and not said:
        mine["repo_id"] = f"{_ASKED}{mine['repo_id']}"
    if keep and not said and is_ship(path) and there.owner != "ours":  # its steps go on, so it is said at the first one
        task = str(there.state.get("task") or directory.name)
        said_of.append(way_out(there.owner, filename, task, here, there.state.get("repo")))
    if said_of or keep or (there.owner != "ours" and not fields):
        said_of += _perhaps_ours(left)
    return Settled(there, there.owner, mine, keep, moved, " ".join(said_of))


def _bring_back(own: Found, there: Found | None, path: Path, said_of: list[str]) -> Found:
    """Give the state `own` its name back, after `there` made room; what that did goes to `said_of`."""
    # Without a state there can still be a draft, when an earlier move was cut off.
    gone = _set_aside(there or Found(path, {}, "doubt"))
    parts = [name for name in _with(path.name)[:-1] if own.beside(name).is_file()]
    for name in parts:  # cut off before the state itself is back, all of it is still together under its lead
        shutil.copy2(own.beside(name), path.with_name(name))
    own.path.rename(path)
    for name in parts:
        own.beside(name).unlink()
    said_of.append(f"This repository's own {path.name} is back.")
    if gone:
        said_of.append(f"What stood there is now in {gone[-1]}.")
    return replace(own, path=path)


def _perhaps_ours(names: list[str]) -> list[str]:
    return [f"Set aside there, and perhaps of this repository: {', '.join(names)}. Ask the person."] if names else []


def _standing(path: Path, here: config.Repository, read: Callable[[Path], dict[str, Any]]) -> Found | None:
    """The state at `path` itself; None when there is none."""
    for more in (True, True, False):
        try:
            state = read(path)
            return Found(path, state, (ship_owner if is_ship(path) else whose)(state, here))
        except (OSError, ValueError):
            if not path.is_file():
                break
            if not more:  # else it can have been at its other name for a moment, as a reader takes no lock
                raise
    return None


def _asides(
    directory: Path, filename: str, here: config.Repository, read: Callable[[Path], dict[str, Any]]
) -> list[Found]:
    """Every readable state `filename` that was set aside in `directory`, the last written first."""
    found = []
    for aside in directory.glob(f"of-*-{filename}"):
        with contextlib.suppress(OSError, ValueError):
            if held := _standing(aside, here, read):
                found.append((written(aside), aside.name, held))
    return [held for _, _, held in sorted(found, key=lambda each: each[:2], reverse=True)]


def _stays(there: Found, here: config.Repository) -> bool:
    """Whether no state that was set aside counts before the one that stands there."""
    return there.owner == "ours" or _surely(there, here)


def _returns(aside: Found, here: config.Repository) -> bool:
    """Whether a state that was set aside comes back by itself. One with this place's earlier address is only named."""
    asked = str(aside.state.get("repo_id") or "").startswith(_ASKED)
    return _surely(aside, here) and (aside.owner == "ours" or asked)


def _surely(found: Found, here: config.Repository) -> bool:
    """Whether a run of `here` wrote it, by its stamp or, for a ship state of 1.64.0, by its worktree, not by a name."""
    if found.state.get("repo_id") or not is_ship(found.path):
        return _names(found.state, here)
    return _names(ship_stamp(found.state), here)


def written(path: Path) -> int:
    """When a file was last written, and 0 when it is not there."""
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return 0


def _with(filename: str) -> tuple[str, ...]:
    """A state and what goes with it. The state is last: until it is gone, the next write goes on from here."""
    return (DECIDED_BY, DRAFT, FILENAME) if filename == FILENAME else (filename,)


def _set_aside(found: Found, *, copy: bool = False) -> list[str]:
    """Rename what a run left, so that nothing of it reads as this one's; the new names. A copy is made only once."""
    directory, names = found.path.parent, _with(found.path.name)
    there = [name for name in names if (directory / name).is_file()]
    if copy and any(_same(aside, directory, names) for aside in directory.glob(f"of-*-{names[-1]}")):
        return []
    repo = re.sub(r"[^A-Za-z0-9_-]+", "-", str(found.state.get("repo") or "unknown"))[:60]
    lead = f"of-{repo}-{datetime.now(UTC):%Y%m%dT%H%M%S%fZ}-"
    if not copy:
        lead = _cut_off(directory, repo, names, there) or lead
    for name in there:
        if copy:
            shutil.copy2(directory / name, directory / f"{lead}{name}")
        else:
            (directory / name).rename(directory / f"{lead}{name}")
    return [f"{lead}{name}" for name in there]


def _same(aside: Path, directory: Path, names: tuple[str, ...]) -> bool:
    """Whether the state `aside` and what goes with it are, byte for byte, what stands there."""
    lead = aside.name.removesuffix(names[-1])

    def held(path: Path) -> bytes | None:
        return path.read_bytes() if path.is_file() else None

    return all(held(directory / f"{lead}{name}") == held(directory / name) for name in names)


def _cut_off(directory: Path, repo: str, names: tuple[str, ...], there: list[str]) -> str | None:
    """The lead of a move that ended before the state itself went, so that its parts stay together."""
    for name in names[:-1]:
        for part in directory.glob(f"of-{repo}-*-{name}"):
            lead = part.name.removesuffix(name)
            if not any((directory / f"{lead}{each}").exists() for each in (names[-1], *there)):
                return lead
    return None


def _deny(path: Path) -> None:
    """Take this repository's stamp off a state that a person said is not its own, so that it does not come back."""
    text = path.read_text(encoding="utf-8")
    if is_ship(path):
        bare = re.sub(r"^repo(?:_id)?:.*\n?", "", text, flags=re.MULTILINE)
        atomic_write(path, f"{bare.rstrip()}\nrepo_id: '{_ASKED}'\n")
        return
    state = {name: value for name, value in json.loads(text).items() if name != "repo"}
    atomic_write(path, json.dumps({**state, "repo_id": _ASKED}, indent=2, ensure_ascii=False) + "\n")


def write(directory: Path, ticket: str, fields: dict[str, Any], now: Settled) -> dict[str, Any]:
    """Merge `fields` into the run-state in `directory`, creating it, and return the whole state written.

    `now` is what `settle` said of what stands there: whether it is a base, and what is set aside first.

    `decisions` only appends: an entry already recorded is skipped, and a write never drops one. Every other
    field a write names, a list included, replaces the stored value whole. A write that does not name
    `pending_question` drops the stored one: the run has moved past it. A question is saved only under a
    `/sy:<workflow> <ticket>` resume command, the one form that asks it again. A decision's optional `by` goes to
    `DECIDED_BY`, never into the state: the newest `by` for a decision counts.
    """
    given, fields = fields, {name: value for name, value in fields.items() if name != "repo"}
    alone = "repo" in given and not fields
    unknown = sorted(set(fields) - set(CALLER_FIELDS))
    if unknown:
        raise ValueError(f"unknown run-state fields {unknown}; the schema is {list(CALLER_FIELDS)}")
    fields, settled = _settled(fields)
    _check(fields)
    path = directory / FILENAME
    loaded = now.found.state if now.found and now.keep != "move" else {}
    at = datetime.now(UTC).isoformat(timespec="seconds")
    decisions = list(loaded.get("decisions") or [])
    decisions += [d for d in fields.get("decisions", []) if d not in decisions]
    merged = {**loaded, **fields, "ticket": ticket, **now.stamp, "updated_at": at}
    missing = [name for name in REQUIRED if not merged.get(name)]
    if missing:
        raise ValueError(f"a run-state needs {missing} before it can be written")
    if fields.get("pending_question") is not None:
        command = str(merged["resume_command"])
        typed = RUN_COMMAND.match(command)
        if typed is None or typed.group(2) != ticket:
            raise ValueError(
                f"resume_command {command!r} would never ask the saved question again: with a pending_question it "
                f"must be `/sy:<workflow> {ticket}`, the run-state key"
            )
    if decisions:
        merged["decisions"] = decisions
    if fields.get("pending_question") is None and not alone:
        merged.pop("pending_question", None)
    state = {key: merged[key] for key in ORDER if key in merged}
    now.make_room()
    if settled:
        # First: a row for a decision that is not in the state does no harm, and the other way round loses who.
        known = {**decided_by(directory), **settled}
        rows = [{"decision": decision, "why": why, "by": by} for (decision, why), by in known.items()]
        atomic_write(directory / DECIDED_BY, json.dumps(rows, indent=2, ensure_ascii=False) + "\n")
    atomic_write(path, json.dumps(state, indent=2, ensure_ascii=False) + "\n")
    return state


def load(path: Path) -> dict[str, Any]:
    """The mapping in one state file, refusing anything that is not one."""
    return parsed(path.read_text(encoding="utf-8"), path)


def decided_by(directory: Path, name: str = DECIDED_BY) -> dict[tuple[str, str], str]:
    """Who settled each decision, `person` or `agent`, by its `(decision, why)`; {} when no file says it."""
    try:
        rows = json.loads((directory / name).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return {
        (row["decision"], row["why"]): row["by"]
        for row in (rows if isinstance(rows, list) else [])
        if isinstance(row, dict)
        and isinstance(row.get("decision"), str)
        and isinstance(row.get("why"), str)
        and row.get("by") in SETTLERS
    }


def parsed(text: str, path: Path) -> dict[str, Any]:
    """The mapping that `text`, what the state file `path` holds, stands for, as `load` gives it."""
    if is_ship(path):
        return ship_scalars(text, path)
    try:
        loaded = json.loads(text)
    except ValueError as exc:
        raise ValueError(f"{path} is not parseable JSON: {exc}") from None
    if not isinstance(loaded, dict):
        raise ValueError(f"{path} is not a mapping")
    try:
        _check({key: loaded[key] for key in CALLER_FIELDS if key in loaded})
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}") from None
    return loaded


def check_questions(value: object) -> None:
    """Refuse a `pending_question` that a resume could not ask again.

    It is null, or a non-empty list of mappings, each with a non-empty `question` string, a non-empty `options` list
    and a non-empty `context` string. Each option is a non-empty string or a mapping with a non-empty `label`. Any other
    key is allowed.
    """
    if value is None:
        return
    if (
        not isinstance(value, list)
        or not value
        or not all(
            isinstance(q, dict)
            and all(isinstance(q.get(name), str) and q[name].strip() for name in ("question", "context"))
            and isinstance(q.get("options"), list)
            and q["options"]
            and all(
                isinstance(label, str) and label.strip()
                for label in (o.get("label") if isinstance(o, dict) else o for o in q["options"])
            )
            for q in value
        )
    ):
        raise ValueError(
            "pending_question must be null or a non-empty list of {question, options, context}: a non-empty "
            "'question' string, a non-empty 'options' list of labels and a non-empty 'context' string"
        )


def ship_scalars(text: str, path: Path) -> dict[str, Any]:
    """The top-level scalars in `SHIP_KEYS`, and whose it is, of one `ship-state.yaml`, read without a YAML library.

    Covers the block-style mapping `yaml.safe_dump` writes and a hand-seeded file: plain, quoted and folded
    scalars. It is for display only: a nested value under one of these keys comes back as its lines joined.
    """
    found: dict[str, Any] = {}
    key: str | None = None
    parts: list[str] = []
    saw_key = False
    for line in [*text.splitlines(), "__end__:"]:
        if not line.strip() or line.startswith(("#", "---", " ", "\t", "-")):
            if line.startswith((" ", "\t")) and key:
                parts.append(line.strip())
            continue
        match = _TOP_KEY.match(line)
        if not match:
            raise ValueError(f"{path} is not a mapping: line {line[:60]!r} is no top-level key")
        if key in (*SHIP_KEYS, "repo", "repo_id") and parts:
            found[key] = _scalar(_joined(parts))
        saw_key |= match.group(1) != "__end__"
        key, value = match.group(1), (match.group(2) or "").strip()
        parts = [value] if value and _uncommented(value) not in ("|", ">", "|-", ">-") else []
    if not saw_key:
        raise ValueError(f"{path} is not a mapping")
    return found


def active(cwd: Path) -> Found | None:
    """The newest state of the run this checkout's branch ticket drives, else none.

    The hook's fallback when the session's transcript names no run. Off a ticket branch nothing is active: the
    branch alone cannot tell this session's run from another's.
    """
    ticket = _branch_ticket(cwd)
    if not ticket:
        return None
    directory = Path(str(config.get("scratch.dir"))) / ticket
    owned = [directory / FILENAME, directory / SHIP_FILENAME]
    owned.sort(key=written, reverse=True)
    here = config.repository(cwd)
    return next((found for path in owned if (found := _runs_here(path, here))), None)


def resumed(prompt: str, cwd: Path) -> Found | None:
    """As `active`, for the state with a saved question whose own resume command `prompt` is; it creates nothing."""
    typed = RUN_COMMAND.match(prompt)
    directory = config.scratch_path(typed.group(2)) if typed else None
    if typed is None or directory is None or not directory.is_dir():
        return None
    for path in (directory / FILENAME, directory / SHIP_FILENAME):
        if (found := _runs_here(path, config.repository(cwd))) is None:
            continue
        command = f"/sy:ship {typed.group(2)}" if is_ship(path) else found.state.get("resume_command")
        own = RUN_COMMAND.match(str(command))
        if own and own.groups() == typed.groups() and _question_lines(found.path, found.state):
            return found
    return None


def started_command(event: dict[str, Any]) -> str | None:
    """The prompt a UserPromptSubmit event carries, or the `/<skill> <args>` a main-session `Skill` call stands for."""
    if event.get("hook_event_name") == "UserPromptSubmit":
        return str(event.get("prompt") or "")
    if event.get("tool_name") != "Skill" or event.get("agent_id"):
        return None
    call = event.get("tool_input") or {}
    ours = shipyard_skill(call.get("skill"), Path(str(event.get("cwd") or ".")))
    return f"/{f'sy:{ours}' if ours else call.get('skill')} {call.get('args') or ''}".rstrip()


def session_run(transcript: Path) -> Path | None:
    """The state file this session's own main thread last wrote through a state tool, else none.

    Reads only structured `tool_use` input and the paired `tool_result`'s JSON `path`, never message text. A
    `run_state` or `ship_gate_round` call counts only as a write (non-empty `fields`; any of `entry`, `findings`
    or `human_thread_fix`). An error result is no result; so is a result that is not a JSON string, which also
    prints one stderr warning however many there are. An unreadable or missing transcript names no run.
    """
    markers = tuple(name.encode() for name in STATE_TOOLS)
    pending: dict[str, str] = {}
    newest: Path | None = None
    drifted = False
    try:
        with transcript.open("rb") as fh:
            for raw in fh:
                # Transcripts reach tens of MB: only a state-tool call or its paired result is worth parsing.
                if not any(m in raw for m in markers) and not any(i.encode() in raw for i in pending):
                    continue
                try:
                    record = json.loads(raw)
                except ValueError:
                    continue
                try:
                    newest = _paired(record, pending) or newest
                except ValueError:
                    drifted = True
    except OSError:
        return None
    if drifted:
        print("sy: transcript tool_result format may have changed; its state-tool results are ignored", file=sys.stderr)
    return newest


def elapsed_seconds(started_at: object) -> int:
    """Whole seconds since `started_at`, a ship state's `ship_session_started_at`.

    A stamp with no offset is UTC, and one with no time of day counts from 00:00. A missing stamp, or one that is
    not an ISO 8601 time, raises `ValueError` naming the call that sets it.
    """
    try:
        started = datetime.fromisoformat(str(started_at))
    except ValueError:
        raise ValueError(
            f"ship_session_started_at is {started_at!r}, not an ISO 8601 time; set it to when the run started "
            "with ship_state_update"
        ) from None
    if started.tzinfo is None:
        started = started.replace(tzinfo=UTC)
    return int((_now() - started).total_seconds())


def block(path: Path, state: dict[str, Any]) -> str:
    """The short resume block for one state file."""
    if is_ship(path):
        task = state.get("task") or path.parent.name
        lines = [
            f"sy: active run /sy:ship {task}; resume with `/sy:ship {task}`. State: {path} (read-only here).",
            f"phase_active: {state.get('phase_active')}; pr: {state.get('pr')}",
            f"gate rounds so far: {state.get('gate_rounds_total') or 0}",
            _elapsed_line(state.get("ship_session_started_at")),
            f"next: {state.get('phase_checkpoint')}",
        ]
        if state.get("bail"):
            lines.append(f"bail: {state['bail']}")
        lines += _question_lines(path, state)
        return "\n".join(lines)
    threads = [str(t) for t in state.get("open_threads") or []]
    shown, limit_unknown = _max_threads(len(threads))
    lines = [
        f"sy: active run {state.get('workflow')} {state.get('ticket')}; resume with `{state.get('resume_command')}`. "
        f"Run-state: {path}, updated {state.get('updated_at')}.",
        f"next: {state.get('next')}",
        *_question_lines(path, state),
        *(
            [f"decisions: {len(state['decisions'])} in the run-state; read them before acting"]
            if state.get("decisions")
            else []
        ),
        *(["open threads:"] if threads else []),
        *(f"- {t}" for t in threads[:shown]),
        *([f"- (+{len(threads) - shown} more in the run-state)"] if len(threads) > shown else []),
        *limit_unknown,
        f"tracker record: {state.get('tracker_record') or 'none'}",
    ]
    return "\n".join(lines)


def main() -> int:
    """Run the `hook` command: silent with no active run, the block on stdout with one, loud on a broken file.

    On UserPromptSubmit, and on PreToolUse for a skill Claude starts, the block goes out as `additionalContext`, and
    only for a command that resumes a run with a saved question.

    Silent in a launched worker, whose main thread is a Shipyard agent: the block addresses its parent.
    """
    if sys.argv[1:] != ["hook"]:
        print("usage: python -m sy_tools.run_state hook", file=sys.stderr)
        return 2
    event = json.load(sys.stdin)
    if event_agent(event):
        return 0
    cwd = Path(event.get("cwd") or os.getcwd())
    command = started_command(event)
    if command is None and event.get("hook_event_name") == "PreToolUse":
        return 0
    prompted = command is not None
    transcript = event.get("transcript_path")
    own = session_run(Path(transcript)) if transcript and not prompted else None
    try:
        if command is not None:
            found = resumed(command, cwd)
        elif own is not None:
            found = _runs_here(own, config.repository(), wrote=True)
        else:
            found = active(cwd)
        text = block(found.path, found.state) if found else ""
        if found and found.owner == "doubt":
            ticket = str(found.state.get("ticket") or found.state.get("task") or found.path.parent.name)
            text = f"sy: {way_out('doubt', found.path.name, ticket, config.repository(cwd))}\n{text}"
    except (ValueError, OSError, config.ConfigError) as exc:
        # Exit 1 blocks neither a session start nor a prompt; stderr reaches the user, who can fix the file.
        print(f"sy run_state: cannot read the active run's state: {exc}", file=sys.stderr)
        return 1
    if text and prompted:
        text = json.dumps(
            {"hookSpecificOutput": {"hookEventName": event["hook_event_name"], "additionalContext": text}}
        )
    if text:
        print(text)
    return 0


def _now() -> datetime:
    return datetime.now(UTC)


def _max_threads(every: int) -> tuple[int, list[str]]:
    """How many open threads the block lists; when config cannot say, `every` one and the line naming why."""
    try:
        shown = config.get("run_state.max_threads")
    except config.ConfigError as exc:
        return every, [f"open-thread limit: unknown; {exc}"]
    if not isinstance(shown, int):
        return every, [f"open-thread limit: unknown; run_state.max_threads is {shown!r}, not an integer"]
    return shown, []


def _question_lines(path: Path, state: dict[str, Any]) -> list[str]:
    """The instruction to ask a saved question again and where it is, or nothing when none is saved."""
    if is_ship(path):
        # `ship_scalars` drops nested values, so the file's text says whether a question is there.
        if not _SHIP_QUESTION.search(path.read_text(encoding="utf-8")):
            return []
        return [ASK_AGAIN, f"It is `pending_question` in {path}."]
    if not state.get("pending_question"):
        return []
    return [ASK_AGAIN, json.dumps(state["pending_question"], ensure_ascii=False)]


def _elapsed_line(started_at: object) -> str:
    try:
        return f"elapsed: {elapsed_seconds(started_at)} seconds since {started_at}"
    # A run is resumable without its clock, so the block says what is missing instead of withholding the rest.
    except ValueError as exc:
        return f"elapsed: unknown; {exc}"


def _settled(fields: dict[str, Any]) -> tuple[dict[str, Any], dict[tuple[str, str], str]]:
    """`fields` with `by` taken out of each decision, and who settled each one that had it."""
    given = fields.get("decisions")
    if not isinstance(given, list):
        return fields, {}
    settled, bare = {}, []
    for entry in given:
        if isinstance(entry, dict) and "by" in entry:
            by = entry["by"]
            entry = {key: value for key, value in entry.items() if key != "by"}
            if by is not None and by not in SETTLERS:
                raise ValueError(
                    "run-state field 'decisions' must be a list of {decision, why} strings, each with an optional "
                    f"`by` of {' or '.join(SETTLERS)}"
                )
            _check({"decisions": [entry]})
            if by is not None:
                settled[entry["decision"], entry["why"]] = by
        bare.append(entry)
    return {**fields, "decisions": bare}, settled


def _check(fields: dict[str, Any]) -> None:
    for name in TEXT_FIELDS:
        if name in fields and not isinstance(fields[name], str):
            raise ValueError(f"run-state field {name!r} must be a string")
    for name in LIST_FIELDS:
        if name in fields and not (isinstance(fields[name], list) and all(isinstance(v, str) for v in fields[name])):
            raise ValueError(f"run-state field {name!r} must be a list of strings")
    done = fields.get("done", [])
    if not isinstance(done, list) or not all(
        isinstance(d, dict) and set(d) == {"item", "evidence"} and all(isinstance(v, str) for v in d.values())
        for d in done
    ):
        raise ValueError("run-state field 'done' must be a list of {item, evidence} strings")
    decisions = fields.get("decisions", [])
    if not isinstance(decisions, list) or not all(
        isinstance(d, dict) and set(d) == {"decision", "why"} and all(isinstance(v, str) for v in d.values())
        for d in decisions
    ):
        raise ValueError("run-state field 'decisions' must be a list of {decision, why} strings")
    check_questions(fields.get("pending_question"))


def _scalar(raw: str) -> Any:
    if raw in ("null", "~", ""):
        return None
    if len(raw) >= 2 and raw[0] == raw[-1] == "'":
        return raw[1:-1].replace("''", "'")
    if len(raw) >= 2 and raw[0] == raw[-1] == '"':
        try:
            return json.loads(raw)
        except ValueError:
            return raw[1:-1]
    return raw


def _joined(lines: list[str]) -> str:
    if lines[0][:1] in ("'", '"'):
        return _uncommented(" ".join(lines))
    return " ".join(_uncommented(line) for line in lines if not line.startswith("#")).strip()


def _uncommented(value: str) -> str:
    """`value` without a trailing ` # comment`, keeping a `#` inside a quoted scalar."""
    if value[:1] in ("'", '"'):
        close = re.match(r"'(?:[^']|'')*'|\"(?:[^\"\\]|\\.)*\"", value)
        return close.group(0) if close else value
    return re.split(r"\s#", value, maxsplit=1)[0].rstrip()


def _branch_ticket(cwd: Path) -> str | None:
    run = subprocess.run(["git", "symbolic-ref", "--short", "HEAD"], cwd=cwd, capture_output=True, text=True)
    head = run.stdout.strip().split("/", 1)[0] if run.returncode == 0 else ""
    return head if TICKET.fullmatch(head) else None


def _paired(record: dict[str, Any], pending: dict[str, str]) -> Path | None:
    """Record a main-thread state-tool call in `pending`, or return the state path its paired result names."""
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if record.get("isSidechain") or record.get("type") not in ("assistant", "user") or not isinstance(content, list):
        return None
    found: Path | None = None
    for item in content:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "tool_use" and item.get("name") in STATE_TOOLS and isinstance(item.get("id"), str):
            if _writes(item["name"], item.get("input") if isinstance(item.get("input"), dict) else {}):
                pending[item["id"]] = item["name"]
        elif item.get("type") == "tool_result" and pending.pop(str(item.get("tool_use_id")), None):
            found = _result_path(item) or found
    return found


def _writes(tool: str, arguments: dict[str, Any]) -> bool:
    if tool.endswith("__run_state"):
        return bool(arguments.get("fields"))
    if tool.endswith("__ship_gate_round"):
        return any(arguments.get(name) is not None for name in ("entry", "findings", "rulings", "human_thread_fix"))
    return True


def _result_path(result: dict[str, Any]) -> Path | None:
    if result.get("is_error"):
        return None
    if not isinstance(result.get("content"), str):
        raise ValueError("tool_result content is not a string")
    parsed = json.loads(result["content"])
    path = Path(str(parsed.get("path") or "")) if isinstance(parsed, dict) else None
    return path if path and path.name in (FILENAME, SHIP_FILENAME) else None


def _runs_here(path: Path, here: config.Repository, *, wrote: bool = False) -> Found | None:
    """The state that counts for `here` at `path`, when it is of a run that this checkout can resume.

    One without a stamp that this very session `wrote`, through release 1.64.0, is its own whatever the name in it.
    """
    found = look(path.parent, path.name, here)
    if found and wrote and not found.state.get("repo_id"):
        found = replace(found, owner="ours")
    if found is None or found.owner == "other":
        return None
    if is_ship(path):
        # A finished ship removes its worktree, and a ship state with none is no run this checkout can resume.
        return found if _worktree(found.state) else None
    if not (found.state.get("repo") or found.state.get("repo_id") or wrote):
        raise ValueError(f"{path} names no repo; it was not written by the run_state tool")
    return found


def _worktree(state: Mapping[str, Any]) -> Path | None:
    """The worktree of a ship state, while it is there."""
    try:
        path = Path(str(state.get("worktree") or ""))
        return path if path.is_absolute() and path.is_dir() else None
    except (OSError, ValueError):
        return None


if __name__ == "__main__":
    raise SystemExit(main())
