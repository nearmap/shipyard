"""Name a session after the ticket its `/sy:` workflow drives, and record where that session can be reached.

A peer session finds another by the name `ListAgents` shows and messages it by that name, so a session named
`<TICKET> sy:<workflow> <summary>` is found by its ticket alone. The summary is up to two words from the slug of the
ticket's branch. The record, `session.json` in the ticket's scratch directory, lets the `ticket_session` tool answer
"which session drives this ticket" without asking the user.

Commands:
  PYTHONPATH="${CLAUDE_PLUGIN_ROOT}" python -P -m sy_tools.ticket_session hook
      UserPromptSubmit: on a `/sy:<workflow> <TICKET>` prompt of a `RECORDING` workflow, set the session title,
      unless the user gave the session a title of their own, and write the record. Any other prompt in a session
      with no title of the user's names the session after the run its transcript last wrote through a state tool,
      so a goal-first run is named once its ticket exists, but never takes a record another session holds.
      PostToolUse on `Skill`: the same record for a workflow Claude started itself, never for a refused start or a
      launched worker's. The title follows on a later prompt.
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

from . import config, run_state
from .atomic import atomic_write
from .guards.actor import event_agent

FILENAME = "session.json"
PROMPT = re.compile(r"\s*/sy:([a-z][a-z-]*)\s+([A-Za-z][A-Za-z0-9_]*-\d+)(?:\s|$)")
OWN_TITLE = re.compile(r"[A-Za-z][A-Za-z0-9_]*-\d+ sy:[a-z][a-z-]*(?: [a-z0-9]+){0,2}")
SUMMARY_WORDS = 2
RECORDING = frozenset({"spec", "ship", "doit", "mvp", "plan", "report"})


def record(event: dict[str, Any]) -> tuple[dict[str, Any], str | None] | None:
    """The session record a prompt event writes and the title to set, or none when the prompt names no run.

    Only a `RECORDING` workflow names a session: any other `/sy:<workflow> <TICKET>` prompt names nothing and
    records nothing. A prompt that is no ticket run names the session after the run its transcript last wrote.
    The title is `None` when the session already carries it, or carries a title the user chose: a title this
    hook did not write is never overwritten. It is also `None` for a started skill, since only a prompt event may
    set one: that record keeps the title the session has, which is the one peers can reach.
    """
    started = event.get("hook_event_name") == "PostToolUse"
    if started and event_agent(event):
        return None
    match = PROMPT.match(run_state.started_command(event) or "")
    if match:
        workflow, ticket = match.groups()
        if workflow not in RECORDING:
            return None
        if not started:
            return _entry(event, workflow, ticket)
        current = _own_title(event)
        entry, _ = _entry({**event, "session_title": current}, workflow, ticket)
        return {**entry, "name": current or entry["name"]}, None
    if started:
        return None
    current = event.get("session_title") or None
    if current is not None and not OWN_TITLE.fullmatch(current):
        return None
    if current is not None and _recorded(current, str(event.get("session_id") or "")):
        return None
    found = _written_run(event)
    if found is None:
        return None
    held = load(found[1])
    if held is not None and held["session_id"] != str(event.get("session_id") or ""):
        return None
    return _entry(event, *found)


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
    """Run the `hook` command: silent when it names nothing, the title on stdout when it changes, loud on failure."""
    if sys.argv[1:] != ["hook"]:
        print("usage: python -P -m sy_tools.ticket_session hook", file=sys.stderr)
        return 1
    try:
        event = json.load(sys.stdin)
        found = record(event)
        if found is None:
            return 0
        entry, title = found
        write(entry)
    except (OSError, ValueError, config.ConfigError) as exc:
        # A non-zero UserPromptSubmit exit other than 2 never blocks the prompt; stderr reaches the user.
        print(f"sy ticket_session: cannot name or record this session: {exc}", file=sys.stderr)
        return 1
    if title:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "sessionTitle": title}}))
    return 0


def _entry(event: dict[str, Any], workflow: str, ticket: str) -> tuple[dict[str, Any], str | None]:
    summary = _summary(ticket, Path(str(event.get("cwd") or ".")))
    title = " ".join(filter(None, (f"{ticket} sy:{workflow}", summary)))
    current = event.get("session_title") or None
    keep = current is not None and not OWN_TITLE.fullmatch(current)
    entry = {
        "ticket": ticket,
        "workflow": workflow,
        "summary": summary,
        "name": current if keep else title,
        "session_id": str(event.get("session_id") or ""),
        "cwd": str(event.get("cwd") or ""),
        "updated_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    return entry, None if keep or current == title else title


def _own_title(event: dict[str, Any]) -> str | None:
    """The session's custom title from its transcript, since only prompt and start events carry `session_title`."""
    path = Path(str(event.get("transcript_path") or ""))
    rows = path.read_bytes().splitlines() if path.is_file() else []
    for row in reversed(rows):
        if b'"type":"custom-title"' not in row:
            continue
        try:
            title = json.loads(row).get("customTitle")
        except ValueError:
            continue  # a line still being written
        if isinstance(title, str):
            return title
    return None


def _recorded(title: str, session_id: str) -> bool:
    """Whether `session_id` holds the record named `title`, with no rename to its workflow still to make."""
    ticket, workflow = title.split(" ")[:2]
    held = load(ticket)
    return held is not None and (held["session_id"], held["name"], f"sy:{held['workflow']}") == (
        session_id,
        title,
        workflow,
    )


def _written_run(event: dict[str, Any]) -> tuple[str, str] | None:
    """The `(workflow, ticket)` of the recording run this session's transcript last wrote, else none."""
    transcript = event.get("transcript_path")
    path = run_state.session_run(Path(str(transcript))) if transcript else None
    if path is None or not path.is_file():
        return None
    state = run_state.load(path)
    workflow = "ship" if path.name == run_state.SHIP_FILENAME else str(state.get("workflow") or "")
    ticket = str(state.get("ticket") or state.get("task") or path.parent.name)
    return (workflow, ticket) if workflow in RECORDING and run_state.TICKET.fullmatch(ticket) else None


def _summary(ticket: str, cwd: Path) -> str:
    """Up to two words from the slug of the ticket's `<ticket>/<slug>` branch, or empty before one exists."""
    if not cwd.is_dir():
        return ""
    try:
        run = subprocess.run(
            ["git", "for-each-ref", "--format=%(refname:short)", "--sort=-committerdate", f"refs/heads/{ticket}/"],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=2,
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
