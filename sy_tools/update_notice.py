"""SessionStart: tell a person on an installed Shipyard older than the newest release how to update it.

Commands:
  PYTHONPATH="${CLAUDE_PLUGIN_ROOT}" python -P -m sy_tools.update_notice hook
      Print a `systemMessage` JSON naming the installed and released versions and the exact update command,
      or nothing when the install is current or the plugin runs from a checkout (`--plugin-dir`), which is no install.
      The release tags are read at most once a day; a failed read is reported once and waits a day too.
"""

from __future__ import annotations

# Runs as a hook on whatever bare `python` is on `PATH`: stdlib plus `sy_tools.config` and `sy_tools.usage` only.
from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
from typing import Any

from . import config
from .usage import claude_config_dir

TAG = re.compile(r"sy--v(\d+)\.(\d+)\.(\d+)")
CHECK_EVERY = timedelta(days=1)
PROJECT_SCOPES = ("project", "local")


def main() -> int:
    """Run the `hook` command: a `systemMessage` JSON on stdout when behind, loud on stderr when the check fails.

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
        scope = entry.get("scope", "user")
        where = f"cd {shlex.quote(entry['projectPath'])} && " if scope in PROJECT_SCOPES else ""
        notice = (
            f"sy: Shipyard {manifest['version']} is installed and {latest} is released. Update with "
            f"`{where}claude plugin update {key} --scope {scope} -y`; it takes effect in the next session. "
            "A marketplace pinned to a ref must change its pin first (docs/installation.md)."
        )
        print(json.dumps({"systemMessage": notice}))
    return 0


def _install_for(root: Path, cwd: Path) -> tuple[str, dict[str, Any]] | None:
    """The installed-plugins entry this session runs: a project or local entry whose path holds `cwd`, else user."""
    installed = _installed()
    if not installed.is_file():
        return None
    plugins = json.loads(installed.read_text(encoding="utf-8")).get("plugins", {})
    matches = [
        (key, entry)
        for key, entries in plugins.items()
        for entry in entries
        if Path(str(entry.get("installPath", ""))).resolve() == root
    ]
    project = [
        m
        for m in matches
        if m[1].get("scope") in PROJECT_SCOPES
        and m[1].get("projectPath")
        and cwd.is_relative_to(Path(m[1]["projectPath"]).resolve())
    ]
    return (project or [m for m in matches if m[1].get("scope", "user") == "user"] or [None])[0]


def _installed() -> Path:
    """Claude Code's plugin registry; `CLAUDE_CODE_PLUGIN_CACHE_DIR` names the plugins root, despite its name."""
    root = os.environ.get("CLAUDE_CODE_PLUGIN_CACHE_DIR")
    if not root:
        root = claude_config_dir() / "plugins"
    return Path(root) / "installed_plugins.json"


def _latest(repository: str) -> str | None:
    """The newest released version, from the day's cache or one `git ls-remote` of the release tags."""
    cache = _cache_path()
    now = datetime.now(UTC)
    if cache.is_file():
        try:
            cached = json.loads(cache.read_text(encoding="utf-8"))
            fresh = now - datetime.fromisoformat(cached["checked_at"]) < CHECK_EVERY
            latest = cached["latest"]
            if fresh and (latest is None or re.fullmatch(r"\d+\.\d+\.\d+", latest)):
                return latest
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass  # a malformed cache is a miss; the fresh read below rewrites it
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
        capture_output=True,
        text=True,
        timeout=5,
        check=True,
    )
    return [line.rsplit("/", 1)[-1] for line in run.stdout.splitlines()]


def _cache_path() -> Path:
    return Path(str(config.get("scratch.dir"))) / "update-check.json"


def _version(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in text.split("."))


if __name__ == "__main__":
    raise SystemExit(main())
