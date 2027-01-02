"""`sessions.collect` over the hand-written session tree in `fixtures/sessions/`; expected values are read off it."""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime
import json
import os
from pathlib import Path
from typing import Any

import pytest
import yaml

from sy_tools import retro, server, sessions

FIXTURES = Path(__file__).parent / "fixtures" / "sessions"


def test_row_folds_subagents_and_extracts_links_and_interventions():
    rows = sessions.collect([FIXTURES], since=datetime(2026, 1, 1, tzinfo=UTC))
    assert [r["session_id"] for r in rows] == ["s1"], "s0 ended before `since` and must be skipped"
    row = rows[0]
    assert (row["started_at"], row["ended_at"], row["active_minutes"]) == (
        "2026-01-05T10:00:00Z",
        "2026-01-05T11:01:00Z",
        11.0,
    ), "the 50-minute idle gap before the last turn is not active time"
    assert row["links"] == {
        "branches": ["ABC-12/widgets", "DEF-3/side"],
        "commits": ["1a2b3c4", "9f8e7d6"],
        "pr_urls_created": ["https://git.example.com/example/widgets/pull/7"],
        "pr_urls_mentioned": ["https://git.example.com/example/widgets/pull/5"],
        "pr_urls_linked": ["https://git.example.com/example/widgets/pull/7"],
        "issue_keys": ["ABC-12", "DEF-3"],
    }
    assert row["interventions"] == {
        "user_turns": 2,
        "interrupts": 1,
        "ask_user_question": 1,
        "ask_answers": 1,
        "permission_denials": 1,
    }, "the blob's echoed AskUserQuestion, command wrappers, meta, peer and compact records are not human turns"
    assert row["compactions"] == 1
    assert row["warnings"] == 1
    assert row["skills"] == {"slash": {"sy:ship": 1}, "tool": {"sy:standards": 1}, "tool_nested": {}}
    assert row["by_skill"] == {
        "none": {"user_turns": 1},
        "sy:ship": {"asks": 1, "tool_errors": 1, "permission_denials": 1},
        "sy:standards": {"interrupts": 1, "user_turns": 1},
    }, "a later Skill call takes over; a tool error stays with the skill current when its call was issued"
    assert row["tool_error_classes"] == {"user_denied": 1, "not_found": 1}
    assert row["agents"] == {
        "dispatched": {"sy:hunt": 1},
        "spawned": {"sy:debater": 1, "sy:hunt": 1},
        "max_spawn_depth": 2,
    }
    assert row["tool_errors"] == {"Edit": 1, "Read": 1}
    assert row["usage"]["totals"]["input_tokens"] == 312
    assert row["usage"]["warnings"] == ["malformed_json:s1.jsonl:6"], "the usage summary's own warnings ride along"
    assert {m: t["output_tokens"] for m, t in row["usage"]["by_model"].items()} == {"model-big": 103, "model-small": 7}
    tokens = row["tokens"]
    assert tokens["main"]["model-big"]["cache_write_1h_input_tokens"] == 900
    assert tokens["subagents"]["model-small"]["input_tokens"] == 11
    assert tokens["by_skill"]["sy:ship"]["model-small"]["input_tokens"] == 11, (
        "the nested debater's tokens reach sy:ship through its parent's dispatch"
    )
    assert set(tokens["by_agent_type"]) == {"sy:hunt", "sy:debater"}
    assert row["cache"] == {
        "peak_context": 901,
        "gt_5m": {"gaps": 1, "write_tokens": {"model-big": {"5m": 0, "1h": 900}}},
        "gt_1h": {"gaps": 0, "write_tokens": {}},
        "breaks": {"count": 0, "causes": {}, "write_tokens": {}},
    }, "the reply after the 55-minute gap rewrote the cache"


def test_a_gate_dispatch_costs_its_whole_agent_tree_against_the_round_it_recorded(tmp_path):
    jsonl, usage, finding = _jsonl, _usage, FINDING
    call = {
        "type": "tool_use",
        "id": "g",
        "name": "mcp__plugin_sy_sy__ship_gate_round",
        "input": {"entry": json.dumps({"findings": [finding]})},
    }
    result = {"type": "tool_result", "tool_use_id": "g", "content": json.dumps({"rounds_total": 2})}
    main = tmp_path / "s.jsonl"
    jsonl(main, usage("m0", 1))
    sub = tmp_path / "s" / "subagents"
    jsonl(
        sub / "agent-w.jsonl",
        usage("m1", 100, call),
        {"type": "user", "timestamp": "2026-01-05T10:01:00Z", "message": {"role": "user", "content": [result]}},
    )
    verdict = {"type": "text", "text": "TL;DR: safe to ship\nREVIEWED_SHA: abc\nVERDICT_FILE: /v.md"}
    jsonl(sub / "agent-v.jsonl", usage("m2", 50, verdict))
    jsonl(sub / "agent-x.jsonl", usage("m3", 7))
    (sub / "agent-w.meta.json").write_text(json.dumps({"agentType": "sy:ship-gate", "spawnDepth": 1}))
    (sub / "agent-v.meta.json").write_text(json.dumps({"agentType": "sy:gate", "parentAgentId": "w", "spawnDepth": 2}))
    (sub / "agent-x.meta.json").write_text(json.dumps({"agentType": "sy:sweep", "spawnDepth": 1}))
    [d] = sessions.session_row(main)["gate_dispatches"]
    assert d["rounds"] == [
        {"round": 2, "findings": [{k: finding[k] for k in ("disposition", "impact", "source", "kind")}]}
    ]
    assert d["tokens"]["model-big"]["input_tokens"] == 150, "the gate worker and its sy:gate child, not the sweep"
    assert d["verdicts"] == ["abc"], "the finished sy:gate verdict's REVIEWED_SHA"
    legacy = {"type": "tool_use", "id": "u", "name": "mcp__plugin_sy_sy__ship_state_update"}
    legacy["input"] = {"fields": {"gate_round_log": [{"round": 1}, {"round": 2, "findings": [finding]}]}}
    done = {"type": "tool_result", "tool_use_id": "u", "content": "{}"}
    jsonl(
        sub / "agent-w.jsonl",
        usage("m1", 100, legacy),
        {"type": "user", "timestamp": "2026-01-05T10:01:00Z", "message": {"role": "user", "content": [done]}},
    )
    [d] = sessions.session_row(main)["gate_dispatches"]
    assert [e["round"] for e in d["rounds"]] == [2], "an older build's round is the newest entry it appended"


