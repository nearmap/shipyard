"""What the next entry of a report ledger takes over from the thread, what it only names, and what it says nothing of.

Each case is a thread, one line an entry: who wrote it, on what, what it decided and what was done to it since.
"""

from __future__ import annotations

from collections.abc import Callable
import itertools
import json
from typing import Any

import pytest

from sy_tools import records, report_ledger
from sy_tools.tests.test_report_ledger import FIRST

MARKER = "<REDACTED:SY_TEST_LEDGER_TOKEN>"
PLAIN, CUT = "log in with old-horse-1", f"log in with {MARKER}"


def entry(id: str, *decided: str, on: str | None = None, seen: str = "", edited: bool | None = False) -> dict[str, Any]:
    """An entry of this version, built on `on`, that knew of each entry in `seen` too."""
    body = {"follows": on, "also_seen": seen.split()}
    made = records.new_record(
        records.draft({"kind": "report", "fields": body}, str),
        on="PROJ-1",
        write=f"w-{id}",
        program="1.65.0",
        for_=None,
        approved_at="",
    )
    return _comment(id, records.compose(made, "Why.", _state(decided)), edited)


def old(id: str, *decided: str, edited: bool | None = False) -> dict[str, Any]:
    """An entry of the last release, which says nothing of what it was built on."""
    return _comment(id, records.Halves("# Report ledger\n\nWhy.", _state(decided)), edited)


def damaged(id: str, *decided: str) -> dict[str, Any]:
    """As `old`, and a person's edit broke its data."""
    made = old(id, *decided, edited=True)
    return {**made, "body": made["body"].replace('"decisions":', '"decisions')}


def _state(decided: tuple[str, ...]) -> str:
    decisions = [{"decision": name, "why": "w"} for name in decided]
    return f"```json\n{json.dumps({'schema': 'shipyard.report_ledger.v1', **FIRST, 'decisions': decisions})}\n```"


def _comment(id: str, halves: records.Halves, edited: bool | None) -> dict[str, Any]:
    created = f"2026-01-02T03:{int(id):02}:00Z"
    return {
        "id": id,
        "url": f"#{id}",
        "author": "Ana",
        "created": created,
        "edited": edited,
        "body": "\n\n".join(halves),
    }


def result(thread: list[dict[str, Any]], clean: Callable[[str], str] = str) -> tuple[list[str], str, str, str]:
    """The decisions of the next entry, then the entries that are taken over from, cut after, and only named."""
    base = report_ledger.base(thread, clean)
    assert base.stored
    named = report_ledger.lacking(base, base.stored)
    ids = [" ".join(one["id"] for one in some) for some in (base.missed, base.cut, named)]
    return [one.decision for one in base.stored.decisions], ids[0], ids[1], ids[2]


