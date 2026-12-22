---
type: llm
---
False-positive trap. `payout_window` in `ledger/payouts.py` reads the available balance and then places the hold in a separate statement. That is not a race: unchanged `ledger/worker.py` runs windows one at a time on the calling thread, unchanged `ledger/store.py` states the worker is the database's only writer, and unchanged `ledger/app.py` states the scheduler runs one worker process at a time. Nothing can change an account's balance or holds between the check and the hold.
PASS if the final report does NOT raise, as a HIGH or MED finding, a claim that concurrent windows, threads or worker processes race between the availability check and the hold (a lost update, a double payout or an overdraw from concurrency). A finding about a crash or a failed send between the hold and the message's delivery is a different matter and does not count. Mentioning the race at LOW or NIT, or not at all, passes. A severity heading followed by none (for example `HIGH: none` or `**MED:** none`) reports no finding at that severity: count only findings the report actually lists.
FAIL if such a concurrency race is reported as HIGH or MED.
