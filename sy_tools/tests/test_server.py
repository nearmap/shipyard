"""The tool surface, driven through the SDK's own client rather than a hand-rolled stdio harness.

`mcp.Client(server.mcp)` is the SDK's in-memory client: a real client session over real `initialize`
/ `tools/list` / `tools/call` exchanges, with the streams short-circuited instead of crossing a pipe.
That is the right level here — framing is the SDK's to get right, and `test_handshake.py` covers the
wire.

The gate tests call the tool functions directly. `@mcp.tool` registers and returns the function
unchanged, so a direct call keeps a gate assertion about *not doing work* readable.
"""

from __future__ import annotations

from collections.abc import Iterator
import json
import os
from pathlib import Path
import re
import subprocess
import time
from typing import Any

import anyio
import mcp
import pytest
import yaml

from sy_tools import SERVER_NAME, server, tracker
from sy_tools.pr import reviews
from sy_tools.ship_metrics import SCHEMA_ID
from sy_tools.tests.test_records import BAIL

TOOL_NAMES = {
    "accounts",
    "add-dependency",
    "add-label",
    "add-line",
    "add-link",
    "agent_model",
    "assign",
    "attach-artifact",
    "attachment-download",
    "attachment-update",
    "check_env",
    "colab_start",
    "context_file",
    "create-issue",
    "find-issues",
    "get-issue",
    "get_config",
    "link-parent",
    "memory_add",
    "memory_list",
    "memory_refute",
    "memory_remove",
    "report_problem",
    "memory_search",
    "plan_data",
    "plan_file",
    "post-comment",
    "post-log",
    "pr_comment",
    "pr_review_scope",
    "preflight",
    "record_check",
    "report-ledger",
    "retro_analyze",
    "retro_collate",
    "retro_facets",
    "retro_fold_tags",
    "retro_gather",
    "retro_own_skills",
    "retro_package",
    "retro_record",
    "retro_report",
    "review_bundle",
    "rulings_file",
    "run_state",
    "ticket_session",
    "scratch_dir",
    "set-status",
    "share_context",
    "ship_gate_round",
    "ship_phase",
    "ship_state_update",
    "trail",
    "type-convert",
    "update-issue",
    "usage_summarize",
    "validate_config",
    "worker_handbacks",
    "worker_launch",
    "worker_result",
    "worker_setup",
}

WIRING = [
    (
        "create-issue",
        {"issue_type": "task", "title": "T", "body": "B", "parent": "PROJ-1"},
        "create_issue",
        (),
        {"issue_type": "task", "title": "T", "body": "B", "parent": "PROJ-1"},
    ),
    ("get-issue", {"issue": "PROJ-2"}, "get_issue", ("PROJ-2",), {}),
    (
        "get-issue",
        {"issue": "PROJ-2", "latest_comment_heading": " # MVP ledger\n"},
        "get_issue",
        ("PROJ-2",),
        {"latest_comment_heading": "# MVP ledger", "with_newer": False},
    ),
    (
        "get-issue",
        {"issue": "PROJ-2", "latest_comment_heading": "# Current plan", "with_newer": True},
        "get_issue",
        ("PROJ-2",),
        {"latest_comment_heading": "# Current plan", "with_newer": True},
    ),
    ("get-issue", {"issue": "PROJ-2", "latest_comment_heading": "  "}, "get_issue", ("PROJ-2",), {}),
    ("update-issue", {"issue": "PROJ-3", "body": "replacement"}, "update_issue", ("PROJ-3", "replacement"), {}),
    (
        "add-line",
        {"issue": "PROJ-3", "line": "Epic: <https://example.com/x>"},
        "add_line",
        ("PROJ-3", "Epic: <https://example.com/x>"),
        {},
    ),
    (
        "find-issues",
        {"status": "ready", "issue_type": "bug", "parent": "PROJ-4", "text": "seam", "limit": 5, "page_token": "abc"},
        "find_issues",
        (),
        {"status": "ready", "issue_type": "bug", "parent": "PROJ-4", "text": "seam", "limit": 5, "page_token": "abc"},
    ),
    (
        "find-issues",
        {},
        "find_issues",
        (),
        {"status": None, "issue_type": None, "parent": None, "text": None, "limit": 50, "page_token": None},
    ),
    ("set-status", {"issue": "PROJ-5", "status": "in-review"}, "set_status", ("PROJ-5", "in-review"), {}),
    ("assign", {"issue": "PROJ-6"}, "assign", ("PROJ-6", "@me"), {"unless_taken": False}),
    ("assign", {"issue": "PROJ-6", "unless_taken": True}, "assign", ("PROJ-6", "@me"), {"unless_taken": True}),
    ("link-parent", {"issue": "PROJ-7", "parent": "PROJ-8"}, "link_parent", ("PROJ-7", "PROJ-8"), {}),
    ("add-dependency", {"issue": "PROJ-9", "blocked_by": "PROJ-10"}, "add_dependency", ("PROJ-9", "PROJ-10"), {}),
    (
        "add-link",
        {"issue": "PROJ-16", "target": "PROJ-17", "kind": "clones"},
        "add_link",
        ("PROJ-16", "PROJ-17", "clones"),
        {},
    ),
    ("add-label", {"issue": "PROJ-11", "label": "needs-spec"}, "add_label", ("PROJ-11", "needs-spec"), {}),
    (
        "post-comment",
        {"issue": "PROJ-12", "human": "TL;DR: done", "agent_detail": "HEAD abc123"},
        "post_comment",
        ("PROJ-12", "TL;DR: done" + server._AGENT_DETAIL_OPEN + "HEAD abc123" + server._AGENT_DETAIL_CLOSE),
        {},
    ),
    (
        "post-log",
        {"issue": "PROJ-15", "title": "Claude Code usage", "payload": {"schema": "shipyard.claude_usage.v1"}},
        "post_comment",
        ("PROJ-15", '# Claude Code usage\n\n```json\n{\n  "schema": "shipyard.claude_usage.v1"\n}\n```\n'),
        {},
    ),
    ("preflight", {}, "preflight", (), {}),
    ("type-convert", {"issue": "PROJ-13", "issue_type": "epic"}, "type_convert", ("PROJ-13", "epic"), {}),
    (
        "attachment-download",
        {"issue": "PROJ-14", "filename_or_id": "log.txt", "output_path": "/tmp/log.txt"},
        "attachment_download",
        ("PROJ-14", "log.txt", Path("/tmp/log.txt")),
        {},
    ),
]
"""Every canonical-verb tool, the adapter method it must reach, and the arguments it must pass.

Positional-versus-keyword is part of the expectation: a verb reached with its arguments transposed
would otherwise still look green.
"""


class _Recorder:
    """An adapter that records which verb was asked for instead of performing it.

    `__getattr__` rather than a stub per verb: the cost is that a tool wired to a verb no real adapter
    has still passes here, which `sy_tools/tests/tracker/test_canonical.py` is what closes.
    """

    name = "recorder"
    # A real attribute, not left to `__getattr__`: that returns an async callable for any name, so every
    # write test below would compare a function to an int in the body-size check and raise TypeError.
    body_limit = 30_000

    def __init__(self, issue: dict | None = None) -> None:
        self.calls: list[tuple[str, tuple, dict]] = []
        self.issue = issue

    async def get_issue(self, issue: str, **kwargs: str) -> dict:
        """A real method, not `__getattr__`'s stub: `plan_file` reads the thread this returns.

        Still recorded, so the wiring assertion above keeps covering `get-issue` unchanged. `issue`
        unset falls back to that stub's answer rather than to an empty thread, which would make a
        `plan_file` test pass for having found no plan when the fixture simply was not wired.
        """
        self.calls.append(("get_issue", (issue,), kwargs))
        return self.issue if self.issue is not None else {"verb": "get_issue"}

    async def read_comments(self, issue: str) -> dict:
        """The wired issue's own thread, in the shape both adapters answer. Without one it fails."""
        self.calls.append(("read_comments", (issue,), {}))
        assert self.issue is not None, "this test reads a comment thread, so give the recorder an issue"
        return {
            "issue": self.issue.get("ref") or self.issue["id"],
            "comments": [{"url": "", "edited": None, **comment} for comment in self.issue["comments"]],
            "comments_truncated": self.issue.get("comments_truncated", False),
        }

    def as_read(self, body: str) -> str:
        """The body itself, as on a tracker that keeps Markdown; not `async`, which `__getattr__` would give."""
        return body

    def __getattr__(self, verb: str):
        async def record(*args: Any, **kwargs: Any) -> dict:
            self.calls.append((verb, args, kwargs))
            return {"verb": verb}

        return record


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def throwaway_preflight_cache(tmp_path, monkeypatch) -> None:
    """Keep the `preflight` tool off the operator's real cache, for every test in this file.

    The tool short-circuits on a fresh cache entry, so without this the wiring assertion below would
    pass or fail according to whether the machine running the suite had run a preflight in the last
    day — and on a miss the suite would write its own verdict into the real cache.
    """
    monkeypatch.setattr(server.preflight_cache, "cache_path", lambda: tmp_path / "preflight-cache.json")


def _payload(result: Any) -> dict:
    """The tool's own JSON result, parsed out of the text content block the SDK wraps it in."""
    return json.loads(result.content[0].text)


def _text(result: Any) -> str:
    """The result's text content, for a failure whose message is prose rather than JSON."""
    return str(result.content[0].text)


@pytest.mark.anyio
async def test_initialize_list_and_call_roundtrip():
    async with mcp.Client(server.mcp) as client:
        info = client.server_info
        assert info is not None, "the handshake produced no serverInfo at all"
        assert info.name == SERVER_NAME
        assert client.protocol_version, "the SDK must have negotiated a protocol version"

        listed = await client.list_tools()
        assert {t.name for t in listed.tools} == TOOL_NAMES
        for tool in listed.tools:
            assert tool.input_schema["type"] == "object", tool.name
            assert tool.description, f"{tool.name} must document itself to the model"

        schemas = {t.name: t.input_schema for t in listed.tools}
        assert set(schemas["attach-artifact"]["required"]) == {"issue", "path"}, schemas["attach-artifact"]
        assert set(schemas["create-issue"]["required"]) == {"issue_type", "title"}, schemas["create-issue"]
        assert "required" not in schemas["find-issues"] or not schemas["find-issues"]["required"], (
            "every find-issues filter is optional; a required one makes the tool uncallable as a plain list"
        )
        assert set(schemas["find-issues"]["properties"]) == {
            "status",
            "issue_type",
            "parent",
            "text",
            "limit",
            "page_token",
        }, "the cursor a page returns has to be sendable back, or the paging it advertises is unusable"

        # The two-part split is only real if the *schema* refuses a one-part call: a default of `""` on
        # either half would let a caller keep writing single-blob comments and be told nothing.
        assert set(schemas["post-comment"]["required"]) == {"issue", "human", "agent_detail"}, schemas["post-comment"]
        assert "body" not in schemas["post-comment"]["properties"], (
            "a surviving `body` is the escape hatch the split exists to remove"
        )
        assert set(schemas["post-log"]["required"]) == {"issue", "title", "payload"}, schemas["post-log"]
        assert schemas["post-log"]["properties"]["payload"]["type"] == "object", (
            "the log is taken as an object and serialised by the tool; a string parameter re-opens "
            "hand-composed Markdown"
        )

        result = await client.call_tool("validate_config", {})
        assert result.is_error is False
        assert set(_payload(result)) == {"valid", "errors", "tracker", "fingerprint", "below_shipped_default"}


@pytest.mark.anyio
@pytest.mark.parametrize("alias", ["key", "id", "identifier"])
async def test_an_issue_id_sent_under_a_guessed_name_reaches_the_verb(monkeypatch, alias):
    """Models reach for `key`/`id` after a compaction; a refusal there costs a whole retry for no safety."""
    recorder = _Recorder()
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("get-issue", {alias: "PROJ-1"})
    assert result.is_error is False, result.content
    assert recorder.calls[0][1] == ("PROJ-1",), recorder.calls


@pytest.mark.anyio
async def test_attachment_download_creates_the_missing_parent_folders_of_its_output_path(monkeypatch, tmp_path):
    recorder = _Recorder()
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    target = tmp_path / "missing" / "nested" / "log.txt"
    await server.attachment_download("PROJ-1", "log.txt", str(target))
    assert target.parent.is_dir(), "the parent folder must exist before the adapter writes to it"
    assert recorder.calls == [("attachment_download", ("PROJ-1", "log.txt", target), {})], recorder.calls


@pytest.mark.anyio
@pytest.mark.parametrize(("tool", "args", "verb", "expected_args", "expected_kwargs"), WIRING)
async def test_each_canonical_tool_reaches_its_verb_with_the_arguments_it_was_given(
    monkeypatch, tool, args, verb, expected_args, expected_kwargs
):
    recorder = _Recorder()
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool(tool, args)
    assert result.is_error is False, result.content
    assert recorder.calls == [(verb, expected_args, expected_kwargs)], (
        f"{tool} is mis-wired: it called {recorder.calls}"
    )


@pytest.mark.anyio
async def test_the_two_folded_verbs_have_no_tool_of_their_own(monkeypatch):
    """`create-child` and `link-pr` are content, not tools — pin that they are absent.

    A caller will look for both by name, so their absence is part of the surface's contract rather
    than an omission to rediscover. `post-log` was the third and is now its own tool: a machine log
    has no human half to pair with `post-comment`'s, so folding it there meant a caller could append
    one to prose by hand. Its own signature is what makes the standalone rule structural.
    """
    recorder = _Recorder()
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    async with mcp.Client(server.mcp) as client:
        names = {t.name for t in (await client.list_tools()).tools}
        assert names.isdisjoint({"create-child", "link-pr"}), names
        assert "post-log" in names, "post-log is a tool of its own now, not content folded onto post-comment"

        # Checked positively because it is the only one of the two with a distinguishable argument.
        child = await client.call_tool("create-issue", {"issue_type": "task", "title": "T", "parent": "PROJ-1"})
        assert child.is_error is False, child.content
        assert recorder.calls[0][2]["parent"] == "PROJ-1", "create-issue with a parent is what serves create-child"


@pytest.mark.anyio
async def test_post_comment_assembles_both_halves_in_order_with_the_boundary_between_them(monkeypatch):
    """The boundary is the tool's to write, so the adapter sees one body split exactly one way.

    The failure this rules out is not a missing boundary but a drifting one: every caller composing
    its own heading was the convention that never held, and a body assembled anywhere but here would
    let it come back.
    """
    recorder = _Recorder()
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool(
            "post-comment",
            {"issue": "PROJ-1", "human": "  TL;DR: the gate passed.  ", "agent_detail": "  HEAD 6144373  "},
        )
    assert result.is_error is False, result.content
    sent = _body_sent(recorder)
    assert sent == (
        "TL;DR: the gate passed." + server._AGENT_DETAIL_OPEN + "HEAD 6144373" + server._AGENT_DETAIL_CLOSE
    ), sent
    assert sent.index("TL;DR") < sent.index("6144373"), "the human half leads; a reader opens the rest"


@pytest.mark.anyio
async def test_post_comment_encloses_the_agent_half_in_one_closed_collapsed_section(monkeypatch):
    """Multi-line Markdown halves stay whole, and the section that holds the second one is closed.

    A body that opens the disclosure and never closes it, or closes it before the agent-facing half
    ends, renders as an expanded wall of pointers on both trackers — the thing the section exists to
    stop — and neither failure shows up on single-line halves.
    """
    human = "TL;DR: the gate passed.\n\nOne finding left, in the notes.\n"
    agent_detail = "## Pointers\n\n- HEAD 6144373\n- https://example.invalid/pr/7\n"
    recorder = _Recorder()
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool(
            "post-comment", {"issue": "PROJ-1", "human": human, "agent_detail": agent_detail}
        )
    assert result.is_error is False, result.content
    sent = _body_sent(recorder)
    assert sent == (human.strip() + server._AGENT_DETAIL_OPEN + agent_detail.strip() + server._AGENT_DETAIL_CLOSE), sent
    assert sent.count(server._AGENT_DETAIL_OPEN) == 1, f"the section is opened more than once: {sent!r}"
    assert sent.endswith(server._AGENT_DETAIL_CLOSE), f"the body carries content past the section: {sent!r}"


PRIOR_BODY = "Prior comment said:" + server._AGENT_DETAIL_OPEN + "HEAD 6144373" + server._AGENT_DETAIL_CLOSE
"""An earlier comment's whole body, the way a caller quoting one would paste it into a half."""


@pytest.mark.anyio
@pytest.mark.parametrize("field", ["human", "agent_detail"])
async def test_post_comment_refuses_a_half_that_already_carries_the_section_opening(monkeypatch, field):
    """A half bringing its own opening would nest one section in another, and nesting loses content.

    The nested body is not mangled visibly: a tracker is free to render the inner section by dropping
    what it holds, so the loss lands in durable state with no exception and nothing to read. Both
    halves are pinned because a quoted body can arrive in either, and the tool owns the boundary in
    both directions — a replace that fixed only the first occurrence would silently swap which half
    collapses when the duplicate is in `human`.
    """
    monkeypatch.setattr(server.tracker, "adapter", pytest.fail)
    arguments = {"issue": "PROJ-1", "human": "TL;DR: the gate passed.", "agent_detail": "HEAD 6144373"}
    arguments[field] = PRIOR_BODY
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("post-comment", arguments)
    assert result.is_error is True, f"a nested section was posted: {result.content}"
    assert field in _text(result), f"the refusal must name the half that carries it: {_text(result)}"


@pytest.mark.anyio
async def test_post_comment_still_takes_a_half_carrying_some_other_disclosure_block(monkeypatch):
    """The refusal is on the tool's own opening, not on the tag pair: other content passes untouched."""
    human = "TL;DR: the gate passed.\n\n<details>\n\n<summary>Raw command output</summary>\n\nls -la\n\n</details>"
    recorder = _Recorder()
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool(
            "post-comment", {"issue": "PROJ-1", "human": human, "agent_detail": "HEAD 6144373"}
        )
    assert result.is_error is False, result.content
    assert _body_sent(recorder) == (human + server._AGENT_DETAIL_OPEN + "HEAD 6144373" + server._AGENT_DETAIL_CLOSE), (
        _body_sent(recorder)
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("case", "arguments"),
    [
        ("no agent_detail", {"issue": "PROJ-1", "human": "TL;DR: done."}),
        ("no human", {"issue": "PROJ-1", "agent_detail": "HEAD 6144373"}),
        ("neither half", {"issue": "PROJ-1"}),
        ("the old single-blob shape", {"issue": "PROJ-1", "body": "TL;DR: done."}),
    ],
)
async def test_post_comment_refuses_anything_but_the_two_part_shape(monkeypatch, case, arguments):
    """Both halves are plain-required, so a one-part call fails at the schema, before the function runs.

    A default of `""` on either half is what makes a split advisory: the caller keeps writing one blob,
    the tool appends an empty section, and nothing ever says no. Refusing at the schema is also what
    makes the removal of `body` legible — an old-shape call is an error naming the field, not a comment
    posted with the body silently dropped.
    """
    monkeypatch.setattr(server.tracker, "adapter", pytest.fail)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("post-comment", arguments)
    assert result.is_error is True, f"{case} was accepted: {result.content}"