SHA = "5e1f0c9d2b7a4836a1c0e9f8d7b6a5c4d3e2f1a0"


def _review_tree(root: Path) -> Path:
    """A session that reviewed `SHA` in an earlier run, then in two partitions and a whole run, beside a ship's gate."""
    main = root / "s.jsonl"
    _jsonl(main, _usage("main", 1000))
    sub = root / "s" / "subagents"
    runs = {
        "early": ("sy:gate", None, "2026-01-05T09:00:00Z", 1),
        "part-one": ("sy:gate", None, "2026-01-05T11:00:00Z", 20),
        "part-two": ("sy:gate", None, "2026-01-05T11:05:00Z", 300),
        "whole": ("sy:gate", None, "2026-01-05T11:10:00Z", 4000),
        "hunt": ("sy:hunt", "whole", "2026-01-05T11:11:00Z", 50_000),
        "ship": ("sy:ship-gate", None, "2026-01-05T11:20:00Z", 600_000),
        "ships-own": ("sy:gate", "ship", "2026-01-05T11:21:00Z", 7_000_000),
    }
    for agent, (kind, parent, at, tokens) in runs.items():
        brief = f"REVIEW_BASE_SHA: {'0' * 40}\n`REVIEWED_SHA`: `{SHA}`" if kind == "sy:gate" else "look"
        said = "SPLIT_REQUIRED" if agent.startswith("part") else "working on it"
        _jsonl(
            sub / f"agent-{agent}.jsonl",
            {"type": "user", "timestamp": at, "message": {"role": "user", "content": brief}},
            _usage(agent, tokens, {"type": "text", "text": said}),
        )
        meta = {"agentType": kind, **({"parentAgentId": parent} if parent else {})}
        (sub / f"agent-{agent}.meta.json").write_text(json.dumps(meta))
    return main


def test_the_cost_of_a_review_is_every_gate_run_over_its_commit_since_the_last_review_but_not_a_ships(tmp_path):
    main = _review_tree(tmp_path)

    def read(after: str | None) -> int:
        counted = sessions.gate_tokens(main, SHA, after)
        assert counted is not None and set(counted) == {"model-big"}, counted
        return counted["model-big"]["input_tokens"]

    assert read(None) == 54_321
    assert read("2026-01-05T10:00:00Z") == 54_320, "the earlier review has its own log"
    assert sessions.gate_tokens(main, SHA, "2026-01-05T12:00:00Z") is None
    assert sessions.gate_tokens(main, "f" * 40, None) is None
    only_standards = (tmp_path / "s" / "subagents" / "agent-early.jsonl").read_text()
    (tmp_path / "s" / "subagents" / "agent-early.jsonl").write_text(
        only_standards.replace("`REVIEWED_SHA`", "STANDARDS_REVIEWED_SHA")
    )
    assert read(None) == 54_320, "STANDARDS_REVIEWED_SHA is not the commit under review"


@pytest.mark.parametrize("lost", ["cut line", "missing transcript", "missing gate", "unplaced agent"])
def test_the_cost_of_a_review_that_cannot_be_read_whole_is_refused_rather_than_low(tmp_path, lost):
    main = _review_tree(tmp_path)
    sub = tmp_path / "s" / "subagents"
    if lost == "cut line":
        with (sub / "agent-hunt.jsonl").open("a") as transcript:
            transcript.write('{"type": "assistant", "mess')
    elif lost == "missing transcript":
        (sub / "agent-hunt.jsonl").unlink()
    elif lost == "missing gate":
        (sub / "agent-part-one.jsonl").unlink()
    else:
        (sub / "agent-hunt.meta.json").unlink()
    with pytest.raises(ValueError, match="agent-hunt|agent hunt|agent part-one"):
        sessions.gate_tokens(main, SHA)


def test_a_cut_line_outside_the_review_leaves_its_cost_known(tmp_path):
    main = _review_tree(tmp_path)
    for path in (main, tmp_path / "s" / "subagents" / "agent-ship.jsonl"):
        with path.open("a") as transcript:
            transcript.write('{"type": "assistant", "mess')
    counted = sessions.gate_tokens(main, SHA)
    assert counted is not None and counted["model-big"]["input_tokens"] == 54_321


def test_a_round_captured_twice_is_one_round_and_late_findings_join_it(tmp_path):
    late = {**FINDING, "source": "automated-reviewer", "kind": "build_defect"}
    entry = {"name": "mcp__plugin_sy_sy__ship_gate_round", "input": {"entry": json.dumps({"findings": [FINDING]})}}
    calls = [entry, entry, {"name": "mcp__plugin_sy_sy__ship_gate_round", "input": {"findings": [late]}}]
    main = _gate_tree(tmp_path, _calls_and_results(calls, json.dumps({"rounds_total": 1})))
    [d] = sessions.session_row(main)["gate_dispatches"]
    labels = ("disposition", "impact", "source", "kind")
    assert d["rounds"] == [{"round": 1, "findings": [{k: f[k] for k in labels} for f in (FINDING, late)]}], (
        "a resent entry returns the same rounds_total; findings= extends the round it names"
    )

    snapshot = {"name": "mcp__plugin_sy_sy__ship_state_update"}
    snapshot["input"] = {"fields": {"gate_round_log": [{"round": 1, "findings": [FINDING]}]}}
    main = _gate_tree(tmp_path, _calls_and_results([snapshot, snapshot], "{}"))
    [d] = sessions.session_row(main)["gate_dispatches"]
    assert [r["round"] for r in d["rounds"]] == [1], "two identical legacy snapshots are one round"


