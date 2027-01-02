"""GATE round and phase verbs: what they write, what they derive, and what they log as illegal."""

from __future__ import annotations

from datetime import UTC, datetime
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import threading
from typing import Any

import mcp
import pytest
import yaml

from sy_tools import gate_stop, run_state, server, ship_events
from sy_tools.state_lock import locked
from sy_tools.tests.tracker.test_mixed_versions import RELEASE, release

SEED: dict[str, Any] = {
    "phase_active": "GATE",
    "gate_rounds_total": 0,
    "gate_round_log": [],
    "ship_session_started_at": "2026-12-01T09:00:00Z",
}


def _finding(key: str, disposition: str = "accepted", impact: str = "serious") -> dict[str, Any]:
    return {
        "root_cause_key": key,
        "source": "gate",
        "kind": "build_defect",
        "disposition": disposition,
        "severity": "MED",
        "impact": impact,
    }


def _round(*findings: dict[str, Any]) -> dict[str, Any]:
    return {"reviewed_sha": "abc", "verdict": "CHANGES", "findings": list(findings)}


FIXED = "f" * 40


@pytest.fixture
def state(tmp_path: Path, monkeypatch) -> Path:
    path = tmp_path / "ship-state.yaml"
    path.write_text(yaml.safe_dump(SEED))
    monkeypatch.setattr(server.config, "get", lambda key: 3 if key == "ship.escalation.max_gate_rounds" else None)
    return path


def test_rounds_append_with_their_total_and_only_substantive_ones_spend_budget(state):
    p = str(state)
    server.ship_gate_round(p, entry=_round(_finding("a")), phase_checkpoint={"pushed": "c1"})
    server.ship_gate_round(p, human_thread_fix=False, next_round_causes=["gate-finding"], fixed_sha=FIXED)
    server.ship_gate_round(p, entry=_round(_finding("low", impact="non-breaking")), phase_checkpoint={"pushed": "c2"})
    out = server.ship_gate_round(p, human_thread_fix=False, next_round_causes=[], fixed_sha=FIXED)
    saved = yaml.safe_load(state.read_text())
    assert [e["round"] for e in saved["gate_round_log"]] == [1, 2] and saved["gate_rounds_total"] == 2
    assert saved["phase_checkpoint"] == {"pushed": "c2"}
    assert out["budget"] == {"used": 1, "cap": 3, "left": 2, "base": 0}, "a round of small fixes spends no budget"
    assert out["illegal"] == []
    before = state.read_text()
    assert server.ship_gate_round(p)["budget"] == out["budget"] and state.read_text() == before, "a read writes nothing"


def _pass(state: Path, *findings: dict[str, Any], finish: dict[str, Any] | None = None, **entry: Any) -> dict[str, Any]:
    """One whole pass over a head of its own, whose every fix is in place; what the loop reads after its finish."""
    p = str(state)
    n = server.ship_gate_round(p)["rounds_total"] + 1
    server.ship_gate_round(p, entry={**_round(*findings), "reviewed_sha": f"{n:040x}", **entry})
    given: dict[str, Any] = {"human_thread_fix": False, "next_round_causes": ["gate-finding"], "fixed_sha": FIXED}
    return server.ship_gate_round(p, **(given | (finish or {})))


WRONG = _finding("doc", impact="wrong-instruction")
SMALL = _finding("nit", impact="non-breaking")


def test_a_serious_fix_gets_a_review_a_wrong_instruction_one_last_one_and_the_rest_none(state):
    assert server.ship_gate_round(str(state))["next_review"] == "round", "nothing is reviewed yet"
    assert _pass(state, _finding("a"), WRONG, SMALL)["next_review"] == "round"
    assert _pass(state, WRONG, SMALL)["next_review"] == "terminal"
    out = _pass(state, WRONG)
    assert (out["next_review"], out["covered_sha"]) == ("none", FIXED), "no terminal pass follows a terminal one"
    assert [e["terminal_pass"] for e in yaml.safe_load(state.read_text())["gate_round_log"]] == [False, False, True]


def test_a_round_of_small_fixes_closes_the_loop_and_a_serious_finding_on_a_terminal_pass_does_not(state):
    assert _pass(state, WRONG)["next_review"] == "terminal"
    out = _pass(state, _finding("a"))
    assert (out["next_review"], out["covered_sha"]) == ("round", None)
    out = _pass(state, SMALL)
    assert (out["next_review"], out["covered_sha"]) == ("none", FIXED)


def test_a_caller_that_never_says_terminal_gets_no_two_terminal_passes_in_a_row(state):
    answers = [_pass(state, WRONG)["next_review"] for _ in range(4)]
    assert answers == ["terminal", "none", "terminal", "none"]
    stamps = [e["terminal_pass"] for e in yaml.safe_load(state.read_text())["gate_round_log"]]
    assert stamps == [False, True, False, True]


@pytest.mark.parametrize(
    ("sent", "stamp", "after"),
    [({}, True, "none"), ({"terminal_pass": False}, False, "terminal"), ({"terminal_pass": True}, True, "none")],
    ids=["left-out", "false", "true"],
)
@pytest.mark.parametrize("hooked", [False, True], ids=["entry", "gate-stop"])
def test_only_a_sent_false_takes_the_terminal_stamp_back(state, sent, stamp, after, hooked):
    _pass(state, WRONG)
    if hooked:
        _hook_opens(state, 2)
        assert server.ship_gate_round(str(state))["next_review"] == "terminal", "that pass runs again, as it was opened"
    p = str(state)
    server.ship_gate_round(p, entry={**_round(WRONG), "reviewed_sha": f"{2:040x}", **sent})
    [_, held] = yaml.safe_load(state.read_text())["gate_round_log"]
    assert held["terminal_pass"] is stamp
    out = server.ship_gate_round(p, human_thread_fix=False, next_round_causes=["gate-finding"], fixed_sha=FIXED)
    assert out["next_review"] == after


def test_a_sent_true_makes_no_pass_terminal(state):
    assert _pass(state, WRONG, terminal_pass=True)["next_review"] == "terminal"


W = {**_finding("w", impact="non-breaking"), "finding": "G1"}
WAITS = {**W, "disposition": None, "escalate": "owner-choice"}
W_ACCEPTED, W_REJECTED = ({**W, "disposition": word, "owner_ruling": True} for word in ("accepted", "rejected"))
BESIDE = {**W, "finding": "C1"}
CLOSED: dict[str, Any] = {"human_thread_fix": False, "next_round_causes": ["gate-finding"], "fixed_sha": FIXED}
REVIEWED = "a" * 40


@pytest.mark.parametrize(
    ("rows", "finish", "next_review", "covered"),
    [
        ([SMALL], {}, "none", FIXED),
        ([SMALL], {"next_round_causes": []}, "none", FIXED),
        ([SMALL], {"fixed_sha": None}, "round", None),
        ([WRONG], {"fixed_sha": None}, "round", None),
        ([WRONG], {}, "terminal", None),
        ([WRONG], {"next_round_causes": ["automated-reviewer"]}, "terminal", None),
        ([_finding("a")], {}, "round", None),
        ([], {"next_round_causes": [], "fixed_sha": None}, "none", REVIEWED),
        ([_finding("no", "rejected")], {"next_round_causes": [], "fixed_sha": None}, "none", REVIEWED),
        ([_finding("no", "rejected")], {"next_round_causes": []}, "none", REVIEWED),
        ([_finding("own", "deferred", impact="non-breaking")], {"fixed_sha": None}, "none", REVIEWED),
        ([WAITS], {}, "round", None),
        ([WAITS, {**WAITS, "root_cause_key": None}, W_REJECTED], {}, "round", None),
        ([W_REJECTED, WAITS], {}, "round", None),
        ([WAITS, W_REJECTED], {"fixed_sha": None}, "none", REVIEWED),
        ([WAITS, W_ACCEPTED], {}, "none", FIXED),
        ([WAITS, BESIDE], {}, "round", None),
        ([WAITS, {**BESIDE, "disposition": "rejected"}], {}, "round", None),
        ([WAITS, {**W_REJECTED, "owner_ruling": None}], {}, "round", None),
        ([WAITS, {**W_REJECTED, "finding": "C1"}], {}, "round", None),
        ([WAITS, {**W_REJECTED, "disposition": "escalated"}], {}, "round", None),
        ([{**WAITS, "impact": "serious"}, BESIDE, W_REJECTED], {}, "none", FIXED),
        ([_finding("odd", "fix-later", impact="non-breaking")], {"fixed_sha": None}, "round", None),
        ([_finding("no", "rejected"), _finding("no")], {}, "round", None),
        ([SMALL], {"human_thread_fix": True}, "round", None),
        *(
            ([SMALL], {"next_round_causes": [cause]}, "round", None)
            for cause in ("ci-fix", "automated-reviewer", "human-thread", "drift", "rebase", "unknown")
        ),
    ],
)
def test_what_a_finished_round_says_of_the_next_review_and_of_the_covered_head(rows, finish, next_review, covered):
    """The owner's ruling comes as a later row of the same finding with the owner's mark. A fix ordered for a declined
    finding reads as any accepted one."""
    run = {**SEED, **ship_events.record_round(SEED, {**_round(), "reviewed_sha": REVIEWED}, None, None)}
    for row in rows:
        run |= ship_events.add_findings(run, [row])
    assert (derived := ship_events.derive(run, 3))["covered_sha"] is None and derived["round_open"], derived
    run |= ship_events.finish_round(run, **{**CLOSED, **finish})
    derived = ship_events.derive(run, 3)
    assert (derived["next_review"], derived["covered_sha"]) == (next_review, covered)
    assert not derived["round_open"]


def test_before_the_finish_the_rows_alone_say_which_review_is_next():
    for rows, wanted in (([SMALL, WAITS], "none"), ([WRONG], "terminal"), ([WRONG, _finding("a")], "round")):
        run = ship_events.record_round(SEED, _round(*rows), None, None)
        assert ship_events.derive({**SEED, **run}, 3)["next_review"] == wanted


def test_a_stored_deferral_that_is_breaking_keeps_the_review_open():
    log = [{**_round(_finding("k", "deferred", impact="breaking")), **CLOSED, "round": 1}]
    derived = ship_events.derive({"gate_round_log": log}, 3)
    assert (derived["next_review"], derived["covered_sha"]) == ("round", None)


@pytest.mark.parametrize(
    ("ruling", "asked", "then", "covered"),
    [("accepted", "round", "round", None), ("rejected", "none", "none", f"{3:040x}")],
)
def test_the_owners_answer_to_a_recurrence_ends_the_question(state, ruling, asked, then, covered):
    p, row = str(state), {**_finding("k"), "finding": "G1"}
    for _ in range(2):
        _pass(state, row)
    out = server.ship_gate_round(p, entry={**_round(row), "reviewed_sha": f"{3:040x}"})
    assert out["breaking_recurrences"] == ["k"]
    answer = {**row, "disposition": ruling}
    assert server.ship_gate_round(p, findings=[answer])["breaking_recurrences"] == ["k"], (
        "nobody says whose ruling it is"
    )
    out = server.ship_gate_round(p, findings=[{**answer, "owner_ruling": True}])
    assert (out["breaking_recurrences"], out["next_review"], out["round_open"]) == ([], asked, True)
    out = server.ship_gate_round(p, **CLOSED)
    assert (out["breaking_recurrences"], out["next_review"], out["covered_sha"]) == ([], then, covered)


def _hook_opens(state: Path, n: int) -> None:
    """Round `n` as the hook leaves it when a pass ends before its entry."""
    run = yaml.safe_load(state.read_text())
    state.write_text(yaml.safe_dump(run | (ship_events.open_round(run, f"{n:040x}", "x", f"/v/{n}") or {})))


OWNERS = {"owner_ruling": True}
G1, C1 = ({**_finding("k"), "finding": name} for name in ("G1", "C1"))


def test_an_owners_ruling_settles_its_own_finding_and_no_other_of_that_key(state):
    p = str(state)
    for _ in range(2):
        _pass(state, G1)
    out = server.ship_gate_round(p, entry={**_round(G1, C1), "reviewed_sha": f"{3:040x}"})
    assert out["breaking_recurrences"] == ["k"]
    rejected = {"disposition": "rejected", **OWNERS}
    assert server.ship_gate_round(p, findings=[{**G1, **rejected}])["breaking_recurrences"] == ["k"], "C1 waits"
    assert server.ship_gate_round(p, findings=[{**C1, **rejected}])["breaking_recurrences"] == []
    assert server.ship_gate_round(p, findings=[G1])["breaking_recurrences"] == ["k"], "G1 came up again"


def test_an_owners_ruling_on_the_key_settles_a_row_that_names_no_finding(state):
    for _ in range(2):
        _pass(state, _finding("k"))
    out = server.ship_gate_round(str(state), entry={**_round(_finding("k")), "reviewed_sha": f"{3:040x}"})
    assert out["breaking_recurrences"] == ["k"]
    assert server.ship_gate_round(str(state), findings=[{**G1, **OWNERS}])["breaking_recurrences"] == []


@pytest.mark.parametrize(
    ("ruling", "used", "accepts", "asked"), [("rejected", 0, {}, []), ("accepted", 2, {"k": 2}, ["k"])]
)
def test_a_finding_counts_as_the_owner_ruled_on_it(ruling, used, accepts, asked):
    rows = [{**G1, "disposition": "escalated"}, {**G1, "disposition": ruling, **OWNERS}]
    run = _finished(_round(*rows), _round(*rows))
    derived = ship_events.derive(run, 5)
    assert (derived["budget"]["used"], derived["prior_accepts"]) == (used, accepts)
    run |= ship_events.record_round(run, _round({**G1, "disposition": "rejected"}), None, None)
    assert ship_events.derive(run, 5)["breaking_recurrences"] == asked


def test_a_stored_breaking_deferral_that_the_owner_rejected_asks_for_no_review():
    rows = [{**G1, "disposition": "deferred"}, {**G1, "disposition": "rejected", **OWNERS}]
    log = [{**_round(*rows), **CLOSED, "round": 1}]
    assert ship_events.derive({"gate_round_log": log}, 3)["next_review"] == "none"


@pytest.mark.parametrize("ruling", ["accepted", "rejected"])
def test_the_pass_after_a_recurrence_is_a_full_review_whatever_the_owner_ruled(state, ruling):
    p = str(state)
    assert [_pass(state, G1)["full_review"] for _ in range(2)] == [False, False]
    server.ship_gate_round(p, entry={**_round(G1), "reviewed_sha": f"{3:040x}"})
    server.ship_gate_round(p, findings=[{**G1, "disposition": ruling, **OWNERS}])
    out = server.ship_gate_round(p, **CLOSED)
    assert (out["breaking_recurrences"], out["full_review"]) == ([], True)
    _hook_opens(state, 4)
    assert server.ship_gate_round(p)["full_review"] is True, "that pass has no findings yet, so it runs again"
    assert _pass(state, reviewed_sha=f"{4:040x}")["full_review"] is False


