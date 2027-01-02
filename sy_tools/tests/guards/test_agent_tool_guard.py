"""`agent_tool_guard`: which subagent calls it denies, and which dispatches it holds to the resolved model."""

from __future__ import annotations

import io
import json
from pathlib import Path
import re

import mcp
import pytest
import yaml

from sy_tools import config, server
from sy_tools.guards import agent_tool_guard
from sy_tools.guards.actor import AGENTS_DIR
from sy_tools.guards.agent_tool_guard import PARENT_ADDRESS, decision, writes

SET_STATUS = "mcp__plugin_sy_sy__set-status"
# Each agent's `disallowedTools` line at the last commit that carried them, `git show 61fd539:agents/<name>.md`.
OLD_DENIALS = json.loads((Path(__file__).parents[1] / "fixtures" / "agent_denials_61fd539.json").read_text())
WRITES = {
    "context_file",
    "share_context",
    "create-issue",
    "update-issue",
    "add-line",
    "set-status",
    "assign",
    "link-parent",
    "add-dependency",
    "remove-dependency",
    "add-link",
    "add-label",
    "post-comment",
    "post-log",
    "report-ledger",
    "pr_comment",
    "attach-artifact",
    "type-convert",
    "attachment-update",
    "ship_state_update",
    "ship_gate_round",
    "ship_phase",
    "run_state",
    "memory_add",
    "memory_refute",
    "memory_remove",
    "attachment-download",
    "usage_summarize",
    "worker_launch",
    "worker_result",
    "worker_setup",
    "retro_analyze",
    "retro_collate",
    "retro_facets",
    "retro_fold_tags",
    "retro_gather",
    "retro_own_skills",
    "retro_package",
    "retro_record",
    "retro_report",
}


def _event(tool: str, agent_type: str | None = None, agent_id: str | None = None, **tool_input: str) -> dict:
    event: dict = {"tool_name": tool, "tool_input": tool_input}
    if agent_type is not None:
        event["agent_type"] = agent_type
    if agent_id is not None:
        event["agent_id"] = agent_id
    return event


@pytest.fixture
def bindings(monkeypatch) -> None:
    tiers = {"frontier": "fable", "frontier_fallback": "opus", "standard": "opus", "cheap": "sonnet"}
    agents = {
        "gate": {"min_model": "frontier", "min_effort": "max"},
        "trace": {"min_model": "cheap", "min_effort": "medium"},
    }
    monkeypatch.setattr(config, "resolve", lambda: ({"models": {"tiers": tiers, "agents": agents}}, {}))


@pytest.mark.parametrize(
    "event",
    [
        _event(SET_STATUS),
        _event("Agent"),
        _event(SET_STATUS, "sy:ship-gate", "a1"),
        _event("mcp__sy__set-status", "ship-gate", "a1"),
        _event("mcp__plugin_sy_sy__pr_comment", "sy:ship-build", "a1"),
        _event("mcp__sy__pr_comment", "sy:ship-gate", "a1"),
        _event("Agent", "sy:gate", "a1"),
        _event(SET_STATUS, "other:trace", "a1"),
        _event("Agent", "other:trace", "a1"),
        _event("mcp__plugin_sy_sy__get-issue", "sy:trace", "a1"),
        _event("Bash", "sy:trace", "a1"),
        _event("TaskStop", "sy:slice", "a1"),
        _event("Agent", subagent_type="sy:gate", model="fable", effort="max"),
        _event("Agent", "sy:ship-gate", "a1", subagent_type="trace", model="fable", effort="max"),
        _event("Agent", subagent_type="sy:gate", model="opus", effort="max"),
        _event("Agent", subagent_type="general-purpose"),
        _event("Agent", subagent_type="sy:gate"),
        _event("Agent", subagent_type="sy:gate", model="fable"),
        _event("Agent", subagent_type="gate", effort="max"),
    ],
    ids=[
        "main write",
        "main dispatch",
        "ship-gate set-status",
        "project-install prefix and bare name",
        "ship-build pr_comment",
        "ship-gate pr_comment",
        "gate dispatch",
        "other plugin write",
        "other plugin dispatch",
        "leaf read",
        "leaf built-in",
        "stopping its own background loop",
        "dispatch at the binding",
        "dispatch above the binding",
        "frontier dispatch at the fallback",
        "non-Shipyard dispatch",
        "older prose passing neither",
        "older prose passing no effort",
        "passing no model",
    ],
)
def test_allowed(event: dict, bindings) -> None:
    assert decision(event) is None, f"{event} must be allowed"


