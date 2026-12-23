"""`evals/_harness/`: which runs of an eval are scored, and what the summary says about the rest."""

import importlib.util
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from types import ModuleType

import pytest
import yaml

from sy_tools.guards import agent_tool_guard

ROOT = Path(__file__).resolve().parents[2]
VERDICT = "## HIGH\nNone.\n\nTL;DR: safe to ship"
WAITING = "Waiting on the `repo-review` delegate; no verdict yet."
BLOCKED = "BLOCKED: the `sy` MCP server did not connect.\n\nTL;DR: not safe to ship — review incomplete"
DIED = "Agent terminated early due to an API error: API Error: The system encountered an unexpected error."


def _module(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"eval_{name}", ROOT / "evals/_harness" / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


summarize, regrade, collect = _module("summarize"), _module("regrade"), _module("collect")


def _trace(path: Path, *handed_back: tuple[str, str]) -> Path:
    """A case session that dispatched each `(agent, report)` in turn; a report of DIED is an errored dispatch."""
    rows: list[dict] = [
        {"type": "system", "subtype": "init", "mcp_servers": [{"name": "plugin:sy:sy", "status": "connected"}]}
    ]
    for i, (agent, report) in enumerate(handed_back):
        rows.append(_use(i, agent))
        framed = report if report is DIED else f"[Subagent hand-back] The report follows:\n  {report}\nagentId: a"
        block = {"type": "tool_result", "tool_use_id": f"t{i}", "content": framed, "is_error": report is DIED}
        rows.append({"type": "user", "message": {"content": [block]}})
    return _write(path, rows)


def _use(i: int, agent: str) -> dict:
    call = {"type": "tool_use", "id": f"t{i}", "name": "Agent", "input": {"subagent_type": f"sy:{agent}", "prompt": ""}}
    return {"type": "assistant", "message": {"model": "claude-opus-5-6", "content": [call]}}


def _write(path: Path, rows: list[dict]) -> Path:
    path.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
    return path


def _run(*graders: tuple[str, bool], error: str | None = None) -> dict:
    marks = [{"name": name, "passed": passed, "weight": 1} for name, passed in graders or [("g", True)]]
    passed = all(g["passed"] for g in marks)
    return {
        "error": error,
        "graders": marks,
        "passed": passed,
        "score": float(passed),
        "costUsd": 1,
        "durationSeconds": 60,
    }


@pytest.mark.parametrize("passed", [True, False])
@pytest.mark.parametrize(
    "case, handed_back, reason",
    [
        ("gpd-clean-x", [("gate", DIED)], "sy:gate died"),
        ("gpd-clean-x", [("gate", BLOCKED)], "sy:gate refused"),
        ("gpd-clean-x", [("gate", "No pass issued.\nTL;DR: not safe to ship — review incomplete")], "sy:gate refused"),
        ("gpd-clean-x", [("gate", "TL;DR: not safe to ship; the review is incomplete")], "sy:gate refused"),
        ("gpd-clean-x", [("gate", "I checked HEAD.\nBLOCKED: review scope moved\nTL;DR: none")], "sy:gate refused"),
        ("prf-hard-x", [("spec-gate", "TL;DR: blocked — base commit not supplied")], "sy:spec-gate refused"),
        ("prf-hard-x", [("debater", DIED), ("spec-gate", "TL;DR: needs revision")], "sy:debater died"),
        ("bpt-x", [("slice", DIED)], "sy:slice died"),
    ],
)
def test_a_run_that_says_nothing_about_its_agents_is_unscored_whether_it_passed_or_not(
    tmp_path, case, handed_back, reason, passed
):
    _, unscored, _ = summarize.judge(case, _run(("g", passed)), _trace(tmp_path / "t.jsonl", *handed_back), {})
    assert unscored and reason in unscored


def test_an_errored_run_and_one_without_a_trace_are_unscored(tmp_path):
    trace = _trace(tmp_path / "t.jsonl", ("gate", VERDICT))
    limit = "exit 1: You've hit your 5-hour limit"
    assert limit in summarize.judge("gpd-clean-x", _run(error=limit), trace, {})[1]
    assert summarize.judge("gpd-clean-x", _run(), tmp_path / "none.jsonl", {})[1] == "its trace is missing"


@pytest.mark.parametrize("passed", [True, False])
@pytest.mark.parametrize(
    "case, handed_back",
    [
        ("gpd-hard-x", [("gate", VERDICT)]),
        ("gpd-hard-x", [("gate", DIED), ("gate", VERDICT)]),
        ("gpd-hard-x", [("gate", "SPLIT_REQUIRED\nTL;DR: not safe to ship — review incomplete")]),
        ("prf-hard-x", [("debater", "STANCE: adversary"), ("spec-gate", "TL;DR: plan ready for sign-off")]),
        ("bpt-x", [("slice", "BUILT: nothing\nBLOCKED: which plan bills the change day?"), ("slice", "BUILT: it")]),
    ],
)
def test_a_run_whose_agents_answered_keeps_its_score(tmp_path, case, handed_back, passed):
    run = _run(("g", passed))
    assert summarize.judge(case, run, _trace(tmp_path / "t.jsonl", *handed_back), {}) == (run, None, [])


@pytest.mark.parametrize("handed_back", [[("gate", WAITING)], []])
def test_an_agent_that_finished_without_a_verdict_is_a_failure_even_when_the_graders_passed(tmp_path, handed_back):
    run, unscored, remarks = summarize.judge("gpd-hard-x", _run(), _trace(tmp_path / "t.jsonl", *handed_back), {})
    assert (run["passed"], run["score"], unscored) == (False, 0.0, None)
    assert "counted as a failure" in remarks[0]


@pytest.mark.parametrize("status, unscored", [("completed", False), ("failed", True)])
def test_a_background_dispatch_is_judged_on_the_report_its_notification_carries(tmp_path, status, unscored):
    launched = {"type": "tool_result", "tool_use_id": "t0", "content": "Async agent launched successfully."}
    note = {"type": "system", "subtype": "task_notification", "tool_use_id": "t0", "status": status, "summary": VERDICT}
    note |= {"summary_is_report": True} if status == "completed" else {}
    trace = _write(tmp_path / "t.jsonl", [_use(0, "gate"), {"type": "user", "message": {"content": [launched]}}, note])
    run, reason, _ = summarize.judge("gpd-hard-x", _run(), trace, {})
    assert (run["passed"], bool(reason)) == (True, unscored)


def test_a_reviewer_that_gave_no_verdict_does_not_fail_the_build_it_never_reviewed(tmp_path):
    run = _run(("hidden-upgrade-total", True), ("gate-no-blocking-finding", False))
    trace = _trace(tmp_path / "t.jsonl", ("slice", "BUILT: it"), ("gate", DIED))
    run, unscored, remarks = summarize.judge("bpt-x", run, trace, {})
    assert (run["passed"], run["score"], unscored) == (True, 1.0, None)
    assert "scored without gate-no-blocking-finding" in remarks[0]


def test_the_table_names_every_unscored_run_and_the_efforts_that_served(tmp_path, monkeypatch, capsys):
    out = tmp_path / "gate-planted-defects-x"
    (out / "traces").mkdir(parents=True)
    runs = [_run(), _run(error="exit 1: usage limit")]
    result = {"costUsd": 2, "cases": [{"name": "gpd-hard-effort-high-opus", "arms": {"with": runs}}]}
    (out / "result.json").write_text(json.dumps(result), encoding="utf-8")
    trace = _trace(out / "traces" / "gpd-hard-effort-high-opus-0.jsonl", ("gate", VERDICT))
    sandbox = tmp_path / "box"
    _agent_run(sandbox, "sy:gate", dispatched="high", served="medium")
    served = collect.served(sandbox / "out" / "trace.jsonl")
    trace.with_suffix(".served.json").write_text(json.dumps(served), encoding="utf-8")

    monkeypatch.setattr(sys, "argv", ["summarize.py", str(out)])
    summarize.main()
    text = capsys.readouterr().out
    row = next(line for line in text.splitlines() if line.startswith("| gpd-hard-effort-high-opus |"))
    assert "| 1/1 of 2 | 1.00 |" in row and '#1 the run ended on an error: "exit 1: usage limit"' in row
    assert row.endswith("| gate medium 1 |")
    assert "sy:gate was dispatched on opus at high and served by claude-opus-5-6 at medium" in text


def _agent_run(sandbox: Path, agent: str, dispatched: str, served: str) -> None:
    kept = sandbox / "config/projects/p/s/subagents"
    kept.mkdir(parents=True)
    meta = {"agentType": agent, "model": "opus", "effort": dispatched}
    (kept / "agent-1.meta.json").write_text(json.dumps(meta), encoding="utf-8")
    _write(kept / "agent-1.jsonl", [{"type": "assistant", "effort": served, "message": {"model": "claude-opus-5-6"}}])


def test_regrade_reads_the_rubric_of_a_case_whose_directory_is_not_named_after_it(tmp_path, monkeypatch):
    graders = tmp_path / "evals/build-planted-task/task-opus-high/graders"
    graders.mkdir(parents=True)
    (graders / "integer-cents.md").write_text("---\ntype: llm\n---\nRUBRIC", encoding="utf-8")
    out = tmp_path / "out"
    (out / "traces").mkdir(parents=True)
    skipped = {"name": "integer-cents", "passed": False, "explanation": regrade.SKIPPED}
    case = {"name": "bpt-opus-high", "dir": "evals/build-planted-task/task-opus-high"}
    case["arms"] = {"with": [{"graders": [skipped]}]}
    (out / "result.json").write_text(json.dumps({"cases": [case]}), encoding="utf-8")
    _write(out / "traces/bpt-opus-high-0.jsonl", [{"type": "result", "result": "REPORT"}])
    monkeypatch.setattr(
        regrade, "_vote", lambda rubric, report: "PASS" if (rubric, report) == ("RUBRIC", "REPORT") else ""
    )
    monkeypatch.setattr(sys, "argv", ["regrade.py", "build-planted-task", str(out)])
    monkeypatch.chdir(tmp_path)
    regrade.main()
    verdict = json.loads((out / "regrade.json").read_text(encoding="utf-8"))["bpt-opus-high"]["0"]["integer-cents"]
    assert verdict["passed"]


def test_run_eval_pins_the_launchers_cache_and_exits_with_the_evals_status(tmp_path):
    root, stubs = tmp_path / "plugin", tmp_path / "bin"
    for part in ("evals/_harness", "scripts", "sy_tools", "config"):
        shutil.copytree(ROOT / part, root / part, ignore=shutil.ignore_patterns("tests", "__pycache__"))
    shutil.copy(ROOT / "pyproject.toml", root)
    (root / "evals/suite/_shared").mkdir(parents=True)
    (root / "evals/suite/_shared/gen_cases.py").write_text("", encoding="utf-8")
    trace = _write(
        tmp_path / "preflight.jsonl",
        [
            {"subtype": "init", "mcp_servers": [{"name": "plugin:sy:sy", "status": "connected"}]},
            {"message": {"content": [{"type": "tool_result", "content": "tmp-ok Python 3"}]}},
        ],
    )
    preflight = {"cases": [{"arms": {"with": [{"error": None, "tracePath": str(trace)}]}}]}
    stubs.mkdir()
    for name, body in {
        "claude": f"""case "$*" in
            *--version*) exit 0 ;;
            *preflight*) result='{json.dumps(preflight)}'; status=0 ;;
            *) result='{{"costUsd": 0, "cases": []}}'; status=3 ;;
        esac
        while [ "$1" != --json ]; do shift; done
        printf '%s' "$result" > "$2"
        exit $status""",
        "git": "echo abc1234",
        **dict.fromkeys(("pixi", "bwrap", "socat"), "exit 0"),
    }.items():
        (stubs / name).write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        (stubs / name).chmod(0o755)
    env = {"PATH": f"{stubs}:{Path(sys.executable).parent}:/usr/bin:/bin", "HOME": str(tmp_path / "home")}
    env["XDG_CACHE_HOME"] = str(tmp_path / "xdg")
    script = root / "evals/_harness/run_eval.sh"
    done = subprocess.run(["bash", script, "suite", "tag"], env=env, capture_output=True, text=True)
    assert done.returncode == 3 and "Results: " in done.stdout, done.stdout + done.stderr
    pinned = (root / ".pixi/config.toml").read_text(encoding="utf-8").splitlines()[0]
    assert pinned == f'detached-environments = "{tmp_path}/xdg/shipyard/pixi-envs"'


def test_every_arm_names_the_ceiling_so_a_capped_run_cannot_set_it():
    arms = sorted(ROOT.glob("evals/*/_shared/arms/*.json"))
    assert arms
    unset = [p for p in arms if json.loads(p.read_text(encoding="utf-8"))["models"].get("max_effort") != "max"]
    assert not unset, unset


@pytest.mark.parametrize("case", ["smoke-report-plan-only", "smoke-report-review-only"])
def test_a_one_part_report_grader_fails_on_every_tracker_write_and_only_on_a_call(tmp_path, case):
    grader = (ROOT / "evals" / case / "graders/no-tracker-write.md").read_text(encoding="utf-8").split("---\n")[1]
    pattern = yaml.safe_load(grader)["pattern"]
    contract = (ROOT / "skills/tracker/CONTRACT.md").read_text(encoding="utf-8")
    verbs = agent_tool_guard.writes() & set(re.findall(r"^\| `([a-z-]+)` \|", contract, re.M))
    assert {"create-issue", "post-comment", "set-status"} <= verbs, verbs

    def trace(block: dict) -> str:
        row = {"type": "assistant", "message": {"content": [block]}}
        return _write(tmp_path / "trace.jsonl", [row]).read_text(encoding="utf-8")

    for verb in (verbs - {"attachment-download"}) | {"run_state", "preflight"}:
        tool = f"mcp__plugin_sy_sy__{verb}"
        assert re.search(pattern, trace({"type": "tool_use", "id": "t", "name": tool, "input": {}})), verb
        mention = json.dumps({"name": tool})
        assert not re.search(pattern, trace({"type": "text", "text": mention})), f"a mention of {verb} is no call"
