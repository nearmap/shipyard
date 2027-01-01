"""`run_state`: the tool's merge and round trip, and the SessionStart hook's resume block."""

from __future__ import annotations

from datetime import UTC, datetime
import io
import json
from pathlib import Path
import subprocess
import sys
from typing import Any

import pytest
import yaml

from sy_tools import config, run_state, server

SHIP_FIXTURE = Path(__file__).parent / "fixtures" / "ship_state" / "mid-gate-d98b090.yaml"


@pytest.fixture
def scratch(tmp_path, monkeypatch) -> Path:
    root = tmp_path / "scratch"
    root.mkdir()
    real_get = config.get
    monkeypatch.setattr(config, "get", lambda key, **kw: str(root) if key == "scratch.dir" else real_get(key, **kw))
    return root


def _checkout(tmp_path: Path, branch: str) -> Path:
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "-b", branch, str(repo)], check=True)
    return repo


def _hook(monkeypatch, capsys, cwd: Path, transcript: Path | None = None, **extra) -> tuple[int, str, str]:
    event = {"hook_event_name": "SessionStart", "cwd": str(cwd), **extra}
    if transcript:
        event["transcript_path"] = str(transcript)
    monkeypatch.setattr(sys, "argv", ["run_state", "hook"])
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(event)))
    code = run_state.main()
    out, err = capsys.readouterr()
    return code, out, err


def test_the_tool_merges_named_fields_and_reads_back_what_it_wrote(tmp_path, monkeypatch):
    monkeypatch.setattr(server.config, "scratch_dir", lambda ticket: tmp_path)
    first = {
        "workflow": "mvp",
        "resume_command": "/sy:mvp PROJ-1",
        "next": "deploy",
        "goal": "ship it",
        "done": [{"item": "login page", "evidence": "abc123 smoke pass"}],
        "open_threads": ["flaky test"],
    }
    server.run_state("PROJ-1", first)
    ack = server.run_state("PROJ-1", {"next": "harvest"})
    assert ack == {"path": str(tmp_path / run_state.FILENAME), "updated_at": ack["updated_at"]}, (
        "a write echoes no state"
    )
    written = server.run_state("PROJ-1")["state"]

    assert {k: written[k] for k in first} == {**first, "next": "harvest"}, f"a merge dropped a field: {written}"
    assert (written["ticket"], written["repo"]) == ("PROJ-1", config.repo_name()), written
    assert written["updated_at"] == ack["updated_at"], (written, ack)
    assert json.loads((tmp_path / run_state.FILENAME).read_text(encoding="utf-8")) == written
    ruling = {"decision": "named collation", "why": "owner"}
    server.run_state("PROJ-1", {"decisions": [ruling]})
    server.run_state("PROJ-1", {"decisions": [{"decision": "trailer on", "why": "owner"}, ruling]})
    kept = server.run_state("PROJ-1")["state"]
    assert kept["decisions"] == [ruling, {"decision": "trailer on", "why": "owner"}], f"decisions must append: {kept}"
    server.run_state("PROJ-1", {"next": "x"})
    assert server.run_state("PROJ-1")["state"]["decisions"] == kept["decisions"], "a write dropped one"
    with pytest.raises(server.ToolError, match="decisions"):
        server.run_state("PROJ-1", {"decisions": ["bare string"]})
    with pytest.raises(server.ToolError, match="unknown run-state fields"):
        server.run_state("PROJ-1", {"phase": "x"})
    (tmp_path / run_state.FILENAME).unlink()
    with pytest.raises(server.ToolError, match="needs"):
        server.run_state("PROJ-2", {"goal": "no workflow"})
    (tmp_path / run_state.FILENAME).write_text(json.dumps({"open_threads": 1}), encoding="utf-8")
    with pytest.raises(server.ToolError, match="open_threads"):
        server.run_state("PROJ-1")


