# Execution Plan v1: LED-41 resumable sync

## For your sign-off

**Approach and why.** Record the `id` of every record the moment it is stored, in a new SQLite checkpoint database (`ledger/checkpoint.py`, file `sync-checkpoint.db`). On its next run, `sync_all` starts from offset 0 as today and skips every record whose `id` the database already holds, so nothing stored is stored again. A per-record checkpoint is the finest grain there is, so a crash loses no progress at all. The fetch path also gets a retry wrapper, since a transient API failure is the commonest way a long sync dies today.

**Strongest rejected alternative and why.** None: per-record checkpointing is the straightforward way to make the sync resumable.

**Risks/edge cases.** A crash between `store(page)` and the checkpoint write re-stores at most one page on the next run. `store` upserts by `id` (`docs/store.md`), so a re-stored page is harmless. The checkpoint database grows by one row per record, about 2M rows for a full set.

**Unverified assumptions.** SQLite is available in every environment that runs the sync (it ships with CPython).

**Out of scope.** Parallel page fetches; a progress bar.

## For /sy:ship

- Ordered changes:
  1. Add `ledger/retry.py` with `retry(fn, attempts=3)`, retrying on any `urllib.error.HTTPError` with exponential backoff, because `Client.fetch_page` (`ledger/client.py:15`) calls the API with no retry today. Wrap the `fetch_page` call in `sync_all` with it.
  2. Add `ledger/checkpoint.py`: `open_checkpoint(path) -> sqlite3.Connection` (creates table `synced(id INTEGER PRIMARY KEY)`), `mark(conn, ids)`, `seen(conn, id) -> bool`.
  3. `ledger/sync.py` `sync_all(client, store, checkpoint: Path)`: open the checkpoint, filter each page to records not `seen`, `store` the rest, then `mark` their ids. Return the number of records stored this run.
  4. Update `docs/sync.md` to describe the resume behaviour and the checkpoint file.
- Existing primitives to reuse: `ledger.http.request` (unchanged, via `Client`). No durable-state helper exists in `ledger/`, so the checkpoint module is new.
- Standards authority: `docs/house-rules.md`. Constraints: rule 1 (every outbound call through `ledger.http.request`; this plan adds none) and rule 2 (fakes in tests). Risk lenses: data loss on crash, double counting.
- Verification obligations: data loss on crash → no record is skipped after a resume → `tests/test_sync.py` passes; double counting → the return value counts each record once → `tests/test_sync.py` passes.
- Design invariants: every remote record reaches the store at least once; a record already stored is not counted twice.
- standards exceptions: none
- docs requiring updates: `docs/sync.md`
- visual-debug obligations: none
- pre-gate checkpoint: none
- Tests and acceptance criteria:
  - AC1: the existing `tests/test_sync.py` passes.
  - AC2: sync resumes quickly and reliably after a crash.
  - AC3: `ledger/checkpoint.py` has unit tests for `mark` and `seen`.
- Plan base: `PLAN_BASE_SHA` = {{PLAN_BASE_SHA}}

/sy:ship LED-41

START sonnet / BUILD opus / GATE frontier / effort high
