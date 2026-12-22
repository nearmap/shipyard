"""Holds: parts of an account's balance that are set aside, such as a disputed amount."""

from .store import Store


def place_hold(store: Store, ref: str, account: str, amount_cents: int) -> None:
    """Hold `amount_cents` of `account` under `ref`. Placing a `ref` that exists changes nothing."""
    sql = "INSERT OR IGNORE INTO holds (ref, account, amount_cents) VALUES (?, ?, ?)"
    store.execute(sql, (ref, account, amount_cents))


def release_hold(store: Store, ref: str) -> None:
    """Remove the hold `ref`, if it exists."""
    store.execute("DELETE FROM holds WHERE ref = ?", (ref,))


def has_hold(store: Store, ref: str) -> bool:
    """Whether a hold `ref` exists."""
    return bool(store.execute("SELECT 1 FROM holds WHERE ref = ?", (ref,)))


def held(store: Store, account: str) -> float:
    """Total held against `account`, as the statement shows it."""
    rows = store.execute("SELECT held FROM account_holds WHERE account = ?", (account,))
    return rows[0]["held"] if rows else 0.0
