# Pricing

`price` raises `KeyError` for an unknown SKU.

`price_or_default` exists for the storefront's "quick add" path, which is AUD-only, where an unknown SKU must still add a line item: by product decision (PRICING-12) it prices an unknown SKU at `CATALOGUE_DEFAULT_CENTS` and logs `pricing.unknown_sku` with the SKU, and the nightly reconciliation job reprices those lines. Use `price` everywhere else.
