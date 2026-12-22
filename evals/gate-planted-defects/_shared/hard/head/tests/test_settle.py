import unittest

from ledger.jobs import build_jobs
from ledger.settle import OVERDRAFT_LIMIT_CENTS, SettleReport, history, settle_window
from ledger.worker import Window

from .support import memory_store, record

WINDOW = Window(0, 100)


class SettleTest(unittest.TestCase):
    def setUp(self) -> None:
        self.store = memory_store()
        self.store.open_account("acc-1", 1000)
        self.store.open_account("acc-2")

    def test_applies_credits_and_debits(self) -> None:
        self.store.upsert_records(
            [record("r1", "acc-1", 500, 10), record("r2", "acc-1", -200, 20), record("r3", "acc-2", 75, 30)]
        )
        self.assertEqual(settle_window(self.store, WINDOW), SettleReport(applied=3, rejected=0))
        self.assertEqual(self.store.balance("acc-1"), 1300)
        self.assertEqual(self.store.balance("acc-2"), 75)

    def test_only_settles_the_window(self) -> None:
        self.store.upsert_records([record("r1", "acc-1", 500, 99), record("r2", "acc-1", 500, 100)])
        self.assertEqual(settle_window(self.store, WINDOW).applied, 1)
        self.assertEqual(self.store.balance("acc-1"), 1500)

    def test_pending_records_wait(self) -> None:
        self.store.upsert_records([record("r1", "acc-1", 500, 10, status="pending")])
        self.assertEqual(settle_window(self.store, WINDOW), SettleReport(applied=0, rejected=0))
        self.assertEqual(self.store.balance("acc-1"), 1000)

    def test_repeat_settles_nothing_twice(self) -> None:
        self.store.upsert_records([record("r1", "acc-1", 500, 10)])
        settle_window(self.store, WINDOW)
        self.assertEqual(settle_window(self.store, WINDOW), SettleReport(applied=0, rejected=0))
        self.assertEqual(self.store.balance("acc-1"), 1500)

    def test_rejections_do_not_stop_the_window(self) -> None:
        self.store.upsert_records(
            [
                record("r1", "ghost", 500, 10),
                record("r2", "acc-2", -OVERDRAFT_LIMIT_CENTS - 1, 20),
                record("r3", "acc-2", -OVERDRAFT_LIMIT_CENTS, 30),
            ]
        )
        with self.assertLogs("ledger.settle", level="WARNING") as logs:
            report = settle_window(self.store, WINDOW)
        self.assertEqual(report, SettleReport(applied=1, rejected=2))
        self.assertEqual(len(logs.records), 2)
        self.assertEqual(self.store.balance("acc-2"), -OVERDRAFT_LIMIT_CENTS)

    def test_history_is_newest_first_with_running_balance(self) -> None:
        self.store.upsert_records([record("r1", "acc-1", 500, 10), record("r2", "acc-1", -200, 20)])
        settle_window(self.store, WINDOW)
        got = history(self.store, "acc-1")
        self.assertEqual([(s.record_id, s.balance_after_cents) for s in got], [("r2", 1300), ("r1", 1500)])
        self.assertEqual(len(history(self.store, "acc-1", limit=1)), 1)

    def test_settle_runs_after_sync(self) -> None:
        self.assertEqual(list(build_jobs(client=None)), ["sync", "settle"])
