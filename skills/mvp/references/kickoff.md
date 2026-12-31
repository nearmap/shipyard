# KICKOFF: the brief, the ticket, the branch

Read durable cross-session memory first — `memory_list` (or `memory_search` on the tools and surfaces the objective touches) per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/memory.md`. A lesson that bears on the build enters the brief as a known anchor; one this session directly contradicts is refuted on the spot with `memory_refute` (same reference), never carried forward.

## The brief

A complete brief has every one of these sections:

- goal and deadline;
- scope: each thing the MVP must build, one item per line;
- deploy target, deploy command, and version check — the command that reports which SHA is live. "Localhost only" is a valid answer and needs no command;
- smoke command — what proves the deployed thing behaves, cheap enough to run on every deploy; "none" is valid only with a reason;
- deploy side effects — who or what else sees the target change;
- shortcuts accepted;
- rules the build must keep — each asked and recorded as a positive must, never as a refused negation ("No X", "Don't Y"); these become ledger rules;
- unknowns to settle first;
- what "done" means;
- a "Read this first" line opting out of `/sy:spec`, GATE, and merge standards, and stating that this branch never merges.

**Ticket given.** `get-issue` it and check the brief against that list. Ask for the missing sections in batched `AskUserQuestion` calls (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/user-interaction.md`), then post the answers as one `post-comment` with `record: {"kind": "mvp-brief", "approved_by": "<who gave the go-ahead>"}`. Never rewrite a body the user wrote; the brief comment completes it.

**Free-text objective.** Choose the parent epic as `/sy:spike` does (`find-issues` for epics, then `AskUserQuestion`), interview for the same sections, show the drafted brief, and create the Task only on explicit approval: `create-issue` with `parent`, the brief as its body.

## Start the build

Name the mutations at the approval point — the brief comment or the new Task, the status moves, the assignment, the branch, the first ledger entry — so the go-ahead covers them by name. Then:

1. `set-status` the parent epic `in-progress` if it is not already;
2. `set-status` the ticket `in-progress` and `assign` it to yourself;
3. create the branch `<ticket>/<slug>`, or reuse an existing `<ticket>/` branch and its worktree, under the resolved `worktree.root` (`get_config {"key": "worktree.root"}`, per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/config-values.md`);
4. post the first `# MVP ledger` entry (`references/loop.md`): `change: rule`, the invariants in `SKILL.md` as the default contract, plus every rule from the brief verbatim; then write the first run-state with each brief scope item in `open_threads`.

Then route to LOOP.
