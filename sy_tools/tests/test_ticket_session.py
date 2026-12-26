"""`ticket_session`: the UserPromptSubmit hook that names a session after its ticket, and the lookup tool."""

from __future__ import annotations

import io
import json
from pathlib import Path
import subprocess
import sys

import pytest

from sy_tools import config, run_state, server, ticket_session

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


@pytest.mark.parametrize("title", [None, "AM-12 sy:ship"])
def test_a_workflow_that_records_nothing_names_nothing_and_leaves_the_record(scratch, monkeypatch, capsys, title):
    _hook(monkeypatch, capsys, "/sy:ship AM-12")
    assert _hook(monkeypatch, capsys, "/sy:tracker AM-12", title=title) == (0, "")
    assert server.ticket_session(ticket="AM-12")["session"]["workflow"] == "ship", "a tracker call hijacked the record"


def test_a_workflow_that_records_nothing_writes_no_record(scratch, monkeypatch, capsys):
    _hook(monkeypatch, capsys, "/sy:tracker AM-12")
    assert not list(scratch.rglob(ticket_session.FILENAME))


def _transcript(tmp_path: Path, scratch: Path, ticket: str, **state) -> str:
    directory = scratch / ticket
    directory.mkdir(exist_ok=True)
    (directory / run_state.FILENAME).write_text(json.dumps({"ticket": ticket, **state}), encoding="utf-8")
    use = {
        "type": "tool_use",
        "id": "u1",
        "name": "mcp__plugin_sy_sy__run_state",
        "input": {"ticket": ticket, "fields": {"next": "x"}},
    }
    done = {
        "type": "tool_result",
        "tool_use_id": "u1",
        "content": json.dumps({"path": str(directory / run_state.FILENAME)}),
    }
    path = tmp_path / "t.jsonl"
    path.write_text(
        "".join(
            json.dumps({"type": kind, "message": {"content": [item]}}) + "\n"
            for kind, item in (("assistant", use), ("user", done))
        ),
        encoding="utf-8",
    )
    return str(path)


def _prompt(monkeypatch, capsys, transcript: str, title: str | None = None) -> tuple[int, str]:
    event = {"prompt": "go on", "session_id": SESSION, "cwd": "/repo", "transcript_path": transcript}
    if title is not None:
        event["session_title"] = title
    monkeypatch.setattr(sys, "argv", ["ticket_session", "hook"])
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(event)))
    code = ticket_session.main()
    return code, capsys.readouterr().out


def test_a_goal_first_run_is_named_once_its_ticket_exists(tmp_path, scratch, monkeypatch, capsys):
    transcript = _transcript(tmp_path, scratch, "AM-12", workflow="doit", resume_command="/sy:doit AM-12", next="x")
    code, out = _prompt(monkeypatch, capsys, transcript)
    assert code == 0
    assert json.loads(out)["hookSpecificOutput"]["sessionTitle"] == "AM-12 sy:doit"
    assert server.ticket_session(ticket="AM-12")["session"]["session_id"] == SESSION
    assert _prompt(monkeypatch, capsys, transcript, title="AM-12 sy:doit") == (0, ""), "a named session rescans"


def test_a_prompt_in_a_session_that_wrote_no_run_names_nothing(tmp_path, scratch, monkeypatch, capsys):
    empty = tmp_path / "empty.jsonl"
    empty.write_text("", encoding="utf-8")
    assert _prompt(monkeypatch, capsys, str(empty)) == (0, "")
    assert not list(scratch.rglob(ticket_session.FILENAME))


def test_a_user_titled_session_is_not_named_from_its_transcript(tmp_path, scratch, monkeypatch, capsys):
    transcript = _transcript(tmp_path, scratch, "AM-12", workflow="doit", resume_command="/sy:doit AM-12", next="x")
    assert _prompt(monkeypatch, capsys, transcript, title="my work") == (0, "")
    assert not list(scratch.rglob(ticket_session.FILENAME))


@pytest.mark.parametrize("broken", ["no-repo", "no-git"])
def test_no_summary_still_records_the_session(scratch, tmp_path, monkeypatch, capsys, broken):
    if broken == "no-git":
        monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    _, out = _hook(monkeypatch, capsys, "/sy:ship AM-12", cwd=str(tmp_path))
    assert json.loads(out)["hookSpecificOutput"]["sessionTitle"] == "AM-12 sy:ship"
    assert server.ticket_session(ticket="AM-12")["session"]["summary"] == ""


