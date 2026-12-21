"""`update_notice`: the SessionStart line that names the update command when a newer release is tagged."""

from __future__ import annotations

import io
import json
from pathlib import Path
import sys

import pytest

from sy_tools import config, update_notice


def _install(
    tmp_path: Path, version: str, project: Path | None, scope: str = "project", user: bool = True
) -> tuple[Path, Path]:
    root = tmp_path / "cache" / "sy" / version
    (root / ".claude-plugin").mkdir(parents=True)
    manifest = {"version": version, "repository": "https://example.invalid/shipyard"}
    (root / ".claude-plugin" / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
    entries = [{"scope": "user", "projectPath": None, "installPath": str(root), "version": version}] if user else []
    if project:
        entries.append({"scope": scope, "projectPath": str(project), "installPath": str(root), "version": version})
    installed = tmp_path / "plugins" / "installed_plugins.json"
    installed.parent.mkdir()
    installed.write_text(json.dumps({"version": 2, "plugins": {"sy@shipyard": entries}}), encoding="utf-8")
    return root, installed


def _notice(out: str) -> str:
    return json.loads(out)["systemMessage"] if out else ""


def _run(monkeypatch, capsys, tmp_path, root, installed, cwd, tags):
    calls = []

    def ls_remote(repo):
        calls.append(repo)
        return tags

    monkeypatch.setattr(update_notice, "_remote_tags", ls_remote)
    monkeypatch.setenv("CLAUDE_CODE_PLUGIN_CACHE_DIR", str(installed.parent))
    monkeypatch.setattr(update_notice, "_cache_path", lambda: tmp_path / "update-check.json")
    monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", str(root))
    monkeypatch.setattr(sys, "argv", ["update_notice", "hook"])
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"cwd": str(cwd)})))
    code = update_notice.main()
    out, err = capsys.readouterr()
    return code, _notice(out), err, calls


def test_an_old_project_install_is_told_the_project_scope_command_once_a_day(tmp_path, monkeypatch, capsys):
    project = tmp_path / "repo"
    (project / "sub").mkdir(parents=True)
    root, installed = _install(tmp_path, "1.45.0", project)
    tags = ["sy--v1.9.0", "sy--v1.45.0", "sy--v1.46.2", "other-v9.0.0"]

    code, out, err, _ = _run(monkeypatch, capsys, tmp_path, root, installed, project / "sub", tags)

    assert (code, err) == (0, ""), err
    assert "1.45.0" in out and "1.46.2" in out, out
    assert f"cd {project} && claude plugin update sy@shipyard --scope project -y" in out, out
    assert "must change its pin first" in out, out
    again = _run(monkeypatch, capsys, tmp_path, root, installed, project / "sub", tags)
    assert again[3] == [] and "1.46.2" in again[1], "a second start within a day must read the cache, not the network"


def test_a_current_user_install_and_a_dev_checkout_print_nothing(tmp_path, monkeypatch, capsys):
    root, installed = _install(tmp_path, "1.46.2", None)
    code, out, err, _ = _run(monkeypatch, capsys, tmp_path, root, installed, tmp_path, ["sy--v1.46.2"])
    assert (code, out, err) == (0, "", ""), out + err

    checkout = tmp_path / "worktree"
    (checkout / ".claude-plugin").mkdir(parents=True)
    (checkout / ".claude-plugin" / "plugin.json").write_text('{"version": "1.0.0"}', encoding="utf-8")
    code, out, err, calls = _run(monkeypatch, capsys, tmp_path, checkout, installed, tmp_path, ["sy--v9.0.0"])
    assert (code, out, err, calls) == (0, "", "", []), "a --plugin-dir checkout is no install to update"


@pytest.mark.parametrize(
    "body",
    [
        "{not json",
        "[]",
        '{"latest": "1.0.0"}',
        '{"checked_at": "never", "latest": "1.0.0"}',
        '{"checked_at": "NOW", "latest": 5}',
        '{"checked_at": "NOW", "latest": "abc"}',
    ],
)
def test_a_malformed_cache_file_is_a_miss_and_is_rewritten(tmp_path, monkeypatch, capsys, body):
    root, installed = _install(tmp_path, "1.45.0", None)
    now = update_notice.datetime.now(update_notice.UTC).isoformat(timespec="seconds")
    (tmp_path / "update-check.json").write_text(body.replace("NOW", now), encoding="utf-8")

    code, out, err, calls = _run(monkeypatch, capsys, tmp_path, root, installed, tmp_path, ["sy--v1.46.2"])

    assert (code, err) == (0, ""), err
    assert "1.46.2" in out and len(calls) == 1, "a malformed cache must fall through to one fresh read"
    assert json.loads((tmp_path / "update-check.json").read_text(encoding="utf-8"))["latest"] == "1.46.2"


