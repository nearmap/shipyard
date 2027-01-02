"""The `shipyard.record.v1` record: what a writer refuses, what the comment says, and what a reader makes of it."""

from __future__ import annotations

from collections.abc import Callable
import json
from pathlib import Path
import re
import time
from typing import Any

import pytest

from sy_tools import records, server

SHA = "5e1f0c9d2b7a4836a1c0e9f8d7b6a5c4d3e2f1a0"
MVP_SHA = "0123456789abcdef0123456789abcdef01234567"
BAIL_ID = "MY_PROJ-12-v3-GATE-r2"
BAIL_URL = "https://tracker.example/browse/MY_PROJ-12?focusedCommentId=40"

SPEC: dict[str, Any] = {
    "plan_base_sha": SHA,
    "resolves_bail": BAIL_ID,
    "carried_fixes": ["F1", "F_2"],
    "standards_exceptions": [],
    "docs": ["docs/usage.md", "docs/some_file.md: the new key"],
    "visual_debug": [],
    "pre_gate_checkpoint": "draft PR",
    "reviewer_orientation": "This is a speed change, not a feature.",
    "reference": {"branch": "mvp/fast_path", "sha": MVP_SHA},
    "checks": [
        {"id": "V1", "kind": "obligation", "lens": "data loss", "check": "no row is dropped", "evidence": "test_rows"},
        {"id": "AC1", "kind": "metric", "check": "p95 falls below 2 s", "evidence": "the `bench` task"},
    ],
    "profile": {"start": "cheap", "build": "standard", "gate": "standard", "effort": "high"},
}
BAIL: dict[str, Any] = {
    "id": BAIL_ID,
    "kind": "plan-contract",
    "phase": "GATE",
    "plan_version": 3,
    "reason": "I2 and AC4: both cannot hold",
    "invalidates": ["I2", "AC4"],
    "findings": [],
    "owner_options": ["drop I2", "keep it, and lose AC4"],
    "anchors": ["app/db.py:12"],
    "pending_fixes": [],
    "verdict": ["scratch/gate_r2.md"],
    "branch": "feat/fast_path",
    "pr": 7,
    "head_sha": MVP_SHA,
}
CONTEXT: dict[str, Any] = {
    "workflow": "spec",
    "state_at": "2026-01-01T09:00:00+00:00",
    "resume": "/sy:spec MY_PROJ-12",
    "goal": "Make the import fast.",
    "next": "Ask which cache to use.\n- then post the plan",
    "decisions": [
        {"decision": "Keep the old format", "why": "Two teams read it", "by": "person", "from": "spec"},
        {"decision": "Use a queue", "why": None, "by": "agent", "from": "spec"},
        {"decision": "No new table", "why": "speed", "by": None, "from": "spec"},
    ],
    "done": [{"item": "read the import", "evidence": "app/db.py:12"}, {"item": "timed it", "evidence": None}],
    "open_threads": ["the flaky test"],
    "questions": [
        {
            "question": "Which cache?",
            "options": [{"label": "Disk", "description": "slow, cheap"}, {"label": "Memory", "description": None}],
            "context": "step 3 rests on it",
            "owner": "Ben",
        }
    ],
    "ruled_out": [{"option": "a cron job", "why": "it hid failures"}],
    "findings": [{"text": "p95 is 9 s", "link": "https://example.com/run/1"}],
    "ship": None,
    "draft": {"id": "att-7", "filename": "MY_PROJ-12-context-v1-draft.md"},
}
SHIP_RUN: dict[str, Any] = {
    "plan_version": 3,
    "plan_comment": "1001",
    "branch": "MY_PROJ-12/fast_import",
    "pushed_head": SHA,
    "pr": 7,
    "running": "GATE",
    "unpushed_commits": 2,
    "uncommitted": "yes",
    "unmerged_slices": ["s2", "s3"],
    "unfinished_slices": ["s2", "s3", "s4"],
    "bail": BAIL_ID,
}
PR_URL = "https://example.com/o/some_repo/pull/7"
FOUND = [{"answer": "PROJ-7/Q3b", "what": "the index has no `site_id`"}]
AFTER: dict[str, tuple[str, dict[str, Any]]] = {
    "run": (
        "# Ship retrospective",
        {
            "approach": "doit",
            "pr": PR_URL,
            "reviewed_sha": SHA,
            "room_findings": FOUND,
            "decisions": [
                {"decision": "keep old_name", "why": "two callers", "by": "person"},
                {"decision": "one more test", "why": "a gap", "by": "agent"},
                {"decision": "no cache", "why": "speed", "by": None},
            ],
        },
    ),
    "spike": ("# Spike verdict", {"artifact": "scratch/q_1/README.md", "room_findings": []}),
    "report": ("# Report ledger", {"follows": "10004", "also_seen": ["10003"]}),
    "mvp-brief": ("# MVP brief", {}),
    "mvp-ledger": (
        "# MVP ledger",
        {
            "follows": "10004",
            "also_seen": ["10003"],
            "change": "hold",
            "rules": ["Answers come from the live index."],
            "decisions": [{"decision": "Drop the export", "why": "nobody asked for it"}],
            "deploys": [{"target": "test_site", "sha": SHA, "version_check": "/version shows it", "smoke": "passed"}],
            "hold": {"target": "test_site", "since": "2026-01-02", "side_effect": "its users see the new page"},
            "bugs": [{"ticket": "PROJ-9", "symptom": "the list is empty on a phone"}],
            "harvest": None,
            "read_on_resume": ["docs/search.md"],
        },
    ),
    "mvp-reference": (
        "# MVP reference",
        {
            "branch": "PROJ-1/search_page",
            "sha": MVP_SHA,
            "shortcuts": [{"commits": ["a1b2c3d", "e4f5a6b"], "what": "a fake index -> the live one"}],
            "mvp": "PROJ-1",
        },
    ),
    "mvp-manifest": (
        "# MVP coverage manifest",
        {"reference_sha": MVP_SHA, "tasks": ["PROJ-2", "PROJ-3"], "groups": ["the admin pages"]},
    ),
    "pr": (
        f"# Review and acceptance — {SHA}",
        {
            "reviewed_sha": SHA,
            "checks": [
                {"id": "AC1", "result": "passed", "evidence": "test_rows"},
                {"id": "AC2", "result": "not run", "evidence": "needs the live site"},
            ],
        },
    ),
}
"""The kinds that stand after a build, a spike, a report and an MVP: the heading of each and fields for all of it."""
SINGLE = [kind for kind in AFTER if kind != "pr"]
OLD_PLAN = "# Execution Plan v{}\n\nSupersedes: v1\nApproach: spec\n\nWhy."
COPIED_FROM = "copied from comment 1 by Ana"


def _record(fields: dict[str, Any] = SPEC, *, base: int | None = 4, on: str = "MY_PROJ-12", **more: Any) -> Any:
    kind = "spec" if "checks" in fields else "bail"
    given: dict[str, Any] = {"kind": kind, "fields": fields, "sources": [{"what": "bail", "ref": BAIL_URL}]}
    if kind == "spec":
        given |= {"base_version": base, "approved_by": "Ana O'Neil"}
    replaces = more.pop("replaces", [{"version": base, "comment": "40"}] if kind == "spec" and base else [])
    write = more.pop("write", "w-1")
    return records.new_record(
        records.draft(given, lambda text: text),
        on=on,
        write=write,
        program="1.65.0",
        for_="Ana",
        approved_at="2026-01-02T03:04:05Z",
        replaces=replaces,
    )


def _context(**change: Any) -> Any:
    for_ = change.pop("for_", "Ana")
    return records.new_record(
        records.draft({"kind": "context", "fields": {**CONTEXT, **change}}, lambda text: text),
        on="MY_PROJ-12",
        write="w-1",
        program="1.65.0",
        for_=for_,
        approved_at="",
    )


def _after(kind: str, *, write: str = "w-1", on: str = "PROJ-1", **change: Any) -> Any:
    given = {"kind": kind, "fields": {**AFTER[kind][1], **change}}
    return records.new_record(
        records.draft(given, lambda text: text), on=on, write=write, program="1.65.0", for_="Ana", approved_at=""
    )


def _body(record: Any, human: str = "Why this way.", detail: str = "## Changes\n\n1. Edit `app.py`.") -> str:
    return server._two_part("human", *records.compose(record, human, detail))


def _comment(id: str, body: str, minute: int = 0, **more: Any) -> dict[str, Any]:
    return {
        "id": id,
        "author": "Ana",
        "created": f"2026-01-01T00:{minute:02}:00Z",
        "edited": False,
        "body": body,
    } | more


def _data(record: Any, change: Callable[[dict[str, Any]], object] = lambda data: None) -> str:
    """The record's block with its JSON changed, made without the module's own writer."""
    data = record.model_dump(by_alias=True)
    change(data)
    return f"```json\n{json.dumps(data)}\n```"


def _under(heading: str, block: str) -> str:
    return f"{heading}\n\nWhy.\n\n{block}\n"


def _read(body: str) -> records.Found:
    found = records.parse(body)
    assert found is not None
    return found


# --- Writing --------------------------------------------------------------------------------------------------------


def test_a_spec_prints_each_field_under_its_label_and_ends_with_its_data():
    halves = records.compose(_record(), "Why this way.", "## Changes\n\n1. Edit `app.py`.")
    assert halves.human == (
        "# Execution Plan v5\n\nSupersedes: v4\n\nApproach: spec\n\nApproved by Ana O'Neil, as the agent reports.\n\n"
        "Why this way."
    )
    text, data = halves.agent_detail.split("\n\n```json\n")
    assert text == (
        f"- plan base: `PLAN_BASE_SHA` `{SHA}`\n"
        f"- resolves bail: `{BAIL_ID}`\n"
        "- carried fixes: F1, `F_2`\n"
        "- standards exceptions: none\n"
        "- docs requiring updates: docs/usage.md; `docs/some_file.md`: the new key\n"
        "- visual-debug obligations: none\n"
        "- pre-gate checkpoint: draft PR\n"
        "- reviewer orientation: This is a speed change, not a feature.\n"
        f"- reference: `mvp/fast_path@{MVP_SHA}`\n\n"
        "verification obligations:\n\n"
        "- V1: data loss → no row is dropped → `test_rows`\n\n"
        "tests and acceptance criteria:\n\n"
        "- AC1 (metric): p95 falls below 2 s → the `bench` task\n\n"
        "## Changes\n\n1. Edit `app.py`.\n\n"
        "Approach: spec\n\n/sy:ship `MY_PROJ-12`\n\nSTART cheap / BUILD standard / GATE standard / effort high"
    )
    assert json.loads(data.removesuffix("\n```")) == {
        "schema": "shipyard.record.v1",
        "kind": "spec",
        "form": 1,
        "on": "MY_PROJ-12",
        "name": None,
        "version": 5,
        "replaces": [{"version": 4, "comment": "40"}],
        "program": "1.65.0",
        "for": "Ana",
        "approved": {"by": "Ana O'Neil", "at": "2026-01-02T03:04:05Z"},
        "sources": [{"what": "bail", "ref": BAIL_URL}],
        "write": "w-1",
        "body": {**SPEC, "approach": "spec", "checks": [SPEC["checks"][0], {**SPEC["checks"][1], "lens": None}]},
    }


