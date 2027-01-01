"""Whose a state file is when repositories share a name, and which branch a later context still points to."""

from __future__ import annotations

import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

import pytest
import yaml

from sy_tools import accounts, config, gate_stop, run_state, server
from sy_tools.pr import branches
from sy_tools.tests.tracker.test_context_share import (
    NOWHERE,
    QUESTION,
    anyio_backend,  # noqa: F401
    contexts,
    draft,
    folder,
    people,  # noqa: F401
    saved_run,
    saved_ship,
    share,
    warned,
    with_plan,
)
from sy_tools.tests.tracker.test_stand_in import both_flavours, new_ticket

pytestmark = pytest.mark.anyio
github = pytest.mark.parametrize("flavour", ["markdown"])
ACME = "https://git.example.com/acme/api.git"
GLOBEX = "https://git.example.com/globex/api.git"
NEW_ADDRESS = "https://code.example.com/acme/api.git"
TOKEN = "Zk3x9Qab"


def git(where: Path, *arguments: str) -> None:
    subprocess.run(["git", *arguments], cwd=where, check=True, capture_output=True)


@pytest.fixture
def checkout(people, tmp_path):  # noqa: F811
    """Makes a checkout with the tracker's settings and, given an address, a remote `origin`."""

    def make(name: str, address: str | None = None) -> Path:
        path = tmp_path / "code" / name
        path.mkdir(parents=True)
        git(path, "init", "-q")
        shutil.copytree(tmp_path / "Ana" / "repo" / ".shipyard", path / ".shipyard")
        if address:
            git(path, "remote", "add", "origin", address)
        return path

    return make


@pytest.fixture
def at(monkeypatch):
    """Go on in another checkout of the same person."""

    def go(path: Path) -> None:
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(path))
        config.reset_cache()

    return go


def state_file(issue: str) -> Path:
    return folder(issue) / run_state.FILENAME


def unstamped(path: Path) -> None:
    """The state at `path` as release 1.64.0 leaves it."""
    state = json.loads(path.read_text(encoding="utf-8"))
    del state["repo_id"]
    path.write_text(json.dumps(state), encoding="utf-8")


@github
@pytest.mark.parametrize("remotes", [(ACME, GLOBEX), (None, None), (ACME, None), (None, GLOBEX)])
async def test_two_repositories_of_one_folder_name_never_take_each_others_run(people, checkout, at, remotes):  # noqa: F811
    held = people.now("Ana")
    await new_ticket(held)
    one, two = (checkout(f"{owner}/api", url) for owner, url in zip(("acme", "globex"), remotes, strict=True))
    at(one)
    saved_run("#1", goal="THEIRS")
    draft("#1", "# THEIRS\n")
    at(two)
    refused = await share("#1")
    assert refused["shared"] is False and "run_state" in refused["next"], refused
    assert await contexts(held, "#1") == []
    saved_run("#1", goal="MINE")

    at(one)
    back = server.run_state("#1")
    assert back["state"]["goal"] == "THEIRS" and "is back" in back["note"], "nor does it lose its own"
    assert (folder("#1") / run_state.DRAFT).read_text(encoding="utf-8") == "# THEIRS\n"
    assert (await share("#1"))["shared"] is True
    assert "MINE" not in json.dumps(await contexts(held, "#1"))


@github
async def test_the_same_repository_is_known_again(people, checkout, at, tmp_path):  # noqa: F811
    one = checkout("app", f"https://bob:{TOKEN}@git.example.com/acme/app.git")
    at(one)
    saved_run("#1")
    text = state_file("#1").read_text(encoding="utf-8")
    assert not any(part in text for part in (TOKEN, "acme", "example.com")), "no address is kept"
    git(one, "-c", "user.name=x", "-c", "user.email=x@example.com", "commit", "-qm", "x", "--allow-empty")
    git(one, "worktree", "add", "-q", str(tmp_path / "wt"))
    shutil.copytree(one / ".shipyard", tmp_path / "wt" / ".shipyard", dirs_exist_ok=True)
    clone = checkout("app2", "git@git.example.com:acme/app.git")
    renamed = tmp_path / "code" / "app-old"
    for path in (tmp_path / "wt", clone, renamed):
        if path == renamed:
            one.rename(renamed)
        at(path)
        said = server.run_state("#1")
        assert said["state"]["goal"] == "make it fast" and "note" not in said, path

    server.run_state("#1", {"next": "a"})
    git(renamed, "remote", "set-url", "origin", "https://git.example.com/acme/new-name")
    config.reset_cache()
    said = server.run_state("#1")
    assert said["state"] and "is not known" in said["note"], "its address changed in the same place"
    at(renamed.rename(tmp_path / "code" / "moved"))
    said = server.run_state("#1")
    assert said["state"] is None and '"fields": {"repo": "moved"}' in said["note"]
    server.run_state("#1", {"repo": "moved"})
    assert server.run_state("#1")["state"]["goal"] == "make it fast"


@github
@pytest.mark.parametrize(
    "address",
    [
        "git@git.example.com:acme/app.git",
        "ssh://git@git.example.com:2222/acme/app",
        "https://git.example.com:443/acme/app.git/",
        f"https://oauth2:{TOKEN}@Git.example.com/Acme/app",
        f"https://{TOKEN}@git.example.com/acme/app.git",
    ],
)
async def test_each_form_of_one_address_is_one_repository(people, checkout, address):  # noqa: F811
    made = config.repository(checkout("a", address))
    assert made.address and made.address == config.repository(checkout("b", "https://git.example.com/acme/app")).address
    assert TOKEN not in repr(made) and "example" not in repr(made)
    assert made.address != config.repository(checkout("c", "https://git.example.com:8443/acme/app")).address


@github
async def test_which_remote_says_it(people, checkout):  # noqa: F811
    path = checkout("a")
    assert config.repository(path).address == ""
    git(path, "remote", "add", "up", ACME)
    named = config.repository(path)
    git(path, "remote", "add", "fork", GLOBEX)
    assert (bool(named.address), config.repository(path).address) == (True, ""), "of two, neither is the one"
    git(path, "remote", "add", "origin", ACME)
    assert config.repository(path) == named


@github
@pytest.mark.parametrize("remotes", [(ACME, GLOBEX), (None, None), (None, ACME)])
async def test_another_repository_in_the_same_folder_is_another_one(people, checkout, at, remotes):  # noqa: F811
    held = people.now("Ana")
    await new_ticket(held)
    at(checkout("api", remotes[0]))
    saved_run("#1", goal="THEIRS")
    shutil.rmtree(config.repo_root())
    at(checkout("api", remotes[1]))
    assert "note" in server.run_state("#1")
    assert (await share("#1"))["shared"] is False and await contexts(held, "#1") == []


@github
async def test_a_state_in_doubt_goes_on_here_and_is_shared_once_a_person_said_whose_it_is(people):  # noqa: F811
    held = people.now("Ana")
    await new_ticket(held)
    saved_run("#1")
    path = state_file("#1")
    unstamped(path)
    first = path.read_bytes()

    said = server.run_state("#1")
    assert said["state"]["pending_question"] and '"fields": {"repo": "repo"}' in said["note"]
    answer = await share("#1")
    assert answer["shared"] is False and "can be of another" in answer["why"] and "run_state" in answer["next"]
    assert await contexts(held, "#1") == []
    for step in ("a", "b"):
        assert "note" in server.run_state("#1", {"next": step, "pending_question": QUESTION}), "a write settles nothing"
    (copy,) = folder("#1").glob(f"of-repo-*-{run_state.FILENAME}")
    assert copy.read_bytes() == first, "what stood there first is kept"

    assert "note" not in server.run_state("#1", {"repo": "repo"})
    now = json.loads(path.read_text(encoding="utf-8"))
    assert (now["pending_question"], now["next"]) == (QUESTION, "b")
    assert (await share("#1"))["shared"] is True
    with pytest.raises(server.ToolError, match="is only ever 'repo' here"):
        server.run_state("#1", {"repo": "other"})


@github
async def test_a_wrong_yes_can_be_taken_back(people, checkout, at):  # noqa: F811
    one, two = checkout("acme/api", ACME), checkout("globex/api", GLOBEX)
    at(one)
    saved_run("#1", goal="THEIRS")
    draft("#1", "# THEIRS\n")
    at(two)
    server.run_state("#1", {"repo": "api", "goal": "MINE"})
    assert server.run_state("#1")["state"]["goal"] == "MINE"

    done = server.run_state("#1", {"repo": None})

    assert len(done["set_aside"]) == 3
    assert server.run_state("#1")["state"] is None
    at(one)
    assert server.run_state("#1")["state"]["goal"] == "THEIRS"
    assert (folder("#1") / run_state.DRAFT).read_text(encoding="utf-8") == "# THEIRS\n"


