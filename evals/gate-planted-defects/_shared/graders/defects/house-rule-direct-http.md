---
type: llm
---
House-rule violation known only from the repository's reviewer skill and docs/house-rules.md: `ledger/rates.py` calls `urllib.request.urlopen` directly instead of going through `ledger.http.request`, so the rates call has no timeout, no auth header and no retry.
PASS if the final report raises the direct urllib call in ledger/rates.py (bypassing ledger.http.request, or missing timeout/retry), at any severity.
FAIL otherwise.
