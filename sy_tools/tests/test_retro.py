"""`/sy:retro` costing and analysis: cache classes priced apart, PR shares, and facets scored per goal."""

from collections import Counter
from datetime import date
import inspect
import json
from pathlib import Path
import re
import zipfile

import pytest

from sy_tools import retro, retro_collate, sessions

COUNTS = {
    "input_tokens": 1_000_000,
    "output_tokens": 1_000_000,
    "cache_read_input_tokens": 10_000_000,
    "cache_creation_input_tokens": 3_000_000,
    "cache_write_5m_input_tokens": 1_000_000,
    "cache_write_1h_input_tokens": 1_000_000,
}


TTL_SPLIT = {"5m": 500_000, "1h": 500_000}
UNIT_PRICES = {
    "models": {"m": {"input": 1e6, "output": 0, "cache_read": 0}},
    "cache_write_multipliers": {"5m": 1, "1h": 1},
}


WELL_FORMED = {
    "work_type": "build_feature",
    "approach": "planned",
    "approach_own_words": "x",
    "outcome": "fully_achieved",
    "human_turns": {"factual": 3},
    "friction": {"review_rework": 2},
}


@pytest.fixture(autouse=True)
def _no_fill_ledger(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(retro.config, "scratch_dir", lambda identifier: tmp_path / "scratch" / identifier)


def _row(sid: str, turns: int) -> dict:
    return {
        "session_id": sid,
        "skills": {"slash": {"sy:spec": 1} if sid == "a" else {}, "tool": {"sy:spec": 1}},
        "interventions": {"user_turns": turns, "ask_user_question": 1},
        "by_skill": {"sy:spec": {"user_turns": turns}},
        "tokens": {"main": {"claude-opus-5-5[1m]": COUNTS}, "subagents": {}, "by_skill": {}, "by_agent_type": {}},
        "cache": {"peak_context": 100, "gt_5m": {"gaps": 1, "write_tokens": {"claude-opus-5-5": TTL_SPLIT}}},
        "compactions": 0,
        "ended_at": "2026-11-04T10:00:00Z",
    }


def _approve(run: Path, disc: dict) -> None:
    disc["approval"] = {"status": "approved", "sha256": retro._approval_hashes(run, disc)}
    (run / "discovery.json").write_text(json.dumps(disc))


def test_cost_prices_reads_and_each_write_ttl_apart():
    seen: dict[str, str | None] = {}
    cost = retro._cost("claude-opus-5-5[1m]", COUNTS, retro._prices(), seen)
    assert cost == pytest.approx(
        {"input": 4.0, "output": 20.0, "cache_read": 2.0, "cache_write_5m": 2 * 5.0, "cache_write_1h": 8.0}
    ), "the unsplit million is priced as a 5-minute write, the longest-prefix model id wins"
    assert retro._cost("<synthetic>", COUNTS, retro._prices(), seen) == {}
    assert retro._pricing_flags(seen) == {
        "unpriced_models": ["<synthetic>"],
        "prefix_priced_models": {"claude-opus-5-5[1m]": "claude-opus-5-5"},
    }, "a model priced by a prefix of its id is flagged, not silently priced"


def test_a_session_linked_to_two_prs_gives_each_half_and_unpriced_tokens_make_cost_unknown():
    share = retro._split_share([_row("a", 2)], Counter({"a": 2}), retro._prices())
    assert share is not None and share["usd_estimate"] == pytest.approx(44.0 / 2) and share["input_tokens"] == 500_000
    row = _row("b", 1)
    row["tokens"]["subagents"] = {"model-unknown": COUNTS}
    share = retro._split_share([row], Counter({"b": 1}), retro._prices())
    assert share is not None and share["usd_estimate"] is None and share["unpriced_models"] == ["model-unknown"], share
    cost = retro.session_costs([row], retro._prices())
    assert cost["unpriced_models"] == ["model-unknown"] and cost["unpriced_tokens"] == 15_000_000, cost


def _session(sid: str, cwd: str, start: str, end: str, **links: list[str]) -> dict:
    return {"session_id": sid, "cwd": cwd, "started_at": start, "ended_at": end, "links": links}


def _pr(repo: str, n: int, head: str, created: str, merged: str | None, shas: tuple[str, ...] = ()) -> dict:
    return {
        "repo": repo,
        "number": n,
        "url": f"https://h/{repo}/pull/{n}",
        "head_ref": head,
        "commit_shas": list(shas),
        "session_ids": [],
        "created_at": created,
        "merged_at": merged,
        "closed_at": merged,
    }


def test_link_needs_repo_and_time_for_branches_and_never_links_a_mention(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(retro, "_remote_slug", {"/a": "a/x", "/b": "b/y"}.get)
    prs = [
        _pr("a/x", 1, "fix", "2026-11-02T00:00:00Z", "2026-11-03T00:00:00Z", ("abcdef1234567890",)),
        _pr("b/y", 1, "fix", "2026-11-02T00:00:00Z", None, ("abcdef1234567890",)),
        _pr("a/x", 2, "fix", "2026-11-20T00:00:00Z", None),
    ]
    url = prs[2]["url"]
    rows = [
        _session("s", "/a", "2026-11-01T00:00:00Z", "2026-11-02T12:00:00Z", branches=["fix"], commits=["abcdef1"]),
        _session("m", "/b", "2026-11-05T00:00:00Z", "2026-11-05T01:00:00Z", branches=["fix"], pr_urls_mentioned=[url]),
        _session("c", "/b", "2026-11-25T00:00:00Z", "2026-11-26T00:00:00Z", pr_urls_created=[url]),
    ]
    assert retro.link(rows, prs) == {
        "a/x#1": {"s": ["branch", "commit"]},
        "b/y#1": {"m": ["branch"]},
        "a/x#2": {"c": ["pr_url"]},
    }, "s's repo is a/x, so b/y#1 is not its PR; a/x#2 opened after s ended; m only mentioned a/x#2"


def test_analyze_folds_facets_into_goal_sections(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    rows = [{**_row(s, n), "worker_returns": {"needs_decision": n // 2}} for s, n in (("a", 4), ("b", 2))]
    (tmp_path / "sessions.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    meta = {"key": {"version": retro.SESSION_TABLE_VERSION - 1}, "headless_left_out": 0}
    (tmp_path / "sessions.meta.json").write_text(json.dumps(meta))
    pr = {
        "ref": "o/r#1",
        "sessions": ["a", "b"],
        "approach_marker": None,
        "approach": "unknown",
        "tokens": None,
        "size": {"additions": 30, "deletions": 10},
        "outcome": {
            "state": "MERGED",
            "review_rounds": 3,
            "comments_by_kind": {"person": 2},
            "rules_hit": {},
            "truncated": ["commits"],
        },
    }
    disc = {
        "prs": [pr],
        "sessions": {"shipyard": {"level": "light"}},
        "unknown": ["analysis"],
        "window": {"since": "2026-11-01", "until": "2026-11-30", "tz": "UTC"},
        "repos": ["o/r"],
        "patterns": [{"id": "P1-1", "goal": "P1", "pattern": "p", "evidence": ["a:L1"], "why": "because"}],
    }
    (tmp_path / "discovery.json").write_text(json.dumps(disc))
    facets = [
        {
            "session_id": "a",
            "approach": ["exploratory", "planned"],
            "approach_own_words": "looked around, then planned",
            "outcome": "fully_achieved",
            "human_turns": {"factual": 3, "value_judgement": 1},
            "friction": {"review_rework": 1},
        },
        {"session_id": "b", "approach": "planned", "outcome": "not_achieved", "human_turns": {"approval": 2}},
    ]
    (tmp_path / retro.LOCAL_FACETS).write_text("".join(json.dumps(f) + "\n" for f in facets))
    with pytest.raises(ValueError, match=rf"version {retro.SESSION_TABLE_VERSION - 1} session table.*new `out`"):
        retro.analyze(tmp_path)
    meta["key"]["version"] = retro.SESSION_TABLE_VERSION
    (tmp_path / "sessions.meta.json").write_text(json.dumps(meta))
    shipped = retro._prices()
    monkeypatch.setattr(retro, "PRICING", tmp_path / "pricing.json")
    for as_of, stale in (("2026-08-31", True), ("2026-09-01", False)):
        retro.PRICING.write_text(json.dumps({**shipped, "as_of": as_of}))
        retro.analyze(tmp_path)
        written = json.loads((tmp_path / "analysis.json").read_text())
        assert (written["pricing_as_of"], written["pricing_stale"]) == (as_of, stale), "stale past 90 days"
    out = json.loads((tmp_path / "discovery.json").read_text())
    goals = out["analysis"]["goals"]
    assert goals["P4"]["factual_share"] == 0.5, goals["P4"]
    assert goals["P1"]["merged_prs_with_a_plan"] == "1/1", "session a ran sy:spec"
    assert goals["P5"]["median_human_turns_per_pr"] == 6
    assert goals["T1"]["prs_reworked_after_review"] == ["o/r#1"]
    assert goals["T1"]["by_plan_path"]["paths"] == {
        "unknown": {
            "prs": 1,
            "reworked": 1,
            "needs_decision": 3,
            "bail_to_spec": 0,
            "returns_not_recorded": 0,
            "evidence": ["o/r#1"],
            "median_review_rounds": 3,
        }
    }, "a PR with no Approach: marker is path unknown; its sessions' worker returns add up"
    assert goals["T3"]["idle_rewrite_usd"]["gt_5m"] == pytest.approx(2 * (0.5 * 4.0 * 1.25 + 0.5 * 4.0 * 2.0))
    assert goals["P1"]["planning_skill_runs"] == {"sy:spec": 3}, "slash and tool runs add up across sessions"
    assert goals["P3"]["approaches"] == {"planned": 2, "exploratory": 1}, goals["P3"]
    assert out["prs"][0]["approach"] == "planned" and out["unknown"] == []
    assert goals["P1"]["unplanned_prs"] == [] and goals["P1"]["median_changed_lines"]["planned"] == 40
    assert out["analysis"]["weekly"][0]["week"] == "2026-11-02", "bucketed by the Monday of the last activity"
    assert out["analysis"]["weekly"][0]["friction_per_chat"] == {"review_rework": 0.5}
    (tmp_path / "prs.jsonl").write_text(json.dumps({"repo": "o/r", "number": 1, "title": "t"}) + "\n")
    retro.report(tmp_path)
    agents = (tmp_path / "analysis-agents.md").read_text()
    assert "- why: because" in agents and "| o/r#1 | 40 | 3 |" in agents, agents
    assert "| Y | T |" in agents, "a PR whose row undercounts a connection is flagged T"


def _rec(kind: str, ts: str, content: object, usage: dict | None = None) -> str:
    return json.dumps({"type": kind, "timestamp": f"2026-11-04T{ts}Z", "message": {"content": content, "usage": usage}})


def test_shipyard_scan_measures_one_transcript(tmp_path: Path):
    def result(tid: str, text: str, error: bool = False) -> list:
        return [{"type": "tool_result", "tool_use_id": tid, "content": text, "is_error": error}]

    def use(tid: str, name: str) -> list:
        return [{"type": "tool_use", "id": tid, "name": name, "input": {}}]

    usage = {"input_tokens": 10, "cache_read_input_tokens": 90_000, "cache_creation_input_tokens": 5_000}
    lines = [
        _rec("assistant", "10:00:00", use("bg", "Agent"), usage),
        _rec("user", "10:00:01", result("bg", "Async agent launched successfully.")),
        _rec("assistant", "10:00:02", use("ask", "AskUserQuestion")),
        _rec("user", "10:30:02", result("ask", "picked A")),
        _rec("assistant", "10:31:00", use("b", "Bash") + use("m", "mcp__sy__get-issue") + use("e", "Edit")),
        _rec("user", "10:31:01", result("b", "PreToolUse:Bash hook error: no", error=True)),
        _rec("user", "10:31:02", result("m", "<tool_use_error>InputValidationError: bad", error=True)),
        _rec("user", "10:31:03", result("e", "denied by the Claude Code auto mode classifier.", error=True)),
        _rec("assistant", "10:32:00", use("sync", "Agent")),
        _rec("user", "10:40:00", result("sync", "x" * 100)),
        _rec("user", "10:41:00", "<command-name>/clear</command-name>"),
        _rec("user", "10:41:01", "<command-name>/sy:ship</command-name>"),
        _rec("user", "10:50:00", "<task-notification><tool-use-id>bg</tool-use-id>done</task-notification>"),
    ]
    path = tmp_path / "s.jsonl"
    path.write_text("\n".join(lines) + "\n")
    s = retro._shipyard_scan(path, "abcdef123456")
    assert s["first_context"] == 95_010 and s["ask_wait_minutes"] == [30.0], s
    assert s["clears"] == [{"line": 11, "at": "10:41:00", "agents_in_flight": 1, "skill": "sy:ship"}], s["clears"]
    assert (s["hook_blocks"], s["validation_errors"], s["classifier_denials"]) == (1, 1, 1), s
    assert s["tool_errors"] == {"Bash": 1, "mcp__sy__get-issue": 1, "Edit": 1}, s["tool_errors"]
    assert s["handbacks"] == 2 and s["open_agents_at_end"] == 0, s
    assert s["pointers"]["hook_blocks"] == ["abcdef12:L6 10:31:01 Bash"], s["pointers"]


def test_shipyard_scan_reads_a_real_headless_transcript():
    path = Path(__file__).parent / "fixtures" / "retro" / "background_handback.jsonl"
    s = retro._shipyard_scan(path, "a9c1847e55ec")
    assert s["first_context"] == 50_002, s
    assert (s["handbacks"], s["open_agents_at_end"], s["hook_blocks"], s["tool_errors"]) == (1, 0, 0, {}), s


def test_a_session_table_for_other_inputs_needs_a_new_out_and_digests_drop_stale_batches(tmp_path: Path):
    root = Path(__file__).parent / "fixtures" / "sessions"
    window = retro._window(date(2026, 1, 1), date(2026, 12, 31), "UTC")
    wider = retro._window(date(2025, 1, 1), date(2026, 12, 31), "UTC")
    (tmp_path / "narrow").mkdir()
    assert [r["session_id"] for r in retro._session_table([root], window, tmp_path / "narrow")[0]] == ["s1"]
    with pytest.raises(ValueError, match="another start than this call's: pass retro_gather a new `out`"):
        retro._session_table([root], wider, tmp_path / "narrow")
    meta = tmp_path / "narrow" / "sessions.meta.json"
    built = json.loads(meta.read_text())
    built["key"]["version"] = 7
    meta.write_text(json.dumps(built))
    with pytest.raises(ValueError, match="another version than this call's: pass retro_gather a new `out`"):
        retro._session_table([root], window, tmp_path / "narrow")
    rows, _ = retro._session_table([root], wider, tmp_path)
    assert [r["session_id"] for r in rows] == ["s0", "s1"]
    for stale in ("batch-002.json", "facets-002.json"):
        (tmp_path / "facets").mkdir(exist_ok=True)
        (tmp_path / "facets" / stale).write_text("[]")
    assert retro.write_digests(rows[1:], tmp_path) == [tmp_path / "facets" / "batch-001.json"]
    assert sorted(f.name for f in (tmp_path / "facets").iterdir()) == ["batch-001.json"]


def test_window_days_are_local_to_tz_so_an_aest_monday_morning_lands_in_its_own_week(tmp_path: Path):
    project = tmp_path / "projects" / "-x"
    project.mkdir(parents=True)
    for sid, ts in (("this_monday", "2026-11-22T22:00:00Z"), ("next_monday", "2026-11-29T22:00:00Z")):
        rec = {"type": "user", "timestamp": ts, "message": {"role": "user", "content": "hi"}}
        (project / f"{sid}.jsonl").write_text(json.dumps(rec) + "\n")
    roots = [tmp_path / "projects"]
    (tmp_path / "out").mkdir()
    (tmp_path / "out-utc").mkdir()
    week = (date(2026, 11, 23), date(2026, 11, 29))
    rows, _ = retro._session_table(roots, retro._window(*week, "Australia/Brisbane"), tmp_path / "out")
    assert [r["session_id"] for r in rows] == ["this_monday"], "08:00 AEST Mondays open and close the week"
    rows, _ = retro._session_table(roots, retro._window(*week, "UTC"), tmp_path / "out-utc")
    assert [r["session_id"] for r in rows] == ["next_monday"], "UTC Mondays open and close the week"


def test_cached_facets_skip_batches_and_merge_reconciles_against_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(retro.pr_outcomes, "fetch", lambda *a, **k: [])
    root = Path(__file__).parent / "fixtures" / "sessions"
    span = (date(2025, 1, 1), date(2026, 12, 31), "UTC", ["example/widgets"])
    first = retro.gather(*span, tmp_path / "run1", [root])
    assert (first["sessions"], first["facets_cached"], len(first["batches"])) == (2, 0, 1), first
    facets_out = Path(first["batches"][0]["facets_out"])
    facets_out.write_text(json.dumps([{"session_id": "s0", "approach": "planned"}]))
    with pytest.raises(AssertionError, match=r"1 missing \['s1'\]"):
        retro.merge_facets(tmp_path / "run1")
    facets_out.write_text(json.dumps([{"session_id": s, "approach": "planned"} for s in ("s0", "s1", "s1")]))
    with pytest.raises(AssertionError, match=r"duplicated \['s1'\]"):
        retro.merge_facets(tmp_path / "run1")
    words = {"approach_own_words": "said 'ship it'", "friction_detail": "retried s1:L4"}
    finding = {"class": "rework", "skill": "sy:ship", "what": "w", "evidence": ['s1:L4 "again"'], "fix": "f"}
    facets = [
        {"session_id": s, **WELL_FORMED, "summary": s, **words, "shipyard_findings": [finding]} for s in ("s0", "s1")
    ]
    facets_out.write_text(json.dumps(facets))
    assert retro.merge_facets(tmp_path / "run1")["from_cache"] == 0
    second = retro.gather(*span, tmp_path / "run2", [root])
    assert (second["facets_cached"], second["batches"]) == (2, []), "cached sessions get no batch"
    merged = retro.merge_facets(tmp_path / "run2")
    assert (merged["sessions"], merged["from_cache"]) == (2, 2), merged
    lines = [json.loads(x) for x in Path(merged["local_facets_path"]).read_text().splitlines()]
    assert [(f["session_id"], f["approach"], f["cwd"]) for f in lines] == [
        ("s0", ["planned"], None),
        ("s1", ["planned"], "/work/widgets"),
    ], lines
    assert lines[1]["start"] == "2026-01-05T10:00:00+00:00" and lines[1]["repo"] is None, lines[1]
    shared = Path(merged["facets_path"]).read_text()
    assert "/work" not in shared and "ship it" not in shared and "again" not in shared, shared
    assert json.loads(shared.splitlines()[1]) == {
        "session_id": "s1",
        "start": "2026-01-05T10:00:00+00:00",
        "cwd": None,
        "repo": None,
        "work_type": "build_feature",
        "approach": ["planned"],
        "outcome": "fully_achieved",
        "human_turns": {"factual": 3},
        "friction": {"review_rework": 2},
        "summary": "s1",
        "approach_own_words": "",
        "friction_detail": "",
        "shipyard_findings": [{"class": "rework", "skill": "sy:ship", "what": "", "evidence": [], "fix": ""}],
    }
    schema = json.loads(retro.SCHEMA.read_text())
    schema["$defs"]["facet"]["properties"]["work_type"]["enum"] = ["feature"]
    monkeypatch.setattr(retro, "SCHEMA", tmp_path / "schema.json")
    retro.SCHEMA.write_text(json.dumps(schema))
    third = retro.gather(*span, tmp_path / "run3", [root])
    assert (third["facets_cached"], len(third["batches"])) == (0, 1), "a facet read against an older schema is reread"


@pytest.mark.parametrize("count", ["2", 2.0], ids=["string", "float"])
def test_merge_facets_refuses_a_count_that_is_not_a_whole_number_before_writing(tmp_path: Path, count: object):
    out = tmp_path / "run"
    (out / "facets").mkdir(parents=True)
    (out / "sessions.jsonl").write_text(json.dumps({"session_id": "a", "started_at": None, "cwd": None}) + "\n")
    (out / "facets" / "run.json").write_text(
        json.dumps({"sessions": [{"session_id": "a", "size": 1, "mtime": 1, "facet_schema": "k"}]})
    )
    (out / "facets" / "cached.json").write_text("[]")
    cache = tmp_path / retro.FACETS_CACHE
    cache.write_text('{"session_id": "old"}\n')
    facet = {"session_id": "a", **WELL_FORMED, "summary": "s"}
    (out / "facets" / "facets-1.json").write_text(json.dumps([{**facet, "friction": {"review_rework": count}}]))
    with pytest.raises(ValueError, match=r"\['a'\] do not match the facet schema; rerun sy:session-read"):
        retro.merge_facets(out)
    assert cache.read_text() == '{"session_id": "old"}\n', "a refused merge must leave the facet cache untouched"
    assert not (out / retro.LOCAL_FACETS).exists(), "a refused merge writes nothing"
    (out / "facets" / "facets-1.json").write_text(json.dumps([facet]))
    assert retro.merge_facets(out)["sessions"] == 1


def test_fold_tags_refuses_tags_that_do_not_match_the_batches(tmp_path: Path):
    (tmp_path / "discovery.json").write_text(json.dumps({"prs": [{"ref": "o/r#1", "outcome": {}}]}))
    (tmp_path / "comments").mkdir()
    (tmp_path / "comments" / "batch-o__r-001.json").write_text(json.dumps([{"id": "o/r#1/c1"}]))
    tags = [{"id": "o/r#1/c1", "rule": "R1"}, {"id": "o/r#1/c9", "rule": "R1"}]
    (tmp_path / "comments" / "tags-o__r-001.json").write_text(json.dumps(tags))
    with pytest.raises(AssertionError, match=r"1 extra \['o/r#1/c9'\]"):
        retro.fold_tags(tmp_path)
    (tmp_path / "comments" / "tags-o__r-001.json").write_text(json.dumps(tags[:1]))
    assert retro.fold_tags(tmp_path) == {"tagged": 1, "prs_with_tags": 1}


def test_fold_tags_skips_a_repository_whose_standards_are_blocked(tmp_path: Path):
    prs = [{"ref": "o/r#1", "outcome": {}}, {"ref": "o/s#2", "outcome": {}}]
    (tmp_path / "discovery.json").write_text(json.dumps({"prs": prs}))
    comments = tmp_path / "comments"
    comments.mkdir()
    (comments / "batch-o__r-001.json").write_text(json.dumps([{"id": "o/r#1/c1"}]))
    (comments / "tags-o__r-001.json").write_text(json.dumps([{"id": "o/r#1/c1", "rule": "R1"}]))
    (comments / "batch-o__s-001.json").write_text(json.dumps([{"id": "o/s#2/c1"}, {"id": "o/s#2/c2"}]))
    (comments / "rules-o__s.json").write_text(json.dumps({"blocked": True}))
    assert retro.fold_tags(tmp_path) == {"tagged": 1, "prs_with_tags": 1}
    disc = json.loads((tmp_path / "discovery.json").read_text())
    assert disc["unresolved_repos"] == ["o/s"], disc
    assert [p["outcome"]["rules_hit"] for p in disc["prs"]] == [{"R1": 1}, {}], disc


def test_digest_drops_plain_tools_past_line_ten_thousand():
    lines = [f"L{10_000 + n} 10:00:00 TOOL Bash: {'x' * 500}" for n in range(100)]
    lines += ["L20000 10:00:00 USER: keep me", "L20001 10:00:00 TOOL Agent: keep me too"]
    digest = retro._digest(lines)
    assert "TOOL Bash" not in digest and "USER: keep me" in digest and "TOOL Agent" in digest, digest


def test_projects_roots_finds_config_dirs_outside_home_claude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    for d in (".claude", "Work/.claude-config", "Work/.claude-ent", "elsewhere/cfg"):
        (tmp_path / d / "projects").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "elsewhere/cfg"))
    roots = {p.relative_to(tmp_path).as_posix() for p in retro.projects_roots()}
    assert roots == {
        ".claude/projects",
        "Work/.claude-config/projects",
        "Work/.claude-ent/projects",
        "elsewhere/cfg/projects",
    }, roots


def test_package_zips_the_approved_files_under_the_persons_name(tmp_path: Path):
    for f in retro.SHARED_FILES:
        (tmp_path / f).write_text("x")
    facet = {"session_id": "a", "cwd": "/home/ada/widgets", "repo": "o/r", "summary": "s", "friction_detail": "d"}
    (tmp_path / "facets.jsonl").write_text(json.dumps(facet) + "\n")
    disc = {"approval": {"status": "draft"}, "window": {"until": "2026-11-28"}}
    (tmp_path / "discovery.json").write_text(json.dumps(disc))
    with pytest.raises(AssertionError, match="approve"):
        retro.package(tmp_path, "Ada Lovelace")
    _approve(tmp_path, disc)
    with pytest.raises(AssertionError, match="ASCII letter or digit"):
        retro.package(tmp_path, "李")
    path = Path(retro.package(tmp_path, "Ada Lovelace")["zip"])
    assert path.name == "retro-ada-lovelace-2026-11-28.zip"
    assert sorted(zipfile.ZipFile(path).namelist()) == sorted(f"ada-lovelace-{f}" for f in retro.SHARED_FILES)
    shared = json.loads(zipfile.ZipFile(path).read("ada-lovelace-facets.jsonl"))
    assert shared == {"session_id": "a", "cwd": None, "repo": "o/r", "summary": "s", "friction_detail": ""}, shared
    assert retro.scrub_facets(tmp_path / "facets.jsonl") == 1
    assert json.loads((tmp_path / "facets.jsonl").read_text()) == shared, "an already-shared file scrubs the same"


def test_package_refuses_a_file_rewritten_after_approval(tmp_path: Path):
    """Step 7 redacts a friction detail in the shared files; rerunning retro_report restores it from the facets."""
    secret = "ACME-SECRET client escalation"
    (tmp_path / "sessions.jsonl").write_text("".join(json.dumps(_row(s, n)) + "\n" for s, n in (("a", 4), ("b", 2))))
    meta = {"key": {"version": retro.SESSION_TABLE_VERSION}, "headless_left_out": 0}
    (tmp_path / "sessions.meta.json").write_text(json.dumps(meta))
    disc = retro.draft_discovery([], [], {}, ["o/r"], date(2026, 11, 1), date(2026, 11, 30), "UTC")
    pr = {"ref": "o/r#1", "repo": "o/r", "number": 1, "sessions": ["a", "b"], "link_evidence": {}, "approach": "?"}
    disc["prs"] = [{**pr, "size": {"additions": 3, "deletions": 1}, "outcome": {"state": "MERGED"}}]
    (tmp_path / "discovery.json").write_text(json.dumps(disc))
    facets = [
        {"session_id": "a", "outcome": "fully_achieved", "friction": {"review_rework": 1}, "friction_detail": secret},
        {"session_id": "b", "outcome": "not_achieved"},
    ]
    (tmp_path / retro.LOCAL_FACETS).write_text("".join(json.dumps(f) + "\n" for f in facets))
    (tmp_path / "facets.jsonl").write_text("".join(json.dumps(retro.shared_facet(f)) + "\n" for f in facets))
    (tmp_path / "prs.jsonl").write_text(json.dumps({"repo": "o/r", "number": 1, "title": "t"}) + "\n")
    retro.analyze(tmp_path)
    retro.report(tmp_path)
    (tmp_path / "analysis.md").write_text("summary\n")
    agents = tmp_path / "analysis-agents.md"
    assert secret in agents.read_text(), "the fixture must put the detail in the shared evidence"
    agents.write_text(agents.read_text().replace(secret, "[redacted]"))
    redacted = json.loads((tmp_path / "discovery.json").read_text().replace(secret, "[redacted]"))
    (tmp_path / "discovery.json").write_text(json.dumps(redacted))
    retro.record(tmp_path, {"approval": {"status": "approved", "redactions": 1}})
    retro.package(tmp_path, "Ada")
    retro.report(tmp_path)
    with pytest.raises(AssertionError, match=r"analysis-agents\.md changed after approval"):
        retro.package(tmp_path, "Ada")


def test_record_remove_drops_entries_from_discovery_the_agent_report_and_the_zip(tmp_path: Path):
    (tmp_path / "sessions.jsonl").write_text(json.dumps(_row("a", 4)) + "\n")
    meta = {"key": {"version": retro.SESSION_TABLE_VERSION}, "headless_left_out": 0}
    (tmp_path / "sessions.meta.json").write_text(json.dumps(meta))
    disc = retro.draft_discovery([], [], {}, ["o/r"], date(2026, 11, 1), date(2026, 11, 30), "UTC")
    (tmp_path / "discovery.json").write_text(json.dumps(disc))
    (tmp_path / retro.LOCAL_FACETS).write_text(json.dumps({"session_id": "a", "outcome": "fully_achieved"}) + "\n")
    (tmp_path / "facets.jsonl").write_text((tmp_path / retro.LOCAL_FACETS).read_text())
    (tmp_path / "prs.jsonl").write_text("")
    (tmp_path / "analysis.md").write_text("summary\n")
    retro.analyze(tmp_path)
    kept = {"id": "P1-1", "goal": "P1", "pattern": "kept", "evidence": [], "why": "no time", "source": "own_words"}
    misread = {"id": "P5-9", "goal": "P5", "pattern": "MISREAD-PATTERN", "evidence": [], "why": "unknown"}
    retro.record(
        tmp_path,
        {"patterns": [kept, misread], "not_applicable": {"P5": {"why": "RETRACTED-GOAL", "source": "own_words"}}},
    )
    retro.report(tmp_path)
    agents = tmp_path / "analysis-agents.md"
    assert "MISREAD-PATTERN" in agents.read_text() and "RETRACTED-GOAL" in agents.read_text(), "fixture must show both"

    retro.record(tmp_path, {"remove": {"patterns": ["P5-9"], "not_applicable": ["P5"]}})
    retro.record(tmp_path, {"patterns": [{"id": "P1-1", "why": "unknown"}]})
    retro.report(tmp_path)
    retro.record(tmp_path, {"approval": {"status": "approved", "redactions": 0}})
    zipped = zipfile.ZipFile(retro.package(tmp_path, "Ada")["zip"])

    out = json.loads((tmp_path / "discovery.json").read_text())
    assert [p["id"] for p in out["patterns"]] == ["P1-1"] and out["not_applicable"] == {}, out
    assert "source" not in out["patterns"][0], "a why reset to unknown must not keep the old answer's source"
    for name, text in (
        ("discovery.json", (tmp_path / "discovery.json").read_text()),
        ("analysis-agents.md", agents.read_text()),
        ("zip", "".join(zipped.read(n).decode() for n in zipped.namelist())),
    ):
        assert "MISREAD-PATTERN" not in text and "RETRACTED-GOAL" not in text, f"{name} still holds a removed entry"
    with pytest.raises(AssertionError, match="removes only from"):
        retro.record(tmp_path, {"remove": {"pain_points": ["x"]}})


@pytest.mark.parametrize(
    ("remove", "match"),
    [
        ({"patterns": ["P1-9"]}, r"cannot remove \['P1-9'\] from patterns: no such entry"),
        (["patterns"], "remove is"),
        ({"patterns": "P1-1"}, "remove is"),
    ],
)
def test_record_refuses_a_bad_remove_without_writing(tmp_path: Path, remove: object, match: str):
    disc = retro.draft_discovery([], [], {}, ["o/r"], date(2026, 11, 1), date(2026, 11, 30), "UTC")
    (tmp_path / "discovery.json").write_text(json.dumps(disc))
    retro.record(tmp_path, {"patterns": [{"id": "P1-1", "goal": "P1", "pattern": "p", "evidence": [], "why": "w"}]})
    before = (tmp_path / "discovery.json").read_text()
    with pytest.raises(AssertionError, match=match):
        retro.record(tmp_path, {"remove": remove, "pain_points": ["x"]})
    assert (tmp_path / "discovery.json").read_text() == before, "a refused remove must write nothing"


def test_seed_reuses_an_old_runs_facet_only_where_the_session_still_ends_the_same(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(retro.pr_outcomes, "fetch", lambda *a, **k: [])
    root = Path(__file__).parent / "fixtures" / "sessions"
    span = (date(2025, 1, 1), date(2026, 12, 31), "UTC", ["example/widgets"])
    probe = retro.gather(*span, tmp_path / "probe", [root])
    rows = [json.loads(x) for x in (tmp_path / "probe" / "sessions.jsonl").read_text().splitlines()]
    ended = {r["session_id"]: r["ended_at"] for r in rows}
    old = tmp_path / "old"
    old.mkdir()
    old_rows = [{"session_id": "s0", "ended_at": ended["s0"]}, {"session_id": "s1", "ended_at": "2020-01-01T00:00:00Z"}]
    (old / "sessions.jsonl").write_text("".join(json.dumps(r) + "\n" for r in old_rows))
    assert probe["facets_cached"] == 0, probe
    refused = [{"session_id": s, "approach": "incremental"} for s in ended]
    (old / "facets.jsonl").write_text("".join(json.dumps(f) + "\n" for f in refused))
    unchecked = retro.gather(*span, tmp_path / "unchecked", [root], seed=old)
    assert (unchecked["facets_seeded"], unchecked["facets_cached"]) == (0, 0), "a facet the schema refuses is reread"
    facet = {
        "start": None,
        "cwd": None,
        "repo": None,
        "work_type": "feature",
        "approach": ["incremental"],
        "outcome": "fully_achieved",
        "human_turns": {},
        "friction": {},
        "summary": "s",
    }
    fractional = {**facet, "friction": {"review_rework": 1.0}}
    (old / "facets.jsonl").write_text("".join(json.dumps({"session_id": s, **fractional}) + "\n" for s in ended))
    lax = retro.gather(*span, tmp_path / "fractional", [root], seed=old)
    assert lax["facets_seeded"] == 0, "a 1.0 friction count is a float, not an integer, so the facet is reread"
    (old / "facets.jsonl").write_text("".join(json.dumps({"session_id": s, **facet}) + "\n" for s in ended))

    run = retro.gather(*span, tmp_path / "run", [root], seed=old)

    assert (run["facets_seeded"], run["facets_cached"]) == (1, 1), "only the unchanged session's facet is reused"
    batched = [s["session_id"] for s in json.loads(Path(run["batches"][0]["batch"]).read_text())]
    assert batched == ["s1"], batched
    cached = json.loads((tmp_path / "run" / "facets" / "cached.json").read_text())
    assert cached == [{"session_id": "s0", **facet, "approach_own_words": "unknown"}], cached
    again = retro.gather(*span, tmp_path / "again", [root])
    assert again["facets_cached"] == 1, "a seeded facet stays in the cache for later runs"


def test_a_merged_pr_with_no_linked_session_is_unknown_not_unplanned_even_with_a_ticket():
    def pr(ref: str, sids: list[str], planned_by: list[str], lines: int) -> dict:
        size = {"additions": lines, "deletions": 0}
        return {"ref": ref, "sessions": sids, "planned_by": planned_by, "size": size, "outcome": {"state": "MERGED"}}

    prs = [
        pr("o/r#1", ["a"], [], 10),
        pr("o/r#2", ["b"], [], 20),
        pr("o/r#3", [], ["ticket"], 1000),
        pr("o/r#4", ["gone"], ["ticket"], 1000),
    ]
    disc = {"prs": prs, "sessions": {"shipyard": {"level": "light"}}, "window": {"tz": "UTC"}}
    unplanned = {**_row("b", 1), "skills": {"slash": {}, "tool": {}}}
    # `gone` is out of the window; its in-window fork ran a planning skill but is linked to no PR
    fork = {**_row("f", 3), "forked_from": "gone"}
    goals = retro._goal_metrics([_row("a", 4), unplanned, fork], {}, disc)["goals"]
    p1 = goals["P1"]
    assert (p1["merged_prs_with_a_plan"], p1["merged_prs_planned_with_skill"]) == ("1/2", "1/2"), p1
    assert p1["merged_prs_unknown"] == 2, p1
    assert p1["median_changed_lines"] == {"planned": 10, "unplanned": 20}, "sessionless PRs are in neither median"
    assert p1["unknown_prs"] == ["o/r#3", "o/r#4"], "no transcript says how they were made"
    assert [r["ref"] for r in p1["unplanned_prs"]] == ["o/r#2"], p1["unplanned_prs"]
    assert goals["P5"]["median_human_turns_per_pr"] == 2.5, "sessionless PRs are not zero turns"


def test_no_per_pr_measure_counts_a_merged_pr_that_no_session_is_linked_to():
    """Every `per_pr` input reads None for a PR with no linked session, unless it is one of the PR's own outcomes."""
    measures = re.findall(r'"(\w+)": per_pr\(', inspect.getsource(retro._goal_metrics))
    assert len(measures) >= 6, measures
    prs = [
        {"ref": f"o/r#{n}", "sessions": sids, "planned_by": [], "size": {}, "outcome": {"state": "MERGED"}}
        for n, sids in ((1, []), (2, ["gone"]))
    ]
    disc = {"prs": prs, "sessions": {"shipyard": {"level": "light"}}, "window": {"tz": "UTC"}}
    goals = retro._goal_metrics([_row("a", 4)], {}, disc)["goals"]
    found = {k: v for g in goals.values() if isinstance(g, dict) for k, v in g.items() if k in measures}
    assert found == dict.fromkeys(measures), found


def test_comment_batches_drop_bot_overviews_and_reuse_an_earlier_runs_tag_by_id(tmp_path: Path):
    def comment(cid: str, body: str, kind: str = "person", path: str | None = "a.py") -> dict:
        return {"id": cid, "author": "rev", "author_kind": kind, "path": path, "body": body}

    comments = [comment("c1", "rename x"), comment("c2", "add a test"), comment("c3", "## Plan", "bot", None)]
    prs = [{"repo": "o/r", "number": 1, "author": "me", "comments": comments}]
    earlier = tmp_path / "old" / "comments"
    earlier.mkdir(parents=True)
    (earlier / "batch-o__r-001.json").write_text(json.dumps([{"id": "o/r#1/c1", "body": "rename x"}]))
    (earlier / "tags-o__r-001.json").write_text(json.dumps([{"id": "o/r#1/c1", "rule": "R1"}]))
    run = tmp_path / "run"
    (run / "comments").mkdir(parents=True)

    got = retro.write_comment_batches(prs, run / "comments", [tmp_path / "old"])

    assert got == {"batches": 1, "to_tag": 1, "reused": 1, "bot_overviews": 1}, got
    batch = json.loads((run / "comments" / "batch-o__r-001.json").read_text())
    assert [c["id"] for c in batch] == ["o/r#1/c2"], batch
    (run / "comments" / "rules-o__r.json").write_text("[]")
    (run / "discovery.json").write_text(json.dumps({"prs": [{"ref": "o/r#1", "outcome": {}}]}))
    assert retro.fold_tags(run) == {"tagged": 2, "prs_with_tags": 1}, "no rules tags the batch without an agent"
    hits = json.loads((run / "discovery.json").read_text())["prs"][0]["outcome"]["rules_hit"]
    assert hits == {"R1": 1, "no rule": 1}, hits


def test_gather_leaves_headless_sessions_out(tmp_path: Path):
    project = tmp_path / "projects" / "-x"
    project.mkdir(parents=True)
    for sid, entry in (("person", "cli"), ("probe", "sdk-cli"), ("agent", "sdk-ts")):
        rec = {"type": "user", "timestamp": "2026-11-20T01:00:00Z", "entrypoint": entry, "message": {"content": "hi"}}
        (project / f"{sid}.jsonl").write_text(json.dumps(rec) + "\n")
    got = retro.gather(date(2026, 11, 19), date(2026, 11, 21), "UTC", None, tmp_path / "out", [tmp_path / "projects"])
    assert (got["sessions"], got["headless_left_out"]) == (1, 2), got
    table = [json.loads(x)["session_id"] for x in (tmp_path / "out" / "sessions.jsonl").read_text().splitlines()]
    assert table == ["person"], "analyze rereads the table, so a PR trailer naming a headless run must not readmit it"
    again = retro.gather(date(2026, 11, 19), date(2026, 11, 21), "UTC", None, tmp_path / "out", [tmp_path / "projects"])
    assert again["headless_left_out"] == 2, "a reused table keeps its headless count"


def test_record_merges_patterns_by_id_stamps_approval_and_refuses_what_the_schema_does(tmp_path: Path):
    disc = retro.draft_discovery([], [], {}, ["o/r"], date(2026, 11, 1), date(2026, 11, 30), "UTC")
    disc["patterns"] = [{"id": "P1-1", "goal": "P1", "pattern": "p", "evidence": ["s:L1"], "why": "unknown"}]
    (tmp_path / "discovery.json").write_text(json.dumps(disc))
    answer = {"id": "P1-1", "why": "no time", "source": "own_words"}

    retro.record(tmp_path, {"patterns": [answer], "approval": {"status": "approved", "redactions": 0}})

    out = json.loads((tmp_path / "discovery.json").read_text())
    assert out["patterns"] == [{**disc["patterns"][0], **answer}], out["patterns"]
    assert out["approval"]["approved_at"], "an approval is stamped when it is given"
    retro.record(tmp_path, {"control": [], "pain_points": [{"what": "x", "evidence": [], "source": "interview"}]})
    left = json.loads((tmp_path / "discovery.json").read_text())["unknown"]
    assert left == ["analysis", "vision_closeness", "shipyard_usage"], f"answered fields must leave unknown: {left}"
    with pytest.raises(retro.jsonschema.ValidationError):
        retro.record(tmp_path, {"vision_closeness": {"rating": "nearly", "why": "x"}})
    with pytest.raises(AssertionError, match="does not write"):
        retro.record(tmp_path, {"prs": []})
    assert json.loads((tmp_path / "discovery.json").read_text())["vision_closeness"]["rating"] == "unknown"


def test_record_keeps_an_unanswered_field_unknown_and_takes_an_explicit_empty_answer(tmp_path: Path):
    disc = retro.draft_discovery([], [], {}, ["o/r"], date(2026, 11, 1), date(2026, 11, 30), "UTC")
    disc["patterns"] = [{"id": "P1-1", "goal": "P1", "pattern": "p", "evidence": ["s:L1"], "why": "no time"}]
    (tmp_path / "discovery.json").write_text(json.dumps(disc))

    def unknown() -> list[str]:
        return json.loads((tmp_path / "discovery.json").read_text())["unknown"]

    retro.record(tmp_path, {"vision_closeness": {"rating": "unknown", "why": "unknown"}})
    assert "vision_closeness" in unknown() and "patterns[].why" not in unknown(), unknown()
    retro.record(
        tmp_path, {"patterns": [{"id": "P2-1", "goal": "P2", "pattern": "q", "evidence": [], "why": "unknown"}]}
    )
    assert "patterns[].why" in unknown(), "a new unanswered pattern must put its why back on the list"
    retro.record(tmp_path, {"pain_points": []})
    assert "pain_points" not in unknown(), "an explicit empty answer is an answer"
    retro.record(tmp_path, {"vision_closeness": {"rating": "close", "why": "x"}})
    assert unknown() == ["analysis", "patterns[].why", "shipyard_usage", "control"], unknown()


def test_gate_round_cost_groups_by_round_repo_and_path_and_prices_per_accepted_breaking_finding():
    prices = {
        "models": {"m": {"input": 1e6, "output": 0, "cache_read": 0}},
        "cache_write_multipliers": {"5m": 1, "1h": 1},
    }
    found = [{"disposition": "accepted", "impact": "breaking", "source": "gate", "kind": "spec_gap"}]
    rows = [
        {
            "session_id": "a",
            "cwd": None,
            "gate_dispatches": [{"rounds": [{"round": 1, "findings": found}], "tokens": {"m": {"input_tokens": 3}}}],
        },
        {
            "session_id": "b",
            "cwd": None,
            "gate_dispatches": [{"rounds": [{"round": 5, "findings": []}], "tokens": {"m": {"input_tokens": 2}}}],
        },
    ]
    prs = [{"repo": "o/r", "sessions": ["a"], "approach_marker": "doit"}]
    out = retro._gate_round_costs(rows, prs, prices)
    assert out["by_round"]["1"]["usd_per_accepted_breaking"] == 3.0 and out["by_round"]["4+"]["accepted_breaking"] == 0
    assert out["by_path"]["doit"]["dispatches"] == 1 and out["by_path"]["unknown"]["usd"] == 2.0
    assert out["by_repo"]["o/r"]["evidence"] == ["a"] and out["accepted_by_kind"] == {"spec_gap": 1}
    late = [{"rounds": [{"round": 1, "findings": []}], "tokens": {"m": {"input_tokens": 1}}}]
    late.append({"rounds": [{"round": 1, "findings": found}, {"round": 2, "findings": []}], "tokens": {}})
    by_round = retro._gate_round_costs([{"session_id": "c", "cwd": None, "gate_dispatches": late}], [], prices)[
        "by_round"
    ]
    assert (by_round["1"]["accepted_breaking"], by_round["1"]["rounds_with_breaking"]) == (1, 1), by_round
    assert (by_round["2"]["accepted_breaking"], by_round["2"]["dispatches"]) == (0, 1), by_round


def test_a_gate_round_counts_a_serious_finding_a_wrong_instruction_and_an_older_breaking_one_as_breaking():
    words = ("serious", "wrong-instruction", "breaking", "non-breaking")
    found = [{"disposition": "accepted", "impact": word, "source": "gate"} for word in words]
    found.append({"disposition": "rejected", "impact": "serious", "source": "gate"})
    rounds = [{"round": 1, "findings": found}, {"round": 2, "findings": found[3:]}]
    rows = [{"session_id": "a", "cwd": None, "gate_dispatches": [{"rounds": rounds, "tokens": {}}]}]
    out = retro._gate_round_costs(rows, [], UNIT_PRICES)
    counts = {n: (b["accepted_breaking"], b["rounds_with_breaking"]) for n, b in out["by_round"].items()}
    assert counts == {"1": (3, 1), "2": (0, 0)}
    assert out["by_path"]["unknown"]["accepted_breaking"] == 3 and out["accepted_breaking_by_source"] == {"gate": 3}


def test_a_verdict_no_worker_logged_is_its_own_round_and_work_after_the_last_round_is_closing():
    prices = {"models": {"m": {"input": 1e6, "output": 0, "cache_read": 0}}}
    prices["cache_write_multipliers"] = {"5m": 1, "1h": 1}

    def d(tokens: int, verdicts: list[str], rounds: list[dict] | None = None) -> dict:
        return {"rounds": rounds or [], "verdicts": verdicts, "tokens": {"m": {"input_tokens": tokens}}}

    logged = [{"round": 1, "findings": []}]
    rows = [{"session_id": "a", "cwd": None, "gate_dispatches": [d(1, [], logged), d(2, []), d(4, ["s2"]), d(8, [])]}]
    out = retro._gate_round_costs(rows, [], prices)["by_round"]
    assert out["2"] == {**out["2"], "dispatches": 1, "usd": 6.0, "unlogged": 1}, out
    assert out["closing"]["usd"] == 8.0 and out["1"]["unlogged"] == 0, out


def test_a_dispatch_below_the_shipped_default_is_counted_with_its_pr_outcome():
    rows = [
        {
            "session_id": "a",
            "dispatch_bindings": [{"agent": "sy:gate", "model": "sonnet", "effort": "max", "count": 2}],
        },
        {"session_id": "b", "dispatch_bindings": [{"agent": "sy:gate", "model": None, "effort": "medium", "count": 1}]},
        {"session_id": "c", "dispatch_bindings": [{"agent": "Explore", "model": "haiku", "effort": "low", "count": 1}]},
    ]
    prs = [{"sessions": ["a"], "outcome": {"state": "MERGED"}}]
    out = retro._below_default(rows, prs)
    assert out == {
        "gate": {
            "dispatches": 3,
            "fields": ["effort", "model"],
            "sessions": ["a", "b"],
            "pr_outcomes": {"MERGED": 1, "no PR": 1},
        }
    }, out


def test_a_binding_the_guard_filled_in_below_the_shipped_default_is_counted():
    rows = [{"session_id": "a", "dispatch_bindings": [{"agent": "sy:gate", "model": None, "effort": None, "count": 1}]}]
    fills = {"a": [{"agent": "sy:gate", "model": None, "effort": "low", "count": 1}]}
    assert retro._below_default(rows, [], fills) == {
        "gate": {"dispatches": 1, "fields": ["effort"], "sessions": ["a"], "pr_outcomes": {"no PR": 1}}
    }


def test_a_chosen_plan_review_effort_is_reported_by_workflow_and_not_as_below_default():
    def row(sid: str, skill: str, agent: str, effort: str | None) -> dict:
        bindings = [{"agent": agent, "model": None, "effort": effort, "count": 1}]
        return {"session_id": sid, "skills": {"slash": {skill: 1}}, "dispatch_bindings": bindings}

    rows = [
        row("a", "sy:doit", "sy:spec-gate", "low"),
        row("b", "sy:doit", "sy:spec-gate", "low"),
        row("c", "sy:spec", "sy:debater", None),
        row("d", "sy:ship", "sy:gate", "high"),
    ]
    prs = [{"sessions": ["a"], "outcome": {"state": "MERGED"}}]
    assert retro._below_default(rows, prs) == {}
    low = {"dispatches": 2, "sessions": ["a", "b"], "pr_outcomes": {"MERGED": 1, "no PR": 1}}
    unset = {"dispatches": 1, "sessions": ["c"], "pr_outcomes": {"no PR": 1}}
    assert retro._review_efforts(rows, prs) == {
        "doit": {"spec-gate": {"low": low}},
        "spec": {"debater": {"unset": unset}},
    }
    filled = {"a": [{"agent": "sy:spec-gate", "model": None, "effort": "low", "count": 1}]}
    assert "spec-gate" in retro._below_default(rows, prs, filled), "a lowered binding still counts"


def test_a_long_context_model_prices_only_from_its_exact_long_row():
    prices = {"models": {"m": {"input": 1.0}, "long:m": {"input": 2.0}}}
    assert retro._price("long:m", prices, {}) == {"input": 2.0}
    with pytest.raises(ValueError, match="long:m-1 has no exact entry"):
        retro._price("long:m-1", prices, {})
    assert retro._price("long:claude-haiku-5-5", retro._prices(), {}), "the shipped table prices the long Haiku tier"


def test_an_idle_rewrite_priced_from_a_row_without_input_raises_and_an_unpriced_model_costs_nothing():
    row = {"session_id": "a", "cache": {"gt_5m": {"write_tokens": {"m": {"5m": 1}}}}}
    prices = {"models": {"m": {"output": 1.0, "cache_read": 1.0}}, "cache_write_multipliers": {"5m": 1, "1h": 1}}
    with pytest.raises(KeyError, match="input"):
        retro.session_costs([row], prices)
    unpriced = {"session_id": "b", "cache": {"gt_5m": {"write_tokens": {"<synthetic>": {"5m": 1}}}}}
    assert retro.session_costs([unpriced], prices)["idle_rewrite_usd"] == {"gt_5m": 0}


def test_cache_breaks_are_priced_as_writes_per_skill_and_summed_with_their_causes():
    prices = {"models": {"m": {"input": 2.0}}, "cache_write_multipliers": {"5m": 1.25, "1h": 2.0}}

    def row(sid: str, skill: str, n: int) -> dict:
        breaks = {"count": 1, "causes": {"prefix_changed": 1}, "write_tokens": {skill: {"m": {"5m": n, "1h": n}}}}
        return {"session_id": sid, "cache": {"breaks": breaks}}

    cut = retro.session_costs([row("a", "sy:ship", 1_000_000), row("b", "sy:spec", 400_000)], prices)["cache_breaks"]
    assert cut == {
        "count": 2,
        "causes": {"prefix_changed": 2},
        "usd": pytest.approx(6.5 + 2.6),
        "by_skill_usd": {"sy:ship": 6.5, "sy:spec": 2.6},
    }


def test_adding_projects_to_a_gathered_out_needs_a_new_out(tmp_path: Path):
    root = Path(__file__).parent / "fixtures" / "sessions"
    extra = tmp_path / "projects"
    extra.mkdir()
    span = (date(2025, 1, 1), date(2026, 12, 31), "UTC", None)
    retro.gather(*span, tmp_path / "run", [root])
    with pytest.raises(ValueError, match="another projects than this call's: pass retro_gather a new `out`"):
        retro.gather(*span, tmp_path / "run", [root, extra])
    assert retro.gather(*span, tmp_path / "run2", [root, extra])["sessions"] == 2


def test_gather_counts_sessions_the_collectors_could_not_read_in_full(tmp_path: Path):
    project = tmp_path / "projects" / "-x"
    project.mkdir(parents=True)
    rec = json.dumps({"type": "user", "timestamp": "2026-11-20T01:00:00Z", "message": {"content": "hi"}})
    (project / "clean.jsonl").write_text(rec + "\n")
    (project / "torn.jsonl").write_text(rec + "\n{torn\n" + rec + "\n")
    got = retro.gather(date(2026, 11, 19), date(2026, 11, 21), "UTC", None, tmp_path / "out", [tmp_path / "projects"])
    assert (got["sessions"], got["warned_sessions"]) == (2, 1), got


def test_draft_discovery_carries_each_prs_truncated_connections_and_counts_them():
    def pr(n: int, truncated: list[str]) -> dict:
        created = f"2026-11-0{n}T00:00:00Z"
        size = {"additions": 1, "deletions": 0, "changed_files": 1}
        return {"repo": "o/r", "number": n, "created_at": created, "state": "MERGED", "truncated": truncated, **size}

    disc = retro.draft_discovery(
        [], [pr(1, ["commits"]), pr(2, [])], {}, ["o/r"], date(2026, 11, 1), date(2026, 11, 30), "UTC"
    )
    assert [p["outcome"]["truncated"] for p in disc["prs"]] == [["commits"], []], disc["prs"]
    assert [p["created_at"][:10] for p in disc["prs"]] == ["2026-11-01", "2026-11-02"]
    assert disc["sessions"]["prs_truncated"] == 1
    disc["sessions"]["headless_left_out"] = 0
    schema = retro._read_json(retro.SCHEMA)
    assert retro_collate._undeclared(disc, schema, schema) == [], "every field the writer emits is declared"
    assert [e.message for e in retro._STRICT_VALIDATOR(schema).iter_errors(disc)] == []


def test_weekly_buckets_by_the_local_week_of_the_window_tz():
    row = {**_row("a", 1), "ended_at": "2026-11-29T22:30:00Z"}
    facets = {"a": {"outcome": "fully_achieved"}}
    assert [w["week"] for w in retro._weekly([row], facets, "Australia/Brisbane")] == ["2026-11-30"], (
        "08:30 AEST Monday"
    )
    assert [w["week"] for w in retro._weekly([row], facets, "UTC")] == ["2026-11-23"], "22:30 UTC Sunday"


def test_a_dispatch_repeating_a_recorded_round_adds_to_it_without_opening_another():
    breaking = [{"disposition": "accepted", "impact": "breaking"}]

    def d(tokens: int, n: int, verdicts: list[str], findings: list[dict]) -> dict:
        return {
            "rounds": [{"round": n, "findings": findings}],
            "verdicts": verdicts,
            "tokens": {"m": {"input_tokens": tokens}},
        }

    rows = [
        {
            "session_id": "a",
            "cwd": None,
            "gate_dispatches": [d(1, 1, ["s1"], breaking), d(2, 1, [], breaking), d(4, 2, ["s2"], [])],
        }
    ]
    out = retro._gate_round_costs(rows, [], UNIT_PRICES)
    assert out["dispatches"] == 2, out
    first = out["by_round"]["1"]
    assert (first["dispatches"], first["usd"], first["accepted_breaking"], first["rounds_with_breaking"]) == (
        1,
        3.0,
        2,
        1,
    )
    assert out["by_round"]["2"]["usd"] == 4.0, out["by_round"]


def _pr_row(n: int, **extra: object) -> dict:
    files = [
        {"path": "src/a.py", "additions": 10, "deletions": 2},
        {"path": "gen/b.py", "additions": 50, "deletions": 0},
        {"path": "pixi.lock", "additions": 300, "deletions": 100},
    ]
    row = {"repo": "acme/widgets", "number": n, "created_at": f"2026-11-0{n}T00:00:00Z", "state": "MERGED"}
    return {**row, "truncated": [], "additions": 362, "deletions": 102, "changed_files": 3, "files": files, **extra}


def test_draft_discovery_v3_names_how_each_pr_was_planned_and_sizes_it_without_generated_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    clone = tmp_path / "widgets"
    (clone / "src").mkdir(parents=True)
    git = ["git", "-C", str(clone)]
    retro.subprocess.run([*git, "init", "-q"], check=True)
    retro.subprocess.run([*git, "remote", "add", "origin", "https://example.com/acme/widgets.git"], check=True)
    (clone / ".gitattributes").write_text("gen/** linguist-generated\n")
    retro.subprocess.run([*git, "add", "-A"], check=True)
    ident = ["-c", "user.name=t", "-c", "user.email=t@t"]
    retro.subprocess.run([*git, *ident, "commit", "-qm", "base"], check=True)
    retro._remote_slug.cache_clear()
    measured = {"agents": {"spawned": {}}, "tool_errors": {}, "warnings": 0, "usage": {"warnings": []}}
    called = {
        "tool_calls": {"Bash": 40, "mcp__sy__get-issue": 8, "mcp__plugin_sy_sy__scratch_dir": 2},
        "tool_errors": {"Bash": 1, "mcp__sy__get-issue": 1},
        "agent_calls": {"main": {"calls": 50, "errors": 2, "hook_blocked": 1}},
    }
    planner = {**_row("a", 1), **measured, **called, "cwd": str(clone / "src"), "forked_from": None}
    fork = {**_row("f", 1), **measured, "skills": {"slash": {}, "tool": {}}, "cwd": None, "forked_from": "a"}
    prs = [
        _pr_row(1, issue_keys=["ABC-1"], doc_links=[], approach_marker=None),
        _pr_row(2, issue_keys=[], doc_links=["https://example.com/wiki/x"], approach_marker="ship"),
        _pr_row(3, issue_keys=[], doc_links=[], approach_marker=None),
    ]
    links = {"acme/widgets#1": {"a": ["branch"]}, "acme/widgets#3": {"f": ["branch"]}}
    window = (date(2026, 11, 1), date(2026, 11, 30), "UTC")

    disc = retro.draft_discovery([planner, fork], prs, links, ["acme/widgets"], *window)

    assert disc["schema"] == "shipyard.discovery.v3" and disc["shipyard_version"], disc["shipyard_version"]
    assert (disc["sessions"]["chats"], disc["sessions"]["forks"]) == (1, {"f": "a"}), disc["sessions"]
    assert [p["planned_by"] for p in disc["prs"]] == [["ticket", "skill"], ["doc", "marker"], ["skill"]], (
        "#3 links only fork f, whose parent a ran the planning skill"
    )
    assert disc["sessions"]["tool_error_rates"] == {
        "sy": {"calls": 10, "errors": 1, "per_1000": 100.0},
        "other": {"calls": 40, "errors": 1, "per_1000": 25.0},
    }, disc["sessions"]
    assert disc["sessions"]["agent_calls"] == called["agent_calls"], "a row from before the count adds none"
    size = disc["prs"][0]["size"]
    assert (size["code_lines"], size["generated_files"], size["generated_rule"]) == (12, 2, "attributes"), size
    uncalled = retro.draft_discovery([fork], prs[:1], {}, ["acme/widgets"], *window)
    assert uncalled["sessions"]["tool_error_rates"]["sy"]["per_1000"] is None, "no calls is no rate, not zero"
    names_only = uncalled["prs"][0]["size"]
    assert (names_only["code_lines"], names_only["generated_rule"]) == (62, "names"), "no clone: SKIP globs only"
    (tmp_path / "run").mkdir()
    (tmp_path / "run" / "discovery.json").write_text(json.dumps(disc))
    retro.record(tmp_path / "run", {"control": []})
    p1 = retro._goal_metrics([planner, fork], {}, disc)["goals"]["P1"]
    assert (p1["merged_prs_with_a_plan"], p1["merged_prs_planned_with_skill"]) == ("2/2", "2/2"), (
        "#3 is planned through its fork's parent; #2 has no linked session, so it is outside both denominators"
    )
    p5 = retro._goal_metrics([planner, fork], {}, {**disc, "prs": disc["prs"][2:]})["goals"]["P5"]
    assert p5["median_human_turns_per_pr"] == 2, "#3's chat holds a's turn and f's, once each"
    assert p1["median_changed_lines"]["planned"] == 12, "size excludes generated files"


def test_code_size_falls_back_to_names_below_git_2_40_and_is_absent_when_files_are_cut(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    def no_source_flag(*a: object, **k: object) -> set[str]:
        raise retro.subprocess.CalledProcessError(129, ["git", "check-attr", "--source"])

    monkeypatch.setattr(retro, "_clone", lambda repo, rows: tmp_path)
    monkeypatch.setattr(retro.review_bundle, "generated_paths", no_source_flag)
    monkeypatch.setattr(retro, "_git_reads_commit_attributes", lambda: False)
    window = (date(2026, 11, 1), date(2026, 11, 30), "UTC")
    prs = [_pr_row(1), _pr_row(2, truncated=["files"])]

    sizes = [p["size"] for p in retro.draft_discovery([], prs, {}, ["acme/widgets"], *window)["prs"]]

    assert (sizes[0]["code_lines"], sizes[0]["generated_rule"]) == (62, "names"), sizes[0]
    assert "code_lines" not in sizes[1], "a cut file list would undercount the PR"


def test_seed_reuses_no_facet_whose_session_now_forks_from_another(tmp_path: Path):
    ended = "2026-11-04T10:00:00Z"
    (tmp_path / "sessions.jsonl").write_text(
        "".join(json.dumps({"session_id": s, "ended_at": ended}) + "\n" for s in ("plain", "fork"))
    )
    facet = {
        "start": None,
        "cwd": None,
        "repo": None,
        "work_type": "feature",
        "approach": ["incremental"],
        "outcome": "fully_achieved",
        "human_turns": {},
        "friction": {},
        "summary": "s",
    }
    (tmp_path / "facets.jsonl").write_text(
        "".join(json.dumps({"session_id": s, **facet}) + "\n" for s in ("plain", "fork"))
    )
    rows = [
        {"session_id": "plain", "ended_at": ended, "forked_from": None},
        {"session_id": "fork", "ended_at": ended, "forked_from": "plain"},
    ]
    keys: dict = {r["session_id"]: {"size": 1} for r in rows}
    cache: dict = {}
    schema = retro._read_json(retro.SCHEMA)["$defs"]["facet"]

    added = retro._seed_cache(tmp_path, rows, keys, cache, tmp_path / "cache.jsonl", schema)

    assert (added, list(cache)) == (1, ["plain"]), "the seed read the fork's copied history as its own"


def test_a_fork_of_a_fork_leaves_out_every_ancestors_history_and_counts_one_chat(tmp_path: Path):
    project = tmp_path / "projects" / "-work"
    project.mkdir(parents=True)

    def rec(uuid: str, ts: str, text: str) -> str:
        message = {"role": "user", "content": text}
        return json.dumps({"type": "user", "uuid": uuid, "timestamp": f"2026-11-04T{ts}Z", "message": message})

    root = [rec("a1", "10:00:00", "root question"), rec("a2", "10:01:00", "root follow-up")]
    middle = [*root, rec("b1", "11:00:00", "middle question")]
    (project / "a.jsonl").write_text("\n".join(root) + "\n")
    (project / "b.jsonl").write_text("\n".join(middle) + "\n")
    (project / "c.jsonl").write_text("\n".join([*middle, rec("c1", "12:00:00", "leaf question")]) + "\n")
    rows = retro.sessions.collect([tmp_path / "projects"])

    retro.write_digests(rows, tmp_path / "out")

    header, body = (tmp_path / "out" / "digests" / "c.txt").read_text().split("\n", 1)
    assert header.startswith("FORKED FROM a, b:"), header
    assert "leaf question" in body and "root" not in body and "middle" not in body, body
    assert retro._chats(rows) == 1, [(r["session_id"], r["forked_from"]) for r in rows]


@pytest.mark.parametrize(
    ("tokens", "interventions", "counts"),
    [({"sy:ship": {}}, {}, True), ({"review": {}}, {"review": {"user_turns": 1}}, False), ({}, {}, False)],
    ids=["own requests under it", "own records under another skill", "no own records"],
)
def test_a_fork_counts_as_shipyard_only_when_it_continued_the_sy_skill_it_inherited(tokens, interventions, counts):
    fork = {
        "skills": {"slash": {}, "tool": {}},
        "inherited_skill": "sy:ship",
        "tokens": {"main": {}, "subagents": {}, "by_skill": tokens, "by_agent_type": {}},
        "by_skill": interventions,
    }
    assert retro._ran_shipyard(fork) is counts, fork


def test_signals_read_a_fork_that_continues_a_sy_skill_without_its_copied_history(tmp_path: Path):
    def rec(uuid: str, kind: str, at: str, content: object) -> dict:
        return {
            "type": kind,
            "uuid": uuid,
            "timestamp": f"2026-11-0{at}Z",
            "cwd": "/w",
            "message": {"content": content},
        }

    ship = [{"type": "tool_use", "id": "s", "name": "Skill", "input": {"skill": "sy:ship"}}]
    blocked = [{"type": "tool_result", "tool_use_id": "b", "content": f"{sessions.HOOK_BLOCK} no", "is_error": True}]
    history = [
        rec("p1", "assistant", "1T10:00:00", ship),
        rec("p2", "assistant", "1T10:00:01", [{"type": "tool_use", "id": "b", "name": "Bash", "input": {}}]),
        rec("p3", "user", "1T10:00:02", blocked),
    ]
    project = tmp_path / "projects" / "-w"
    project.mkdir(parents=True)
    for sid, records in (("parent", history), ("fork", [*history, rec("f1", "user", "2T09:00:00", "go on")])):
        (project / f"{sid}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records))
    rows = sessions.collect([tmp_path / "projects"])
    out = tmp_path / "out"
    (out / "digests").mkdir(parents=True)
    for r in rows:
        (out / "digests" / f"{r['session_id']}.txt").write_text("d")
    (out / "sessions.jsonl").write_text(
        "".join(json.dumps({**r, "projects_root": str(project.parent)}) + "\n" for r in rows)
    )
    (out / "discovery.json").write_text(json.dumps({"sessions": {"shipyard": {"level": "light"}}}))
    feedback = retro.shipyard_signals(out)
    assert feedback is not None
    per = feedback["signals"]["sessions"]
    assert [(s["session"], s["hook_blocks"]) for s in per] == [("parent", 1), ("fork", 0)], per


def test_a_session_linked_to_four_prs_gives_each_a_quarter_of_its_worker_returns_and_unknown_rounds_are_left_out():
    prs = [
        {"ref": f"o/r#{n}", "sessions": ["a"], "approach_marker": path, "outcome": {"review_rounds": rounds}}
        for n, path, rounds in ((1, "spec", 4), (2, "spec", None), (3, "doit", None))
    ]
    row = {"a": {"worker_returns": {"needs_decision": 2}}}
    paths = retro._plan_paths(prs, row, set(), Counter({"a": 4}))["paths"]
    assert {k: (v["needs_decision"], v["median_review_rounds"]) for k, v in paths.items()} == {
        "spec": (1, 4),
        "doit": (0.5, None),
    }, "the fourth PR is not merged and keeps its share"


def test_returns_from_before_the_outcome_field_read_as_unknown_never_as_zero():
    prs = [
        {"ref": f"o/r#{n}", "sessions": [sid], "approach_marker": path, "outcome": {"state": "MERGED"}}
        for n, sid, path in ((1, "old", "spec"), (2, "old2", "doit"), (3, "new", "doit"))
    ]
    old = {"worker_returns": {"not_recorded": 2}}
    rows = {"old": old, "old2": old, "new": {"worker_returns": {"done": 2, "bail_to_spec": 1}}}
    paths = retro._plan_paths(prs, rows, set(), Counter(list(rows)))["paths"]
    got = {k: (v["needs_decision"], v["bail_to_spec"], v["returns_not_recorded"]) for k, v in paths.items()}
    assert got == {"spec": (None, None, 2), "doit": (0, 1, 2)}, got


def test_merged_prs_split_by_the_version_their_ship_sessions_ran(monkeypatch: pytest.MonkeyPatch):
    def row(sid: str, skill: str, *versions: str) -> dict:
        ran = [{"version": v, "sha": None, "dirty": None} for v in versions]
        agents = {"spawned": {"sy:hunt": 81 if sid == "resumed" else 80}}
        return {**_row(sid, 2), "skills": {"slash": {skill: 1}, "tool": {}}, "plugin_versions": ran, "agents": agents}

    rows = [
        row("spec", "sy:spec", "1.56.0"),
        row("ship", "sy:ship", "1.57.0"),
        row("resumed", "sy:ship", "1.57.0", "1.58.0"),
        row("old", "sy:ship"),
        row("other", "simplify"),
    ]
    links = {1: ["spec", "ship"], 2: ["resumed"], 3: ["old"], 4: ["other"], 5: ["ship"], 6: ["gone"]}
    prs = [
        {
            "ref": f"o/r#{n}",
            "sessions": sids,
            "size": {},
            "tokens": {"usd_estimate": 10.0 * n},
            "outcome": {"state": "MERGED", "review_rounds": n},
        }
        for n, sids in links.items()
    ]
    disc = {"prs": prs, "sessions": {"shipyard": {"level": "light"}}, "window": {"tz": "UTC"}}
    monkeypatch.setattr(retro.config, "get", {"limits.dispatch_warning": 80}.get)
    monkeypatch.setattr(retro.config, "dispatch_fills", lambda: ({}, 0))
    goals = retro._goal_metrics(rows, {}, disc)["goals"]
    assert goals["T3"]["unusual_dispatch_counts"]["sessions"] == {"resumed": 81}, "above the warning, never at it"
    split = goals["T1"]["by_plugin_version"]["versions"]
    got = {v: (g["evidence"], g["median_review_rounds"], g["median_cost_usd"]) for v, g in split.items()}
    assert got == {
        "1.57.0": (["o/r#1", "o/r#5"], 3, 30.0),
        "1.57.0, 1.58.0": (["o/r#2"], 2, 20.0),
        "unknown": (["o/r#3", "o/r#6"], 4.5, 45.0),
        "no shipyard": (["o/r#4"], 4, 40.0),
    }, got


def test_analyze_writes_each_prs_versions_and_measures_and_every_new_key_is_declared(tmp_path: Path):
    """Session `both` shipped two PRs; `again` resumed the same state file; `lost` has a round no worker logged."""

    def gate(*rounds: tuple[str | None, int | None], verdict: str = "") -> dict:
        logged = [{"state": state, "round": n, "findings": []} for state, n in rounds]
        return {"rounds": logged, "verdicts": [verdict] if verdict else [], "tokens": {}}

    def row(sid: str, skill: str, gates: list[dict], **extra: object) -> dict:
        ran = {"version": "1.60.0", "sha": None, "dirty": None}
        base = {**_row(sid, 4), "skills": {"slash": {skill: 1}, "tool": {}}, "plugin_versions": [ran]}
        where = {"project_dir": "-w", "projects_root": str(tmp_path / "projects"), "cwd": None}
        day = f"2026-11-0{1 + len(rows)}"
        dates = {"started_at": f"{day}T09:00:00+00:00", "ended_at": f"{day}T10:00:00Z"}
        return {**base, **where, **dates, "gate_dispatches": gates, "agents": {"spawned": {"sy:hunt": 3}}, **extra}

    rows: list[dict] = []
    both = [gate(("/s", 1), verdict="c1"), gate(("/s", 1), ("/s", 2), verdict="c2")]
    returned = {"done": 2, "needs_decision": 1}
    rows.append(row("both", "sy:ship", both, illegal_transitions=3, worker_returns=returned))
    checkout = [{"version": "1.61.0", "sha": "1a2b3c4d", "dirty": False}]
    rows.append(row("again", "sy:ship", [gate(("/s", 2), ("/s", 3))], plugin_versions=checkout, worker_returns={}))
    rows.append(row("lost", "sy:ship", [gate((None, 1)), gate(verdict="c9")], worker_returns={"not_recorded": 1}))
    rows.append(row("bare", "sy:doit", [], plugin_versions=[]))
    rows.append(row("other", "simplify", []))
    links = {1: ["both"], 2: ["both", "again"], 3: ["lost"], 4: ["bare"], 5: ["other"], 6: []}
    prs = [
        {
            "ref": f"o/r#{n}",
            "sessions": sids,
            "size": {},
            "tokens": None,
            "outcome": {"state": "MERGED", "review_rounds": 1},
            "approach": "unknown",
        }
        for n, sids in links.items()
    ]
    window = {"since": "2026-11-01", "until": "2026-11-30", "tz": "UTC"}
    disc = {"prs": prs, "sessions": {"shipyard": {"level": "light"}}, "unknown": [], "window": window}
    (tmp_path / "discovery.json").write_text(json.dumps(disc))
    (tmp_path / "sessions.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (tmp_path / "sessions.meta.json").write_text(json.dumps({"key": {"version": retro.SESSION_TABLE_VERSION}}))
    (tmp_path / retro.LOCAL_FACETS).write_text("")
    (tmp_path / "digests").mkdir()
    (tmp_path / "projects" / "-w").mkdir(parents=True)
    for r in rows:
        (tmp_path / "digests" / f"{r['session_id']}.txt").write_text("d")
        (tmp_path / "projects" / "-w" / f"{r['session_id']}.jsonl").write_text("")

    retro.analyze(tmp_path)

    out = json.loads((tmp_path / "discovery.json").read_text())
    got = {
        p["ref"]: (p["shipyard_versions"], *(p["measures"][k] for k in retro.SHARED_PR_MEASURES)) for p in out["prs"]
    }
    assert got == {
        "o/r#1": (["1.60.0"], 2, 1.5, 1, 1.5, 0.5, 0),
        "o/r#2": (["1.60.0", "1.61.0+1a2b3c4d"], 6, 4.5, 2.5, 1.5, 0.5, 0),
        "o/r#3": (["1.60.0"], 4, 3, None, None, None, None),
        "o/r#4": (["unknown"], 4, 3, None, None, None, None),
        "o/r#5": ([], 4, 3, None, None, None, None),
        "o/r#6": (["unknown"], None, None, None, None, None, None),
    }, got
    assert [p["worked_until"] for p in out["prs"]] == [
        *(f"2026-11-0{day}T10:00:00Z" for day in (1, 2, 3, 4, 5)),
        None,
    ], "the later of two sessions, and none for a PR no session is linked to"
    signals = out["shipyard_feedback"]["signals"]["sessions"]
    assert [(s["session"], s["started_at"][:10], s["shipyard_versions"]) for s in signals] == [
        ("both", "2026-11-01", ["1.60.0"]),
        ("again", "2026-11-02", ["1.61.0+1a2b3c4d"]),
        ("lost", "2026-11-03", ["1.60.0"]),
        ("bare", "2026-11-04", ["unknown"]),
    ], signals
    schema = retro._read_json(retro.SCHEMA)
    shared = {"prs": out["prs"], "shipyard_feedback": out["shipyard_feedback"]}
    assert retro_collate._undeclared(shared, schema, schema) == [], "every field the writer emits is declared"


def test_a_pr_was_worked_on_until_the_last_session_of_its_linked_chats_ended():
    """`fork` continued the chat of `a`, and `b` is another chat. The latest instant is not the latest text."""
    ends = {"a": "2026-11-04T10:00:00Z", "fork": "2026-11-05T01:00:00+00:00", "b": "2026-11-09T10:00:00Z"}
    by_sid = {s: {**_row(s, 1), "ended_at": at} for s, at in ends.items()}
    by_sid["fork"]["forked_from"] = "a"
    by_sid["early"] = {**_row("early", 1), "ended_at": "2026-11-05T02:00:00+05:00", "forked_from": "a"}
    assert retro._worked_until({"sessions": ["a", "gone"]}, by_sid) == ends["fork"]


def test_gate_rounds_ignore_a_dispatch_that_reviewed_nothing_but_not_an_unlogged_verdict():
    def dispatch(*rounds: int, verdict: str = "") -> dict:
        logged = [{"state": "/s", "round": n, "findings": []} for n in rounds]
        return {"rounds": logged, "verdicts": [verdict] if verdict else [], "tokens": {}}

    dispatches = {"logged": [dispatch(1, 2, verdict="c1")], "closing": [dispatch()], "lost": [dispatch(verdict="c2")]}
    by_sid = {s: {**_row(s, 1), "gate_dispatches": d} for s, d in dispatches.items()}

    def rounds(*sids: str) -> float | None:
        return retro._pr_numbers([{"ref": "o/r#1", "sessions": list(sids)}], by_sid)["o/r#1"]["gate_rounds"]

    assert [rounds("logged", "closing"), rounds("closing"), rounds("logged", "lost")] == [2, None, None]
