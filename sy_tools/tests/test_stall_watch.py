"""`scripts/stall_watch.sh`: wakes the session when a background job's progress stops, never when it ends."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/stall_watch.sh"
BSD_STAT = """#!/bin/sh
[ "$1" = -f ] && [ "$2" = %m:%z ] || { echo "stat: illegal option -- c" >&2; exit 1; }
exec {real} -c %Y:%s "$3"
"""


@pytest.fixture(params=["host", "bsd"])
def stat_env(request, tmp_path) -> dict[str, str]:
    """The host's own `stat`, then one that rejects `-c` and answers `-f`, as BSD's does."""
    if request.param == "host":
        return dict(os.environ)
    stub = tmp_path / "bin/stat"
    stub.parent.mkdir()
    real = subprocess.run(["bash", "-c", "command -v stat"], capture_output=True, text=True, check=True).stdout.strip()
    if subprocess.run([real, "-c", "%Y", str(tmp_path)], capture_output=True).returncode:
        pytest.skip("the host's own stat already rejects -c")
    stub.write_text(BSD_STAT.replace("{real}", real))
    stub.chmod(0o755)
    return {**os.environ, "PATH": f"{stub.parent}:{os.environ['PATH']}"}


def _watch(progress: Path, job: str, env: dict[str, str]) -> tuple[subprocess.CompletedProcess[str], bool]:
    """The watch's own result on a 2-second stall, and whether the job was still running when it returned."""
    started = subprocess.run(["bash", "-c", f"({job}) >/dev/null 2>&1 & echo $!"], capture_output=True, text=True)
    pid = started.stdout.strip()
    try:
        run = subprocess.run([SCRIPT, progress, "2", pid], capture_output=True, text=True, timeout=30, env=env)
        return run, subprocess.run(["kill", "-0", pid], capture_output=True).returncode == 0
    finally:
        subprocess.run(["kill", pid], capture_output=True)


def test_a_job_whose_progress_stops_is_reported_as_stalled_and_left_running(tmp_path, stat_env):
    progress = tmp_path / "progress.json"
    run, job_runs = _watch(progress, f"echo '{{\"done\": 3}}' > {progress}; sleep 20", stat_env)
    assert run.returncode == 3 and "stalled" in run.stdout and '"done": 3' in run.stdout, run
    assert job_runs, "the watch must never stop the job"


def test_a_job_that_never_writes_its_progress_file_is_stalled(tmp_path, stat_env):
    run, _ = _watch(tmp_path / "progress.json", "sleep 20", stat_env)
    assert run.returncode == 3 and "stalled" in run.stdout, run


def test_a_job_that_keeps_moving_then_ends_is_not_a_stall(tmp_path, stat_env):
    progress = tmp_path / "progress.json"
    run, _ = _watch(progress, f"for i in 1 2 3 4 5; do echo $i > {progress}; sleep 1; done", stat_env)
    assert run.returncode == 0 and "ended" in run.stdout, run


@pytest.mark.parametrize("args", [["p"], ["p", "0", "1"], ["p", "ten", "1"], ["p", "600", ""]])
def test_a_bad_call_is_a_usage_error_and_never_reads_as_an_ended_job(args):
    assert subprocess.run([SCRIPT, *args], capture_output=True).returncode == 64