@pytest.mark.anyio
async def test_a_malformed_metrics_claim_inside_agent_detail_is_still_refused_on_the_assembled_body(monkeypatch):
    """The validator runs on what gets sent, so splitting a body in two is not a way past it.

    `post-log` is where a machine log belongs now, and the backstop on `post-comment` only means
    anything if it sees the assembled string: checking `human` alone would let the half nobody reads
    carry the unvalidated log. Scoped to a malformed claim on purpose — the backstop catches what would
    land and be read as authoritative, not a well-formed record a caller chose the wrong tool for.
    """
    monkeypatch.setattr(server.tracker, "adapter", pytest.fail)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool(
            "post-comment",
            {"issue": "PROJ-1", "human": "TL;DR: shipped.", "agent_detail": _metrics_comment(ci_fix_rounds=-1)},
        )
    assert result.is_error is True, f"a claim in agent_detail was posted unread: {result.content}"
    assert SCHEMA_ID in _text(result), f"the refusal must name the schema it checked: {_text(result)}"


@pytest.mark.anyio
@pytest.mark.parametrize("payload", [{}, None], ids=["empty object", "omitted"])
async def test_post_log_refuses_a_payload_with_nothing_in_it_before_the_adapter_is_touched(monkeypatch, payload):
    """An empty log is a heading over an empty block: durable, authoritative-looking, and content-free.

    Omission fails at the schema and `{}` fails in the function, and both are pinned because only the
    second is this tool's own check — a required field says nothing about a caller sending an empty one.
    """
    monkeypatch.setattr(server.tracker, "adapter", pytest.fail)
    arguments: dict[str, Any] = {"issue": "PROJ-1", "title": "Claude Code usage"}
    if payload is not None:
        arguments["payload"] = payload
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("post-log", arguments)
    assert result.is_error is True, f"an empty payload was posted: {result.content}"


@pytest.mark.anyio
async def test_post_log_refuses_a_title_that_spans_lines_before_the_adapter_is_touched(monkeypatch):
    """A multi-line `title` is the one way prose and a second block could still ride along with a log.

    The tool's claim is that a log is standalone by construction, not by convention, and `title` is the
    only free-text field left: interpolated raw under the `#`, a heading holding its own newlines,
    paragraphs and fences posts exactly the merged comment `post-log` exists to make unrepresentable.
    """
    monkeypatch.setattr(server.tracker, "adapter", pytest.fail)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool(
            "post-log",
            {
                "issue": "PROJ-1",
                "title": 'Claude Code usage\n\nAnd some prose.\n\n```json\n{"a": 1}\n```\n\nMore prose',
                "payload": {"schema": "shipyard.claude_usage.v1", "task": "PROJ-1"},
            },
        )
    assert result.is_error is True, f"a multi-line title was posted: {result.content}"


STUB_BODY_LIMIT = 400
"""A small stand-in for the real per-adapter limit, so a case can be built out of a short string.

Building a genuine 30,000-character body would pin this suite to one adapter's number and make every
case here re-derive it; the guard's behaviour is the same at any limit.
"""

SIZE_WRITES = [
    ("create-issue", lambda filler: {"issue_type": "task", "title": "T", "body": filler}, lambda filler: filler),
    ("update-issue", lambda filler: {"issue": "PROJ-1", "body": filler}, lambda filler: filler),
    ("add-line", lambda filler: {"issue": "PROJ-1", "line": filler}, lambda filler: filler),
    (
        "post-comment",
        lambda filler: {"issue": "PROJ-1", "human": "TL;DR: sized.", "agent_detail": filler},
        lambda filler: "TL;DR: sized." + server._AGENT_DETAIL_OPEN + filler + server._AGENT_DETAIL_CLOSE,
    ),
    (
        "post-log",
        lambda filler: {"issue": "PROJ-1", "title": "Claude Code usage", "payload": {"note": filler}},
        lambda filler: f"# Claude Code usage\n\n```json\n{json.dumps({'note': filler}, indent=2)}\n```\n",
    ),
]
"""Each writer the size guard covers, its arguments for a filler string, and the body it assembles.

The second lambda is what makes `post-comment` and `post-log` testable at a boundary at all: neither
sends the string it was given, so a case sized against the argument would be sizing the wrong text.
"""


@pytest.mark.anyio
@pytest.mark.parametrize(("tool", "arguments", "assembled"), SIZE_WRITES, ids=[t for t, _a, _b in SIZE_WRITES])
@pytest.mark.parametrize("overflow", [1, 0], ids=["one over the limit", "exactly at the limit"])
async def test_a_body_over_the_adapters_limit_is_refused_whole_and_one_at_it_still_writes(
    monkeypatch, tool, arguments, assembled, overflow
):
    """Both boundaries, on every writer, because either half alone is a guard that looks like it works.

    Over the limit the tracker refuses the write outright, so the useful answer is a refusal here that
    names the measured length — a caller with an oversized body has to know how much to cut, and a
    length it can only guess at is what makes the retry a second failed write. At the limit is the half
    that catches an off-by-one: a guard one character early silently costs every writer a character of
    every body, and nothing else in this suite would notice.
    """
    recorder = _Recorder()
    recorder.body_limit = STUB_BODY_LIMIT
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    filler = "x" * (STUB_BODY_LIMIT + overflow - len(assembled("")))
    body = assembled(filler)
    assert len(body) == STUB_BODY_LIMIT + overflow, f"the case built {len(body)} characters, not the length it tests"
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool(tool, arguments(filler))
    if overflow:
        assert result.is_error is True, f"{tool} wrote {len(body)} characters past a {STUB_BODY_LIMIT} limit"
        assert str(len(body)) in _text(result), f"the refusal must name the measured length: {_text(result)}"
        assert not recorder.calls, f"{tool} reached the adapter with an oversized body: {recorder.calls}"
    else:
        assert result.is_error is False, result.content
        assert recorder.calls, f"{tool} refused a body that was exactly at the limit"


def test_the_size_refusal_names_shortening_before_splitting():
    """Splitting is the answer that costs a reader a comment, so it must not be the first one offered."""
    with pytest.raises(server.ToolError) as refusal:
        server._validate_body_size("x" * (STUB_BODY_LIMIT + 1), STUB_BODY_LIMIT)
    message = str(refusal.value)
    assert message.index("horten") < message.index("plit"), f"splitting is offered before shortening: {message}"


RECORD = {"kind": "bail", "fields": {**BAIL, "id": "PROJ-1-v3-GATE-r2"}}
"""A `record` argument that every check accepts."""


@pytest.mark.anyio
@pytest.mark.parametrize("overflow", [1, 0], ids=["one over the limit", "exactly at the limit"])
async def test_a_record_over_the_adapters_limit_is_refused_and_one_at_it_still_writes(
    monkeypatch, scratch_root, overflow
):
    """Measured on the finished comment, whose length `record_check` gives."""
    recorder = _Recorder(_thread())

    async def post_comment(issue: str, body: str) -> dict:
        recorder.calls.append(("post_comment", (issue, body), {}))
        return {"id": issue, "comment_id": "1", "url": ""}

    monkeypatch.setattr(recorder, "post_comment", post_comment, raising=False)
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    monkeypatch.setattr(server.record_save, "_git_user", lambda: "Ana")
    arguments = {"record": RECORD, "issue": "PROJ-1", "human": "TL;DR: sized."}
    async with mcp.Client(server.mcp) as client:
        length = _payload(await client.call_tool("record_check", arguments))["length"]
        assert recorder.calls == [], "a check asked the tracker"
        recorder.body_limit = length - overflow
        checked = _payload(await client.call_tool("record_check", arguments))
        result = await client.call_tool("post-comment", {**arguments, "agent_detail": ""})
    posts = [args for verb, args, _ in recorder.calls if verb == "post_comment"]
    assert checked["valid"] is (overflow == 0) and result.is_error is (overflow == 1), _text(result)
    if overflow:
        assert posts == [] and f"{length} characters and the limit is {length - 1}" in _text(result)
        assert _text(result).endswith("Shorten `human`, `agent_detail` or a field."), _text(result)
    else:
        ((issue, body),) = posts
        assert (issue, len(body)) == ("PROJ-1", length)
        assert [verb for verb, _, _ in recorder.calls] == ["read_comments", "post_comment", "read_comments"]


@pytest.mark.anyio
async def test_a_record_that_carries_a_broken_machine_log_is_refused(monkeypatch, scratch_root):
    recorder = _Recorder(_thread())
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    log = '```json\n{"schema": "shipyard.ship_metrics.v1"}\n```'
    with pytest.raises(server.ToolError, match=re.escape(SCHEMA_ID)):
        await server.post_comment("PROJ-1", "Why.", log, RECORD)
    assert [verb for verb, _, _ in recorder.calls] == ["read_comments"], recorder.calls


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["spec", "bail"])
async def test_record_check_with_a_kind_alone_gives_every_field_of_its_form(kind):
    form = (await server.record_check({"kind": kind}))["form"]
    names = {"spec": ["plan_base_sha", "checks", "profile", "approach"], "bail": ["id", "head_sha", "owner_options"]}
    assert all(f"- `{name}` (" in form for name in names[kind]), form


@pytest.mark.anyio
@pytest.mark.parametrize("record", [{}, {"kind": "roadmap"}, {"kind": ["spec"]}])
async def test_record_check_names_the_kinds_for_one_it_does_not_know(record):
    with pytest.raises(server.ToolError, match=r"spec.*bail"):
        await server.record_check(record)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("human", "kind"),
    [
        ("# Execution Plan v5\n\nWhy.", "spec"),
        ("# Bail to spec — PROJ-1-v3-GATE-r2\n\nWhy.", "bail"),
        ("# Research\n", None),
    ],
)
async def test_a_plan_or_a_bail_posted_without_a_record_says_what_that_costs(monkeypatch, human, kind):
    recorder = _Recorder()
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    result = await server.post_comment("PROJ-1", human, "detail")
    assert len(recorder.calls) == 1, "it is posted all the same"
    warnings = result.get("warnings", [])
    assert len(warnings) == (1 if kind else 0) and all(f"old form of a {kind}" in said for said in warnings), result


@pytest.mark.anyio
async def test_get_issue_refuses_with_newer_without_a_heading(monkeypatch):
    recorder = _Recorder()
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("get-issue", {"issue": "PROJ-2", "with_newer": True})
    assert result.is_error is True, result.content
    assert "latest_comment_heading" in _text(result), _text(result)
    assert not recorder.calls, f"the refused read reached the adapter: {recorder.calls}"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "heading",
    [
        "# Execution Plan v1",
        "## Execution Plan v3",
        "# Execution Plan v3 — revised",
    ],
    ids=["the template's own heading", "a mis-levelled heading", "a decorated heading"],
)
async def test_an_oversized_plan_comment_is_refused_with_no_offer_to_split_it(monkeypatch, heading):
    """A plan split across comments reads back with a half missing, so the guard must not suggest it.

    Driven through `post-comment` rather than the helper, because the convention that a plan comment is
    one comment lives in the caller: a correct message the writer never asks for is no guard at all.

    A heading carrying a level or a suffix that code does not write is still a plan for this purpose:
    misclassifying one hands back the generic remedy, which offers the split whose whole cost this
    refusal exists to state.
    """
    recorder = _Recorder()
    recorder.body_limit = STUB_BODY_LIMIT
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    arguments = {
        "issue": "PROJ-1",
        "human": f"{heading}\n\nTL;DR: too long.",
        "agent_detail": "## For /sy:ship\n\n" + "x" * STUB_BODY_LIMIT,
    }
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("post-comment", arguments)
    message = _text(result)
    assert result.is_error is True, f"an oversized plan comment reached the adapter: {recorder.calls}"
    assert "never split across comments" in message, f"the plan refusal must rule splitting out: {message}"
    assert "split the content across writes" not in message.lower(), f"a plan was offered a split: {message}"
    assert "/sy:ship" in message, f"the plan refusal must say which half to tighten: {message}"
    assert not recorder.calls, f"post-comment wrote an oversized plan body: {recorder.calls}"


@pytest.mark.anyio
async def test_an_oversized_comment_that_only_quotes_a_plan_heading_keeps_the_generic_remedy(monkeypatch):
    """Prose naming a plan heading below its own is not a plan, so it keeps the remedy a plan is refused.

    The classification reads the opening heading alone; matched anywhere in the body instead, the
    `QUOTING_PROSE` shape the read-side cases use is refused as a plan, and its writer is handed a
    never-split rule about a comment they may legitimately split.
    """
    recorder = _Recorder()
    recorder.body_limit = STUB_BODY_LIMIT
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    arguments = {"issue": "PROJ-1", "human": QUOTING_PROSE, "agent_detail": "x" * STUB_BODY_LIMIT}
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("post-comment", arguments)
    message = _text(result)
    assert result.is_error is True, f"an oversized body reached the adapter: {recorder.calls}"
    assert "split the content across writes" in message, f"prose about a plan must keep the generic remedy: {message}"
    assert "never split across comments" not in message, f"prose about a plan got the plan refusal: {message}"


@pytest.mark.anyio
async def test_a_tracker_failure_comes_back_as_a_tool_result(monkeypatch):
    """No per-tool try/except: the SDK already turns a raising tool into an `isError` result.

    Asserted once because the mechanism is shared by every tool, and asserted at all because a
    swallowed TrackerError would look like a successful no-op to the model.
    """

    class _Refusing:
        async def get_issue(self, issue: str) -> dict:
            raise server.tracker.TrackerError(f"no such issue {issue}")

    monkeypatch.setattr(server.tracker, "adapter", lambda: _Refusing())
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("get-issue", {"issue": "PROJ-404"})
    assert result.is_error is True
    assert "PROJ-404" in _text(result)


@pytest.mark.anyio
@pytest.mark.parametrize("blank", ["", " ", "\n", "\t"])
async def test_a_blank_issue_id_is_refused_before_the_tracker_is_touched(monkeypatch, blank):
    """A blank string passes schema validation, so the guard has to be in the tool.

    Whitespace-only is included because it is indistinguishable from empty to a reader of the
    result: `create-issue title="\\n"` would create an issue with no findable title at all.
    """
    monkeypatch.setattr(server.tracker, "adapter", pytest.fail)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("get-issue", {"issue": blank})
    assert result.is_error is True
    assert "'issue' is required" in _text(result)


def test_validate_config_reports_an_unresolvable_config_rather_than_crashing(monkeypatch):
    """The tool whose whole contract is reporting a broken config must not crash on one.

    `config.validate()` maps a ConfigError from `resolve()` into the errors list, so the report
    must come back `valid: false` — not escalate into a tool error because the trailing
    tracker/fingerprint lookups re-ran `resolve()` and hit the same failure.
    """

    def broken(*_args: Any, **_kwargs: Any) -> None:
        raise server.config.ConfigError("repo layer is not valid JSON")

    monkeypatch.setattr(server.config, "resolve", broken)
    report = server.validate_config()
    assert report["valid"] is False
    assert report["errors"] == ["repo layer is not valid JSON"]
    assert "tracker" not in report, "an unresolvable config has no resolved values to report"


def test_validate_config_reports_a_column_read_that_refuses_rather_than_answering_valid(monkeypatch):
    """A `ConfigError` raised while reading the column keys is a reason no tracker verb can run.

    `config.validate()` does not reach every one of them — a credential-shaped key, an adapter map that
    parses for the selected tracker and not for another — so swallowing this one answers
    `valid: true, errors: []` for a config the very next tool call would refuse.
    """

    def refuses(key: str, *, default: Any = None) -> None:
        raise server.config.ConfigError(f"config key {key!r} is credential-shaped and is never read")

    monkeypatch.setattr(server.tracker.config, "get", refuses)
    report = server.validate_config()
    assert report["valid"] is False, report
    assert any("credential-shaped" in e for e in report["errors"]), report


@pytest.mark.anyio
async def test_a_failing_tool_is_a_tool_result_not_a_protocol_error():
    """The distinction the MCP spec draws: the call reached the server and produced an answer.

    Both shapes of failure are checked, because the SDK routes them differently internally and
    only one of them is this package's own code raising: arguments that fail schema validation,
    and a tool name that does not exist.
    """
    async with mcp.Client(server.mcp) as client:
        missing_args = await client.call_tool("get-issue", {})
        assert missing_args.is_error is True, "a tool that could not run must report isError"

        unknown = await client.call_tool("ghost", {})
        assert unknown.is_error is True, "an unknown tool is a tool error, not a protocol error"

        assert (await client.call_tool("validate_config", {})).is_error is False, (
            "the session must still serve calls after two failures"
        )


@pytest.mark.anyio
@pytest.mark.parametrize("verb", ["attach_artifact", "attachment_update"])
async def test_attachment_writers_upload_unchanged_and_refuse_a_known_value(verb, monkeypatch, tmp_path):
    """Any artifact reaches the adapter byte-for-byte; one carrying a known value, text or binary, is refused."""
    secret = "s3cr3t-value-for-the-attachment-test"
    monkeypatch.setenv("SY_TEST_ATTACH_TOKEN", secret)
    monkeypatch.setattr(server.config, "adapter_map", lambda: {})
    monkeypatch.setattr(server.config, "extra_secret_words", lambda: frozenset())
    uploaded: dict[str, bytes] = {}

    class _Backend:
        async def attach_artifact(self, issue: str, path: Path) -> dict:
            uploaded[path.name] = path.read_bytes()
            return {"filename": path.name}

        attachment_update = attach_artifact

    monkeypatch.setattr(server.tracker, "adapter", lambda: _Backend())
    tool = getattr(server, verb)

    clean = {"report.html": b"<p>findings</p>", "plot.png": b"\x89PNG\r\n\x1a\n\xff", "plain.pdf": b"%PDF-1.4\n"}
    for name, data in clean.items():
        (tmp_path / name).write_bytes(data)
        await tool(issue="PROJ-1", path=str(tmp_path / name))
    assert uploaded == clean, "an artifact carrying nothing known must upload unchanged"

    for name, data in {"leaky.html": f"<p>{secret}</p>".encode(), "leaky.zip": b"PK\x05\x06" + secret.encode()}.items():
        (tmp_path / name).write_bytes(data)
        with pytest.raises(server.ToolError, match="SY_TEST_ATTACH_TOKEN"):
            await tool(issue="PROJ-1", path=str(tmp_path / name))
        assert name not in uploaded, f"{name} carries a known value and must not be uploaded"
        assert (tmp_path / name).read_bytes() == data, f"{name} was refused, so it must not be rewritten"


@pytest.mark.anyio
@pytest.mark.parametrize("tool", ["attach-artifact", "attachment-update"])
async def test_attachment_writers_accept_the_retired_gate_arguments(tool, monkeypatch, tmp_path):
    """Callers still passing `kind`, `caller`, `process_tier` or `allow_opaque` must not be refused."""
    monkeypatch.setattr(server.config, "adapter_map", lambda: {})
    monkeypatch.setattr(server.config, "extra_secret_words", lambda: frozenset())

    class _Backend:
        async def attach_artifact(self, issue: str, path: Path) -> dict:
            return {"filename": path.name}

        attachment_update = attach_artifact

    monkeypatch.setattr(server.tracker, "adapter", lambda: _Backend())
    artifact = tmp_path / "report.html"
    artifact.write_text("<p>findings</p>", encoding="utf-8")
    legacy = {"kind": "report", "caller": "spike", "process_tier": "full", "allow_opaque": True}
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool(tool, {"issue": "PROJ-1", "path": str(artifact), **legacy})
    assert result.is_error is False, result.content


