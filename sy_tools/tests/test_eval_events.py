"""`eval_events`' own assertions, plus the degradation that keeps a broken config off the hot path."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess

import pytest

from sy_tools import config, eval_events


def test_a_namespaced_agent_type_normalises_to_its_bare_name():
    assert eval_events.normalize_agent_type("sy:gate") == "gate"
    assert eval_events.normalize_agent_type(None) == "main"


def test_detail_reports_only_what_the_triggering_tool_carries():
    """Trigger evals need the skill or subagent named; every other tool contributes no detail."""
    assert eval_events.detail("Skill", {"skill": "ship"}) == {"skill": "ship"}
    assert eval_events.detail("Agent", {"subagent_type": "gate", "description": "review"}) == {
        "subagent_type": "gate",
        "description": "review",
    }
    assert eval_events.detail("Read", {"file_path": "a.py"}) == {}


def test_an_event_with_no_session_id_is_not_recordable():
    """The session id is the ledger's only key, so a payload without one has nowhere to go."""
    assert eval_events.build_event({"session_id": ""}) is None


def test_the_ledger_keys_on_session_id_alone_never_on_the_caller_s_cwd(tmp_path, monkeypatch):
    """A build or gate subagent runs in a worktree, so a cwd-keyed ledger would split one run in two."""
    monkeypatch.setattr(eval_events, "EVENTS_ROOT", tmp_path / "eval-events")
    # Deliberately different cwd per call.
    eval_events.record(
        {
            "session_id": "s1",
            "cwd": "/repo",
            "hook_event_name": "PreToolUse",
            "agent_type": "sy:gate",
            "tool_name": "Skill",
            "tool_input": {"skill": "ship"},
        }
    )
    eval_events.record(
        {
            "session_id": "s1",
            "cwd": "/repo-worktrees/branch",
            "hook_event_name": "Stop",
        }
    )
    lines = Path(eval_events.events_path("s1")).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2, lines
    first = json.loads(lines[0])
    assert first["tool"] == "Skill", first
    assert first["detail"] == {"skill": "ship"}, first
    assert first["agent_type"] == "gate", first
    second = json.loads(lines[1])
    assert second["hook_event"] == "Stop", second
    assert "tool" not in second, second


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    """A session in a subdirectory of a fresh checkout, over the shipped defaults and an empty home."""
    repo = tmp_path / "repo"
    (repo / "sub").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", str(Path(__file__).resolve().parents[2]))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(repo / "sub"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    config.reset_cache()
    yield tmp_path
    config.reset_cache()


def _layer(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_the_off_path_resolves_no_config(checkout, monkeypatch):
    """The hook fires on every tool call, so an off log must not pay for the resolver."""
    _layer(checkout / "repo/.shipyard/config.json", '{"debug": {"evals": false}}')
    monkeypatch.setattr(config, "resolve", lambda: pytest.fail("the off path resolved the config"))
    assert eval_events.enabled() is False


@pytest.mark.parametrize(
    "layer", ["home/.shipyard/config.json", "repo/.shipyard/config.json", "repo/.shipyard/config.local.json"]
)
@pytest.mark.parametrize("key", ["evals", "\\u0065vals"], ids=["plain", "escaped"])
def test_a_layer_that_turns_the_log_on_is_seen(checkout, layer, key):
    assert eval_events.enabled() is False
    _layer(checkout / layer, f'{{"debug": {{"{key}": true}}}}')
    assert eval_events.enabled() is True, f"{layer} turned the log on"


def test_a_higher_layer_turns_the_log_back_off(checkout):
    _layer(checkout / "home/.shipyard/config.json", '{"debug": {"evals": true}}')
    _layer(checkout / "repo/.shipyard/config.local.json", '{"debug": {"evals": false}}')
    assert eval_events.enabled() is False


def test_enabled_degrades_to_off_when_the_config_cannot_be_resolved(checkout, monkeypatch):
    """An unresolvable config must leave the log off, never crash a hook that fires on every tool call."""
    _layer(checkout / "home/.shipyard/config.json", '{"debug": {"evals": true}}')
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(checkout))  # exists, but is no checkout
    with pytest.raises(config.ConfigError):
        config.get("debug.evals")
    assert eval_events.enabled() is False, "an unresolvable config must leave the event log off"


def test_the_fast_path_reads_the_layers_of_the_root_the_resolver_picks(checkout, monkeypatch):
    """A worker-account session runs in a worktree while `SHIPYARD_CONFIG_ROOT` names the main checkout."""
    main = checkout / "main"
    subprocess.run(["git", "init", "-q", str(main)], check=True)
    _layer(main / ".shipyard/config.local.json", '{"debug": {"evals": true}}')
    assert eval_events.enabled() is False
    monkeypatch.setenv("SHIPYARD_CONFIG_ROOT", str(main))
    config.reset_cache()
    assert eval_events.enabled() is True
