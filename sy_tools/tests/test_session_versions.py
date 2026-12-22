"""`session_versions` over a real plugin folder: installed, then a git checkout, then a changed one."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess

import pytest

from sy_tools import session_versions


def test_a_session_keeps_each_version_it_ran_once_in_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "plugin"
    manifest = root / ".claude-plugin" / "plugin.json"
    manifest.parent.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", str(root))

    def git(*args: str) -> str:
        identity = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
        return subprocess.run(
            ["git", *identity, *args], cwd=root, check=True, capture_output=True, text=True
        ).stdout.strip()

    manifest.write_text(json.dumps({"version": "1.57.0"}))
    session_versions.record("s")
    session_versions.record("s")
    manifest.write_text(json.dumps({"version": "1.58.0"}))
    session_versions.record("s")
    git("init", "-q")
    git("add", "-A")
    git("commit", "-qm", "base")
    session_versions.record("s")
    (root / "new-skill.md").write_text("x")
    session_versions.record("s")

    rows, torn = session_versions.recorded("s")
    sha = git("rev-parse", "HEAD")[:8]
    assert torn == 0
    assert [session_versions.label(r) for r in rows] == ["1.57.0", "1.58.0", f"1.58.0+{sha}", f"1.58.0+{sha}-dirty"], (
        rows
    )


def test_a_copied_transcript_s_name_has_no_recorded_versions() -> None:
    assert session_versions.recorded("abc.bak") == ([], 0)