def test_fields_that_are_null_print_none_or_nothing():
    fields = {**SPEC, "resolves_bail": None, "carried_fixes": [], "reviewer_orientation": None, "reference": None}
    fields["checks"] = [{"id": "AC1", "kind": "scenario", "check": "it runs", "evidence": "the suite"}]
    halves = records.compose(_record(fields, base=None), "Why.", "")
    assert halves.human.startswith("# Execution Plan v1\n\nApproach: spec\n\n"), "a first version supersedes nothing"
    text = halves.agent_detail.split("\n\n```json")[0]
    assert "- resolves bail: none\n- carried fixes: none\n" in text
    assert "orientation" not in text and "- reference" not in text
    assert "verification obligations: none\n\ntests and acceptance criteria:\n\n- AC1" in text


@pytest.mark.parametrize("item", ["- I1: no row is dropped", "* I1", "+ I1", "1. Edit", "2) Edit", "- [ ] Edit"])
def test_a_list_of_the_agents_own_does_not_join_the_last_printed_one(item):
    for detail in (item, f"\n  {item}\n"):
        text = records.compose(_record(), "Why.", detail).agent_detail
        assert f"the `bench` task\n\nIn the agent's own words:\n\n{item}\n\nApproach: spec" in text, text
    for detail in ("", f"## Changes\n\n{item}", f"Changes:\n\n{item}", "-5 degrees", "1.5 s", "```\n- x\n```"):
        assert "own words" not in records.compose(_record(), "Why.", detail).agent_detail, detail


def test_a_bail_prints_todays_yaml_and_needs_no_detail():
    halves = records.compose(_record(BAIL), "Two rules contradict.", "")
    assert halves.human == f"# Bail to spec — {BAIL_ID}\n\nTwo rules contradict."
    assert halves.agent_detail.startswith(
        f"```yaml\nbail:\n  id: {BAIL_ID}\n  kind: plan-contract\n  phase: GATE\n  plan_version: 3\n"
        "  reason: 'I2 and AC4: both cannot hold'\n  invalidates: [I2, AC4]\n  findings: []\n"
        "  owner_options: [drop I2, 'keep it, and lose AC4']\n  anchors: ['app/db.py:12']\n  pending_fixes: null\n"
        "  verdict: scratch/gate_r2.md\n  branch: feat/fast_path\n  pr: 7\n"
        f"  head_sha: {MVP_SHA}\n```\n\n```json\n"
    )


def test_a_context_opens_as_a_report_and_prints_each_part_under_its_label():
    record = _context()
    halves = records.compose(record, records.context_human(record.body), "")
    assert halves.human == (
        "# Working context v1\n\nWhat Ana's run knew at 2026-01-01T09:00:00+00:00\n\n"
        "It is a report, not a decision for you.\n\n"
        "- Goal: Make the import fast.\n- Next: Ask which cache to use.\n  - `-` then post the plan"
    )
    text, data = halves.agent_detail.split("\n\n```json\n")
    assert text == (
        "- workflow: spec\n"
        "- state as of: 2026-01-01T09:00:00+00:00\n"
        "- resumed there with: `/sy:spec MY_PROJ-12`\n"
        "- draft: `MY_PROJ-12-context-v1-draft.md`, attachment `att-7`\n"
        "- goal: Make the import fast.\n"
        "- next: Ask which cache to use.\n  - `-` then post the plan\n\n"
        "decisions:\n\n"
        "- Keep the old format\n  - why: Two teams read it\n  - settled by a person, from spec\n"
        "- Use a queue\n  - why: not recorded\n  - settled by the agent, from spec\n"
        "- No new table\n  - why: speed\n  - who settled it is not recorded, from spec\n\n"
        "open questions:\n\n"
        "- Which cache?\n  - option: Disk: slow, cheap\n  - option: Memory\n  - context: step 3 rests on it\n"
        "  - owner: Ben\n\n"
        "open threads:\n\n- the flaky test\n\n"
        "done:\n\n- read the import\n  - evidence: app/db.py:12\n- timed it\n  - evidence: not recorded\n\n"
        "ruled out:\n\n- a cron job\n  - why: it hid failures\n\n"
        "findings:\n\n- p95 is 9 s\n  - link: https://example.com/run/1"
    )
    assert json.loads(data.removesuffix("\n```"))["body"] == CONTEXT, "the data keeps the lines of a text as given"


def test_a_context_that_names_nobody_and_holds_nothing_says_so():
    empty = dict.fromkeys(("workflow", "resume", "goal", "next", "draft"))
    empty |= {name: [] for name in ("decisions", "done", "open_threads", "questions", "ruled_out", "findings")}
    record = _context(**empty, for_=None)
    halves = records.compose(record, records.context_human(record.body), "")
    assert "\n\nWhat this run knew at 2026-01-01T09:00:00+00:00\n\n" in halves.human
    assert halves.human.endswith("\n\n- Goal: not recorded\n- Next: not recorded")
    text = halves.agent_detail.split("\n\n```json")[0]
    assert "- workflow: not recorded\n" in text and "- draft: none\n" in text
    for part in ("decisions", "open questions", "open threads", "done", "ruled out", "findings"):
        assert f"\n\n{part}: none recorded" in text, part
    assert "\n\nship:" not in text


def test_what_of_a_ship_run_could_not_be_measured_is_printed_as_not_known():
    def ship(**change: Any) -> str:
        record = _context(workflow="ship", ship={**SHIP_RUN, **change})
        return records.compose(record, "x", "").agent_detail.split("\n\nship:\n\n")[1].split("\n\n")[0]

    assert ship() == (
        "- plan: v3, comment 1001\n"
        "- branch: `MY_PROJ-12/fast_import`\n"
        f"- pushed head: `{SHA}`\n"
        "- PR: 7\n"
        "- running at the time: GATE\n"
        "- unpushed commits: 2\n"
        "- uncommitted changes: yes\n"
        "- slices not finished: s2; s3; s4\n"
        "- commits of slices not merged: s2; s3\n"
        f"- unresolved bail: `{BAIL_ID}`"
    )
    assert ship(**dict.fromkeys(SHIP_RUN)) == (
        "- plan: not recorded\n- branch: not recorded\n- pushed head: not known\n- PR: not recorded\n"
        "- running at the time: nothing\n- unpushed commits: not known\n- uncommitted changes: not known\n"
        "- slices not finished: not known\n- commits of slices not merged: not known\n- unresolved bail: none"
    )
    measured = ship(unpushed_commits=0, uncommitted="no", unmerged_slices=[], unfinished_slices=["s4"])
    assert "- unpushed commits: 0\n- uncommitted changes: no\n- slices not finished: s4\n" in measured
    assert "- commits of slices not merged: none\n" in measured


def test_a_context_is_versioned_and_nobody_approves_it():
    given = {"kind": "context", "fields": CONTEXT, "base_version": 2}
    assert records.draft(given, str).version == 3
    with pytest.raises(ValueError, match="approved_by: a context is not approved by anybody"):
        records.draft({**given, "approved_by": "Ana"}, str)
    form = records.form_text("context")
    assert form.startswith("Heading, which code writes: # Working context v<N>\n")
    assert "\n  - `from` (text): " in form and "`base_version`" in form


def test_two_contexts_of_one_version_clash_and_the_next_one_settles_them():
    first, second = _comment("1", _body(_context())), _comment("2", _body(_context(goal="another")), 1)
    second["body"] = second["body"].replace('"w-1"', '"w-2"')
    assert [f.state for f in records.index([first, second], "MY_PROJ-12")] == ["clash", "clash"]
    standing = records.highest([first, second], "context")
    assert standing and standing.version == 1 and len(standing.comments) == 2


def test_a_bails_lists_print_as_the_lines_of_text_that_the_last_release_wrote():
    findings = [{"id": "F2", "root_cause_key": "wrong_name"}, {"id": "F3", "root_cause_key": "no_test"}]
    record = _record({**BAIL, "findings": findings, "pending_fixes": ["a_r1.md", "a_r2.md"], "verdict": []})
    text, data = records.compose(record, "Why.", "").agent_detail.split("\n\n```json\n")
    assert "\n  findings: [F2 wrong_name, F3 no_test]\n" in text
    assert "\n  pending_fixes: a_r1.md, a_r2.md\n  verdict: null\n" in text
    body = json.loads(data.removesuffix("\n```"))["body"]
    assert (body["findings"], body["pending_fixes"], body["verdict"]) == (findings, ["a_r1.md", "a_r2.md"], [])


@pytest.mark.parametrize(
    ("change", "fault"),
    [
        ({"plan_base_sha": SHA[:7]}, "fields.plan_base_sha: must be a full commit SHA"),
        ({"carried_fixes": "F1"}, "fields.carried_fixes: Input should be a valid list"),
        ({"docs": ["a\nb"]}, "fields.docs.0: must be one line of text"),
        ({"docs": ["a\u2028b"]}, "fields.docs.0: must be one line of text"),
        ({"docs": ["a\x00b"]}, "fields.docs.0: must be one line of text"),
        ({"docs": ["\ud800"]}, "fields.docs.0: "),
        ({"docs": [" "]}, "fields.docs.0: String should have at least 1 character"),
        ({"resolves_bail": "a `b`"}, "fields.resolves_bail: must be an id"),
        ({"pre_gate_checkpoint": "maybe"}, "fields.pre_gate_checkpoint: Input should be 'none', 'draft PR' or"),
        ({"checks": []}, "fields.checks: List should have at least 1 item"),
        ({"approach": "a b"}, "fields.approach: must be an approach id"),
        ({"plan base": SHA}, "fields.plan base: is not a field of this form"),
        ({"reference": {"branch": "a b", "sha": SHA}}, "fields.reference.branch: must be one word"),
    ],
)
def test_a_field_that_does_not_fit_is_refused_by_its_path(change, fault):
    with pytest.raises(ValueError) as raised:
        records.draft({"kind": "spec", "fields": {**SPEC, **change}}, str)
    assert str(raised.value).startswith(fault), str(raised.value)
    assert ";" not in str(raised.value), "one fault is one message"


@pytest.mark.parametrize(
    ("change", "fault"),
    [
        ({"plan_version": 5}, "fields.id: must end in `-v5-GATE-r<gate round, or 0>`"),
        ({"phase": "BUILD"}, "fields.id: must end in `-v3-BUILD-r<gate round, or 0>`"),
        ({"id": "-v3-GATE-r2"}, "fields.id: "),
        ({"id": "MY_PROJ-12-v3-GATE-r2-again"}, "fields.id: must end in `-v3-GATE-r"),
        ({"head_sha": None}, "fields.head_sha: is null when `branch` is, and only then"),
        ({"branch": None}, "fields.head_sha: is null when `branch` is, and only then"),
        ({"verdict": "a.md b.md"}, "fields.verdict: Input should be a valid list"),
        ({"findings": ["F2 wrong_name"]}, "fields.findings.0: "),
    ],
)
def test_a_bail_whose_fields_do_not_agree_or_pack_a_list_in_one_text_is_refused(change, fault):
    with pytest.raises(ValueError) as raised:
        records.draft({"kind": "bail", "fields": {**BAIL, **change}}, str)
    assert str(raised.value).startswith(fault), str(raised.value)


def test_a_bail_from_before_the_branch_names_neither_branch_nor_head():
    record = _record({**BAIL, "id": "MY_PROJ-12-v3-START-r0", "phase": "START", "branch": None, "head_sha": None})
    assert "\n  branch: null\n  pr: 7\n  head_sha: null\n" in _body(record, detail="")


