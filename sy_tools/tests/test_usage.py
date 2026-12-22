"""`usage`'s parser, against a synthetic transcript tree built here.

Deterministic by construction: every transcript and ledger entry these tests read is
written by the test, so nothing depends on whichever session happens to be running them.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from sy_tools import usage


@pytest.fixture
def session_tree(tmp_path, monkeypatch) -> Path:
    """A synthetic session `s1`: one main transcript, one nested subagent, one legacy sibling dir.

    Returns the main transcript's path.
    """
    # Redirected too, so attribution runs against a written mapping, not the developer's real ledger.
    monkeypatch.setattr(usage, "LEDGER_ROOT", tmp_path / "ledger")
    main = tmp_path / "s1.jsonl"
    subdir = tmp_path / "s1" / "subagents"
    subdir.mkdir(parents=True)
    sub = subdir / "agent-a.jsonl"
    main_records = [
        {
            "type": "assistant",
            "timestamp": "2026-07-09T10:00:00Z",
            "message": {
                "id": "m1",
                "model": "main-model",
                "content": [{"type": "text", "text": "hello world"}],
                "usage": {"input_tokens": 10, "output_tokens": 2},
                "stop_reason": "end_turn",
            },
        },
        {
            "type": "queue-operation",
            "operation": "enqueue",
            "timestamp": "2026-07-09T10:00:01Z",
            "sessionId": "s1",
            "content": "please also check the logs",
        },
        {
            "type": "user",
            "timestamp": "2026-07-09T10:00:02Z",
            "message": {"content": [{"type": "text", "text": "please also check the logs"}]},
        },
        {
            "type": "queue-operation",
            "operation": "remove",
            "timestamp": "2026-07-09T10:00:03Z",
            "sessionId": "s1",
            "content": "cancelled interjection",
        },
        {
            "type": "queue-operation",
            "operation": "enqueue",
            "timestamp": "2026-07-09T10:00:04Z",
            "sessionId": "s1",
            "content": "please continue",
        },
        {
            "type": "queue-operation",
            "operation": "remove",
            "timestamp": "2026-07-09T10:00:05Z",
            "sessionId": "s1",
            "content": "please continue",
        },
        {
            "type": "user",
            "timestamp": "2026-07-09T10:00:06Z",
            "message": {"content": [{"type": "text", "text": "please continue"}]},
        },
    ]
    main.write_text("".join(json.dumps(r) + "\n" for r in main_records), encoding="utf-8")
    # No agent_type here: attribution comes from the same hook ledger real Shipyard agents write.
    sub.write_text(
        json.dumps(
            {
                "agent_id": "agent-a",
                "type": "assistant",
                "message": {
                    "id": "m2",
                    "model": "sub-model",
                    "stop_reason": "end_turn",
                    "usage": {
                        "input_tokens": 20,
                        "output_tokens": 4,
                        "cache_read_input_tokens": 7,
                    },
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )
    usage.record_hook_event(
        {
            "session_id": "s1",
            "hook_event_name": "Stop",
            "agent_id": "agent-a",
            "agent_type": "sy:slice",  # plugin-namespaced; normalization strips to "slice"
            "transcript_path": str(sub),
        }
    )
    # Legacy project-level subagents dir: the other-session file must be excluded, not folded in.
    legacy = tmp_path / "subagents"
    legacy.mkdir()
    (legacy / "agent-b.jsonl").write_text(
        json.dumps(
            {
                "sessionId": "s1",
                "type": "assistant",
                "message": {
                    "id": "m3",
                    "model": "sub-model",
                    "usage": {"input_tokens": 5, "output_tokens": 1},
                    "stop_reason": "end_turn",
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (legacy / "agent-c.jsonl").write_text(
        json.dumps(
            {
                "sessionId": "s2",
                "type": "assistant",
                "message": {
                    "id": "m4",
                    "model": "sub-model",
                    "usage": {"input_tokens": 999, "output_tokens": 999},
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )
    return main


def test_resolve_main_transcript_refuses_both_a_session_id_and_a_path(tmp_path):
    """The docstring promises one of the two; silently preferring one over the other misreports a session."""
    transcript = tmp_path / "s1.jsonl"
    transcript.write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="not both"):
        usage.resolve_main_transcript("s1", str(transcript))


def test_summarize_rolls_up_the_whole_tree_and_only_this_session(session_tree):
    """Totals cover main plus both same-session subagents, and the other session's file is excluded."""
    result = usage.summarize(session_tree, phase="ship", task="PROJ-1")
    assert result["totals"]["input_tokens"] == 35, result["totals"]
    assert result["totals"]["output_tokens"] == 7, result["totals"]
    assert result["totals"]["cache_read_input_tokens"] == 7, result["totals"]
    assert result["transcripts"]["subagents"] == 2, result["transcripts"]


