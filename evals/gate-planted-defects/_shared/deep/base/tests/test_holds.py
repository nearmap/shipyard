import unittest

from ledger.holds import has_hold, place_hold, release_hold
from ledger.statement import summary

from .support import memory_store


class HoldsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.store = memory_store()
        self.store.open_account("acc-1", 10_000)

    def test_statement_shows_balance_and_holds(self) -> None:
        self.assertEqual(summary(self.store, "acc-1"), "acc-1: balance 100.00, held 0.00")
        place_hold(self.store, "dispute:1", "acc-1", 2_500)
        place_hold(self.store, "dispute:2", "acc-1", 1_250)
        place_hold(self.store, "dispute:2", "acc-1", 9_999)
        self.assertEqual(summary(self.store, "acc-1"), "acc-1: balance 100.00, held 37.50")

    def test_release_removes_the_hold(self) -> None:
        place_hold(self.store, "dispute:1", "acc-1", 2_500)
        release_hold(self.store, "dispute:1")
        self.assertFalse(has_hold(self.store, "dispute:1"))