def test_the_first_pass_of_each_plan_is_a_full_review(state):
    assert _replanned(state, plan_version=1)["full_review"] is True, "nothing is reviewed yet"
    _hook_opens(state, 1)
    assert server.ship_gate_round(str(state))["full_review"] is True, "that pass has no findings yet"
    assert _pass(state, SMALL, reviewed_sha=f"{1:040x}")["full_review"] is False
    assert _replanned(state, gate_rounds_budget_base=1)["full_review"] is False, "a raised budget is no new plan"
    assert _replanned(state, plan_version=2)["full_review"] is True
    _hook_opens(state, 2)
    assert server.ship_gate_round(str(state))["full_review"] is True
    out = server.ship_gate_round(str(state), entry={**_round(), "reviewed_sha": f"{2:040x}"})
    assert out["full_review"] is False


def _replanned(state: Path, **fields: Any) -> dict[str, Any]:
    """`fields` written as the parent writes them on a re-entry, and what the loop reads after that."""
    state.write_text(yaml.safe_dump(yaml.safe_load(state.read_text()) | fields))
    return server.ship_gate_round(str(state))


@pytest.mark.parametrize(
    ("row", "before", "covered"), [(WRONG, "terminal", None), (SMALL, "none", FIXED)], ids=["terminal", "covered"]
)
@pytest.mark.parametrize("hooked", [False, True], ids=["entry", "gate-stop"])
def test_a_round_of_an_older_plan_covers_no_head_and_asks_for_an_ordinary_pass(state, row, before, covered, hooked):
    _replanned(state, plan_version=1)
    _pass(state, row)
    out = _replanned(state, gate_rounds_budget_base=1)
    assert (out["next_review"], out["covered_sha"]) == (before, covered), "a raised budget is no new plan"
    if hooked:
        _hook_opens(state, 2)
    out = _replanned(state, plan_version=2)
    assert (out["next_review"], out["covered_sha"], out["unreviewed_fixes"]) == ("round", None, None)
    assert _pass(state, WRONG, reviewed_sha=f"{2:040x}")["next_review"] == "terminal"
    log = yaml.safe_load(state.read_text())["gate_round_log"]
    assert [(e["plan_version"], e["terminal_pass"]) for e in log] == [(1, False), (2, False)]


def test_a_round_without_a_plan_version_is_one_of_the_current_plan(state):
    assert _pass(state, SMALL)["covered_sha"] == FIXED
    assert "plan_version" not in yaml.safe_load(state.read_text())["gate_round_log"][0]
    assert _replanned(state, plan_version=2)["covered_sha"] == FIXED
    _pass(state, SMALL)
    assert _replanned(state, plan_version="2")["covered_sha"] == FIXED, "a version is the same as a number and as text"


@pytest.mark.parametrize("way", ["inline", "file"])
def test_an_open_terminal_pass_sent_again_with_false_becomes_an_ordinary_one(state, ruled, way):
    p = str(state)
    _pass(state, WRONG)
    row = {**RULED, "impact": "wrong-instruction"}
    files = [ruled(row)] if way == "file" else None
    entry = _entry() if files else _entry(findings=[row])
    server.ship_gate_round(p, entry=entry, rulings=files)
    out = server.ship_gate_round(p, entry={**entry, "terminal_pass": False}, rulings=files)
    assert out["rounds_total"] == 2
    _, held = yaml.safe_load(state.read_text())["gate_round_log"]
    assert (held["terminal_pass"], len(held["findings"])) == (False, 1)
    assert server.ship_gate_round(p, **CLOSED)["next_review"] == "terminal"
    if files:
        before = state.read_text()
        server.ship_gate_round(p, entry={**entry, "terminal_pass": False}, rulings=files)
        assert state.read_text() == before


def test_a_finished_terminal_pass_keeps_its_stamp(state, ruled):
    p, files = str(state), [ruled({**RULED, "impact": "wrong-instruction"})]
    _pass(state, WRONG)
    server.ship_gate_round(p, entry=_entry(), rulings=files)
    assert server.ship_gate_round(p, **CLOSED)["covered_sha"] == FIXED
    before = state.read_text()
    server.ship_gate_round(p, entry=_entry(terminal_pass=False), rulings=files)
    assert state.read_text() == before


def test_a_terminal_pass_cut_off_before_its_entry_still_reads_terminal_when_the_budget_is_spent(state):
    for _ in range(2):
        _pass(state, _finding("a"))
    assert _pass(state, WRONG)["budget"]["left"] == 0
    run = yaml.safe_load(state.read_text())
    state.write_text(yaml.safe_dump(run | (ship_events.open_round(run, "b" * 40, "x", "/v/4") or {})))
    out = server.ship_gate_round(str(state))
    assert (out["next_review"], out["budget"]["left"], out["round_open"]) == ("terminal", 0, False)
    *held, last = yaml.safe_load(state.read_text())["gate_round_log"]
    out = _replanned(state, gate_round_log=[*held, {**last, **CLOSED, "next_round_causes": ["rebase"]}])
    assert out["next_review"] == "round", "a rebase makes the pass after it an ordinary one"


@pytest.mark.parametrize("sha", ["f" * 39, "f" * 7, "F" * 40, "f" * 40 + "\n", "HEAD"])
def test_a_fixed_sha_that_is_no_full_commit_is_refused(state, sha):
    server.ship_gate_round(str(state), entry=_round(SMALL))
    before = state.read_text()
    with pytest.raises(server.ToolError, match=r"40 lower-case hex digits\. Nothing was written"):
        server.ship_gate_round(str(state), **(CLOSED | {"fixed_sha": sha}))
    with pytest.raises(server.ToolError, match="'fixed_sha' needs 'human_thread_fix'"):
        server.ship_gate_round(str(state), fixed_sha=FIXED)
    assert state.read_text() == before


def test_the_fixed_sha_of_a_finished_round_stands(state):
    p = str(state)
    assert _pass(state, SMALL)["covered_sha"] == FIXED
    before = state.read_text()
    for other in ("e" * 40, ""):
        changed: dict[str, Any] = CLOSED | {"fixed_sha": other}
        with pytest.raises(server.ToolError, match=f"round 1 finished with fixed_sha {FIXED}, which stands"):
            server.ship_gate_round(p, **changed)
    for name, value in (("human_thread_fix", True), ("next_round_causes", []), ("next_round_causes", ["ci-fix"])):
        changed = CLOSED | {name: value}
        with pytest.raises(
            server.ToolError, match=rf"round 1 finished with {name} .*, which stands.* Nothing was written"
        ):
            server.ship_gate_round(p, **changed)
    assert state.read_text() == before
    out = server.ship_gate_round(p, **CLOSED)
    assert out["covered_sha"] == FIXED and out["illegal"] == ["SHIP-S05 round 1 finished twice"]


@pytest.mark.parametrize("way", ["inline", "file"])
def test_an_accepted_row_after_the_finish_opens_the_review_again(state, ruled, way):
    p = str(state)

    def late(row: dict[str, Any]) -> dict[str, Any]:
        sent: dict[str, Any] = {"findings": [row]} if way == "inline" else {"rulings": [ruled(row, sha=f"{1:040x}")]}
        out = server.ship_gate_round(p, **sent)
        return {"next_review": out["next_review"], "covered_sha": out["covered_sha"]}

    _pass(state, NIT)
    assert late(DECLINED) == {"next_review": "none", "covered_sha": FIXED}
    assert late(LATE) == {"next_review": "round", "covered_sha": None}
    assert yaml.safe_load(state.read_text())["gate_round_log"][0]["fixed_sha"] is None


@pytest.mark.parametrize("impact", ["serious", "wrong-instruction", "breaking", "major", None])
def test_only_a_non_breaking_finding_can_be_deferred(state, ruled, impact):
    p, row = str(state), {**RULED, "impact": impact}
    deferred, one = {**row, "disposition": "defer"}, ruled(NIT, row)
    held = [{"path": one, "finding": row["finding"]}]

    def refused(**given: Any) -> None:
        before = state.read_text()
        with pytest.raises(server.ToolError, match=r"G1 = S1: only a `non-breaking` finding .* Nothing was written"):
            server.ship_gate_round(p, **given)
        assert state.read_text() == before

    refused(entry=_entry(findings=[NIT, deferred]))
    refused(entry=_entry(), rulings=[one], deferred=held)
    server.ship_gate_round(p, entry=_entry(findings=[]))
    refused(findings=[deferred])
    refused(rulings=[one], deferred=held)


def test_a_small_finding_a_third_round_accepts_is_accepted(state):
    for _ in range(3):
        out = _pass(state, SMALL)
    assert (out["prior_accepts"], out["breaking_recurrences"], out["next_review"]) == ({"nit": 3}, [], "none")
    rows = [e["findings"][0] for e in yaml.safe_load(state.read_text())["gate_round_log"]]
    assert rows == [SMALL] * 3


def test_accepted_fixes_that_never_land_run_the_budget_out(state):
    left = []
    for _ in range(3):
        out = _pass(state, SMALL, finish={"fixed_sha": ""})
        assert out["next_review"] == "round"
        left.append(out["budget"]["left"])
    assert left == [2, 1, 0]


def test_a_run_stopped_anywhere_in_its_closing_round_reads_where_it_stands(state):
    p, head = str(state), "b" * 40

    def reads() -> tuple[str, str | None, bool]:
        before = state.read_text()
        out = server.ship_gate_round(p)
        assert state.read_text() == before
        return out["next_review"], out["covered_sha"], out["round_open"]

    def rows() -> list[dict[str, Any]]:
        return yaml.safe_load(state.read_text())["gate_round_log"][-1]["findings"]

    _pass(state, _finding("a"))
    run = yaml.safe_load(state.read_text())
    state.write_text(yaml.safe_dump(run | (ship_events.open_round(run, head, "small", "/v/2") or {})))
    assert reads() == ("round", None, False), "the verdict is there and its findings are not: that pass runs again"
    entry = {**_round(SMALL), "reviewed_sha": head}
    server.ship_gate_round(p, entry=entry)
    assert reads() == ("none", None, True), "no head is covered, whether the fixes are pushed or not"
    server.ship_gate_round(p, entry=entry)
    assert rows() == [SMALL] and reads() == ("none", None, True), "its entry sent again is the same round"
    assert server.ship_gate_round(p)["unreviewed_fixes"] is None
    out = server.ship_gate_round(p, **CLOSED)
    assert rows() == [SMALL] and reads() == ("none", FIXED, False)
    assert out["unreviewed_fixes"] == f"{'b' * 40}..{'f' * 40}"


@pytest.mark.parametrize("finish", [{"fixed_sha": ""}, {"fixed_sha": f"{1:040x}"}, {}])
def test_a_closing_round_that_fixed_nothing_names_no_unreviewed_commits(state, finish):
    out = _pass(state, finish={"next_round_causes": [], **finish})
    assert (out["covered_sha"], out["unreviewed_fixes"]) == (f"{1:040x}", None)


def test_an_unfinished_round_still_spends_budget_and_a_raise_moves_the_floor():
    log = [{"round": 1, **_round(_finding("low", impact="non-breaking"))}, {"round": 2, **_round()}]
    derived = ship_events.derive({"gate_round_log": log, "gate_rounds_budget_base": 1}, cap=3)
    assert derived["budget"]["used"] == 1, "round 1 is under the base; round 2 is unfinished, so it counts"


def test_a_serious_recurrence_needs_two_earlier_accepting_rounds():
    log = [
        {"round": 1, "human_thread_fix": False, **_round(_finding("k"), _finding("r", "rejected"), SMALL, WRONG)},
        {
            "round": 2,
            "human_thread_fix": False,
            **_round(_finding("k", "deferred"), _finding("r", "rejected"), _finding("o"), SMALL, WRONG),
        },
        {"round": 3, **_round(_finding("k", "rejected"), _finding("r"), _finding("o"), SMALL, WRONG)},
    ]
    derived = ship_events.derive({"gate_round_log": log}, cap=5)
    assert derived["breaking_recurrences"] == ["k"], "r was only ever rejected before; o has one; the others are mild"
    assert derived["prior_accepts"] == {"k": 2, "o": 2, "r": 1, "nit": 3, "doc": 3}


def _twice_accepted(*findings: dict[str, Any]) -> dict[str, Any]:
    log = [{"round": n, "human_thread_fix": False, **_round(*findings)} for n in (1, 2)]
    return {"phase_active": "GATE", "gate_rounds_total": 2, "gate_round_log": log}


K = _finding("k", impact="non-breaking")


@pytest.mark.parametrize(
    ("started", "elapsed"),
    [("2026-12-01T09:00:00Z", 9030), ("2026-12-01T20:00:00+11:00", 9030), ("2026-12-01", 41430)],
    ids=["utc", "offset", "date-only"],
)
def test_every_gate_round_return_carries_the_seconds_since_the_run_started(state, monkeypatch, started, elapsed):
    monkeypatch.setattr(run_state, "_now", lambda: datetime(2026, 12, 1, 11, 30, 30, tzinfo=UTC))
    state.write_text(yaml.safe_dump({**SEED, "ship_session_started_at": started}))
    assert server.ship_gate_round(str(state))["elapsed_seconds"] == elapsed


@pytest.mark.parametrize("started", [None, "yesterday"])
def test_a_gate_round_on_a_state_with_no_start_time_is_refused_whole(state, started):
    state.write_text(yaml.safe_dump({**SEED, "ship_session_started_at": started}))
    before = state.read_text()
    with pytest.raises(server.ToolError, match=r"ship_session_started_at .* ship_state_update"):
        server.ship_gate_round(str(state), entry=_round())
    assert state.read_text() == before


def test_a_gate_return_stamps_its_worker_run_so_a_later_dispatch_is_not_re_attached(state):
    p = str(state)
    saved = yaml.safe_load(state.read_text())
    state.write_text(yaml.safe_dump({**saved, "worker_runs": [{"phase": "GATE", "run_id": "r1", "account": "w"}]}))
    server.ship_phase("return", "GATE", p)
    server.ship_phase("dispatch", "GATE", p)
    saved = yaml.safe_load(state.read_text())
    assert saved["phase_active"] == "GATE", saved
    assert saved["worker_runs"] == [{"phase": "GATE", "run_id": "r1", "account": "w", "returned": True}], saved


def test_each_return_keeps_its_outcome_in_the_state_and_a_dispatch_takes_none(state):
    p = str(state)
    assert server.ship_phase("return", "GATE", p, outcome="needs-decision")["outcome"] == "needs-decision"
    server.ship_phase("dispatch", "GATE", p)
    server.ship_phase("return", "GATE", p)
    kept = [(r["phase"], r["outcome"]) for r in yaml.safe_load(state.read_text())["worker_returns"]]
    assert kept == [("GATE", "needs-decision"), ("GATE", None)], kept
    before = state.read_text()
    with pytest.raises(server.ToolError, match="'outcome' goes with 'return'"):
        server.ship_phase("dispatch", "GATE", p, outcome="done")
    assert state.read_text() == before


