# Start or resume

This phase runs as the `sy:ship-start` worker and returns the state brief per the worker contract.

1. The parent supplies the plan file's absolute path and its pin (`plan_comment_id`, `plan_version`) in this worker's dispatch prompt, having already materialised it with `plan_file` before dispatching anything (`${CLAUDE_PLUGIN_ROOT}/skills/ship/SKILL.md` § State router). Read `PLAN_BASE_SHA` and the `pre-gate checkpoint` channel out of that file. This worker holds no tracker read and never selects a plan itself: the version selection and its refusals are the tool's (`${CLAUDE_PLUGIN_ROOT}/skills/ship/SKILL.md` § Invariants).
2. Sibling interfaces and blockers off the parent Epic come from the dispatch prompt, never from a read of the Epic, by you or by `sy:sweep`. A prompt without them is not a resume failure.
3. Ship profile (the plan's explicit per-phase models, plus effort) is a parent precondition verified before dispatch; if the parent's own running session is below plan it stops and asks via `AskUserQuestion` (raise the profile / proceed at plan floor / other) per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/user-interaction.md`. That check concerns the parent's own session tier only; how each phase's model reaches its worker is the separate dispatch mechanism in `## Resolve start model` below. The profile floors worker models (may raise, never lower, so BUILD keeps its `standard` tier), and its effort applies to START and BUILD through the resolver; review effort is never lowered. Do not prompt the user from the worker.
4. Resolve standards with `/sy:standards resolve <task scope>`, keeping only the retained contract — authority, implementation contract, primitives, risk lenses, sources; run it in the `repo-standards` delegate (at the model and effort `agent_model {"name": "repo-standards"}` reports, added to `agents_used`) when its rules span more than a few files.
5. Read durable cross-session memory — `memory_list` (or `memory_search` on the tools/surfaces the task touches) per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/memory.md`; a lesson that bears on the task enters the state brief as a known anchor. A known anchor this phase's own direct observation already contradicts is never carried forward as if it still held: author it as a `MEMORY_REFUTE` candidate in the return block and record it to `memory_refutations` in state, for the parent to apply.
6. Load `ship-state.yaml` from the task's resolved scratch directory — `scratch_dir {"identifier": "$TASK_KEY"}`, whose reported `path` is that directory — if present. Draining any `memory_refutations` the loaded state still carries is the parent's own pre-dispatch step (`${CLAUDE_PLUGIN_ROOT}/skills/ship/SKILL.md` § State router), never this worker's, which holds no memory write.

Classify:

- no owned branch/PR/worktree record → fresh;
- owned branch, no PR → resume only when ownership matches;
- draft PR → resume build/gate cycle;
- ready PR → inspect coverage freshness;
- merged PR → set the task `done` if needed via the `tracker` skill and clean only recorded paths.

## Resolve start model

Parent-owned, resolved once before START is dispatched (this worker never picks its own model or effort), from the plan's ship profile through the resolver, live:

```
START_MODEL, START_EFFORT   = the model and effort `agent_model {"name": "ship-start", "model": <the plan's stated START model>, "effort": <the profile's effort; omit when the profile states none>}` reports
START_MODEL_FALLBACK        = the `model_fallback` that same call reports
```

Pass `START_MODEL` and `START_EFFORT` as the Agent invocation's **model override** and `effort` parameter and record them as `start_model_requested`; the `dispatch_check` hook checks what served (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/model-dispatch.md` § Requested is not observed); the resolver has already clamped both to `ship-start`'s floor. The parent also states the resolved `START_MODEL` in START's dispatch prompt alongside the model override, since the worker's own state brief carries no field for it.

If START cannot run at the requested model, re-dispatch once at `START_MODEL_FALLBACK` and `START_EFFORT` per model-dispatch.md's "Unavailability falls back once". A plan written in the old single-word profile format, or one whose START tier is otherwise ambiguous, is never guessed upward: the call omits `model`, so it resolves to `ship-start`'s configured binding, clamped to its floor.

## Fresh run

