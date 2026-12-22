import unittest

from ledger.errors import StoreBusy
from ledger.store import Store
from ledger.worker import WINDOW_S, Window, run_all, run_due

from .support import memory_store


class WorkerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.store = memory_store()
        self.store.set_checkpoint("job", 0)

    def test_checkpoint_advances_over_finished_windows(self) -> None:
        seen: list[int] = []
        done = run_due(self.store, "job", lambda store, window: seen.append(window.start), 3 * WINDOW_S + 5)
        self.assertEqual(done, 3 * WINDOW_S)
        self.assertEqual(sorted(seen), [0, WINDOW_S, 2 * WINDOW_S])
        self.assertEqual(self.store.checkpoint("job"), 3 * WINDOW_S)

    def test_transient_window_stops_the_advance(self) -> None:
        def job(store: Store, window: Window) -> None:
            if window.start == WINDOW_S:
                raise StoreBusy("database is locked")

        self.assertEqual(run_due(self.store, "job", job, 3 * WINDOW_S), WINDOW_S)

    def test_later_job_stops_at_the_earlier_jobs_checkpoint(self) -> None:
        def first(store: Store, window: Window) -> None:
            if window.start == WINDOW_S:
                raise StoreBusy("database is locked")

        self.store.set_checkpoint("first", 0)
        self.store.set_checkpoint("second", 0)
        run_all(self.store, {"first": first, "second": lambda store, window: None}, 3 * WINDOW_S)
        self.assertEqual(self.store.checkpoint("second"), WINDOW_S)
