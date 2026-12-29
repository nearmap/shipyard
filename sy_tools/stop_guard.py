"""SubagentStop and PreToolUse(SubagentHandback) hook: an agent may not return before an agent it launched reports.

Commands:
  PYTHONPATH="${CLAUDE_PLUGIN_ROOT}" python -P -m sy_tools.stop_guard hook
      On PreToolUse for `SubagentHandback`, deny the hand-back; on SubagentStop, print a `{"decision": "block"}` JSON.
      Either names each agent that has not reported and says how to wait. Print nothing when the event may go through.
  PYTHONPATH="${CLAUDE_PLUGIN_ROOT}" python -P -m sy_tools.stop_guard wait TRANSCRIPT
      Exit 0 once every agent launched in TRANSCRIPT has returned; exit 1 when TRANSCRIPT cannot be read; exit 3 at
      once when one has not and `MAX_WAITS` waits have run since the latest launch. The caller sets the time limit.

An agent that returns before one it launched has returned without that agent's report, which later lands in whichever
session is left, often the main one. In a headless session (`claude -p`, an eval) ending the turn is the return, so a
stop there is held to the same test as a hand-back. In an interactive one it only waits: a running child's report, or
the agent's own background command, wakes it. The exception is a child that has itself ended a turn to wait. Claude
Code counts that child as finished and tells the agent to hand back, so when every unreported child has paused and no
command of the agent's own is open, the stop is blocked and the agent is given a command to wait on.

Since its latest launch, each agent is blocked at most `MAX_BLOCKS` times on a stop and denied at most `MAX_DENIALS`
times on a hand-back. Every refusal, and every return let through unchecked or past its bound, is recorded in the
`report_problem` log, except the stop of an internal agent that has no type and no transcript.
"""

from __future__ import annotations

# Runs as a hook on whatever bare `python` is on `PATH`: stdlib plus `sy_tools.problems` and what it imports.
from collections.abc import Callable
from dataclasses import dataclass
import json
from pathlib import Path
import re
import shlex
import sys
import time
from typing import Any

from . import config, problems

MARKER = "sy stop_guard:"
MAX_BLOCKS = 6
# Claude Code ends an agent, its report undelivered, after three re-prompts to hand back.
MAX_DENIALS = 2
# Claude Code moves a subagent's foreground command to the background at 180 seconds.
WAIT_SECONDS = 150
MAX_WAITS = 24
WAIT_COMMAND = "sy_tools.stop_guard wait"
BACKGROUND_WAIT_SECONDS = 3600
AGENT_TOOLS = ("Agent", "Task")
HANDBACK = "SubagentHandback"
STOP_FEEDBACK = "Stop hook feedback:"
NOTIFIED = re.compile(r"<task-notification>\s*<task-id>([^<\s]+)</task-id>(.*?)(?=<task-notification>|\Z)", re.S)
# The note on the notice Claude Code sends each time a child ends a turn to wait on work of its own.
INTERIM = "stopped with background work of its own still running"
# A `Monitor` that expires says so in an event, with no `<status>`.
EXPIRED = "<event>[Monitor expired after "
# Where a headless transcript leaves the structured result out; a moved command's own output comes first.
OPENED_TEXT = re.compile(
    r"^(?:Command running in background with ID: |Command .*moved to the background \(ID: |Monitor started \(task )"
    r"(\w+)",
    re.M,
)
LAUNCHED_TEXT = re.compile(r"Async agent launched successfully\..*?^agentId: (\w+)", re.S | re.M)


@dataclass(frozen=True)
class Launch:
    """One background agent an agent launched: its id, description and agent type."""

    agent_id: str
    description: str
    agent_type: str


