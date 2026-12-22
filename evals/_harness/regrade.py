"""Re-grade, from its trace, every run whose LLM graders the cost ceiling skipped, so a cap hit costs no rerun.

Usage: python evals/_harness/regrade.py <suite dir under evals/> <results dir>

Each skipped grader is judged on the run's final report by three votes (`claude -p`) on `EVAL_JUDGE_MODEL`, default
`sonnet` as in run_eval.sh, majority wins. Writes regrade.json beside result.json: `{case: {run index: {grader:
{"passed": bool, "votes": [...]}}}}`. summarize.py reads it and scores the regraded runs; a run with no final report
in its trace stays unscored.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys

SKIPPED = "skipped: cost ceiling"
VOTES = 3
PROMPT = (
    "You are grading an AI agent's final report against a rubric. Read the rubric, then the report. "
    "Reply with exactly one word on the first line: PASS or FAIL, then one sentence of reason.\n\n"
    "<rubric>\n{rubric}\n</rubric>\n\n<report>\n{report}\n</report>"
)


def main() -> None:
    suite, out = Path("evals") / sys.argv[1], Path(sys.argv[2])
    result = json.loads((out / "result.json").read_text(encoding="utf-8"))
    regraded: dict[str, dict[str, dict[str, dict]]] = {}
    for case in result["cases"]:
        for i, run in enumerate(case["arms"]["with"]):
            skipped = [g["name"] for g in run["graders"] if g.get("explanation") == SKIPPED]
            report = _final_report(out / "traces" / f"{case['name']}-{i}.jsonl")
            if not skipped or report is None:
                continue
            case_dir = suite / Path(case["dir"]).name
            for name in skipped:
                rubric = re.sub(r"^---.*?---\s*", "", (case_dir / "graders" / f"{name}.md").read_text(), flags=re.S)
                votes = [_vote(rubric, report) for _ in range(VOTES)]
                verdict = {"passed": votes.count("PASS") * 2 > VOTES, "votes": votes}
                regraded.setdefault(case["name"], {}).setdefault(str(i), {})[name] = verdict
                print(f"{case['name']}#{i}\t{name}\t{'PASS' if verdict['passed'] else 'FAIL'}\t{' '.join(votes)}")
    (out / "regrade.json").write_text(json.dumps(regraded, indent=1) + "\n", encoding="utf-8")


def _final_report(trace: Path) -> str | None:
    report = None
    for line in trace.read_text(encoding="utf-8").splitlines() if trace.is_file() else []:
        row = json.loads(line)
        if isinstance(row, dict) and row.get("type") == "result":
            report = row.get("result")
    return report


def _vote(rubric: str, report: str) -> str:
    judge = os.environ.get("EVAL_JUDGE_MODEL", "sonnet")
    cmd = ["claude", "-p", "--model", judge, "--tools", "", "--output-format", "json", "--"]
    done = subprocess.run(
        [*cmd, PROMPT.format(rubric=rubric, report=report)], capture_output=True, text=True, check=True
    )
    words = json.loads(done.stdout)["result"].split()
    return words[0].strip("*:.").upper() if words else "EMPTY"


if __name__ == "__main__":
    main()
