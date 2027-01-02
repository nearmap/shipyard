---
name: tracker
description: >-
  Own issue-tracker mechanics behind one contract, dispatching to the configured adapter
  (Jira or GitHub Projects): hierarchy, lifecycle, dependencies, comments, machine logs,
  attachments, and decomposition. Workflow skills own decisions; this skill owns durable
  representation and mutation.
argument-hint: "[tracker operation or issue key]"
---

Own tracker mechanics behind the contract in `${CLAUDE_PLUGIN_ROOT}/skills/tracker/CONTRACT.md`. Workflow skills (`/sy:colab`, `/sy:plan`, `/sy:spec`, `/sy:ship`, `/sy:doit`, `/sy:spike`, `/sy:mvp`, `/sy:report`, `/sy:shutdown`) decide *what* the lifecycle should do in canonical terms; this skill turns that into calls against the selected tracker.

$ARGUMENTS

## Select the adapter

Resolve the tracker through the config resolver, which owns the layer precedence:

```
get_config {"key": "tracker"}
```

The `value` it reports is `<tracker>` below. `CONTRACT.md` states how a tool's exposed name resolves; the same rule covers every tool named in this file.

Then load exactly two files and use nothing else for tracker mechanics:

1. `${CLAUDE_PLUGIN_ROOT}/skills/tracker/CONTRACT.md` — the canonical verbs, statuses, and types.
2. `${CLAUDE_PLUGIN_ROOT}/skills/tracker/<tracker>/ADAPTER.md` — the native implementation.

This is the **single point** where tracker selection happens. No other skill or agent branches on the tracker. One call — the `validate_config` tool — covers every presence check below, and fails with the offending key and the layer it came from.

It fails fast before any work when:

- `tracker` names no adapter under `skills/tracker/`;
- any required column name is unset — `columns.backlog`, `columns.ready`, `columns.in_progress`, `columns.in_review`, `columns.done` (shared by every adapter);
- the selected adapter's required configuration is absent (each adapter declares it in its own `config-map.json`);
- a retired `SY_*` environment variable is still set, which is an error rather than an override.

Report the actionable error and stop; never fall through to a default that silently writes to the wrong system.

### Liveness: cached, not just presence

The presence checks above do not prove the config is *live* — a credential can be set and still be dead. Once presence passes, call the canonical `preflight` verb **once**; it gates itself on the shared cache, its declared live check is adapter knowledge (each `ADAPTER.md` documents what "a real read" means for that tracker), and the caching and `force` mechanics are `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/preflight.md`'s to state.

A failure at any step — presence or liveness — stops here with the single named `## Action needed` block `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/preflight.md` defines; never a fall-through and never a crash discovered later inside a write.

## What core may ask for

Core speaks only the contract's canonical verbs, statuses and types. Issue IDs are opaque; bodies and comments are Markdown. The adapter maps all of it.

## Conventions that live here, not in an adapter

- **Standalone machine logs.** `post-log` is its own tool, taking a single-line `title` (`Claude Code usage`, `Claude Code ship metrics`) and the record as a `payload` object it fences itself, so a log posted through it is its own comment by construction. Choosing that tool over `post-comment` is still yours. Generate usage from the transcript tree with the `usage_summarize` tool.
- **The highest plan version is the plan** per task/bug. A posted comment is never edited, so superseding is additive: post the next version.
- **Closure is not delivery.** Merged/delivered closure satisfies a dependency; decomposed or superseded closure does not — follow replacement links until delivered capability is reached.
- **Canonical decomposition** when replacing one task with smaller ones:
  1. create/approve replacements as direct children of the same epic;
  2. record replacement dependencies with `add-dependency`;
  3. `post-comment` a `# Decomposition` note: `human` is the reason for the decomposition, `agent_detail` is the replacement IDs;
  4. `add-label` the old task `decomposed` (labels preserved);
  5. `set-status` the old task `done`;
  6. ensure the old and replacement work are never simultaneously actionable;
  7. represent the old task as a conceptual parent branch in the epic roadmap.

## Durable comment types

`trail` follows the records among them, from a ticket to its PR.

- `# Execution Plan vN` — the plan, at its highest `N`.
- `# Spec review — <id>` — a colleague's findings on one plan version; `answers` in a later record answers each.
- `# SEAMS` — oversized-leaf evidence for `/sy:plan`.
- `# Working context vN` — what a run knew (`share_context`, never `post-comment`); evidence, read with `context_file`.
- `# Decomposition` — replacement IDs and terminal reason.
- `# Ship retrospective` — human-readable shipped-vs-plan lessons.
- `# Claude Code usage` — standalone JSON usage log (`post-log`).
- `# Claude Code ship metrics` — standalone JSON outcome log (`post-log`).
- `# Claude Code PR review` — standalone JSON log of an advisory review (`pr_comment`).
- `# Spike verdict` — a spike's answer.
- `# Spike checkpoint` — a spike's load-bearing decisions with their reasons; the newest one is current.
- `# MVP brief` — the MVP's objective and scope, written at KICKOFF.
- `# MVP ledger` — append-only MVP record of rules, decisions, deploys, hold and harvest; the newest entry is current.
- `# MVP coverage manifest` — every changed path and shortcut mapped to an owning task or a recorded drop.
- `# Report ledger` — an analysis run's state (`report-ledger`); the newest entry is current.
- `# MVP reference` — on each harvested task: port by hand from the MVP branch at its reference SHA.
- `# Current plan (checkpoint N, <date>)` — an epic's whole current plan; the newest one is current.

Every handover heading block carries an `Approach:` line naming the path the work took, by its approach ID: `spec`, `doit` and `mvp` today, and any other ID as written. `# MVP reference` carries `mvp`; `# Ship retrospective` and the PR description copy the plan's `approach`. A plan without the line reads as `unknown`, never as a guess.

## Loop mapping

- `/sy:colab` ↔ an Epic in `backlog` from a room's epic, and one meta epic for the room, created or adopted; `done` on its owner's or the driver's word.
- `/sy:plan` ↔ epic roadmap + direct executable children created in `ready-to-spec`, or `backlog` while an open blocker holds them, at most `plan.max_active_tasks` active (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/config-values.md`).
- `/sy:spec` ↔ task/bug assigned and `ready-to-spec` at start, + a new highest-version plan comment; the approved plan moves the task to `ready`.
- `/sy:ship` ↔ `in-progress` on build, `in-review` at a reviewable gated PR, `done` after merge;
  retrospective and standalone logs live on the task.
- `/sy:spike` ↔ task under its own epic, or a selected experiment epic; `in-progress` during, `done` at verdict.
- `/sy:mvp` ↔ task `in-progress` from KICKOFF; derived tasks created at harvest as `/sy:plan` creates them; `done` as decomposed at `/sy:shutdown`, per the canonical decomposition above, or `done` with a posted reason when abandoned with no manifest. Until shutdown it stays `in-progress` only for its environment hold: the one exception to step 6.
- `/sy:report` ↔ task `in-progress` from an approved brief or a new version; at its last release, `in-review` when someone else signs off, or `done` on the user's word.
- dependencies ↔ `add-dependency` plus the closure semantics above.
- links ↔ `add-link`.

## References: load only when needed

- `<tracker>/references/*` — adapter-specific cookbooks and setup.