1. fetch origin;
2. run the sibling/stacked-PR scan: list open PRs, local and remote branches, and existing worktrees that touch the same surface. Overlap with an open sibling or stacked PR is resolved before branching — coordinate with it, stack on it explicitly, or stop — and the scan result is recorded in state so later phases inherit it;
3. check plan-base freshness: diff the plan's `PLAN_BASE_SHA` against the fresh target/integration branch (`origin/<default_branch>`, `get_config {"key": "default_branch"}`). Unrelated drift → continue. Drift touching plan anchors/dependencies → inspect those changes before building. Material contract or architecture drift → stop and return to `/sy:spec`;
4. read the severity overlay from the target branch only, after step 1's fetch, and never from the build worktree, a review worktree or the main checkout, so a PR's own overlay edits apply only once it merges. When `git ls-tree --full-tree origin/<target> -- .shipyard/severity-overlay.yaml` exits 0 and lists nothing, stamp `severity_overlay_path: null`, which is not an error. Otherwise write `git show origin/<target>:.shipyard/severity-overlay.yaml` to `severity-overlay.yaml` in the task's resolved scratch directory, run `pixi run --manifest-path ${CLAUDE_PLUGIN_ROOT}/pyproject.toml overlay check <that copy>`, and stamp the copy's absolute path as `severity_overlay_path`. A non-zero exit returns `blocked`, naming `origin/<target>:.shipyard/severity-overlay.yaml` and the rule lines the check printed;
5. branch from the fresh target/integration branch;
6. create the dedicated build worktree under the resolved worktree root (`get_config {"key": "worktree.root"}`; defaults to the sibling directory beside the repo, never inside it) and record its absolute path;
7. write local resume state, stamping the resolved-config fingerprint alongside the pinned SHAs — pinned and compared rather than re-read, because a setting that changes mid-run silently changes what later phases do:

```yaml
task: TASK-123
branch: task-123-example
worktree: /abs/path
plan_base_sha: <from the highest plan version>
plan_path: <absolute path the parent's `plan_file` call reported>
plan_comment_id: <the comment id that call reported>
plan_version: <the version that call reported>
ship_base_sha: <fresh origin/<default_branch>>
config_fingerprint: <the `fingerprint` that `validate_config {}` reports>
pr: null
head_sha: null
ci_green_sha: null
review_base_sha: null
reviewed_sha: null
pr_record: null
target_sha: null
review_model_requested: null
review_effort: <the effort `agent_model {"name": "gate"}` reports>
start_model_requested: <resolved START_MODEL>
build_model_requested: null
pregate_checkpoint_channel: <the plan's declared channel — draft-pr | running-preview — or null when the plan declares none>
pregate_checkpoint_cleared_sha: null
pregate_checkpoint_changes_requested: 0
pregate_checkpoint_gate_dispatched: false
pregate_checkpoint_request_text: null
accepted_deviations: []
memory_refutations: []
phase_checkpoint: null
phase_active: null
gate_rounds_total: 0
gate_rounds_budget_base: 0
gate_round_log: []
worker_returns: []
worker_runs: []
standards_reviewed_sha: null
standards_sources: <the opening list's step 4: the standards resolve's SOURCES>
bail: null
bail_resolved_by: null
reentry_pending: null
plan_supersede_events: []
severity_overlay_path: <step 4: the checked copy's absolute path, or null>
ship_session_id: <current session id if available>
ship_session_started_at: <YYYY-MM-DDTHH:MM:SSZ>
sibling_scan: <step-2 scan result: branches, open PRs, worktrees>
stacked_on_pr: <§ Stacked run: the blocker PR number, else null>
repo: <the folder name of the main checkout>
taken_over_from: <on a takeover, the context's comment id, else null>
agents_used: []
```

8. set the Task `in-progress` via the `tracker` skill, self-assign, and ensure the parent Epic is `in-progress`. The tracker skill's own `validate_config`/`preflight` preamble is already discharged for this run by the parent's pre-dispatch tracker preflight (`${CLAUDE_PLUGIN_ROOT}/skills/ship/SKILL.md` § Invariants), so call `set-status` and `assign` directly rather than re-running that preamble — those two verbs are the whole of this worker's granted tracker access.

Each phase's `*_model_requested` is written when that phase is dispatched, so `build_model_requested` and `review_model_requested` stay `null` until the parent dispatches those phases. `pregate_checkpoint_channel` is stamped here too, and again only by § Re-entry, from the plan's `pre-gate checkpoint` field in the normalized form the block above shows, alongside `pregate_checkpoint_gate_dispatched` and `pregate_checkpoint_request_text` at their initial values; `${CLAUDE_PLUGIN_ROOT}/skills/ship/SKILL.md` § Pre-gate checkpoint owns how all five are later set and re-checked.

