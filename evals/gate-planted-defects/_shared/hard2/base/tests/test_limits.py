from datetime import date
import unittest

from ledger.calendar import business_day, day_bounds
from ledger.limits import debited_on

from .support import memory_store, record


class LimitsTest(unittest.TestCase):
    def test_a_day_runs_between_local_midnights(self) -> None:
        start, end = day_bounds(date(2024, 3, 6))
        self.assertEqual(
            (business_day(start - 1), business_day(start), business_day(end)),
            (date(2024, 3, 5), date(2024, 3, 6), date(2024, 3, 7)),
        )

    def test_debited_on_counts_the_days_posted_debits(self) -> None:
        store = memory_store()
        start, end = day_bounds(date(2024, 3, 6))
        store.upsert_records(
            [
                record("r1", "acc-1", -300, start * 1000),
                record("r2", "acc-1", -200, end * 1000 - 1),
                record("r3", "acc-1", -50, end * 1000),
                record("r4", "acc-1", 900, start * 1000 + 5),
                record("r5", "acc-1", -70, start * 1000 + 6, status="pending"),
            ]
        )
        self.assertEqual(debited_on(store, "acc-1", date(2024, 3, 6)), 500)
