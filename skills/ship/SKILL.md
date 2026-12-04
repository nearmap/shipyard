---
name: ship
description: >-
  Execute one fully planned Task to a reviewable PR with isolated writers,
  immutable independent review, fresh CI/review coverage, and durable accounting.
argument-hint: "<task>"
disable-model-invocation: true
---

Never merge automatically. Explicit merge authorization enters `references/merge-accounting.md`.

$ARGUMENTS

## Invariants

- Before classifying state or dispatching any worker, run the tracker preflight (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/preflight.md`); a failure stops with its single `## Action needed` block.
- Then, before the first dispatch, three checks, each failing with one `## Action needed` naming it: after `git fetch origin`, `git cat-file -e <the plan file's PLAN_BASE_SHA>^{commit}` succeeds (else the Task is another checkout's); any skill `get_config {"key": "skills.standards", "optional": true}` names is in this session's skill list, its MCP servers connected; and when `git config commit.gpgsign` prints `true`, the signer works (`ssh-add -l` lists a key for `gpg.format` `ssh`, else `git commit-tree -S -m probe HEAD^{tree}` succeeds, moving no ref), rechecked before every BUILD dispatch.
- The highest `# Execution Plan vN` on the Task is the plan, selected only by the `plan_file` tool; when it refuses, stop for `/sy:spec`. Material drift between `PLAN_BASE_SHA` and the ship base returns to `/sy:spec`.
- Resolve standards before code, and tracker blockers before branching; decomposed/superseded closure is not delivery. One not-done blocker with exactly one open same-repo PR based on the target branch is resolved by stacking on it (`references/start-resume.md` § Stacked run).
- Read small cohesive surfaces directly; delegate large or verbose work (standards resolution, test/lint/type runs, CI triage); every delegate enters `agents_used`. At most `limits.max_depth_agents` depth agents run at once (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/config-values.md`).
- START, BUILD and GATE run as disposable workers (`sy:ship-start`/`sy:ship-build`/`sy:ship-gate`). The parent dispatches and owns `ship-state.yaml`, worktrees, the Task/PR/branch identity, HANDOFF, MERGE and all user interaction. START and GATE hold only the narrow status/assignment tracker verbs their own phase names.
- `/sy:ci` and `/sy:pr` are skills, run by a `general-purpose` delegate per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/model-dispatch.md` § Skill delegates; never pass `pr` or `ci` to `agent_model` or as a `subagent_type`.
- Workers never prompt the user. Any return may carry `MEMORY_REFUTE` candidates, mirrored in state's `memory_refutations`; only the parent calls `memory_refute`/`memory_add` (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/memory.md`).
- Checkpoints are slice/step-granular and idempotent: a continuation redoes no committed, pushed or posted work. Past `ship.escalation.max_needs_decision` untagged `needs-decision` returns, or `ship.escalation.max_needs_trace` `needs-trace` returns without `done`, a phase escalates to `/sy:spec`. GATE substantive rounds reaching `ship.escalation.max_gate_rounds` ask you instead (`references/immutable-gate.md` § Fix cycle).
- A small, adjacent, low-risk finding is fixed in-branch as a recorded scope extension (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/scope-discipline.md`).
- Every writable delegate gets a caller-created, recorded worktree under the root `get_config {"key": "worktree.root"}` reports (default: the sibling `<repo>-worktrees/<branch>`), never inside the working tree. `sy:gate` reviews an isolated worktree pinned to exact base/head SHAs.
- Current PR HEAD must equal the CI-green SHA and the reviewed SHA before handoff or merge, and the declared pre-gate checkpoint's cleared SHA before GATE's first dispatch on that head (§ Pre-gate checkpoint).
- Model tier is a quality floor: never infer a model from one word or assume a worker inherits the parent's. Resolve START's and BUILD's models explicitly, with effort, from the plan's tiers and the profile, and GATE's from `agent_model {"name": "ship-gate"}`; pass each as the Agent call's `model` and `effort`, and record requested and observed models per phase. GATE sets its own `sy:gate` override (`references/immutable-gate.md` § Resolve gate model). Floors ship in `config/floors.json`, `gate` at `frontier`/`max`; only a config layer's `min_model`/`min_effort` moves one. Full rule: `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/model-dispatch.md`.
- After merge authorization, one small bounded fix may land through the bounded-fix → focused-delta-gate → merge sub-flow (`references/merge-accounting.md`); anything broader re-enters GATE.
- Never set the Task done while an acceptance criterion is unmet.
- Token accounting aggregates the main transcript **and all nested subagent transcripts**. Tracker machine logs are small standalone JSON comments.
- Images are inspected only through `sy:img-inspector` (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/image-inspection.md`).
- Before any `AskUserQuestion`, the parent records `pending_question` `{question, options}` via `ship_state_update`, nulling it when it records your answer.
- Talking to you uses one mode per turn: status update, `AskUserQuestion`, or `## Action needed` (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/user-interaction.md`). External writes obey `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/write-integrity.md`.

## Compression boundary

Agent returns use each agent's compact contract, backing load-bearing claims with evidence pointers. Spot-check decisive spans; fully re-verify only an unbacked load-bearing claim. Seed every prompt with known anchors and ground already covered. Tracker/PR text for humans is clear prose; machine logs are compact JSON.

## Worker contract

The parent dispatches each phase (and continuation) to its worker with the phase reference and compact state brief, never running it inline. It calls `ship_phase` `dispatch` immediately before each dispatch and `return` while processing the return, so `phase_active` is set only while a dispatch is in flight; a fresh START is the exception, its seed creating the file with `phase_active: null`. A worker waits on long external state with a token-free background poller or returns `blocked`, never polling in-context. The worker makes its own checkpoint durable before the return, so a lost hand-back still leaves one on disk. It returns exactly one:

- `done`: updated state brief with evidence.
- `needs-decision`: idempotent checkpoint, options, and bearing plan/standards spans.
- `needs-trace` (BUILD only): checkpoint plus one bounded empirical question and its anchors.
- `handover` (GATE only): the round finished without converging; redispatch from the checkpoint.
- `bail-to-spec`: the plan's contract or architecture is invalidated.
- `blocked`: external cause and what is required.

On every return, in this order: apply each pending `MEMORY_REFUTE` via `memory_refute` and clear it from state; call `ship_phase` `return` (none after a fresh START); then branch. `done` advances. `handover` redispatches GATE mechanically after the reconcile (§ State router): no question, no count, no change to `gate_rounds_total`/`gate_rounds_budget_base`. `needs-trace` dispatches a foreground `sy:trace` and resumes the worker with its findings. `bail-to-spec` follows `references/bail-reentry.md`. `blocked` becomes one `## Action needed` block. An untagged `needs-decision` is resolved from plan/standards/code and continued, asking only when ambiguous. A `needs-decision` tagged `reason: max_gate_rounds`, `reason: reviewer_findings`, `reason: plan_contract_choice`, `reason: plan_contract` or `reason: breaking_recurrence` goes straight to `AskUserQuestion`, per `references/worker-returns.md`, which also owns checkpoint persistence; load it on any return other than `done`.

While a worker runs, answer your questions as they arrive; give a one-line status per worker notification.

Before any blocking owner question, background whatever does not depend on the answer (a CI watch, review-thread or automated-reviewer triage).

## Pre-gate checkpoint

Parent-owned. START stamps `pregate_checkpoint_channel` from the plan (`null` when none is declared, which skips this section), with `pregate_checkpoint_cleared_sha: null`, `pregate_checkpoint_changes_requested: 0`, `pregate_checkpoint_gate_dispatched: false` and `pregate_checkpoint_request_text: null`. Absent fields read as those values. With a channel set, follow `references/pregate-checkpoint.md` before GATE's first dispatch on each head; a `true` `pregate_checkpoint_gate_dispatched` means GATE owns the head, skipping the check, and a set `pregate_checkpoint_request_text` means a BUILD continuation owes a return.

Your change request at pre-gate or mid-build reaches BUILD only as `pregate_checkpoint_request_text`, once no BUILD is in flight; BUILD routes one contradicting the plan's scope or out-of-scope list to `/sy:spec` (`references/implementation.md` § Delegated slice protocol).

## State router

Preflight runs first on every session, fresh or resume. In the same step the parent calls `plan_file` on the Task and names the returned path in each dispatch prompt, never reading the plan text itself. A fresh run stamps `plan_path`/`plan_comment_id`/`plan_version`. A resume compares them: changed, or `reentry_pending` or an unresolved `bail` set, routes through `references/bail-reentry.md` § Planned re-entry; `null` fields mean nothing recorded.

On resume, the parent also loads `ship-state.yaml`, drains any `memory_refutations` via `memory_refute`, re-asks a recorded `pending_question` before any dispatch, clears a stale `phase_active`, and adopts any uncommitted or unpushed work in the recorded worktrees into the continuation brief, never discarding it. On a fresh run it runs stack detection before START. Before GATE's first dispatch on a head, unless `pregate_checkpoint_gate_dispatched` is `true`, it compares `pregate_checkpoint_cleared_sha` with `head_sha` (§ Pre-gate checkpoint); a set `pregate_checkpoint_request_text` routes any resume to BUILD instead. Before every GATE dispatch and on every resume, after the pre-gate comparison, it reconciles state against ground truth: when they disagree, ground truth wins. All are in `references/resume-checks.md`.

`ship-state.yaml` is the handover; write no separate handover file. Asked to clear or hand over with a worker in flight, ask via `AskUserQuestion`: "Wait for <phase> to return, then clear (Recommended)" or "Clear now (in-flight work is left uncommitted and adopted on resume)". With none in flight, say `/clear`, then `/sy:ship <task>`.

Classify first, then load only the needed procedure:

```text
START     initialize/resume ownership        → ship-start worker · references/start-resume.md
BUILD     implement/integrate plan, draft PR → ship-build worker · references/implementation.md
GATE      CI, immutable review, promote      → ship-gate  worker · references/immutable-gate.md
HANDOFF   retro, usage, metrics              → parent · references/handoff-accounting.md
MERGE     direct user merge authorization    → parent · references/merge-accounting.md
```

Do not preload mutually exclusive procedures; a worker loads only its own.

## Recycle

- Boundary: an existing wait: the pre-gate checkpoint, merge authorization, a `blocked` return, the `max_gate_rounds` question, or run end. Never at another `needs-decision` question (its options live only in the worker's return), never mid-handover.
- Checkpoint: run-state `ship-state.yaml`, current.
- Resume: `/sy:ship <task>`.

## Completion bar

A reviewable PR with current acceptance evidence; green CI and independent review on the same head; the automated reviewer requested and confirmed when `ship.request_ci_reviewer` resolves true; every review thread present at convergence reconciled and answered; a doc-accuracy self-check; Task `in-review`; the human retrospective; and standalone JSON usage/metrics comments. The handoff names any review or thread still pending, then stops. After an authorized merge, post the hand-back in the same turn.
