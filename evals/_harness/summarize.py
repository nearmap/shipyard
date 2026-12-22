"""Summarize one `claude plugin eval` results directory: a per-case table, with harness failures kept out of it.

Usage: python evals/_harness/summarize.py <results dir>
(holds result.json, and traces/<case>-<i>.jsonl and .served.json, which collect.py writes)

A run is unscored, passed or failed, when its score cannot say anything about the agents under test (`SUITES`): the run
ended on an error, its trace is missing, one of those agents died and was not dispatched again, or the agent that owes
the verdict refused to review. The table and the notes say which run and why. An agent that ran to its end and handed
back no verdict is a failure at score 0, because the graders then read only the caller's narration. A run whose LLM
graders the cost ceiling skipped is unscored, unless regrade.py has re-graded it from its trace (regrade.json).

The dispatches column counts each `Agent` dispatch by agent type over a case's scored runs, the models column counts
replies by model, and the efforts column counts agent runs by the effort that served them, so an arm whose config did
not take effect shows. A suite that has a `_shared/score.py` adds that module's `section` over the scored runs. Writes
summary.md beside result.json and prints it.
"""

from __future__ import annotations

from collections import Counter
import dataclasses
import importlib.util
import json
from pathlib import Path
import re
import statistics
import sys
from types import ModuleType

EVALS = Path(__file__).resolve().parent.parent
SKIPPED = "skipped: cost ceiling"


@dataclasses.dataclass(frozen=True)
class Suite:
    """What one suite's runs can show, by agent type without its `sy:`.

    `under_test` agents must not die. `verdict` is the one that owes a verdict. `reviewer` is an agent that only grades
    the result, with the grader that reads it.
    """

    under_test: tuple[str, ...]
    verdict: str | None = None
    reviewer: tuple[str, str] | None = None


SUITES = {
    "gpd": Suite(under_test=("gate",), verdict="gate"),
    "prf": Suite(under_test=("debate", "debater", "spec-gate"), verdict="spec-gate"),
    "bpt": Suite(under_test=("slice",), reviewer=("gate", "gate-no-blocking-finding")),
}

_VERDICT = re.compile(r"^\W*(?:TL;DR\b|(?:not )?safe to ship\b|ready for sign-off\b|needs revision\b)", re.I | re.M)
_REFUSED = re.compile(r"\A\W*BLOCKED\b|^[\s*_#`]*BLOCKED:(?!\W*none\b)|^\W*TL;DR\W+(?i:blocked)\b", re.M)
_INCOMPLETE = re.compile(r"^\W*TL;DR.*(?<!repo-)\breview (?:is |was )?incomplete\b", re.M | re.I)


@dataclasses.dataclass(frozen=True)
class Return:
    """What one dispatch of an agent handed back; `died` when it errored instead of finishing."""

    prompt: str
    text: str
    died: bool = False

    @property
    def has_verdict(self) -> bool:
        return not self.died and bool(_VERDICT.search(self.text))

    @property
    def refused(self) -> bool:
        """A `BLOCKED` return, or a review its agent calls incomplete; a `SPLIT_REQUIRED` one is a partial answer."""
        if self.died:
            return False
        if not self.has_verdict:
            return bool(re.search(r"^\W*BLOCKED\b", self.text, re.M))
        incomplete = _INCOMPLETE.search(self.text) and "SPLIT_REQUIRED" not in self.text
        return bool(_REFUSED.search(self.text) or incomplete)