def test_summarize_attributes_a_subagent_from_the_hook_ledger(session_tree):
    """A transcript naming no agent_type is still attributed, via the ledger the hook writes."""
    result = usage.summarize(session_tree, phase="ship", task="PROJ-1")
    assert any(row["agent_type"] == "slice" for row in result["by_agent"]), result["by_agent"]


def test_summarize_always_carries_a_warnings_key(session_tree):
    """An absent key on a clean tree is indistinguishable from a consumer forgetting to look for it."""
    result = usage.summarize(session_tree, phase="ship", task="PROJ-1")
    assert result["warnings"] == [], result


def _refusal_records(tool_use_id: str, payload: object = None) -> list[dict]:
    return [
        {
            "type": "assistant",
            "message": {
                "id": "h1",
                "content": [{"type": "tool_use", "id": tool_use_id, "name": "SubagentHandback", "input": {}}],
            },
        },
        {
            "type": "user",
            "message": {
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": tool_use_id,
                        "content": '{"success":false,"reason":"already delivered"}' if payload is None else payload,
                    }
                ]
            },
        },
    ]


def test_handbacks_counts_a_replayed_refusal_once(tmp_path, monkeypatch):
    """A verbatim-replayed transcript span is one refusal, not two; the reader must dedup by tool_use_id."""
    monkeypatch.setattr(usage, "LEDGER_ROOT", tmp_path / "ledger")
    main = tmp_path / "s1.jsonl"
    records = _refusal_records("call-1") * 2
    main.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")

    result = usage.handbacks(main)
    assert result["refused"] == 1, result


def test_handbacks_reports_an_unreadable_subagent_tree_instead_of_a_clean_zero(tmp_path, monkeypatch):
    """An unreadable subagent dir must name itself in `warnings`; a bare zero reads as health."""
    monkeypatch.setattr(usage, "LEDGER_ROOT", tmp_path / "ledger")
    main = tmp_path / "s1.jsonl"
    main.write_text("", encoding="utf-8")
    subdir = tmp_path / "s1" / "subagents"
    subdir.mkdir(parents=True)
    (subdir / "agent-a.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in _refusal_records("call-1")), encoding="utf-8"
    )

    # Injected rather than chmod'd: root ignores the permissions that would otherwise make the tree unreadable.
    def denied_walk(top, onerror=None, **kwargs):
        assert onerror is not None
        onerror(PermissionError(13, "Permission denied", str(top)))
        return iter(())

    monkeypatch.setattr(usage.os, "walk", denied_walk)
    result = usage.handbacks(main)

    assert result["refused"] == 0, result
    assert any(str(tmp_path / "s1") in warning for warning in result["warnings"]), result


@pytest.mark.parametrize(
    "payload",
    [
        '{"reason": "already delivered", "success": false}',
        '{\n  "success": false,\n  "reason": "already delivered"\n}',
        [{"type": "text", "text": '{"success": false, "reason": "already delivered"}'}],
    ],
)
def test_handbacks_counts_a_refusal_however_its_payload_is_serialized(tmp_path, monkeypatch, payload):
    """Spacing, key order and content-block wrapping are all valid JSON; only a substring match cares."""
    monkeypatch.setattr(usage, "LEDGER_ROOT", tmp_path / "ledger")
    main = tmp_path / "s1.jsonl"
    records = _refusal_records("call-1", payload)
    main.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")

    assert usage.handbacks(main)["refused"] == 1, payload


def test_handbacks_does_not_count_a_delivered_handback_as_refused(tmp_path, monkeypatch):
    """The other half of parsing the payload: `success: true` must stay uncounted."""
    monkeypatch.setattr(usage, "LEDGER_ROOT", tmp_path / "ledger")
    main = tmp_path / "s1.jsonl"
    records = _refusal_records("call-1", '{"success": true, "note": "success:false is not the verdict"}')
    main.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")

    assert usage.handbacks(main)["refused"] == 0


