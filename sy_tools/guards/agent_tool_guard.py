#!/usr/bin/env python3
"""PreToolUse guard: keep tracker, memory and ship-state writes, and agent dispatch, with the agents that own them.

Shipyard's agents get the session's full tool pool. This hook keeps the few rules that matter: a Shipyard
subagent never calls a `sy` tool `sy_tools/server.py` marks `writes=True` unless `WRITE_GRANTS` names that
write for it, only `DISPATCHERS` may start further agents, and every dispatch of a Shipyard agent, from any
caller, passes no `model` or `effort` below the agent's resolved floor (`agent_floor`). The main
session and other plugins' agents are never governed as callers, except that no subagent or worker starts a
`MAIN_SESSION_SKILLS` workflow. A subagent call with an `agent_id` but no
`agent_type` on a governed write is denied, since it cannot be attributed. Any error in this hook denies
the call, so a broken guard is loud rather than open.

Threat model: a backstop that keeps honest agents inside their roles, not a security boundary. Accepted limits:
a dispatcher's `general-purpose` delegate has no Shipyard agent_type, so it is not traced to its dispatcher;
in a setup where plugin hooks do not run, nothing here applies; and a dispatch whose floor is declared as the
`frontier` tier may pass the `frontier_fallback` model, which config validation keeps at or above every other floor.

Commands:
  (no args)   read Claude Code hook JSON from stdin; deny a governed call the calling agent does not own, and
              fill an omitted `model` or `effort` on a Shipyard agent dispatch with its binding
"""

from __future__ import annotations

import ast
from functools import cache
import json
import os
from pathlib import Path
import re
import sys

from sy_tools import config
from sy_tools.guards.actor import event_agent, shipyard_agent, shipyard_skill

PARENT_ADDRESS = "SHIPYARD_PARENT_MESSAGE_ADDRESS"
"""The worker env name carrying its launching session's `uds:` address, the one recipient the worker may message."""
SY_PREFIXES = ("mcp__plugin_sy_sy__", "mcp__sy__")
SERVER = Path(__file__).resolve().parents[1] / "server.py"
WRITE_GRANTS = {
    "ship-start": frozenset({"set-status", "assign", "ship_state_update"}),
    "ship-build": frozenset({"ship_state_update", "pr_comment"}),
    "ship-gate": frozenset({"set-status", "ship_state_update", "ship_gate_round", "pr_comment"}),
}
DISPATCH_TOOLS = frozenset({"Agent", "Task"})
DOCS_READERS = frozenset({"debater", "gate", "gate-triage", "hunt", "seam", "slice", "spec-gate", "sweep", "trace"})
"""The specialists that read source and may miss what the repository's docs say about it."""
DOCS_NAMED = re.compile(r"\bmcp__\w*search|\bDocs first:")
DOCS_STEP = """

Docs first: if this repository's CLAUDE.md names a docs MCP server, load its tools now with one `ToolSearch` call: \
those that start a session, search, and judge a hit. Search it for each convention or behaviour your task rests on \
before you rely on source for it, and judge every hit. With no such server, or when nothing in the task turns on the \
docs, go on without it."""
WRITE_STEP_AGENTS = frozenset({"gate", "hunt", "repo-standards"})
"""The agents that write scratch files from Bash, where the review guard refuses a target it cannot resolve."""
WRITE_STEP = """

Files: in Bash, write your scratch path out in full, since the guard refuses a target given through a shell variable \
or relative to a `cd`. Put code that contains `>` in a file with the `Write` tool, then run that file."""
DISPATCHERS = frozenset({"debate", "gate", "ship-build", "ship-gate", "ship-start"})
LAUNCHED = frozenset({"ship-build", "ship-gate"})
"""The agents `/sy:ship` starts as a worker process, which may answer the session that launched them."""
# Harness controls every agent was deny-listed before the per-agent `disallowedTools` lines were removed, plus
# `PowerShell`, a shell the review guard's `Bash` checks never see.
HARNESS_TOOLS = frozenset(
    {
        "PowerShell",
        "SendMessage",
        "CronCreate",
        "CronDelete",
        "CronList",
        "RemoteTrigger",
        "PushNotification",
        "EnterWorktree",
        "ExitWorktree",
        "ListAgents",
        "Monitor",
    }
)
MAIN_SESSION_SKILLS = frozenset({"doit", "explain", "plan", "report", "ship", "spec"})
"""The workflows Claude may start itself, and only in the main session: each asks the user, whom no subagent reaches."""
MONITOR_INSTEAD = (
    "To wait for your own `run_in_background` command, end your turn without handing back: its notice wakes you. "
    "A subagent in a headless session runs it in the foreground instead: ending its turn there returns."
)