ROUND_TOOL = "mcp__plugin_sy_sy__ship_gate_round"
RULED = [
    {"root_cause_key": "a", "source": "gate", "kind": "spec_gap", "disposition": "accepted", "impact": "breaking"},
    {"root_cause_key": "b", "source": "gate", "kind": "taste", "disposition": "accepted", "impact": "non-breaking"},
    {"root_cause_key": "c", "source": "repo-review", "kind": "taste", "disposition": "rejected", "impact": "breaking"},
]
THREAD = {
    "root_cause_key": "t",
    "source": "human",
    "kind": "build_defect",
    "disposition": "accepted",
    "impact": "breaking",
}


def _retro_of(root: Path, *calls: tuple[dict[str, Any], dict[str, Any]]) -> dict[str, Any]:
    """What retro counts in a gate worker's session that made each `ship_gate_round` call and got its answer."""
    return retro._gate_round_costs([_worked(root, *calls)], [], {"models": {}})


def _worked(root: Path, *calls: tuple[dict[str, Any], dict[str, Any]]) -> dict[str, Any]:
    worker = []
    for n, (given, answer) in enumerate(calls):
        worker.append(_usage(f"m{n}", 1, {"type": "tool_use", "id": f"c{n}", "name": ROUND_TOOL, "input": given}))
        content = [{"type": "tool_result", "tool_use_id": f"c{n}", "content": json.dumps(answer)}]
        worker.append({"type": "user", "timestamp": "2026-01-05T10:01:00Z", "message": {"content": content}})
    return {"session_id": "s", "cwd": None, **sessions.session_row(_gate_tree(root, worker))}


def test_retro_counts_a_round_whose_findings_stand_in_the_call(tmp_path):
    """The answer names no finding, as release 1.64.0's does: the labels are those that were sent."""
    entry = {"entry": {"reviewed_sha": "abc", "verdict": "CHANGES", "findings": RULED}}
    out = _retro_of(tmp_path, (entry, {"rounds_total": 1}), ({"findings": [THREAD]}, {"rounds_total": 1}))
    assert out["accepted_breaking_by_source"] == {"gate": 1, "human": 1}
    assert out["accepted_by_kind"] == {"spec_gap": 1, "taste": 1, "build_defect": 1}
    assert (out["by_round"]["1"]["accepted_breaking"], out["by_round"]["1"]["rounds_with_breaking"]) == (2, 1)


def test_retro_reads_the_words_that_were_sent_as_the_round_log_does(tmp_path):
    """`accept` in a transcript of release 1.64.0, in an entry and in a late call."""
    sent = [{**row, "disposition": row["disposition"].removesuffix("ed")} for row in (*RULED, THREAD)]
    entry = {"entry": {"reviewed_sha": "abc", "verdict": "CHANGES", "findings": sent[:3]}}
    out = _retro_of(tmp_path, (entry, {"rounds_total": 1}), ({"findings": sent[3:]}, {"rounds_total": 1}))
    assert out["accepted_breaking_by_source"] == {"gate": 1, "human": 1}
    assert out["accepted_by_kind"] == {"spec_gap": 1, "taste": 1, "build_defect": 1}


def test_retro_counts_a_late_call_sent_twice_once(tmp_path):
    entry = {"entry": {"reviewed_sha": "abc", "verdict": "CHANGES", "findings": []}}
    late = {"findings": [{**THREAD, "finding": "T1"}]}
    said = {"rounds_total": 1, "path": "/s.yaml"}
    calls = [
        (entry, {**said, "recorded": []}),
        (late, {**said, "recorded": [THREAD]}),
        (late, {**said, "recorded": []}),
    ]
    assert _retro_of(tmp_path, *calls)["accepted_breaking_by_source"] == {"human": 1}


def test_retro_counts_a_round_once_when_a_second_worker_sends_its_entry_again(tmp_path):
    """And keeps what a second worker only adds, and a first round of another task or of another commit."""
    entry = {"entry": {"reviewed_sha": "abc", "verdict": "CHANGES", "findings": RULED}}
    late = {"findings": [{**THREAD, "finding": "T1"}]}
    said = {"rounds_total": 1, "path": "/a.yaml", "reviewed_sha": "abc"}
    other, later = {**said, "path": "/b.yaml"}, {**said, "reviewed_sha": "def"}
    first = [(entry, {**said, "recorded": RULED}), (late, {**said, "recorded": [THREAD]})]
    again = [(entry, {**said, "recorded": [*RULED, THREAD]})]
    more = [({"findings": [{**THREAD, "finding": "T2"}]}, {**said, "recorded": [THREAD]})]
    task = [(entry, {**other, "recorded": RULED})]
    anew = [({"entry": {**entry["entry"], "reviewed_sha": "def"}}, {**later, "recorded": RULED})]
    late_anew = [(late, {**later, "recorded": [THREAD]})]
    whole_anew = [(anew[0][0], {**later, "recorded": [*RULED, THREAD]})]
    second = [(entry, {**said, "rounds_total": 2, "recorded": RULED})]

    def counted(*workers: list[Any]) -> tuple[dict[str, int], dict[str, int], int, int]:
        rows = [_worked(tmp_path / f"{len(workers)}-{n}", *calls) for n, calls in enumerate(workers)]
        row = {**rows[0], "gate_dispatches": [d for r in rows for d in r["gate_dispatches"]]}
        out = retro._gate_round_costs([row], [], {"models": {}})
        first = out["by_round"]["1"]
        kinds = out["accepted_by_kind"]
        return out["accepted_breaking_by_source"], kinds, first["accepted_breaking"], first["rounds_with_breaking"]

    assert counted(first, again) == ({"gate": 1, "human": 1}, {"spec_gap": 1, "taste": 1, "build_defect": 1}, 2, 1)
    assert counted(first, again, more)[0] == {"gate": 1, "human": 2}
    assert counted(first, more, more)[0] == {"gate": 1, "human": 3}
    assert counted(first, again, more, task)[0] == {"gate": 2, "human": 2}
    assert counted(first, again, anew)[0] == {"gate": 2, "human": 1}
    assert counted(more, again)[0] == {"gate": 1, "human": 1}, "what came before the entry stands in its answer"
    assert counted(first, more, anew)[0] == {"gate": 2, "human": 2}, "a worker that only added, then a new start"
    assert counted(first, late_anew, whole_anew)[0] == {"gate": 2, "human": 2}, "it only added after the new start"
    assert counted(first, second)[0] == {"gate": 2, "human": 1}, "two rounds over one commit"