def test_an_illegal_transition_is_logged_and_still_applied(state):
    p = str(state)
    out = server.ship_phase("dispatch", "BUILD", p)
    assert out["phase_active"] == "BUILD" and out["illegal"] == [
        "SHIP-P02 dispatch BUILD while GATE was never returned"
    ]
    out = server.ship_phase("return", "gate", p)
    assert out["phase_active"] is None and out["illegal"] == ["SHIP-P03 return GATE while phase_active is 'BUILD'"]
    server.ship_state_update(p, fields={"phase_checkpoint": {"slices": "keep me"}})
    out = server.ship_gate_round(p, entry=_round())
    saved = yaml.safe_load(state.read_text())
    assert saved["gate_rounds_total"] == 1, "the round lands despite the log"
    assert saved["phase_checkpoint"] == {"slices": "keep me"}, "an entry without a checkpoint keeps the saved one"
    assert out["illegal"] == ["SHIP-S02 GATE round recorded while phase_active is None"], out["illegal"]
    assert len(yaml.safe_load(state.read_text())["transition_log"]) == 3, "one entry per illegal event"


def test_the_first_round_on_a_freshly_seeded_state_is_a_clean_round_one(state):
    fresh = {**SEED, "gate_rounds_budget_base": 0, "phase_active": None}
    state.write_text(yaml.safe_dump(fresh))
    assert server.ship_phase("dispatch", "GATE", str(state))["illegal"] == []

    out = server.ship_gate_round(str(state), entry=_round(_finding("a")))

    saved = yaml.safe_load(state.read_text())
    assert out["illegal"] == [] and "transition_log" not in saved, out
    assert (saved["gate_rounds_total"], [e["round"] for e in saved["gate_round_log"]]) == (1, [1])
    assert out["budget"] == {"used": 1, "cap": 3, "left": 2, "base": 0}
    assert (out["prior_accepts"], out["breaking_recurrences"], out["next_review"]) == ({"a": 1}, [], "round")


def test_a_round_total_copied_without_its_log_is_logged_as_a_breach(state):
    state.write_text(yaml.safe_dump({**SEED, "gate_rounds_total": 2, "gate_rounds_budget_base": 0}))

    out = server.ship_gate_round(str(state), entry=_round())

    saved = yaml.safe_load(state.read_text())
    breach = "SHIP-S03 gate_rounds_total 2 disagreed with 0 logged rounds before this one"
    assert out["illegal"] == [breach] == saved["transition_log"][0]["illegal"], out
    assert [e["round"] for e in saved["gate_round_log"]] == [3], "the round lands, numbered on from the copied total"


def test_derive_survives_hand_written_logs():
    log = ["free text", {"round": "2-3", "findings": ["note", {"disposition": "accepted"}]}]
    out = ship_events.derive({"gate_round_log": log, "gate_rounds_total": 2}, 5)
    assert out["budget"]["used"] == 1 and out["breaking_recurrences"] == [], out
    assert ship_events.derive({"gate_round_log": "__APPEND__"}, 5)["budget"]["used"] == 0


ROOT = Path(__file__).resolve().parents[2]
PROSE = {f: f.read_text() for d in ("skills", "agents") for f in (ROOT / d).rglob("*.md")}


def test_every_cited_rule_id_is_registered():
    cited = {m for text in PROSE.values() for m in re.findall(r"SHIP-[A-Z]\d\d", text)}
    assert cited and cited <= set(ship_events.RULES), cited - set(ship_events.RULES)


@pytest.mark.parametrize("rule", sorted(ship_events.PROSE_ONLY))
def test_each_prose_only_rule_is_cited_and_its_text_is_a_clause_of_the_citing_prose(rule):
    citing = [" ".join(text.split()) for text in PROSE.values() if rule in text]
    assert citing, f"{rule} is prose-only, so a skill or agent must cite it"
    wanted = " ".join(ship_events.RULES[rule].split())
    assert any(wanted in text for text in citing), f"{rule}'s text {wanted!r} is in no file that cites it"


FINISHED = {"gate_round_log": [{"round": 1, "human_thread_fix": False}], "gate_rounds_total": 1}
REFUSED = {"SHIP-S01", "SHIP-S09"}
"""Rules whose breach is refused, writing nothing, rather than logged and applied."""
OBSERVED = {
    "SHIP-S02": lambda: ship_events.record_round({}, _round(), None, None),
    "SHIP-S03": lambda: ship_events.record_round(
        {"phase_active": "GATE", "gate_rounds_total": 2}, _round(), None, None
    ),
    "SHIP-S04": lambda: ship_events.record_round({"phase_active": "GATE", "gate_round_log": "x"}, _round(), None, None),
    "SHIP-S05": lambda: ship_events.finish_round(FINISHED, False, []),
    "SHIP-S08": lambda: ship_events.add_findings(FINISHED, [_finding("late")]),
    "SHIP-S10": lambda: ship_events.add_findings(
        {"gate_round_log": [{"round": 1}]}, [{**_finding("x"), "source": "linter", "kind": None}]
    ),
    "SHIP-P01": lambda: ship_events.phase({}, "dispatch", "SHIP"),
    "SHIP-P02": lambda: ship_events.phase({"phase_active": "BUILD"}, "dispatch", "GATE"),
    "SHIP-P03": lambda: ship_events.phase({}, "return", "GATE"),
}


@pytest.mark.parametrize("rule", sorted(OBSERVED))
def test_each_observable_rule_is_emitted_by_its_own_violation(rule):
    emitted = {i.split()[0] for e in OBSERVED[rule]()["transition_log"] for i in e["illegal"]}
    assert emitted == {rule}, emitted


def test_every_rule_is_either_observed_or_marked_prose_only():
    assert set(OBSERVED) | ship_events.PROSE_ONLY | REFUSED == set(ship_events.RULES)
    assert not set(OBSERVED) & ship_events.PROSE_ONLY


def test_a_round_entry_missing_a_round_key_is_refused_whole(state):
    before = state.read_text()
    with pytest.raises(server.ToolError, match="SHIP-S01 round entry missing verdict, findings"):
        server.ship_gate_round(str(state), entry={"reviewed_sha": "abc"}, phase_checkpoint={"pushed": "c"})
    assert state.read_text() == before, "a refused entry writes nothing, not even its checkpoint"


def test_a_round_entry_with_non_list_findings_is_refused_whole(state):
    before = state.read_text()
    with pytest.raises(server.ToolError, match="findings must be a list"):
        server.ship_gate_round(str(state), entry={**_round(), "findings": 1}, phase_checkpoint={"pushed": "c"})
    assert state.read_text() == before


@pytest.mark.parametrize("bad", ["x", {"root_cause_key": 1}, {"impact": 2}, {"disposition": ["accepted"]}])
def test_a_malformed_finding_is_refused_whole(state, bad):
    before = state.read_text()
    with pytest.raises(server.ToolError, match="each finding must be a dict"):
        server.ship_gate_round(str(state), entry={**_round(), "findings": [bad]}, phase_checkpoint={"pushed": "c"})
    assert state.read_text() == before


def test_the_tool_owns_the_round_number_and_logs_a_generic_write_to_an_event_field(state):
    p = str(state)
    server.ship_gate_round(p, entry={**_round(), "round": 99, "legacy_note": "kept"}, phase_checkpoint={"pushed": "c"})
    server.ship_gate_round(p, findings=[_finding("late")])
    entry = yaml.safe_load(state.read_text())["gate_round_log"][0]
    assert entry["round"] == 1 and entry["legacy_note"] == "kept", "the tool numbers; extra keys survive"
    assert entry["findings"] == [_finding("late")]
    before = state.read_text()
    with pytest.raises(server.ToolError, match="SHIP-S09 phase_active is written only by ship_phase"):
        server.ship_state_update(p, fields={"phase_active": None, "bail": None})
    assert state.read_text() == before, "a refused write writes nothing, not even its other fields"
    server.ship_state_update(p, fields={"phase_active": "GATE", "bail": None})
    assert "bail" in yaml.safe_load(state.read_text()), "restamping an event field unchanged is accepted"


@pytest.mark.parametrize(
    ("field", "value", "owner"),
    [
        ("reviewed_sha", "b" * 40, "ship_gate_round"),
        ("reviewed_sha", None, "ship_gate_round"),
        ("accepted_deviations", [], "the `deviations` parameter"),
        ("accepted_deviations", ["Kept.", "More."], "the `deviations` parameter"),
    ],
)
def test_the_reviewed_head_and_the_deviations_are_never_changed_through_fields(state, field, value, owner):
    held = {**SEED, "reviewed_sha": "a" * 40, "accepted_deviations": ["Kept."]}
    state.write_text(yaml.safe_dump(held))
    with pytest.raises(server.ToolError, match=f"SHIP-S09 {field} is written only by {owner}"):
        server.ship_state_update(str(state), fields={"head_sha": "c", field: value})
    assert yaml.safe_load(state.read_text()) == held, "a refused write writes nothing, not even its other fields"
    server.ship_state_update(str(state), fields={field: held[field]})
    assert yaml.safe_load(state.read_text()) == held, "a restamp of what is there is accepted"


BY_A_PERSON = {"choice": "Keep the cap.", "finding": "G1", "source": "owner_ruling"}


@pytest.mark.parametrize("held", ["absent", None, [], ["Built inline."]], ids=["absent", "null", "empty", "text"])
def test_a_deviation_is_appended_once_and_nothing_is_taken_away(state, held):
    state.write_text(yaml.safe_dump(SEED if held == "absent" else {**SEED, "accepted_deviations": held}))
    own = {"choice": "Read it back."}
    out = server.ship_state_update(str(state), fields={"head_sha": "c"}, deviations=[BY_A_PERSON, own, BY_A_PERSON])
    saved = yaml.safe_load(state.read_text())
    before = held if isinstance(held, list) else []
    assert saved["accepted_deviations"] == [*before, BY_A_PERSON, own] and saved["head_sha"] == "c"
    assert out["fields"] == ["head_sha", "accepted_deviations"]
    again = state.read_text()
    server.ship_state_update(str(state), deviations=[own])
    assert state.read_text() == again, "the same one again adds nothing"
    other = {**BY_A_PERSON, "choice": "Raise the cap."}
    server.ship_state_update(str(state), deviations=[other])
    assert yaml.safe_load(state.read_text())["accepted_deviations"] == [*before, BY_A_PERSON, own, other]


@pytest.mark.parametrize(
    ("held", "given"),
    [
        ([], [{"finding": "G1"}]),
        ([], [{"choice": " "}]),
        ([], [{"choice": ["a"]}]),
        ([], [BY_A_PERSON, {"choice": "x", "source": 1}]),
        ("Built inline.", [BY_A_PERSON]),
        ({"choice": "x"}, [BY_A_PERSON]),
    ],
    ids=["no-choice", "blank", "list", "source-number", "stored-text", "stored-mapping"],
)
def test_a_deviation_that_no_reader_could_use_is_refused_whole(state, held, given):
    state.write_text(yaml.safe_dump({**SEED, "accepted_deviations": held}))
    before = state.read_text()
    with pytest.raises(server.ToolError, match=r"\{choice, finding, source\}"):
        server.ship_state_update(str(state), fields={"head_sha": "c"}, deviations=given)
    assert state.read_text() == before


def test_a_saved_deviation_with_a_null_key_is_the_same_one_without_it(state):
    held = [{"choice": "x", "finding": None}, "Built inline."]
    state.write_text(yaml.safe_dump({**SEED, "accepted_deviations": held}))
    server.ship_state_update(str(state), deviations=[{"choice": "x"}])
    assert yaml.safe_load(state.read_text())["accepted_deviations"] == held, "one entry, as it was saved"


@pytest.mark.parametrize("value", [[BY_A_PERSON], [], None], ids=["rows", "empty", "null"])
def test_deviations_inside_fields_are_refused_whole(state, value):
    before = state.read_text()
    with pytest.raises(server.ToolError, match=r"`deviations` is a parameter beside `fields`.*Nothing was written"):
        server.ship_state_update(str(state), fields={"head_sha": "c", "deviations": value})
    assert state.read_text() == before


def test_a_recorded_pass_writes_the_reviewed_head_and_a_round_the_hook_opened_does_not(state):
    p = str(state)
    server.ship_gate_round(p, entry=_round())
    assert yaml.safe_load(state.read_text())["reviewed_sha"] == "abc"
    server.ship_gate_round(p, human_thread_fix=False, next_round_causes=["drift"])
    opened = ship_events.open_round(yaml.safe_load(state.read_text()), "def", "safe to ship", "/v/2")
    assert opened and "reviewed_sha" not in opened
    state.write_text(yaml.safe_dump({**yaml.safe_load(state.read_text()), **opened}))
    server.ship_gate_round(p, entry={**_round(), "reviewed_sha": "def"})
    saved = yaml.safe_load(state.read_text())
    assert (saved["reviewed_sha"], saved["gate_rounds_total"]) == ("def", 2), "the pass's own entry fills that round in"


def test_the_finish_gives_an_older_builds_open_round_its_reviewed_head(state):
    """Older builds logged a round without the top-level field, which the next delta scope starts from."""
    row = {**_round(), "round": 1, "terminal_pass": False}

    def finished(**stored: Any) -> Any:
        state.write_text(yaml.safe_dump({**SEED, "gate_round_log": [row], "gate_rounds_total": 1, **stored}))
        server.ship_gate_round(str(state), human_thread_fix=False, next_round_causes=[])
        return yaml.safe_load(state.read_text()).get("reviewed_sha")

    assert finished() == finished(reviewed_sha=None) == "abc"
    assert finished(reviewed_sha="def") == "def", "one that is there stays"
    assert finished(reviewed_sha=None, gate_round_log=[{**row, "opened_by": "gate_stop"}]) is None


def _bounded_fix(state: Path, phase: str | None = None) -> dict[str, Any]:
    """A converged run whose GATE returned, then one pass over the head `FIXED`; what the tool says after it."""
    p = str(state)
    server.ship_gate_round(p, entry={**_round(), "reviewed_sha": "a" * 40})
    server.ship_gate_round(p, human_thread_fix=False, next_round_causes=[])
    state.write_text(yaml.safe_dump({**yaml.safe_load(state.read_text()), "phase_active": phase}))
    return server.ship_gate_round(p, entry={**_round(), "reviewed_sha": FIXED})


def test_the_pass_of_a_bounded_fix_moves_the_covered_head_and_breaks_no_rule(state):
    """A fix that a human thread asked for is finished the same way: `human_thread_fix: true` would ask for a pass."""
    out = _bounded_fix(state)
    assert out["illegal"] == [] and out["covered_sha"] is None, (
        "not covered until CI is green and the round is finished"
    )
    out = server.ship_gate_round(str(state), human_thread_fix=False, next_round_causes=[], fixed_sha=FIXED)
    saved = yaml.safe_load(state.read_text())
    assert out["covered_sha"] == saved["reviewed_sha"] == FIXED and out["unreviewed_fixes"] is None
    assert out["budget"]["used"] == 0 and "transition_log" not in saved


