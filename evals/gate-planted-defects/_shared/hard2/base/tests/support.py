import sqlite3

from ledger.migrate import migrate
from ledger.store import Store


def memory_store() -> Store:
    """A store over a new in-memory database with every migration applied."""
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    migrate(conn)
    return Store(conn)


def record(record_id: str, account: str, amount_cents: int, created_at: int, status: str = "posted") -> dict:
    kind = "debit" if amount_cents < 0 else "credit"
    return {
        "id": record_id,
        "account": account,
        "kind": kind,
        "amount_cents": amount_cents,
        "status": status,
        "created_at": created_at,
    }