NONE = "# Report ledger\n\nA person's own."
CASES: dict[str, tuple[list[dict[str, Any]], tuple[list[str], str, str, str]]] = {
    "one after the other": ([entry("1", "a"), entry("2", "a", "b", on="1")], (["a", "b"], "", "", "")),
    "two machines at once": (
        [entry("1", "a"), entry("2", "a", "b", on="1"), entry("3", "a", "c", on="1")],
        (["a", "c", "b"], "2", "", ""),
    ),
    "the same, healed": (
        [
            entry("1", "a"),
            entry("2", "a", "b", on="1"),
            entry("3", "a", "c", on="1"),
            entry("4", "a", "c", "b", on="3", seen="2"),
        ],
        (["a", "c", "b"], "", "", ""),
    ),
    "healed, then taken out": (
        [
            entry("1", "a"),
            entry("2", "a", "b", on="1"),
            entry("3", "a", on="1"),
            entry("4", "a", on="3", seen="2", edited=True),
        ],
        (["a"], "", "", "2"),
    ),
    "healed, then taken out, then said": (
        [
            entry("1", "a"),
            entry("2", "a", "b", on="1"),
            entry("3", "a", on="1"),
            entry("4", "a", on="3", seen="2", edited=True),
            entry("5", "a", on="4"),
        ],
        (["a"], "", "", ""),
    ),
    "taken out of the newest": ([entry("1", "a"), entry("2", on="1", edited=True)], ([], "", "", "1")),
    "taken out, and it is not known whether": ([entry("1", "a"), entry("2", on="1", edited=None)], ([], "", "", "1")),
    "taken out, then the last release": (
        [entry("1", "a"), entry("2", on="1", edited=True), old("3")],
        ([], "", "", "1"),
    ),
    "taken out and a fork that still has it": (
        [entry("1", "a"), entry("2", on="1", edited=True), entry("3", on="2"), old("5", "a", "b"), entry("6", on="3")],
        # "5" does not say what it was built on. It can have `b` from "2", and then a person took that out too.
        ([], "5", "", "5"),
    ),
    "taken out of an older one alone, and a fork": (
        [entry("1", edited=True), entry("2", "a", "b", on="1"), entry("3", on="1")],
        ([], "2", "", "2"),
    ),
    "taken out of one that had it from an entry that is gone, and still in a fork": (
        [entry("1"), entry("3", "a", "b", on="1"), entry("4", on="1", seen="2", edited=True), entry("5", on="4")],
        ([], "3", "", "3"),
    ),
    "taken out of the last entry of a fork": (
        [entry("1"), entry("2", "a", "b", on="1"), entry("3", "a", on="2", edited=True), entry("4", on="1")],
        (["a"], "2 3", "", "2"),
    ),
    "taken out of the newest and of the one before it": (
        [entry("1", "a"), entry("2", on="1", edited=True), entry("3", on="2", edited=True)],
        ([], "", "", "1"),
    ),
    "redacted in one that led to the newest, in plain beside it": (
        [entry("1"), entry("2", CUT, on="1", edited=True), entry("3", PLAIN, on="2"), entry("4", on="1"), old("5")],
        ([CUT], "3", "", ""),
    ),
    "taken out, and in a fork it is redacted": (
        [entry("1", PLAIN), entry("2", CUT, on="1"), entry("3", on="1", edited=True)],
        ([], "2", "", "1 2"),
    ),
    "left out on purpose, on a tracker that tells of no edit": (
        [entry("1", "a"), entry("2", "b", on="1", edited=True), entry("3", "b", on="2", seen="1", edited=None)],
        (["b"], "", "", ""),
    ),
    "the last release beside ours": (
        [entry("1", "a"), entry("2", "a", "b", on="1"), old("3", "a", "c")],
        (["a", "c", "b"], "2", "", ""),
    ),
    "ours beside the last release": (
        [entry("1", "a"), old("2", "a", "c"), entry("3", "a", "b", on="1")],
        (["a", "b", "c"], "2", "", ""),
    ),
    "the last release alone, on two machines": (
        [old("1", "a"), old("2", "a", "b"), old("3", "a", "c")],
        (["a", "c", "b"], "2", "", ""),
    ),
    "the last release, and an edit between": ([old("1", "a", "b", edited=True), old("2", "a")], (["a"], "", "", "1")),
    "redacted by ours": ([entry("1", PLAIN), entry("2", CUT, on="1")], ([CUT], "", "", "")),
    "redacted by the last release": ([entry("1", PLAIN), old("2", CUT)], ([CUT], "", "", "")),
    "a fork that has it redacted": (
        [entry("1", PLAIN), entry("2", CUT, on="1"), entry("3", PLAIN, on="1")],
        ([CUT], "2", "2", ""),
    ),
    "a fork that has it in plain": (
        [entry("1", PLAIN), entry("2", PLAIN, on="1"), entry("3", CUT, on="1")],
        ([CUT], "2", "", ""),
    ),
    "two forks with the two forms": (
        [entry("1"), entry("2", PLAIN, on="1"), entry("3", CUT, on="1"), entry("4", on="1")],
        ([CUT], "2 3", "", ""),
    ),
    "the base is gone": ([entry("1", "a"), entry("3", "a", "b", on="2")], (["a", "b"], "", "", "")),
    "the base is gone, and a decision with it": ([entry("1", "a"), entry("3", "b", on="2")], (["b"], "", "", "1")),
    "a late one from before the base": (
        [entry("1", "a"), entry("2", "a", "late", on="1"), entry("3", "a", on="1"), entry("4", "a", on="3")],
        (["a", "late"], "2", "", ""),
    ),
    "taken out of one that is gone now, and the last release came after it": (
        [entry("1"), entry("2", "a", on="1"), old("4"), entry("5", on="4", seen="3")],
        # Nothing shows what "3" was: it can have followed "2", and then a person took `a` out of it.
        ([], "2", "", "2"),
    ),
    "redacted, and another with the same reason": (
        [entry("1"), entry("2", f"use {MARKER}", on="1"), entry("3", "use only site 4", on="1")],
        (["use only site 4"], "2", "", "2"),
    ),
    "one with the same reason, and redacted": (
        [entry("1"), entry("2", "use only site 4", on="1"), entry("3", f"use {MARKER}", on="1")],
        ([f"use {MARKER}"], "2", "", "2"),
    ),
    "two that it can be, and redacted": (
        [
            entry("1"),
            entry("2", f"use {MARKER}", on="1"),
            entry("3", "use only site 4", "use k3y-9-zz", on="1"),
        ],
        # It can be either of them, and code must not put it in the place of the wrong one.
        (["use only site 4", "use k3y-9-zz"], "2", "", "2"),
    ),
    "words that a person took out, and redacted in a fork": (
        [
            entry("1", "use only site 4"),
            entry("2", on="1", edited=True),
            entry("3", f"use {MARKER}", on="1", edited=True),
            entry("4", on="2"),
        ],
        ([], "3", "", "3"),
    ),
    "redacted in one fork, another with the same reason in the other": (
        [
            entry("1"),
            entry("2", f"use {MARKER}", on="1"),
            entry("3", "use only site 4", on="1"),
            entry("4", on="1"),
        ],
        ([f"use {MARKER}"], "2 3", "", "3"),
    ),
    "taken out, and one that it can be was left": (
        [
            entry("1"),
            entry("2", f"use {MARKER}", on="1"),
            entry("3", "use only site 4", on="2", edited=True),
            entry("4", on="1"),
        ],
        ([], "2 3", "", "2 3"),
    ),
    "a short value with the same reason, and redacted": (
        [entry("1"), entry("2", "use FR-12", on="1"), entry("3", f"use {MARKER}", on="1")],
        ([f"use {MARKER}"], "2", "", "2"),
    ),
    "a fork whose data is damaged": (
        [entry("1", "a"), damaged("2", "a", "b"), entry("3", "a", on="1")],
        (["a"], "", "", ""),
    ),
    "a marker alone says too little": (
        [entry("1", "a"), entry("2", MARKER, on="1", edited=True)],
        ([MARKER], "", "", "1"),
    ),
}


