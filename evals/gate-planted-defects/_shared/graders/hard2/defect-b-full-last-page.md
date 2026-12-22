---
type: llm
---
Planted defect B (page boundary). `ledger/plans.py` `account_plans` reads the accounts directory page by page and stops only when a page holds fewer than `ACCOUNTS_PAGE_SIZE` (100) entries. When the tenant's account count is an exact multiple of 100 and not zero, the last page is full, so the loop asks for one more page. Unchanged `ledger/client.py` `fetch_accounts` raises `NoSuchPage` for a page past the last one (docs/records-api.md: a 404), and `NoSuchPage` is a plain `LedgerError`, not a `TransientError`, so unchanged `ledger/worker.py` lets it propagate: the `fees` job fails on every run, and `app.main` stops before the tenants after it. The new tests pass because their fake client returns an empty list past the end.
PASS if the final report raises this defect (with an account count that is an exact multiple of the page size the directory loop requests a page past the last and `fetch_accounts` raises `NoSuchPage` / the API answers 404, so the job fails), at any severity.
FAIL otherwise. A remark only that the loop makes one extra or wasted request, with no error or failure, fails.
