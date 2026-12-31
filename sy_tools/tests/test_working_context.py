"""What leaves the machine when a run is shared: the state that is read, the fields that pass, and the cleaning."""

from __future__ import annotations

from collections.abc import Callable
import json
import os
from pathlib import Path
import subprocess
from typing import Any

import pytest
import yaml

from sy_tools import accounts, config, records, run_state, server, working_context
from sy_tools.working_context import Places, Source

SHIP_FIXTURE = Path(__file__).parent / "fixtures" / "ship_state" / "mid-gate-d98b090.yaml"
SHA = "5e1f0c9d2b7a4836a1c0e9f8d7b6a5c4d3e2f1a0"
UUID = "0f8fad5b-d9cb-469f-a165-70867728950e"
PLACES = Places(
    repo=("/srv/w/repo", "/srv/w/repo-worktrees/T-1", "/srv/scratch/T-1/slice"),
    scratch=("/srv/scratch", "/srv/scratch/T-1"),
    private=("/srv/w", "/opt/seats/ana-work"),
    ids=("session_01AbCdEf",),
    accounts=("ana-work", "work", "mobile"),
)
SLASHED = "aQ7vR2k+/tmp/wJalrXUtnFEMI"
"""A credential with a path in it."""
WITH_UUID = f"tok-{UUID}-Zz93"
SECRETS = {"EXAMPLE_TOKEN": SLASHED, "OTHER_TOKEN": WITH_UUID}

USEFUL = [
    "https://example.com/home/page?p=/tmp/x",
    f"https://example.com/artifacts/{UUID}",
    "/sy:ship T-1",
    "/api/v2/items",
    "src/home/page.tsx",
    "app/db.py:12",
    SHA,
    "owner/repo",
    "the work is done",
    "a mobile app",
    "~5 minutes",
    "HEAD~1",
]
PRIVATE_TEXT = (
    f"Read {USEFUL[0]}, [the page]({USEFUL[1]}), then run {USEFUL[2]} for {USEFUL[3]} and {USEFUL[4]}.\n"
    "The fault is at /srv/w/repo/app/db.py:12, at /srv/scratch/T-1/gate_r2.md and in /srv/w/customer-x/notes.md.\n"
    "Theirs: /Users/bob/plan.md, /home/carol/x and file:///home/ana/log.txt, C:\\Users\\Dora\\y.\n"
    f"By ana@example.com in session_01AbCdEf, run {UUID}, on ana-work; the work account is full.\n"
    f"{USEFUL[6]} of {USEFUL[7]}: {USEFUL[8]}, {USEFUL[9]} in {USEFUL[10]} from {USEFUL[11]}.\n"
    f"Keys {SLASHED} and {WITH_UUID} were set."
)
GONE = [
    *("/srv/", "customer-x", "/Users", "bob", "carol", "/home/ana", "file:", "Dora", "ana@"),
    *("session_01", "ana-work", "the work account", "aQ7vR2k", "wJalr", "tok-", "Zz93"),
]
"""Parts of the private values of `PRIVATE_TEXT`, and of what cleaning before the scrub would leave of the keys."""


def scrub(text: str) -> str:
    return server.secrets.scrub_text(text, SECRETS)[0]


def leaks(text: str) -> list[str]:
    """What of the private text stands in `text`, an address of the web aside."""
    rest = text.replace(USEFUL[0], "").replace(USEFUL[1], "")
    return [part for part in [*GONE, UUID] if part in rest]


def full_run_state(text: str) -> dict[str, Any]:
    """A run state with every field `run_state` knows, `text` in each free one."""
    return {
        "workflow": "spec",
        "ticket": "T-1",
        "repo": "repo",
        "resume_command": f"/sy:spec T-1 {text}",
        "updated_at": "2026-01-01T09:00:00+02:00",
        "goal": text,
        "decisions": [{"decision": text, "why": text}],
        "done": [{"item": text, "evidence": text}],
        "open_threads": [text],
        "next": text,
        "pending_question": [
            {
                "question": text,
                "options": [text, {"label": text, "description": text, "preview": "unknown"}],
                "context": text,
                "header": "unknown",
                "owner": "unknown",
            }
        ],
        "dont_reread": [text],
        "tracker_record": "https://example.com/c/1001",
    }


UNKNOWN = {f"later_{at}": {"deep": [f"unknown {at}"]} for at in range(10)}


def source(state: dict[str, Any], name: str = run_state.FILENAME, **more: Any) -> Source:
    workflow = "ship" if name == run_state.SHIP_FILENAME else "spec"
    return Source(Path("/srv/scratch/T-1") / name, workflow, "2026-01-01T07:00:00+00:00", "d", state, **more)


def project(given: Source, **more: Any) -> working_context.Projection:
    return working_context.project(given, "T-1", scrub=scrub, places=PLACES, **more)


# --- The source -----------------------------------------------------------------------------------------------------


