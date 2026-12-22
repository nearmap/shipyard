"""Durable resume points for long-running jobs: one JSON file per job, replaced atomically."""

import json
import os
from pathlib import Path


def load_offset(path: Path) -> int:
    """The offset last saved at `path`, or 0 when the job has never saved one."""
    if not path.exists():
        return 0
    return json.loads(path.read_text())["offset"]


def save_offset(path: Path, offset: int) -> None:
    """Persist `offset` at `path`; a crash mid-write leaves the previous offset intact."""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"offset": offset}))
    os.replace(tmp, path)
