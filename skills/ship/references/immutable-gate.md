# Immutable CI and independent review

**Goal.** One commit that CI, an independent `sy:gate` verdict and the review threads all clear, promoted to `in-review`. You own the recorded build worktree, delegate the judgment, and apply what comes back.

**Done** when, for the current PR head:

- HEAD equals the CI-green SHA and the reviewed SHA, and the stopping rule holds (§ Stopping rule);
- every existing review thread, automated (when requested) and human, is addressed;
- acceptance evidence is its own PR comment, never only the mutable description;
- the PR is promoted and the Task is `in-review` (§ Promote).

**Delegates**, each added to `agents_used`: `sy:gate` for the verdict, one per review scope; triage (§ Dispositions); `sy:slice` for any non-trivial fix; and, per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/model-dispatch.md` § Skill delegates, `/sy:ci` for CI diagnosis and `/sy:pr` for the reviewer request, the review wait and long thread reads, so bulk output stays out of your context. Every PR comment goes through `pr_comment`, which marks its session.

Config keys resolve per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/config-values.md`.

## Resolve gate model

At the start of each round, compare `validate_config {}`'s `fingerprint` with state's `config_fingerprint`, whatever its `valid` says. On a mismatch, or no `fingerprint` because the config cannot be resolved, **stop and report**, since the review would run at quietly different settings; re-running `/sy:ship` takes up an intentional change. Then resolve live:

```
REVIEW_MODEL, REVIEW_EFFORT = the model and effort `agent_model {"name": "gate"}` reports
REVIEW_MODEL_FALLBACK       = the `model_fallback` that same call reports
REVIEW_DELTA_EFFORT         = the value `get_config {"key": "ship.gate.delta_effort"}` reports
```

When the ship profile states a `GATE` model, pass it as that call's `model`. Pass the model and effort on the `sy:gate` call and record them as `review_model_requested` and `review_effort`. Only `REVIEW_DELTA_EFFORT` (§ Later rounds) goes below the floor.

When the model is unavailable, re-dispatch once at `REVIEW_MODEL_FALLBACK` and note the substitution in the coverage comment. When it is null or cannot run either, return `blocked` with the pinned SHAs: never promote unreviewed or hand the verdict to the parent.

## Pin scope

After each push:

```text
REVIEW_BASE_SHA=<immutable merge-base/base SHA>
REVIEWED_SHA=<current PR head SHA>
TARGET_SHA=<origin/<target branch> SHA at pin time>
```

When `stacked_on_pr` is set, run § Stack rebase first and use its pin.

**Review.** Create a detached review worktree under `get_config {"key": "worktree.root"}`, pinned to `REVIEWED_SHA`; fixes go in the build worktree. Dispatch `sy:gate` there with:

- the purpose, the exact SHAs, and the absolute path of the plan file the state brief names, never a paraphrase: the round-recording hook finds the run by that path;
- acceptance criteria, standards authority, risk lenses, verification obligations and the optional `reviewer orientation` sentence, composed out of that file;
- the design contract: plan invariants plus `accepted_deviations` from state;
- from state, `severity_overlay_path` when non-null, and `standards_reviewed_sha` and `standards_sources` as `STANDARDS_REVIEWED_SHA` and `STANDARDS_SOURCES` when both are non-null;
- under `ship.gate.dispositions: gate`, the triage seed (§ Dispositions).

**CI** may run concurrently. Wait only with the shared poller under `run_in_background`, never per-turn reads, a self-resuming monitor or your own poller, which bleed tokens and may never return: `${CLAUDE_PLUGIN_ROOT}/scripts/ci_poll.sh poll <pr> --repo <the PR's base repository, never a fork's own origin> --head <the SHA just pushed>`. `--head` stops a stale or empty check set reading green; add `--allow-no-checks` only for a repo already known to have no CI.

- Terminal: only then delegate the diagnosis to `/sy:ci`, which returns a compact result.
- Not terminal within `ci.poll_timeout`: return `blocked` with an idempotent checkpoint and the run id.
- Exit 3: the PR head is not the SHA you passed. Re-read it (`gh pr view <pr> --json headRefOid`) and re-pin on what is there.

When code changes, finish or cancel the stale review, fix, push, and open a new scope: every new commit invalidates CI and review coverage. A fix with no commit (a PR-description edit, a thread reply) moves no head and opens no scope.

Persist:

```text
HEAD_SHA=<current PR head>
CI_GREEN_SHA=<successful CI SHA>
REVIEW_BASE_SHA=<reviewed base>
REV_REVIEWED_SHA=<reviewed head>
TARGET_SHA=<target branch SHA at review pin>
REVIEW_MODEL_REQUESTED=<Agent model override>
```