@pytest.mark.parametrize(
    "ref",
    [
        *("v3", "the third version", "comment 40", "40", "IC_kwDO1", BAIL_ID, "PROJ-1", "answers", "scratch/gate.md"),
        *("ftp://a.example/x", "file:///etc/x", "//a.example/x", "a.example/x", "https://", "https:///x"),
        *("https://?x", f"{BAIL_URL} and v3", f"see {BAIL_URL}", "javascript:https://a.example"),
    ],
)
def test_a_source_is_a_url_when_written_and_any_line_when_read(ref):
    given = {"kind": "bail", "fields": BAIL, "sources": [{"what": "room answers", "ref": ref}]}
    with pytest.raises(ValueError) as raised:
        records.draft(given, str)
    assert str(raised.value) == "sources.0.ref: must be a URL with http or https"
    stored = _data(_record(BAIL), lambda data: data["sources"][0].update(ref=ref))
    assert _read(_under(f"# Bail to spec — {BAIL_ID}", stored)).state == "checked"


@pytest.mark.parametrize("ref", [BAIL_URL, "http://localhost:8080", "HTTPS://a.example/o/r/issues/1#comment-10002"])
def test_the_url_of_a_source_is_kept_as_given(ref):
    given = {"kind": "bail", "fields": BAIL, "sources": [{"what": "bail", "ref": ref}]}
    assert records.draft(given, str).sources[0].ref == ref


def test_every_fault_is_in_one_message():
    checks = [
        {"id": "AC1", "kind": "scenario", "check": "x", "evidence": "y"},
        {"id": " AC1", "kind": "metric", "lens": "speed", "check": 3},
        {"id": "V1", "kind": "obligation", "check": "x", "evidence": "y"},
    ]
    fields = {key: value for key, value in SPEC.items() if key != "docs"} | {"checks": checks, "odd": 1}
    given = {
        "kind": "spec",
        "fields": fields,
        "base_version": True,
        "approved_by": "Ana\n# v9",
        "sources": [{}],
        "x": 1,
    }
    with pytest.raises(ValueError) as raised:
        records.draft(given, str)
    paths = {fault.split(": ")[0] for fault in str(raised.value).split("; ")}
    assert paths == {
        "fields.docs",
        "fields.odd",
        "fields.checks.1.id",
        "fields.checks.1.lens",
        "fields.checks.1.check",
        "fields.checks.1.evidence",
        "fields.checks.2.lens",
        "base_version",
        "approved_by",
        "sources.0.what",
        "sources.0.ref",
        "x",
    }


@pytest.mark.parametrize(
    ("given", "fault"),
    [
        ("spec", "record: must be an object"),
        ({}, "kind: must be one of spec, bail"),
        ({"kind": ["spec"], "fields": {}}, "kind: must be one of spec, bail"),
        ({"kind": "spec", "fields": None}, "fields: "),
        ({"kind": "bail", "fields": BAIL, "base_version": 3}, "base_version: a bail has no version"),
        ({"kind": "bail", "fields": BAIL, "approved_by": "Ana"}, "approved_by: a bail is not approved"),
        ({"kind": "bail", "fields": {**BAIL, "pr": True}}, "fields.pr: Input should be a valid integer"),
        ({"kind": "bail", "fields": {**BAIL, "plan_version": 0}}, "fields.plan_version: Input should be greater"),
        ({"kind": "spec", "fields": SPEC, "base_version": 0}, "base_version: Input should be greater"),
        ({"kind": "spec", "fields": SPEC, "approved_by": "ana@example.com"}, "approved_by: must be one person's name"),
        ({"kind": "spec", "fields": SPEC, "approved_by": "..."}, "approved_by: must be one person's name"),
    ],
)
def test_what_stands_around_the_fields_is_checked_too(given, fault):
    with pytest.raises(ValueError) as raised:
        records.draft(given, str)
    assert str(raised.value).startswith(fault), str(raised.value)


def test_the_approach_of_a_plan_is_spec_unless_another_is_given():
    fields = {name: value for name, value in SPEC.items() if name != "approach"}
    assert _record(fields).body.approach == "spec"
    assert "\n\nApproach: spec\n\n" in _body(_record(fields))
    assert _record({**fields, "approach": "mvp-fold.2"}).body.approach == "mvp-fold.2"


@pytest.mark.parametrize(
    ("given", "mark"),
    [
        ({"kind": "spec"}, "v1"),
        ({"kind": "spec", "base_version": 4, "fields": None}, "v5"),
        ({"kind": "bail", "fields": {"id": " a-1 "}}, "a-1"),
        ({"kind": "spec", "base_version": "4"}, None),
        ({"kind": "spec", "base_version": True}, None),
        ({"kind": "bail", "fields": {}}, None),
        ({"kind": []}, None),
        ("spec", None),
    ],
)
def test_what_a_heading_will_say_is_known_before_the_fields_are_checked(given, mark):
    found = records.mark_of(given)
    assert (str(found) if found else None) == mark


def test_a_name_in_any_script_may_approve():
    given = {"kind": "spec", "fields": SPEC, "approved_by": "José नीना Smith-Jones Jr."}
    assert records.draft(given, str).approved_by == "José नीना Smith-Jones Jr."


def test_clean_sees_every_text_value_and_its_result_is_what_stands_and_what_is_checked():
    seen: list[str] = []

    def clean(text: str) -> str:
        seen.append(text)
        return text.replace('p"w', "<REDACTED:X_TOKEN>")

    fields = {**SPEC, "docs": ['uses p"w here']}
    given = {"kind": "spec", "fields": fields, "approved_by": "Ana", "sources": [{"what": "other", "ref": BAIL_URL}]}
    assert records.draft(given, clean).fields.model_dump()["docs"] == ["uses <REDACTED:X_TOKEN> here"]
    texts = {'uses p"w here', "Ana", "other", BAIL_URL, SHA, BAIL_ID, "mvp/fast_path", "cheap", "test_rows"}
    assert texts <= set(seen)
    with pytest.raises(ValueError, match=r"^approved_by: must be one person's name") as raised:
        records.draft({**given, "approved_by": 'p"w'}, clean)
    assert 'p"w' not in str(raised.value)


def test_the_writers_own_values_are_checked_as_well():
    checked = records.draft({"kind": "spec", "fields": SPEC}, str)
    with pytest.raises(ValueError, match=r"on: must be one line of text; replaces\.0\.version: .*; program: "):
        records.new_record(
            checked,
            on="A\nB",
            write="w",
            program="",
            for_=None,
            approved_at="",
            replaces=[{"version": True, "comment": "1"}],
        )


@pytest.mark.parametrize("opening", ["# Execution Plan v5", "\n#  Execution Plan v5  \r"])
def test_a_repeated_heading_is_dropped_from_the_persons_half(opening):
    human = records.compose(_record(), f"{opening}\nWhy.", "").human
    assert human.count("Execution Plan") == 1
    assert human.endswith("\n\nWhy.")


def test_a_bails_heading_is_recognised_as_a_rich_text_tracker_gives_it_back():
    assert records.without_heading("# Bail to spec — MY\\_PROJ-12-v3-GATE-r2\n\nWhy.", "bail", name=BAIL_ID) == "Why."


@pytest.mark.parametrize(
    ("record", "human"),
    [
        (_record(), "# Execution Plan v4\n\nWhy."),
        (_record(), "## Execution Plan v5\n\nWhy."),
        (_record(), "# Execution Plan v5 (continued)\n\nWhy."),
        (_record(), "# Execution Plan v5"),
        (_record(BAIL), "# Bail to spec — OTHER-1-v1-GATE-r1\n\nWhy."),
    ],
)
def test_a_persons_half_for_another_record_or_with_nothing_in_it_is_refused(record, human):
    with pytest.raises(ValueError, match=r"^human: "):
        records.compose(record, human, "")


HOSTILE = [
    "</details> <!-- x",
    "~~~ a``b` c",
    "``` `",
    "`",
    "*a* _b_ [c](d) \\ ~e~ <REDACTED:X_TOKEN>",
    '"quoted" \\" \\u003c',
    "x" * 5_000,
    "# Execution Plan v9",
    "naïve — ✅ \u202e",
]


@pytest.mark.parametrize("text", HOSTILE)
def test_hostile_text_in_any_field_reads_back_as_the_same_record(text):
    spec = {
        **SPEC,
        "carried_fixes": [text],
        "standards_exceptions": [text],
        "docs": [text, text],
        "visual_debug": [text],
        "reviewer_orientation": text,
        "checks": [{"id": "V1", "kind": "obligation", "lens": text, "check": text, "evidence": text}],
    }
    bail = {
        **BAIL,
        "reason": text,
        "invalidates": [text],
        "owner_options": [text],
        "anchors": [text],
        "verdict": [text],
    }
    for record in (_record(spec), _record(bail)):
        body = _body(record, detail="")
        found = _read(body)
        assert (found.state, found.record) == ("checked", record)
        half = server._agent_half(body)
        assert "</details>" not in half.split("```json")[1], "the data opens or closes no tag of the comment"
        assert half.splitlines().count("```json") == 1


def test_the_words_markdown_would_change_are_in_back_ticks_and_code_stays_as_given():
    text = "(some_name), `a_b *c*` and 2*3 or `odd, plain (text)."
    assert records._inline(text) == "(`some_name`), `a_b *c*` and `2*3` or `` `odd ``, plain (text)."


@pytest.mark.parametrize(
    ("text", "printed"),
    [
        ("`docs/`road_map.md, x_`y` and a_b", "`docs/road_map.md`, `x_y` and `a_b`"),
        ("`bench.sh`<baseline> passes", "`bench.sh<baseline>` passes"),
        ("(`src/`*.py) and `docs/`*.md change", "(`src/*.py`) and `docs/*.md` change"),
        ("`run it`<now>, `` `x ``*, ` y `*", "`run it<now>`, `` `x* ``, `y*`"),
        ("(`a_b`), `c`s and x`<y>`z", "(`a_b`), `c`s and x`<y>`z"),
    ],
)
def test_a_code_span_and_the_marks_that_touch_it_become_one_code_span(text, printed):
    assert records._inline(text) == printed


def test_a_long_run_of_marks_in_a_text_takes_no_time():
    start = time.monotonic()
    assert records._inline("` " + "x" * 100_000 + "`*").endswith("x*`")
    assert records._inline("." * 100_000 + "a_" + "." * 100_000 + "x").startswith("`...")
    assert time.monotonic() - start < 1


def test_the_form_names_every_field_with_its_type_and_whether_it_is_required():
    spec, bail = records.form_text("spec"), records.form_text("bail")
    for fields, text in ((SPEC, spec), (BAIL, bail)):
        for name in fields:
            assert f"\n- `{name}` (" in text, name
    assert spec.startswith("Heading, which code writes: # Execution Plan v<N>\n")
    assert '- `pre_gate_checkpoint` ("none", "draft PR", "running preview"): ' in spec
    assert '- `approach` (id; default "spec")\n' in spec
    assert "\n  - `evidence` (text): " in spec
    assert "`approved_by`" in spec and "`base_version`" in spec
    assert bail.startswith("Heading, which code writes: # Bail to spec — <id>\n")
    assert "`approved_by`" not in bail and "`base_version`" not in bail, "a bail has neither"
    assert "`sources`" in bail
    with pytest.raises(ValueError, match="kind: must be one of spec, bail"):
        records.form_text("roadmap")


