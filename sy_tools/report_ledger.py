"""The `shipyard.report_ledger.v1` snapshot in each `# Report ledger` entry, and the moves an analysis run may make.

`sy_tools/server.py`'s `report-ledger` tool is the one writer. The newest entry on the tracker is the only copy of
the state, so a session on another machine resumes from it. The record beside a snapshot says only which entry it was
built on: release 1.64.0 reads a snapshot too, and refuses one with a key it does not know.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
import json
from typing import Annotated, Any, Literal, NamedTuple

from pydantic import Field, NonNegativeInt, StrictInt, ValidationError

from . import records
from .records import Comment, Strict, Text, as_json, blocks, index, left_out

SCHEMA_ID = "shipyard.report_ledger.v1"
"""The `schema` value that makes a fenced JSON block a snapshot of this shape."""

HEADING = "# Report ledger"
KIND = "report"
"""The kind of the record beside a snapshot."""


class Decision(Strict):
    decision: Text
    why: Text


class Assumption(Strict):
    assumption: Text
    question: Text | None
    answer: Text | None


class Artifact(Strict):
    name: Text
    url: Text
    version: Text | None = None


class Dataset(Strict):
    path: Text
    rows: NonNegativeInt | None = None
    sha256: Annotated[Text, Field(pattern=r"^[0-9a-f]{64}$")]


class Check(Strict):
    check: Text
    verdict: Text


Phase = Literal["INTAKE", "PLAN", "BUILD", "REVIEW", "HANDOVER"]


class ReportLedgerV1(Strict):
    """One analysis run's whole state. Every field is required, so an entry never drops one silently."""

    schema_id: Literal["shipyard.report_ledger.v1"] = Field(alias="schema")
    version: StrictInt
    rigour: Literal["quick", "production"]
    phase: Phase
    sign_off: Literal["awaited", "none"]
    comment_mode: Literal["live", "collect"]
    layers: dict[Text, Literal[1, 2, 3, "dropped"]]
    brief: Text | None
    style_contract: Text | None
    record_extras: list[Text]
    decisions: list[Decision]
    assumptions: list[Assumption]
    artifacts: list[Artifact]
    data: list[Dataset]
    checks: list[Check]
    head: Text | None


WORDS = json.dumps(ReportLedgerV1.model_json_schema())
"""Holds every key and fixed value of a snapshot. One that equals a credential has to stay, or nothing reads it."""


def snapshot(body: str, clean: Callable[[str], str] | None = None) -> ReportLedgerV1 | None:
    """The snapshot in a ledger entry, its text through `clean` if given, or None when it holds no valid one."""
    # Last first: the tool writes its block at the end, and `human` may quote an earlier one.
    for block in reversed(blocks(body)):
        parsed = as_json(block)
        if isinstance(parsed, dict) and parsed.get("schema") == SCHEMA_ID:
            try:
                return ReportLedgerV1.model_validate(parsed, context=clean)
            except ValidationError:
                return None
    return None


class Base(NamedTuple):
    """What the next entry is built on."""

    newest: Comment | None
    stored: ReportLedgerV1 | None
    """The newest entry's state, then each earlier decision that it lacks; None when it holds no snapshot."""
    missed: list[Comment]
    """The entries that the newest one was built without."""


def base(comments: Iterable[Comment], on: str, clean: Callable[[str], str]) -> Base:
    """What an entry made now on the ticket `on` is built on. Decisions are compared as `clean` leaves them.

    Two sessions can build on one entry, and the last release does not say which one it built on. But `decisions` only
    append, so an earlier one that the newest entry lacks was not seen by it, and is taken over.
    """
    comments = list(comments)
    entries = records.entries(comments, KIND).kept
    newest = entries[-1] if entries else None
    stored = snapshot(str(newest["body"])) if newest else None
    if newest is None or stored is None:
        return Base(newest, None, [])
    read = next((read for read in index(comments, on) if read.comment == str(newest["id"])), None)
    unseen = [entry["id"] for entry in left_out(comments, read) or []] if read else []
    known = [*(snapshot(str(newest["body"]), clean) or stored).decisions]
    missed = []
    for entry, state in _states(entries[:-1], clean):
        lacking = [decision for decision in state.decisions if decision not in known]
        if lacking or entry["id"] in unseen:
            missed.append(entry)
        stored.decisions += lacking
    return Base(newest, stored, missed)


def _states(entries: list[Comment], clean: Callable[[str], str]) -> list[tuple[Comment, ReportLedgerV1]]:
    """Each entry with its state, oldest first, since the last one without: the one after that gave every field anew."""
    found = []
    for entry in reversed(entries):
        state = snapshot(str(entry["body"]), clean)
        if state is None:
            break
        found.append((entry, state))
    return found[::-1]


