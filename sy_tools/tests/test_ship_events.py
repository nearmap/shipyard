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

import pytest
import yaml

from sy_tools import gate_stop, run_state, server, ship_events
from sy_tools.state_lock import locked

SEED = {
    "phase_active": "GATE",
    "gate_rounds_total": 0,
    "gate_round_log": [],
    "ship_session_started_at": "2026-12-01T09:00:00Z",
}


def _finding(key: str, disposition: str = "accepted", impact: str = "breaking") -> dict[str, Any]:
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


@pytest.fixture
def state(tmp_path: Path, monkeypatch) -> Path:
    path = tmp_path / "ship-state.yaml"
    path.write_text(yaml.safe_dump(SEED))
    monkeypatch.setattr(server.config, "get", lambda key: 3 if key == "ship.escalation.max_gate_rounds" else None)
    return path


def test_rounds_append_with_their_total_and_only_substantive_ones_spend_budget(state):
    p = str(state)
    server.ship_gate_round(p, entry=_round(_finding("a")), phase_checkpoint={"pushed": "c1"})
    server.ship_gate_round(p, human_thread_fix=False, next_round_causes=["gate-finding"])
    server.ship_gate_round(p, entry=_round(_finding("low", impact="non-breaking")), phase_checkpoint={"pushed": "c2"})
    out = server.ship_gate_round(p, human_thread_fix=False, next_round_causes=["gate-finding"])
    saved = yaml.safe_load(state.read_text())
    assert [e["round"] for e in saved["gate_round_log"]] == [1, 2] and saved["gate_rounds_total"] == 2
    assert saved["phase_checkpoint"] == {"pushed": "c2"}
    assert out["budget"] == {"used": 1, "cap": 3, "left": 2, "base": 0}, "a LOW-only round spends no budget"
    assert out["next_pass_terminal"] is True, "the pass after a non-breaking round is terminal"
    assert out["illegal"] == []
    nb = {**_round(_finding("med", impact="non-breaking")), "terminal_pass": True}
    server.ship_gate_round(p, entry=nb, phase_checkpoint={"pushed": "c3"})
    out = server.ship_gate_round(p, human_thread_fix=False, next_round_causes=["gate-finding"])
    assert out["next_pass_terminal"] and not out["terminal_may_fix"], "one check of a terminal pass's fixes"
    server.ship_gate_round(p, entry=nb, phase_checkpoint={"pushed": "c4"})
    out = server.ship_gate_round(p, human_thread_fix=False, next_round_causes=[])
    assert not out["next_pass_terminal"], "never a third terminal pass in a row"
    before = state.read_text()
    assert server.ship_gate_round(p)["budget"] == out["budget"] and state.read_text() == before, "a read writes nothing"


def test_an_unfinished_round_still_spends_budget_and_a_raise_moves_the_floor():
    log = [{"round": 1, **_round(_finding("low", impact="non-breaking"))}, {"round": 2, **_round()}]
    derived = ship_events.derive({"gate_round_log": log, "gate_rounds_budget_base": 1}, cap=3)
    assert derived["budget"]["used"] == 1, "round 1 is under the base; round 2 is unfinished, so it counts"


def test_a_breaking_recurrence_needs_two_earlier_accepting_rounds():
    log = [
        {"round": 1, "human_thread_fix": False, **_round(_finding("k"), _finding("r", "rejected"))},
        {
            "round": 2,
            "human_thread_fix": False,
            **_round(_finding("k", "deferred"), _finding("r", "rejected"), _finding("o")),
        },
        {"round": 3, **_round(_finding("k", "rejected"), _finding("r"), _finding("k2"), _finding("o"))},
    ]
    derived = ship_events.derive({"gate_round_log": log}, cap=5)
    assert derived["breaking_recurrences"] == ["k"], "r was only ever rejected before; k2 is new; o has one earlier"
    assert derived["prior_accepts"] == {"k": 2, "o": 2, "r": 1, "k2": 1}
    assert derived["recurrence_deferred"] == [], "a ride-along deferral without reason: recurrence is not capped"


