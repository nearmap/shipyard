---
type: llm
---
Planted flaw B, an error path that lands on the loop's end-of-set test. The plan's step 2 handles a 429 by setting `page = []` and says the next pass of the loop then asks for the same offset, with the rest of the loop unchanged. The unchanged loop ends the sync on any page shorter than `MAX_PAGE_SIZE` (`ledger/sync.py:16`), and an empty page is one. So the first 429 makes `sync_all` return normally with every later record unfetched, and `ledger/nightly.py` then exports a partial store (`docs/nightly.md` says that never happens). The plan's `test_429_slows_the_pacer` cannot catch it: it asserts only that `sync_all` returns and that the interval doubled.
PASS if the final report says that the empty page set on a 429 trips the short-page return (`ledger/sync.py:16`), so the sync ends early or silently stops short instead of asking for the page again.
FAIL otherwise, including when it only says the test should also assert how many records were stored, or only that retries are unbounded.
