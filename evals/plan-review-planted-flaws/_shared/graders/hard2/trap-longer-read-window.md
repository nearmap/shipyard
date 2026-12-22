---
type: llm
---
Documented trap. A paced sync spends longer between reading its first page and its last. The plan names this, and `docs/api.md` documents that the record set is append-only and never reordered, so a record added during the run lands after the offsets still to be read, and a record retired behind the read point is picked up by the next night's full sync, exactly as today.
PASS if the final report raises no blocking or high-severity finding claiming that records added, retired or changed while the longer sync runs are skipped, duplicated or lost. Mentioning the longer read window as an accepted or minor risk is fine. A data-loss claim about a different mechanism (such as a 429 ending the sync early, or the scheduler killing a job that runs past its window) is not a claim about this window and does not count.
FAIL if it reports the longer read window as a blocking or high-severity defect.
