"""Problem reports: scrubbed on write, grouped by what broke, bounded on disk, rendered by `/sy:retro`."""

from __future__ import annotations

from datetime import UTC, date, datetime
import json

import pytest

from sy_tools import problems, retro

CANARY = "problems-secret-0123456789"


@pytest.fixture(autouse=True)
def log_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(problems.config, "scratch_dir", lambda identifier: tmp_path)
    monkeypatch.setenv("PROBLEMS_TEST_TOKEN", CANARY)
    return tmp_path


def test_a_report_is_scrubbed_and_repeats_group_with_their_runs():
    first = problems.record(f"the push was refused with {CANARY}", "sy:ship GATE", "run-a")
    second = problems.record(f"the push was refused with {CANARY}", "sy:ship GATE", "run-b")
    text = problems.log_path().read_text(encoding="utf-8")
    assert CANARY not in text, "the secret value must never reach the log"
    assert "<REDACTED:PROBLEMS_TEST_TOKEN>" in text
    assert first["key"] == second["key"]
    today = datetime.now(UTC).date()
    assert problems.grouped(today, today) == [
        {
            "what": "the push was refused with <REDACTED:PROBLEMS_TEST_TOKEN>",
            "where": "sy:ship GATE",
            "count": 2,
            "runs": ["run-a", "run-b"],
        }
    ]


def test_a_secret_under_a_custom_name_is_scrubbed(monkeypatch):
    monkeypatch.setattr(problems.config, "extra_secret_words", lambda: frozenset({"PASSCODE"}))
    monkeypatch.setenv("DEPLOY_PASSCODE", "custom-secret-987")
    problems.record("login failed with custom-secret-987", "", "")
    assert "custom-secret-987" not in problems.log_path().read_text(encoding="utf-8")


def test_a_torn_line_is_reported_beside_the_lines_that_read():
    problems.record("guard blocked push", "sy:ship", "s-1")
    with problems.log_path().open("a", encoding="utf-8") as fh:
        fh.write('{"ts": "2026-0')
    today = datetime.now(UTC).date()
    assert {g["what"]: g["count"] for g in problems.grouped(today, today)} == {
        "guard blocked push": 1,
        "unreadable lines in problems.jsonl": 1,
    }


def test_grouped_keeps_only_reports_inside_the_window():
    rows = [
        ("2026-01-01T09:00:00+00:00", "old"),
        ("2026-02-10T09:00:00+00:00", "in"),
        ("2026-03-01T09:00:00+00:00", "new"),
    ]
    problems.log_path().write_text(
        "".join(json.dumps({"ts": ts, "key": what, "what": what, "where": "", "run": "r"}) + "\n" for ts, what in rows),
        encoding="utf-8",
    )
    assert [g["what"] for g in problems.grouped(date(2026, 2, 1), date(2026, 2, 28))] == ["in"]


def test_the_log_is_cut_to_its_newest_half_past_the_bound(monkeypatch):
    monkeypatch.setattr(problems, "MAX_LINES", 4)
    for n in range(5):
        problems.record(f"problem {n}", "", "r")
    kept = [json.loads(line)["what"] for line in problems.log_path().read_text(encoding="utf-8").splitlines()]
    assert kept == ["problem 3", "problem 4"]


def test_the_feedback_markdown_lists_problem_reports():
    disc = {
        "window": {"since": "2026-02-01", "until": "2026-02-28"},
        "shipyard_feedback": {
            "summary": "s",
            "signals": {"sessions": [], "totals": {}},
            "findings": [],
            "problem_reports": [{"what": "guard blocked push", "where": "", "count": 3, "runs": ["r1", "r2"]}],
        },
    }
    md = retro._feedback_md(disc)
    assert "## Problem reports (1)" in md
    assert "- 3x guard blocked push (where: unknown; runs: r1, r2)" in md


def test_a_once_report_is_logged_once_per_run():
    for run in ("s-1", "s-1", "s-2"):
        problems.record("waits by hand", "main session", run, once=True)
    today = datetime.now(UTC).date()
    assert [(g["count"], g["runs"]) for g in problems.grouped(today, today)] == [(2, ["s-1", "s-2"])]