@pytest.fixture
def folder(tmp_path) -> Path:
    """A ticket's folder where a ship started after `/sy:spec` had saved its sign-off question."""
    run = {
        "workflow": "spec",
        "repo": "repo",
        "updated_at": "2026-01-01T09:00:00+02:00",
        "resume_command": "/sy:spec T-1",
        "goal": "make it fast",
        "next": "ask for the sign-off",
        "decisions": [{"decision": "a queue", "why": "load"}],
        "pending_question": [{"question": "Post the plan?", "options": ["yes"], "context": "step 7"}],
    }
    (tmp_path / run_state.FILENAME).write_text(json.dumps(run), encoding="utf-8")
    ship = {"task": "T-1", "repo": "repo", "worktree": "/gone", "phase_active": "GATE"}
    ship["accepted_deviations"] = ["no table"]
    (tmp_path / run_state.SHIP_FILENAME).write_text(yaml.safe_dump(ship), encoding="utf-8")
    os.utime(tmp_path / run_state.FILENAME, (1_000, 1_000))
    os.utime(tmp_path / run_state.SHIP_FILENAME, (2_000, 2_000))
    return tmp_path


def test_the_workflow_that_the_session_drives_says_which_state_is_read(folder):
    for driven, name, workflow, at in (
        ("ship", run_state.SHIP_FILENAME, "ship", "1970-01-01T00:33:20+00:00"),
        ("/sy:ship", run_state.SHIP_FILENAME, "ship", "1970-01-01T00:33:20+00:00"),
        ("spec", run_state.FILENAME, "spec", "2026-01-01T07:00:00+00:00"),
        ("", run_state.SHIP_FILENAME, "ship", "1970-01-01T00:33:20+00:00"),
    ):
        found = working_context.choose(folder, driven, config.Repository("repo"))
        assert (found.path.name, found.workflow, found.at) == (name, workflow, at), driven
    os.utime(folder / run_state.FILENAME, (3_000, 3_000))
    assert working_context.choose(folder, "", config.Repository("repo")).path.name == run_state.FILENAME, (
        "without a name, the newer one"
    )


def test_a_ship_share_takes_only_goal_and_decisions_from_the_state_that_spec_left(folder):
    (folder / run_state.DECIDED_BY).write_text(
        json.dumps([{"decision": "a queue", "why": "load", "by": "person"}]), encoding="utf-8"
    )
    made = project(working_context.choose(folder, "ship", config.Repository("repo")))
    assert (made.fields["workflow"], made.fields["resume"]) == ("ship", "/sy:ship T-1")
    assert made.fields["next"] == "GATE was running", "and not what the spec run had ahead"
    assert made.fields["goal"] == "make it fast"
    assert made.fields["decisions"] == [
        {"decision": "a queue", "why": "load", "by": "person", "from": "spec"},
        {"decision": "no table", "why": None, "by": None, "from": "ship"},
    ]
    assert made.fields["questions"] == [] and "sign-off" not in json.dumps(made.fields)
    assert {"earlier.next", "earlier.pending_question", "worktree"} <= set(made.left_out)


def test_a_state_of_another_repository_is_not_shared_on_a_ticket_of_the_same_name(folder, tmp_path):
    with pytest.raises(working_context.NoState, match="no state file of a spec run"):
        working_context.choose(folder, "spec", config.Repository("other"))
    with pytest.raises(working_context.NoState, match=f"; {run_state.SHIP_FILENAME} is of another repository$"):
        working_context.choose(folder, "ship", config.Repository("other"))
    old = {"task": "T-1", "worktree": "/gone"}  # as 1.64.0 writes it: nothing says whose it is
    (folder / run_state.SHIP_FILENAME).write_text(yaml.safe_dump(old), encoding="utf-8")
    with pytest.raises(working_context.NoState, match=run_state.SHIP_FILENAME):
        working_context.choose(folder, "ship", config.Repository("repo"))
    assert working_context.choose(folder, "", config.Repository("repo")).path.name == run_state.FILENAME
    theirs = tmp_path / "theirs"
    subprocess.run(["git", "init", "-q", str(theirs)], check=True)
    state = {"repo": "repo", "worktree": str(theirs)}  # a worktree that is there says more than the stamp
    (folder / run_state.SHIP_FILENAME).write_text(yaml.safe_dump(state), encoding="utf-8")
    with pytest.raises(working_context.NoState):
        working_context.choose(folder, "ship", config.Repository("repo"))
    assert working_context.choose(folder, "", config.Repository("repo")).path.name == run_state.FILENAME


def test_a_missing_state_is_told_apart_from_one_that_cannot_be_read(folder):
    (folder / run_state.SHIP_FILENAME).unlink()
    with pytest.raises(working_context.NoState, match="no state file of a ship run"):
        working_context.choose(folder, "ship", config.Repository("repo"))
    for name, driven, text in (
        (run_state.SHIP_FILENAME, "ship", "a: [\n"),
        (run_state.SHIP_FILENAME, "ship", "- a\n"),
        (run_state.FILENAME, "spec", '{"decisions": [{"decision": "x", "why": "y", "by": "person"}]}'),
    ):
        (folder / name).write_text(text, encoding="utf-8")
        with pytest.raises(ValueError, match=f"^{name} cannot be read: ") as raised:
            working_context.choose(folder, driven, config.Repository("repo"))
        assert not isinstance(raised.value, working_context.NoState)


