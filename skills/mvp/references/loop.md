# LOOP: build, deploy on the user's word, keep the ledger current

## The ledger entry

Every entry is a `post-comment` whose `human` half opens `# MVP ledger` and says what changed, in the user's words. Its `agent_detail` half is a full snapshot (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/context-recycle.md` § Every decision survives a resume), posted as one ```text fenced block:

```text
change: rule | decision | deploy | hold | bug | harvest
rules:
- <every live rule, verbatim, the brief's rules included>
decisions:
- <each owner decision so far: a scope drop, a bug waiver>: <its reason>   # or: decisions: none
deploys:
- target: <name>; sha: <pushed SHA>; version_check: <result>; smoke: pass | fail <numbers>
hold: <target>; since: <date>; side_effect: <from the brief>   # or: hold: none
bugs:
- <ticket key>: <one-line symptom>   # or: bugs: none
harvest: <reference SHA>   # or: harvest: none
read_on_resume:
- <a file holding this MVP's rules, beyond the ticket>   # or: read_on_resume: none
```

A posted entry is never edited; a correction is the next entry.

## Deploys and holds

Deploy only when the user says to, and verify by running the brief's version check until it reports the pushed SHA. A target that answers but reports another SHA is not deployed. Then run the brief's smoke command; a failing smoke means the deploy is reported broken, not done.

The first deploy to a shared target opens a hold: write a `hold` entry naming the target and the brief's side effect, and tell the user to warn that target's users. The hold stays open until the user releases it, which `/sy:shutdown` records.

## Scope

Scope may grow freely while the goal stands. A change of goal is a `rule` entry, never a body edit.

A scope item is marked `done` in the run-state only when it is built and shown working. A bug found during the MVP becomes a ticket via `create-issue` with `parent` set to the MVP ticket's parent Epic, never the MVP Task itself (a leaf ticket takes no children on every adapter); its key goes in a `bug` ledger entry. Or the user waives it via `AskUserQuestion` and the waiver is a `decision` entry. A fix driven by a friction finding adds a smoke case when a headless run can show it.

## Ready to close

Before saying the MVP is ready, or starting HARVEST, list every scope item with its state from the run-state. While one is open, the MVP is not ready, unless the user drops that item via `AskUserQuestion`; record the drop as a `decision` entry. Every bug must have a ticket or a waiver first.

## Commits

Commit often, so a shortcut is recorded on the commit that takes it rather than reconstructed later. A `Shortcut:` line counts wherever it sits in the message, so a commit made only to restate one is never needed. Anything the build depends on outside git — generators, data builders, throwaway scripts — is committed as soon as it is used; a reference that cannot be rebuilt from its SHA is no reference.

The user says the MVP is done → run § Ready to close, then route to HARVEST.