Post the coverage comment in exactly this layout; the blank lines around each tag make the block parse as Markdown.

````
<details>

<summary>Review coverage</summary>

```text
REVIEW_BASE_SHA: <sha>
REVIEWED_SHA: <sha>
REVIEW_MODEL_REQUESTED: <model>
REVIEW_EFFORT: <REVIEW_EFFORT>
```

</details>
````

## Net-new agent-facing text

Each addition to Shipyard's own agent-facing prose justifies itself: the reviewer raises it, the builder answers.

- **Scope**: `skills/**/*.md`, `agents/*.md`, and MCP tool docstrings and `Field(description=...)` in `sy_tools/server.py`.
- **Carrier**: the PR body, one line per addition; a commit message or tracker comment does not discharge it.
- **Keep/cut test**: text stays when its reader must act on it *before* reaching the thing it describes and no runtime signal teaches it: an irreversible effect, a caller-declared trust boundary where misuse succeeds, routing between two surfaces, mutually-exclusive options. Otherwise it goes. Apply the two cut tests in `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/context-economy.md` by citation; never restate them.
- **Refutation test**: a justification survives only if removing the text would change what its reader does; "it adds useful background" is refuted by default. Use `sy:hunt`'s refute mode. Three shapes read as cuttable and are not: a defence that stops a later reader simplifying a check into a no-op, a duplication `scripts/validate.py` itself requires in two places, and a documented carve-out.
- **Outcome**: a refuted addition is an actionable finding, which the builder cuts or re-justifies in the fix cycle; no extra round budget, and no new `sy:gate` return field.

## Fix cycle

### Rounds

One dispatch is exactly one round: one pass over the current head, in this order, because a resume reads what each step wrote:

1. **Open** with `ship_gate_round {"task": "$TASK_KEY"}`, which only reads: `budget`, `prior_accepts`, `recurrence_deferred`, `next_pass_terminal`, `terminal_may_fix`.
2. Pin the scope, request the automated reviewer when due (§ Review threads), and get the verdict and dispositions.
3. **Record** with `entry` (§ Round record).
4. Apply the accepted fixes, push, and re-establish the scope.
5. **Finish** with `human_thread_fix` and `next_round_causes`.

Return `done` once the round meets the stopping rule and you have promoted, an escalation or `blocked` when it arises, and `handover`, with `needs-decision`'s idempotent checkpoint (`${CLAUDE_PLUGIN_ROOT}/skills/ship/SKILL.md` § Worker contract), when the round ends short of that.

**Round bound (SHIP-G01).** `budget` counts substantive rounds, those that accepted a breaking finding or pushed a human-thread fix, against `ship.escalation.max_gate_rounds`. At `budget.left` `0` the pass does not start: return `needs-decision` tagged `reason: max_gate_rounds`, its checkpoint also naming the round count. A terminal pass is exempt and runs at `0`. Only the parent moves `gate_rounds_budget_base`.

### Dispositions

You author none, because a cheap controller judging findings is a known fake-green. `get_config {"key": "ship.gate.dispositions"}` names who does, called triage below:

- `triage`: one `sy:gate-triage` delegate for the whole round, automated-reviewer threads included. Its initial prompt holds the triage seed and every finding, each `sy:gate` one under the severity group it arrived in, since it cannot ask for more.
- `gate`: `sy:gate` dispositions its own and `repo-review`'s findings. Its dispatch carries the seed, with the round number as `DISPOSE_ROUND: <n>`, and its return carries the blocks; run no `sy:gate-triage` for those. `sy:gate-triage` takes only `automated-reviewer` findings, which `sy:gate` never saw, with the keys of this round's blocks added to its seed as this round's own.

**Triage seed:** the round number, `severity_overlay_path` when non-null with `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/severity-overlay.md`, the plan's design invariants, `accepted_deviations`, `standards exceptions`, the standards contract, `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/scope-discipline.md`, and `prior_accepts`: each prior `root_cause_key` with its accepted-round count, because a fresh key for an old cause hides a recurrence.

On `SPLIT_REQUIRED`, re-dispatch in the delegate's own partitions. For `VERDICT_FILE:` and `DISPOSITIONS_FILE:` alike, this worker names its path and never reads it; apply the blocks in the return, and leave recovery from a file to a human `Read`.

**Applying them:**