def main() -> None:
    out = Path(sys.argv[1])
    result = json.loads((out / "result.json").read_text(encoding="utf-8"))
    rows, notes, scored_runs = [], [], []
    regraded = (
        json.loads((out / "regrade.json").read_text(encoding="utf-8")) if (out / "regrade.json").is_file() else {}
    )
    for case in result["cases"]:
        name, runs = case["name"], case["arms"]["with"]
        scored, unscored = [], []
        dispatched, models, efforts = Counter(), Counter(), Counter()
        for i, run in enumerate(runs):
            trace = out / "traces" / f"{name}-{i}.jsonl"
            if not run["error"] and trace.is_file() and not _sy_connected(trace):
                notes.append(f"- {name} run {i}: the sy MCP server did not connect")
            run, reason, remarks = judge(name, run, trace, regraded.get(name, {}).get(str(i), {}))
            notes += [f"- {name} run {i}: {remark}" for remark in remarks]
            if reason:
                unscored.append(f"#{i} {reason}")
                notes.append(f"- {name} run {i}: unscored, {reason}")
                continue
            scored.append(run)
            answer = _answer(returns(trace, SUITES[_prefix(name)].under_test[-1]))
            scored_runs.append((name, i, answer.prompt if answer else "", answer.text if answer else "", run))
            dispatched += _dispatches(trace)
            models += _models(trace)
            served = _served(trace)
            efforts += Counter(f"{a['agent'].removeprefix('sy:')} {'+'.join(a['efforts']) or '?'}" for a in served)
            notes += [f"- {name} run {i}: {_mismatch(a)}" for a in served if a["mismatch"]]
        shown = _counts(efforts) if efforts or not dispatched else "not recorded"
        rows.append(
            f"{_row(name, scored, len(runs))} {'; '.join(unscored) or '-'} | {_counts(dispatched)} | "
            f"{_counts(models)} | {shown} |"
        )
    md = [
        f"# {out.name}",
        "",
        f"Total cost ${result['costUsd']:.2f}.",
        "",
        *(
            [f"**Partial result ({result.get('partialReason')}).** Cases that never ran are not in the table.", ""]
            if result.get("partial")
            else []
        ),
        "| case | passed | mean score | mean $ | mean min | unscored | dispatches | models | efforts served |",
        "|---|---|---|---|---|---|---|---|---|",
        *rows,
    ]
    if scorer := _suite_scorer(out):
        md += scorer.section(scored_runs)
    md += ["", "## Harness notes", "", *notes] if notes else []
    text = "\n".join(md) + "\n"
    (out / "summary.md").write_text(text, encoding="utf-8")
    print(text)


def judge(case: str, run: dict, trace: Path, regraded: dict[str, dict]) -> tuple[dict, str | None, list[str]]:
    """The run as it should be scored, the reason it is unscored if it is, and what else its reader must know.

    `regraded` holds regrade.py's verdicts for this run by grader name.
    """
    if run["error"]:
        return run, f"the run ended on an error: {_quote(run['error'])}", []
    if not trace.is_file():
        return run, "its trace is missing", []
    suite = SUITES[_prefix(case)]
    for agent in suite.under_test:
        answer = _answer(returns(trace, agent))
        if answer and answer.died:
            return run, f"sy:{agent} died: {_quote(answer.text)}", []
        if answer and agent == suite.verdict and answer.refused:
            return run, f"sy:{agent} refused to review: {_quote(answer.text)}", []
        if agent == suite.verdict and not (answer and answer.has_verdict):
            said = f"no verdict: {_quote(answer.text)}" if answer else "nothing"
            return (
                {**run, "passed": False, "score": 0.0},
                None,
                [f"counted as a failure, sy:{agent} handed back {said}"],
            )
    remarks = []
    if suite.reviewer:
        agent, grader = suite.reviewer
        answer = _answer(returns(trace, agent))
        if answer and (answer.refused or not answer.has_verdict):
            run = _rescored(run, [g for g in run["graders"] if g["name"] != grader])
            remarks.append(f"scored without {grader}, sy:{agent} gave no verdict on the build: {_quote(answer.text)}")
    skipped = {g["name"] for g in run["graders"] if g.get("explanation") == SKIPPED}
    if skipped - regraded.keys():
        return run, "the cost ceiling skipped its LLM graders", remarks
    if skipped:
        graders = [
            {**g, "passed": regraded[g["name"]]["passed"]} if g["name"] in skipped else g for g in run["graders"]
        ]
        return _rescored(run, graders), None, [*remarks, "scored from regrade.json"]
    return run, None, remarks


