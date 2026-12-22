"""Runs each job over the windows it has not finished yet."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import logging

from .errors import TransientError
from .store import Store

log = logging.getLogger(__name__)

GO_LIVE = 1_704_067_200
WINDOW_S = 3600
WORKERS = 4


@dataclass(frozen=True)
class Window:
    """Half-open [start, end) on the scheduler's clock, in epoch seconds."""

    start: int
    end: int


Job = Callable[[Store, Window], object]


def run_all(store: Store, jobs: dict[str, Job], now: int) -> None:
    """Run `jobs` in registration order.

    Each job's horizon is the checkpoint of the job before it, so a job never runs a window that an earlier
    job has not finished.
    """
    horizon = now
    for name, job in jobs.items():
        horizon = run_due(store, name, job, horizon)


def run_due(store: Store, name: str, job: Job, horizon: int) -> int:
    """Run `job` over every whole window between its checkpoint and `horizon`; return the new checkpoint.

    A job that has never run starts at GO_LIVE. Due windows run concurrently on WORKERS threads that share
    `store`. The checkpoint advances over the leading windows that returned. A window that raises
    TransientError stops the advance there and runs again next time, so a job must be safe to repeat.
    Any other exception propagates.
    """
    start = store.checkpoint(name)
    if start is None:
        start = GO_LIVE
    windows = [Window(s, s + WINDOW_S) for s in range(start, horizon - WINDOW_S + 1, WINDOW_S)]
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = [pool.submit(job, store, window) for window in windows]
    done = start
    for window, future in zip(windows, futures, strict=True):
        try:
            future.result()
        except TransientError as exc:
            log.warning("worker.window_retry", extra={"job": name, "start": window.start, "error": str(exc)})
            break
        done = window.end
    if done != start:
        store.set_checkpoint(name, done)
    return done
