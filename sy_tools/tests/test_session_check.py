"""`session_check.check` against hand-written transcripts, with bindings a repository layer sets and config resolves."""

from __future__ import annotations

import io
import json
from pathlib import Path
import subprocess

import pytest

from sy_tools import config, session_check, session_versions


def _transcript(tmp_path: Path, model: str | None, effort: str | None) -> Path:
    path = tmp_path / "s.jsonl"
    rows = [{"type": "user", "message": {"content": "hi"}}]
    if model:
        rows.append({"type": "assistant", "effort": effort, "message": {"model": model, "content": []}})
    rows.append({"type": "assistant", "message": {"model": "<synthetic>", "content": []}})
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return path


@pytest.fixture(autouse=True)
def _bindings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    sessions = {
        "spec": {"model": "frontier", "effort": "xhigh"},
        "doit": {"model": "opus", "effort": "high"},
        "plan": {"effort": "high"},
    }
    layer = tmp_path / "repo" / ".shipyard" / "config.json"
    layer.parent.mkdir(parents=True)
    layer.write_text(json.dumps({"models": {"tiers": {"frontier": "fable"}, "sessions": sessions}}))
    subprocess.run(["git", "init", "-q", str(tmp_path / "repo")], check=True)
    monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", str(Path(__file__).resolve().parents[2]))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path / "repo"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    config.reset_cache()
    yield
    config.reset_cache()


@pytest.mark.parametrize(
    ("prompt", "model", "effort", "expect"),
    [
        ("/sy:spec AM-1", "claude-fable-5-2", "xhigh", None),
        ("/sy:doit AM-1", "claude-opus-5-5", "high", None),
        ("/sy:spec AM-1", "claude-opus-5-5", "high", "configured for fable at xhigh effort, but this session runs"),
        ("/sy:spec AM-1", "claude-fable-5-2", "high", "runs claude-fable-5-2 at high effort"),
        ("/sy:spec AM-1", None, None, "has no reply yet"),
        ("/sy:plan AM-1", "claude-sonnet-5-5", "high", None),
        ("/sy:plan AM-1", "claude-opus-5-5", "medium", "configured for high effort, but this session runs"),
        ("/sy:ship AM-1", "claude-opus-5-5", "low", None),
        ("please run spec", "claude-opus-5-5", "low", None),
    ],
    ids=[
        "spec-match",
        "doit-match",
        "model-and-effort-off",
        "effort-off",
        "no-reply",
        "effort-only-match",
        "effort-only-off",
        "unbound-skill",
        "not-a-skill",
    ],
)
def test_check(tmp_path: Path, prompt: str, model: str | None, effort: str | None, expect: str | None) -> None:
    notice = session_check.check(prompt, _transcript(tmp_path, model, effort))
    if expect is None:
        assert notice is None, notice
    else:
        assert notice is not None and expect in notice, notice


def test_the_hook_prints_the_notice_as_a_system_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    transcript = str(_transcript(tmp_path, "claude-sonnet-5-5", "low"))
    event = {"session_id": "s-1", "prompt": "/sy:spec AM-1", "transcript_path": transcript}
    monkeypatch.setattr(session_versions, "running", lambda _: {"version": "1.0.0", "sha": None, "dirty": None})
    monkeypatch.setattr(session_check.sys, "argv", ["session_check", "hook"])
    monkeypatch.setattr(session_check.sys, "stdin", io.StringIO(json.dumps(event)))
    assert session_check.main() == 0
    assert "runs claude-sonnet-5-5 at low effort" in json.loads(capsys.readouterr().out)["systemMessage"]
    assert len(session_versions.recorded("s-1")[0]) == 1, "the same hook records the version the session runs"


def test_a_version_that_cannot_be_recorded_is_said_beside_the_notice(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(session_versions, "running", lambda root: (_ for _ in ()).throw(OSError("no git")))
    transcript = str(_transcript(tmp_path, "claude-sonnet-5-5", "low"))
    event = {"session_id": "s-1", "prompt": "/sy:spec AM-1", "transcript_path": transcript}
    monkeypatch.setattr(session_check.sys, "argv", ["session_check", "hook"])
    monkeypatch.setattr(session_check.sys, "stdin", io.StringIO(json.dumps(event)))
    assert session_check.main() == 0
    said = json.loads(capsys.readouterr().out)["systemMessage"]
    assert "cannot record this session's Shipyard version: OSError: no git" in said and "at low effort" in said, said


def test_a_skill_claude_starts_gets_the_binding_notice_and_records_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    transcript = str(_transcript(tmp_path, "claude-sonnet-5-5", "low"))
    event = {
        "session_id": "s-2",
        "hook_event_name": "PreToolUse",
        "tool_name": "Skill",
        "tool_input": {"skill": "sy:spec", "args": "AM-1"},
        "transcript_path": transcript,
    }

    def said(**extra: object) -> str:
        monkeypatch.setattr(session_check.sys, "argv", ["session_check", "hook"])
        monkeypatch.setattr(session_check.sys, "stdin", io.StringIO(json.dumps({**event, **extra})))
        assert session_check.main() == 0
        return capsys.readouterr().out

    assert "runs claude-sonnet-5-5 at low effort" in json.loads(said())["systemMessage"]
    assert said(agent_id="a1") == ""
    assert said(tool_input={"skill": "other:spec"}) == "", "another plugin's skill of the same name"
    own = tmp_path / ".claude" / "skills" / "spec" / "SKILL.md"
    own.parent.mkdir(parents=True)
    own.write_text("x")
    assert said(tool_input={"skill": "spec"}, cwd=str(tmp_path)) == "", "the repository's own skill"
    assert session_versions.recorded("s-2")[0] == []