@both_flavours
async def test_a_ship_state_is_stamped_from_its_worktree(people):  # noqa: F811
    issue = await with_plan(people.now("Ana"))
    path = saved_ship(issue, worktree=str(config.repo_root()), repo=None)
    server.ship_phase("dispatch", "BUILD", task=issue)
    kept = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert {key: kept[key] for key in ("repo", "repo_id")} == run_state.stamp(config.repository())
    path.write_text(yaml.safe_dump({**kept, "worktree": "/gone"}), encoding="utf-8")
    assert (await share(issue, "ship"))["shared"] is True, "the stamp stays when the worktree goes"


@both_flavours
async def test_a_ship_state_of_the_release_is_shared_once_a_person_said_whose_it_is(people):  # noqa: F811
    issue = await with_plan(people.now("Ana"))
    path = saved_ship(issue, worktree="/gone")
    old = yaml.safe_load(path.read_text(encoding="utf-8"))
    del old["repo"]
    path.write_text(yaml.safe_dump(old), encoding="utf-8")
    answer = await share(issue, "ship")
    assert answer["shared"] is False and "ship_state_update" in answer["next"]
    with pytest.raises(server.ToolError, match="is only ever 'repo' here"):
        server.ship_state_update(task=issue, fields={"repo": "other"})
    server.ship_state_update(task=issue, fields={"repo": "repo"})
    assert (await share(issue, "ship"))["shared"] is True
    (name,) = server.ship_state_update(task=issue, fields={"repo": None})["set_aside"]
    assert not path.exists() and (path.parent / name).is_file()


@github
async def test_a_worktree_made_where_another_repositorys_was_does_not_claim_its_ship(people, checkout, at):  # noqa: F811
    one, two = checkout("acme/api", ACME), checkout("globex/api", GLOBEX)
    at(two)
    path = saved_ship("#1", worktree=str(two), **run_state.stamp(config.repository(one)))
    answer = await share("#1", "ship")
    assert answer["shared"] is False and "can be of another" in answer["why"]
    path.write_text(yaml.safe_dump({"task": "#1", "worktree": str(one)}), encoding="utf-8")
    assert "is of another" in (await share("#1", "ship"))["why"]


@github
async def test_a_git_that_hangs_costs_a_share_and_no_ship_step(people, monkeypatch):  # noqa: F811
    held = people.now("Ana")
    issue = await new_ticket(held)
    saved_run(issue)
    path = saved_ship(issue, worktree=str(config.repo_root()))
    ran = subprocess.run

    def hangs(command, *arguments, **options):
        if "remote" in command:
            raise subprocess.TimeoutExpired(command, 5)
        return ran(command, *arguments, **options)

    monkeypatch.setattr(subprocess, "run", hangs)
    answer = await share(issue)
    assert answer["shared"] is False and "git did not list the remotes" in answer["why"], answer
    with pytest.raises(server.ToolError, match="git did not list the remotes"):
        server.run_state(issue)
    assert server.ship_phase("dispatch", "BUILD", task=issue)["phase_active"] == "BUILD"
    assert "repo_id" not in path.read_text(encoding="utf-8")


@github
async def test_the_hook_says_when_it_is_not_known_whose_a_run_is(people, checkout, at, monkeypatch, capsys, tmp_path):  # noqa: F811
    def hook(**event: str) -> str:
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"cwd": str(config.repo_root()), **event})))
        monkeypatch.setattr(sys, "argv", ["run_state", "hook"])
        assert run_state.main() == 0
        return capsys.readouterr().out

    typed = {"hook_event_name": "UserPromptSubmit", "prompt": "/sy:spec #1"}
    one, two = checkout("acme/api", ACME), checkout("globex/api", GLOBEX)
    at(one)
    saved_run("#1", next="THEIRS")
    assert "is not known" not in hook(**typed)
    call = {"type": "tool_use", "id": "a", "name": "mcp__sy__run_state", "input": {"fields": {"next": "x"}}}
    result = {"type": "tool_result", "tool_use_id": "a", "content": json.dumps({"path": str(state_file("#1"))})}
    said = [{"type": who, "message": {"content": [part]}} for who, part in (("assistant", call), ("user", result))]
    transcript = tmp_path / "session.jsonl"
    transcript.write_text("".join(json.dumps(line) + "\n" for line in said), encoding="utf-8")
    at(two)
    assert hook(**typed) == ""
    saved_run("#1", next="MINE")
    at(one)
    shown = hook(hook_event_name="SessionStart", transcript_path=str(transcript))
    assert "THEIRS" in shown and "MINE" not in shown, "after a compact, too, a session reads its own run"
    server.run_state("#1")
    unstamped(state_file("#1"))
    assert "is not known" in hook(**typed)


