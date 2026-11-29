"""`agent_tool_guard`: which subagent calls it denies."""

from __future__ import annotations

import pytest

from sy_tools.guards.agent_tool_guard import decision

SET_STATUS = "mcp__plugin_sy_sy__set-status"


def _event(tool: str, agent_type: str | None = None, agent_id: str | None = None) -> dict:
    event: dict = {"tool_name": tool, "tool_input": {}}
    if agent_type is not None:
        event["agent_type"] = agent_type
    if agent_id is not None:
        event["agent_id"] = agent_id
    return event


@pytest.mark.parametrize(
    "event",
    [
        _event(SET_STATUS),
        _event("Agent"),
        _event(SET_STATUS, "sy:ship-gate", "a1"),
        _event("mcp__sy__set-status", "ship-gate", "a1"),
        _event("Agent", "sy:gate", "a1"),
        _event(SET_STATUS, "patent:trace", "a1"),
        _event("Agent", "patent:trace", "a1"),
        _event("mcp__plugin_sy_sy__get-issue", "sy:trace", "a1"),
        _event("Bash", "sy:trace", "a1"),
    ],
    ids=[
        "main write",
        "main dispatch",
        "ship-gate set-status",
        "project-install prefix and bare name",
        "gate dispatch",
        "other plugin write",
        "other plugin dispatch",
        "leaf read",
        "leaf built-in",
    ],
)
def test_allowed(event: dict) -> None:
    assert decision(event) is None, f"{event} must be allowed"


@pytest.mark.parametrize(
    "event",
    [
        _event("mcp__plugin_sy_sy__post-comment", "sy:trace", "a1"),
        _event("mcp__sy__memory_add", "sy:ship-gate", "a1"),
        _event("mcp__plugin_sy_sy__assign", "sy:ship-gate", "a1"),
        _event("Agent", "sy:trace", "a1"),
        _event("Task", "repo-review", "a1"),
        _event(SET_STATUS, None, "a1"),
    ],
    ids=[
        "leaf write",
        "worker memory write",
        "worker ungranted verb",
        "leaf dispatch",
        "bare-name leaf Task",
        "unattributed subagent write",
    ],
)
def test_denied(event: dict) -> None:
    reason = decision(event)
    assert reason is not None and "parent session owns" in reason, f"{event} must be denied: {reason!r}"
