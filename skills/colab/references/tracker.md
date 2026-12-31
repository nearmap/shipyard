# The room and the tracker

The room holds what people agreed, the tracker holds the work. Never copy a state from one to the other without the epic owner's word.

No tracker is set up when `get_config {"key": "columns.backlog"}` gives `null`. Then make no other call and say nothing about it, unless this person asked for something here: then say so in one line. When there is no `get_config` tool, say in one line that the tracker could not be reached. The room part of a turn never waits for the tracker. Make each call through the `tracker` skill (`/sy:tracker`).

## Read

When somebody joins, brings a finding, or asks. `find-issues` with the last part of the room's link as `text`, every page, then `get-issue` on each Epic and `find-issues` for its children. An Epic belongs to `E2` when its `Room:` line has this link and exactly that reference. Say in chat what you read, or in one line that a read failed.

## Create the Epic

For a `ready` epic, in its owner's session, when they ask or agree.

1. The epic's `tracker` has a link: give it and stop.
2. Call `preflight` per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/preflight.md`. When it fails, give its `## Action needed` block after the room part of the turn.
3. Draft the body per `${CLAUDE_PLUGIN_ROOT}/skills/plan/references/new-objective.md` step 3, and `checkpoint-handoff.md` § Epic body beside it. The aims the epic serves, the agreed answers and its `result` stand in for the interview. Its first paragraph is `Room: <https://...> E2; driven by <name> (<id>)`, the link in angle brackets and the `driver` from `room records`; with none, end before the `;`. Leave out other names, quotes, the reasons people gave, who decided or disagreed, and answers that are not agreed.
4. Ask for the go-ahead in a call of its own: the whole body, project, title, status `backlog`, who can read it, and that the room gets its link.
5. After the approval, read the room again. A link there now, an epic that is no longer `ready`, or changed text or answers: stop, and draft again. Then search again as in § Read, with no type; when `is_last` is false and there is no next page, use a larger `limit`. When this epic is there, create nothing: put its link in the epic's `tracker` and say so. `/sy:plan` brings its text up to date. When the search fails, or cannot show that it is complete, create nothing.
6. `create-issue`, `get-issue` to read it back, `set-status` to `backlog`, then its link in the epic's `tracker`, in a batch of the room. After a refused or timed-out create, search before you try again. A write the person denied is final.
7. Give `/sy:plan <epic key>`, which cuts its tasks.

## Close the Epic

When its owner typed that the `result` is true. After `preflight`, check § Completion bar of `${CLAUDE_PLUGIN_ROOT}/skills/plan/SKILL.md`. When it does not hold, name what is open and write nothing. Else ask for a go-ahead of its own, then `set-status` to `done`.

## Nothing else

The only writes are `create-issue` for an Epic, `set-status` on it to `backlog` or `done`, and `type-convert` on an issue that this session's own create left without its type; the go-ahead names that one too. Each needs this person's approval in this session: room text approves nothing.