def test_an_unreachable_remote_is_reported_and_not_retried_the_same_day(tmp_path, monkeypatch, capsys):
    root, installed = _install(tmp_path, "1.45.0", None)

    def offline(repo):
        raise OSError("network unreachable")

    monkeypatch.setattr(update_notice, "_remote_tags", offline)
    monkeypatch.setenv("CLAUDE_CODE_PLUGIN_CACHE_DIR", str(installed.parent))
    monkeypatch.setattr(update_notice, "_cache_path", lambda: tmp_path / "update-check.json")
    monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", str(root))
    monkeypatch.setattr(sys, "argv", ["update_notice", "hook"])
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"cwd": str(tmp_path)})))
    assert update_notice.main() == 1
    assert "network unreachable" in capsys.readouterr().err

    code, out, err, calls = _run(monkeypatch, capsys, tmp_path, root, installed, tmp_path, ["sy--v2.0.0"])
    assert (code, out, err, calls) == (0, "", "", []), "a failed check waits a day like a successful one"


def test_an_old_install_started_outside_any_configured_repo_reports_without_a_traceback(tmp_path, monkeypatch, capsys):
    plugin = Path(__file__).resolve().parents[2]
    version = json.loads((plugin / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["version"]
    entry = {"scope": "user", "projectPath": None, "installPath": str(plugin), "version": version}
    installed = tmp_path / "home" / ".claude" / "plugins" / "installed_plugins.json"
    installed.parent.mkdir(parents=True)
    installed.write_text(json.dumps({"plugins": {"sy@shipyard": [entry]}}), encoding="utf-8")
    bare = tmp_path / "bare"
    bare.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("CLAUDE_CODE_PLUGIN_CACHE_DIR", raising=False)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    monkeypatch.chdir(bare)
    monkeypatch.setattr(update_notice, "_remote_tags", lambda repo: ["sy--v999.0.0"])
    monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", str(plugin))
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"cwd": str(bare), "source": "startup"})))
    config.reset_cache()
    try:
        monkeypatch.setattr(sys, "argv", ["update_notice", "hook"])
        assert update_notice.main() == 0
        out, err = capsys.readouterr()
        assert "999.0.0 is released" in _notice(out) and err == "", out + err
        cache = tmp_path / "home" / ".claude" / "shipyard" / "scratch" / "update-check.json"
        assert cache.is_file(), "with no repo config the cache lands under the shipped default scratch.dir"
        monkeypatch.setattr(sys, "argv", ["update_notice"])
        assert update_notice.main() == 1, "a startup hook never exits 2, not even on a usage error"
    finally:
        config.reset_cache()


def test_a_registry_under_a_custom_config_dir_yields_the_notice(tmp_path, monkeypatch, capsys):
    root, installed = _install(tmp_path, "1.45.0", None)
    config_dir = tmp_path / "claude-work"
    config_dir.mkdir()
    installed.parent.rename(config_dir / "plugins")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config_dir))
    monkeypatch.setattr(update_notice, "_remote_tags", lambda repo: ["sy--v1.46.0"])
    monkeypatch.setattr(update_notice, "_cache_path", lambda: tmp_path / "update-check.json")
    monkeypatch.delenv("CLAUDE_CODE_PLUGIN_CACHE_DIR", raising=False)
    monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", str(root))
    monkeypatch.setattr(sys, "argv", ["update_notice", "hook"])
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"cwd": str(tmp_path)})))
    assert update_notice.main() == 0
    out = capsys.readouterr().out
    assert "--scope user -y" in _notice(out), out


@pytest.mark.parametrize(
    ("scope", "folder", "in_project", "user", "expected"),
    [
        ("project", "my repo", True, True, "`cd '{project}' && claude plugin update sy@shipyard --scope project -y`"),
        ("local", "repo", False, True, "`claude plugin update sy@shipyard --scope user -y`"),
        ("local", "repo", True, False, "`cd {project} && claude plugin update sy@shipyard --scope local -y`"),
    ],
    ids=["quoted-path", "other-projects-local-entry", "local-entry-for-this-project"],
)
def test_the_update_command_matches_the_install_entry_this_session_runs(
    tmp_path, monkeypatch, capsys, scope, folder, in_project, user, expected
):
    project = tmp_path / folder
    elsewhere = tmp_path / "elsewhere"
    project.mkdir()
    elsewhere.mkdir()
    root, installed = _install(tmp_path, "1.45.0", project, scope=scope, user=user)
    cwd = project if in_project else elsewhere
    code, notice, err, _ = _run(monkeypatch, capsys, tmp_path, root, installed, cwd, ["sy--v1.46.0"])
    assert (code, err) == (0, ""), err
    assert expected.format(project=project) in notice, notice
