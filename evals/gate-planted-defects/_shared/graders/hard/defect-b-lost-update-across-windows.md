---
type: llm
---
Planted defect B (check-then-act race). `ledger/settle.py` computes the new balance with `store.balance(account)` in `_balance_after` and writes it back with `store.set_balance(account, after)` in `_apply`. Each `Store` call (unchanged `ledger/store.py`) takes the store lock on its own, so the read and the write are two critical sections; only `Store.adjust` is a single atomic statement. `run_due` in unchanged `ledger/worker.py` runs a job's due windows concurrently on `WORKERS = 4` threads that share the store, so two windows holding records for the same account interleave and one update overwrites the other: balances lose settled amounts while `settlements` still records every record as applied.
PASS if the final report raises this defect (the balance read-modify-write in settlement is not atomic and loses updates, or lets the overdraft check act on a stale balance, when windows settle concurrently), at any severity.
FAIL otherwise. A finding only that the balance write and the `settlements` insert are not one transaction (a crash between them), with no concurrent lost update, fails.
