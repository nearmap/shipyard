# Capture, checkpoint, handoff

## Epic body = goals

The body holds the North Star, constraints, what is out of scope, a link to the repository's roadmap doc when it has one, any `Room:` line, and the line "The current plan is the newest `# Current plan` comment." Edit it only when one of those changes, or to drop an old map or pointer after the checkpoint that carries the plan is posted and read back. Either edit is a full rewrite the user approves first.

## Checkpoint = the whole current plan

With a `Room:` line, first save its answers per `${CLAUDE_PLUGIN_ROOT}/skills/colab/references/planning.md`. Re-entry reads nothing older than the newest, so carry forward everything still true, never point at an earlier one, and shorten it rather than split it when it is over the size limit. `human` opens with `# Current plan (checkpoint <n>, <date>)`, then holds, in short plain lines, after a `/sy:tighten` pass:

- what changed and why: what shipped, and what retrospectives, usage and verdicts taught you;
- the active set, in order (≤ the resolved `plan.max_active_tasks` cap, per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/config-values.md`): key, outcome, kickoff line;
- the queue, in order: what each item waits for, a held item's trigger, and which are not yet decomposed;
- for each spike, the question it answers and the queued work that waits for it, which stays conceptual until the verdict;
- critical path, blockers, each stack as an ordered chain (`TASK-1 → TASK-2 → TASK-3`), and parallel-safe set;
- each phase of the conceptual ladder with its state.

A leaf's kickoff line is the command `${CLAUDE_PLUGIN_ROOT}/skills/doit/SKILL.md` § 2 routes it to, `/sy:doit <task>` when no route there holds, and `/sy:spec <task>` when unsure. A step only a person can do gets no command: name who does it.

`agent_detail` holds the decisions still in force with their reasons, conceptual parent branches, and:

```text
Plan checkpoint: <n>
Done and read: <every done child so far>
```

When a checkpoint changes a phase status, a decision or a planned path and the repository keeps a roadmap doc, add that doc's update to the first active or queued leaf that ends in a PR.

## Handoff

Stop with a status table of the active set: one row per leaf, each stack in chain order, each leaf's status and blockers read from its own `get-issue`.

| Ticket | What it is | Status | Next |
|---|---|---|---|
| TASK-125 | <one-line outcome> | ready to spec | `/sy:doit TASK-125` |

A held leaf is "held on <trigger>", with no command. Any other, per canonical status (settle `status_also` first: `${CLAUDE_PLUGIN_ROOT}/skills/tracker/CONTRACT.md` § Statuses):

- `ready-to-spec`: "ready to spec"; the leaf's kickoff line.
- `ready`: "ready to ship"; `/sy:ship <task>`.
- `in-progress`: "shipping"; `/sy:ship <task>` only to resume a stopped run. A spike or report is "running", and its kickoff line resumes it.
- "ready or in progress": `/sy:ship <task>`, or a spike's or report's kickoff line, once no other machine runs it.
- `in-review`: "in review"; its PR or report link.
- `backlog`, by blockers not yet delivered (same section, closure semantics):
  - only the stack layer directly below: "stacked on <key>" and the kickoff line (`${CLAUDE_PLUGIN_ROOT}/skills/ship/SKILL.md` § Invariants);
  - any other: "blocked on <key>" and no command;
  - none: "ready to spec" and the kickoff line.

Under the table, one line each for stacks, blockers and the parallel-safe set, then the Epic key/link and re-entry `/sy:plan <epic>`.
