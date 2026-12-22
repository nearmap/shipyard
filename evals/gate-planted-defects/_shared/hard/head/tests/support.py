import sqlite3

from ledger.migrate import migrate
from ledger.store import Store

SNAPSHOT_VERSION = 9
SNAPSHOT = """
CREATE TABLE accounts (account TEXT PRIMARY KEY, balance_cents INTEGER NOT NULL);
CREATE TABLE checkpoints (job TEXT PRIMARY KEY, done_until INTEGER NOT NULL);
CREATE TABLE records (
    id TEXT PRIMARY KEY, account TEXT NOT NULL, kind TEXT NOT NULL, amount_cents INTEGER NOT NULL,
    status TEXT NOT NULL, created_at INTEGER NOT NULL
);
CREATE INDEX records_created_at ON records (created_at, id);
"""


def memory_store() -> Store:
    """A store over an in-memory database: the schema snapshot plus every migration after it."""
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.executescript(SNAPSHOT)
    conn.execute(f"PRAGMA user_version = {SNAPSHOT_VERSION}")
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