@pytest.mark.parametrize(
    "event",
    [
        _event("mcp__plugin_sy_sy__post-comment", "sy:trace", "a1"),
        _event("mcp__sy__memory_add", "sy:ship-gate", "a1"),
        _event("mcp__plugin_sy_sy__assign", "sy:ship-gate", "a1"),
        _event("mcp__plugin_sy_sy__attachment-download", "sy:trace", "a1"),
        _event("Agent", "sy:trace", "a1"),
        _event("Task", "repo-review", "a1"),
        _event("Agent", "sy:session-read", "a1"),
        _event(SET_STATUS, None, "a1"),
    ],
    ids=[
        "leaf write",
        "worker memory write",
        "worker ungranted verb",
        "leaf local-file write",
        "leaf dispatch",
        "bare-name leaf Task",
        "retro reader dispatch",
        "unattributed subagent write",
    ],
)
def test_denied(event: dict) -> None:
    reason = decision(event)
    assert reason is not None and "parent session owns" in reason, f"{event} must be denied: {reason!r}"


@pytest.mark.parametrize(
    "tool_input",
    [
        {"subagent_type": "sy:gate", "model": "opus", "effort": "high"},
        {"subagent_type": "gate", "effort": "xhigh"},
        {"subagent_type": "sy:trace", "model": "haiku", "effort": "high"},
        {"subagent_type": "sy:trace", "model": "opus", "effort": "low"},
        {"subagent_type": "sy:gate", "model": "claude-fable", "effort": "max"},
    ],
    ids=["frontier fallback with effort below", "only effort, below", "model below", "effort below", "unknown model"],
)
def test_a_dispatch_below_its_floor_is_denied_naming_it(tool_input: dict, bindings) -> None:
    reason = decision(_event("Agent", **tool_input))
    want = {"gate": "model='fable' and effort='max'", "trace": "model='sonnet' and effort='medium'"}
    assert reason and want[tool_input["subagent_type"].removeprefix("sy:")] in reason, reason


@pytest.mark.anyio
async def test_every_registered_tool_is_marked_and_the_guard_reads_the_same_writes() -> None:
    async with mcp.Client(server.mcp) as client:
        listed = {t.name for t in (await client.list_tools()).tools}
    assert listed == set(server.TOOL_WRITES), listed ^ set(server.TOOL_WRITES)
    assert writes() == {n for n, w in server.TOOL_WRITES.items() if w}


def test_the_write_set_is_exactly_the_forty_writes() -> None:
    assert len(WRITES) == 40
    assert writes() == WRITES, writes() ^ WRITES
    assert {n for n, w in server.TOOL_WRITES.items() if w} == WRITES


@pytest.mark.parametrize("agent", sorted(OLD_DENIALS))
@pytest.mark.parametrize("namespace", ["sy:", ""])
def test_every_write_and_dispatch_an_agent_was_denied_is_still_denied(agent: str, namespace: str) -> None:
    old = OLD_DENIALS[agent]
    denied = [t for t in old["sy"] if t in writes()]
    calls = [f"{p}{t}" for t in denied for p in agent_tool_guard.SY_PREFIXES] + old["dispatch"]
    allowed = [c for c in calls if decision(_event(c, namespace + agent, "a1")) is None]
    assert not allowed, f"{namespace}{agent} was denied {allowed} by its old disallowedTools line"


@pytest.mark.parametrize("agent", ["gate", "gate-triage"])
@pytest.mark.parametrize("prefix", agent_tool_guard.SY_PREFIXES)
def test_an_agent_that_rules_saves_its_rulings_and_records_no_round(agent: str, prefix: str) -> None:
    assert decision(_event(f"{prefix}rulings_file", f"sy:{agent}", "a1")) is None
    assert "may not call `ship_gate_round`" in (decision(_event(f"{prefix}ship_gate_round", f"sy:{agent}", "a1")) or "")


@pytest.mark.parametrize("agent", sorted(p.stem for p in AGENTS_DIR.glob("*.md")))
@pytest.mark.parametrize("prefix", agent_tool_guard.SY_PREFIXES)
def test_only_the_main_session_posts_a_ledger_entry(agent: str, prefix: str) -> None:
    assert "may not call `report-ledger`" in (decision(_event(f"{prefix}report-ledger", f"sy:{agent}", "a1")) or "")
    assert decision(_event(f"{prefix}report-ledger")) is None