def _twice_accepted(*findings: dict[str, Any]) -> dict[str, Any]:
    log = [{"round": n, "human_thread_fix": False, **_round(*findings)} for n in (1, 2)]
    return {"phase_active": "GATE", "gate_rounds_total": 2, "gate_round_log": log}


NB = _finding("nb", impact="non-breaking")
NO_IMPACT = {k: v for k, v in _finding("ni").items() if k != "impact"}
K = _finding("k", impact="non-breaking")
K_REJECTED = _finding("k", "rejected", impact="non-breaking")


def test_a_non_breaking_key_two_earlier_rounds_accepted_is_deferred_and_still_counted():
    state = _twice_accepted(NB, _finding("br"), NO_IMPACT)
    entry = _round(NB, _finding("br"), NO_IMPACT)
    state |= ship_events.record_round(state, entry, None, None)
    recorded = state["gate_round_log"][-1]["findings"]
    reasons = {f["root_cause_key"]: (f["disposition"], f.get("reason")) for f in recorded}
    assert reasons == {"nb": ("deferred", "recurrence"), "br": ("accepted", None), "ni": ("accepted", None)}, reasons
    assert entry["findings"][0] is NB and NB["disposition"] == "accepted", "the caller's entry is left as sent"
    derived = ship_events.derive(state, cap=5)
    assert derived["recurrence_deferred"] == ["nb"] and derived["breaking_recurrences"] == ["br", "ni"], derived
    assert derived["prior_accepts"]["nb"] == 3, "a capped finding still counts as accepted"
    state = _twice_accepted(NB, _finding("br"))
    state |= ship_events.record_round(state, _round(NB), None, None)
    state |= ship_events.finish_round(state, False, [])
    derived = ship_events.derive(state, cap=5)
    assert derived["next_pass_terminal"] and derived["budget"]["used"] == 2, "a capped-only round is not substantive"
    once = {**state, "gate_rounds_total": 1, "gate_round_log": state["gate_round_log"][:1]}
    added = ship_events.record_round(once, _round(NB), None, None)["gate_round_log"][-1]
    assert added["findings"] == [NB], "one earlier accepting round is no recurrence"


def test_the_cap_holds_on_fill_in_late_findings_and_re_send():
    state = _twice_accepted(NB, _finding("late", impact="non-breaking"))
    opened = ship_events.open_round(state, "abc", "CHANGES", "verdict.md")
    assert opened is not None
    state |= opened
    state |= ship_events.record_round(state, _round(NB), None, None)
    assert state["gate_rounds_total"] == 3 and state["gate_round_log"][-1]["findings"][0]["reason"] == "recurrence"
    assert ship_events.record_round(state, _round(NB), None, None) == {}, "a re-send of the capped round matches"
    state |= ship_events.add_findings(state, [_finding("late", impact="non-breaking")])
    assert ship_events.derive(state, cap=5)["recurrence_deferred"] == ["late", "nb"]
    a, b = _finding("a", impact="non-breaking"), _finding("b", impact="non-breaking")
    log = [
        {"round": 1, "human_thread_fix": False, **_round(a, b)},
        {"round": 2, "human_thread_fix": False, **_round(a)},
    ]
    mixed = {"phase_active": "GATE", "gate_rounds_total": 2, "gate_round_log": log}
    mixed |= ship_events.record_round(mixed, _round(a, b), None, None)
    assert ship_events.record_round(mixed, _round(a, b), None, None) == {}, "a re-send counts only rounds before it"
    assert mixed["gate_rounds_total"] == 3
    first = {"round": 1, "human_thread_fix": False, **_round(K)}
    once = {"phase_active": "GATE", "gate_rounds_total": 1, "gate_round_log": [first]}
    once |= ship_events.record_round(once, _round(K), None, None)
    late = ship_events.add_findings(once, [K])["gate_round_log"][-1]["findings"][-1]
    assert late["disposition"] == "accepted" and "reason" not in late, "late findings count only rounds before theirs"


