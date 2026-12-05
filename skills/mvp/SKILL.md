---
name: mvp
description: >-
  Build a working MVP fast on a branch that never merges, outside spec, GATE, and merge
  standards, with every shortcut recorded as it is taken; then harvest it into PR-sized
  Tasks that each port by hand from a pinned commit on that branch. Unlike /sy:spike, which measures an idea
  and returns a verdict, an MVP builds the thing itself.
argument-hint: "[ticket key, or a free-text objective]"
disable-model-invocation: true
effort: high
---

Build the thing, show it working, then turn what it taught into real work. The MVP branch is a reference, never a delivery: production code reaches `main` only through the Tasks the harvest derives.

Before anything else, run the tracker preflight (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/preflight.md`); a failure stops here with its single `## Action needed` block.

$ARGUMENTS

## Rebuild first

On every invocation, and after any compaction or resume, before other work:

1. Read the run-state: `run_state {"ticket": "<ticket>"}`. It holds the goal, what is done with evidence, open threads and the next step.
2. `get-issue` with `latest_comment_heading: "# MVP ledger"` and take that entry's `agent_detail`: the team record of rules, decisions, deploys, hold and harvest. Every entry is a snapshot, so the newest alone is enough; read each file its `read_on_resume` names. Only when that finds no entry, `get-issue` in full. If no entry is found, and `comments_truncated` is set, stop loudly rather than rebuild from less.
3. When the ledger records a harvest SHA, `get-issue` with `latest_comment_heading: "# MVP coverage manifest"`; with none found and `comments_truncated` set, stop loudly.
4. With no run-state, rebuild it from the ledger, the MVP ticket's child bugs, the brief's scope, the shortcuts and the branch, and write it.

Read the shortcuts taken so far in the MVP worktree. This reads `Shortcut:` lines anywhere in a commit message, not only in its final trailer block:

```
for c in $(git log --reverse --grep='^Shortcut:' --format=%h origin/main..HEAD); do git log -1 --format=%B "$c" | sed -n "s/^Shortcut: */$c /p"; done
```

A line restating an earlier commit's shortcut, often reworded, is the same shortcut: list it once with both commits.

A reference read earlier in this session is only a summary after compaction; re-read the current state's reference before acting on it.

## The run-state

At the end of every loop step, write `run_state {"ticket": "<ticket>", "fields": {...}}`: `workflow: mvp`, `resume_command: /sy:mvp <ticket>`, `goal`, `decisions` (each user rule or decision, with its reason), `done` (each scope item built and shown working, with its evidence: SHA, smoke result), `open_threads` (each open scope item, each bug with its ticket), `next`, `dont_reread` (what is already digested), and `tracker_record` (the newest ledger comment's id). A list field is replaced whole, so write `done` and `open_threads` in full every time. It is local resume plumbing; the ledger keeps every decision.

## Invariants

- No `/sy:spec`, no GATE, no merge standards on the MVP branch.
- The branch never merges into `main`. It may merge `main` in; it is never rebased or force-pushed.
- Localhost first. Deploy only on the user's word.
- A deploy is verified by the brief's version check reporting the pushed SHA, never by readiness alone.
- The run-state is written at every loop step. A ledger entry is posted only on a deploy, a new user rule, a hold change or a decision (`references/loop.md`).
- Never call the MVP ready while a scope item is open or a bug has neither ticket nor waiver (`references/loop.md` § Ready to close).
- Every shortcut gets a `Shortcut: <what was faked> -> <what production needs>` trailer on the commit that takes it.
- Ask only through `AskUserQuestion` (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/user-interaction.md`).
- Tracker mechanics belong to the `tracker` skill (`/sy:tracker`); this skill names canonical verbs only.

## Agents on their own

The MVP session builds directly; these run beside it, never in place of the user's word on a deploy:

- `sy:sweep` for broad reconnaissance of a large surface;
- `sy:trace` for one load-bearing path, at most the resolved `limits.max_depth_agents` cap in flight — resolve per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/config-values.md`;
- `sy:slice` for a bounded build step in its own worktree; its brief carries the trailer rule above;
- `sy:img-inspector` for any screenshot or rendered visual (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/image-inspection.md`);
- `/sy:ci` for a pushed branch's CI.

## State router

Classify before loading detailed procedure:

```text
KICKOFF   no ticket, brief incomplete, or no `# MVP ledger` entry → references/kickoff.md
HARVEST   harvest SHA in ledger, no manifest → references/harvest.md from step 2, on that SHA
HELD      manifest posted, hold open       → build nothing; report the hold; the user releases it with /sy:shutdown <ticket>
LOOP      ledger posted, building          → references/loop.md
HARVEST   the user says the MVP is done    → references/harvest.md
RELEASE   harvest done, hold released      → suggest /sy:shutdown <ticket>
```

Load only the reference for the current state. Do not preload mutually exclusive procedures.

## Recycle

- Boundary: between loop steps, before a Question. From 400k, start no new loop step: write the checkpoint, give one `## Action needed` block (run `/clear`, then the resume command) and close the turn with the `AskUserQuestion` that follows it.
- Checkpoint: the run-state (§ The run-state: `workflow: mvp`, the Resume line as `resume_command`, and `next` on every write), plus a ledger entry for any decision not yet posted.
- Resume: `/sy:mvp <ticket>`.
