"""The hypothesis record, and the verdict `check` gives from one person's rows before and after a change shipped."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
from typing import Any

import pytest

from sy_tools import retro_hypotheses as rh
from sy_tools.retro_hypotheses import MOVED, NOT_MOVED, UNCLEAR, Row, check

SHIP = datetime(2026, 11, 1, tzinfo=UTC)
LATE = datetime(2027, 6, 1, tzinfo=UTC)
OLD, NEW = ("1.60.0",), ("1.68.0",)
CHANGE = {"id": "fewer-rounds", "change": "review once", "goal": "P5", "measure": "review_rounds", "direction": "down"}


def _hypothesis(**fields: object) -> dict:
    return {**dict.fromkeys(rh.KEYS), **CHANGE, "shipped_version": "1.68.0", **fields}


def _pr(days: float, value: float | None, labels: tuple[str, ...] | None = None, **kw: object) -> Row:
    """A PR created `days` from the ship point and merged in a day, on the version of its side."""
    measure = str(kw.pop("measure", "review_rounds"))
    fields: dict[str, Any] = {
        "person": "ada",
        "at": SHIP + timedelta(days=days),
        "read_at": LATE,
        "labels": (OLD if days < 0 else NEW) if labels is None else labels,
        "numbers": {"hours_to_merge": 24.0, measure: value},
        "state": "MERGED",
        **kw,
    }
    return Row(**fields)


def _both(before: list[float], after: list[float], **kw: Any) -> list[Row]:
    """Before-rows from ten days before the ship point back, and after-rows from it on."""
    return [_pr(-10 - i, v, **kw) for i, v in enumerate(before)] + [_pr(i, v, **kw) for i, v in enumerate(after)]


MIXED = [1.0, 2, 3, 4, 2, 3, 1, 4, 2, 3]
WORKED = _both([4.0, 5, 6, 4, 5, 6, 4, 5, 6, 4], [1.0, 2, 1, 2, 1, 2, 1, 2, 1, 2])


@pytest.mark.parametrize(
    ("before", "after", "verdict", "says"),
    [
        ([4.0, 5, 6, 4, 5, 6, 4, 5], [1.0, 2, 1, 2, 1, 2, 1, 2], MOVED, "100% of"),
        ([1.0, 2, 3, 2, 1, 2, 3, 2], [4.0, 5, 6, 4, 5, 6, 4, 5], NOT_MOVED, "got worse"),
        (MIXED * 8, MIXED * 8, NOT_MOVED, "50% of"),
        (MIXED, MIXED, UNCLEAR, "can be chance"),
        ([5.0], [1.0] * 20, UNCLEAR, "1 rows before"),
        ([5.0] * 20, [1.0] * 7, UNCLEAR, "7 after"),
        ([0.0] * 19 + [1], [0.0] * 20, UNCLEAR, "too rare"),
        ([0.0] * 20, [0.0] * 20, UNCLEAR, "too rare"),
    ],
)
def test_a_verdict_needs_enough_rows_and_a_range_clear_of_chance(before, after, verdict, says):
    days = [_pr(-10 - i / 4, v) for i, v in enumerate(before)] + [_pr(i / 4, v) for i, v in enumerate(after)]
    found = check(_hypothesis(), days)
    assert (found["verdict"], found["before"]["n"], found["after"]["n"]) == (verdict, len(before), len(after)), found
    assert says in found["why"], found


def test_a_measure_that_should_rise_is_judged_the_other_way_round():
    assert check(_hypothesis(direction="up"), WORKED)["verdict"] == NOT_MOVED
    flipped = [_pr(-10 - i, 1.0 + i % 2) for i in range(10)] + [_pr(i, 5.0 + i % 2) for i in range(10)]
    assert check(_hypothesis(direction="up"), flipped)["verdict"] == MOVED


@pytest.mark.parametrize(
    ("fields", "why"),
    [
        ({"shipped_version": None}, "it has not shipped"),
        ({"measure": "none"}, "no number covers it"),
    ],
)
def test_an_unshipped_change_and_one_that_no_number_covers_get_no_verdict(fields, why):
    found = check(_hypothesis(**fields), WORKED)
    assert (found["verdict"], found["why"], found["range"]) == (UNCLEAR, why, None), found


ODD_ROWS = {
    "no version": _pr(5, 99, ("unknown",)),
    "mixed versions": _pr(5, 99, ("1.60.0", "1.68.0")),
    "a checkout": _pr(5, 99, ("1.68.0+1a2b3c4d",)),
    "no Shipyard": _pr(5, 99, labels=()),
    "no date": _pr(5, 99, at=None),
    "no number": _pr(5, None),
    "too recent": _pr(5, 99, read_at=SHIP + timedelta(days=7)),
    "not merged in time": _pr(5, 99, numbers={"hours_to_merge": 73.0, "review_rounds": 99}),
    "outside the span": _pr(61, 99),
    "near the ship point": _pr(-2, 99),
    "no stable name": _pr(5, 99, person=None),
    rh.ONE_SIDE: _pr(-20, 99, person="bo"),
}


@pytest.mark.parametrize("reason", ODD_ROWS)
def test_a_row_that_cannot_be_compared_changes_no_verdict_and_is_counted_by_its_reason(reason):
    clean = check(_hypothesis(), WORKED)
    found = check(_hypothesis(), [*WORKED, *[ODD_ROWS[reason]] * 30])
    assert clean["verdict"] == MOVED and clean["left_out"] == {}, clean
    assert found == {**clean, "left_out": {reason: 30}}, found


def test_a_before_pr_keeps_its_side_when_it_met_the_new_version_later():
    """Dropping it would take slow PRs from the before side only."""
    resumed = _pr(-10, 5, ("1.60.0", "1.68.0"))
    assert check(_hypothesis(), [*WORKED, resumed])["before"]["n"] == 11
    assert check(_hypothesis(), [*WORKED, _pr(-10, 5, ("1.68.0", "1.60.0"))])["left_out"] == {"mixed versions": 1}


def test_a_date_hypothesis_needs_no_version_but_leaves_out_work_without_shipyard():
    dated = _hypothesis(shipped_version=None, shipped_on="2026-11-01")
    rows = [replace(r, labels=("unknown",)) for r in WORKED]
    assert check(dated, rows)["verdict"] == MOVED
    assert check(dated, [replace(r, labels=()) for r in WORKED])["left_out"] == {"no Shipyard": 20}


def test_a_shift_in_who_did_the_work_is_not_a_move():
    """Ada's PRs always need five or six rounds and Bo's one or two; after the ship point Bo does most of them."""

    def rows(person: str, low: float, before: int, after: int) -> list[Row]:
        return _both([low + i % 2 for i in range(before)], [low + i % 2 for i in range(after)], person=person)

    found = check(_hypothesis(), [*rows("ada", 5, 20, 4), *rows("bo", 1, 4, 20)])
    assert (found["before"]["median"], found["after"]["median"]) == (5, 2), "pooled, it looks like a move"
    assert found["verdict"] != MOVED and "50% of" in found["why"] and found["people"] == 2, found


@pytest.mark.parametrize("shipped", [{}, {"shipped_version": None, "shipped_on": "2026-11-01"}])
@pytest.mark.parametrize("measure", ["hours_to_merge", "review_rounds"])
def test_slow_and_open_prs_on_both_sides_do_not_make_a_change(measure, shipped):
    """The same work on both sides. What differs is how long each PR was watched: the before ones to their merge."""
    hours = [4.0, 20, 48, 30, 10, 60, 24, 36, 12, 50]

    def side(start: int, watched: bool) -> list[Row]:
        quick = [_pr(start + i, 1 + i % 3, numbers={"hours_to_merge": h, "review_rounds": 1 + i % 3})
                 for i, h in enumerate(hours)]  # fmt: skip
        late = {"hours_to_merge": 400.0 if watched else None, "review_rounds": 9 if watched else 0}
        slow = [_pr(start + i, 9, numbers=late, state="MERGED" if watched else "OPEN") for i in range(5)]
        shut = _pr(start, 9, numbers={}, state="CLOSED", closed_at=SHIP + timedelta(days=start + 30))
        return [*quick, *slow, shut if watched else replace(shut, state="OPEN", closed_at=None)]

    found = check(_hypothesis(measure=measure, **shipped), [*side(-20, True), *side(0, False)])
    assert found["verdict"] == UNCLEAR and "50% of" in found["why"], found
    counted = 16 if measure == "hours_to_merge" else 10
    assert (found["before"]["n"], found["after"]["n"]) == (counted, counted), found
    assert found["before"]["median"] == found["after"]["median"], found


def test_hours_to_merge_ranks_an_open_pr_slowest_and_leaves_out_one_closed_at_once():
    def pr(state: str, closed_after: float | None) -> Row:
        closed = None if closed_after is None else SHIP + timedelta(days=5 + closed_after)
        return _pr(5, None, numbers={}, state=state, closed_at=closed)

    rows = [_pr(-10 - i, 10.0 + i, measure="hours_to_merge") for i in range(8)]
    found = check(_hypothesis(measure="hours_to_merge"), [*rows, pr("OPEN", None), pr("CLOSED", 9), pr("CLOSED", 1)])
    assert (found["after"], found["left_out"]) == ({"n": 2, "median": 72}, {"not merged in time": 1}), found


def test_sessions_are_judged_by_the_same_rule_without_a_pr_follow_up():
    def session(days: float, value: float) -> Row:
        return _pr(days, value, measure="tool_errors", state="", read_at=SHIP + timedelta(days=days, hours=1))

    rows = [*(session(-1 - i, 4 + i % 3) for i in range(9)), *(session(i, i % 2) for i in range(9))]
    found = check(_hypothesis(measure="tool_errors"), rows)
    assert (found["verdict"], found["left_out"]) == (MOVED, {}), found
    quiet = [*(session(-1 - i, i == 0) for i in range(9)), *(session(i, 0) for i in range(9))]
    assert check(_hypothesis(measure="tool_errors"), quiet)["verdict"] == UNCLEAR, "one error is too rare to judge"


def test_a_cost_shows_a_percentage_and_no_amount():
    rows = _both([400.25] * 5 + [410.25] * 5, [200.25] * 10, measure="cost_usd")
    found = check(_hypothesis(measure="cost_usd"), rows)
    assert (found["verdict"], found["change_percent"]) == (MOVED, -51), found
    assert found["before"]["median"] is None and found["after"]["median"] is None, found
    assert "0.25" not in json.dumps(found), found


def test_changes_shipped_near_each_other_with_one_measure_name_each_other():
    near, far = ({"shipped_version": None, "shipped_on": day} for day in ("2026-12-20", "2027-02-01"))
    others = [
        _hypothesis(),
        _hypothesis(id="near", **near),
        _hypothesis(id="far", **far),
        _hypothesis(id="other-measure", measure="gate_rounds", **near),
        _hypothesis(id="unshipped", shipped_version=None),
    ]
    assert check(_hypothesis(), WORKED, others)["shared_with"] == ["near"]


def test_the_record_keeps_an_entry_and_an_update_changes_only_what_it_names(tmp_path: Path):
    assert rh.load(tmp_path) == []
    rh.save(tmp_path, rh.merge([], [CHANGE]))
    entries = rh.merge(rh.load(tmp_path), [{"id": "fewer-rounds", "shipped_version": "1.68.0"}])
    assert entries == [_hypothesis()], entries
    entries = rh.merge(entries, [{"id": "fewer-rounds", "shipped_version": None, "shipped_on": "2026-11-02"}])
    assert entries == [_hypothesis(shipped_version=None, shipped_on="2026-11-02")], entries


CLOSED = {"on": "2026-12-01", "verdict": MOVED, "why": "w", "before": {}, "after": {}}


@pytest.mark.parametrize(
    ("entries", "update", "match"),
    [
        ([], {"id": "x", "change": "c"}, "'x' is new and needs goal, measure, direction"),
        ([], {**CHANGE, "measure": "reworked"}, "measure 'reworked' is none of"),
        ([], {**CHANGE, "goal": "speed"}, "goal 'speed'"),
        ([], {**CHANGE, "change": " "}, "change is empty"),
        ([], {**CHANGE, "shipped_version": "1.68.0+1a2b3c4d"}, "shipped_version"),
        ([], {**CHANGE, "shipped_on": "soon"}, "'soon' is not a date"),
        ([_hypothesis()], {"id": "fewer-rounds", "shipped_on": "2026-11-02"}, "both shipped_version and shipped_on"),
        ([_hypothesis(closed=CLOSED)], {"id": "fewer-rounds", "goal": "P4"}, "'fewer-rounds' is closed"),
    ],
)
def test_an_update_the_record_cannot_take_is_refused_by_name(entries, update, match):
    with pytest.raises(ValueError, match=match):
        rh.merge(entries, [update])


@pytest.mark.parametrize(
    "text",
    [
        "{not json",
        "[]",
        json.dumps({"schema": "shipyard.hypotheses.v2", "hypotheses": []}),
        json.dumps({"schema": rh.SCHEMA_ID, "hypotheses": [CHANGE]}),
        json.dumps({"schema": rh.SCHEMA_ID, "hypotheses": [_hypothesis(), _hypothesis()]}),
    ],
)
def test_a_record_it_cannot_read_raises_rather_than_reading_as_empty(tmp_path: Path, text: str):
    (tmp_path / rh.RECORD).write_text(text)
    with pytest.raises(ValueError):
        rh.load(tmp_path)