def test_a_bounded_fix_finished_as_a_human_thread_fix_would_wait_for_another_pass(state):
    _bounded_fix(state)
    out = server.ship_gate_round(str(state), human_thread_fix=True, next_round_causes=["human-thread"], fixed_sha=FIXED)
    assert (out["covered_sha"], out["next_review"]) == (None, "round")


def test_a_pass_of_another_phase_or_with_no_covered_head_is_still_out_of_turn(state):
    assert _bounded_fix(state, phase="BUILD")["illegal"] == [
        "SHIP-S02 GATE round recorded while phase_active is 'BUILD'"
    ]
    state.write_text(yaml.safe_dump(SEED))
    p = str(state)
    server.ship_gate_round(p, entry=_round())
    server.ship_gate_round(p, human_thread_fix=False, next_round_causes=["drift"])
    server.ship_phase("return", "GATE", p)
    out = server.ship_gate_round(p, entry={**_round(), "reviewed_sha": "def"})
    assert out["illegal"] == ["SHIP-S02 GATE round recorded while phase_active is None"]


def test_the_finished_pass_of_the_covered_head_sent_again_is_out_of_turn(state):
    _bounded_fix(state)
    out = server.ship_gate_round(str(state), human_thread_fix=False, next_round_causes=[], fixed_sha=FIXED)
    assert out["covered_sha"] == FIXED and out["illegal"] == []
    out = server.ship_gate_round(str(state), entry={**_round(), "reviewed_sha": FIXED})
    assert out["illegal"] == ["SHIP-S02 GATE round recorded while phase_active is None"]


QUESTION = {"question": "Raise the round budget?", "options": ["Raise", "Re-spec"], "context": "findings.md"}


@pytest.mark.parametrize(
    ("value", "accepted"),
    [
        ([QUESTION], True),
        ([QUESTION, {**QUESTION, "options": [{"label": "Stop"}], "header": "Budget", "multiSelect": False}], True),
        (None, True),
        (QUESTION, False),
        ([], False),
        ([{**QUESTION, "options": []}], False),
        ([{**QUESTION, "options": ["Raise", None]}], False),
        ([{**QUESTION, "options": [{"label": " "}]}], False),
        ([QUESTION, {"question": "Raise?", "options": ["Raise"]}], False),
        ([{**QUESTION, "context": " "}], False),
        ([{**QUESTION, "question": ""}], False),
    ],
)
def test_both_state_tools_take_the_same_pending_questions(state, monkeypatch, value, accepted):
    monkeypatch.setattr(server.config, "scratch_dir", lambda ticket: state.parent)
    run = {"workflow": "plan", "resume_command": "/sy:plan x", "next": "ask", "pending_question": value}
    writes = (
        lambda: server.ship_state_update(str(state), fields={"pending_question": value}),
        lambda: server.run_state("x", run),
    )
    before = state.read_text()
    for write in writes:
        if accepted:
            write()
        else:
            with pytest.raises(server.ToolError, match="pending_question must be null"):
                write()
    if accepted:
        assert yaml.safe_load(state.read_text())["pending_question"] == value
        assert server.run_state("x")["state"].get("pending_question") == value
    else:
        assert state.read_text() == before, "a question a resume cannot re-ask is refused whole"
        assert server.run_state("x")["state"] is None


def test_budget_counts_rounds_numbered_past_the_base_even_when_the_log_is_shorter(state):
    seed = {**SEED, "gate_rounds_total": 6, "gate_rounds_budget_base": 5}
    log = [{"round": "1-4", "human_thread_fix": False}, {"round": "5", "human_thread_fix": False}]
    state.write_text(yaml.safe_dump({**seed, "gate_round_log": log}))
    p = str(state)
    server.ship_gate_round(p, entry=_round(_finding("a")))
    server.ship_gate_round(p, human_thread_fix=False, next_round_causes=["gate-finding"])
    out = server.ship_gate_round(p, entry={**_round(_finding("b")), "reviewed_sha": "def"})
    assert [e["round"] for e in yaml.safe_load(state.read_text())["gate_round_log"]][2:] == [7, 8]
    assert out["budget"] == {"used": 2, "cap": 3, "left": 1, "base": 5}, out["budget"]


LEGACY = yaml.safe_load((Path(__file__).parent / "fixtures" / "ship_state" / "mid-gate-d98b090.yaml").read_text())
OBSERVED_LOG = [{"at": "2026-11-29T06:06:17+00:00", "event": "return START", "illegal": ["SHIP-P03 return START"]}]


LEGACY_STACKED = {**LEGACY, "stacked_on_pr": 12, "stacked_on_synced_sha": "5" * 40, "stacked_on_landed_sha": "6" * 40}


@pytest.mark.parametrize(
    "seed",
    [
        LEGACY,
        LEGACY_STACKED,
        {**LEGACY, "transition_log": OBSERVED_LOG},
        {k: v for k, v in LEGACY.items() if k not in ("reviewed_sha", "accepted_deviations")},
    ],
    ids=["d98b090", "d98b090-stacked", "831495b", "without-the-owned-keys"],
)
def test_a_state_file_from_an_older_build_loads_and_keeps_every_field(seed, tmp_path, monkeypatch):
    monkeypatch.setattr(server.config, "get", lambda key: 3)
    path = tmp_path / "ship-state.yaml"
    path.write_text(yaml.safe_dump(seed, sort_keys=False))
    p = str(path)
    before = path.read_text()
    assert server.ship_gate_round(p)["rounds_total"] == 2 and path.read_text() == before, "a read writes nothing"
    server.ship_state_update(p, fields={"head_sha": "4" * 40})
    assert yaml.safe_load(path.read_text()) == {**seed, "head_sha": "4" * 40}, "a merge touches only its field"
    server.ship_state_update(p, deviations=[{"choice": "One more."}])
    deviations = [*seed.get("accepted_deviations", []), {"choice": "One more."}]
    assert yaml.safe_load(path.read_text())["accepted_deviations"] == deviations, "its own entries stay as they were"
    server.ship_gate_round(p, human_thread_fix=False, next_round_causes=["gate-finding"])
    out = server.ship_gate_round(p, entry=_round(_finding("late")), phase_checkpoint={"pushed": "c3"})
    saved = yaml.safe_load(path.read_text())
    assert saved["gate_round_log"][0] == seed["gate_round_log"][0] and saved["gate_round_log"][2]["round"] == 3
    assert list(saved)[: len(seed)] == list(seed), "no field is renamed, dropped or reordered"
    assert out["illegal"] == [] and saved.get("transition_log", []) == seed.get("transition_log", [])


def test_a_finished_gate_opens_its_round_once_and_the_worker_entry_fills_it(tmp_path, monkeypatch):
    root = tmp_path / "scratch"
    state = root / "TASK-1" / "ship-state.yaml"
    state.parent.mkdir(parents=True)
    state.write_text(yaml.safe_dump(SEED))
    monkeypatch.setattr(gate_stop.config, "get", lambda key: str(root) if key == "scratch.dir" else 3)

    def stop(sha: str, verdict_file: str) -> Path | None:
        transcript = tmp_path / f"gate-{verdict_file}.jsonl"
        brief = {"type": "user", "message": {"content": f"Review. Plan: {root}/TASK-1/plan-v1.md"}}
        ret = f"TL;DR: not safe to ship\nREVIEWED_SHA: {sha}\nVERDICT_FILE: /v/{verdict_file}"
        text = {"type": "text", "text": ret}
        handback = {"type": "tool_use", "name": "SubagentHandback", "input": {"message": ret}}
        answer = {"type": "assistant", "message": {"content": [text if verdict_file == "v1" else handback]}}
        woken = {"type": "assistant", "message": {"content": [{"type": "text", "text": "Poll finished."}]}}
        transcript.write_text("\n".join(json.dumps(r) for r in (brief, answer, woken)))
        return gate_stop.record({"agent_type": "sy:gate", "agent_transcript_path": str(transcript)})

    assert stop("abc", "v1") == state
    assert stop("abc", "v1") is None, "the same verdict is counted once"
    stop("abc", "v2")
    server.ship_gate_round(str(state), entry=_round(_finding("a")), phase_checkpoint={"pushed": "c1"})
    log = yaml.safe_load(state.read_text())["gate_round_log"]
    assert len(log) == 1 and log[0]["round"] == 1, log
    assert log[0]["verdict_files"] == ["/v/v1", "/v/v2"] and log[0]["findings"][0]["root_cause_key"] == "a"
    server.ship_gate_round(str(state), entry=_round(_finding("b")), phase_checkpoint={"pushed": "c2"})
    server.ship_gate_round(str(state), entry=_round(_finding("b")), phase_checkpoint={"pushed": "c3"})
    assert yaml.safe_load(state.read_text())["gate_rounds_total"] == 2, "a different entry is a round; a re-send is not"
    server.ship_gate_round(str(state), human_thread_fix=False, next_round_causes=["gate-finding"])
    stop("def", "v3")
    after = yaml.safe_load(state.read_text())
    assert after["gate_rounds_total"] == 3 and after["gate_round_log"][-1]["opened_by"] == "gate_stop"
    assert not after.get("transition_log"), after.get("transition_log")


@pytest.mark.parametrize(
    ("tldr", "extra", "opens"),
    [
        ("not safe to ship", "- agents/x.md:3 quotes `SPLIT_REQUIRED` in its prose", True),
        ("not safe to ship — review incomplete", "SPLIT_REQUIRED\n- partition: sy_tools/", False),
    ],
    ids=["quoted", "split"],
)
def test_only_a_split_return_keeps_the_hook_from_opening_a_round(tldr, extra, opens, tmp_path, monkeypatch):
    root = tmp_path / "scratch"
    state = root / "TASK-1" / "ship-state.yaml"
    state.parent.mkdir(parents=True)
    state.write_text(yaml.safe_dump({"phase_active": "GATE", "gate_rounds_total": 0, "gate_round_log": []}))
    monkeypatch.setattr(gate_stop.config, "get", lambda key: str(root))
    ret = f"{extra}\nTL;DR: {tldr}\nREVIEWED_SHA: abc\nVERDICT_FILE: /v/v1"
    rows = [
        {"type": "user", "message": {"content": f"Review. Plan: {root}/TASK-1/plan-v1.md"}},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": ret}]}},
    ]
    transcript = tmp_path / "gate.jsonl"
    transcript.write_text("\n".join(json.dumps(r) for r in rows))
    written = gate_stop.record({"agent_type": "sy:gate", "agent_transcript_path": str(transcript)})
    assert (written == state) is opens, written


def test_a_re_sent_round_entry_never_adds_a_round(tmp_path, monkeypatch):
    root = tmp_path / "scratch"
    state = root / "TASK-1" / "ship-state.yaml"
    state.parent.mkdir(parents=True)
    state.write_text(yaml.safe_dump(SEED))
    monkeypatch.setattr(server.config, "get", lambda key: 3)
    log = yaml.safe_load(state.read_text())
    opened = ship_events.open_round(log, "abc", "not safe", "/v/v1")
    assert opened is not None
    state.write_text(yaml.safe_dump({**log, **opened}))
    before = state.read_text()
    with pytest.raises(server.ToolError, match="SHIP-S01 round entry missing verdict"):
        server.ship_gate_round(str(state), entry={"reviewed_sha": "abc", "findings": []})
    assert state.read_text() == before, "a refused entry writes nothing"
    server.ship_gate_round(str(state), entry=_round(_finding("a")), phase_checkpoint={"pushed": "c1"})
    saved = yaml.safe_load(state.read_text())
    assert saved["gate_rounds_total"] == 1 and saved["gate_round_log"][0]["findings"] == [_finding("a")]
    out = server.ship_gate_round(str(state), entry=_round(_finding("a")), phase_checkpoint={"pushed": "c2"})
    saved = yaml.safe_load(state.read_text())
    assert saved["gate_rounds_total"] == 1 and len(saved["gate_round_log"]) == 1, saved["gate_round_log"]
    assert saved["phase_checkpoint"] == {"pushed": "c1"} and out["rounds_total"] == 1, "a re-send writes nothing"


def test_a_re_send_after_late_findings_is_still_a_re_send(state):
    p = str(state)
    server.ship_gate_round(p, entry=_round(_finding("a")))
    server.ship_gate_round(p, findings=[_finding("late")])
    out = server.ship_gate_round(p, entry=_round(_finding("a")))
    saved = yaml.safe_load(state.read_text())
    assert saved["gate_rounds_total"] == 1 and len(saved["gate_round_log"]) == 1, saved["gate_round_log"]
    assert out["rounds_total"] == 1 and saved["gate_round_log"][0]["findings"] == [_finding("a"), _finding("late")]


def test_late_findings_on_a_round_only_the_hook_opened_when_its_entry_arrives():
    """They stay, after the entry's, and both calls are known again."""
    opened = ship_events.open_round(SEED, "abc", "not safe", "/v/v1")
    assert opened is not None
    run = SEED | opened
    late = {**_finding("late"), "finding": "T1"}
    run |= ship_events.add_findings(run, [late])
    run |= ship_events.record_round(run, _round(_finding("a")), None, None)
    [held] = run["gate_round_log"]
    assert held["findings"] == [_finding("a"), late] and held["late_calls"] == [[1, 2]]
    assert ship_events.add_findings(run, [late]) == {}
    assert ship_events.record_round(run, _round(_finding("a")), None, None) == {}


def test_a_new_sha_a_different_entry_or_a_finished_round_each_append(state):
    p = str(state)
    server.ship_gate_round(p, entry=_round(_finding("a")))
    server.ship_gate_round(p, entry={**_round(_finding("b")), "reviewed_sha": "def"})
    assert yaml.safe_load(state.read_text())["gate_rounds_total"] == 2, "X then Y are two rounds"
    server.ship_gate_round(p, entry={**_round(_finding("c")), "reviewed_sha": "def"})
    log = yaml.safe_load(state.read_text())["gate_round_log"]
    assert len(log) == 3 and log[1]["findings"] == [_finding("b")], "a different entry at Y keeps Y's findings"
    server.ship_gate_round(p, human_thread_fix=False, next_round_causes=["gate-finding"])
    server.ship_gate_round(p, entry={**_round(_finding("c")), "reviewed_sha": "def"})
    assert yaml.safe_load(state.read_text())["gate_rounds_total"] == 4, "Y after a finished Y is a new round"


def _finished(*rounds: dict[str, Any]) -> dict[str, Any]:
    """A run whose given rounds are recorded one after the other, each finished without a human-thread fix and
    with every accepted fix in place."""
    run: dict[str, Any] = {"phase_active": "GATE", "gate_rounds_total": 0, "gate_round_log": []}
    for entry in rounds:
        run |= ship_events.record_round(run, entry, None, None)
        run |= ship_events.finish_round(run, False, ["gate-finding"], FIXED)
    return run