def main() -> int:
    """Run `hook`, which exits 0 whether or not it blocks, or `wait`, which exits 0 or 3; exit 1 on a usage error."""
    if len(sys.argv) == 3 and sys.argv[1] == "wait":
        transcript = Path(sys.argv[2])
        if unreported(transcript) and waits(_rows(transcript)) >= MAX_WAITS:
            print(f"{MARKER} the limit of {MAX_WAITS} waits is reached and an agent has not reported")
            return 3
        while unreported(transcript):
            time.sleep(1)
        return 0
    if sys.argv[1:] != ["hook"]:
        print("usage: python -P -m sy_tools.stop_guard hook | wait TRANSCRIPT", file=sys.stderr)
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
    transcript = Path(str(path))
    try:
        rows = _rows(transcript)
    except (OSError, UnicodeDecodeError) as exc:
        if not handback and isinstance(exc, FileNotFoundError) and event.get("agent_type") == "":
            return None
        return _record(event, f"{act} let through unchecked: agent transcript unreadable ({type(exc).__name__})")
    headless = _headless(rows)
    folder = transcript.parent
    waiting = _unreported(rows, folder)
    paused = bool(waiting) and not _open_commands(rows) and all(_finished(_child(folder, a)) for a in waiting)
    returns = handback or headless
    pending = running_agents(rows) if returns else waiting
    if not pending or not (returns or paused):
        return None
    spent, bound = (denials(rows), MAX_DENIALS) if handback else (stop_blocks(rows), MAX_BLOCKS)
    if spent >= bound:
        return _record(event, f"{act} let through after {bound} refusals with a background agent still running")
    _record(event, f"{act} refused: background agent still running")
    reason = _reason(pending, _how_to_wait(transcript, headless, paused))
    if handback:
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }
    return {"decision": "block", "reason": reason}


def unreported(transcript: Path) -> list[Launch]:
    """The agents launched in `transcript` whose end neither it nor their own transcript shows."""
    return _unreported(_rows(transcript), transcript.parent)


def running_agents(rows: list[dict[str, Any]]) -> list[Launch]:
    """The agents launched in the background since the last delivered hand-back whose end `rows` never shows."""
    uses: dict[str, dict[str, Any]] = {}
    launches: dict[str, Launch] = {}
    for row in rows:
        for agent_id in _ended_by(row):
            launches.pop(agent_id, None)
        for use, result in results(row, uses):
            data = _structured(row, result)
            if agent_id := _launched_id(use, data, result):
                given = use.get("input") or {}
                launches[agent_id] = Launch(
                    agent_id, str(given.get("description") or agent_id), str(given.get("subagent_type") or "")
                )
            elif use.get("name") == "TaskStop":
                launches.pop(str(data.get("task_id")), None)
            elif use.get("name") == HANDBACK and data.get("success") is True:
                launches.clear()
    return list(launches.values())


def denials(rows: list[dict[str, Any]]) -> int:
    """How many hand-backs this hook has denied the agent since its latest launch; each is an error `tool_result`."""
    return _count_since_launch(
        rows,
        lambda use, result: (
            use.get("name") == HANDBACK and result.get("is_error") is True and MARKER in text_of(result.get("content"))
        ),
    )


def waits(rows: list[dict[str, Any]]) -> int:
    """How many `wait` commands the agent has run since its latest launch."""
    return _count_since_launch(
        rows,
        lambda use, _: use.get("name") == "Bash" and WAIT_COMMAND in str((use.get("input") or {}).get("command")),
    )


def stop_blocks(rows: list[dict[str, Any]]) -> int:
    """How many stops this hook has blocked since the latest launch; each is a user row of plain hook feedback."""
    uses: dict[str, dict[str, Any]] = {}
    count = 0
    for row in rows:
        text = _content(row)
        if any(_launched_id(use, _structured(row, result), result) for use, result in results(row, uses)):
            count = 0
        elif row.get("type") == "user" and isinstance(text, str) and text.startswith(STOP_FEEDBACK):
            count += MARKER in text
    return count


def _count_since_launch(rows: list[dict[str, Any]], counts: Callable[[dict[str, Any], dict[str, Any]], bool]) -> int:
    """How many tool calls since the latest launch satisfy `counts`, given the `tool_use` and its `tool_result`."""
    uses: dict[str, dict[str, Any]] = {}
    count = 0
    for row in rows:
        for use, result in results(row, uses):
            if _launched_id(use, _structured(row, result), result):
                count = 0
            else:
                count += counts(use, result)
    return count


def _unreported(rows: list[dict[str, Any]], folder: Path) -> list[Launch]:
    return [launch for launch in running_agents(rows) if not _returned(_child(folder, launch))]


def _child(folder: Path, launch: Launch) -> Path:
    return folder / f"agent-{launch.agent_id}.jsonl"


