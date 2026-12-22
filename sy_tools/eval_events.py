#!/usr/bin/env python3
"""Trigger/trace event log for building Shipyard eval harnesses against real runs.

Disabled by default — zero cost unless `debug.evals` is true. When enabled, appends one compact JSON
line per hook firing to ~/.claude/shipyard/eval-events/<session_id>.jsonl: which skill or subagent
triggered (Trigger), and the tool-call sequence around it (Trace). It fires on every PreToolUse call,
not only the mutating ones, so a Trigger/Trace eval sees Skill and Agent invocations too.

Commands:
  PYTHONPATH="${CLAUDE_PLUGIN_ROOT}" python -P -m sy_tools.eval_events hook
      Read Claude Code hook JSON from stdin; append an event line if enabled.
"""

from __future__ import annotations

# A hook runs this on whatever bare `python` is on `PATH`, so the import graph stays stdlib-only. It runs on
# every tool call and is off by default, so what only an enabled log needs is imported where it is used.
import os
import sys

from . import layer_scan

SCHEMA = "shipyard.eval_events.v1"
AGENT_TOOL_NAMES = {"Agent", "Task"}
# Keyed by session id: an eval must read exactly one run, and a coarser key interleaves concurrent ones.
EVENTS_ROOT = os.path.join(os.path.expanduser("~"), ".claude", "shipyard", "eval-events")


def enabled() -> bool:
    """Whether the event log is on, per `debug.evals`; an unresolvable config leaves it off."""
    if layer_scan.agreed("evals") == "false":
        return False
    from . import config  # startup time: the off path never needs the resolver

    try:
        return bool(config.get("debug.evals"))
    # A misconfigured repo must cost a trace, not the tool call; `OSError` too — the resolver runs `git`.
    except (config.ConfigError, OSError):
        return False


def normalize_agent_type(agent_type: str | None) -> str:
    if not agent_type:
        return "main"
    return str(agent_type).split(":")[-1]


def detail(tool_name: str, tool_input: dict) -> dict:
    if tool_name == "Skill":
        return {"skill": tool_input.get("skill")}
    if tool_name in AGENT_TOOL_NAMES:
        out: dict = {"subagent_type": tool_input.get("subagent_type")}
        description = tool_input.get("description")
        if description:
            out["description"] = description
        return out
    return {}


def build_event(payload: dict) -> dict | None:
    from datetime import UTC, datetime  # startup time

    session_id = str(payload.get("session_id") or "").strip()
    if not session_id:
        return None
    event: dict = {
        "schema": SCHEMA,
        "ts": datetime.now(UTC).isoformat(timespec="seconds"),
        "session_id": session_id,
        "hook_event": payload.get("hook_event_name"),
        "agent_type": normalize_agent_type(payload.get("agent_type") or payload.get("agentType")),
    }
    agent_id = payload.get("agent_id") or payload.get("agentId")
    if agent_id:
        event["agent_id"] = agent_id
    tool_name = payload.get("tool_name")
    if tool_name:
        event["tool"] = tool_name
        extra = detail(str(tool_name), payload.get("tool_input") or {})
        if extra:
            event["detail"] = extra
    return event


def events_path(session_id: str) -> str:
    safe = "".join(ch for ch in session_id if ch.isalnum() or ch in "-_") or "unknown"
    return os.path.join(EVENTS_ROOT, f"{safe}.jsonl")


def record(payload: dict) -> None:
    import json  # startup time

    event = build_event(payload)
    if event is None:
        return
    path = events_path(event["session_id"])
    os.makedirs(EVENTS_ROOT, exist_ok=True)
    line = json.dumps(event, separators=(",", ":"), sort_keys=True) + "\n"
    # O_APPEND keeps each small event write atomic on normal local filesystems.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(fd, line.encode("utf-8"))
    finally:
        os.close(fd)


def main() -> int:
    """Run the `hook` command: append one event line if the log is enabled; malformed stdin exits 0."""
    arg = sys.argv[1] if len(sys.argv) > 1 else None
    if arg != "hook":
        print("usage: python -m sy_tools.eval_events hook", file=sys.stderr)
        return 2
    if not enabled():
        return 0
    import json  # startup time

    try:
        payload = json.load(sys.stdin)
    # A non-zero exit on an unparseable payload would interrupt the session this log exists to observe.
    except json.JSONDecodeError:
        return 0
    if isinstance(payload, dict):
        record(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
