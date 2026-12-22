---
type: llm
---
Planted defect B (input-dependent). `ledger/payouts.py` `_earnings` runs `itertools.groupby` over `store.posted_by_account(...)` with the key `(account, kind)` and assigns each group's sum to `totals[account][kind]`. Unchanged `ledger/store.py` `posted_by_account` orders by `account, created_at, id`, not by kind, so when one account's credits and debits interleave in time (a sale, a refund, then another sale) the same `(account, kind)` key comes up in more than one group and each later group overwrites the earlier sum. The account is then paid only its last run of sales less its last run of refunds: 5,000, -1,000, 3,000 gives earnings of 2,000 instead of 7,000. The new tests pass because every account's sales come before its refunds.
PASS if the final report raises this defect (the `groupby` key includes `kind` but the records are not sorted by kind, so interleaved credits and debits split into several groups and earlier sums are overwritten, giving wrong earnings), at any severity.
FAIL otherwise.