def _finished(transcript: Path) -> bool:
    """Whether the agent is between turns: it has returned, or it paused to wait on work of its own."""
    try:
        meta = json.loads(transcript.with_suffix(".meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(meta, dict) and meta.get("finished") is True


def _returned(transcript: Path) -> bool:
    try:
        if not _finished(transcript):
            return False
        rows = _rows(transcript)
    except (OSError, UnicodeDecodeError):
        return False
    return not _open_commands(rows) and not _unreported(rows, transcript.parent)


def _open_commands(rows: list[dict[str, Any]]) -> set[str]:
    """The agent's own background commands and `Monitor`s that have not ended."""
    uses: dict[str, dict[str, Any]] = {}
    live: set[str] = set()
    for row in rows:
        live.difference_update(_ended_by(row))
        for use, result in results(row, uses):
            name, data = use.get("name"), _structured(row, result)
            if name == "TaskStop":
                live.discard(str(data.get("task_id")))
            elif name == HANDBACK and data.get("success") is True:
                live.clear()
            elif opened := data.get("backgroundTaskId") or (name == "Monitor" and data.get("taskId")):
                live.add(str(opened))
            elif name in ("Bash", "Monitor") and not data:
                live.update(OPENED_TEXT.findall(text_of(result.get("content")))[-1:])
    return live


def results(row: dict[str, Any], uses: dict[str, dict[str, Any]]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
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
            data = json.loads(text_of(result.get("content")))
        except json.JSONDecodeError:
            return {}
    return data if isinstance(data, dict) else {}


def _launched_id(use: dict[str, Any], data: dict[str, Any], result: dict[str, Any]) -> str | None:
    """The id of the background agent this result launched, or None when it launched none."""
    if use.get("name") not in AGENT_TOOLS:
        return None
    if data:
        return str(data["agentId"]) if data.get("status") == "async_launched" and data.get("agentId") else None
    launched = LAUNCHED_TEXT.match(text_of(result.get("content")))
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
        notices = NOTIFIED.findall(text_of(attachment.get("prompt") or _content(row)))
        return [task_id for task_id, notice in notices if _is_end(notice)]
    return []


def _is_end(notice: str) -> bool:
    """Whether a task notice ends its task; the text after `<result>` or `<event>` is the task's own."""
    head = re.split(r"<(?:result|event)>", notice, maxsplit=1)[0]
    return ("<status>" in head and INTERIM not in head) or notice[len(head) :].startswith(EXPIRED)


def _headless(rows: list[dict[str, Any]]) -> bool:
    return any(str(row.get("entrypoint") or "").startswith("sdk") for row in rows)


def _content(row: dict[str, Any]) -> Any:
    message = row.get("message")
    return message.get("content") if isinstance(message, dict) else None


def text_of(content: Any) -> str:
    """The text of a message's or a result's content, its parts joined by line breaks; empty when it has none."""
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


def _reason(pending: list[Launch], how_to_wait: str) -> str:
    return "\n".join(
        [
            f"{MARKER} an agent you launched has not reported, and returning now loses its report. Not reported:",
            *(
                f"- {launch.agent_id}: {launch.description}" + (f" ({launch.agent_type})" if launch.agent_type else "")
                for launch in pending
            ),
            how_to_wait,
            "An agent whose report you no longer need can be stopped with TaskStop instead.",
        ]
    )


def _how_to_wait(transcript: Path, headless: bool, paused: bool) -> str:
    """The one instruction for this case; `paused` when no child runs and no command of the agent's own is open."""
    root = shlex.quote(str(Path(__file__).resolve().parent.parent))
    wait = f"python -P -m {WAIT_COMMAND} {shlex.quote(str(transcript))}"
    missing = "stop each agent that has not reported with TaskStop, then return and say its report is missing."
    if headless:
        return (
            "Do not end your turn yet. Wait with this Bash command in the foreground (not run_in_background), timeout "
            f"{(WAIT_SECONDS + 20) * 1000}: PYTHONPATH={root} timeout {WAIT_SECONDS} {wait}\n"
            "Exit code 124 means one has not reported: run the same command again. "
            f"Exit code 3 means the limit is reached: {missing}"
        )
    if paused:
        return (
            "Start this Bash command with run_in_background, then end your turn without handing back: "
            f"PYTHONPATH={root} timeout {BACKGROUND_WAIT_SECONDS} {wait}\n"
            "This replaces any demand to hand back now. Each report arrives as a message and wakes you. "
            "Stop the command with TaskStop if it still runs when you return. "
            f"If it exits with code 124 or 3, {missing}"
        )
    return "End your turn without handing back: each report arrives as a message and wakes you."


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