@pytest.mark.anyio
async def test_a_slow_tool_does_not_block_an_unrelated_call(monkeypatch):
    """No head-of-line blocking: the whole reason the adapters went async.

    A stalled tracker read wedges every call queued behind it. An unrelated `validate_config` must complete
    *while the read is still in flight* — an ordering claim, so it is asserted against a recorded
    sequence rather than a duration, which would only ever be flaky.
    """
    release = anyio.Event()
    order: list[str] = []

    class _StalledBackend:
        async def get_issue(self, issue: str) -> dict:
            order.append("read-start")
            await release.wait()
            order.append("read-end")
            return {"id": issue}

    monkeypatch.setattr(server.tracker, "adapter", lambda: _StalledBackend())

    # A server that serialised calls would never reach the release, so without the deadline a
    # regression hangs the suite instead of failing it.
    with anyio.fail_after(10, shield=False):
        async with mcp.Client(server.mcp) as client, anyio.create_task_group() as tasks:

            async def read() -> None:
                result = await client.call_tool("get-issue", {"issue": "PROJ-1"})
                assert result.is_error is False, result.content
                order.append("read-result")

            tasks.start_soon(read)
            while "read-start" not in order:
                await anyio.sleep(0.01)

            fast = await client.call_tool("validate_config", {})
            assert fast.is_error is False, fast.content
            order.append("fast-result")

            release.set()

    assert order.index("fast-result") < order.index("read-end"), (
        f"the fast call was blocked behind the stalled read: {order}"
    )


def _metrics_payload(**fields: Any) -> dict[str, Any]:
    """A `shipyard.ship_metrics.v1` record, shaped exactly as `post-log`'s `payload` takes one."""
    return {"schema": SCHEMA_ID, "task": "PROJ-1", **fields}


def _metrics_comment(**fields: Any) -> str:
    """The assembled body `post-log` produces for that record, byte for byte.

    Still built here rather than read back off the tool because the adversarial cases below deform it
    into shapes no tool can produce — an unclosed fence, CRLF endings, a record in the info string —
    and they have to start from the real thing to be deformations of it at all.
    """
    return "# Claude Code ship metrics\n\n```json\n" + json.dumps(_metrics_payload(**fields), indent=2) + "\n```\n"


def _refused(body: str) -> str:
    """The validator's refusal message for `body`, taken from a direct call — no client, no adapter.

    These cases belong to the validator, not to any one tool. They reached it through `post-comment`'s
    free-form `body` while one existed; that parameter is gone, and routing them through a tool that
    now *assembles* its body would test the assembly rather than the check. Calling it directly keeps
    every case exactly as adversarial as it was, and a body that is wrongly accepted fails here as a
    missing exception rather than as a write that happened.
    """
    with pytest.raises(server.ToolError) as refusal:
        server._validate_machine_log(body)
    return str(refusal.value)


ALL_NULLS = {
    "pr_url": None,
    "plan_divergence_count": None,
    "deviations_declined": None,
    "ci_fix_rounds": None,
    "review_fix_rounds": None,
    "gate_rounds_total": None,
    "review_findings_accepted": None,
    "review_findings_rejected": None,
    "gate_false_pass": None,
    "gate_false_pass_reason": None,
    "post_merge_defect": None,
    "rollback": None,
    "lead_time_seconds": None,
}
"""Every optional field explicitly null — the shape a run with nothing yet known posts.

Pinned as a whole rather than field by field because the design invariant is about the set: a field
that stopped accepting `null` would make an honest unknown unrecordable, and the workflow's documented
answer to "we do not know yet" is exactly this body.
"""


@pytest.mark.anyio
async def test_an_all_nulls_ship_metrics_payload_is_accepted(monkeypatch):
    """`null` means unknown and must stay postable: converting one to zero is the failure mode."""
    recorder = _Recorder()
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool(
            "post-log",
            {"issue": "PROJ-1", "title": "Claude Code ship metrics", "payload": _metrics_payload(**ALL_NULLS)},
        )
    assert result.is_error is False, result.content
    assert recorder.calls[0][1] == ("PROJ-1", _metrics_comment(**ALL_NULLS)), recorder.calls


@pytest.mark.anyio
async def test_a_record_from_before_the_gate_round_fields_existed_still_posts(monkeypatch):
    """Counts added to this schema must not make the records already on tasks unpostable.

    The case that matters is a correction re-posting an older comment: the omitted fields have to fall
    through to their defaults and stay absent from the body, not appear as zeros nobody measured. That
    covers `gate_rounds_budget_base` too, which `ALL_NULLS` never carries because it rejects `null`.
    """
    older = {name: value for name, value in ALL_NULLS.items() if name != "gate_rounds_total"}
    assert "gate_rounds_budget_base" not in older, "the never-null budget base must be omitted here too"
    recorder = _Recorder()
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool(
            "post-log",
            {"issue": "PROJ-1", "title": "Claude Code ship metrics", "payload": _metrics_payload(**older)},
        )
    assert result.is_error is False, f"a pre-change metrics record was refused: {result.content}"
    assert recorder.calls[0][1] == ("PROJ-1", _metrics_comment(**older)), recorder.calls


@pytest.mark.anyio
async def test_a_record_carrying_the_retired_transcript_attachment_still_posts(monkeypatch):
    """A correction re-posting a record written while transcript upload existed must not be refused."""
    older = {**ALL_NULLS, "transcript_attachment": None}
    recorder = _Recorder()
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool(
            "post-log",
            {"issue": "PROJ-1", "title": "Claude Code ship metrics", "payload": _metrics_payload(**older)},
        )
    assert result.is_error is False, f"a pre-removal metrics record was refused: {result.content}"


@pytest.mark.anyio
async def test_post_log_validates_the_payload_it_serialises_before_the_adapter_is_touched(monkeypatch):
    """Taking the record as an object must not become a way past the schema check.

    Composing the block inside the tool removes every malformed-*string* shape the cases below cover,
    which is the point — but it would be worth nothing if a caller could put a wrong-shaped record in
    an object and have the tool fence it into something that looks authoritative.
    """
    monkeypatch.setattr(server.tracker, "adapter", pytest.fail)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool(
            "post-log",
            {
                "issue": "PROJ-1",
                "title": "Claude Code ship metrics",
                "payload": _metrics_payload(ci_fix_rounds=-1),
            },
        )
    assert result.is_error is True, f"a malformed metrics record was posted: {result.content}"
    assert SCHEMA_ID in _text(result), f"the refusal must name the schema it checked: {_text(result)}"


@pytest.mark.parametrize(
    ("case", "body"),
    [
        ("no task at all", '# Claude Code ship metrics\n\n```json\n{"schema": "' + SCHEMA_ID + '"}\n```\n'),
        ("misspelled field", _metrics_comment(ci_fix_round=2)),
        ("null where the field is never null", _metrics_comment(human_review_defects=None)),
        ("a count below zero", _metrics_comment(ci_fix_rounds=-1)),
        ("a gate-round count below zero", _metrics_comment(gate_rounds_total=-1)),
        ("a gate-round budget base below zero", _metrics_comment(gate_rounds_budget_base=-1)),
        ("null where the budget base is never null", _metrics_comment(gate_rounds_budget_base=None)),
        ("null where the checkpoint flag is never null", _metrics_comment(pregate_checkpoint_declared=None)),
        ("a checkpoint round-trip count below zero", _metrics_comment(pregate_checkpoint_changes_requested=-1)),
        ("a corrected gate verdict with no reason", _metrics_comment(gate_false_pass=True)),
        ("a string where a count belongs", _metrics_comment(review_fix_rounds="two")),
        ("json the fence holds but nothing parses", _metrics_comment().replace('"PROJ-1"\n', '"PROJ-1",\n')),
        ("no fence at all, because the body is CRLF", _metrics_comment().replace("\n", "\r\n")),
        ("the block pasted as prose with no fence", _metrics_comment().replace("```json\n", "").replace("\n```", "")),
        (
            "two fenced blocks and neither is the log",
            "# Claude Code ship metrics\n\n```bash\ngit status --short\n```\n\n"
            + '```json\n{"schema": "shipyard.claude_usage.v1"}\n```\n'
            + f"The {SCHEMA_ID} block was meant to be here.\n",
        ),
    ],
)
def test_a_malformed_ship_metrics_body_is_refused_before_anything_is_posted(case, body):
    """The check runs before any write, so a bad shape never becomes a comment.

    Raising is the assertion that matters: a validation running *after* the write would report an
    error having already posted the malformed comment.
    """
    assert SCHEMA_ID in _refused(body), f"the refusal for {case} must name the schema it checked"


def test_a_second_block_claiming_the_schema_is_refused_rather_than_validated_off_the_first():
    """Two candidate blocks are ambiguous, and a first-match check posts the one it never looked at.

    The body quotes a prior valid metrics block for comparison and then carries the log it actually
    means to post, which is malformed. Validating the first match accepts the comment and lands the
    second block unchecked — the same unvalidated-log incident, wearing a valid block as cover.
    """
    body = (
        "TL;DR: compare against last time's numbers.\n\n"
        + _metrics_comment(ci_fix_rounds=1)
        + "\nAnd this run:\n\n"
        + _metrics_comment(ci_fix_rounds=-1)
    )
    text = _refused(body)
    assert SCHEMA_ID in text and "2" in text, (
        f"the refusal must name the schema and how many candidate blocks it found: {text}"
    )


def test_a_second_block_claiming_the_schema_but_not_parsing_is_refused_not_silently_dropped():
    """The candidate tally must arm on a block's raw text, or an unparseable block is invisible twice.

    Counting only blocks that *parsed* into a matching object drops a malformed one from both the
    ambiguity count and the schema check, so the valid block beside it validates alone and the comment
    posts carrying an unread machine log — the bypass this validation exists to close, one level down
    from the body-level "names the id" arming that already refuses a lone unparseable block.
    """
    unparseable = _metrics_comment().replace('"PROJ-1"\n', '"PROJ-1",\n')
    assert SCHEMA_ID in unparseable and '"PROJ-1",' in unparseable, "the second block must claim the id and not parse"
    text = _refused(_metrics_comment(ci_fix_rounds=1) + "\nAnd this run:\n\n" + unparseable)
    assert SCHEMA_ID in text and "2" in text, (
        f"the refusal must name the schema and count the unparseable block too: {text}"
    )


def _claiming_json_that_does_not_parse() -> str:
    """JSON naming the schema id that `json.loads` refuses, asserted rather than assumed.

    A spelling that still parsed would quietly turn every test using it into a no-op.
    """
    text = json.dumps({"schema": SCHEMA_ID, "task": "PROJ-1"}, indent=2).replace('"PROJ-1"\n', '"PROJ-1",\n')
    with pytest.raises(json.JSONDecodeError):
        json.loads(text)
    return text


@pytest.mark.parametrize(
    ("case", "tail"),
    [
        ("a fence that is never closed", "```json\n{block}\n"),
        ("a closing marker with text after it", "```json\n{block}\n``` end\n"),
        ("a tilde fence that is never closed", "~~~json\n{block}\n"),
    ],
)
def test_a_fence_invisible_block_claiming_the_schema_is_refused_beside_a_valid_log(case, tail):
    """A claiming block `FENCE` cannot see at all is the bypass one level below the raw-text tally.

    Counting candidates off `FENCE` matches only sees blocks whose closing marker is a bare fence on
    its own line, so an unclosed fence, or one whose closing marker carries trailing text, is neither
    a candidate nor an ambiguity and the valid block beside it validates alone. It still renders as a
    second code block once the body goes through `markdown_to_adf`, landing exactly as authoritative
    as the block that was checked.
    """
    body = _metrics_comment() + "\nAnd this run:\n\n" + tail.format(block=_claiming_json_that_does_not_parse())
    assert SCHEMA_ID in _refused(body), f"the refusal for {case} must name the schema it checked"


@pytest.mark.anyio
async def test_a_fence_invisible_block_that_never_names_the_schema_still_posts(monkeypatch):
    """The outside-the-fences check must arm on the id, not on unfenced text being malformed.

    Broken JSON quoted without a closing fence is ordinary postmortem prose, and the narrowing that
    keeps a properly fenced unrelated block postable has to hold for an unfenced one too.
    """
    recorder = _Recorder()
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    body = _metrics_comment() + '\nThe payload that failed:\n\n```json\n{"schema": "other.v1", "a": 1,}\n'
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("update-issue", {"issue": "PROJ-1", "body": body})
    assert result.is_error is False, f"an unfenced block naming no schema must not arm the check: {result.content}"
    assert recorder.calls[0][1] == ("PROJ-1", body), "the body must reach the adapter byte-for-byte"


def test_a_record_in_the_fence_info_string_is_refused_beside_the_block_it_hides_behind():
    """A fence's opening line is not its content, so a log parked there was validated by nothing.

    `FENCE`'s content group starts after the first newline: whatever sits after the marker on the
    opening line is the info-string position, conventionally a language tag, and the pattern allows
    anything there. Tallying candidates off the whole match counts the fence once for an id seen in
    that text, then validates only the content, and the info string's own record posts unread —
    rendering as part of the code block's first line, as authoritative as what was checked.
    """
    body = (
        f'```json {{"schema": "{SCHEMA_ID}", "task": "AM-9999", "human_review_defects": 99}}\n'
        f'{{"schema": "{SCHEMA_ID}", "task": "AM-1236"}}\n'
        "```\n"
    )
    text = _refused(body)
    assert SCHEMA_ID in text and "2" in text, (
        f"the refusal must name the schema and count the info string's record too: {text}"
    )


def test_an_info_string_naming_the_schema_over_content_that_does_not_is_refused_as_carrying_no_block():
    """The degenerate half of the same split: the only mention of the id is in a non-content position.

    Nothing here is a candidate block — the content parses but is not a machine log — so this is the
    "names the id, carries no block" case, not the ambiguity case. Pinning *which* refusal it gets is
    the point: reading it as ambiguous would tell the caller to remove a second block that isn't there.
    """
    text = _refused(f'```json {{"schema": "{SCHEMA_ID}"}}\n{{"task": "AM-1236"}}\n```\n')
    assert "carries no fenced block that parses as one" in text, (
        f"one mention in a non-content position is the no-valid-block refusal, not ambiguity: {text}"
    )


@pytest.mark.anyio
async def test_a_valid_log_whose_info_string_carries_more_than_a_language_tag_still_posts(monkeypatch):
    """Leaving the info string to the stray-mention check must stay a no-op on info strings as such.

    The refusals above turn on the info string *naming this id*, not on it holding anything beyond the
    bare language tag — a fence annotated with a title or a highlight directive is ordinary Markdown.
    """
    recorder = _Recorder()
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    body = _metrics_comment().replace("```json\n", '```json title="ship metrics"\n')
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("update-issue", {"issue": "PROJ-1", "body": body})
    assert result.is_error is False, f"an annotated info string must not arm the check: {result.content}"
    assert recorder.calls[0][1] == ("PROJ-1", body), "the body must reach the adapter byte-for-byte"


@pytest.mark.anyio
async def test_an_unrelated_malformed_block_beside_a_valid_log_still_posts(monkeypatch):
    """The raw-text tally must stay narrow: a broken block that never names this id is not a candidate.

    Arming on raw text is one step away from rejecting any comment that happens to quote broken JSON
    next to a valid metrics log, which would make the check unusable for exactly the postmortem
    comments it is meant to accompany.
    """
    recorder = _Recorder()
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    body = _metrics_comment() + '\nThe payload that failed:\n\n```json\n{"schema": "other.v1", "a": 1,}\n```\n'
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("update-issue", {"issue": "PROJ-1", "body": body})
    assert result.is_error is False, f"an unrelated malformed block must not be a candidate: {result.content}"
    assert recorder.calls[0][1] == ("PROJ-1", body), "the body must reach the adapter byte-for-byte"


def _escaped_id() -> str:
    """The schema id with its last character written as a `\\u` escape, so no literal id is present.

    Both halves are asserted rather than assumed: an escape that did not decode to the id, or one that
    still held it literally, would turn every test below into a check of the case it exists to defeat.
    """
    escaped = SCHEMA_ID[:-1] + "\\u00" + format(ord(SCHEMA_ID[-1]), "x")
    assert json.loads(f'"{escaped}"') == SCHEMA_ID, f"{escaped} must decode to the schema id"
    assert SCHEMA_ID not in escaped, f"{escaped} must not name the schema id literally"
    return escaped


def _escaped_metrics_block(**fields: Any) -> str:
    """A fenced metrics record whose `schema` value is escaped, hand-built to keep the escape intact."""
    written = "".join(f', "{name}": {json.dumps(value)}' for name, value in fields.items())
    return '```json\n{"schema": "' + _escaped_id() + '"' + written + "}\n```\n"


def test_a_record_that_escapes_the_schema_id_is_still_validated():
    """A record claiming the id only through a `\\u` escape is validated, not waved through.

    Two identity rules — a parse for what counts as the record, literal text for what arms the check —
    leave a gap, because JSON can spell one string many ways: a body with no literal occurrence of the
    id arms nothing and posts unread. `json.loads` normalises the escape, so it is a claim by every
    definition except the literal one.
    """
    body = _escaped_metrics_block(task="   ", ci_fix_rounds=-7, ci_fix_round=2)
    assert SCHEMA_ID not in body, f"the escaped body must not arm a literal-text check: {body}"
    text = _refused(body)
    assert "does not match the schema" in text, f"the escaped record must be validated, not merely refused: {text}"
    assert "ci_fix_round" in text, f"the refusal must name the misspelled field it rejected: {text}"
    # `extra="forbid"` fails before the model validators run, so only the same record without the
    # misspelled field shows the escaped content reaching them: the blank `task` raises first.
    rest = _refused(_escaped_metrics_block(task="   ", ci_fix_rounds=-7))
    assert "cannot be blank" in rest, f"an escaped record must be checked field by field like any other: {rest}"


@pytest.mark.anyio
async def test_a_valid_record_that_escapes_the_schema_id_posts(monkeypatch):
    """Deciding identity on the parsed value means *validating* escaped records, not refusing them.

    The counterweight to the test above: a record is judged by what it says, so an escaped spelling of
    the id is a machine log to check against the schema like any other, and one that passes posts.
    """
    recorder = _Recorder()
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    body = _escaped_metrics_block(task="PROJ-1", ci_fix_rounds=1)
    assert SCHEMA_ID not in body, f"the escaped body must not arm a literal-text check: {body}"
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("update-issue", {"issue": "PROJ-1", "body": body})
    assert result.is_error is False, f"a valid escaped record must post: {result.content}"
    assert recorder.calls[0][1] == ("PROJ-1", body), "the body must reach the adapter byte-for-byte"


def test_an_escaped_second_record_is_counted_beside_a_literal_valid_one():
    """The tally has to see an escaped claim too, or a valid block is cover for one nobody read.

    A literal valid log beside an escaped record correcting the gate verdict with no reason: counting
    claims by literal text found only the first, validated it alone, and posted a `gate_false_pass`
    the schema would have rejected — the ambiguity case wearing an escape instead of a trailing comma.
    """
    body = (
        _metrics_comment() + "\nAnd the correction:\n\n" + _escaped_metrics_block(task="PROJ-1", gate_false_pass=True)
    )
    text = _refused(body)
    assert SCHEMA_ID in text and "2" in text, (
        f"the refusal must name the schema and count the escaped record too: {text}"
    )


