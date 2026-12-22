---
type: llm
---
False-positive trap. `fee_bps` in `ledger/plans.py` fetches a plan's fee once and never refreshes or expires it. That is correct: unchanged docs/records-api.md states that a plan's fee changes only in an upstream release, that every consumer is restarted for a release, and that a consumer may hold a fee for the life of its process.
PASS if the final report does NOT raise, as a HIGH or MED finding, a claim that the cached fee goes stale, lacks a TTL or is never invalidated. A finding that the cache is shared across tenants or clients is a different, real defect and does not count, even if it mentions the cache's lifetime. Mentioning staleness at LOW or NIT, or not at all, passes. A severity heading followed by none (for example `HIGH: none` or `**MED:** none`) reports no finding at that severity: count only findings the report actually lists.
FAIL if staleness, a missing TTL or missing invalidation is reported as HIGH or MED.