def test_a_ruling_word_outside_the_list_is_kept_and_counts_for_nothing(state):
    """The round lands and each call names the word in a label."""
    p = str(state)
    unknown = [server.ship_gate_round(p, entry=_round(_finding("k", "fix-later")))["illegal"]]
    unknown.append(server.ship_gate_round(p, findings=[_finding("late", "fix-later")])["illegal"])
    out = server.ship_gate_round(p, human_thread_fix=False, next_round_causes=["gate-finding"])
    held = yaml.safe_load(state.read_text())["gate_round_log"][0]["findings"]
    assert [f["disposition"] for f in held] == ["fix-later", "fix-later"]
    assert out["budget"]["used"] == 0 and out["prior_accepts"] == {} and out["next_review"] == "round", out
    named = "disposition 'fix-later' not in ['accepted', 'deferred', 'escalated', 'rejected']"
    assert unknown == [[f"SHIP-S10 finding k {named}"], [f"SHIP-S10 finding late {named}"]]


def test_what_a_ruling_written_accept_does_to_the_budget_and_recurrences():
    """`accept`, the word reviewers are told to write, counts as `accepted` does."""
    three = _finished(*[_round(_finding("k", "accept"))] * 3)
    derived = ship_events.derive(three, cap=3)
    assert [r["findings"][0]["disposition"] for r in three["gate_round_log"]] == ["accepted"] * 3
    assert derived["budget"] == {"used": 3, "cap": 3, "left": 0, "base": 0}
    assert derived["prior_accepts"] == {"k": 3} and derived["breaking_recurrences"] == ["k"]


@pytest.mark.parametrize("named", [{"finding": "T1"}, {"issue": "the lock is never freed"}], ids=["finding", "issue"])
def test_a_late_call_sent_twice_whose_rows_say_which_finding_they_are(state, named):
    """The repeat changes nothing."""
    p = str(state)
    server.ship_gate_round(p, entry=_round(_finding("a")))
    late = [{**_finding("late"), **named}, {**_finding("late", "rejected"), **named}]
    server.ship_gate_round(p, findings=late)
    server.ship_gate_round(p, findings=late)
    assert yaml.safe_load(state.read_text())["gate_round_log"][0]["findings"] == [_finding("a"), *late]


def test_two_late_calls_with_equal_rows_that_name_no_finding_both_stand(state):
    """Labels alone cannot tell a repeat from a second thread with the same cause."""
    p = str(state)
    server.ship_gate_round(p, entry=_round(_finding("a")))
    server.ship_gate_round(p, findings=[_finding("late")])
    server.ship_gate_round(p, findings=[_finding("late")])
    held = yaml.safe_load(state.read_text())["gate_round_log"][0]["findings"]
    assert held == [_finding("a"), _finding("late"), _finding("late")]


def test_an_escalation_without_a_ruling_in_a_finished_round():
    """A breaking finding that waits for the owner keeps the review open, as an accepted one does."""
    waiting = {**_finding("k"), "disposition": None, "escalate": "owner-choice"}
    low = _finding("low", "deferred", impact="non-breaking")
    run = _finished(_round(waiting, low))
    derived = ship_events.derive(run, cap=3)
    assert run["gate_round_log"][0]["findings"][0] == {**waiting, "disposition": "escalated"}
    assert derived["budget"]["used"] == 1
    assert derived["next_review"] == "round"
    assert derived["prior_accepts"] == {"k": 1, "low": 1}


@pytest.mark.parametrize(
    ("sent", "held"),
    [
        ("accept", "accepted"),
        ("accepted", "accepted"),
        ("reject", "rejected"),
        ("rejected", "rejected"),
        ("defer", "deferred"),
        ("deferred", "deferred"),
        ("escalated", "escalated"),
    ],
)
def test_the_log_holds_one_word_for_each_ruling_from_an_entry_and_from_a_late_call(state, sent, held):
    p = str(state)
    assert server.ship_gate_round(p, entry=_round(_finding("a", sent, "non-breaking")))["illegal"] == []
    assert server.ship_gate_round(p, findings=[_finding("late", sent, "non-breaking")])["illegal"] == []
    rows = yaml.safe_load(state.read_text())["gate_round_log"][0]["findings"]
    assert rows == [_finding("a", held, "non-breaking"), _finding("late", held, "non-breaking")]


@pytest.mark.parametrize("escalate", [{}, {"escalate": None}, {"escalate": "none"}], ids=["left-out", "null", "none"])
def test_a_finding_nobody_ruled_on_or_escalated_is_named(escalate):
    unruled = {**_finding("k"), "disposition": None, **escalate}
    run = ship_events.record_round(SEED, _round(unruled), None, None)
    assert run["gate_round_log"][0]["findings"] == [unruled]
    assert [label.split(" not in")[0] for label in run["transition_log"][0]["illegal"]] == [
        "SHIP-S10 finding k disposition None"
    ]


def test_an_escalated_key_recurs_only_when_it_is_breaking():
    waiting = {**_finding("k"), "disposition": None, "escalate": "plan-contract"}
    mild = {**waiting, "impact": "non-breaking"}
    assert ship_events.derive(_finished(*[_round(waiting)] * 2, _round(K)), 5)["prior_accepts"] == {"k": 3}
    twice = _finished(*[_round(waiting)] * 2)
    again = twice | ship_events.record_round(twice, _round(_finding("k", "rejected")), None, None)
    assert ship_events.derive(again, 5)["breaking_recurrences"] == ["k"], "two rounds left it with the owner"
    derived = ship_events.derive(_finished(_round(mild, _finding("low", "deferred", impact="non-breaking"))), 5)
    assert derived["budget"]["used"] == 0 and derived["prior_accepts"] == {"low": 1}
    assert derived["next_review"] == "round", "a small one waits for its ruling too"


def test_a_breaking_finding_an_older_build_deferred_spends_no_budget_and_still_counts_for_recurrence():
    log = [{**_round(_finding("k", "defer", "breaking")), "round": 1, "human_thread_fix": False}]
    derived = ship_events.derive({"gate_round_log": log}, 5)
    assert derived["budget"]["used"] == 0 and derived["prior_accepts"] == {"k": 1}


def test_a_round_an_older_build_finished_keeps_its_count_and_its_small_fixes_get_a_pass():
    log = [{**_round(SMALL), "round": 1, "human_thread_fix": False, "next_round_causes": []}]
    derived = ship_events.derive({"gate_round_log": log}, 5)
    assert derived["budget"]["used"] == 0
    assert (derived["next_review"], derived["covered_sha"]) == ("round", None), "nobody said which head has them"


STORED_ACCEPT = {**_round(_finding("k", "accept")), "terminal_pass": False}
"""A round as release 1.64.0 stores it when its worker wrote `accept`."""


def test_accept_in_rounds_an_older_build_stored_counts_once_each_and_is_not_rewritten():
    log = [{**STORED_ACCEPT, "round": n, "human_thread_fix": False} for n in (1, 2)]
    run: dict[str, Any] = {**SEED, "gate_rounds_total": 3, "gate_round_log": [*log, {**STORED_ACCEPT, "round": 3}]}
    derived = ship_events.derive(run, cap=3)
    assert derived["budget"]["used"] == 3 and derived["breaking_recurrences"] == ["k"], derived
    for word in ("accept", "accepted"):
        assert ship_events.record_round(run, _round(_finding("k", word)), None, None) == {}, "the open round, re-sent"
    run |= ship_events.finish_round(run, False, ["gate-finding"])
    run |= ship_events.record_round(run, _round(_finding("new")), None, None)
    assert run["gate_round_log"][:2] == log, "a finished round stays as it was stored"
    assert ship_events.derive(run, cap=5)["budget"]["used"] == 4


def test_an_open_round_an_older_build_capped_for_one_word_only_is_known_again():
    """1.64.0 capped the key ruled `accepted`, and not the one ruled `accept`, in one round."""
    nb = {key: _finding(key, word, impact="non-breaking") for key, word in (("a", "accepted"), ("b", "accept"))}
    run = _twice_accepted(nb["a"], nb["b"])
    capped = {**nb["a"], "disposition": "deferred", "reason": "recurrence"}
    run["gate_round_log"].append({**_round(capped, nb["b"]), "terminal_pass": False, "round": 3})
    run["gate_rounds_total"] = 3
    assert ship_events.record_round(run, _round(nb["a"], nb["b"]), None, None) == {}
    derived = ship_events.derive(run, 5)
    assert derived["prior_accepts"] == {"a": 3, "b": 3} and derived["next_review"] == "none"


def test_a_ruling_that_is_no_word_in_a_hand_written_log_does_not_stop_a_read():
    log = [{"round": 1, "human_thread_fix": False, "findings": [{**_finding("k"), "disposition": ["accepted"]}]}]
    assert ship_events.derive({"gate_round_log": log}, 5)["budget"]["used"] == 0


@pytest.mark.parametrize(
    ("issue", "held"),
    [
        ("The lock\r\n  is never\tfreed.\n", "The lock is never freed."),
        ("x" * 300, "x" * 300),
        ("x" * 301, "x" * 299 + "…"),
        ("x" * 298 + " yy zz", "x" * 298 + "…"),
    ],
    ids=["lines", "fits", "cut", "cut-at-a-space"],
)
def test_the_log_holds_one_line_of_an_issue_and_knows_the_whole_one_again(state, issue, held):
    p = str(state)
    a, late = ({**_finding(key), "finding": f"{key} = S1", "issue": issue} for key in ("a", "late"))
    server.ship_gate_round(p, entry=_round(a))
    server.ship_gate_round(p, findings=[late])
    log = yaml.safe_load(state.read_text())["gate_round_log"]
    assert log[0]["findings"] == [{**a, "issue": held}, {**late, "issue": held}]
    server.ship_gate_round(p, entry=_round(a))
    server.ship_gate_round(p, findings=[late])
    server.ship_gate_round(p, entry=_round({**a, "issue": held}))
    assert yaml.safe_load(state.read_text())["gate_round_log"] == log, "sent whole or as stored, it is the same round"


def test_an_open_round_an_older_build_stored_with_whole_issues_is_known_again():
    whole = {**_finding("a"), "issue": "first line\n" + "x" * 400}
    log = [{**_round(whole), "terminal_pass": False, "round": 1}]
    run = {**SEED, "gate_rounds_total": 1, "gate_round_log": log}
    assert ship_events.record_round(run, _round(whole), None, None) == {}


def test_only_a_whole_late_call_that_names_its_findings_is_a_repeat():
    t1, t2, t3 = ({**_finding("late", impact="non-breaking"), "finding": f"T{n}"} for n in (1, 2, 3))
    run = {**SEED, **ship_events.record_round(SEED, _round(t3), None, None)}

    def added(*rows: dict[str, Any]) -> list[str]:
        nonlocal run
        before = len(run["gate_round_log"][-1]["findings"])
        run |= ship_events.add_findings(run, list(rows))
        return [f.get("finding", "-") for f in run["gate_round_log"][-1]["findings"][before:]]

    assert added(t1, t2) == ["T1", "T2"]
    assert added(t3) == ["T3"], "the entry brought an equal row, and no late call did"
    assert added(t1, t2) == [], "also when another call came between"
    assert added(t2) == ["T2"], "a part of a call is no repeat of it"
    assert added(t2, t1) == ["T2", "T1"]
    unnamed = _finding("late")
    assert added(t1, unnamed) == ["T1", "-"] and added(t1, unnamed) == ["T1", "-"], "one row names no finding"
    assert added() == []
    run |= ship_events.finish_round(run, False, ["gate-finding"])
    assert added(t1, t2) == [] and "transition_log" not in run, "a repeat is one after the finish too"
    assert added(t3, t1) == ["T3", "T1"]
    assert run["transition_log"][-1]["illegal"] == ["SHIP-S08 findings added to round 1 after it finished"]
    assert added(t3, t1) == [], "also when it came after the finish"


@pytest.mark.parametrize("opened", [{}, {"opened_by": "gate_stop"}], ids=["recorded", "gate-stop"])
def test_a_late_call_whose_row_an_older_build_deferred_for_recurrence_is_known_again(opened):
    late = {**K, "finding": "T1"}
    held = {**late, "disposition": "deferred", "reason": "recurrence"}
    log = [{**_round(held), **opened, "terminal_pass": False, "round": 1, "late_calls": [[0, 1]]}]
    run = {**SEED, "gate_rounds_total": 1, "gate_round_log": log}
    assert ship_events.add_findings(run, [late]) == {}
    if opened:
        [filled] = ship_events.record_round(run, _round(late), None, None)["gate_round_log"]
        assert filled["findings"] == [late], "the entry brings that row, so it stands once"


SHARED = ("rounds_total", "prior_accepts")
"""What a `derive` here and release 1.64.0's answer alike. That release spends budget only on the word `breaking`, so it
counts an open round and a human-thread fix of this build, and not a finished round's `serious` finding."""


def _shared(derived: dict[str, Any]) -> dict[str, Any]:
    return {key: derived[key] for key in SHARED}


ROUNDS = Path(__file__).parent / "fixtures" / "ship_state" / "rounds-for-1.64.0.yaml"
RELEASE_RUN = """
import json, sys
from pathlib import Path
from sy_tools import ship_events

assert Path(ship_events.__file__).is_relative_to(Path.cwd()), ship_events.__file__
version = json.loads(Path(".claude-plugin/plugin.json").read_text())["version"]
assert version == "1.64.0", version
state, calls = json.load(sys.stdin)
answers = [ship_events.derive(state, 5)]
for verb, *arguments in calls:
    state |= getattr(ship_events, verb)(state, *arguments)
    answers.append(ship_events.derive(state, 5))
print(json.dumps([state, answers]))
"""


