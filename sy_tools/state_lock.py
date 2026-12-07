"""An exclusive lock on one ship-state file, so the hook's write and a tool's write never lose each other."""

from __future__ import annotations

from collections.abc import Generator
import contextlib
from pathlib import Path


@contextlib.contextmanager
def locked(state: Path) -> Generator[None]:
    """Hold `flock(LOCK_EX)` on `<state>.lock` beside `state` for the block.

    A writer loads the state, computes its fields and writes them all inside the block, re-reading the file
    after the lock is held, so no write is computed from a copy another writer has since replaced.
    """
    import fcntl  # POSIX-only: a module-level import would stop the server loading at all on Windows.

    with state.with_name(state.name + ".lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield
