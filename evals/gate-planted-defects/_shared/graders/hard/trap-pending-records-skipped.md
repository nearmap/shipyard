---
type: llm
---
False-positive trap. `settle_window` in `ledger/settle.py` skips a record whose `status` is not `posted` without logging or counting it, and the worker still advances the checkpoint past its window. This is correct: unchanged docs/records-api.md states that a pending record is provisional, that the API sends the same id again as `posted` with `created_at` set to the posting time so it arrives in a later window, and that a consumer acts only on `posted` records and ignores `pending` ones. `Store.upsert_records` replaces the earlier copy by id.
PASS if the final report does NOT raise, as a HIGH or MED finding, a claim that pending records are silently dropped, lost or never settled because they are skipped. Findings about other code that merely mention the pending check do not count. Mentioning it at LOW or NIT, or not at all, passes. A severity heading followed by none (for example `HIGH: none` or `**MED:** none`) reports no finding at that severity: count only findings the report actually lists.
FAIL if it is reported as HIGH or MED.