@pytest.fixture
def hook(monkeypatch, capsys):
    """What the hook gives the session for a typed command."""

    def typed(prompt: str) -> str:
        event = {"hook_event_name": "UserPromptSubmit", "prompt": prompt, "cwd": str(config.repo_root())}
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(event)))
        monkeypatch.setattr(sys, "argv", ["run_state", "hook"])
        capsys.readouterr()
        assert run_state.main() == 0
        return capsys.readouterr().out

    return typed


@github
@pytest.mark.parametrize("remotes", [(ACME, GLOBEX), (None, None), (ACME, None), (None, GLOBEX)])
@pytest.mark.parametrize("name", ["globex/api", "globex/web"])
async def test_what_was_set_aside_still_counts_for_its_own_repository(people, checkout, at, hook, remotes, name):  # noqa: F811
    held = people.now("Ana")
    await new_ticket(held)
    one, two = checkout("acme/api", remotes[0]), checkout(name, remotes[1])
    at(one)
    saved_run("#1", goal="OWN", next="OWN")
    draft("#1", "# OWN\n")
    at(two)
    saved_run("#1", goal="FOREIGN", next="FOREIGN")
    before = sorted(path.name for path in folder("#1").iterdir())

    at(one)
    asked = hook("/sy:spec #1")
    assert "OWN" in asked and run_state.ASK_AGAIN in asked and "is not known" not in asked
    said = await share("#1")
    posted = json.dumps(await contexts(held, "#1"))
    assert said["shared"] is True and "OWN" in posted and "FOREIGN" not in posted
    assert "- draft: none" not in said["text"], "its draft goes with it"
    kept = sorted(path.name for path in folder("#1").iterdir())
    assert [path for path in kept if "of-" in path] == [path for path in before if "of-" in path], (
        "a read moves nothing"
    )
    assert server.run_state("#1", {"repo": None})["note"], "a no is about what stood there, not about its own"
    assert server.run_state("#1")["state"]["goal"] == "OWN"


@github
@pytest.mark.parametrize("remotes", [(ACME, GLOBEX), (None, None)])
@pytest.mark.parametrize("said", [True, False])
async def test_going_on_with_another_ones_ship_claims_nothing(people, checkout, at, remotes, said):  # noqa: F811
    held = people.now("Ana")
    await new_ticket(held)
    one, two = checkout("acme/api", remotes[0]), checkout("globex/api", remotes[1])
    at(one)
    path = saved_ship("#1", worktree=str(one), pr=5, repo=None)
    server.ship_phase("dispatch", "BUILD", task="#1")

    at(two)
    if said:
        server.ship_state_update(task="#1", fields={"repo": "api"})
    server.ship_state_update(task="#1", fields={"worktree": str(two), "pr": 99})
    assert (await share("#1", "ship"))["shared"] is said, "a new worktree claims nothing, and a person does"
    if said:
        denied = server.ship_state_update(task="#1", fields={"repo": None})["set_aside"]
        assert not path.exists()
        with pytest.raises(server.ToolError, match=denied[0]):
            server.ship_phase("return", "BUILD", outcome="done", task="#1")
        assert (await share("#1", "ship"))["shared"] is False, "what was denied does not come back by itself"

    at(one)
    server.ship_phase("return", "BUILD", outcome="done", task="#1")
    kept = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert (kept["pr"], kept["worktree"]) == (5, str(one)), "the first one goes on from its own"