def test_an_unreadable_legacy_layout_transcript_warns_instead_of_vanishing(tmp_path, monkeypatch):
    """The legacy sibling layout drops a file that claims no session; an unreadable one must say so."""
    monkeypatch.setattr(usage, "LEDGER_ROOT", tmp_path / "ledger")
    main = tmp_path / "s1.jsonl"
    main.write_text("", encoding="utf-8")
    legacy = tmp_path / "subagents"
    legacy.mkdir()
    unreadable = legacy / "agent-b.jsonl"
    unreadable.write_text("", encoding="utf-8")

    # Injected rather than chmod'd: root ignores the permissions that would otherwise make the file unreadable.
    target = unreadable.resolve()
    real_open = Path.open

    def denied_open(self, *args, **kwargs):
        if self.resolve() == target:
            raise PermissionError(13, "Permission denied", str(self))
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", denied_open)
    result = usage.handbacks(main)

    assert any("agent-b.jsonl" in warning for warning in result["warnings"]), result


def test_handbacks_keeps_a_row_per_transcript_when_no_agent_id_surfaces(tmp_path, monkeypatch):
    """Same-typed transcripts with no agent id must not merge: one row's `transcript` hides the rest."""
    monkeypatch.setattr(usage, "LEDGER_ROOT", tmp_path / "ledger")
    main = tmp_path / "s1.jsonl"
    main.write_text("", encoding="utf-8")
    subdir = tmp_path / "s1" / "subagents"
    subdir.mkdir(parents=True)
    first = subdir / "agent-a.jsonl"
    second = subdir / "agent-b.jsonl"
    first.write_text(
        "".join(json.dumps(r) + "\n" for r in [{"agent_type": "sy:slice"}, *_refusal_records("call-1")]),
        encoding="utf-8",
    )
    second.write_text(
        "".join(
            json.dumps(r) + "\n"
            for r in [{"agent_type": "sy:slice"}, *_refusal_records("call-2"), *_refusal_records("call-3")]
        ),
        encoding="utf-8",
    )

    result = usage.handbacks(main)

    assert result["refused"] == 3, result
    rows = {row["transcript"]: row for row in result["by_agent"]}
    assert set(rows) == {str(first.resolve()), str(second.resolve())}, result
    assert rows[str(first.resolve())]["refused"] == 1, result
    assert rows[str(second.resolve())]["refused"] == 2, result
    assert all(row["agent_type"] == "slice" and row["agent_id"] == "" for row in result["by_agent"]), result


def test_handbacks_still_merges_two_transcripts_of_one_agent_id(tmp_path, monkeypatch):
    """The common case is unchanged: one agent's id groups its transcripts onto a single row."""
    monkeypatch.setattr(usage, "LEDGER_ROOT", tmp_path / "ledger")
    main = tmp_path / "s1.jsonl"
    main.write_text("", encoding="utf-8")
    subdir = tmp_path / "s1" / "subagents"
    subdir.mkdir(parents=True)
    for name, call in (("agent-a.jsonl", "call-1"), ("agent-b.jsonl", "call-2")):
        (subdir / name).write_text(
            "".join(
                json.dumps(r) + "\n" for r in [{"agent_type": "sy:slice", "agent_id": "ag-1"}, *_refusal_records(call)]
            ),
            encoding="utf-8",
        )

    result = usage.handbacks(main)

    assert result["by_agent"] == [
        {
            "agent_type": "slice",
            "agent_id": "ag-1",
            "refused": 2,
            "transcript": str((subdir / "agent-a.jsonl").resolve()),
        }
    ], result


def test_a_line_of_invalid_utf8_warns_instead_of_killing_the_read(tmp_path, monkeypatch):
    """Text-mode iteration raised `UnicodeDecodeError` out of `handbacks`; only that line may be lost."""
    monkeypatch.setattr(usage, "LEDGER_ROOT", tmp_path / "ledger")
    main = tmp_path / "s1.jsonl"
    records = _refusal_records("call-1")
    main.write_bytes(
        json.dumps(records[0]).encode("utf-8")
        + b'\n{"type": "assistant", "note": "\xff\xfe not utf-8"}\n'
        + json.dumps(records[1]).encode("utf-8")
        + b"\n"
    )

    result = usage.handbacks(main)

    assert result["refused"] == 1, result
    assert result["warnings"] == ["decode_error:s1.jsonl:2"], result