@pytest.mark.parametrize(
    "event",
    [
        {"tool_name": "Agent"},
        {"tool_name": "Agent", "tool_input": None, "agent_id": "a1"},
        {"tool_name": "Task", "tool_input": {"subagent_type": "Explore", "model": "haiku"}, "agentType": "sy:gate"},
        {"tool_name": "Agent", "tool_input": {"subagent_type": "fork"}, "agent_type": "general-purpose"},
        {"tool_name": "mcp__plugin_sy_sy__get-issue", "agent_type": "sy:trace", "agent_id": "a1"},
        {"tool_name": "mcp__sy__memory_add"},
        {"tool_name": "mcp__other__write", "agent_type": "sy:trace"},
        {},
    ],
)
def test_every_payload_shape_is_decided_without_error(event: dict, monkeypatch, capsys) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(event)))
    agent_tool_guard.main()
    out = capsys.readouterr().out
    assert "guard failed" not in out, out


def test_an_error_in_the_hook_denies_the_call(monkeypatch, capsys) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO("[]"))
    agent_tool_guard.main()
    out = json.loads(capsys.readouterr().out)["hookSpecificOutput"]
    assert out["permissionDecision"] == "deny" and "TypeError" in out["permissionDecisionReason"], out


def test_a_profile_below_the_binding_but_at_the_floor_is_allowed(bindings) -> None:
    assert decision(_event("Agent", subagent_type="sy:trace", model="sonnet", effort="medium")) is None


@pytest.mark.parametrize("agent", sorted(p.stem for p in AGENTS_DIR.glob("*.md")))
@pytest.mark.parametrize("tool", sorted(agent_tool_guard.HARNESS_TOOLS))
def test_harness_tools_are_denied_to_shipyard_agents_only(tool: str, agent: str) -> None:
    assert "parent session owns" in (decision(_event(tool, f"sy:{agent}", "a1")) or "")
    assert decision(_event(tool)) is None
    assert decision(_event(tool, "other:trace", "a1")) is None


PERSON_ONLY = {
    "afk": "Only the person knows that they are leaving, and `all` interrupts their other sessions.",
    "colab": "It opens a shared page that people come to and agree on.",
    "config": "It changes the repository's or the person's own settings.",
    "init-repo": "It interviews the person and writes the repository's first settings.",
    "mvp": "It builds outside spec, GATE and the merge standards, which a person must choose.",
    "spike": "It spends time on an experiment that ships nothing, which a person must choose.",
    "whiteboard": "It is a live design session, so a person must be there for it.",
}
"""Each skill that only a person starts, and why Claude may not."""


def test_only_the_skills_a_person_must_start_are_closed_to_claude() -> None:
    closed = set()
    for path in (AGENTS_DIR.parent / "skills").glob("*/SKILL.md"):
        frontmatter = path.read_text(encoding="utf-8").split("\n---\n", 1)[0].removeprefix("---\n")
        if yaml.safe_load(frontmatter).get("disable-model-invocation") is True:
            closed.add(path.parent.name)
    assert closed == set(PERSON_ONLY)


def _invocable() -> set[str]:
    skills = (AGENTS_DIR.parent / "skills").glob("*/SKILL.md")
    return {p.parent.name for p in skills if "disable-model-invocation" not in p.read_text(encoding="utf-8")}


@pytest.mark.parametrize("skill", ["doit", "explain", "plan", "report", "ship", "spec"])
def test_a_workflow_that_asks_the_user_starts_only_in_the_main_session(skill: str) -> None:
    assert skill in _invocable(), "the case is a skill Claude can start"
    assert decision(_event("Skill", skill=f"sy:{skill}")) is None
    assert decision(_event("Skill", "sy:ship-build", skill=f"sy:{skill}")) is not None, "a launched worker process"
    assert decision(_event("Skill", "general-purpose", "a1", skill=f"sy:{skill}")) is not None
    assert decision(_event("Skill", "general-purpose", "a1", skill=skill)) is not None, "the unprefixed name"


@pytest.mark.parametrize("own", [".claude/skills/ship/SKILL.md", ".claude/commands/ship.md"])
def test_a_repository_s_own_skill_of_the_same_name_is_not_shipyard_s(tmp_path: Path, own: str) -> None:
    below = tmp_path / "src"
    below.mkdir()
    bare = {**_event("Skill", "general-purpose", "a1", skill="ship"), "cwd": str(below)}
    assert decision(bare) is not None, "with no skill of its own, `ship` is Shipyard's"
    (tmp_path / own).parent.mkdir(parents=True)
    (tmp_path / own).write_text("x")
    assert decision(bare) is None
    assert decision({**bare, "tool_input": {"skill": "sy:ship"}}) is not None


