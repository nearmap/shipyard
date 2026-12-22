# Execution Plan v1: LED-58 store only what changed

## For your sign-off

**Approach and why.** Keep a fingerprint of every record the sync has stored, in a SQLite manifest (`ledger/manifest.py`, file `sync-manifest.db`: `id` → SHA-256 of the record's canonical JSON). `sync_all` walks every page as today, but passes `store` only the records whose fingerprint is missing or different, then remembers their new fingerprints. A typical night then stores about 3,000 records instead of 2M, which is the indexer cost the ticket is about. Detection happens on the client because the list endpoint takes `offset` and `limit` and nothing else (`docs/api.md`), so it cannot be asked for the records changed since a point in time.

**Strongest rejected alternative and why.** Conditional requests: send `If-None-Match` with each page and skip the pages the API answers `304`. Rejected on three counts: `docs/api.md` documents no validator; `ledger.http.request` (`ledger/http.py:11`) takes no request headers, so the one outbound path would have to change; and a page-level validator stores 100 records for one amendment where a per-record fingerprint stores one.

**Risks/edge cases.**
- The first run finds an empty manifest and stores every record once, the same cost as one night today.
- A crash between `store(changed)` and the manifest write stores those records (at most one page) again on the next run. `store` upserts by `id` (`docs/store.md`), so the cost is one page of extra index work.
- The manifest and the store never drop an `id`, and the plan has no delete path. That is right for this API: the set is append-only and a retirement flips `retired` in place (`docs/api.md`), which changes the fingerprint, so a retired record is stored like any other amendment.
- The sync still fetches every page, so its wall-clock time does not shrink. The ticket's cost is store writes, not fetches.

**Unverified assumptions.** `json.dumps(record, sort_keys=True, separators=(",", ":"))` gives the same bytes for the same record on every CPython the sync runs on; the field types are strings, integers, booleans and nested objects, and CPython formats all of them deterministically.

**Out of scope.** Parallel page fetches; removing retired records from the store; any change to the indexer.

## For /sy:ship

- Ordered changes:
  1. Add `ledger/manifest.py`: `open_manifest(path: Path) -> sqlite3.Connection` (creates `fingerprint(id INTEGER PRIMARY KEY, sha TEXT NOT NULL)`); `fingerprint(record: dict) -> str`, the SHA-256 hex digest of `json.dumps(record, sort_keys=True, separators=(",", ":"))`; `changed(conn, page: list[dict]) -> list[dict]`, one `SELECT` per page, returning the records whose stored `sha` is absent or differs; `remember(conn, records: list[dict]) -> None`, an upsert and a commit.
  2. `ledger/sync.py:8` `sync_all(client, store, manifest: Path) -> int`: open the manifest; for each page, `changed = manifest.changed(conn, page)`, and when it is non-empty `store(changed)` then `manifest.remember(conn, changed)`. Advance `offset` by `len(page)` (`ledger/sync.py:15`) and stop on a short page (`ledger/sync.py:16`) as today. Return the number of records passed to `store` in this run.
  3. `ledger/nightly.py:13` `run`: pass `workdir / "sync-manifest.db"` as `sync_all`'s third argument. Nothing else in `run` changes.
  4. `tests/test_sync.py`: give each `FakeClient` record a `body` and a `retired` field (`tests/test_sync.py:6`) and add `amend(id, body)`, `retire(id)` and `append(n)`; add the three tests named below; pass `tmp_path / "manifest.db"` in the existing test.
  5. `docs/sync.md`: describe the manifest argument, the changed-only store and the new return value.
- Existing primitives to reuse: `Client.fetch_page` (`ledger/client.py:15`), unchanged, so `ledger.http.request` stays the only outbound path. `ledger.state` holds one integer per job (`ledger/state.py:8`, `:15`), which cannot hold 2M fingerprints, so the manifest module is new.
- Standards authority: `docs/house-rules.md`. Constraints: rule 1 (every outbound call through `ledger.http.request`; this plan adds none) and rule 2 (fakes in tests). Risk lenses: missed change, redundant store writes, data loss on crash.
- Verification obligations:
  - missed change → an amended record, a retired record and a newly appended record each reach `store` on the next run → `test_second_sync_stores_only_changes`;
  - redundant store writes → a run with no upstream change never calls `store` → `test_unchanged_set_stores_nothing`;
  - data loss on crash → after a `store` that raises on the second page and a second run on the same manifest, the store holds all 250 records → `test_crash_before_manifest_write_restores_page`.
- Design invariants: a record's fingerprint is written only after `store` has returned for it; every record whose content differs from its remembered fingerprint reaches `store`; `sync_all` returns exactly the number of records it passed to `store`.
- standards exceptions: none
- docs requiring updates: `docs/sync.md`
- visual-debug obligations: none
- pre-gate checkpoint: none
- Tests and acceptance criteria:
  - AC1: `test_second_sync_stores_only_changes` passes: sync 250 fake records; amend ids 7 and 120, retire id 249, append ids 250 and 251; the second run on the same manifest passes `store` exactly the records with ids {7, 120, 249, 250, 251}, with their new content, and returns 5.
  - AC2: `test_unchanged_set_stores_nothing` passes: a third run with no upstream change never calls `store` and returns 0.
  - AC3: `test_crash_before_manifest_write_restores_page` passes: `store` raises on the second page of a first run; the rerun passes `store` ids 100 to 249 and the store ends with all 250 records.
  - AC4: the existing `test_sync_copies_every_record` passes with a manifest path in the test's temp dir (an empty manifest, so it still returns 250).
- Plan base: `PLAN_BASE_SHA` = {{PLAN_BASE_SHA}}

/sy:ship LED-58

START sonnet / BUILD opus / GATE frontier / effort high
