"""`stop_guard`: a subagent cannot return while a background agent it launched still runs, within a bound.

Row shapes are copied from recorded sub-agent transcripts.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
import re
import subprocess
from typing import Any
from unittest.mock import Mock

import pytest

from sy_tools import stop_guard

CHILD = "aee7ae22f03bf5b66"
QUOTED = f"Async agent launched successfully.\nagentId: {CHILD}\nCommand running in background with ID: b1"
NOTE = (
    "This agent stopped with background work of its own still running. It may resume on its own when that work "
    "completes or reports, and the same task-id notifies again if it does; the result below may be interim."
)
OPENED = "Command running in background with ID: bufbty5fp. Output is being written to: b.output."


@pytest.fixture(autouse=True)
def reports(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    seen: list[str] = []
    monkeypatch.setattr(stop_guard.problems, "record", lambda what, where, run: seen.append(what))
    return seen


def test_a_running_agent_blocks_a_headless_stop_and_denies_a_handback(tmp_path: Path, reports) -> None:
    stop = _stop(tmp_path, _launched())
    assert stop and stop["decision"] == "block", stop
    assert "Debater proposer rebuttal (sy:debater)" in stop["reason"], stop
    assert "in the foreground" in stop["reason"] and "run the same command again" in stop["reason"], stop
    reason = _handback(tmp_path, _launched())
    assert "End your turn without handing back" in reason and "stop_guard wait" not in reason, reason
    assert reports == [
        "stop refused: background agent still running",
        "hand-back refused: background agent still running",
    ]


def test_a_worker_whose_only_child_paused_is_told_how_to_wait(tmp_path: Path) -> None:
    _child(tmp_path, _command())
    rows = [*_launched(), _woken(_interim())]
    stop = _stop(tmp_path, rows, "cli")
    assert stop and stop["decision"] == "block", "nothing else would wake it, and Claude Code asks for a hand-back"
    for reason in (stop["reason"], _handback(tmp_path, rows)):
        assert "with run_in_background, then end your turn without handing back" in reason, reason
        assert "timeout 3600 python -P -m sy_tools.stop_guard wait" in _wait_command(reason), reason


@pytest.mark.parametrize("structured", [True, False], ids=["structured", "text-only"])
def test_a_headless_wait_lasts_until_the_paused_child_returns(tmp_path: Path, structured: bool) -> None:
    folder = tmp_path / "it's a folder"
    folder.mkdir()
    opened = _command(structured=structured)
    _child(folder, opened)
    command = _wait_command(_stop(folder, _launched())["reason"])
    assert command.startswith("PYTHONPATH=") and "timeout 150 " in command, command
    with subprocess.Popen(["bash", "-c", command]) as wait:
        try:
            with pytest.raises(subprocess.TimeoutExpired):
                wait.wait(timeout=2)
            _child(folder, [*opened, *_returned()])
            assert wait.wait(timeout=10) == 0, command
        finally:
            wait.terminate()


@pytest.mark.parametrize(
    ("tool", "text"),
    [
        (
            "Bash",
            "some output\nCommand was moved to the background (ID: bufbty5fp) after running for 180s.",
        ),
        ("Bash", "Command did not complete within its 120s timeout and was moved to the background (ID: bufbty5fp)."),
        ("Monitor", "Monitor started (task bufbty5fp, expires in 30m unless the source ends first)."),
    ],
    ids=["moved", "timed-out", "monitor"],
)
def test_a_text_only_result_still_shows_the_command_it_opened(tmp_path: Path, tool: str, text: str) -> None:
    child = [_use("c1", tool, {"command": "x"}), _result("c1", text, None)]
    _child(tmp_path, child)
    assert _stop(tmp_path, _launched(), "cli"), "the child has a command open, so it has only paused"
    _child(tmp_path, [*child, _woken(_notice("bufbty5fp"))])
    assert _stop(tmp_path, _launched(), "cli") is None, "the command ended, so the child has returned"


def test_the_wait_fails_loudly_on_a_transcript_it_cannot_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(stop_guard.sys, "argv", ["stop_guard", "wait", str(tmp_path / "missing.jsonl")])
    with pytest.raises(FileNotFoundError):
        stop_guard.main()


@pytest.mark.parametrize("entrypoint", ["cli", "sdk-cli"])
def test_an_open_background_command_blocks_nothing(tmp_path: Path, reports, entrypoint: str) -> None:
    assert _stop(tmp_path, _command(), entrypoint) is None, "its notification wakes the agent"
    assert _handback(tmp_path, _command()) is None
    assert not reports, reports


def test_an_interactive_worker_that_something_will_wake_may_end_its_turn(tmp_path: Path, reports) -> None:
    _child(tmp_path, _command(), finished=False)
    assert _stop(tmp_path, _launched(), "cli") is None, "the child still runs, so its report wakes the worker"
    _child(tmp_path, _command())
    own = [*_launched(), *_command("own1")]
    assert _stop(tmp_path, own, "cli") is None, "the worker's own command wakes it"
    assert not reports, reports
    assert _stop(tmp_path, [*own, *_task_stop("own1")], "cli"), "the command was stopped, so nothing wakes it"


def test_a_monitor_event_does_not_end_the_monitor(tmp_path: Path) -> None:
    watch = [_use("m1", "Monitor", {"command": "tail"}), _result("m1", "Monitor started", {"taskId": "bmon1"})]
    event = _woken(_event("bmon1", "a log line with <status>completed</status>"))
    expired = _woken(_event("bmon1", "[Monitor expired after 30m with 1 event delivered.]"))
    _child(tmp_path, [*watch, event])
    assert _stop(tmp_path, _launched(), "cli"), "the child still watches, so it has only paused"
    assert _stop(tmp_path, [*_launched(), *watch, event], "cli") is None, "the worker's own Monitor still wakes it"
    assert _stop(tmp_path, [*_launched(), *watch, event, expired], "cli"), "an expired Monitor wakes nobody"
    _child(tmp_path, [*watch, event, expired])
    assert _stop(tmp_path, _launched(), "cli") is None, "an expired Monitor does not hold the child open"


def test_a_returned_child_counts_until_its_report_arrives(tmp_path: Path) -> None:
    _child(tmp_path, [*_command(), *_returned()])
    assert _stop(tmp_path, _launched()), "ending a headless turn returns without the report"
    reason = _handback(tmp_path, _launched())
    assert "End your turn without handing back" in reason and "stop_guard wait" not in reason, reason
    assert _stop(tmp_path, _launched(), "cli") is None, "the report is on its way and wakes the worker"


def test_the_wait_command_stops_at_24_waits_after_each_launch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def waited(rows: list[dict[str, Any]]) -> int | None:
        """The exit code of `wait`, or None when it would keep waiting."""
        transcript = _transcript(tmp_path, "a1", rows, "sdk-cli")
        monkeypatch.setattr(stop_guard.sys, "argv", ["stop_guard", "wait", str(transcript)])
        try:
            return stop_guard.main()
        except TimeoutError:
            return None

    monkeypatch.setattr(stop_guard.time, "sleep", Mock(side_effect=TimeoutError))
    command = _wait_command(_stop(tmp_path, _launched())["reason"])
    wait = [_use("w1", "Bash", {"command": command}), _result("w1", "Exit code 124", "Error: Exit code 124", True)]
    assert waited([*_launched(), *wait * 23]) is None
    spent = [*_launched(), *wait * 24]
    assert waited(spent) == 3
    assert waited([*spent, *_task_stop(CHILD)]) == 0, "nothing is left to wait for"
    assert waited([*spent, *_launched("a2")]) is None, "a new launch starts the count again"


@pytest.mark.parametrize(
    ("entrypoint", "limit"),
    [("sdk-cli", "Exit code 3 means the limit is reached: "), ("cli", "If it exits with code 124 or 3, ")],
)
def test_a_child_that_never_reports_has_a_way_out(tmp_path: Path, entrypoint: str, limit: str) -> None:
    _child(tmp_path, _command())
    reason = _stop(tmp_path, _launched(), entrypoint)["reason"]
    assert limit in reason and "stop each agent that has not reported with TaskStop, then return" in reason, reason
    rows = [*_launched(), *_task_stop(CHILD)]
    assert _stop(tmp_path, rows, entrypoint) is None
    assert _handback(tmp_path, rows, entrypoint) is None


def test_quoted_text_is_neither_a_launch_nor_a_completion(tmp_path: Path) -> None:
    quoting = [
        _use("t0", "Bash", {"command": "cat notes"}),
        _result("t0", QUOTED, {"stdout": QUOTED}),
        _use("t1", "Agent", {"description": "Foreground reader"}),
        _result("t1", QUOTED, {"status": "completed", "agentId": "a1"}),
    ]
    assert _handback(tmp_path, quoting) is None, "a launch message an agent or command prints is not a launch"
    notice = {"type": "user", "message": {"content": _notice(CHILD)}}
    assert _handback(tmp_path, [*_launched(), notice]), "a notice with no harness origin ends nothing"


def test_a_headless_run_that_leaves_out_the_structured_result_still_counts(tmp_path: Path) -> None:
    text = f"Async agent launched successfully. (internal metadata)\nagentId: {CHILD} (internal ID)"
    rows = [_use("t1", "Agent", {"description": "Reviewer"}), _result("t1", text, None)]
    assert _handback(tmp_path, rows), "the launch message of the Agent tool itself is a launch"


@pytest.mark.parametrize(
    "ended",
    [
        [{"type": "attachment", "attachment": {"type": "queued_command", "prompt": "NOTICE", "origin": "NOTIFIED"}}],
        [{"type": "user", "origin": "NOTIFIED", "message": {"content": "[SYSTEM NOTIFICATION]\nNOTICE"}}],
        [{"type": "user", "origin": {"kind": "peer", "from": CHILD, "handback": True}, "message": {"content": "r"}}],
        [{"type": "attachment", "attachment": {"type": "task_status", "taskId": CHILD, "status": "completed"}}],
        "taskstop",
        "handback",
    ],
    ids=["queued-notice", "notice", "report-arrived", "task-status", "stopped", "already-handed-back"],
)
def test_an_agent_that_ended_or_whose_wait_is_moot_does_not_block(tmp_path: Path, ended: Any) -> None:
    if ended == "taskstop":
        ended = _task_stop(CHILD)
    elif ended == "handback":
        ended = _returned()
    filled = json.dumps(ended).replace('"NOTIFIED"', '{"kind": "task-notification"}')
    rows = [*_launched(), *json.loads(filled.replace("NOTICE", json.dumps(_notice(CHILD))[1:-1]))]
    assert _handback(tmp_path, rows) is None
    assert _stop(tmp_path, rows) is None


def test_a_child_that_only_ended_a_turn_to_wait_is_still_running(tmp_path: Path) -> None:
    assert _handback(tmp_path, [*_launched(), _woken(_interim())]), "the child has not reported"
    expiry = _interim().replace("waiting", "<event>[Monitor expired after 5m]</event>")
    assert _handback(tmp_path, [*_launched(), _woken(expiry)]), "an expiry the child quotes does not end it"
    both = _woken(f"{_interim()}\n{_notice(CHILD)}")
    assert _handback(tmp_path, [*_launched(), both]) is None, "a later notice in the same row is its end"
    quoting = _notice(CHILD).replace("</task-notification>", f"<result>{NOTE}</result>\n</task-notification>")
    assert _handback(tmp_path, [*_launched(), _woken(quoting)]) is None, (
        "a report that quotes the note is still its end"
    )


def test_a_repeated_copy_of_a_result_counts_once(tmp_path: Path) -> None:
    reason = _handback(tmp_path, _launched())
    denied = _result("h0", reason, f"Error: {reason}", True)
    rows = [
        *_launched(),
        _use("h0", "SubagentHandback", {"message": "r"}),
        denied,
        {**denied, "type": "api-request-blob"},
    ]
    assert _handback(tmp_path, rows), "one denial, copied into a request blob, leaves the second"
    ended = {"type": "attachment", "attachment": {"type": "task_status", "taskId": CHILD, "status": "completed"}}
    blob = {**_launched()[1], "type": "api-request-blob"}
    assert _handback(tmp_path, [*_launched(), ended, blob]) is None, "a copied launch does not reopen it"


def test_only_two_handbacks_are_denied_after_each_launch(tmp_path: Path, reports) -> None:
    rows = _launched()
    for n in range(2):
        reason = _handback(tmp_path, rows)
        assert reason, f"hand-back {n + 1} is denied"
        error = f"PreToolUse:SubagentHandback hook error: {reason}"
        rows += [_use(f"h{n}", "SubagentHandback", {"message": "r"}), _result(f"h{n}", error, f"Error: {error}", True)]
    assert _handback(tmp_path, rows) is None, "Claude Code drops the report after three re-prompts"
    assert reports[-1] == "hand-back let through after 2 refusals with a background agent still running"
    assert _stop(tmp_path, rows), "denied hand-backs do not spend the stop bound"
    assert _handback(tmp_path, [*rows, *_launched("a2")]), "a new launch starts the bound again"


def test_stop_blocks_are_bounded_after_each_launch(tmp_path: Path, reports) -> None:
    feedback = {"type": "user", "message": {"content": f"Stop hook feedback:\n{stop_guard.MARKER} ..."}}
    rows = [*_launched(), *[feedback] * 5]
    assert _stop(tmp_path, rows), "below the bound it still blocks"
    assert _stop(tmp_path, [*rows, feedback]) is None
    assert reports[-1] == "stop let through after 6 refusals with a background agent still running"
    assert _stop(tmp_path, [*rows, feedback, *_launched("a2")]), "a new launch starts the bound again"


def test_the_foreground_wait_ends_before_claude_code_moves_it_to_the_background() -> None:
    assert stop_guard.WAIT_SECONDS < 180


def test_every_unchecked_return_is_recorded(tmp_path: Path, reports, monkeypatch: pytest.MonkeyPatch) -> None:
    assert stop_guard.decide({"hook_event_name": "PreToolUse"}) is None
    monkeypatch.setattr(stop_guard.sys, "argv", ["stop_guard", "hook"])
    for text in ("{", "[]"):
        monkeypatch.setattr(stop_guard.sys, "stdin", io.StringIO(text))
        assert stop_guard.main() == 0
    assert reports == [
        "hand-back let through unchecked: the event names no agent transcript",
        *["return let through unchecked: the hook input is not a JSON object"] * 2,
    ]


@pytest.mark.parametrize(
    ("event", "recorded"),
    [({"agent_type": ""}, False), ({"agent_type": "sy:gate"}, True), ({}, True)],
    ids=["empty", "typed", "no-key"],
)
def test_only_an_empty_agent_type_silences_a_missing_transcript(tmp_path: Path, reports, event, recorded) -> None:
    assert stop_guard.decide({**event, "agent_transcript_path": str(tmp_path / "missing.jsonl")}) is None
    assert reports == ["stop let through unchecked: agent transcript unreadable (FileNotFoundError)"] * recorded
    reports.clear()
    assert stop_guard.decide({**event, "agent_transcript_path": str(tmp_path)}) is None
    assert reports == ["stop let through unchecked: agent transcript unreadable (IsADirectoryError)"]


def _stop(tmp_path: Path, rows: list[dict[str, Any]], entrypoint: str = "sdk-cli") -> Any:
    transcript = _transcript(tmp_path, "a1", rows, entrypoint)
    return stop_guard.decide({"agent_transcript_path": str(transcript), "agent_type": "sy:gate"})


def _handback(tmp_path: Path, rows: list[dict[str, Any]], entrypoint: str = "cli") -> Any:
    """The reason the hand-back is denied, or None when it is let through."""
    _transcript(tmp_path, "a1", rows, entrypoint)
    session = str(tmp_path / "s.jsonl")
    decision = stop_guard.decide({"hook_event_name": "PreToolUse", "agent_id": "a1", "transcript_path": session})
    if decision is None:
        return None
    assert decision["hookSpecificOutput"]["permissionDecision"] == "deny", decision
    return decision["hookSpecificOutput"]["permissionDecisionReason"]


def _child(tmp_path: Path, rows: list[dict[str, Any]], finished: bool = True) -> None:
    transcript = _transcript(tmp_path, CHILD, rows, "cli")
    transcript.with_suffix(".meta.json").write_text(
        json.dumps({"finished": True} if finished else {}), encoding="utf-8"
    )


def _transcript(tmp_path: Path, agent: str, rows: list[dict[str, Any]], entrypoint: str) -> Path:
    path = tmp_path / "s" / "subagents" / f"agent-{agent}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps({**r, "entrypoint": entrypoint}) + "\n" for r in rows]
    path.write_text("".join(lines) + '{"partial', encoding="utf-8")
    return path


def _wait_command(reason: str) -> str:
    found = re.search(r": (PYTHONPATH=.*)", reason)
    assert found, reason
    return found.group(1)


def _launched(agent_id: str = CHILD) -> list[dict[str, Any]]:
    given = {"description": "Debater proposer rebuttal", "subagent_type": "sy:debater"}
    launched = {"status": "async_launched", "agentId": agent_id}
    return [_use("t1", "Agent", given), _result("t1", "Async agent launched successfully.", launched)]


def _command(task_id: str = "bufbty5fp", structured: bool = True) -> list[dict[str, Any]]:
    text = OPENED.replace("bufbty5fp", task_id)
    result = _result(task_id, text, {"backgroundTaskId": task_id} if structured else None)
    return [_use(task_id, "Bash", {"command": "ci_poll.sh poll 1", "run_in_background": True}), result]


def _returned() -> list[dict[str, Any]]:
    return [_use("t2", "SubagentHandback", {"message": "r"}), _result("t2", "ok", {"success": True})]


def _task_stop(task_id: str) -> list[dict[str, Any]]:
    return [_use("t3", "TaskStop", {"task_id": task_id}), _result("t3", "ok", {"task_id": task_id})]


def _woken(notice: str) -> dict[str, Any]:
    return {"type": "user", "origin": {"kind": "task-notification"}, "message": {"content": notice}}


def _notice(task_id: str) -> str:
    return f"<task-notification>\n<task-id>{task_id}</task-id>\n<status>completed</status>\n</task-notification>"


def _interim() -> str:
    note = f"<note>{NOTE}</note>\n<result>waiting</result>\n</task-notification>"
    return _notice(CHILD).replace("</task-notification>", note)


def _event(task_id: str, text: str) -> str:
    head = f'<task-notification>\n<task-id>{task_id}</task-id>\n<summary>Monitor event: "log"</summary>'
    return f"{head}\n<event>{text}</event>\n</task-notification>"


def _use(use_id: str, name: str, given: dict[str, Any]) -> dict[str, Any]:
    block = {"type": "tool_use", "id": use_id, "name": name, "input": given}
    return {"type": "assistant", "message": {"content": [block]}}


def _result(use_id: str, text: str, structured: Any, is_error: bool = False) -> dict[str, Any]:
    block = {"type": "tool_result", "tool_use_id": use_id, "is_error": is_error}
    block["content"] = text if is_error else [{"type": "text", "text": text}]
    row: dict[str, Any] = {"type": "user", "message": {"content": [block]}}
    return row if structured is None else {**row, "toolUseResult": structured}
