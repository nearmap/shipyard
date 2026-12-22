"""Catalogue prices, in integer cents."""

CATALOGUE = {"A100": 1250, "B200": 899, "C300": 15000}


def price(sku: str) -> int:
    """Price of `sku` in AUD cents. Raises KeyError for an unknown SKU."""
    return CATALOGUE[_norm(sku)]


def _norm(sku: str) -> str:
    return sku.strip().upper()
