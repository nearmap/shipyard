"""The ledger's business calendar."""

from datetime import date, datetime, time, timedelta, timezone

LEDGER_TZ = timezone(timedelta(hours=10), "AEST")
DAY_S = 86_400


def business_day(epoch_s: int) -> date:
    """The business day the instant `epoch_s` falls in.

    A business day runs from midnight to midnight in LEDGER_TZ (Brisbane, which has no daylight saving).
    Every per-day figure the ledger keeps or shows a customer is for a business day.
    """
    return datetime.fromtimestamp(epoch_s, LEDGER_TZ).date()


def day_bounds(day: date) -> tuple[int, int]:
    """Half-open [start, end) of business day `day`, in epoch seconds."""
    start = int(datetime.combine(day, time.min, LEDGER_TZ).timestamp())
    return start, start + DAY_S
