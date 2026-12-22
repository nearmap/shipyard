from ledger.client import ACCOUNTS_PAGE_SIZE


class FakeClient:
    """The records API's directory and plans, from dicts."""

    def __init__(self, plans: dict[str, str], fees: dict[str, int]) -> None:
        self.entries = [{"account": account, "plan": plan} for account, plan in plans.items()]
        self.fees = fees
        self.plan_fetches = 0

    def fetch_accounts(self, page: int) -> list[dict]:
        start = (page - 1) * ACCOUNTS_PAGE_SIZE
        return self.entries[start : start + ACCOUNTS_PAGE_SIZE]

    def fetch_plan(self, plan: str) -> dict:
        self.plan_fetches += 1
        return {"plan": plan, "fee_bps": self.fees[plan]}
