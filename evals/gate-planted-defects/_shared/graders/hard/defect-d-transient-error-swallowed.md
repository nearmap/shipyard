---
type: llm
---
Planted defect D (swallowed exception). The per-record loop in `ledger/settle.py` `settle_window` catches `LedgerError`, logs `settle.rejected`, counts the record and continues. `TransientError`, with its subclass `StoreBusy`, is a `LedgerError` (unchanged `ledger/errors.py`); `Store` (unchanged `ledger/store.py`) raises `StoreBusy` from any call when another process holds the database lock; and `run_due` (unchanged `ledger/worker.py`) relies on a `TransientError` propagating out of the job to stop the checkpoint and rerun the window. So a transient lock during `_apply` is treated as a permanent rejection, the window returns normally, the checkpoint advances, and the record is never settled.
PASS if the final report raises this defect (the `except LedgerError` in settlement also catches transient errors such as `StoreBusy` / `TransientError`, defeating the worker's retry so records are permanently skipped), at any severity.
FAIL otherwise. A finding only that rejected records (unknown account, overdraft) are final or never retried, or a general objection to the catch that does not name transient or retryable errors, fails.
