"""SubagentStop and PreToolUse(SubagentHandback) hook: an agent may not return while an agent it launched still runs.

Commands:
  PYTHONPATH="${CLAUDE_PLUGIN_ROOT}" python -P -m sy_tools.stop_guard hook
      On PreToolUse for `SubagentHandback`, deny the hand-back; on SubagentStop in a headless session, print a
      `{"decision": "block"}` JSON. Either names each running agent and says how to wait. Print nothing when none runs.

An agent that returns while one it launched still runs has returned without that agent's report, which later lands in
whichever session is left, often the main one. What a return is depends on the session. An interactive one has
`SubagentHandback`, and ending the turn there only waits: the running agent's report wakes its parent. A headless one
(`claude -p`, an eval) has no such tool at 2.1.353, and ending the turn is the return. A background command never
blocks. Each agent is blocked at most `MAX_BLOCKS` times on a stop and denied at most `MAX_DENIALS` times on a
hand-back. Every refusal, and every return let through unchecked or past its bound, is recorded in the
`report_problem` log.
"""

from __future__ import annotations

# Runs as a hook on whatever bare `python` is on `PATH`: stdlib plus `sy_tools.problems` and what it imports.
from dataclasses import dataclass
import json
from pathlib import Path
import re
import sys
from typing import Any

from . import config, problems
from .guards.actor import event_agent

MARKER = "sy stop_guard:"
MAX_BLOCKS = 6
# Claude Code ends an agent, its report undelivered, after three re-prompts to hand back.
MAX_DENIALS = 2
# Claude Code moves a subagent's foreground command to the background at 180 seconds.
WAIT_SECONDS = 150
AGENT_TOOLS = ("Agent", "Task")
HANDBACK = "SubagentHandback"
STOP_FEEDBACK = "Stop hook feedback:"
NOTIFIED = re.compile(r"<task-notification>\s*<task-id>([^<\s]+)</task-id>(.*?)(?=<task-notification>|\Z)", re.S)
# Claude Code sends this notice each time a child ends a turn to wait on work of its own.
INTERIM = "This agent has not reported yet"
LAUNCHED_TEXT = re.compile(r"Async agent launched successfully\..*?^agentId: (\w+)", re.S | re.M)


@dataclass(frozen=True)
class Launch:
    """One background agent an agent launched: its id, description and agent type."""

    agent_id: str
    description: str
    agent_type: str


def main() -> int:
    """Run the `hook` command; exit 0 whether or not it blocks, 1 on a usage error."""
    if sys.argv[1:] != ["hook"]:
        print("usage: python -P -m sy_tools.stop_guard hook", file=sys.stderr)
        return 1
    try:
        event = json.load(sys.stdin)
    except json.JSONDecodeError:
        event = None
    if not isinstance(event, dict):
        _record({}, "return let through unchecked: the hook input is not a JSON object")
        return 0
    decision = decide(event)
    if decision:
        print(json.dumps(decision))
    return 0


def decide(event: dict[str, Any]) -> dict[str, Any] | None:
    """The block or deny decision for this SubagentStop or SubagentHandback event, or None to let it through."""
    handback = event.get("hook_event_name") == "PreToolUse"
    act = "hand-back" if handback else "stop"
    path = _handback_transcript(event) if handback else event.get("agent_transcript_path")
    if not path:
        return _record(event, f"{act} let through unchecked: the event names no agent transcript")
    try:
        rows = _rows(Path(str(path)))
    except (OSError, UnicodeDecodeError) as exc:
        return _record(event, f"{act} let through unchecked: agent transcript unreadable ({type(exc).__name__})")
    if not handback and not _headless(rows):
        return None
    pending = running_agents(rows, event.get("background_tasks"))
    if not pending:
        return None
    spent, bound = (denials(rows), MAX_DENIALS) if handback else (stop_blocks(rows), MAX_BLOCKS)
    if spent >= bound:
        return _record(event, f"{act} let through after {bound} refusals with a background agent still running")
    _record(event, f"{act} refused: background agent still running")
    reason = _reason(pending, None if handback else Path(str(path)).parent, may_stop_tasks=event_agent(event) is None)
    if handback:
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }
    return {"decision": "block", "reason": reason}


def running_agents(rows: list[dict[str, Any]], background_tasks: Any = None) -> list[Launch]:
    """The agents launched in the background since the last delivered hand-back whose end the transcript never shows.

    `background_tasks` is SubagentStop's own list; it covers the whole session, so it only narrows what the
    transcript shows this agent launched.
    """
    uses: dict[str, dict[str, Any]] = {}
    launches: dict[str, Launch] = {}
    for row in rows:
        for agent_id in _ended_by(row):
            launches.pop(agent_id, None)
        for use, result in _results(row, uses):
            data = _structured(row, result)
            if use.get("name") in AGENT_TOOLS and (agent_id := _launched_id(data, result)):
                given = use.get("input") or {}
                launches[agent_id] = Launch(
                    agent_id, str(given.get("description") or agent_id), str(given.get("subagent_type") or "")
                )
            elif use.get("name") == "TaskStop":
                launches.pop(str(data.get("task_id")), None)
            elif use.get("name") == HANDBACK and data.get("success") is True:
                launches.clear()
    if not isinstance(background_tasks, list):
        return list(launches.values())
    running = {t.get("id") for t in background_tasks if isinstance(t, dict) and t.get("status") == "running"}
    return [launch for launch in launches.values() if launch.agent_id in running]