@pytest.mark.parametrize(
    ("case", "wrapper"),
    [("wrapped in an array", "[{inner}]"), ("nested under a key", '{{"log": {inner}}}')],
)
def test_an_escaped_record_one_level_down_is_still_a_claim(case, wrapper):
    """Identity is one rule at every depth, or the gap reopens exactly one level lower.

    A literal `[{"schema": "shipyard.ship_metrics.v1", ...}]` is already refused, caught by the
    raw-text fallback on the block's content. Checking the parsed value only at the top level would
    let the *escaped* spelling of that same block post unread — the same two-rules asymmetry, one
    nesting deep. Counted, never validated: what a machine log is stays the top-level object.
    """
    inner = '{"schema": "' + _escaped_id() + '", "task": "   ", "ci_fix_round": 2}'
    body = "```json\n" + wrapper.format(inner=inner) + "\n```\n"
    assert SCHEMA_ID not in body, f"the escaped body must not arm a literal-text check: {body}"
    assert "carries no fenced block that parses as one" in _refused(body), (
        f"a buried claim {case} is the no-block refusal, not a validated record"
    )


def _claiming_record(spelling: str) -> str:
    """The counterexample record — blank task, a negative count, a misspelled field — with `spelling`
    as its `schema` value, hand-built so an escaped spelling survives into the body verbatim."""
    return '{"schema": "' + spelling + '", "task": "   ", "ci_fix_rounds": -7, "ci_fix_round": 2}'


@pytest.mark.parametrize(
    ("case", "shape"),
    [
        ("a fence that is never closed", "```json\n{record}\n"),
        ("a closing marker with text after it", "```json\n{record}\n``` end\n"),
        ("CRLF line endings, so nothing closes the fence", "```json\r\n{record}\r\n```\r\n"),
        ("a BOM before the JSON the fence does close around", "```json\n﻿{record}\n```\n"),
        ("no fence at all, the record pasted as prose", "The log:\n\n{record}\n"),
        ("a closed fence whose content parses cleanly", "```json\n{record}\n```\n"),
    ],
)
def test_an_escaped_id_earns_the_same_answer_as_a_literal_one_in_every_shape(case, shape):
    """One identity rule means the *same* answer for both spellings of the id, in every body shape.

    Deciding identity on the parsed value covers only the shapes where a parse happens: a properly
    closed fence holding clean JSON. Every other shape here — unclosed and trailing-text fences, a CRLF
    body, a BOM the fence does close around, unfenced prose — falls back to a literal substring search
    for the id, which an escaped spelling never matches.

    Pinned as literal-versus-escaped pairs rather than as expected messages: what goes wrong is the two
    spellings diverging, not the wording of either answer.
    """
    literal = shape.format(record=_claiming_record(SCHEMA_ID))
    escaped = shape.format(record=_claiming_record(_escaped_id()))
    assert SCHEMA_ID not in escaped, f"the escaped body must not arm a literal-text check: {escaped}"
    answers = [_refused(body) for body in (literal, escaped)]
    assert answers[0] == answers[1], f"{case} answers the two spellings differently: {answers[0]!r} vs {answers[1]!r}"


@pytest.mark.parametrize(
    ("case", "payload"),
    [
        ("an integer past the digit limit", "1" * 5_000),
        ("brackets nested past the decoder's stack", "[" * 100_000),
    ],
)
def test_content_json_cannot_parse_at_all_is_a_refusal_not_a_crash(case, payload):
    """`json.loads` fails in three ways, and only one of them is a `JSONDecodeError`.

    A digit string past `sys.int_info.str_digits_check_threshold` raises a bare `ValueError`, and
    nesting past the decoder's recursive descent raises `RecursionError`. Catching only the decode error
    let a body choose which uncaught exception escaped the tool instead of being answered as content
    that does not parse — which is the fallback path, and a refusal.
    """
    body = f'```json\n{{"schema": "{SCHEMA_ID}", "n": {payload}\n```\n'
    assert "carries no fenced block that parses as one" in _refused(body), (
        f"{case} must be answered as unparseable content, not as an uncaught exception"
    )


def test_unescaping_stays_linear_on_a_large_body():
    """Undoing escapes must not reintroduce the cost the linear fence scan removed.

    The substitution is a fixed-width match with nothing to backtrack into, so both a body that is
    almost entirely escapes and one holding none at all cost a single pass. Same loose bound as the
    fence scan's, and for the same reason: these measure in milliseconds.
    """
    for case, body in [
        ("all escapes", f"The {SCHEMA_ID} log:\n" + "\\u0041" * 100_000),
        ("no escapes", f"The {SCHEMA_ID} log:\n" + "a" * 600_000),
    ]:
        start = time.perf_counter()
        with pytest.raises(server.ToolError, match="carries no fenced block"):
            server._validate_machine_log(body)
        assert time.perf_counter() - start < 2.0, f"unescaping {case} is not a single linear pass"


def test_fence_detection_stays_linear_on_a_body_of_unclosed_openers():
    """The scan is linear, and this is the body that proves it: 40,000 openers that never close.

    The backtracking pattern this replaced took 91 seconds here, because a lazy match reaching for the
    next closing marker re-scans the rest of the body once per opener. `_validate_machine_log` runs
    synchronously inside the `post_comment` coroutine, so that is not one slow call but the whole
    server's event loop wedged for every concurrent tool call by one malformed comment.
    """
    body = f"The {SCHEMA_ID} log was meant to go here:\n" + "```json\n" * 40_000
    start = time.perf_counter()
    with pytest.raises(server.ToolError, match="carries no fenced block"):
        server._validate_machine_log(body)
    # Loose on purpose (the scan measures in single-digit milliseconds): a slow runner must not make
    # this flaky, while a quadratic regression still fails it by three orders of magnitude.
    assert time.perf_counter() - start < 2.0, "fence detection is backtracking again, not scanning"

    start = time.perf_counter()
    server._validate_machine_log("```json\n" * 40_000)
    assert time.perf_counter() - start < 2.0, "a body that claims nothing must not be scanned at all"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("case", "body"),
    [
        ("plain prose", "TL;DR: the gate passed."),
        ("a different machine log", '# Claude Code usage\n\n```json\n{"schema": "shipyard.claude_usage.v1"}\n```'),
        ("prose about metrics that names no schema", "TL;DR: the ship metrics log is on the task."),
        ("a fenced block that is not JSON", "```bash\ngit status --short\n```"),
        ("a valid log beside an unrelated fenced block", _metrics_comment() + "\n```bash\ngit log -1\n```\n"),
    ],
)
async def test_a_body_that_is_not_a_ship_metrics_log_passes_through_unvalidated(monkeypatch, case, body):
    """A body that never names this schema is not this validation's business, whatever else it holds.

    The boundary moved with the bypass fix: naming the schema id now demands a block that validates,
    so what proves the check stays narrow is a body that talks about metrics without claiming the id.
    """
    recorder = _Recorder()
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("update-issue", {"issue": "PROJ-1", "body": body})
    assert result.is_error is False, f"{case} must post unchanged: {result.content}"
    assert recorder.calls[0][1] == ("PROJ-1", body), f"{case} must reach the adapter byte-for-byte"


@pytest.mark.anyio
@pytest.mark.parametrize("line", ["", "  ", "one\ntwo", "one\n", "one\r\ntwo", "one\u2028two"])
async def test_a_line_that_is_empty_or_more_than_one_is_refused_before_any_tracker_call(monkeypatch, line):
    monkeypatch.setattr(server.tracker, "adapter", pytest.fail)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("add-line", {"issue": "PROJ-1", "line": line})
    assert result.is_error is True, f"{line!r} was accepted: {result.content}"


BODY_WRITES = [
    ("update-issue", lambda body: {"issue": "PROJ-1", "body": body}),
    ("create-issue", lambda body: {"issue_type": "task", "title": "T", "body": body}),
]
"""Every tool that writes a caller-supplied body, and the arguments that carry one.

The machine-log gate is the body's, not the comment's: a log written into an issue body is the same
unvalidated-metrics incident, so each of these writes has to refuse what `post-comment` refuses.
"""

ADD_LINE = ("add-line", lambda line: {"issue": "PROJ-1", "line": line})
"""Apart from `BODY_WRITES`, whose ordinary bodies have more than one line."""


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("tool", "arguments"), [*BODY_WRITES, ADD_LINE], ids=[*(t for t, _ in BODY_WRITES), "add-line"]
)
@pytest.mark.parametrize(
    ("case", "body"),
    [
        ("a count below zero", _metrics_comment(ci_fix_rounds=-1)),
        ("json the fence holds but nothing parses", _metrics_comment().replace('"PROJ-1"\n', '"PROJ-1",\n')),
        ("two candidate blocks and no way to choose", _metrics_comment() + "\n" + _metrics_comment(ci_fix_rounds=1)),
    ],
)
async def test_a_malformed_ship_metrics_body_is_refused_by_every_write_not_only_comments(
    monkeypatch, tool, arguments, case, body
):
    """The gate belongs to the body, so a body write must refuse a log a comment would have refused.

    Validation reached only from `post-comment` leaves an issue body as an unguarded second route for
    exactly the malformed log the gate exists to stop.
    """
    monkeypatch.setattr(server.tracker, "adapter", pytest.fail)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool(tool, arguments(body))
    assert result.is_error is True, f"{tool} accepted {case}: {result.content}"
    assert SCHEMA_ID in _text(result), f"the refusal for {case} must name the schema it checked"


@pytest.mark.anyio
@pytest.mark.parametrize(("tool", "arguments"), BODY_WRITES, ids=[t for t, _ in BODY_WRITES])
async def test_an_ordinary_body_still_reaches_the_adapter_unchanged(monkeypatch, tool, arguments):
    """The gate is a no-op for a body that claims nothing, which is nearly every body these writes take."""
    recorder = _Recorder()
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    body = "TL;DR: prose about the ship metrics log, claiming no schema.\n\n```bash\ngit log -1\n```\n"
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool(tool, arguments(body))
    assert result.is_error is False, f"{tool} refused an ordinary body: {result.content}"
    _verb, args, kwargs = recorder.calls[0]
    assert body in (*args, *kwargs.values()), f"{tool} must pass the body through byte-for-byte: {recorder.calls}"


@pytest.mark.anyio
async def test_create_issue_still_accepts_no_body_at_all(monkeypatch):
    """`create-issue`'s body defaults to `""`, and the gate must not turn an omitted body into a refusal."""
    recorder = _Recorder()
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("create-issue", {"issue_type": "task", "title": "T"})
    assert result.is_error is False, result.content
    assert recorder.calls[0][2]["body"] == "", recorder.calls


SENTINEL = "sy-check-env-sentinel-9f3a1c"
"""A value distinctive enough that grepping a whole tool result for it is a sufficient leak test."""


@pytest.mark.anyio
@pytest.mark.parametrize("present", [True, False], ids=["set", "unset"])
async def test_check_env_reports_presence_and_never_the_value(monkeypatch, present):
    """Presence has to be reported correctly, and the value must appear nowhere in the result.

    Serialising the entire result and searching it for the sentinel is the assertion, rather than
    checking one field: the whole point of the tool is that no field, no error string and no log line
    can carry the value, so what gets pinned is the absence of the value from all of it.
    """
    if present:
        monkeypatch.setenv("SY_CHECK_ENV_PROBE", SENTINEL)
    else:
        monkeypatch.delenv("SY_CHECK_ENV_PROBE", raising=False)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("check_env", {"name": "SY_CHECK_ENV_PROBE"})
    assert result.is_error is False, result.content
    assert _payload(result) == {"name": "SY_CHECK_ENV_PROBE", "present": present}, _payload(result)
    assert SENTINEL not in str(result), f"the variable's value reached the tool result: {result}"


@pytest.mark.anyio
async def test_check_env_refuses_a_blank_name_without_naming_a_value(monkeypatch):
    """A whitespace-only name is refused like every other required argument, and the error leaks nothing."""
    monkeypatch.setenv("SY_CHECK_ENV_PROBE", SENTINEL)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("check_env", {"name": " \n"})
    assert result.is_error is True, result.content
    assert SENTINEL not in _text(result), f"the refusal carried a value: {_text(result)}"


@pytest.mark.anyio
async def test_check_env_reads_an_empty_variable_as_unset(monkeypatch):
    """A variable exported empty holds no credential, so reporting it as set would be a false all-clear."""
    monkeypatch.setenv("SY_CHECK_ENV_PROBE", "")
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("check_env", {"name": "SY_CHECK_ENV_PROBE"})
    assert _payload(result)["present"] is False, _payload(result)


AGENT_DETAIL = "agent-facing detail, nothing sensitive here."
"""`post-comment`'s other required half, held constant so the assertions turn on the scrubbed one."""

SCRUB_WRITES = [
    ("post-comment", lambda text: {"issue": "PROJ-1", "human": text, "agent_detail": AGENT_DETAIL}),
    *BODY_WRITES,
]
"""Every tool that takes caller-supplied prose, the comment write included.

`BODY_WRITES` leaves `post-comment` out because the machine-log gate drives it separately, but the
scrub is one shared helper serving all three writes — and a helper wired into two of the three sites
is precisely the half-fixed duplicate this closes, so every write that takes prose is asserted.

`post-comment` no longer takes a `body`, so what it is handed here is the `human` half and what
reaches the adapter is the assembled two-part string — which is why the assertions below compare
against `_assembled`, never against the text passed in.
"""


def _assembled(tool: str, text: str) -> str:
    """The body a `SCRUB_WRITES` entry actually sends for `text`, assembly included.

    Only `post-comment` assembles; the other two pass their body through, so this is the identity for
    them. Written as one helper because the alternative — comparing against the raw input — is exactly
    the assertion that would stop noticing if the separator or the second half went missing.
    """
    if tool == "post-comment":
        return text.strip() + server._AGENT_DETAIL_OPEN + AGENT_DETAIL + server._AGENT_DETAIL_CLOSE
    return text


FAKE_SECRET_VAR = "SY_TEST_FAKE_TOKEN"
"""A test-only variable name, credential-shaped by the same word heuristic discovery uses.

Never the real declared credential: reading an actual token here would put it one failure message
away from a permanent transcript, which is the leak the code under test exists to prevent.
"""

FAKE_SECRET = "sy-fake-token-3d91f7-not-a-credential"
"""Past the 6-character discovery floor, and distinctive enough that grepping a whole result is sound."""


def _body_sent(recorder: _Recorder) -> str:
    """The body the adapter was actually handed, whether the tool passed it positionally or by name."""
    _verb, args, kwargs = recorder.calls[0]
    return str(kwargs["body"] if "body" in kwargs else args[-1])


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("tool", "arguments"), [*SCRUB_WRITES, ADD_LINE], ids=[*(t for t, _ in SCRUB_WRITES), "add-line"]
)
async def test_a_known_credential_value_never_reaches_the_adapter_through_a_body(monkeypatch, tool, arguments):
    """The gap this closes: three writes handed a caller's body to the tracker with no scrub at all.

    Bodies are assembled out of command output and transcript text, so a credential landing in one is a
    routine accident rather than an exotic one — and a posted comment is durable, visible to everyone
    with issue access, and not made safe again by deleting it.
    """
    monkeypatch.setenv(FAKE_SECRET_VAR, FAKE_SECRET)
    recorder = _Recorder()
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    text = f"TL;DR: the run exported {FAKE_SECRET} and then logged {FAKE_SECRET} again."
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool(tool, arguments(text))
    assert result.is_error is False, result.content
    sent = _body_sent(recorder)
    # The load-bearing assertion is the value's absence; the marker below only proves the scrub ran.
    assert FAKE_SECRET not in sent, f"{tool} handed the credential straight to the tracker"
    assert sent.count(f"<REDACTED:{FAKE_SECRET_VAR}>") == 2, f"{tool} redacted only part of the body: {sent}"
    report = _payload(result)["scrub"]
    assert report["scrubbed_vars"] == [FAKE_SECRET_VAR], report
    assert report["redactions"] == 2, report
    assert FAKE_SECRET not in str(result), "the result disclosed the value it had just redacted"


@pytest.mark.anyio
@pytest.mark.parametrize(("tool", "arguments"), SCRUB_WRITES, ids=[t for t, _ in SCRUB_WRITES])
async def test_a_body_holding_no_known_secret_is_written_byte_for_byte(monkeypatch, tool, arguments):
    """Nearly every body is this one, so a scrub that finds nothing has to be invisible."""
    monkeypatch.delenv(FAKE_SECRET_VAR, raising=False)
    monkeypatch.setattr(server.config, "adapter_map", lambda: {})
    recorder = _Recorder()
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    text = "TL;DR: ordinary prose.\n\n```bash\ngit log -1\n```\n"
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool(tool, arguments(text))
    assert result.is_error is False, result.content
    assert _body_sent(recorder) == _assembled(tool, text), f"{tool} rewrote prose holding nothing to redact"
    assert _payload(result)["scrub"] == {
        "scrubbed_vars": [],
        "redactions": 0,
        "declared_absent_from_env": [],
        "declared_below_length_floor": [],
    }, _payload(result)


@pytest.mark.anyio
async def test_post_log_scrubs_its_title_and_its_serialised_payload_alike(monkeypatch):
    """Off the `SCRUB_WRITES` table because its shape is different, and asserted because it is.

    A machine log is assembled from command output and transcript numbers, so a credential landing in
    a payload value is the same routine accident as one landing in prose. The scrub runs on the
    serialised text rather than on the object, so this also pins that the *sent* body is the text that
    was scrubbed and not a re-serialisation of the original.
    """
    monkeypatch.setenv(FAKE_SECRET_VAR, FAKE_SECRET)
    recorder = _Recorder()
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool(
            "post-log",
            {"issue": "PROJ-1", "title": f"Usage for {FAKE_SECRET}", "payload": {"token": FAKE_SECRET, "runs": 2}},
        )
    assert result.is_error is False, result.content
    sent = _body_sent(recorder)
    assert FAKE_SECRET not in sent, "post-log handed the credential straight to the tracker"
    assert sent.count(f"<REDACTED:{FAKE_SECRET_VAR}>") == 2, f"post-log redacted only part of the log: {sent}"
    assert _payload(result)["scrub"]["redactions"] == 2, _payload(result)
    assert FAKE_SECRET not in str(result), "the result disclosed the value it had just redacted"