def test_a_subagent_still_starts_the_helper_skills() -> None:
    for skill in ("sy:ci", "sy:pr", "sy:tighten", "sy:standards", "other:spec", "shipyard-standards"):
        assert decision(_event("Skill", "sy:ship-gate", "a1", skill=skill)) is None, skill


def test_only_a_refused_monitor_says_how_to_wait() -> None:
    assert agent_tool_guard.MONITOR_INSTEAD in (decision(_event("Monitor", "sy:hunt", "a1")) or "")
    assert agent_tool_guard.MONITOR_INSTEAD not in (decision(_event("CronCreate", "sy:hunt", "a1")) or "")


@pytest.mark.parametrize("worker", ["sy:ship-build", "sy:ship-gate"])
def test_a_launched_worker_may_send_a_message_only_to_its_launching_parent(monkeypatch, worker) -> None:
    parent = "uds:/tmp/cc-socks/1.sock"
    monkeypatch.setenv(PARENT_ADDRESS, parent)
    assert decision(_event("SendMessage", worker, "a1", to=parent)) is None
    assert decision(_event("SendMessage", worker, "a1", to="uds:/tmp/cc-socks/2.sock")) is not None
    assert decision(_event("SendMessage", worker, "a1")) is not None
    for other in ("sy:gate", "sy:slice", "sy:ship-start"):
        assert decision(_event("SendMessage", other, "a1", to=parent)) is not None, "every other agent stays denied"
    assert decision(_event("Monitor", worker, "a1", to=parent)) is not None
    monkeypatch.delenv(PARENT_ADDRESS)
    assert decision(_event("SendMessage", worker, "a1", to="")) is not None, "no recorded parent, no exception"


def test_the_hook_matcher_hits_every_governed_tool_and_no_other() -> None:
    hooks = json.loads((AGENTS_DIR.parent / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
    matcher = next(h["matcher"] for h in hooks if "agent_tool_guard" in h["hooks"][0]["command"])
    governed = agent_tool_guard.HARNESS_TOOLS | agent_tool_guard.DISPATCH_TOOLS | {"PowerShell", "Skill"}
    governed |= {f"{p}get-issue" for p in agent_tool_guard.SY_PREFIXES}
    missed = [t for t in governed if not re.search(matcher, t)]
    assert not missed, f"matcher misses {missed}"
    hit = [t for t in ("TaskCreate", "TaskUpdate", "TaskStop") if re.search(matcher, t)]
    assert not hit, f"matcher hits {hit}"


def test_an_omitted_model_or_effort_is_filled_with_the_binding_and_a_passed_one_kept(monkeypatch, capsys) -> None:
    binding = {"model": "fable", "effort": "max", "below_shipped_default": {}}
    monkeypatch.setattr(config, "dispatch_binding", lambda name: binding if name == "gate" else {})
    monkeypatch.setattr(config, "resolve", lambda: ({"models": {"tiers": {}}}, {}))
    floor = {"min_model": None, "min_model_declared": None, "min_effort": "max"}
    monkeypatch.setattr(config, "agent_floor", lambda name, v: floor)

    def run(event: dict) -> dict | None:
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(event)))
        agent_tool_guard.main()
        out = capsys.readouterr().out
        return json.loads(out)["hookSpecificOutput"] if out else None

    out = run(_event("Agent", "sy:ship-gate", "a1", subagent_type="sy:gate", prompt="p", effort="high"))
    assert out is not None and out["permissionDecision"] == "deny", "the effort given is still held to the floor"
    out = run(_event("Agent", "sy:ship-gate", "a1", subagent_type="sy:gate", prompt="p"))
    assert out is not None and out["permissionDecision"] == "allow", out
    prompt = "p" + agent_tool_guard.DOCS_STEP + agent_tool_guard.WRITE_STEP
    assert out["updatedInput"] == {"subagent_type": "sy:gate", "prompt": prompt, "model": "fable", "effort": "max"}
    assert run(_event("Agent", subagent_type="sy:gate", model="fable", effort="max")) is None
    assert run(_event("Agent", subagent_type="general-purpose")) is None


DOCS, WRITE = agent_tool_guard.DOCS_STEP, agent_tool_guard.WRITE_STEP


