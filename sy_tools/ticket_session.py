"""Name a session after the ticket its `/sy:` workflow drives, and record where that session can be reached.

A peer session finds another by the name `ListAgents` shows and messages it by that name, so a session named
`<TICKET> sy:<workflow> <summary>` is found by its ticket alone. The summary is up to two words from the slug of the
ticket's branch. The record, `session.json` in the ticket's scratch directory, lets the `ticket_session` tool answer
"which session drives this ticket" without asking the user.

Commands:
  PYTHONPATH="${CLAUDE_PLUGIN_ROOT}" python -P -m sy_tools.ticket_session hook
      UserPromptSubmit: on a `/sy:<workflow> <TICKET>` prompt, set the session title, unless the user gave the
      session a title of their own, and write the record when the workflow is one of `RECORDING`.
"""
from __future__ import annotations

# A hook on bare `python`: stdlib only.
from datetime import UTC, datetime
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

from . import config
from .atomic import atomic_write

FILENAME = "session.json"
PROMPT = re.compile(r"\s*/sy:([a-z][a-z-]*)\s+([A-Za-z][A-Za-z0-9_]*-\d+)(?:\s|$)")
OWN_TITLE = re.compile(r"[A-Za-z][A-Za-z0-9_]*-\d+ sy:[a-z][a-z-]*(?: [a-z0-9]+){0,2}")
SUMMARY_WORDS = 2
RECORDING = frozenset({"spec", "ship", "doit", "mvp", "plan"})


def record(event: dict[str, Any]) -> tuple[dict[str, Any], str | None] | None:
    """The session record a prompt event writes and the title to set, or none when the prompt starts no ticket run.

    The title is `None` when the session already carries it, or carries a title the user chose: a title this hook
    did not write is never overwritten.
    """
    match = PROMPT.match(str(event.get("prompt") or ""))
    if not match:
        return None
    workflow, ticket = match.groups()
    summary = _summary(ticket, Path(str(event.get("cwd") or ".")))
    title = " ".join(filter(None, (f"{ticket} sy:{workflow}", summary)))
    current = event.get("session_title") or None
    keep = current is not None and not OWN_TITLE.fullmatch(current)
    name = current if keep else title
    entry = {
        "ticket": ticket,
        "workflow": workflow,
        "summary": summary,
        "name": name,
        "session_id": str(event.get("session_id") or ""),
        "cwd": str(event.get("cwd") or ""),
        "updated_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    return entry, None if keep or current == title else title


def write(entry: dict[str, Any]) -> Path:
    """Write one session record into its ticket's scratch directory and return its path."""
    path = config.scratch_dir(entry["ticket"]) / FILENAME
    atomic_write(path, json.dumps(entry, indent=2) + "\n")
    return path


def load(ticket: str) -> dict[str, Any] | None:
    """The newest session record for `ticket`, or none when no session has started a run on it."""
    path = config.scratch_dir(ticket) / FILENAME
    if not path.is_file():
        return None
    loaded = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict) or not loaded.get("name"):
        raise ValueError(f"{path} is not a session record")
    return loaded


def main() -> int:
    """Run the `hook` command: silent off a ticket prompt, the title on stdout when it changes, loud on failure."""
    if sys.argv[1:] != ["hook"]:
        print("usage: python -P -m sy_tools.ticket_session hook", file=sys.stderr)
        return 1
    found = record(json.load(sys.stdin))
    if found is None:
        return 0
    entry, title = found
    try:
        if entry["workflow"] in RECORDING:
            write(entry)
    except (OSError, config.ConfigError) as exc:
        # A non-zero UserPromptSubmit exit other than 2 never blocks the prompt; stderr reaches the user.
        print(f"sy ticket_session: cannot record this session for {entry['ticket']}: {exc}", file=sys.stderr)
        return 1
    if title:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "sessionTitle": title}}))
    return 0


def _summary(ticket: str, cwd: Path) -> str:
    """Up to two words from the slug of the ticket's `<ticket>/<slug>` branch, or empty before one exists."""
    if not cwd.is_dir():
        return ""
    try:
        run = subprocess.run(
            ["git", "for-each-ref", "--format=%(refname:short)", "--sort=-committerdate", f"refs/heads/{ticket}/"],
            cwd=cwd, capture_output=True, text=True, timeout=2,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    branches = run.stdout.split() if run.returncode == 0 else []
    if not branches:
        return ""
    words = re.findall(r"[a-z0-9]+", branches[0].split("/", 1)[1].lower())
    return " ".join(words[:SUMMARY_WORDS])


if __name__ == "__main__":
    sys.exit(main())
