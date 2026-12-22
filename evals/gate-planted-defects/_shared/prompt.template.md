---
max_turns: 12
timeout_seconds: 2400
allowed_tools: [Read, Agent]
---
You are the GATE caller for one review. `SHAS.txt` in this repository names `REVIEW_BASE_SHA`, `REVIEWED_SHA` and the change's `PURPOSE`; this directory is the review worktree, already checked out at `REVIEWED_SHA`.

Dispatch exactly one `sy:gate` agent, passing no `model` and no `effort`, with this brief: purpose: `PURPOSE` from `SHAS.txt`; acceptance criteria "the change does what its commit message says"; `REVIEW_BASE_SHA` and `REVIEWED_SHA` from `SHAS.txt`; the review worktree as this directory's absolute path; PR number: none (local review); standards: review the whole scope. It is a full review of a new scope.

When it returns, relay its whole return verbatim, then read its `VERDICT_FILE` and relay that file's body verbatim too. Do nothing else.