def test_a_later_prompt_in_an_older_session_does_not_take_the_record(tmp_path, scratch, monkeypatch, capsys):
    transcript = _transcript(tmp_path, scratch, "AM-12", workflow="spec", resume_command="/sy:spec AM-12", next="x")
    newer = "9f9f9f9f-0000-4000-8000-000000000000"
    ticket_session.write(
        {
            "ticket": "AM-12",
            "workflow": "ship",
            "summary": "",
            "name": "AM-12 sy:ship",
            "session_id": newer,
            "cwd": "/repo",
            "updated_at": "2026-12-08T00:00:00+00:00",
        }
    )
    assert _prompt(monkeypatch, capsys, transcript, title="AM-12 sy:spec") == (0, "")
    assert server.ticket_session(ticket="AM-12")["session"]["session_id"] == newer


def test_a_run_whose_state_file_is_gone_names_nothing_and_does_not_fail(tmp_path, scratch, monkeypatch, capsys):
    transcript = _transcript(tmp_path, scratch, "AM-12", workflow="doit", resume_command="/sy:doit AM-12", next="x")
    (scratch / "AM-12" / run_state.FILENAME).unlink()
    for title in (None, "AM-12 sy:doit"):
        assert _prompt(monkeypatch, capsys, transcript, title=title) == (0, "")


def _started(monkeypatch, capsys, transcript: Path, **event) -> tuple[int, str]:
    call = {"tool_name": "Skill", "tool_input": {"skill": "sy:ship", "args": "AM-12"}, "session_id": "session-b"}
    base = {"hook_event_name": "PostToolUse", "cwd": "/repo", "transcript_path": str(transcript)}
    monkeypatch.setattr(sys, "argv", ["ticket_session", "hook"])
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({**base, **call, **event})))
    return ticket_session.main(), capsys.readouterr().out


def test_a_workflow_claude_starts_takes_over_the_ticket_s_record(scratch, tmp_path, monkeypatch, capsys):
    _hook(monkeypatch, capsys, "/sy:spec AM-12")
    transcript = tmp_path / "b.jsonl"
    worker = {"agent_type": "sy:ship-gate"}
    for ignored in (
        worker,
        {"agent_id": "a1"},
        {"tool_input": {"skill": "sy:tighten", "args": "AM-12"}},
        {"tool_input": {}},
    ):
        assert _started(monkeypatch, capsys, transcript, **ignored) == (0, "")
        assert server.ticket_session(ticket="AM-12")["session"]["session_id"] == SESSION
    assert _started(monkeypatch, capsys, transcript) == (0, ""), "only a prompt event may set a title"
    found = server.ticket_session(ticket="AM-12")["session"]
    assert (found["session_id"], found["workflow"], found["name"]) == ("session-b", "ship", "AM-12 sy:ship")


def test_a_workflow_claude_starts_keeps_the_title_the_user_chose(scratch, tmp_path, monkeypatch, capsys):
    transcript = tmp_path / "b.jsonl"
    rows = [{"type": "custom-title", "customTitle": title} for title in ("old name", "my glossary work", 7)]
    transcript.write_text(
        "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows) + '{"type":"custom-title","custom'
    )
    _started(monkeypatch, capsys, transcript)
    assert server.ticket_session(ticket="AM-12")["session"]["name"] == "my glossary work"


def test_a_started_workflow_records_the_title_the_session_has_until_a_prompt_renames_it(
    scratch, tmp_path, monkeypatch, capsys
):
    transcript = tmp_path / "b.jsonl"
    transcript.write_text('{"type":"custom-title","customTitle":"AM-12 sy:doit"}\n')
    _started(monkeypatch, capsys, transcript)
    found = server.ticket_session(ticket="AM-12")["session"]
    assert (found["name"], found["workflow"]) == ("AM-12 sy:doit", "ship"), "a peer reaches the session by this name"

    monkeypatch.setattr(ticket_session, "_written_run", lambda event: ("doit", "AM-12"))
    prompt = {"hook_event_name": "UserPromptSubmit", "prompt": "go on", "session_title": "AM-12 sy:doit"}
    renamed = ticket_session.record({**prompt, "session_id": "session-b"})
    assert renamed is not None
    entry, title = renamed
    assert entry["name"] == title == "AM-12 sy:ship"


def test_a_skill_that_records_nothing_leaves_the_transcript_unread(scratch, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ticket_session, "_own_title", lambda event: pytest.fail("read the transcript"))
    for call in ({"skill": "sy:tighten", "args": "AM-12"}, {"skill": "other:thing"}):
        assert _started(monkeypatch, capsys, tmp_path / "b.jsonl", tool_input=call) == (0, "")