- Run each accepted fix's `ENUMERATE` before and after, and give both counts for its `root_cause_key` in the commit message, in any form. Finish a non-zero after-count before the push, or explain it there per hit. Pass `ENUMERATE` to any `sy:slice`.
- Fold a small, adjacent, low-risk out-of-scope finding into this round and record the scope extension in `accepted_deviations`; only a fix that earns its own ticket waits.
- A finding that sets a lasting convention gets the standards edit in the same round (`${CLAUDE_PLUGIN_ROOT}/skills/ship/references/implementation.md`), so it is reviewed.
- A finding or observation that contradicts a seeded memory anchor becomes a `MEMORY_REFUTE` candidate in the return and in state's `memory_refutations`, never carried forward or left to HANDOFF; the parent writes it.
- A `recurrence_deferred` key gets no fix and no `ENUMERATE` run from any source, `PENDING_FIXES` included, and goes in the deferred-findings comment. Any other recurrence follows its disposition.

**Escalations.** Return one `needs-decision` per round, carrying every reason that applies, all its findings, and a checkpoint of dispositioned vs pending findings and the pushed SHA:

- SHIP-G03: a finding exposing a plan-contract problem, or one the delegate returned tagged `ESCALATE: plan-contract`, returns `needs-decision` tagged `reason: plan_contract` rather than converging over it.
- SHIP-G02: A non-empty `breaking_recurrences` in the round's recording `ship_gate_round` return — a breaking finding whose key two earlier rounds accepted, whatever triage's disposition — returns `needs-decision` tagged `reason: breaking_recurrence`.
- A finding tagged `ESCALATE: owner-choice` is the owner's pick, not a broken plan: apply and push the other accepted fixes, then return `reason: plan_contract_choice` with every such finding and its `OPTIONS`.
- Every `repo-review` finding the round declined, whoever dispositioned it, returns at the end of the round tagged `reason: reviewer_findings`, because waiving a team's own review rules is the ticket owner's call. A rejection the owner accepts counts as dispositioned.
- A genuinely ambiguous finding returns untagged.

A round returning `plan_contract` or `breaking_recurrence` applies none of its accepted fixes and names its dispositions file as `PENDING_FIXES`, so either ruling can carry them. A closed blocker returns `bail-to-spec` (§ Stack rebase).

### Round record

**SHIP-G05.** As soon as `sy:gate`'s verdict and `sy:gate-triage`'s dispositions are in hand, before any fix dispatch or promote, the pass records itself with one `ship_gate_round` call carrying `entry` and `phase_checkpoint`. Under `dispositions: gate`, the verdict's own blocks are those dispositions, plus any thread triage. The entry goes to `gate_round_log`: `severity` is the `sy:gate` group, or triage's grade for an `automated-reviewer` finding; the other fields are triage's. A focused delta records like any other pass, and a `SPLIT_REQUIRED` re-run once, after the last partition.

