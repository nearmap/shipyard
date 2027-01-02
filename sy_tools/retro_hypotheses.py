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
from .retro import SHARED_PR_MEASURES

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
    *SHARED_PR_MEASURES,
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
MIN_PERSON_ROWS = 3
MIN_EVENTS = 5
MAX_LATE_GAP = 0.1
RESAMPLES = 2000
NAMED = ("change", "goal", "measure", "direction")
KEYS = ("id", *NAMED, "shipped_version", "shipped_on", "closed")
CLOSED_KEYS = ("on", "verdict", "why", "before", "after")
ONE_SIDE = "rows on one side only"
LATE_WORK = "worked on after 3 days"
FEW_ROWS = f"under {MIN_PERSON_ROWS} rows on a side"


class Direction(StrEnum):
    """Which way the measure goes when the change works."""

    DOWN = "down"
    UP = "up"


@dataclass(frozen=True)
class Row:
    """One PR, or one Shipyard session, as the newest retro that holds it read it.

    `person` is None for an anonymous retro, which no later one can be matched to. `labels` are the Shipyard versions it
    ran, oldest first: empty for no Shipyard, None when nobody recorded them. `worked_until` is when a PR's linked chats
    last did anything.
    """

    person: str | None
    at: datetime | None
    read_at: datetime | None
    labels: tuple[str, ...] | None
    numbers: Mapping[str, float | None]
    state: str = ""
    closed_at: datetime | None = None
    worked_until: datetime | None = None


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
    `after` are `{n, median}` over the `people` who have `MIN_PERSON_ROWS` rows on both sides. The effect is the share
    of (before, after) pairs within one person where after is better, ties half; `range` is its 5th and 95th percentile
    over resamples. `not moved` needs a range below a cut that falls with the largest effect these before-rows allow, or
    for `up` with the share of rows that are not 0. Neither verdict is given when the shares of PRs left out as
    `LATE_WORK` differ between the sides by more than `MAX_LATE_GAP`: the older side was watched longer.
    For a cost, `change_percent` stands in for both medians, so that no amount is shown. `left_out` counts every other
    row by reason. `shared_with` names each of `others` with the same measure that shipped within `SPAN` of this one.
    """
    measure, sign = hypothesis["measure"], 1 if hypothesis["direction"] == Direction.UP else -1
    shipped = bool(hypothesis["shipped_version"] or hypothesis["shipped_on"])
    points = _ship_points(hypothesis, rows)
    sides: dict[str, tuple[list[float], list[float]]] = {}
    left_out: Counter[str] = Counter()
    late: Counter[tuple[str | None, bool]] = Counter()
    for r in rows if shipped else ():
        ship = points.get(r.person) if r.person else None
        placed = _place(r, hypothesis, ship)
        if isinstance(placed, str) or r.person is None:
            left_out[str(placed)] += 1
            if placed == LATE_WORK and r.at and ship:
                late[r.person, r.at >= ship] += 1
        else:
            sides.setdefault(r.person, ([], []))[placed[0]].append(placed[1])
    kept: dict[str, tuple[list[float], list[float]]] = {}
    for person, (b, a) in sorted(sides.items()):
        if min(len(b), len(a)) >= MIN_PERSON_ROWS:
            kept[person] = (sorted(b), sorted(a))
        else:
            left_out[FEW_ROWS if b and a else ONE_SIDE] += len(b) + len(a)
    before = [v for b, _ in kept.values() for v in b]
    after = [v for _, a in kept.values() for v in a]
    nonzero = [sum(v != 0 for v in side) / (len(side) or 1) for side in (before, after)]
    # How many rows each side would hold that are not 0, at the other side's rate.
    events = max(nonzero[0] * len(after), nonzero[1] * len(before))
    late_shares = [
        (n := sum(late[p, is_after] for p in kept)) / (n + len(side) or 1)
        for is_after, side in ((False, before), (True, after))
    ]
    spread = None
    if not shipped:
        verdict, why = UNCLEAR, "it has not shipped"
    elif measure == NO_MEASURE:
        verdict, why = UNCLEAR, "no number covers it"
    elif min(len(before), len(after)) < MIN_ROWS:
        verdict, why = UNCLEAR, f"{len(before)} rows before and {len(after)} after, and each side needs {MIN_ROWS}"
    elif events < MIN_EVENTS:
        verdict, why = UNCLEAR, "what it counts is too rare to judge from this many rows"
    elif abs(late_shares[0] - late_shares[1]) > MAX_LATE_GAP:
        verdict, why = UNCLEAR, "more PRs on one side were worked on after 3 days"
    else:
        # Negated for `down`, and sorted again, so that larger is always better.
        groups = [(sorted(v * sign for v in b), [v * sign for v in a]) for b, a in kept.values()]
        low, high = spread = _range(groups)
        # A rare count is mostly 0 on both sides, so even ending or doubling it gives an effect near one half.
        reach = 0.5 + 0.5 * max(nonzero) if sign > 0 else _effect([(b, [0.0] * len(a)) for b, a in groups])
        why = f"after is better in {_effect(groups):.0%} of each person's before and after pairs"
        if low > 0.5:
            verdict = MOVED
        elif high < 0.5 + 0.2 * (reach - 0.5):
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


def _has_change(labels: Iterable[str], version: str) -> bool | None:
    """True when every label is a plain release at or above `version`, False when every one is below it, else None."""
    shipped, found = _release(version), {_release(x) for x in labels}
    if shipped is None or None in found:
        return None
    sides = {x >= shipped for x in found if x is not None}
    return sides.pop() if len(sides) == 1 else None


def _ship_points(hypothesis: dict[str, Any], rows: list[Row]) -> dict[str, datetime]:
    """Per named person, when the change reached them: its date, or one of their own rows wholly on its version.

    That row is the one that leaves the fewest rows on the wrong side of it, the earliest on a tie, so that one late or
    misdated row does not move it.
    """
    if day := hypothesis["shipped_on"]:
        at = datetime.combine(date.fromisoformat(day), time.min, UTC)
        return {r.person: at for r in rows if r.person}
    dates: dict[str, tuple[list[datetime], list[datetime]]] = {}
    for r in rows if hypothesis["shipped_version"] else ():
        has = _has_change(r.labels or (), hypothesis["shipped_version"])
        if r.person and r.at and has is not None:
            dates.setdefault(r.person, ([], []))[has].append(r.at)
    points: dict[str, datetime] = {}
    for person, (older, newer) in dates.items():
        older.sort()
        newer.sort()
        if newer:
            points[person] = min(newer, key=lambda at: len(older) - bisect_left(older, at) + bisect_left(newer, at))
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
        # Only a before-PR's first label counts: a slow PR can meet the new version later, and leaving it out would
        # take slow PRs from that side alone. A session's numbers would mix both versions, so all its labels count.
        if _has_change(labels[:1] if is_pr and not is_after else labels, version) is not is_after:
            unclear = [x for x in labels if _release(x) is None]
            if unclear:
                return "no version" if "unknown" in unclear else "a checkout"
            mixed = _has_change(labels, version) is None
            return "mixed versions" if mixed else "a version from the other side of the ship point"
    if ship is None:
        return ONE_SIDE
    if abs(row.at - ship) > SPAN:
        return "outside the span"
    if is_pr and timedelta(0) < ship - row.at < FOLLOW_UP:
        return "near the ship point"
    value = _pr_value(row, hypothesis["measure"]) if is_pr else row.numbers.get(hypothesis["measure"])
    if isinstance(value, str):
        return value
    return "no number" if value is None else (int(is_after), value)


def _pr_value(row: Row, measure: str) -> float | str | None:
    """A PR's number `FOLLOW_UP` after it was created, or the reason it has none."""
    assert row.at and row.read_at
    limit, hours = FOLLOW_UP / timedelta(hours=1), row.numbers.get(HOURS)
    if row.read_at - row.at < FOLLOW_UP:
        return "too recent"
    if not row.state or (row.state == "MERGED" and hours is None):
        return "no number"
    in_time = row.state == "MERGED" and hours is not None and hours <= limit
    if measure != HOURS:
        if not in_time:
            return "not merged in time"
        # These add up whole chats, so an older PR would have had longer to gather later work.
        if measure in (COST, *SHARED_PR_MEASURES):
            if row.worked_until is None:
                return "no date"
            if row.worked_until - row.at > FOLLOW_UP:
                return LATE_WORK
        return row.numbers.get(measure)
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
    """The 5th and 95th percentile of `_effect` over resamples of the people, then of each one's rows on each side.

    The same on every run.
    """
    rng = random.Random(0)
    found = sorted(
        _effect(
            [
                (sorted(rng.choices(b, k=len(b))), rng.choices(a, k=len(a)))
                for b, a in rng.choices(groups, k=len(groups))
            ]
        )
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
