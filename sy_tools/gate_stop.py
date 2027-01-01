"""SubagentStop hook: a finished `sy:gate` verdict inside a `/sy:ship` run opens its GATE round in the run's state.

The round count then rests on the reviewer having returned, not on the GATE worker remembering to write it.
The state file is the one under the scratch root that the gate's brief names a path inside, which the plan
file's absolute path always is (`skills/ship/references/immutable-gate.md`). A gate with no such path, or no
complete return block, is not part of a ship, and the hook does nothing.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

from . import config, run_state, ship_events
from .atomic import atomic_write
from .state_lock import locked

FIELD = re.compile(r"^(TL;DR|REVIEWED_SHA|VERDICT_FILE):\s*(.+?)\s*$", re.M)
SPLIT = re.compile(r"^SPLIT_REQUIRED\b", re.M)
_REEXEC = "SY_GATE_STOP_IN_PLUGIN_ENV"


def record(event: dict[str, Any]) -> Path | None:
    """Open the round for the gate this SubagentStop event reports, and return the state file it wrote, if any.

    Without PyYAML the write is handed to the plugin's pixi env and this returns None.
    """
    if str(event.get("agent_type") or "").split(":")[-1] != "gate" or not event.get("agent_transcript_path"):
        return None
    brief, last = brief_and_verdict(Path(event["agent_transcript_path"]))
    fields = finished_verdict(last)
    if fields is None:
        return None
    state = _state_file(brief)
    if state is None:
        return None
    try:
        import yaml  # inline: hooks run on bare `python`, so only a gate's stop with a state file needs PyYAML
    except ImportError:
        return _in_plugin_env(event)
    with locked(state):
        state = run_state.where(state)  # a ship of another repository can have set this one's aside since
        loaded = yaml.safe_load(state.read_text(encoding="utf-8"))
        written = (
            ship_events.open_round(loaded, fields["REVIEWED_SHA"], fields.get("TL;DR", ""), fields["VERDICT_FILE"])
            if isinstance(loaded, dict)
            else None
        )
        if not written:
            return None
        atomic_write(state, yaml.safe_dump({**loaded, **written}, sort_keys=False))
    return state


def main() -> int:
    """Run the `hook` command and exit 0, or 1 with the failure on stderr; neither blocks the reviewer's return."""
    if sys.argv[1:] != ["hook"]:
        print("usage: python -m sy_tools.gate_stop hook", file=sys.stderr)
        return 1
    try:
        event = json.load(sys.stdin)
        if isinstance(event, dict):
            record(event)
    # Deliberately broad: a SubagentStop hook that raises cannot undo the stop, so say what failed instead.
    except Exception as exc:
        print(f"sy gate_stop could not record the GATE round: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return 0


def finished_verdict(last: str) -> dict[str, str] | None:
    """The `TL;DR`, `REVIEWED_SHA` and `VERDICT_FILE` fields of a finished gate return, else None.

    A return missing `REVIEWED_SHA` or `VERDICT_FILE`, a `SPLIT_REQUIRED` return, or a `review incomplete` TL;DR
    is not finished.
    """
    fields = dict(FIELD.findall(last))
    split = SPLIT.search(last) or fields.get("TL;DR", "").endswith("review incomplete")
    if not {"REVIEWED_SHA", "VERDICT_FILE"} <= fields.keys() or split:
        return None
    return fields


def brief_and_verdict(transcript: Path) -> tuple[str, str]:
    """The agent's first user message (its brief) and its newest return naming a `VERDICT_FILE`.

    A return is assistant text or a `SubagentHandback` message, and not simply the last one: a reviewer woken by
    its own background task after returning writes more.
    """
    brief, last = "", ""
    for line in transcript.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue  # a line still being written
        content = (row.get("message") or {}).get("content")
        blocks = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
        texts = (
            [content] if isinstance(content, str) else [b.get("text", "") for b in blocks if b.get("type") == "text"]
        )
        texts += [
            str((b.get("input") or {}).get("message") or "")
            for b in blocks
            if b.get("type") == "tool_use" and b.get("name") == "SubagentHandback"
        ]
        if row.get("type") == "user" and not brief and any(texts):
            brief = "\n".join(texts)
        elif row.get("type") == "assistant" and re.search(r"^VERDICT_FILE:\s*/", "\n".join(texts), re.M):
            last = "\n".join(texts)
    return brief, last


def _in_plugin_env(event: dict[str, Any]) -> None:
    """Run this hook again under the plugin's pixi env, which has PyYAML; what that run wrote is not reported back."""
    if os.environ.get(_REEXEC):
        raise ModuleNotFoundError("No module named 'yaml', even under the plugin's pixi env")
    root = config.plugin_root()
    # `pixi run` resets cwd to the manifest's directory, so pin the repository this process resolved
    env = {**os.environ, _REEXEC: "1", "PYTHONPATH": str(root), "CLAUDE_PROJECT_DIR": str(config.repo_root())}
    manifest = str(root / "pyproject.toml")
    command = ["pixi", "run", "--manifest-path", manifest, "python", "-P", "-m", "sy_tools.gate_stop", "hook"]
    done = subprocess.run(command, input=json.dumps(event), text=True, env=env, check=False)
    if done.returncode:
        raise RuntimeError(f"the plugin's pixi env could not record the round (exit {done.returncode})")


def _state_file(brief: str) -> Path | None:
    """The one ship state file whose scratch directory the brief names a path inside, else None."""
    root = Path(str(config.get("scratch.dir")))
    names = set(re.findall(re.escape(str(root)) + r"/([^/\s`'\"]+)/", brief))
    found = {root / n / "ship-state.yaml" for n in names if (root / n / "ship-state.yaml").is_file()}
    return found.pop() if len(found) == 1 else None


if __name__ == "__main__":
    raise SystemExit(main())
