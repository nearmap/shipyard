"""UserPromptSubmit, and PreToolUse on `Skill`: say when a skill bound under `models.sessions` runs on a model or effort
other than its binding, and record which Shipyard version the session runs (`session_versions`).

Commands:
  PYTHONPATH="${CLAUDE_PLUGIN_ROOT}" python -P -m sy_tools.session_check hook
      When the prompt runs a skill bound under `models.sessions`, compare the session's newest assistant record
      (`message.model`, `effort`) with that binding (its model only when it names one) and print a `systemMessage`
      naming what to switch to. Silent when they match or the prompt runs no bound skill. A session with no reply
      yet cannot be checked, and says so. A version that cannot be recorded is said in the same message. The same
      process gives the model the reminder `advisories.note_stop` left when the last turn asked the user in prose.
      For a skill Claude starts itself, only that binding notice.
"""

from __future__ import annotations

# Runs as a hook on whatever bare `python` is on `PATH`: stdlib plus stdlib-only `sy_tools` modules.
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

from . import config, run_state, session_versions
from .dispatch_check import SYNTHETIC
from .guards import advisories

SKILL_PROMPT = re.compile(r"^\s*/(?:sy:)?(\w[\w-]*)\b")


def main() -> int:
    """Run the `hook` command. Exits 0 or 1, never 2: it advises and never blocks the prompt."""
    if sys.argv[1:] != ["hook"]:
        print("usage: python -P -m sy_tools.session_check hook", file=sys.stderr)
        return 1
    event = json.load(sys.stdin)
    if event.get("hook_event_name") == "PreToolUse":
        command = run_state.started_command(event) or ""
        transcript = Path(str(event.get("transcript_path") or ""))
        notice = check(command, transcript) if command.startswith("/sy:") else None
        if notice:
            print(json.dumps({"systemMessage": notice}))
        return 0
    notices = [
        _record_version(str(event.get("session_id") or "")),
        check(str(event.get("prompt") or ""), Path(str(event.get("transcript_path") or ""))),
    ]
    reminder, fault = advisories.safely(advisories.take_reminder, event)
    said = "\n".join(n for n in (*notices, fault) if n)
    out: dict[str, Any] = {"systemMessage": said} if said else {}
    if reminder:
        out["hookSpecificOutput"] = {"hookEventName": "UserPromptSubmit", "additionalContext": reminder}
    if out:
        print(json.dumps(out))
    return 0


def check(prompt: str, transcript: Path) -> str | None:
    """The notice for `prompt` against the session in `transcript`, or None when there is nothing to say."""
    match = SKILL_PROMPT.match(prompt)
    if not match:
        return None
    # `config.get` resolves leaf keys only, and these are mappings.
    models = config.resolve()[0]["models"]
    skill, want = match.group(1), models["sessions"].get(match.group(1))
    if want is None:
        return None
    alias = models["tiers"].get(want.get("model"), want.get("model"))
    configured = f"{alias} at {want['effort']} effort" if alias else f"{want['effort']} effort"
    seen = _newest_reply(transcript)
    if seen is None:
        return (
            f"sy: /sy:{skill} is configured for {configured}; this session has no reply yet, "
            "so its model and effort cannot be checked. Confirm them with `/model` before the plan is drafted."
        )
    model, effort = seen
    if (not alias or alias in model) and effort == want["effort"]:
        return None
    return (
        f"sy: /sy:{skill} is configured for {configured}, but this session runs {model} at "
        f"{effort or 'unknown'} effort. Switch with `/model` (model and effort) and run /sy:{skill} again."
    )


def _record_version(session_id: str) -> str | None:
    try:
        session_versions.record(session_id)
    # In the message, not on stderr with exit 1, which would drop the model notice beside it.
    except (OSError, ValueError, KeyError, AssertionError, StopIteration, subprocess.SubprocessError) as exc:
        return f"sy: cannot record this session's Shipyard version: {type(exc).__name__}: {exc}"
    return None


def _newest_reply(transcript: Path) -> tuple[str, str | None] | None:
    if not transcript.is_file():
        return None
    for line in reversed(transcript.read_text(encoding="utf-8").splitlines()):
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        message = record.get("message") if isinstance(record, dict) else None
        if record.get("type") != "assistant" or not isinstance(message, dict):
            continue
        if message.get("model") and message["model"] != SYNTHETIC:
            return str(message["model"]), record.get("perTurnEffort") or record.get("effort")
    return None


if __name__ == "__main__":
    sys.exit(main())
