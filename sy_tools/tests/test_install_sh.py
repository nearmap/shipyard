"""`install.sh`'s own refusals, run against a stub `python` on `PATH`."""

from __future__ import annotations

from pathlib import Path
import subprocess

PLUGIN_ROOT = Path(__file__).resolve().parents[2]


def test_install_refuses_a_python_below_3_12(tmp_path: Path) -> None:
    stub = tmp_path / "python"
    stub.write_text('#!/bin/sh\n[ "$1" = -V ] && echo "Python 3.11.9" && exit 0\nexit 1\n', encoding="utf-8")
    stub.chmod(0o755)
    result = subprocess.run(
        ["bash", str(PLUGIN_ROOT / "install.sh")],
        env={"PATH": f"{tmp_path}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1, result
    assert "Python 3.11.9" in result.stderr and "3.12 or newer" in result.stderr, result.stderr
