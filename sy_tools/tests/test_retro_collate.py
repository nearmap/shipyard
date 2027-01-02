"""`/sy:retro collate`: every window pooled per person, drift and leaks reported, team estimates computed in code."""

from datetime import UTC, datetime, timedelta
import fcntl
import json
from pathlib import Path
import struct
from typing import Any
import zipfile

from pydantic import ValidationError
import pytest

from sy_tools import retro, retro_hypotheses, server
from sy_tools.retro_collate import collate

WINDOW = "2026-11-01..2026-11-28"


def _disc(since: str = "2026-11-01", until: str = "2026-11-28", **extra: object) -> dict:
    return {
        "generated_at": f"{until}T00:00:00+00:00",
        "approval": {"status": "approved"},
        "window": {"since": since, "until": until},
        "sessions": {"count": 1, "shipyard": {"level": "none"}},
        **extra,
    }


def _facet(sid: str, **kw: object) -> dict:
    return {
        "session_id": sid,
        "work_type": "build_feature",
        "approach": ["planned"],
        "outcome": "fully_achieved",
        "outputs": [],
        "human_turns": {},
        "friction": {},
        **kw,
    }


def _pr(ref: str, size: int, rounds: int = 0, hours: float | None = 1.0) -> dict:
    return {
        "ref": ref,
        "sessions": [],
        "link_evidence": {},
        "size": {"additions": size, "deletions": 0},
        "outcome": {"state": "MERGED", "review_rounds": rounds, "hours_to_merge": hours, "ci_failed_commits": 0},
        "approach": "unknown",
    }


def _run(root: Path, folder: str, name: str, disc: dict, facets: list[dict] | None = None) -> None:
    d = root / folder
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{name}-discovery.json").write_text(json.dumps(disc))
    if facets is not None:
        (d / f"{name}-facets.jsonl").write_text("".join(json.dumps(f) + "\n" for f in facets))


def _v2() -> dict:
    """A discovery file valid against the schema at v2."""
    return {
        **_disc(),
        "schema": "shipyard.discovery.v2",
        "repos": ["acme/widgets"],
        "sessions": {
            "count": 1,
            "linked_to_prs": 1,
            "active_hours": 1.0,
            "skills": {},
            "agents": {},
            "interventions": {},
            "tool_errors": {},
            "shipyard": {"sessions": 0, "level": "none"},
        },
        "prs": [{**_pr("acme/widgets#1", 10), "link_evidence": {"s1": ["pr_url"]}}],
        "shipyard_usage": {},
        "vision_closeness": {"rating": "close", "why": "w"},
        "control": [],
        "pain_points": [],
        "unknown": [],
        "analysis": {
            "goals": {
                "T1": {"prs_reworked_after_review": []},
                "T3": {"by_class_share": {"output": 1.0}, "subagent_share": 0.5, "median_peak_context": 1000},
            }
        },
        "patterns": [],
    }


def test_collate_joins_packaged_retros_one_column_per_person(tmp_path: Path):
    """Ada's run records answer sources and a goal that does not apply; Bo's predates both fields."""
    sourced = {
        "vision_closeness": {"rating": "close", "why": "Ada says so", "source": "own_words"},
        "patterns": [
            {"id": "P4-1", "goal": "P4", "pattern": "acts early", "evidence": ["x:L1"], "why": "w"},
            {"id": "P5-1", "goal": "P5", "pattern": "few PRs", "evidence": [], "why": "picked", "source": "option"},
        ],
        "not_applicable": {"P5": {"why": "research ends in documents", "source": "both", "planned_path": "spike"}},
    }
    for name, rating in (("Ada", "close"), ("Bo", "far")):
        run = tmp_path / name
        run.mkdir()
        sid = f"s-{name.lower()}-1"
        signal = {"skills": ["sy:doit"], "first_context": 100_000, "hook_blocks": 4, "clears": [], "handbacks": 0}
        disc = _disc(
            sessions={"count": 2, "shipyard": {"level": "light"}},
            vision_closeness={"rating": rating, "why": f"{name} says so"},
            patterns=[{"id": "P4-1", "goal": "P4", "pattern": "acts early", "evidence": ["x:L1"], "why": "w"}],
            shipyard_feedback={
                "signals": {"sessions": [{"session": sid[:8], **signal}, {"session": "other000", "hook_blocks": 0}]},
                "findings": [
                    {"skill": "sy:doit", "class": "wrong_route", "what": "w", "evidence": ["a:L1"], "fix": "f"},
                    *(
                        [{"skill": "sy:ship", "class": "overclaim", "what": "o", "evidence": [], "fix": "g"}]
                        * (name == "Bo")
                    ),
                ],
            },
        )
        disc |= sourced if name == "Ada" else {}
        facet = _facet(sid, human_turns={"steering": 3, "factual": 1}, friction={"tool_or_env": 2}, outputs=["pr"])
        (run / "facets.jsonl").write_text(json.dumps(facet) + "\n")
        for f in ("analysis.md", "analysis-agents.md", retro.FEEDBACK_FILE):
            (run / f).write_text("x")
        disc["approval"] = {"status": "approved", "sha256": retro._approval_hashes(run, disc)}
        (run / "discovery.json").write_text(json.dumps(disc))
        retro.package(run, name)

    summary = collate(tmp_path, tmp_path / "out")

    assert [p["name"] for p in summary["people"]] == ["ada", "bo"], summary
    md = (tmp_path / "out" / "collation.md").read_text()
    assert "| steering | 0.75 | 0.75 |" in md and f"- bo [{WINDOW}] (far): Bo says so" in md and "Why: w" in md, md
    assert "| tool_or_env | 2.0 | 2.0 |" in md, md
    assert "| sy:doit / wrong_route | 1 | 1 | yes | unrecorded |" in md, md
    assert "| sy:ship / overclaim |  | 1 |  | unrecorded |" in md, md
    assert "| hook_blocks_per_session | 2.0 | 2.0 |" in md, md
    assert f'- ada [{WINDOW}] (close): "Ada says so"' in md and md.index("- ada [") < md.index("- bo ["), md
    assert "| answers by source | own_words 1, both 1, option 1, unmarked 1 | unmarked 2 |" in md, md
    assert "Why: picked (pick)" in md and "- does not apply for 1 of 2:" in md, md
    assert f'  - ada [{WINDOW}]: "research ends in documents" (with a pick) (planned path: spike)' in md, md
    route = json.loads((tmp_path / "out" / "collation.json").read_text())["signatures"]["route_ending"]
    assert [(r["signature"], r["head_count"]) for r in route] == [("ship -> pr", 2)], route


def test_collate_groups_own_skills_by_closest_path_and_sums_runs_across_windows(tmp_path: Path):
    rq = {"name": "rq", "kind": "skill", "runs": 3, "purpose": "answers a question", "closest": "research question"}
    _run(tmp_path, "w1", "ada", _disc(own_skills=[rq]))
    _run(tmp_path, "w2", "ada", _disc("2026-10-01", "2026-10-28", own_skills=[{**rq, "runs": 2}]))
    _run(tmp_path, "w1", "bo", _disc(own_skills=[{**rq, "runs": 5}]))
    _run(tmp_path, "w1", "cy", _disc())
    collate(tmp_path, tmp_path / "out")
    md = (tmp_path / "out" / "collation.md").read_text()
    assert "### research question: 2 people, 1 independent\n" in md, md
    assert "- ada rq (skill, 5 runs): answers a question" in md and "Possibly one origin with: bo." in md, md


def test_collate_pools_every_window_counting_overlapping_sessions_and_prs_once(tmp_path: Path):
    """Session s2 and PR #2 sit in both windows: the newer window's facet and row win; `_` folders are skipped."""
    _run(
        tmp_path,
        "w48",
        "ada",
        _disc(
            "2026-11-23",
            "2026-11-29",
            prs=[_pr("acme/widgets#1", 10, rounds=1), _pr("acme/widgets#2", 20, rounds=2)],
            analysis={"goals": {"T1": {"prs_reworked_after_review": ["acme/widgets#1"]}}},
        ),
        [_facet("s1"), _facet("s2", outcome="mostly_achieved")],
    )
    _run(
        tmp_path,
        "w47",
        "ada",
        _disc(
            "2026-11-16",
            "2026-11-22",
            prs=[_pr("acme/widgets#2", 20, rounds=9), _pr("acme/widgets#3", 30, rounds=4)],
            analysis={"goals": {"T1": {"prs_reworked_after_review": ["acme/widgets#3"]}}},
        ),
        [_facet("s2", outcome="not_achieved"), _facet("s3", outcome="unclear")],
    )
    _run(tmp_path, "w49/_draft", "ada", _disc("2026-11-30", "2026-12-06"))

    summary = collate(tmp_path, tmp_path / "out")

    windows = [{"since": s, "until": u, "approval": "approved", "schema": None, "shipyard_version": None}
               for s, u in (("2026-11-23", "2026-11-29"), ("2026-11-16", "2026-11-22"))]  # fmt: skip
    assert summary["people"] == [{"name": "ada", "windows": windows}], summary
    (ada,) = json.loads((tmp_path / "out" / "collation.json").read_text())["people"]
    assert ada["sessions"] == {"with_facets": 3, "without_facets": 0, "chats": 3}, ada["sessions"]
    assert ada["achieved_share"] == 1.0, "s2's newer facet (mostly_achieved) wins; s3 is unclear"
    outcomes = ada["outcomes"]
    assert (outcomes["merged_prs"], outcomes["median_review_rounds"]) == (3, 2), outcomes
    assert (outcomes["size_basis"], outcomes["median_size"], outcomes["rework_share"]) == (
        "additions+deletions",
        20,
        0.67,
    ), outcomes
    md = Path(summary["collation_md"]).read_text()
    assert "- ada: 2026-11-16 to 2026-11-22, approved" in md and "- ada: 2026-11-23 to 2026-11-29" in md, md
    assert Path(summary["themes_recipe"]).is_file()


def test_collate_folds_a_fork_into_its_parents_chat_and_reads_a_v3_file_without_drift(tmp_path: Path):
    v3 = {
        **_v2(),
        "schema": "shipyard.discovery.v3",
        "shipyard_version": "1.51.0",
        "prs": [
            {
                **_pr("acme/widgets#1", 10),
                "sessions": ["p1000000"],
                "planned_by": ["ticket", "skill"],
                "size": {"additions": 400, "deletions": 0, "code_lines": 40, "generated_files": 2}
                | {"generated_rule": "attributes"},
            }
        ],
    }
    v3["sessions"] = {
        **v3["sessions"],
        "count": 2,
        "chats": 1,
        "forks": {"f1000000": "p1000000"},
        "shipyard": {"sessions": 2, "level": "regular"},
    }
    sig: dict = {"first_context": 1, "peak_context": 2, "compactions": 0, "clears": [], "tool_errors": {}}
    sig |= dict.fromkeys(("validation_errors", "hook_blocks", "classifier_denials", "handbacks", "handback_chars"), 0)
    sig |= {"ask_wait_minutes": [], "pointers": {}}
    pairs = (("p1000000", "sy:spec"), ("f1000000", "sy:ship"))
    sessions = [{"session": s, "chat": "p1000000", "skills": [k], **sig} for s, k in pairs]
    v3["shipyard_feedback"] = {"summary": "s", "signals": {"sessions": sessions, "totals": {}}, "findings": []}
    parent = _facet("p1000000", human_turns={"steering": 2}, friction={"tool_or_env": 1}, outputs=["plan"])
    fork = _facet(
        "f1000000",
        work_type="debug",
        outcome="not_achieved",
        human_turns={"steering": 1, "factual": 1},
        friction={"tool_or_env": 2},
        outputs=["pr"],
    )
    _run(tmp_path, "w1", "ada", v3, [parent, fork])

    summary = collate(tmp_path, tmp_path / "out")

    assert summary["drift"] == [], summary["drift"]
    (ada,) = json.loads((tmp_path / "out" / "collation.json").read_text())["people"]
    assert ada["sessions"]["chats"] == 1 and ada["friction_per_chat"] == {"tool_or_env": 3.0}, ada
    assert (ada["work_types"], ada["achieved_share"]) == ({"build_feature": 1}, 1.0), "the parent's facet leads"
    assert ada["human_turn_share"] == {"steering": 0.75, "factual": 0.25}, ada
    assert (ada["outcomes"]["size_basis"], ada["outcomes"]["median_size"]) == ("code_lines", 40), ada["outcomes"]
    assert ada["outcomes"]["planned_share"] == 1.0, ada["outcomes"]
    route = json.loads((tmp_path / "out" / "collation.json").read_text())["signatures"]["route_ending"]
    assert [(r["signature"], r["people"]["ada"]) for r in route] == [("ship -> pr", {"n": 1, "N": 1})], route


def test_collate_reports_drift_and_redacts_instead_of_refusing_a_v2_file(tmp_path: Path):
    disc = _v2()
    disc["prs"][0]["link_evidence"] = ["pr_url"]
    disc["pains"] = disc.pop("pain_points")
    disc["patterns"] = [{"id": "P1-1", "goal": "P1", "pattern": "p", "evidence": [], "why": "it cost $12.50"}]
    disc["control"] = [{"stage": "plan", "wants": "see /home/someone/x, mail a@example.com, ask @someone"}]
    _run(tmp_path, "w1", "ada", disc)

    summary = collate(tmp_path, tmp_path / "out")

    drift = {(d["kind"], d["path"], d["detail"]) for d in summary["drift"]}
    assert {d["file"] for d in summary["drift"]} == {"w1/ada-discovery.json"}, summary["drift"]
    assert {(k, p) for k, p, _ in drift if k == "schema_error"} == {
        ("schema_error", "$"),
        ("schema_error", "$.prs[0].link_evidence"),
    }, drift
    assert ("undeclared", "$.pains", "not in the discovery schema") in drift, drift
    assert ("absent", "$.pain_points", "collate reads it") in drift, drift
    assert {d for k, _, d in drift if k == "caveat"} == {
        "forks not deduped",
        "size includes generated files",
        "findings untagged",
    }, drift
    body = json.loads((tmp_path / "out" / "collation.json").read_text())
    assert body["redactions"] == {"dollar": 1, "path": 1, "email": 1, "handle": 1}, body["redactions"]
    md = Path(summary["collation_md"]).read_text()
    assert "it cost [redacted dollar]" in md and "$12.50" not in md, md
    assert "see [redacted path], mail [redacted email], ask [redacted handle]" in md, md
    assert summary["leaks"] == [] and body["leaks"] == [], body["leaks"]
    assert body["people"][0]["outcomes"]["merged_prs"] == 1, "a window with drift is still pooled"


def test_collate_flags_a_window_without_facets_and_renders_its_chat_measures_absent(tmp_path: Path):
    _run(tmp_path, "w1", "ada", _disc(sessions={"count": 20, "shipyard": {"level": "none"}}))
    _run(tmp_path, "w1", "bo", _disc(), [_facet("s1", friction={"tool_or_env": 1})])
    collate(tmp_path, tmp_path / "out")
    ada, bo = json.loads((tmp_path / "out" / "collation.json").read_text())["people"]
    assert ada["windows"][0]["facets"] is False and ada["sessions"]["without_facets"] == 20, ada
    assert (ada["friction_per_chat"], bo["friction_per_chat"]) == ("absent", {"tool_or_env": 1.0}), (ada, bo)
    assert "| tool_or_env | absent | 1.0 |" in (tmp_path / "out" / "collation.md").read_text()


