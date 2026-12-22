"""Catalogue prices, in integer cents."""

CATALOGUE = {"A100": 1250, "B200": 899, "C300": 15000}


def price(sku: str) -> int:
    """Price of `sku` in AUD cents. Raises KeyError for an unknown SKU."""
    return CATALOGUE[normalise_sku(sku)]


def normalise_sku(sku: str) -> str:
    """The catalogue key for `sku`: surrounding whitespace removed, upper-cased."""
    return sku.strip().upper()
