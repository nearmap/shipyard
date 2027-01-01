"""Which Shipyard each Claude Code session ran: a small ledger per session, which `/sy:retro` reads.

The `session_check` hook calls `record` on every prompt, so a session resumed on, or reloaded to, another version
keeps every version it ran, in order.
"""

from __future__ import annotations

# Runs inside a hook on whatever bare `python` is on `PATH`: stdlib plus stdlib-only `sy_tools` modules.
from datetime import UTC, datetime
import json
from pathlib import Path
import re
import subprocess
from typing import Any

from . import config
from .atomic import append_jsonl, read_jsonl

KEYS = ("version", "sha", "dirty")
_SESSION_ID = re.compile(r"[\w-]+")


def record(session_id: str) -> None:
    """Append the running plugin's version to the session's ledger, unless its last entry already says it."""
    entry = running(config.plugin_root())
    path = _ledger(session_id)
    rows, _ = read_jsonl(path)
    if rows and all(rows[-1].get(k) == entry[k] for k in KEYS):
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    append_jsonl(path, {"at": datetime.now(UTC).isoformat(timespec="seconds"), **entry})


def plugin_version(root: Path) -> str:
    """The version that the plugin at `root` declares."""
    return json.loads((root / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["version"]


def running(root: Path) -> dict[str, Any]:
    """The plugin at `root` as `{version, sha, dirty}`.

    `sha` and `dirty` are null for an installed copy, which its version identifies. A git checkout loaded with
    `--plugin-dir` has both, because its version string does not move between commits.
    """
    version = plugin_version(root)
    if not (root / ".git").exists():
        return {"version": version, "sha": None, "dirty": None}
    # Without `--no-optional-locks`, a status on every prompt can fail a commit running in the same checkout.
    lines = subprocess.run(
        ["git", "--no-optional-locks", "status", "--porcelain=v2", "--branch"],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=2,
        check=True,
    ).stdout.splitlines()
    oid = next(line.split()[-1] for line in lines if line.startswith("# branch.oid "))
    return {"version": version, "sha": oid[:8], "dirty": any(not line.startswith("#") for line in lines)}


def recorded(session_id: str) -> tuple[list[dict[str, Any]], int]:
    """The session's ledger, oldest first, each entry `{at, version, sha, dirty}`, and its unreadable line count."""
    if not _SESSION_ID.fullmatch(session_id):
        return [], 0  # a copied transcript's name is not a session that any hook recorded
    return read_jsonl(_ledger(session_id))


def label(entry: dict[str, Any]) -> str:
    """One version entry as text: `1.58.0`, or `1.58.0+1a2b3c4d` (`-dirty`) for a checkout."""
    sha = f"+{entry['sha']}" if entry["sha"] else ""
    return f"{entry['version']}{sha}{'-dirty' if entry['dirty'] else ''}"


def _ledger(session_id: str) -> Path:
    assert _SESSION_ID.fullmatch(session_id), f"{session_id!r} is not a session id"
    # Not `scratch.dir`: a repository may relocate that, and the retro reads sessions across repositories.
    return Path.home() / ".claude" / "shipyard" / "session-versions" / f"{session_id}.jsonl"
