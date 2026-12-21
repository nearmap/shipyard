"""`scripts/plugin_pixi.sh`, run from a copy in a temporary plugin root with a stub `pixi` on `PATH`."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

PLUGIN_ROOT = Path(__file__).resolve().parents[2]


def test_writes_the_detached_config_once_and_never_overwrites(tmp_path: Path) -> None:
    root, cache = _plugin_copy(tmp_path), tmp_path / "xdg"
    config = root / ".pixi" / "config.toml"

    first = _launch(tmp_path, root, cache)
    assert first.returncode == 0, first.stderr
    written = config.read_text()
    assert written == f'detached-environments = "{cache}/shipyard/pixi-envs"\n', written
    argv = (tmp_path / "argv").read_text().split("\n")[:-1]
    assert argv == ["run", "--manifest-path", str(root / "pyproject.toml"), "sy-server"], argv

    assert _launch(tmp_path, root, tmp_path / "elsewhere").returncode == 0
    assert config.read_text() == written, "a second run rewrote the config"

    config.write_text("# custom\n")
    assert _launch(tmp_path, root, cache).returncode == 0
    assert config.read_text() == "# custom\n", "an existing config was overwritten"


def test_prunes_only_entries_whose_every_manifest_is_gone(tmp_path: Path) -> None:
    root, cache = _plugin_copy(tmp_path), tmp_path / "xdg"
    envs = cache / "shipyard" / "pixi-envs"
    live, gone = root / "pyproject.toml", tmp_path / "removed" / "pyproject.toml"
    _env(envs / "stale", gone)
    _env(envs / "current", live)
    _env(envs / "mixed", gone, "a")
    _env(envs / "mixed", live, "b")
    (envs / "unrecorded" / "envs" / "default").mkdir(parents=True)

    done = _launch(tmp_path, root, cache)
    assert done.returncode == 0, done.stderr
    kept = sorted(p.name for p in envs.iterdir())
    assert kept == ["current", "mixed", "unrecorded"], kept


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


def _launch(tmp_path: Path, root: Path, xdg_cache: Path) -> subprocess.CompletedProcess[str]:
    env = {"PATH": f"{tmp_path / 'bin'}:/usr/bin:/bin", "HOME": str(tmp_path), "XDG_CACHE_HOME": str(xdg_cache)}
    script = root / "scripts" / "plugin_pixi.sh"
    return subprocess.run(["bash", str(script), "run", "sy-server"], env=env, capture_output=True, text=True)


def _env(entry: Path, manifest: Path, name: str = "default") -> None:
    meta = entry / "envs" / name / "conda-meta"
    meta.mkdir(parents=True)
    (meta / "pixi").write_text(json.dumps({"manifest_path": str(manifest), "environment_name": name}, indent=2))
