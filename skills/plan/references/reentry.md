# Existing Epic re-entry

Read:

1. `get-issue` the Epic with `latest_comment_heading: "# Current plan"` and `with_newer: true`: with a `Room:` line in its body, follow `room.md`, all but steps 2 and 3. The last comment returned is the checkpoint, and the others came after it. Read nothing older. `plan_data` writes its plan file: do what `do` says;
2. list child Tasks/Bugs with `find-issues`, every page. A `done` child missing from the checkpoint's `Done and read` line has finished since: read its retrospective and usage logs. Read a `done` report's newest `# Report ledger` even when listed: it can release again. Read a new `# Spike verdict` whatever the spike's status, and plan the next leaves from it. A child the checkpoint never names was added since: read it;
3. open older PRs/comments only when a decision needs them.

None returned: with `comments_truncated` set, stop and ask where the plan is. Otherwise the plan is in the old form: read the body, the newest comment with a `Plan checkpoint` footer, any earlier one it points to, and every comment after it. The children it shows as done count as read.

## Reconcile leaves

Settle `status_also` first (`${CLAUDE_PLUGIN_ROOT}/skills/tracker/CONTRACT.md` § Statuses). Classify every non-terminal leaf by its status and blockers: `active`, `still valid`, `blocked`, or `superseded`. At CAPTURE, move a `backlog` leaf whose blockers are all delivered to `ready-to-spec`, unless the checkpoint, or a later comment on the leaf, holds it on a trigger that has not fired.

For superseded/decomposed work: draft replacements, and at CAPTURE follow the `tracker` skill's canonical decomposition. What replaces a task from a room keeps its `Room:` line.