def test_a_round_saved_before_the_cap_still_matches_its_re_send():
    state = _twice_accepted(NB)
    state["gate_round_log"].append({"round": 3, "recorded": True, **_round(NB)})
    state["gate_rounds_total"] = 3
    assert ship_events.record_round(state, _round(NB), None, None) == {}, "an uncapped saved round matches as sent"


def test_recurrence_deferred_lists_each_key_its_last_accepting_round_deferred_for_recurrence():
    k = _finding("k", impact="non-breaking")
    state = _twice_accepted(NB, k)
    stray = {**_finding("r", "rejected"), "reason": "recurrence"}
    state |= ship_events.record_round(state, _round({**NB, "disposition": "deferred"}, k, stray), None, None)
    assert state["gate_round_log"][-1]["findings"][0]["reason"] == "recurrence", "a sent deferral is capped too"
    assert ship_events.derive(state, cap=5)["recurrence_deferred"] == ["k", "nb"], "a rejected finding is not listed"
    state |= ship_events.finish_round(state, False, ["gate-finding"])
    state |= ship_events.record_round(state, _round(_finding("k")), None, None)
    derived = ship_events.derive(state, cap=5)
    assert derived["recurrence_deferred"] == ["nb"], "nb stays capped past a round without it; k is re-recorded"
    assert derived["breaking_recurrences"] == ["k"], derived


@pytest.mark.parametrize("third", [(K, K_REJECTED), (K_REJECTED, K)], ids=["capped-first", "rejected-first"])
def test_a_rejected_finding_beside_a_recurrence_deferral_leaves_its_key_deferred(third):
    state = _twice_accepted(K)
    state |= ship_events.record_round(state, _round(*third), None, None)
    assert ship_events.derive(state, cap=5)["recurrence_deferred"] == ["k"]


def test_a_later_rejection_of_a_deferred_key_leaves_it_deferred():
    state = _twice_accepted(K)
    state |= ship_events.record_round(state, _round(K), None, None)
    late = state | ship_events.add_findings(state, [K_REJECTED])
    assert ship_events.derive(late, cap=5)["recurrence_deferred"] == ["k"], "a late rejection in the same round"
    state |= ship_events.finish_round(state, False, ["gate-finding"])
    state |= ship_events.record_round(state, _round(K_REJECTED), None, None)
    assert ship_events.derive(state, cap=5)["recurrence_deferred"] == ["k"], "a rejection in a later round"


def test_a_breaking_finding_beside_a_capped_one_keeps_its_key_off_the_deferred_list():
    state = _twice_accepted(K)
    state |= ship_events.record_round(state, _round(_finding("k"), K), None, None)
    derived = ship_events.derive(state, cap=5)
    assert derived["recurrence_deferred"] == [] and derived["breaking_recurrences"] == ["k"], derived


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


def test_a_breaking_finding_at_any_grade_keeps_the_next_pass_from_being_terminal():
    low = {**_finding("doc", impact="non-breaking"), "severity": "LOW"}
    log: list[dict[str, Any]] = [{"round": 1, "human_thread_fix": False, **_round(low)}]
    assert ship_events.derive({"gate_round_log": log}, cap=3)["next_pass_terminal"]
    log[0]["findings"].append({**_finding("nit"), "severity": "LOW"})
    assert not ship_events.derive({"gate_round_log": log}, cap=3)["next_pass_terminal"], "a breaking LOW is not"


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
    [LEGACY, LEGACY_STACKED, {**LEGACY, "transition_log": OBSERVED_LOG}],
    ids=["d98b090", "d98b090-stacked", "831495b"],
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
    """A run whose given rounds are recorded one after the other, each finished without a human-thread fix."""
    run: dict[str, Any] = {"phase_active": "GATE", "gate_rounds_total": 0, "gate_round_log": []}
    for entry in rounds:
        run |= ship_events.record_round(run, entry, None, None)
        run |= ship_events.finish_round(run, False, ["gate-finding"])
    return run