def test_collate_estimates_size_against_outcomes_across_people_and_keeps_a_person_with_three_prs(tmp_path: Path):
    """Expected rho, intervals and leave-one-out values computed once with scipy (`spearmanr`, `t.ppf`)."""
    sizes = {
        "ada": [10, 20, 30, 40, 50, 60, 70, 80],
        "bo": [5, 15, 25, 35, 45, 55, 65, 75, 85],
        "cy": [100, 90, 80, 70, 60, 50, 40, 30],
        "di": [12, 24, 36, 48, 60, 72, 84, 96, 108, 120],
        "ed": [10, 20, 30],
    }
    rounds = {
        "ada": [0, 1, 1, 2, 2, 3, 4, 5],
        "bo": [1, 2, 3, 4, 5, 6, 7, 8, 9],
        "cy": [1, 0, 2, 1, 3, 0, 2, 1],
        "di": [2, 2, 1, 3, 0, 4, 1, 5, 2, 3],
        "ed": [1, 2, 3],
    }
    hours = {
        "ada": [5.0, 3.5, 8.0, 2.0, 12.0, 6.5, 9.0, 20.0],
        "bo": [1, 2, 1.5, 4, 3, 6, 5, 8, 7],
        "cy": [24, 2, 5, 30, 1, 7, 3, 9],
        "di": [None, 4, 6, 2, 10, 3, 12, 8, 15, 5],
        "ed": [1, 2, 3],
    }
    for name, xs in sizes.items():
        prs = [
            _pr(f"acme/widgets#{name}{i}", x, r, h)
            for i, (x, r, h) in enumerate(zip(xs, rounds[name], hours[name], strict=True))
        ]
        _run(tmp_path, "w1", name, _disc(prs=prs), [_facet(f"{name}-1", friction={"tool_or_env": 1})])

    collate(tmp_path, tmp_path / "out")

    body = json.loads((tmp_path / "out" / "collation.json").read_text())
    est = body["team_estimates"]
    h = est["hours_to_merge"]
    assert h["estimate"] == {"k": 4, "rho": 0.654, "lo": -0.304, "hi": 0.954}, h["estimate"]
    assert {k: (v.get("rho"), v["n"]) for k, v in h["people"].items()} == {
        "ada": (0.69, 8),
        "bo": (0.933, 9),
        "cy": (0.071, 8),
        "di": (0.45, 9),
        "ed": (None, 3),
    }, h["people"]
    assert {k: (v["rho"], v["lo"], v["hi"]) for k, v in h["leave_one_out"].items()} == {
        "ada": (0.639, -0.868, 0.993),
        "bo": (0.438, -0.435, 0.886),
        "cy": (0.766, -0.49, 0.988),
        "di": (0.707, -0.811, 0.994),
    }, h["leave_one_out"]
    r = est["review_rounds"]
    assert r["people"]["bo"] == {"n": 9, "rho": 1.0}, r["people"]
    assert r["people"]["ed"] == {"n": 3, "note": "too few PRs for an estimate"}, r["people"]
    assert r["estimate"] == {"k": 4, "rho": 0.926, "lo": -0.873, "hi": 1.0}, r["estimate"]
    assert r["leave_one_out"]["bo"] == {"k": 3, "rho": 0.717, "lo": -0.991, "hi": 1.0}, r["leave_one_out"]
    assert est["reworked"]["estimate"] == {"k": 0, "note": "fewer than 3 people"}, est["reworked"]
    (friction,) = body["signatures"]["friction"]
    assert friction["people"]["ed"] == {"n": 1, "N": 1} and friction["head_count"] == 5, friction
    assert friction["three_or_more"] is True, friction
    assert all("ed" in row["people"] for rows in body["signatures"].values() for row in rows), body["signatures"]
    md = (tmp_path / "out" / "collation.md").read_text()
    assert "too few PRs for an estimate (3)" in md and "| tool_or_env | 1/1 | 1/1 | 1/1 | 1/1 | 1/1 | 5 | yes |" in md


def test_collate_scans_themes_for_leaks_and_names_under_proposed_changes(tmp_path: Path):
    _run(tmp_path, "w1", "ada", _disc())
    _run(tmp_path, "w1", "bo", _disc())
    out = tmp_path / "out"
    out.mkdir()
    (out / "themes.md").write_text(
        "# Themes\n\nbo and ada agree; it cost $12.50\n\n## Proposed changes\n\n- route plans, as Ada asked\n"
        "- write to a@example.com\n\n## Retro fixes\n\n- bo saw a gap\n"
    )
    leaks = collate(tmp_path, out)["leaks"]
    assert leaks == [
        {"file": "themes.md", "kind": "dollar", "line": 3},
        {"file": "themes.md", "kind": "email", "line": 8},
        {"file": "themes.md", "kind": "name", "line": 7},
    ], leaks
    (out / "themes.md").write_text("# Themes\n\n## Changes\n\n- route plans\n")
    assert collate(tmp_path, out)["leaks"] == [{"file": "themes.md", "kind": "no_section", "line": None}]


def test_collate_names_a_mac_rezipped_retro_by_its_folder_and_skips_appledouble(tmp_path: Path):
    """A retro unzipped and re-zipped on a Mac: no name prefix, a share folder, and `__MACOSX/._*` members."""
    disc = _disc(until="2026-11-27")
    (tmp_path / "lu").mkdir()
    with zipfile.ZipFile(tmp_path / "lu" / "2026-11-29.zip", "w") as zf:
        zf.writestr("retro-share-2026-11-27/discovery.json", json.dumps({**disc, "approval": {"status": "draft"}}))
        zf.writestr("retro-share-2026-11-27/facets.jsonl", "")
        zf.writestr("__MACOSX/retro-share-2026-11-27/._discovery.json", b"\x00\x05\x16\x07binary")
    unzipped = tmp_path / "kai"
    unzipped.mkdir()
    (unzipped / "discovery.json").write_text(json.dumps(disc))
    with zipfile.ZipFile(unzipped / "notes.zip", "w") as zf:
        zf.writestr("notes.txt", "a zip that holds no retro")
    (unzipped / "._discovery.json").write_bytes(b"\x00\x05\x16\x07binary")

    summary = collate(tmp_path, tmp_path / "_out")

    approvals = [(p["name"], [w["approval"] for w in p["windows"]]) for p in summary["people"]]
    assert approvals == [("kai", ["approved"]), ("lu", ["draft"])], summary
    assert "| | kai | lu (draft) |" in (tmp_path / "_out" / "collation.md").read_text(), "a draft must be marked"


def test_collate_keeps_two_anonymous_people_apart_and_refuses_a_run_folder_that_names_no_one(tmp_path: Path):
    for folder in ("x", "y"):
        (tmp_path / folder).mkdir()
        with zipfile.ZipFile(tmp_path / folder / "retro-anonymous-2026-11-28.zip", "w") as zf:
            zf.writestr("anonymous-discovery.json", json.dumps(_disc()))
    summary = collate(tmp_path, tmp_path / "out")
    names = [p["name"] for p in summary["people"]]
    assert names == ["anonymous (x/retro-anonymous-2026-11-28.zip)", "anonymous (y/retro-anonymous-2026-11-28.zip)"]
    (tmp_path / "2026-11-01_2026-11-28").mkdir()
    (tmp_path / "2026-11-01_2026-11-28" / "discovery.json").write_text(json.dumps(_disc()))
    with pytest.raises(AssertionError, match="names no person"):
        collate(tmp_path, tmp_path / "out")
    (tmp_path / "2026-11-01_2026-11-28").rename(tmp_path / "2026-11-01_2026-11-28-2")
    with pytest.raises(AssertionError, match="names no person"):
        collate(tmp_path, tmp_path / "out")


def test_collate_refuses_a_zip_holding_two_people_and_reports_a_missing_key_as_absent(tmp_path: Path):
    disc = {k: v for k, v in _disc().items() if k != "generated_at"}
    (tmp_path / "team").mkdir()
    with zipfile.ZipFile(tmp_path / "team" / "all.zip", "w") as zf:
        zf.writestr("a/discovery.json", json.dumps(disc))
        zf.writestr("b/discovery.json", json.dumps(disc))
    with pytest.raises(AssertionError, match=r"holds two files named discovery\.json"):
        collate(tmp_path, tmp_path / "out")
    (tmp_path / "team" / "all.zip").unlink()
    (tmp_path / "team" / "discovery.json").write_text(json.dumps(disc))
    drift = collate(tmp_path, tmp_path / "out")["drift"]
    absent = {"file": "team/discovery.json", "kind": "absent", "path": "$.generated_at", "detail": "collate reads it"}
    assert absent in drift, drift


