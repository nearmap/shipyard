# Existing Epic re-entry

Read the delta, not the history:

1. `get-issue` the Epic with `latest_comment_heading: "# Current plan"` and `with_newer: true`: its body holds the goals (with a `Room:` line, follow § Plan steps 3-8 of `${CLAUDE_PLUGIN_ROOT}/skills/colab/references/planning.md`), the last comment returned is the checkpoint, the whole current plan, and the others came after it. Read nothing older;
2. list child Tasks/Bugs with `find-issues`, every page. A `done` child missing from the checkpoint's `Done and read` line has finished since: read its retrospective and usage logs. Read a `done` report's newest `# Report ledger` even when listed: it can release again. Read a new `# Spike verdict` whatever the spike's status, and plan the next leaves from it. A child the checkpoint never names was added since: read it;
3. inspect non-terminal leaves, statuses, and blockers;
4. open older PRs/comments only when a decision needs them.

None returned: with `comments_truncated` set, stop and ask where the plan is. Otherwise the plan is in the old form: read the body, the newest comment with a `Plan checkpoint` footer, any earlier one it points to, and every comment after it. Start `Done and read` with the `done` children the old plan shows as done, not unread.

## Reconcile leaves

Settle `status_also` first (`${CLAUDE_PLUGIN_ROOT}/skills/tracker/CONTRACT.md` § Statuses). Classify every non-terminal leaf: `active`, `still valid`, `blocked`, or `superseded`. At CAPTURE, move a `backlog` leaf whose blockers are all delivered to `ready-to-spec`, unless the checkpoint, or a later comment on the leaf, holds it on a trigger that has not fired.

For superseded/decomposed work: draft replacements, obtain approval via `AskUserQuestion`, then follow the `tracker` skill's canonical decomposition.

When the body still holds an old map or names another comment as the plan, CAPTURE trims it.

Continue with `roadmap-shaping.md`.
