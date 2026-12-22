import unittest

from ledger.sync import sync_all


class FakeClient:
    def __init__(self, n: int) -> None:
        self.records = [{"id": i} for i in range(n)]

    def fetch_page(self, offset: int, limit: int) -> list[dict]:
        return self.records[offset : offset + limit]


class SyncTest(unittest.TestCase):
    def test_sync_copies_everything(self) -> None:
        got: list[dict] = []
        self.assertEqual(sync_all(FakeClient(1200), got.extend), 1200)
        self.assertEqual(len(got), 1200)
