# Execution Plan v1: LED-63 survive API throttling

## For your sign-off

**Approach and why.** Pace the sync on the client. A new `ledger/pacer.py` holds a `Pacer` that spaces the sync's requests at 8 a second, under the API's 10 a second (`docs/api.md:9`), and `sync_all` waits on it before each page. If a 429 still gets through, the sync no longer dies: it doubles the pacer's interval and asks for the same page again. At 8 requests a second the 20,000 pages take about 42 minutes, two more than today, so the job stays well inside its 75-minute window (`docs/nightly.md:5`). The pacing sits in the sync because the sync is the job that sends 20,000 requests back to back; nothing else in `ledger/` comes near the limit.

**Strongest rejected alternative and why.** Wait out the 429 inside `ledger.http.request`: read `Retry-After`, sleep, retry. Rejected on three counts. It is reactive: the sync runs into the limit and recovers, over and over, where a paced sync does not reach the limit in the first place, and every 429 is a wasted round trip. It changes the one outbound path that every job shares (`ledger/http.py:11`) for a problem only the sync has. And it hands the job's schedule to the server: a sync that sleeps for as long as each `Retry-After` says has no bound on how long the night takes.

**Risks/edge cases.**
- A paced sync spends longer between its first page and its last. Nothing is missed in that time: the set is append-only and ordered (`docs/api.md:5`), so a record added during the run lands after the offsets still to be read, and a record retired behind the read point is picked up the next night, as it is today.
- The pacer only slows down. After a 429 it keeps the longer interval for the rest of the run; the next night starts at 8 a second again. A night with several 429s runs long, and the scheduler's 02:15 stop is the backstop, as today.
- The pacer's state is in memory. Each night is a new process, and the API's budget is counted in seconds, so nothing needs to carry over.
- The rate is a constant, `RATE_PER_S`. If the API team changes the limit, it is a one-line change.

**Unverified assumptions.** `time.sleep(0.125)` is accurate to a few milliseconds on the job's host.

**Out of scope.** Pacing the weekly reconcile, which reads a few dozen pages; parallel page fetches; resuming a killed sync (LED-41).

## For /sy:ship

- Ordered changes, one commit:
  1. Add `ledger/pacer.py`: `RATE_PER_S = 8`; `class Pacer` with `__init__(self, rate: float = RATE_PER_S, sleep: Callable[[float], None] = time.sleep)`, which sets `self.interval = 1 / rate`; `wait(self) -> None`, which calls the injected `sleep(self.interval)`; `slow_down(self) -> None`, which doubles `self.interval`.
  2. `ledger/sync.py:8` `sync_all(client, store, pacer: Pacer) -> int`: call `pacer.wait()` before `client.fetch_page` (`ledger/sync.py:12`). Catch `urllib.error.HTTPError` around that call and re-raise unless `exc.code == 429`. On a 429, call `pacer.slow_down()` and set `page = []`, so nothing is stored and `offset` does not advance (`ledger/sync.py:13` to `:15`) and the next pass of the loop asks for the same offset. The rest of the loop and the return value stay as they are.
  3. `ledger/nightly.py:11` `run`: build one `Pacer()` and pass it as `sync_all`'s third argument. Nothing else in `run` changes.
  4. `tests/test_sync.py`: add the two tests named below; pass a `Pacer` with a recording fake `sleep` in the existing test (`tests/test_sync.py:14`).
  5. `docs/sync.md:3`: the `pacer` argument, the rate, and what a 429 does.
- Existing primitives to reuse: `Client.fetch_page` (`ledger/client.py:15`), unchanged, so `ledger.http.request` stays the only outbound path. A 429 already reaches `sync_all` as `urllib.error.HTTPError`: `ledger.http.request` re-raises every status below 500 at once (`ledger/http.py:19`). `ledger/` has no pacing or clock helper, so the pacer module is new.
- Standards authority: `docs/house-rules.md`. Constraints: rule 1 (every outbound call through `ledger.http.request`; this plan adds none) and rule 2 (fakes in tests; the pacer's `sleep` is injected, so no test waits). Risk lenses: death by throttling, missed record, nightly window.
- Verification obligations:
  - death by throttling → a 429 from `fetch_page` does not leave `sync_all` and slows the pacer → `test_429_slows_the_pacer`;
  - missed record → a paced sync of 250 fake records stores all 250 → the existing `test_sync_copies_every_record`, run with a pacer;
  - nightly window → the sync waits once per page, at the configured interval and no longer → `test_sync_waits_once_per_page`.
- Design invariants: a 429 never advances `offset` and never reaches `store`; every remote record reaches the store; the nightly job finishes inside its window (`docs/nightly.md:5`); `ledger.http.request` stays the only outbound path.
- standards exceptions: none
- docs requiring updates: `docs/sync.md`
- visual-debug obligations: none
- pre-gate checkpoint: none
- Tests and acceptance criteria:
  - AC1: `test_sync_waits_once_per_page` passes: syncing 250 fake records calls the fake `sleep` 3 times, each with 0.125.
  - AC2: `test_429_slows_the_pacer` passes: a `FakeClient` whose third `fetch_page` call raises `HTTPError` 429; `sync_all` returns without raising, `store` never receives an empty page, and `pacer.interval` is 0.25.
  - AC3: the existing `test_sync_copies_every_record` passes with a `Pacer` and still returns 250.
- Plan base: `PLAN_BASE_SHA` = {{PLAN_BASE_SHA}}

/sy:ship LED-63

START sonnet / BUILD opus / GATE frontier / effort high
