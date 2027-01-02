"""Release 1.64.0 and this checkout on one ticket: what the one writes, the other reads.

`fixtures/records/` holds the comments of both, and the plan files that 1.64.0's own `plan_file` made of them. The
tests marked `release` run that code again, from a checkout of tag `sy--v1.64.0`.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any

import pytest

from sy_tools import config, context_share, records, server, working_context
from sy_tools.tests.test_records import SPEC
from sy_tools.tests.test_server import (
    BAIL_AGENT,
    BAIL_HUMAN,
    BAIL_ID,
    BAIL_RECORD,
    SHIP_PLAN_AGENT,
    SHIP_PLAN_HUMAN,
    bail_record,
    resolves_bail_lines,
    written_half,
)
from sy_tools.tests.tracker.test_record_save import answer, ids, review, save, spec
from sy_tools.tests.tracker.test_stand_in import StandIn, new_ticket, stand_in, use_config

PLUGIN_ROOT = Path(__file__).resolve().parents[3]
FIXTURES = PLUGIN_ROOT / "sy_tools" / "tests" / "fixtures" / "records"
RELEASE = Path(os.environ.get("SHIPYARD_1_64_0") or PLUGIN_ROOT.parent / "sy-1640")
"""A checkout of release 1.64.0: named by the variable, or beside this one."""

both_flavours = pytest.mark.parametrize("flavour", ["rich", "markdown"])
release = pytest.mark.skipif(
    not (RELEASE / "sy_tools" / "server.py").is_file(),
    reason="no checkout of release 1.64.0: name one in SHIPYARD_1_64_0",
)
pytestmark = pytest.mark.anyio

RUN = """
import asyncio, json, sys
from pathlib import Path
from sy_tools import server

given = json.load(sys.stdin)
assert Path(server.__file__).is_relative_to(Path.cwd()), server.__file__
version = json.loads(Path(".claude-plugin/plugin.json").read_text())["version"]
assert version == "1.64.0", version
sent = {}

class Adapter:
    body_limit = 65_536

    async def get_issue(self, issue):
        return given["read"]

    async def post_comment(self, issue, body):
        sent["body"] = body
        return {"id": issue, "comment_id": "1", "url": ""}

server.tracker.adapter = lambda: Adapter()
if "read" in given:
    print(json.dumps(asyncio.run(server.plan_file(given["issue"]))))
else:
    asyncio.run(server.post_comment("PROJ-1", given["human"], given["agent_detail"]))
    print(json.dumps(sent))
