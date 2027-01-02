"""The durable file primitives: a write no reader sees half of, and a read of a JSONL log a write may have torn."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


def atomic_write(path: Path, text: str) -> None:
    """Write `text` to `path` by renaming over the destination, so a reader never sees a half-written file."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def append_jsonl(path: Path, row: dict[str, Any]) -> None:
    """Append `row` to the log at `path` as one line, first ending a last line that an earlier write left torn."""
    with path.open("ab+") as fh:
        torn = False
        if fh.tell():
            fh.seek(-1, os.SEEK_END)
            torn = fh.read(1) != b"\n"
        fh.write((("\n" if torn else "") + json.dumps(row) + "\n").encode())


def read_jsonl(path: Path) -> tuple[list[dict[str, Any]], int]:
    """The JSON objects in `path`, one a line, and how many lines are not one, such as a write cut short.

    A blank line is neither.
    """
    rows: list[dict[str, Any]] = []
    torn = 0
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines() if path.is_file() else []:
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            row = None
        if isinstance(row, dict):
            rows.append(row)
        else:
            torn += 1
    return rows, torn