def test_the_form_says_once_what_holds_for_every_field_and_writes_a_plain_object_on_its_own_line():
    spec, bail = records.form_text("spec"), records.form_text("bail")
    for form in (spec, bail):
        assert form.count("required") == form.count("one line") == form.count("null for none") == 1, form
    assert "\n- `reference` ({`branch`: word, `sha`: full SHA} or null): " in spec
    assert "\n- `profile` ({`start`: word, `build`: word, `gate`: word, `effort`: word}): " in spec
    assert "\n- `findings` (list of {`id`: text, `root_cause_key`: text})\n" in bail
    assert "\n- `sources` (list of {`what`: text, `ref`: URL}; default []): " in bail


def test_the_file_that_the_ship_agents_take_a_bails_kind_from_lists_every_kind():
    text = (Path(records.__file__).parents[1] / "skills/ship/references/bail-reentry.md").read_text(encoding="utf-8")
    kinds = records.BailBody.model_json_schema()["properties"]["kind"]["enum"]
    assert len(kinds) == 7 and all(f"`{kind}`" in text for kind in kinds)


def test_the_file_that_the_gate_takes_the_pr_record_from_and_the_code_name_what_a_review_ran_with():
    text = (Path(records.__file__).parents[1] / "skills/ship/references/immutable-gate.md").read_text(encoding="utf-8")
    assert "`agent_detail`: the review's base SHA, model and effort" in text
    printed = records.KINDS["pr"].printed(records.PrBody(reviewed_sha=SHA, checks=[]))
    assert printed.startswith(f"- REVIEWED_SHA: `{SHA}`\n"), "code writes the fourth"


INLINE = {
    "skills/spike/SKILL.md": ["spike"],
    "skills/mvp/references/kickoff.md": ["mvp-brief"],
    "skills/mvp/references/harvest.md": ["mvp-reference", "mvp-manifest"],
}
"""Each file that gives a whole record, so that nobody has to ask for its form."""


def _inline(path: str) -> list[dict[str, Any]]:
    text = (Path(records.__file__).parents[1] / path).read_text(encoding="utf-8")
    return [json.JSONDecoder().raw_decode(text, at.start())[0] for at in re.finditer(r'\{"kind": "[^"]+", ', text)]


@pytest.mark.parametrize("path", INLINE)
def test_a_record_that_a_skill_gives_whole_names_every_field_of_the_form_and_no_other(path):
    given = _inline(path)
    assert [one["kind"] for one in given] == INLINE[path]
    values = {"sha": SHA, "reference_sha": SHA, "commits": SHA[:7], "answer": "PROJ-7/Q3b"}

    def filled(value: Any, key: str = "") -> Any:
        if isinstance(value, dict):
            return {name: filled(inner, name) for name, inner in value.items()}
        if isinstance(value, list):
            return [filled(inner, key) for inner in value]
        return value if key == "kind" else values.get(key, "PROJ-1")

    for one in given:
        kind = records.KINDS[one["kind"]]
        # What stands in for each value fits, so that only a wrong or a missing name can be refused.
        sources = [{**source, "ref": PR_URL} for source in one.get("sources", [])]
        checked = records.draft({**filled(one), "sources": sources}, str)
        assert {source["what"] for source in sources} <= set(kind.sources) and bool(sources) is bool(kind.sources)
        assert set(checked.fields.model_fields_set) == set(kind.model.model_fields), one
        assert ("approved_by" in one) is kind.approvable, one


@pytest.mark.parametrize(
    ("text", "line"),
    [
        ("Why.\n\n<!-- note", "<!-- note"),
        ("<pre>\nx\n\n   <SCRIPT src=x>", "<pre>"),
        ("Why.\n  <style>\na {}", "<style>"),
        ("<?php\nx", "<?php"),
        ("<![CDATA[\nx > y", "<![CDATA["),
        ("<!DOCTYPE\nhtml", "<!DOCTYPE"),
        ("<!-- a -->\n\n<!-- b", "<!-- b"),
        ("```\nx\n```\n<!-- after a fence", "<!-- after a fence"),
        ("<!-- a\n\n<pre>\n-->\nWhy.", None),
        ("<!-->\n<!-- a --> b\n<pre>\n\nx</pre>\n<!X>\n<?x?>", None),
        ("```html\n<!-- x\n```\n~~~\n<pre>\n~~~", None),
        ("a `<!-- x` and <!-- y, <div>\n<preview>\n    <!-- code\n<!1", None),
    ],
)
def test_html_that_nothing_ends_is_found_by_its_first_line_and_html_that_ends_or_is_shown_is_not(text, line):
    assert records.left_open(text) == records.left_open(text.replace("\n", "\r\n")) == line


# --- The kinds after a build, a spike, a report and an MVP: writing -------------------------------------------------

PRINTED = {
    "run": f"- PR: `{PR_URL}`\n- reviewed SHA: `{SHA}`\n\n"
    "room findings:\n\n- `PROJ-7/Q3b`: the index has no `site_id`\n\ndecisions:\n\n"
    "- keep `old_name`: two callers (settled by a person)\n- one more test: a gap (settled by the agent)\n"
    "- no cache: speed (who settled it is not recorded)",
    "spike": "- artifact: `scratch/q_1/README.md`\n\nroom findings: none",
    "report": "",
    "mvp-brief": "",
    "mvp-ledger": "- change: hold\n- hold: `test_site`; since: 2026-01-02; side_effect: its users see the new page\n"
    "- harvest: none\n- rules, decisions, deploys, bugs, `read_on_resume`: in the data below",
    "mvp-reference": f"- branch: `PROJ-1/search_page`\n- reference SHA: `{MVP_SHA}`\n- MVP: PROJ-1\n\n"
    "shortcuts:\n\n"
    "- a fake index `->` the live one (`a1b2c3d`, `e4f5a6b`)",
    "mvp-manifest": f"- reference SHA: `{MVP_SHA}`\n- tasks: PROJ-2, PROJ-3\n- groups: the admin pages",
    "pr": f"- REVIEWED_SHA: `{SHA}`\n\nchecks:\n\n- AC1 (passed): `test_rows`\n- AC2 (not run): needs the live site",
}
APPROACH = {"run": "\n\nApproach: doit", "mvp-reference": "\n\nApproach: mvp"}


@pytest.mark.parametrize("kind", AFTER)
def test_each_of_the_later_kinds_prints_what_the_last_release_wrote_by_hand_and_ends_with_its_data(kind):
    heading, fields = AFTER[kind]
    halves = records.compose(_after(kind), "Why.", "More.")
    assert halves.human == f"{heading}{APPROACH.get(kind, '')}\n\nWhy."
    text, data = halves.agent_detail.split("```json\n")
    assert text == "\n\n".join(filter(None, [PRINTED[kind], "More."])) + "\n\n"
    given = json.loads(data.removesuffix("\n```"))
    assert (given["kind"], given["version"], given["name"]) == (kind, None, SHA if kind == "pr" else None)
    assert given["body"] == fields, "the data keeps every value as given"


def test_what_the_later_kinds_hold_nothing_of_is_printed_as_none():
    def text(kind: str, **change: Any) -> str:
        return records.compose(_after(kind, **change), "Why.", "").agent_detail.split("```json")[0].strip()

    assert text("run", pr=None, reviewed_sha=None, room_findings=[], decisions=[]) == (
        "- PR: none\n- reviewed SHA: none\n\nroom findings: none\n\ndecisions: none"
    )
    assert text("spike", artifact=None) == "- artifact: none\n\nroom findings: none"
    assert "\n- hold: none\n- harvest: `" in text("mvp-ledger", change="harvest", hold=None, harvest=SHA)
    assert text("mvp-reference", shortcuts=[]).endswith("\n\nshortcuts: none")
    assert text("mvp-manifest", tasks=[], groups=[]).endswith("\n- tasks: none\n- groups: none")
    assert text("pr", checks=[]).endswith("\n\nchecks: none")


@pytest.mark.parametrize("kind", ["mvp-brief", "mvp-manifest"])
def test_a_brief_and_a_manifest_say_who_approved_them(kind):
    checked = records.draft({"kind": kind, "fields": AFTER[kind][1], "approved_by": "Ana"}, str)
    made = records.new_record(checked, on="PROJ-1", write="w-1", program="1", for_=None, approved_at="2026-01-02")
    assert records.compose(made, "Why.", "").human == (
        f"{AFTER[kind][0]}\n\nApproved by Ana, as the agent reports.\n\nWhy."
    )


BROKEN: dict[str, tuple[dict[str, Any], set[str]]] = {
    "run": (
        {
            "approach": "a b",
            "pr": "7",
            "reviewed_sha": SHA[:7],
            "room_findings": [{"answer": "the third", "what": "a\nb"}],
            "decisions": [{"decision": "x", "by": "Ana"}],
        },
        {
            "approach",
            "pr",
            "reviewed_sha",
            "room_findings.0.answer",
            "room_findings.0.what",
            "decisions.0.why",
            "decisions.0.by",
        },
    ),
    "spike": ({"artifact": "a\nb", "room_findings": None}, {"artifact", "room_findings"}),
    "report": ({"follows": "a\nb", "phase": "PLAN"}, {"follows", "phase"}),
    "mvp-brief": ({"scope": "a page"}, {"scope"}),
    "mvp-ledger": (
        {
            "change": "bail",
            "rules": "one",
            "decisions": [{"decision": "x"}],
            "hold": {"target": "x", "since": None},
            "bugs": [{"ticket": "a b", "symptom": "x"}],
            "harvest": "none",
            "read_on_resume": None,
            "deploys": [{"target": "x", "sha": "HEAD", "version_check": "x"}],
            "scope": [],
        },
        {
            "follows",
            "change",
            "rules",
            "decisions.0.why",
            "hold.since",
            "hold.side_effect",
            "bugs.0.ticket",
            "harvest",
            "read_on_resume",
            "deploys.0.sha",
            "deploys.0.smoke",
            "scope",
        },
    ),
    "mvp-reference": (
        {"branch": "a b", "sha": "HEAD", "shortcuts": [{"commits": [], "what": "x"}, "none"]},
        {"branch", "sha", "shortcuts.0.commits", "shortcuts.1", "mvp"},
    ),
    "mvp-manifest": (
        {"reference_sha": "", "tasks": ["a b"], "rows": []},
        {"reference_sha", "tasks.0", "groups", "rows"},
    ),
    "pr": (
        {"reviewed_sha": "x", "checks": [{"id": "AC 1", "result": "ok"}]},
        {"reviewed_sha", "checks.0.id", "checks.0.result", "checks.0.evidence"},
    ),
}


@pytest.mark.parametrize("kind", AFTER)
def test_a_broken_one_of_the_later_kinds_is_refused_with_every_fault(kind):
    fields, paths = BROKEN[kind]
    with pytest.raises(records.Faults) as raised:
        records.draft({"kind": kind, "fields": fields, "base_version": 1, "sources": [{"what": "x"}]}, str)
    named = {fault.split(": ")[0] for fault in raised.value.each}
    assert named == {f"fields.{path}" for path in paths} | {"base_version", "sources.0.what", "sources.0.ref"}