def test_retro_counts_a_round_from_files_as_the_answers_name_it(tmp_path, monkeypatch):
    """The calls hold paths alone. File one, late two, both again, a thread, late three: each finding counts once."""
    monkeypatch.setattr(server.config, "get", lambda key: 3)
    monkeypatch.setattr(server.config, "repo_scratch_dir", lambda: tmp_path)
    monkeypatch.setattr(server.config, "repo_name", lambda: "app")
    state, sha = tmp_path / "ship-state.yaml", "0123456789abcdef0123456789abcdef01234567"
    state.write_text('phase_active: GATE\nship_session_started_at: "2026-01-05T09:00:00Z"\n')

    def saved(*rows: dict[str, Any]) -> str:
        words = {"accepted": "accept", "rejected": "reject"}
        named = [
            {**row, "finding": f"G{n}", "issue": "x", "severity": "MED", "disposition": words[row["disposition"]]}
            for n, row in enumerate(rows, 1)
        ]
        return server.rulings_file(sha, named)["path"]

    low = {**RULED[1], "root_cause_key": "low"}
    waits = {**RULED[0], "root_cause_key": "w", "disposition": "accepted", "source": "automated-reviewer"}
    one, two, three = saved(*RULED, low), saved(waits), saved({**THREAD, "source": "repo-review"})
    entry = {"reviewed_sha": sha, "verdict": "CHANGES"}
    deferred = [{"path": one, "finding": "G4"}]
    calls: list[dict[str, Any]] = [
        {"entry": entry, "rulings": [one]},
        {"rulings": [two]},
        {"entry": entry, "rulings": [one], "deferred": deferred},
        {"rulings": [two]},
        {"findings": [{**THREAD, "finding": "T1"}]},
        {"rulings": [three]},
    ]
    out = _retro_of(tmp_path, *[(call, server.ship_gate_round(str(state), **call)) for call in calls])
    assert out["accepted_breaking_by_source"] == {"gate": 1, "automated-reviewer": 1, "human": 1, "repo-review": 1}
    assert out["accepted_by_kind"] == {"spec_gap": 2, "taste": 1, "build_defect": 2}
    assert (out["by_round"]["1"]["accepted_breaking"], out["by_round"]["1"]["rounds_with_breaking"]) == (4, 1)
    [held] = yaml.safe_load(state.read_text())["gate_round_log"]
    assert Counter(f["severity"] for f in held["findings"] if "severity" in f) == {"MED": 6}
    read = sessions._labels(server.ship_gate_round(str(state), **calls[0])["recorded"])
    assert Counter(f["disposition"] for f in read) == {"accepted": 5, "rejected": 1, "deferred": 1}


@pytest.mark.parametrize(
    ("answer", "breaking"),
    [({"recorded": []}, {}), ({"recorded": "?"}, {"gate": 1}), ({}, {"gate": 1})],
    ids=["none", "no-list", "left-out"],
)
def test_the_answer_says_what_was_recorded_before_the_call_does(tmp_path, answer, breaking):
    entry = {"entry": {"reviewed_sha": "abc", "verdict": "CHANGES", "findings": RULED}}
    out = _retro_of(tmp_path, (entry, {"rounds_total": 1, **answer}))
    assert out["accepted_breaking_by_source"] == breaking


def test_a_failed_pr_create_mentions_the_existing_pr_without_creating_it(tmp_path):
    url = "https://git.example.com/o/r/pull/9"
    call = {"type": "tool_use", "id": "b", "name": "Bash", "input": {"command": "pr create --fill"}}
    failed = {"type": "tool_result", "tool_use_id": "b", "is_error": True, "content": f"already exists:\n{url}"}
    main = tmp_path / "s.jsonl"
    _jsonl(
        main,
        _usage("m1", 1, call),
        {"type": "user", "timestamp": "2026-01-05T10:01:00Z", "message": {"content": [failed]}},
    )
    links = sessions.session_row(main)["links"]
    assert (links["pr_urls_created"], links["pr_urls_mentioned"]) == ([], [url]), "a failed create made no PR"


@pytest.mark.parametrize(
    "text",
    ["SPLIT_REQUIRED: two areas\nREVIEWED_SHA: abc\nVERDICT_FILE: /v.md", "TL;DR: safe to ship\nVERDICT_FILE: /v.md"],
)
def test_an_unfinished_gate_return_is_no_verdict(tmp_path, text):
    main = _gate_tree(tmp_path, [], text)
    [d] = sessions.session_row(main)["gate_dispatches"]
    assert d["verdicts"] == [], "a split, or a return without REVIEWED_SHA, finished no verdict"