@pytest.mark.parametrize(
    ("agent", "prompt", "added"),
    [
        ("sy:hunt", "Read the merge code.", DOCS + WRITE),
        ("sy:hunt", "Call mcp__docs__search for tile masks first.", WRITE),
        ("sy:hunt", f"Read the merge code.{DOCS}{WRITE}", ""),
        ("sy:gate", f"Review it.{WRITE}", DOCS),
        ("repo-standards", "resolve", WRITE),
        ("sy:trace", "Trace it.", DOCS),
        ("sy:img-inspector", "Read the figure.", ""),
        ("general-purpose", "Read it.", ""),
    ],
)
def test_a_brief_gets_each_step_its_agent_needs_once(agent: str, prompt: str, added: str) -> None:
    args = {"subagent_type": agent, "prompt": prompt, "model": "opus", "effort": "high"}
    want = {**args, "prompt": prompt + added} if added else None
    assert agent_tool_guard._filled_input(_event("Agent", **args)) == want


def test_a_dispatch_without_a_text_prompt_is_not_denied_by_the_steps() -> None:
    args = {"subagent_type": "sy:gate", "model": "fable", "effort": "max"}
    for event in ({"tool_name": "Agent", "tool_input": a} for a in (args, {**args, "prompt": None})):
        assert agent_tool_guard._filled_input(event) is None


def test_a_fill_below_the_shipped_default_is_logged_and_a_passed_field_is_not(monkeypatch, tmp_path) -> None:
    ledger = tmp_path / "fills.jsonl"
    monkeypatch.setattr(config, "_fill_ledger", lambda: ledger)
    monkeypatch.setattr(config, "resolve", lambda: ({"models": {"tiers": {}}}, {}))
    lowered = {"model": "sonnet", "effort": "low", "below_shipped_default": {"model": "opus", "effort": "high"}}
    monkeypatch.setattr(config, "dispatch_binding", lambda name: lowered)
    floor = {"min_model": None, "min_model_declared": None, "min_effort": None}
    monkeypatch.setattr(config, "agent_floor", lambda name, v: floor)
    event = {**_event("Agent", subagent_type="sy:hunt", model="opus"), "session_id": "s1"}
    assert agent_tool_guard._filled_input(event) == {"subagent_type": "sy:hunt", "model": "opus", "effort": "low"}
    assert agent_tool_guard._filled_input(_event("Agent", subagent_type="sy:hunt", model="x", effort="y")) is None
    entries = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()]
    assert entries == [{"session_id": "s1", "agent": "sy:hunt", "model": None, "effort": "low", "count": 1}], entries


def test_the_configured_delta_effort_lets_a_gate_dispatch_run_below_its_effort_floor(monkeypatch) -> None:
    gate: dict[str, str | None] = {"delta_effort": "high"}
    values = {"models": {"tiers": {}}, "ship": {"gate": gate}}
    monkeypatch.setattr(config, "resolve", lambda: (values, {}))
    floor = {"min_model": None, "min_model_declared": None, "min_effort": "max"}
    monkeypatch.setattr(config, "agent_floor", lambda name, v: floor)
    assert decision(_event("Agent", subagent_type="sy:gate", effort="high")) is None
    assert decision(_event("Agent", subagent_type="sy:gate", effort="medium")) is not None
    assert decision(_event("Agent", subagent_type="sy:hunt", effort="high")) is not None, "gate only"
    gate["delta_effort"] = None
    assert decision(_event("Agent", subagent_type="sy:gate", effort="high")) is not None, "only when set"


def test_a_plan_reviewer_may_be_dispatched_at_any_effort_in_the_configured_range(monkeypatch) -> None:
    values = {"models": {"tiers": {}}, "spec": {"review_effort": {"min": "medium", "max": "high"}}}
    monkeypatch.setattr(config, "resolve", lambda: (values, {}))
    floor = {"min_model": "opus", "min_model_declared": "opus", "min_effort": "xhigh"}
    monkeypatch.setattr(config, "agent_floor", lambda name, v: floor)

    def allowed(agent: str, caller: str | None = None, **args: str) -> bool:
        return decision(_event("Agent", caller, caller and "a1", subagent_type=f"sy:{agent}", **args)) is None

    for agent in ("spec-gate", "debate", "debater"):
        got = {effort: allowed(agent, effort=effort) for effort in config.EFFORT_ORDER}
        assert got == {"low": False, "medium": True, "high": True, "xhigh": True, "max": True}, (agent, got)
        assert not allowed(agent, model="sonnet", effort="medium"), "the model floor does not move"
    assert allowed("debater", caller="sy:debate", effort="medium"), "a nested debater takes the choice too"
    assert not allowed("gate", effort="medium"), "every other agent keeps its floor"
