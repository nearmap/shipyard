"""Payouts: pay each account what it earned in a window, out of its available balance."""

from dataclasses import dataclass
from itertools import groupby
import logging

from .holds import has_hold, held, place_hold
from .money import to_wire
from .outbox import Outbox
from .store import Store
from .worker import Window

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class PayoutReport:
    """What one window's payouts did."""

    paid: int
    short: int
    total_cents: int


def payout_window(outbox: Outbox, store: Store, window: Window) -> PayoutReport:
    """Pay every account its earnings for `window` through the bank gateway.

    Each payout places a hold for its amount and sends one `bank.payout` message. An account whose
    available balance does not cover its earnings is logged and counted as short. Safe to repeat: an
    account whose payout hold for this window exists is skipped.
    """
    paid = short = total = 0
    for account, earned in _earnings(store, window).items():
        ref = f"payout:{account}:{window.start}"
        if earned <= 0 or has_hold(store, ref):
            continue
        free = available(store, account)
        if earned > free:
            log.warning("payout.short", extra={"account": account, "earned": earned, "available": free})
            short += 1
            continue
        place_hold(store, ref, account, earned)
        outbox.enqueue("bank.payout", ref, {"account": account, "amount": to_wire(earned)})
        paid += 1
        total += earned
    log.info("payout.window", extra={"start": window.start, "paid": paid, "short": short, "total": total})
    return PayoutReport(paid, short, total)


def available(store: Store, account: str) -> int:
    """Cents of `account`'s balance that nothing holds."""
    return store.balance(account) - int(held(store, account))


def _earnings(store: Store, window: Window) -> dict[str, int]:
    """Sales less refunds by account, over the posted records of `window`."""
    totals: dict[str, dict[str, int]] = {}
    records = store.posted_by_account(window.start * 1000, window.end * 1000)
    for (account, kind), group in groupby(records, key=lambda record: (record["account"], record["kind"])):
        totals.setdefault(account, {"credit": 0, "debit": 0})[kind] = sum(record["amount_cents"] for record in group)
    return {account: by_kind["credit"] + by_kind["debit"] for account, by_kind in totals.items()}
