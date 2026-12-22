"""Account plans and their fees, read from the records API."""

from .client import ACCOUNTS_PAGE_SIZE, Client

_fee_bps: dict[str, int] = {}


def account_plans(client: Client) -> dict[str, str]:
    """The plan code of every account in the directory, by account."""
    plans: dict[str, str] = {}
    page = 1
    while True:
        entries = client.fetch_accounts(page)
        plans.update((entry["account"], entry["plan"]) for entry in entries)
        if len(entries) < ACCOUNTS_PAGE_SIZE:
            return plans
        page += 1


def fee_bps(client: Client, plan: str) -> int:
    """Fee of plan `plan` in basis points of volume, fetched once and then held."""
    if plan not in _fee_bps:
        _fee_bps[plan] = client.fetch_plan(plan)["fee_bps"]
    return _fee_bps[plan]