def denials(rows: list[dict[str, Any]]) -> int:
    """How many hand-backs this hook has already denied the agent; each is an error `tool_result`."""
    uses: dict[str, dict[str, Any]] = {}
    return sum(
        use.get("name") == HANDBACK and result.get("is_error") is True and MARKER in _text(result.get("content"))
        for row in rows
        for use, result in _results(row, uses)
    )


def stop_blocks(rows: list[dict[str, Any]]) -> int:
    """How many stops this hook has already blocked; each is a user row of plain hook feedback."""
    texts = (_content(row) for row in rows if row.get("type") == "user")
    return sum(isinstance(text, str) and text.startswith(STOP_FEEDBACK) and MARKER in text for text in texts)


def _results(row: dict[str, Any], uses: dict[str, dict[str, Any]]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Each `tool_result` in `row` with the `tool_use` it answers; an assistant row's calls are added to `uses`."""
    content = _content(row)
    blocks = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
    if row.get("type") == "assistant":
        uses.update({str(b.get("id")): b for b in blocks if b.get("type") == "tool_use"})
        return []
    # An `api-request-blob` row repeats earlier results.
    if row.get("type") != "user":
        return []
    return [(uses.get(str(b.get("tool_use_id")), {}), b) for b in blocks if b.get("type") == "tool_result"]


def _structured(row: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    """The tool's own result object: `toolUseResult`, or the result text's JSON where a headless run left it out."""
    data = row.get("toolUseResult")
    if data is None:
        try:
            data = json.loads(_text(result.get("content")))
        except json.JSONDecodeError:
            return {}
    return data if isinstance(data, dict) else {}


def _launched_id(data: dict[str, Any], result: dict[str, Any]) -> str | None:
    if data:
        return str(data["agentId"]) if data.get("status") == "async_launched" and data.get("agentId") else None
    launched = LAUNCHED_TEXT.match(_text(result.get("content")))
    return launched.group(1) if launched else None


def _ended_by(row: dict[str, Any]) -> list[str]:
    """The ids of the tasks `row` shows ended: a completion notice, or an agent's own hand-back arriving.

    Read from the origin Claude Code stamps on the row, so text an agent quotes ends nothing.
    """
    attached = row.get("attachment")
    attachment = attached if isinstance(attached, dict) else {}
    if attachment.get("type") == "task_status":
        return [] if attachment.get("status") == "running" else [str(attachment.get("taskId"))]
    origin = row.get("origin") or attachment.get("origin")
    if not isinstance(origin, dict):
        return []
    if origin.get("kind") == "peer" and origin.get("handback"):
        return [str(origin.get("from"))]
    if origin.get("kind") == "task-notification":
        notices = NOTIFIED.findall(_text(attachment.get("prompt") or _content(row)))
        return [task_id for task_id, notice in notices if INTERIM not in notice]
    return []


def _headless(rows: list[dict[str, Any]]) -> bool:
    return any(str(row.get("entrypoint") or "").startswith("sdk") for row in rows)


def _content(row: dict[str, Any]) -> Any:
    message = row.get("message")
    return message.get("content") if isinstance(message, dict) else None


def _text(content: Any) -> str:
    if isinstance(content, list):
        return "\n".join(str(b.get("text") or "") for b in content if isinstance(b, dict))
    return content if isinstance(content, str) else ""


def _record(event: dict[str, Any], what: str) -> None:
    try:
        problems.record(what, str(event.get("agent_type") or "unknown agent"), str(event.get("session_id") or ""))
    except (OSError, config.ConfigError) as exc:
        print(f"{MARKER} {what}; not logged: {exc}", file=sys.stderr)


def _handback_transcript(event: dict[str, Any]) -> str | None:
    session, agent = event.get("transcript_path"), event.get("agent_id")
    if not session or not agent:
        return None
    return str(Path(str(session)).with_suffix("") / "subagents" / f"agent-{agent}.jsonl")


def _reason(pending: list[Launch], transcripts: Path | None, *, may_stop_tasks: bool) -> str:
    """Why the return is refused and how to wait: by ending the turn, or on the files in `transcripts` when headless."""
    lines = [
        f"{MARKER} an agent you launched is still running, and returning now loses its report. Running:",
        *(
            f"- {launch.agent_id}: {launch.description}" + (f" ({launch.agent_type})" if launch.agent_type else "")
            for launch in pending
        ),
    ]
    if transcripts is None:
        lines.append("End your turn without handing back: each report arrives as a message and wakes you.")
    else:
        metas = " ".join(str(transcripts / f"agent-{launch.agent_id}.meta.json") for launch in pending)
        wait = f'for m in {metas}; do until grep -q finished.:true "$m"; do sleep 5; done; done'
        lines.append(
            "Do not end your turn yet. Wait with this Bash command in the foreground (not run_in_background), timeout "
            f"{(WAIT_SECONDS + 20) * 1000}: timeout {WAIT_SECONDS} bash -c '{wait}'\n"
            "Exit code 124 means one is still running: run the same command again."
        )
    lines.append("Use the reports, then return. If one never comes, return and say which is missing.")
    if may_stop_tasks:
        lines.append("An agent whose report you no longer need can be stopped with TaskStop instead.")
    return "\n".join(lines)


def _rows(transcript: Path) -> list[dict[str, Any]]:
    rows = []
    for line in transcript.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue  # a line still being written
        if isinstance(row, dict):
            rows.append(row)
    return rows


if __name__ == "__main__":
    raise SystemExit(main())