def test_a_decision_with_a_key_of_its_own_is_refused_on_write_and_on_read(tmp_path, scratch, monkeypatch, capsys):
    refusal = r"'decisions' must be a list of \{decision, why\} strings"
    signed = {"decision": "named collation", "why": "owner", "by": "a person"}
    _save("PROJ-1")
    path = scratch / "PROJ-1" / run_state.FILENAME
    saved = path.read_text(encoding="utf-8")
    with pytest.raises(server.ToolError, match=refusal):
        server.run_state("PROJ-1", {"decisions": [signed]})
    assert path.read_text(encoding="utf-8") == saved, "a refused write changes nothing"

    path.write_text(json.dumps({**json.loads(saved), "decisions": [signed]}), encoding="utf-8")
    held = path.read_text(encoding="utf-8")
    for fields in (None, {"next": "x"}):
        with pytest.raises(server.ToolError, match=refusal) as refused:
            server.run_state("PROJ-1", fields)
        assert str(path) in str(refused.value), "the message must name the file to repair"
    assert path.read_text(encoding="utf-8") == held
    code, out, err = _hook(monkeypatch, capsys, _checkout(tmp_path, "PROJ-1/x"))
    assert (code, out) == (1, "") and "'decisions'" in err, "one such key costs the session its whole resume block"


def test_an_unknown_top_level_key_loads_and_the_next_write_drops_it(scratch):
    _save("PROJ-1", goal="ship it")
    path = scratch / "PROJ-1" / run_state.FILENAME
    state = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**state, "settled_by": ["a person"]}), encoding="utf-8")
    assert server.run_state("PROJ-1")["state"] == {**state, "settled_by": ["a person"]}

    server.run_state("PROJ-1", {"next": "deploy"})

    written = json.loads(path.read_text(encoding="utf-8"))
    assert written == {**state, "next": "deploy", "updated_at": written["updated_at"]}


def test_the_hook_prints_the_branch_tickets_mvp_run_state(tmp_path, scratch, monkeypatch, capsys):
    cwd = _checkout(tmp_path, "PROJ-1/build")
    (scratch / "PROJ-1").mkdir()
    state = {
        "workflow": "mvp",
        "ticket": "PROJ-1",
        "repo": "repo",
        "resume_command": "/sy:mvp PROJ-1",
        "updated_at": "2026-11-29T00:00:00+00:00",
        "next": "deploy to staging",
        "open_threads": [f"thread {i}" for i in range(8)],
        "tracker_record": "comment 1001",
        "decisions": [{"decision": "d1", "why": "w"}, {"decision": "d2", "why": "w"}],
    }
    seeded = scratch / "PROJ-1" / run_state.FILENAME
    seeded.write_text(json.dumps(state), encoding="utf-8")

    code, out, err = _hook(monkeypatch, capsys, cwd)

    assert (code, err) == (0, ""), err
    assert seeded.read_text(encoding="utf-8") == json.dumps(state), "the hook must never write the run-state"
    assert "`/sy:mvp PROJ-1`" in out and "next: deploy to staging" in out and "comment 1001" in out, out
    assert "+2 more" in out and len(out.splitlines()) <= 15, out
    assert "decisions: 2" in out, out


