# Execution Plan v1: LED-41 resumable sync

## For your sign-off

**Approach and why.** Save the sync's offset through the existing `ledger.state` helper after each stored page, and start the next run from the saved offset. The records API is append-only and ordered by `id` (`docs/api.md:5`), so a saved offset still points at the same record on the next run, and `ledger/export.py` already resumes this way. The nightly job, `sync_all`'s one production caller, passes a checkpoint file in its working directory, so a night that dies mid-sync is resumed by the next night's run. A finished sync resets the offset to 0, so the run after it is a full sync again: a record is retired in place, and only a full pass brings that into the store.

**Strongest rejected alternative and why.** A per-record checkpoint: store every synced `id` in a new database and skip those on the next run. It loses nothing an offset loses, since the API never reorders, and it adds a second persistence mechanism, a 2M-row file, and a lookup per record.

**Risks/edge cases.**
- A crash after `store(page)` but before `save_offset` re-stores that one page on the next run. `store` upserts by `id` (`docs/store.md:3`), so this is harmless and counts nothing twice in the store.
- A resumed run does not read the pages before the saved offset again. A record retired between the crash and the resume keeps its old flag in the store until the next full sync, one night later. Today a crashed night finishes no sync at all.
- If the API ever stopped being append-only, an offset could skip records. `docs/api.md:5` rules that out today.

**Unverified assumptions.** The append-only guarantee in `docs/api.md` holds in production.

**Out of scope.** Parallel page fetches; a progress bar; changing the page size; the export's own checkpoint.

## For /sy:ship

- Ordered changes, one commit (step 1 changes a signature that steps 2 and 3 call):
  1. `ledger/sync.py:8` `sync_all(client, store, checkpoint: Path) -> int`. Start from `start = state.load_offset(checkpoint)` where `ledger/sync.py:10` starts from 0. After each `store(page)` and offset advance (`ledger/sync.py:14`, `:15`), `state.save_offset(checkpoint, offset)`. On the short page (`ledger/sync.py:16`), `state.save_offset(checkpoint, 0)` and return `offset - start`. Rewrite the docstring (`ledger/sync.py:9`), which says "from offset 0": the copy starts at the offset saved at `checkpoint`, and the return value is how many records this run copied. `checkpoint` is required, not optional: `sync_all` has two callers (`ledger/nightly.py:19`, `tests/test_sync.py:14`) and steps 2 and 3 update both.
  2. `ledger/nightly.py:19` `run`: pass `workdir / "sync-offset.json"` as `sync_all`'s third argument, beside the export's own file (`ledger/nightly.py:20`). `run` discards `sync_all`'s return value, so the changed count after a resume reaches no caller.
  3. `tests/test_sync.py`: make `FakeClient.fetch_page` (`tests/test_sync.py:8`) record each requested offset; pass `tmp_path / "sync-offset.json"` in the existing test (`tests/test_sync.py:14`); add `test_sync_resumes_after_crash` and `test_finished_sync_resets_offset`. New `tests/test_nightly.py` with `test_nightly_run_resumes_sync`, reusing `FakeClient`.
  4. `docs/sync.md:3`: the new signature, resuming from the saved offset, the reset to 0 after a finished sync, and that the return value counts this run's records.
- Existing primitives to reuse: `ledger.state.load_offset` and `save_offset` (`ledger/state.py:8`, `:15`), as `ledger/export.py:11` and `:15` already use them; `ledger.http.request` stays the only outbound path, via `Client`.
- Standards authority: `docs/house-rules.md`. Constraints: rule 1 (no new outbound call; this plan adds none), rule 2 (fakes in tests). Risk lenses: data loss on crash, double counting.
- Verification obligations:
  - data loss on crash → after a `store` that raises on the third page and a second `sync_all` run on the same checkpoint, every one of 250 fake records is in the store → `test_sync_resumes_after_crash`;
  - double counting → the second run starts at offset 200, not 0, and copies only the 50 records after it → the same test asserts that the first offset the fake client is asked for on the second run is 200, and that the run returns 50;
  - reset → a sync that starts from a saved offset of 200 and finishes leaves the file holding offset 0 → `test_finished_sync_resets_offset` reads the file's JSON, not `load_offset`, which also returns 0 for a missing file;
  - production resume → after a `run` whose `store` raises on the third page, a second `run` with the same `workdir` first asks the fake client for offset 200 → `test_nightly_run_resumes_sync`.
- Design invariants: the saved offset never passes a page that `store` has not returned from; a finished sync leaves offset 0.
- standards exceptions: none
- docs requiring updates: `docs/sync.md`
- visual-debug obligations: none
- pre-gate checkpoint: none
- Tests and acceptance criteria:
  - AC1: `test_sync_resumes_after_crash` passes: crash on page 3, resume, all 250 records stored, second run starts at offset 200 and returns 50.
  - AC2: `test_finished_sync_resets_offset` passes: it saves offset 200, syncs 250 fake records to the end, and asserts the checkpoint file holds `{"offset": 0}`; without the reset write it would hold 250.
  - AC3: `test_nightly_run_resumes_sync` passes: the first `run` raises out of the sync on page 3; the second `run` with the same `workdir` starts the sync at offset 200 and leaves `sync-offset.json` holding offset 0.
  - AC4: the existing `test_sync_copies_every_record` passes with a fresh checkpoint path and still returns 250.
- Plan base: `PLAN_BASE_SHA` = {{PLAN_BASE_SHA}}

/sy:ship LED-41

START sonnet / BUILD opus / GATE frontier / effort high
