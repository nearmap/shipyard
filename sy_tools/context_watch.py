#!/usr/bin/env python3
"""Tell the main thread when its context is large enough that an idle gap costs real money.

A main-thread request that follows a gap longer than the prompt-cache TTL re-writes its whole context into
cache. Above `context.recycle_tokens` that re-write is the largest avoidable cost of a long session, so:

- PostToolUse (main thread only): the first time the newest main-thread request on disk is in a band
  (`context.recycle_tokens`, then every `context.band_tokens` above it), add one line of model context naming
  the size and `skills/shared/references/context-recycle.md`. Each band is announced once per session; a drop
  below `context.recycle_tokens` (a compaction) re-arms them.
- Stop: show the user transcript drift or an unwritable marker root; context size is not reported here. The same
  process hands the event to `advisories.note_stop`, which records a turn that ended asking the user in prose.

Commands:
  PYTHONPATH="${CLAUDE_PLUGIN_ROOT}" python -P -m sy_tools.context_watch hook
      Read Claude Code hook JSON from stdin; print hook JSON on stdout when there is something to say.
"""

from __future__ import annotations

# Runs on every tool call, on whatever bare `python` is on `PATH`: stdlib only, heavy imports where they are used.
import json
import os
from pathlib import Path
import re
import sys

from . import layer_scan
from .guards.actor import event_agent
from .request_tokens import context_tokens

# Enough tail to hold the last few main-thread requests; one tool result can be a few hundred KB.
TAIL_BYTES = 2 * 1024 * 1024
MARKER_ROOT = Path.home() / ".claude" / "shipyard" / "context-watch"


def hook_output(event: dict) -> dict | None:
    """The hook JSON to print for one hook event, or None when there is nothing to say.

    Silent in a launched worker, whose main thread is a Shipyard agent: the line addresses its parent.
    """
    if event.get("agent_id") or event_agent(event) or not event.get("transcript_path"):
        return None
    name = event.get("hook_event_name")
    requests, problem = recent_requests(Path(event["transcript_path"]))
    if name == "Stop" and not problem:
        problem = marker_root_problem()
    if problem:
        # PostToolUse stays quiet; Stop is the one surface a user sees, so drift is reported there.
        return {"systemMessage": f"sy context_watch is not working: {problem}"} if name == "Stop" else None
    if not requests:
        return None
    current = requests[0]
    if name != "PostToolUse" or not claim_band(str(event.get("session_id") or ""), band(current)):
        return None
    root = os.environ.get("CLAUDE_PLUGIN_ROOT", "<shipyard plugin root>")
    return {
        "hookSpecificOutput": {
            "hookEventName": "PostToolUse",
            "additionalContext": (
                f"sy: main-thread context is about {current // 1000}k tokens. "
                f"Apply {root}/skills/shared/references/context-recycle.md at the next phase boundary."
            ),
        }
    }


def band(tokens: int) -> int:
    """0 below `context.recycle_tokens`, then 1, 2, ... for each `context.band_tokens` step at or above it."""
    recycle = context_setting("recycle_tokens")
    if tokens < recycle:
        return 0
    return 1 + (tokens - recycle) // context_setting("band_tokens")


def context_setting(name: str) -> int:
    """`context.<name>`, resolved through `sy_tools.config` only when the layers do not agree on it."""
    agreed = layer_scan.agreed(name)
    if agreed is not None and agreed.isdecimal():
        return int(agreed)
    from . import config  # startup time: most calls never need the resolver

    value = config.get(f"context.{name}")
    assert isinstance(value, int), f"context.{name} is an integer"
    return value


def marker_root_problem() -> str | None:
    """Why `claim_band` cannot record a band, or None when it can."""
    try:
        MARKER_ROOT.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return f"cannot write {MARKER_ROOT} ({exc}), so no context line reaches the model"
    if not os.access(MARKER_ROOT, os.W_OK):
        return f"cannot write {MARKER_ROOT}, so no context line reaches the model"
    return None


def claim_band(session_id: str, level: int) -> bool:
    """True exactly once per session for each band above 0; band 0 clears the session's claims."""
    if not session_id:
        return False
    directory = MARKER_ROOT / re.sub(r"[^A-Za-z0-9_-]", "_", session_id)
    if level == 0:
        if directory.exists():
            import shutil  # startup time: only a compaction re-arms

            shutil.rmtree(directory, ignore_errors=True)
        return False
    # An exclusive create, not a transcript read: the transcript lags the hook, and parallel calls race.
    try:
        directory.mkdir(parents=True, exist_ok=True)
        os.close(os.open(directory / f"band-{level}", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except FileExistsError:
        return False
    except OSError:
        return False  # an unwritable root is reported on Stop; a per-session create failure only loses the line
    return True


def recent_requests(path: Path) -> tuple[list[int], str | None]:
    """Each main-thread request's context tokens in the transcript tail, newest first, and what stopped the read."""
    try:
        with path.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - TAIL_BYTES))
            lines = fh.read().splitlines()
    except FileNotFoundError:
        return [], None
    except OSError as exc:
        return [], f"cannot read the transcript ({exc})"
    by_id: dict[str, int] = {}
    saw_main_assistant = False
    for raw in reversed(lines):
        if b'"assistant"' not in raw:
            continue
        try:
            record = json.loads(raw)
        # A tail read starts mid-record, sometimes mid-character: UnicodeDecodeError is a ValueError.
        except ValueError:
            continue
        message = record.get("message") or {}
        if record.get("type") != "assistant" or record.get("isSidechain") or message.get("model") == "<synthetic>":
            continue
        saw_main_assistant = True
        rid = record.get("requestId")
        if not rid:
            continue
        usage = message.get("usage")
        usage = usage if isinstance(usage, dict) else {}
        by_id[rid] = max(by_id.get(rid, 0), context_tokens(usage))
    requests = list(by_id.values())
    if saw_main_assistant and not requests:
        return [], "no main-thread request with a requestId in the transcript tail; its format may have changed"
    if requests and requests[0] == 0:
        return [], "the newest request carries no token usage; the usage keys may have changed"
    return requests, None


def main() -> int:
    """Run the `hook` command."""
    if (sys.argv[1] if len(sys.argv) > 1 else None) != "hook":
        print("usage: python -m sy_tools.context_watch hook", file=sys.stderr)
        return 2
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0  # a broken payload must never interrupt the session
    if not isinstance(event, dict):
        return 0
    out = hook_output(event) or {}
    if event.get("hook_event_name") == "Stop":
        from .guards import advisories  # startup time: the other event this process serves is every tool call

        _, fault = advisories.safely(advisories.note_stop, event)
        if fault:
            out["systemMessage"] = "\n".join(filter(None, [out.get("systemMessage"), fault]))
    if out:
        print(json.dumps(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