The state file is local resume state, not shared truth. Prune only this run's recorded worktrees; others belong to other runs or the user. Every write to the state file after this seed goes through `ship_state_update` or a state verb (SHIP-S06), which merges the fields named and leaves the rest of the file alone — a hand-edit rewrites the whole file and drops whatever a differently-versioned build wrote into it. `phase_checkpoint` is the active worker's idempotent resume anchor (e.g. a slice manifest with per-slice status), passed to any continuation worker. `phase_active` is the parent's own, never a worker's (SHIP-P04), and `gate_rounds_total`/`gate_rounds_budget_base`/`gate_round_log`/`standards_reviewed_sha` are GATE's live fix-cycle round accounting; `${CLAUDE_PLUGIN_ROOT}/skills/ship/SKILL.md` § Worker contract and `references/immutable-gate.md` § Fix cycle own them. All of them are stamped once here so a resume reads them rather than inferring them, and an older state file carrying none of them reads as `null` for `phase_active`, then `0`/`0`/`[]`/`null`. `gate_round_log` is worker-authored and appended to, one entry per round — round number, `reviewed_sha`, verdict summary, `terminal_pass`, `human_thread_fix`, `next_round_causes`, and per finding a stable `root_cause_key`, its `source` and `kind`, its disposition (accepted, rejected, or `deferred`), `severity` and `impact` (`references/immutable-gate.md` § Fix cycle) — never replaced wholesale the way `phase_checkpoint` is, because it is what carries recurrence across a dispatch boundary rather than within one worker. Write it as a real list of mappings; a literal block scalar does not survive the round trip a merge write makes. `severity_overlay_path` is stamped once here as well: a resume keeps the stamped value and reads nothing again, and an older state file reads it as `null`.

## Re-entry

When the dispatch prompt carries `RE-ENTRY: <bail id or plan-revised>`, the plan was revised under a recorded branch and worktree, and a PR when state names one (`${CLAUDE_PLUGIN_ROOT}/skills/ship/references/bail-reentry.md` § Planned re-entry). Keep them, skip every PR step when `pr` is null, and after the standards and memory steps above:

1. fetch origin and run § Fresh run step 3 against the new plan's `PLAN_BASE_SHA`;
2. when `bail.kind` is `blocker-closed`, `stacked_on_synced_sha` is null and `gh stack view` succeeds (the branch is still in a local stack), run `gh stack unstack`. Then, when state carries no `stacked_on_pr` and the PR's base is not the target branch, run `gh pr edit <pr> --base <target>`, merge `origin/<target>` into the build worktree (a rebase would need a force-push), resolve any conflict there, and push. A PR that GitHub closed when the blocker branch was deleted is reopened with `gh pr reopen <pr>` first; one that cannot be reopened returns `blocked`;
3. set the Task `in-progress` via the `tracker` skill, as § Fresh run step 8 does;
4. stamp, in one `ship_state_update`: `plan_base_sha` and `pregate_checkpoint_channel` from the new plan, `pregate_checkpoint_cleared_sha: null`, `pregate_checkpoint_gate_dispatched: false`, `head_sha` as pushed, `standards_sources` from the standards resolve (the opening list's step 4), and `reentry_pending: null`.

`RE-ENTRY: takeover` does none of that: a colleague's branch and PR, which the prompt's `ship` names, go on here, and no state file exists yet. Run § Fresh run without its step 5, and § Stacked run when `stacked_on_pr` is a number (`base` is that blocker's branch). Step 2 there expects that branch and PR and finds out what is `not known`; step 6 makes the worktree from `origin/<branch>`. When `stacked_on_pr` is null but the PR's `base` is not the target branch, the blocker has landed: retarget as step 2 above does. Step 7 stamps `branch`, `pr` and the pushed `head_sha`. The review starts from nothing: neither the working context nor an old review comment fills any other field.

Return `done` with the state brief.

## Stacked run

When the dispatch prompt names a stack (`{pr, branch, head_sha}`, `${CLAUDE_PLUGIN_ROOT}/skills/ship/SKILL.md` § State router), § Fresh run changes in four steps only: step 2's scan records the blocker PR as the stack, not as overlap to resolve; step 3 still diffs `PLAN_BASE_SHA` against `origin/<default_branch>`; step 5 branches from the blocker's `head_sha`, not from fresh `origin/<default_branch>`; step 6 then creates a local tracking branch for the blocker's `branch` and runs `gh stack init --base <target> <blocker branch> <branch>` in the build worktree. Step 7 stamps `stacked_on_pr`.

Return `done` with the state brief.