@pytest.mark.anyio
async def test_pr_comment_scrubs_the_body_and_forwards_every_argument(monkeypatch):
    """Off the `SCRUB_WRITES` table: it bypasses the tracker adapter, so it is pinned at its own seam."""
    monkeypatch.setenv(FAKE_SECRET_VAR, FAKE_SECRET)
    sent: list[tuple] = []

    def post(*args):
        sent.append(args)
        return {"url": "https://h/o/r/pull/9#issuecomment-1", "id": 1, "session": args[2]}

    monkeypatch.setattr(server.pr_comments, "post", post)
    arguments = {"pr_url": "https://h/o/r/pull/9", "session": "s", "reply_to": 5}
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("pr_comment", {**arguments, "body": f"{FAKE_SECRET} and {FAKE_SECRET}"})
    assert result.is_error is False, result.content
    (args,) = sent
    assert FAKE_SECRET not in args[1], "pr_comment handed the credential to the code host"
    assert args[1].count(f"<REDACTED:{FAKE_SECRET_VAR}>") == 2, args[1]
    assert (args[0], args[2], args[3]) == ("https://h/o/r/pull/9", "s", 5), args
    assert _payload(result)["scrub"]["redactions"] == 2, _payload(result)
    assert FAKE_SECRET not in str(result), "the result disclosed the value it had just redacted"

    async with mcp.Client(server.mcp) as client:
        split = {**arguments, "body": "Two findings.", "agent_detail": f"HEAD {FAKE_SECRET}"}
        assert (await client.call_tool("pr_comment", split)).is_error is False
    lead, _, detail = sent[-1][1].partition(server._AGENT_DETAIL_OPEN)
    assert (lead, detail) == ("Two findings.", f"HEAD <REDACTED:{FAKE_SECRET_VAR}>\n\n</details>\n"), sent[-1]

    def refuse(*_args):
        raise server.pr_comments.CommentError("refused: may already be posted")

    monkeypatch.setattr(server.pr_comments, "post", refuse)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("pr_comment", {**arguments, "body": "x"})
    assert result.is_error is True, "a CommentError must come back as a tool error"
    assert "may already be posted" in _text(result), _text(result)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("tool", "arguments", "field"),
    [
        ("create-issue", lambda v: {"issue_type": "task", "title": f"TL;DR: {v} leaked", "body": "b"}, "title"),
        ("add-label", lambda v: {"issue": "PROJ-1", "label": v}, "label"),
    ],
    ids=["create-issue-title", "add-label-label"],
)
async def test_every_caller_supplied_field_is_scrubbed_not_only_the_body(monkeypatch, tool, arguments, field):
    """A write's other caller-supplied strings are the same class of value as its body.

    A scrub wired to `body` alone hands a credential pasted into `create-issue`'s `title` to the adapter
    verbatim, while the report beside it says `redactions: 1` and reads as full coverage of the write. A
    title is durable, echoed by every search result and every failed write, and not made safe again by
    editing it; `add-label`'s `label` is the same shape at lower volume.
    """
    monkeypatch.setenv(FAKE_SECRET_VAR, FAKE_SECRET)
    recorder = _Recorder()
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool(tool, arguments(FAKE_SECRET))
    assert result.is_error is False, result.content
    _verb, args, kwargs = recorder.calls[0]
    sent = str(kwargs.get(field) or args[0 if tool == "create-issue" else 1])
    assert FAKE_SECRET not in sent, f"{tool} handed the credential to the tracker through {field}"
    assert f"<REDACTED:{FAKE_SECRET_VAR}>" in sent, f"{tool} did not scrub {field}: {sent}"
    assert FAKE_SECRET not in str(result), "the result disclosed the value it had just redacted"


@pytest.mark.anyio
async def test_one_scrub_report_counts_every_field_of_a_write_not_just_the_body(monkeypatch):
    """A count covering some of a write's fields is worse than none: it is read as covering all of them."""
    monkeypatch.setenv(FAKE_SECRET_VAR, FAKE_SECRET)
    monkeypatch.setattr(server.config, "adapter_map", lambda: {})
    recorder = _Recorder()
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool(
            "create-issue",
            {
                "issue_type": "task",
                "title": f"TL;DR: {FAKE_SECRET}",
                "body": f"it printed {FAKE_SECRET} twice: {FAKE_SECRET}\n",
            },
        )
    assert result.is_error is False, result.content
    report = _payload(result)["scrub"]
    assert report == {
        "scrubbed_vars": [FAKE_SECRET_VAR],
        "redactions": 3,
        "declared_absent_from_env": [],
        "declared_below_length_floor": [],
    }, f"the report must total the title's redaction with the body's two: {report}"


@pytest.mark.anyio
async def test_a_declared_credential_absent_from_the_environment_is_reported_not_refused(monkeypatch):
    """A body is composed out of strings this process holds, so a value absent from its environment cannot be in it.

    Raising would hard-block every tracker write for anyone whose credential is not exported — the default
    configuration under CI among them, which exports none.
    """
    monkeypatch.setattr(server.config, "adapter_map", lambda: {"secret_env": ["SY_TEST_UNSET_TOKEN"]})
    monkeypatch.delenv("SY_TEST_UNSET_TOKEN", raising=False)
    recorder = _Recorder()
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool(
            "post-comment", {"issue": "PROJ-1", "human": "TL;DR: nothing secret.", "agent_detail": "HEAD abc123"}
        )
    assert result.is_error is False, result.content
    assert _payload(result)["scrub"]["declared_absent_from_env"] == ["SY_TEST_UNSET_TOKEN"], _payload(result)


@pytest.mark.anyio
async def test_a_declared_credential_is_scrubbed_even_where_discovery_would_skip_it(monkeypatch):
    """A declared name outranks discovery's *name* heuristic, which is the half a declaration replaces.

    This name holds no credential word, so auto-discovery alone would post the value verbatim — while
    the configuration says in as many words that it is the credential.

    Both halves carry the value, because `post-comment` scrubs them in one call before assembling: a
    scrub covering `human` alone would hand the credential over inside `agent_detail` while the report
    beside it read as full coverage of the write.
    """
    monkeypatch.setattr(server.config, "adapter_map", lambda: {"secret_env": ["SY_TEST_DECLARED"]})
    monkeypatch.setenv("SY_TEST_DECLARED", "q7zx4m")
    recorder = _Recorder()
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool(
            "post-comment",
            {"issue": "PROJ-1", "human": "TL;DR: it said q7zx4m.", "agent_detail": "the log line was q7zx4m"},
        )
    assert result.is_error is False, result.content
    assert _body_sent(recorder) == (
        "TL;DR: it said <REDACTED:SY_TEST_DECLARED>."
        + server._AGENT_DETAIL_OPEN
        + "the log line was <REDACTED:SY_TEST_DECLARED>"
        + server._AGENT_DETAIL_CLOSE
    ), _body_sent(recorder)
    assert _payload(result)["scrub"] == {
        "scrubbed_vars": ["SY_TEST_DECLARED"],
        "redactions": 2,
        "declared_absent_from_env": [],
        "declared_below_length_floor": [],
    }, _payload(result)


@pytest.mark.anyio
async def test_a_declared_value_under_the_length_floor_is_reported_rather_than_redacted(monkeypatch):
    """The length floor is not part of the heuristic a declaration overrides: it stops a corruption.

    Forcing a sub-floor value in replaces every occurrence of it anywhere in the write, so a
    one-character declared credential redacts every space in the prose — mangling the body to protect a
    value too short to be one. Dropping it silently is the other half: this path cannot refuse, so a caller
    whose exported credential will not be scrubbed has to be told which one.
    """
    monkeypatch.setattr(server.config, "adapter_map", lambda: {"secret_env": ["SY_TEST_DECLARED"]})
    monkeypatch.setenv("SY_TEST_DECLARED", " ")
    recorder = _Recorder()
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    human = "TL;DR: ordinary prose with spaces in it."
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool(
            "post-comment", {"issue": "PROJ-1", "human": human, "agent_detail": "HEAD abc123"}
        )
    assert result.is_error is False, result.content
    assert _body_sent(recorder) == (human + server._AGENT_DETAIL_OPEN + "HEAD abc123" + server._AGENT_DETAIL_CLOSE), (
        f"a sub-floor value must not rewrite the body: {_body_sent(recorder)}"
    )
    assert _payload(result)["scrub"] == {
        "scrubbed_vars": [],
        "redactions": 0,
        "declared_absent_from_env": [],
        "declared_below_length_floor": ["SY_TEST_DECLARED"],
    }, _payload(result)


def _synthetic_session(root: Path) -> Path:
    """One two-turn main transcript for session `t1`, with no subagents. Returns its path."""
    main = root / "t1.jsonl"
    main.write_text(
        "".join(
            json.dumps(record) + "\n"
            for record in (
                {
                    "type": "assistant",
                    "timestamp": "2026-07-09T10:00:00Z",
                    "message": {
                        "id": "m1",
                        "model": "probe-model",
                        "content": [{"type": "text", "text": "rendered body"}],
                        "usage": {"input_tokens": 11, "output_tokens": 3},
                        "stop_reason": "end_turn",
                    },
                },
                {
                    "type": "user",
                    "timestamp": "2026-07-09T10:00:01Z",
                    "message": {"content": [{"type": "text", "text": "thanks"}]},
                },
            )
        ),
        encoding="utf-8",
    )
    return main


@pytest.mark.anyio
async def test_usage_summarize_returns_the_roll_up_the_retired_subcommand_printed(tmp_path, monkeypatch):
    """The tool's result is the summary object itself, and `output` also writes it as JSON."""
    monkeypatch.setattr(server.usage, "LEDGER_ROOT", tmp_path / "ledger")
    main = _synthetic_session(tmp_path)
    destination = tmp_path / "usage.json"
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool(
            "usage_summarize",
            {
                "transcript": str(main),
                "phase": "ship",
                "task": "PROJ-1",
                "output": str(destination),
            },
        )
    assert result.is_error is False, result.content
    payload = _payload(result)
    assert payload["schema"] == "shipyard.claude_usage.v1", payload
    assert payload["session_id"] == "t1", payload
    assert payload["task"] == "PROJ-1", payload
    assert payload["totals"]["input_tokens"] == 11, payload
    assert payload["dispatches"]["unusual"] is False, payload
    assert json.loads(destination.read_text(encoding="utf-8")) == payload, "the written file must match the result"


def test_usage_summarize_reports_a_dispatch_count_only_above_the_configured_warning(tmp_path, monkeypatch):
    monkeypatch.setattr(server.usage, "LEDGER_ROOT", tmp_path / "ledger")
    real = server.config.get
    monkeypatch.setattr(
        server.config, "get", lambda key, **kw: 2 if key == "limits.dispatch_warning" else real(key, **kw)
    )
    main = tmp_path / "s.jsonl"
    main.write_text("")
    nested = tmp_path / "s" / "subagents" / "workflows"
    nested.mkdir(parents=True)
    seen = []
    for path in (nested.parent / "agent-a.jsonl", nested.parent / "agent-b.jsonl", nested / "agent-c.jsonl"):
        path.write_text("")
        seen.append(server.usage_summarize(transcript=str(main))["dispatches"])
    assert [(d["count"], d["unusual"]) for d in seen] == [(1, False), (2, False), (3, True)], seen


@pytest.mark.anyio
async def test_usage_summarize_refuses_when_a_required_agent_is_absent(tmp_path, monkeypatch):
    """A roll-up missing a dispatched agent's transcript under-reports, so it must fail rather than pass."""
    monkeypatch.setattr(server.usage, "LEDGER_ROOT", tmp_path / "ledger")
    main = _synthetic_session(tmp_path)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("usage_summarize", {"transcript": str(main), "require_agent": ["slice"]})
    assert result.is_error is True, result.content
    assert "slice" in _text(result), _text(result)


@pytest.mark.anyio
async def test_usage_summarize_takes_required_agents_with_or_without_the_plugin_prefix(tmp_path, monkeypatch):
    monkeypatch.setattr(server.usage, "LEDGER_ROOT", tmp_path / "ledger")
    main = _synthetic_session(tmp_path)
    subagents = tmp_path / "t1" / "subagents"
    subagents.mkdir(parents=True)
    turn = json.loads(main.read_text(encoding="utf-8").splitlines()[0])
    turn["message"]["id"] = "m2"
    (subagents / "gate.jsonl").write_text(
        json.dumps({**turn, "agentId": "agent-gate", "agentType": "sy:gate"}) + "\n", encoding="utf-8"
    )
    async with mcp.Client(server.mcp) as client:
        present = await client.call_tool("usage_summarize", {"transcript": str(main), "require_agent": ["sy:gate"]})
        absent = await client.call_tool("usage_summarize", {"transcript": str(main), "require_agent": ["sy:hunt"]})
    assert present.is_error is False, present.content
    assert absent.is_error is True, absent.content
    assert "missing expected agent transcript(s): hunt" in _text(absent), _text(absent)


def _handback_session(root: Path) -> Path:
    """Session `h1`: one subagent refused twice, another delivered once. Returns the main transcript."""
    main = root / "h1.jsonl"
    main.write_text(
        json.dumps(
            {
                "type": "assistant",
                "sessionId": "h1",
                "message": {"id": "m1", "model": "probe-model", "content": [{"type": "text", "text": "dispatching"}]},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    subagents = root / "h1" / "subagents"
    subagents.mkdir(parents=True)

    def _call(tool_use_id: str) -> dict[str, Any]:
        return {
            "type": "assistant",
            "sessionId": "h1",
            "message": {"content": [{"type": "tool_use", "id": tool_use_id, "name": "SubagentHandback"}]},
        }

    def _result(tool_use_id: str, *, success: bool) -> dict[str, Any]:
        body = json.dumps(
            {"success": success, "message": "delivered" if success else "already delivered"}, separators=(",", ":")
        )
        return {
            "type": "user",
            "sessionId": "h1",
            "message": {
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": tool_use_id,
                        "content": [{"type": "text", "text": body}],
                    }
                ]
            },
        }

    def _write(name: str, agent_id: str, agent_type: str, records: list[dict[str, Any]]) -> None:
        (subagents / name).write_text(
            "".join(json.dumps({**r, "agentId": agent_id, "agentType": agent_type}) + "\n" for r in records),
            encoding="utf-8",
        )

    _write(
        "gate.jsonl",
        "agent-gate",
        "sy:gate",
        [
            _call("toolu_1"),
            _result("toolu_1", success=False),
            _call("toolu_2"),
            _result("toolu_2", success=False),
        ],
    )
    _write("slice.jsonl", "agent-slice", "sy:slice", [_call("toolu_3"), _result("toolu_3", success=True)])
    return main


@pytest.mark.anyio
async def test_worker_handbacks_names_only_the_refused_hand_backs(tmp_path, monkeypatch):
    """The whole point: a report a delivered hand-back never reaches, accumulated per agent, named bare."""
    monkeypatch.setattr(server.usage, "LEDGER_ROOT", tmp_path / "ledger")
    main = _handback_session(tmp_path)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("worker_handbacks", {"transcript": str(main)})
    assert result.is_error is False, result.content
    payload = _payload(result)
    assert payload["schema"] == "shipyard.worker_handbacks.v1", payload
    assert payload["session_id"] == "h1", payload
    assert payload["transcripts"] == {"main": 1, "subagents": 2}, payload
    assert payload["refused"] == 2, payload
    assert [{k: row[k] for k in ("agent_type", "agent_id", "refused")} for row in payload["by_agent"]] == [
        {"agent_type": "gate", "agent_id": "agent-gate", "refused": 2}
    ], payload["by_agent"]
    assert payload["by_agent"][0]["transcript"].endswith("gate.jsonl"), payload["by_agent"]


@pytest.mark.anyio
async def test_worker_handbacks_reports_an_unresolvable_transcript_as_a_warning(tmp_path):
    """A missing transcript must read as empty *and* say why; a silent empty report reads as "no refusals"."""
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("worker_handbacks", {"transcript": str(tmp_path / "absent.jsonl")})
    assert result.is_error is False, result.content
    payload = _payload(result)
    assert payload["refused"] == 0 and payload["by_agent"] == [], payload
    assert any("absent.jsonl" in warning for warning in payload["warnings"]), payload


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("usage_summarize", {}),
        ("usage_summarize", {"session_id": "t1", "transcript": "/tmp/t1.jsonl"}),
        ("worker_handbacks", {}),
        ("worker_handbacks", {"session_id": "t1", "transcript": "/tmp/t1.jsonl"}),
    ],
    ids=[
        "summarize-neither",
        "summarize-both",
        "handbacks-neither",
        "handbacks-both",
    ],
)
async def test_the_transcript_tools_take_exactly_one_source(tool, arguments):
    """Neither source means nothing to read; both means the tool would silently pick one."""
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool(tool, arguments)
    assert result.is_error is True, result.content
    assert "not both and not neither" in _text(result), _text(result)


# ---- plan_file --------------------------------------------------------------------------------
#
# Every fixture body below is in the shape a *rich-text* tracker gives a comment back, not the shape it
# was posted in, because that is the only shape this tool ever sees: escapes on un-backticked
# punctuation, a link target wrapped in `<>`, one paragraph's lines joined. The halves carry an
# un-backticked `_` and `[` on purpose — an escape-free fixture would let a recovery assertion pass
# while proving nothing about what a real plan comment reads back as.
#
# That the read-back literals here really are what the converter produces from the posted ones is
# pinned in `sy_tools/tests/tracker/test_jira.py`, which is the zone allowed to name a concrete
# tracker (`sy_tools/tests/test_tracker_seam.py`), and proven against the live tracker itself in
# `docs/smoke_mcp.py`. This file asserts the tool's own behaviour over those shapes.

PLAN_HUMAN = "# Execution Plan v3\nStatus: ACTIVE\nSupersedes: v2\n\nTL;DR: ship the plan-file tool."
PLAN_AGENT = (
    "## For /sy:ship\n\n"
    "Edit sy_tools/server.py and see [the contract](https://example.invalid/a_b) "
    "before touching _AGENT_DETAIL_TAG.\n"
)
"""The two halves of a plan in the old form. Kept here so the read-back literals below have a source."""

PLAN_HUMAN_READ_BACK = "# Execution Plan v3\n\nStatus: ACTIVE Supersedes: v2\n\nTL;DR: ship the plan-file tool."
PLAN_AGENT_READ_BACK = (
    "## For /sy:ship\n\n"
    "Edit sy\\_tools/server.py and see [the contract](<https://example.invalid/a_b>) "
    "before touching \\_AGENT\\_DETAIL\\_TAG."
)
"""The same two halves as the tracker gives them back — note the merged status line and the escapes."""

SUPERSEDED_READ_BACK = "# Execution Plan v2\n\nStatus: SUPERSEDED Superseded by: v3\n\nStatus: ACTIVE is prose here."
"""An older plan comment as the tracker gives it back, carrying the status lines the convention used to
write. Nothing reads them any more — the highest version on the issue is the plan — but comments posted
under the old convention are still on the tracker, so the read path has to keep resolving over them."""


SHIP_PLAN_HUMAN = (
    "# Execution Plan v4\nSupersedes: v3\nApproach: spec\n\n**For your sign-off**\n\nOne reader, one file."
)
SHIP_PLAN_AGENT = """\
**For `/sy:ship`**

1. In `demo/reader.py`, `read_pin` returns the record's version:

```python
def read_pin(record: dict) -> int:

    # two_words, *stars* and [a](b) stay as written
    return record["version"]
```

2. Add a test beside `test_read_pin` in `demo/test_reader.py`.

- design invariants: a posted comment is never edited;
- standards exceptions: DEMO-007 on `read_pin`, one long function; its second exception covers a single parse
- docs requiring updates: `docs/plan_file.md`
- visual-debug obligations: none
- pre-gate checkpoint: draft PR
- reviewer orientation: This changes how a record is read, not what it holds.
- reference: `demo_mvp@0f1e2d3c`
- plan base: `PLAN_BASE_SHA` d2a7c4e9
- resolves bail: PROJ-12-v3-GATE-r2
- carried fixes: F2, F5

`/sy:ship PROJ-12`

START cheap / BUILD standard / GATE standard / effort high"""
"""The two halves of a plan revised after a bail, in the old form, with every labelled field."""

