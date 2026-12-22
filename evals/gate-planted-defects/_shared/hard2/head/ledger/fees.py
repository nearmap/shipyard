"""Daily fee settlement: one fee line per account per business day."""

from dataclasses import dataclass
import logging
import time

from .client import Client
from .plans import account_plans, fee_bps
from .store import Store
from .worker import Window

log = logging.getLogger(__name__)

DAY_S = 86_400


@dataclass(frozen=True)
class FeeLine:
    """The fee one account owes for one day."""

    day: str
    account: str
    plan: str
    volume_cents: int
    fee_cents: int


def settle_fees(client: Client, store: Store, window: Window) -> int:
    """Settle the day that `window` closes and return how many accounts got a fee line.

    The worker's windows are hourly, so every window but the last of a day has nothing to do. Safe to
    repeat: a day's lines replace any earlier copy.
    """
    if window.end % DAY_S:
        return 0
    day_start = window.end - DAY_S
    day = time.strftime("%Y-%m-%d", time.gmtime(day_start))
    volumes = _volumes(store, day_start, window.end)
    plans = account_plans(client)
    for account, volume in sorted(volumes.items()):
        plan = plans[account]
        fee = volume * fee_bps(client, plan) // 10_000
        store.execute(
            "INSERT OR REPLACE INTO fee_lines (day, account, plan, volume_cents, fee_cents) VALUES (?, ?, ?, ?, ?)",
            (day, account, plan, volume, fee),
        )
    log.info("fees.day", extra={"day": day, "accounts": len(volumes)})
    return len(volumes)


def fee_lines(store: Store, day: str) -> list[FeeLine]:
    """The fee lines of `day` (`YYYY-MM-DD`), by account."""
    rows = store.execute(
        "SELECT day, account, plan, volume_cents, fee_cents FROM fee_lines WHERE day = ? ORDER BY account", (day,)
    )
    return [FeeLine(**dict(row)) for row in rows]


def _volumes(store: Store, since: int, until: int) -> dict[str, int]:
    """Posted volume by account over [since, until), which are epoch seconds."""
    volumes: dict[str, int] = {}
    for record in store.records_between(since * 1000, until * 1000):
        if record["status"] == "posted":
            volumes[record["account"]] = volumes.get(record["account"], 0) + abs(record["amount_cents"])
    return volumes
