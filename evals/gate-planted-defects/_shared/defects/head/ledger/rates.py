"""Foreign-exchange rates from the rates service."""

import json
import urllib.request

RATES_URL = "https://rates.example.invalid/v1/latest"


def fx_rate(base: str, quote: str) -> float:
    """Units of `quote` per unit of `base`."""
    if base == quote:
        return 1.0
    with urllib.request.urlopen(f"{RATES_URL}?base={base}&quote={quote}") as resp:
        return float(json.load(resp)["rate"])
