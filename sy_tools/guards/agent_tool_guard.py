#!/usr/bin/env python3
"""PreToolUse guard: keep tracker, memory and ship-state writes, and agent dispatch, with the agents that own them.

Shipyard's agents get the session's full tool pool. This hook keeps the few rules that matter: a Shipyard
subagent never writes the tracker, the memory store or ship state unless `WRITE_GRANTS` names that write for
it, and only `DISPATCHERS` may start further agents. The main session (no `agent_type`) and other plugins'
agents are never governed. A subagent call with an `agent_id` but no `agent_type` on a governed write is
denied, since it cannot be attributed.

Commands:
  (no args)   read Claude Code hook JSON from stdin; deny a governed call the calling agent does not own
"""

from __future__ import annotations

import json
from pathlib import Path
import sys

SY_PREFIXES = ("mcp__plugin_sy_sy__", "mcp__sy__")
WRITES = frozenset(
    {
        "create-issue",
        "update-issue",
        "set-status",
        "assign",
        "link-parent",
        "add-dependency",
        "add-label",
        "type-convert",
        "post-comment",
        "post-log",
        "pr_comment",
        "attach-artifact",
        "attachment-update",
        "memory_add",
        "memory_refute",
        "ship_state_update",
        "ship_gate_round",
        "ship_phase",
    }
)
WRITE_GRANTS = {
    "ship-start": frozenset({"set-status", "assign", "ship_state_update"}),
    "ship-build": frozenset({"ship_state_update"}),
    "ship-gate": frozenset({"set-status", "ship_state_update", "ship_gate_round"}),
}
DISPATCH_TOOLS = frozenset({"Agent", "Task"})
DISPATCHERS = frozenset({"debate", "gate", "ship-build", "ship-gate", "ship-start"})
AGENTS_DIR = Path(__file__).resolve().parents[2] / "agents"


def decision(event: dict) -> str | None:
    """The deny reason for one tool call, or None to allow it."""
    tool = str(event.get("tool_name") or "")
    write = next((tool[len(p) :] for p in SY_PREFIXES if tool.startswith(p)), None)
    write = write if write in WRITES else None
    if write is None and tool not in DISPATCH_TOOLS:
        return None
    raw = event.get("agent_type") or event.get("agentType")
    if not raw:
        if write and event.get("agent_id"):
            return (
                f"agent_tool_guard: `{write}` from a subagent with no agent_type; the parent session owns that write."
            )
        return None
    agent = shipyard_agent(str(raw))
    if agent is None:
        return None
    if write is None:
        if agent in DISPATCHERS:
            return None
        return f"agent_tool_guard: sy:{agent} dispatches no agents; the parent session owns that dispatch."
    if write in WRITE_GRANTS.get(agent, frozenset()):
        return None
    return f"agent_tool_guard: sy:{agent} may not call `{write}`; the parent session owns that write."


def shipyard_agent(raw: str) -> str | None:
    """The bare Shipyard agent name for `sy:<name>`, or bare `<name>` from a project install; None otherwise."""
    namespace, _, name = raw.strip().rpartition(":")
    if namespace not in ("", "sy"):
        return None
    roster = {p.stem for p in AGENTS_DIR.glob("*.md")}
    if not roster:
        raise RuntimeError(f"agent_tool_guard: no agents found under {AGENTS_DIR}")
    return name if name in roster else None


def main() -> None:
    event = json.load(sys.stdin)
    if not isinstance(event, dict):
        raise TypeError(f"the hook event is a JSON {type(event).__name__}, not an object")
    reason = decision(event)
    if reason is not None:
        print(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "deny",
                        "permissionDecisionReason": reason,
                    }
                }
            )
        )


if __name__ == "__main__":
    main()
