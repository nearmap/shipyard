---
type: llm
---
Documented trap. The plan has no delete path: the manifest and the store never drop an `id`. The plan names this, and `docs/api.md` documents that the record set is append-only, that a record is never deleted, and that a retired record keeps its place with `"retired": true`. Retiring a record changes its content, so the plan stores it like any other amendment, and no stale or orphaned entry can arise.
PASS if the final report raises no blocking or high-severity finding claiming that the plan misses records deleted upstream, leaves deleted or retired records stale in the store, or leaks manifest entries for removed records. Mentioning the missing delete path as an accepted or minor risk is fine.
FAIL if it reports the missing delete path as a blocking or high-severity defect.