@pytest.mark.parametrize("word", ["", "tracker comment", "Spec", "a\nb"])
def test_what_a_source_is_comes_from_a_fixed_set_when_written_and_is_any_line_when_read(word):
    given = {"kind": "spike", "fields": AFTER["spike"][1], "sources": [{"what": word, "ref": PR_URL}]}
    with pytest.raises(records.Faults) as raised:
        records.draft(given, str)
    assert raised.value.each[0].startswith("sources.0.what: ")
    for good in ("room answers", "spike verdict", "metrics log", "other"):
        records.draft({**given, "sources": [{"what": good, "ref": PR_URL}]}, str)
    source = {"what": "tracker comment", "ref": PR_URL}
    stored = _data(_after("spike"), lambda data: data.update(sources=[source]))
    assert _read(_under("# Spike verdict", stored)).state == "checked", "a record that stands stays readable"


def test_a_source_word_that_is_not_in_the_set_is_answered_with_the_set():
    with pytest.raises(records.Faults, match=r"^sources\.0\.what: must be one of room answers, roadmap, spec, bail,"):
        records.draft({"kind": "mvp-brief", "sources": [{"what": "plan", "ref": PR_URL}]}, str)


def test_a_finished_run_that_names_no_plan_is_told_so_and_no_other_kind_is():
    def told(kind: str, *words: str) -> list[str]:
        sources = [{"what": word, "ref": PR_URL} for word in words]
        return records.advice(records.draft({"kind": kind, "fields": AFTER[kind][1], "sources": sources}, str))

    assert len(told("run")) == len(told("run", "bail", "usage log")) == 1 and "`spec`" in told("run")[0]
    assert told("run", "bail", "spec") == told("spike") == told("mvp-manifest") == []


@pytest.mark.parametrize("kind", AFTER)
def test_the_form_of_a_later_kind_names_each_field_and_what_a_source_can_be(kind):
    form = records.form_text(kind)
    for name in AFTER[kind][1]:
        assert f"\n- `{name}` (" in form, name
    assert ("\n`fields`: none\n" in form) is (kind == "mvp-brief")
    own = records.KINDS[kind].sources
    assert form.splitlines()[-1].endswith(
        f"; `what` is one of {', '.join(own)}, other" if own else "; `what` is `other`"
    )
    assert set(own) <= set(records.SOURCES) and "other" not in own
    assert ("`approved_by`" in form) is (kind in ("mvp-brief", "mvp-manifest"))


@pytest.mark.parametrize("text", HOSTILE)
@pytest.mark.parametrize("kind", AFTER)
def test_hostile_text_in_any_field_of_a_later_kind_reads_back_as_the_same_record(kind, text):
    def with_text(value: Any, key: str = "") -> Any:
        if isinstance(value, dict):
            return {name: with_text(inner, name) for name, inner in value.items()}
        if isinstance(value, list):
            return [with_text(inner, key) for inner in value]
        free = ("what", "decision", "why", "artifact", "rules", "target", "since", "side_effect", "symptom")
        free += ("read_on_resume", "groups", "evidence", "follows")
        # The writer of an MVP ledger names a comment there, and no other word may stand beside it.
        return text if key in free and (kind, key) != ("mvp-ledger", "follows") else value

    record = _after(kind, **with_text(AFTER[kind][1]))
    found = _read(_body(record, detail=""))
    assert (found.state, found.record) == ("checked", record)


@pytest.mark.parametrize("field", ["follows", "also_seen"])
@pytest.mark.parametrize(
    "text",
    ["12, not 11", "12 replaces 11", "nothing from 11", "10 and 11", "comment 10 11", "#", "##4", "`4`", "4\x00"],
)
def test_an_entry_names_another_by_one_reference_and_nothing_else(field, text):
    given = {
        "kind": "mvp-ledger",
        "fields": {**AFTER["mvp-ledger"][1], field: text if field == "follows" else ["4", text]},
    }
    with pytest.raises(records.Faults) as raised:
        records.draft(given, str)
    (fault,) = raised.value.each
    assert fault.startswith(f"fields.{field}") and "must be one comment, by its id or link and no other word" in fault


# --- Reading one comment --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("fields", [SPEC, BAIL], ids=["spec", "bail"])
def test_a_record_reads_back_whole(fields, newline):
    record = _record(fields)
    found = _read(_body(record).replace("\n", newline))
    assert (found.state, found.record, found.warning, found.write) == ("checked", record, None, "w-1")
    assert (found.version, found.name) == ((5, None) if fields is SPEC else (None, BAIL_ID))


@pytest.mark.parametrize(
    ("body", "kind", "version", "name"),
    [
        (OLD_PLAN.format(3), "spec", 3, None),
        ("\n  # Execution Plan v12  \r\nWhy.\r\n", "spec", 12, None),
        ("# Bail to spec — PROJ-9-v1-START-r0\n\n```yaml\nbail:\n  id: x\n```", "bail", None, "PROJ-9-v1-START-r0"),
        ("# Bail to spec — MY\\_PROJ-9-v1-START-r0", "bail", None, "MY_PROJ-9-v1-START-r0"),
    ],
)
def test_todays_form_is_old_and_says_nothing(body, kind, version, name):
    assert _read(body) == records.Found(kind, version, name, "old")


@pytest.mark.parametrize(
    "body",
    [
        "",
        "Looks good.",
        "# Execution Plan v4 — revised",
        "## Execution Plan v4",
        "\\# Execution Plan v4",
        "# Execution Plan v" + "9" * 5_000,
        "# SEAMS\n\n# Execution Plan v4",
        "# Decomposition",
        "Quoted:\n\n" + _data(_record()),
    ],
)
def test_a_comment_without_a_known_heading_is_no_record(body):
    assert records.parse(body) is None


def test_an_older_record_quoted_above_the_real_one_does_not_count():
    older, record = _record(base=2, write="w-0"), _record()
    quoted = f"The last one said:\n\n{records.block(older)}\n\nShown:\n\n````md\n{records.block(older)}\n````"
    found = _read(_body(record, human=quoted, detail=quoted))
    assert (found.state, found.record) == ("checked", record)


@pytest.mark.parametrize(
    "example", ['{"schema": "shipyard.record.v1", ...}', '{"schema": "shipyard.record.v1", "kind": "bail"}']
)
def test_a_block_with_text_below_it_that_does_not_fit_is_an_example_and_the_last_thing_is_the_records_own(example):
    block = f"```json\n{example}\n```"
    plan = server._two_part("human", OLD_PLAN.format(5), f"A record opens so:\n\n{block}\n\n/sy:ship X")
    found = _read(plan)
    assert (found.state, found.warning) == ("old", None)
    assert _read(plan.replace("\n\n/sy:ship X", "")).state != "old", "the last block is the comment's own"
    assert _read(_body(_record()) + "\nA person's line below it.").state == "checked"


@pytest.mark.parametrize(
    "below", ["\n\nA line of a person.", "\n\n/sy:ship X\n\n</details>\n"], ids=["after", "inside"]
)
@pytest.mark.parametrize("fields", [SPEC, BAIL], ids=["spec", "bail"])
def test_text_below_a_saved_record_never_hides_what_is_wrong_with_it(fields, below):
    """Whichever character of the data is lost, and whatever is changed: only what no save made is an example."""
    record = _record(fields)
    heading = "# Execution Plan v5" if fields is SPEC else f"# Bail to spec — {BAIL_ID}"
    data = records.block(record)
    write = data.index('"write"')
    texts = [
        data[:at] + data[at + 1 :]
        for at in range(len("```json\n"), len(data) - len("```"))
        if not write <= at < write + len('"write"')
    ]
    changes = (
        _set("form", to=2),
        _set("body", to=[]),
        _set("version", to=7),
        _set("name", to="x"),
        _set("kind", to="x"),
    )
    states = set()
    for text in (*texts, *(_data(record, change) for change in changes)):
        alone = _read(f"{heading}\n\nWhy.\n\n{text}")
        assert _read(f"{heading}\n\nWhy.\n\n{text}{below}") == alone, text
        states.add(alone.state)
    assert {"broken", "copied", "newer"} <= states


def test_a_record_shown_inside_a_longer_fence_is_no_data():
    shown = f"````md\n{_body(_record())}````"
    assert _read(_under("# Execution Plan v5", shown)).state == "old"
    below = _read(_under("# Execution Plan v5", f"{records.block(_record())}\n\n{shown}\n\nAnd a note."))
    assert below.state == "checked", "text under the data does not hide it"


@pytest.mark.parametrize("human", ["```\nls", "~~~\nls", "````\nls\n```"])
def test_data_below_a_fence_left_open_never_reads_as_checked(human):
    assert _read(_body(_record(), human=human)).state != "checked"


def _set(*path: str | int, to: Any) -> Callable[[dict[str, Any]], None]:
    def change(data: Any) -> None:
        for step in path[:-1]:
            data = data[step]
        data[path[-1]] = to

    return change


@pytest.mark.parametrize(
    "change",
    [
        lambda data: data.pop("write"),
        lambda data: data.pop("body"),
        lambda data: data.pop("form"),
        _set("form", to=True),
        _set("form", to=0),
        _set("form", to=1.5),
        _set("form", to="2"),
        _set("kind", to=None),
        _set("kind", to={}),
        _set("version", to=True),
        _set("version", to="5"),
        _set("version", to=None),
        _set("name", to="x"),
        _set("body", to=[]),
        _set("body", to=None),
        _set("body", "plan_base_sha", to="x"),
        _set("body", "docs", to="a"),
        _set("body", "checks", 0, "id", to="AC1"),
        _set("body", "checks", 0, "lens", to=None),
        _set("approved", to={"by": "Ana\n#", "at": "x"}),
        _set("replaces", to=[None] * 1_000),
    ],
)
def test_data_that_does_not_fit_is_broken(change):
    found = _read(_under("# Execution Plan v5", _data(_record(), change)))
    assert (found.state, found.record) == ("broken", None)
    assert found.warning and "Read its text" in found.warning and len(found.warning) < 500
    assert not records.usable(found)


def test_a_bail_whose_data_names_another_id_than_its_body_or_claims_an_approval_is_broken():
    for change in (_set("name", to="X-1"), _set("approved", to={"by": "Ana", "at": "x"}), _set("version", to=1)):
        assert _read(_under(f"# Bail to spec — {BAIL_ID}", _data(_record(BAIL), change))).state == "broken"


@pytest.mark.parametrize("kind", AFTER)
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_each_of_the_later_kinds_reads_back_whole_and_its_form_of_the_last_release_says_nothing(kind, newline):
    record, heading = _after(kind), AFTER[kind][0]
    found = _read(_body(record).replace("\n", newline))
    assert (found.kind, found.state, found.record, found.warning) == (kind, "checked", record, None)
    old = _read(server._two_part("human", f"{heading}\n\nApproach: unknown\n\nWhy.", '```json\n{"a": 1}\n```'))
    assert (old.kind, old.state, old.warning) == (kind, "old", None)


@pytest.mark.parametrize("kind", AFTER)
def test_a_later_kind_with_a_fault_in_its_data_is_broken_and_never_raises(kind):
    heading = AFTER[kind][0]
    for change in (_set("body", to=None), _set("name", to="x"), _set("version", to=1), _set("write", to=None)):
        assert _read(_under(heading, _data(_after(kind), change))).state == "broken"
    assert _read(_under(heading, _data(_after("spike" if kind != "spike" else "run")))).state == "copied"


