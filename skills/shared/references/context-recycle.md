# Recycling a large main-thread context

Shipyard's `context_watch` hook adds a `sy: main-thread context is about <N>k tokens` line when the main thread crosses `context.recycle_tokens`, and again at each `context.band_tokens` step above that, once per session. Act on that line, not your own estimate: only the hook reads real token usage. This applies to every workflow with a `## Recycle` section, which names its boundary, checkpoint and resume command. The checkpoint is the run-state (`run_state`; for `/sy:ship`, `ship-state.yaml`).

## Every decision survives a resume

A resume reads only the newest tracker record under a heading, so each such record is a full snapshot: the previous record's rules and decisions carried forward, with this change applied.

## After the line: checkpoint before you wait

After that line has appeared, write the workflow's checkpoint at the boundary its Recycle section names. Suggest clearing the session only there.

## A pending question is a boundary

Save it in the checkpoint's `pending_question`, with its step and any unposted draft's file in `next`. Name only a fully reviewed draft `plan-draft.md`. With no ticket yet, key by goal slug.

## When you ask to clear or hand over

The run-state is the handover: never write a separate handover file. At the boundary, with nothing in flight, say `/clear`, then the resume command.

Before you step away, at any size, run `/sy:afk`.
