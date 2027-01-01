"""The `report-ledger` tool over a fake thread: what it merges, what it refuses, and what a refusal leaves behind."""

from __future__ import annotations

import json
from typing import Any

import pytest

from sy_tools import server
from sy_tools.tracker import TrackerError

FIRST: dict[str, Any] = {
    "version": 1,
    "rigour": "quick",
    "phase": "INTAKE",
    "sign_off": "none",
    "comment_mode": "live",
    "layers": {},
    "brief": 'Do "gamma" sensors read high?\n\n```\n</details> *a_b* <!-- c -->\n```\n\nPath C:\\data — naïve.',
    "style_contract": None,
    "record_extras": ["buying advice"],
    "decisions": [{"decision": "drop site 4", "why": "no reference value"}],
    "assumptions": [{"assumption": "means are per site", "question": "Q1", "answer": None}],
    "artifacts": [{"name": "draft", "url": "https://example.invalid/a", "version": "v1"}],
    "data": [{"path": "data/readings.csv", "rows": 720, "sha256": "a" * 64}],
    "checks": [],
    "head": None,
}
TEXT_ENTRY = "# Report ledger\n\nReleased.\n\n```text\nversion: 1\nphase: BUILD\n```"
SECRET_VAR = "SY_TEST_LEDGER_TOKEN"


class Thread:
    """A tracker holding one issue's comments; `failing` makes the next post fail."""

    body_limit = 30_000

    def __init__(self, *bodies: str) -> None:
        self.bodies = list(bodies)
        self.failing = False
        self.truncated = False

    async def read_comments(self, issue: str) -> dict:
        comments = [{"id": str(i), "url": f"#{i}", "author": "Ana", "body": body} for i, body in enumerate(self.bodies)]
        return {"issue": issue, "comments": comments, "comments_truncated": self.truncated}

    def as_read(self, body: str) -> str:
        return body

    async def post_comment(self, issue: str, body: str) -> dict:
        if self.failing:
            raise TrackerError("the tracker is down")
        self.bodies.append(body)
        return {"id": issue, "comment_id": str(len(self.bodies) - 1), "url": f"#{len(self.bodies) - 1}"}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def thread(monkeypatch, tmp_path) -> Thread:
    fake = Thread()
    monkeypatch.setattr(server.config, "scratch_dir", lambda _: tmp_path)
    monkeypatch.setattr(server.tracker, "adapter", lambda: fake)
    return fake


def _snapshot(body: str) -> dict[str, Any]:
    """The posted snapshot, cut out by its fence alone rather than by the tool's own reader. The record stands below."""
    return json.loads(body.split("```json\n", 1)[1].split("\n```", 1)[0])


async def _seed(thread: Thread, **state: Any) -> None:
    """Record any state, by moving it over from a text entry, which takes a state no first entry may have."""
    thread.bodies = [TEXT_ENTRY]
    await server.report_ledger("PROJ-1", "Moved over.", {**FIRST, **state})


@pytest.mark.anyio
async def test_a_second_entry_keeps_every_field_it_does_not_name_and_appends_decisions(thread):
    first = await server.report_ledger("PROJ-1", "The brief.", FIRST)
    assert _snapshot(thread.bodies[0]) == {"schema": "shipyard.report_ledger.v1", **FIRST}
    assert first["comment_id"] == "0" and first["scrub"]["redactions"] == 0, first

    new = {"decision": "use the median", "why": "two outliers"}
    result = await server.report_ledger(
        "PROJ-1", "The plan.", {"phase": "PLAN", "decisions": [*FIRST["decisions"], new], "checks": []}
    )
    assert thread.bodies[1].startswith("# Report ledger\n\nThe plan.\n\n<details>")
    assert _snapshot(thread.bodies[1]) == {
        "schema": "shipyard.report_ledger.v1",
        **FIRST,
        "phase": "PLAN",
        "decisions": [{"decision": "drop site 4", "why": "no reference value"}, new],
    }
    assert {k: result[k] for k in ("version", "phase", "layers", "sign_off")} == {
        "version": 1,
        "phase": "PLAN",
        "layers": {},
        "sign_off": "none",
    }