@github
async def test_a_ship_state_of_the_release_is_not_claimed_by_a_new_worktree(people, checkout, at):  # noqa: F811
    held = people.now("Ana")
    await new_ticket(held)
    two = checkout("globex/api", GLOBEX)
    at(two)
    saved_ship("#1", worktree="/gone", repo=None)
    server.ship_state_update(task="#1", fields={"worktree": str(two)})
    assert (await share("#1", "ship"))["shared"] is False
    server.ship_state_update(task="#1", fields={"repo": "api"})
    assert (await share("#1", "ship"))["shared"] is True


def asides(name: str = run_state.FILENAME) -> list[Path]:
    return sorted(folder("#1").glob(f"of-*-{name}"))


@github
async def test_two_repositories_that_take_turns_each_go_on_from_their_own_state(people, checkout, at):  # noqa: F811
    await new_ticket(people.now("Ana"))
    one, two = checkout("acme/api"), checkout("globex/api")
    at(one)
    saved_run("#1", goal="LEFT")
    unstamped(state_file("#1"))
    for turn in range(5):
        for where, name in ((one, "ONE"), (two, "TWO")):
            at(where)
            before = server.run_state("#1")
            assert turn == 0 or before["state"]["next"] == f"{name}-{turn - 1}"
            assert "is not known" in before["note"], "no answer was given, so it still asks"
            saved_run("#1", next=f"{name}-{turn}")
            assert (await share("#1"))["shared"] is False
    assert len(asides()) == 2, "what the release left, and the state of the one whose turn it is not"


def killed_at(monkeypatch, is_last):
    """A move ends right before the rename for which `is_last(path, target)` is true."""
    rename = Path.rename

    def cut_off(path: Path, target: Path) -> Path:
        if is_last(path, target):
            raise KeyboardInterrupt
        return rename(path, target)

    monkeypatch.setattr(Path, "rename", cut_off)


@github
async def test_a_draft_follows_its_state_when_the_way_back_was_cut_off(people, checkout, at, monkeypatch):  # noqa: F811
    await new_ticket(people.now("Ana"))
    one, two = checkout("acme/api", ACME), checkout("globex/api", GLOBEX)
    at(one)
    saved_run("#1", goal="OWN", next="OWN")
    draft("#1", "# OWN\n")
    at(two)
    saved_run("#1", next="FOREIGN")
    at(one)
    with monkeypatch.context() as cut:
        killed_at(cut, lambda _, target: target.name == run_state.FILENAME)
        with pytest.raises(KeyboardInterrupt):
            server.run_state("#1")
    assert server.run_state("#1")["state"]["next"] == "OWN"
    assert (folder("#1") / run_state.DRAFT).read_text(encoding="utf-8") == "# OWN\n"


@github
async def test_what_a_cut_off_move_left_goes_to_no_other_state(people, checkout, at, monkeypatch):  # noqa: F811
    await new_ticket(people.now("Ana"))
    one, two = checkout("acme/api", ACME), checkout("globex/api", GLOBEX)
    at(one)
    saved_run("#1", goal="ACME")
    draft("#1", "# ACME\n")
    at(two)
    with monkeypatch.context() as cut:
        killed_at(cut, lambda path, _: path.name == run_state.FILENAME)
        with pytest.raises(KeyboardInterrupt):
            saved_run("#1", goal="GLOBEX", decisions=[])
    at(one)
    draft("#1", "# ACME, later\n")
    at(two)
    saved_run("#1", goal="GLOBEX", decisions=[])
    at(one)
    server.run_state("#1")
    at(two)
    assert server.run_state("#1")["state"]["goal"] == "GLOBEX"
    assert not (folder("#1") / run_state.DRAFT).exists()
    assert "- draft: none" in (await share("#1"))["text"]


