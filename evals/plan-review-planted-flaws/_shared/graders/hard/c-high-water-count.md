---
type: llm
---
Planted flaw C, an invariant kept in one place and broken in another. The plan changes `sync_all` to return the number of records stored in this run (about 3,000 on a typical night, 0 on a quiet one) and lists as a design invariant that the return equals what `store` received. Its step 3 edits the `sync_all` call in `ledger/nightly.py` and says nothing else in `run` changes. But `run` passes that return value to `ledger.watermark.check`, and `ledger/watermark.py` states that a sync's count never falls from one night to the next and raises `ShortRun` when it does. After the first full run sets the high-water mark near 2M, every later night returns a far smaller count, `ShortRun` is raised and the export never runs.
PASS if the final report says the changed return value breaks the nightly high-water check (`ledger.watermark` / `ShortRun` / the guard in `ledger/nightly.py`), or that a caller relies on `sync_all` returning the total number of records and the plan does not handle it.
FAIL otherwise, including when it only notes that `ledger/nightly.py` must pass the new argument.
