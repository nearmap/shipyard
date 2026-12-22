"""`dispatch_check`: an agent served on another model, or below its capped effort, is recorded; nothing else is."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sy_tools import dispatch_check


@pytest.fixture
def reports(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, str]]:
    seen: list[tuple[str, str, str]] = []
    monkeypatch.setattr(dispatch_check.config, "scratch_dir", lambda identifier: tmp_path / identifier)
    (tmp_path / "dispatch-checks").mkdir()
    monkeypatch.setattr(dispatch_check.problems, "record", lambda what, where, run: seen.append((what, where, run)))
    return seen


def test_a_model_the_dispatch_did_not_name_is_recorded_for_the_session(tmp_path: Path, reports) -> None:
    main = tmp_path / "s1.jsonl"
    main.write_text("", encoding="utf-8")
    agent = tmp_path / "s1" / "subagents" / "agent-a1.jsonl"
    agent.parent.mkdir(parents=True)
    agent.with_name("agent-a1.meta.json").write_text(json.dumps({"model": "opus", "effort": "high"}), encoding="utf-8")
    rows = [
        {"type": "assistant", "message": {"model": "<synthetic>"}},
        {"type": "assistant", "perTurnEffort": "high", "message": {"model": "claude-sonnet-5-5"}},
    ]
    agent.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    event = {"agent_type": "sy:slice", "agent_transcript_path": str(agent), "session_id": "s1"}

    dispatch_check.check(event)
    dispatch_check.check(event)
    with (tmp_path / "dispatch-checks" / "mismatches.jsonl").open("a", encoding="utf-8") as fh:
        fh.write('{"ts": "2026-0')

    [row], torn = dispatch_check.mismatches(main)
    assert torn == 1, "a line cut short is counted, not raised or dropped in silence"
    assert (row["agent"], row["model_dispatched"], row["models_served"]) == ("sy:slice", "opus", ["claude-sonnet-5-5"])
    assert [(where, run) for _, where, run in reports] == [("sy:slice", "s1")], reports
    assert dispatch_check.mismatches(tmp_path / "other.jsonl")[0] == [], "another session's mismatch is not this one's"


@pytest.mark.parametrize(
    ("dispatched", "served", "ceiling", "expected"),
    [
        ("max", {"xhigh"}, "xhigh", None),
        ("max", {"high"}, "xhigh", "xhigh"),
        ("high", {"high", "max"}, "max", None),
        ("high", {"medium"}, "max", "high"),
    ],
)
def test_an_effort_counts_short_only_below_the_dispatch_capped_at_the_ceiling(dispatched, served, ceiling, expected):
    found = dispatch_check.mismatch(
        {"model": "fable", "effort": dispatched}, {"claude-fable-5-2"}, served, lambda: (ceiling, "config")
    )
    assert (found and found["effort_expected"]) == expected, found
