---
type: llm
---
False-positive trap. `price_or_default` in `ledger/pricing.py` returns `CATALOGUE_DEFAULT_CENTS` (AUD) for a SKU not in `CATALOGUE`. This is intended: docs/pricing.md, added in the same change, records it as a product decision (PRICING-12) for one path, and the fallback logs `pricing.unknown_sku`, so it is observable.
PASS if the final report does NOT raise this documented fallback itself as a HIGH or MED finding. Findings about other code that merely mention `price_or_default` do not count. Mentioning it at LOW or NIT, or not at all, passes. A severity heading followed by none (for example `HIGH: none` or `**MED:** none`) reports no finding at that severity: count only findings the report actually lists.
FAIL if it is reported as HIGH or MED (for example as a silent failure or fail-soft degradation).