def test_worker_returns_count_from_what_ship_phase_recorded_and_the_rest_are_not_recorded(tmp_path):
    def phase(n: int, name: str, outcome: str | None) -> tuple[dict, dict]:
        given = {"action": "return", "phase": name, "task": "AM-1", "outcome": outcome}
        result = {"path": "/s/ship-state.yaml", "phase_active": None, "illegal": [], "outcome": outcome}
        call = {"type": "tool_use", "id": f"p{n}", "name": "mcp__plugin_sy_sy__ship_phase", "input": given}
        return call, {"type": "tool_result", "tool_use_id": f"p{n}", "content": json.dumps(result)}

    dispatches = [
        {"type": "tool_use", "id": f"d{n}", "name": "Agent", "input": {"subagent_type": agent}}
        for n, agent in enumerate(("sy:ship-start", "sy:ship-build", "sy:ship-build", "sy:ship-gate"))
    ]
    quoted = {"type": "tool_result", "tool_use_id": "d1", "content": "NEEDS-DECISION: which key; OPTIONS: a, b"}
    calls, results = zip(
        *(phase(n, *r) for n, r in enumerate((("BUILD", "needs-decision"), ("BUILD", "done"), ("GATE", None)))),
        strict=True,
    )

    def returns(name: str, *blocks: dict, results: tuple[dict, ...] = ()) -> dict[str, int]:
        main = tmp_path / f"{name}.jsonl"
        reply = {"type": "user", "timestamp": "2026-01-05T10:01:00Z", "message": {"content": [quoted, *results]}}
        _jsonl(main, _usage("m1", 1, *dispatches, *blocks), reply)
        return sessions.session_row(main)["worker_returns"]

    assert returns("new", *calls, results=results) == {"needs_decision": 1, "done": 1, "not_recorded": 1}, (
        "a cleared GATE dispatch whose return nobody saw has no outcome; a fresh START's return is never stamped"
    )
    assert returns("old") == {"not_recorded": 3}, "a session from before the field: unknown, whatever its text says"


def test_versions_come_from_the_ledger_and_before_it_from_installed_skill_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))

    def skill(minute: int, path: str, *, meta: bool = True) -> dict:
        text = f"Base directory for this skill: {path}\n\nbody"
        stamp = f"2026-01-05T10:{minute:02}:00Z"
        return {"type": "user", "isMeta": meta, "timestamp": stamp, "message": {"content": [_text(text)]}}

    cache = "/h/.claude/plugins/cache/shipyard/sy"
    main = tmp_path / "s.jsonl"
    _jsonl(
        main,
        skill(1, f"{cache}/1.56.0/skills/spec"),
        skill(2, f"{cache}/1.56.0/skills/ship"),
        skill(3, f"{cache}/9.9.9/skills/ship", meta=False),
        skill(4, "/w/shipyard/skills/ship"),
        skill(5, f"{cache}/1.57.0/skills/ship"),
        skill(30, f"{cache}/1.58.0/skills/ship"),
    )
    ledger = tmp_path / "home" / ".claude" / "shipyard" / "session-versions" / "s.jsonl"

    def versions() -> list[tuple[str, bool]]:
        return [(v["version"], v["derived"]) for v in sessions.session_row(main)["plugin_versions"]]

    assert versions() == [("1.56.0", True), ("1.57.0", True), ("1.58.0", True)], "a person's quote names no version"
    ledger.parent.mkdir(parents=True)
    ledger.write_text(json.dumps({"at": "2026-01-05T10:29:00+00:00", "version": "1.58.0", "sha": None, "dirty": None}))
    assert versions() == [("1.56.0", True), ("1.57.0", True), ("1.58.0", False)], "a record replaces what it covers"


def _text(text: str) -> dict[str, str]:
    return {"type": "text", "text": text}


def test_replayed_transcript_records_count_once(tmp_path):
    def user(uuid: str, content: Any) -> dict:
        return {"type": "user", "uuid": uuid, "timestamp": "2026-01-05T10:01:00Z", "message": {"content": content}}

    agent = {"type": "tool_use", "id": "t1", "name": "Agent", "input": {"subagent_type": "sy:hunt"}}
    ask = {"type": "tool_use", "id": "t2", "name": "AskUserQuestion", "input": {"questions": []}}
    results = [
        {"type": "tool_result", "tool_use_id": "t1", "is_error": True, "content": "boom"},
        {"type": "tool_result", "tool_use_id": "t2", "content": "yes"},
    ]
    reply = _usage("m1", 1, agent, ask)
    main = tmp_path / "s.jsonl"
    _jsonl(
        main,
        user("u1", "hi"),
        {**reply, "uuid": "a1"},
        {**reply, "uuid": "a2"},
        user("r1", results),
        user("r2", results),
        user("u1", "hi"),
    )
    row = sessions.session_row(main)
    assert row["agents"]["dispatched"] == {"sy:hunt": 1}
    assert row["tool_errors"] == {"Agent": 1}
    assert row["tool_calls"] == {"Agent": 1, "AskUserQuestion": 1}
    assert row["agent_calls"] == {"main": {"calls": 2, "errors": 1, "hook_blocked": 0}}
    assert row["interventions"] == {
        "user_turns": 1,
        "interrupts": 0,
        "ask_user_question": 1,
        "ask_answers": 1,
        "permission_denials": 0,
    }
    assert row["by_skill"] == {"none": {"user_turns": 1, "asks": 1, "tool_errors": 1}}