_NEXT_PHASES: dict[Phase, tuple[Phase, ...]] = {
    "INTAKE": ("INTAKE", "PLAN"),
    "PLAN": ("PLAN", "BUILD"),
    "BUILD": ("PLAN", "BUILD", "REVIEW", "HANDOVER"),
    "REVIEW": ("PLAN", "BUILD", "REVIEW", "HANDOVER"),
    "HANDOVER": ("PLAN", "BUILD", "HANDOVER"),
}


def next_entry(
    stored: ReportLedgerV1 | None, fields: dict[str, Any], clean: Callable[[str], str], *, unread: bool = False
) -> ReportLedgerV1:
    """`fields` merged over `stored`, with every free-text value passed through `clean`.

    `decisions` only appends, and an entry already recorded is skipped; every other field given replaces the stored
    one whole. A new version starts with `sign_off` at `none`. `stored` is None for a run's first entry, or, with
    `unread`, when an entry exists but holds no snapshot: then any state is taken, since there is none to compare.
    Raises `ValueError` naming every refused field, with the stored value and the values it may take.
    """
    merged: dict[str, Any] = stored.model_dump(by_alias=True) if stored else {"schema": SCHEMA_ID}
    if stored and fields.get("version", stored.version) != stored.version:
        merged["sign_off"] = "none"
    given = fields.get("decisions")
    if stored and isinstance(given, list):
        fields = {**fields, "decisions": [*merged["decisions"], *given]}
    try:
        entry = ReportLedgerV1.model_validate({**merged, **fields}, context=clean)
    except ValidationError as exc:
        raise ValueError(
            "; ".join(f"{'.'.join(str(part) for part in e['loc'])}: {e['msg']}" for e in exc.errors())
        ) from None
    entry.decisions = [d for i, d in enumerate(entry.decisions) if d not in entry.decisions[:i]]
    refused = _state_refusals(entry) + ([] if unread else _move_refusals(stored, entry))
    if refused:
        raise ValueError("; ".join(refused))
    return entry


def _state_refusals(entry: ReportLedgerV1) -> list[str]:
    """What no single entry may say, whatever came before it."""
    refused = []
    if entry.sign_off == "awaited" and entry.phase != "HANDOVER":
        refused.append(f"sign_off: 'awaited' is allowed only in phase HANDOVER, and the phase is {entry.phase}")
    if entry.brief is None and entry.phase != "INTAKE":
        refused.append(f"brief: null is allowed only in phase INTAKE, and the phase is {entry.phase}")
    return refused


def _move_refusals(stored: ReportLedgerV1 | None, entry: ReportLedgerV1) -> list[str]:
    """Each field of `entry` that cannot follow `stored`, or that cannot open a run when `stored` is None."""
    refused = []

    def check(field: str, was: object, now: object, allowed: tuple[object, ...], when: str = "") -> None:
        if now not in allowed:
            values = " or ".join(repr(value) for value in allowed)
            refused.append(f"{field}: stored {was!r}, got {now!r}, allowed {values}{when}")

    if stored is None:
        check("phase", None, entry.phase, ("INTAKE", "PLAN"), " in a first entry")
        check("version", None, entry.version, (1,), " in a first entry")
        layers: dict[str, Any] = {}
    else:
        layers = stored.layers
        awaited = stored.sign_off == "awaited"
        phases = _NEXT_PHASES[stored.phase]
        if awaited:
            phases = ("PLAN", "HANDOVER")
        elif stored.phase == "PLAN" and any(layer != "dropped" for layer in layers.values()):
            # Sections sit at different layers: replanning one leaves the others to review or release.
            phases = ("PLAN", "BUILD", "REVIEW", "HANDOVER")
        check("phase", stored.phase, entry.phase, phases)
        may_rise = stored.phase == "HANDOVER" and entry.phase == "PLAN"
        versions = (stored.version, stored.version + 1) if may_rise else (stored.version,)
        when = "" if may_rise else "; it rises by one from phase HANDOVER into PLAN"
        if awaited and entry.phase == "PLAN":
            versions, when = (stored.version + 1,), ", since a released version changes only as the next one"
        check("version", stored.version, entry.version, versions, when)
        if entry.version == stored.version:
            check("rigour", stored.rigour, entry.rigour, (stored.rigour,), "; it changes only with a new version")
        for section in layers.keys() - entry.layers.keys():
            refused.append(f"layers.{section}: stored {layers[section]!r}, got nothing; a removed section is 'dropped'")
    for section, layer in entry.layers.items():
        was = layers.get(section)
        if was is None or was == "dropped":
            check(f"layers.{section}", was, layer, (1, "dropped"))
        elif entry.phase != "PLAN":
            check(f"layers.{section}", was, layer, (*range(was, 4), "dropped"), "; it goes down only in phase PLAN")
    return refused
