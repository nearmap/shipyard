"""SessionStart: tell a person on an installed Shipyard older than the newest release how to update it.

Commands:
  PYTHONPATH="${CLAUDE_PLUGIN_ROOT}" python -P -m sy_tools.update_notice hook
      Print one line naming the installed and released versions and the exact update command, or nothing
      when the install is current or the plugin runs from a checkout (`--plugin-dir`), which is no install.
      The release tags are read at most once a day; a failed read is reported once and waits a day too.
"""
from __future__ import annotations

# Runs as a hook on whatever bare `python` is on `PATH`: stdlib plus `sy_tools.config` only.
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

from . import config

INSTALLED = Path.home() / ".claude" / "plugins" / "installed_plugins.json"
TAG = re.compile(r"sy--v(\d+)\.(\d+)\.(\d+)")
CHECK_EVERY = timedelta(days=1)


def main() -> int:
    """Run the `hook` command: one notice line on stdout when behind, loud on stderr when the check fails.

    Exits 0 or 1, never 2: a startup hook reports and never blocks.
    """
    if sys.argv[1:] != ["hook"]:
        print("usage: python -P -m sy_tools.update_notice hook", file=sys.stderr)
        return 1
    cwd = Path(json.load(sys.stdin).get("cwd") or os.getcwd()).resolve()
    root = Path(os.environ["CLAUDE_PLUGIN_ROOT"]).resolve()
    install = _install_for(root, cwd)
    if install is None:
        return 0
    key, entry = install
    manifest = json.loads((root / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    try:
        latest = _latest(str(manifest["repository"]))
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        # SessionStart never blocks on a non-zero exit; stderr reaches the user once a day.
        print(f"sy update check: cannot read the release tags: {exc}", file=sys.stderr)
        return 1
    if latest and _version(latest) > _version(manifest["version"]):
        where = f"cd {entry['projectPath']} && " if entry.get("scope") == "project" else ""
        print(
            f"sy: Shipyard {manifest['version']} is installed and {latest} is released. Update with "
            f"`{where}claude plugin update {key} --scope {entry.get('scope', 'user')} -y`; "
            "it takes effect in the next session."
        )
    return 0


def _install_for(root: Path, cwd: Path) -> tuple[str, dict[str, Any]] | None:
    """The installed-plugins entry this session runs, preferring a project entry whose path holds `cwd`."""
    if not INSTALLED.is_file():
        return None
    plugins = json.loads(INSTALLED.read_text(encoding="utf-8")).get("plugins", {})
    matches = [
        (key, entry) for key, entries in plugins.items() for entry in entries
        if Path(str(entry.get("installPath", ""))).resolve() == root
    ]
    project = [
        m for m in matches if m[1].get("scope") == "project" and m[1].get("projectPath")
        and cwd.is_relative_to(Path(m[1]["projectPath"]).resolve())
    ]
    return (project or [m for m in matches if m[1].get("scope") != "project"] or [None])[0]


def _latest(repository: str) -> str | None:
    """The newest released version, from the day's cache or one `git ls-remote` of the release tags."""
    cache = _cache_path()
    now = datetime.now(timezone.utc)  # noqa: UP017 - `datetime.UTC` is 3.11+ and this runs on bare `python`
    if cache.is_file():
        cached = json.loads(cache.read_text(encoding="utf-8"))
        if now - datetime.fromisoformat(cached["checked_at"]) < CHECK_EVERY:
            return cached["latest"]
    record = {"checked_at": now.isoformat(timespec="seconds"), "latest": None}
    try:
        versions = [".".join(m.groups()) for m in map(TAG.fullmatch, _remote_tags(repository)) if m]
        record["latest"] = max(versions, key=_version) if versions else None
    finally:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(record) + "\n", encoding="utf-8")
    return record["latest"]


def _remote_tags(repository: str) -> list[str]:
    run = subprocess.run(
        ["git", "ls-remote", "--tags", "--refs", repository, "sy--v*"],
        capture_output=True, text=True, timeout=5, check=True,
    )
    return [line.rsplit("/", 1)[-1] for line in run.stdout.splitlines()]


def _cache_path() -> Path:
    return Path(str(config.get("scratch.dir"))) / "update-check.json"


def _version(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in text.split("."))


if __name__ == "__main__":
    raise SystemExit(main())