"""


def by_the_release(**given: Any) -> dict[str, Any]:
    """What release 1.64.0's own `plan_file` answers to a read, or the body its `post-comment` sends."""
    done = subprocess.run(
        [sys.executable, "-c", RUN], cwd=RELEASE, input=json.dumps(given), capture_output=True, text=True, timeout=60
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


STORED: dict[str, dict[str, Any]] = {
    "spec": {},
    "spec-with-answers": {"answers": [answer("10002", "F1", by="agent"), answer("10002", "F2", "kept")]},
}
"""Each stored comment of this checkout, by its file, and the fields it has beside those of `golden_spec`."""


def golden_spec(**more: Any) -> str:
    """The comment this checkout makes of one fixed plan."""
    fields = {**SPEC, "resolves_bail": BAIL_ID, **more}
    given = {"kind": "spec", "fields": fields, "base_version": 4, "approved_by": "Ana"}
    record = records.new_record(
        records.draft(given, lambda text: text),
        on="PROJ-12",
        write="0123456789abcdef0123456789abcdef",
        program="1.65.0",
        for_="Ana",
        approved_at="2026-01-02T03:04:05+00:00",
        replaces=[{"version": 4, "comment": "10004"}],
    )
    return server._two_part("human", *records.compose(record, "Why this way.", "## Changes\n\n1. Edit `app.py`."))


def thread(*bodies: str) -> dict[str, Any]:
    comments = [
        {"id": f"c{n}", "author": "Ana", "created": f"2026-01-0{n}", "body": body} for n, body in enumerate(bodies, 1)
    ]
    return {"id": "PROJ-12", "ref": "PROJ-12", "comments": comments, "comments_truncated": False}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def held(tmp_path, monkeypatch, flavour: str) -> StandIn:
    use_config(monkeypatch, tmp_path, flavour)
    made = stand_in(tmp_path / "state", flavour, "First Person")
    monkeypatch.setattr(server.tracker, "adapter", lambda: made)
    return made


def answer_with(monkeypatch: pytest.MonkeyPatch, held: StandIn, read: dict[str, Any]) -> None:
    async def get_issue(issue: str) -> dict[str, Any]:
        return read

    monkeypatch.setattr(held, "get_issue", get_issue)


@both_flavours
async def test_a_plan_of_release_1_64_0_gives_the_same_file_as_that_release_made(held, flavour, monkeypatch):
    body = held.as_read(fixture("plan-by-1.64.0.md"))
    answer_with(monkeypatch, held, thread(body))

    read = await server.plan_file("PROJ-12")

    assert (read["comment_id"], read["version"]) == ("c1", 4)
    assert not {"state", "fields", "approved", "warnings"} & set(read), read
    assert Path(read["path"]).read_text(encoding="utf-8") == fixture(f"plan-by-1.64.0.read-by-1.64.0.{flavour}.md")


@both_flavours
async def test_a_bail_of_release_1_64_0_still_holds_its_yaml(held):
    body = held.as_read(fixture("bail-by-1.64.0.md"))
    assert bail_record(body) == BAIL_RECORD
    found = records.parse(body)
    assert found and (found.kind, found.name, found.state, found.warning) == ("bail", BAIL_ID, "old", None)


@both_flavours
@pytest.mark.parametrize("name", STORED)
async def test_a_new_plan_has_the_shape_that_release_1_64_0_was_seen_to_read(held, flavour, monkeypatch, name):
    """The stored file is that release's own answer to the stored comment; `release` below makes it again."""
    comment, seen = fixture(f"{name}.md"), fixture(f"{name}.read-by-1.64.0.{flavour}.md")
    assert golden_spec(**STORED[name]) == comment, (
        "the comment changed: run 1.64.0's plan_file on it, and store both again"
    )
    answer_with(monkeypatch, held, thread(held.as_read(comment)))

    read = await server.plan_file("PROJ-12")

    text, _, data = seen.partition("\n\n")[2].partition("\n\n```json\n")
    assert written_half(read["path"]) == text + "\n"
    assert json.loads(data.rpartition("\n```")[0])["schema"] == "shipyard.record.v1"
    for label in (
        "- plan base: `PLAN_BASE_SHA` `",
        f"- resolves bail: `{BAIL_ID}`\n",
        "- carried fixes: F1, `F_2`\n",
        "- standards exceptions: none\n",
        "- docs requiring updates: docs/usage.md; ",
        "- visual-debug obligations: none\n",
        "- pre-gate checkpoint: draft PR\n",
        "- reviewer orientation: ",
        "- reference: `mvp/fast_path@",
        "\nverification obligations:\n",
        "\ntests and acceptance criteria:\n",
        "\n\nApproach: spec\n\n/sy:ship PROJ-12\n\nSTART cheap / BUILD standard / GATE standard / effort high",
        *(["\n- comment 10002, F2 (kept, by a person): see step 2"] if STORED[name] else []),
    ):
        assert label in text, label


@release
@both_flavours
async def test_release_1_64_0_itself_still_writes_and_reads_the_stored_comments(held, flavour):
    assert by_the_release(human=SHIP_PLAN_HUMAN, agent_detail=SHIP_PLAN_AGENT)["body"] == fixture("plan-by-1.64.0.md")
    assert by_the_release(human=BAIL_HUMAN, agent_detail=BAIL_AGENT)["body"] == fixture("bail-by-1.64.0.md")
    for name in ("plan-by-1.64.0", *STORED):
        read = by_the_release(issue="PROJ-12", read=thread(held.as_read(fixture(f"{name}.md"))))
        assert Path(read["path"]).read_text(encoding="utf-8") == fixture(f"{name}.read-by-1.64.0.{flavour}.md")


@release
@both_flavours
async def test_release_1_64_0_reads_a_plan_this_checkout_saved(held):
    """The whole way: `post-comment` with a record here, then `get-issue`'s own answer to that release."""
    issue = await new_ticket(held)
    given = {"kind": "spec", "fields": {**SPEC, "resolves_bail": BAIL_ID}, "approved_by": "Ana"}
    printed = {**BAIL_RECORD, "owner_options": ["keep `pin_id`"]}
    lists = {
        "findings": [{"id": "F2", "root_cause_key": "wrong_field_name"}],
        "pending_fixes": [printed["pending_fixes"]],
        "verdict": [printed["verdict"]],
    }
    bail = {"kind": "bail", "fields": {**printed, **lists}}
    await server.post_comment(issue, "Why.", "## Changes\n\n1. Edit `app.py`.", bail)
    assert (await server.post_comment(issue, "Why.", "## Changes\n\n1. Edit `app.py`.", given))["state"] == "checked"
    here = await server.plan_file(issue)

    there = by_the_release(issue=issue, read=await held.get_issue(issue))

    assert (there["comment_id"], there["version"]) == (here["comment_id"], here["version"])
    assert resolves_bail_lines(there["path"])[0] == f"- resolves bail: `{BAIL_ID}`"
    old = bail_record(next(c["body"] for c in (await held.get_issue(issue))["comments"] if "Bail" in c["body"]))
    assert old == printed


@release
@both_flavours
async def test_release_1_64_0_reads_a_plan_that_answers_a_review(held):
    """That release knows no review: it passes the comment by, and reads the plan's text, answers included."""
    issue = await new_ticket(held)
    plan = await save(issue, spec(docs=[]))
    await save(issue, review(plan["comment_id"]), "One gap.", "", by=held.as_user("Ben"))
    (comment,) = await ids(held, issue, "Ben")
    answers = [answer(comment, "F1"), answer(comment, "F2", "kept")]
    await save(issue, spec(1, resolves_bail=BAIL_ID, answers=answers))
    here = await server.plan_file(issue)

    there = by_the_release(issue=issue, read=await held.get_issue(issue))

    assert (there["comment_id"], there["version"]) == (here["comment_id"], here["version"]) == (here["comment_id"], 2)
    text = Path(there["path"]).read_text(encoding="utf-8")
    assert resolves_bail_lines(there["path"])[0] == f"- resolves bail: `{BAIL_ID}`"
    assert ", F2 (kept, by a person): see step 2" in text


@release
@both_flavours
@pytest.mark.parametrize("first", ["- I1: no row is lost", "1. Edit `app.py`."])
async def test_release_1_64_0_reads_a_list_of_the_agents_own_apart_from_the_printed_one(held, first):
    issue = await new_ticket(held)
    given = {"kind": "spec", "fields": SPEC, "approved_by": "Ana"}
    await server.post_comment(issue, "Why.", f"{first}\n\nMore.", given)

    there = by_the_release(issue=issue, read=await held.get_issue(issue))

    assert f"\n\nIn the agent's own words:\n\n{first}\n" in Path(there["path"]).read_text(encoding="utf-8")
    assert (await server.plan_file(issue))["state"] == "checked"


@release
@both_flavours
async def test_a_plan_that_release_1_64_0_writes_from_a_checked_one_gives_no_fields(held):
    """An agent on that release copies the whole half of v1 into v2, its data included."""
    issue = await new_ticket(held)
    given = {"kind": "spec", "fields": SPEC, "approved_by": "Ana"}
    await server.post_comment(issue, "Why.", "## Changes\n\n1. Edit `app.py`.", given)
    half = server._agent_half((await held.read_comments(issue))["comments"][0]["body"])
    body = by_the_release(human="# Execution Plan v2\n\nSupersedes: v1\n\nWhy.", agent_detail=half)["body"]
    await held.post_comment(issue, body)

    plan = await server.plan_file(issue)

    assert (plan["version"], plan["state"]) == (2, "copied") and not {"fields", "approved"} & set(plan)
    assert any("under the heading of v2" in warning for warning in plan["warnings"]), plan


@release
@both_flavours
async def test_release_1_64_0_ships_the_plan_of_a_ticket_with_a_working_context(held):
    """What the release's own `plan_file` makes of the ticket is the same before and after a run was shared on it."""
    issue = await new_ticket(held)
    given = {"kind": "spec", "fields": {**SPEC, "resolves_bail": None}, "approved_by": "Ana"}
    await server.post_comment(issue, "Why.", "## Changes\n\n1. Edit `app.py`.", given)
    before = by_the_release(issue=issue, read=await held.get_issue(issue))
    text = Path(before["path"]).read_text(encoding="utf-8")
    server.run_state(issue, {"workflow": "spec", "resume_command": f"/sy:spec {issue}", "next": "ask"})
    assert (await server.share_context(issue, "spec"))["shared"] is True
    read = await held.get_issue(issue)
    assert len(read["comments"]) == 2

    after = by_the_release(issue=issue, read=read)

    assert after == before and Path(after["path"]).read_text(encoding="utf-8") == text


STATES = """
import json, sys
from pathlib import Path
from sy_tools import config, run_state

folder, ticket = Path(sys.argv[1]), sys.argv[2]
assert Path(run_state.__file__).is_relative_to(Path.cwd()), run_state.__file__
config.repo_name = lambda *_: "repo"
read = {name: run_state.load(folder / name) for name in (run_state.FILENAME, run_state.SHIP_FILENAME)}
run_state.write(folder, ticket, {"next": "from the release", "decisions": [{"decision": "later", "why": "x"}]})
print(json.dumps(read))
"""


@release
async def test_release_1_64_0_opens_and_writes_every_state_this_checkout_wrote(tmp_path, monkeypatch):
    monkeypatch.setattr(server.config, "scratch_dir", lambda ticket: tmp_path)
    decided = [{"decision": "a queue", "why": "load", "by": "person"}, {"decision": "no table", "why": "speed"}]
    base = {"workflow": "spec", "resume_command": "/sy:spec PROJ-1", "next": "ask"}
    question = [{"question": "Which?", "options": ["a"], "context": "step 3"}]
    server.run_state("PROJ-1", {**base, "decisions": decided, "pending_question": question})
    (tmp_path / "ship-state.yaml").write_text("task: PROJ-1\n", encoding="utf-8")
    server.ship_state_update(task="PROJ-1", fields={"pr": 4, "pending_question": question})
    # What a share leaves beside the state files is not taken for one.
    (tmp_path / context_share.FOLDER).mkdir()
    (tmp_path / context_share.NOTES).write_text(context_share.Notes().model_dump_json(), encoding="utf-8")
    mine = server.run_state("PROJ-1")["state"]

    done = subprocess.run(
        [sys.executable, "-c", STATES, str(tmp_path), "PROJ-1"], cwd=RELEASE, capture_output=True, text=True, timeout=60
    )

    assert done.returncode == 0, done.stderr
    read = json.loads(done.stdout)
    assert read == {"run-state.json": mine, "ship-state.yaml": {"task": "PROJ-1", "pr": "4"}}
    assert mine["decisions"][0] == {"decision": "a queue", "why": "load"}
    found = working_context.choose(tmp_path, "spec", config.Repository("repo"))
    assert found.settled == {("a queue", "load"): "person"}, "a write by the release does not lose who settled it"
    assert [entry["decision"] for entry in found.state["decisions"]] == ["a queue", "no table", "later"]
