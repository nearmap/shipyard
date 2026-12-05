"""`install.sh`'s own refusals, run against a stub `python` on `PATH`."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    ("version", "version_info", "refused"),
    [("3.11.9", (3, 11, 9), True), ("3.12.0", (3, 12, 0), False)],
)
def test_install_python_floor_is_3_12(tmp_path: Path, version: str, version_info: tuple, refused: bool) -> None:
    python = tmp_path / "python"
    python.write_text(
        "#!/bin/sh\n"
        f'[ "$1" = -V ] && echo "Python {version}" && exit 0\n'
        f'[ "$1" = -c ] && exec {sys.executable} -c '
        f'"import sys; sys.version_info = {version_info}; exec(sys.argv[1])" "$2"\n'
        "exit 1\n",
        encoding="utf-8",
    )
    pixi = tmp_path / "pixi"
    pixi.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    for stub in (python, pixi):
        stub.chmod(0o755)
    result = subprocess.run(
        ["bash", str(PLUGIN_ROOT / "install.sh")],
        env={"PATH": f"{tmp_path}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    if refused:
        assert result.returncode == 1, result
        assert f"Python {version}" in result.stderr and "3.12 or newer" in result.stderr, result.stderr
    else:
        assert "3.12 or newer" not in result.stderr, result.stderr