def returns(trace: Path, agent: str) -> list[Return]:
    """Every hand-back of the case session's own dispatches of `agent`, in order, a background one's included."""
    prompts: dict[str, str] = {}
    found: list[Return] = []
    for row in _rows(trace):
        if row.get("subtype") == "task_notification" and row.get("tool_use_id") in prompts:
            died = row["status"] != "completed"
            if died or row.get("summary_is_report"):
                found.append(Return(prompts[row["tool_use_id"]], row["summary"], died))
        if row.get("parent_tool_use_id"):
            continue
        for block in _blocks(row):
            if block.get("type") == "tool_use" and block["name"] == "Agent":
                if _agent(block) == agent:
                    prompts[block["id"]] = block["input"].get("prompt", "")
            elif block.get("type") == "tool_result" and block["tool_use_id"] in prompts:
                content = block["content"]
                text = content if isinstance(content, str) else "\n".join(part.get("text", "") for part in content)
                if not text.startswith("Async agent launched"):
                    report = re.sub("^  ", "", text.split("The report follows:\n")[-1], flags=re.M)
                    found.append(Return(prompts[block["tool_use_id"]], report, bool(block.get("is_error"))))
    return found


def _answer(handed_back: list[Return]) -> Return | None:
    """The hand-back that counts: the last with a verdict, else the last."""
    return next((r for r in reversed(handed_back) if r.has_verdict), handed_back[-1] if handed_back else None)


def _prefix(case: str) -> str:
    return case.split("-", 1)[0]


def _quote(text: str) -> str:
    line = next((line.strip() for line in text.splitlines() if line.strip()), "")
    return f'"{line[:120]}{"..." if len(line) > 120 else ""}"'.replace("|", "\\|")


def _suite_scorer(out: Path) -> ModuleType | None:
    """The score module of the suite whose name `run_eval.sh` put at the front of the results directory's name."""
    for path in EVALS.glob("*/_shared/score.py"):
        if out.name.startswith(f"{path.parent.parent.name}-"):
            spec = importlib.util.spec_from_file_location("suite_score", path)
            assert spec and spec.loader
            module = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = module
            spec.loader.exec_module(module)
            return module
    return None


def _rescored(run: dict, graders: list[dict]) -> dict:
    weight = sum(g["weight"] for g in graders) or 1
    score = sum(g["weight"] for g in graders if g["passed"]) / weight
    return {**run, "graders": graders, "score": score, "passed": all(g["passed"] for g in graders)}


def _row(name: str, runs: list[dict], total: int) -> str:
    if not runs:
        return f"| {name} | 0/0 of {total} | - | - | - |"
    passed = sum(r["passed"] for r in runs)
    score = statistics.mean(r["score"] for r in runs)
    cost = statistics.mean(r["costUsd"] for r in runs)
    minutes = statistics.mean(r["durationSeconds"] for r in runs) / 60
    return f"| {name} | {passed}/{len(runs)} of {total} | {score:.2f} | {cost:.2f} | {minutes:.0f} |"


def _rows(trace: Path) -> list[dict]:
    return [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]


def _blocks(row: dict) -> list[dict]:
    message = row.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    return [block for block in content or [] if isinstance(block, dict)]


def _agent(block: dict) -> str:
    return block["input"].get("subagent_type", "?").removeprefix("sy:")


def _dispatches(trace: Path) -> Counter:
    blocks = [block for row in _rows(trace) for block in _blocks(row)]
    return Counter(_agent(b) for b in blocks if b.get("type") == "tool_use" and b.get("name") == "Agent")


def _models(trace: Path) -> Counter:
    counts: Counter = Counter()
    for row in _rows(trace):
        message = row.get("message")
        if row.get("type") == "assistant" and isinstance(message, dict) and message.get("model"):
            counts[str(message["model"]).removeprefix("claude-")] += 1
    return counts


def _served(trace: Path) -> list[dict]:
    path = trace.with_suffix(".served.json")
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []


def _mismatch(served: dict) -> str:
    found = served["mismatch"]
    return (
        f"{served['agent']} was dispatched on {found['model_dispatched']} at {found['effort_dispatched']} and served "
        f"by {', '.join(found['models_served'])} at {', '.join(found['efforts_served']) or 'no recorded effort'}"
    )


def _counts(counts: Counter) -> str:
    return ", ".join(f"{name} {n}" for name, n in sorted(counts.items())) or "-"


def _sy_connected(trace: Path) -> bool:
    inits = [row for row in _rows(trace) if row.get("subtype") == "init"]
    servers = [{s["name"]: s["status"] for s in row.get("mcp_servers", [])} for row in inits]
    return all(s.get("plugin:sy:sy") == "connected" for s in servers)


if __name__ == "__main__":
    main()