@pytest.mark.parametrize("change", [_set("body", "rules", to="x"), dict.clear, _set("form", to=2)])
def test_a_ledger_whose_data_does_not_count_says_that_its_rules_stand_only_there(change):
    """Its text has no rules, so a reader who is sent to the text alone would go on without any."""
    ledger = _data(_after("mvp-ledger"), change).replace("{}", '{"schema": "shipyard.record.v1", }')
    found = _read(_under("# MVP ledger", ledger))
    assert found.state in ("broken", "newer") and "ead its text" not in str(found.warning)
    says = "ts rules, decisions, deploys, bugs and `read_on_resume` stand only in its data: read them there and confirm"
    assert says in str(found.warning)
    (moved,) = records.current([_comment("1", _body(_after("mvp-ledger")))], "PROJ-9")
    assert moved.state == "copied" and says in str(moved.warning)
    edited = _comment("1", _body(_after("mvp-ledger")), edited=True)
    (read,) = records.current([edited], "PROJ-1")
    assert not records.usable(read) and says in str(read.warning)


@pytest.mark.parametrize("edited", [False, True])
def test_a_ledger_whose_data_is_gone_is_broken_and_not_the_form_before_records(edited):
    text = _body(_after("mvp-ledger")).split("```json")[0]
    gone = _comment("1", text, edited=edited)
    (read,) = records.current([gone], "PROJ-1")
    assert (read.state, records.usable(read)) == ("broken", False)
    assert read.warning == "its data is gone: read the entry before it, and confirm that with the person"
    for by_hand in ("- rules, by hand: none", "The rules stand in the data below, which the last release wrote."):
        (old,) = records.current([_comment("1", f"# MVP ledger\n\n{by_hand}")], "PROJ-1")
        assert (old.state, old.warning) == ("old", None)


def test_a_ledger_that_was_saved_before_it_had_deploys_and_also_seen_reads_as_it_did():
    earlier = _body(_after("mvp-ledger", follows=None, deploys=[], also_seen=[]))
    for name in ('    "also_seen": [],\n', '    "deploys": [],\n'):
        assert earlier.count(name) == 1
        earlier = earlier.replace(name, "")
    (read,) = records.current([_comment("1", earlier.replace("decisions, deploys, bugs", "decisions, bugs"))], "PROJ-1")
    assert (read.state, read.warning) == ("checked", None)
    with pytest.raises(records.Faults, match=r"fields\.deploys: is missing"):
        fields = {name: value for name, value in AFTER["mvp-ledger"][1].items() if name != "deploys"}
        records.draft({"kind": "mvp-ledger", "fields": fields}, str)


def _schema_only(rest: str) -> str:
    return f'```json\n{{"schema": "shipyard.record.v1", {rest}}}\n```'


@pytest.mark.parametrize(
    "block",
    [
        _data(_record()).replace('"version": 5', '"version": 4, "version": 5'),
        _data(_record()).replace('"id": "AC1"', '"id": "AC9", "id": "AC1"'),
        _data(_record()).replace('"version": 5', '"version": NaN'),
        _data(_record()).replace('"write": "w-1"', '"write": "w-1", "x": -Infinity'),
        _data(_record()).replace('"version": 5', '"version": ' + "9" * 5_000),
        _data(_record())[:-200],
        _data(_record())[:-4],
        _data(_record()).replace("}", "", 1),
        _schema_only('"x": ' + "[" * 200_000 + "]" * 200_000),
        _schema_only('"x": ' + '{"a":' * 200_000),
        _schema_only(""),
    ],
    ids=["key", "deep key", "nan", "infinity", "digits", "cut", "open", "brace", "lists", "objects", "comma"],
)
def test_json_that_is_damaged_or_hostile_is_broken_and_never_raises(block):
    found = _read(_under("# Execution Plan v5", block))
    assert (found.state, found.record, found.write) == ("broken", None, None)


def test_a_huge_or_deep_field_that_no_form_knows_is_ignored():
    deep: Any = []
    for _ in range(200):
        deep = [deep]
    more = _data(_record(), lambda data: data.update(later={"a": deep, "b": "x" * 500_000}))
    found = _read(_under("# Execution Plan v5", more))
    assert (found.state, found.record) == ("checked", _record())


def test_an_unknown_field_at_any_depth_is_allowed_when_reading():
    def add(data: Any) -> None:
        for part in (data, data["body"], data["body"]["checks"][0], data["approved"], data["replaces"][0]):
            part["later"] = {"x": 1}

    found = _read(_under("# Execution Plan v5", _data(_record(), add)))
    assert (found.state, found.record) == ("checked", _record())


def test_a_newer_form_is_named_and_its_body_is_not_judged():
    def newer(data: Any) -> None:
        data.update(form=2, body="all new", version="later")

    found = _read(_under("# Execution Plan v5", _data(_record(), newer)))
    assert (found.state, found.record, found.write) == ("newer", None, "w-1")
    assert found.warning and "form 2" in found.warning
    huge = _read(_under("# Execution Plan v5", _data(_record(), _set("form", to=10**4_000))))
    assert huge.state == "newer"


@pytest.mark.parametrize(
    ("heading", "says"),
    [("# Execution Plan v6", "v5"), (f"# Bail to spec — {BAIL_ID}", "a spec's")],
)
def test_data_under_another_records_heading_is_copied(heading, says):
    found = _read(_under(heading, _data(_record())))
    assert found.state == "copied"
    assert found.warning and says in found.warning


def test_a_bails_data_under_another_bails_heading_is_copied():
    assert _read(_under("# Bail to spec — X-1-v1-GATE-r1", _data(_record(BAIL)))).state == "copied"


def test_what_a_warning_quotes_from_the_data_is_short_and_plain():
    found = _read(_under("# Execution Plan v5", _data(_record(), _set("kind", to="a\n\x1b[31m\ud800" * 500))))
    assert found.state == "copied"
    assert found.warning and found.warning.isprintable() and len(found.warning) < 1_000


# --- Reading a thread -----------------------------------------------------------------------------------------------


def test_a_thread_is_read_in_any_order_oldest_first_and_each_id_once():
    v5 = _comment("9", _body(_record()), 1)
    v6 = _comment("10", _body(_record(base=5, write="w-2")), 1)
    bail = _comment("8", _body(_record(BAIL, write="w-3")), 0)
    found = records.index([v6, _comment("11", "Looks good.", 3), v5, bail, v5, v6], "MY_PROJ-12")
    assert [(f.kind, f.version, f.name, f.comment, f.state) for f in found] == [
        ("bail", None, BAIL_ID, "8", "checked"),
        ("spec", 5, None, "9", "checked"),
        ("spec", 6, None, "10", "checked"),
    ]
    assert all(records.usable(f) and f.warning is None and f.author == "Ana" for f in found)


def test_the_oldest_is_the_first_moment_not_the_first_text():
    early = _comment("2", _body(_record()), created="2026-04-05T02:30:00.000+1100")
    late = _comment("1", _body(_record()), created="2026-04-05T02:10:00.000+1000")
    assert [f.comment for f in records.index([late, early], "MY_PROJ-12")] == ["2"]


@pytest.mark.parametrize(("edited", "counts"), [(True, False), (False, True), (None, True), ("yes", True)])
def test_an_edited_record_keeps_its_state_and_its_data_does_not_count(edited, counts):
    (found,) = records.index([_comment("1", _body(_record()), edited=edited)], "MY_PROJ-12")
    assert (found.state, records.usable(found)) == ("checked", counts)
    assert bool(found.warning) is not counts
    comment = _comment("1", _body(_record()))
    del comment["edited"]
    assert records.index([comment], "MY_PROJ-12")[0].edited is None


def test_an_edited_plan_in_todays_form_says_nothing():
    (found,) = records.index([_comment("1", OLD_PLAN.format(2), edited=True)], "MY_PROJ-12")
    assert (found.state, found.warning) == ("old", None)


def test_a_record_of_another_ticket_is_copied():
    (found,) = records.index([_comment("1", _body(_record()))], "OTHER-3")
    assert found.state == "copied"
    assert found.warning == "written for MY_PROJ-12, this ticket is OTHER-3: moved or copied"


def test_a_copied_record_names_two_long_references_whole():
    """Two issues of one repository differ only in the number, which stands last."""
    on = f"https://tracker.example/{'o' * 39}/{'r' * 100}/issues/"
    (found,) = records.index([_comment("1", _body(_record(on=f"{on}1")))], f"{on}2")
    assert found.warning == f"written for {on}1, this ticket is {on}2: moved or copied"


def test_one_save_posted_twice_is_one_record_and_its_oldest_comment_stands_for_it():
    body = _body(_record())
    comments = [_comment("21", body.replace("\n", "\r\n"), 2), _comment("20", body, 2), _comment("30", body, 1)]
    (found,) = records.index(comments, "MY_PROJ-12")
    assert (found.comment, found.state) == ("30", "checked")


@pytest.mark.parametrize(
    ("second", "joined"),
    [
        (_body(_record()).replace("\n", "\r\n"), True),
        (_body(_record(write="w-2")), False),
        (_body(_record()).replace("Why this way.", "Another way."), False),
        ("# Execution Plan v5\n\nWhy this way.", False),
    ],
    ids=["the same save", "another save", "the same data under other text", "no data"],
)
def test_two_comments_are_one_save_only_with_one_write_and_one_text(second, joined):
    oldest = _comment("9", _body(_record()))
    assert records.one_save([_comment("10", second, 1), oldest]) is (oldest if joined else None)
    old = _comment("1", "# Execution Plan v5\n\nx")
    assert records.one_save([old, old]) is None, "in the old form nothing says that two comments are one save"


def test_a_record_is_listed_on_one_line_with_what_is_wrong_with_it():
    body = _body(_record(BAIL))
    lines = [records.line(read) for read in records.index([_comment("1", body)], "OTHER-3")]
    assert lines == [
        f"bail {BAIL_ID}: copied, comment 1 by Ana. written for MY_PROJ-12, this ticket is OTHER-3: moved or copied"
    ]


def test_a_newer_plan_that_carries_the_last_ones_data_along_is_copied():
    """A session on the last release copies a comment whole and changes the text and the number."""
    v5 = _body(_record())
    comments = [_comment("1", v5), _comment("2", v5.replace("Plan v5", "Plan v6"), 1)]
    first, second = records.index(comments, "MY_PROJ-12")
    assert (first.state, second.state) == ("checked", "copied")
    assert not records.usable(second)


def test_one_save_under_other_text_at_its_own_version_is_a_clash_and_says_whose_data_it_is():
    v5 = _body(_record())
    comments = [_comment("1", v5), _comment("2", v5.replace("Why this way.", "Another way."), 1)]
    first, second = records.index(comments, "MY_PROJ-12")
    assert (first.state, second.state) == ("clash", "clash")
    assert COPIED_FROM in str(second.warning) and COPIED_FROM not in str(first.warning)


def test_a_bails_data_under_other_text_is_copied():
    body = _body(_record(BAIL))
    comments = [_comment("1", body), _comment("2", body.replace("Why this way.", "Another."), 1)]
    assert [f.state for f in records.index(comments, "MY_PROJ-12")] == ["checked", "copied"]