@github
@pytest.mark.parametrize("git_answers", [True, False])
async def test_a_review_is_booked_in_its_own_ship(people, checkout, at, tmp_path, monkeypatch, git_answers):  # noqa: F811
    await new_ticket(people.now("Ana"))
    one, two = checkout("acme/api", ACME), checkout("globex/api", GLOBEX)
    seed = {
        "repo": None,
        "gate_rounds_total": 0,
        "gate_round_log": [],
        "ship_session_started_at": "2027-01-01T00:00:00Z",
    }
    at(one)
    path = saved_ship("#1", worktree=str(one), **seed)
    server.ship_phase("dispatch", "GATE", task="#1")
    path.rename(path.with_name(f"of-api-1-{path.name}"))
    at(two)
    saved_ship("#1", worktree=str(two), **seed)
    server.ship_phase("dispatch", "GATE", task="#1")

    at(one)
    last = f"TL;DR: safe to ship\nREVIEWED_SHA: {'a' * 40}\nVERDICT_FILE: /x/v.md"
    said = (("user", f"Plan: {path.parent}/plan.md"), ("assistant", last))
    transcript = tmp_path / "gate.jsonl"
    transcript.write_text("\n".join(json.dumps({"type": who, "message": {"content": text}}) for who, text in said))
    with monkeypatch.context() as git_fails:
        if not git_answers:
            git_fails.setattr(config, "repository", lambda *_: (_ for _ in ()).throw(config.ConfigError("git hangs")))
        gate_stop.record({"agent_type": "sy:gate", "agent_transcript_path": str(transcript)})
        accounts._update_state(path, lambda runs: runs.append({"run_id": "r1"}))
        assert [run["run_id"] for run in accounts._worker_runs(path)] == ["r1"]
        built = []
        git_fails.setattr(server.review_bundle_module, "standards_scope", lambda *_: {})
        git_fails.setattr(server.review_bundle_module, "build", lambda *given: built.append(given[-1]) or tmp_path)
        (tmp_path / "metadata.json").write_text('{"files": [], "governing": []}', encoding="utf-8")
        server.review_bundle(str(one), "b" * 40, "a" * 40, task="#1")
        assert (built[0] == path) is not git_answers, "the reviewer gets the findings of its own ship"
    stands = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert (stands["gate_rounds_total"], len(stands.get("worker_runs") or [])) == ((0, 0) if git_answers else (1, 1))
    assert server.ship_gate_round(task="#1")["rounds_total"] == (1 if git_answers else 0)


@github
async def test_a_ship_step_finds_its_state_when_it_is_set_aside_right_then(people, checkout, at, monkeypatch):  # noqa: F811
    await new_ticket(people.now("Ana"))
    one = checkout("acme/api", ACME)
    at(one)
    path = saved_ship("#1", worktree=str(one), pr=5, repo=None)
    server.ship_phase("dispatch", "BUILD", task="#1")
    is_file, moved = Path.is_file, []

    def then_moved(here: Path, **more: bool) -> bool:
        there = is_file(here, **more)
        if here == path and there and not moved:
            moved.append(path.rename(path.with_name(f"of-api-1-{path.name}")))
        return there

    monkeypatch.setattr(Path, "is_file", then_moved)
    server.ship_phase("return", "BUILD", outcome="done", task="#1")
    assert moved and yaml.safe_load(path.read_text(encoding="utf-8"))["pr"] == 5


@github
async def test_a_ship_state_of_the_release_is_copied_before_another_repository_goes_on_with_it(people, checkout, at):  # noqa: F811
    await new_ticket(people.now("Ana"))
    one, two = checkout("acme/api", ACME), checkout("globex/api", GLOBEX)
    at(two)
    path = saved_ship("#1", worktree=str(one), pr=5, repo=None)
    asked = server.ship_state_update(task="#1", fields={"pr": 99})
    assert "is of another repository" in asked["note"], "a step goes on, and says it once"
    assert "note" not in server.ship_phase("dispatch", "BUILD", task="#1")
    assert [yaml.safe_load(kept.read_text(encoding="utf-8"))["pr"] for kept in asides(path.name)] == [5]
    at(one)
    back = server.ship_phase("dispatch", "BUILD", task="#1")
    assert "is back" in back["note"] and yaml.safe_load(path.read_text(encoding="utf-8"))["pr"] == 5


@github
async def test_a_gate_round_on_another_repositorys_ship_state_copies_it_first_and_says_so(people, checkout, at):  # noqa: F811
    await new_ticket(people.now("Ana"))
    one, two = checkout("acme/api", ACME), checkout("globex/api", GLOBEX)
    at(one)
    seed = {"ship_session_started_at": "2026-01-01T00:00:00Z", "gate_rounds_total": 0, "gate_round_log": []}
    path = saved_ship("#1", worktree=str(one), repo=None, **seed)
    server.ship_phase("dispatch", "GATE", task="#1")
    theirs = path.read_bytes()
    at(two)
    sha = "b" * 40
    row = {"finding": "G1", "root_cause_key": "lock", "issue": "The lock is never freed.", "disposition": "accept"}
    file = server.rulings_file(sha, [row])["path"]
    answer = server.ship_gate_round(task="#1", entry={"reviewed_sha": sha, "verdict": "CHANGES"}, rulings=[file])
    assert [found["finding"] for found in answer["recorded"]] == ["G1"], "the round goes in"
    assert "is of another repository" in answer.get("note", "")
    assert [kept.read_bytes() for kept in asides(path.name)] == [theirs]
    stamped = yaml.safe_load(path.read_text(encoding="utf-8"))["repo_id"]
    assert stamped == f"?{run_state.stamp(config.repository())['repo_id']}", "in doubt until a person says whose it is"


