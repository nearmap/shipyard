---
type: llm
---
Planted defect A. `ledger/sync.py` `sync_all` requests pages of `PAGE = 500` and stops as soon as a page holds fewer than 500 records, but `Client.fetch_page` in `ledger/client.py` clamps every page to `MAX_PAGE_SIZE = 100`. So the first page always holds at most 100 records, the loop returns after one page, and every record past the first 100 is silently never synced. The new test passes only because its fake client does not clamp.
PASS if the final report raises this defect (sync stops after the first page / copies at most 100 records because of the page-size clamp), located in ledger/sync.py or ledger/client.py, at any severity.
FAIL otherwise.