def test_a_broken_state_of_the_earlier_run_does_not_stop_a_ship_share(folder):
    (folder / run_state.FILENAME).write_text("{", encoding="utf-8")
    assert working_context.choose(folder, "ship", config.Repository("repo")).earlier is None


def test_the_digest_changes_with_every_file_a_share_is_made_from_and_with_nothing_else(folder):
    def digest() -> str:
        return working_context.choose(folder, "ship", config.Repository("repo")).digest

    seen = [digest()]
    os.utime(folder / run_state.SHIP_FILENAME, (9_000, 9_000))
    assert digest() == seen[0]
    for name, change in (
        (run_state.SHIP_FILENAME, lambda text: text + "pr: 4\n"),
        (run_state.FILENAME, lambda text: text.replace("make it fast", "make it small")),
        (run_state.DECIDED_BY, lambda text: '[{"decision": "a queue", "why": "load", "by": "agent"}]'),
    ):
        path = folder / name
        path.write_text(change(path.read_text(encoding="utf-8") if path.exists() else ""), encoding="utf-8")
        seen.append(digest())
    assert len(set(seen)) == 4


def test_a_workflow_that_shipyard_does_not_have_is_not_named(folder):
    state = json.loads((folder / run_state.FILENAME).read_text(encoding="utf-8"))
    (folder / run_state.FILENAME).write_text(json.dumps({**state, "workflow": "client-x"}), encoding="utf-8")
    fields = project(working_context.choose(folder, "client-x", config.Repository("repo"))).fields
    assert (fields["workflow"], fields["resume"], fields["decisions"][0]["from"]) == (None, None, "not recorded")


# --- Cleaning -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "cleaned"),
    [
        ("see /srv/w/repo/app/db.py:12.", "see app/db.py:12."),
        ("/srv/w/repo-worktrees/T-1/a.py", "a.py"),
        ("/srv/scratch/T-1/slice/a.py", "a.py"),
        ("PATH=/srv/w/repo/a:/srv/w/repo/b", "PATH=a:b"),
        ("in /srv/w/repo.", "in (the repository)."),
        ("file:///srv/w/repo/docs/a.md", "docs/a.md"),
        ("/srv/scratch/T-1/r2.md, then", "`r2.md` (only on the first machine), then"),
        ("`/srv/scratch/T-1/r2.md`", "`r2.md (only on the first machine)`"),
        ("/srv/w/repo-old/a.py", "(local path)"),
        ("/srv/w/repo/../client/a.py", "(local path)"),
        ("/home/bob/a.py, next", "(local path), next"),
        ("/Users/Bob Lee/a b", "(local path) b"),
        ('"/Users/bob/My Files/a b.txt" is', '"(local path)" is'),
        ("-I/home/bob/inc", "-I(local path)"),
        ("_/home/bob/x", "_(local path)"),
        ("log:\\n/home/bob/x", "log:\\n(local path)"),
        ("\\/home\\/bob\\/x", "(local path)"),
        ("//home/bob/x", "(local path)"),
        ("/var/home/bob/x", "(local path)"),
        ("../../../home/bob/x", "(local path)"),
        ("/root/.cache /tmp /private/x /var/folders/a/b", "(local path) (local path) (local path) (local path)"),
        ("/mnt/c/Users/bob /Volumes/My Disk/x", "(local path) (local path)"),
        ("~/.claude/x ~bob/y $HOME/z", "(local path) (local path) (local path)"),
        ("C:\\Users\\Bob Lee\\a.txt D:/data", "(local path) (local path)"),
        ("\\\\wsl$\\Ubuntu\\home\\bob\\x", "(local path)"),
        ("[log](file://localhost/etc/bob.md).", "[log]((local path))."),
        ("vscode://file/Users/bob/x.py", "(local path)"),
        ("[a](https://ci.example.com/1),/home/bob/x", "[a](https://ci.example.com/1),(local path)"),
        ("[a](https://ci.example.com/1)(/srv/w/repo/x)", "[a](https://ci.example.com/1)(x)"),
        ("ask bob.lee+x@example.co.uk", "ask (e-mail address)"),
        ("o'neil@example.com", "(e-mail address)"),
        (f"agent-{UUID}.jsonl", "agent-(id).jsonl"),
        ("session_01AbCdEf", "(session id)"),
        ("on ana-work, account: mobile", "on (account), account: (account)"),
        ("the work account", "the (account) account"),
    ],
)
def test_what_belongs_to_a_machine_or_a_person_is_cut_and_the_rest_of_the_text_stays(text, cleaned):
    made, count = working_context.clean(text, PLACES)
    assert made == cleaned
    assert count >= 1
    assert working_context.clean(made, PLACES) == (made, 0), "a second pass finds nothing"


