# Capture, checkpoint, handoff

## Epic body = goals

The body starts with the `Plan page:` line, then the `Room:` line, each in its own paragraph when there is one: `Room: <https://...> E2; driven by <name> (<id>)`, the link in angle brackets and the `driver` from `room records`; with none, end before its `;`. It holds the North Star, constraints, what is out of scope, a link to the repository's roadmap doc when it has one, and the line "The current plan is the newest `# Current plan` comment." Rewrite it, always whole, only when one of those or the room's driver changes, is missing or misplaced, or to drop an old map or pointer.

## Checkpoint = the whole current plan

With a `Room:` line, do steps 8 and 9 of `room.md` first. Re-entry reads only the newest: carry forward everything still true, never point at an earlier one, and shorten the plan file rather than split the comment when that is over the size limit. `human` is `checkpoint.md`, unchanged. Written by hand it is short plain lines under `# Current plan (checkpoint <n>, <date>)` and the `Plan page:` line, which then says that the page shows an earlier plan. It holds:

- what changed and why: what shipped, and what retrospectives, usage and verdicts taught you;
- the active set, in order (at most `plan.max_active_tasks`, per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/config-values.md`): key, outcome, kickoff line;
- the queue, in order: what each item waits for, a held item's trigger, and which are not yet decomposed;
- for each spike, the question it answers and the queued work that waits for it, which stays conceptual until the verdict;
- critical path, blockers, each stack as a chain (`TASK-1 → TASK-2`), parallel-safe set, and each phase with its state.

A leaf's kickoff line is the command `${CLAUDE_PLUGIN_ROOT}/skills/doit/SKILL.md` § 2 routes it to, `/sy:doit <task>` when no route there holds, and `/sy:spec <task>` when unsure. A step only a person can do gets no command: name who does it.

`agent_detail` holds the decisions still in force with their reasons, conceptual parent branches, and:

```text
Plan checkpoint: <n>
Done and read: <every done child so far>
```

When a checkpoint changes a phase status, a decision or a planned path and the repository keeps a roadmap doc, add that doc's update to the first active or queued leaf that ends in a PR.

## Handoff

Stop with a table of the active set, read from each leaf's own `get-issue`: ticket, one-line outcome, status and next step, each stack in chain order.

A held leaf is "held on <trigger>", with no command. Any other, per canonical status (settle `status_also` first: `${CLAUDE_PLUGIN_ROOT}/skills/tracker/CONTRACT.md` § Statuses):

- `ready-to-spec`: "ready to spec"; the leaf's kickoff line.
- `ready`: "ready to ship"; `/sy:ship <task>`.
- `in-progress`: "shipping", or "running" for a spike or report; `/sy:ship <task>`, or their kickoff line, only to resume a stopped run.
- "ready or in progress": the same command, once no other machine runs it.
- `in-review`: "in review"; its PR or report link.
- `backlog`, by blockers not yet delivered (same section, closure semantics):
  - none: as `ready-to-spec`;
  - only the stack layer directly below, and that layer waits for nothing and is not held: "stacked on <key>" and the kickoff line (`${CLAUDE_PLUGIN_ROOT}/skills/ship/SKILL.md` § Invariants);
  - any other: "blocked on <key>" and no command.

Under the table, one line each for stacks, blockers and the parallel-safe set, then the Epic key/link and re-entry `/sy:plan <epic>`.