SIGNAL = {"session": "s1", "skills": ["sy:ship"]}
OWN = {"runs": 1, "kind": "skill", "source_found": True}
PATTERN = {"id": "P1-1", "goal": "P1", "pattern": "p", "evidence": [], "why": "w"}
FINDING = {"skill": "sy:ship", "class": "overclaim", "what": "w", "evidence": [], "fix": "f"}
OFF_SCHEMA = {
    "forks as a list": ({"sessions": {"count": 1, "forks": ["a"]}}, None, "$.sessions.forks"),
    "forks as a string": ({"sessions": {"count": 1, "forks": "a"}}, None, "$.sessions.forks"),
    "a signal without a session": (
        {
            "sessions": {"count": 1, "shipyard": {"level": "regular"}},
            "shipyard_feedback": {"signals": {"sessions": [{"skills": ["sy:ship"]}, SIGNAL]}},
        },
        None,
        "$.shipyard_feedback.signals.sessions[0]",
    ),
    "an approach of objects": ({}, {"approach": [{"kind": "planned"}]}, "L1.approach"),
    "closest of mixed types": (
        {"own_skills": [{"name": "a", "closest": 3, **OWN}, {"name": "b", "closest": "x", **OWN}]},
        None,
        "$.own_skills[0].closest",
    ),
    "a source as a list": ({"patterns": [{**PATTERN, "source": ["own_words"]}]}, None, "$.patterns[0].source"),
    "approval status as an object": ({"approval": {"status": {"ok": True}}}, None, "$.approval.status"),
    **{
        f"a finding under shipyard_version {v!r}": (
            {"shipyard_version": v, "shipyard_feedback": {"findings": [FINDING]}},
            None,
            "$.shipyard_version",
        )
        for v in (1.5, ["x"], {"k": 1})
    },
    "an unknown entry as a number": ({"unknown": [1.5]}, None, "$.unknown[0]"),
}


@pytest.mark.parametrize("disc_extra,facet_extra,path", OFF_SCHEMA.values(), ids=OFF_SCHEMA.keys())
def test_collate_reports_an_off_schema_value_as_drift_instead_of_raising(
    tmp_path: Path, disc_extra: dict, facet_extra: dict | None, path: str
):
    _run(tmp_path, "w1", "ada", _disc(**disc_extra), [_facet("s1", **(facet_extra or {}))])
    summary = collate(tmp_path, tmp_path / "out")
    assert (tmp_path / "out" / "collation.json").is_file()
    assert ("schema_error", path) in {(d["kind"], d["path"]) for d in summary["drift"]}, summary["drift"]


def test_collate_reports_an_unreadable_zip_and_pools_the_rest(tmp_path: Path):
    _run(tmp_path, "w1", "ada", _disc())
    (tmp_path / "bo").mkdir()
    (tmp_path / "bo" / "retro-bo-2026-11-28.zip").write_bytes(b"not a zip")
    summary = collate(tmp_path, tmp_path / "out")
    assert [p["name"] for p in summary["people"]] == ["ada"], summary
    bad = [d for d in summary["drift"] if d["file"] == "bo/retro-bo-2026-11-28.zip"]
    assert [d["kind"] for d in bad] == ["schema_error"], summary["drift"]


@pytest.mark.parametrize(
    "edits",
    [
        pytest.param([(b"PK\x01\x02", 8, "<H", 0x0800), (b"PK\x01\x02", 46, "<B", 0xFF)], id="utf8-flag-bad-name"),
        pytest.param([(b"PK\x01\x02", 10, "<H", 93)], id="stored-member-labelled-zstandard"),
    ],
)
def test_collate_reports_a_zip_with_a_corrupt_entry_and_pools_the_rest(
    tmp_path: Path, edits: list[tuple[bytes, int, str, int]]
):
    _run(tmp_path, "w1", "ada", _disc())
    bad = tmp_path / "kai.zip"
    with zipfile.ZipFile(bad, "w") as zf:
        zf.writestr("kai-discovery.json", json.dumps(_disc()))
    raw = bytearray(bad.read_bytes())
    for signature, offset, fmt, value in edits:
        struct.pack_into(fmt, raw, raw.rfind(signature) + offset, value)
    bad.write_bytes(bytes(raw))
    summary = collate(tmp_path, tmp_path / "out")
    assert [p["name"] for p in summary["people"]] == ["ada"], summary
    assert [d["kind"] for d in summary["drift"] if d["file"] == "kai.zip"] == ["schema_error"], summary["drift"]


def test_collate_counts_only_prs_linked_to_a_session_in_the_planned_share(tmp_path: Path):
    linked = {**_pr("acme/widgets#1", 10), "sessions": ["s1"], "planned_by": ["ticket"]}
    ticketed = {**_pr("acme/widgets#2", 10), "planned_by": ["ticket"]}
    unticketed = {**_pr("acme/widgets#3", 10), "planned_by": []}
    _run(tmp_path, "w1", "ada", _disc(prs=[linked, ticketed, unticketed]), [_facet("s1")])
    collate(tmp_path, tmp_path / "out")
    (ada,) = json.loads((tmp_path / "out" / "collation.json").read_text())["people"]
    assert (ada["outcomes"]["merged_prs"], ada["outcomes"]["planned_share"]) == (3, 1.0), ada["outcomes"]


def test_collate_leaves_unmeasured_rework_and_unsized_prs_out_of_shares_medians_and_pairs(tmp_path: Path):
    """#1 is reworked and #2 is not in a window measuring rework; #3's window does not measure it; #2 has no size."""
    unsized = {**_pr("acme/widgets#2", 0), "size": {}}
    measured = {"goals": {"T1": {"prs_reworked_after_review": ["acme/widgets#1"]}}}
    _run(
        tmp_path,
        "w48",
        "ada",
        _disc("2026-11-23", "2026-11-29", prs=[_pr("acme/widgets#1", 10), unsized], analysis=measured),
    )
    _run(tmp_path, "w47", "ada", _disc("2026-11-16", "2026-11-22", prs=[_pr("acme/widgets#3", 30)]))
    collate(tmp_path, tmp_path / "out")
    body = json.loads((tmp_path / "out" / "collation.json").read_text())
    outcomes = body["people"][0]["outcomes"]
    assert (outcomes["rework_share"], outcomes["median_size"]) == (0.5, 20), outcomes
    est = body["team_estimates"]
    assert (est["reworked"]["people"]["ada"]["n"], est["review_rounds"]["people"]["ada"]["n"]) == (1, 2), est


def test_collate_flags_facets_short_of_the_session_count_and_bounds_overlapping_windows(tmp_path: Path):
    _run(tmp_path, "w1", "ada", _disc(sessions={"count": 3, "shipyard": {"level": "none"}}), [_facet("s1")])
    for folder, since, until in (("w1", "2026-11-01", "2026-11-28"), ("w2", "2026-11-15", "2026-12-12")):
        _run(tmp_path, folder, "bo", _disc(since, until, sessions={"count": 2, "shipyard": {"level": "none"}}))
    summary = collate(tmp_path, tmp_path / "out")
    caveat = {"file": "w1/ada-facets.jsonl", "kind": "caveat", "path": "$", "detail": "facets cover 1/3 sessions"}
    assert caveat in summary["drift"], summary["drift"]
    _, bo = json.loads((tmp_path / "out" / "collation.json").read_text())["people"]
    assert bo["sessions"]["without_facets"] == "4 (overlapping windows, upper bound)", bo["sessions"]


def test_collate_folds_two_forks_of_an_unpooled_parent_into_one_chat_led_by_the_earlier(tmp_path: Path):
    forks = {"f1": "p0", "f2": "p0"}
    early = _facet("f2", work_type="debug", start="2026-11-02T00:00:00Z")
    late = _facet("f1", start="2026-11-03T00:00:00Z")
    _run(
        tmp_path,
        "w1",
        "ada",
        _disc(sessions={"count": 2, "forks": forks, "shipyard": {"level": "none"}}),
        [late, early],
    )
    collate(tmp_path, tmp_path / "out")
    (ada,) = json.loads((tmp_path / "out" / "collation.json").read_text())["people"]
    assert (ada["sessions"]["chats"], ada["work_types"]) == (1, {"debug": 1}), ada