def test_summarize_warns_instead_of_raising_on_a_line_of_invalid_utf8(tmp_path, monkeypatch):
    """`summarize()`'s own doc promises this never fails; its token-counting path is a separate read
    from `handbacks()`'s and regressed independently of it."""
    monkeypatch.setattr(usage, "LEDGER_ROOT", tmp_path / "ledger")
    main = tmp_path / "s1.jsonl"
    usage_record = {
        "type": "assistant",
        "message": {"model": "claude", "usage": {"input_tokens": 3}, "stop_reason": "end_turn"},
    }
    main.write_bytes(
        json.dumps(usage_record).encode("utf-8")
        + b'\n{"type": "assistant", "note": "\xff\xfe not utf-8"}\n'
        + json.dumps(usage_record).encode("utf-8")
        + b"\n"
    )

    result = usage.summarize(main, phase="ship", task="PROJ-1")

    assert result["totals"]["input_tokens"] == 6, result
    assert result["warnings"] == ["decode_error:s1.jsonl:2"], result


def _write_session(tmp_path: Path, monkeypatch, records: list[dict]) -> Path:
    monkeypatch.setattr(usage, "LEDGER_ROOT", tmp_path / "ledger")
    main = tmp_path / "s1.jsonl"
    main.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    return main


def _copy(output: int, *, content: list[dict], stop_reason: str | None = None, **record: str) -> dict:
    usage_block = {"input_tokens": 4, "cache_read_input_tokens": 100, "output_tokens": output}
    message = {"id": "r1", "model": "m", "content": content, "usage": usage_block, "stop_reason": stop_reason}
    return {"type": "assistant", "message": message, **record}


def test_summarize_leaves_out_the_requests_it_is_told_to_skip(tmp_path, monkeypatch):
    def reply(n: int, **ids: str) -> dict:
        message = {"model": "m", "content": [], "usage": {"input_tokens": n, "output_tokens": 1}, "stop_reason": "x"}
        return {"type": "assistant", "message": {**message, **({"id": ids["id"]} if "id" in ids else {})}, **ids}

    records = [reply(1, id="r1", requestId="q1"), reply(10, requestId="q2"), reply(100, id="r3", requestId="q3")]
    main = _write_session(tmp_path, monkeypatch, records)
    result = usage.summarize(main, phase="ship", task=None, skip_requests=frozenset({"r1", "q2", "q3"}))
    assert result["totals"]["input_tokens"] == 100, "r3 is keyed by its message id, so skipping q3 keeps it"


def test_a_finalized_copy_after_a_placeholder_counts_its_output_once(tmp_path, monkeypatch):
    """First-copy dedupe kept the placeholder output; the request's real output is its largest copy."""
    text = [{"type": "text", "text": "done"}]
    main = _write_session(
        tmp_path, monkeypatch, [_copy(5, content=text), _copy(300, content=text, stop_reason="end_turn")]
    )
    result = usage.summarize(main, phase="ship", task=None)
    assert result["totals"]["output_tokens"] == 300, result["totals"]
    assert result["totals"]["input_tokens"] == 4, "input and cache classes come from one copy, not every copy"
    assert result["totals"]["cache_read_input_tokens"] == 100, result["totals"]
    assert result["totals"]["output_unfinalized_requests"] == 0, result["totals"]
    assert result["warnings"] == [], result["warnings"]


def test_a_placeholder_only_request_is_estimated_and_never_reported_as_final(tmp_path, monkeypatch):
    """Features sum over distinct blocks across copies; the estimate stays out of `output_tokens`."""
    thinking = {"type": "thinking", "thinking": "", "signature": "s" * 1000}
    main = _write_session(
        tmp_path,
        monkeypatch,
        [_copy(8, content=[thinking]), _copy(12, content=[thinking, {"type": "text", "text": "x" * 300}])],
    )
    result = usage.summarize(main, phase="ship", task=None)
    # round(0.2739 * 1000 + 0.3321 * 300 - 0.81) = round(372.72)
    assert result["totals"]["output_tokens_estimated"] == 373, result["totals"]
    assert result["totals"]["output_tokens"] == 12, "the recorded maximum, with nothing estimated folded in"
    assert result["totals"]["output_unfinalized_requests"] == 1, result["totals"]
    assert result["warnings"] == ["output_unfinalized:1"], result["warnings"]