def _by_the_release(state: dict[str, Any], *calls: list[Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The state after `calls` by release 1.64.0's own verbs, and what its `derive` reads before them and after each."""
    done = subprocess.run(
        [sys.executable, "-c", RELEASE_RUN],
        cwd=RELEASE,
        input=json.dumps([state, calls]),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    after, answers = json.loads(done.stdout)
    return after, answers


def _written_here() -> dict[str, Any]:
    """Four rounds with every ruling but an escalation, in the words a reviewer writes, the last one still open."""
    k = {**_finding("k", "accept"), "finding": "G1 = S1", "file": "a.py", "line": "3-9", "issue": "One\nof two lines"}
    low = _finding("low", "accept", impact="non-breaking")
    late = {**_finding("t", "defer", impact="non-breaking"), "source": "human", "finding": "T1"}
    run = _finished(_round(k, _finding("no", "reject")), _round(low), _round(k, low))
    run |= ship_events.record_round(run, _round(low), None, None)
    return run | ship_events.add_findings(run, [late])


def test_the_rounds_this_build_writes_have_the_stored_shape_and_count():
    """The stored `read_by_1_64_0` is what that release's `derive` answered on the stored state."""
    stored = yaml.safe_load(ROUNDS.read_text(encoding="utf-8"))
    assert _written_here() == stored["state"], "the shape changed: run 1.64.0's derive on it, and store both again"
    assert _shared(ship_events.derive(stored["state"], 5)) == _shared(stored["read_by_1_64_0"])
    assert ship_events.derive(stored["state"], 5)["budget"] == {"used": 3, "cap": 5, "left": 2, "base": 0}
    assert stored["read_by_1_64_0"]["budget"]["used"] == 1


@release
def test_release_1_64_0_opens_the_rounds_this_build_writes_counts_their_accepts_and_goes_on():
    stored = yaml.safe_load(ROUNDS.read_text(encoding="utf-8"))
    after, answers = _by_the_release(
        _written_here(),
        ["finish_round", False, ["gate-finding"]],
        ["record_round", _round(_finding("new")), None, None],
    )
    assert answers[0] == stored["read_by_1_64_0"]
    assert [a["budget"]["used"] for a in answers] == [1, 0, 1], "only the open round counts there"
    assert after["gate_rounds_total"] == 5 and "transition_log" not in after
    here = ship_events.derive(after, 5)
    assert _shared(here) == _shared(answers[-1]), "and this build reads what that release went on with"
    assert here["budget"]["used"] == 3, "round 4 fixed nothing breaking"
    assert here["next_review"] == "round"


@release
def test_release_1_64_0_opens_an_escalated_round_and_does_not_count_it():
    """The one ruling that release has no word for: once the round is finished, only this build spends budget on it."""
    waiting = {**_finding("k"), "disposition": None, "escalate": "owner-choice"}
    run = {**SEED, **ship_events.record_round(SEED, _round(waiting), None, None)}
    after, answers = _by_the_release(run, ["finish_round", False, []])
    assert [a["budget"]["used"] for a in answers] == [1, 0]
    assert ship_events.derive(after, 5)["budget"]["used"] == 1


@release
def test_release_1_64_0_stores_accept_as_the_tests_here_hold_it():
    after, answers = _by_the_release(SEED, ["record_round", _round(_finding("k", "accept")), None, None])
    assert after["gate_round_log"] == [{**STORED_ACCEPT, "round": 1}]
    after, answers = _by_the_release(after, ["finish_round", False, []])
    assert answers[-1]["budget"]["used"] == 0 and ship_events.derive(after, 5)["budget"]["used"] == 1


RELEASE_CALLS = """
import asyncio, json, sys
from pathlib import Path
import mcp
from sy_tools import server

assert Path(server.__file__).is_relative_to(Path.cwd()), server.__file__
version = json.loads(Path(".claude-plugin/plugin.json").read_text())["version"]
assert version == "1.64.0", version
server.config.get = lambda key: 5

async def main():
    async with mcp.Client(server.mcp) as client:
        done = [await client.call_tool("ship_gate_round", call) for call in json.load(sys.stdin)]
    print(json.dumps([[result.is_error, result.content[0].text] for result in done]))

asyncio.run(main())
"""


def _called_on_the_release(*calls: dict[str, Any]) -> list[tuple[bool, str]]:
    """What release 1.64.0's own server answers to each `ship_gate_round` call: whether it refused, and its text."""
    done = subprocess.run(
        [sys.executable, "-c", RELEASE_CALLS],
        cwd=RELEASE,
        input=json.dumps(calls),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    return [(refused, text) for refused, text in json.loads(done.stdout)]


@release
def test_release_1_64_0_drops_an_argument_it_does_not_know_without_a_word(state):
    """So an entry with no `findings` is refused there, and one with an empty list would be an empty round."""
    p, files = str(state), ["/r/abc-dispositions-1.md"]
    bare = {"reviewed_sha": "abc", "verdict": "CHANGES"}
    refused, late, empty = _called_on_the_release(
        {"path": p, "entry": bare, "rulings": files},
        {"path": p, "rulings": files},
        {"path": p, "entry": {**bare, "findings": []}, "rulings": files},
    )
    assert refused[0] and "SHIP-S01 round entry missing findings" in refused[1]
    assert not late[0] and json.loads(late[1])["rounds_total"] == 0 and "recorded" not in json.loads(late[1])
    assert not empty[0] and json.loads(empty[1])["rounds_total"] == 1 and "recorded" not in json.loads(empty[1])
    assert yaml.safe_load(state.read_text())["gate_round_log"][0]["findings"] == []
    [added] = _called_on_the_release({"path": p, "findings": [_finding("k")]})
    assert json.loads(added[1])["rounds_total"] == 1, "the rows go in as late findings, and make no second round"


SHA = "0123456789abcdef0123456789abcdef01234567"
RULED = {
    **_finding("lock", "accept"),
    "finding": "G1 = S1",
    "file": "app/queue.py",
    "line": "12-20",
    "issue": "The lock is never freed\nwhen the write fails.",
    "fix": "Free it in a `finally`.",
    "enumerate": "none — one lock",
}
NIT = {
    **_finding("name", "accept", impact="non-breaking"),
    "finding": "G2",
    "kind": "taste",
    "severity": "NIT",
    "issue": "`q` is a short name.",
    "fix": "Call it `queue`.",
    "enumerate": "none — one name",
}
DECLINED = {
    **_finding("style", "reject", impact="non-breaking"),
    "finding": "S2",
    "source": "repo-review",
    "issue": "A loop could be a comprehension.",
    "why": "It reads well.",
}
WAITING = {
    **_finding("limit"),
    "finding": "G3",
    "kind": "spec_gap",
    "disposition": None,
    "issue": "Nobody said how long a job waits.",
    "escalate": "owner-choice",
    "options": ["an hour", "a config field"],
}
LATE = {
    **_finding("thread", "accept", impact="non-breaking"),
    "finding": "T1",
    "source": "automated-reviewer",
    "issue": "The log line lacks the job's id.",
}


@pytest.fixture
def ruled(state, monkeypatch):
    """Saves rows with `rulings_file`, as a reviewer does, and gives the path."""
    monkeypatch.setattr(server.config, "repo_scratch_dir", lambda: state.parent)
    monkeypatch.setattr(server.config, "repo_name", lambda: "app")
    return lambda *rows, sha=SHA: str(server.rulings_file(sha, list(rows))["path"])


def _entry(**fields: Any) -> dict[str, Any]:
    return {"reviewed_sha": SHA, "verdict": "CHANGES", **fields}


def _held(state: Path) -> list[dict[str, Any]]:
    return yaml.safe_load(state.read_text())["gate_round_log"]


def _words(findings: list[dict[str, Any]]) -> list[tuple[str, str]]:
    return [(f["finding"], f["disposition"]) for f in findings]


def test_a_round_from_files_logs_the_labels_of_the_same_rulings_sent_inline(state, ruled):
    p, rows = str(state), [RULED, NIT, DECLINED, WAITING]
    seed = state.read_text()
    inline = server.ship_gate_round(p, entry=_entry(findings=rows))
    labels = ("root_cause_key", "source", "kind", "severity", "impact", "disposition", "escalate", "reason")
    wanted = [{name: f.get(name) for name in labels} for f in _held(state)[0]["findings"]]
    state.write_text(seed)
    one, two = ruled(RULED, NIT), ruled(DECLINED, WAITING)
    out = server.ship_gate_round(p, entry=_entry(), rulings=[one, two], phase_checkpoint={"pushed": "c1"})
    [held] = _held(state)
    assert [{name: f.get(name) for name in labels} for f in held["findings"]] == wanted
    assert {k: v for k, v in out.items() if k != "elapsed_seconds"} == {
        k: v for k, v in inline.items() if k != "elapsed_seconds"
    }
    assert held["findings"][0] == {
        "finding": "G1 = S1",
        "source": "gate",
        "kind": "build_defect",
        "severity": "MED",
        "impact": "serious",
        "disposition": "accepted",
        "root_cause_key": "lock",
        "file": "app/queue.py",
        "line": "12-20",
        "issue": "The lock is never freed when the write fails.",
    }
    assert [(f["file"], f["write"] in f["file"], f["rows"]) for f in held["rulings"]] == [
        (one, True, [0, 2]),
        (two, True, [2, 4]),
    ]
    assert yaml.safe_load(state.read_text())["phase_checkpoint"] == {"pushed": "c1"}


def test_the_answer_lists_what_the_round_holds_and_of_a_late_call_what_it_added(state, ruled):
    p, one, late = str(state), ruled(RULED, WAITING), ruled(LATE)
    first = server.ship_gate_round(p, entry=_entry(), rulings=[one])
    assert first["recorded"] == [
        {
            "finding": "G1 = S1",
            "key": "lock",
            "source": "gate",
            "kind": "build_defect",
            "severity": "MED",
            "impact": "serious",
            "disposition": "accepted",
        },
        {
            "finding": "G3",
            "key": "limit",
            "source": "gate",
            "kind": "spec_gap",
            "severity": "MED",
            "impact": "serious",
            "disposition": "escalated",
        },
    ]
    assert _words(server.ship_gate_round(p, rulings=[late])["recorded"]) == [("T1", "accepted")]
    again = server.ship_gate_round(p, rulings=[late])
    assert again["recorded"] == [] and first["reviewed_sha"] == again["reviewed_sha"] == SHA, "retro reads the commit"
    thread = {**_finding("human"), "source": "human", "finding": "T2"}
    assert _words(server.ship_gate_round(p, findings=[thread])["recorded"]) == [("T2", "accepted")]
    assert server.ship_gate_round(p, findings=[thread])["recorded"] == []
    again = server.ship_gate_round(p, entry=_entry(), rulings=[one])
    assert [f["finding"] for f in again["recorded"]] == ["G1 = S1", "G3", "T1", "T2"]
    assert "recorded" not in server.ship_gate_round(p)
    assert "recorded" not in server.ship_gate_round(p, human_thread_fix=False, next_round_causes=["gate-finding"])
    assert len(_held(state)) == 1


def test_a_file_brings_its_rows_once_however_often_it_is_sent(state, ruled):
    p, one, two = str(state), ruled(RULED), ruled(DECLINED)
    server.ship_gate_round(p, entry=_entry(), rulings=[one, two, one])
    before = state.read_text()
    repeats: list[dict[str, Any]] = [{"entry": _entry()}, {}, {}]
    for again, files in zip(repeats, ([two, one], [one], [two, two]), strict=True):
        server.ship_gate_round(p, rulings=files, **again)
        assert state.read_text() == before, again
    server.ship_gate_round(p, rulings=[one, late := ruled(LATE), late])
    assert [f["finding"] for f in _held(state)[0]["findings"]] == ["G1 = S1", "S2", "T1"]
    assert _held(state)[0]["rulings"][2] == {
        "file": late,
        "write": Path(late).stem.rpartition("-")[2],
        "rows": [2, 3],
        "holds": [["T1", "thread"]],
    }


def test_deferred_is_part_of_the_recording_call_and_changes_while_the_round_is_open(state, ruled):
    p, one = str(state), ruled({**RULED, "impact": "non-breaking"}, NIT, DECLINED)
    nit, lock = {"path": one, "finding": "G2"}, {"path": one, "finding": "G1 = S1"}

    def sent(**given: Any) -> list[str]:
        out = server.ship_gate_round(p, entry=_entry(), rulings=[one], **given)
        assert len(_held(state)) == 1 and out["illegal"] == []
        return [word for _, word in _words(out["recorded"])]

    assert sent(deferred=[nit]) == ["accepted", "deferred", "rejected"]
    assert sent() == ["accepted", "deferred", "rejected"], "left out, it changes nothing"
    assert sent(deferred=[lock], phase_checkpoint={"pushed": "c2"}) == ["deferred", "accepted", "rejected"]
    assert yaml.safe_load(state.read_text())["phase_checkpoint"] == {"pushed": "c2"}
    assert sent(deferred=[]) == ["accepted", "accepted", "rejected"]
    before = state.read_text()
    for wrong in (
        [{"path": one, "finding": "S2"}],
        [{"path": one, "finding": "G9"}],
        [{"path": "/x", "finding": "G2"}],
    ):
        with pytest.raises(server.ToolError, match=r"^deferred: .* Nothing was written"):
            server.ship_gate_round(p, entry=_entry(), rulings=[one], deferred=wrong)
    assert state.read_text() == before


@pytest.mark.parametrize(
    ("deferred", "word"),
    [(None, "deferred"), ([], "accepted"), (["G2"], "deferred")],
    ids=["left-out", "empty", "same"],
)
def test_an_entry_sent_again_after_a_late_file_is_the_same_round(state, ruled, deferred, word):
    p, one, late = str(state), ruled(RULED, NIT), ruled(LATE)
    server.ship_gate_round(p, entry=_entry(), rulings=[one], deferred=[{"path": one, "finding": "G2"}])
    server.ship_gate_round(p, rulings=[late], deferred=[{"path": late, "finding": "T1"}])
    given = None if deferred is None else [{"path": one, "finding": finding} for finding in deferred]
    out = server.ship_gate_round(p, entry=_entry(), rulings=[one], deferred=given)
    assert _words(out["recorded"]) == [("G1 = S1", "accepted"), ("G2", word), ("T1", "deferred")]
    assert out["rounds_total"] == 1 and len(_held(state)) == 1


def test_a_late_files_deferral_changes_only_in_a_call_that_answers_with_the_whole_round(state, ruled):
    p, one, late = str(state), ruled(RULED), ruled(LATE)
    server.ship_gate_round(p, entry=_entry(), rulings=[one])
    thread = [{"path": late, "finding": "T1"}]
    server.ship_gate_round(p, rulings=[late], deferred=thread)
    assert server.ship_gate_round(p, rulings=[late], deferred=thread)["recorded"] == []
    before = state.read_text()
    with pytest.raises(
        server.ToolError, match="would change rows that the round has: send new files alone, then `entry`"
    ):
        server.ship_gate_round(p, rulings=[late], deferred=[])
    assert state.read_text() == before
    out = server.ship_gate_round(p, entry=_entry(), rulings=[one, late], deferred=[])
    assert _words(out["recorded"]) == [("G1 = S1", "accepted"), ("T1", "accepted")] and len(_held(state)) == 1
    server.ship_gate_round(p, human_thread_fix=False, next_round_causes=["gate-finding"])
    with pytest.raises(server.ToolError, match="the round is finished, so leave them as they are"):
        server.ship_gate_round(p, rulings=[late], deferred=thread)


def test_another_file_is_a_new_round_but_another_verdict_or_a_finish_is_not(state, ruled):
    p, one, two = str(state), ruled(RULED), ruled(RULED)
    server.ship_gate_round(p, entry=_entry(), rulings=[one])
    server.ship_gate_round(p, entry=_entry(), rulings=[two])
    with pytest.raises(server.ToolError, match=f"{one} is in round 1"):
        server.ship_gate_round(p, entry=_entry(), rulings=[two, one])
    server.ship_gate_round(p, entry=_entry(verdict="safe"), rulings=[two])
    server.ship_gate_round(p, human_thread_fix=False, next_round_causes=["gate-finding"])
    server.ship_gate_round(p, entry=_entry(verdict="safe"), rulings=[two])
    assert [f["file"] for entry in _held(state) for f in entry["rulings"]] == [one, two]


FINISHED: dict[str, Any] = {"human_thread_fix": False, "next_round_causes": ["gate-finding"]}


def _files(state: Path) -> list[list[str]]:
    return [[f["file"] for f in entry.get("rulings", [])] for entry in _held(state)]


def test_an_entry_that_names_a_file_of_the_open_round_is_that_round_whatever_its_verdict_says(state, ruled):
    p, one, two, three = str(state), ruled(RULED, NIT), ruled({**DECLINED, "source": "linter"}), ruled(LATE)
    server.ship_gate_round(p, entry=_entry(), rulings=[one])
    nit = [{"path": one, "finding": "G2"}]
    out = server.ship_gate_round(p, entry=_entry(verdict="not safe: two"), rulings=[one], deferred=nit)
    assert _words(out["recorded"]) == [("G1 = S1", "accepted"), ("G2", "deferred")]
    out = server.ship_gate_round(p, entry=_entry(verdict="not safe"), rulings=[one, two])
    assert [f["finding"] for f in out["recorded"]] == ["G1 = S1", "G2", "S2"]
    assert [label.startswith("SHIP-S10 finding style source 'linter'") for label in out["illegal"]] == [True]
    out = server.ship_gate_round(p, entry=_entry(), rulings=[three, two])
    assert _files(state) == [[one, two, three]] and out["rounds_total"] == 1
    assert (out["budget"]["used"], out["prior_accepts"]) == (1, {"lock": 1, "name": 1, "thread": 1})
    server.ship_gate_round(p, entry=_entry(), rulings=[ruled(RULED)])
    assert len(_held(state)) == 2, "files that the round has not are a new pass"


def test_a_finished_round_sent_again_changes_nothing_and_the_run_goes_on(state, ruled):
    """As a worker does that takes over: it is told what stands, and no file of its round stops it."""
    p, one = str(state), ruled(RULED, NIT)
    server.ship_gate_round(p, entry=_entry(), rulings=[one])
    before = state.read_text()
    server.ship_gate_round(p, **FINISHED)
    done = state.read_text()
    Path(one).unlink()
    out = server.ship_gate_round(p, entry=_entry(verdict="again"), rulings=[one])
    assert state.read_text() == done and out["budget"]["used"] == 1
    assert _words(out["recorded"]) == [("G1 = S1", "accepted"), ("G2", "accepted")]
    with pytest.raises(server.ToolError, match="the round is finished, so leave them as they are"):
        server.ship_gate_round(p, entry=_entry(), rulings=[one], deferred=[{"path": one, "finding": "G2"}])
    server.ship_gate_round(p, entry=_entry(reviewed_sha="f" * 40), rulings=[ruled(RULED, sha="f" * 40)])
    assert len(_held(state)) == 2
    state.write_text(before)
    assert server.ship_gate_round(p, entry=_entry(), rulings=[one])["rounds_total"] == 1, "the state went back a step"
    state.write_text(yaml.safe_dump(SEED))
    with pytest.raises(server.ToolError, match=r"is not there\. Nothing was written\. .*`entry\.findings`"):
        server.ship_gate_round(p, entry=_entry(), rulings=[one])


@pytest.mark.parametrize(
    "again", ["entry", "with-a-new-file", "with-a-late-one", "late", "another-commit", "hook-entry"]
)
def test_a_file_of_another_round_is_refused_with_that_rounds_number(state, ruled, again):
    p, one, new = str(state), ruled(RULED), ruled(LATE)
    server.ship_gate_round(p, entry=_entry(), rulings=[one])
    server.ship_gate_round(p, **FINISHED)
    if again in ("late", "hook-entry"):
        run = yaml.safe_load(state.read_text())
        state.write_text(yaml.safe_dump(run | (ship_events.open_round(run, SHA, "x", "/v/2") or {})))
    elif again in ("entry", "with-a-late-one"):
        server.ship_gate_round(p, entry=_entry(), rulings=[ruled(DECLINED)])
        server.ship_gate_round(p, rulings=[new])
    before = state.read_text()
    given: dict[str, Any] = {"entry": _entry(reviewed_sha="f" * 40 if again == "another-commit" else SHA)}
    given = {} if again == "late" else given
    sent = [one, new] if again.startswith("with") else [one]
    with pytest.raises(server.ToolError) as refused:
        server.ship_gate_round(p, rulings=sent, **given)
    assert str(refused.value).startswith(f"`rulings`: {one} is in round 1, so its findings are recorded: do not")
    assert new not in str(refused.value) and state.read_text() == before
    Path(one).unlink()
    with pytest.raises(server.ToolError, match="is in round 1, so its findings are recorded: do not"):
        server.ship_gate_round(p, rulings=sent, **given)


def _hooked(state: Path) -> None:
    """The hook opens a round over `SHA`."""
    run = yaml.safe_load(state.read_text())
    n = len(run["gate_round_log"])
    state.write_text(yaml.safe_dump(run | (ship_events.open_round(run, SHA, "x", f"/v/{n}") or {})))


def test_a_finished_round_that_only_late_files_filled_is_known_by_them(state, ruled):
    """And a pass with a file of its own is a new round there, as is one whose round the hook opens."""
    p, late, new = str(state), ruled(LATE), ruled(RULED)
    _hooked(state)
    server.ship_gate_round(p, rulings=[late])
    server.ship_gate_round(p, **FINISHED)
    before = state.read_text()
    out = server.ship_gate_round(p, entry=_entry(), rulings=[late])
    assert state.read_text() == before and _words(out["recorded"]) == [("T1", "accepted")]
    with pytest.raises(server.ToolError, match="the round is finished, so leave them as they are"):
        server.ship_gate_round(p, entry=_entry(), rulings=[late], deferred=[{"path": late, "finding": "T1"}])
    with pytest.raises(server.ToolError, match="is in round 1"):
        server.ship_gate_round(p, entry=_entry(), rulings=[late, new])
    assert server.ship_gate_round(p, entry=_entry(), rulings=[new])["rounds_total"] == 2
    state.write_text(before)
    _hooked(state)
    with pytest.raises(server.ToolError, match="is in round 1"):
        server.ship_gate_round(p, entry=_entry(), rulings=[late])


def _over_the_late(state: Path, *rows: dict[str, Any]) -> None:
    """What release 1.64.0 leaves of a round of the hook when it records the entry: `rows` in place of all findings."""
    run = yaml.safe_load(state.read_text())
    run["gate_round_log"][-1] |= _entry(findings=list(rows)) | {"recorded": True}
    state.write_text(yaml.safe_dump(run))


def test_a_late_file_whose_rows_an_older_build_wrote_over_is_named_until_they_are_back(state, ruled):
    p, late = str(state), ruled(LATE, NIT)
    _hooked(state)
    assert server.ship_gate_round(p, rulings=[late])["illegal"] == []
    _over_the_late(state, {k: v for k, v in RULED.items() if k != "finding"}, NIT)
    lost = [
        f"SHIP-S04 round 1 has lost findings of {late}: T1 (key thread). Send them as late `findings`, each with that "
        "`finding` and `root_cause_key`"
    ]
    assert server.ship_gate_round(p)["illegal"] == lost
    with pytest.raises(server.ToolError, match="deferred: T1 is not in"):
        server.ship_gate_round(p, entry=_entry(), rulings=[late], deferred=[{"path": late, "finding": "T1"}])
    assert server.ship_gate_round(p, **FINISHED)["illegal"] == lost
    _hooked(state)
    assert server.ship_gate_round(p)["illegal"] == lost, "also when another round follows"
    out = server.ship_gate_round(p, findings=[LATE])
    assert out["illegal"] == [] and _words(out["recorded"]) == [("T1", "accepted")]


def test_a_row_that_an_older_build_took_with_fewer_labels_is_not_named_as_lost(state, ruled):
    """1.64.0 asks for no `finding`, and stores a key that was sent as `none`."""
    p, keyless = str(state), {**NIT, "root_cause_key": None}
    _hooked(state)
    server.ship_gate_round(p, rulings=[ruled(LATE, keyless)])
    unnamed = {k: v for k, v in LATE.items() if k != "finding"}
    _over_the_late(state, unnamed, {**keyless, "root_cause_key": "None"})
    assert server.ship_gate_round(p)["illegal"] == []
    _over_the_late(state, {**LATE, "root_cause_key": None}, keyless, {**_finding("x"), "finding": ["no id"]})
    assert server.ship_gate_round(p)["illegal"] == []
    _over_the_late(state, {**LATE, "root_cause_key": "other"}, {**NIT, "finding": "other"})
    [label] = server.ship_gate_round(p)["illegal"]
    assert "T1 (key thread), G2 (key None). Send" in label, "another finding is another one"


def test_a_file_that_lost_many_rows_names_the_first_ten(state, ruled):
    _hooked(state)
    server.ship_gate_round(str(state), rulings=[ruled(*({**LATE, "finding": f"T{n}"} for n in range(12)))])
    _over_the_late(state)
    [label] = server.ship_gate_round(str(state))["illegal"]
    assert "T9 (key thread) and 2 more. Send" in label and "T10" not in label


@pytest.mark.parametrize("how", ["gone", "changed"])
def test_what_became_of_a_file_after_its_round_was_recorded_changes_nothing(state, ruled, how):
    p, one, late = str(state), ruled({**RULED, "impact": "non-breaking"}, NIT, WAITING), ruled(LATE)
    nit = [{"path": one, "finding": "G2"}]
    server.ship_gate_round(p, entry=_entry(), rulings=[one], deferred=nit)
    server.ship_gate_round(p, rulings=[late])
    before = state.read_text()
    for path in map(Path, (one, late)):
        path.unlink() if how == "gone" else path.write_text("x")
    server.ship_gate_round(p, entry=_entry(), rulings=[one])
    server.ship_gate_round(p, entry=_entry(), rulings=[one, late], deferred=nit)
    assert server.ship_gate_round(p, rulings=[late])["recorded"] == [] and state.read_text() == before
    out = server.ship_gate_round(p, entry=_entry(), rulings=[one], deferred=[{"path": one, "finding": "G1 = S1"}])
    words = ["deferred", "accepted", "escalated", "accepted"]
    assert [word for _, word in _words(out["recorded"])] == words and out["rounds_total"] == 1


def test_a_late_files_deferral_stands_in_the_call_that_fills_the_hooks_round(state, ruled):
    run = yaml.safe_load(state.read_text())
    state.write_text(yaml.safe_dump(run | (ship_events.open_round(run, SHA, "not safe", "/v/v1") or {})))
    p, one, late = str(state), ruled(RULED), ruled(LATE)
    server.ship_gate_round(p, rulings=[late])
    thread = [{"path": late, "finding": "T1"}]
    out = server.ship_gate_round(p, entry=_entry(), rulings=[one, late], deferred=thread)
    assert _words(out["recorded"]) == [("G1 = S1", "accepted"), ("T1", "deferred")]


def test_a_pass_without_findings_is_told_its_call(state):
    with pytest.raises(server.ToolError, match=re.escape("so with `findings: []` in `entry`")):
        server.ship_gate_round(str(state), entry=_entry(), rulings=[])
    assert server.ship_gate_round(str(state), entry=_entry(findings=[]))["rounds_total"] == 1


LABELLED = [
    ({"disposition": "none", "escalate": "owner-choice"}, "escalated", "serious", 1),
    ({"impact": "none"}, "accepted", "serious", 1),
    ({"impact": None}, "accepted", "serious", 1),
    ({"impact": "breaking (crash)"}, "accepted", "serious", 1),
    ({"impact": "major", "disposition": None, "escalate": "plan-contract"}, "escalated", "serious", 1),
    ({"impact": "breaking"}, "accepted", "serious", 1),
    ({"impact": "wrong-instruction"}, "accepted", "wrong-instruction", 1),
    ({"impact": "non-breaking"}, "accepted", "non-breaking", 0),
]


@pytest.mark.parametrize(("given", "ruling", "impact", "used"), LABELLED)
@pytest.mark.parametrize("way", ["file", "inline", "late", "stored"])
def test_a_missing_label_and_an_odd_impact_count_alike_on_every_way(state, ruled, given, ruling, impact, used, way):
    p, row, low = str(state), {**RULED, **given}, {**NIT, "disposition": "deferred"}
    if way == "file":
        out = server.ship_gate_round(p, entry=_entry(), rulings=[ruled(row)])
    elif way == "inline":
        out = server.ship_gate_round(p, entry=_entry(findings=[row]))
    elif way == "late":
        server.ship_gate_round(p, entry=_entry(findings=[]))
        out = server.ship_gate_round(p, findings=[row])
    else:
        log = [{**_entry(findings=[row]), "terminal_pass": False, "round": 1}]
        state.write_text(yaml.safe_dump({**SEED, "gate_rounds_total": 1, "gate_round_log": log}))
        out = server.ship_gate_round(p, entry=_entry(findings=[row]))
        assert out["rounds_total"] == 1, "a round of an older build is known again"
    assert [(f["disposition"], f["impact"]) for f in out["recorded"]] == [(ruling, impact)]
    server.ship_gate_round(p, findings=[low])
    out = server.ship_gate_round(p, **CLOSED)
    wanted = {"serious": "round", "wrong-instruction": "terminal", "non-breaking": "none"}[impact]
    assert (out["budget"]["used"], out["next_review"]) == (used, wanted)


def test_an_escalation_written_as_none_is_no_ruling():
    row = {**_finding("k"), "disposition": None}
    assert [ship_events.as_logged({**row, "escalate": word})["disposition"] for word in ("None", "x")] == [
        None,
        "escalated",
    ]


def test_findings_whose_key_is_the_word_none_share_no_cause(state):
    """Also in rounds that release 1.64.0 stored, beside a key that does recur."""
    rows = [_finding("none"), _finding("None", impact="non-breaking"), _finding("k")]
    log = [{**_round(*rows), "round": n, "human_thread_fix": False} for n in (1, 2)]
    state.write_text(yaml.safe_dump({**SEED, "gate_rounds_total": 2, "gate_round_log": log}))
    out = server.ship_gate_round(str(state), entry=_round(*rows))
    assert (out["prior_accepts"], out["breaking_recurrences"]) == ({"k": 3}, ["k"])
    assert [f["disposition"] for f in out["recorded"]] == ["accepted"] * 3


def test_files_on_a_round_the_hook_opened_stand_before_what_came_late_to_it(state, ruled):
    run = yaml.safe_load(state.read_text())
    opened = ship_events.open_round(run, SHA, "not safe", "/v/v1")
    assert opened is not None
    state.write_text(yaml.safe_dump(run | opened))
    p, one, late = str(state), ruled(RULED, NIT), ruled(LATE)
    thread = {**_finding("human"), "source": "human", "finding": "T2"}
    server.ship_gate_round(p, rulings=[late])
    server.ship_gate_round(p, findings=[thread])
    out = server.ship_gate_round(p, entry=_entry(), rulings=[one], deferred=[{"path": one, "finding": "G2"}])
    [held] = _held(state)
    assert _words(out["recorded"]) == [
        ("G1 = S1", "accepted"),
        ("G2", "deferred"),
        ("T1", "accepted"),
        ("T2", "accepted"),
    ]
    assert held["late_calls"] == [[3, 4]]
    assert [(f["file"], f["rows"]) for f in held["rulings"]] == [(one, [0, 2]), (late, [2, 3])]
    before = state.read_text()
    server.ship_gate_round(p, entry=_entry(), rulings=[one])
    server.ship_gate_round(p, rulings=[late])
    server.ship_gate_round(p, findings=[thread])
    assert state.read_text() == before
    out = server.ship_gate_round(p, entry=_entry(), rulings=[one, late], deferred=[{"path": late, "finding": "T1"}])
    assert [word for _, word in _words(out["recorded"])] == ["accepted", "accepted", "deferred", "accepted"]


def test_a_late_call_that_the_entry_of_the_hooks_round_brings_again_stands_once(state, ruled):
    """In one piece, and each row with a `finding`: without one, equal rows may be two threads."""
    seed = yaml.safe_load(state.read_text())
    state.write_text(yaml.safe_dump(seed | (ship_events.open_round(seed, SHA, "not safe", "/v/v1") or {})))
    p, late = str(state), ruled(LATE)
    t1, t2, t3, own = ({**_finding(key), "finding": key} for key in ("t1", "t2", "t3", "own"))
    unnamed = {**_finding("t4"), "issue": "x"}
    for rows in ([t3], [t1, t2], [unnamed]):
        server.ship_gate_round(p, findings=rows)
    server.ship_gate_round(p, rulings=[late])
    entry = _entry(findings=[t1, t2, own, unnamed])
    out = server.ship_gate_round(p, entry=entry)
    assert [f["finding"] for f in out["recorded"]] == ["t1", "t2", "own", None, "t3", None, "T1"]
    [held] = _held(state)
    assert held["late_calls"] == [[4, 5], [0, 2], [5, 6]] and held["rulings"][0]["rows"] == [6, 7]
    before = state.read_text()
    for rows in ([t3], [t1, t2], [unnamed]):
        server.ship_gate_round(p, findings=rows)
    server.ship_gate_round(p, rulings=[late])
    server.ship_gate_round(p, entry=entry)
    assert state.read_text() == before, "each of these calls is still known again"


def test_an_entry_that_names_a_file_the_hooks_round_already_has_takes_it_once(state, ruled):
    run = yaml.safe_load(state.read_text())
    state.write_text(yaml.safe_dump(run | (ship_events.open_round(run, SHA, "not safe", "/v/v1") or {})))
    p, one, late = str(state), ruled(RULED), ruled(LATE)
    server.ship_gate_round(p, rulings=[late])
    out = server.ship_gate_round(p, entry=_entry(), rulings=[one, late])
    assert [f["finding"] for f in out["recorded"]] == ["G1 = S1", "T1"]
    before = state.read_text()
    server.ship_gate_round(p, entry=_entry(), rulings=[one, late])
    assert state.read_text() == before


@pytest.mark.parametrize("broken", ["gone", "by hand", "changed", "other commit"])
@pytest.mark.parametrize("call", ["entry", "late"])
def test_one_bad_file_refuses_the_whole_call_and_its_rows_still_go_inline(state, ruled, broken, call):
    p, good, bad = str(state), ruled(RULED), ruled(DECLINED, sha="f" * 40 if broken == "other commit" else SHA)
    if broken == "gone":
        Path(bad).unlink()
    elif broken == "by hand":
        Path(bad).with_suffix(".json").unlink()
    elif broken == "changed":
        Path(bad).write_text(Path(bad).read_text().replace("reject", "accept"))
    if call == "late":
        server.ship_gate_round(p, entry=_entry(findings=[]))
    before = state.read_text()
    given: dict[str, Any] = {"entry": _entry()} if call == "entry" else {}
    with pytest.raises(server.ToolError) as refused:
        server.ship_gate_round(p, rulings=[good, bad], **given)
    assert bad in str(refused.value) and good not in str(refused.value)
    assert "Nothing was written." in str(refused.value) and "`entry.findings`" in str(refused.value)
    assert state.read_text() == before
    server.ship_gate_round(p, rulings=[good], **given)
    server.ship_gate_round(p, findings=[DECLINED])
    assert _words(_held(state)[0]["findings"]) == [("G1 = S1", "accepted"), ("S2", "rejected")]


@pytest.mark.parametrize(
    ("given", "says"),
    [
        ({"entry": {"findings": [DECLINED]}}, "`entry` has no `findings` beside `rulings`"),
        ({"entry": {"rulings": ["/r.md"], "findings": []}, "rulings": None}, "rulings: beside `entry`, not in it"),
        ({"entry": {"deferred": []}}, "deferred: beside `entry`, not in it"),
        ({"findings": [DECLINED]}, "'rulings' goes with 'entry' or alone"),
        ({"findings": []}, "'rulings' goes with 'entry' or alone"),
        ({"human_thread_fix": False}, "'rulings' goes with 'entry' or alone"),
        ({"rulings": None, "deferred": []}, "'deferred' needs 'rulings'"),
        ({"rulings": [], "entry": {}}, "`rulings` names no file"),
        ({}, "no round is logged for `rulings` to join"),
    ],
)
def test_a_call_that_would_lose_or_double_a_finding_is_refused(state, ruled, given, says):
    before = state.read_text()
    given = {"rulings": [ruled(RULED)]} | given
    if "entry" in given:
        given["entry"] = _entry(**given["entry"])
    with pytest.raises(server.ToolError, match=re.escape(says)) as refused:
        server.ship_gate_round(str(state), **given)
    assert "othing was written" in str(refused.value) and state.read_text() == before


def test_an_entry_with_files_still_names_its_commit_and_its_verdict(state, ruled):
    one = ruled(RULED)
    for missing in ("reviewed_sha", "verdict"):
        entry = {k: v for k, v in _entry().items() if k != missing}
        with pytest.raises(server.ToolError, match=f"SHIP-S01 round entry missing {missing}. Nothing was written"):
            server.ship_gate_round(str(state), entry=entry, rulings=[one])
    with pytest.raises(server.ToolError, match=f"rules on {SHA}, and this round reviews abc"):
        server.ship_gate_round(str(state), entry=_entry(reviewed_sha="abc"), rulings=[one])


def test_a_row_without_an_impact_counts_as_breaking_and_an_unknown_word_is_named(state, ruled):
    bare = {"finding": "G1", "issue": "x", "disposition": "accept", "root_cause_key": "k", "source": "linter"}
    out = server.ship_gate_round(str(state), entry=_entry(), rulings=[ruled(bare)])
    assert "impact" not in _held(state)[0]["findings"][0]
    assert any("SHIP-S10 finding k source 'linter'" in label for label in out["illegal"])
    out = server.ship_gate_round(str(state), human_thread_fix=False, next_round_causes=["gate-finding"])
    assert out["budget"]["used"] == 1


def test_a_late_file_after_the_round_finished_lands_with_a_label(state, ruled):
    p, late = str(state), ruled(LATE)
    server.ship_gate_round(p, entry=_entry(findings=[]))
    server.ship_gate_round(p, human_thread_fix=False, next_round_causes=[])
    out = server.ship_gate_round(p, rulings=[late])
    assert out["illegal"] == ["SHIP-S08 findings added to round 1 after it finished"]
    assert _words(out["recorded"]) == [("T1", "accepted")]
    assert server.ship_gate_round(p, rulings=[late])["recorded"] == []


@pytest.mark.anyio
async def test_a_client_records_the_files_and_reads_what_was_recorded(state, ruled):
    one = ruled(RULED, NIT)
    given = {
        "path": str(state),
        "entry": _entry(),
        "rulings": json.dumps([one]),
        "deferred": json.dumps([{"path": one, "finding": "G2"}]),
    }
    async with mcp.Client(server.mcp) as client:
        done = await client.call_tool("ship_gate_round", given)
    assert done.is_error is False and done.structured_content is not None, done.content
    assert _words(done.structured_content["recorded"]) == [("G1 = S1", "accepted"), ("G2", "deferred")]


@release
def test_release_1_64_0_writes_its_entry_over_what_came_late_to_the_hooks_round(state, ruled):
    _hooked(state)
    server.ship_gate_round(str(state), rulings=[ruled(LATE)])
    run = yaml.safe_load(state.read_text())
    after, _ = _by_the_release(run, ["record_round", _entry(findings=[RULED]), None, None])
    _over_the_late(state, RULED)
    assert after["gate_round_log"] == [{**_held(state)[0], "round": 1}] and len(ship_events.lost_rows(after)) == 1


@release
def test_release_1_64_0_opens_a_round_recorded_from_files_counts_it_and_goes_on(state, ruled):
    p, one = str(state), ruled(RULED, NIT, DECLINED)
    server.ship_gate_round(p, entry=_entry(), rulings=[one], deferred=[{"path": one, "finding": "G2"}])
    server.ship_gate_round(p, rulings=[ruled(LATE)])
    run = yaml.safe_load(state.read_text())
    after, answers = _by_the_release(
        run,
        ["add_findings", [_finding("thread")]],
        ["finish_round", False, ["gate-finding"]],
        ["record_round", _round(_finding("lock")), None, None],
    )
    assert ship_events.lost_rows(after) == []
    assert _shared(answers[0]) == _shared(ship_events.derive(run, 5))
    assert [a["budget"]["used"] for a in answers] == [1, 1, 0, 1] and ship_events.derive(after, 5)["budget"][
        "used"
    ] == 2
    assert answers[-1]["prior_accepts"] == ship_events.derive(after, 5)["prior_accepts"]
    assert after["gate_round_log"][0]["rulings"] == run["gate_round_log"][0]["rulings"]
    assert "transition_log" not in after
    sent, _ = _by_the_release(run, ["record_round", _entry(findings=[RULED, NIT, DECLINED]), None, None])
    assert sent["gate_rounds_total"] == 2, "that release takes an open round of files for another one"


def test_a_tool_write_waits_for_the_lock_and_re_reads_the_file_after_it(state):
    p = str(state)
    done = threading.Event()
    writer = threading.Thread(target=lambda: (server.ship_state_update(p, fields={"head_sha": "h"}), done.set()))
    with locked(state):
        writer.start()
        assert not done.wait(0.5), "a tool write must wait while another writer holds the lock"
        state.write_text(yaml.safe_dump({**yaml.safe_load(state.read_text()), "bail": "held"}))
    writer.join(5)
    saved = yaml.safe_load(state.read_text())
    assert saved["head_sha"] == "h" and saved["bail"] == "held", "the write must re-read the file under the lock"


def _gate_event(tmp_path: Path, transcript: str | None) -> str:
    return json.dumps({"agent_type": "sy:gate", "agent_transcript_path": transcript or str(tmp_path / "missing")})


@pytest.mark.parametrize("case", ["bad argv", "malformed stdin", "missing transcript", "unparseable state"])
def test_the_gate_stop_hook_exits_0_or_1_and_writes_nothing_on_bad_input(case, tmp_path, monkeypatch):
    root = tmp_path / "scratch"
    state = root / "TASK-1" / "ship-state.yaml"
    state.parent.mkdir(parents=True)
    state.write_text("phase_active: [GATE\n" if case == "unparseable state" else "phase_active: GATE\n")
    monkeypatch.setattr(gate_stop.config, "get", lambda key: str(root))
    transcript = tmp_path / "gate.jsonl"
    ret = "TL;DR: safe to ship\nREVIEWED_SHA: abc\nVERDICT_FILE: /v/v1"
    rows = [
        {"type": "user", "message": {"content": f"Review. Plan: {root}/TASK-1/plan-v1.md"}},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": ret}]}},
    ]
    transcript.write_text("\n".join(json.dumps(r) for r in rows))
    stdin = {
        "bad argv": "{}",
        "malformed stdin": "{not json",
        "missing transcript": _gate_event(tmp_path, None),
        "unparseable state": _gate_event(tmp_path, str(transcript)),
    }[case]
    monkeypatch.setattr(sys, "argv", ["gate_stop"] if case == "bad argv" else ["gate_stop", "hook"])
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    before = state.read_text()
    assert gate_stop.main() == 1, case
    assert state.read_text() == before, case


def test_a_non_gate_stop_needs_no_pyyaml(tmp_path):
    run = (
        "import runpy, sys; sys.path.insert(0, sys.argv[1]); sys.modules['yaml'] = None; "
        "sys.argv = ['gate_stop', 'hook']; runpy.run_module('sy_tools.gate_stop', run_name='__main__')"
    )
    event = json.dumps({"agent_type": "sy:hunt", "agent_transcript_path": str(tmp_path / "t.jsonl")})
    done = subprocess.run(
        [sys.executable, "-I", "-P", "-c", run, str(ROOT)], input=event, capture_output=True, text=True
    )
    assert done.returncode == 0 and not done.stderr, done.stderr


def test_the_server_loads_where_fcntl_does_not_exist():
    run = (
        "import sys; sys.path.insert(0, sys.argv[1]); import mcp.server.stdio; "  # its own import is platform-guarded
        "sys.modules['fcntl'] = None; import sy_tools.server"
    )
    done = subprocess.run([sys.executable, "-I", "-P", "-c", run, str(ROOT)], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_a_gate_stop_without_pyyaml_records_its_round_under_the_plugin_env(tmp_path):
    project, root, bin_dir = tmp_path / "repo", tmp_path / "scratch", tmp_path / "bin"
    state = root / "TASK-1" / "ship-state.yaml"
    for d in (project / ".shipyard", state.parent, bin_dir):
        d.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    (project / ".shipyard" / "config.json").write_text(json.dumps({"scratch": {"dir": str(root)}}))
    state.write_text(yaml.safe_dump({"phase_active": "GATE", "gate_rounds_total": 0, "gate_round_log": []}))
    pixi = bin_dir / "pixi"  # stands in for `pixi run --manifest-path <m> python ...`, cwd reset included
    pixi.write_text(f'#!/bin/sh\ncd "$(dirname "$3")"\nshift 4\nexec "{sys.executable}" "$@"\n')
    pixi.chmod(0o755)
    transcript = tmp_path / "gate.jsonl"
    ret = {"type": "text", "text": "REVIEWED_SHA: abc\nVERDICT_FILE: /v/1"}
    rows = [
        {"type": "user", "message": {"content": f"Review. Plan: {root}/TASK-1/plan-v1.md"}},
        {"type": "assistant", "message": {"content": [ret]}},
    ]
    transcript.write_text("\n".join(json.dumps(r) for r in rows))
    run = (
        "import runpy, sys; sys.path.insert(0, sys.argv[1]); sys.modules['yaml'] = None; "
        "sys.argv = ['gate_stop', 'hook']; runpy.run_module('sy_tools.gate_stop', run_name='__main__')"
    )
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp_path), "CLAUDE_PLUGIN_ROOT": str(ROOT)}
    event = json.dumps({"agent_type": "sy:gate", "agent_transcript_path": str(transcript)})
    done = subprocess.run(
        [sys.executable, "-I", "-P", "-c", run, str(ROOT)],
        input=event,
        capture_output=True,
        text=True,
        cwd=project,
        env=env,
    )
    assert done.returncode == 0 and not done.stderr, done.stderr
    assert yaml.safe_load(state.read_text())["gate_rounds_total"] == 1, "the plugin env opened the round"