def test_collate_pools_a_retro_seen_twice_once_and_reports_each_copy(tmp_path: Path):
    """The zip, its extracted copy, and a re-serialised copy with the same window and `generated_at`."""
    disc = _disc(own_skills=[{**OWN, "name": "rq", "runs": 3}], patterns=[PATTERN])
    (tmp_path / "inbox").mkdir()
    with zipfile.ZipFile(tmp_path / "inbox" / "retro-ada-2026-11-28.zip", "w") as zf:
        zf.writestr("ada-discovery.json", json.dumps(disc))
    _run(tmp_path, "ada", "ada", disc)
    (tmp_path / "copy").mkdir()
    (tmp_path / "copy" / "ada-discovery.json").write_text(json.dumps(disc, indent=2))

    summary = collate(tmp_path, tmp_path / "out")

    first = "inbox/retro-ada-2026-11-28.zip:ada-discovery.json"
    dupes = [(d["file"], d["detail"]) for d in summary["drift"] if d["kind"] == "duplicate"]
    assert dupes == [(f, f"superseded by {first}") for f in ("ada/ada-discovery.json", "copy/ada-discovery.json")]
    (ada,) = json.loads((tmp_path / "out" / "collation.json").read_text())["people"]
    assert (len(ada["windows"]), ada["own_skills"][0]["runs"], len(ada["patterns"])) == (1, 3, 1), ada


def test_collate_renders_a_count_no_window_carries_absent_never_zero(tmp_path: Path):
    signals = [{"session": "s1", "skills": ["sy:ship"]}, {"session": "s2", "skills": [], "hook_blocks": 4}]
    disc = _disc(
        sessions={"shipyard": {"level": "regular"}},
        own_skills=[{"name": "rq", "kind": "skill", "source_found": True}],
        shipyard_feedback={"signals": {"sessions": signals}},
        unknown="patterns[].why",
    )
    _run(tmp_path, "w1", "ada", disc)
    collate(tmp_path, tmp_path / "out")
    (ada,) = json.loads((tmp_path / "out" / "collation.json").read_text())["people"]
    assert (ada["own_skills"][0]["runs"], ada["sessions"]["without_facets"], ada["unknown"]) == ("absent", "absent", [])
    rates = ada["shipyard_signals"]
    assert (rates["hook_blocks_per_session"], rates["compactions_per_session"]) == (4.0, "absent"), rates


def test_collate_redacts_text_it_copies_from_facets_and_window_fields(tmp_path: Path):
    _run(tmp_path, "w1", "ada", _disc(shipyard_version="/home/x/y"), [_facet("s1", approach=["/home/x/y"])])
    summary = collate(tmp_path, tmp_path / "out")
    body = (tmp_path / "out" / "collation.json").read_text()
    assert "/home/" not in body and "/home/" not in Path(summary["collation_md"]).read_text(), body
    assert json.loads(body)["redactions"]["path"] == 2, "one in the approach, one in the window's version"
    assert summary["people"][0]["windows"][0]["shipyard_version"] == "[redacted path]", summary


@pytest.mark.parametrize(
    ("a", "kept"),
    [
        ({"approval": {"status": "draft"}}, "b"),
        ({"approval": {"status": "approved", "approved_at": "2026-11-29T09:00:00Z"}}, "a"),
        ({"approval": {"status": "draft"}, "pain_points": [{"what": "x"}]}, "b"),
    ],
)
def test_collate_keeps_the_approved_then_latest_copy_of_a_window(tmp_path: Path, a, kept):
    _run(tmp_path, "a", "ada", _disc(**a))
    _run(tmp_path, "b", "ada", _disc(approval={"status": "approved", "approved_at": "2026-11-28T09:00:00Z"}))
    summary = collate(tmp_path, tmp_path / "out")
    dropped = "b" if kept == "a" else "a"
    dupes = [(d["file"], d["detail"]) for d in summary["drift"] if d["kind"] == "duplicate"]
    assert dupes == [(f"{dropped}/ada-discovery.json", f"differing revision superseded by {kept}/ada-discovery.json")]
    (ada,) = json.loads((tmp_path / "out" / "collation.json").read_text())["people"]
    assert [w["file"] for w in ada["windows"]] == [f"{kept}/ada-discovery.json"], ada["windows"]


def test_collate_keeps_the_copy_with_facets_and_reads_a_run_folder_beside_its_zip(tmp_path: Path):
    _run(tmp_path, "a", "ada", _disc())
    _run(tmp_path, "b", "ada", _disc(), [_facet("s1")])
    for folder, zipped, beside in (
        ("2026-10-01_2026-10-31", ("2026-10-01", "2026-10-31"), ("2026-10-01", "2026-10-31")),
        ("2026-12-01_2026-12-31", ("2026-12-01", "2026-12-31"), ("2027-01-01", "2027-01-31")),
    ):
        (tmp_path / folder).mkdir()
        with zipfile.ZipFile(tmp_path / folder / f"retro-ada-{zipped[1]}.zip", "w") as zf:
            zf.writestr("ada-discovery.json", json.dumps(_disc(*zipped)))
        (tmp_path / folder / "discovery.json").write_text(json.dumps(_disc(*beside)))

    summary = collate(tmp_path, tmp_path / "out")

    dupes = sorted(d["file"] for d in summary["drift"] if d["kind"] == "duplicate")
    assert dupes == ["2026-10-01_2026-10-31/discovery.json", "a/ada-discovery.json"], dupes
    (ada,) = json.loads((tmp_path / "out" / "collation.json").read_text())["people"]
    windows = sorted((w["since"], w["facets"]) for w in ada["windows"])
    assert windows == [("2026-10-01", False), ("2026-11-01", True), ("2026-12-01", False), ("2027-01-01", False)]
    assert ada["sessions"]["chats"] == 1, "the kept November copy brings its facets"


def test_collate_redacts_each_window_as_it_is_read_so_counts_pool_on_redacted_text(tmp_path: Path):
    facets = [
        _facet("s1", approach=["edit /home/x/a"], friction={"tool /home/z/q": 1}),
        _facet("s2", approach=["edit /home/y/b"]),
        _facet("s3", approach=["edit /home/y/b"]),
    ]
    _run(tmp_path, "w1", "ada", _disc(sessions={"count": 3, "shipyard": {"level": "none"}}), facets)
    _run(tmp_path, "w2", "bob", _disc(**{"/home/w/k": 1}))
    collate(tmp_path, tmp_path / "out")
    body = (tmp_path / "out" / "collation.json").read_text()
    assert "/home/" not in body, body
    ada = next(p for p in json.loads(body)["people"] if p["name"] == "ada")
    assert ada["approaches"] == {"edit [redacted path]": 3}, ada["approaches"]
    assert ada["friction_per_chat"] == {"tool [redacted path]": 0.33}, ada["friction_per_chat"]


@pytest.mark.parametrize(
    ("windows", "facets", "without"),
    [
        ((("2026-10-01", "2026-10-31", 3),), 1, 2),
        ((("2026-10-01", "2026-10-31", 1), ("2026-10-31", "2026-11-30", 1)), 0, "2 (overlapping windows, upper bound)"),
    ],
)
def test_collate_counts_the_sessions_a_window_s_facets_leave_out(tmp_path: Path, windows, facets, without):
    for i, (since, until, count) in enumerate(windows):
        disc = _disc(since, until, sessions={"count": count, "shipyard": {"level": "none"}})
        _run(tmp_path, f"w{i}", "ada", disc, [_facet(f"s{n}") for n in range(facets)] if facets else None)
    collate(tmp_path, tmp_path / "out")
    (ada,) = json.loads((tmp_path / "out" / "collation.json").read_text())["people"]
    assert (ada["sessions"]["with_facets"], ada["sessions"]["without_facets"]) == (facets, without), ada["sessions"]


