"""`scripts/stall_watch.sh`: wakes the session when a background job's progress stops, never when it ends."""
from __future__ import annotations

from pathlib import Path
import subprocess

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/stall_watch.sh"


def _watch(progress: Path, job: str, stall: int = 2) -> subprocess.CompletedProcess[str]:
    # Detached, so the finished job is reaped by init and not left as a zombie that still answers `kill -0`.
    pid = subprocess.run(["bash", "-c", f"({job}) >/dev/null 2>&1 & echo $!"], capture_output=True, text=True).stdout
    try:
        return subprocess.run([SCRIPT, str(progress), str(stall), pid.strip()], capture_output=True, text=True,
                              timeout=30)
    finally:
        subprocess.run(["kill", pid.strip()], capture_output=True)


def test_a_job_whose_progress_stops_is_reported_as_stalled(tmp_path):
    progress = tmp_path / "progress.json"
    run = _watch(progress, f"echo '{{\"done\": 3}}' > {progress}; sleep 20")
    assert run.returncode == 3 and "stalled" in run.stdout and '"done": 3' in run.stdout, run


def test_a_job_that_keeps_moving_then_ends_is_not_a_stall(tmp_path):
    progress = tmp_path / "progress.json"
    run = _watch(progress, f"for i in 1 2 3 4 5; do echo $i > {progress}; sleep 1; done")
    assert run.returncode == 0 and "ended" in run.stdout, run


def test_a_bad_call_is_a_usage_error(tmp_path):
    assert subprocess.run([SCRIPT, str(tmp_path / "p")], capture_output=True).returncode == 64