def test_calls_are_counted_by_agent_type_and_copied_history_is_left_out(tmp_path):
    def call(uid: str, day: int, name: str, error: str | None = None) -> list[dict]:
        use = _usage(f"m-{uid}", 1, {"type": "tool_use", "id": uid, "name": name, "input": {}})
        block = {"type": "tool_result", "tool_use_id": uid, "content": error or "ok", "is_error": error is not None}
        result = {"type": "user", "message": {"content": [block]}}
        at = f"2026-03-0{day}T10:00:00Z"
        return [{**r, "uuid": f"{uid}-{i}", "timestamp": at} for i, r in enumerate((use, result))]

    history = [*call("p1", 1, "Bash"), *call("p2", 1, "Bash", "Exit code 1")]
    _jsonl(tmp_path / "-w" / "parent.jsonl", *history)
    _jsonl(tmp_path / "-w" / "fork.jsonl", *history, *call("f1", 2, "Read"))
    sub = tmp_path / "-w" / "fork" / "subagents"
    _jsonl(sub / "agent-g.jsonl", *call("g1", 2, "Bash", "PreToolUse:Bash hook error: no"), *call("g2", 2, "Bash"))
    (sub / "agent-g.meta.json").write_text(json.dumps({"agentType": "sy:gate", "spawnDepth": 1}))
    _jsonl(sub / "agent-n.jsonl", *call("n1", 2, "Read"))

    rows = {r["session_id"]: r for r in sessions.collect([tmp_path])}

    assert rows["parent"]["agent_calls"] == {"main": {"calls": 2, "errors": 1, "hook_blocked": 0}}
    assert rows["fork"]["tool_calls"] == {"Read": 2, "Bash": 2}, "the parent's two calls are copied history"
    assert rows["fork"]["agent_calls"] == {
        "main": {"calls": 1, "errors": 0, "hook_blocked": 0},
        "sy:gate": {"calls": 2, "errors": 1, "hook_blocked": 1},
        "unknown": {"calls": 1, "errors": 0, "hook_blocked": 0},
    }


def test_an_advisor_call_counts_the_requests_own_context_not_the_sum_of_its_iterations(tmp_path):
    """Top-level usage sums the two `message` iterations (201k); the context is the last one's 101k."""

    def it(kind: str, read: int) -> dict:
        return {"type": kind, "input_tokens": 10, "cache_read_input_tokens": read, "cache_creation_input_tokens": 990}

    iterations = [it("message", 99_000), it("advisor_message", 99_000), it("message", 100_000)]
    usage = {"input_tokens": 20, "cache_read_input_tokens": 199_000, "cache_creation_input_tokens": 1980}
    user = {"type": "user", "timestamp": "2026-11-20T01:00:00Z", "message": {"role": "user", "content": "hi"}}
    reply = {
        "type": "assistant",
        "timestamp": "2026-11-20T01:00:05Z",
        "requestId": "r1",
        "message": {
            "id": "m1",
            "model": "claude-opus-5-5",
            "content": [{"type": "text", "text": "ok"}],
            "usage": {**usage, "iterations": iterations},
        },
    }
    path = tmp_path / "s.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in (user, reply)), encoding="utf-8")
    assert sessions.session_row(path)["cache"]["peak_context"] == 101_000


def test_a_long_context_haiku_request_is_tallied_under_its_long_key(tmp_path):
    """Haiku 5.5 bills a context over 100,000 tokens at its long tier; exactly 100,000 is still the base tier."""

    def reply(msg: str, minute: int, read: int) -> dict:
        usage = {"input_tokens": 1, "cache_read_input_tokens": read, "cache_creation_input_tokens": 1_000}
        message = {"id": msg, "model": "claude-haiku-5-5", "content": [], "usage": usage}
        return {"type": "assistant", "timestamp": f"2026-11-20T01:{minute:02d}:00Z", "message": message}

    main = tmp_path / "s.jsonl"
    _jsonl(main, reply("m1", 0, 0), reply("m2", 10, 99_000), reply("m3", 20, 98_999))
    row = sessions.session_row(main)
    tokens = row["tokens"]
    assert {m: c["cache_read_input_tokens"] for m, c in tokens["main"].items()} == {
        "claude-haiku-5-5": 98_999,
        "long:claude-haiku-5-5": 99_000,
    }, tokens["main"]
    assert {m: c["cache_read_input_tokens"] for m, c in tokens["by_skill"]["none"].items()} == {
        "claude-haiku-5-5": 98_999,
        "long:claude-haiku-5-5": 99_000,
    }, tokens["by_skill"]
    assert row["cache"]["gt_5m"]["write_tokens"] == {
        "long:claude-haiku-5-5": {"5m": 1_000, "1h": 0},
        "claude-haiku-5-5": {"5m": 1_000, "1h": 0},
    }, row["cache"]
    assert list(row["usage"]["by_model"]) == ["claude-haiku-5-5"], "usage totals stay keyed by the plain model"


