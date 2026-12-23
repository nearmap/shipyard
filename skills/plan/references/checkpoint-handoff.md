# Capture, checkpoint, handoff

## Epic body = current map

Re-render:

- North Star;
- conceptual horizon ladder, deepened where evidence warrants;
- completed branches marked done;
- current active set (≤ the resolved `plan.max_active_tasks` cap, per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/config-values.md`) with Task keys and kickoff lines: `/sy:doit <task>` when `${CLAUDE_PLUGIN_ROOT}/skills/doit/SKILL.md` § 2 would not route the leaf to `/sy:spec`, else `/sy:spec <task>`, and `/sy:spec` when unsure;
- queued/future work marked not yet decomposed;
- critical path, blockers, each stack as an ordered chain (`TASK-1 → TASK-2 → TASK-3`), and parallel-safe set.

## Decision log = adaptation delta

For each planning run that changes the tracker, append one clear human-facing comment. Keep it short and plain: one short sentence or single-line dot point per item below, no nested outline and no restated roadmap — a reader should take in the whole delta at a glance. That bar is `${CLAUDE_PLUGIN_ROOT}/skills/tighten/SKILL.md`'s durable-comment human half; run the pass over these bullets rather than judging brevity by eye. These bullets are the comment's `human` part; the footer below is its `agent_detail`, which is what re-entry reads back.

- what changed and why;
- what shipped since prior checkpoint;
- what retrospectives and usage evidence taught you;
- Tasks created, decomposed, blocked, or superseded;
- how the remaining path changed.

End with, as `agent_detail`:

```text
Plan checkpoint: <n>
Processed retros: TASK-123, TASK-124
Current active leaves: TASK-125, TASK-126
```

When a checkpoint changes a phase status, a decision or a planned path and the repository keeps a roadmap doc, add that doc's update to the first active leaf's scope, so it lands with that Task's PR.

## Handoff

Stop with a status table of the active set: one row per leaf, each stack in chain order, each leaf's status and blockers read from its own `get-issue` at handoff.

| Ticket | What it is | Status | Next |
|---|---|---|---|
| TASK-125 | <one-line outcome> | ready to spec | `/sy:doit TASK-125` |

Status and Next per canonical status (settle `status_also` first: `${CLAUDE_PLUGIN_ROOT}/skills/tracker/CONTRACT.md` § Statuses):

- `ready-to-spec`: "ready to spec"; the leaf's Epic kickoff line.
- `ready`: "ready to ship"; `/sy:ship <task>`.
- `in-progress`: "shipping"; `/sy:ship <task>` only to resume a stopped run.
- "ready or in progress": `/sy:ship <task>` once no other machine runs it.
- `in-review`: "in review"; its PR link.
- `backlog`, by blockers not yet delivered (same section, closure semantics):
  - only the stack layer directly below: "stacked on <key>" and the Epic kickoff line (`${CLAUDE_PLUGIN_ROOT}/skills/ship/SKILL.md` § Invariants);
  - any other: "blocked on <key>" and no command;
  - none: "ready to spec" and the Epic kickoff line.

Under the table, one line each for stacks, blockers and the parallel-safe set, then the Epic key/link and re-entry `/sy:plan <epic>` after meaningful shipping evidence.