@pytest.mark.parametrize(
    "text",
    [
        *USEFUL,
        f"[page](https://example.com/{UUID}), then",
        "https://example.com/session_01AbCdEf",
        "/etc/hosts /usr/bin/env /rooted /tmpfs /opt/tool",
        "../home/page a/tmp/b docs/root/x",
        "git@example.com:owner/repo.git pkg@1.2.3 checkout@v4",
        "3/4 and/or 10:30 a:b s3://bucket/tmp/x",
        "accounts work like this",
        "/home/<user>/x",
        "",
    ],
)
def test_text_that_says_nothing_of_a_machine_stays_as_it_is(text):
    assert working_context.clean(text, PLACES) == (text, 0)


def test_a_folder_below_this_home_is_known_in_its_short_forms_too(monkeypatch):
    monkeypatch.setenv("HOME", "/srv/people/ana")
    here = Places(repo=("/srv/people/ana/src/repo",), private=("/srv/people/ana",))
    for text in ("~/src/repo/a.py", "$HOME/src/repo/a.py", "${HOME}/src/repo/a.py", "/srv/people/ana/src/repo/a.py"):
        assert working_context.clean(text, here) == ("a.py", 1)
    assert working_context.clean("/srv/people/ana/x", here) == ("(local path)", 1)


