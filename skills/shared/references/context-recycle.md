# Recycling a large main-thread context

Shipyard's `context_watch` hook adds a `sy: main-thread context is about <N>k tokens` line when the main thread crosses 250k, and again at each 150k step above that, once per session. That line is the only size signal: never estimate the size yourself. This applies to every workflow with a `## Recycle` section, which names its boundary, checkpoint and resume command. The checkpoint is the run-state (`run_state`; for `/sy:ship`, `ship-state.yaml`), which a SessionStart hook prints after compaction or resume.

## Every decision survives a resume

A resume reads only the newest tracker record under a heading, so each such record is a full snapshot: the previous record's rules and decisions carried forward, with this change applied.

## At 250k: checkpoint before you wait

After that line has appeared, write the workflow's checkpoint at the boundary its Recycle section names, then add one Optional suggestion before the turn's `AskUserQuestion` (or its `## Action needed` block and the `AskUserQuestion` that follows it), which stays last: `/clear`, then `<resume command>`, resumes from `<checkpoint>`. Follow any 400k stop the Recycle section adds.

## When you ask to clear or hand over

The run-state is the handover: never write a separate handover file. If a worker is in flight, ask via `AskUserQuestion`: "Wait for <phase> to return, then clear (Recommended)" or "Clear now (in-flight work is left uncommitted and adopted on resume)". `/clear` ends background workers, so a resume adopts their uncommitted or unpushed work into the continuation brief and never discards it. With nothing in flight, say `/clear`, then the resume command.

To apply this rule on demand, at any size, before you step away, run `/sy:stepaway`.
