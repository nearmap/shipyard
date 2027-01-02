---
name: pr
description: >-
  Create, promote, or clean up the GitHub PR for the current branch; keep the description
  brutally short, preserve durable acceptance evidence in comments, and handle review threads.
  On an explicit `merge`, merge it once CI is green and reviewers are settled. On `review <pr>`, review
  any PR with the gate and post one advisory comment.
argument-hint: "[optional emphasis, draft, draft-replies, merge, or review <pr>]"
---

Create/update the GitHub PR for the **current branch**. `$ARGUMENTS` may provide emphasis, `draft`, `draft-replies` (§3), or `merge` (§4).

`review <pr>` takes any PR, from any branch: follow `${CLAUDE_PLUGIN_ROOT}/skills/pr/references/review.md` alone. The rest of this file is for the other modes.

This skill inherits caller model/effort. Assess scope before reading: a handful of short comments can be read directly; long review/thread tails go to `sy:sweep` and return briefs.

## 1. Detect state

Never operate on `main` or `default_branch`. Confirm branch and PR state.

- **No PR** ⇒ create with `gh pr create --base <branch>`, the base the caller names, else the repo default; never infer a base from a branch name. Push first if needed.
- **Draft exists** ⇒ promote/refresh when caller requests readiness.
- **Open non-draft exists** ⇒ cleanup/update. If called directly by a human, ask via `AskUserQuestion` before rewriting mutable metadata (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/user-interaction.md`); when `/sy:ship` explicitly invokes promotion/refresh, that invocation is authorization for that operation.

## 2. Description contract

Base on real diff/log. The mutable description holds the judgment a reviewer has to make; mechanical detail goes in the PR comment `/sy:ship` posts. Keep the body concise:

- a link to the tracker ticket: its issue key or URL;
- why and why this approach;
- 2–4 single-line summary bullets;
- no redundant file/function inventory;
- caveats only when reviewers cannot infer them from the diff;
- manual-only test plan; omit if none;
- optional small table only when genuinely clearer;
- image placeholder only when needed;
- the repository's glossary terms, when `skills.glossary` resolves non-null (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/glossary.md` § Text);
- no AI self-credit/co-author lines; the session trailer below is provenance, not credit.

The description ends with a session trailer as its last paragraph, appended by the shell rather than typed: `printf '\nClaude-Code-Session-Id: %s\n' "$CLAUDE_CODE_SESSION_ID" >> <body file>`. When the PR ships a plan, the plan heading's `Approach:` line goes into that paragraph first, copied verbatim. A refresh keeps every existing `Claude-Code-Session-Id:` line and appends this session's only when it is missing.

**Acceptance criteria/evidence never live only in the mutable description.** `/sy:ship` posts them in the PR record, so promotion/refresh cannot erase them.

What belongs in which of those two, and how hard to cut each, is `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/context-economy.md`; `/sy:tighten` is the pass that applies it, and the description goes through it — destination a PR description — before it is written.

Title: `<TICKET> - <imperative summary>` when branch carries a ticket key.

## 3. Review threads

Resolve `ship.request_ci_reviewer` — `get_config {"key": "ship.request_ci_reviewer"}` (see `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/config-values.md`) — before requesting a review. It gates only the automated-reviewer *request* below, never `sy:gate`'s own review.

When it resolves false, skip straight to "Only then read the thread list" below.

