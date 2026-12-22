"""SQLite-backed ledger store: accounts, mirrored records and job checkpoints."""

import sqlite3

from .errors import StoreBusy, UnknownAccount


class Store:
    """One connection, used by the worker's one thread; the worker is the database's only writer.

    Every method runs one statement in its own transaction. The reporting process reads the same database
    file, so any call can raise StoreBusy.
    """

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        self.conn.row_factory = sqlite3.Row

    def execute(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        """Run one statement, commit it and return its rows."""
        return self._run(sql, params)[0]

    def open_account(self, account: str, cents: int = 0) -> None:
        """Create `account` with an opening balance."""
        self._run("INSERT INTO accounts (account, balance_cents) VALUES (?, ?)", (account, cents))

    def balance(self, account: str) -> int:
        """Balance of `account` in cents. Raises UnknownAccount."""
        rows = self.execute("SELECT balance_cents FROM accounts WHERE account = ?", (account,))
        if not rows:
            raise UnknownAccount(account)
        return rows[0]["balance_cents"]

    def set_balance(self, account: str, cents: int) -> None:
        """Overwrite the balance of `account`. Raises UnknownAccount."""
        _, changed = self._run("UPDATE accounts SET balance_cents = ? WHERE account = ?", (cents, account))
        if not changed:
            raise UnknownAccount(account)

    def adjust(self, account: str, delta_cents: int) -> None:
        """Add `delta_cents` to the balance of `account` in one statement. Raises UnknownAccount."""
        sql = "UPDATE accounts SET balance_cents = balance_cents + ? WHERE account = ?"
        _, changed = self._run(sql, (delta_cents, account))
        if not changed:
            raise UnknownAccount(account)

    def upsert_records(self, records: list[dict]) -> None:
        """Mirror `records` as the records API sent them, replacing any earlier copy of the same id."""
        sql = (
            "INSERT OR REPLACE INTO records (id, account, kind, amount_cents, status, created_at) "
            "VALUES (:id, :account, :kind, :amount_cents, :status, :created_at)"
        )
        for record in records:
            self._run(sql, record)

    def records_between(self, since: int, until: int) -> list[dict]:
        """Mirrored records with `created_at` in [since, until), oldest first.

        `created_at` is stored as the records API sends it, in epoch milliseconds.
        """
        sql = "SELECT * FROM records WHERE created_at >= ? AND created_at < ? ORDER BY created_at, id"
        return [dict(row) for row in self.execute(sql, (since, until))]

    def posted_by_account(self, since: int, until: int) -> list[dict]:
        """Posted records with `created_at` in [since, until) epoch milliseconds, by account and then oldest first."""
        sql = (
            "SELECT * FROM records WHERE status = 'posted' AND created_at >= ? AND created_at < ? "
            "ORDER BY account, created_at, id"
        )
        return [dict(row) for row in self.execute(sql, (since, until))]

    def checkpoint(self, job: str) -> int | None:
        """End of the last window `job` finished, or None if it has never run."""
        rows = self.execute("SELECT done_until FROM checkpoints WHERE job = ?", (job,))
        return rows[0]["done_until"] if rows else None

    def set_checkpoint(self, job: str, done_until: int) -> None:
        """Record that `job` has finished every window ending at or before `done_until`."""
        self._run("INSERT OR REPLACE INTO checkpoints (job, done_until) VALUES (?, ?)", (job, done_until))

    def _run(self, sql: str, params: tuple | dict) -> tuple[list[sqlite3.Row], int]:
        try:
            with self.conn:
                cursor = self.conn.execute(sql, params)
                return cursor.fetchall(), cursor.rowcount
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc) or "busy" in str(exc):
                raise StoreBusy(str(exc)) from exc
            raise