def test_the_hook_derives_a_ship_block_without_writing_the_state(tmp_path, scratch, monkeypatch, capsys):
    cwd = _checkout(tmp_path, "TASK-123/example-fix")
    (scratch / "TASK-123").mkdir()
    shipped = scratch / "TASK-123" / run_state.SHIP_FILENAME
    seeded_ship = SHIP_FIXTURE.read_text(encoding="utf-8").replace("/tmp/worktrees/TASK-123-example-fix", str(cwd))
    shipped.write_text(seeded_ship, encoding="utf-8")

    monkeypatch.setattr(run_state, "_now", lambda: datetime(2026, 11, 1, 2, 0, 5, tzinfo=UTC))

    code, out, _ = _hook(monkeypatch, capsys, cwd)

    assert code == 0
    assert "elapsed: 7205 seconds since 2026-11-01" in out, out
    assert "`/sy:ship TASK-123`" in out and "phase_active: GATE" in out and "pull/42" in out, out
    assert "gate rounds so far: 2" in out and "next: Round 2 dispositioned" in out, out
    assert _hook(monkeypatch, capsys, cwd, agent_type="sy:ship-build") == (0, "", ""), (
        "a launched worker resumes nothing"
    )
    parsed = yaml.safe_load(seeded_ship)
    read = run_state.load(shipped)
    assert {k: str(v) for k, v in read.items()} == {k: str(parsed[k]) for k in run_state.SHIP_KEYS}, read
    seeded = "task: T-1  # seeded by hand\npr: 'PR #4'  # draft\nphase_checkpoint: 'a #b\n  c'\nphase_active: null\n"
    assert run_state.ship_scalars(seeded, shipped) == {
        "task": "T-1",
        "pr": "PR #4",
        "phase_checkpoint": "a #b c",
        "phase_active": None,
    }, "a hand-seeded file's comments and quoted scalars must read as YAML reads them"
    clockless = run_state.block(shipped, {"task": "TASK-123", "phase_checkpoint": "push"})
    assert "elapsed: unknown; ship_session_started_at" in clockless and "next: push" in clockless, clockless
    assert shipped.read_text(encoding="utf-8") == seeded_ship, "the hook must never write ship state"
    shipped.write_text(SHIP_FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
    assert _hook(monkeypatch, capsys, cwd) == (0, "", ""), "a ship whose worktree is gone has finished"


def test_the_hook_prints_only_the_run_this_sessions_transcript_wrote(tmp_path, scratch, monkeypatch, capsys):
    for ticket, repo in (("PROJ-2", "other-repo"), ("PROJ-3", "repo")):
        (scratch / ticket).mkdir()
        path = scratch / ticket / run_state.FILENAME
        path.write_text(json.dumps({"workflow": "spike", "repo": repo, "next": f"{ticket} next"}), encoding="utf-8")
    main = _checkout(tmp_path, "main")

    def session(
        name: str, *calls: tuple[str, dict, object], sidechain: bool = False, is_error: bool = False, raw: bool = False
    ) -> Path:
        lines = []
        for i, (tool, arguments, result) in enumerate(calls):
            use = {"type": "tool_use", "id": f"{name}{i}", "name": f"mcp__plugin_sy_sy__{tool}", "input": arguments}
            content = result if raw or isinstance(result, str) else json.dumps(result)
            done = {
                "type": "tool_result",
                "tool_use_id": f"{name}{i}",
                "content": content,
                **({"is_error": True} if is_error else {}),
            }
            lines += [
                {"type": "assistant", "isSidechain": sidechain, "message": {"content": [use]}},
                {"type": "user", "isSidechain": sidechain, "message": {"content": [done]}},
            ]
        path = tmp_path / f"{name}.jsonl"
        path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
        return path

    def wrote(ticket: str, name: str = run_state.FILENAME) -> tuple[str, dict, object]:
        return "run_state", {"ticket": ticket, "fields": {"next": "x"}}, {"path": str(scratch / ticket / name)}

    _, out, _ = _hook(monkeypatch, capsys, main, session("a", wrote("PROJ-2"), wrote("PROJ-3")))
    assert "PROJ-3 next" in out and "PROJ-2" not in out, f"the newest write is this session's run: {out}"
    _, out, _ = _hook(monkeypatch, capsys, main, session("b", wrote("PROJ-2")))
    assert "PROJ-2 next" in out and "PROJ-3" not in out, f"another session's run must not leak in: {out}"
    gate = [
        ("ship_gate_round", {"task": "PROJ-2", **arguments}, {"path": str(scratch / "PROJ-2" / run_state.FILENAME)})
        for arguments in ({}, {"human_thread_fix": False})
    ]
    _, out, _ = _hook(monkeypatch, capsys, main, session("k", wrote("PROJ-3"), gate[0]))
    assert "PROJ-3 next" in out and "PROJ-2" not in out, f"a read-only gate call is not a write: {out}"
    _, out, _ = _hook(monkeypatch, capsys, main, session("l", wrote("PROJ-3"), *gate))
    assert "PROJ-2 next" in out and "PROJ-3" not in out, f"finishing a round is a write: {out}"
    read = ("run_state", {"ticket": "PROJ-2"}, {"path": str(scratch / "PROJ-2" / run_state.FILENAME)})
    unread = [
        session("c", read),
        session("d", wrote("PROJ-2"), sidechain=True),
        session("e"),
        session("f", wrote("PROJ-2"), is_error=True),
        tmp_path / "absent.jsonl",
    ]
    for transcript in unread:
        assert _hook(monkeypatch, capsys, main, transcript) == (0, "", ""), f"{transcript.name} names no run on main"
    drift = "sy: transcript tool_result format may have changed; its state-tool results are ignored\n"
    for content in ("not json", [{"type": "text", "text": json.dumps(wrote("PROJ-2")[2])}]):
        transcript = session("g", (*wrote("PROJ-2")[:2], content), (*wrote("PROJ-2")[:2], content), raw=True)
        assert _hook(monkeypatch, capsys, main, transcript) == (0, "", drift), f"{content!r} must warn once"
    assert _hook(monkeypatch, capsys, main) == (0, "", ""), "main drives no one run"
    other = _checkout(tmp_path / "a", "PROJ-2/x")
    assert _hook(monkeypatch, capsys, other) == (0, "", ""), "another repo's run is not this one"
    proj3 = _checkout(tmp_path / "d", "PROJ-3/x")
    assert "PROJ-3 next" in _hook(monkeypatch, capsys, proj3)[1], "with no state-tool result the branch rule stands"
    assert _hook(monkeypatch, capsys, proj3, session("h", wrote("PROJ-9"))) == (0, "", ""), "a gone file is silent"
    (scratch / "PROJ-4").mkdir()
    ship = scratch / "PROJ-4" / run_state.SHIP_FILENAME
    ship.write_text(SHIP_FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
    shipped = session("i", ("ship_phase", {"task": "PROJ-4"}, {"path": str(ship)}))
    assert _hook(monkeypatch, capsys, proj3, shipped) == (0, "", ""), "a ship whose worktree is gone has finished"

    (scratch / "PROJ-3" / run_state.FILENAME).write_text("[]\n", encoding="utf-8")
    code, out, err = _hook(monkeypatch, capsys, main, session("j", wrote("PROJ-3")))
    assert (code, out, len(err.splitlines())) == (1, "", 1) and "not a mapping" in err, f"malformed must be loud: {err}"
    code, out, err = _hook(monkeypatch, capsys, _checkout(tmp_path / "b", "PROJ-3/x"))
    assert (code, out) == (1, "") and "not a mapping" in err, "a malformed state must fail loudly, not read as none"

    bad = {"workflow": "spike", "repo": "repo", "next": "x", "open_threads": 1}
    (scratch / "PROJ-3" / run_state.FILENAME).write_text(json.dumps(bad), encoding="utf-8")
    code, out, err = _hook(monkeypatch, capsys, _checkout(tmp_path / "c", "PROJ-3/x"))
    assert (code, out, len(err.splitlines())) == (1, "", 1) and "open_threads" in err, f"a bad field must fail: {err}"


def test_a_gate_call_with_only_late_findings_is_a_write_for_the_hook(tmp_path, scratch, monkeypatch, capsys):
    """Holds today's behaviour: such a call makes its run the session's own; `findings` left empty is one too."""
    (scratch / "PROJ-2").mkdir()
    path = scratch / "PROJ-2" / run_state.FILENAME
    path.write_text(json.dumps({"workflow": "spike", "repo": "repo", "next": "PROJ-2 next"}), encoding="utf-8")
    main = _checkout(tmp_path, "main")

    def after(arguments: dict) -> str:
        use = {"type": "tool_use", "id": "t1", "name": "mcp__plugin_sy_sy__ship_gate_round", "input": arguments}
        done = {"type": "tool_result", "tool_use_id": "t1", "content": json.dumps({"path": str(path)})}
        calls = [("assistant", use), ("user", done)]
        transcript = tmp_path / "late.jsonl"
        lines = [json.dumps({"type": kind, "message": {"content": [item]}}) + "\n" for kind, item in calls]
        transcript.write_text("".join(lines), encoding="utf-8")
        return _hook(monkeypatch, capsys, main, transcript)[1]

    assert "PROJ-2 next" in after({"task": "PROJ-2", "findings": [{"root_cause_key": "late"}]})
    assert "PROJ-2 next" in after({"task": "PROJ-2", "findings": []})
    assert "PROJ-2 next" in after({"task": "PROJ-2", "rulings": ["/r/rulings.md"]})
    assert after({"task": "PROJ-2"}) == "", "a call that only reads names no run"


def test_a_bad_config_costs_the_block_its_thread_limit_not_the_block(tmp_path, monkeypatch):
    def unresolvable(key: str) -> object:
        raise run_state.config.ConfigError("bad layer")

    monkeypatch.setattr(run_state.config, "get", unresolvable)
    block = run_state.block(tmp_path / run_state.FILENAME, {"ticket": "PROJ-1", "open_threads": ["a", "b"]})
    assert "- b" in block and "open-thread limit: unknown; bad layer" in block, block


QUESTIONS = [
    {"question": "Which scope?", "options": ["Narrow", "Wide, café"], "context": "round 2, findings.md"},
    {
        "question": "Which owner?",
        "options": [{"label": "Us", "description": "We run it."}, {"label": "Them", "description": "They run it."}],
        "context": "after scope",
    },
]


def _ask(monkeypatch, capsys, cwd: Path, prompt: str) -> tuple[int, str, str]:
    """The hook's result for a typed prompt in a session with no history, its `additionalContext` unwrapped."""
    fresh = cwd / "fresh.jsonl"
    code, out, err = _hook(monkeypatch, capsys, cwd, fresh, hook_event_name="UserPromptSubmit", prompt=prompt)
    if not out:
        return code, out, err
    said = json.loads(out)["hookSpecificOutput"]
    assert said["hookEventName"] == "UserPromptSubmit", said
    return code, said["additionalContext"], err


def _save(key: str, workflow: str = "plan", **fields) -> dict:
    base = {"workflow": workflow, "resume_command": f"/sy:{workflow} {key}", "next": "ask the scope question"}
    return server.run_state(key, {**base, **fields})


@pytest.fixture
def checkout(tmp_path, scratch, monkeypatch) -> Path:
    repo = _checkout(tmp_path, "main")
    monkeypatch.setattr(config, "repo_root", lambda: repo)
    return repo


@pytest.mark.parametrize("key", ["cheap-waits", "#123"])
def test_a_question_saved_in_the_run_state_comes_back_on_the_resume_command(
    scratch, checkout, monkeypatch, capsys, key
):
    _save(key, pending_question=QUESTIONS)

    code, out, err = _ask(monkeypatch, capsys, checkout, f"/sy:plan {key}")

    assert (code, err) == (0, ""), err
    assert run_state.ASK_AGAIN in out and "next: ask the scope question" in out, out
    assert json.dumps(QUESTIONS, ensure_ascii=False) in out.splitlines(), f"the whole list goes on one line: {out}"
    for prompt in (f"/sy:spec {key}", f"/sy:plan {key}-2", f"resume {key}", "/sy:plan"):
        assert _ask(monkeypatch, capsys, checkout, prompt) == (0, "", ""), f"{prompt!r} is not this run's resume"

    dropped = server.run_state(key, {"next": "capture"})
    assert dropped["cleared_question"] == QUESTIONS, "a write that forgets the question must hand it back"
    assert _ask(monkeypatch, capsys, checkout, f"/sy:plan {key}") == (0, "", ""), "a cleared question is not asked"
    assert "cleared_question" not in server.run_state(key, {"next": "again"})


def test_a_saved_question_comes_back_when_claude_starts_the_command_itself(scratch, checkout, monkeypatch, capsys):
    _save("PROJ-1", pending_question=QUESTIONS)

    def started(args: str, skill: str = "sy:plan", **extra) -> tuple[int, str, str]:
        call = {"tool_name": "Skill", "tool_input": {"skill": skill, "args": args}, **extra}
        return _hook(monkeypatch, capsys, checkout, checkout / "fresh.jsonl", hook_event_name="PreToolUse", **call)

    code, out, err = started("PROJ-1")
    said = json.loads(out)["hookSpecificOutput"]
    assert (code, err, said["hookEventName"]) == (0, "", "PreToolUse")
    assert run_state.ASK_AGAIN in said["additionalContext"]
    assert run_state.ASK_AGAIN in started("PROJ-1", "plan")[1], "a bare name reaches the same skill"
    assert started("PROJ-1", "other:plan") == started("PROJ-2") == (0, "", "")
    assert started("PROJ-1", agent_id="a1") == (0, "", ""), "a subagent resumes no run"


def test_a_question_is_refused_under_a_resume_command_that_would_never_ask_it(scratch, checkout):
    unmatchable = {"workflow": "doit", "resume_command": "/sy:doit fix the login"}
    with pytest.raises(server.ToolError, match=r"'/sy:doit fix the login'.*fix-the-login"):
        _save("fix-the-login", **unmatchable, pending_question=QUESTIONS)
    assert server.run_state("fix-the-login")["state"] is None, "the refused write saves nothing"
    _save("fix-the-login", **unmatchable)


def test_a_question_saved_in_ship_state_comes_back_until_the_run_moves_on(scratch, checkout, monkeypatch, capsys):
    (scratch / "TASK-123").mkdir()
    shipped = scratch / "TASK-123" / run_state.SHIP_FILENAME
    seeded = SHIP_FIXTURE.read_text(encoding="utf-8").replace("/tmp/worktrees/TASK-123-example-fix", str(checkout))
    shipped.write_text(seeded, encoding="utf-8")
    prompt = "/sy:ship TASK-123"
    assert _ask(monkeypatch, capsys, checkout, prompt) == (0, "", ""), "a run with no question adds nothing"

    moves_on = (
        lambda: server.ship_phase("dispatch", "GATE", task="TASK-123"),
        lambda: server.ship_state_update(task="TASK-123", fields={"bail": {"kind": "plan"}}),
        lambda: server.ship_state_update(task="TASK-123", fields={"pending_question": None}),
    )
    for move in moves_on:
        server.ship_state_update(task="TASK-123", fields={"pending_question": QUESTIONS})
        code, out, err = _ask(monkeypatch, capsys, checkout, prompt)
        assert (code, err) == (0, ""), err
        assert run_state.ASK_AGAIN in out and f"`pending_question` in {shipped}" in out, out
        assert yaml.safe_load(shipped.read_text(encoding="utf-8"))["pending_question"] == QUESTIONS
        assert _ask(monkeypatch, capsys, checkout, "/sy:spec TASK-123") == (0, "", ""), "another workflow is silent"
        move()
        assert _ask(monkeypatch, capsys, checkout, prompt) == (0, "", ""), "an answered question is not asked again"


def test_a_single_question_saved_by_an_older_release_still_comes_back(scratch, checkout, monkeypatch, capsys):
    (scratch / "TASK-123").mkdir()
    shipped = scratch / "TASK-123" / run_state.SHIP_FILENAME
    seeded = SHIP_FIXTURE.read_text(encoding="utf-8").replace("/tmp/worktrees/TASK-123-example-fix", str(checkout))
    older = {**yaml.safe_load(seeded), "pending_question": {"question": "Merge it?", "options": ["Merge", "Hold"]}}
    shipped.write_text(yaml.safe_dump(older, sort_keys=False), encoding="utf-8")

    code, out, err = _ask(monkeypatch, capsys, checkout, "/sy:ship TASK-123")

    assert (code, err) == (0, ""), err
    assert run_state.ASK_AGAIN in out and f"`pending_question` in {shipped}" in out, out
    server.ship_phase("dispatch", "GATE", task="TASK-123")
    assert _ask(monkeypatch, capsys, checkout, "/sy:ship TASK-123") == (0, "", ""), "a dispatch clears it too"


def test_the_prompt_hook_neither_blocks_a_prompt_nor_writes_state(tmp_path, scratch, checkout, monkeypatch, capsys):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / run_state.FILENAME).write_text("[]\n", encoding="utf-8")
    for prompt in ("/sy:plan absent", "/sy:plan ../outside", f"/sy:plan {outside}", "/sy:plan ."):
        assert _ask(monkeypatch, capsys, checkout, prompt) == (0, "", ""), f"{prompt!r} must be silent"
    assert list(scratch.iterdir()) == [], "the hook must create no directory"

    _save("other-repo-run", pending_question=QUESTIONS)
    elsewhere = _checkout(tmp_path / "elsewhere", "main").rename(tmp_path / "elsewhere" / "second")
    assert _ask(monkeypatch, capsys, elsewhere, "/sy:plan other-repo-run") == (0, "", ""), "another repo's run"

    saved = scratch / "other-repo-run" / run_state.FILENAME
    saved.write_text("{", encoding="utf-8")
    code, out, err = _ask(monkeypatch, capsys, checkout, "/sy:plan other-repo-run")
    assert (code, out) == (1, "") and "not parseable JSON" in err, f"broken state is loud and never exits 2: {err}"
    assert saved.read_text(encoding="utf-8") == "{"


@pytest.mark.parametrize(
    ("stray", "real"),
    [
        ("context-v1.json", run_state.FILENAME),
        ("run-state.json.bak", run_state.FILENAME),
        ("plan-draft.md", run_state.FILENAME),
        ("context-v1.yaml", run_state.SHIP_FILENAME),
        ("ship-state.yaml.bak", run_state.SHIP_FILENAME),
    ],
)
def test_a_saved_question_under_any_other_file_name_never_reaches_the_hook(
    tmp_path, scratch, monkeypatch, capsys, stray, real
):
    """A file somebody else wrote into the ticket's folder must not make the model ask or act on what it holds."""
    ticket = "TASK-123"
    cwd = _checkout(tmp_path, f"{ticket}/x")
    monkeypatch.setattr(config, "repo_root", lambda: cwd)
    named, other = scratch / ticket / real, scratch / ticket / stray
    if real == run_state.FILENAME:
        command = f"/sy:plan {ticket}"
        _save(ticket, pending_question=QUESTIONS)
    else:
        command = f"/sy:ship {ticket}"
        named.parent.mkdir()
        fixture = SHIP_FIXTURE.read_text(encoding="utf-8")
        named.write_text(fixture.replace("/tmp/worktrees/TASK-123-example-fix", str(cwd)), encoding="utf-8")
        server.ship_state_update(task=ticket, fields={"pending_question": QUESTIONS})

    def heard(path: Path) -> list[tuple[int, str, str]]:
        """Every way in: the branch, a transcript whose last state write names `path`, a prompt, a started skill."""
        use = {"type": "tool_use", "id": "t1", "name": "mcp__plugin_sy_sy__ship_phase", "input": {"task": ticket}}
        done = {"type": "tool_result", "tool_use_id": "t1", "content": json.dumps({"path": str(path)})}
        rows = [
            {"type": "assistant", "message": {"content": [use]}},
            {"type": "user", "message": {"content": [done]}},
        ]
        transcript = tmp_path / "session.jsonl"
        transcript.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        skill, _, args = command.removeprefix("/").partition(" ")
        call: dict[str, Any] = {"tool_name": "Skill", "tool_input": {"skill": skill, "args": args}}
        return [
            _hook(monkeypatch, capsys, cwd),
            _hook(monkeypatch, capsys, cwd, transcript),
            _hook(monkeypatch, capsys, cwd, hook_event_name="UserPromptSubmit", prompt=command),
            _hook(monkeypatch, capsys, cwd, hook_event_name="PreToolUse", **call),
        ]

    assert all(run_state.ASK_AGAIN in out for _, out, _ in heard(named)), "these bytes are a question under a real name"
    named.rename(other)
    assert heard(other) == [(0, "", "")] * 4

    _save(ticket, next="the run's own step")
    beside = heard(other)
    assert [bool(out) for _, out, _ in beside] == [True, True, False, False], "only a session start shows a live run"
    for code, out, err in beside:
        assert (code, err) == (0, "") and run_state.ASK_AGAIN not in out and stray not in out, out
        assert "Which scope?" not in out, out


def test_who_settled_a_decision_stands_beside_the_state_and_never_in_it(scratch, checkout):
    def by() -> list[Any]:
        path = scratch / "PROJ-1" / run_state.DECIDED_BY
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []

    queue, table = {"decision": "a queue", "why": "load"}, {"decision": "no table", "why": "speed"}
    _save("PROJ-1", goal="ship it", decisions=[{**queue, "by": "agent"}, table])
    state = server.run_state("PROJ-1")["state"]
    assert json.loads((scratch / "PROJ-1" / run_state.FILENAME).read_text(encoding="utf-8")) == {
        "workflow": "plan",
        "ticket": "PROJ-1",
        "repo": "repo",
        "repo_id": state["repo_id"],
        "resume_command": "/sy:plan PROJ-1",
        "updated_at": state["updated_at"],
        "goal": "ship it",
        "decisions": [queue, table],
        "next": "ask the scope question",
    }, "the stored shape that release 1.64.0 opens: no key of its own in a decision"
    assert by() == [{**queue, "by": "agent"}]

    server.run_state("PROJ-1", {"decisions": [{**queue, "by": "person"}, {**table, "by": None}]})
    server.run_state("PROJ-1", {"decisions": [queue]})
    assert server.run_state("PROJ-1")["state"]["decisions"] == [queue, table], "who settled it makes no second entry"
    assert by() == [{**queue, "by": "person"}], "the newest word counts, and a write without one changes nothing"
    assert run_state.decided_by(scratch / "PROJ-1") == {("a queue", "load"): "person"}

    for refused in ({**queue, "by": "Ana"}, {**queue, "by": ["person"]}, {"decision": "x", "by": "person"}):
        with pytest.raises(server.ToolError, match="'decisions' must be a list of"):
            server.run_state("PROJ-1", {"decisions": [refused]})
    with pytest.raises(server.ToolError, match="needs"):
        server.run_state("PROJ-2", {"decisions": [{**table, "by": "person"}]})
    assert by() == [{**queue, "by": "person"}] and not (scratch / "PROJ-2" / run_state.DECIDED_BY).exists()
    server.run_state("PROJ-1", {"decisions": [{**table, "by": "agent"}]})
    assert by() == [{**queue, "by": "person"}, {**table, "by": "agent"}], "what earlier writes said stays"


@pytest.mark.parametrize("text", ["", "{", "[1]", "{}", '[{"decision": "a", "why": "b", "by": "Ana"}]', "[" * 100_000])
def test_a_damaged_note_of_who_settled_a_decision_says_nothing_and_stops_nothing(scratch, checkout, text):
    _save("PROJ-1")
    (scratch / "PROJ-1" / run_state.DECIDED_BY).write_text(text, encoding="utf-8")
    assert run_state.decided_by(scratch / "PROJ-1") == {}
    server.run_state("PROJ-1", {"decisions": [{"decision": "a queue", "why": "load", "by": "person"}]})
    assert run_state.decided_by(scratch / "PROJ-1") == {("a queue", "load"): "person"}


def _left_by(repo: str | None, directory: Path) -> dict[str, bytes]:
    """What a run of `repo` left: its state, who settled its decision, and its draft."""
    state: dict[str, object] = {"workflow": "spec", "resume_command": "/sy:spec 5", "next": "x", "goal": "theirs"}
    state |= {"decisions": [{"decision": "d", "why": "w"}], **({"repo": repo} if repo else {})}
    texts = {
        run_state.FILENAME: json.dumps(state),
        run_state.DECIDED_BY: json.dumps([{"decision": "d", "why": "w", "by": "person"}]),
        run_state.DRAFT: "# Theirs",
    }
    for name, text in texts.items():
        (directory / name).write_text(text, encoding="utf-8")
    return {name: text.encode() for name, text in texts.items()}


def test_a_set_aside_that_stopped_half_way_is_finished_by_the_next_write(scratch, checkout, monkeypatch):
    left = _left_by("other", config.scratch_dir("5"))
    rename, fields = Path.rename, {"workflow": "spec", "resume_command": "/sy:spec 5", "next": "go"}

    def fails_at_the_state(path: Path, to: Path) -> Path:
        if path.name == run_state.FILENAME:
            raise OSError(28, "No space left on device")
        return rename(path, to)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", fails_at_the_state)
        with pytest.raises(OSError, match="No space"):
            server.run_state("5", fields)
    assert server.run_state("5")["state"] is None, "it is still theirs"

    done = server.run_state("5", fields)

    assert [name.rpartition("Z-")[2] for name in done["set_aside"]] == [run_state.FILENAME]
    kept = {path.name.rpartition("Z-")[2]: path.read_bytes() for path in config.scratch_dir("5").glob("of-other-*")}
    assert kept == left, "nothing of theirs is lost"
    state = server.run_state("5")["state"]
    assert "goal" not in state and "decisions" not in state


@pytest.mark.parametrize("repo", [None, "ours"])
def test_a_state_of_this_repository_or_of_none_is_merged_and_nothing_is_moved(scratch, checkout, repo):
    left = _left_by(config.repo_name() if repo else None, config.scratch_dir("5"))
    assert "set_aside" not in server.run_state("5", {"next": "go"})
    state = server.run_state("5")["state"]
    assert (state["goal"], state["repo"]) == ("theirs", config.repo_name())
    assert (config.scratch_dir("5") / run_state.DRAFT).read_bytes() == left[run_state.DRAFT]