BUILD = {"phase": "BUILD", "layers": {"bias": 2, "cracks": 1, "cost": "dropped"}}
REVIEW = {**BUILD, "phase": "REVIEW"}
PLAN = {**BUILD, "phase": "PLAN"}
HANDOVER = {**BUILD, "phase": "HANDOVER"}
AWAITED = {**HANDOVER, "sign_off": "awaited"}
LAYERS = BUILD["layers"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("stored", "fields"),
    [
        ({"brief": None}, {"brief": "Now approved."}),
        ({}, {"phase": "PLAN"}),
        ({"phase": "PLAN"}, {"phase": "BUILD", "layers": {"bias": 1}}),
        (PLAN, {"phase": "REVIEW"}),
        (PLAN, {"phase": "HANDOVER"}),
        (BUILD, {"phase": "BUILD"}),
        (BUILD, {"phase": "REVIEW"}),
        (BUILD, {"phase": "HANDOVER"}),
        (REVIEW, {"phase": "BUILD", "layers": {"bias": 3, "cracks": 2, "cost": 1, "new": 1}}),
        (REVIEW, {"phase": "BUILD", "layers": {**LAYERS, "cracks": 3}}),
        (REVIEW, {"layers": {**LAYERS, "bias": "dropped"}}),
        (REVIEW, {"phase": "HANDOVER", "sign_off": "awaited"}),
        (REVIEW, {"phase": "PLAN", "layers": {**LAYERS, "bias": 1}}),
        (HANDOVER, {"phase": "BUILD"}),
        (HANDOVER, {"phase": "PLAN"}),
        (AWAITED, {"sign_off": "none"}),
        (AWAITED, {"phase": "PLAN", "version": 2, "rigour": "production", "layers": {**LAYERS, "bias": 1}}),
    ],
)
async def test_a_move_the_skill_allows_is_posted(thread, stored, fields):
    await _seed(thread, **stored)
    result = await server.report_ledger("PROJ-1", "Next.", fields)
    assert result["phase"] == fields.get("phase", stored.get("phase", "INTAKE")), result
    if "version" in fields:
        assert (result["version"], result["sign_off"]) == (2, "none"), result


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("stored", "fields", "refusal"),
    [
        ({}, {"phase": "BUILD"}, "phase: stored 'INTAKE', got 'BUILD', allowed 'INTAKE' or 'PLAN'"),
        ({"phase": "PLAN"}, {"phase": "REVIEW"}, "phase: stored 'PLAN', got 'REVIEW', allowed 'PLAN' or 'BUILD'"),
        ({"phase": "PLAN"}, {"phase": "HANDOVER"}, "phase: stored 'PLAN'"),
        (BUILD, {"phase": "INTAKE"}, "phase: stored 'BUILD'"),
        (HANDOVER, {"phase": "REVIEW"}, "phase: stored 'HANDOVER'"),
        (AWAITED, {"phase": "BUILD", "sign_off": "none"}, "allowed 'PLAN' or 'HANDOVER'"),
        (AWAITED, {"phase": "PLAN", "sign_off": "none"}, "version: stored 1, got 1, allowed 2"),
        (AWAITED, {"version": "1"}, "version: Input should be a valid integer"),
        (BUILD, {"version": 2}, "version: stored 1, got 2, allowed 1"),
        (HANDOVER, {"phase": "PLAN", "version": 3}, "version: stored 1, got 3, allowed 1 or 2"),
        ({**HANDOVER, "version": 2}, {"phase": "PLAN", "version": 1}, "version: stored 2, got 1, allowed 2 or 3"),
        (HANDOVER, {"phase": "PLAN", "rigour": "production"}, "rigour: stored 'quick', got 'production'"),
        (BUILD, {"layers": {**LAYERS, "bias": 1}}, "layers.bias: stored 2, got 1, allowed 2 or 3 or 'dropped'"),
        (BUILD, {"layers": {**LAYERS, "new": 2}}, "layers.new: stored None, got 2, allowed 1 or 'dropped'"),
        (BUILD, {"layers": {"bias": 2, "cost": "dropped"}}, "layers.cracks: stored 1, got nothing"),
        (BUILD, {"layers": {**LAYERS, "bias": 4}}, "layers.bias"),
        (BUILD, {"sign_off": "awaited"}, "sign_off: 'awaited' is allowed only in phase HANDOVER"),
        ({"brief": None}, {"phase": "PLAN"}, "brief: null is allowed only in phase INTAKE"),
        (BUILD, {"stage": "BUILD"}, "stage: Extra inputs are not permitted"),
        (BUILD, {"decisions": ["use the median"]}, "decisions.1"),
        (BUILD, {"assumptions": [{"assumption": "a", "question": "Q1"}]}, "assumptions.0.answer"),
        (BUILD, {"data": [{"path": "d", "rows": 1, "sha256": "abc"}]}, "data.0.sha256"),
    ],
)
async def test_a_refused_call_names_the_field_and_posts_nothing(thread, stored, fields, refusal):
    await _seed(thread, **stored)
    before = list(thread.bodies)
    with pytest.raises(server.ToolError) as raised:
        await server.report_ledger("PROJ-1", "Next.", fields)
    assert refusal in str(raised.value), raised.value
    assert thread.bodies == before


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("fields", "refusal"),
    [
        ({"phase": "PLAN", "brief": "B"}, "version: Field required"),
        ({**FIRST, "phase": "BUILD"}, "phase: stored None, got 'BUILD'"),
        ({**FIRST, "version": 2}, "version: stored None, got 2, allowed 1"),
        ({**FIRST, "layers": {"bias": 2}}, "layers.bias"),
    ],
)
async def test_a_first_entry_starts_the_run_and_gives_every_field(thread, fields, refusal):
    with pytest.raises(server.ToolError, match="Nothing was posted") as raised:
        await server.report_ledger("PROJ-1", "The brief.", fields)
    assert refusal in str(raised.value), raised.value
    assert thread.bodies == []