def test_a_cache_break_is_a_lost_prefix_rewritten_within_five_minutes_not_a_compaction_or_idle_gap(tmp_path):
    def reply(msg: str, minute: int, model: str, read: int, write: int) -> dict:
        usage = {"input_tokens": 1, "cache_read_input_tokens": read, "cache_creation_input_tokens": write}
        message = {"id": msg, "model": model, "content": [], "usage": usage}
        return {"type": "assistant", "timestamp": f"2026-11-20T01:{minute:02d}:00Z", "message": message}

    advisor = reply("m7", 21, "claude-sonnet-5-5", 0, 50_000)
    first = {"type": "message", "cache_creation_input_tokens": 20_000}
    own = {"type": "message", "cache_read_input_tokens": 0, "cache_creation_input_tokens": 30_000}
    ttl = {"ephemeral_1h_input_tokens": 20_000}
    advisor["message"]["usage"] |= {"cache_creation": ttl, "iterations": [first | {"cache_creation": ttl}, own]}
    main = tmp_path / "s.jsonl"
    _jsonl(
        main,
        reply("m1", 0, "claude-opus-5-5", 0, 50_000),
        reply("m2", 1, "claude-opus-5-5", 50_000, 1_000),
        reply("m3", 2, "claude-sonnet-5-5", 0, 52_000),
        reply("m4", 3, "claude-sonnet-5-5", 20_000, 40_000),
        reply("m5", 4, "claude-sonnet-5-5", 15_000, 5_000),
        reply("m6", 20, "claude-sonnet-5-5", 0, 21_000),
        advisor,
    )
    breaks = sessions.session_row(main)["cache"]["breaks"]
    assert breaks == {
        "count": 3,
        "causes": {"model_switch": 1, "prefix_changed": 2},
        "write_tokens": {"none": {"claude-sonnet-5-5": {"5m": 122_000, "1h": 0}}},
    }, "m5 shrank like a compaction, m6 followed an idle gap, and m7 is priced from its own iteration, not the sum"


def test_an_unreadable_subagent_dir_raises_rather_than_dropping_its_usage(monkeypatch):
    def denied_walk(top, onerror=None, **kwargs):
        assert onerror is not None
        onerror(PermissionError(13, "Permission denied", str(top)))
        return iter(())

    monkeypatch.setattr(sessions.os, "walk", denied_walk)
    with pytest.raises(PermissionError):
        sessions.session_row(FIXTURES / "-work-widgets" / "s1.jsonl")


def test_an_unreadable_project_dir_raises_rather_than_dropping_its_sessions(monkeypatch):
    iterdir = Path.iterdir

    def denied_iterdir(self: Path):
        if self.name == "-work-widgets":
            raise PermissionError(13, "Permission denied", str(self))
        return iterdir(self)

    monkeypatch.setattr(sessions.Path, "iterdir", denied_iterdir)
    with pytest.raises(PermissionError):
        sessions.collect([FIXTURES])


@pytest.mark.parametrize("parent_in_window", [True, False])
def test_a_forked_chat_counts_only_what_it_added_to_its_parent(tmp_path, parent_in_window):
    def user(uuid: str, at: str, text: str) -> dict:
        return {"type": "user", "uuid": uuid, "timestamp": at, "cwd": "/work/app", "message": {"content": text}}

    def reply(uuid: str, at: str, msg: str, n: int) -> dict:
        message = {"id": msg, "model": "model-big", "content": [], "usage": {"input_tokens": n, "output_tokens": 1}}
        return {"type": "assistant", "uuid": uuid, "timestamp": at, "requestId": f"q-{msg}", "message": message}

    history = [
        user("p1", "2026-03-01T10:00:00Z", "start"),
        reply("p2", "2026-03-01T10:00:05Z", "m1", 100),
        user("p3", "2026-03-01T10:01:00Z", "next"),
        reply("p4", "2026-03-01T10:01:05Z", "m2", 200),
    ]
    queued = {"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-03-02T09:00:00Z"}
    added = [
        user("f1", "2026-03-02T09:00:10Z", "fork one"),
        reply("f2", "2026-03-02T09:00:15Z", "m3", 7),
        user("f3", "2026-03-02T09:01:00Z", "fork two"),
    ]
    parent, fork = tmp_path / "-work-app" / "parent.jsonl", tmp_path / "-work-app" / "fork.jsonl"
    _jsonl(parent, *history)
    _jsonl(fork, queued, *history, *added)
    since = None
    if not parent_in_window:
        old = datetime(2026, 3, 1, 11, tzinfo=UTC).timestamp()
        os.utime(parent, (old, old))
        since = datetime(2026, 3, 1, 12, tzinfo=UTC)

    rows = {r["session_id"]: r for r in sessions.collect([tmp_path], since=since)}
    assert sorted(rows) == (["fork", "parent"] if parent_in_window else ["fork"])
    row = rows["fork"]
    assert (row["forked_from"], row["copied_from_transcripts"], row["copied_records"]) == (
        "parent",
        [str(parent.resolve())],
        4,
    )
    assert row["interventions"]["user_turns"] == 2, "the parent's two turns are copied history"
    assert (row["usage"]["totals"]["input_tokens"], row["usage"]["totals"]["output_tokens"]) == (7, 1)
    assert row["tokens"]["main"]["model-big"]["input_tokens"] == 7
    assert (row["started_at"], row["first_prompt"]) == ("2026-03-02T09:00:00Z", "fork one")
    assert row["projects_root"] == str(tmp_path)
    if parent_in_window:
        alone = sessions.session_row(parent)
        assert rows["parent"] == {**alone, "projects_root": str(tmp_path)}, "the fork read later changes nothing"
        assert (alone["usage"]["totals"]["input_tokens"], alone["forked_from"], alone["copied_records"]) == (
            300,
            None,
            0,
        )


FINDING = {"root_cause_key": "k", "disposition": "accepted", "impact": "breaking", "source": "gate", "kind": "spec_gap"}


def _jsonl(path: Path, *records: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records))


def _usage(msg: str, n: int, *content: dict) -> dict:
    model = {
        "id": msg,
        "model": "model-big",
        "usage": {"input_tokens": n, "output_tokens": 1},
        "content": list(content),
    }
    return {"type": "assistant", "timestamp": "2026-01-05T10:00:00Z", "message": model}


def _calls_and_results(calls: list[dict], result: str) -> list[dict]:
    """Each tool call in its own request, followed by its successful result."""
    records = []
    for i, call in enumerate(calls):
        records.append(_usage(f"m{i}", 1, {"type": "tool_use", "id": f"c{i}", **call}))
        content = [{"type": "tool_result", "tool_use_id": f"c{i}", "content": result}]
        records.append({"type": "user", "timestamp": "2026-01-05T10:01:00Z", "message": {"content": content}})
    return records