def test_collate_reports_a_zip_whose_member_fails_to_inflate_and_pools_the_rest(tmp_path: Path):
    _run(tmp_path, "w1", "ada", _disc())
    (tmp_path / "kai").mkdir()
    bad = tmp_path / "kai" / "retro-kai-2026-11-28.zip"
    with zipfile.ZipFile(bad, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("kai-discovery.json", json.dumps(_disc()))
        info = zf.getinfo("kai-discovery.json")
    raw = bytearray(bad.read_bytes())
    raw[info.header_offset + 30 + len(info.filename)] = 0xFF  # deflate block type 3 is reserved: zlib.error
    bad.write_bytes(bytes(raw))
    summary = collate(tmp_path, tmp_path / "out")
    assert [p["name"] for p in summary["people"]] == ["ada"], summary
    kinds = [d["kind"] for d in summary["drift"] if d["file"] == "kai/retro-kai-2026-11-28.zip"]
    assert kinds == ["schema_error"], summary["drift"]


def test_collate_ignores_same_named_files_in_a_zip_that_holds_no_retro(tmp_path: Path):
    (tmp_path / "kai").mkdir()
    (tmp_path / "kai" / "discovery.json").write_text(json.dumps(_disc()))
    with zipfile.ZipFile(tmp_path / "kai" / "notes.zip", "w") as zf:
        zf.writestr("a/README.md", "a")
        zf.writestr("b/README.md", "b")
    assert [p["name"] for p in collate(tmp_path, tmp_path / "out")["people"]] == ["kai"]


def test_collate_bounds_an_unfaceted_window_that_overlaps_a_faceted_one(tmp_path: Path):
    faceted = _disc("2026-11-01", "2026-11-28", sessions={"count": 2, "shipyard": {"level": "none"}})
    _run(tmp_path, "w1", "ada", faceted, [_facet("s1"), _facet("s2")])
    _run(tmp_path, "w2", "ada", _disc("2026-11-15", "2026-12-12", sessions={"count": 3, "shipyard": {"level": "none"}}))
    collate(tmp_path, tmp_path / "out")
    (ada,) = json.loads((tmp_path / "out" / "collation.json").read_text())["people"]
    assert ada["sessions"]["without_facets"] == "3 (overlapping windows, upper bound)", ada["sessions"]


def test_collate_matches_a_person_s_folder_to_their_packaged_name(tmp_path: Path):
    disc = json.dumps(_disc())
    (tmp_path / "Ada").mkdir()
    (tmp_path / "Ada" / "discovery.json").write_text(disc)
    (tmp_path / "inbox").mkdir()
    with zipfile.ZipFile(tmp_path / "inbox" / "retro-ada-2026-11-28.zip", "w") as zf:
        zf.writestr("ada-discovery.json", disc)
    summary = collate(tmp_path, tmp_path / "out")
    assert [p["name"] for p in summary["people"]] == ["ada"], summary
    assert [d["kind"] for d in summary["drift"]].count("duplicate") == 1, summary["drift"]
    (tmp_path / "inbox" / "retro-ada-2026-11-28.zip").unlink()
    _run(tmp_path, "w2", "ada", _disc("2026-10-01", "2026-10-31"))
    (ada,) = collate(tmp_path, tmp_path / "out")["people"]
    assert (ada["name"], len(ada["windows"])) == ("ada", 2), ada


def test_collate_reads_a_session_repeated_in_facets_once_and_flags_the_gap(tmp_path: Path):
    _run(tmp_path, "w1", "ada", _disc(sessions={"count": 2, "shipyard": {"level": "none"}}), [_facet("s1")] * 2)
    drift = collate(tmp_path, tmp_path / "out")["drift"]
    mine = [(d["kind"], d["path"], d["detail"]) for d in drift if d["file"] == "w1/ada-facets.jsonl"]
    expected = [("duplicate", "L2", "session already read; first kept"), ("caveat", "$", "facets cover 1/2 sessions")]
    assert mine == expected, drift


def test_collate_skips_directories_named_like_a_retro(tmp_path: Path):
    _run(tmp_path, "w1", "ada", _disc())
    (tmp_path / "x-discovery.json").mkdir()
    (tmp_path / "y.zip").mkdir()
    assert [p["name"] for p in collate(tmp_path, tmp_path / "out")["people"]] == ["ada"]


def test_collate_reports_a_path_that_is_not_a_readable_file(tmp_path: Path):
    _run(tmp_path, "w1", "ada", _disc())
    (tmp_path / "kai").mkdir()
    (tmp_path / "kai" / "kai-discovery.json").symlink_to(tmp_path / "gone.json")
    (tmp_path / "bo.zip").symlink_to(tmp_path / "gone.zip")
    summary = collate(tmp_path, tmp_path / "out")
    assert [p["name"] for p in summary["people"]] == ["ada"], summary
    found = sorted((d["file"], d["kind"], d["detail"]) for d in summary["drift"] if not d["file"].startswith("w1/"))
    expected = [("bo.zip", "schema_error", "not a readable file")]
    expected += [("kai/kai-discovery.json", "schema_error", "not a readable file")]
    assert found == expected, summary["drift"]


SHIP = datetime(2026, 11, 1, tzinfo=UTC)
CHANGE = {
    "id": "one-review",
    "change": "review once per push",
    "goal": "P5",
    "measure": "review_rounds",
    "direction": "down",
    "shipped_version": "1.68.0",
}
SLOW, QUICK = [5, 6, 7, 5, 6, 7, 5, 6, 7, 5], [1, 2, 1, 2, 1, 2, 1, 2, 1, 2]


def _dated(day: int, rounds: int, version: str | None = None, **extra: object) -> dict:
    """A PR opened `day` days from the ship point, on that side's version, and merged in an hour."""
    at = (SHIP + timedelta(days=day)).isoformat()
    versions = [version or ("1.60.0" if day < 0 else "1.68.0")]
    row = {**_pr(f"acme/widgets#{1000 + day}", 10, rounds), "created_at": at, "closed_at": at}
    row["worked_until"] = at
    return {**row, "shipyard_versions": versions, **extra}


def _retro(src: Path, folder: str, name: str, side: str, rounds: list[int], **extra: Any) -> None:
    """One person's retro with a PR a day, the last one four days before the ship point or the first one at it."""
    since, until = ("2026-10-01", "2026-10-31") if side == "before" else ("2026-11-01", "2026-11-30")
    prs = [_dated(i - len(rounds) - 3 if side == "before" else i, n, **extra) for i, n in enumerate(rounds)]
    # Another `ref` per person: a PR belongs to one of them.
    prs = [{**p, "ref": f"{p['ref']}{len(name)}{ord(name[0])}"} for p in prs]
    _run(src, folder, name, _disc(since, until, prs=prs))


def _saved(out: Path) -> list[dict]:
    return json.loads((out / "hypotheses.json").read_text())["hypotheses"]


@pytest.mark.parametrize(
    ("before", "after", "verdict"),
    [(SLOW, QUICK, "moved"), (QUICK * 2, SLOW * 2, "not moved"), (SLOW, SLOW, "not enough evidence")],
)
def test_the_second_collate_checks_what_the_first_one_saved_with_its_retros_archived(tmp_path, before, after, verdict):
    out = tmp_path / "collation"
    _retro(tmp_path, "october", "ada", "before", before)
    first = collate(tmp_path, out, [CHANGE])
    assert [(h["id"], h["verdict"]) for h in first["hypotheses"]] == [("one-review", "not enough evidence")], first
    saved = _saved(out)
    assert saved == [{**CHANGE, "shipped_on": None, "closed": None}], saved

    (tmp_path / "_archive").mkdir()
    (tmp_path / "october").rename(tmp_path / "_archive" / "october")
    _retro(tmp_path, "november", "ada", "after", after)
    second = collate(tmp_path, out)

    (found,) = second["hypotheses"]
    assert (found["verdict"], found["before"]["n"], found["after"]["n"]) == (verdict, len(before), len(after)), found
    assert _saved(out) == saved, "a collate without updates keeps the entry as it was"
    assert json.loads((out / "collation.json").read_text())["hypotheses"] == second["hypotheses"]
    (ada,) = json.loads((out / "collation.json").read_text())["people"]
    assert (ada["outcomes"]["merged_prs"], len(ada["windows"])) == (len(after), 1), "the archive counts nowhere else"
    assert f"- {verdict}: one-review [P5], review once per push" in Path(second["collation_md"]).read_text()


def test_the_result_says_what_it_left_out_and_that_cloud_ships_are_not_in_it(tmp_path: Path):
    _retro(tmp_path, "w1", "ada", "before", SLOW)
    _retro(tmp_path, "w2", "ada", "after", QUICK)
    _retro(tmp_path, "w3", "bo", "after", [9, 9], version="1.68.0+1a2b3c4d")
    with zipfile.ZipFile(tmp_path / "retro-anonymous-2026-11-30.zip", "w") as zf:
        zf.writestr("anonymous-discovery.json", json.dumps(_disc(prs=[_dated(3, 9, ref="acme/widgets#1")])))
    (found,) = collate(tmp_path, tmp_path / "out", [CHANGE])["hypotheses"]
    assert (found["verdict"], found["people"]) == ("moved", 1), found
    md = (tmp_path / "out" / "collation.md").read_text()
    section = md[md.index("## Hypotheses") : md.index("## Outcomes")]
    assert md.index("## Drift") < md.index("## Hypotheses"), md
    assert "left out: a checkout 2, no stable name 1\n" in section, section
    assert "before 10 (median 6.0), after 10 (median 1.5), 1 people" in section, section
    assert section.rstrip().endswith("Ships in cloud sessions are left out of these numbers."), section


def test_a_v2_window_beside_a_hypothesis_pools_as_before_with_no_new_drift(tmp_path: Path):
    _run(tmp_path, "w1", "ada", _v2())
    plain = collate(tmp_path, tmp_path / "plain")
    (found,) = collate(tmp_path, tmp_path / "out", [CHANGE])["hypotheses"]
    assert found["left_out"] == {"no date": 1}, found
    bodies = [json.loads((tmp_path / d / "collation.json").read_text()) for d in ("plain", "out")]
    assert [b.pop("hypotheses") for b in bodies] == [[], [found]]
    assert bodies[0] == bodies[1], "every pooled number and the drift are the same"
    assert "## Hypotheses\n\n- none\n" in Path(plain["collation_md"]).read_text()
    assert not (tmp_path / "plain" / "hypotheses.json").exists()


def test_collating_again_gives_the_same_verdicts_and_leaves_the_record_alone(tmp_path: Path):
    _retro(tmp_path, "w1", "ada", "before", SLOW)
    _retro(tmp_path, "w2", "ada", "after", QUICK)
    out = tmp_path / "out"
    first = collate(tmp_path, out, [CHANGE])
    record, md = (out / "hypotheses.json").read_bytes(), (out / "collation.md").read_bytes()
    assert collate(tmp_path, out) == first
    assert collate(tmp_path, out, [CHANGE]) == first
    assert ((out / "hypotheses.json").read_bytes(), (out / "collation.md").read_bytes()) == (record, md)


def test_a_record_it_cannot_read_is_reported_and_never_overwritten(tmp_path: Path):
    _run(tmp_path, "w1", "ada", _disc())
    out = tmp_path / "out"
    out.mkdir()
    (out / "hypotheses.json").write_text("{torn")
    summary = collate(tmp_path, out)
    assert [(d["file"], d["kind"]) for d in summary["drift"] if d["file"] == "hypotheses.json"] == [
        ("hypotheses.json", "schema_error")
    ], summary["drift"]
    assert summary["hypotheses"] == []
    with pytest.raises(ValueError, match="nothing was saved"):
        collate(tmp_path, out, [CHANGE])
    assert (out / "hypotheses.json").read_text() == "{torn"


def test_the_record_is_locked_from_its_read_to_its_write_and_only_for_an_update(tmp_path, monkeypatch):
    _run(tmp_path, "w1", "ada", _disc())
    out = tmp_path / "out"
    lock = out / "hypotheses.json.lock"
    held = []

    def watched(name: str) -> None:
        real = getattr(retro_hypotheses, name)

        def call(*args: Any) -> Any:
            try:
                with lock.open("a") as handle:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except (BlockingIOError, FileNotFoundError) as e:
                held.append((name, type(e).__name__))
            return real(*args)

        monkeypatch.setattr(retro_hypotheses, name, call)

    watched("load")
    watched("save")
    collate(tmp_path, out)
    assert (held, lock.exists()) == ([("load", "FileNotFoundError")], False), "no update, so no lock"
    collate(tmp_path, out, [CHANGE])
    assert held[1:] == [("load", "BlockingIOError"), ("save", "BlockingIOError")], held


@pytest.mark.parametrize(
    ("truncated", "measure", "left_out"),
    [
        (["reviews"], "review_rounds", {"no number": 10}),
        (["commits"], "ci_failed_commits", {"no number": 10}),
        (["files", "commits.contexts"], "ci_failed_commits", {"no number": 10}),
        (["commits"], "review_rounds", {}),
        (["files"], "review_rounds", {}),
        (["files"], "ci_failed_commits", {}),
    ],
)
def test_a_count_github_did_not_give_whole_is_no_number(tmp_path: Path, truncated, measure, left_out):
    def outcome(rounds: int, **extra: object) -> dict:
        return {"state": "MERGED", "hours_to_merge": 1.0, "review_rounds": rounds, "ci_failed_commits": rounds, **extra}

    before = [_dated(-13 + i, 0, outcome=outcome(n)) for i, n in enumerate(SLOW)]
    after = [_dated(i, 0, outcome=outcome(n, truncated=[])) for i, n in enumerate(QUICK)]
    cut = [_dated(20 + i, 0, outcome=outcome(0, truncated=truncated)) for i in range(10)]
    _run(tmp_path, "w1", "ada", _disc("2026-10-01", "2026-12-31", prs=[*before, *after, *cut]))
    (found,) = collate(tmp_path, tmp_path / "out", [{**CHANGE, "measure": measure}])["hypotheses"]
    assert (found["verdict"], found["left_out"]) == ("moved", left_out), found
    assert found["after"]["n"] == (10 if left_out else 20), found


def test_closing_saves_the_teams_verdict_which_later_retros_do_not_change(tmp_path: Path):
    _retro(tmp_path, "w1", "ada", "before", SLOW)
    _retro(tmp_path, "w2", "ada", "after", QUICK)
    out = tmp_path / "out"
    (closing,) = collate(tmp_path, out, [CHANGE, {"id": "one-review", "close": True}])["hypotheses"]
    (entry,) = _saved(out)
    assert set(entry["closed"]) == {"on", "verdict", "why", "before", "after"}, entry
    assert (entry["closed"]["verdict"], entry["closed"]["after"]) == ("moved", {"n": 10, "median": 1.5}), entry
    assert "ada" not in json.dumps(entry) and closing["closed"] == entry["closed"], entry

    record = (out / "hypotheses.json").read_bytes()
    _retro(tmp_path, "w3", "bo", "before", QUICK)
    _retro(tmp_path, "w4", "bo", "after", SLOW * 2)
    assert collate(tmp_path, out)["hypotheses"] == []
    assert (out / "hypotheses.json").read_bytes() == record
    with pytest.raises(ValueError, match="'one-review' is closed"):
        collate(tmp_path, out, [{"id": "one-review", "close": True}])
    assert (out / "hypotheses.json").read_bytes() == record


def test_a_saved_change_is_redacted_and_a_name_in_it_is_a_leak(tmp_path: Path):
    _run(tmp_path, "w1", "ada", _disc())
    out = tmp_path / "out"
    change = "route plans as Ada asked, see /home/someone/x or mail a@example.com"
    summary = collate(tmp_path, out, [{**CHANGE, "change": change}, {**CHANGE, "id": "clean"}])
    leak = {"file": "hypotheses.json", "kind": "name", "id": "one-review"}
    assert summary["leaks"] == [leak] == json.loads((out / "collation.json").read_text())["leaks"], summary["leaks"]
    assert _saved(out)[0]["change"] == "route plans as Ada asked, see [redacted path] or mail [redacted email]"


def test_no_cost_amount_reaches_any_output(tmp_path: Path):
    def cost(usd: float) -> dict:
        return {"tokens": {"usd_estimate": usd}}

    _retro(tmp_path, "w1", "ada", "before", SLOW, **cost(987.65))
    _retro(tmp_path, "w2", "ada", "after", QUICK, **cost(123.45))
    update = {**CHANGE, "id": "cheaper", "measure": "cost_usd", "change": "stop at $50 a run", "close": True}
    out = tmp_path / "out"
    summary = collate(tmp_path, out, [update])
    (found,) = summary["hypotheses"]
    assert found["change_percent"] == -88 and found["before"]["n"] == 10, found
    texts = [
        json.dumps(summary),
        *((out / f).read_text() for f in ("collation.md", "collation.json", "hypotheses.json")),
    ]
    for text in texts:
        assert not [x for x in ("987", "123.4", "$50", "864") if x in text], text


def test_an_archive_reports_each_bad_file_and_still_gives_the_good_ones(tmp_path: Path):
    _retro(tmp_path, "w2", "ada", "after", QUICK)
    _retro(tmp_path, "_archive/w1", "ada", "before", SLOW)
    archive = tmp_path / "_archive"
    (archive / "broken.zip").write_bytes(b"not a zip")
    with zipfile.ZipFile(archive / "twins.zip", "w") as zf:
        for folder in ("a", "b"):
            zf.writestr(f"{folder}/bo-discovery.json", json.dumps(_disc()))
    for folder in ("2026-10-01_2026-10-31", "torn"):
        (archive / folder).mkdir()
    (archive / "2026-10-01_2026-10-31" / "discovery.json").write_text(json.dumps(_disc()))
    (archive / "torn" / "discovery.json").write_text("{")
    for unread in ("_draft", "_archive/_draft", "_draft/_archive", "out/_archive"):
        _retro(tmp_path, unread, "ada", "before", [99] * 9)
        (tmp_path / unread / "broken.zip").write_bytes(b"not a zip")

    plain = collate(tmp_path, tmp_path / "out")["drift"]
    summary = collate(tmp_path, tmp_path / "out", [CHANGE])

    added = [d for d in summary["drift"] if d not in plain]
    assert [(d["file"], d["detail"].split(":")[0]) for d in added] == [
        ("_archive/broken.zip", "not a readable zip"),
        ("_archive/twins.zip", "holds two files named bo-discovery.json"),
        ("_archive/2026-10-01_2026-10-31/discovery.json", "names no person"),
        ("_archive/torn/discovery.json", "not JSON"),
    ], added
    (found,) = summary["hypotheses"]
    assert (found["verdict"], found["before"]) == ("moved", {"n": 10, "median": 6.0}), found


def test_a_hypothesis_reads_the_approved_copy_of_a_window_wherever_it_lies(tmp_path: Path):
    """Both copies hold one window and one `generated_at`; the live one was never approved."""
    _retro(tmp_path, "w1", "ada", "before", SLOW)
    _run(tmp_path, "w2", "ada", _disc(prs=[_dated(i, 1) for i in range(10)], approval={"status": "pending"}))
    plain = collate(tmp_path, tmp_path / "plain", [CHANGE])
    _run(tmp_path, "_archive/w2", "ada", _disc(prs=[_dated(i, 2) for i in range(10)]))
    both = collate(tmp_path, tmp_path / "both", [CHANGE])
    assert [s["hypotheses"][0]["after"] for s in (plain, both)] == [{"n": 10, "median": 1}, {"n": 10, "median": 2}]
    bodies = [json.loads((tmp_path / d / "collation.json").read_text()) for d in ("plain", "both")]
    for body in bodies:
        del body["hypotheses"]
    assert bodies[0] == bodies[1], "every pooled number and the drift are the same"


def test_unnamed_zips_in_an_archive_are_not_one_person(tmp_path: Path):
    _run(tmp_path, "w1", "ada", _disc())
    (tmp_path / "_archive").mkdir()
    for name, side, rounds in (("bo", -12, SLOW), ("cy", 0, QUICK)):
        with zipfile.ZipFile(tmp_path / "_archive" / f"{name}.zip", "w") as zf:
            prs = [_dated(side + i, n) for i, n in enumerate(rounds)]
            zf.writestr("discovery.json", json.dumps(_disc(prs=prs)))
    (found,) = collate(tmp_path, tmp_path / "out", [CHANGE])["hypotheses"]
    assert (found["people"], found["left_out"]) == (0, {"rows on one side only": 20}), found


@pytest.mark.parametrize(
    ("until", "made", "tz", "counted"),
    [
        ("2026-11-10", "2026-11-10T01:00:00+00:00", "UTC", 7),
        ("2026-11-10", "2026-12-24T01:00:00+00:00", "UTC", 8),
        ("2026-11-10", "2026-12-24T01:00:00+00:00", "Pacific/Auckland", 7),
        ("2026-11-10", "2026-12-24T01:00:00+00:00", "Not/AZone", 0),
        ("9999-12-31", "2026-12-24T01:00:00+00:00", "UTC", 0),
    ],
)
def test_follow_up_ends_when_the_retro_read_the_pr_or_its_window_ended(tmp_path, until, made, tz, counted):
    """PRs open at midnight UTC each day from the ship point; each needs three whole days before the read."""
    _retro(tmp_path, "w1", "ada", "before", SLOW)
    disc = _disc("2026-11-01", until, prs=[_dated(i, n) for i, n in enumerate(QUICK)])
    _run(tmp_path, "w2", "ada", {**disc, "generated_at": made, "window": {**disc["window"], "tz": tz}})
    (found,) = collate(tmp_path, tmp_path / "out", [CHANGE])["hypotheses"]
    assert found["after"]["n"] == counted, found
    assert sum(found["left_out"].values()) == 20 - counted - found["before"]["n"], found


def test_session_measures_read_the_signals_and_the_newest_window_wins(tmp_path: Path):
    def signal(day: int, errors: dict[str, int]) -> dict:
        at = (SHIP + timedelta(days=day)).isoformat()
        version = "1.60.0" if day < 0 else "1.68.0"
        return {"session": f"s{day}", "started_at": at, "shipyard_versions": [version], "tool_errors": errors}

    before = [signal(-1 - i, {"Bash": 3 + i % 3, "Edit": 1}) for i in range(9)]
    after = [signal(i, {"Bash": i % 2}) for i in range(9)]
    stale = [signal(i, {"Bash": 50}) for i in range(9)]

    def disc(since: str, until: str, *signals: dict) -> dict:
        return _disc(since, until, shipyard_feedback={"signals": {"sessions": list(signals)}})

    _run(tmp_path, "w1", "ada", disc("2026-10-01", "2026-11-14", *before, *stale))
    _run(tmp_path, "w2", "ada", disc("2026-11-01", "2026-11-28", *after))
    update = {**CHANGE, "measure": "tool_errors"}
    (found,) = collate(tmp_path, tmp_path / "out", [update])["hypotheses"]
    assert (found["verdict"], found["before"], found["after"]) == (
        "moved",
        {"n": 9, "median": 5},
        {"n": 9, "median": 0},
    ), found


def test_the_tool_saves_a_hypothesis_changes_only_named_fields_and_refuses_an_unknown_one(tmp_path: Path):
    _run(tmp_path, "w1", "ada", _disc())
    out = tmp_path / "out"
    unshipped = {k: v for k, v in CHANGE.items() if k != "shipped_version"}
    server.retro_collate(str(tmp_path), str(out), [server.Hypothesis.model_validate(unshipped)])
    shipped = server.Hypothesis.model_validate({"id": "one-review", "shipped_on": "2026-11-01"})
    found = server.retro_collate(str(tmp_path), str(out), [shipped])["hypotheses"]
    assert _saved(out) == [{**unshipped, "shipped_version": None, "shipped_on": "2026-11-01", "closed": None}], found
    with pytest.raises(ValidationError, match="ship_date"):
        server.Hypothesis.model_validate({"id": "one-review", "ship_date": "2026-11-01"})
    with pytest.raises(ValidationError, match="goal"):
        server.Hypothesis.model_validate({**CHANGE, "goal": "speed"})
    with pytest.raises(server.ToolError, match="'new' is new and needs change"):
        server.retro_collate(str(tmp_path), str(out), [server.Hypothesis(id="new")])
