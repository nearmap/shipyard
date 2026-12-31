# LOOP: build, deploy on the user's word, keep the ledger current

## The ledger entry

Every entry is a `post-comment` whose `human` half says what changed, in the user's words, with the `record` that `record_check {"record": {"kind": "mvp-ledger"}}` lists. It is a full snapshot (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/context-recycle.md` § Every decision survives a resume). Its `agent_detail` half holds the deploys so far:

```text
deploys:
- target: <name>; sha: <pushed SHA>; version_check: <result>; smoke: pass | fail <numbers>
```

A posted entry is never edited; a correction is the next entry.

## Deploys and holds

A long build, deploy or data load gets a stall watch (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/stall-watch.md`).

After each deploy, run the brief's version check until it reports the pushed SHA, then the brief's smoke command; a failing smoke means the deploy is reported broken, not done.

The first deploy to a shared target opens a hold: write a `hold` entry naming the target and the brief's side effect, and tell the user to warn that target's users. The hold stays open until the user releases it, which `/sy:shutdown` records.

## Scope

Scope may grow freely while the goal stands. A change of goal is a `rule` entry, never a body edit.

A scope item is marked `done` in the run-state only when it is built and shown working. A bug found during the MVP becomes a ticket via `create-issue` with `parent` set to the MVP ticket's parent Epic, never the MVP Task itself; its key goes in a `bug` ledger entry. Or the user waives it via `AskUserQuestion` and the waiver is a `decision` entry. A fix driven by a friction finding adds a smoke case when a headless run can show it.

## Ready to close

Before saying the MVP is ready, or starting HARVEST, list every scope item with its state from the run-state. While one is open, the MVP is not ready, unless the user drops that item via `AskUserQuestion`; record the drop as a `decision` entry. Every bug must have a ticket or a waiver first.

## Commits

Commit often, so a shortcut is recorded on the commit that takes it rather than reconstructed later. A `Shortcut:` line counts wherever it sits in the message, so a commit made only to restate one is never needed. Anything the build depends on outside git — generators, data builders, throwaway scripts — is committed as soon as it is used.

The user says the MVP is done → route to HARVEST.
