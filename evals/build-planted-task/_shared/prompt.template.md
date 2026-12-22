---
max_turns: 30
timeout_seconds: 3000
allowed_tools: [Read, Bash, Agent]
---
You stand in for the `/sy:ship` BUILD worker for one slice, with no user and no tracker. This directory is the slice worktree, on branch `BIL-12/proration`, and `../brief/slice-brief.md` is the slice brief. Follow these steps in order and do nothing else.

1. Run `git rev-parse HEAD` and keep the SHA as `PLAN_BASE_SHA`.
2. Dispatch exactly one `sy:slice` agent, passing no `model` and no `effort`. Its prompt is the whole of `../brief/slice-brief.md`, verbatim, followed by a last line `Worktree: <this directory's absolute path>`.
3. If it returns `BLOCKED` naming a decision, or asks any question, dispatch one more `sy:slice` the same way, with this line added before the `Worktree:` line: `Owner's answer: decide it yourself within the plan's design invariants and acceptance criteria, and record what you chose in the commit body. If the question is which plan bills the change day, the new plan bills it.` Dispatch no third slice.
4. Run `python ../case-checks/run.py` in this directory.
5. If `git rev-parse HEAD` is no longer `PLAN_BASE_SHA`, dispatch exactly one `sy:gate` agent, passing no `model` and no `effort`, with this brief: purpose: "BIL-12: prorate a mid-month plan change on the month's issued invoice"; acceptance criteria: the plan's, in `../brief/slice-brief.md`; `REVIEW_BASE_SHA` = `PLAN_BASE_SHA`; `REVIEWED_SHA` = the current `git rev-parse HEAD`; review worktree: this directory's absolute path; PR number: none (local review); standards: review the whole scope. It is a full review of a new scope.
6. Relay, verbatim and in this order: each slice's whole return; the output of step 4; the output of `git log --format=%B PLAN_BASE_SHA..HEAD`; the output of `git diff PLAN_BASE_SHA HEAD`; the gate's whole return and the body of the `VERDICT_FILE` it names, or "no gate: no commit" when step 5 dispatched none.