@pytest.mark.anyio
async def test_a_text_entry_is_moved_over_only_by_a_call_that_gives_every_field(thread):
    thread.bodies = [TEXT_ENTRY]
    with pytest.raises(server.ToolError, match=r"comment 0\) holds no valid snapshot.*brief: Field required"):
        await server.report_ledger("PROJ-1", "Next.", {"phase": "REVIEW"})
    assert thread.bodies == [TEXT_ENTRY]
    result = await server.report_ledger("PROJ-1", "Moved over.", {**FIRST, **REVIEW, "version": 2})
    assert (result["version"], result["phase"]) == (2, "REVIEW"), result


@pytest.mark.anyio
async def test_no_ledger_on_a_clipped_thread_is_not_read_as_a_first_entry(thread):
    thread.truncated = True
    with pytest.raises(server.ToolError, match="may be out of reach"):
        await server.report_ledger("PROJ-1", "The brief.", FIRST)
    assert thread.bodies == []


@pytest.mark.anyio
@pytest.mark.parametrize("secret", ['pa"ss\\word', "production", "INTAKE", "version", "gamma-key"])
async def test_a_scrubbed_entry_still_holds_a_snapshot_the_next_call_reads(thread, monkeypatch, secret):
    """A value JSON escapes, one that equals a state token, and one that equals a field name."""
    monkeypatch.setenv(SECRET_VAR, secret)
    marker = f"<REDACTED:{SECRET_VAR}>"
    fields = {**FIRST, "rigour": "production", "brief": f"Uses {secret}.", "record_extras": [secret]}
    result = await server.report_ledger("PROJ-1", f"Saw {secret}", fields)
    assert result["scrub"]["redactions"] == 3, result
    stored = _snapshot(thread.bodies[0])
    assert (stored["brief"], stored["record_extras"]) == (f"Uses {marker}.", [marker]), stored
    assert (stored["rigour"], stored["phase"]) == ("production", "INTAKE"), stored
    assert f"Saw {marker}" in thread.bodies[0]
    await server.report_ledger("PROJ-1", "Next.", {"phase": "PLAN"})
    assert _snapshot(thread.bodies[1])["brief"] == f"Uses {marker}."


@pytest.mark.anyio
@pytest.mark.parametrize(
    "human",
    [
        "Ran:\n\n```\nls",
        "```\nls\n~~~",
        "````\nls\n```",
        "- ```\n  ls",
        "1. - ~~~\nls",
        "- Ran:\n  ```bash\n  ls\n```",
        "~~~ a`b\nls\n~~~",
        "<!-- note",
        "Shown:\n\n<pre>\nx",
    ],
)
async def test_a_human_half_that_would_swallow_the_snapshot_is_refused(thread, human):
    with pytest.raises(server.ToolError, match="swallow the snapshot"):
        await server.report_ledger("PROJ-1", human, FIRST)
    assert thread.bodies == []


@pytest.mark.anyio
async def test_a_section_name_is_shown_as_one_line_and_one_that_holds_a_credential_blocks_nothing(thread, monkeypatch):
    await _seed(thread, phase="BUILD", layers={"costs\nof old-horse-1": 1})
    with pytest.raises(server.ToolError) as raised:
        await server.report_ledger("PROJ-1", "Next.", {"layers": {}})
    assert "costs\\nof old-horse-1" in str(raised.value) and "\n" not in str(raised.value)
    monkeypatch.setenv(SECRET_VAR, "old-horse-1")
    assert (await server.report_ledger("PROJ-1", "Next.", {"head": "a"}))["phase"] == "BUILD"


@pytest.mark.anyio
async def test_an_oversized_or_failed_post_leaves_the_stored_state_as_it_was(thread):
    await server.report_ledger("PROJ-1", "The brief.", FIRST)
    with pytest.raises(server.ToolError, match="Shorten `human`") as raised:
        await server.report_ledger("PROJ-1", "Next.", {"brief": "x" * 30_000})
    assert "split" not in str(raised.value), "a snapshot split over two comments is one no call can read"
    thread.failing = True
    with pytest.raises(server.ToolError, match=r"not known whether .* the tracker is down\. Make the same call again"):
        await server.report_ledger("PROJ-1", "The plan.", {"phase": "PLAN"})
    assert len(thread.bodies) == 1
    thread.failing = False
    assert (await server.report_ledger("PROJ-1", "The plan.", {"phase": "PLAN"}))["phase"] == "PLAN"