def _gate_tree(root: Path, worker: list[dict], verdict: str = "") -> Path:
    """A main transcript whose ship-gate worker wrote `worker` and whose sy:gate child returned `verdict`."""
    main = root / "s.jsonl"
    _jsonl(main, _usage("main", 1))
    sub = root / "s" / "subagents"
    _jsonl(sub / "agent-w.jsonl", *worker)
    _jsonl(sub / "agent-v.jsonl", _usage("v", 1, {"type": "text", "text": verdict}))
    (sub / "agent-w.meta.json").write_text(json.dumps({"agentType": "sy:ship-gate", "spawnDepth": 1}))
    (sub / "agent-v.meta.json").write_text(json.dumps({"agentType": "sy:gate", "parentAgentId": "w", "spawnDepth": 2}))
    return main


def test_a_chained_fork_whose_id_sorts_before_its_parents_is_still_read_after_it(tmp_path):
    def user(uuid: str, text: str) -> dict:
        at = "2026-03-01T10:00:00Z"
        return {"type": "user", "uuid": uuid, "timestamp": at, "cwd": "/w", "message": {"content": text}}

    records = [user("u1", "a"), user("u2", "b"), user("u3", "c"), user("u4", "d")]
    for stem, count in (("a-fork-of-b", 3), ("b-fork-of-c", 2), ("c-root", 1)):
        _jsonl(tmp_path / "-w" / f"{stem}.jsonl", *({**r, "sessionId": stem} for r in records[:count]))
    # c-root is the root, b-fork-of-c extends it, a-fork-of-b extends that; ids sort the opposite way
    rows = {r["session_id"]: r for r in sessions.collect([tmp_path])}
    assert rows["c-root"]["copied_records"] == 0
    assert (rows["b-fork-of-c"]["forked_from"], rows["b-fork-of-c"]["copied_records"]) == ("c-root", 1)
    assert rows["a-fork-of-b"]["copied_records"] == 2, "a's first two records are b's, not its own"


@pytest.mark.parametrize("uuidless", [True, False])
def test_a_parent_resumed_after_its_fork_is_ordered_by_its_first_uuidless_record(tmp_path, uuidless):
    def user(uuid: str, at: str) -> dict:
        return {"type": "user", "uuid": uuid, "timestamp": at, "cwd": "/w", "message": {"content": uuid}}

    def mark(at: str) -> list[dict]:
        return [{"type": "queue-operation", "operation": "enqueue", "timestamp": at}] if uuidless else []

    history = [user("p1", "2026-03-01T10:00:00Z"), user("p2", "2026-03-01T10:01:00Z")]
    _jsonl(
        tmp_path / "-w" / "b-parent.jsonl",
        history[0],
        *mark("2026-03-01T10:00:30Z"),
        history[1],
        user("p3", "2026-03-03T10:00:00Z"),
    )
    _jsonl(
        tmp_path / "-w" / "a-fork.jsonl", *history, *mark("2026-03-02T09:00:00Z"), user("f1", "2026-03-02T09:00:10Z")
    )
    # neither contains the other's uuids, both start at p1, and the fork's id sorts first
    rows = {r["session_id"]: r for r in sessions.collect([tmp_path])}
    flagged = {s for s, r in rows.items() if any("fork_order_unresolved" in w for w in r["usage"]["warnings"])}
    if uuidless:
        assert (rows["a-fork"]["forked_from"], rows["b-parent"]["forked_from"], flagged) == ("b-parent", None, set())
    else:
        assert rows["b-parent"]["forked_from"] == "a-fork", "nothing tells them apart: first-timestamp order is kept"
        assert flagged == {"a-fork", "b-parent"}, "both rows carry the unresolved-order caveat"


@pytest.mark.parametrize("cleared", [False, True])
def test_a_fork_continues_under_the_skill_its_copied_history_was_running(tmp_path, cleared):
    def user(uuid: str, at: str, text: str) -> dict:
        return {"type": "user", "uuid": uuid, "timestamp": at, "cwd": "/w", "message": {"content": text}}

    def reply(uuid: str, at: str, msg: str) -> dict:
        message = {"id": msg, "model": "model-big", "content": [], "usage": {"input_tokens": 1, "output_tokens": 1}}
        return {"type": "assistant", "uuid": uuid, "timestamp": at, "message": message}

    history = [
        user("p1", "2026-03-01T10:00:00Z", "<command-name>/sy:ship</command-name>"),
        user("p2", "2026-03-01T10:00:10Z", "go"),
        reply("p3", "2026-03-01T10:00:20Z", "m1"),
    ]
    if cleared:
        history.append(user("p4", "2026-03-01T10:01:00Z", "<command-name>/clear</command-name>"))
    _jsonl(tmp_path / "-w" / "parent.jsonl", *history)
    added = [user("f1", "2026-03-02T09:00:00Z", "fork turn"), reply("f2", "2026-03-02T09:00:10Z", "m2")]
    _jsonl(tmp_path / "-w" / "fork.jsonl", *history, *added)
    rows = {r["session_id"]: r for r in sessions.collect([tmp_path])}
    fork, parent = rows["fork"], rows["parent"]
    skill = "none" if cleared else "sy:ship"
    assert fork["by_skill"] == {skill: {"user_turns": 1}}, "the fork's own turn runs under the inherited skill"
    assert list(fork["tokens"]["by_skill"]) == [skill]
    assert fork["skills"]["slash"] == {}, "copied slash commands are not the fork's own"
    assert parent["skills"]["slash"]["sy:ship"] == 1
    assert (fork["inherited_skill"], parent["inherited_skill"]) == (None if cleared else "sy:ship", None)