@pytest.mark.parametrize(
    ("record", "expected"),
    [({"perTurnEffort": "low"}, ["low"]), ({"effort": "max"}, ["max"]), ({}, [])],
    ids=["perTurnEffort only", "effort only", "neither"],
)
def test_by_agent_reports_the_efforts_its_requests_ran_at(tmp_path, monkeypatch, record, expected):
    """Observed effort comes from the transcript, so a requested effort can be checked against it."""
    copy = _copy(3, content=[{"type": "text", "text": "ok"}], stop_reason="end_turn", **record)
    result = usage.summarize(_write_session(tmp_path, monkeypatch, [copy]), phase="ship", task=None)
    assert [row["efforts"] for row in result["by_agent"]] == [expected], result["by_agent"]


@pytest.mark.parametrize("model", ["opus", "<synthetic>"], ids=["cut off mid-run", "refused at first request"])
def test_a_cut_off_subagent_is_named_by_its_sidecar(tmp_path, monkeypatch, model):
    main = _write_session(tmp_path, monkeypatch, [_copy(3, content=[], stop_reason="end_turn")])
    subdir = tmp_path / "s1" / "subagents"
    subdir.mkdir(parents=True)
    message = {"id": "g1", "model": model, "usage": {"input_tokens": 1, "output_tokens": 1}, "stop_reason": "x"}
    (subdir / "agent-a.jsonl").write_text(json.dumps({"type": "assistant", "message": message}), encoding="utf-8")
    (subdir / "agent-a.meta.json").write_text(json.dumps({"agentType": "sy:gate"}), encoding="utf-8")
    result = usage.summarize(main, phase="ship", task=None)
    assert "gate" in {row["agent_type"] for row in result["by_agent"]}, result["by_agent"]


@pytest.mark.parametrize(
    ("runs", "expected"),
    [
        ([("max", "xhigh")], "xhigh"),
        ([("max", "max")], "max"),
        ([("high", "high")], None),
        ([("max", "xhigh"), ("high", "high")], "xhigh"),
    ],
    ids=["capped", "uncapped-at-top", "undecided", "skips-a-granted-lower-request"],
)
def test_observed_effort_ceiling_reads_the_newest_deciding_run(tmp_path, runs, expected):
    """Oldest first in `runs`: only a run held below its request, or granted the top effort, decides."""
    subagents = tmp_path / "-repo" / "session" / "subagents"
    subagents.mkdir(parents=True)
    for i, (requested, observed) in enumerate(runs):
        meta = subagents / f"agent-{i}.meta.json"
        meta.write_text(json.dumps({"effort": requested}), encoding="utf-8")
        (subagents / f"agent-{i}.jsonl").write_text(
            json.dumps({"type": "assistant", "perTurnEffort": observed}) + "\n", encoding="utf-8"
        )
        os.utime(meta, (1_000 + i, 1_000 + i))
    found = usage.observed_effort_ceiling(("low", "medium", "high", "xhigh", "max"), projects=tmp_path)
    assert (found[0] if found else None) == expected, found


def test_observed_effort_ceiling_orders_runs_by_their_own_mtime_not_their_directory(tmp_path):
    """A newer session directory can hold an older deciding run; the newest run overall decides."""
    for session, requested, observed, mtime in (("old", "max", "max", 2_000), ("new", "max", "xhigh", 1_000)):
        subagents = tmp_path / "-repo" / session / "subagents"
        subagents.mkdir(parents=True)
        meta = subagents / "agent-a.meta.json"
        meta.write_text(json.dumps({"effort": requested}), encoding="utf-8")
        (subagents / "agent-a.jsonl").write_text(
            json.dumps({"type": "assistant", "perTurnEffort": observed}) + "\n", encoding="utf-8"
        )
        os.utime(meta, (mtime, mtime))
    os.utime(tmp_path / "-repo" / "old" / "subagents", (1_000, 1_000))
    os.utime(tmp_path / "-repo" / "new" / "subagents", (3_000, 3_000))
    found = usage.observed_effort_ceiling(("low", "medium", "high", "xhigh", "max"), projects=tmp_path)
    assert found is not None and found[0] == "max" and "/old/" in found[1], found