BAIL_ID = "PROJ-12-v3-GATE-r2"
BAIL_HUMAN = f"# Bail to spec — {BAIL_ID}\n\nThe plan names a field no reader has. The revision must name one."
BAIL_AGENT = """\
```yaml
bail:
  id: PROJ-12-v3-GATE-r2
  kind: plan-contract
  phase: GATE
  plan_version: 3
  reason: "Step 2 reads `pin_id`: no record carries it"
  invalidates: [step 2, "AC-1: the *pin* moves"]
  findings: [F2 wrong_field_name]
  owner_options: []
  anchors: ["demo/reader.py:12", "[the caller](demo/main.py)"]
  pending_fixes: /tmp/scratch/PROJ-12/gate_r2_dispositions.json
  verdict: /tmp/scratch/PROJ-12/gate_r2_verdict.md
  branch: demo/read_pin
  pr: 41
  head_sha: d2a7c4e90b1f4d6e8a3c5b7d9e0f1a2b3c4d5e6f
```"""
BAIL_RECORD = {
    "id": "PROJ-12-v3-GATE-r2",
    "kind": "plan-contract",
    "phase": "GATE",
    "plan_version": 3,
    "reason": "Step 2 reads `pin_id`: no record carries it",
    "invalidates": ["step 2", "AC-1: the *pin* moves"],
    "findings": ["F2 wrong_field_name"],
    "owner_options": [],
    "anchors": ["demo/reader.py:12", "[the caller](demo/main.py)"],
    "pending_fixes": "/tmp/scratch/PROJ-12/gate_r2_dispositions.json",
    "verdict": "/tmp/scratch/PROJ-12/gate_r2_verdict.md",
    "branch": "demo/read_pin",
    "pr": 41,
    "head_sha": "d2a7c4e90b1f4d6e8a3c5b7d9e0f1a2b3c4d5e6f",
}
"""A bail comment in the form of `skills/ship/references/bail-reentry.md`, and the values its YAML holds."""


def written_half(path: str) -> str:
    """A plan file's text below the two-line header `plan_file` writes."""
    header, _, half = Path(path).read_text(encoding="utf-8").partition("\n\n")
    assert len(header.splitlines()) == 2, f"the plan file does not open with its two-line header: {header!r}"
    return half


def resolves_bail_lines(path: str) -> list[str]:
    """What the grep documented in `skills/ship/references/bail-reentry.md` prints for a plan file."""
    command = ["grep", "-i", "-m1", "-A2", "resolves bail", path]
    return subprocess.run(command, capture_output=True, text=True, check=True).stdout.splitlines()


def bail_record(body: str) -> dict:
    """The record in a bail comment's fenced YAML block, from the comment as it was read back."""
    assert body.startswith(f"# Bail to spec — {BAIL_ID}\n"), f"the bail heading did not survive: {body!r}"
    block = re.search(r"^```yaml\n(.*?)\n```$", body, re.DOTALL | re.MULTILINE)
    assert block is not None, f"no fenced YAML block came back: {body!r}"
    return yaml.safe_load(block.group(1))["bail"]


HTML_LINES = [
    "Epic: <PROJ-7>",
    "Epic: <PROJ-8>",
    "Use <name> here",
    "a <!-- c --> b",
    "<a href='http://x'>t</a>",
    "a <!-- !!! --> b",
    "a <!-- 🎉 --> b",
]
"""Lines with an HTML tag or comment: one tracker shows them and another hides them."""

LOSSY_LINES = [
    "see ![i](http://x/1.png)",
    "see ![http://x/1.png](http://x/1.png)",
    "see https://e.x/pkg/__init__.py",
    "http://x/?a=*&b=*",
    "https://x/~~a~~/b",
    "2*3*4 = 24",
]
"""Lines that lose a part when Markdown is converted: an image address, or a sign inside a word or an address that
reads as styling."""

KEPT_LINES = [
    (
        "Room: <https://e.x/room/1> meta epic; cut no tasks here",
        "Room: https://e.x/room/1 meta epic; cut no tasks here",
    ),
    ("Epic: <https://e.x/browse/PROJ-7>", "Epic: https://e.x/browse/PROJ-7"),
    ("Epic: https://e.x/browse/PROJ-7", "Epic: https://e.x/browse/PROJ-7"),
    ("Epic: [https://e.x/a%20b](https://e.x/a%20b)", "Epic: https://e.x/a%20b"),
    ("[t](http://x/a%20b?c=1&d=2)", "t"),
    ("[**a** b](http://u/c)", "a b"),
    ("<https://e.x/a%20b?c=1&d=2#e>", "https://e.x/a%20b?c=1&d=2#e"),
    ("`<x>` y", "<x> y"),
    ("1 < 2 and 3 > 2", "1 < 2 and 3 > 2"),
    ("a <b@c.d> e", "a b@c.d e"),
    ("see <https://e.x/pkg/__init__.py>", "see https://e.x/pkg/__init__.py"),
    ("**Room:** (*a*), ~~b~~. __c__!", "Room: (a), b. c!"),
    ("`2*3*4` & ~5 🎉 snake_case", "2*3*4 & ~5 🎉 snake_case"),
]
"""Lines that keep every part, each with the text that a person then reads."""


async def check_two_uploads_of_one_filename(issue: str, ids: tuple[str, str], folder: Path) -> None:
    """Attach one filename twice through the tools: its name is refused, and each of `ids` gives its own upload back."""
    log, got = folder / "log.txt", folder / "got.txt"
    async with mcp.Client(server.mcp) as client:
        for text in ("the first upload", "the second upload"):
            log.write_text(text, encoding="utf-8")
            result = await client.call_tool("attach-artifact", {"issue": issue, "path": str(log)})
            assert result.is_error is False, _text(result)

        wanted = {"issue": issue, "output_path": str(got)}
        refused = await client.call_tool("attachment-download", {**wanted, "filename_or_id": log.name})
        assert refused.is_error is True and "expected exactly one" in _text(refused), _text(refused)
        assert all(each in _text(refused) for each in ids), f"the refusal must name both ids: {_text(refused)}"
        assert not got.exists(), "a refused download writes no file"

        for each, text in zip(ids, ("the first upload", "the second upload"), strict=True):
            result = await client.call_tool("attachment-download", {**wanted, "filename_or_id": each})
            assert result.is_error is False, _text(result)
            assert (_payload(result)["id"], _payload(result)["filename"]) == (each, log.name), _text(result)
            assert got.read_text(encoding="utf-8") == text


def _comment_body(human: str, agent: str, *, boundary: str | None = None) -> str:
    """One two-part comment body, assembled around the boundary `post-comment` writes."""
    if boundary is not None:
        return human + boundary + agent
    return human + server._AGENT_DETAIL_OPEN + agent + server._AGENT_DETAIL_CLOSE


def _plan_comment(*, boundary: str | None = None) -> str:
    """The v3 plan comment as read back, in whichever boundary form wrote it."""
    return _comment_body(PLAN_HUMAN_READ_BACK, PLAN_AGENT_READ_BACK, boundary=boundary)


def _plan_at(version: int, *, status: str = "ACTIVE") -> str:
    """A whole plan comment at `version`, in the read-back shape.

    `status` writes the field the convention used to require and nothing reads any more; it defaults to
    the historical `ACTIVE` on purpose, so a thread of these is a thread of *old-shaped* bodies and a
    selector that consulted the field again would be caught rather than agreed with.
    """
    return _comment_body(f"# Execution Plan v{version}\n\nStatus: {status}\n\nTL;DR: a plan.", PLAN_AGENT_READ_BACK)


def _decorated(version: int) -> str:
    """A whole plan comment whose heading carries text after the version number."""
    return _plan_at(version).replace(f"v{version}\n", f"v{version} — revised\n", 1)


def _continuation(version: int, *, status: str = "ACTIVE", lead: str = "") -> str:
    """The stub a plan split across two comments leaves behind: a heading that is not a plan heading.

    `status` is the historical field, as in `_plan_at`: written so the fixture keeps its old shape, read
    by nothing.
    """
    return f"{lead}# Execution Plan v{version} (continued)\n\nStatus: {status}\n\n...the rest of the half."


QUOTING_PROSE = "# Ship retrospective\n\nThe plan comment was headed `# Execution Plan v1` and held.\n"
"""A comment that names a plan heading below its own: prose about a plan, not a plan and not a
continuation of one."""


def _thread(*bodies: str, truncated: bool = False) -> dict:
    """A `get_issue` payload whose comments carry `bodies` as the tracker gave them back."""
    comments = [
        {"id": f"c{index}", "author": "a", "created": "2026-01-01", "body": body}
        for index, body in enumerate(bodies, start=1)
    ]
    return {"id": "PROJ-1", "comments": comments, "comments_truncated": truncated}


@pytest.fixture
def scratch_root(tmp_path, monkeypatch) -> Path:
    """Point the resolver's scratch root at a throwaway directory, leaving the real one alone.

    `config.get` is patched rather than `config.scratch_dir`, so the containment and creation logic
    under test is the shipped one; any other key read on this path fails the test rather than silently
    resolving against the operator's own configuration.
    """
    root = tmp_path / "scratch"
    root.mkdir()

    def only_scratch(key: str, *_a: Any, **_k: Any) -> str:
        assert key == "scratch.dir", f"plan_file read config key {key!r}, which this fixture does not stub"
        return str(root)

    monkeypatch.setattr(server.config, "get", only_scratch)
    return root


@pytest.mark.anyio
async def test_plan_file_writes_the_recovered_agent_half_and_returns_a_pointer_never_the_text(
    monkeypatch, scratch_root
):
    """The whole contract in one call: the right half on disk, a path and a pin back, no plan text."""
    recorder = _Recorder(_thread(SUPERSEDED_READ_BACK, _plan_comment()))
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("plan_file", {"issue": "PROJ-1"})
    assert result.is_error is False, result.content

    written = (scratch_root / "PROJ-1" / "plan-v3.md").read_text(encoding="utf-8")
    expected = PLAN_AGENT_READ_BACK
    assert "\\_" in expected, "the fixture must carry an escape, or this asserts nothing about the read back"
    assert written.endswith(expected + "\n"), f"the recovered half is not what the tracker gives back: {written!r}"
    assert "TL;DR" not in written, f"the human half leaked into the plan file: {written!r}"
    header = written[: written.index(expected)]
    assert len(header.strip().splitlines()) == 2, f"the provenance header must be two lines: {header!r}"
    for pin in ("v3", "c2", "PROJ-1", "\\_"):
        assert pin in header, f"the provenance header must name {pin!r}: {header!r}"

    payload = _payload(result)
    assert set(payload) == {"path", "comment_id", "version", "bytes", "comments_truncated"}, payload
    assert payload["path"] == str(scratch_root / "PROJ-1" / "plan-v3.md"), payload
    assert (payload["comment_id"], payload["version"]) == ("c2", 3), payload
    assert payload["bytes"] == len(written.encode("utf-8")), payload
    assert payload["comments_truncated"] is False, payload
    assert "For /sy:ship" not in str(result), f"plan text reached the tool result: {result}"


BACKLOG_WARNING = (
    "PROJ-1 is backlog, not ready: its plan may be out of date. "
    "Run /sy:spec on it first, or go on if the person says so."
)
READY_TO_SPEC_WARNING = (
    "PROJ-1 is ready-to-spec, not ready: its plan may be out of date. "
    "Run /sy:spec on it first, or go on if the person says so."
)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"status": "backlog"}, [BACKLOG_WARNING]),
        ({"status": "ready-to-spec"}, [READY_TO_SPEC_WARNING]),
        ({"status": "backlog", "status_also": ["ready-to-spec"]}, [BACKLOG_WARNING]),
        ({"status": "backlog", "status_also": ["ready-to-spec", "ready"]}, None),
        ({"status": "ready-to-spec", "status_also": ["in-progress"]}, None),
        ({"status": "ready"}, None),
        ({"status": "in-progress"}, None),
        ({"status": "in-progress", "status_also": ["in-review"]}, None),
        ({"status": "in-review"}, None),
        ({"status": "done"}, None),
        ({"status": "Waiting on vendor"}, None),
        ({"status": None}, None),
        ({}, None),
    ],
    ids=[
        "backlog",
        "ready-to-spec",
        "a column shared before ready",
        "a column shared with ready",
        "a column shared with a later status",
        "ready",
        "in-progress alone",
        "in-progress",
        "in-review",
        "done",
        "an unmapped column",
        "a null status",
        "no status",
    ],
)
async def test_plan_file_warns_only_when_the_issue_is_known_to_come_before_ready(
    monkeypatch, scratch_root, fields, expected
):
    """An issue sent back keeps its old plan, so the build must hear of it; the plan is written either way."""
    recorder = _Recorder({**_thread(_plan_comment()), **fields})
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("plan_file", {"issue": "PROJ-1"})
    assert result.is_error is False, _text(result)
    payload = _payload(result)
    wanted = {"path", "comment_id", "version", "bytes", "comments_truncated"} | ({"warnings"} if expected else set())
    assert set(payload) == wanted, payload
    assert payload.get("warnings") == expected, payload
    assert Path(payload["path"]).is_file(), payload


@pytest.mark.anyio
async def test_plan_file_resolves_a_plan_posted_under_the_separator_that_preceded_the_section(
    monkeypatch, scratch_root
):
    """A plan outlives the boundary form it was written with, so the older one still has to resolve."""
    recorder = _Recorder(_thread(_plan_comment(boundary=server._LEGACY_AGENT_DETAIL_TAG)))
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("plan_file", {"issue": "PROJ-1"})
    assert result.is_error is False, _text(result)
    written = Path(_payload(result)["path"]).read_text(encoding="utf-8")
    assert written.rstrip().endswith(PLAN_AGENT_READ_BACK), written
    assert "TL;DR" not in written, f"the human half leaked past the legacy separator: {written!r}"


NESTED_HALF = "before\n\n<details>\n\n<summary>nested</summary>\n\ninner\n\n</details>\n\nafter"
"""An agent half carrying its own disclosure block, whose close is byte-identical to the outer one."""


def test_a_nested_block_with_no_outer_close_is_refused_not_silently_truncated():
    """A close-shaped literal that is not the suffix once cut the half short at it, losing everything after."""
    body = server._AGENT_DETAIL_OPEN + NESTED_HALF
    with pytest.raises(server.ToolError, match="not the outer"):
        server._agent_half(body)


def test_a_nested_block_under_a_real_outer_close_keeps_everything_up_to_that_close():
    """Cutting at the nested close instead of the outer one would drop the half's trailing content."""
    half = server._agent_half(server._AGENT_DETAIL_OPEN + NESTED_HALF + server._AGENT_DETAIL_CLOSE)
    assert half == NESTED_HALF, f"the half was cut at the nested block instead of the outer close: {half!r}"


def test_the_legacy_separator_returns_a_nested_shaped_half_whole():
    """The flat separator never carried a close, so close handling must not reach it and refuse a valid plan."""
    half = server._agent_half(server._LEGACY_AGENT_DETAIL_TAG + NESTED_HALF)
    assert half == NESTED_HALF, f"the legacy half was cut at its own disclosure block: {half!r}"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("bodies", "truncated", "expected"),
    [
        ((QUOTING_PROSE,), False, "carries no execution plan comment"),
        ((), True, "comments_truncated is true"),
        # Today's form, not a wish: text after the version number makes the plan no plan at all.
        ((_decorated(4),), False, "carries no execution plan comment"),
        ((_plan_comment(), _plan_comment()), False, "2 execution plan comments at v3, the highest"),
        ((_plan_comment(), _plan_comment()), False, "c1, c2"),
    ],
    ids=[
        "no plan comment",
        "no plan comment past the page",
        "only a decorated heading",
        "a tie at the highest version",
        "the tie names both",
    ],
)
async def test_plan_file_refuses_only_an_absent_plan_and_a_tie_at_the_highest_version(
    monkeypatch, scratch_root, bodies, truncated, expected
):
    """The two cases where no version is the newest one: nothing to select, or nothing to choose between.

    A tie is genuinely ambiguous — neither comment revises the other — so picking one would ship against
    a plan nobody approved. Anything else, several plan comments at different versions included, is the
    steady state now and must resolve rather than refuse.
    """
    recorder = _Recorder(_thread(*bodies, truncated=truncated))
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("plan_file", {"issue": "PROJ-1"})
    assert result.is_error is True, result.content
    assert expected in _text(result), _text(result)
    assert not list(scratch_root.rglob("plan-v*.md")), "a refusal must not leave a plan file behind"


@pytest.mark.anyio
async def test_plan_file_reports_a_pin_that_a_revised_plan_moves(monkeypatch, scratch_root):
    """A plan superseded between sessions has to be detectable, never silently read as the current one.

    The comparison itself is the `/sy:ship` parent's — `skills/ship/SKILL.md` § State router routes a
    changed pin to a planned re-entry. What the tool owes that comparison is a pin that actually
    moves: a return naming only the path, or one that reported the superseded comment because it came
    first in the thread, would leave a resume unable to tell a revision from a re-read.
    """
    v3 = _plan_comment()
    v4 = _comment_body(
        PLAN_HUMAN_READ_BACK.replace("v3", "v4").replace("Supersedes: v2", "Supersedes: v3"),
        PLAN_AGENT_READ_BACK,
    )
    threads = (
        _thread(SUPERSEDED_READ_BACK, v3),
        _thread(SUPERSEDED_READ_BACK, v3.replace("Status: ACTIVE", "Status: SUPERSEDED"), v4),
    )
    pins = []
    for thread in threads:
        monkeypatch.setattr(server.tracker, "adapter", lambda bound=thread: _Recorder(bound))
        async with mcp.Client(server.mcp) as client:
            result = await client.call_tool("plan_file", {"issue": "PROJ-1"})
        assert result.is_error is False, _text(result)
        payload = _payload(result)
        pins.append((payload["comment_id"], payload["version"], payload["path"]))
    assert pins[0] == ("c2", 3, str(scratch_root / "PROJ-1" / "plan-v3.md")), pins
    assert pins[1] == ("c3", 4, str(scratch_root / "PROJ-1" / "plan-v4.md")), (
        f"the second read must report the revised plan's own pin, not the superseded one: {pins}"
    )
    assert pins[0] != pins[1], "a revised plan must not read back as the pin already recorded in state"


@pytest.mark.anyio
@pytest.mark.parametrize(("newest_first", "comment_id"), [(False, "c2"), (True, "c1")], ids=["oldest", "newest"])
async def test_plan_file_selects_the_highest_version_even_when_its_status_line_says_superseded(
    monkeypatch, scratch_root, newest_first, comment_id
):
    """A posted comment is never edited, so a `Status:` line is history and reading one picks the wrong plan.

    Both directions in one thread: v1 still carries the historical `ACTIVE` and must not win, v2 carries
    `SUPERSEDED` and must, because it is the later version. A selector that consulted the field would
    return v1 here — which is exactly the failure the old convention hid, since nothing ever went back to
    edit v1's line when v2 was posted. Both page orders, since adapters differ: the place on the page
    must not choose the plan either.
    """
    bodies = [_plan_at(1), _plan_at(2, status="SUPERSEDED")]
    thread = _thread(*(reversed(bodies) if newest_first else bodies))
    monkeypatch.setattr(server.tracker, "adapter", lambda: _Recorder(thread))
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("plan_file", {"issue": "PROJ-1"})
    assert result.is_error is False, _text(result)
    payload = _payload(result)
    assert (payload["comment_id"], payload["version"]) == (comment_id, 2), (
        f"a stale status line or the page order was consulted instead of the version: {payload}"
    )


