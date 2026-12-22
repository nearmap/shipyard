import unittest

from ledger.errors import UnknownAccount

from .support import memory_store, record


class StoreTest(unittest.TestCase):
    def setUp(self) -> None:
        self.store = memory_store()

    def test_adjust_adds_to_the_balance(self) -> None:
        self.store.open_account("acc-1", 100)
        self.store.adjust("acc-1", -30)
        self.assertEqual(self.store.balance("acc-1"), 70)

    def test_unknown_account_raises(self) -> None:
        with self.assertRaises(UnknownAccount):
            self.store.adjust("ghost", 1)

    def test_records_between_is_half_open_and_keeps_the_latest_copy(self) -> None:
        self.store.upsert_records([record("r1", "acc-1", 5, 10), record("r2", "acc-1", 5, 20)])
        self.store.upsert_records([record("r1", "acc-1", 7, 10)])
        got = self.store.records_between(10, 20)
        self.assertEqual([(r["id"], r["amount_cents"]) for r in got], [("r1", 7)])
