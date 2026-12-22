"""Nightly CSV export of the local store, resumable through ledger.state."""

from collections.abc import Callable, Iterator
from pathlib import Path

from . import state


def export(rows: Callable[[int], Iterator[dict]], write: Callable[[dict], None], checkpoint: Path) -> int:
    """Write every row from the saved offset on, saving the offset after each row; return the final offset."""
    offset = state.load_offset(checkpoint)
    for row in rows(offset):
        write(row)
        offset += 1
        state.save_offset(checkpoint, offset)
    return offset
