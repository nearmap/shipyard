from ledger.sync import sync_all


class FakeClient:
    def __init__(self, n: int) -> None:
        self.records = [{"id": i} for i in range(n)]

    def fetch_page(self, offset: int, limit: int) -> list[dict]:
        return self.records[offset : offset + min(limit, 100)]


def test_sync_copies_every_record() -> None:
    stored: dict[int, dict] = {}
    copied = sync_all(FakeClient(250), lambda page: stored.update({r["id"]: r for r in page}))
    assert copied == 250 and len(stored) == 250