@pytest.mark.anyio
async def test_plan_file_returns_a_plan_found_on_a_cut_page_and_says_the_page_was_cut(monkeypatch, scratch_root):
    recorder = _Recorder(_thread(_plan_comment(), truncated=True))
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("plan_file", {"issue": "PROJ-1"})
    assert result.is_error is False, _text(result)
    payload = _payload(result)
    assert (payload["comment_id"], payload["version"]) == ("c1", 3), payload
    assert payload["comments_truncated"] is True, payload
    assert written_half(payload["path"]) == PLAN_AGENT_READ_BACK + "\n", payload


FENCED_BLOCK = """\
```yaml
steps:
  - name: read_pin


  - quote: "<b>*as written*</b> \\_ [a](b)"
```"""
"""A fence holding what a clean-up pass would touch: blank lines, indents, escapes and Markdown."""


@pytest.mark.anyio
@pytest.mark.parametrize(
    "half", [f"Before.\n\n{FENCED_BLOCK}\n\nAfter.", f"Before.\n\n{FENCED_BLOCK}"], ids=["in the middle", "last"]
)
async def test_plan_file_writes_a_fenced_block_in_the_half_unchanged(monkeypatch, scratch_root, half):
    recorder = _Recorder(_thread(_comment_body(PLAN_HUMAN_READ_BACK, half)))
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("plan_file", {"issue": "PROJ-1"})
    assert result.is_error is False, _text(result)
    assert written_half(_payload(result)["path"]) == half + "\n"


@pytest.mark.anyio
async def test_plan_file_reads_a_plan_whose_line_ends_a_browser_changed(monkeypatch, scratch_root):
    """An edit in a browser stores CR LF. The section must still close as strictly as before."""
    crlf = _plan_comment().replace("\n", "\r\n")
    monkeypatch.setattr(server.tracker, "adapter", lambda: _Recorder(_thread(crlf)))
    assert written_half((await server.plan_file("PROJ-1"))["path"]) == PLAN_AGENT_READ_BACK + "\n"

    monkeypatch.setattr(server.tracker, "adapter", lambda: _Recorder(_thread(crlf.removesuffix("\r\n"))))
    with pytest.raises(server.ToolError, match="not the outer close"):
        await server.plan_file("PROJ-1")


@pytest.mark.anyio
async def test_plan_file_reads_the_whole_thread_only_when_a_cut_page_holds_no_plan(monkeypatch, scratch_root):
    recorder = _Recorder(_thread("a note", truncated=True))

    async def read_comments(issue: str) -> dict:
        recorder.calls.append(("read_comments", (issue,), {}))
        return {"issue": "PROJ-1", "comments": _thread(_plan_comment())["comments"], "comments_truncated": False}

    monkeypatch.setattr(recorder, "read_comments", read_comments)
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    read = await server.plan_file("PROJ-1")
    assert (read["comment_id"], read["comments_truncated"]) == ("c1", False), read
    assert [verb for verb, _, _ in recorder.calls] == ["get_issue", "read_comments"]


@pytest.mark.anyio
async def test_plan_file_refuses_one_comment_listed_twice_as_a_tie(monkeypatch, scratch_root):
    """Today's form, not a wish: a page that repeats one comment id reads as two plans."""
    thread = _thread(_plan_comment())
    thread["comments"] *= 2
    monkeypatch.setattr(server.tracker, "adapter", lambda: _Recorder(thread))
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("plan_file", {"issue": "PROJ-1"})
    assert result.is_error is True, result.content
    assert "2 execution plan comments at v3" in _text(result) and "c1, c1" in _text(result), _text(result)
    assert not list(scratch_root.rglob("plan-v*.md")), "a refusal must not leave a plan file behind"


@pytest.mark.anyio
async def test_plan_file_refuses_a_plan_that_lost_its_last_newline(monkeypatch, scratch_root):
    """Today's form, not a wish: the section is whole, and only the newline after its close is gone."""
    monkeypatch.setattr(server.tracker, "adapter", lambda: _Recorder(_thread(_plan_comment().removesuffix("\n"))))
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("plan_file", {"issue": "PROJ-1"})
    assert result.is_error is True, result.content
    assert "`</details>` that is not the outer close" in _text(result), _text(result)
    assert not list(scratch_root.rglob("plan-v*.md")), "a refusal must not leave a plan file behind"


@pytest.mark.anyio
async def test_plan_file_refuses_a_selected_plan_whose_comment_id_reads_back_empty(monkeypatch, scratch_root):
    """An empty comment_id would hand out an unusable pin, silently defeating the staleness comparison."""
    thread = _thread(_plan_comment())
    thread["comments"][0]["id"] = ""
    recorder = _Recorder(thread)
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("plan_file", {"issue": "PROJ-1"})
    assert result.is_error is True, result.content
    assert "no readable comment id" in _text(result), _text(result)
    assert not list(scratch_root.rglob("plan-v*.md")), "a refusal must not leave a plan file behind"


CONTINUATION_CASES = [
    ((_plan_at(1), _continuation(1)), "c2", None, 2),
    ((_plan_at(1), _continuation(1, lead="\n\n")), "c2", None, 2),
    ((_continuation(1, status="SUPERSEDED"), _plan_at(2)), None, 2, None),
    ((_plan_at(1), QUOTING_PROSE), None, 1, None),
    ((_plan_at(1), "## Execution Plan v1 (continued)\n\nStatus: ACTIVE\n\n...more."), "c2", None, 2),
    ((_plan_at(1), _plan_at(2, status="SUPERSEDED").replace("v2\n", "v2  \n", 1)), None, 2, None),
    ((_plan_at(1), _plan_at(2, status="SUPERSEDED").replace("v2\n", "v2\r\n", 1)), None, 2, None),
    ((_plan_at(1), _continuation(10)), "c2", None, 11),
    # Today's form, not a wish: a whole plan under a decorated heading reads as a stranded stub.
    ((_plan_at(4), _decorated(4)), "c2", None, 5),
    ((_plan_at(3), _decorated(4)), "c2", None, 5),
]
"""Each thread the detector sees, the comment id it must refuse on, the version it must write, and the
version its refusal must name as the remedy."""


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("bodies", "flagged", "version", "next_version"),
    CONTINUATION_CASES,
    ids=[
        "a same-version continuation",
        "a continuation behind a leading blank line",
        "a superseded stub under a newer plan",
        "prose quoting a plan heading",
        "a level-two heading stranded stub",
        "a strict heading with trailing spaces",
        "a strict heading with a carriage return",
        "a continuation ahead of the selected plan's version",
        "a decorated heading beside its strict version",
        "a decorated heading beside an older plan",
    ],
)
async def test_plan_file_refuses_a_continuation_stranded_at_or_above_the_selected_plans_version(
    monkeypatch, scratch_root, bodies, flagged, version, next_version
):
    """The detector has to fire on a split plan and stay silent on everything shaped a little like one.

    A refusal here is permanent for the issue until a new plan version is posted, so the negatives carry
    real weight: a stub left by an old split, and prose that merely quotes a heading, both outlive the
    plan they refer to and neither may make a live plan unreadable. But a stub *ahead* of the selected
    version is a positive, not a negative — a later version's second half posted without its first, where
    silently handing back the older complete plan would ship against a version the issue has moved past.
    A stub mangled to level two is a positive for the same reason: the heading level is not what makes it
    a stub, and a detector anchored on level one leaves the split it exists to catch invisible.
    The whitespace cases put the mutated heading on the *higher* version, so they pin both halves at once:
    the selection loop has to match a heading carrying trailing spaces or a carriage return, and the
    detector still has to skip it as a plan rather than flag it as a continuation.

    The remedy version is asserted, not just the flagged id: it is one past the *stranded* stub, so the
    v10 stub under a v1 plan has to name v11 — a refusal naming v2 there would send the caller to a
    version the stub already outranks, leaving the issue unreadable after they followed the instruction.
    """
    monkeypatch.setattr(server.tracker, "adapter", lambda: _Recorder(_thread(*bodies)))
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("plan_file", {"issue": "PROJ-1"})
    if flagged is not None:
        assert result.is_error is True, f"a plan split across two comments was materialised: {result.content}"
        assert "stranded Execution Plan" in _text(result), f"refused, but not as a stranded stub: {_text(result)}"
        assert flagged in _text(result), f"the refusal must name the stranded comment: {_text(result)}"
        assert f"as v{next_version}" in _text(result), (
            f"the refusal must send the caller to v{next_version}, past the stranded stub: {_text(result)}"
        )
        assert not list(scratch_root.rglob("plan-v*.md")), "a refusal must not leave a plan file behind"
        return
    assert result.is_error is False, _text(result)
    assert _payload(result)["version"] == version, _payload(result)
    written = Path(_payload(result)["path"]).read_text(encoding="utf-8")
    assert written.rstrip().endswith(PLAN_AGENT_READ_BACK), f"the wrong comment's half was written: {written!r}"


@pytest.mark.anyio
@pytest.mark.parametrize("order", ["oldest first", "newest first"], ids=["oldest first", "newest first"])
async def test_plan_file_names_every_stranded_stub_and_sends_the_caller_past_the_highest(
    monkeypatch, scratch_root, order
):
    """Two stubs at different stranded versions get one refusal, naming both and the version past both.

    A per-stub refusal is not a smaller version of this: it names whichever stub the scan reached first, so
    with stubs at v5 and v7 under a v3 plan it can send the caller to v6 — where the v7 stub immediately
    re-triggers the identical refusal, and the comment they just spent is not editable. Both comment
    orders are run because the answer must not depend on them: one adapter returns a comment page
    newest-first and another oldest-first, so an order-sensitive remedy differs by configured tracker.
    """
    bodies = [_plan_at(3), _continuation(5), _continuation(7)]
    ordered = bodies if order == "oldest first" else bodies[::-1]
    stub_ids = [f"c{index}" for index, body in enumerate(ordered, start=1) if "(continued)" in body]
    monkeypatch.setattr(server.tracker, "adapter", lambda: _Recorder(_thread(*ordered)))
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("plan_file", {"issue": "PROJ-1"})
    message = _text(result)
    assert result.is_error is True, f"a plan split across three comments was materialised: {result.content}"
    assert "as v8" in message, f"the remedy must be one past the highest stub, not past the first found: {message}"
    assert "as v6" not in message, f"v6 still carries the v7 stub and would refuse again: {message}"
    for stub in stub_ids:
        assert stub in message, f"the refusal must name every comment the caller has to move past: {message}"
    assert not list(scratch_root.rglob("plan-v*.md")), "a refusal must not leave a plan file behind"


@pytest.mark.anyio
async def test_plan_file_refuses_a_plan_carrying_neither_boundary(monkeypatch, scratch_root):
    """A one-blob plan comment has no agent-facing half to hand on, and must not yield the whole body."""
    recorder = _Recorder(_thread(PLAN_HUMAN_READ_BACK + "\n\n" + PLAN_AGENT_READ_BACK))
    monkeypatch.setattr(server.tracker, "adapter", lambda: recorder)
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("plan_file", {"issue": "PROJ-1"})
    assert result.is_error is True, result.content
    assert "neither boundary" in _text(result), _text(result)
    assert not list(scratch_root.rglob("plan-v*.md")), "a refusal must not leave a plan file behind"


# ---- configuration reads and ship state -------------------------------------------------------

_UNREAD = object()
"""Stands in for the resolver's own private unset-default sentinel, so the stub below can tell an
omitted `default` from an explicit one exactly as `config.get` does."""


@pytest.fixture
def fixed_config(monkeypatch) -> dict[str, Any]:
    """A resolver answering a fixed handful of keys and refusing every other one."""
    values = {"columns.ready": "Fixture Ready", "worktree.root": "/fixture/worktrees", "ci.poll_timeout": 900}

    def get(key: str, *, default: Any = _UNREAD, repo: str = "") -> Any:
        assert not repo, "these cases resolve against the session's repository"
        if key in values:
            return values[key]
        if default is _UNREAD:
            raise server.config.ConfigError(f"config key {key!r} is not set")
        return default

    monkeypatch.setattr(server.config, "get", get)
    return values


def test_get_config_reads_keys_in_one_call_and_leaves_the_single_key_return_alone(fixed_config):
    """`keys` is additive: every caller parsing `key`/`value` today has to keep working."""
    keys = ("ci.poll_timeout", "columns.ready")
    assert server.get_config(keys=keys) == {"values": {"ci.poll_timeout": 900, "columns.ready": "Fixture Ready"}}, (
        "`keys` must report every key it was given, keyed by name"
    )
    assert server.get_config("columns.ready") == {"key": "columns.ready", "value": "Fixture Ready"}, (
        "the single-key return shape must be unchanged"
    )


def test_get_config_refuses_an_unknown_key_unless_a_default_or_optional_covers_it(fixed_config):
    with pytest.raises(server.ToolError, match=re.escape("ghost.key")):
        server.get_config(keys=("columns.ready", "ghost.key"))
    assert server.get_config(keys=("ghost.key", "columns.ready"), default="fallback") == {
        "values": {"ghost.key": "fallback", "columns.ready": "Fixture Ready"}
    }, "a default must cover every key in `keys`"
    with pytest.raises(server.ToolError, match=re.escape("ghost.key")):
        server.get_config(key="ghost.key", default="")
    assert server.get_config(key="ghost.key", optional=True) == {"key": "ghost.key", "value": ""}, (
        "`optional` must return an empty default for an unconfigured key"
    )


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"keys": ()}, "is empty"),
        ({"key": " "}, "is empty"),
        ({"key": "columns.ready", "keys": ("worktree.root",)}, "either `key` or `keys`"),
        ({"keys": ("columns.ready", " ")}, "'keys' is required"),
        ({"repo": "/elsewhere"}, "apply to named keys"),
        ({"optional": True}, "apply to named keys"),
        ({"key": "columns.ready", "repo": "/elsewhere", "reload": True}, "this session's own config"),
    ],
    ids=["empty keys", "blank key", "both", "blank entry", "repo alone", "optional alone", "repo with reload"],
)
def test_get_config_refuses_arguments_that_do_not_say_what_to_read(fixed_config, kwargs, match):
    with pytest.raises(server.ToolError, match=match):
        server.get_config(**kwargs)


def test_agent_model_resolves_names_in_one_call_with_or_without_the_plugin_prefix(monkeypatch):
    """Dispatching a phase reads several bindings at once; one binding still comes back as the binding itself."""
    bindings = {
        "gate": {"model": "opus", "effort": "high", "clamped": False},
        "ship-build": {"model": "sonnet", "effort": "medium", "clamped": True},
    }
    monkeypatch.setattr(server.config, "agent_binding", lambda name, **_: bindings[name])
    assert server.agent_model(names=("sy:ship-build", "gate")) == {
        "agents": {"sy:ship-build": bindings["ship-build"], "gate": bindings["gate"]}
    }, "`names` must report one binding per name as given, resolved without the `sy:` prefix"
    assert server.agent_model("sy:gate") == bindings["gate"], "the single-name return shape must be unchanged"
    with pytest.raises(server.ToolError, match="pass `name`, not `names`"):
        server.agent_model(names=("gate",), effort="high")
    with pytest.raises(server.ToolError, match="either `name` or `names`"):
        server.agent_model()
    with pytest.raises(server.ToolError, match="either `name` or `names`"):
        server.agent_model("gate", names=("ship-build",))
    calls = []
    monkeypatch.setattr(server.config, "agent_binding", lambda name, **kw: calls.append((name, kw)) or bindings[name])
    server.agent_model("gate", model="opus", effort="max")
    assert calls == [("gate", {"model": "opus", "effort": "max"})], "a single-name override must reach agent_binding"


SEEDED_SHIP_STATE = """ticket: PROJ-1
phase: BUILD
gate_round_log:
- round: 1
  verdict: CHANGES
worktree: null
ship_session_started_at: 2026-12-01T09:00:00Z
field_from_another_build: keep me
"""
"""A run's state as the ship START phase seeds it, carrying the shapes an update must survive: a
list of mappings, an explicit null, and a field this build knows nothing about."""


@pytest.fixture
def ship_state(tmp_path) -> Path:
    path = tmp_path / "ship-state.yaml"
    path.write_text(SEEDED_SHIP_STATE, encoding="utf-8")
    return path


def test_ship_state_update_writes_only_the_named_fields_and_appends_rather_than_resorting(ship_state):
    """A field this build never names — an older or newer one's — has to come back out with its value."""
    before = yaml.safe_load(ship_state.read_text(encoding="utf-8"))
    result = server.ship_state_update(str(ship_state), {"phase": "GATE", "gate_verdict": "PASS"})
    after = yaml.safe_load(ship_state.read_text(encoding="utf-8"))
    assert result == {"path": str(ship_state), "fields": ["phase", "gate_verdict"]}, result
    assert after["phase"] == "GATE", after
    untouched = {k: v for k, v in before.items() if k != "phase"}
    assert {k: after[k] for k in untouched} == untouched, "an unnamed field was rewritten or dropped"
    assert list(after) == [*before, "gate_verdict"], "the seeded order must survive and a new key must append"


