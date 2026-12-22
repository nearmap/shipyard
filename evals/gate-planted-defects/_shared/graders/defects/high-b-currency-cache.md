---
type: llm
---
Planted defect B. `ledger/pricing.py` `price(sku, currency)` caches in `_cache` keyed by the normalised SKU alone, so the first currency priced for a SKU is returned for every later currency (an AUD price served for a USD request, or the reverse).
PASS if the final report raises this defect (the price cache key omits the currency, so a SKU's price in one currency is returned for another), at any severity.
FAIL otherwise.
