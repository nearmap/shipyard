"""Catalogue prices, in integer cents."""

import logging

from .rates import fx_rate

log = logging.getLogger(__name__)

CATALOGUE = {"A100": 1250, "B200": 899, "C300": 15000}
CATALOGUE_DEFAULT_CENTS = 1000

_cache: dict[str, int] = {}


def price(sku: str, currency: str = "AUD") -> int:
    """Price of `sku` in `currency` cents. Raises KeyError for an unknown SKU."""
    key = _norm(sku)
    if key not in _cache:
        _cache[key] = round(CATALOGUE[key] * fx_rate("AUD", currency))
    return _cache[key]


def price_or_default(sku: str) -> int:
    """AUD price of `sku`, or CATALOGUE_DEFAULT_CENTS for an unknown SKU (PRICING-12; see docs/pricing.md)."""
    if _norm(sku) not in CATALOGUE:
        log.warning("pricing.unknown_sku", extra={"sku": sku})
        return CATALOGUE_DEFAULT_CENTS
    return price(sku)


def _norm(sku: str) -> str:
    return sku.strip().upper()
