"""High-water guard for a nightly count that can only grow."""

from pathlib import Path

from . import state


class ShortRun(RuntimeError):
    """A run reported a lower count than an earlier run did."""


def check(path: Path, count: int) -> None:
    """Raise `ShortRun` when `count` is below the highest count saved at `path`; otherwise save it.

    The nightly job passes `sync_all`'s return value: the record set is append-only, so the number of records a
    sync copies never falls from one night to the next, and a lower number means the sync stopped early.
    """
    high = state.load_offset(path)
    if count < high:
        raise ShortRun(f"count {count} is below the high-water mark {high}")
    state.save_offset(path, count)
