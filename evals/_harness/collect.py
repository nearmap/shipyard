"""Copy each run's trace into a results directory, with the model and effort that served each of its agents.

Usage: PYTHONPATH=<repo root> python evals/_harness/collect.py <results dir>   (holds result.json and traces/)

Writes traces/<case>-<i>.jsonl and, from the agent transcripts plugin eval keeps beside the trace, .served.json: one
`{"agent", "models", "efforts", "mismatch"}` per agent run, where `mismatch` is `dispatch_check`'s, or null.
"""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys

from sy_tools import config, dispatch_check


def main() -> None:
    out = Path(sys.argv[1])
    for case in json.loads((out / "result.json").read_text(encoding="utf-8"))["cases"]:
        for i, run in enumerate(case["arms"]["with"]):
            trace = Path(run.get("tracePath") or "")
            if trace.is_file():
                kept = out / "traces" / f"{case['name']}-{i}.jsonl"
                shutil.copy(trace, kept)
                kept.with_suffix(".served.json").write_text(
                    json.dumps(served(trace), indent=1) + "\n", encoding="utf-8"
                )


def served(trace: Path) -> list[dict]:
    """What served each agent of the run whose sandbox holds `trace` at `out/trace.jsonl`."""
    agents = []
    for meta_path in sorted((trace.parent.parent / "config" / "projects").glob("*/*/subagents/*.meta.json")):
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        transcript = meta_path.with_name(meta_path.name.removesuffix(".meta.json") + ".jsonl")
        models, efforts = dispatch_check.served(transcript)
        # No ceiling below the top: an arm the runtime caps did not measure what its name says.
        mismatch = dispatch_check.mismatch(meta, models, efforts, lambda: (config.EFFORT_ORDER[-1], "eval"))
        agents.append(
            {"agent": meta["agentType"], "models": sorted(models), "efforts": sorted(efforts), "mismatch": mismatch}
        )
    return agents


if __name__ == "__main__":
    main()