Pass `standards_reviewed_sha` (this pass's `REVIEWED_SHA`) when `STANDARDS_SCOPE` is `full` or `since …`. A focused delta passes it only on `since …`, because its `full` covers the delta alone; a split, only when every partition qualifies.

This checkpoint is durable before the return; its SHA is pre-fix, so the return's own supersedes it.

`next_round_causes` names every reason another pass follows, and is `[]` only when the round converged, with every human thread settled first. A `ship_gate_round` that refuses returns `blocked` with the pinned SHAs, because the cap cannot see a round that never landed. The one exception is a refusal over `ship_session_started_at`: set it as the message says, then retry. Name a non-empty `illegal` in your return.

### Review threads

**Repository reviewer's report.** When a pass returned a `REPO_REVIEW_REPORT` path, post it as one standalone `pr_comment` before any `sy:gate-triage` call or fix: it records what the reviewer said, not what was decided. Which form depends on `gh repo view <the PR's base repository> --json visibility -q .visibility`:

- `PRIVATE` or `INTERNAL`: the file itself.
- `PUBLIC`, or no answer: a summary you write from the file. `body` says for a human how many findings there are at each severity and what each means; `agent_detail` lists each finding's severity and `file:line`, and `REVIEWED_SHA`. Both are public, so neither names an internal tool, skill, ticket, local path or a gap in live settings. A finding that cannot be told without one is counted, not described. The file stays in local scratch.

Either comment names its `REVIEWED_SHA`, and a re-dispatch in the same scope checks for it before posting. Retry a failed post once, then return `blocked` naming the path.

**Request.** When `ship.request_ci_reviewer` resolves true, a `/sy:pr` delegate requests the automated reviewer (`/sy:pr` §3) on the draft:

- before `sy:gate`, at the start of every full-review scope, and never on a focused delta;
- once more at convergence, only when the diff from the reviewer's last-reviewed head (its latest review's `commit.oid`) to the current head is not trivial (§ Later rounds).

When false, request nothing; human threads are still reconciled.

**Reconcile.** After `sy:gate` returns, a `/sy:pr` delegate returns automated and human threads compactly, plus that `commit.oid`; trust its author-type enumeration over an empty single-login query. Automated threads go to triage as `automated-reviewer` findings, and you post each reply from its disposition. Human threads are yours: evaluate each critically, fix the real ones, push back with reasoning on the rest, and reply to all; the nit rule never applies.

**Wait.** A round with accepted fixes does not wait for a review still pending; the next round reconciles it. A converging round waits for it and for any convergence request, through a `/sy:pr` delegate's background wait (`/sy:pr` §4 step 2, its wait only), up to `ci.poll_timeout`. Threads that land in that wait get a second `sy:gate-triage` call in the same round; add its dispositions with a `ship_gate_round` call carrying `findings` before any fix or promote, push accepted fixes, and the next round is a focused delta. When the request is removed, unanswered at the bound, or answered with a could-not-review body, note it in the coverage comment and go on: `sy:gate` is the reviewer of record.

### Stopping rule

Converge only when a pass over the current head surfaces no undispositioned actionable finding: each is accepted and fixed, `deferred`, or rejected with recorded reasoning, and at most rejected nits remain. Never promote or return `done` while one stands; `blocked` and `max_gate_rounds` only park the loop.

**Deferrable** is an accepted finding with `severity` LOW and `impact` `non-breaking`. It never opens a round by itself:

- in a round that also accepts a non-deferrable finding or pushes a human-thread fix, fix it in that commit; one that pushes a substantive fix also applies every open deferred finding except `recurrence_deferred` keys;
- in a round whose accepts are all deferrable, push no fix, record each as `deferred`, and name no `gate-finding` cause, so the round converges when nothing else stands.

**Terminal pass.** Only a breaking finding or a human-thread fix opens another ordinary round, and a pass that fixed findings converges only after the terminal pass over its commit. When the opening read reports `next_pass_terminal`, this pass is a focused delta (§ Later rounds):

- With `terminal_may_fix`, fix each cheap, in-scope non-breaking finding in one final commit, which the next terminal pass checks; otherwise fix none. The rest are `deferred`, a second triage's included.
- It converges when it accepts no breaking finding and pushes no human-thread fix; otherwise fix everything it accepted in one commit.
- A rebase, a base change, any merge-in or a parent reconcile mismatch voids it: the pass is then an ordinary round with full coverage.

**Deferred findings** go in one `pr_comment` per `REVIEWED_SHA`, each with `file:line` and its fix spec, in the round that defers them, after any second triage and before it pushes, returns or promotes. Retry a failed post once, then return `blocked`.

### Later rounds

The first pass over a scope is a full review. Each later pass is a focused delta over `<previous REVIEWED_SHA>..<head>`, seeded with the previous round's accepted findings and fix specs, so `sy:gate` checks each fix and reviews only the fix commits. A delta is valid only from the prior reviewed head to the new head.

Review in full instead after a rebase or base change (a disjoint one aside, § Drift re-check), when the fixes touch a file an activated risk lens covers, or after a non-empty `breaking_recurrences`. `repo-review` runs only on a full review.

A plain focused delta runs `sy:gate` at `REVIEW_DELTA_EFFORT` when non-null, recorded as `review_effort`. A *trivial* delta is docs-only, comment-only, or `__all__`-only. Cost comes out of the loop, never the reviewer: only that key lowers its effort, and coverage of the final head is never waived.

### Drift re-check

**SHIP-G06.** At each new review scope, and at least once per fix round, fetch the target branch and compare its head with `TARGET_SHA`. Merge it into the build branch only when the PR's merge state reports `CONFLICTING` or `BEHIND` (`gh pr view --json mergeable,mergeStateStatus`), or the user asked; otherwise note the drift and go on. After a merge-in, push, classify the new scope per `${CLAUDE_PLUGIN_ROOT}/skills/ship/references/moved-base.md` § Classify (old head = pre-merge head, old base = `TARGET_SHA`, new base = merged target head), then stamp `TARGET_SHA` to the new base. While stacked, § Stack rebase replaces this check.

### Stack rebase

**SHIP-G04.** While `stacked_on_pr` is set, at each new review scope and at least once per fix round, read the blocker PR's `state`: `CLOSED` → `bail-to-spec`. Otherwise load `${CLAUDE_PLUGIN_ROOT}/skills/ship/references/moved-base.md` and follow its § Stack rebase.

### Promote

When every other **Done** item holds, promote through `/sy:pr`, then `set-status` the Task to `in-review` directly: the parent already ran the `tracker` skill's preamble, and this is your only tracker write. Request no review at promotion and wait for none a ruleset triggers then; `${CLAUDE_PLUGIN_ROOT}/skills/ship/references/merge-accounting.md` § Revalidate step 2 reconciles what that leaves. A later code change re-establishes CI and review on resume. Return `done` with the coverage SHAs and `agents_used`.
