"""`scripts/plugin_pixi.sh`, run from a copy in a temporary plugin root with a stub `pixi` on `PATH`."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

PLUGIN_ROOT = Path(__file__).resolve().parents[2]


def test_writes_the_detached_config_once_and_prunes_the_directory_it_names(tmp_path: Path) -> None:
    root, cache = _plugin_copy(tmp_path), tmp_path / "xdg"
    config = root / ".pixi" / "config.toml"
    named, other = cache / "shipyard" / "pixi-envs", tmp_path / "elsewhere" / "shipyard" / "pixi-envs"

    first = _launch(tmp_path, root, cache)
    assert first.returncode == 0, first.stderr
    written = config.read_text()
    assert written == f'detached-environments = "{named}"\n', written
    argv = (tmp_path / "argv").read_text().split("\n")[:-1]
    assert argv == ["run", "--manifest-path", str(root / "pyproject.toml"), "sy-server"], argv

    _env(named / "stale", tmp_path / "removed-a" / "pyproject.toml")
    _env(other / "stale", tmp_path / "removed-b" / "pyproject.toml")
    assert _launch(tmp_path, root, tmp_path / "elsewhere").returncode == 0
    assert config.read_text() == written, "a second run rewrote the config"
    assert not (named / "stale").exists() and (other / "stale").exists(), "pruned a directory the config does not name"

    assert _launch(tmp_path, root, "relative/xdg").returncode == 0, "a relative XDG_CACHE_HOME is ignored"


def test_an_existing_config_keeps_its_content_and_gains_the_key_only_when_missing(tmp_path: Path) -> None:
    root = _plugin_copy(tmp_path)
    config = root / ".pixi" / "config.toml"
    config.parent.mkdir()

    config.write_text('detached-environments = "/custom"\n')
    assert _launch(tmp_path, root, tmp_path / "xdg").returncode == 0
    assert config.read_text() == 'detached-environments = "/custom"\n', "a config with the key was changed"

    for quoted in ('"detached-environments" = "/custom"\n', "'detached-environments' = '/custom'\n"):
        config.write_text(quoted)
        assert _launch(tmp_path, root, tmp_path / "xdg").returncode == 0
        assert config.read_text() == quoted, "a quoted key was not recognised"

    config.write_text('[pypi-config]\nindex-url = "https://example.invalid"\n')
    assert _launch(tmp_path, root, tmp_path / "xdg").returncode == 0
    expected = f'detached-environments = "{tmp_path}/xdg/shipyard/pixi-envs"\n[pypi-config]\n'
    assert config.read_text().startswith(expected), config.read_text()
    assert config.read_text().endswith('index-url = "https://example.invalid"\n'), config.read_text()


def test_a_pin_whose_cache_base_is_gone_is_repointed_to_the_current_cache(tmp_path: Path) -> None:
    root = _plugin_copy(tmp_path)
    config = root / ".pixi" / "config.toml"
    config.parent.mkdir()
    gone = tmp_path / "gone-home" / ".cache" / "shipyard" / "pixi-envs"
    rest = '[pypi-config]\nindex-url = "https://example.invalid"\n'
    for key in ("detached-environments", '"detached-environments"', "'detached-environments'"):
        config.write_text(f'{key} = "{gone}"\n{rest}')
        done = _launch(tmp_path, root, tmp_path / "xdg")
        assert done.returncode == 0 and (tmp_path / "argv").exists(), done.stderr
        assert config.read_text() == f'detached-environments = "{tmp_path}/xdg/shipyard/pixi-envs"\n{rest}', key
        assert f"from {gone}, which is gone" in done.stderr, done.stderr


def test_a_pin_that_may_only_be_unmounted_or_unsearchable_is_kept(tmp_path: Path) -> None:
    root = _plugin_copy(tmp_path)
    config = root / ".pixi" / "config.toml"
    config.parent.mkdir()
    mount_point, locked = tmp_path / "mnt", tmp_path / "locked"
    mount_point.mkdir()
    (locked / "home" / ".cache").mkdir(parents=True)
    locked.chmod(0)
    try:
        for base in (mount_point / "home" / ".cache", locked / "home" / ".cache"):
            pin = f'detached-environments = "{base}/shipyard/pixi-envs"\n'
            config.write_text(pin)
            done = _launch(tmp_path, root, tmp_path / "xdg")
            assert done.returncode == 0 and config.read_text() == pin, done.stderr
            assert "may only be unmounted; keeping it" in done.stderr, done.stderr
    finally:
        locked.chmod(0o755)


def test_a_config_setting_the_key_twice_fails_loudly(tmp_path: Path) -> None:
    root = _plugin_copy(tmp_path)
    config = root / ".pixi" / "config.toml"
    config.parent.mkdir()
    config.write_text('detached-environments = "/a"\ndetached-environments = "/b"\n')
    done = _launch(tmp_path, root, tmp_path / "xdg")
    assert done.returncode != 0 and "detached-environments once" in done.stderr, done
    assert not (tmp_path / "argv").exists(), "pixi ran against a config it cannot parse"


def test_losing_the_first_start_race_keeps_the_winners_config(tmp_path: Path) -> None:
    root = _plugin_copy(tmp_path)
    config = root / ".pixi" / "config.toml"
    winner = f'detached-environments = "{tmp_path}/shipyard/pixi-envs"\n'
    ln = tmp_path / "bin" / "ln"
    ln.write_text(f"#!/bin/sh\nprintf '%s' '{winner}' > \"$2\"\nexec /bin/ln \"$@\"\n")
    ln.chmod(0o755)
    done = _launch(tmp_path, root, tmp_path / "xdg")
    assert done.returncode == 0, done.stderr
    assert config.read_text() == winner, config.read_text()
    assert sorted(p.name for p in config.parent.iterdir()) == ["config.toml"], "the temp file was left behind"


def test_without_hard_links_the_config_is_still_installed(tmp_path: Path) -> None:
    root = _plugin_copy(tmp_path)
    ln = tmp_path / "bin" / "ln"
    ln.write_text('#!/bin/sh\necho "ln: failed to create hard link: Operation not permitted" >&2\nexit 1\n')
    ln.chmod(0o755)
    done = _launch(tmp_path, root, tmp_path / "xdg")
    assert done.returncode == 0, done.stderr
    config = root / ".pixi" / "config.toml"
    assert config.read_text() == f'detached-environments = "{tmp_path}/xdg/shipyard/pixi-envs"\n', config.read_text()
    assert (tmp_path / "argv").exists(), "pixi did not run"


def test_a_cache_on_a_network_filesystem_warns_and_still_runs(tmp_path: Path) -> None:
    root = _plugin_copy(tmp_path)
    findmnt = tmp_path / "bin" / "findmnt"
    for fs, warned in (("nfs4", True), ("fuse.sshfs", True), ("overlay", False)):
        findmnt.write_text(f"#!/bin/sh\necho {fs}\n")
        findmnt.chmod(0o755)
        done = _launch(tmp_path, root, tmp_path / "xdg" / "not-yet-made")
        assert done.returncode == 0 and (tmp_path / "argv").exists(), done.stderr
        assert ("network filesystem" in done.stderr) is warned, (fs, done.stderr)


def test_prunes_only_entries_whose_every_manifest_directory_is_gone(tmp_path: Path) -> None:
    root, cache = _plugin_copy(tmp_path), tmp_path / "xdg"
    envs = cache / "shipyard" / "pixi-envs"
    live, gone = root / "pyproject.toml", tmp_path / "removed" / "pyproject.toml"
    hidden = tmp_path / "locked" / "version" / "pyproject.toml"
    hidden.parent.mkdir(parents=True)
    hidden.write_text("")
    _env(envs / "stale", gone)
    _env(envs / "current", live)
    _env(envs / "mixed", gone, "a")
    _env(envs / "mixed", live, "b")
    _env(envs / "unreadable", hidden)
    (envs / "unrecorded" / "envs" / "default").mkdir(parents=True)

    hidden.parent.chmod(0)
    try:
        done = _launch(tmp_path, root, cache)
    finally:
        hidden.parent.chmod(0o755)
    assert done.returncode == 0, done.stderr
    kept = sorted(p.name for p in envs.iterdir())
    assert kept == ["current", "mixed", "unreadable", "unrecorded"], kept


def _plugin_copy(tmp_path: Path) -> Path:
    root = tmp_path / "plugin"
    (root / "scripts").mkdir(parents=True)
    shutil.copy(PLUGIN_ROOT / "scripts" / "plugin_pixi.sh", root / "scripts")
    (root / "pyproject.toml").write_text("")
    pixi = tmp_path / "bin" / "pixi"
    pixi.parent.mkdir()
    pixi.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{tmp_path}/argv"\n')
    pixi.chmod(0o755)
    return root


def _launch(tmp_path: Path, root: Path, xdg_cache: Path | str) -> subprocess.CompletedProcess[str]:
    env = {"PATH": f"{tmp_path / 'bin'}:/usr/bin:/bin", "HOME": str(tmp_path), "XDG_CACHE_HOME": str(xdg_cache)}
    script = root / "scripts" / "plugin_pixi.sh"
    return subprocess.run(["bash", str(script), "run", "sy-server"], env=env, capture_output=True, text=True)


def _env(entry: Path, manifest: Path, name: str = "default") -> None:
    meta = entry / "envs" / name / "conda-meta"
    meta.mkdir(parents=True)
    (meta / "pixi").write_text(json.dumps({"manifest_path": str(manifest), "environment_name": name}, indent=2))