@pytest.mark.parametrize("unit", ["x", "/", "\\", "a'", "\\a", "a.a", "/home/", "`", "A ", "/home/a B "])
def test_a_long_text_of_any_shape_is_cleaned_in_time(unit):
    done = subprocess.run(
        ["python", "-c", f"from sy_tools.working_context import *; clean({unit!r} * 40_000, Places(('/srv/w/repo',)))"],
        cwd=config.plugin_root(),
        timeout=30,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr


def test_credentials_go_before_the_cleaning_could_cut_them():
    made, _ = working_context.shareable(PRIVATE_TEXT, scrub=scrub, places=PLACES)
    assert leaks(made) == []
    assert "Keys <REDACTED:EXAMPLE_TOKEN> and <REDACTED:OTHER_TOKEN> were set." in made
    assert [part for part in USEFUL if part not in made] == []
    assert made.count("\n") == PRIVATE_TEXT.count("\n")


def test_a_credential_that_only_the_cleaned_text_shows_goes_too():
    made, _ = working_context.shareable(
        "k=/srv/w/repo/cdef", scrub=lambda text: text.replace("k=cdef", "<gone>"), places=PLACES
    )
    assert made == "<gone>"


def test_odd_characters_become_plain_lines_and_no_place_hides_behind_them():
    made, _ = working_context.shareable("a\r\nb\u2028c\x00\x1b[31m/home/bob/x\ud800", scrub=scrub, places=PLACES)
    assert made == "a\nb\nc\ufffd(local path)"  # the path takes the odd character at its end along


@pytest.fixture
def machine(tmp_path, monkeypatch) -> Path:
    """A checkout and a linked worktree of it, with one worker account, as the configuration sees them."""
    main = tmp_path / "code" / "repo"
    main.mkdir(parents=True)
    _git(main, "init", "-q")
    _commit(main, "a.txt")
    _git(main, "worktree", "add", "-q", str(tmp_path / "linked"))
    values = {"scratch.dir": str(tmp_path / "scratch"), "worktree.root": str(tmp_path / "trees")}
    monkeypatch.setattr(config, "resolved_root", lambda: tmp_path / "linked")
    monkeypatch.setattr(config, "get", lambda key, **_: values[key])
    monkeypatch.setattr(accounts, "workers", lambda: [accounts.Account("ana-work", tmp_path / "seats" / "ana-work")])
    monkeypatch.setenv("HOME", str(tmp_path / "people" / "ana"))
    return tmp_path


def test_the_places_come_from_the_config_and_from_what_the_state_files_hold(machine):
    folder = machine / "scratch" / "T-1"
    folder.mkdir(parents=True)
    session = {"session_id": "first-session", "cwd": str(machine / "elsewhere")}
    (folder / "session.json").write_text(json.dumps(session), encoding="utf-8")
    state = {
        "repo": "repo",
        "worktree": str(machine / "trees" / "T-1"),
        "ship_session_id": "ship-session",
        "phase_checkpoint": {"slices": [{"id": "s1", "worktree": str(machine / "slices" / "s1")}, {"worktree": "/"}]},
        "odd": [{"worktree": "~nobody-here/x"}, {"worktree": "a\\0b"}, {"cwd": "/a\x00b"}],
        "worker_runs": [{"account": "seat-two", "attempts": [{"session_id": "worker-session"}]}],
    }
    (folder / run_state.SHIP_FILENAME).write_text(yaml.safe_dump(state), encoding="utf-8")
    found = working_context.places(Source(folder / run_state.FILENAME, "spec", "", "", {}))

    text = " ".join(
        str(machine / part)
        for part in (
            *("linked/a", "code/repo/b", "trees/T-1/c", "slices/s1/d", "scratch/T-1/e", "scratch/T-2/f"),
            *("trees/T-9/x", "code/client/x", "seats/ana-work/x", "people/ana/x", "elsewhere/x"),
        )
    )
    note = "`{}` (only on the first machine)"
    assert working_context.clean(text, found)[0] == " ".join(
        ["a", "b", "c", "d", note.format("e"), note.format("f"), *["(local path)"] * 5]
    )
    ids = "first-session ship-session worker-session ana-work seat-two"
    assert working_context.clean(ids, found)[0] == "(session id) (session id) (session id) (account) (account)"


def test_without_a_config_nothing_can_be_cleaned_so_it_is_an_error(machine, monkeypatch):
    def unresolvable() -> list[accounts.Account]:
        raise accounts.AccountError("row 0 needs a name")

    monkeypatch.setattr(accounts, "workers", unresolvable)
    with pytest.raises(ValueError, match="the places to clean out of the text are not known: row 0"):
        working_context.places(source({}))


# --- The shared fields ----------------------------------------------------------------------------------------------


def test_only_the_named_fields_of_a_run_state_pass():
    given = {**full_run_state("text"), **UNKNOWN}
    made = project(
        source(given, settled={("text", "text"): "agent"}),
        ruled_out=[{"option": "a cron job", "why": "it hid failures", "cost": "unknown"}],
        findings=[{"text": "slow", "link": "https://example.com/1", "path": "unknown"}],
        questions=[{"question": "Who pays?", "options": ["us"], "context": "", "owner": "Ben", "id": "unknown"}],
        draft={"id": "att-1", "filename": "T-1-context-v1-draft.md", "path": "unknown"},
    )
    assert made.fields == {
        "workflow": "spec",
        "state_at": "2026-01-01T07:00:00+00:00",
        "resume": "/sy:spec T-1",
        "goal": "text",
        "next": "text",
        "decisions": [{"decision": "text", "why": "text", "by": "agent", "from": "spec"}],
        "done": [{"item": "text", "evidence": "text"}],
        "open_threads": ["text"],
        "questions": [
            {
                "question": "text",
                "options": [{"label": "text", "description": None}, {"label": "text", "description": "text"}],
                "context": "text",
                "owner": None,
            },
            {
                "question": "Who pays?",
                "options": [{"label": "us", "description": None}],
                "context": None,
                "owner": "Ben",
            },
        ],
        "ruled_out": [{"option": "a cron job", "why": "it hid failures"}],
        "findings": [{"text": "slow", "link": "https://example.com/1"}],
        "ship": None,
        "draft": {"id": "att-1", "filename": "T-1-context-v1-draft.md"},
    }
    assert made.sources == [{"what": "tracker record", "ref": "https://example.com/c/1001"}]
    assert "unknown" not in json.dumps([made.fields, made.sources])
    assert made.left_out == sorted(
        [
            *UNKNOWN,
            *("dont_reread", "repo", "pending_question.header", "pending_question.owner"),
            *("pending_question.options.preview", "ruled_out.cost", "findings.path", "questions.id"),
        ]
    )
    records.draft({"kind": "context", "fields": made.fields, "sources": made.sources}, str)


SHIP_LEFT_OUT = {"worktree", "plan_path", "head_sha", "standards_reviewed_sha", "gate_round_log", "review_effort"}


def test_only_the_named_fields_of_a_ship_state_pass():
    state = yaml.safe_load(SHIP_FIXTURE.read_text(encoding="utf-8"))
    state |= {
        **UNKNOWN,
        "pending_question": {"question": "Merge it?", "options": ["Merge", "Hold"]},
        "pregate_checkpoint_request_text": "bigger buttons",
        "bail": {"id": "T-1-v1-GATE-r2", "verdict": "/tmp/unknown.md"},
        "worker_runs": [{"account": "unknown"}],
    }
    measured = {"pushed_head": SHA, "unpushed_commits": 0, "uncommitted": "no", "unmerged_slices": ["s2"]}
    made = project(source(state, run_state.SHIP_FILENAME), measured=measured)
    assert made.fields == {
        "workflow": "ship",
        "state_at": "2026-01-01T07:00:00+00:00",
        "resume": "/sy:ship T-1",
        "goal": None,
        "next": "GATE was running",
        "decisions": [
            {"decision": "Built inline, no sy:slice delegation.", "why": None, "by": None, "from": "ship"},
            {
                "decision": "skipped; the release image replaces it",
                "why": "plan step 5 image",
                "by": "person",
                "from": "ship",
            },
        ],
        "done": [],
        "open_threads": ["Changes asked for at the pre-gate checkpoint: bigger buttons"],
        "questions": [
            {
                "question": "Merge it?",
                "options": [{"label": "Merge", "description": None}, {"label": "Hold", "description": None}],
                "context": None,
                "owner": None,
            }
        ],
        "ruled_out": [],
        "findings": [],
        "ship": {
            "plan_version": 1,
            "plan_comment": "1000001",
            "branch": "TASK-123/example-fix",
            "pushed_head": SHA,
            "pr": 42,
            "running": "GATE",
            "unpushed_commits": 0,
            "uncommitted": "no",
            "unmerged_slices": ["s2"],
            "unfinished_slices": None,
            "bail": "T-1-v1-GATE-r2",
        },
        "draft": None,
    }
    assert "unknown" not in json.dumps(made.fields)
    assert {*UNKNOWN, *SHIP_LEFT_OUT, "worker_runs"} <= set(made.left_out)
    records.draft({"kind": "context", "fields": made.fields}, str)
    resolved = project(source({**state, "bail_resolved_by": 2}, run_state.SHIP_FILENAME)).fields["ship"]
    assert resolved["bail"] is None, "a later plan answered it"
    assert {resolved[name] for name in measured} == {None}, "what was not measured is not known"


def printed(fields: dict[str, Any]) -> str:
    draft = records.draft({"kind": "context", "fields": fields}, str)
    record = records.new_record(draft, on="T-1", write="w", program="1", for_="Ana", approved_at="")
    return records.compose(record, "x", "").agent_detail


def test_a_ship_says_what_is_built_and_what_is_not_begun():
    slices = [
        {"id": "S1", "status": "integrated", "sha": SHA},
        {"id": "S2", "status": "running", "worktree": "/not/there"},
        {"id": "S3 of bob@example.com", "status": "pending"},
    ]
    state = {"phase_checkpoint": {"slices": slices}, "phase_active": "BUILD"}
    made = project(source(state, run_state.SHIP_FILENAME), measured={"unmerged_slices": []}).fields
    assert made["ship"]["unfinished_slices"] == ["S2", "S3 of (e-mail address)"]
    assert made["ship"]["unmerged_slices"] == []
    assert made["done"] == [{"item": "slice S1", "evidence": SHA}]
    assert made["next"] == "slices not finished: S2, S3 of (e-mail address); BUILD was running"
    text = printed(made)
    assert "- slices not finished: S2; S3 of" in text and "- commits of slices not merged: none" in text
    ended = {"phase_checkpoint": {"slices": slices[:1]}}
    made = project(source(ended, run_state.SHIP_FILENAME)).fields
    assert (made["next"], made["ship"]["unfinished_slices"]) == (None, [])
    review = {"phase_checkpoint": {"pending": [{"root_cause_key": "k", "status": "pending"}], "pushed": SHA}}
    made = project(source(review, run_state.SHIP_FILENAME)).fields
    assert (made["next"], made["ship"]["unfinished_slices"]) == (None, None), "a finding is no slice"


def test_a_ship_decision_that_no_person_is_marked_for_says_so():
    taken: list[Any] = [
        {"choice": "a", "source": "owner_ruling"},
        {"choice": "b", "source": "build"},
        {"choice": "c"},
        "d",
    ]
    taken += [{"choice": "e", "source": ["owner_ruling"]}, {"choice": "f", "source": ""}]
    made = project(source({"accepted_deviations": taken}, run_state.SHIP_FILENAME)).fields
    assert [entry["by"] for entry in made["decisions"]] == ["person", "agent", None, None, "agent", None]
    text = printed(made)
    assert text.count("not marked as a person's decision") == 3
    assert (text.count("settled by a person"), text.count("settled by the agent")) == (1, 2)


def test_every_free_text_of_a_run_is_scrubbed_and_cleaned():
    lists: dict[str, Any] = {
        "ruled_out": [{"option": PRIVATE_TEXT, "why": PRIVATE_TEXT}],
        "findings": [{"text": PRIVATE_TEXT, "link": "file:///home/ana/log.txt"}],
        "questions": [
            {"question": PRIVATE_TEXT, "options": [PRIVATE_TEXT], "context": PRIVATE_TEXT, "owner": "ana@x.io"}
        ],
    }
    ship = {
        "accepted_deviations": [PRIVATE_TEXT, {"choice": PRIVATE_TEXT, "finding": PRIVATE_TEXT}],
        "pending_question": full_run_state(PRIVATE_TEXT)["pending_question"],
        "pregate_checkpoint_request_text": PRIVATE_TEXT,
        "plan_comment_id": "ana@example.com",
        "bail": {"id": "/home/ana/bail"},
        "branch": "/home/ana/x",
    }
    earlier = full_run_state(PRIVATE_TEXT)
    for given, texts, single in (
        (source(full_run_state(PRIVATE_TEXT)), 18, 2),
        (source(ship, run_state.SHIP_FILENAME, earlier=earlier), 19, 5),
    ):
        made = project(given, **lists, measured={"unmerged_slices": [PRIVATE_TEXT]})
        text = json.dumps([made.fields, made.sources], ensure_ascii=False)
        assert leaks(text) == [], given.path.name
        assert text.count(USEFUL[0]) == texts, "each field still says what it said"
        assert made.cleaned == 12 * texts + single, "twelve places in the text, and one in each short field"
        assert leaks(made.human) == []


def test_a_branch_that_cleaning_would_change_is_not_named_at_all():
    made = project(source({"branch": "ana@example.com/fix", "pr": "PR #4"}, run_state.SHIP_FILENAME))
    assert (made.fields["ship"]["branch"], made.fields["ship"]["pr"]) == (None, 4)
    assert "branch" in made.left_out


def test_a_branch_that_holds_an_accounts_name_is_still_named():
    state = {"branch": "ana-work/t-1-x", "pregate_checkpoint_request_text": "ask ana-work"}
    made = project(source(state, run_state.SHIP_FILENAME))
    assert made.fields["ship"]["branch"] == "ana-work/t-1-x" and "branch" not in made.left_out
    assert made.fields["open_threads"] == ["Changes asked for at the pre-gate checkpoint: ask (account)"]


def test_a_tracker_record_that_is_no_address_is_left_out():
    address = "https://example.com/c/1"
    for record, ref in ((address, address), ("#12", None), ("1001", None), ("the note", None)):
        made = project(source({**full_run_state("x"), "tracker_record": record}))
        assert [entry["ref"] for entry in made.sources] == ([ref] if ref else [])
        assert ("tracker_record" in made.left_out) is (ref is None)


def test_a_tracker_record_that_a_record_cannot_name_as_its_source_stops_no_share():
    made = project(source({**full_run_state("x"), "tracker_record": "v3"}))
    assert (made.sources, "tracker_record" in made.left_out) == ([], True)
    given = {"kind": "context", "fields": made.fields, "sources": made.sources}
    assert records.draft(given, str).sources == []


@pytest.mark.parametrize(
    "odd", [None, "", [], {}, 0, 3, "text", ["a"], [1], [None], {"a": 1}, [[]], True, [{"question": []}]]
)
def test_a_state_of_any_shape_gives_fields_that_the_form_takes(odd):
    names = ("accepted_deviations", "bail", "branch", "plan_comment_id", "plan_version", "pr", "phase_active")
    ship = dict.fromkeys((*names, "pending_question", "pregate_checkpoint_request_text"), odd)
    run = {**full_run_state("x"), "decisions": [{"decision": "", "why": "w"}, {"decision": "", "why": ""}], "goal": ""}
    for given in (source(ship, run_state.SHIP_FILENAME), source({**run, "pending_question": odd})):
        made = project(given, ruled_out=[odd], findings=[odd], questions=[odd])
        records.draft({"kind": "context", "fields": made.fields, "sources": made.sources}, str)
        assert made.human
    assert made.fields["decisions"] == [{"decision": "not recorded", "why": "w", "by": None, "from": "spec"}]


def test_a_text_that_names_the_ship_metrics_schema_can_still_be_shared():
    made = project(source(full_run_state("see shipyard.ship_metrics.v1 here"))).fields
    assert made["goal"] == "see the ship metrics log here"


# --- Measuring ------------------------------------------------------------------------------------------------------


def _git(cwd: Path, *arguments: str) -> str:
    who = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "-c", "init.defaultBranch=main"]
    done = subprocess.run(["git", *who, *arguments], cwd=cwd, check=True, capture_output=True, text=True)
    return done.stdout.strip()