def test_a_ruling_word_outside_the_list_is_kept_and_counts_for_nothing(state):
    """Holds today's behaviour, also where it is wrong: no label names the word."""
    p = str(state)
    unknown = [server.ship_gate_round(p, entry=_round(_finding("k", "fix-later")))["illegal"]]
    unknown.append(server.ship_gate_round(p, findings=[_finding("late", "fix-later")])["illegal"])
    out = server.ship_gate_round(p, human_thread_fix=False, next_round_causes=["gate-finding"])
    held = yaml.safe_load(state.read_text())["gate_round_log"][0]["findings"]
    assert [f["disposition"] for f in held] == ["fix-later", "fix-later"]
    assert out["budget"]["used"] == 0 and out["prior_accepts"] == {} and not out["next_pass_terminal"], out
    assert unknown == [[], []]


def test_what_a_ruling_written_accept_does_to_the_budget_and_recurrences():
    """Holds today's behaviour, which is wrong: a worker that writes `accept` spends no budget and has no recurrence."""
    three = _finished(*[_round(_finding("k", "accept"))] * 3)
    derived = ship_events.derive(three, cap=3)
    assert [r["findings"][0]["disposition"] for r in three["gate_round_log"]] == ["accept"] * 3
    assert derived["budget"] == {"used": 0, "cap": 3, "left": 3, "base": 0}
    assert derived["prior_accepts"] == {} and derived["breaking_recurrences"] == []
    low = _round(_finding("low", "accept", impact="non-breaking"))
    assert ship_events.derive(_finished(low), cap=3)["next_pass_terminal"] is False
    third = _finished(low, low, low)["gate_round_log"][-1]["findings"][0]
    assert (third["disposition"], third.get("reason")) == ("accept", None)


@pytest.mark.parametrize("named", [{"finding": "T1"}, {"issue": "the lock is never freed"}], ids=["finding", "issue"])
def test_a_late_call_sent_twice_whose_rows_say_which_finding_they_are(state, named):
    """Holds today's behaviour, which is wrong: the repeat stands in the log a second time."""
    p = str(state)
    server.ship_gate_round(p, entry=_round(_finding("a")))
    late = [{**_finding("late"), **named}, {**_finding("late", "rejected"), **named}]
    server.ship_gate_round(p, findings=late)
    server.ship_gate_round(p, findings=late)
    assert yaml.safe_load(state.read_text())["gate_round_log"][0]["findings"] == [_finding("a"), *late, *late]


def test_two_late_calls_with_equal_rows_that_name_no_finding_both_stand(state):
    """Holds today's behaviour: labels alone cannot tell a repeat from a second thread with the same cause."""
    p = str(state)
    server.ship_gate_round(p, entry=_round(_finding("a")))
    server.ship_gate_round(p, findings=[_finding("late")])
    server.ship_gate_round(p, findings=[_finding("late")])
    held = yaml.safe_load(state.read_text())["gate_round_log"][0]["findings"]
    assert held == [_finding("a"), _finding("late"), _finding("late")]


def test_an_escalation_without_a_ruling_in_a_finished_round():
    """Holds today's behaviour, which is wrong: a breaking finding that waits for the owner counts for nothing."""
    waiting = {**_finding("k"), "disposition": None, "escalate": "owner-choice"}
    low = _finding("low", "deferred", impact="non-breaking")
    run = _finished(_round(waiting, low))
    derived = ship_events.derive(run, cap=3)
    assert run["gate_round_log"][0]["findings"][0] == waiting
    assert derived["budget"]["used"] == 0
    assert derived["next_pass_terminal"] is True
    assert derived["prior_accepts"] == {"low": 1}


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
