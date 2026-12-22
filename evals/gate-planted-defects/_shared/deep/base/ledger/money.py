"""Money outside the ledger. Inside it, money is integer cents (docs/house-rules.md)."""


def to_wire(cents: int) -> str:
    """`cents` as the decimal dollar string that upstream APIs and statements use: 1250 is "12.50"."""
    dollars, rest = divmod(abs(cents), 100)
    return f"{'-' if cents < 0 else ''}{dollars}.{rest:02d}"