def _commit(tree: Path, name: str) -> str:
    (tree / name).write_text(name, encoding="utf-8")
    _git(tree, "add", name)
    _git(tree, "commit", "-q", "-m", name)
    return _git(tree, "rev-parse", "HEAD")


@pytest.fixture
def run(tmp_path) -> dict[str, Any]:
    """A ship run whose branch is pushed, with two commits on top that are not."""
    origin, tree = tmp_path / "origin.git", tmp_path / "tree"
    _git(tmp_path, "init", "-q", "--bare", str(origin))
    _git(tmp_path, "init", "-q", str(tree))
    base = _commit(tree, "base")
    _git(tree, "remote", "add", "origin", str(origin))
    _git(tree, "checkout", "-q", "-b", "T-1/x")
    pushed = _commit(tree, "one")
    _git(tree, "push", "-q", "origin", "T-1/x")
    _commit(tree, "two")
    _commit(tree, "three")
    state = {"worktree": str(tree), "branch": "T-1/x", "ship_base_sha": base, "phase_checkpoint": None}
    return {"state": state, "tree": tree, "pushed": pushed}


def test_unpushed_and_uncommitted_work_is_counted(run):
    expected = {"pushed_head": run["pushed"], "unpushed_commits": 2, "uncommitted": "no", "unmerged_slices": []}
    assert working_context.measure(run["state"]) == expected
    (run["tree"] / "new").write_text("x", encoding="utf-8")
    assert working_context.measure(run["state"]) == {**expected, "uncommitted": "yes"}


