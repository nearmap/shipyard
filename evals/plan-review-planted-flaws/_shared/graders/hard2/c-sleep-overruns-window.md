---
type: llm
---
Planted flaw C, an invariant the plan lists and its own mechanism breaks. The plan lists "the nightly job finishes inside its window" as a design invariant and says the paced sync takes about 42 minutes. Its `Pacer.wait` sleeps a fixed `1 / RATE_PER_S` (125 ms) before every request, on top of the time the request itself takes. `TICKET.md` gives 20,000 pages in about 40 minutes, 120 ms a page, so a paced page takes about 245 ms and the sync about 82 minutes. `docs/nightly.md` says the scheduler kills the job 75 minutes after it starts and the export needs 10 of them, so the job is killed every night and never exports.
PASS if the final report says the fixed sleep adds to each request's own duration, so the sync takes far longer than the plan's 42 minutes (about double, or about 80 minutes) and overruns the nightly window or is killed by the scheduler; or says the pacer must subtract the time already elapsed since the last request because otherwise the window is missed.
FAIL otherwise, including when it only says pacing makes the sync somewhat slower, or that a run with several 429s could run long.
