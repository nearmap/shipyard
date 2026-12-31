"""The report ledger on a ticket: what each later step reads in it, and release 1.64.0 and this checkout in turns."""

from __future__ import annotations

import json
import subprocess
import sys
from typing import Any

import pytest

from sy_tools import records, server
from sy_tools.tests.tracker.test_mixed_versions import RELEASE, release
from sy_tools.tests.tracker.test_stand_in import StandIn, new_ticket, stand_in, use_config

both_flavours = pytest.mark.parametrize("flavour", ["rich", "markdown"])
pytestmark = pytest.mark.anyio

FIRST: dict[str, Any] = {
    "version": 1,
    "rigour": "quick",
    "phase": "INTAKE",
    "sign_off": "none",
    "comment_mode": "live",
    "layers": {},
    "brief": "Do the *sensors* read high?\n\n```\n</details>\n```",
    "style_contract": None,
    "record_extras": ["buying advice"],
    "decisions": [{"decision": "drop site 4", "why": "no reference value"}],
    "assumptions": [{"assumption": "means are per site", "question": "Q1", "answer": None}],
    "artifacts": [{"name": "draft", "url": "https://example.com/a", "version": "v1"}],
    "data": [{"path": "data/readings.csv", "rows": 720, "sha256": "a" * 64}],
    "checks": [{"check": "claims", "verdict": "PASS"}],
    "head": None,
}
"""Every field of a run's first entry. The block that holds them has these keys and `schema`, and no other."""


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def held(tmp_path, monkeypatch, flavour: str) -> StandIn:
    """An empty tracker of the test's flavour, which the server's tools use, with the config that fits it."""
    use_config(monkeypatch, tmp_path, flavour)
    made = stand_in(tmp_path / "state", flavour, "First Person")
    monkeypatch.setattr(server.tracker, "adapter", lambda: made)
    return made


async def thread(held: StandIn, issue: str) -> list[dict[str, Any]]:
    return (await held.read_comments(issue))["comments"]


def state_in(body: str) -> dict[str, Any]:
    """The run's state in an entry, cut out by its fences alone rather than by the tool's own reader."""
    found = [json.loads(part.split("\n```")[0]) for part in body.split("```json\n")[1:]]
    (state,) = [block for block in found if block["schema"] == "shipyard.report_ledger.v1"]
    return state


async def newest(issue: str) -> str:
    """The one comment that the report skill, a re-plan and the tracker contract look for."""
    (comment,) = (await server.get_issue(issue, "# Report ledger"))["comments"]
    return comment["body"]


def decided(name: str) -> dict[str, str]:
    return {"decision": name, "why": f"because of {name}"}


# ---- what a later step reads ---------------------------------------------------------------------------------------


@both_flavours
async def test_the_newest_entry_gives_a_later_step_the_whole_state_and_the_words_for_the_person(held):
    issue = await new_ticket(held)
    await server.report_ledger(issue, "The brief.", FIRST)
    await held.post_comment(issue, "## Report ledger looks good\n\nA person's note.")

    body = await newest(issue)

    assert body.startswith("# Report ledger\n\nThe brief.\n\n<details>")
    assert state_in(body) == {"schema": "shipyard.report_ledger.v1", **FIRST}
    assert list(state_in(body)) == ["schema", *FIRST], "not one key more or less, and in this order"
    assert state_in(server._agent_half(body)) == state_in(body)


@both_flavours
async def test_a_released_report_says_so_in_the_words_the_tracker_contract_looks_for(held):
    issue = await new_ticket(held)
    await server.report_ledger(issue, "The brief.", FIRST)
    for phase in ("PLAN", "BUILD", "HANDOVER"):
        await server.report_ledger(issue, f"To {phase}.", {"phase": phase})
        assert '"sign_off": "awaited"' not in await newest(issue)

    result = await server.report_ledger(issue, "Released.", {"sign_off": "awaited"})

    assert '"sign_off": "awaited"' in await newest(issue)
    assert (result["version"], result["phase"], result["layers"], result["sign_off"]) == (1, "HANDOVER", {}, "awaited")


