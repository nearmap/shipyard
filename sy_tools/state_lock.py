"""An exclusive lock on one file that more than one process writes, so that no write loses another."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Generator
import contextlib
from pathlib import Path
import time
from typing import IO, NamedTuple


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


class StillHeld(TimeoutError):
    """Another session did not let go of the lock in time. The message can be shown."""


class Held(NamedTuple):
    handle: IO[str] | None
    """The open lock file; None where this system has no file locks."""
    waited: bool


@contextlib.asynccontextmanager
async def waiting(lock: Path, seconds: float, step: float = 0.1) -> AsyncGenerator[Held]:
    """Hold the lock file `lock` for the block, on an event loop that others share.

    It tries and sleeps, and never waits inside the lock call: the calls of one server share one event loop, so a
    blocked second one would stop the first for good. Without file locks it goes on. Raises `StillHeld` when
    another one has held it for `seconds`, and any other `OSError` when the file cannot be opened.
    """
    import anyio  # a hook on bare `python` imports this module

    try:
        import fcntl
    except ImportError:
        yield Held(None, waited=False)
        return
    handle = lock.open("a+")
    try:
        waited, until = False, time.monotonic() + seconds
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= until:
                    raise StillHeld(f"another session has held {lock.name} for {seconds:.0f} seconds") from None
                waited = True
                await anyio.sleep(step)
            except OSError:  # this file system has no locks
                break
        yield Held(handle, waited)
    finally:
        with contextlib.suppress(OSError):
            handle.close()