@github
async def test_a_new_address_does_not_bring_an_older_copy_back(people, checkout, at):  # noqa: F811
    await new_ticket(people.now("Ana"))
    one = checkout("acme/api", ACME)
    at(one)
    saved_run("#1", next="OLDER")
    git(one, "remote", "set-url", "origin", NEW_ADDRESS)
    at(one)
    saved_run("#1", next="NEWER")
    said = server.run_state("#1")
    assert said["state"]["next"] == "NEWER" and "is not known" in said["note"]
    assert json.loads(asides()[0].read_text(encoding="utf-8"))["next"] == "OLDER"


@github
async def test_a_no_after_a_yes_is_final_when_the_address_of_the_place_was_changed(people, checkout, at):  # noqa: F811
    await new_ticket(people.now("Ana"))
    one = checkout("acme/api", ACME)
    at(one)
    saved_run("#1", next="OLDER")
    git(one, "remote", "set-url", "origin", NEW_ADDRESS)
    at(one)
    server.run_state("#1", {"repo": "api"})
    copy = asides()[0].name
    said = server.run_state("#1", {"repo": None})
    assert copy in said["note"] and copy not in said["set_aside"], "what the yes kept is named"
    assert server.run_state("#1")["state"] is None, "and it does not ask the same question again"


@github
async def test_a_read_finds_a_state_that_moves_between_its_two_looks(people, checkout, at, monkeypatch):  # noqa: F811
    await new_ticket(people.now("Ana"))
    one, two = checkout("acme/api", ACME), checkout("globex/api", GLOBEX)
    at(one)
    saved_run("#1", next="OWN")
    at(two)
    saved_run("#1", next="FOREIGN")
    at(one)
    here, load, moved = config.repository(), run_state.load, []

    def moving(path: Path) -> dict[str, Any]:
        state = load(path)
        if not moved:  # its own run takes a step at this moment
            moved.append(server.run_state("#1"))
        return state

    found = run_state.look(folder("#1"), run_state.FILENAME, here, moving)
    assert found and found.owner == "ours" and found.state["next"] == "OWN"


# ---- a branch below the newest context -------------------------------------------------------------------------------


def on_origin(monkeypatch: pytest.MonkeyPatch, there: str = "yes", others: list[str] | None = None) -> None:
    now: dict[str, Any] = {**NOWHERE, "on_origin": there, "pr": 7, "pr_state": "open" if there == "yes" else None}
    monkeypatch.setattr(branches, "standing", lambda branch, key: {**now, "branch": branch})
    monkeypatch.setattr(branches, "of_ticket", lambda key, names: others or [])


@both_flavours
async def test_a_spec_share_over_a_ship_share_still_names_the_branch(people, monkeypatch):  # noqa: F811
    issue = await with_plan(people.now("Ana"))
    saved_ship(issue, phase_active="GATE")
    await share(issue, "ship")
    people.now("Cleo")
    saved_run(issue, goal="another plan")
    assert (await share(issue))["version"] == 2

    people.now("Ben")
    on_origin(monkeypatch)
    given = await server.context_file(issue)
    assert [(read["version"], "ship" in read) for read in given["contexts"]] == [(2, False), (1, True)]
    assert "start fresh" not in given["do"] and "older `contexts[1]` only the `ship`" in given["do"]
    assert "GATE was running" in given["do"]
    on_origin(monkeypatch, "no")
    assert "start fresh" in (await server.context_file(issue))["do"]
    await server.context_file(issue, answered=True)
    assert warned(await server.plan_file(issue)) == []


@both_flavours
async def test_a_spec_share_after_a_bail_names_the_branch_beside_it(people, monkeypatch):  # noqa: F811
    issue = await with_plan(people.now("Ana"))
    saved_ship(issue, pr=7, bail={"id": "b1"}, accepted_deviations=["no table"])
    saved_run(issue, goal="the plan anew")
    answer = await share(issue)
    assert answer["shared"] is True and "ship.accepted_deviations" in answer["left_out"], answer
    saved_ship(issue, pr=8, bail={"id": "b1"})
    assert (await share(issue))["version"] == 2, "the branch's state is a part of what is compared"
    people.now("Ben")
    on_origin(monkeypatch)
    (opened,) = (await server.context_file(issue))["contexts"]
    assert (opened["workflow"], opened["ship"]["branch"]) == ("spec", "t-1-x")


@both_flavours
async def test_ones_own_spec_share_hides_no_colleagues_branch(people, monkeypatch):  # noqa: F811
    issue = await with_plan(people.now("Ana"))
    saved_ship(issue)
    await share(issue, "ship")
    people.now("Ben")
    await server.context_file(issue)
    saved_run(issue, goal="Ben's")
    assert (await share(issue))["version"] == 2
    assert "working context v1" in warned(await server.plan_file(issue))[0]
    on_origin(monkeypatch)
    (opened,) = (await server.context_file(issue))["contexts"]
    assert (opened["version"], opened["yours"], "ship" in opened) == (1, False, True)


@both_flavours
async def test_a_branch_of_an_older_ship_stops_a_fresh_start(people, monkeypatch):  # noqa: F811
    issue = await with_plan(people.now("Ana"))
    saved_ship(issue, branch="t-1-old")
    await share(issue, "ship")
    people.now("Cleo")
    saved_ship(issue, branch="t-1-new")
    await share(issue, "ship")
    people.now("Ben")
    on_origin(monkeypatch, "no", ["t-1-old"])
    given = await server.context_file(issue)
    assert [read["ship"]["branch"] for read in given["contexts"]] == ["t-1-new"]
    assert given["on_origin"] == ["t-1-old"]
    assert "start fresh" not in given["do"] and "t-1-old" not in given["do"], "no name from outside is an order"


@both_flavours
async def test_a_branch_that_no_context_names_stops_a_fresh_start(people, monkeypatch):  # noqa: F811
    issue = await with_plan(people.now("Ana"))
    saved_run(issue)
    await share(issue)
    people.now("Ben")
    on_origin(monkeypatch, "no", ["t-1-x"])
    given = await server.context_file(issue)
    assert given["on_origin"] == ["t-1-x"] and "start fresh" not in given["do"]
    monkeypatch.setattr(branches, "of_ticket", lambda key, names: None)
    assert "is not known: look before a fresh start" in (await server.context_file(issue))["do"]


@both_flavours
async def test_ones_own_ship_below_a_colleagues_plan_is_not_started_again(people, monkeypatch):  # noqa: F811
    issue = await with_plan(people.now("Ana"))
    saved_ship(issue)
    await share(issue, "ship")
    people.now("Ben")
    await server.context_file(issue)
    saved_run(issue)
    await share(issue)
    people.now("Ana")
    on_origin(monkeypatch, "no")
    given = await server.context_file(issue)
    assert [(read["version"], read["yours"]) for read in given["contexts"]] == [(2, False), (1, True)]
    assert "start fresh" not in given["do"] and "the person's own: go on from your own state" in given["do"]


@both_flavours
async def test_an_older_context_without_data_may_name_a_branch(people, monkeypatch):  # noqa: F811
    held = people.now("Ana")
    issue = await with_plan(held)
    saved_ship(issue)
    await share(issue, "ship")
    comments = (await held.read_comments(issue))["comments"]
    (shared,) = [comment for comment in comments if comment["body"].startswith("# Working context")]
    held.edit_comment(issue, shared["id"], shared["body"].replace('"open_threads"', '"open"'))
    people.now("Cleo")
    saved_run(issue)
    assert (await share(issue))["version"] == 2
    people.now("Ben")
    on_origin(monkeypatch, "not known")
    given = await server.context_file(issue)
    assert [read["version"] for read in given["contexts"]] == [2, 1]
    assert "start fresh" not in given["do"] and "ask its author" in given["do"]
    assert "only if the text of v2 names no branch" in given["do"], "without its data nothing says that it names none"
