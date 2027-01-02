"""The changes a team accepted in a retro, each kept as a hypothesis and checked against the retros that follow.

`load`, `merge` and `save` own `<out>/hypotheses.json`. `check` gives one hypothesis its verdict from the PRs or
sessions `retro_collate` pooled: each person is compared only with themselves, both sides get the same follow-up and
the same span, and thin, mixed or missing data never gives `moved` or `not moved`.
"""

from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum
import json
from pathlib import Path
import random
import re
from statistics import median
from typing import Any

from .atomic import atomic_write

RECORD = "hypotheses.json"
SCHEMA_ID = "shipyard.hypotheses.v1"
SIGNAL_COUNTS = (
    "compactions",
    "clears_with_agents_in_flight",
    "tool_errors",
    "validation_errors",
    "hook_blocks",
    "classifier_denials",
    "handbacks",
)
HOURS = "hours_to_merge"
COST = "cost_usd"
PR_MEASURES = (
    "review_rounds",
    HOURS,
    "ci_failed_commits",
    COST,
    "human_turns",
    "dispatches",
    "gate_rounds",
    "illegal_transitions",
    "needs_decision",
    "bail_to_spec",
)
SESSION_MEASURES = (
    *(k for k in SIGNAL_COUNTS if k != "clears_with_agents_in_flight"),
    "first_context",
    "peak_context",
)
NO_MEASURE = "none"
"""The measure of a change that no number covers; its verdict is always `UNCLEAR`."""
MEASURES = (*PR_MEASURES, *SESSION_MEASURES, NO_MEASURE)
GOAL = r"[PT]\d"
ID = r"[a-z0-9]+(-[a-z0-9]+)*"
VERSION = r"\d+\.\d+\.\d+"
MOVED, NOT_MOVED, UNCLEAR = "moved", "not moved", "not enough evidence"
FOLLOW_UP = timedelta(days=3)
SPAN = timedelta(days=60)
MIN_ROWS = 8
MIN_EVENTS = 5
RESAMPLES = 2000
NAMED = ("change", "goal", "measure", "direction")
KEYS = ("id", *NAMED, "shipped_version", "shipped_on", "closed")
CLOSED_KEYS = ("on", "verdict", "why", "before", "after")
ONE_SIDE = "rows on one side only"


class Direction(StrEnum):
    """Which way the measure goes when the change works."""

    DOWN = "down"
    UP = "up"


@dataclass(frozen=True)
class Row:
    """One PR, or one Shipyard session, as the newest retro that holds it read it.

    `person` is None for an anonymous retro, which no later one can be matched to. `labels` are the Shipyard versions it
    ran, oldest first: empty for no Shipyard, None when nobody recorded them.
    """

    person: str | None
    at: datetime | None
    read_at: datetime | None
    labels: tuple[str, ...] | None
    numbers: Mapping[str, float | None]
    state: str = ""
    closed_at: datetime | None = None


def load(out: Path) -> list[dict[str, Any]]:
    """The entries of `<out>/hypotheses.json`, none when there is no file. Raises ValueError or OSError on a bad one."""
    path = out / RECORD
    if not path.exists():
        return []
    record = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(record, dict) or record.get("schema") != SCHEMA_ID:
        raise ValueError(f"its schema is not {SCHEMA_ID}")
    entries = record.get("hypotheses")
    if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
        raise ValueError("its hypotheses are not a list of objects")
    for e in entries:
        if fault := _fault(e):
            raise ValueError(f"hypothesis {e.get('id')!r}: {fault}")
    if repeated := [k for k, n in Counter(e["id"] for e in entries).items() if n > 1]:
        raise ValueError(f"it holds {', '.join(repeated)} more than once")
    return entries


