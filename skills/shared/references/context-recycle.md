# Recycling a large main-thread context

Shipyard's `context_watch` hook adds a `sy: main-thread context is about <N>k tokens` line when the main thread crosses 250k, and again at each 150k step above that, once per session. That line is the only size signal: never estimate the size yourself. This applies to every workflow with a `## Recycle` section, which names its boundary, checkpoint and resume command. The checkpoint is the run-state (`run_state`; for `/sy:ship`, `ship-state.yaml`).

## Every decision survives a resume

A resume reads only the newest tracker record under a heading, so each such record is a full snapshot: the previous record's rules and decisions carried forward, with this change applied.

## At 250k: checkpoint before you wait

After that line has appeared, write the workflow's checkpoint at the boundary its Recycle section names. Do not suggest clearing the session for context size: Claude Code compacts the session itself, and the SessionStart hook prints the run's resume block afterwards.

## When you ask to clear or hand over

The run-state is the handover: never write a separate handover file. With a worker in flight, say to wait for it to return before any `/clear`. With nothing in flight and the workflow at or past its boundary, say `/clear`, then the resume command.

Before you step away, at any size, run `/sy:afk`.
