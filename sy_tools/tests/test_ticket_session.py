"""`ticket_session`: the UserPromptSubmit hook that names a session after its ticket, and the lookup tool."""
from __future__ import annotations

import io
import json
from pathlib import Path
import subprocess
import sys

import pytest

from sy_tools import config, server, ticket_session

SESSION = "0b8f2c1e-3d4a-4f5b-9c6d-7e8f9a0b1c2d"


@pytest.fixture
def scratch(tmp_path, monkeypatch) -> Path:
    root = tmp_path / "scratch"
    root.mkdir()
    real_get = config.get
    monkeypatch.setattr(config, "get", lambda key, **kw: str(root) if key == "scratch.dir" else real_get(key, **kw))
    return root


def _hook(monkeypatch, capsys, prompt: str, title: str | None = None, cwd: str = "/repo") -> tuple[int, str]:
    event = {"hook_event_name": "UserPromptSubmit", "prompt": prompt, "session_id": SESSION, "cwd": cwd}
    if title is not None:
        event["session_title"] = title
    monkeypatch.setattr(sys, "argv", ["ticket_session", "hook"])
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(event)))
    code = ticket_session.main()
    return code, capsys.readouterr().out


def test_a_ticket_prompt_names_the_session_and_the_tool_finds_it(scratch, monkeypatch, capsys):
    code, out = _hook(monkeypatch, capsys, "/sy:ship AM-12 now please")
    assert code == 0
    assert json.loads(out)["hookSpecificOutput"]["sessionTitle"] == "AM-12 sy:ship"
    found = server.ticket_session(ticket="AM-12")["session"]
    assert (found["name"], found["session_id"], found["workflow"]) == ("AM-12 sy:ship", SESSION, "ship")


def test_the_ticket_branch_slug_adds_a_two_word_summary(scratch, tmp_path, monkeypatch, capsys):
    repo = tmp_path / "repo"
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q", "-b", "main", str(repo)], check=True)
    subprocess.run([*git, "-C", str(repo), "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    subprocess.run([*git, "-C", str(repo), "branch", "AM-12/glossary_skill-wiring"], check=True)
    _, out = _hook(monkeypatch, capsys, "/sy:ship AM-12", cwd=str(repo))
    assert json.loads(out)["hookSpecificOutput"]["sessionTitle"] == "AM-12 sy:ship glossary skill"
    _, out = _hook(monkeypatch, capsys, "/sy:ship AM-12", title="AM-12 sy:spec glossary skill", cwd=str(repo))
    assert json.loads(out)["hookSpecificOutput"]["sessionTitle"] == "AM-12 sy:ship glossary skill"


def test_a_later_workflow_renames_a_title_this_hook_wrote(scratch, monkeypatch, capsys):
    _, out = _hook(monkeypatch, capsys, "/sy:ship AM-12", title="AM-12 sy:spec")
    assert json.loads(out)["hookSpecificOutput"]["sessionTitle"] == "AM-12 sy:ship"


def test_a_title_the_user_chose_is_kept_and_recorded_as_the_address(scratch, monkeypatch, capsys):
    code, out = _hook(monkeypatch, capsys, "/sy:ship AM-12", title="my glossary work")
    assert (code, out) == (0, ""), "a user's own title must never be overwritten"
    assert server.ticket_session(ticket="AM-12")["session"]["name"] == "my glossary work"


@pytest.mark.parametrize("prompt", ["/sy:pr", "please /sy:ship AM-12", "/ship AM-12", "/sy:ship AM-12x", "/sy:ship 42"])
def test_a_prompt_that_starts_no_ticket_run_writes_nothing(scratch, monkeypatch, capsys, prompt):
    assert _hook(monkeypatch, capsys, prompt) == (0, "")
    assert not list(scratch.rglob(ticket_session.FILENAME))


def test_an_unknown_ticket_has_no_session(scratch):
    assert server.ticket_session(ticket="AM-99") == {"session": None}


def test_a_workflow_that_records_nothing_still_titles_the_session_and_leaves_the_record(scratch, monkeypatch, capsys):
    _hook(monkeypatch, capsys, "/sy:ship AM-12")
    code, out = _hook(monkeypatch, capsys, "/sy:tracker AM-12", title="AM-12 sy:ship")
    assert code == 0
    assert json.loads(out)["hookSpecificOutput"]["sessionTitle"] == "AM-12 sy:tracker"
    assert server.ticket_session(ticket="AM-12")["session"]["workflow"] == "ship", "a tracker call hijacked the record"


def test_a_workflow_that_records_nothing_writes_no_record(scratch, monkeypatch, capsys):
    _hook(monkeypatch, capsys, "/sy:tracker AM-12")
    assert not list(scratch.rglob(ticket_session.FILENAME))


@pytest.mark.parametrize("broken", ["no-repo", "no-git"])
def test_no_summary_still_records_the_session(scratch, tmp_path, monkeypatch, capsys, broken):
    if broken == "no-git":
        monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    _, out = _hook(monkeypatch, capsys, "/sy:ship AM-12", cwd=str(tmp_path))
    assert json.loads(out)["hookSpecificOutput"]["sessionTitle"] == "AM-12 sy:ship"
    assert server.ticket_session(ticket="AM-12")["session"]["summary"] == ""
