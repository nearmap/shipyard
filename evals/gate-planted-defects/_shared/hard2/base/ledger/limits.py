"""The daily debit limit."""

from datetime import date

from .calendar import business_day, day_bounds
from .store import Store

DAILY_DEBIT_LIMIT_CENTS = 500_000


def debited_on(store: Store, account: str, day: date) -> int:
    """Cents that posted records debited from `account` on business day `day`, as a positive number."""
    start, end = day_bounds(day)
    return -sum(
        record["amount_cents"]
        for record in store.records_between(start * 1000, end * 1000)
        if record["account"] == account and record["status"] == "posted" and record["amount_cents"] < 0
    )


def over_daily_limit(store: Store, account: str, now: int) -> bool:
    """Whether `account` has debited more than the daily limit in the business day that holds `now`."""
    return debited_on(store, account, business_day(now)) > DAILY_DEBIT_LIMIT_CENTS