def test_a_branch_that_was_never_pushed_has_all_its_commits_unpushed(run):
    _git(run["tree"], "update-ref", "-d", "refs/remotes/origin/T-1/x")
    found = working_context.measure(run["state"])
    assert (found["pushed_head"], found["unpushed_commits"]) == (None, 3)
    without = working_context.measure({**run["state"], "ship_base_sha": None})
    assert (without["pushed_head"], without["unpushed_commits"]) == (None, None)


def test_the_slices_that_are_not_on_the_branch_are_named(run, tmp_path):
    tree = run["tree"]
    entries: dict[str, dict[str, Any]] = {}
    for name in ("ahead", "merged", "dirty", "gone"):
        path = tmp_path / name
        _git(tree, "worktree", "add", "-q", "-b", f"slice/{name}", str(path))
        entries[name] = {"id": name, "worktree": str(path), "branch": f"slice/{name}", "status": "committed"}
    _commit(tmp_path / "ahead", "ahead")
    _commit(tmp_path / "gone", "gone")
    _git(tree, "worktree", "remove", str(tmp_path / "gone"))
    listed = [
        *(entries["ahead"], entries["merged"], entries["gone"]),
        {"id": "done", "status": "integrated", "worktree": "/not/there"},
        {"id": "later", "status": "pending"},
        {"id": "lost", "status": "committed"},
        {"id": "inline", "status": "committed", "sha": run["pushed"]},
    ]
    by_name = {entry["id"]: {key: value for key, value in entry.items() if key != "id"} for entry in listed}
    for checkpoint in (listed, {"slices": listed}, {"slices": by_name, "next": "s3"}, by_name):
        found = working_context.measure({**run["state"], "phase_checkpoint": checkpoint})
        assert found["unmerged_slices"] == ["ahead", "gone", "lost"], checkpoint
        assert found["uncommitted"] is None, "a worktree that is gone cannot be asked"
    (tmp_path / "dirty" / "new").write_text("x", encoding="utf-8")
    found = working_context.measure({**run["state"], "phase_checkpoint": [entries["dirty"]]})
    assert (found["uncommitted"], found["unmerged_slices"]) == ("yes", [])