def decision(event: dict) -> str | None:
    """The deny reason for one tool call, or None to allow it."""
    tool = str(event.get("tool_name") or "")
    if tool in DISPATCH_TOOLS:
        return _dispatch_reason(event)
    if tool == "Skill":
        return _skill_reason(event)
    if tool in HARNESS_TOOLS:
        agent = event_agent(event)
        if agent is None or _replies_to_parent(agent, tool, event):
            return None
        reason = f"agent_tool_guard: sy:{agent} may not call `{tool}`; the parent session owns it."
        return f"{reason} {MONITOR_INSTEAD}" if tool == "Monitor" else reason
    write = next((tool[len(p) :] for p in SY_PREFIXES if tool.startswith(p)), None)
    if write is None or write not in writes():
        return None
    agent = event_agent(event)
    if agent is None:
        if not (event.get("agent_type") or event.get("agentType")) and event.get("agent_id"):
            return (
                f"agent_tool_guard: `{write}` from a subagent with no agent_type; the parent session owns that write."
            )
        return None
    if write in WRITE_GRANTS.get(agent, frozenset()):
        return None
    return f"agent_tool_guard: sy:{agent} may not call `{write}`; the parent session owns that write."


def _skill_reason(event: dict) -> str | None:
    raw = (event.get("tool_input") or {}).get("skill")
    name = shipyard_skill(raw, Path(str(event.get("cwd") or ".")))
    if name not in MAIN_SESSION_SKILLS or not (event.get("agent_id") or event_agent(event)):
        return None
    return f"agent_tool_guard: a subagent may not start `{raw}`: it asks the user, so only the main session runs it."


def _replies_to_parent(agent: str, tool: str, event: dict) -> bool:
    """A `LAUNCHED` worker's `SendMessage` to the launching session's address, and nothing else."""
    parent = os.environ.get(PARENT_ADDRESS, "")
    to = (event.get("tool_input") or {}).get("to")
    return agent in LAUNCHED and tool == "SendMessage" and bool(parent) and to == parent


@cache
def writes() -> frozenset[str]:
    """Every tool `sy_tools/server.py` registers with `writes=True`, read from its `@tool(...)` marks."""
    marks: dict[str, bool] = {}
    for node in ast.walk(ast.parse(SERVER.read_text(encoding="utf-8"))):
        for dec in getattr(node, "decorator_list", []):
            target = dec.func if isinstance(dec, ast.Call) else dec
            if isinstance(target, ast.Attribute) and target.attr == "tool":
                raise RuntimeError(f"{SERVER} registers a tool through `.tool` directly; use `@tool(name, writes=)`")
            if isinstance(dec, ast.Call) and isinstance(target, ast.Name) and target.id == "tool":
                name = ast.literal_eval(dec.args[0])
                marks[name] = next(ast.literal_eval(k.value) for k in dec.keywords if k.arg == "writes")
    if not marks:
        raise RuntimeError(f"no `@tool(name, writes=)` marks found in {SERVER}")
    return frozenset(name for name, is_write in marks.items() if is_write)


def main() -> None:
    try:
        event = json.load(sys.stdin)
        if not isinstance(event, dict):
            raise TypeError(f"the hook event is a JSON {type(event).__name__}, not an object")
        reason = decision(event)
        filled = None if reason is not None else _filled_input(event)
    # Deliberately broad: under the hook contract an uncaught error lets the call through.
    except Exception as exc:
        reason, filled = f"agent_tool_guard failed, so the call is denied: {type(exc).__name__}: {exc}", None
    if filled is not None:
        print(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "allow",
                        "updatedInput": filled,
                    }
                }
            )
        )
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