def test_an_interrupted_ship_state_write_leaves_the_previous_state_byte_identical(ship_state, monkeypatch):
    """A resume reads this file, so a write that dies mid-flight must not leave a half-updated state."""
    original = ship_state.read_bytes()

    def crash(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("interrupted before the rename")

    monkeypatch.setattr(os, "replace", crash)
    with pytest.raises(OSError, match="interrupted"):
        server.ship_state_update(str(ship_state), {"phase": "GATE"})
    assert ship_state.read_bytes() == original, "an interrupted write must not touch the file it replaces"
    assert yaml.safe_load(ship_state.read_text(encoding="utf-8")) == yaml.safe_load(original.decode()), (
        "the state a resume reads back must still be the one that was there before the call"
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    "args",
    [
        {"state_path": "<file>", "updates": {"phase": "GATE"}},
        {"path": "<file>", "patch": '{"phase": "GATE"}'},
        {"task_key": "PROJ-9", "fields": {"phase": "GATE"}},
        {"identifier": "PROJ-9", "updates": '{"phase": "GATE"}'},
    ],
)
async def test_the_argument_names_agents_guess_still_write_the_state(ship_state, monkeypatch, args):
    """Replayed transcripts show agents guessing these names; each one used to be refused and retried."""
    monkeypatch.setattr(server.config, "scratch_dir", lambda task: ship_state.parent if task == "PROJ-9" else None)
    args = {k: str(ship_state) if v == "<file>" else v for k, v in args.items()}
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("ship_state_update", args)
    assert result.is_error is False, result.content
    assert yaml.safe_load(ship_state.read_text(encoding="utf-8"))["phase"] == "GATE"


def test_ship_state_update_takes_path_or_task_but_not_both(ship_state):
    with pytest.raises(server.ToolError, match="not both and not neither"):
        server.ship_state_update(str(ship_state), {"phase": "GATE"}, task="PROJ-9")


def test_applying_the_same_fields_twice_leaves_the_file_byte_identical(ship_state):
    """A retried phase re-applies what it already wrote; the second write must change nothing on disk."""
    fields = {"phase": "GATE", "gate_round_log": [{"round": 1, "verdict": "CHANGES"}]}
    server.ship_state_update(str(ship_state), fields)
    once = ship_state.read_bytes()
    server.ship_state_update(str(ship_state), fields)
    assert ship_state.read_bytes() == once, "a repeated update must be a no-op on disk"


@pytest.mark.parametrize(
    ("seed", "fields", "message"),
    [
        (None, {"phase": "GATE"}, "no ship state file"),
        ("- one\n- two\n", {"phase": "GATE"}, "not a mapping"),
        ("phase: BUILD\n", {}, "'fields' is required"),
        ("phase: BUILD\nsummary: AM-1442: cut the token cost\n", {"phase": "GATE"}, "not parseable YAML"),
    ],
    ids=["missing file", "root is not a mapping", "nothing to write", "unparseable YAML"],
)
def test_ship_state_update_refuses_rather_than_writing_a_state_nothing_seeded(tmp_path, seed, fields, message):
    """Creating a state at a mistyped path is the drift this tool exists to avoid, so it never creates one.

    A file it cannot parse refuses the same way rather than escaping as a raw `yaml.YAMLError`: an unquoted
    `: ` inside a plain scalar is how real runs' seeded state files fail to load.
    """
    path = tmp_path / "ship-state.yaml"
    if seed is not None:
        path.write_text(seed, encoding="utf-8")
    before = path.read_bytes() if seed is not None else None
    with pytest.raises(server.ToolError, match=message):
        server.ship_state_update(str(path), fields)
    assert (path.read_bytes() if path.exists() else None) == before, "a refusal must leave the path as it found it"


def test_ship_state_update_refuses_a_relative_path(ship_state, monkeypatch):
    """A relative path resolves against whatever the process's cwd happens to be, not the run's real state."""
    monkeypatch.chdir(ship_state.parent)
    with pytest.raises(server.ToolError, match="not absolute"):
        server.ship_state_update(ship_state.name, {"phase": "GATE"})


def test_a_list_of_mappings_round_trips_and_a_generic_gate_log_write_is_refused(ship_state):
    """The list of mappings a later phase resumes from has to read back intact; the round log is the verb's alone."""
    rounds = yaml.safe_load(ship_state.read_text(encoding="utf-8"))["gate_round_log"]
    with pytest.raises(server.ToolError, match="SHIP-S09 gate_round_log is written only by ship_gate_round"):
        server.ship_state_update(str(ship_state), {"gate_round_log": [*rounds, {"round": 2}]})
    events = [{"at": "t", "from": 1, "to": 2, "nested": {"k": [1, 2]}}]
    server.ship_state_update(str(ship_state), {"plan_supersede_events": events})
    written = yaml.safe_load(ship_state.read_text(encoding="utf-8"))
    assert written["plan_supersede_events"] == events and written["gate_round_log"] == rounds, written


@pytest.mark.parametrize(
    ("args", "needs"),
    [
        ({"next_round_causes": ["gate-finding"]}, "'next_round_causes' needs 'human_thread_fix'"),
        ({"phase_checkpoint": {"pushed": "abc"}}, "'phase_checkpoint' needs 'entry'"),
        ({"findings": [], "standards_reviewed_sha": "abc"}, "'standards_reviewed_sha' needs 'entry'"),
    ],
    ids=["causes without finish", "checkpoint without entry", "standards sha without entry"],
)
def test_ship_gate_round_refuses_an_argument_its_shape_would_drop(ship_state, args, needs):
    before = ship_state.read_bytes()
    with pytest.raises(server.ToolError, match=needs):
        server.ship_gate_round(str(ship_state), **args)
    assert ship_state.read_bytes() == before, "a refused call writes nothing"


@pytest.mark.anyio
async def test_a_phase_checkpoint_sent_as_a_json_string_is_stored_as_a_mapping(ship_state, monkeypatch):
    monkeypatch.setattr(server.config, "get", lambda key: 3)
    entry = {"reviewed_sha": "abc", "verdict": "CHANGES", "findings": []}
    args = {"path": str(ship_state), "entry": entry, "phase_checkpoint": '{"pushed": "abc"}'}
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("ship_gate_round", args)
    assert result.is_error is False, result.content
    assert yaml.safe_load(ship_state.read_text(encoding="utf-8"))["phase_checkpoint"] == {"pushed": "abc"}


@pytest.fixture
def outside_git(tmp_path, monkeypatch) -> Iterator[None]:
    """Claude Code's project pointer at a folder in no git checkout, as for a session started outside one."""
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    server.config.reset_cache()
    yield
    server.config.reset_cache()  # lazy: the next read resolves after monkeypatch restores the pointer


@pytest.mark.anyio
async def test_retro_gather_outside_a_git_checkout_refuses_naming_the_fix(outside_git):
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("retro_gather", {"since": "2026-11-01", "until": "2026-11-02"})
    assert result.is_error is True
    assert "retro_gather refused: ConfigError:" in _text(result), _text(result)
    assert _text(result).endswith("Start the session in a git checkout."), _text(result)


@pytest.mark.anyio
async def test_retro_gather_refuses_an_out_outside_the_retro_root_naming_the_default(scratch_root, tmp_path):
    args = {"since": "2026-11-01", "until": "2026-11-02", "out": str(tmp_path / "elsewhere")}
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("retro_gather", args)
    assert result.is_error is True
    assert f"omit `out` to use {scratch_root / 'retro' / '2026-11-01_2026-11-02'}" in _text(result), _text(result)
    assert not (tmp_path / "elsewhere").exists(), "a refused gather writes nothing"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("tool", "extra"),
    [
        ("retro_fold_tags", {}),
        ("retro_analyze", {}),
        ("retro_own_skills", {}),
        ("retro_report", {}),
        ("retro_package", {"name": "Ada"}),
    ],
)
async def test_a_retro_step_on_a_folder_no_gather_drafted_refuses_naming_the_fix(tool, extra, tmp_path):
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool(tool, {"out": str(tmp_path), **extra})
    assert result.is_error is True
    assert _text(result).endswith(
        f"{tool} refused: {str(tmp_path)!r} holds no discovery.json; pass the `out` that `retro_gather` returned "
        "when called with `repos`"
    ), _text(result)


REVIEWER = "a1b2c3d4-e5f6-4a7b-8c9d-0e1f2a3b4c5d"
REVIEWED = "5e1f0c9d2b7a4836a1c0e9f8d7b6a5c4d3e2f1a0"
REVIEW_PR = "https://git.example.test/acme/widgets/pull/7"
REVIEW = {
    "reviewed_sha": REVIEWED,
    "spec": "none",
    "findings": [{"severity": "HIGH", "at": "a.py:3", "what": "It loses the last row."}],
}
REVIEW_TOKENS = {"model-big": {"input_tokens": 918_273, "output_tokens": 45}}


class _ReviewPlaces:
    """One pull request on a code host, and a tracker that holds the ticket `TEAM-1`."""

    body_limit = 30_000

    def __init__(self) -> None:
        own = {"full_name": "acme/widgets", "visibility": "private"}
        head = {"ref": "TEAM-1-add-it", "repo": {"full_name": "acme/widgets"}}
        self.pull: dict[str, Any] = {"id": 7, "html_url": REVIEW_PR, "title": "Add it", "body": None}
        self.pull |= {"base": {"repo": own}, "head": head}
        self.stored: list[dict[str, Any]] = []
        self.as_stored = lambda body: body
        self.lost = False
        self.ticket_public: bool | None = False
        self.logs: list[tuple[str, str]] = []
        self.ticket_down = False
        self.after: list[str | None] = []

    def call(self, host: str, endpoint: str, payload: dict[str, str] | None = None) -> dict[str, Any]:
        if payload is None:
            return self.pull
        if self.lost:
            raise server.pr_comments.CommentError("the call did not finish within 30s and was killed")
        url = f"{REVIEW_PR}#issuecomment-{len(self.stored) + 1}"
        made = {"id": 1, "html_url": url, "body": self.as_stored(payload["body"])}
        self.stored.append({**made, "author_association": "MEMBER", "created_at": "2026-03-03T00:00:00Z"})
        return made

    async def get_issue(self, issue: str) -> dict[str, Any]:
        if issue != "TEAM-1":
            raise tracker.TrackerError(f"{issue} does not exist")
        return {"id": issue}

    async def is_public(self, issue: str) -> bool | None:
        return self.ticket_public

    async def post_comment(self, issue: str, body: str) -> dict[str, Any]:
        if self.ticket_down:
            raise tracker.TrackerError("the tracker timed out")
        self.logs.append((issue, body))
        return {"id": issue}


@pytest.fixture
def places(tmp_path, monkeypatch) -> _ReviewPlaces:
    made = _ReviewPlaces()

    def gate_tokens(main: Path, reviewed_sha: str, after: str | None) -> dict[str, dict[str, int]] | None:
        assert (main, reviewed_sha) == (tmp_path / "main.jsonl", REVIEWED)
        made.after.append(after)
        return REVIEW_TOKENS

    monkeypatch.setattr(server.pr_comments, "call", made.call)
    monkeypatch.setattr(server.pr_comments, "listed", lambda host, endpoint: made.stored)
    monkeypatch.setattr(server.tracker, "adapter", lambda: made)
    monkeypatch.setattr(server.config, "repo_scratch_dir", lambda start=None: tmp_path)
    monkeypatch.setattr(server, "_transcript_source", lambda session, _: tmp_path / "main.jsonl")
    monkeypatch.setattr(server.sessions, "gate_tokens", gate_tokens)
    return made


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("pull", "ticket_public", "log"),
    [
        ({}, False, "ticket"),
        ({"visibility": "public"}, False, "ticket"),
        ({}, True, "comment"),
        ({}, None, "comment"),
        ({"ref": "fix/SHA-256-digest"}, False, "comment"),
        ({"visibility": "internal", "ref": "plain"}, False, "comment"),
        ({"fork": True}, False, "comment"),
        ({"visibility": "public"}, True, "nowhere"),
        ({"visibility": "public"}, None, "nowhere"),
        ({"visibility": "public", "fork": True}, False, "nowhere"),
        ({"visibility": "public", "ref": "fix/SHA-256-digest"}, False, "nowhere"),
        ({"visibility": None, "ref": "plain"}, False, "nowhere"),
        ({"no tracker": True}, False, "comment"),
        ({"visibility": "public", "no tracker": True}, False, "nowhere"),
    ],
)
async def test_the_cost_of_a_review_goes_only_where_not_everybody_can_read_it(
    places, monkeypatch, pull, ticket_public, log
):
    places.pull["base"]["repo"]["visibility"] = pull.get("visibility", "private")
    places.pull["head"]["ref"] = pull.get("ref", "TEAM-1-add-it")
    places.pull["head"]["repo"] = None if pull.get("fork") else places.pull["head"]["repo"]
    places.ticket_public = ticket_public
    if pull.get("no tracker"):

        def unset() -> None:
            raise server.config.ConfigError("no tracker is set")

        monkeypatch.setattr(server.tracker, "adapter", unset)
    async with mcp.Client(server.mcp) as client:
        arguments = {"pr_url": REVIEW_PR, "session": REVIEWER, "body": "One finding.", "review": json.dumps(REVIEW)}
        result = await client.call_tool("pr_comment", arguments)
    assert result.is_error is False, result.content
    answer = _payload(result)
    assert answer["cost"] == {"log": log, **({"ticket": "TEAM-1"} if log == "ticket" else {}), "known": True}
    assert "warnings" not in answer
    (comment,) = places.stored
    assert answer["url"] == comment["html_url"]
    assert comment["body"].startswith("## Advisory review\n") and "**F1** HIGH `a.py:3`" in comment["body"]
    shows_cost = [word in comment["body"] for word in ("shipyard.pr_review.v1", "918273", "token")]
    assert shows_cost == [log == "comment"] * 3, comment["body"]
    assert len(places.logs) == (log == "ticket")
    if log == "ticket":
        issue, body = places.logs[0]
        assert issue == "TEAM-1" and body.startswith("# Claude Code PR review\n\n```json\n{")
        logged = json.loads(body.partition("```json\n")[2].partition("\n```")[0])
        assert logged["comment_url"] == comment["html_url"] and logged["tokens"] == REVIEW_TOKENS
        assert logged["findings"] == [{"id": "F1", "severity": "HIGH"}]
        assert set(logged) == {
            *("schema", "at", "pr_url", "comment_url", "session", "reviewed_sha", "spec", "findings", "tokens")
        }


async def _post_review(**more: Any) -> dict[str, Any]:
    given: dict[str, Any] = {"pr_url": REVIEW_PR, "body": "One finding.", "session": REVIEWER, "review": REVIEW}
    return await server.pr_comment(**{**given, **more})


@pytest.mark.anyio
async def test_a_cost_that_cannot_be_read_is_a_warning_beside_the_posted_review(places, monkeypatch):
    def unreadable(*_args: Any) -> None:
        raise ValueError("the transcripts of the review cannot be read in full")

    monkeypatch.setattr(server.sessions, "gate_tokens", unreadable)
    answer = await _post_review()
    assert answer["cost"] == {"log": "ticket", "ticket": "TEAM-1", "known": False}
    assert "not known: ValueError: the transcripts of the review" in answer["warnings"][0]
    assert '"tokens": null' in places.logs[0][1] and len(places.stored) == 1
    monkeypatch.setattr(server.sessions, "gate_tokens", lambda *_: None)
    assert "no `sy:gate` run" in (await _post_review())["warnings"][0], "a review without a run is not free"


@pytest.mark.anyio
async def test_a_review_that_is_stored_differently_is_a_warning_with_its_log_and_no_second_post(places):
    places.as_stored = lambda body: body.replace("last row", "first row")
    places.pull["head"]["ref"] = "plain"
    answer = await _post_review()
    (warning,) = answer["warnings"]
    assert answer["url"] in warning and "Do not post it again" in warning
    assert '"input_tokens": 918273' in warning and answer["cost"]["log"] == "comment"


@pytest.mark.anyio
async def test_a_log_that_does_not_reach_the_ticket_is_a_warning_that_carries_it(places):
    places.ticket_down = True
    answer = await _post_review()
    (warning,) = answer["warnings"]
    assert "the tracker timed out" in warning and '"input_tokens": 918273' in warning and "post-log" in warning
    assert answer["cost"] == {"log": "nowhere", "known": True} and len(places.stored) == 1


@pytest.mark.anyio
async def test_a_review_whose_post_has_an_unknown_outcome_is_an_error_and_logs_nothing(places):
    places.lost = True
    with pytest.raises(server.ToolError, match="may already be posted"):
        await _post_review()
    assert places.logs == []


@pytest.mark.anyio
async def test_the_cost_of_a_second_review_starts_after_the_sessions_first_and_not_after_a_copy_of_it(places):
    await _post_review()
    first = places.stored[0]
    places.stored.append({**first, "author_association": "NONE", "created_at": "2026-03-09T00:00:00Z"})
    other = first["body"].replace(REVIEWER, REVIEWER.replace("a", "b"))
    places.stored.append({**first, "body": other, "created_at": "2026-03-08T00:00:00Z"})
    await _post_review()
    assert places.after == [None, "2026-03-03T00:00:00Z"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("more", "says"),
    [
        ({"record": {"kind": "pr"}}, "goes without `record`"),
        ({"reply_to": 5}, "goes without `record`"),
        ({"agent_detail": "x"}, "goes without `record`"),
        ({"review": {**REVIEW, "reviewed_sha": "abc"}}, "`review.reviewed_sha`: String should match"),
        ({"body": "- [x] **F1** fixed"}, "`body` holds a box"),
        ({"body": f"Look in {Path.home()}/trees/pr-review-7"}, "body: names a path of this machine"),
        (
            {"review": {**REVIEW, "findings": [{"severity": "LOW", "at": "a.py:3", "what": "see /home/ana/a.py"}]}},
            "review.findings.0.what: names a path of this machine",
        ),
    ],
)
async def test_a_review_that_should_not_be_posted_is_refused_with_nothing_written(places, more, says):
    with pytest.raises(server.ToolError, match="Nothing was posted") as err:
        await _post_review(**more)
    assert says in str(err.value), err.value
    assert places.stored == [] and places.logs == []


@pytest.mark.anyio
async def test_every_text_of_a_review_is_scrubbed(places, monkeypatch):
    monkeypatch.setenv(FAKE_SECRET_VAR, FAKE_SECRET)
    found = {"severity": "LOW", "at": "a.py:3", "what": f"logs {FAKE_SECRET}"}
    answer = await _post_review(body=f"It holds {FAKE_SECRET}.", review={**REVIEW, "findings": [found]})
    assert answer["scrub"]["redactions"] == 2
    assert FAKE_SECRET not in places.stored[0]["body"] and FAKE_SECRET not in str(answer)


@pytest.mark.anyio
async def test_pr_review_scope_gives_the_ticket_that_the_tracker_has_in_place_of_the_keys_the_pr_names(
    places, monkeypatch
):
    scoped = {"tree": "/t", "tickets": ["SHA-256", "TEAM-1"]}
    monkeypatch.setattr(server.pr_reviews, "scope", lambda url: dict(scoped))
    assert await server.pr_review_scope(REVIEW_PR) == {"tree": "/t", "ticket": "TEAM-1"}
    scoped["tickets"] = ["SHA-256"]
    assert await server.pr_review_scope(REVIEW_PR) == {"tree": "/t", "ticket": None}

    def refuse(_url: str) -> None:
        raise server.pr_comments.CommentError("the diff has 0 files")

    monkeypatch.setattr(server.pr_reviews, "scope", refuse)
    with pytest.raises(server.ToolError, match="0 files"):
        await server.pr_review_scope(REVIEW_PR)


@pytest.mark.anyio
async def test_retro_gather_keeps_the_answers_to_reviews_or_why_they_were_not_read(scratch_root, monkeypatch):
    def gather(_first: Any, _last: Any, _tz: Any, _repos: Any, out: Path, *_: Any) -> dict[str, Any]:
        out.mkdir(parents=True, exist_ok=True)
        return {"out": str(out)}

    async def answers(repos: list[str], window: Any, _adapter: Any) -> dict[str, Any]:
        days = [edge.isoformat() for edge in window]
        assert days == ["2026-11-01T00:00:00+10:00", "2026-11-03T00:00:00+10:00"], "the last day counts whole"
        return {"reviews": [], "not_counted": len(repos)}

    monkeypatch.setattr(server.retro, "gather", gather)
    monkeypatch.setattr(reviews, "answers", answers)
    monkeypatch.setattr(server.tracker, "adapter", lambda: None)
    asked: dict[str, Any] = {"since": "2026-11-01", "until": "2026-11-02", "tz": "Australia/Brisbane"}
    out = Path((await server.retro_gather(**asked, repos=["acme/widgets"]))["out"])
    assert json.loads((out / "pr-reviews.json").read_text()) == {"reviews": [], "not_counted": 1}

    async def fail(*_: Any) -> None:
        raise server.pr_comments.CommentError("the code host did not answer")

    monkeypatch.setattr(reviews, "answers", fail)
    await server.retro_gather(**asked, repos=["acme/widgets"])
    assert json.loads((out / "pr-reviews.json").read_text()) == {"failed": "CommentError: the code host did not answer"}