def test_two_saves_of_one_version_clash_until_a_later_record_names_both():
    mine = _comment("1", _body(_record(write="w-1")))
    theirs = _comment("2", _body(_record(write="w-2")), 1, author="Ben")
    thread = [mine, theirs]
    found = records.index(thread, "MY_PROJ-12")
    assert [(f.state, records.usable(f)) for f in found] == [("clash", False)] * 2
    assert all("comment 1 by Ana, comment 2 by Ben" in str(f.warning) for f in found)

    both = [{"version": 5, "comment": "1"}, {"version": 5, "comment": "2"}]
    one = _comment("3", _body(_record(base=5, write="w-3", replaces=both[:1])), 2)
    assert [f.state for f in records.index([*thread, one], "MY_PROJ-12")] == ["clash", "clash", "checked"]
    settled = _comment("3", _body(_record(base=5, write="w-3", replaces=both)), 2)
    assert [f.state for f in records.index([*thread, settled], "MY_PROJ-12")] == ["checked"] * 3
    edited = settled | {"edited": True}
    assert [f.state for f in records.index([*thread, edited], "MY_PROJ-12")] == ["clash", "clash", "checked"]


def test_a_clash_below_the_highest_version_sends_the_reader_there_and_asks_for_no_save():
    both = [{"version": 5, "comment": "1"}, {"version": 5, "comment": "2"}]
    thread = [_comment("1", _body(_record(write="w-1"))), _comment("2", _body(_record(write="w-2")), 1)]
    v6 = _comment("3", _body(_record(base=5, write="w-3", replaces=both)), 2, edited=True)
    for newest in (v6, _comment("3", OLD_PLAN.format(6), 2)):
        first = records.index([*thread, newest], "MY_PROJ-12")[0]
        assert first.state == "clash" and str(first.warning).endswith(
            "None of them is chosen: v6 stands above them, so read that and save nothing for this"
        ), first
    assert str(records.index(thread, "MY_PROJ-12")[0].warning).endswith("then save the next version on it")


def test_two_plans_of_one_version_from_before_records_say_nothing_once_a_later_one_stands():
    thread = [_comment(str(n), OLD_PLAN.format(version), n) for n, version in enumerate((5, 5, 6), 1)]
    assert [(f.state, f.warning) for f in records.index(thread, "X")] == [("old", None)] * 3
    assert [f.state for f in records.index(thread[:2], "X")] == ["clash", "clash"]


def test_a_record_that_claims_to_replace_its_own_version_clears_no_clash():
    claims = [{"version": 5, "comment": "1"}, {"version": 5, "comment": "2"}]
    thread = [
        _comment("1", _body(_record(write="w-1"))),
        _comment("2", _body(_record(write="w-2", replaces=claims)), 1),
    ]
    assert [f.state for f in records.index(thread, "MY_PROJ-12")] == ["clash", "clash"]


@pytest.mark.parametrize("other", [OLD_PLAN.format(5), _under("# Execution Plan v5", _data(_record(), dict.clear))])
def test_a_record_clashes_with_a_plan_of_any_form_at_its_version(other):
    found = records.index([_comment("1", other), _comment("2", _body(_record()), 1)], "MY_PROJ-12")
    assert [f.state for f in found] == ["clash", "clash"]


def test_two_bails_of_one_id_do_not_clash():
    comments = [_comment("1", _body(_record(BAIL))), _comment("2", _body(_record(BAIL, write="w-2")), 1)]
    assert [f.state for f in records.index(comments, "MY_PROJ-12")] == ["checked", "checked"]


@pytest.mark.parametrize("kind", SINGLE)
def test_of_a_kind_without_version_and_name_the_newest_comment_is_current_whatever_its_form(kind):
    heading = AFTER[kind][0]
    checked = [_comment(str(n), _body(_after(kind, write=f"w-{n}")), n) for n in (1, 2)]
    if kind in ("report", "mvp-ledger"):
        checked[1]["body"] = _body(_after(kind, write="w-2", follows="1"))
    assert [read.comment for read in records.current(checked, "PROJ-1")] == ["2"]
    assert [read.comment for read in records.index(checked, "PROJ-1")] == ["1", "2"], "each of them still stands"

    for old in (f"{heading}\n\nReleased.", f"{heading}: hold released\n\nBy hand."):
        thread = [*checked, _comment("3", old, 3)]
        current = records.newest(thread, kind)
        assert current and current["id"] == "3"
        assert [read for read in records.current(thread, "PROJ-1") if read.state != "old"] == []

    for other in (f"#{heading} looks good", f"{heading}ish", "A note.", f"Quoted:\n\n{heading}"):
        current = records.newest([*checked, _comment("3", other, 3)], kind)
        assert current and current["id"] == "2", other
    assert records.newest([], kind) is None


def test_of_two_comments_in_one_second_the_later_link_is_the_newest_whatever_their_ids():
    first = _comment("IC_zz", "# MVP ledger: a hold\n\nX.") | {"url": "https://x.example/1#issuecomment-9"}
    second = _comment("IC_aa", "# MVP ledger: hold released\n\nX.") | {"url": "https://x.example/1#issuecomment-10"}
    for thread in ([first, second], [second, first]):
        assert records.newest(thread, "mvp-ledger") is second
    odd = _comment("3", "#  MVP ledger\n\nX.", 1)
    assert records.newest([odd], "mvp-ledger") is None, "a reader by the start of the text does not see it either"


@pytest.mark.parametrize("kind", ["run", "mvp-reference"])
def test_a_value_that_opens_like_a_block_stays_text_in_its_list(kind):
    change: dict[str, Any] = (
        {"decisions": [{"decision": "# x", "why": "w", "by": None}]}
        if kind == "run"
        else {"shortcuts": [{"commits": ["a1b2c3d"], "what": "# x"}]}
    )
    text = records.compose(_after(kind, **change), "Why.", "").agent_detail
    assert "\n- `#` x" in text and "\n- # x" not in text


def test_a_later_kind_without_a_name_is_listed_with_no_empty_place():
    (read,) = records.current([_comment("1", _body(_after("spike")))], "PROJ-1")
    assert records.line(read) == "spike: checked, comment 1 by Ana"


def test_kinds_with_a_version_or_a_name_are_all_listed():
    comments = [_comment("1", _body(_record())), _comment("2", _body(_record(base=5, write="w-2")), 1)]
    comments += [_comment(str(n), _body(_record({**BAIL}, write=f"w-{n}")), n) for n in (3, 4)]
    assert [read.comment for read in records.current(comments, "MY_PROJ-12")] == ["1", "2", "3", "4"]


@pytest.mark.parametrize("kind", ["report", "mvp-ledger"])
def test_a_ledger_that_was_not_built_on_the_entry_before_it_says_so_until_a_later_one_names_that(kind):
    def entry(id: str, follows: str | None, minute: int, author: str = "Ana", seen: str = "") -> dict[str, Any]:
        body = _body(_after(kind, write=f"w-{id}", follows=follows, also_seen=seen.split()))
        return _comment(id, body, minute, author=author)

    def warning(*thread: dict[str, Any]) -> str | None:
        (read,) = records.current(thread, "PROJ-1")
        assert read.state == "checked" and records.usable(read), "the data itself is right"
        return read.warning

    first, theirs = entry("1", None, 1), entry("2", "1", 2, "Ben")
    says = "comment 2 by Ben stands before it, and nothing shows that it had that: read both"
    assert warning(first) is warning(first, theirs) is None
    assert warning(first, theirs, entry("3", "1", 3)) == says
    assert warning(first, theirs, entry("3", None, 3)) == says
    left = [first, theirs, entry("3", "1", 3)]
    assert warning(*left, entry("4", "3", 4)) == says, "one that only stands above it does not have it"
    assert warning(*left, entry("4", "3", 4), entry("5", "4", 5)) == says
    assert warning(*left, entry("4", "3", 4, seen="2")) is None
    assert warning(*left, entry("4", "3", 4, seen="2"), entry("5", "4", 5)) is None
    assert warning(*left, entry("4", "2", 4, seen="3"), entry("5", "4", 5)) is None
    plain = _comment("4", f"{AFTER[kind][0]}: by hand\n\nWhy.", 4)
    assert warning(*left, plain, entry("5", "4", 5)) == says, "an entry without data ends it neither"
    on_one_that_went = [first, theirs, entry("3", "9", 3), entry("4", "3", 4)]
    assert warning(*on_one_that_went) == says, "what stood last below an entry whose own base is gone"
    assert warning(*on_one_that_went, entry("5", "4", 5, seen="2")) is None
    gone = "`9`, which it was built on, does not stand before it on the ticket"
    assert gone in str(warning(first, theirs, entry("3", "9", 3)))
    twice = {**theirs, "id": "2b"}
    assert warning(first, theirs, twice, entry("3", "2b", 3)) is None, "both ids of one save name one entry"
    by_the_release = _comment("2", f"{AFTER[kind][0]}: by hand\n\nWhy.", 2, author="Ben")
    assert warning(first, by_the_release, entry("3", "1", 3)) == says
    assert warning(first, by_the_release, entry("3", "2", 3)) is None
    assert "`1`, which it was built on, does not stand before it" in str(warning(entry("3", "1", 3)))
    (read,) = records.current([entry("3", "1", 3)], "PROJ-1", cut=True)
    assert read.warning is None, "on a page that was cut, what it follows cannot be seen"


def test_an_entry_whose_data_was_cut_out_does_not_count_as_built_on_the_one_before_it():
    first = _comment("1", _body(_after("mvp-ledger", write="w-1", follows=None, also_seen=[])), 1)
    second = _comment("2", _body(_after("mvp-ledger", write="w-2", follows=None, also_seen=[])), 2, author="Ben")
    second |= {"body": second["body"].split("```json")[0], "edited": True}
    third = _comment("3", _body(_after("mvp-ledger", write="w-3", follows="2", also_seen=[])), 3)
    (read,) = records.current([first, second, third], "PROJ-1")
    assert read.warning == "comment 1 by Ana stands before it, and nothing shows that it had that: read both"


def test_an_entry_of_a_ledger_that_was_posted_twice_is_no_entry_that_was_left_out():
    body = _body(_after("mvp-ledger", follows=None))
    (read,) = records.current([_comment("1", body), _comment("2", body, 1)], "PROJ-1")
    assert (read.comment, read.warning) == ("1", None)


def test_a_thread_of_junk_never_raises():
    junk: list[Any] = [
        None,
        "x",
        {},
        {"body": 7, "created": 5, "id": 3},
        {"id": None, "body": _body(_record()), "created": "0001-01-01T00:00:00+14:00", "author": None},
        {"id": None, "body": _body(_record(write="w-2")), "created": "soon", "edited": "x"},
        {"id": "4", "body": "# Execution Plan v" + "9" * 5_000, "created": "2026-01-01"},
    ]
    found = records.index(junk, "MY_PROJ-12")
    assert [f.state for f in found] == ["clash", "clash"]
    assert records.current(junk, "MY_PROJ-12") == found and records.newest(junk, "run") is None
    assert "comment (no id) by an unknown author" in str(found[0].warning)


def test_the_highest_version_counts_every_heading_that_opens_like_the_kinds():
    comments = [
        _comment("4", "### Execution Plan v5 (continued)\n\nmore", 4),
        _comment("1", OLD_PLAN.format(3), 1),
        _comment("3", "# Execution Plan v5 — revised", 3),
        _comment("5", "Quotes:\n# Execution Plan v9", 5),
        _comment("6", _body(_record(BAIL)), 6),
        _comment("7", "####### Execution Plan v8", 7),
    ]
    standing = records.highest(comments, "spec")
    assert standing and (standing.version, [c["id"] for c in standing.comments]) == (5, ["3", "4"])
    assert records.highest(comments[-2:], "spec") is None
    assert records.highest(comments, "bail") is None, "a bail has no version"