def _filled_input(event: dict) -> dict | None:
    """A Shipyard agent dispatch's input with an omitted `model` or `effort` set to its binding, or None.

    A brief to one of `DOCS_READERS` that does not name the docs search gets `DOCS_STEP` appended: a brief that names
    the calls is what makes a specialist search. A brief to one of `WRITE_STEP_AGENTS` gets `WRITE_STEP` once.

    The binding is what `agent_model` reports, so a dispatcher passes either only to raise it. A filled field
    below the shipped default is recorded in the fill ledger, since the transcript keeps the dispatch as written.
    """
    args = event.get("tool_input") or {}
    target = shipyard_agent(args.get("subagent_type"))
    if str(event.get("tool_name")) not in DISPATCH_TOOLS or target is None:
        return None
    prompt = args.get("prompt")
    if target in DOCS_READERS and isinstance(prompt, str) and not DOCS_NAMED.search(prompt):
        args = {**args, "prompt": prompt + DOCS_STEP}
    if target in WRITE_STEP_AGENTS and isinstance(prompt, str) and WRITE_STEP.strip() not in prompt:
        args = {**args, "prompt": args["prompt"] + WRITE_STEP}
    if args.get("model") is not None and args.get("effort") is not None:
        return args if args.get("prompt") != prompt else None
    binding = config.dispatch_binding(target)
    filled = {**args, **{k: args.get(k) or binding[k] for k in ("model", "effort") if args.get(k) or binding[k]}}
    low = {k: filled[k] for k in binding["below_shipped_default"] if not args.get(k)}
    if low:
        session = str(event.get("session_id") or "")
        config.record_dispatch_fill(session, f"sy:{target}", low.get("model"), low.get("effort"))
    return filled if filled != event["tool_input"] else None


def _dispatch_reason(event: dict) -> str | None:
    caller = event_agent(event)
    if caller is not None and caller not in DISPATCHERS:
        return f"agent_tool_guard: sy:{caller} dispatches no agents; the parent session owns that dispatch."
    args = event.get("tool_input") or {}
    target = shipyard_agent(args.get("subagent_type"))
    return None if target is None else _binding_reason(target, args.get("model"), args.get("effort"))


def _binding_reason(agent: str, model: object, effort: object) -> str | None:
    """Why a dispatch of `agent` passing `model`/`effort` below its resolved floor is denied, or None.

    Only the floor binds: a ship profile may pass a value below the repo's configured binding but at or above
    the floor. `gate` may also run down to `ship.gate.delta_effort`, and the plan reviewers at any effort in
    `spec.review_effort`. A value left out is allowed, and `_filled_input` sets it to the binding.
    """
    if model is None and effort is None:
        return None
    values = config.resolve()[0]
    floor = config.agent_floor(agent, values)
    tiers = values.get("models", {}).get("tiers", {})
    want_model, want_effort = floor["min_model"], floor["min_effort"]
    fallback_ok = floor["min_model_declared"] == "frontier" and model == tiers.get("frontier_fallback")
    model_ok = model is None or want_model is None or _at_least(model, want_model, config.MODEL_ORDER) or fallback_ok
    delta = values.get("ship", {}).get("gate", {}).get("delta_effort") if agent == "gate" else None
    effort_ok = (
        effort is None
        or want_effort is None
        or _at_least(effort, want_effort, config.EFFORT_ORDER)
        or (delta is not None and _at_least(effort, delta, config.EFFORT_ORDER))
        or (agent in config.REVIEW_EFFORT_AGENTS and effort in config.review_efforts(values))
    )
    if model_ok and effort_ok:
        return None
    return (
        f"agent_tool_guard: dispatch sy:{agent} with model={want_model!r} and effort={want_effort!r} (got "
        f"model={model!r}, effort={effort!r}): that is its resolved floor; a higher value is allowed, and "
        "omitting both dispatches at the binding `agent_model` reports."
    )


def _at_least(value: object, floor: object, order: tuple[str, ...]) -> bool:
    return value in order and floor in order and order.index(value) >= order.index(floor)


if __name__ == "__main__":
    main()
