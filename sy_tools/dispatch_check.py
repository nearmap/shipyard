"""SubagentStop: check that a Shipyard agent ran on the model and effort it was dispatched at.

`CLAUDE_CODE_SUBAGENT_MODEL`, an org model allowlist, `CLAUDE_CODE_EFFORT_LEVEL` or an effort cap can each run a
dispatch on a model or effort nobody asked for, with no error. The dispatch as Claude Code launched it, after the
agent tool guard filled any omitted `model` or `effort`, is the agent's `meta.json`; what served it is the model and
effort on each assistant record of its transcript. A mismatch is appended to this module's ledger, which the
`usage_summarize` tool reports as `dispatch_mismatches`, and to the `report_problem` log.

A worker-account process has no SubagentStop, so `accounts.result` has it checked when it reads the worker's end.

An effort above the runtime's ceiling (`config.effort_ceiling`, read without this run) that served at the ceiling is
not a mismatch, and neither is one that served above its dispatch.

Commands:
  PYTHONPATH="${CLAUDE_PLUGIN_ROOT}" python -P -m sy_tools.dispatch_check hook
      Read the SubagentStop event on stdin and record a mismatch for the Shipyard agent it names, if any.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
import json
from pathlib import Path
import sys
from typing import Any

from . import config, problems
from .atomic import append_jsonl, read_jsonl
from .guards.actor import event_agent
from .state_lock import locked

SYNTHETIC = "<synthetic>"


def check(event: dict[str, Any]) -> dict[str, Any] | None:
    """Record and return a new mismatch for the Shipyard agent this SubagentStop event names, or None.

    An agent stops more than once, so a mismatch it already recorded on the same served models and efforts is not new.
    """
    agent = event_agent(event)
    transcript = event.get("agent_transcript_path")
    if agent is None or not transcript:
        return None
    transcript = Path(str(transcript))
    meta_path = transcript.with_name(transcript.stem + ".meta.json")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    return compare(agent, meta, transcript, str(event.get("session_id") or ""), exclude=meta_path)


def compare(
    agent: str, meta: dict[str, Any], transcript: Path, session: str, exclude: Path | None = None
) -> dict[str, Any] | None:
    """Record and return a new mismatch between `meta`'s `model` and `effort` and what served `transcript`, or None.

    `exclude` is the `meta.json` of the run being checked, which is no evidence of the effort ceiling.
    """
    models, efforts = served(transcript)
    found = mismatch(meta, models, efforts, lambda: config.effort_ceiling(exclude=exclude))
    if found is None:
        return None
    entry = {
        "ts": datetime.now(UTC).isoformat(timespec="seconds"),
        "session_id": session,
        "transcript": str(transcript),
        "agent": f"sy:{agent}",
        **found,
    }
    ledger = _ledger()
    same = ("transcript", "models_served", "efforts_served")
    with locked(ledger):
        if any(all(row.get(k) == entry[k] for k in same) for row in read_jsonl(ledger)[0]):
            return None
        append_jsonl(ledger, entry)
    problems.record(_summary(found), f"sy:{agent}", session)
    return entry


def mismatch(
    meta: dict[str, Any], models: set[str], efforts: set[str], ceiling: Callable[[], tuple[str, str]]
) -> dict[str, Any] | None:
    """How the served `models`/`efforts` differ from the dispatch `meta` records, or None when they do not.

    `ceiling` is called only when an effort served below its dispatch, and returns `(effort, source)` as
    `config.effort_ceiling` does. A dispatch naming no model family (`inherit`) or no effort is not checked on it.
    """
    want_model = _family(meta.get("model"))
    off_models = sorted(m for m in models if want_model and _family(m) != want_model)
    want_effort = meta.get("effort")
    order = config.EFFORT_ORDER
    below = sorted(
        (e for e in efforts if want_effort in order and e in order and order.index(e) < order.index(want_effort)),
        key=order.index,
    )
    expected, source = want_effort, None
    if below:
        cap, source = ceiling()
        expected = min(want_effort, cap, key=order.index)
        below = [e for e in below if order.index(e) < order.index(expected)]
    if not off_models and not below:
        return None
    return {
        "model_dispatched": meta.get("model"),
        "models_served": sorted(models),
        "effort_dispatched": want_effort,
        "effort_expected": expected,
        "efforts_served": sorted(efforts, key=lambda e: order.index(e) if e in order else len(order)),
        "effort_ceiling_source": source,
    }


def mismatches(main: Path) -> tuple[list[dict[str, Any]], int]:
    """Every recorded mismatch for the session whose main transcript is `main` or an agent under it, oldest first.

    The second value is how many ledger lines could not be read; any of them may have been this session's.
    """
    main = main.resolve()
    session_dir = main.with_suffix("")
    rows, torn = read_jsonl(_ledger())
    paths = [Path(r["transcript"]).resolve() for r in rows]
    return [r for r, p in zip(rows, paths, strict=True) if p == main or p.is_relative_to(session_dir)], torn


def served(transcript: Path) -> tuple[set[str], set[str]]:
    """The models and efforts on the transcript's assistant records, leaving out Claude Code's synthetic turns."""
    models: set[str] = set()
    efforts: set[str] = set()
    for line in transcript.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(record, dict) or record.get("type") != "assistant":
            continue
        model = (record.get("message") or {}).get("model")
        if not model or model == SYNTHETIC:
            continue
        models.add(str(model))
        effort = record.get("perTurnEffort") or record.get("effort")
        if isinstance(effort, str) and effort:
            efforts.add(effort)
    return models, efforts


def main() -> int:
    """Run the `hook` command and exit 0, or 1 with the failure on stderr; neither blocks the agent's return."""
    if sys.argv[1:] != ["hook"]:
        print("usage: python -m sy_tools.dispatch_check hook", file=sys.stderr)
        return 1
    try:
        event = json.load(sys.stdin)
        if isinstance(event, dict):
            check(event)
    # Deliberately broad: a SubagentStop hook that raises cannot undo the stop, so say what failed instead.
    except Exception as exc:
        print(f"sy dispatch_check could not check the dispatch: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return 0


def _family(model: object) -> str | None:
    text = str(model or "").lower()
    return next((name for name in config.MODEL_ORDER if name in text), None)


def _summary(found: dict[str, Any]) -> str:
    return (
        f"dispatched {found['model_dispatched']} at {found['effort_dispatched']} effort, served "
        f"{', '.join(found['models_served'])} at {', '.join(found['efforts_served']) or 'unrecorded'} effort "
        f"(expected at least {found['effort_expected']})"
    )


def _ledger() -> Path:
    return config.scratch_dir("dispatch-checks") / "mismatches.jsonl"


if __name__ == "__main__":
    raise SystemExit(main())
