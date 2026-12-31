"""The comments of a finished run, a spike, a report and an MVP: what each later step reads in them, both flavours."""

from __future__ import annotations

import json
from typing import Any

import pytest

from sy_tools import server
from sy_tools.tests.tracker.test_stand_in import StandIn, new_ticket, stand_in, use_config

SHA = "5e1f0c9d2b7a4836a1c0e9f8d7b6a5c4d3e2f1a0"

both_flavours = pytest.mark.parametrize("flavour", ["rich", "markdown"])
pytestmark = pytest.mark.anyio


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


# ---- the form of release 1.64.0, whose skills write the text and whose readers are sessions ------------------------

LEDGER = f"""```text
change: hold
rules:
- Answers come from the live index.
decisions:
- Drop the export: nobody asked for it
deploys:
- target: the test site; sha: {SHA}; version_check: ok; smoke: pass 12/12
hold: the test site; since: 2026-01-02; side_effect: its users see the new page
bugs:
- PROJ-9: the list is empty on a phone
harvest: none
read_on_resume: none
```"""

TODAY: dict[str, tuple[str, str, list[str]]] = {
    "# Ship retrospective": (
        "Approach: spec\n\nShipped as planned. The plan missed the second reader.",
        f"- PR: https://example.com/o/r/pull/7\n- coverage: `{SHA}`\n- CI: green",
        ["\n\nApproach: spec\n\n", "The plan missed the second reader.", "https://example.com/o/r/pull/7", SHA],
    ),
    "# Spike verdict": (
        "The queue wins.\n\n- recommendation: start `/sy:plan`",
        "- gain: 4x\n- artifact: `scratch/queue/README.md`",
        ["recommendation: start `/sy:plan`", "artifact: `scratch/queue/README.md`"],
    ),
    "# MVP brief": (
        "- scope: a search page\n- smoke command: `make smoke`",
        "- version check: `curl /version`",
        ["scope: a search page", "smoke command: `make smoke`", "version check: `curl /version`"],
    ),
    "# MVP ledger": (
        "The test site is held.",
        LEDGER,
        ["change: hold\n", "- Answers come from the live index.\n", "hold: the test site;", "harvest: none"],
    ),
    "# MVP reference": (
        "Approach: mvp\n\nPort by hand from the reference.",
        f"- branch: `PROJ-1/search`\n- reference SHA: `{SHA}`\n- shortcuts: none",
        ["\n\nApproach: mvp\n\n", "`PROJ-1/search`", f"`{SHA}`", "shortcuts: none"],
    ),
    "# MVP coverage manifest": (
        "Two Tasks own the reference.",
        "- `app/search.py`: PROJ-2\n- `demo/`: `do not port`, a fake index",
        ["`app/search.py`: PROJ-2", "`demo/`: `do not port`, a fake index"],
    ),
}
"""Under each heading, what 1.64.0's skills tell an agent to give `post-comment`, and what a later step takes."""

NEWER = '```json\n{"schema": "shipyard.record.v1", "kind": "later", "body": {"change": "rule"}}\n```'
"""The block of a comment that a newer Shipyard wrote."""


def todays(heading: str) -> str:
    human, detail, _ = TODAY[heading]
    return server._two_part("human", f"{heading}\n\n{human}", detail)


async def read_by(issue: str, heading: str) -> str:
    """The one comment that a step which looks for `heading` gets."""
    (comment,) = (await server.get_issue(issue, heading))["comments"]
    return comment["body"]


@both_flavours
@pytest.mark.parametrize("heading", TODAY)
async def test_a_later_step_finds_each_comment_of_the_last_release_by_its_heading_and_whole(held, heading):
    issue = await new_ticket(held)
    human, detail, parts = TODAY[heading]
    await server.post_comment(issue, f"{heading}\n\n{human}", detail)
    await server.post_comment(issue, "A note.", "Nothing more.")

    body = await read_by(issue, heading)

    assert body.startswith(f"{heading}\n\n")
    assert [part for part in parts if part not in body] == [], body
    assert server._agent_half(body).splitlines()[0] == detail.splitlines()[0]


@both_flavours
@pytest.mark.parametrize("heading", TODAY)
async def test_the_comment_a_later_step_gets_is_the_newest_whatever_wrote_it(held, heading):
    issue = await new_ticket(held)
    newer = server._two_part("human", f"{heading}\n\nWith data.", NEWER)
    await held.post_comment(issue, newer)
    assert json.loads((await read_by(issue, heading)).split("```json\n")[1].split("\n```")[0])["kind"] == "later"

    await held.post_comment(issue, todays(heading))
    assert "With data." not in await read_by(issue, heading), "a comment of the last release counts as the newest"

    await held.post_comment(issue, newer)
    assert "With data." in await read_by(issue, heading)


def first_ledger() -> dict[str, Any]:
    """Every field of an analysis run's first entry."""
    lists = ("record_extras", "decisions", "assumptions", "artifacts", "data", "checks")
    return {
        "version": 1,
        "rigour": "quick",
        "phase": "INTAKE",
        "sign_off": "none",
        "comment_mode": "live",
        "layers": {},
        "brief": "Do the sensors read high?",
        "style_contract": None,
        "head": None,
        **{name: [] for name in lists},
    }


@both_flavours
@pytest.mark.parametrize("at", ["above", "below"])
async def test_a_report_ledger_is_read_beside_a_block_of_another_shape(held, at):
    issue = await new_ticket(held)
    await server.report_ledger(issue, "The brief.", {**first_ledger(), "decisions": [{"decision": "a", "why": "b"}]})
    (body,) = [comment["body"] for comment in (await held.read_comments(issue))["comments"]]
    own = body[body.index("```json\n") : body.rindex("\n```") + 4]
    beside = f"{NEWER}\n\n{own}" if at == "above" else f"{own}\n\n{NEWER}"
    await held.post_comment(issue, body.replace(own, beside))

    await server.report_ledger(issue, "The plan.", {"phase": "PLAN"})

    assert '"decision": "a"' in await read_by(issue, "# Report ledger")
    # That entry has no block of another shape, as the last release writes none: it is the newest all the same.
    result = await server.report_ledger(issue, "Building.", {"phase": "BUILD", "layers": {"bias": 1}})
    assert result["phase"] == "BUILD"
    assert '"decision": "a"' in await read_by(issue, "# Report ledger")