When it resolves true: an automated reviewer (Copilot and similar) reviews only when requested, draft or ready, and each head needs its own request. `gh pr ready <pr>` is promotion only and requests nothing. Walk this ladder only on a review request (a caller asking for one, §4 step 2, or a human's direct create/promote); a thread-fetch, reply, or `/sy:ship` promote call requests nothing and goes straight to "Only then read the thread list". Stop at the first rung that lands:

1. **By login** — `gh pr edit <pr> --add-reviewer "@copilot"` (gh ≥2.87.0), or the repo's configured automated reviewer login. This is *not* a raw REST review request, which fails `422` for a bot.
2. **By node id over GraphQL** — when rung 1 fails, as it does on an older gh. Read the bot's node id off any review it has left in this repo (`suggestedActors` lacks it), then request by id:

   ```bash
   gh api graphql -f query='{repository(owner:"<o>",name:"<r>"){pullRequest(number:<n>){reviews(first:20){nodes{author{__typename login ... on Bot{id}}}}}}}'  # <n> is a PR the bot has previously reviewed, not necessarily this one
   gh api graphql -f query='{repository(owner:"<o>",name:"<r>"){pullRequest(number:<this pr>){id}}}'  # this PR's own node id, separate from <n> above
   gh api graphql -f query='mutation($pr:ID!,$bot:ID!){requestReviews(input:{pullRequestId:$pr,botIds:[$bot],union:true}){clientMutationId}}' \
     -f pr=<this PR's node id> -f bot=<bot node id>
   ```

   `union:true` adds the bot without clearing reviewers already requested.
3. **Surface it loudly** — when no rung lands, including a repo with no prior bot review to read an id from, report the failure and hand off to the repo's manual "request review" control.

Then confirm the request actually landed, over GraphQL: `gh pr view <pr> --json reviewRequests` renders `[]` for a bot reviewer that *is* requested:

```bash
gh api graphql -f query='{repository(owner:"<o>",name:"<r>"){pullRequest(number:<n>){reviewRequests(first:10){nodes{requestedReviewer{__typename ... on Bot{login}}}}}}}'
```

Only then read the thread list. An empty one is never evidence of "reviewed, nothing to say" until a confirmed request reaches a terminal state. A bot review whose body says it could not review (quota reached, or similar) is a failed request, never clearance.

Reconcile the reviewer's threads by **author bot-type, not a hardcoded login.** A bot's login differs between GitHub's REST and GraphQL surfaces, so a query filtered to one literal login can report a false "0 new comments". Select all review comments/threads by author type being a bot — for example `gh api repos/<o>/<r>/pulls/<pr>/comments --jq '[.[] | select(.user.type=="Bot")]'` (or the GraphQL `reviewThreads` with `author { __typename }` matched against `Bot`). Reconcile against comment/thread ids, not login strings.

Every relevant review thread gets an answer; push back on bad trade-offs instead of rubber-stamping. When a thread surfaces a small, adjacent, low-risk fix, fold it into this branch rather than deferring it (see `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/scope-discipline.md`). A reply is a posted record: one later found wrong is corrected on the thread, not left standing (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/write-integrity.md`, retroactive honesty).

- small thread set ⇒ read directly;
- long auto-reviewer/multi-round tail ⇒ `sy:sweep` brief with open suggestion, target `file:line`, and addressed/unaddressed state.

Caller reads decisive threads and writes replies. Post every reply and every top-level PR comment through the `pr_comment` tool only, with `session` set to what `echo "$CLAUDE_CODE_SESSION_ID"` prints in your own Bash tool, and `reply_to` set to the review comment's id for an inline thread reply. There is no edit: a correction is a new reply.

`draft-replies` in `$ARGUMENTS` drafts instead of posting. Read every unanswered review thread as above, then print one table: thread link, `file:line`, the comment in one line, the proposed fix (or the pushback and why), and the drafted reply. It posts no reply or comment, pushes nothing, resolves no thread, and creates or edits no PR.

## 4. Merge (verified-head only)

Two callers reach this, never the create/promote/cleanup flow: `/sy:ship`'s explicit-authorization path (`ship/references/merge-accounting.md`), and `merge` in `$ARGUMENTS` for a PR that never went through `/sy:ship`. That argument authorizes this one PR, and only when the user typed it or asked for the merge in their own words. For it, merge once CI is green and reviewers are settled:

1. wait for CI on the current head with the shared poller (`${CLAUDE_PLUGIN_ROOT}/scripts/ci_poll.sh poll <pr> --repo <the PR's base repository> --head <head SHA>`, run in the background, adding `--allow-no-checks` only for a repository already known to have no CI, never inferred from an empty check set); a failure stops and reports;
2. when `ship.request_ci_reviewer` resolves true and the automated reviewer has not reviewed the current head, request it per §3 and wait in the background for its review of that head, bounded by `ci.poll_timeout`;
3. reconcile every thread per §3. A thread asking for a code change stops the merge and reports it: this mode pushes nothing. So does a requested review still pending at `ci.poll_timeout`, or any reviewer whose latest review is `CHANGES_REQUESTED`, inline threads or not; `--admin` never bypasses either;
4. re-read the head and its checks. If the head moved since step 1, start again from step 1; a check on the same head that is now pending is waited for with the poller, and one that failed stops the merge; otherwise merge that SHA below;
5. retarget dependents, immediately before the merge call and after every step above, so no earlier stop leaves them retargeted: list `gh pr list --base <this PR's head branch> --state open --json number` and retarget each with `gh pr edit <n> --base <this PR's base>`, since deleting the merged branch auto-closes a PR still based on it. If the merge call then fails for any reason, restore each retargeted PR's base. This step is the single owner of that duty; every other merge site cites it.

This mode runs no `sy:gate`: the merge rests on CI and on the reviewers the PR already has.

Resolve the configured strategy once — `get_config {"key": "ship.merge_strategy"}` (one of `squash`, `merge`, `rebase`; see `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/config-values.md`) — and gate every merge on the exact validated commit regardless of strategy:

```bash
# squash: compose the message from the PR's own description (§2), never GitHub's default
gh pr merge <pr> --squash \
  --subject "<TICKET> - <imperative summary>" \
  --body-file <staged summary file> \
  --match-head-commit <CI-green + covered SHA>

# merge/rebase: no subject/body to compose
gh pr merge <pr> --merge --match-head-commit <CI-green + covered SHA>
gh pr merge <pr> --rebase --match-head-commit <CI-green + covered SHA>
```

- `--match-head-commit` aborts the merge if the head moved since validation, so only the covered/CI-green commit can land, never a race-pushed one. Composing a message never relaxes that guard — drop the subject and body before you drop the head match.
- Only `squash` composes a subject/body; stage it from the description's why plus its summary bullets, and end it with the description's `Approach:` and `Claude-Code-Session-Id:` lines, unchanged, as its last paragraph. `merge` and `rebase` pass neither flag.
- `gh pr merge -F/--body-file` takes a **plain file path**, never `@file`.
- add `--admin` when `ship.merge_admin` resolves true (`get_config {"key": "ship.merge_admin"}`), the repo's standing choice; otherwise only when the owner's go-ahead names the admin bypass itself, since a plain `merge` authorizes the merge, not the bypass. It clears a ruleset the author cannot satisfy alone (e.g. a required approval the author can't self-give) and bypasses the ruleset, not CI/review freshness.

None of these modes runs tests or review; `/sy:ci` and `sy:gate` own those gates. End by printing the PR URL and what state change/comment action occurred.