def merge(entries: list[dict[str, Any]], updates: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """`entries` with each update applied, in memory: a known `id` changes only the fields its update names.

    An update's `close` is the caller's to act on. Raises ValueError, naming the hypothesis, for an update to a closed
    entry, a new `id` without all of `NAMED`, or a value the record does not take.
    """
    merged = {e["id"]: dict(e) for e in entries}
    for update in updates:
        name = update["id"]
        fields = {k: v for k, v in update.items() if k not in ("id", "close")}
        if name in merged and merged[name]["closed"]:
            raise ValueError(f"hypothesis {name!r} is closed, so it takes no update: save a new one under another id")
        if name not in merged and (absent := [k for k in NAMED if fields.get(k) is None]):
            raise ValueError(f"hypothesis {name!r} is new and needs {', '.join(absent)}")
        merged[name] = {**merged.get(name, {**dict.fromkeys(KEYS), "id": name}), **fields}
        if fault := _fault(merged[name]):
            raise ValueError(f"hypothesis {name!r}: {fault}")
    return list(merged.values())


def save(out: Path, entries: list[dict[str, Any]]) -> None:
    """Write `entries` as `<out>/hypotheses.json`, whole."""
    atomic_write(out / RECORD, json.dumps({"schema": SCHEMA_ID, "hypotheses": entries}, indent=1) + "\n")


def check(hypothesis: dict[str, Any], rows: list[Row], others: Iterable[dict[str, Any]] = ()) -> dict[str, Any]:
    """One hypothesis's verdict over `rows`, the PRs or the sessions its measure is of, and what the verdict rests on.

    Returns `{id, verdict, why, before, after, change_percent, people, range, left_out, shared_with}`. `before` and
    `after` are `{n, median}` over the `people` who have rows on both sides. The effect is the share of (before, after)
    pairs within one person where after is better, ties half; `range` is its 5th and 95th percentile over resamples.
    For a cost, `change_percent` stands in for both medians, so that no amount is shown. `left_out` counts every other
    row by reason. `shared_with` names each of `others` with the same measure that shipped within `SPAN` of this one.
    """
    measure, sign = hypothesis["measure"], 1 if hypothesis["direction"] == Direction.UP else -1
    shipped = bool(hypothesis["shipped_version"] or hypothesis["shipped_on"])
    points = _ship_points(hypothesis, rows)
    sides: dict[str, tuple[list[float], list[float]]] = {}
    left_out: Counter[str] = Counter()
    for r in rows if shipped else ():
        placed = _place(r, hypothesis, points.get(r.person) if r.person else None)
        if isinstance(placed, str) or r.person is None:
            left_out[str(placed)] += 1
        else:
            sides.setdefault(r.person, ([], []))[placed[0]].append(placed[1])
    kept = {person: (sorted(b), sorted(a)) for person, (b, a) in sorted(sides.items()) if b and a}
    if alone := sum(len(b) + len(a) for person, (b, a) in sides.items() if person not in kept):
        left_out[ONE_SIDE] += alone
    before = [v for b, _ in kept.values() for v in b]
    after = [v for _, a in kept.values() for v in a]
    best = (max if sign > 0 else min)(before, default=0.0)
    events = sum(v != best for v in before) / (len(before) or 1) * len(after)
    spread = None
    if not shipped:
        verdict, why = UNCLEAR, "it has not shipped"
    elif measure == NO_MEASURE:
        verdict, why = UNCLEAR, "no number covers it"
    elif min(len(before), len(after)) < MIN_ROWS:
        verdict, why = UNCLEAR, f"{len(before)} rows before and {len(after)} after, and each side needs {MIN_ROWS}"
    elif events < MIN_EVENTS:
        verdict, why = UNCLEAR, "what it counts is too rare to judge from this many rows"
    else:
        # Negated for `down`, and sorted again, so that larger is always better.
        groups = [(sorted(v * sign for v in b), [v * sign for v in a]) for b, a in kept.values()]
        low, high = spread = _range(groups)
        why = f"after is better in {_effect(groups):.0%} of each person's before and after pairs"
        if low > 0.5:
            verdict = MOVED
        elif high < 0.6:
            verdict = NOT_MOVED
            why += ", so it got worse" if high < 0.5 else ""
        else:
            verdict = UNCLEAR
            why += ", which can be chance"
    change = None
    if measure == COST and before and after and median(before):
        change = round((median(after) / median(before) - 1) * 100)
        why += f"; the median changed by {change:+d}%"
    return {
        "id": hypothesis["id"],
        "verdict": verdict,
        "why": why,
        "before": _side(before, measure),
        "after": _side(after, measure),
        "change_percent": change,
        "people": len(kept),
        "range": [round(x, 2) for x in spread] if spread else None,
        "left_out": dict(left_out.most_common()),
        "shared_with": _shared_with(hypothesis, points, rows, others),
    }


def _fault(entry: dict[str, Any]) -> str | None:
    """What makes `entry` no valid hypothesis, or None."""
    if set(entry) != set(KEYS):
        return f"its fields are not {', '.join(KEYS)}"
    for key, pattern in (("id", ID), ("goal", GOAL), ("shipped_version", VERSION)):
        value = entry[key]
        if value is None and key == "shipped_version":
            continue
        if not isinstance(value, str) or not re.fullmatch(pattern, value):
            return f"{key} {value!r} does not match {pattern}"
    if not isinstance(entry["change"], str) or not entry["change"].strip():
        return "change is empty"
    for key, allowed in (("measure", MEASURES), ("direction", tuple(Direction))):
        if entry[key] not in allowed:
            return f"{key} {entry[key]!r} is none of {', '.join(allowed)}"
    if entry["shipped_version"] and entry["shipped_on"]:
        return "it has both shipped_version and shipped_on: set the wrong one to null"
    if entry["shipped_on"] is not None:
        try:
            date.fromisoformat(entry["shipped_on"])
        except (TypeError, ValueError):
            return f"shipped_on {entry['shipped_on']!r} is not a date"
    if entry["closed"] is not None and not (
        isinstance(entry["closed"], dict) and set(entry["closed"]) == {*CLOSED_KEYS}
    ):
        return f"closed is neither null nor {', '.join(CLOSED_KEYS)}"
    return None


def _release(label: str) -> tuple[int, ...] | None:
    """A plain release number as a comparable tuple; None for a checkout or an unknown version."""
    return tuple(int(x) for x in label.split(".")) if re.fullmatch(VERSION, label) else None


def _at_or_above(labels: Iterable[str], version: str) -> bool:
    """Whether every one of `labels`, and there is one, is a plain release at or above `version`."""
    shipped, found = _release(version), [_release(x) for x in labels]
    return shipped is not None and bool(found) and all(x is not None and x >= shipped for x in found)


def _ship_points(hypothesis: dict[str, Any], rows: list[Row]) -> dict[str, datetime]:
    """Per named person, when the change reached them: its date, or their own first row wholly on its version."""
    if day := hypothesis["shipped_on"]:
        at = datetime.combine(date.fromisoformat(day), time.min, UTC)
        return {r.person: at for r in rows if r.person}
    points: dict[str, datetime] = {}
    for r in rows if hypothesis["shipped_version"] else ():
        if r.person and r.at and _at_or_above(r.labels or (), hypothesis["shipped_version"]):
            points[r.person] = min(r.at, points.get(r.person, r.at))
    return points


def _place(row: Row, hypothesis: dict[str, Any], ship: datetime | None) -> tuple[int, float] | str:
    """`(0, value)` for a before-row, `(1, value)` for an after-row, or the reason `row` is neither."""
    is_pr = hypothesis["measure"] in PR_MEASURES
    if row.person is None:
        return "no stable name"
    if row.labels == ():
        return "no Shipyard"
    if row.at is None or (is_pr and row.read_at is None):
        return "no date"
    is_after = ship is not None and row.at >= ship
    if version := hypothesis["shipped_version"]:
        labels = row.labels or ("unknown",)
        # Only a before-row's first label counts: a slow PR can meet the new version later, and leaving it out would
        # take slow PRs from that side alone.
        older = _release(labels[0]) is not None and not _at_or_above(labels[:1], version)
        if not (_at_or_above(labels, version) if is_after else older):
            unclear = [x for x in labels if _release(x) is None]
            return "no version" if "unknown" in unclear else "a checkout" if unclear else "mixed versions"
    if ship is None:
        return ONE_SIDE
    if abs(row.at - ship) > SPAN:
        return "outside the span"
    if is_pr and ship - FOLLOW_UP < row.at < ship:
        return "near the ship point"
    value = _pr_value(row, hypothesis["measure"]) if is_pr else row.numbers.get(hypothesis["measure"])
    if isinstance(value, str):
        return value
    return "no number" if value is None else (int(is_after), value)


def _pr_value(row: Row, measure: str) -> float | str | None:
    """A PR's number `FOLLOW_UP` after it was created, or the reason it has none."""
    assert row.at and row.read_at
    limit, hours = FOLLOW_UP / timedelta(hours=1), row.numbers.get(HOURS)
    if row.at + FOLLOW_UP > row.read_at:
        return "too recent"
    if not row.state or (row.state == "MERGED" and hours is None):
        return "no number"
    in_time = row.state == "MERGED" and hours is not None and hours <= limit
    if measure != HOURS:
        return row.numbers.get(measure) if in_time else "not merged in time"
    if row.state == "CLOSED":
        if row.closed_at is None:
            return "no date"
        if row.closed_at - row.at <= FOLLOW_UP:
            return "not merged in time"
    return hours if in_time else limit


def _effect(groups: list[tuple[list[float], list[float]]]) -> float:
    """The share of (before, after) pairs within a person where after is larger, ties half; each before is sorted."""
    better = sum(bisect_left(b, x) + bisect_right(b, x) for b, a in groups for x in a) / 2
    return better / sum(len(b) * len(a) for b, a in groups)


def _range(groups: list[tuple[list[float], list[float]]]) -> tuple[float, float]:
    """The 5th and 95th percentile of `_effect` over resamples within each person and side, the same on every run."""
    rng = random.Random(0)
    found = sorted(
        _effect([(sorted(rng.choices(b, k=len(b))), rng.choices(a, k=len(a))) for b, a in groups])
        for _ in range(RESAMPLES)
    )
    cut = RESAMPLES // 20
    return found[cut], found[-cut - 1]


def _side(values: list[float], measure: str) -> dict[str, Any]:
    return {"n": len(values), "median": round(median(values), 2) if values and measure != COST else None}


def _shared_with(
    hypothesis: dict[str, Any], points: dict[str, datetime], rows: list[Row], others: Iterable[dict[str, Any]]
) -> list[str]:
    if not points:
        return []
    found = []
    for o in others:
        if o["id"] != hypothesis["id"] and o["measure"] == hypothesis["measure"]:
            theirs = _ship_points(o, rows)
            if theirs and abs(min(theirs.values()) - min(points.values())) <= SPAN:
                found.append(o["id"])
    return found
