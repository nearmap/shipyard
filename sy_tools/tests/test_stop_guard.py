"""`stop_guard`: a subagent cannot return while a background agent it launched still runs, within a bound.

Row shapes are copied from recorded sub-agent transcripts.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
import subprocess
from typing import Any

import pytest

from sy_tools import stop_guard

CHILD = "aee7ae22f03bf5b66"
QUOTED = f"Async agent launched successfully.\nagentId: {CHILD}\nCommand running in background with ID: b1"


@pytest.fixture(autouse=True)
def reports(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    seen: list[str] = []
    monkeypatch.setattr(stop_guard.problems, "record", lambda what, where, run: seen.append(what))
    return seen


def test_a_running_agent_blocks_a_headless_stop_and_denies_a_handback(tmp_path: Path, reports) -> None:
    stop = _stop(tmp_path, _launched(), [_running(CHILD)])
    assert stop and stop["decision"] == "block", stop
    assert "Debater proposer rebuttal (sy:debater)" in stop["reason"], stop
    assert str(tmp_path / f"agent-{CHILD}.meta.json") in stop["reason"], stop
    assert "run the same command again" in stop["reason"], stop
    denial = _handback(tmp_path, _launched())
    assert denial and denial["hookSpecificOutput"]["permissionDecision"] == "deny", denial
    reason = denial["hookSpecificOutput"]["permissionDecisionReason"]
    assert "End your turn without handing back" in reason and "sleep" not in reason, reason
    assert reports == [
        "stop refused: background agent still running",
        "hand-back refused: background agent still running",
    ]


def test_ending_a_turn_in_an_interactive_session_is_a_wait_and_never_blocked(tmp_path: Path, reports) -> None:
    assert _stop(tmp_path, _launched(), [_running(CHILD)], entrypoint="cli") is None
    assert not reports, reports


def test_an_open_background_command_blocks_nothing(tmp_path: Path, reports) -> None:
    rows = [
        _use("t1", "Bash", {"command": "ci_poll.sh poll 1", "run_in_background": True}),
        _result("t1", "Command running in background with ID: bufbty5fp", {"backgroundTaskId": "bufbty5fp"}),
    ]
    assert _stop(tmp_path, rows, [_running("bufbty5fp")]) is None, "its notification wakes the agent"
    assert _handback(tmp_path, rows) is None
    assert not reports, reports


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
        ended = [_use("t2", "TaskStop", {"task_id": CHILD}), _result("t2", "ok", {"task_id": CHILD})]
    elif ended == "handback":
        ended = [_use("t2", "SubagentHandback", {"message": "r"}), _result("t2", "ok", {"success": True})]
    filled = json.dumps(ended).replace('"NOTIFIED"', '{"kind": "task-notification"}')
    rows = [*_launched(), *json.loads(filled.replace("NOTICE", json.dumps(_notice(CHILD))[1:-1]))]
    assert _handback(tmp_path, rows) is None
    assert _stop(tmp_path, rows, [_running(CHILD)]) is None


def test_a_child_that_only_ended_a_turn_to_wait_is_still_running(tmp_path: Path) -> None:
    interim = _notice(CHILD).replace(
        "</task-notification>",
        "<result>This agent has not reported yet: it is waiting on its own background work</result>\n"
        "</task-notification>",
    )
    origin = {"kind": "task-notification"}
    rows = [*_launched(), {"type": "user", "origin": origin, "message": {"content": interim}}]
    assert _handback(tmp_path, rows), "the child has not reported"
    both = {"type": "user", "origin": origin, "message": {"content": f"{interim}\n{_notice(CHILD)}"}}
    assert _handback(tmp_path, [*_launched(), both]) is None, "a later notice in the same row is its end"


def test_a_repeated_copy_of_a_result_counts_once(tmp_path: Path) -> None:
    reason = _handback(tmp_path, _launched())["hookSpecificOutput"]["permissionDecisionReason"]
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


def test_background_tasks_narrows_a_stop_to_what_still_runs(tmp_path: Path) -> None:
    assert _stop(tmp_path, _launched(), []) is None, "a child the hook input no longer lists running is done"


def test_only_two_handbacks_are_denied(tmp_path: Path, reports) -> None:
    rows, reason = _launched(), None
    for n in range(2):
        denial = _handback(tmp_path, rows)
        assert denial, f"hand-back {n + 1} is denied"
        reason = denial["hookSpecificOutput"]["permissionDecisionReason"]
        error = f"PreToolUse:SubagentHandback hook error: {reason}"
        rows += [_use(f"h{n}", "SubagentHandback", {"message": "r"}), _result(f"h{n}", error, f"Error: {error}", True)]
    assert _handback(tmp_path, rows) is None, "Claude Code drops the report after three re-prompts"
    assert reports[-1] == "hand-back let through after 2 refusals with a background agent still running"
    assert _stop(tmp_path, rows, [_running(CHILD)]), "denied hand-backs do not spend the stop bound"


def test_stop_blocks_are_bounded(tmp_path: Path, reports) -> None:
    feedback = {"type": "user", "message": {"content": f"Stop hook feedback:\n{stop_guard.MARKER} ..."}}
    rows = [*_launched(), *[feedback] * 5]
    assert _stop(tmp_path, rows, [_running(CHILD)]), "below the bound it still blocks"
    assert _stop(tmp_path, [*rows, feedback], [_running(CHILD)]) is None
    assert reports[-1] == "stop let through after 6 refusals with a background agent still running"


def test_the_advice_can_be_followed(tmp_path: Path) -> None:
    for agent in ("sy:debate", "general-purpose"):
        reason = _handback(tmp_path, _launched(), agent)["hookSpecificOutput"]["permissionDecisionReason"]
        assert "TaskStop" in reason, reason
    assert stop_guard.WAIT_SECONDS < 180, "Claude Code moves a longer foreground command to the background"


def test_the_wait_command_ends_for_a_finished_child_whatever_its_path(tmp_path: Path) -> None:
    folder = tmp_path / "it's a folder"
    folder.mkdir()
    (folder / f"agent-{CHILD}.meta.json").write_text('{"finished":true}', encoding="utf-8")
    reason = stop_guard._reason([stop_guard.Launch(CHILD, "", "")], folder)
    command = next(line for line in reason.splitlines() if "bash -c" in line).split(": ", 1)[1]
    assert subprocess.run(["bash", "-c", command], timeout=10).returncode == 0, command


def test_every_unchecked_return_is_recorded(tmp_path: Path, reports, monkeypatch: pytest.MonkeyPatch) -> None:
    assert stop_guard.decide({"agent_transcript_path": str(tmp_path / "missing.jsonl")}) is None
    assert stop_guard.decide({"hook_event_name": "PreToolUse"}) is None
    monkeypatch.setattr(stop_guard.sys, "argv", ["stop_guard", "hook"])
    for text in ("{", "[]"):
        monkeypatch.setattr(stop_guard.sys, "stdin", io.StringIO(text))
        assert stop_guard.main() == 0
    assert reports == [
        "stop let through unchecked: agent transcript unreadable (FileNotFoundError)",
        "hand-back let through unchecked: the event names no agent transcript",
        *["return let through unchecked: the hook input is not a JSON object"] * 2,
    ]


def _stop(
    tmp_path: Path, rows: list[dict[str, Any]], background: list[dict[str, Any]], entrypoint: str = "sdk-cli"
) -> Any:
    rows = [{**r, "entrypoint": entrypoint} for r in rows]
    transcript = tmp_path / "agent-parent.jsonl"
    transcript.write_text("".join(json.dumps(r) + "\n" for r in rows) + '{"partial', encoding="utf-8")
    return stop_guard.decide({"agent_transcript_path": str(transcript), "background_tasks": background})


def _handback(tmp_path: Path, rows: list[dict[str, Any]], agent_type: str = "") -> Any:
    transcript = tmp_path / "s" / "subagents" / "agent-a1.jsonl"
    transcript.parent.mkdir(parents=True, exist_ok=True)
    transcript.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    session = str(tmp_path / "s.jsonl")
    event = {"hook_event_name": "PreToolUse", "agent_id": "a1", "agent_type": agent_type, "transcript_path": session}
    return stop_guard.decide(event)


def _launched() -> list[dict[str, Any]]:
    given = {"description": "Debater proposer rebuttal", "subagent_type": "sy:debater"}
    return [
        _use("t1", "Agent", given),
        _result("t1", "Async agent launched successfully.", {"status": "async_launched", "agentId": CHILD}),
    ]


def _notice(task_id: str) -> str:
    return f"<task-notification>\n<task-id>{task_id}</task-id>\n<status>completed</status>\n</task-notification>"


def _running(task_id: str) -> dict[str, str]:
    return {"id": task_id, "status": "running"}


def _use(use_id: str, name: str, given: dict[str, Any]) -> dict[str, Any]:
    block = {"type": "tool_use", "id": use_id, "name": name, "input": given}
    return {"type": "assistant", "message": {"content": [block]}}


def _result(use_id: str, text: str, structured: Any, is_error: bool = False) -> dict[str, Any]:
    block = {"type": "tool_result", "tool_use_id": use_id, "is_error": is_error}
    block["content"] = text if is_error else [{"type": "text", "text": text}]
    row: dict[str, Any] = {"type": "user", "message": {"content": [block]}}
    return row if structured is None else {**row, "toolUseResult": structured}