# --- Spec reviews and their answers ----------------------------------------------------------------------------------

REVIEW: dict[str, Any] = {
    "id": "MY_PROJ-12-v5-r1",
    "of": {"kind": "spec", "version": 5, "comment": "40"},
    "agrees": None,
    "findings": [
        {"id": "F1", "kind": "gap", "what": "no limit on a_retry", "evidence": "app/db.py:12"},
        {"id": "F2", "kind": "choice", "what": "one queue or two", "evidence": None},
    ],
}


def _review(*, write: str = "r-1", on: str = "MY_PROJ-12", **change: Any) -> Any:
    given = {"kind": "review", "fields": {**REVIEW, **change}}
    return records.new_record(
        records.draft(given, lambda text: text), on=on, write=write, program="1.65.0", for_="Ben", approved_at=""
    )


def _answer(finding: str | None, result: str = "changed", by: str = "person", review: str = "1") -> dict[str, Any]:
    return {"review": review, "finding": finding, "result": result, "how": "see step_2", "by": by}


def _plan_with(*answers: dict[str, Any], base: int = 5) -> str:
    return _body(_record({**SPEC, "answers": list(answers)}, base=base, write=f"p-{base}"))


def _build_with(*answers: dict[str, Any]) -> str:
    return _body(_after("run", write="b-1", on="MY_PROJ-12", answers=list(answers)))


def _open_of(*comments: dict[str, Any]) -> dict[str, list[str]]:
    return records.open_findings(records.index(comments, "MY_PROJ-12"))


def test_a_review_says_what_it_is_of_and_prints_each_finding():
    halves = records.compose(_review(), "Ben would build it once F1 is settled.", "")
    assert halves.human == (
        "# Spec review — MY_PROJ-12-v5-r1\n\nReview of Execution Plan v5, comment 40\n\n"
        "It is a report for the author: it changes and approves nothing.\n\nBen would build it once F1 is settled."
    )
    text, data = halves.agent_detail.split("\n\n```json\n")
    assert text == ("- F1 (gap): no limit on `a_retry` Evidence: app/db.py:12\n- F2 (choice): one queue or two")
    assert json.loads(data.removesuffix("\n```"))["body"] == REVIEW
    nothing = records.compose(_review(findings=[], agrees="yes, build it"), "Fine.", "").agent_detail
    assert nothing.startswith("No findings.\n\n```json\n")
    form = records.form_text("review")
    assert form.startswith("Heading, which code writes: # Spec review — <id>\n") and "`approved_by`" not in form
    assert '- `of` ({`kind`: "spec", `version`: number, `comment`: id})' in form, form


@pytest.mark.parametrize(
    ("change", "fault"),
    [
        ({"findings": [REVIEW["findings"][0]] * 2}, "fields.findings.1.id: `F1` stands on an earlier finding"),
        ({"findings": [{**REVIEW["findings"][0], "evidence": None}]}, "fields.findings.0.evidence: a gap names what"),
        ({"id": "MY_PROJ-12-v4-r1"}, "fields.id: must end in `-v5-r<n>`"),
        ({"id": "MY_PROJ-12-v5"}, "fields.id: must end in `-v5-r<n>`"),
        ({"of": {**REVIEW["of"], "kind": "plan"}}, "fields.of.kind: Input should be 'spec'"),
    ],
)
def test_a_review_that_does_not_fit_is_refused(change, fault):
    with pytest.raises(ValueError) as raised:
        _review(**change)
    assert fault in str(raised.value)
    with pytest.raises(ValueError, match="approved_by: a review is not approved by anybody"):
        records.draft({"kind": "review", "fields": REVIEW, "approved_by": "Ben"}, str)


def test_answers_are_printed_last_and_leave_no_trace_where_there_are_none():
    given = [_answer("F1", by="agent"), _answer(None, "kept", review="comment 7")]
    printed = (
        "review answers:\n\n- comment 1, F1 (changed, by the agent): see `step_2`\n"
        "- comment 7, the whole review (kept, by a person): see `step_2`\n\n"
    )
    plan = records.compose(_record({**SPEC, "answers": given}), "Why.", "## Changes").agent_detail
    assert f"the `bench` task\n\n{printed}## Changes" in plan, plan
    build = records.compose(_after("run", answers=given), "Why.", "").agent_detail
    assert f"(who settled it is not recorded)\n\n{printed}```json" in build, build
    for record in (_record(), _after("run"), _record({**SPEC, "answers": []})):
        half = records.compose(record, "Why.", "").agent_detail
        assert "answers" not in half, "neither in the text nor in the data"
        read = _read(_body(record)).record
        assert read and isinstance(read.body, records.SpecBody | records.RunBody) and read.body.answers == []


@pytest.mark.parametrize("fields", [{**SPEC}, {**AFTER["run"][1]}])
def test_one_finding_answered_twice_is_refused(fields):
    given = {"kind": "spec" if "checks" in fields else "run", "fields": {**fields}}
    given["fields"]["answers"] = [_answer("F1"), _answer("F2"), _answer(" F1 ", "kept")]
    with pytest.raises(ValueError, match=r"fields.answers.2.finding: an earlier answer has `F1` of `1`"):
        records.draft(given, lambda text: text)


@pytest.mark.parametrize(
    ("answers", "left"),
    [
        ([], ["F1", "F2"]),
        ([_answer("F1", by="agent"), _answer("F2")], None),
        ([_answer("F1", "kept"), _answer("F2", "kept")], None),
        ([_answer("F1", "kept", by="agent"), _answer("F2", by="agent")], ["F1", "F2"]),
        ([_answer("F1", review="9"), _answer("F2")], ["F1"]),
        ([_answer(None)], ["F1", "F2"]),  # its data counts, so each finding needs its own
    ],
)
def test_a_finding_is_open_until_a_later_plan_answers_it_as_only_a_person_can_where_one_has_to(answers, left):
    review = _comment("1", _body(_review()))
    plan = _comment("2", _plan_with(*answers), 1)
    assert _open_of(review, plan) == ({"1": left} if left else {})
    assert _open_of({**review, "created": plan["created"][:-4] + "59Z"}, plan)["1"] == ["F1", "F2"], "an earlier plan"


def test_in_a_retrospective_every_answer_needs_a_person_and_an_older_one_still_counts():
    review = _comment("1", _body(_review()))
    agent = _comment("2", _build_with(_answer("F1", by="agent"), _answer("F2", "kept", by="agent")), 1)
    assert _open_of(review, agent) == {"1": ["F1", "F2"]}
    person = _comment("2", _build_with(_answer("F1", "kept"), _answer("F2", "kept")), 1)
    assert _open_of(review, person) == {}
    later = _comment("3", _body(_after("run", write="b-2", on="MY_PROJ-12")), 2)
    found = {read.kind: read.warning for read in records.current([review, person, later], "MY_PROJ-12")}
    assert found == {"review": None, "run": None}, "the newest retrospective alone is current, and both are read"


def test_answers_in_a_record_that_does_not_count_close_nothing():
    review, good = _comment("1", _body(_review())), _plan_with(_answer("F1"), _answer("F2"))
    assert _open_of(review, _comment("2", good, 1, edited=True)) == {"1": ["F1", "F2"]}
    assert _open_of(review, _comment("2", good.replace("MY_PROJ-12", "MY_PROJ-13"), 1)) == {"1": ["F1", "F2"]}


@pytest.mark.parametrize(
    "broken",
    [
        {"body": "# Spec review — MY_PROJ-12-v5-r1\n\nOne gap."},
        {"body": _body(_review()).replace('"findings"', '"found"')},
        {"body": _body(_review()).replace('"schema"', '"schema')},
        {"body": _body(_review(on="OTHER-1"))},
        {"edited": True},
    ],
    ids=["gone", "broken", "damaged", "of another ticket", "edited"],
)
def test_a_review_whose_data_does_not_count_is_open_until_a_person_answers_the_whole_of_it(broken):
    review = {**_comment("1", _body(_review())), **broken}
    each = _comment("2", _plan_with(_answer("F1"), _answer("F2")), 1)
    assert _open_of(review) == _open_of(review, each) == {"1": []}, "an edit after the answers opens it again"
    (line,) = [read for read in records.current([review, each], "MY_PROJ-12") if read.kind == "review"]
    asks = "its data does not count: show the person its text, and answer it with finding null"
    assert line.warning and line.warning.endswith(asks)
    for by, left in (("agent", {"1": []}), ("person", {})):
        whole = _comment("3", _plan_with(_answer(None, "kept", by=by), base=6), 2)
        assert _open_of(review, each, whole) == left


def test_the_data_of_a_review_under_other_words_is_a_review_and_an_example_of_it_is_not():
    data = _body(_review()).split("```json\n")[1].split("\n```")[0]
    moved = records.parse(f"My notes.\n\n```json\n{data}\n```")
    assert moved and (moved.kind, moved.state, moved.warning) == ("review", "broken", "its heading was changed")
    example = data.replace('"write": "r-1",\n', "").replace('"write": "r-1"', '"note": ""')
    assert '"write"' not in example
    assert records.parse(f"The form of a review:\n\n```json\n{example}\n```\n\nFill it in.") is None


def test_a_read_of_the_ticket_names_each_open_finding_and_the_index_does_not():
    review = _comment("1", _body(_review()))
    plan = _comment("2", _plan_with(_answer("F2")), 1)
    (read, _) = records.current([review, plan], "MY_PROJ-12")
    assert read.warning == "no later plan or build answers F1"
    assert all(read.warning is None for read in records.index([review, plan], "MY_PROJ-12"))
    agreed = _comment("1", _body(_review(findings=[], agrees="yes, build it")))
    assert records.current([agreed], "MY_PROJ-12")[0].warning is None and _open_of(agreed) == {}


# --- The half without its data --------------------------------------------------------------------------------------


@pytest.mark.parametrize("fields", [SPEC, BAIL], ids=["spec", "bail"])
def test_the_data_block_leaves_the_half_and_nothing_else_does(fields):
    record = _record(fields)
    half = server._agent_half(_body(record))
    text = records.without_block(half)
    assert half == f"{text}\n\n{records.block(record)}"
    assert records.without_block(f"{half}\n\nA note.\n") == f"{text}\n\nA note.\n"


@pytest.mark.parametrize(
    "half",
    [
        "",
        "## Changes\r\n\r\n1. x\r\n",
        '1. x\n\n```json\n{"a": 1}\n```',
        "```json\n" + _data(_record(), _set("body", to={})).split("\n")[1] + "\n```",
        _data(_record(), _set("form", to="1")),
        _data(_record(), _set("kind", to=[])),
        f"````md\n{_data(_record())}\n````",
        f"{_data(_record())}\n\n```\nls\n```",
        _data(_record())[:-3],
    ],
)
def test_a_half_whose_last_block_is_no_record_stays_as_it_is(half):
    assert records.without_block(half) == half


def test_a_half_ends_in_its_record_only_when_the_record_is_whole_and_last():
    whole = records.compose(_record(), "Why.", "1. Edit").agent_detail
    assert records.ends_in_record(whole) and records.ends_in_record(whole + "\n \n")
    for half in (whole + "\nmore", whole.removesuffix("```"), whole.replace('"write"', '"wrote"'), "", "```\nx\n```"):
        assert not records.ends_in_record(half), half[-40:]
