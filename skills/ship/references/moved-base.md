# When a GATE scope's base moves

Load after a drift merge-in (§ Classify only), or while `stacked_on_pr` is set and its blocker PR is not `CLOSED`. `${CLAUDE_PLUGIN_ROOT}/skills/ship/references/immutable-gate.md` § Drift re-check and § Stack rebase say when each runs.

## Classify

A moved head is a new review scope against the new base. When `full_review` is false and the prior `reviewed_sha` is an ancestor of the old head, classify on trees, so fix commits pushed after the last verdict count. This ship's own files are `git diff --name-only <old base> <old head>`. When none of them is in `git diff --name-only <old base> <new base>`, the merge had no conflict, and every file in `git diff --name-only <new base> <new head>` is one of them, review a focused delta: `REVIEW_BASE_SHA` = the prior `reviewed_sha`, `REVIEWED_SHA` = the new head. Otherwise open a full scope with `REVIEW_BASE_SHA` = the new base.

## Stack rebase

A non-null `stacked_on_synced_sha` follows § Pre-gh-stack stack instead. Pre-landing CI and review on the stacked head satisfy promotion and handoff. In the build worktree, `git fetch origin` first:

1. Before merging, note `TARGET_SHA` as old base and `git rev-parse HEAD` as old head. Merge the blocker's head (`OPEN`) or `origin/<target>` (`MERGED`) into the build branch and plain-push this branch only; a conflict counts as coupled. After a squash-merged blocker, `origin/<target>` conflicts on every overlapping file. Take S, the blocker's `mergeCommit` (`gh pr view <blocker> --json mergeCommit`). Before merging anything, require `git merge-tree --write-tree <blocker final head> S^1` to print `git rev-parse S^{tree}`, else return `blocked`. Then merge the blocker's final head, `git merge S^1`, `git merge -s ours S`, and plain `git merge origin/<target>`. A conflict in any plain merge counts as coupled. Never `gh stack rebase --upstack` or `gh stack push`: they rebase or force-push the layers above, whose SHAs must stay stable.
2. When the head moved, classify it per § Classify; a coupled merge is never disjoint.
3. `TARGET_SHA` = the new base, which is also a first scope's `REVIEW_BASE_SHA`. When the blocker is `MERGED`, also `gh pr edit <pr> --base <target branch>` unless already retargeted and, when `gh stack view --json` lists no open layer above this branch, run `gh stack unstack` (as `start-resume.md` § Re-entry step 2 does), and stamp `stacked_on_pr: null`: the run is unstacked from then on.

## Pre-gh-stack stack

A state with a non-null `stacked_on_synced_sha` was seeded before `gh stack` and runs no `gh stack` command. Fetch origin, then by the blocker PR's `state`:

- `OPEN`: when its head moved since `stacked_on_synced_sha`, merge it in, push, classify per § Classify with `stacked_on_synced_sha` as old base, and restamp `stacked_on_synced_sha`. A first scope's `REVIEW_BASE_SHA` is `stacked_on_synced_sha`.
- `MERGED`: `gh pr edit <pr> --base <target branch>` unless already retargeted, merge `origin/<target>` in and classify the same way, then stamp `stacked_on_landed_sha`, `TARGET_SHA` and `stacked_on_pr: null`.
