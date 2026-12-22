import unittest

from ledger.fees import DAY_S, FeeLine, fee_lines, settle_fees
from ledger.jobs import build_jobs
from ledger.worker import GO_LIVE, WINDOW_S, Window

from .fakes import FakeClient
from .support import memory_store, record

DAY_END = GO_LIVE + 3 * DAY_S
CLOSING = Window(DAY_END - WINDOW_S, DAY_END)
NOON_MS = (DAY_END - DAY_S // 2) * 1000


class FeesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.store = memory_store()
        self.client = FakeClient(
            {"acc-1": "standard", "acc-2": "premium", "acc-3": "standard"}, {"standard": 30, "premium": 15}
        )

    def test_closing_window_settles_the_day(self) -> None:
        self.store.upsert_records(
            [
                record("r1", "acc-1", 100_000, NOON_MS),
                record("r2", "acc-1", -20_050, NOON_MS + 1),
                record("r3", "acc-2", 40_000, NOON_MS + 2),
                record("r4", "acc-3", 9_000, NOON_MS + 3, status="pending"),
            ]
        )
        self.assertEqual(settle_fees(self.client, self.store, CLOSING), 2)
        self.assertEqual(
            fee_lines(self.store, "2024-01-03"),
            [
                FeeLine("2024-01-03", "acc-1", "standard", 120_050, 360),
                FeeLine("2024-01-03", "acc-2", "premium", 40_000, 60),
            ],
        )

    def test_other_windows_settle_nothing(self) -> None:
        self.store.upsert_records([record("r1", "acc-1", 100_000, NOON_MS)])
        self.assertEqual(settle_fees(self.client, self.store, Window(DAY_END - 2 * WINDOW_S, DAY_END - WINDOW_S)), 0)
        self.assertEqual(fee_lines(self.store, "2024-01-03"), [])

    def test_only_the_days_records_count(self) -> None:
        first_ms = (DAY_END - DAY_S) * 1000
        self.store.upsert_records(
            [
                record("r1", "acc-1", 1_000, first_ms - 1),
                record("r2", "acc-1", 20_000, first_ms),
                record("r3", "acc-1", 30_000, DAY_END * 1000 - 1),
                record("r4", "acc-1", 4_000, DAY_END * 1000),
            ]
        )
        settle_fees(self.client, self.store, CLOSING)
        self.assertEqual([line.volume_cents for line in fee_lines(self.store, "2024-01-03")], [50_000])

    def test_repeat_replaces_the_days_lines(self) -> None:
        self.store.upsert_records([record("r1", "acc-1", 100_000, NOON_MS)])
        settle_fees(self.client, self.store, CLOSING)
        self.store.upsert_records([record("r2", "acc-1", 100_000, NOON_MS + 1)])
        settle_fees(self.client, self.store, CLOSING)
        self.assertEqual([line.fee_cents for line in fee_lines(self.store, "2024-01-03")], [600])

    def test_fees_run_after_sync(self) -> None:
        self.assertEqual(list(build_jobs(client=None)), ["sync", "fees"])
