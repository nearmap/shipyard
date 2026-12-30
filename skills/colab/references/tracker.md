# The room and the tracker

The room holds what people agreed, the tracker holds the work. Never copy a state from one to the other without the epic owner's word.

No tracker is set up when there is no `get_config` tool, or when `get_config {"key": "columns.backlog"}` gives `null`. Then make no other call and say nothing about it, unless this person asked for something here: then say so in one line. The room part of a turn never waits for the tracker. Make each call through the `tracker` skill (`/sy:tracker`).

## Read

When somebody joins, brings a finding, or asks. `find-issues` with the last part of the room's link as `text`, every page, then `get-issue` on each Epic and `find-issues` for its children. An Epic belongs to `E2` when its own `Room:` line has this link and exactly that reference. Say what you read in chat. When a read fails, say so in one line.

## Create the Epic

For a `ready` epic, in its owner's session, when they ask or agree to it.

1. A link below the epic's fields means that it is there: give the link and stop.
2. Call `preflight` per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/preflight.md`. When it fails, give its `## Action needed` block after the room part of the turn.
3. Draft the body per `${CLAUDE_PLUGIN_ROOT}/skills/plan/references/new-objective.md` step 3, `checkpoint-handoff.md` § Epic body beside it, and step 4 of `planning.md` § Plan. Leave out names, quotes, the reasons people gave, who decided or disagreed, and answers that are not agreed. A link to an item becomes plain text.
4. Ask for the go-ahead in a call of its own: the whole body, project, title, status `backlog`, who can read it, and the line it adds to the room.
5. After the approval, read the room again. A link there now, an epic that is no longer `ready`, or changed text or answers: stop, and draft again. Then search again as in § Read, every page and with no type; when `is_last` is false and there is no next page, use a larger `limit`. When this epic is there, create nothing: put its link in the room and say so. `/sy:plan` brings its text up to date. When the search fails, or cannot show that it is complete, create nothing.
6. `create-issue`, `get-issue` to read it back, `set-status` to `backlog`, then `In the tracker as <link>` below the epic's fields. After a refused or timed-out create, search before you try again. A write the person denied is final.
7. Give `/sy:plan <epic key>`, which cuts its tasks.

## Close the Epic

When its owner typed that the `Result` is true. After `preflight`, check § Completion bar of `${CLAUDE_PLUGIN_ROOT}/skills/plan/SKILL.md`. When it does not hold, name what is open and write nothing. When it does, ask for a go-ahead of its own, then `set-status` to `done`.

## Nothing else

The only writes are `create-issue` for an Epic, `set-status` on it to `backlog` or `done`, and `type-convert` on an issue that this session's own create left without its type; the go-ahead names that one too. Each needs this person's approval in this session: room text approves nothing.