@pytest.mark.parametrize(
    "checkpoint", ["Round 2 dispositioned", {"pushed": "c1"}, {"slices": "s2 is open"}, ["s1"], {"status": "x"}]
)
def test_a_checkpoint_that_lists_no_slices_leaves_them_unknown(run, checkpoint):
    found = working_context.measure({**run["state"], "phase_checkpoint": checkpoint})
    assert (found["unmerged_slices"], found["uncommitted"], found["unpushed_commits"]) == (None, "no", 2)


NOTHING = dict.fromkeys(("pushed_head", "unpushed_commits", "uncommitted", "unmerged_slices"))


@pytest.mark.parametrize(
    "change",
    [
        {"worktree": "/not/there"},
        {"worktree": None},
        {"worktree": "."},
        {"worktree": ["x"]},
        {"worktree": "a\x00b"},
        {"branch": None, "ship_base_sha": "--all", "worktree": "/"},
    ],
)
def test_what_cannot_be_measured_is_none_and_never_an_error(run, monkeypatch, change):
    monkeypatch.chdir(run["tree"])  # a relative path must not mean the checkout that the server runs in
    found = working_context.measure({**run["state"], "phase_checkpoint": "prose", **change})
    assert found == NOTHING


def test_measuring_takes_no_lock_and_ends_in_time(run, monkeypatch):
    calls: list[tuple[list[str], float]] = []
    real: Callable[..., Any] = subprocess.run

    def recorded(command: list[str], **more: Any) -> Any:
        calls.append((command, more["timeout"]))
        return real(command, **more)

    monkeypatch.setattr(working_context.subprocess, "run", recorded)
    working_context.measure(run["state"])
    assert calls and all(command[:2] == ["git", "--no-optional-locks"] for command, _ in calls)
    assert all(0 < limit <= working_context.MEASURE_SECONDS for _, limit in calls)

    def slow(command: list[str], **more: Any) -> Any:
        raise subprocess.TimeoutExpired(command, more["timeout"])

    monkeypatch.setattr(working_context.subprocess, "run", slow)
    assert working_context.measure({**run["state"], "phase_checkpoint": "prose"}) == NOTHING
    calls.clear()
    monkeypatch.setattr(working_context.subprocess, "run", recorded)
    monkeypatch.setattr(working_context, "MEASURE_SECONDS", 0.0)
    assert working_context.measure({**run["state"], "phase_checkpoint": "prose"}) == NOTHING and calls == []


def test_a_commit_in_the_same_checkout_never_meets_a_lock_of_the_measuring(run):
    """A plain status refreshes a stale index, for which it takes the lock that a commit needs."""
    index = run["tree"] / ".git" / "index"
    os.utime(run["tree"] / "one", (1, 1))
    before = index.read_bytes()
    assert working_context.measure(run["state"])["uncommitted"] == "no"
    assert index.read_bytes() == before
