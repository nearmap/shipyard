# Explicit merge path

Load only after the user directly authorizes merge. The authorization is the merge option chosen at the handoff question, or the same go-ahead given in the user's own words, which named the follow-on mutations: this path will merge the verified head (with `--admin` when `ship.merge_admin` resolves true), reply to any review thread that newly surfaces before merge, apply the retrospective's proposed standards-doc edit when it named one via the bounded-fix sub-flow below, and set the task done, plus contingent ones: retarget any open PR stacked on this branch, and, when this PR is stacked, land the whole stack with `gh stack merge`, or first rebase onto a landed blocker and re-review. Execute exactly those and no more; a mutation the consent point did not name is not covered by this authorization, and the contingent ones execute only when their trigger actually occurs.

## Revalidate

1. reread PR head and required checks;
2. reconcile every review thread that has surfaced since GATE's last pass — human as well as bot, enumerated by author type per `/sy:pr` §3 — through a `/sy:pr` skill delegate (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/model-dispatch.md` § Skill delegates), which drafts and posts the replies. A thread is never left for the owner to answer by hand; the reply mutation is pre-authorized by the handoff consent point and needs no fresh go-ahead. A thread asking for an actual code change is not a reply-only case: that change routes through the bounded-fix sub-flow below, or re-enters GATE when larger, exactly like any other post-authorization finding. A requested review still pending is waited for in the background up to `ci.poll_timeout`, and any threads it leaves are reconciled the same way; one still pending at that bound, or any reviewer whose latest review is `CHANGES_REQUESTED` with or without inline threads, stops the merge and is reported; `ship.merge_admin` never bypasses either;
3. verify current head equals `CI_GREEN_SHA` and `REV_REVIEWED_SHA`, and re-read its checks after step 2's wait: a re-run now pending is waited for with the shared poller, and a failing one stops the merge, since a matching SHA alone does not prove the checks still pass;
4. fetch and compare the current target branch against recorded `TARGET_SHA`. If the target moved: disjoint, uncoupled drift → proceed and note it in the handoff; overlapping or plausibly coupled drift → refresh CI against the current merge result and open a new immutable review scope when reviewed files interact. Target drift never silently downgrades coverage. When `stacked_on_pr` is set, read the blocker PR first: `OPEN` and draft → stop the merge and report "promote PR #N first"; `CLOSED` → stop the merge and handle as `bail-to-spec`; `MERGED` → re-enter GATE (its **Stack rebase**, `references/immutable-gate.md` § Fix cycle) and resume this path on its `done`, whose new head step 3 already sends through fresh CI and review;
5. verify recorded `REVIEW_BASE_SHA`, requested review model, standalone usage comment, and standalone ship-metrics comment;
6. inspect the usage JSON's `by_agent` entry for `sy:gate` and record the transcript-observed gate model and `efforts` in local state/handoff. If the observed model conflicts with the requested one, or any observed effort is below the recorded `review_effort_expected` (the requested effort capped at the runtime's effort ceiling when the gate was dispatched), or `review_effort_expected` is null, which every `sy:gate` dispatch sets, stop and investigate rather than claiming the requested reviewer ran; an observed effort above `review_effort_expected` is not a conflict;
7. if the same ship session is active and substantial post-handoff agent work occurred, regenerate full-tree usage JSON and post it as a new standalone log — `post-log` with `title` `Claude Code usage` and the regenerated object as its `payload` — rather than editing it into another comment.

## Bounded fix before merge

When revalidation or the authorizing user surfaces one small bounded fix (a typo, a doc nit, a trivial CI repair), it may land without restarting the full cycle through the bounded-fix → focused-delta-gate → merge sub-flow:

1. apply the fix in the recorded build worktree and push;
2. dispatch a focused delta `sy:gate` with `REVIEW_BASE_SHA` = the prior `REV_REVIEWED_SHA` and `REVIEWED_SHA` = the new head — valid only when the prior reviewed head is the immutable base and the new head is the immutable head; a rebase or base change voids the delta and re-enters GATE for full coverage;
3. wait for CI on the new head with the shared poller (`${CLAUDE_PLUGIN_ROOT}/scripts/ci_poll.sh poll <pr> --repo <the PR's base repository, never a fork's own origin> --head <the SHA just pushed>`, run in the background; `--head` is what stops a stale or empty check set reading green), then record the new head as `CI_GREEN_SHA` and `REV_REVIEWED_SHA`, repeat Revalidate's reviewer, CI, and target/blocker checks (steps 2–4) against it, and only then merge against it.

The delta gate runs at the same resolved review model and effort as any other review scope: this sub-flow bounds the scope reviewed, never the reviewer.

## Merge

Resolve the configured strategy — `get_config {"key": "ship.merge_strategy"}` (one of `squash`, `merge`, `rebase`; see `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/config-values.md`) — and `get_config {"key": "ship.merge_admin"}`, and merge atomically against the verified head, adding `--admin` only when that resolves true, after `/sy:pr` §4 step 5's dependent retarget:

```bash
gh pr merge <pr> --match-head-commit "$VERIFIED_HEAD_SHA" --<resolved strategy> [--admin]
```

For a squash merge, compose the subject and body from the PR's own description per `/sy:pr` §4 rather than letting GitHub concatenate every branch commit subject into the message; a merge/rebase strategy has no subject/body to compose and this step does not apply to it.

While `stacked_on_pr` is set, a pre-gh-stack stack (`references/immutable-gate.md` § Fix cycle) stops the merge and reports that its blocker has not landed; otherwise run `gh stack merge <pr> --<resolved strategy> --yes` from the build worktree instead: it lands the whole stack or nothing, with no head pin or `--admin`. When branch protection blocks it and `ship.merge_admin` resolves true, ask through `AskUserQuestion` each time: wait for protection, then retry (Recommended); `gh pr merge --admin` per PR bottom-up, first retargeting the next layer to the target branch; or hold.

Then verify merged state and check every acceptance criterion against its recorded evidence. Set the task `done` via the `tracker` skill only when every criterion is met. While any criterion is unmet, leave the task `in-review` and name each unmet criterion in the hand-back: a merged PR is not a met goal. Remove only build/slice/review worktrees (under the resolved `worktree.root`) and branches recorded by this run.

Close with the end-of-run hygiene assertion: every worktree recorded by this run is gone from `git worktree list`, and no poller from this run is still alive (`pgrep -f '[c]i_poll.sh poll <PR>'` returns nothing). A leftover is a loud failure to clean and re-assert, never something to close over.

Post the hand-back in the same turn as the merge, never held for a prompt: merged SHA, task status, acceptance state, and cleanup. When this path removed every recorded worktree and branch, the hand-back says no `/sy:shutdown` is needed.

Explicit merge authorization never waives stale CI or review coverage.