# ---- release 1.64.0 on the same ticket -----------------------------------------------------------------------------

RUN = """
import asyncio, json, sys
from pathlib import Path
from sy_tools import server, tracker

given = json.load(sys.stdin)
assert Path(server.__file__).is_relative_to(Path.cwd()), server.__file__
assert json.loads(Path(".claude-plugin/plugin.json").read_text())["version"] == "1.64.0"
sent = []

class Adapter:
    body_limit = 30_000

    async def get_issue(self, issue, latest_comment_heading):
        return {"comments_truncated": False, **tracker.latest_comment(given["newest_first"], latest_comment_heading)}

    async def post_comment(self, issue, body):
        sent.append(body)
        return {"id": issue, "comment_id": "1", "url": ""}

server.tracker.adapter = lambda: Adapter()
answer = asyncio.run(server.report_ledger("PROJ-1", given["human"], given["fields"]))
print(json.dumps({"body": sent[0], "answer": answer}))
"""


async def read_and_made_by_the_release(held: StandIn, issue: str, human: str, fields: dict[str, Any]) -> str:
    """The entry that release 1.64.0's own `report-ledger` makes of the ticket as it is now."""
    read = await thread(held, issue)
    done = subprocess.run(
        [sys.executable, "-c", RUN],
        cwd=RELEASE,
        input=json.dumps({"newest_first": read[::-1], "human": human, "fields": fields}),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)["body"]


async def by_the_release(held: StandIn, issue: str, human: str, fields: dict[str, Any]) -> None:
    theirs = held.as_user("Second Person")
    await theirs.post_comment(issue, await read_and_made_by_the_release(held, issue, human, fields))


@release
@both_flavours
@pytest.mark.parametrize("release_first", [True, False], ids=["1.64.0 first", "this one first"])
async def test_the_two_releases_take_turns_on_one_ledger_and_nothing_is_lost(held, release_first):
    issue = await new_ticket(held)
    turns: list[dict[str, Any]] = [
        FIRST,
        {"phase": "PLAN", "decisions": [decided("two")], "style_contract": "docs/style.md"},
        {"phase": "BUILD", "decisions": [decided("three")], "layers": {"bias": 1}},
        {"decisions": [decided("four")], "layers": {"bias": 2}, "head": "abc1234"},
        {"phase": "HANDOVER", "decisions": [decided("five")], "sign_off": "awaited"},
    ]
    for turn, fields in enumerate(turns):
        if (turn % 2 == 0) == release_first:
            await by_the_release(held, issue, f"Entry {turn}.", fields)
        else:
            await server.report_ledger(issue, f"Entry {turn}.", fields)

    assert state_in(await newest(issue)) == {
        "schema": "shipyard.report_ledger.v1",
        **FIRST,
        "phase": "HANDOVER",
        "sign_off": "awaited",
        "layers": {"bias": 2},
        "style_contract": "docs/style.md",
        "head": "abc1234",
        "decisions": [*FIRST["decisions"], *map(decided, ("two", "three", "four", "five"))],
    }
    authors = [comment["author"] for comment in await thread(held, issue)]
    assert authors.count("Second Person") == (3 if release_first else 2) and len(authors) == 5


@release
@both_flavours
async def test_an_entry_of_the_last_release_is_read_with_no_warning(held):
    issue = await new_ticket(held)
    await by_the_release(held, issue, "The brief.", FIRST)

    (comment,) = await thread(held, issue)
    read = records.parse(comment["body"])

    assert read and (read.kind, read.state, read.warning) == ("report", "old", None)
    assert "records" not in await server.get_issue(issue)
    assert "warnings" not in await server.report_ledger(issue, "The plan.", {"phase": "PLAN"})
