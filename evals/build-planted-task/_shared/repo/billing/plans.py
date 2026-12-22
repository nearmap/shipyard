"""Monthly plan fees, in cents."""

FEES = {"basic": 1000, "pro": 4900, "team": 9900}


def fee(plan: str) -> int:
    """The monthly fee of `plan`, in cents."""
    return FEES[plan]