def test_observed_effort_ceiling_reads_past_a_full_newest_directory(tmp_path):
    """An older directory can hold a meta newer than the limit-th one already collected, so it is still read."""
    runs = (("new", "agent-a", "high", "high", 1_000), ("new", "agent-b", "high", "high", 1_001))
    for session, agent, requested, observed, mtime in (*runs, ("old", "agent-c", "max", "xhigh", 1_500)):
        subagents = tmp_path / "-repo" / session / "subagents"
        subagents.mkdir(parents=True, exist_ok=True)
        meta = subagents / f"{agent}.meta.json"
        meta.write_text(json.dumps({"effort": requested}), encoding="utf-8")
        (subagents / f"{agent}.jsonl").write_text(
            json.dumps({"type": "assistant", "perTurnEffort": observed}) + "\n", encoding="utf-8"
        )
        os.utime(meta, (mtime, mtime))
    os.utime(tmp_path / "-repo" / "old" / "subagents", (2_000, 2_000))
    os.utime(tmp_path / "-repo" / "new" / "subagents", (3_000, 3_000))
    found = usage.observed_effort_ceiling(("low", "medium", "high", "xhigh", "max"), projects=tmp_path, limit=2)
    assert found is not None and found[0] == "xhigh", found


def _usage(kind: str | None, read: int) -> dict:
    entry = {"input_tokens": 10, "cache_read_input_tokens": read, "cache_creation_input_tokens": 990}
    return {"type": kind, **entry} if kind else entry


@pytest.mark.parametrize(
    ("usage_block", "expected"),
    [
        (_usage(None, 5_000), 6_000),
        (
            {
                **_usage(None, 298_000),
                "iterations": [
                    _usage("message", 99_000),
                    _usage("advisor_message", 99_000),
                    _usage("message", 100_000),
                ],
            },
            101_000,
        ),
        ({**_usage(None, 5_000), "iterations": [_usage("advisor_message", 99_000)]}, 6_000),
        ({"input_tokens": 2, "cache_read_tokens": 299_000, "cache_creation_tokens": 1000}, 300_002),
    ],
    ids=["top-level", "last-message-iteration", "no-message-iteration", "short-spellings"],
)
def test_context_tokens_reads_the_request_s_own_iteration(usage_block, expected):
    assert usage.context_tokens(usage_block) == expected


def test_only_a_long_prompt_by_transcript_carries_the_long_key(tmp_path, monkeypatch):
    def request(msg: str, read: int) -> dict:
        usage_block = {"input_tokens": 1, "cache_read_input_tokens": read, "output_tokens": 2}
        message = {"id": msg, "model": "claude-haiku-5-5", "content": [], "usage": usage_block}
        return {"type": "assistant", "message": {**message, "stop_reason": "end_turn"}}

    main = _write_session(tmp_path, monkeypatch, [request("r1", 100_000), request("r2", 99_999)])
    plain = usage.summarize(main, phase="ship", task=None, by_transcript=True)
    long = usage.summarize(main, phase="ship", task=None, by_transcript=True, long_prompt=True)
    assert "long:" not in json.dumps(plain), plain
    assert long["by_agent"] == plain["by_agent"] and long["totals"] == plain["totals"], long
    assert {m: c["cache_read_input_tokens"] for m, c in long["by_transcript"][str(main.resolve())].items()} == {
        "long:claude-haiku-5-5": 100_000,
        "claude-haiku-5-5": 99_999,
    }, long["by_transcript"]


def test_claude_config_dir_locates_transcripts_and_the_effort_ceiling(tmp_path, monkeypatch):
    """With `CLAUDE_CONFIG_DIR` outside `HOME`, both lookups read the configured dir, resolved at call time."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    repo = tmp_path / "cfg" / "projects" / "-repo"
    subagents = repo / "s1" / "subagents"
    subagents.mkdir(parents=True)
    (repo / "s1.jsonl").write_text("", encoding="utf-8")
    (subagents / "agent-a.meta.json").write_text(json.dumps({"effort": "max"}), encoding="utf-8")
    (subagents / "agent-a.jsonl").write_text(
        json.dumps({"type": "assistant", "perTurnEffort": "xhigh"}) + "\n", encoding="utf-8"
    )
    assert usage.resolve_main_transcript("s1", None) == (repo / "s1.jsonl").resolve()
    found = usage.observed_effort_ceiling(("low", "medium", "high", "xhigh", "max"))
    assert found is not None and found[0] == "xhigh", found