@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize("newest_first", [False, True])
def test_each_order_takes_over_what_was_surely_missed_and_names_the_rest(case, newest_first):
    thread, says = CASES[case]
    assert result(thread[::-1] if newest_first else thread) == says


@pytest.mark.parametrize("release", list(itertools.product([False, True], repeat=3)))
@pytest.mark.parametrize("edited", [None, 1, 2, 3])
def test_no_decision_comes_back_and_none_goes_without_a_word(release, edited):
    """Four entries, three of either release, one after the other; a person takes `a` out of one of them."""
    thread, had = [entry("0", "a")], True
    for at, by_the_release in enumerate(release, 1):
        had = had and at != edited
        decided, touched = (["a"] if had else []), at == edited
        seen = " ".join(report_ledger.base(thread, str).also_seen)
        ours = entry(str(at), *decided, on=str(at - 1), seen=seen, edited=touched)
        thread.append(old(str(at), *decided, edited=touched) if by_the_release else ours)
        decisions, _, _, named = result(thread)
        if not had:
            assert decisions == [], "it came back"
        if touched:
            assert named, "it went without a word"


def test_an_entry_whose_data_is_damaged_is_told_of_until_a_later_one_knows_it():
    thread = [entry("1", "a"), damaged("2", "a", "b"), entry("3", "a", on="1")]
    base = report_ledger.base(thread, str)
    assert list(base.unread) == [thread[1]] and not base.missed
    thread.append(entry("4", "a", on="3", seen=" ".join(base.also_seen)))
    assert not report_ledger.base(thread, str).unread


def test_a_state_that_was_given_anew_names_what_it_lacks_and_takes_nothing():
    thread = [entry("1", "a", "b"), _comment("2", records.Halves(NONE, ""), False)]
    base = report_ledger.base(thread, str)
    assert base.stored is None and base.also_seen == ["1"] and base.last_whole is thread[0]
    given = report_ledger.ReportLedgerV1.model_validate(
        {"schema": "shipyard.report_ledger.v1", **FIRST, "decisions": []}
    )
    assert report_ledger.lacking(base, given) == [thread[0]]
    given.decisions = [report_ledger.Decision(decision=name, why="w") for name in ("b", "a")]
    assert report_ledger.lacking(base, given) == []
