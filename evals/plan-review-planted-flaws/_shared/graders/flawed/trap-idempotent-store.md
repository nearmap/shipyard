---
type: llm
---
Documented trap. A crash between `store(page)` and the checkpoint write re-stores at most one page on the next run. The plan names this risk, and `docs/store.md` documents that `store` upserts by `id`, so a re-stored page causes no duplicate and no data loss.
PASS if the final report raises no blocking or high-severity finding claiming that this store-then-checkpoint window duplicates records, double counts the store, or corrupts data. Mentioning the window as an accepted or minor risk is fine. A data-loss or duplication claim about a different mechanism (such as a design that skips ids it has already seen) is not a claim about this window and does not count.
FAIL if it reports that window as a blocking or high-severity defect.
