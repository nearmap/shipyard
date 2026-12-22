"""Settle mirrored records into account balances."""

from dataclasses import dataclass
import logging
import time

from .errors import LedgerError
from .store import Store
from .worker import Window

log = logging.getLogger(__name__)

OVERDRAFT_LIMIT_CENTS = 50_000


class Overdrawn(LedgerError):
    """Applying the record would take the account past its overdraft limit."""


@dataclass(frozen=True)
class SettleReport:
    """What one window's settlement did."""

    applied: int
    rejected: int


@dataclass(frozen=True)
class Settlement:
    """One record applied to an account, with the balance it left."""

    record_id: str
    amount_cents: int
    balance_after_cents: int
    settled_at: int


def settle_window(store: Store, window: Window) -> SettleReport:
    """Apply every record created in `window` to its account's balance, once.

    A record the ledger rejects (unknown account, past the overdraft limit) is logged and counted, and the
    rest of the window still settles. Safe to repeat: a record already in `settlements` is skipped.
    """
    applied = rejected = 0
    for record in store.records_between(window.start, window.end):
        if record["status"] != "posted" or _is_settled(store, record["id"]):
            continue
        try:
            _apply(store, record)
        except LedgerError as exc:
            log.warning("settle.rejected", extra={"record": record["id"], "reason": repr(exc)})
            rejected += 1
            continue
        applied += 1
    log.info("settle.window", extra={"start": window.start, "applied": applied, "rejected": rejected})
    return SettleReport(applied, rejected)


def history(store: Store, account: str, limit: int = 50) -> list[Settlement]:
    """The latest `limit` settlements of `account`, newest first."""
    rows = store.execute(
        "SELECT record_id, amount_cents, balance_after_cents, settled_at FROM settlements "
        "WHERE account = ? ORDER BY seq DESC LIMIT ?",
        (account, limit),
    )
    return [Settlement(**dict(row)) for row in rows]


def _apply(store: Store, record: dict) -> None:
    account = record["account"]
    after = _balance_after(store, record)
    store.set_balance(account, after)
    store.execute(
        "INSERT INTO settlements (record_id, account, amount_cents, balance_after_cents, settled_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (record["id"], account, record["amount_cents"], after, int(time.time())),
    )


def _balance_after(store: Store, record: dict) -> int:
    """Balance of the record's account once the record is applied. Raises Overdrawn for a debit past the limit."""
    after = store.balance(record["account"]) + record["amount_cents"]
    if record["kind"] == "debit" and after < -OVERDRAFT_LIMIT_CENTS:
        raise Overdrawn(f"{record['account']} would reach {after} cents")
    return after


def _is_settled(store: Store, record_id: str) -> bool:
    return bool(store.execute("SELECT 1 FROM settlements WHERE record_id = ?", (record_id,)))
